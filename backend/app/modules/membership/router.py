"""點數錢包：餘額、異動紀錄、功能價目表。買點數見 billing。"""
from fastapi import APIRouter, Depends, Query

from app.core import db
from app.core.config import settings
from app.core.security import CurrentUser, current_user
from app.modules.membership import quota, rates, wallet

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.get("")
async def get_wallet(opened: bool = False, user: CurrentUser = Depends(current_user)):
    """可用點數（購買／贈送分開）、預扣中、最早到期的贈送點數、註冊贈點拿過沒。opened=true：打開錢包（記一筆事件）。"""
    async with db.connection() as conn:
        w = await wallet.summary(conn, user.id)
        q = await quota.status(conn, user.id)
        welcome = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM credit_grants WHERE user_id = $1 AND source = 'signup')", user.id)
        if opened:
            await conn.execute("INSERT INTO app_events (user_id, event_name, properties) VALUES ($1, 'wallet.opened', $2)",
                               user.id, {"available": w["available"]})
    return w | {"plan": q.plan if q else None, "plan_name": q.plan_name if q else None,
                "live_max_minutes": q.live_max_minutes if q else None, "welcome_granted": welcome,
                "purchase_enabled": settings.payments_enabled}


@router.get("/rates")
async def get_rates():
    """功能價目表（扣點說明）：不用登入也看得到。"""
    async with db.connection() as conn:
        return rates.public(await rates.get(conn))


@router.get("/transactions")
async def get_transactions(before: int | None = Query(default=None, ge=1), limit: int = Query(default=20, ge=1, le=100),
                           user: CurrentUser = Depends(current_user)):
    async with db.transaction() as conn:
        return await wallet.transactions(conn, user.id, before, limit)
