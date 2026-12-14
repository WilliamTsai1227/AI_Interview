"""付款：建立訂單 → 前端把加密好的訂單 POST 到藍新付款頁 → 藍新背景通知（NotifyURL）或付款後導回（ReturnURL）
→ 驗章、解密、核對金額 → 延長方案或加點（同一張訂單只處理一次）。

只做一次付清（30 天、365 天方案與點數包）。藍新個人會員的信用卡定期定額審核通過後再加自動續訂。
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
from app.modules.billing.catalog import PRODUCTS, Product, plan_price
from app.modules.membership.pricing import plan_estimate

log = structlog.get_logger()


class NeedsReview(Exception):
    """付款成功但不能自動處理（例如付款時已經有更貴的方案）：訂單記成已付款、需要人工處理。"""


PAID_FOREVER = {"unlimited"}     # 這些方案不會到期，不需要購買


def _unavailable() -> AppError:
    return AppError(503, "PAYMENTS_UNAVAILABLE", "目前還不能線上付款，請稍後再試")


async def _plans(conn) -> dict:
    plans = {r["code"]: r for r in await conn.fetch("SELECT code, name, price_twd, monthly_credits, live_max_minutes, is_active FROM plans")}
    plans["_packs"] = {r["code"]: r["price_twd"] for r in await conn.fetch("SELECT code, price_twd FROM credit_packs")}
    return plans


def _credits(v) -> float | None:
    return None if v is None else float(v)


def _product_out(p: Product, plans: dict) -> dict | None:
    if p.kind == "credits":
        return {"code": p.code, "kind": "credits", "name": f"加購 {p.credits:g} 點", "credits": p.credits,
                "amount_twd": plans["_packs"].get(p.code, p.price_twd)}
    plan = plans.get(p.plan_code)
    if not plan or not plan["is_active"] or not plan["price_twd"]:
        return None
    year = p.days > 31
    return {"code": p.code, "kind": "plan", "plan_code": p.plan_code, "name": f"{plan['name']}・{'年繳' if year else '月繳'}",
            "plan_name": plan["name"], "days": p.days, "amount_twd": plan_price(plan["price_twd"], p.days),
            "monthly_price_twd": plan["price_twd"],
            "monthly_credits": _credits(plan["monthly_credits"]), "live_max_minutes": plan["live_max_minutes"],
            "estimate": plan_estimate(_credits(plan["monthly_credits"]), plan["live_max_minutes"])}


async def products() -> dict:
    """free：免費方案的點數與 Live 上限（管理後台改了會直接反映在方案頁）；estimate：每月點數約夠幾場面試。"""
    async with db.connection() as conn:
        plans = await _plans(conn)
    items = [o for p in PRODUCTS.values() if (o := _product_out(p, plans))]
    f = plans.get("free")
    free = f and {"name": f["name"], "monthly_credits": _credits(f["monthly_credits"]), "live_max_minutes": f["live_max_minutes"],
                  "estimate": plan_estimate(_credits(f["monthly_credits"]), f["live_max_minutes"])}
    return {"enabled": settings.payments_enabled, "free": free or None, "items": items}


def _active(u) -> bool:
    return u["plan_expires_at"] is None or u["plan_expires_at"] > dt.datetime.now(dt.timezone.utc)


async def checkout(user_id: UUID, product_code: str) -> dict:
    if not settings.payments_enabled:
        raise _unavailable()
    p = PRODUCTS.get(product_code)
    if not p:
        raise bad_request("沒有這個商品", {"product": "invalid"})
    await redis.rate_limit("checkout", str(user_id))
    async with db.transaction() as conn:
        u = await conn.fetchrow("SELECT email, plan, plan_expires_at FROM users WHERE id = $1", user_id)
        if not u:
            raise not_found()
        plans = await _plans(conn)
        out = _product_out(p, plans)
        if not out:
            raise bad_request("這個方案目前不能購買", {"product": "unavailable"})
        if p.kind == "plan":
            cur = plans.get(u["plan"])
            cur_paid = cur and u["plan"] != "free" and _active(u)
            if u["plan"] in PAID_FOREVER or (cur_paid and u["plan_expires_at"] is None):
                raise AppError(409, "PLAN_NOT_EXPIRING", "你的方案不會到期，不需要購買")
            if cur_paid and u["plan"] != p.plan_code and (cur["price_twd"] or 0) > plans[p.plan_code]["price_twd"]:
                raise AppError(409, "DOWNGRADE_WHILE_ACTIVE",
                               f"你的 {cur['name']} 方案還沒到期，到期後才能改買 {plans[p.plan_code]['name']}",
                               {"plan_expires_at": u["plan_expires_at"].isoformat()})
        order_no = f"AI{dt.datetime.now(dt.timezone.utc):%y%m%d%H%M%S}{secrets.token_hex(4).upper()}"
        await conn.execute(
            """INSERT INTO payment_orders (order_no, user_id, product, plan_code, days, credits, amount_twd)
               VALUES ($1,$2,$3,$4,$5,$6,$7)""",
            order_no, user_id, p.code, p.plan_code, p.days, None if p.credits is None else Decimal(str(p.credits)), out["amount_twd"])
    base = settings.base_url.rstrip("/")
    params = {"MerchantID": settings.newebpay_merchant_id, "RespondType": "JSON", "TimeStamp": int(dt.datetime.now().timestamp()),
              "Version": settings.newebpay_mpg_version, "LangType": "zh-tw", "MerchantOrderNo": order_no,
              "Amt": out["amount_twd"], "ItemDesc": f"AI Interview {out['name']}"[:50], "TradeLimit": 600,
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
            expires = await _fulfill(conn, o)
        except NeedsReview as e:
            await conn.execute(
                """UPDATE payment_orders SET status = 'paid', paid_at = COALESCE(paid_at, now()), fulfilled_at = now(),
                          provider_trade_no = $2, payment_type = $3, notify_payload = $4, failure_message = $5 WHERE id = $1""",
                o["id"], r.get("TradeNo"), r.get("PaymentType"), safe, f"需要人工處理：{e}")
            return order_no
        await conn.execute(
            """UPDATE payment_orders SET status = 'paid', paid_at = COALESCE(paid_at, now()), fulfilled_at = now(),
                      provider_trade_no = $2, payment_type = $3, plan_expires_at = $4, notify_payload = $5, failure_message = NULL
                WHERE id = $1""", o["id"], r.get("TradeNo"), r.get("PaymentType"), expires, safe)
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


async def _fulfill(conn, o) -> dt.datetime | None:
    """付款成功：延長方案或加點。同方案還沒到期 → 從到期日往後延；換方案（升級）或已到期 → 從現在開始算。"""
    uid = o["user_id"]
    if not uid:            # 付款後帳號被刪了：只記錄，不處理
        return None
    reason = f"藍新付款 {o['order_no']}"
    if o["credits"]:
        await conn.execute("UPDATE users SET bonus_credits = bonus_credits + $2 WHERE id = $1", uid, o["credits"])
        u = await conn.fetchrow("SELECT plan, plan_expires_at FROM users WHERE id = $1", uid)
        await conn.execute(
            """INSERT INTO user_plan_changes (user_id, from_plan, to_plan, plan_expires_at, bonus_credits_added, reason)
               VALUES ($1, $2, $2, $3, $4, $5)""", uid, u["plan"], u["plan_expires_at"], o["credits"], reason)
        return None
    u = await conn.fetchrow("SELECT plan, plan_expires_at FROM users WHERE id = $1 FOR UPDATE", uid)
    now = dt.datetime.now(dt.timezone.utc)
    # 建單後到付款前（最多 10 分鐘），使用者可能已經換成更貴的方案或不會到期的方案：不能被降級，也不能拿便宜的價格延長貴的方案。
    # 這種訂單標記成需要人工處理（退款或改成延長），不動方案。
    prices = {r["code"]: r["price_twd"] for r in await conn.fetch("SELECT code, price_twd FROM plans")}
    active = u["plan"] != "free" and (u["plan_expires_at"] is None or u["plan_expires_at"] > now)
    if u["plan"] != o["plan_code"] and active and (
            u["plan_expires_at"] is None or u["plan"] in PAID_FOREVER or prices.get(u["plan"], 0) > prices.get(o["plan_code"], 0)):
        log.error("payment_needs_manual_review", order_no=o["order_no"], current_plan=u["plan"], bought=o["plan_code"])
        raise NeedsReview(f"付款時已經是 {u['plan']} 方案（較高或不會到期），需要人工退款或改成延長")
    start = u["plan_expires_at"] if u["plan"] == o["plan_code"] and u["plan_expires_at"] and u["plan_expires_at"] > now else now
    expires = start + dt.timedelta(days=o["days"])
    await conn.execute("UPDATE users SET plan = $2, plan_expires_at = $3 WHERE id = $1", uid, o["plan_code"], expires)
    await conn.execute(
        """INSERT INTO user_plan_changes (user_id, from_plan, to_plan, plan_expires_at, reason) VALUES ($1, $2, $3, $4, $5)""",
        uid, u["plan"], o["plan_code"], expires, reason)
    return expires


def order_out(o) -> dict:
    return {"order_no": o["order_no"], "product": o["product"], "plan_code": o["plan_code"], "days": o["days"],
            "credits": None if o["credits"] is None else float(o["credits"]), "amount_twd": o["amount_twd"],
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
