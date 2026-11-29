"""本機 Demo 登入：不走 Google，簽發與一般登入相同的 access token 與 refresh cookie。

只有 ENV=dev 且 DEMO_LOGIN_ENABLED=true 才會啟用。本專案把 dev 以外的 ENV 當成正式環境，
旗標設成 true 也不會開啟：啟動時記一筆警告，路由回 404，不建立 session。
登入對象是固定的示範使用者（seed_demo 會把履歷、職缺、面試報告寫在這個帳號上）。
auth_method 用 password：管理後台只接受 Google 登入，示範帳號不該因此進後台。
"""
import structlog
from fastapi import Request, Response

from app.core import db, redis
from app.core.config import settings
from app.core.errors import AppError
from app.modules.auth import repository as repo
from app.modules.auth import service

log = structlog.get_logger()

DEMO_EMAIL = "demo@harborline.example"
DEMO_DISPLAY_NAME = "陳予安"


def warn_if_blocked() -> None:
    """正式環境誤開旗標時拒絕啟用，並在啟動日誌留一筆警告。"""
    if settings.demo_login_enabled and not settings.is_dev:
        log.warning("demo_login_disabled", env=settings.env,
                    message="DEMO_LOGIN_ENABLED 已設定，但 ENV 不是 dev，Demo 登入不會啟用")


async def ensure_user(conn, *, restore_name: bool = False):
    """找到或建立固定的示範使用者。停用／刪除的列會改回 active，讓本機登入一直對得上同一個人。"""
    return await conn.fetchrow(
        """
        INSERT INTO users (email, password_hash, display_name, email_verified_at)
        VALUES ($1, NULL, $2, now())
        ON CONFLICT (email) DO UPDATE SET
          status = 'active',
          email_verified_at = COALESCE(users.email_verified_at, now()),
          display_name = CASE WHEN $3 THEN EXCLUDED.display_name ELSE users.display_name END
        RETURNING *
        """, DEMO_EMAIL, DEMO_DISPLAY_NAME, restore_name)


async def login(request: Request, response: Response) -> dict:
    if not settings.demo_login_active:
        raise AppError(404, "NOT_FOUND", "尚未開放 Demo 登入")
    await redis.rate_limit("login", service._client_ip(request) or "unknown")
    async with db.transaction() as conn:
        user = await ensure_user(conn)
        await repo.touch_login(conn, user["id"])
        access = await service._issue(conn, user, request, response, auth_method="password")
        await service._event(conn, "auth.demo_login", user["id"], request)
    return {"access_token": access, "user": service.user_out(user)}
