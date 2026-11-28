from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.errors import not_found
from app.core.security import CurrentUser
from app.modules.assistant import service
from app.modules.membership.quota import require_tokens

router = APIRouter(prefix="/assistant", tags=["assistant"])


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatIn(BaseModel):
    # 前端只送最近幾則；對話紀錄不存在伺服器
    messages: list[Message] = Field(min_length=1, max_length=20)


@router.post("/chat")
async def chat(body: ChatIn, user: CurrentUser = Depends(require_tokens)):
    if not settings.feature_job_search:
        raise not_found()       # 助理靠職缺庫運作，跟著職缺搜尋一起開關
    return await service.chat(user.id, [m.model_dump() for m in body.messages])
