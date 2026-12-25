from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from app.core import redis, urls
from app.core.security import CurrentUser, current_user
from app.core.types import Line, no_angle_brackets
from app.modules.targets import importer, service

router = APIRouter(prefix="/targets", tags=["targets"])


def _check_url(v: str | None) -> str | None:
    """職缺網址（選填）：只接受公開的 http(s) 網址（規則見 app.core.urls）。空字串＝清除。"""
    if v is None:
        return None
    v = v.strip()
    return urls.public_url(v) if v else ""


class TargetIn(BaseModel):
    raw_text: str | None = Field(default=None, max_length=20000)
    job_post_id: UUID | None = None
    resume_id: UUID | None = None
    source_url: str | None = Field(default=None, max_length=1000)
    # 貼上職缺時自己填的職稱、公司名稱（選填）：有填就直接用，AI 解析時不會覆蓋
    title: str | None = Field(default=None, max_length=120)
    company_name: str | None = Field(default=None, max_length=120)

    _url = field_validator("source_url")(_check_url)

    @field_validator("title", "company_name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        return no_angle_brackets(v) if v else None

    @model_validator(mode="after")
    def one_source(self):
        if not self.raw_text and not self.job_post_id:
            raise ValueError("需要 raw_text 或 job_post_id")
        return self


class JobFix(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    company_name: str | None = Field(default=None, max_length=120)
    location_text: str | None = Field(default=None, max_length=120)
    salary_text: str | None = Field(default=None, max_length=120)
    about: str | None = Field(default=None, max_length=2000)
    duties: list[Line] | None = Field(default=None, max_length=20)
    requirements: list[Line] | None = Field(default=None, max_length=20)

    @field_validator("title", "company_name")
    @classmethod
    def _not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("職稱和公司名稱不能是空的")
        return no_angle_brackets(v.strip()) if v is not None else None


class TargetPatch(BaseModel):
    resume_id: UUID | None = None
    clear_resume: bool = False
    job: JobFix | None = None
    raw_text: str | None = Field(default=None, max_length=20000)     # 只存文字，不會重新出題
    source_url: str | None = Field(default=None, max_length=1000)    # 空字串＝清除；不會重新出題
    # 應徵進度：none 未應徵／applied 已應徵／interviewing 面試中／offer 錄取／rejected 未錄取
    application_status: Literal["none", "applied", "interviewing", "offer", "rejected"] | None = None

    _url = field_validator("source_url")(_check_url)


@router.get("")
async def list_(user: CurrentUser = Depends(current_user)):
    return {"items": await service.list_(user.id)}


@router.post("")
async def create(body: TargetIn, response: Response, user: CurrentUser = Depends(current_user)):
    status, data = await service.create(user.id, body.raw_text, body.job_post_id, body.resume_id, body.source_url,
                                        title=body.title, company_name=body.company_name)
    response.status_code = status
    return data


class ImportIn(BaseModel):
    url: str = Field(min_length=4, max_length=1000)


@router.post("/import-url")
async def import_url(body: ImportIn, user: CurrentUser = Depends(current_user)):
    """讀出職缺網址的內容給使用者確認（不建立職缺、不扣點）；確認後前端再用 POST /targets 加入。"""
    await redis.rate_limit("job_import", str(user.id))
    return (await importer.fetch_job(body.url)).out()


class PageIn(BaseModel):
    url: str = Field(default="", max_length=2000)
    title: str = Field(default="", max_length=500)
    ld: list[str] = Field(default_factory=list, max_length=20)
    text: str = Field(default="", max_length=60000)

    @field_validator("ld")
    @classmethod
    def _ld_size(cls, v: list[str]) -> list[str]:
        return [x[:50000] for x in v]


@router.post("/import-page")
async def import_page(body: PageIn, user: CurrentUser = Depends(current_user)):
    """書籤小工具送來的頁面內容（使用者自己瀏覽器裡已經打開的職缺頁）→ 整理成職缺內容。不連外、不建立、不扣點。"""
    await redis.rate_limit("job_import", str(user.id))
    return importer.from_browser(body.url, body.title, body.ld, body.text).out()


@router.get("/{target_id}")
async def get(target_id: UUID, user: CurrentUser = Depends(current_user)):
    return await service.get(user.id, target_id)


@router.patch("/{target_id}")
async def patch(target_id: UUID, body: TargetPatch, user: CurrentUser = Depends(current_user)):
    return await service.patch(user.id, target_id, body.resume_id, body.clear_resume,
                               body.job.model_dump() if body.job else None, body.raw_text, body.source_url,
                               body.application_status)


@router.post("/{target_id}/regenerate", status_code=202)
async def regenerate(target_id: UUID, user: CurrentUser = Depends(current_user)):
    return await service.regenerate(user.id, target_id)


@router.post("/{target_id}/insight")
async def retry_insight(target_id: UUID, user: CurrentUser = Depends(current_user)):
    return await service.retry_insight(user.id, target_id)


@router.delete("/{target_id}", status_code=204)
async def delete(target_id: UUID, user: CurrentUser = Depends(current_user)):
    await service.delete(user.id, target_id)
    return Response(status_code=204)
