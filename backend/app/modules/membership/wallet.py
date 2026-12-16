"""點數錢包（2026-12-15 定案）：入帳、扣點、結算、退款與異動紀錄。

- 點數一律是整數。每一筆入帳是一個批次（credit_grants）：購買的點數（purchase、conversion）永久有效；
  贈送的點數（signup、bonus、admin、referral、promo）入帳一年後過期。
- 扣點先扣會過期的（最早到期的先扣），購買的最後扣。
- 功能固定價格（membership.rates）。開始時 hold() 先扣（預扣），完成時 settle() 結算、多的退回，
  服務失敗 refund() 整筆退回。點數不夠就不開始（403 INSUFFICIENT_CREDITS），不會有負數或欠款。
- 每次異動記一筆 credit_tx（只新增、不修改）。過期的點數在下一次讀取或異動時補記一筆 expire。
- 同一個使用者的入帳與扣點都先鎖住 users 那一列，依序處理；鎖的順序固定是 使用者 → 扣點紀錄 → 批次。
- 內部帳號（plans.monthly_credits IS NULL）不扣點：hold() 回傳 None，之後的 settle／refund 自動略過。
"""
import datetime as dt
from contextvars import ContextVar
from uuid import UUID

from app.core import db
from app.core.errors import AppError, bad_request, not_found

GIFT_DAYS = 365
PAID_SOURCES = ("purchase", "conversion")
SOURCE_LABEL = {"purchase": "購買點數", "conversion": "制度轉換", "bonus": "購買加贈", "signup": "註冊贈點",
                "admin": "客服補發", "referral": "邀請獎勵", "promo": "活動碼"}
FEATURE_LABEL = {"target_create": "新增職缺", "target_regenerate": "重新出題", "questions_generate": "Ava 再出題",
                 "prep_more": "再多幾題建議", "interview": "面試", "career_plan": "能力落差分析",
                 "resume_revision": "履歷修改", "resume_parse": "上傳履歷", "assistant_chat": "找職缺助理"}

_OPEN = "remaining > 0 AND (expires_at IS NULL OR expires_at > now())"


class Insufficient(AppError):
    def __init__(self, feature: str, required: int, available: int, alternatives: list | None = None,
                 user_id: UUID | None = None):
        missing = max(0, required - available)
        super().__init__(403, "INSUFFICIENT_CREDITS", f"需要 {required} 點，你目前可用 {available} 點，還差 {missing} 點",
                         {"feature": feature, "required": required, "available": available, "missing": missing,
                          "alternatives": alternatives or []})
        if user_id:
            self.event = (user_id, "credits.insufficient")


async def _lock(conn: db.Connection, user_id: UUID):
    """鎖住使用者，回傳是不是不扣點的內部帳號；順便把過期的點數記成 expire。"""
    u = await conn.fetchrow(
        """SELECT p.monthly_credits IS NULL AS unlimited
             FROM users u JOIN plans p ON p.code = CASE WHEN u.plan_expires_at <= now() THEN 'free' ELSE u.plan END
            WHERE u.id = $1 FOR UPDATE OF u""", user_id)
    if not u:
        raise not_found("找不到這個使用者")
    await _expire(conn, user_id)
    return u


async def _expire(conn: db.Connection, user_id: UUID) -> None:
    rows = await conn.fetch(
        """UPDATE credit_grants g SET remaining = 0 FROM (SELECT id, remaining FROM credit_grants
                WHERE user_id = $1 AND remaining > 0 AND expires_at <= now()) old
            WHERE g.id = old.id RETURNING g.id, old.remaining, g.source, g.expires_at""", user_id)
    for r in rows:
        await _tx(conn, user_id, "expire", -r["remaining"], grant_id=r["id"],
                  note=f"{SOURCE_LABEL.get(r['source'], r['source'])}到期", at=r["expires_at"])


async def balance(conn: db.Connection, user_id: UUID) -> int:
    return int(await conn.fetchval(f"SELECT COALESCE(sum(remaining), 0) FROM credit_grants WHERE user_id = $1 AND {_OPEN}", user_id))


# 這個 HTTP 請求有沒有動到點數：request_context 據此加上 X-Credits-Changed，前端看到就刷新側欄的剩餘點數。
# 放的是 list（可變物件）：路由在複製出來的 context 裡跑，改內容才看得到；交易後來 rollback 頂多多刷新一次。
_changed: ContextVar[list | None] = ContextVar("credits_changed", default=None)


