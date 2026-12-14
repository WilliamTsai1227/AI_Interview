"""邀請朋友與兌換碼：我的邀請碼、填邀請碼或活動碼。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.security import CurrentUser, current_user
from app.modules.invites import service

router = APIRouter(prefix="/me", tags=["invites"])


class RedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=60)


@router.get("/invite")
async def invite(user: CurrentUser = Depends(current_user)):
    return await service.info(user.id)


@router.post("/redeem")
async def redeem(body: RedeemIn, user: CurrentUser = Depends(current_user)):
    """填邀請碼或活動碼：成功回 {kind, credits, message}。"""
    return await service.redeem(user.id, body.code)
