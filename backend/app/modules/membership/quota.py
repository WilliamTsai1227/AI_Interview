"""點數（1 點 = 我們的 AI 成本 NT$1）：購買制，沒有每月點數。

每一筆入帳的點數（購買、註冊贈點、管理者補發、邀請獎勵）記一列 credit_grants，各自從入帳起算 VALID_DAYS 天後過期。
扣點時先扣最早到期的。點數不夠付已經開始的工作（面試收尾、評分、報告）時，差額記在 users.credit_debt，下次入帳先抵。
餘額 = 還沒過期的 remaining 合計 − 欠款。

等級（users.plan）：free 免費會員（Live 有長度上限）、pro 付費會員（買過點數）、unlimited 內部帳號（plans.monthly_credits IS NULL：不扣點）。
等級可以設到期日（plan_expires_at），到期後當成 free。

兩層擋：
1. 軟上限（API 入口）：會開始新 AI 工作的 API 掛上 `Depends(require_tokens)`；餘額 <= 0 就回 403 TOKEN_QUOTA_EXCEEDED。
   開始面試另外要求餘額 >= 這場面試的預估點數（interviews.service.create）。
2. 硬上限（LLMClient）：每次呼叫 OpenAI 前檢查，欠款超過 HARD_BUFFER 點就丟 QuotaExceeded。
   已經開始的面試（追問、轉錄、TTS、評分、報告）不在硬上限內，避免面試做到一半或報告出不來。

每月用量（user_token_usage）只做統計：每次 AI 呼叫成功後寫入（與 llm_calls 同一個交易）。
"""
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from fastapi import Depends

from app.core import db
from app.core.errors import AppError, bad_request, not_found
from app.core.security import CurrentUser, current_user

VALID_DAYS = 365          # 每一筆點數的有效天數
HARD_BUFFER = 10.0        # 已經開始的背景工作最多可以欠幾點（軟上限擋住新工作，這段空間給做到一半的工作收尾）
PAID_SOURCES = ("purchase",)
SOURCE_LABEL = {"purchase": "購買", "signup": "註冊贈點", "admin": "管理者補發", "referral": "邀請獎勵", "promo": "活動碼",
                "conversion": "制度轉換"}

# 面試開始後的收尾工作：只受軟上限（入口）控制，不受硬上限切斷
FINISHING_PURPOSES = frozenset({"avatar", "live_feedback", "followup", "stt_quick", "stt", "tts", "evaluate", "report", "realtime",
                                "live_brief", "live", "live_billing", "live_segment"})

_STATUS_SQL = """
WITH u AS (
  SELECT id, plan AS raw_plan, plan_expires_at, credit_debt,
         CASE WHEN plan_expires_at IS NOT NULL AND plan_expires_at <= now() THEN 'free' ELSE plan END AS plan
    FROM users WHERE id = $1
), g AS (
  SELECT COALESCE(sum(remaining), 0) AS open_credits FROM credit_grants
   WHERE user_id = $1 AND remaining > 0 AND expires_at > now()
), nx AS (
  SELECT expires_at, sum(remaining) AS credits FROM credit_grants
   WHERE user_id = $1 AND remaining > 0 AND expires_at > now()
   GROUP BY expires_at ORDER BY expires_at LIMIT 1
)
SELECT u.plan, u.raw_plan, u.plan_expires_at, u.credit_debt, p.name AS plan_name, p.monthly_credits IS NULL AS unlimited,
       p.live_max_minutes, g.open_credits, nx.expires_at AS next_expires_at, nx.credits AS next_expires_credits,
       COALESCE(t.input_tokens, 0) AS input_tokens, COALESCE(t.output_tokens, 0) AS output_tokens,
       COALESCE(t.total_tokens, 0) AS tokens_used, COALESCE(t.credits_used, 0) AS credits_used
  FROM u JOIN plans p ON p.code = u.plan CROSS JOIN g
  LEFT JOIN nx ON true
  LEFT JOIN user_token_usage t ON t.user_id = u.id AND t.period_start = date_trunc('month', now())::date
"""


@dataclass(frozen=True)
class Quota:
    plan: str                    # 實際生效的等級（到期 → free）
    plan_name: str
    raw_plan: str                # users.plan 上記的等級
    plan_expires_at: object
    unlimited: bool              # 內部帳號：不扣點
    open_credits: float          # 還沒過期的點數合計
    debt: float                  # 欠款
    next_expires_at: object      # 最早一批要過期的點數：日期與點數
    next_expires_credits: float | None
    credits_used: float          # 本月花掉的點數（統計用）
    tokens_used: int
    input_tokens: int
    output_tokens: int
    live_max_minutes: int | None  # None = 不限、0 = 不能用 Live

    @property
    def credits_remaining(self) -> float | None:
        return None if self.unlimited else self.open_credits - self.debt

    @property
    def soft_exceeded(self) -> bool:
        return self.credits_remaining is not None and self.credits_remaining <= 0

    @property
    def hard_exceeded(self) -> bool:
        return self.credits_remaining is not None and self.credits_remaining <= -HARD_BUFFER

    def out(self) -> dict:
        r = lambda v: None if v is None else round(v, 2)     # noqa: E731
        return {"plan": self.plan, "plan_name": self.plan_name, "plan_expires_at": self.plan_expires_at,
                "unlimited": self.unlimited, "credits_remaining": r(self.credits_remaining), "credits_used": r(self.credits_used),
                "next_expiry": {"at": self.next_expires_at, "credits": r(self.next_expires_credits)} if self.next_expires_at else None,
                "live_max_minutes": self.live_max_minutes, "tokens_used": self.tokens_used}