def track_changes() -> list:
    """開始記錄這個請求的點數異動；回傳的 list 非空 = 有異動。"""
    box: list = []
    _changed.set(box)
    return box


async def _tx(conn: db.Connection, user_id: UUID, kind: str, amount: int, *, feature: str | None = None,
              charge_id: UUID | None = None, grant_id: UUID | None = None, note: str | None = None, at=None) -> None:
    if (box := _changed.get()) is not None:
        box.append(kind)
    await conn.execute(
        """INSERT INTO credit_tx (user_id, kind, amount, balance_after, feature, charge_id, grant_id, note, created_at)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, COALESCE($9, now()))""",
        user_id, kind, amount, await balance(conn, user_id), feature, charge_id, grant_id, note, at)


# ---------- 入帳 ----------
async def grant(conn: db.Connection, user_id: UUID, points: int, source: str, *, order_id: UUID | None = None,
                created_by: UUID | None = None, note: str | None = None) -> dict | None:
    """入帳一筆點數。購買的永久有效，其他一年後過期。註冊贈點、同一張訂單重複入帳時不做，回傳 None。"""
    points = int(points)
    if points <= 0:
        return None
    await _lock(conn, user_id)
    r = await conn.fetchrow(
        """INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, order_id, created_by, note)
           VALUES ($1, $2, $3::int, $3::int, CASE WHEN $4::boolean THEN NULL ELSE now() + make_interval(days => $5::int) END,
                   $6, $7, $8)
           ON CONFLICT DO NOTHING RETURNING *""",
        user_id, source, points, source in PAID_SOURCES, GIFT_DAYS, order_id, created_by,
        note or SOURCE_LABEL.get(source, source))
    if not r:
        return None
    await _tx(conn, user_id, "grant", points, grant_id=r["id"], note=r["note"])
    return grant_out(r)


async def _take(conn: db.Connection, user_id: UUID, points: int) -> list[tuple[UUID, int]]:
    """從批次扣點：會過期的先扣（最早到期的先），購買的最後。回傳每個批次扣了多少。呼叫前要先鎖住使用者。"""
    left, used = points, []
    for g in await conn.fetch(
            f"""SELECT id, remaining FROM credit_grants WHERE user_id = $1 AND {_OPEN}
                 ORDER BY expires_at NULLS LAST, created_at FOR UPDATE""", user_id):
        if left <= 0:
            break
        t = min(left, g["remaining"])
        await conn.execute("UPDATE credit_grants SET remaining = remaining - $2 WHERE id = $1", g["id"], t)
        used.append((g["id"], t))
        left -= t
    if left > 0:
        raise RuntimeError("點數不夠扣（呼叫前應該先檢查餘額）")
    return used


async def take_back(conn: db.Connection, user_id: UUID, points: int, *, created_by: UUID | None = None,
                    note: str | None = None) -> None:
    """管理者收回點數：餘額不夠就整筆不做。"""
    await _lock(conn, user_id)
    have = await balance(conn, user_id)
    if points > have:
        raise bad_request(f"點數只剩 {have} 點，不能收回這麼多", {"add_credits": "too_large"})
    await _take(conn, user_id, points)
    await _tx(conn, user_id, "adjust", -points, note=note or "客服調整")


# ---------- 扣點 ----------
async def hold(conn: db.Connection, user_id: UUID, feature: str, points: int, *, ref_id: UUID | None = None,
               detail: dict | None = None, final: bool = True, alternatives: list | None = None) -> UUID | None:
    """開始一個要扣點的功能：點數不夠就丟 Insufficient。final=True 直接算完成（固定價格的功能），
    False 先預扣（面試：結束後 settle 結算）。內部帳號、0 點回傳 None。同一個功能同一個 ref_id 只扣一次。"""
    u = await _lock(conn, user_id)
    if u["unlimited"] or points <= 0:
        return None
    if ref_id is not None:
        old = await conn.fetchval("SELECT id FROM credit_charges WHERE feature = $1 AND ref_id = $2", feature, ref_id)
        if old:
            return old
    have = await balance(conn, user_id)
    if have < points:
        raise Insufficient(feature, points, have, alternatives, user_id)
    used = await _take(conn, user_id, points)
    cid = await conn.fetchval(
        """INSERT INTO credit_charges (user_id, feature, ref_id, held, charged, status, detail, settled_at)
           VALUES ($1, $2, $3, $4::int, CASE WHEN $5::boolean THEN $4::int END,
                   CASE WHEN $5::boolean THEN 'settled' ELSE 'held' END, $6, CASE WHEN $5::boolean THEN now() END) RETURNING id""",
        user_id, feature, ref_id, points, final, detail or {})
    await conn.executemany("INSERT INTO credit_charge_lots (charge_id, grant_id, amount) VALUES ($1, $2, $3)",
                           [(cid, g, a) for g, a in used])
    await _tx(conn, user_id, "charge", -points, feature=feature, charge_id=cid,
              note=(detail or {}).get("label") or FEATURE_LABEL.get(feature, feature))
    return cid


