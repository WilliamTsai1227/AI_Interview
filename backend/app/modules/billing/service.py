"""付款：建立訂單 → 前端把加密好的訂單 POST 到藍新付款頁 → 藍新背景通知（NotifyURL）或付款後導回（ReturnURL）
→ 驗章、解密、核對金額 → 入帳點數（同一張訂單只處理一次）。

只賣點數包，一次付清、不會自動續扣。基本點數永久有效，加贈點數一年後過期；第一次購買會把免費會員升成付費會員（Live 不限長度）。
"""
import datetime as dt
import secrets
from decimal import Decimal
from uuid import UUID

import structlog

from app.core import db, redis
from app.core.config import settings
from app.core.errors import AppError, bad_request, not_found
from app.modules.billing import newebpay
from app.modules.billing.catalog import PRODUCTS, Product
from app.modules.membership import quota, wallet

log = structlog.get_logger()


class NeedsReview(Exception):
    """付款成功但不能自動處理：訂單記成已付款、需要人工處理。"""


def _unavailable() -> AppError:
    return AppError(503, "PAYMENTS_UNAVAILABLE", "目前還不能線上付款，請稍後再試")


async def _prices(conn) -> dict:
    return {r["code"]: r["price_twd"] for r in await conn.fetch("SELECT code, price_twd FROM credit_packs")}


def _product_out(p: Product, prices: dict) -> dict:
    amount = prices.get(p.code, p.price_twd)
    return {"code": p.code, "name": p.name, "credits": p.credits, "bonus": p.bonus, "total": p.total, "amount_twd": amount}


async def products() -> dict:
    """點數包（價格以管理後台為準）、免費會員的註冊贈點與 Live 上限。不寫「約可以面試幾場」，價目表在扣點說明。"""
    async with db.connection() as conn:
        prices = await _prices(conn)
        f = await conn.fetchrow("SELECT name, live_max_minutes FROM plans WHERE code = 'free'")
        signup = int(await quota.get_setting(conn, "signup_credits") or 0)
        invited = int(await quota.get_setting(conn, "referral_invitee_credits") or 0)
    items = [_product_out(p, prices) for p in PRODUCTS.values()]
    free = {"name": f["name"] if f else "免費會員", "live_max_minutes": f["live_max_minutes"] if f else 8, "signup_credits": signup,
            "invite_credits": invited}
    return {"enabled": settings.payments_enabled, "gift_valid_days": wallet.GIFT_DAYS, "free": free, "items": items}


async def checkout(user_id: UUID, product_code: str) -> dict:
    if not settings.payments_enabled:
        raise _unavailable()
    p = PRODUCTS.get(product_code)
    if not p:
        raise bad_request("沒有這個商品", {"product": "invalid"})
    await redis.rate_limit("checkout", str(user_id))
    async with db.transaction() as conn:
        u = await conn.fetchrow("SELECT email FROM users WHERE id = $1", user_id)
        if not u:
            raise not_found()
        out = _product_out(p, await _prices(conn))
        order_no = f"AI{dt.datetime.now(dt.timezone.utc):%y%m%d%H%M%S}{secrets.token_hex(4).upper()}"
        await conn.execute(
            """INSERT INTO payment_orders (order_no, user_id, product, credits, bonus_credits, amount_twd)
               VALUES ($1,$2,$3,$4,$5,$6)""",
            order_no, user_id, p.code, Decimal(p.credits), p.bonus, out["amount_twd"])
        await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'checkout.started', $2)",
                           user_id, {"order_no": order_no, "product": p.code, "amount_twd": out["amount_twd"]})
    base = settings.base_url.rstrip("/")
    params = {"MerchantID": settings.newebpay_merchant_id, "RespondType": "JSON", "TimeStamp": int(dt.datetime.now().timestamp()),
              "Version": settings.newebpay_mpg_version, "LangType": "zh-tw", "MerchantOrderNo": order_no,
              "Amt": out["amount_twd"], "ItemDesc": f"AI Interview {p.name} {p.total} 點"[:50], "TradeLimit": 600,
              "ReturnURL": f"{base}/api/v1/billing/newebpay/return", "NotifyURL": f"{base}/api/v1/billing/newebpay/notify",
              "ClientBackURL": f"{base}/#new", "EmailModify": 1, "CREDIT": 1}
    if u["email"] and len(u["email"]) <= 50:
        params["Email"] = u["email"]
    return {"order_no": order_no, "amount_twd": out["amount_twd"], "product": out,
            "action": newebpay.gateway_url(), "fields": newebpay.build_form(params)}


