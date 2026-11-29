"""示範資料腳本：不呼叫 OpenAI，可重複執行，寫入的內容能被現有 service 讀出來。

需要 PostgreSQL。執行：.venv/bin/pytest tests/test_seed_demo.py -q
"""
import asyncio
from uuid import UUID

import pytest
import pytest_asyncio

from app.core import db
from app.core.config import settings
from app.modules.career import service as career
from app.modules.preps import service as preps
from app.modules.questions import service as questions
from app.modules.reports import service as reports
from app.modules.revisions import service as revisions
from app.modules.targets import service as targets
from scripts.seed_demo import SEED_KEY, seed


@pytest_asyncio.fixture()
async def pool(monkeypatch):
    monkeypatch.setattr(settings, "env", "dev")
    monkeypatch.setattr(db, "_pool", None)
    await db.init_pool()
    yield
    await db.close_pool()


def test_seed_refuses_outside_dev(monkeypatch):
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError):
        asyncio.run(seed())


async def _counts(user_id):
    async with db.connection() as conn:
        return {
            "revisions": await conn.fetchval(
                "SELECT count(*) FROM resume_revisions WHERE user_id = $1 AND setup->>'seed_key' = $2", user_id, SEED_KEY),
            "sessions": await conn.fetchval(
                "SELECT count(*) FROM interview_sessions WHERE user_id = $1 AND job_snapshot->>'seed_key' = $2", user_id, SEED_KEY),
            "plans": await conn.fetchval(
                "SELECT count(*) FROM career_plans WHERE user_id = $1 AND profile_snapshot->>'seed_key' = $2", user_id, SEED_KEY),
            "questions": await conn.fetchval(
                """SELECT count(*) FROM question_set_items i
                     JOIN question_sets s ON s.id = i.set_id
                     JOIN target_jobs t ON t.id = s.target_job_id
                    WHERE t.user_id = $1 AND i.deleted_at IS NULL""", user_id),
        }


@pytest.mark.asyncio
async def test_seed_is_idempotent_and_readable(pool):
    first = await seed()
    uid = UUID(first["user_id"])
    before = await _counts(uid)
    second = await seed()
    assert second["user_id"] == first["user_id"]
    assert second["session_id"] == first["session_id"]
    assert second["revision_id"] == first["revision_id"]
    assert await _counts(uid) == before
    assert before["revisions"] == 1 and before["sessions"] == 1 and before["plans"] == 1
    assert before["questions"] >= 4

    tid = UUID(first["target_id"])
    detail = await targets.get(uid, tid)
    assert detail["job"]["company_name"] == "澄灣科技"
    assert detail["job"]["title"] == "後端工程師"
    assert detail["job"]["insight"]["status"] == "ready"
    assert detail["job"]["insight"]["data"]["essence"]
    assert detail["prep"]["status"] == "ready"
    assert detail["question_set"]["status"] == "ready"
    assert detail["question_set"]["item_count"] >= 4
    assert detail["last_report"]["overall_score"] == first["overall_score"]

    bank = await questions.list_(uid, tid)
    assert bank["status"] == "ready" and len(bank["items"]) >= 4
    prep = await preps.get(uid, tid)
    assert prep["status"] == "ready" and prep["match_score"] and prep["gaps"] and prep["likely_questions"]
    assert prep["basis"]["stale"] is False

    rev = await revisions.get(uid, UUID(first["revision_id"]))
    assert rev["status"] == "ready" and rev["review_status"] == "ready"
    assert rev["result"]["sections"] and rev["review"]["verdict"]
    assert rev["review_stale"] is False

    listed = await reports.list_(uid, None, 10, 0)
    assert listed["items"][0]["report_status"] == "ready"
    report = await reports.detail(uid, UUID(first["session_id"]))
    assert report["status"] == "ready" and report["overall_score"] == first["overall_score"]
    assert any(it["answer"] and it["evaluation"]["status"] == "done" for it in report["items"])
    assert any(it["followups"] for it in report["items"])

    plan = await career.get_plan(uid, None)
    assert plan["status"] == "ready" and plan["gaps"] and plan["areas"] and plan["jobs"]
