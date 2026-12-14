"""預設題庫：管理、套用到職缺、新增職缺時自動加入、開始面試時只練預設題庫。"""
import uuid

from app.core import db
from tests.conftest import API, register

JD = "後端工程師\n公司：Acme\n工作內容：\n- 維護 API\n條件要求：\n- Python"
BANK = f"{API}/me/questions"


def _user(client) -> dict:
    user, _ = register(client, f"qb-{uuid.uuid4().hex[:8]}@example.com")
    return user


def _target(client, user) -> str:
    return client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]


def _texts(client, user, tid) -> list[tuple[str, str]]:
    return [(q["text"], q["source"]) for q in client.get(f"{API}/targets/{tid}/questions", headers=user).json()["items"]]


def test_manage_bank(client):
    user = _user(client)
    assert client.get(BANK, headers=user).json() == {"items": [], "auto_apply": False}
    r = client.post(BANK, headers=user, json={"texts": ["1. 請自我介紹", "", "- 為什麼想離開現職？", "請自我介紹"]})
    assert r.status_code == 201, r.text
    assert r.json()["added"] == 2 and r.json()["skipped"] == 1
    items = r.json()["items"]
    assert [q["text"] for q in items] == ["請自我介紹", "為什麼想離開現職？"]
    # 重複貼上：全部略過
    assert client.post(BANK, headers=user, json={"texts": ["請自我介紹 "]}).json()["added"] == 0
    # 改題目、不能改成已有的題目
    a, b = items
    assert client.patch(f"{BANK}/{a['id']}", headers=user, json={"text": "請用一分鐘自我介紹"}).json()["text"] == "請用一分鐘自我介紹"
    assert client.patch(f"{BANK}/{a['id']}", headers=user, json={"text": b["text"]}).status_code == 400
    # 排序、刪除
    r = client.put(f"{BANK}/order", headers=user, json={"item_ids": [b["id"], a["id"]]})
    assert [q["text"] for q in r.json()["items"]] == ["為什麼想離開現職？", "請用一分鐘自我介紹"]
    assert client.put(f"{BANK}/order", headers=user, json={"item_ids": [a["id"]]}).status_code == 400
    assert client.delete(f"{BANK}/{b['id']}", headers=user).status_code == 204
    left = client.get(BANK, headers=user).json()["items"]
    assert [(q["text"], q["order_no"]) for q in left] == [("請用一分鐘自我介紹", 1)]
    # 別人的題目碰不到
    other = _user(client)
    assert client.patch(f"{BANK}/{a['id']}", headers=other, json={"text": "x"}).status_code == 404
    assert client.delete(f"{BANK}/{a['id']}", headers=other).status_code == 404
    assert client.get(BANK, headers=other).json()["items"] == []


def test_apply_to_one_or_all_targets(client):
    user = _user(client)
    t1, t2 = _target(client, user), _target(client, user)
    assert client.post(f"{BANK}/apply", headers=user, json={}).status_code == 400       # 預設題庫是空的
    client.post(BANK, headers=user, json={"texts": ["請自我介紹", "為什麼想離開現職？"]})
    client.post(f"{API}/targets/{t1}/questions/bulk", headers=user, json={"texts": ["請自我介紹"]})
    r = client.post(f"{BANK}/apply", headers=user, json={"target_ids": [t1]})
    assert r.json() == {"added": 1, "targets": 1}                                         # 已經有的題目不重複加
    assert _texts(client, user, t1) == [("請自我介紹", "user"), ("為什麼想離開現職？", "user")]
    assert _texts(client, user, t2) == []
    assert client.post(f"{BANK}/apply", headers=user, json={}).json() == {"added": 2, "targets": 2}
    assert len(_texts(client, user, t2)) == 2
    other = _user(client)
    client.post(BANK, headers=other, json={"texts": ["a?"]})
    assert client.post(f"{BANK}/apply", headers=other, json={"target_ids": [t1]}).status_code == 404


def test_auto_apply_to_new_targets(client):
    user = _user(client)
    client.post(BANK, headers=user, json={"texts": ["請自我介紹"]})
    assert _texts(client, user, _target(client, user)) == []                              # 預設不自動加入
    assert client.put(f"{BANK}/auto-apply", headers=user, json={"on": True}).json() == {"auto_apply": True}
    assert client.get(BANK, headers=user).json()["auto_apply"] is True
    assert client.get(f"{API}/me", headers=user).json()["preferences"]["bank_auto_apply"] is True
    assert _texts(client, user, _target(client, user)) == [("請自我介紹", "user")]


def test_interview_with_bank_questions(client):
    user = _user(client)
    tid = _target(client, user)
    start = lambda: client.post(f"{API}/interviews", headers=user, json={      # noqa: E731
        "target_id": tid, "length_mode": "standard", "question_source": "bank", "recording_consent": True})
    r = start()
    assert r.status_code == 400 and r.json()["error"]["code"] == "NO_BANK_QUESTIONS"
    client.post(f"{API}/targets/{tid}/questions/bulk", headers=user, json={"texts": ["職缺裡自己加的題目"]})
    client.post(BANK, headers=user, json={"texts": ["請自我介紹", "為什麼想離開現職？"]})
    r = start()                     # Ava 還沒出完題也可以開始；只問預設題庫的 2 題，照預設題庫的順序
    assert r.status_code in (200, 201), r.text
    sid = r.json()["session"]["id"]

    async def texts():
        async with db.connection() as conn:
            return [x["text"] for x in await conn.fetch(
                "SELECT text FROM session_questions WHERE session_id = $1 AND kind = 'main' ORDER BY order_no", uuid.UUID(sid))]
    assert client.portal.call(texts) == ["請自我介紹", "為什麼想離開現職？"]
    # 預設題庫的題目也複製進了這個職缺的題庫
    assert {t for t, _ in _texts(client, user, tid)} >= {"請自我介紹", "為什麼想離開現職？", "職缺裡自己加的題目"}
