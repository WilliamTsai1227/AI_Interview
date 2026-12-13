"""密碼雜湊（argon2）、Access JWT、Refresh Token（DB 存 SHA-256）、目前使用者。"""
import asyncio
import datetime as dt
import hashlib
import secrets
from dataclasses import dataclass
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Request

from app.core import redis
from app.core.config import settings
from app.core.errors import AppError

_ph = PasswordHasher()


# argon2 刻意很吃 CPU（每次約 50 ms）。放到執行緒算，才不會卡住事件迴圈裡的其他請求；
# argon2 的 C 程式計算時會釋放 GIL，多個登入可以真的平行。（壓力測試發現：直接算時登入尖峰會把所有 API 拖到 400 ms）
async def hash_password(pw: str) -> str:
    return await asyncio.to_thread(_ph.hash, pw)


async def verify_password(hashed: str | None, pw: str) -> bool:
    if not hashed:
        return False
    return await asyncio.to_thread(_verify, hashed, pw)


def _verify(hashed: str, pw: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


ISSUER = "ai-interview"
AUDIENCE = "ai-interview-api"      # 只有 API 的登入憑證帶這個 aud；管理後台等其他用途的 JWT 沒有，不能拿來冒充


def create_access_token(user_id: UUID, amr: str = "password") -> str:
    now = dt.datetime.now(dt.timezone.utc)
    payload = {"sub": str(user_id), "amr": amr, "iat": now, "ims": int(now.timestamp() * 1000), "iss": ISSUER, "aud": AUDIENCE,
               "exp": now + dt.timedelta(minutes=settings.access_token_minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def new_refresh_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(48)
    return token, sha256(token)


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    amr: str = "password"     # 登入方式：password / google（管理後台只接受 google）


async def current_user(request: Request) -> CurrentUser:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise AppError(401, "UNAUTHENTICATED", "請先登入")
    try:
        data = jwt.decode(auth[7:], settings.jwt_secret, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                          options={"require": ["exp", "iat", "sub", "iss", "aud"]})
    except jwt.ExpiredSignatureError:
        raise AppError(401, "TOKEN_EXPIRED", "登入已過期")
    except jwt.PyJWTError:
        raise AppError(401, "UNAUTHENTICATED", "請先登入")
    if data.get("typ"):          # 其他用途的 JWT（例如管理後台的工作階段）不能拿來當登入憑證
        raise AppError(401, "UNAUTHENTICATED", "請先登入")
    user = CurrentUser(UUID(data["sub"]), data.get("amr", "password"))
    if user.amr == "password" and not settings.password_auth_enabled:     # 已關閉密碼登入：舊的密碼登入憑證不再有效
        raise AppError(401, "UNAUTHENTICATED", "請改用 Google 登入")
    cutoff = await redis.logged_out_at(user.id)
    issued_ms = data.get("ims") or int(data["iat"]) * 1000   # ims：毫秒精度的簽發時間，同一秒內登出也分得出先後
    if cutoff is not None and issued_ms < cutoff:            # 登出前簽發的 token；前端收到 401 會用 refresh token 換新
        raise AppError(401, "TOKEN_EXPIRED", "登入已過期")
    request.state.user_id = user.id
    return user
