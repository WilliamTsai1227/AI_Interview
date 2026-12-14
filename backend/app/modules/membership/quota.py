"""會員等級與用量統計。點數的入帳、扣點見 membership.wallet，功能價格見 membership.rates。

等級（users.plan）：free 免費會員（Live 有長度上限）、pro 付費會員（買過點數）、unlimited 內部帳號（plans.monthly_credits IS NULL：不扣點）。
等級可以設到期日（plan_expires_at），到期後當成 free。

每月用量（user_token_usage）只做統計：每次 AI 呼叫成功後寫入（與 llm_calls 同一個交易），不扣點。
"""
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.core import db

_STATUS_SQL = """
WITH u AS (
  SELECT id, plan AS raw_plan, plan_expires_at,
         CASE WHEN plan_expires_at IS NOT NULL AND plan_expires_at <= now() THEN 'free' ELSE plan END AS plan
    FROM users WHERE id = $1
)
SELECT u.plan, u.raw_plan, u.plan_expires_at, p.name AS plan_name, p.monthly_credits IS NULL AS unlimited, p.live_max_minutes,
       (SELECT COALESCE(sum(remaining), 0) FROM credit_grants
         WHERE user_id = $1 AND remaining > 0 AND (expires_at IS NULL OR expires_at > now())) AS available,
       COALESCE(t.input_tokens, 0) AS input_tokens, COALESCE(t.output_tokens, 0) AS output_tokens,
       COALESCE(t.total_tokens, 0) AS tokens_used, COALESCE(t.credits_used, 0) AS cost_credits
  FROM u JOIN plans p ON p.code = u.plan
  LEFT JOIN user_token_usage t ON t.user_id = u.id AND t.period_start = date_trunc('month', now())::date
"""


@dataclass(frozen=True)
class Quota:
    plan: str                    # 實際生效的等級（到期 → free）
    plan_name: str
    raw_plan: str                # users.plan 上記的等級
    plan_expires_at: object
    unlimited: bool              # 內部帳號：不扣點
    available: int               # 可用點數（不含預扣中的）
    cost_credits: float          # 本月 AI 成本換算的點數（統計用，不是扣掉的點數）
    tokens_used: int
    input_tokens: int
    output_tokens: int
    live_max_minutes: int | None  # None = 不限、0 = 不能用 Live

    @property
    def credits_remaining(self) -> int | None:
        return None if self.unlimited else self.available


async def status(conn: db.Connection, user_id: UUID) -> Quota | None:
    r = await conn.fetchrow(_STATUS_SQL, user_id)
    if not r:
        return None
    return Quota(plan=r["plan"], plan_name=r["plan_name"], raw_plan=r["raw_plan"], plan_expires_at=r["plan_expires_at"],
                 unlimited=r["unlimited"], available=int(r["available"]), cost_credits=float(r["cost_credits"]),
                 tokens_used=r["tokens_used"], input_tokens=r["input_tokens"], output_tokens=r["output_tokens"],
                 live_max_minutes=r["live_max_minutes"])


async def record(conn: db.Connection, user_id: UUID, input_tokens: int | None, output_tokens: int | None,
                 cached_tokens: int | None = None, credits: float = 0) -> None:
    """記本月用量（統計）：token 數與 AI 成本換算的點數。不扣點。"""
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
        """, user_id, input_tokens or 0, output_tokens or 0, cached_tokens or 0, round(Decimal(str(credits)), 4))


async def cost(conn: db.Connection, user_id: UUID, *, purpose: str, model: str, usd: float, session_id: UUID | None = None,
               audio_seconds: float | None = None) -> None:
    """不是一次 API 呼叫、但有 AI 成本的費用（例如 Live 依通話秒數）：記一筆 llm_calls 與本月用量（只記成本，不扣點）。"""
    from app.modules.membership import pricing
    await conn.execute(
        """INSERT INTO llm_calls (user_id, session_id, purpose, provider, model, audio_seconds, cost_usd, latency_ms, status)
           VALUES ($1, $2, $3, 'openai', $4, $5, $6, 0, 'ok')""",
        user_id, session_id, purpose, model, audio_seconds, round(Decimal(str(usd)), 6))
    await record(conn, user_id, None, None, None, pricing.credits(usd))


# ---------- 管理後台可以改的設定 ----------
SETTING_DEFAULTS = {"signup_credits": 40, "referral_invitee_credits": 30, "referral_inviter_credits": 30,
                    "referral_monthly_cap": 6, "referral_window_days": 90}


async def get_setting(conn: db.Connection, key: str):
    v = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", key)
    return SETTING_DEFAULTS.get(key) if v is None else v


async def put_setting(conn: db.Connection, key: str, value) -> None:
    await conn.execute(
        """INSERT INTO app_settings (key, value) VALUES ($1, $2)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", key, value)


async def welcome_gift(conn: db.Connection, user_id: UUID) -> int:
    """Email 驗證過（Google 登入）後送一次註冊贈點；同一個帳號只送一次（credit_grants 的唯一索引擋重複）。回傳送了幾點。"""
    from app.modules.membership import wallet
    n = int(await get_setting(conn, "signup_credits") or 0)
    if n <= 0:
        return 0
    g = await wallet.grant(conn, user_id, n, "signup")
    if not g:
        return 0
    await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'credits.welcome_granted', $2)",
                       user_id, {"points": n})
    return n
