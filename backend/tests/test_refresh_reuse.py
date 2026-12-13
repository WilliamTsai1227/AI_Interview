"""refresh token 輪替：已撤銷的 token 被重用（可能被偷）時，撤銷整條鏈，連最新的 token 也不能再用。"""
import uuid

from tests.conftest import API, register


def _email() -> str:
    return f"reuse-{uuid.uuid4().hex[:8]}@example.com"


def test_reused_refresh_token_revokes_the_whole_family(client):
    register(client, _email())
    old = client.cookies.get("refresh_token")
    assert client.post(f"{API}/auth/refresh").status_code == 200
    new = client.cookies.get("refresh_token")

    client.cookies.clear()
    client.cookies.set("refresh_token", old, path="/api/v1/auth")
    assert client.post(f"{API}/auth/refresh").status_code == 401      # 舊 token 被重用（可能被偷）

    client.cookies.clear()
    client.cookies.set("refresh_token", new, path="/api/v1/auth")
    assert client.post(f"{API}/auth/refresh").status_code == 401      # 整條鏈都撤銷了，連最新的也不能用
