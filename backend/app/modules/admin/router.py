"""管理後台：匯入平台職缺（合作夥伴／ATS 公開 API）、待審清單、審核、ETL 執行紀錄（api.md §13）；會員等級與點數。

所有 API 都要通過後台三關（名單內 Email＋Google 登入＋後台帳密），見 console.py。
"""
import datetime as dt
import re
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, HttpUrl

from app.core import db
from app.core.config import settings
from app.core.errors import AppError, bad_request, not_found
from app.core.security import CurrentUser
from app.modules.admin.console import console_admin
from app.modules.billing.catalog import PRODUCTS
from app.modules.invites import service as invites
from app.modules.jobs.service import search_text
from app.modules.membership import quota, rates, wallet

router = APIRouter(prefix="/admin", tags=["admin"])


def norm_url(u: str) -> str:
    p = urlsplit(u)
    q = "&".join(x for x in p.query.split("&") if x and not re.match(r"(utm_|ref=|source=|fbclid|gclid)", x))
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), q, ""))


class ImportJob(BaseModel):
    company_name: str = Field(max_length=120)
    title: str = Field(max_length=120)
    location_text: str | None = None
    city: str | None = None
    summary: str | None = Field(default=None, max_length=600)
    duties: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source_site: str = Field(max_length=40)
    source_url: HttpUrl
    external_ref: str | None = Field(default=None, max_length=200)
    posted_at: dt.datetime | None = None
    work_mode: Literal["onsite", "hybrid", "remote"] | None = None
    employment_type: str | None = None
    salary_text: str | None = None
    is_foreign: bool = False
    work_language: Literal["zh", "en"] | None = None
    category_code: str | None = None
    seniority: Literal["junior", "mid", "senior", "lead"] | None = None


class ReviewIn(BaseModel):
    review_status: Literal["published", "rejected", "closed"]
    category_code: str | None = None
    seniority: Literal["junior", "mid", "senior", "lead"] | None = None
    note: str | None = None


@router.post("/jobs/import")
async def import_jobs(items: list[ImportJob], _: CurrentUser = Depends(console_admin)):
    inserted = updated = 0
    async with db.transaction() as conn:
        for j in items:
            cat = await conn.fetchval("SELECT id FROM job_categories WHERE code = $1", j.category_code) if j.category_code else None
            url = str(j.source_url)
            ref = j.external_ref or norm_url(url)
            r = await conn.fetchrow(
                """
                INSERT INTO job_posts (source, external_ref, company_name, title, city, location_text, summary, duties, requirements,
                       tags, source_site, source_url, source_url_norm, posted_at, work_mode, employment_type, salary_text,
                       is_foreign, work_language, category_id, seniority, fetched_at, last_verified_at, search_text, review_status)
                VALUES ('catalog',$1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20, now(), now(), $21, 'published')
                ON CONFLICT (source_site, external_ref) WHERE external_ref IS NOT NULL DO UPDATE SET
                       company_name = EXCLUDED.company_name, title = EXCLUDED.title, city = EXCLUDED.city,
                       location_text = EXCLUDED.location_text, summary = EXCLUDED.summary, duties = EXCLUDED.duties,
                       requirements = EXCLUDED.requirements, tags = EXCLUDED.tags, source_url = EXCLUDED.source_url,
                       work_mode = EXCLUDED.work_mode, salary_text = EXCLUDED.salary_text, category_id = EXCLUDED.category_id,
                       seniority = EXCLUDED.seniority, last_verified_at = now(), search_text = EXCLUDED.search_text, status = 'active'
                RETURNING (xmax = 0) AS inserted
                """, ref, j.company_name, j.title, j.city, j.location_text, j.summary, j.duties, j.requirements, j.tags,
                j.source_site, url, norm_url(url), j.posted_at, j.work_mode, j.employment_type, j.salary_text, j.is_foreign,
                j.work_language, cat, j.seniority, search_text(j.company_name, j.title, j.tags))
            inserted += r["inserted"]
            updated += not r["inserted"]
    return {"inserted": inserted, "updated": updated}


