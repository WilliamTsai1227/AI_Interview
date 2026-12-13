"""P3 硬化：登出後 access token 立即失效、清 cookie 的屬性與設定時一致、JWT 必須有 iss/aud、跨來源標頭、robots／security.txt。"""
import datetime as dt
import uuid

import jwt

from app.core.config import settings
from app.core.security import AUDIENCE, ISSUER
from tests.conftest import API, register


def _email() -> str:
    return f"p3-{uuid.uuid4().hex[:8]}@example.com"


def test_access_token_dies_on_logout_and_new_login_works(client):
    user, _ = register(client, (email := _email()))
    assert client.get(f"{API}/me", headers=user).status_code == 200
    r = client.post(f"{API}/auth/logout")
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert "refresh_token=" in cookie and "httponly" in cookie and "samesite=strict" in cookie and "path=/api/v1/auth" in cookie

    r = client.get(f"{API}/me", headers=user)
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_EXPIRED"

    tok = client.post(f"{API}/auth/login", json={"email": email, "password": "Passw0rd!x"}).json()["access_token"]
    assert client.get(f"{API}/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_tokens_without_issuer_or_audience_are_refused(client):
    _, uid = register(client, _email())
    now = dt.datetime.now(dt.timezone.utc)
    base = {"sub": uid, "amr": "google", "iat": now, "exp": now + dt.timedelta(minutes=5)}
    for extra in ({}, {"iss": ISSUER}, {"aud": AUDIENCE}, {"iss": "someone-else", "aud": AUDIENCE}, {"iss": ISSUER, "aud": "other"}):
        tok = jwt.encode({**base, **extra}, settings.jwt_secret, algorithm="HS256")
        assert client.get(f"{API}/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401, extra
    ok = jwt.encode({**base, "iss": ISSUER, "aud": AUDIENCE}, settings.jwt_secret, algorithm="HS256")
    assert client.get(f"{API}/me", headers={"Authorization": f"Bearer {ok}"}).status_code == 200


def test_cross_origin_headers(client):
    h = client.get("/api/v1/health").headers
    assert h["cross-origin-opener-policy"] == "same-origin" and h["cross-origin-resource-policy"] == "same-origin"


def test_robots_and_security_txt(client, monkeypatch):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and "Disallow: /api/" in r.text
    monkeypatch.setattr(settings, "support_email", "")
    assert client.get("/.well-known/security.txt").status_code == 404
    monkeypatch.setattr(settings, "support_email", "security@example.com")
    r = client.get("/.well-known/security.txt")
    assert r.status_code == 200 and "Contact: mailto:security@example.com" in r.text and "Expires: " in r.text
