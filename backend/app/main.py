"""FastAPI app：API 掛在 /api/v1，前端靜態檔掛在 /（同網域，Cookie 最省事）。"""
import asyncio
import datetime as dt
import html
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core import db, errors, redis, storage
from app.core.config import settings
from app.core.http_guard import HttpGuard
from app.modules.account.router import router as account
from app.modules.admin.console import router as admin_console
from app.modules.admin.router import router as admin
from app.modules.assistant.router import router as assistant
from app.modules.auth.router import router as auth
from app.modules.bank.router import router as bank
from app.modules.invites.router import router as invites
from app.modules.membership import wallet as wallet_core
from app.modules.membership.router import router as wallet
from app.modules.billing.router import router as billing
from app.modules.career.router import router as career
from app.modules.interviews.router import router as interviews
from app.modules.jobs.router import router as jobs
from app.modules.mcp_connectors.router import router as mcp_connectors
from app.modules.notion.router import router as notion
from app.modules.preps.router import router as preps
from app.modules.questions.router import router as questions
from app.modules.reports.router import router as reports
from app.modules.resumes.router import router as resumes
from app.modules.revisions.router import router as revisions
from app.modules.targets.router import router as targets
from app.modules.uploads.router import router as uploads
from app.modules.voice.router import router as voice
from app.workers import queue

structlog.configure(processors=[structlog.processors.add_log_level, structlog.processors.TimeStamper(fmt="iso"),
                                structlog.processors.JSONRenderer(ensure_ascii=False)])
log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = settings.security_problems()
    if problems:            # 對外上線時用了危險的設定：寧可起不來，也不要帶著漏洞上線
        for p in problems:
            log.error("unsafe_config", problem=p)
        raise RuntimeError("設定不安全，拒絕啟動：" + "；".join(problems))
    await db.init_pool()
    for i in range(15):             # 物件儲存可能比 API 晚一點就緒（docker compose 同時啟動）
        try:
            await storage.ensure_bucket()
            break
        except Exception as e:
            if i == 14:
                log.warning("bucket_check_failed", error=str(e))
            await asyncio.sleep(1)
    yield
    await queue.close()
    await redis.close()
    await db.close_pool()


app = FastAPI(title="AI Interview API", version="0.4", lifespan=lifespan, docs_url="/api/v1/docs",
              openapi_url="/api/v1/openapi.json", redoc_url=None)
errors.install(app)
app.add_middleware(HttpGuard)      # 請求大小上限＋安全標頭（最外層）


@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = request.headers.get("x-request-id") or f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = rid
    t0 = time.monotonic()
    credits = wallet_core.track_changes()
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    if credits:
        response.headers["X-Credits-Changed"] = "1"
    if request.url.path.startswith("/api/"):
        log.info("request", method=request.method, path=request.url.path, status=response.status_code,
                 ms=int((time.monotonic() - t0) * 1000), request_id=rid,
                 user_id=str(getattr(request.state, "user_id", "") or ""))
    return response


for r in (auth, bank, invites, wallet, account, billing, uploads, resumes, revisions, targets, questions, preps, career, jobs, assistant, interviews, reports, voice, mcp_connectors, notion, admin_console, admin):
    app.include_router(r, prefix="/api/v1")


@app.get("/api/v1/health")
async def health():
    async with db.connection() as conn:
        await conn.fetchval("SELECT 1")
    return {"ok": True, "ai": "openai" if settings.ai_enabled else "fake"}


class _Revalidate(StaticFiles):
    """JS／CSS 沒有版本號：每次都向伺服器確認（沒變就回 304），部署後使用者不會卡在舊版。"""

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "no-cache"
        return r


FRONTEND = (Path(__file__).resolve().parents[1] / settings.frontend_dir).resolve()
if FRONTEND.exists():
    app.mount("/css", _Revalidate(directory=FRONTEND / "css"), name="css")
    app.mount("/js", _Revalidate(directory=FRONTEND / "js"), name="js")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/landing", include_in_schema=False)
    async def landing():
        """產品介紹頁：純靜態，登入與否都看得到；按「開始練習」進 app（/#new）。"""
        return FileResponse(FRONTEND / "landing.html", headers={"Cache-Control": "no-cache"})

    def _legal(name: str) -> HTMLResponse:
        """服務條款、隱私權政策、退款政策：靜態頁面，只把經營者名稱與客服 Email 換成 .env 的設定（沒設定時顯示待填）。"""
        operator = html.escape(settings.legal_operator_name.strip()) or "[待填：經營者名稱]"
        email = html.escape(settings.support_email.strip())
        contact = f'<a href="mailto:{email}">{email}</a>' if email else "[待填：客服 Email]"
        page = (FRONTEND / name).read_text(encoding="utf-8")
        return HTMLResponse(page.replace("{{OPERATOR}}", operator).replace("{{CONTACT}}", contact),
                            headers={"Cache-Control": "no-cache"})

    @app.get("/robots.txt", include_in_schema=False)
    async def robots():
        """搜尋引擎：產品介紹與法律頁可以收錄，API 不要。"""
        return PlainTextResponse("User-agent: *\nDisallow: /api/\n", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/.well-known/security.txt", include_in_schema=False)
    async def security_txt():
        """回報資安問題的聯絡方式（RFC 9116）；沒設定 SUPPORT_EMAIL 時不提供。"""
        email = settings.support_email.strip()
        if not email:
            raise errors.AppError(404, "NOT_FOUND", "找不到這個項目")
        expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=180)).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = (f"Contact: mailto:{email}\nExpires: {expires}\nPreferred-Languages: zh-TW, en\n"
                f"Canonical: {settings.base_url.rstrip('/')}/.well-known/security.txt\n")
        return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/terms", include_in_schema=False)
    async def terms():
        return _legal("terms.html")

    @app.get("/privacy", include_in_schema=False)
    async def privacy():
        return _legal("privacy.html")

    @app.get("/refund", include_in_schema=False)
    async def refund():
        return _legal("refund.html")
