"""/me：帳號、偏好、用量、上手狀態、未結束的面試；刪除紀錄與帳號。"""
import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator

from app.core import db, purge
from app.core.config import settings
from app.core.errors import AppError
from app.core.security import CurrentUser, current_user, verify_password
from app.core.types import Tag, no_angle_brackets
from app.modules.admin import console
from app.modules.auth import repository as auth_repo
from app.modules.auth.service import clear_cookie, user_out
from app.modules.interviews import service as interviews
from app.modules.membership import quota, wallet
from app.modules.reports import service as reports

router = APIRouter(prefix="/me", tags=["account"])
DEFAULT_PREFS = {"default_length": "quick", "default_persona": "real", "default_language": "zh", "default_voice_mode": "live", "voice_speed": 1.0,
                 "desired_roles": [], "desired_locations": []}


class Prefs(BaseModel):
    default_length: Literal["quick", "standard", "deep"] | None = None
    default_persona: Literal["warm", "real", "tough"] | None = None
    default_language: Literal["zh", "en", "mixed"] | None = None
    voice_speed: Literal[1.0, 1.15, 1.3] | None = None      # Ava 說話速度（前端播放速率；變速會有電子音，預設 1.0）
    desired_roles: list[Tag] | None = Field(default=None, max_length=10)
    desired_locations: list[Tag] | None = Field(default=None, max_length=10)


class MePatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=60)
    preferences: Prefs | None = None

    _name = field_validator("display_name")(no_angle_brackets)


class Confirm(BaseModel):
    confirm: str | None = None
    password: str | None = None


async def me_out(user_id: UUID, user: CurrentUser | None = None) -> dict:
    async with db.connection() as conn:
        u = await conn.fetchrow("SELECT * FROM users WHERE id = $1", user_id)
        if not u:
            raise AppError(401, "UNAUTHENTICATED", "請重新登入")
        used = await conn.fetchval(
            "SELECT count(*) FROM interview_sessions WHERE user_id = $1 AND created_at >= date_trunc('month', now())", user_id)
        pr = await conn.fetchrow(
            "SELECT id, filename, parse_status FROM resumes WHERE user_id = $1 AND is_primary AND deleted_at IS NULL", user_id)
        has_target = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM target_jobs WHERE user_id = $1 AND status = 'active')", user_id)
        has_done = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM interview_reports WHERE user_id = $1)", user_id)
        active = await interviews.active_summary(conn, user_id)
        q = await quota.status(conn, user_id)
        w = await wallet.summary(conn, user_id)
    prefs = {**DEFAULT_PREFS, **(u["preferences"] or {})}
    async with db.connection() as conn:
        providers = [r["provider"] for r in await conn.fetch("SELECT provider FROM oauth_identities WHERE user_id = $1", user_id)]
    return {"user": {**user_out(u), "has_password": u["password_hash"] is not None and settings.password_auth_enabled, "providers": providers},
            "preferences": prefs,
            "membership": {"plan": q.plan, "plan_name": q.plan_name, "plan_expires_at": q.plan_expires_at, "unlimited": q.unlimited,
                           "live_max_minutes": q.live_max_minutes} if q else None,
            "usage": {"period": dt.date.today().strftime("%Y-%m"), "interviews_used": used,
                      "credits_remaining": None if w["unlimited"] else w["available"],
                      "paid": w["paid"], "gift": w["gift"], "held": w["held"], "next_expiry": w["next_expiry"],
                      "live_max_minutes": q.live_max_minutes if q else None},
            "onboarding": {"has_resume": pr is not None, "has_target": has_target, "has_completed_interview": has_done},
            "primary_resume": {"id": str(pr["id"]), "filename": pr["filename"], "parse_status": pr["parse_status"]} if pr else None,
            "active_interview": active,
            "features": {"job_search": settings.feature_job_search, "payments": settings.payments_enabled},
            # 只有名單內、用 Google 登入的帳號會是 true（前端據此顯示「管理後台」）；後台 API 另外再檢查一次
            "admin_console": bool(user) and (await console.eligibility(user))["eligible"]}


@router.get("")
async def get_me(user: CurrentUser = Depends(current_user)):
    return await me_out(user.id, user)


@router.patch("")
async def patch_me(body: MePatch, user: CurrentUser = Depends(current_user)):
    async with db.transaction() as conn:
        if body.display_name:
            await conn.execute("UPDATE users SET display_name = $2 WHERE id = $1", user.id, body.display_name.strip())
        if body.preferences:
            cur = await conn.fetchval("SELECT preferences FROM users WHERE id = $1 FOR UPDATE", user.id) or {}
            cur.update(body.preferences.model_dump(exclude_none=True))
            await conn.execute("UPDATE users SET preferences = $2 WHERE id = $1", user.id, cur)
    return await me_out(user.id, user)


@router.delete("/interviews", status_code=202)
async def delete_interviews(body: Confirm, user: CurrentUser = Depends(current_user)):
    if body.confirm != "DELETE":
        raise AppError(400, "VALIDATION_ERROR", "請確認要刪除")
    n = await reports.delete_all(user.id)
    return {"deleted": n}


@router.delete("", status_code=202)
async def delete_me(body: Confirm, user: CurrentUser = Depends(current_user)):
    async with db.connection() as conn:
        u = await conn.fetchrow("SELECT * FROM users WHERE id = $1", user.id)
    if u["password_hash"] and settings.password_auth_enabled:
        if not await verify_password(u["password_hash"], body.password or ""):
            raise AppError(400, "VALIDATION_ERROR", "密碼不正確", {"fields": {"password": "密碼不正確"}})
    elif body.confirm != "DELETE":
        raise AppError(400, "VALIDATION_ERROR", "請確認要刪除")
    async with db.transaction() as conn:
        # 待刪檔案跟刪帳號同一個交易寫入：帳號刪掉了，檔案就一定會被刪（刪失敗由 worker 重試）
        keys = await purge.enqueue(conn, [r["k"] for r in await conn.fetch(
            """SELECT a.audio_key AS k FROM answer_attempts a JOIN interview_sessions s ON s.id = a.session_id
                WHERE s.user_id = $1 AND a.audio_key IS NOT NULL
               UNION ALL SELECT file_key FROM resumes WHERE user_id = $1
               UNION ALL SELECT object_key FROM upload_tickets WHERE user_id = $1""", user.id)])
        await auth_repo.revoke_all_for_user(conn, user.id)
        await conn.execute("DELETE FROM interview_sessions WHERE user_id = $1", user.id)
        await conn.execute("DELETE FROM users WHERE id = $1", user.id)
    await purge.flush(keys)
    resp = Response(status_code=202)
    clear_cookie(resp)
    return resp