async def _give_back(conn: db.Connection, charge_id: UUID, points: int) -> None:
    """退回點數到原本扣的批次：先退購買的（永久有效），再退最晚到期的。"""
    left = points
    for lot in await conn.fetch(
            """SELECT l.grant_id, l.amount FROM credit_charge_lots l JOIN credit_grants g ON g.id = l.grant_id
                WHERE l.charge_id = $1 AND l.amount > 0
                ORDER BY g.expires_at IS NULL DESC, g.expires_at DESC FOR UPDATE OF l, g""", charge_id):
        if left <= 0:
            break
        t = min(left, lot["amount"])
        await conn.execute("UPDATE credit_grants SET remaining = remaining + $2 WHERE id = $1", lot["grant_id"], t)
        await conn.execute("UPDATE credit_charge_lots SET amount = amount - $3 WHERE charge_id = $1 AND grant_id = $2",
                           charge_id, lot["grant_id"], t)
        left -= t


async def _locked_charge(conn: db.Connection, charge_id: UUID | None):
    if charge_id is None:
        return None
    uid = await conn.fetchval("SELECT user_id FROM credit_charges WHERE id = $1", charge_id)
    if uid is None:
        return None
    await _lock(conn, uid)
    return await conn.fetchrow("SELECT * FROM credit_charges WHERE id = $1 FOR UPDATE", charge_id)


async def settle(conn: db.Connection, charge_id: UUID | None, points: int, *, note: str | None = None) -> dict | None:
    """結算預扣：實際扣 points 點（不超過預扣的），多的退回。已經結算或退款過的不再處理。"""
    c = await _locked_charge(conn, charge_id)
    if not c or c["status"] != "held":
        return None
    final = max(0, min(int(points), c["held"]))
    back = c["held"] - final
    if back:
        await _give_back(conn, c["id"], back)
    status = "settled" if final else "refunded"
    await conn.execute(
        "UPDATE credit_charges SET status = $2, charged = $3, refunded = $4, settled_at = now() WHERE id = $1",
        c["id"], status, final, back)
    if back:
        await _tx(conn, c["user_id"], "release" if final else "refund", back, feature=c["feature"], charge_id=c["id"],
                  note=note or (f"結算：實際扣 {final} 點，退回 {back} 點" if final else "沒有使用，全數退回"))
    return {"held": c["held"], "charged": final, "returned": back}


async def refund(conn: db.Connection, charge_id: UUID | None, note: str = "服務失敗，全數退回") -> int:
    """服務失敗：整筆退回（預扣中或已結算都可以）。重複呼叫不會重複退。回傳退回的點數。"""
    c = await _locked_charge(conn, charge_id)
    if not c or c["status"] == "refunded":
        return 0
    back = c["held"] - c["refunded"]
    if back <= 0:
        return 0
    await _give_back(conn, c["id"], back)
    await conn.execute(
        "UPDATE credit_charges SET status = 'refunded', charged = 0, refunded = held, settled_at = now() WHERE id = $1", c["id"])
    await _tx(conn, c["user_id"], "refund", back, feature=c["feature"], charge_id=c["id"], note=note)
    return back


async def refund_ref(conn: db.Connection, feature: str, ref_id: UUID | None, note: str = "服務失敗，全數退回") -> int:
    if ref_id is None:
        return 0
    cid = await conn.fetchval("SELECT id FROM credit_charges WHERE feature = $1 AND ref_id = $2", feature, ref_id)
    return await refund(conn, cid, note)


async def charge_of(conn: db.Connection, feature: str, ref_id: UUID):
    return await conn.fetchrow("SELECT * FROM credit_charges WHERE feature = $1 AND ref_id = $2", feature, ref_id)