async def handle_callback(form: dict, source: str) -> str | None:
    """處理藍新的 Notify（source=notify）或 Return（source=return）。驗章失敗丟 SignatureError。回傳訂單編號。"""
    if not settings.payments_enabled:
        # 沒設定金鑰時 HashKey／HashIV 是空字串，任何人都算得出「正確」的章：一律拒絕
        raise newebpay.SignatureError("付款功能未啟用")
    data = newebpay.parse_callback(form)
    r = data["result"]
    order_no = str(r.get("MerchantOrderNo") or "")
    async with db.transaction() as conn:
        o = await conn.fetchrow("SELECT * FROM payment_orders WHERE order_no = $1 FOR UPDATE", order_no)
        if not o:
            log.warning("payment_unknown_order", order_no=order_no, source=source)
            return None
        if o["fulfilled_at"]:
            return order_no
        safe = {k: v for k, v in r.items() if k not in ("Card6No", "Card4No", "Exp", "TokenValue")}  # 不存卡號相關欄位
        if data["status"] != "SUCCESS":
            if o["status"] == "pending":
                await conn.execute("""UPDATE payment_orders SET status = 'failed', failure_message = $2, notify_payload = $3
                                       WHERE id = $1""", o["id"], data["message"][:300] or data["status"], safe)
            return order_no
        if _amount(r.get("Amt")) != o["amount_twd"]:
            log.error("payment_amount_mismatch", order_no=order_no, paid=r.get("Amt"), expected=o["amount_twd"])
            await conn.execute("UPDATE payment_orders SET failure_message = $2, notify_payload = $3 WHERE id = $1",
                               o["id"], f"金額不符：收到 {r.get('Amt')}", safe)
            return order_no
        try:
            await _fulfill(conn, o)
        except NeedsReview as e:
            await conn.execute(
                """UPDATE payment_orders SET status = 'paid', paid_at = COALESCE(paid_at, now()), fulfilled_at = now(),
                          provider_trade_no = $2, payment_type = $3, notify_payload = $4, failure_message = $5 WHERE id = $1""",
                o["id"], r.get("TradeNo"), r.get("PaymentType"), safe, f"需要人工處理：{e}")
            return order_no
        await conn.execute(
            """UPDATE payment_orders SET status = 'paid', paid_at = COALESCE(paid_at, now()), fulfilled_at = now(),
                      provider_trade_no = $2, payment_type = $3, plan_expires_at = $4, notify_payload = $5, failure_message = NULL
                WHERE id = $1""", o["id"], r.get("TradeNo"), r.get("PaymentType"), None, safe)
        if o["user_id"]:
            await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'payment.paid', $2)",
                               o["user_id"], {"order_no": order_no, "product": o["product"], "amount_twd": o["amount_twd"]})
    return order_no


def _amount(v) -> int | None:
    """藍新回傳的金額（字串或數字）轉成整數元；格式不對回 None（一定對不上訂單金額）。"""
    try:
        d = Decimal(str(v).strip())
    except Exception:
        return None
    return int(d) if d.is_finite() and d == d.to_integral_value() else None


async def _fulfill(conn, o) -> None:
    """付款成功：入帳點數（基本點數永久有效、加贈點數一年後過期）；免費會員升成付費會員。同一張訂單只入帳一次。"""
    uid = o["user_id"]
    if not uid:            # 付款後帳號被刪了：只記錄，不處理
        return None
    if not o["credits"] or o["product"] not in PRODUCTS:   # 改成購買制之前建立的方案或舊點數包訂單
        raise NeedsReview("這是舊方案或舊點數包的訂單，需要人工退款或改成點數")
    reason = f"購買 {PRODUCTS[o['product']].name}（訂單 {o['order_no']}）"
    await wallet.grant(conn, uid, int(o["credits"]), "purchase", order_id=o["id"], note=reason)
    if o["bonus_credits"]:
        await wallet.grant(conn, uid, o["bonus_credits"], "bonus", order_id=o["id"], note=f"{reason}加贈")
    u = await conn.fetchrow("SELECT plan, plan_expires_at FROM users WHERE id = $1 FOR UPDATE", uid)
    expired = u["plan_expires_at"] is not None and u["plan_expires_at"] <= dt.datetime.now(dt.timezone.utc)
    to_plan = "pro" if u["plan"] == "free" or expired else u["plan"]
    if to_plan != u["plan"] or expired:
        await conn.execute("UPDATE users SET plan = $2, plan_expires_at = NULL WHERE id = $1", uid, to_plan)
    await conn.execute(
        """INSERT INTO user_plan_changes (user_id, from_plan, to_plan, plan_expires_at, bonus_credits_added, reason)
           VALUES ($1, $2, $3, NULL, $4, $5)""", uid, u["plan"], to_plan, int(o["credits"]) + o["bonus_credits"], reason)
    await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'credits.purchased', $2)",
                       uid, {"order_no": o["order_no"], "product": o["product"], "points": int(o["credits"]),
                             "bonus": o["bonus_credits"], "amount_twd": o["amount_twd"]})


def order_out(o) -> dict:
    return {"order_no": o["order_no"], "product": o["product"], "plan_code": o["plan_code"], "days": o["days"],
            "credits": None if o["credits"] is None else int(o["credits"]), "bonus": o["bonus_credits"], "amount_twd": o["amount_twd"],
            "status": o["status"], "paid_at": o["paid_at"], "plan_expires_at": o["plan_expires_at"],
            "failure_message": o["failure_message"], "created_at": o["created_at"]}


async def get_order(user_id: UUID, order_no: str) -> dict:
    async with db.connection() as conn:
        o = await conn.fetchrow("SELECT * FROM payment_orders WHERE order_no = $1 AND user_id = $2", order_no, user_id)
    if not o:
        raise not_found("找不到這張訂單")
    return order_out(o)


async def list_orders(user_id: UUID, limit: int = 20) -> dict:
    async with db.connection() as conn:
        rs = await conn.fetch("SELECT * FROM payment_orders WHERE user_id = $1 AND status <> 'pending' ORDER BY created_at DESC LIMIT $2",
                              user_id, max(1, min(limit, 100)))
    return {"items": [order_out(o) for o in rs]}
