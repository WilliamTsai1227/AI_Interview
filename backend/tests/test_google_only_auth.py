"""正式環境只用 Google 登入：密碼註冊／登入關閉、舊的密碼登入憑證失效、刪帳號改用 DELETE 確認。"""
import uuid

import pytest

from app.core import db
from app.core.config import Settings, settings
from app.core.security import create_access_token
from tests.conftest import API, google_headers, register


def _email() -> str:
    return f"gonly-{uuid.uuid4().hex[:8]}@example.com"


@pytest.fixture()
def google_only(monkeypatch):
    """在測試中途關掉密碼登入（之前用密碼建立的帳號與憑證要失效）。"""
    def off():
        monkeypatch.setattr(settings, "password_auth_enabled", False)
    return off


def test_password_register_and_login_are_closed(client, google_only):
    google_only()
    r = client.post(f"{API}/auth/register", json={"email": _email(), "password": "Passw0rd!x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PASSWORD_AUTH_DISABLED"
    r = client.post(f"{API}/auth/login", json={"email": _email(), "password": "Passw0rd!x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PASSWORD_AUTH_DISABLED"
    assert client.get(f"{API}/auth/providers").json()["password"] is False


def test_existing_password_sessions_stop_working(client, google_only):
    user, uid = register(client, _email())               # 密碼登入：access token amr=password、refresh cookie 是 password 鏈
    assert client.get(f"{API}/me", headers=user).status_code == 200
    google_only()
    assert client.get(f"{API}/me", headers=user).status_code == 401
    assert client.post(f"{API}/auth/refresh").status_code == 401
    # 同一個帳號用 Google 登入照常可用
    assert client.get(f"{API}/me", headers=google_headers(uid)).status_code == 200


def test_account_with_old_password_deletes_with_confirm(client, google_only):
    _, uid = register(client, _email())
    google_only()
    g = google_headers(uid)
    me = client.get(f"{API}/me", headers=g).json()
    assert me["user"]["has_password"] is False           # 前端改顯示「輸入 DELETE 確認」
    assert client.request("DELETE", f"{API}/me", headers=g, json={"confirm": "nope"}).status_code == 400
    assert client.request("DELETE", f"{API}/me", headers=g, json={"confirm": "DELETE"}).status_code == 202


def test_public_env_refuses_password_auth():
    s = Settings(env="prod", base_url="https://example.com", jwt_secret="x" * 40, cookie_secure=True,
                 password_auth_enabled=True)
    assert any("PASSWORD_AUTH_ENABLED" in p for p in s.security_problems())
    s.password_auth_enabled = False
    assert not any("PASSWORD_AUTH_ENABLED" in p for p in s.security_problems())


def test_google_token_unaffected_by_switch(client, google_only):
    google_only()
    async def make_user() -> str:
        async with db.connection() as conn:
            return str(await conn.fetchval(
                "INSERT INTO users (email, display_name, email_verified_at) VALUES ($1, 'g', now()) RETURNING id", _email()))
    uid = client.portal.call(make_user)
    assert client.get(f"{API}/me", headers=google_headers(uid)).status_code == 200
    pw = {"Authorization": f"Bearer {create_access_token(uuid.UUID(uid), 'password')}"}
    assert client.get(f"{API}/me", headers=pw).status_code == 401
