"""貼上職缺時自己填的職稱、公司名稱：Ava 解析與重新出題都不覆蓋；之後重新命名也一樣。"""
import uuid

from app.ai.agents import parsing
from app.core import db
from app.modules.jobs import service as jobs
from tests.conftest import API, register

JD = "我們在找後端工程師，負責 API 設計、資料庫調校與系統維運，需要 Python 與 PostgreSQL 經驗。"


def _ai_names(monkeypatch, company="AI 猜的公司", title="AI 猜的職稱"):
    async def fake(raw, *, user_id=None):
        fake.raw = raw
        return parsing.rough_jd(raw).model_copy(update={"company_name": company, "title": title})
    monkeypatch.setattr(parsing, "parse_jd", fake)
    return fake


def _parse(client, tid):
    async def run():
        async with db.connection() as conn:
            jid = await conn.fetchval("SELECT job_post_id FROM target_jobs WHERE id = $1", uuid.UUID(tid))
            # 測試沒有跑 worker：上一次解析排的出題工作直接標成完成，才能再解析一次
            await conn.execute("""UPDATE question_generations g SET status = 'succeeded' FROM question_sets s
                                   WHERE g.set_id = s.id AND s.target_job_id = $1 AND g.status IN ('pending','running')""", uuid.UUID(tid))
        await jobs.handle_parse_job({"job_post_id": str(jid), "target_id": tid})
    client.portal.call(run)


def test_names_typed_by_user_survive_parsing(client, monkeypatch):
    user, _ = register(client, f"names-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD, "title": " Staff Backend Engineer ", "company_name": "台積電"})
    assert r.status_code == 202, r.text
    tid = r.json()["id"]
    assert (r.json()["job"]["title"], r.json()["job"]["company_name"]) == ("Staff Backend Engineer", "台積電")
    fake = _ai_names(monkeypatch)
    _parse(client, tid)
    assert fake.raw.startswith("Staff Backend Engineer\n台積電\n")      # 名稱當作解析的脈絡
    job = client.get(f"{API}/targets/{tid}", headers=user).json()["job"]
    assert (job["title"], job["company_name"], job["parse_status"]) == ("Staff Backend Engineer", "台積電", "parsed")


def test_only_title_typed_company_comes_from_ava(client, monkeypatch):
    user, _ = register(client, f"names-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD, "title": "後端工程師", "company_name": "  "}).json()["id"]
    _ai_names(monkeypatch)
    _parse(client, tid)
    job = client.get(f"{API}/targets/{tid}", headers=user).json()["job"]
    assert (job["title"], job["company_name"]) == ("後端工程師", "AI 猜的公司")


def test_without_names_ava_fills_them(client, monkeypatch):
    user, _ = register(client, f"names-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _ai_names(monkeypatch)
    _parse(client, tid)
    job = client.get(f"{API}/targets/{tid}", headers=user).json()["job"]
    assert (job["title"], job["company_name"]) == ("AI 猜的職稱", "AI 猜的公司")


def test_rename_survives_reparse(client, monkeypatch):
    user, _ = register(client, f"names-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _ai_names(monkeypatch)
    _parse(client, tid)
    r = client.patch(f"{API}/targets/{tid}", headers=user, json={"job": {"company_name": "聯發科"}})
    assert r.status_code == 200, r.text
    _ai_names(monkeypatch, company="又猜一次", title="新職稱")
    _parse(client, tid)      # 例如按了「依新內容重新出題」
    job = client.get(f"{API}/targets/{tid}", headers=user).json()["job"]
    assert (job["title"], job["company_name"]) == ("新職稱", "聯發科")


def test_names_reject_angle_brackets(client):
    user, _ = register(client, f"names-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD, "title": "<script>x</script>"})
    assert r.status_code == 400
