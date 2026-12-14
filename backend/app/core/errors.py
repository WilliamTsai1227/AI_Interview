"""統一錯誤格式（api.md §1.3）：{"error": {code, message, details, request_id}}。"""
import logging
from typing import Any

import asyncpg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.details = details or {}
        self.headers = headers or {}
        self.event: tuple | None = None       # (user_id, 事件名稱)：回應時順便記一筆 app_events（例如點數不夠）


def not_found(message: str = "找不到這個項目") -> AppError:
    return AppError(404, "NOT_FOUND", message)


def state_conflict(current_version: int | None = None, message: str = "面試狀態已變更，請重新取得目前狀態") -> AppError:
    return AppError(409, "STATE_CONFLICT", message, {"current_version": current_version} if current_version is not None else {})


def bad_request(message: str, fields: dict[str, str] | None = None) -> AppError:
    return AppError(400, "VALIDATION_ERROR", message, {"fields": fields or {}})


def _body(request: Request, code: str, message: str, details: Any = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {},
                      "request_id": getattr(request.state, "request_id", None)}}


async def _log_event(request: Request, exc: AppError) -> None:
    """錯誤當下的交易已經回滾，另外開一條連線記事件；記不成功也不影響回應。"""
    from app.core import db
    user_id, name = exc.event
    try:
        async with db.connection() as conn:
            await conn.execute(
                "INSERT INTO app_events (user_id, event_name, request_id, properties) VALUES ($1, $2, $3, $4)",
                user_id, name, getattr(request.state, "request_id", None), exc.details)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("記錄事件 %s 失敗", name, exc_info=True)


def install(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        if exc.event:
            await _log_event(request, exc)
        return JSONResponse(_body(request, exc.code, exc.message, exc.details), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errs = exc.errors()
        fields = {".".join(str(p) for p in e["loc"][1:]) or "body": e["msg"].removeprefix("Value error, ") for e in errs}
        # 自訂驗證（ValueError）的訊息是寫給使用者看的中文，直接顯示；其他（型別、長度）用通用訊息
        own = [e["msg"].removeprefix("Value error, ") for e in errs if e.get("type") == "value_error"]
        return JSONResponse(_body(request, "VALIDATION_ERROR", own[0] if own else "有欄位格式不正確", {"fields": fields}),
                            status_code=400)

    @app.exception_handler(asyncpg.CharacterNotInRepertoireError)
    @app.exception_handler(asyncpg.UntranslatableCharacterError)
    async def _bad_chars(request: Request, exc: Exception):
        # 例如內容含有 \u0000：PostgreSQL 的 text 不收，回 400 而不是 500
        return JSONResponse(_body(request, "VALIDATION_ERROR", "內容含有無法儲存的特殊字元"), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = {401: "UNAUTHENTICATED", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        msg = {401: "請先登入", 404: "找不到這個項目"}.get(exc.status_code, str(exc.detail))
        return JSONResponse(_body(request, code, msg), status_code=exc.status_code)
