"""個人資料記住 GitHub 帳號；目標職缺可以只改公司名稱與職稱（不重新分析面試建議）。"""
import uuid

from app.modules.preps import service as preps
from tests.conftest import API, register

JD = ("資深後端工程師\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Kubernetes 與 Docker")


def test_profile_keeps_github_username(client):
    hd, _ = register(client, f"gh-{uuid.uuid4().hex[:8]}@example.com")
    assert client.get(f"{API}/career/profile", headers=hd).json()["github_username"] == ""
    r = client.put(f"{API}/career/profile", headers=hd, json={"github_username": "https://github.com/octocat/hello", "roles": ["後端工程師"]})
    assert r.status_code == 200, r.text
    assert r.json()["github_username"] == "octocat"
    p = client.get(f"{API}/career/profile", headers=hd).json()
    assert p["github_username"] == "octocat" and p["roles"] == ["後端工程師"]
    assert client.put(f"{API}/career/profile", headers=hd, json={"github_username": "not a name!"}).status_code == 400
    assert client.put(f"{API}/career/profile", headers=hd, json={"github_username": ""}).json()["github_username"] == ""


def test_rename_job_without_reanalysis(client, monkeypatch):
    hd, _ = register(client, f"rename-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post(f"{API}/targets", headers=hd, json={"raw_text": JD})
    assert r.status_code in (200, 202), r.text
    tid = r.json()["id"]
    calls = []
    monkeypatch.setattr(preps, "start_generation", lambda *a, **k: calls.append(a))
    r = client.patch(f"{API}/targets/{tid}", headers=hd, json={"job": {"company_name": " 亞洲軟體公司 ", "title": "AI 後端工程師"}})
    assert r.status_code == 200, r.text
    assert r.json()["job"]["company_name"] == "亞洲軟體公司" and r.json()["job"]["title"] == "AI 後端工程師"
    assert calls == []                      # 只改名稱：不重新分析、不扣次數
    assert client.patch(f"{API}/targets/{tid}", headers=hd, json={"job": {"company_name": "  "}}).status_code == 400
