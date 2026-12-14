"""邀請碼與活動碼。

邀請碼：每個使用者一組 8 碼（第一次打開「邀請朋友」時產生）。被邀請的人註冊後 referral_window_days 天內可以填一次，
雙方都拿點數；邀請人在對方填碼當下就拿到，每月最多 referral_monthly_cap 次（超過的仍算邀請成功，只是邀請人不拿點數）。
活動碼：管理者建立（送幾點、總共能用幾次、到期日、可以停用），每個人每個碼只能兌換一次。
兩種碼共用同一個輸入框：先找活動碼，找不到再找邀請碼。點數一律用 quota.grant 入帳，一年後過期。
"""
import re
import secrets
from uuid import UUID

import asyncpg

from app.core import db, redis
from app.core.config import settings
from app.core.errors import AppError, bad_request
from app.modules.membership import quota

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # 拿掉容易看錯的 I、O、0、1
CODE_LEN = 8
SETTING_KEYS = ("referral_invitee_credits", "referral_inviter_credits", "referral_monthly_cap", "referral_window_days")


def normalize(code: str | None) -> str:
    return re.sub(r"\s+", "", code or "").upper()[:40]


def invite_link(code: str) -> str:
    return f"{settings.base_url.rstrip('/')}/?invite={code}"


async def referral_settings(conn) -> dict:
    return {k: float(await quota.get_setting(conn, k) or 0) for k in SETTING_KEYS}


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
    """「邀請朋友」頁：我的邀請碼與連結、雙方各拿幾點、這個月已拿幾次獎勵、我自己還能不能填邀請碼、兌換過的碼。"""
    code = await my_code(user_id)
    async with db.connection() as conn:
        cfg = await referral_settings(conn)
        u = await conn.fetchrow(
            """SELECT created_at, referred_by,
                      created_at + make_interval(days => $2::int) AS redeem_until FROM users WHERE id = $1""",
            user_id, int(cfg["referral_window_days"]))
        st = await conn.fetchrow(
            """SELECT count(*) AS invited,
                      count(*) FILTER (WHERE inviter_credits > 0 AND created_at >= date_trunc('month', now())) AS rewarded_month,
                      COALESCE(sum(inviter_credits), 0)::float AS earned
                 FROM code_redemptions WHERE inviter_id = $1""", user_id)
        used = await conn.fetch(
            """SELECT kind, code, credits::float AS credits, created_at FROM code_redemptions
                WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20""", user_id)
        can_refer = u["referred_by"] is None and u["redeem_until"] > await conn.fetchval("SELECT now()")
    return {"code": code, "link": invite_link(code),
            "invitee_credits": cfg["referral_invitee_credits"], "inviter_credits": cfg["referral_inviter_credits"],
            "monthly_cap": int(cfg["referral_monthly_cap"]), "rewarded_this_month": st["rewarded_month"],
            "invited": st["invited"], "earned": st["earned"],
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
        inviter = await conn.fetchrow("SELECT id, status, display_name, email FROM users WHERE invite_code = $1", code)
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
    await quota.grant(conn, user_id, float(p["credits"]), "promo", note=f"活動碼 {p['code']}")
    await conn.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE id = $1", p["id"])
    await conn.execute(
        """INSERT INTO code_redemptions (user_id, kind, promo_id, code, credits) VALUES ($1, 'promo', $2, $3, $4)""",
        user_id, p["id"], p["code"], p["credits"])
    n = float(p["credits"])
    return {"kind": "promo", "credits": n, "message": f"兌換成功，已加入 {n:g} 點"}


async def _referral(conn, user_id: UUID, inviter, code: str) -> dict:
    if inviter["id"] == user_id:
        raise bad_request("不能填自己的邀請碼", {"code": "self"})
    # 兩個人的列一起鎖（照 id 排序，避免互填時互相等待）：同一個邀請人同時被很多人填，每月上限也不會超過
    rows = {r["id"]: r for r in await conn.fetch(
        """SELECT id, created_at, referred_by FROM users WHERE id = ANY($1::uuid[]) ORDER BY id FOR UPDATE""",
        [user_id, inviter["id"]])}
    me = rows[user_id]
    cfg = await referral_settings(conn)
    if me["referred_by"] is not None:
        raise AppError(409, "ALREADY_REFERRED", "你已經填過邀請碼了，每個帳號只能填一次")
    if rows[inviter["id"]]["referred_by"] == user_id:
        raise bad_request("不能互相填對方的邀請碼", {"code": "mutual"})
    window = int(cfg["referral_window_days"])
    if await conn.fetchval("SELECT $1::timestamptz + make_interval(days => $2::int) < now()", me["created_at"], window):
        raise AppError(410, "REDEEM_WINDOW_PASSED", f"邀請碼要在註冊後 {window} 天內填寫")
    await conn.execute("UPDATE users SET referred_by = $2, referred_at = now() WHERE id = $1", user_id, inviter["id"])
    mine, theirs = cfg["referral_invitee_credits"], cfg["referral_inviter_credits"]
    if mine > 0:
        await quota.grant(conn, user_id, mine, "referral", note=f"填了邀請碼 {code}")
    rewarded = await conn.fetchval(
        """SELECT count(*) FROM code_redemptions
            WHERE inviter_id = $1 AND inviter_credits > 0 AND created_at >= date_trunc('month', now())""", inviter["id"])
    give = theirs if theirs > 0 and rewarded < cfg["referral_monthly_cap"] else 0
    if give:
        who = await conn.fetchval("SELECT email FROM users WHERE id = $1", user_id)
        await quota.grant(conn, inviter["id"], give, "referral", note=f"邀請 {who} 註冊")
    await conn.execute(
        """INSERT INTO code_redemptions (user_id, kind, inviter_id, code, credits, inviter_credits)
           VALUES ($1, 'referral', $2, $3, $4, $5)""", user_id, inviter["id"], code, mine, give)
    msg = f"已填入 {inviter['display_name']} 的邀請碼" + (f"，你拿到 {mine:g} 點" if mine > 0 else "")
    return {"kind": "referral", "credits": mine, "message": msg}
