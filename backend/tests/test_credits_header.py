"""扣／退點數的請求回應帶 X-Credits-Changed，前端看到就刷新側欄的剩餘點數；沒動到點數的請求不帶。"""
import uuid

from tests.conftest import API, register

JD = ("資深後端工程師\n公司：Acme Cloud\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Kubernetes 與 Docker")


def test_charging_request_flags_credit_change(client):
    user, _ = register(client, f"cr-{uuid.uuid4().hex[:8]}@example.com")
    before = client.get(f"{API}/me", headers=user)
    assert "X-Credits-Changed" not in before.headers

    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})     # 新增職缺要扣點
    assert r.status_code == 202, r.text
    assert r.headers.get("X-Credits-Changed") == "1"
    after = client.get(f"{API}/me", headers=user)
    assert "X-Credits-Changed" not in after.headers
    assert after.json()["usage"]["credits_remaining"] < before.json()["usage"]["credits_remaining"]