# ---------- 讀取 ----------
async def summary(conn: db.Connection, user_id: UUID) -> dict:
    """可用點數（不含預扣中的）、購買／贈送分開、預扣中、最早到期的贈送點數。只讀，不鎖（過期的批次本來就不算）。"""
    u = await conn.fetchrow(
        """SELECT p.monthly_credits IS NULL AS unlimited
             FROM users u JOIN plans p ON p.code = CASE WHEN u.plan_expires_at <= now() THEN 'free' ELSE u.plan END
            WHERE u.id = $1""", user_id)
    if not u:
        raise not_found("找不到這個使用者")
    r = await conn.fetchrow(
        f"""SELECT COALESCE(sum(remaining) FILTER (WHERE source = ANY($2::text[])), 0) AS paid,
                   COALESCE(sum(remaining) FILTER (WHERE NOT source = ANY($2::text[])), 0) AS gift
              FROM credit_grants WHERE user_id = $1 AND {_OPEN}""", user_id, list(PAID_SOURCES))
    held = await conn.fetchval("SELECT COALESCE(sum(held), 0) FROM credit_charges WHERE user_id = $1 AND status = 'held'", user_id)
    nx = await conn.fetchrow(
        f"""SELECT expires_at, sum(remaining) AS points FROM credit_grants
             WHERE user_id = $1 AND {_OPEN} AND expires_at IS NOT NULL
             GROUP BY expires_at ORDER BY expires_at LIMIT 1""", user_id)
    return {"unlimited": u["unlimited"], "available": int(r["paid"] + r["gift"]), "paid": int(r["paid"]), "gift": int(r["gift"]),
            "held": int(held), "next_expiry": {"at": nx["expires_at"], "points": int(nx["points"])} if nx else None,
            "gift_valid_days": GIFT_DAYS}


def grant_out(r) -> dict:
    exp = r["expires_at"]
    return {"id": str(r["id"]), "source": r["source"], "source_label": SOURCE_LABEL.get(r["source"], r["source"]),
            "paid": r["source"] in PAID_SOURCES, "credits": r["amount"], "remaining": r["remaining"], "expires_at": exp,
            "expired": exp is not None and exp <= dt.datetime.now(dt.timezone.utc), "note": r["note"], "created_at": r["created_at"]}


async def grants(conn: db.Connection, user_id: UUID, limit: int = 50) -> list[dict]:
    rs = await conn.fetch("SELECT * FROM credit_grants WHERE user_id = $1 ORDER BY created_at DESC LIMIT $2", user_id, limit)
    return [grant_out(r) for r in rs]


async def transactions(conn: db.Connection, user_id: UUID, before: int | None = None, limit: int = 20) -> dict:
    """異動紀錄，新的在前；before = 上一頁最後一筆的 id。要在交易裡呼叫（先補記過期的點數）。"""
    limit = max(1, min(limit, 100))
    await _lock(conn, user_id)
    rs = await conn.fetch(
        """SELECT t.*, c.held, c.charged, c.status AS charge_status, c.ref_id, c.detail, g.source, g.expires_at, o.order_no
             FROM credit_tx t
             LEFT JOIN credit_charges c ON c.id = t.charge_id
             LEFT JOIN credit_grants g ON g.id = t.grant_id
             LEFT JOIN payment_orders o ON o.id = g.order_id
            WHERE t.user_id = $1 AND ($2::bigint IS NULL OR t.id < $2) ORDER BY t.id DESC LIMIT $3""",
        user_id, before, limit + 1)
    items = [{"id": r["id"], "kind": r["kind"], "amount": r["amount"], "balance_after": r["balance_after"],
              "feature": r["feature"], "feature_label": FEATURE_LABEL.get(r["feature"] or "", None),
              "source": r["source"], "source_label": SOURCE_LABEL.get(r["source"] or "", None),
              "paid": r["source"] in PAID_SOURCES if r["source"] else None, "expires_at": r["expires_at"],
              "order_no": r["order_no"], "ref_id": str(r["ref_id"]) if r["ref_id"] else None,
              "charge": {"held": r["held"], "charged": r["charged"], "status": r["charge_status"]} if r["charge_id"] else None,
              "note": r["note"], "created_at": r["created_at"]} for r in rs[:limit]]
    return {"items": items, "next": items[-1]["id"] if len(rs) > limit else None}


async def has_purchased(conn: db.Connection, user_id: UUID) -> bool:
    return await conn.fetchval("SELECT EXISTS (SELECT 1 FROM credit_grants WHERE user_id = $1 AND source = 'purchase')", user_id)