class QuotaExceeded(Exception):
    """硬上限：LLMClient 丟出（app.ai.client 會包成 AIError 的子類別）。"""


async def status(conn: db.Connection, user_id: UUID) -> Quota | None:
    r = await conn.fetchrow(_STATUS_SQL, user_id)
    if not r:
        return None
    return Quota(plan=r["plan"], plan_name=r["plan_name"], raw_plan=r["raw_plan"], plan_expires_at=r["plan_expires_at"],
                 unlimited=r["unlimited"], open_credits=float(r["open_credits"]), debt=float(r["credit_debt"]),
                 next_expires_at=r["next_expires_at"],
                 next_expires_credits=None if r["next_expires_credits"] is None else float(r["next_expires_credits"]),
                 credits_used=float(r["credits_used"]), tokens_used=r["tokens_used"],
                 input_tokens=r["input_tokens"], output_tokens=r["output_tokens"], live_max_minutes=r["live_max_minutes"])


def exceeded_error(q: Quota, need: float | None = None) -> AppError:
    left = max(0.0, q.credits_remaining or 0)
    msg = f"這場面試預估要 {need:g} 點，你目前剩 {left:g} 點" if need else "點數已經用完了，購買點數後就能繼續使用"
    return AppError(403, "TOKEN_QUOTA_EXCEEDED", msg,
                    {"plan": q.plan, "remaining": None if q.credits_remaining is None else round(q.credits_remaining, 2),
                     "need": need})


async def ensure_tokens(conn: db.Connection, user_id: UUID, need: float = 0) -> Quota | None:
    """餘額要 > 0；need > 0 時要 >= need（開始面試前用預估點數檢查）。"""
    q = await status(conn, user_id)
    if q and q.credits_remaining is not None:
        if q.soft_exceeded:
            raise exceeded_error(q)
        if need and q.credits_remaining < need:
            raise exceeded_error(q, need)
    return q


