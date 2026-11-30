"""會員方案與點數額度（1 點 = 我們的 AI 成本 NT$1）。

每次 AI 呼叫依模型價格算出成本（pricing.py），換成點數累加到 user_token_usage.credits_used。
每月點數用完後改扣加購點數（users.bonus_credits，不會每月重置）。

兩層擋：
1. 軟上限（API 入口）：會開始新 AI 工作的 API（上傳履歷、新增職缺、出題、面試建議、職涯分析、開始面試）
   掛上 `Depends(require_tokens)`；剩餘點數 <= 0 就回 403 TOKEN_QUOTA_EXCEEDED，工作根本不會排進佇列。
   開始面試另外要求剩餘點數 >= 這場面試的預估成本（interviews.service.create）。
2. 硬上限（LLMClient）：每次呼叫 OpenAI 前檢查本月用量 >= 上限 × hard_limit_ratio（且沒有加購點數）就丟 QuotaExceeded。
   已經開始的面試（追問、轉錄、TTS、評分、報告）不在硬上限內，避免面試做到一半或報告出不來；
   軟上限與硬上限中間的空間就是給這些收尾工作用的。

用量在每次 AI 呼叫成功後寫入（與 llm_calls 同一個交易）。token 欄位保留做統計，不再拿來擋。
"""
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from fastapi import Depends

from app.core import db
from app.core.errors import AppError
from app.core.security import CurrentUser, current_user

# 面試開始後的收尾工作：只受軟上限（入口）控制，不受硬上限切斷
FINISHING_PURPOSES = frozenset({"avatar", "live_feedback", "followup", "stt_quick", "stt", "tts", "evaluate", "report", "realtime",
                                "live_brief", "live", "live_billing", "live_segment"})

_STATUS_SQL = """
WITH u AS (
  SELECT id, plan AS raw_plan, plan_expires_at, credit_limit_override, bonus_credits,
         CASE WHEN plan_expires_at IS NOT NULL AND plan_expires_at <= now() THEN 'free' ELSE plan END AS plan
    FROM users WHERE id = $1
)
SELECT u.plan, u.raw_plan, u.plan_expires_at, p.name AS plan_name,
       COALESCE(u.credit_limit_override, p.monthly_credits) AS credit_limit,
       u.credit_limit_override IS NOT NULL AS overridden, u.bonus_credits,
       p.monthly_interview_limit AS interview_limit, p.live_max_minutes, p.hard_limit_ratio,
       COALESCE(t.input_tokens, 0) AS input_tokens, COALESCE(t.output_tokens, 0) AS output_tokens,
       COALESCE(t.total_tokens, 0) AS tokens_used,
       COALESCE(t.credits_used, 0) AS credits_used, COALESCE(t.bonus_spent, 0) AS bonus_spent,
       date_trunc('month', now()) AS period_start,
       date_trunc('month', now()) + interval '1 month' AS resets_at
  FROM u JOIN plans p ON p.code = u.plan
  LEFT JOIN user_token_usage t ON t.user_id = u.id AND t.period_start = date_trunc('month', now())::date
"""


@dataclass(frozen=True)
class Quota:
    plan: str                    # 實際生效的方案（過期 → free）
    plan_name: str
    raw_plan: str                # users.plan 上記的方案
    plan_expires_at: object
    credit_limit: float | None   # 每月點數；None = 不限
    hard_limit: float | None
    credits_used: float          # 本月花掉的點數（含加購點數支付的部分）
    bonus_spent: float           # 本月由加購點數支付的部分
    bonus_credits: float         # 目前剩下的加購點數
    tokens_used: int
    input_tokens: int
    output_tokens: int
    interview_limit: int | None
    live_max_minutes: int | None  # None = 不限、0 = 不能用 Live
    overridden: bool
    period_start: object
    resets_at: object

    @property
    def monthly_used(self) -> float:
        """本月由每月點數支付的部分。"""
        return self.credits_used - self.bonus_spent

    @property
    def credits_remaining(self) -> float | None:
        if self.credit_limit is None:
            return None
        return max(0.0, self.credit_limit - self.monthly_used) + self.bonus_credits

    @property
    def soft_exceeded(self) -> bool:
        return self.credits_remaining is not None and self.credits_remaining <= 0

    @property
    def hard_exceeded(self) -> bool:
        return self.hard_limit is not None and self.bonus_credits <= 0 and self.monthly_used >= self.hard_limit

    def out(self) -> dict:
        r = lambda v: None if v is None else round(v, 2)     # noqa: E731
        return {"plan": self.plan, "plan_name": self.plan_name, "plan_expires_at": self.plan_expires_at,
                "period_start": self.period_start, "resets_at": self.resets_at,
                "credits_used": r(self.credits_used), "credits_limit": r(self.credit_limit),
                "credits_remaining": r(self.credits_remaining), "bonus_credits": r(self.bonus_credits),
                "live_max_minutes": self.live_max_minutes, "interviews_limit": self.interview_limit,
                "tokens_used": self.tokens_used}


