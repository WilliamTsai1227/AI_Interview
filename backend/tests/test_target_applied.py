"""目標職缺「已應徵」標記：可以標記與取消，重複標記保留原本的日期，列表也看得到，別人不能改。"""
import uuid

from tests.conftest import API, register

JD = "後端工程師\n公司：Acme\n工作內容：\n- 維護 API\n條件要求：\n- Python"


def test_mark_and_unmark_applied(client):
    user, _ = register(client, f"applied-{uuid.uuid4().hex[:8]}@example.com")
    other, _ = register(client, f"applied-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    assert client.get(f"{API}/targets/{tid}", headers=user).json()["applied_at"] is None

    first = client.patch(f"{API}/targets/{tid}", headers=user, json={"applied": True}).json()["applied_at"]
    assert first
    again = client.patch(f"{API}/targets/{tid}", headers=user, json={"applied": True}).json()["applied_at"]
    assert again == first                                   # 重複標記不會改掉原本的應徵日期
    assert [t["applied_at"] for t in client.get(f"{API}/targets", headers=user).json()["items"]] == [first]

    assert client.patch(f"{API}/targets/{tid}", headers=other, json={"applied": True}).status_code == 404
    assert client.patch(f"{API}/targets/{tid}", headers=user, json={"applied": False}).json()["applied_at"] is None
    # 只改應徵狀態不會觸發重新分析或改到其他內容
    assert client.patch(f"{API}/targets/{tid}", headers=user, json={}).json()["applied_at"] is None
