"""職缺題庫「再出題」：新題目排在最前面；重新出題（replace_ai）照舊接在使用者的題目後面；短時間連按會被擋（需要本機 db＋redis）。"""
import uuid

from app.ai.agents import questions as qa
from app.core import db
from app.core.config import settings
from app.modules.questions import service
from tests.conftest import API, register

JD = ("資深後端工程師\n公司：Acme Cloud\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Kubernetes 與 Docker")


def _setup(client):
    user, _ = register(client, f"qg-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]

    async def settle():     # 新增職缺時排的第一次出題：本機沒有 worker，當成已經出好
        async with db.connection() as conn:
            await conn.execute(
                """UPDATE question_generations g SET status = 'succeeded' FROM question_sets s
                    WHERE g.set_id = s.id AND s.target_job_id = $1""", uuid.UUID(tid))
            await conn.execute("UPDATE question_sets SET status = 'ready' WHERE target_job_id = $1", uuid.UUID(tid))
    client.portal.call(settle)
    r = client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": ["我自己的題目一", "我自己的題目二"], "category": "自訂"})
    assert r.status_code == 201, r.text
    return user, tid


def _fake_plan(texts):
    async def plan(**_):
        return [{"category": "技術深度", "text": t} for t in texts]
    return plan


def _texts(client, user, tid):
    return [q["text"] for q in client.get(f"{API}/targets/{tid}/questions", headers=user).json()["items"]]


def test_more_questions_go_first(client, monkeypatch):
    user, tid = _setup(client)
    monkeypatch.setattr(qa, "plan_questions", _fake_plan(["Ava 新題 A", "Ava 新題 B"]))
    r = client.post(f"{API}/targets/{tid}/questions/generate", headers=user, json={"note": "多問系統設計", "count": 3})
    assert r.status_code == 202, r.text
    client.portal.call(service.handle_generate, {"generation_id": r.json()["id"]})
    assert _texts(client, user, tid) == ["Ava 新題 A", "Ava 新題 B", "我自己的題目一", "我自己的題目二"]


def test_replace_ai_still_appends_after_user_questions(client, monkeypatch):
    user, tid = _setup(client)
    monkeypatch.setattr(qa, "plan_questions", _fake_plan(["重新出的題目"]))

    async def start():
        async with db.transaction() as conn:
            sid = await conn.fetchval("SELECT id FROM question_sets WHERE target_job_id = $1", uuid.UUID(tid))
            uid = await conn.fetchval("SELECT user_id FROM question_sets WHERE id = $1", sid)
            return await service.start_generation(conn, uid, sid, {"categories": [], "difficulty": "medium", "count": 1, "replace_ai": True})
    gid = client.portal.call(start)
    client.portal.call(service.handle_generate, {"generation_id": str(gid)})
    assert _texts(client, user, tid) == ["我自己的題目一", "我自己的題目二", "重新出的題目"]


def test_rapid_generate_clicks_are_rate_limited(client, monkeypatch):
    user, tid = _setup(client)
    monkeypatch.setattr(settings, "rate_limits_enabled", True)
    # 10 秒的固定窗格：連送 5 次，就算剛好跨過窗格邊界，也一定有一格超過 2 次
    codes = [client.post(f"{API}/targets/{tid}/questions/generate", headers=user, json={"note": "", "count": 3}).status_code
             for _ in range(5)]
    assert codes[0] == 202 and 429 in codes, codes
