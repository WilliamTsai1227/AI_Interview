"""自己準備的面試題目：一次貼上多題、排在 Ava 的題目前面，開始面試時可以只問自己的題目。"""
import uuid

from app.core import db
from tests.conftest import API, register

JD = "後端工程師\n公司：Acme\n工作內容：\n- 維護 API\n條件要求：\n- Python"


def _target(client) -> tuple[dict, str]:
    user, _ = register(client, f"cq-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    return user, tid


def _seed_ai(client, tid: str, n: int = 2) -> None:
    """測試環境沒有跑 worker，Ava 的題目直接寫進題組。"""
    async def ins():
        async with db.connection() as conn:
            sid = await conn.fetchval("SELECT id FROM question_sets WHERE target_job_id = $1", uuid.UUID(tid))
            for i in range(n):
                await conn.execute(
                    """INSERT INTO question_set_items (set_id, order_no, category, difficulty, text, source)
                       VALUES ($1, $2, '技術深度', 'medium', $3, 'ai')""", sid, i + 1, f"AI 題目 {i + 1}：請說明你的 API 設計")
            await conn.execute("UPDATE question_sets SET status = 'ready' WHERE id = $1", sid)
    client.portal.call(ins)


def _items(client, user, tid) -> list[dict]:
    return client.get(f"{API}/targets/{tid}/questions", headers=user).json()["items"]


def test_bulk_paste_cleans_dedupes_and_goes_first(client):
    user, tid = _target(client)
    _seed_ai(client, tid)
    ai_first = _items(client, user, tid)[0]["text"]
    r = client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": [
        "1. 請自我介紹", "", "(2) 5 年後你想做什麼？", "Q3：說一次和同事意見不合的經驗", "- 請自我介紹", ai_first]})
    assert r.status_code == 201, r.text
    assert r.json()["added"] == 3 and r.json()["skipped"] == 2     # 重複的一題、題庫已有的一題
    items = _items(client, user, tid)
    assert [i["text"] for i in items[:3]] == ["請自我介紹", "5 年後你想做什麼？", "說一次和同事意見不合的經驗"]
    assert [i["source"] for i in items[:4]] == ["user", "user", "user", "ai"]
    assert [i["order_no"] for i in items] == list(range(1, len(items) + 1))

    # 之後再單獨加一題：接在自己的題目後面，仍在 Ava 的題目前面
    client.post(f"{API}/targets/{tid}/questions", headers=user, json={"text": "為什麼想離開現職？"})
    items = _items(client, user, tid)
    assert items[3]["text"] == "為什麼想離開現職？" and items[4]["source"] == "ai"
    assert client.get(f"{API}/targets/{tid}", headers=user).json()["question_set"]["custom_count"] == 4


def test_bulk_limits(client):
    user, tid = _target(client)
    assert client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": ["", "  "]}).status_code == 400
    many = [f"第 {i} 個問題是什麼？" for i in range(21)]
    assert client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": many}).status_code == 400
    other, _ = register(client, f"cq-{uuid.uuid4().hex[:8]}@example.com")
    assert client.post(f"{API}/targets/{tid}/questions/bulk", headers=other, json={"texts": ["a?"]}).status_code == 404


def _start(client, user, tid, source, length="standard"):
    return client.post(f"{API}/interviews", headers=user, json={
        "target_id": tid, "length_mode": length, "question_source": source, "recording_consent": True})


def test_interview_with_only_my_questions(client):
    user, tid = _target(client)
    r = _start(client, user, tid, "mine")
    assert r.status_code == 400 and r.json()["error"]["code"] == "NO_CUSTOM_QUESTIONS"

    client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": ["請自我介紹", "為什麼想來我們公司？"]})
    r = _start(client, user, tid, "mine")                # 標準 5 題，但只有 2 題自訂：只問這 2 題，不補 AI 題
    assert r.status_code in (200, 201), r.text
    sid = r.json()["session"]["id"]

    async def texts():
        async with db.connection() as conn:
            return [x["text"] for x in await conn.fetch(
                "SELECT text FROM session_questions WHERE session_id = $1 AND kind = 'main' ORDER BY order_no", uuid.UUID(sid))]
    assert client.portal.call(texts) == ["請自我介紹", "為什麼想來我們公司？"]
