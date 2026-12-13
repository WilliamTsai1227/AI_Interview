"""HSTS：BASE_URL 是 HTTPS（正式環境）時才送 Strict-Transport-Security；本機 HTTP 不送。"""
import importlib

from app.core import http_guard
from app.core.config import settings


def _headers_for(monkeypatch, base_url: str) -> dict[bytes, bytes]:
    monkeypatch.setattr(settings, "base_url", base_url)
    try:
        return dict(importlib.reload(http_guard).HEADERS)
    finally:
        monkeypatch.undo()
        importlib.reload(http_guard)


def test_hsts_only_over_https(monkeypatch):
    prod = _headers_for(monkeypatch, "https://ai-interview.live")
    assert prod[b"strict-transport-security"] == b"max-age=31536000"
    assert b"strict-transport-security" not in _headers_for(monkeypatch, "http://localhost:8009")


def test_local_responses_have_no_hsts(client):
    r = client.get("/api/v1/health")
    assert "strict-transport-security" not in r.headers and r.headers["x-frame-options"] == "DENY"
