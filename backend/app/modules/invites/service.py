"""邀請碼與活動碼。

邀請碼：每個使用者一組 8 碼（第一次打開「邀請朋友」時產生）。被邀請的人註冊後 referral_window_days 天內可以填一次。
填碼後先記成 pending；被邀請的人完成第一場面試（有作答）時雙方各拿點數（已經完成過面試的話，填碼當下就發）。
邀請人每月最多拿 referral_monthly_cap 次（以發獎勵的時間算；超過的仍算邀請成功，只是邀請人不拿點數）。
活動碼：管理者建立（送幾點、總共能用幾次、到期日、可以停用），每個人每個碼只能兌換一次，兌換當下入帳。
兩種碼共用同一個輸入框：先找活動碼，找不到再找邀請碼。點數都是贈送的點數（wallet.grant），一年後過期。
"""
import re
import secrets
from uuid import UUID

import asyncpg

from app.core import db, redis
from app.core.config import settings
from app.core.errors import AppError, bad_request
from app.modules.membership import quota, wallet

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # 拿掉容易看錯的 I、O、0、1
CODE_LEN = 8
SETTING_KEYS = ("referral_invitee_credits", "referral_inviter_credits", "referral_monthly_cap", "referral_window_days")


def normalize(code: str | None) -> str:
    return re.sub(r"\s+", "", code or "").upper()[:40]


def invite_link(code: str) -> str:
    return f"{settings.base_url.rstrip('/')}/?invite={code}"


async def referral_settings(conn) -> dict:
    return {k: int(await quota.get_setting(conn, k) or 0) for k in SETTING_KEYS}


async def my_code(user_id: UUID) -> str:
    """使用者的邀請碼；還沒有就產生一組（撞到別人的碼就換一組）。用自動提交的連線，撞碼的錯誤不會影響其他查詢。"""
    async with db.connection() as conn:
        c = await conn.fetchval("SELECT invite_code FROM users WHERE id = $1", user_id)
        for _ in range(8):
            if c:
                return c
            new = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            if await conn.fetchval("SELECT 1 FROM promo_codes WHERE code = $1", new):
                continue
            try:
                await conn.execute("UPDATE users SET invite_code = $2 WHERE id = $1 AND invite_code IS NULL", user_id, new)
            except asyncpg.UniqueViolationError:
                continue
            c = await conn.fetchval("SELECT invite_code FROM users WHERE id = $1", user_id)
    raise AppError(503, "SERVICE_BUSY", "邀請碼產生失敗，請再試一次")


async def info(user_id: UUID) -> dict:
    """「邀請朋友」頁：我的邀請碼與連結、雙方各拿幾點、邀請進度、我自己還能不能填邀請碼、兌換過的碼。"""
    code = await my_code(user_id)
    async with db.connection() as conn:
        cfg = await referral_settings(conn)
        u = await conn.fetchrow(
            """SELECT created_at, referred_by,
                      created_at + make_interval(days => $2::int) AS redeem_until FROM users WHERE id = $1""",
            user_id, cfg["referral_window_days"])
        st = await conn.fetchrow(
            """SELECT count(*) AS invited, count(*) FILTER (WHERE status = 'pending') AS pending,
                      count(*) FILTER (WHERE inviter_credits > 0 AND qualified_at >= date_trunc('month', now())) AS rewarded_month,
                      COALESCE(sum(inviter_credits), 0)::int AS earned
                 FROM code_redemptions WHERE inviter_id = $1""", user_id)
        used = await conn.fetch(
            """SELECT kind, code, credits, status, created_at FROM code_redemptions
                WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20""", user_id)
        can_refer = u["referred_by"] is None and u["redeem_until"] > await conn.fetchval("SELECT now()")
    return {"code": code, "link": invite_link(code),
            "invitee_credits": cfg["referral_invitee_credits"], "inviter_credits": cfg["referral_inviter_credits"],
            "monthly_cap": cfg["referral_monthly_cap"], "rewarded_this_month": st["rewarded_month"],
            "invited": st["invited"], "pending": st["pending"], "earned": st["earned"],
            "can_enter_invite_code": can_refer, "invite_code_deadline": u["redeem_until"] if can_refer else None,
            "redeemed": [dict(r) for r in used]}


async def redeem(user_id: UUID, raw: str) -> dict:
    code = normalize(raw)
    if not code:
        raise bad_request("請輸入邀請碼或活動碼", {"code": "required"})
    await redis.rate_limit("redeem", str(user_id))
    async with db.transaction() as conn:
        promo = await conn.fetchrow("SELECT * FROM promo_codes WHERE code = $1 FOR UPDATE", code)
        if promo:
            return await _promo(conn, user_id, promo)
        inviter = await conn.fetchrow("SELECT id, status, display_name FROM users WHERE invite_code = $1", code)
        if inviter and inviter["status"] == "active":
            return await _referral(conn, user_id, inviter, code)
    raise AppError(404, "CODE_NOT_FOUND", "找不到這個邀請碼或活動碼，請確認有沒有打錯")


