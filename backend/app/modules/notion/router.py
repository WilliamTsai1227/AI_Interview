"""匯出到 Notion 的 API（spec/features/mcp-connectors.md 階段 2）。Notion token 不會出現在任何回應裡。"""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import not_found
from app.core.security import CurrentUser, current_user
from app.modules.notion import databases, reports, service

router = APIRouter(prefix="/notion", tags=["notion"])


class SetupIn(BaseModel):
    page_id: str | None = Field(default=None, max_length=40)     # 不給：建立新的「AI Interview」頁面


@router.get("")
async def status(user: CurrentUser = Depends(current_user)):
    return await service.status(user.id)


@router.get("/pages")
async def pages(q: str | None = None, user: CurrentUser = Depends(current_user)):
    return await service.search_pages(user.id, q)


@router.post("/setup")
async def setup(body: SetupIn, user: CurrentUser = Depends(current_user)):
    return await service.setup(user.id, body.page_id)


@router.get("/records/{key}/{ref_id}")
async def record(key: str, ref_id: UUID, user: CurrentUser = Depends(current_user)):
    if key not in databases.DATABASES:
        raise not_found()
    return await service.record(user.id, key, ref_id)


@router.post("/export/interview-report/{sid}")
async def export_report(sid: UUID, user: CurrentUser = Depends(current_user)):
    return await reports.export(user.id, sid)