@router.get("/jobs/review-queue")
async def review_queue(_: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        rs = await conn.fetch(
            """SELECT j.id, j.title, j.company_name, j.source_url, c.code, j.ai_confidence, j.review_reasons, j.fetched_at
                 FROM job_posts j LEFT JOIN job_categories c ON c.id = j.category_id
                WHERE j.review_status = 'pending_review' ORDER BY j.fetched_at LIMIT 100""")
    return {"items": [{"id": str(r["id"]), "title": r["title"], "company_name": r["company_name"], "source_url": r["source_url"],
                       "category": {"code": r["code"]}, "ai_confidence": float(r["ai_confidence"]) if r["ai_confidence"] is not None else None,
                       "review_reasons": r["review_reasons"], "fetched_at": r["fetched_at"]} for r in rs], "next_cursor": None}


@router.patch("/jobs/{job_id}/review")
async def review(job_id: str, body: ReviewIn, _: CurrentUser = Depends(console_admin)):
    async with db.transaction() as conn:
        cat = await conn.fetchval("SELECT id FROM job_categories WHERE code = $1", body.category_code) if body.category_code else None
        status = "closed" if body.review_status == "closed" else "active"
        rs = "published" if body.review_status == "closed" else body.review_status
        r = await conn.fetchval(
            """UPDATE job_posts SET review_status = $2, status = $3, category_id = COALESCE($4, category_id),
                      seniority = COALESCE($5, seniority) WHERE id = $1::uuid AND source = 'catalog' RETURNING id""",
            job_id, rs, status, cat, body.seniority)
    if not r:
        raise not_found()
    return {"id": job_id, "review_status": rs, "status": status}


@router.get("/job-ingest-runs")
async def ingest_runs(_: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        rs = await conn.fetch("SELECT * FROM job_ingest_runs ORDER BY started_at DESC LIMIT 50")
    return {"items": [dict(r) | {"id": str(r["id"])} for r in rs]}


# ---------- 會員等級與點數（購買制） ----------
class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    live_max_minutes: int | None = Field(default=None, ge=0, le=600)          # Live 最長分鐘；None = 不限、0 = 不能用


class CreditSettingsIn(BaseModel):
    signup_credits: int | None = Field(default=None, ge=0, le=10_000)            # 註冊贈點；0 = 不送
    referral_invitee_credits: int | None = Field(default=None, ge=0, le=10_000)  # 被邀請的人完成第一場面試時拿幾點
    referral_inviter_credits: int | None = Field(default=None, ge=0, le=10_000)  # 邀請人拿幾點
    referral_monthly_cap: int | None = Field(default=None, ge=0, le=1000)          # 邀請人每月最多拿幾次
    referral_window_days: int | None = Field(default=None, ge=1, le=3650)          # 註冊後幾天內可以填邀請碼


class CreditRatesIn(BaseModel):
    rates: dict[str, float] = Field(max_length=50)       # 功能代碼 → 點數（membership.rates.DEFAULTS 的 key）


class PromoIn(BaseModel):
    code: str = Field(min_length=3, max_length=32)
    credits: int = Field(gt=0, le=10_000)
    max_uses: int | None = Field(default=None, gt=0, le=1_000_000)   # None = 不限次數
    expires_at: dt.datetime | None = None
    note: str | None = Field(default=None, max_length=300)


class PromoPatch(BaseModel):
    credits: int | None = Field(default=None, gt=0, le=10_000)
    max_uses: int | None = Field(default=None, gt=0, le=1_000_000)
    expires_at: dt.datetime | None = None
    is_active: bool | None = None
    note: str | None = Field(default=None, max_length=300)


class MembershipIn(BaseModel):
    plan: str | None = Field(default=None, max_length=40)
    plan_expires_at: dt.datetime | None = None
    add_credits: int | None = Field(default=None, gt=-100_000, le=100_000)  # 補發（正數，一年後過期）或收回（負數，先收會過期的）
    reason: str | None = Field(default=None, max_length=300)


def _f(v) -> float | None:
    return None if v is None else float(v)


async def _member_out(conn, user_id: UUID) -> dict:
    qt = await quota.status(conn, user_id)
    if not qt:
        raise not_found("找不到這個使用者")
    w = await wallet.summary(conn, user_id)
    return {"plan": qt.plan, "plan_name": qt.plan_name, "raw_plan": qt.raw_plan, "plan_expires_at": qt.plan_expires_at,
            "unlimited": qt.unlimited, "live_max_minutes": qt.live_max_minutes, "cost_credits": round(qt.cost_credits, 2),
            "credits_remaining": None if qt.unlimited else w["available"], "paid": w["paid"], "gift": w["gift"], "held": w["held"],
            "next_expiry": w["next_expiry"]}


def _plan_out(r) -> dict:
    return {"code": r["code"], "name": r["name"], "unlimited": r["monthly_credits"] is None,
            "live_max_minutes": r["live_max_minutes"], "is_active": r["is_active"], "sort_order": r["sort_order"]}


@router.get("/plans")
async def list_plans(_: CurrentUser = Depends(console_admin)):
    """會員等級：free 免費會員、pro 付費會員（買過點數）、unlimited 內部帳號（不扣點）。"""
    async with db.connection() as conn:
        rs = await conn.fetch(
            """SELECT p.*, (SELECT count(*) FROM users u WHERE u.plan = p.code AND u.status <> 'deleted') AS members
                 FROM plans p ORDER BY sort_order, code""")
    return {"items": [_plan_out(r) | {"members": r["members"]} for r in rs]}


@router.put("/plans/{code}")
async def put_plan(code: str, body: PlanIn, _: CurrentUser = Depends(console_admin)):
    """只能改既有等級的名稱與 Live 上限（點數是購買制，等級不再帶點數）。"""
    async with db.transaction() as conn:
        r = await conn.fetchrow("UPDATE plans SET name = $2, live_max_minutes = $3 WHERE code = $1 RETURNING *",
                                code, body.name, body.live_max_minutes)
    if not r:
        raise not_found("沒有這個等級")
    return _plan_out(r)


_SETTING_KEYS = ("signup_credits",) + invites.SETTING_KEYS


async def _credit_settings(conn) -> dict:
    return {k: int(await quota.get_setting(conn, k) or 0) for k in _SETTING_KEYS} | {"gift_valid_days": wallet.GIFT_DAYS}


@router.get("/credit-settings")
async def get_credit_settings(_: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        return await _credit_settings(conn)


@router.put("/credit-settings")
async def put_credit_settings(body: CreditSettingsIn, _: CurrentUser = Depends(console_admin)):
    """註冊贈點、邀請獎勵：只改有送出的欄位；之後註冊或填碼的人才會用新的設定。"""
    async with db.transaction() as conn:
        for k in body.model_fields_set:
            v = getattr(body, k)
            if v is not None:
                await quota.put_setting(conn, k, v)
        return await _credit_settings(conn)


@router.get("/credit-rates")
async def get_credit_rates(_: CurrentUser = Depends(console_admin)):
    """功能價格（點數）：目前生效的價格與預設值。"""
    async with db.connection() as conn:
        return {"rates": await rates.get(conn), "defaults": rates.DEFAULTS}


@router.put("/credit-rates")
async def put_credit_rates(body: CreditRatesIn, _: CurrentUser = Depends(console_admin)):
    """改功能價格：只改有送出的項目；之後開始的功能用新價格，已經開始的照原本的價格結算。"""
    bad = [k for k, v in body.rates.items() if k not in rates.DEFAULTS or v < 0 or v > 1000]
    if bad:
        raise bad_request("價格項目不對或超出範圍（0–1000）", {k: "invalid" for k in bad})
    async with db.transaction() as conn:
        return {"rates": await rates.put(conn, body.rates), "defaults": rates.DEFAULTS}


# ---------- 活動碼 ----------
def _promo_out(r) -> dict:
    return {"id": str(r["id"]), "code": r["code"], "credits": r["credits"], "max_uses": r["max_uses"],
            "used_count": r["used_count"], "expires_at": r["expires_at"], "is_active": r["is_active"], "note": r["note"],
            "created_at": r["created_at"]}


@router.get("/promo-codes")
async def list_promo_codes(_: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        rs = await conn.fetch("SELECT * FROM promo_codes ORDER BY created_at DESC LIMIT 200")
    return {"items": [_promo_out(r) for r in rs]}


@router.post("/promo-codes", status_code=201)
async def create_promo_code(body: PromoIn, admin: CurrentUser = Depends(console_admin)):
    code = invites.normalize(body.code)
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        raise bad_request("活動碼只能用英文字母、數字、- 與 _，長度 3 到 32", {"code": "pattern"})
    async with db.transaction() as conn:
        if await conn.fetchval("SELECT 1 FROM promo_codes WHERE code = $1", code) or \
                await conn.fetchval("SELECT 1 FROM users WHERE invite_code = $1", code):
            raise AppError(409, "CODE_TAKEN", "這個碼已經有人用了，請換一個")
        r = await conn.fetchrow(
            """INSERT INTO promo_codes (code, credits, max_uses, expires_at, note, created_by)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING *""",
            code, body.credits, body.max_uses, body.expires_at, body.note, admin.id)
    return _promo_out(r)


@router.patch("/promo-codes/{promo_id}")
async def update_promo_code(promo_id: UUID, body: PromoPatch, _: CurrentUser = Depends(console_admin)):
    """改點數、次數上限、到期日、停用／啟用、備註。只改有送出的欄位；max_uses、expires_at 送 null 代表不限。"""
    sent = body.model_fields_set
    if not sent:
        raise bad_request("沒有要變更的欄位")
    cols = {"credits": body.credits,
            "max_uses": body.max_uses, "expires_at": body.expires_at, "is_active": body.is_active, "note": body.note}
    sets, args = [], [promo_id]
    for k in ("credits", "max_uses", "expires_at", "is_active", "note"):
        if k in sent and (cols[k] is not None or k in ("max_uses", "expires_at", "note")):
            args.append(cols[k])
            sets.append(f"{k} = ${len(args)}")
    if not sets:
        raise bad_request("沒有要變更的欄位")
    async with db.transaction() as conn:
        r = await conn.fetchrow(f"UPDATE promo_codes SET {', '.join(sets)} WHERE id = $1 RETURNING *", *args)
    if not r:
        raise not_found("找不到這個活動碼")
    return _promo_out(r)


@router.get("/promo-codes/{promo_id}/redemptions")
async def promo_redemptions(promo_id: UUID, _: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        rs = await conn.fetch(
            """SELECT r.created_at, r.credits, u.id AS user_id, u.email, u.display_name
                 FROM code_redemptions r LEFT JOIN users u ON u.id = r.user_id
                WHERE r.promo_id = $1 ORDER BY r.created_at DESC LIMIT 500""", promo_id)
    return {"items": [dict(r) | {"user_id": str(r["user_id"]) if r["user_id"] else None} for r in rs]}


# ---------- 點數包（價格） ----------
class CreditPackIn(BaseModel):
    price_twd: int = Field(gt=0, le=100_000)


@router.get("/credit-packs")
async def list_credit_packs(_: CurrentUser = Depends(console_admin)):
    async with db.connection() as conn:
        prices = {r["code"]: r["price_twd"] for r in await conn.fetch("SELECT code, price_twd FROM credit_packs")}
    return {"items": [{"code": p.code, "name": p.name, "credits": p.credits, "bonus": p.bonus,
                       "price_twd": prices.get(p.code, p.price_twd)} for p in PRODUCTS.values()]}


@router.put("/credit-packs/{code}")
async def put_credit_pack(code: str, body: CreditPackIn, _: CurrentUser = Depends(console_admin)):
    """改點數包的價格：之後建立的訂單用新價格；已建立的訂單照原本金額核對。"""
    p = PRODUCTS.get(code)
    if not p:
        raise not_found("沒有這個點數包")
    async with db.transaction() as conn:
        await conn.execute(
            """INSERT INTO credit_packs (code, price_twd) VALUES ($1, $2)
               ON CONFLICT (code) DO UPDATE SET price_twd = EXCLUDED.price_twd""", code, body.price_twd)
    return {"code": code, "name": p.name, "credits": p.credits, "bonus": p.bonus, "price_twd": body.price_twd}


_BALANCE = """(SELECT COALESCE(sum(g.remaining), 0) FROM credit_grants g
                WHERE g.user_id = u.id AND g.remaining > 0 AND (g.expires_at IS NULL OR g.expires_at > now()))"""


@router.get("/users")
async def list_users(q: str | None = None, plan: str | None = None, over_quota: bool = False, limit: int = 50,
                     _: CurrentUser = Depends(console_admin)):
    """會員清單＋剩餘點數與本月用量。over_quota=true 只列出點數用完的人（不含不扣點的內部帳號）。"""
    async with db.connection() as conn:
        rs = await conn.fetch(
            f"""
            SELECT * FROM (
              SELECT u.id, u.email, u.display_name, u.plan, u.status, u.plan_expires_at, u.created_at, u.last_login_at,
                     p.monthly_credits IS NULL AS unlimited, ({_BALANCE})::int AS balance,
                     COALESCE(t.credits_used, 0)::float AS credits_used, COALESCE(t.total_tokens, 0) AS tokens_used,
                     COALESCE(t.call_count, 0) AS calls
                FROM users u
                JOIN plans p ON p.code = CASE WHEN u.plan_expires_at <= now() THEN 'free' ELSE u.plan END
                LEFT JOIN user_token_usage t ON t.user_id = u.id AND t.period_start = date_trunc('month', now())::date
               WHERE u.status <> 'deleted'
                 AND ($1::text IS NULL OR u.email ILIKE '%' || $1 || '%' OR u.display_name ILIKE '%' || $1 || '%')
                 AND ($2::text IS NULL OR u.plan = $2)
            ) x
             WHERE NOT $3 OR (NOT x.unlimited AND x.balance <= 0)
             ORDER BY credits_used DESC, created_at DESC
             LIMIT $4
            """, q, plan, over_quota, max(1, min(limit, 200)))
    return {"items": [dict(r) | {"id": str(r["id"])} for r in rs]}


@router.get("/users/{user_id}/usage")
async def user_usage(user_id: UUID, months: int = 6, _: CurrentUser = Depends(console_admin)):
    """單一會員：目前點數、點數批次（每一筆入帳與到期日）、異動紀錄、近幾個月 AI 成本、本月各功能成本、付款與等級異動紀錄。"""
    async with db.transaction() as conn:
        member = await _member_out(conn, user_id)
        history = await conn.fetch(
            """SELECT period_start, input_tokens, output_tokens, cached_tokens, total_tokens, call_count,
                      credits_used::float AS credits_used
                 FROM user_token_usage WHERE user_id = $1 ORDER BY period_start DESC LIMIT $2""",
            user_id, max(1, min(months, 24)))
        by_purpose = await conn.fetch(
            """SELECT purpose, count(*) AS calls, COALESCE(sum(input_tokens), 0) AS input_tokens,
                      COALESCE(sum(output_tokens), 0) AS output_tokens,
                      round(COALESCE(sum(cost_usd), 0) * $2, 2)::float AS credits
                 FROM llm_calls WHERE user_id = $1 AND status = 'ok' AND created_at >= date_trunc('month', now())
                GROUP BY purpose ORDER BY sum(COALESCE(cost_usd, 0)) DESC, count(*) DESC""", user_id, settings.twd_per_usd)
        grants = await wallet.grants(conn, user_id)
        txs = await wallet.transactions(conn, user_id, limit=30)
        changes = await conn.fetch(
            "SELECT * FROM user_plan_changes WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20", user_id)
        payments = await conn.fetch(
            """SELECT order_no, product, amount_twd, status, paid_at, plan_expires_at, failure_message, provider_trade_no, created_at
                 FROM payment_orders WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20""", user_id)
    return {"membership": member,
            "grants": grants, "transactions": txs["items"],
            "history": [dict(r) for r in history],
            "this_month_by_purpose": [dict(r) for r in by_purpose],
            "payments": [dict(r) for r in payments],
            "plan_changes": [dict(r) | {"id": str(r["id"]), "user_id": str(r["user_id"]),
                                        "changed_by": str(r["changed_by"]) if r["changed_by"] else None,
                                        "credits_added": _f(r["bonus_credits_added"])} for r in changes]}


@router.patch("/users/{user_id}/membership")
async def set_membership(user_id: UUID, body: MembershipIn, admin: CurrentUser = Depends(console_admin)):
    """改等級／到期日、補發或收回點數。只會改有送出的欄位；plan_expires_at 送 null 代表不到期。"""
    sent = body.model_fields_set
    if not sent - {"reason"}:
        raise bad_request("沒有要變更的欄位")
    async with db.transaction() as conn:
        u = await conn.fetchrow("SELECT plan, plan_expires_at FROM users WHERE id = $1 FOR UPDATE", user_id)
        if not u:
            raise not_found("找不到這個使用者")
        plan = body.plan if "plan" in sent and body.plan else u["plan"]
        if plan != u["plan"] and not await conn.fetchval("SELECT 1 FROM plans WHERE code = $1 AND is_active", plan):
            raise bad_request("沒有這個等級或等級已停用", {"plan": "invalid"})
        expires = body.plan_expires_at if "plan_expires_at" in sent else u["plan_expires_at"]
        add = body.add_credits or None
        if add and add > 0:
            await wallet.grant(conn, user_id, add, "admin", created_by=admin.id, note=body.reason or "客服補發")
        elif add and add < 0:
            await wallet.take_back(conn, user_id, -add, created_by=admin.id, note=body.reason)
        await conn.execute("UPDATE users SET plan = $2, plan_expires_at = $3 WHERE id = $1", user_id, plan, expires)
        await conn.execute(
            """INSERT INTO user_plan_changes (user_id, from_plan, to_plan, bonus_credits_added, plan_expires_at, changed_by, reason)
               VALUES ($1,$2,$3,$4,$5,$6,$7)""",
            user_id, u["plan"], plan, None if add is None else Decimal(add), expires, admin.id, body.reason)
        return await _member_out(conn, user_id)
