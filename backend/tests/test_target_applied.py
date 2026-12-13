"""目標職缺的應徵進度：未應徵 → 已應徵 → 面試中 → 錄取／未錄取。第一次應徵的日期會保留，別人不能改。"""
import uuid

from tests.conftest import API, register

JD = "後端工程師\n公司：Acme\n工作內容：\n- 維護 API\n條件要求：\n- Python"


def _set(client, user, tid, status):
    return client.patch(f"{API}/targets/{tid}", headers=user, json={"application_status": status})


def test_application_status_flow(client):
    user, _ = register(client, f"applied-{uuid.uuid4().hex[:8]}@example.com")
    other, _ = register(client, f"applied-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    assert client.get(f"{API}/targets/{tid}", headers=user).json()["application"] == {
        "status": None, "applied_at": None, "updated_at": None}

    a = _set(client, user, tid, "applied").json()["application"]
    assert a["status"] == "applied" and a["applied_at"] and a["updated_at"]
    same = _set(client, user, tid, "applied").json()["application"]
    assert same == a                                        # 同一個狀態再設一次，日期都不變

    b = _set(client, user, tid, "interviewing").json()["application"]
    assert b["status"] == "interviewing" and b["applied_at"] == a["applied_at"] and b["updated_at"] >= a["updated_at"]
    assert client.get(f"{API}/targets", headers=user).json()["items"][0]["application"]["status"] == "interviewing"

    for st in ("offer", "rejected"):
        assert _set(client, user, tid, st).json()["application"]["status"] == st
    assert _set(client, user, tid, "hired").status_code == 400
    assert _set(client, other, tid, "offer").status_code == 404

    assert _set(client, user, tid, "none").json()["application"] == {"status": None, "applied_at": None, "updated_at": None}
    # 沒帶 application_status 不會動到進度
    _set(client, user, tid, "applied")
    assert client.patch(f"{API}/targets/{tid}", headers=user, json={}).json()["application"]["status"] == "applied"
