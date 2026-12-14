from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.core.security import CurrentUser, current_user
from app.modules.bank import service

router = APIRouter(prefix="/me/questions", tags=["bank"])


class AddIn(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=50)       # 每行一題；去掉空行後一次最多 20 題
    category: str = Field(default="自訂", max_length=20)


class ItemPatch(BaseModel):
    text: str | None = Field(default=None, max_length=500)
    category: str | None = Field(default=None, max_length=20)


class OrderIn(BaseModel):
    item_ids: list[UUID] = Field(max_length=service.MAX_ITEMS)


class AutoIn(BaseModel):
    on: bool


class ApplyIn(BaseModel):
    target_ids: list[UUID] | None = Field(default=None, max_length=200)     # 不給：套用到全部職缺


@router.get("")
async def list_(user: CurrentUser = Depends(current_user)):
    return await service.list_(user.id)


@router.post("", status_code=201)
async def add(body: AddIn, user: CurrentUser = Depends(current_user)):
    return await service.add(user.id, body.texts, body.category)


@router.put("/order")
async def reorder(body: OrderIn, user: CurrentUser = Depends(current_user)):
    return await service.reorder(user.id, body.item_ids)


@router.put("/auto-apply")
async def auto_apply(body: AutoIn, user: CurrentUser = Depends(current_user)):
    return await service.set_auto_apply(user.id, body.on)


@router.post("/apply")
async def apply(body: ApplyIn, user: CurrentUser = Depends(current_user)):
    return await service.apply(user.id, body.target_ids)


@router.patch("/{item_id}")
async def patch(item_id: UUID, body: ItemPatch, user: CurrentUser = Depends(current_user)):
    return await service.patch(user.id, item_id, body.text, body.category)


@router.delete("/{item_id}", status_code=204)
async def delete(item_id: UUID, user: CurrentUser = Depends(current_user)):
    await service.delete(user.id, item_id)
    return Response(status_code=204)
