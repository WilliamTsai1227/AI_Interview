from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator

from app.core import urls
from app.core.security import CurrentUser, current_user
from app.modules.membership.quota import require_tokens
from app.core.types import Link, Tag
from app.modules.career import github, service

router = APIRouter(prefix="/career", tags=["career"])


def _links(xs: list[str]) -> list[str]:
    """作品集連結：只收公開的 http(s) 網址，沒寫 scheme 補 https://；javascript:、data:、內網位址直接拒絕（規則見 app.core.urls）。"""
    out = []
    for x in xs:
        x = x.strip()
        if x:
            try:
                out.append(urls.public_url(x, assume_https=True))
            except urls.UnsafeUrl as e:
                raise ValueError(f"{x[:80]}：{e}") from None
    return list(dict.fromkeys(out))[:10]


def _clean(xs: list[str]) -> list[str]:
    return list(dict.fromkeys(x.strip() for x in xs if x.strip()))[:10]


class ProfileIn(BaseModel):
    self_intro: str = Field(default="", max_length=3000)
    experience_note: str = Field(default="", max_length=3000)
    portfolio_links: list[Link] = Field(default_factory=list, max_length=10)
    resume_id: UUID | None = None
    salary_min: int | None = Field(default=None, ge=0, le=100_000_000)
    salary_period: Literal["month", "year"] = "month"
    industries: list[Tag] = Field(default_factory=list, max_length=10)
    roles: list[Tag] = Field(default_factory=list, max_length=10)
    duties_pref: str = Field(default="", max_length=1000)
    work_hours: str = Field(default="", max_length=200)
    locations: list[Tag] = Field(default_factory=list, max_length=10)
    work_modes: list[Literal["onsite", "hybrid", "remote"]] = Field(default_factory=list, max_length=3)
    github_username: str = Field(default="", max_length=200)     # 也接受 @帳號 或 github.com/帳號

    _portfolio = field_validator("portfolio_links")(_links)

    @field_validator("github_username")
    @classmethod
    def _gh(cls, v: str) -> str:
        v = v.strip().removeprefix("@")
        if not v:
            return ""
        t = github.parse(v) if "/" in v or "." in v else (v, None)
        if not t or not github.NAME.match(t[0]):
            raise ValueError("GitHub 帳號格式不對，例如 octocat 或 github.com/octocat")
        return t[0]


class PlanIn(BaseModel):
    target_ids: list[UUID] = Field(default_factory=list, max_length=20)


class TaskIn(BaseModel):
    is_checked: bool


@router.get("/profile")
async def get_profile(user: CurrentUser = Depends(current_user)):
    return await service.get_profile(user.id)


@router.put("/profile")
async def put_profile(body: ProfileIn, user: CurrentUser = Depends(current_user)):
    d = body.model_dump()
    d.update(self_intro=body.self_intro.strip(), experience_note=body.experience_note.strip(), duties_pref=body.duties_pref.strip(),
             work_hours=body.work_hours.strip(), portfolio_links=body.portfolio_links, industries=_clean(body.industries), roles=_clean(body.roles),
             locations=_clean(body.locations), work_modes=list(dict.fromkeys(body.work_modes)))
    return await service.put_profile(user.id, d)


@router.post("/plans", status_code=202)
async def start(body: PlanIn, user: CurrentUser = Depends(require_tokens)):
    return await service.start(user.id, body.target_ids)


@router.get("/plans")
async def list_plans(user: CurrentUser = Depends(current_user)):
    return {"items": await service.list_plans(user.id)}


@router.get("/plans/latest")
async def latest(user: CurrentUser = Depends(current_user)):
    return {"plan": await service.get_plan(user.id, None)}


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: UUID, user: CurrentUser = Depends(current_user)):
    return await service.get_plan(user.id, plan_id)


@router.patch("/plans/{plan_id}/tasks/{task_id}", status_code=204)
async def toggle(plan_id: UUID, task_id: UUID, body: TaskIn, user: CurrentUser = Depends(current_user)):
    await service.toggle_task(user.id, plan_id, task_id, body.is_checked)
    return Response(status_code=204)
