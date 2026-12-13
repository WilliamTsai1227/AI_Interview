"""使用者網址與名稱欄位的寫入檢查：source_url、portfolio_links 共用同一套規則，內網／metadata／混淆寫法一律 400 且不儲存。"""
import uuid

import pytest

from app.core import urls
from tests.conftest import API, register

JD = "後端工程師\n公司：Acme\n工作內容：\n- 維護 API\n條件要求：\n- Python"

# 2026-12-13 SSRF 深入輪的驗收清單，加上幾種常見的變形
UNSAFE = [
    "http://127.0.0.1:8000/health",
    "http://169.254.169.254/latest/meta-data/",
    "http://localhost/admin",
    "https://example.com@evil.example/",
    "http://0x7f000001/",
    "http://2130706433/",
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",
    "http://0177.0.0.1/",
    "http://127.1/",
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://100.64.0.1/",
    "http://redis:6379/",
    "http://minio.ai-interview.svc.cluster.local:9000/",
    "http://metadata.google.internal/",
    "http://printer.local/",
    "http://example.com:99999/",
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "file:///etc/passwd",
    "gopher://example.com/",
    "//evil.example/",
]


@pytest.mark.parametrize("url", UNSAFE)
def test_unsafe_urls_rejected(url):
    with pytest.raises(urls.UnsafeUrl):
        urls.public_url(url)
    with pytest.raises(urls.UnsafeUrl):
        urls.public_url(url, assume_https=True)


def test_public_urls_kept(monkeypatch):
    assert urls.public_url("https://www.104.com.tw/job/abc?x=1") == "https://www.104.com.tw/job/abc?x=1"
    assert urls.public_url("http://8.8.8.8/") == "http://8.8.8.8/"
    assert urls.public_url("github.com/octocat", assume_https=True) == "https://github.com/octocat"
    monkeypatch.setattr(urls.settings, "base_url", "https://ai-interview.live")
    with pytest.raises(urls.UnsafeUrl):
        urls.public_url("https://ai-interview.live/api/v1/health")


def test_target_source_url_rejected_and_not_stored(client):
    user, _ = register(client, f"url-{uuid.uuid4().hex[:8]}@example.com")
    for u in ("http://169.254.169.254/latest/meta-data/", "http://0x7f000001/", "https://example.com@evil.example/"):
        r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD, "source_url": u})
        assert r.status_code == 400, (u, r.text)
    assert client.get(f"{API}/targets", headers=user).json()["items"] == []

    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD, "source_url": "https://www.104.com.tw/job/1"}).json()["id"]
    r = client.patch(f"{API}/targets/{tid}", headers=user, json={"source_url": "http://[::1]/"})
    assert r.status_code == 400
    assert client.patch(f"{API}/targets/{tid}", headers=user, json={"source_url": ""}).status_code == 200


def test_portfolio_links_rejected_not_prefixed(client):
    user, _ = register(client, f"url-{uuid.uuid4().hex[:8]}@example.com")
    for bad in ("javascript:alert(1)", "data:text/html,x", "http://127.0.0.1:8000/health", "http://169.254.169.254/"):
        r = client.put(f"{API}/career/profile", headers=user, json={"portfolio_links": [bad]})
        assert r.status_code == 400, (bad, r.text)
    assert client.get(f"{API}/career/profile", headers=user).json()["portfolio_links"] == []

    r = client.put(f"{API}/career/profile", headers=user,
                   json={"portfolio_links": ["github.com/octocat", " https://github.com/octocat ", "https://me.dev/work"]})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/career/profile", headers=user).json()["portfolio_links"] == [
        "https://github.com/octocat", "https://me.dev/work"]


def test_names_reject_angle_brackets(client):
    user, _ = register(client, f"url-{uuid.uuid4().hex[:8]}@example.com")
    assert client.patch(f"{API}/me", headers=user, json={"display_name": "<img src=x onerror=alert(1)>"}).status_code == 400
    assert client.patch(f"{API}/me", headers=user, json={"display_name": "小明 & 小華"}).status_code == 200

    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    r = client.patch(f"{API}/targets/{tid}", headers=user, json={"job": {"company_name": "<script>x</script>"}})
    assert r.status_code == 400
    assert client.patch(f"{API}/targets/{tid}", headers=user, json={"job": {"company_name": "Acme 雲端"}}).status_code == 200