class QuotaExceeded(Exception):
    """硬上限：LLMClient 丟出（app.ai.client 會包成 AIError 的子類別）。"""


async def status(conn: db.Connection, user_id: UUID) -> Quota | None:
    r = await conn.fetchrow(_STATUS_SQL, user_id)
    if not r:
        return None
    lim = None if r["credit_limit"] is None else float(r["credit_limit"])
    return Quota(plan=r["plan"], plan_name=r["plan_name"], raw_plan=r["raw_plan"], plan_expires_at=r["plan_expires_at"],
                 credit_limit=lim, hard_limit=None if lim is None else lim * float(r["hard_limit_ratio"]),
                 credits_used=float(r["credits_used"]), bonus_spent=float(r["bonus_spent"]),
                 bonus_credits=float(r["bonus_credits"]), tokens_used=r["tokens_used"],
                 input_tokens=r["input_tokens"], output_tokens=r["output_tokens"],
                 interview_limit=r["interview_limit"], live_max_minutes=r["live_max_minutes"], overridden=r["overridden"],
                 period_start=r["period_start"], resets_at=r["resets_at"])


def exceeded_error(q: Quota, need: float | None = None) -> AppError:
    msg = (f"這場面試預估要 {need:g} 點，你目前剩 {q.credits_remaining:g} 點" if need
           else "這個月的點數已經用完了，下個月 1 日會自動重置")
    return AppError(403, "TOKEN_QUOTA_EXCEEDED", msg,
                    {"plan": q.plan, "used": round(q.credits_used, 2), "limit": q.credit_limit,
                     "remaining": None if q.credits_remaining is None else round(q.credits_remaining, 2),
                     "need": need, "resets_at": q.resets_at.isoformat()})


async def ensure_tokens(conn: db.Connection, user_id: UUID, need: float = 0) -> Quota | None:
    """剩餘點數要 > 0；need > 0 時要 >= need（開始面試前用預估成本檢查）。"""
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
        raise QuotaExceeded(f"user {user_id} over hard credit limit ({q.monthly_used:.2f}/{q.hard_limit:.2f})")


async def record(conn: db.Connection, user_id: UUID, input_tokens: int | None, output_tokens: int | None,
                 cached_tokens: int | None = None, credits: float = 0) -> None:
    """累加本月用量。每月點數超出的部分先由加購點數支付（加購點數用完就停在 0，超出的算進硬上限的緩衝）。"""
    if not (input_tokens or output_tokens or credits):
        return
    row = await conn.fetchrow(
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
        RETURNING credits_used, bonus_spent
        """, user_id, input_tokens or 0, output_tokens or 0, cached_tokens or 0, _dec(credits, 4))
    if credits <= 0:
        return
    u = await conn.fetchrow(
        """SELECT u.bonus_credits, COALESCE(u.credit_limit_override, p.monthly_credits) AS lim
             FROM users u JOIN plans p ON p.code = CASE WHEN u.plan_expires_at <= now() THEN 'free' ELSE u.plan END
            WHERE u.id = $1 FOR UPDATE OF u""", user_id)
    if not u or u["lim"] is None or u["bonus_credits"] <= 0:
        return
    monthly_after = float(row["credits_used"]) - float(row["bonus_spent"])
    over = min(credits, monthly_after - float(u["lim"]))           # 這次呼叫超出每月點數的部分
    take = _dec(min(max(0.0, over), float(u["bonus_credits"])), 2)
    if take > 0:
        await conn.execute("UPDATE users SET bonus_credits = bonus_credits - $2 WHERE id = $1", user_id, take)
        await conn.execute(
            """UPDATE user_token_usage SET bonus_spent = bonus_spent + $2
                WHERE user_id = $1 AND period_start = date_trunc('month', now())::date""", user_id, take)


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