async def require_tokens(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """FastAPI 依賴：放在會開始新 AI 工作的路由上（取代 current_user）。"""
    async with db.connection() as conn:
        await ensure_tokens(conn, user.id)
    return user


async def check_hard(user_id: UUID | None, purpose: str) -> None:
    """LLMClient 每次呼叫前檢查；背景工作（不是使用者直接觸發）也擋得住。"""
    if user_id is None or purpose in FINISHING_PURPOSES:
        return
    async with db.connection() as conn:
        q = await status(conn, user_id)
    if q and q.hard_exceeded:
        raise QuotaExceeded(f"user {user_id} over hard credit limit (balance {q.credits_remaining:.2f})")


async def record(conn: db.Connection, user_id: UUID, input_tokens: int | None, output_tokens: int | None,
                 cached_tokens: int | None = None, credits: float = 0) -> None:
    """記本月用量（統計），再從點數扣掉。"""
    if not (input_tokens or output_tokens or credits):
        return
    await conn.execute(
        """
        INSERT INTO user_token_usage (user_id, period_start, input_tokens, output_tokens, cached_tokens, credits_used, call_count)
        VALUES ($1, date_trunc('month', now())::date, $2, $3, $4, $5, 1)
        ON CONFLICT (user_id, period_start) DO UPDATE SET
          input_tokens  = user_token_usage.input_tokens  + EXCLUDED.input_tokens,
          output_tokens = user_token_usage.output_tokens + EXCLUDED.output_tokens,
          cached_tokens = user_token_usage.cached_tokens + EXCLUDED.cached_tokens,
          credits_used  = user_token_usage.credits_used  + EXCLUDED.credits_used,
          call_count    = user_token_usage.call_count + 1,
          updated_at    = now()
        """, user_id, input_tokens or 0, output_tokens or 0, cached_tokens or 0, _dec(credits, 4))
    if credits > 0:
        await spend(conn, user_id, credits)


async def _lock_user(conn: db.Connection, user_id: UUID):
    """鎖住使用者（同一個人的扣點與入帳排隊處理），回傳欠款與是不是不扣點的內部帳號。"""
    return await conn.fetchrow(
        """SELECT u.credit_debt, p.monthly_credits IS NULL AS unlimited
             FROM users u JOIN plans p ON p.code = CASE WHEN u.plan_expires_at <= now() THEN 'free' ELSE u.plan END
            WHERE u.id = $1 FOR UPDATE OF u""", user_id)


async def _take(conn: db.Connection, user_id: UUID, amount: Decimal) -> Decimal:
    """從還沒過期的點數扣，先扣最早到期的；回傳扣不到的部分。呼叫前要先鎖住使用者。"""
    left = amount
    for g in await conn.fetch(
            """SELECT id, remaining FROM credit_grants WHERE user_id = $1 AND remaining > 0 AND expires_at > now()
                ORDER BY expires_at, created_at FOR UPDATE""", user_id):
        if left <= 0:
            break
        t = min(left, g["remaining"])
        await conn.execute("UPDATE credit_grants SET remaining = remaining - $2 WHERE id = $1", g["id"], t)
        left -= t
    return left


async def spend(conn: db.Connection, user_id: UUID, credits: float) -> None:
    """扣點：不扣點的內部帳號略過；扣不到的部分記成欠款。"""
    u = await _lock_user(conn, user_id)
    if not u or u["unlimited"]:
        return
    left = await _take(conn, user_id, _dec(credits, 4))
    if left > 0:
        await conn.execute("UPDATE users SET credit_debt = credit_debt + $2 WHERE id = $1", user_id, left)


async def take_back(conn: db.Connection, user_id: UUID, credits: float) -> None:
    """管理者收回點數：餘額不夠就整筆不做。"""
    if not await _lock_user(conn, user_id):
        raise not_found("找不到這個使用者")
    amount = _dec(credits, 2)
    left = await _take(conn, user_id, amount)
    if left > 0:
        raise bad_request(f"點數只剩 {round(amount - left, 2):g} 點，不能收回這麼多", {"add_credits": "too_large"})


async def grant(conn: db.Connection, user_id: UUID, credits: float, source: str, *, order_id: UUID | None = None,
                created_by: UUID | None = None, note: str | None = None, days: int = VALID_DAYS) -> dict:
    """入帳一筆點數（從現在起算 days 天後過期）。有欠款先抵欠款。"""
    u = await _lock_user(conn, user_id)
    if not u:
        raise not_found("找不到這個使用者")
    amount = _dec(credits, 2)
    pay = min(u["credit_debt"], amount)
    if pay > 0:
        await conn.execute("UPDATE users SET credit_debt = credit_debt - $2 WHERE id = $1", user_id, pay)
    r = await conn.fetchrow(
        """INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, order_id, created_by, note)
           VALUES ($1, $2, $3, $4, now() + make_interval(days => $5), $6, $7, $8) RETURNING *""",
        user_id, source, amount, amount - pay, days, order_id, created_by, note)
    return grant_out(r)


def grant_out(r) -> dict:
    return {"id": str(r["id"]), "source": r["source"], "source_label": SOURCE_LABEL.get(r["source"], r["source"]),
            "credits": float(r["amount"]), "remaining": float(r["remaining"]), "expires_at": r["expires_at"],
            "expired": r["expires_at"] <= dt.datetime.now(dt.timezone.utc), "note": r["note"], "created_at": r["created_at"]}


async def grants(conn: db.Connection, user_id: UUID, limit: int = 50) -> list[dict]:
    rs = await conn.fetch("SELECT * FROM credit_grants WHERE user_id = $1 ORDER BY created_at DESC LIMIT $2", user_id, limit)
    return [grant_out(r) for r in rs]


async def has_purchased(conn: db.Connection, user_id: UUID) -> bool:
    return await conn.fetchval("SELECT EXISTS (SELECT 1 FROM credit_grants WHERE user_id = $1 AND source = ANY($2::text[]))",
                               user_id, list(PAID_SOURCES))


# ---------- 管理後台可以改的設定 ----------
SETTING_DEFAULTS = {"signup_credits": 30, "referral_invitee_credits": 30, "referral_inviter_credits": 30,
                    "referral_monthly_cap": 6, "referral_window_days": 90}


async def get_setting(conn: db.Connection, key: str):
    v = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", key)
    return SETTING_DEFAULTS.get(key) if v is None else v


async def put_setting(conn: db.Connection, key: str, value) -> None:
    await conn.execute(
        """INSERT INTO app_settings (key, value) VALUES ($1, $2)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", key, value)


async def signup_gift(conn: db.Connection, user_id: UUID) -> None:
    """新帳號建立時送點（管理後台可以改點數；0 = 不送）。"""
    n = float(await get_setting(conn, "signup_credits") or 0)
    if n > 0:
        await grant(conn, user_id, n, "signup", note="註冊贈點")


async def charge(conn: db.Connection, user_id: UUID, *, purpose: str, model: str, usd: float, session_id: UUID | None = None,
                 audio_seconds: float | None = None) -> None:
    """不是一次 API 呼叫、但要扣點的費用（例如 Live 面試結束時依通話秒數計費）：記一筆 llm_calls 並扣點。"""
    from app.modules.membership import pricing
    await conn.execute(
        """INSERT INTO llm_calls (user_id, session_id, purpose, provider, model, audio_seconds, cost_usd, latency_ms, status)
           VALUES ($1, $2, $3, 'openai', $4, $5, $6, 0, 'ok')""",
        user_id, session_id, purpose, model, audio_seconds, _dec(usd, 6))
    await record(conn, user_id, None, None, None, pricing.credits(usd))


def _dec(v: float, places: int) -> Decimal:
    return round(Decimal(str(v)), places)
