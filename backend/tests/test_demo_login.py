"""本機 Demo 登入：旗標關閉回 404、正式環境無法啟用、開啟時能登入固定使用者。

需要 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_demo_login.py -q
"""
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.modules.auth.demo import DEMO_DISPLAY_NAME, DEMO_EMAIL


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(settings, "rate_limits_enabled", False)
    monkeypatch.setattr(settings, "env", "dev")
    with TestClient(app, base_url="http://localhost:8009") as c:
        yield c


def test_demo_route_hidden_when_flag_off(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_login_enabled", False)
    assert settings.demo_login_active is False
    assert client.get("/api/v1/auth/providers").json()["demo"] is False
    r = client.post("/api/v1/auth/demo/login")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("env_name", ["prod", "production"])
def test_demo_cannot_be_enabled_outside_dev(monkeypatch, capsys, env_name):
    monkeypatch.setattr(settings, "env", env_name)
    monkeypatch.setattr(settings, "demo_login_enabled", True)
    assert settings.demo_login_active is False
    with TestClient(app, base_url="http://localhost:8009") as c:
        assert c.get("/api/v1/auth/providers").json()["demo"] is False
        r = c.post("/api/v1/auth/demo/login")
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "NOT_FOUND"
    assert "demo_login_disabled" in capsys.readouterr().out


def test_demo_login_issues_same_session_shape(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_login_enabled", True)
    assert client.get("/api/v1/auth/providers").json()["demo"] is True
    r = client.post("/api/v1/auth/demo/login")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["email"] == DEMO_EMAIL
    assert body["user"]["display_name"] == DEMO_DISPLAY_NAME
    assert body["access_token"]
    assert "refresh_token=" in r.headers["set-cookie"].lower()
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200, me.text
    assert me.json()["user"]["id"] == body["user"]["id"]
    client.cookies.clear()
    again = client.post("/api/v1/auth/demo/login")
    assert again.status_code == 200
    assert again.json()["user"]["id"] == body["user"]["id"]
