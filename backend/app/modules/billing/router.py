"""付款 API：商品列表、建立訂單、查訂單，以及藍新的背景通知與付款後導回。"""
from typing import Literal
from urllib.parse import quote

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from app.core.security import CurrentUser, current_user
from app.modules.billing import newebpay, service

log = structlog.get_logger()
router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutIn(BaseModel):
    product: Literal["plus_month", "plus_year", "pro_month", "pro_year", "credits_80"]


@router.get("/products")
async def products():
    """不用登入：訪客也能看價格。enabled=false 時前端只顯示價格、不能購買。"""
    return await service.products()


@router.post("/checkout")
async def checkout(body: CheckoutIn, user: CurrentUser = Depends(current_user)):
    """建立訂單，回傳要 POST 到藍新付款頁的網址與欄位（前端組表單送出）。"""
    return await service.checkout(user.id, body.product)


@router.get("/orders")
async def orders(user: CurrentUser = Depends(current_user)):
    return await service.list_orders(user.id)


@router.get("/orders/{order_no}")
async def order(order_no: str, user: CurrentUser = Depends(current_user)):
    return await service.get_order(user.id, order_no[:40])


async def _form(request: Request) -> dict:
    return {k: str(v) for k, v in (await request.form()).items()}


@router.post("/newebpay/notify", include_in_schema=False)
async def newebpay_notify(request: Request):
    """藍新背景通知（伺服器對伺服器）。驗章失敗回 400；成功回 200，藍新就不會重送。"""
    try:
        await service.handle_callback(await _form(request), "notify")
    except newebpay.SignatureError as e:
        log.warning("payment_notify_rejected", error=str(e))
        return PlainTextResponse("invalid", status_code=400)
    return PlainTextResponse("OK")


@router.post("/newebpay/return", include_in_schema=False)
async def newebpay_return(request: Request):
    """付款後藍新把使用者的瀏覽器 POST 回來：驗章後一樣處理訂單（背景通知可能比較晚到），再導回 app 顯示結果。"""
    order_no = None
    try:
        order_no = await service.handle_callback(await _form(request), "return")
    except newebpay.SignatureError as e:
        log.warning("payment_return_rejected", error=str(e))
    return RedirectResponse(f"/?payment={quote(order_no or 'unknown')}#new", status_code=303)