async def _promo(conn, user_id: UUID, p) -> dict:
    now = await conn.fetchval("SELECT now()")
    if not p["is_active"] or (p["expires_at"] and p["expires_at"] <= now):
        raise AppError(410, "CODE_EXPIRED", "這個活動碼已經結束了")
    if p["max_uses"] is not None and p["used_count"] >= p["max_uses"]:
        raise AppError(410, "CODE_USED_UP", "這個活動碼已經被兌換完了")
    if await conn.fetchval("SELECT 1 FROM code_redemptions WHERE user_id = $1 AND promo_id = $2", user_id, p["id"]):
        raise AppError(409, "ALREADY_REDEEMED", "你已經兌換過這個活動碼了")
    n = p["credits"]
    await wallet.grant(conn, user_id, n, "promo", note=f"活動碼 {p['code']}")
    await conn.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE id = $1", p["id"])
    await conn.execute(
        """INSERT INTO code_redemptions (user_id, kind, promo_id, code, credits, qualified_at)
           VALUES ($1, 'promo', $2, $3, $4, now())""", user_id, p["id"], p["code"], n)
    await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'promo.redeemed', $2)",
                       user_id, {"code": p["code"], "points": n})
    return {"kind": "promo", "credits": n, "pending": False, "message": f"兌換成功，已加入 {n} 點（一年內有效）"}


async def _referral(conn, user_id: UUID, inviter, code: str) -> dict:
    if inviter["id"] == user_id:
        raise bad_request("不能填自己的邀請碼", {"code": "self"})
    # 兩個人的列一起鎖（照 id 排序，避免互填時互相等待）
    rows = {r["id"]: r for r in await conn.fetch(
        """SELECT id, created_at, referred_by FROM users WHERE id = ANY($1::uuid[]) ORDER BY id FOR UPDATE""",
        [user_id, inviter["id"]])}
    me = rows[user_id]
    cfg = await referral_settings(conn)
    if me["referred_by"] is not None:
        raise AppError(409, "ALREADY_REFERRED", "你已經填過邀請碼了，每個帳號只能填一次")
    if rows[inviter["id"]]["referred_by"] == user_id:
        raise bad_request("不能互相填對方的邀請碼", {"code": "mutual"})
    window = cfg["referral_window_days"]
    if await conn.fetchval("SELECT $1::timestamptz + make_interval(days => $2::int) < now()", me["created_at"], window):
        raise AppError(410, "REDEEM_WINDOW_PASSED", f"邀請碼要在註冊後 {window} 天內填寫")
    await conn.execute("UPDATE users SET referred_by = $2, referred_at = now() WHERE id = $1", user_id, inviter["id"])
    await conn.execute(
        """INSERT INTO code_redemptions (user_id, kind, inviter_id, code, status) VALUES ($1, 'referral', $2, $3, 'pending')""",
        user_id, inviter["id"], code)
    await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'referral.code_entered', $2)",
                       user_id, {"inviter_id": str(inviter["id"])})
    # 已經完成過面試：填碼當下就發
    done = await conn.fetchval(
        """SELECT EXISTS (SELECT 1 FROM interview_sessions WHERE user_id = $1 AND status = 'completed')""", user_id)
    mine = await on_interview_completed(conn, user_id) if done else 0
    name = inviter["display_name"]
    if done:
        msg = f"已填入 {name} 的邀請碼" + (f"，你拿到 {mine} 點" if mine else "")
    else:
        msg = f"已填入 {name} 的邀請碼。完成第一場面試後，你拿 {cfg['referral_invitee_credits']} 點、{name} 也會拿到獎勵"
    return {"kind": "referral", "credits": mine, "pending": not done, "message": msg}


async def on_interview_completed(conn, user_id: UUID) -> int:
    """被邀請的人完成面試：還在 pending 的邀請改成 qualified，雙方各拿點數（邀請人有每月上限）。回傳被邀請的人拿到幾點。"""
    r = await conn.fetchrow(
        "SELECT * FROM code_redemptions WHERE user_id = $1 AND kind = 'referral' AND status = 'pending' FOR UPDATE", user_id)
    if not r:
        return 0
    cfg = await referral_settings(conn)
    mine, theirs = cfg["referral_invitee_credits"], cfg["referral_inviter_credits"]
    give = 0
    if r["inviter_id"] and theirs > 0:
        await conn.execute("SELECT 1 FROM users WHERE id = $1 FOR UPDATE", r["inviter_id"])     # 同一個邀請人的上限依序算
        rewarded = await conn.fetchval(
            """SELECT count(*) FROM code_redemptions
                WHERE inviter_id = $1 AND inviter_credits > 0 AND qualified_at >= date_trunc('month', now())""", r["inviter_id"])
        give = theirs if rewarded < cfg["referral_monthly_cap"] else 0
    who = await conn.fetchval("SELECT display_name FROM users WHERE id = $1", user_id)
    if mine > 0:
        await wallet.grant(conn, user_id, mine, "referral", note=f"邀請碼 {r['code']}：完成第一場面試")
    if give:
        await wallet.grant(conn, r["inviter_id"], give, "referral", note=f"邀請 {who} 完成第一場面試")
    await conn.execute(
        """UPDATE code_redemptions SET status = 'qualified', qualified_at = now(), credits = $2, inviter_credits = $3
            WHERE id = $1""", r["id"], mine, give)
    await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'referral.qualified', $2)",
                       user_id, {"inviter_id": str(r["inviter_id"]) if r["inviter_id"] else None, "points": mine,
                                 "inviter_points": give})
    return mine
