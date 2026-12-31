"""履歷健檢：建立 → 初篩 → 直接給建議 →（選填）產生卡片 → 回答 → 重新整理建議；
以前的改寫流程（產生新版履歷 → 逐條決定 → Word → 存成新履歷）後端還留著，一起測。

開發模式（假 AI）執行，不會呼叫 OpenAI；背景工作由測試直接執行，不需要 worker。檔案儲存換成記憶體，不需要 MinIO。
需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_resume_revision.py -q
"""
import datetime as dt
import io
import uuid

import pytest

from app.ai.agents import revision as rv
from app.core import db
from app.core.config import settings
from app.modules.revisions import service
from app.workers import main as worker
from tests.conftest import API, register

JD = ("資深後端工程師\n公司：Acme Cloud\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Kubernetes 與 Docker")
PARSED = {"name": "王小明", "summary": "後端工程師 4 年", "years_experience": 4, "education": ["台灣大學 資訊工程學系"],
          "skills": ["Python", "FastAPI"], "projects": [], "achievements": [],
          "experiences": [{"org": "Acme", "title": "後端工程師", "start": "2021-03", "end": "", "bullets": ["負責訂單 API 開發"]}]}


@pytest.fixture()
def dev_ai(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")      # 假 AI


@pytest.fixture()
def files(monkeypatch):
    store: dict[str, bytes] = {}

    async def put(key, data, content_type):
        store[key] = data

    async def delete(*keys):
        for k in keys:
            store.pop(k, None)
    monkeypatch.setattr(service.storage, "put", put)
    monkeypatch.setattr(service.storage, "delete", delete)
    return store


def _drain(client, since: dt.datetime, kinds: tuple[str, ...] | None = None, rounds: int = 10) -> None:
    async def run_once() -> int:
        async with db.connection() as conn:
            jobs = await conn.fetch(
                """SELECT id, kind, payload FROM background_jobs WHERE status IN ('queued','retrying') AND created_at >= $1
                      AND ($2::text[] IS NULL OR kind = ANY($2)) ORDER BY id""", since, list(kinds) if kinds else None)
        for j in jobs:
            await worker.HANDLERS[j["kind"]](j["payload"])
            async with db.connection() as conn:
                await conn.execute("UPDATE background_jobs SET status = 'succeeded', finished_at = now() WHERE id = $1", j["id"])
        return len(jobs)
    for _ in range(rounds):
        if not client.portal.call(run_once):
            return


def _resume(client, uid: str, status: str = "parsed") -> str:
    async def ins() -> str:
        async with db.connection() as conn:
            return str(await conn.fetchval(
                """INSERT INTO resumes (user_id, filename, mime_type, size_bytes, file_key, sha256, is_primary, parse_status, parsed_json, parsed_text)
                   VALUES ($1, '履歷.pdf', 'application/pdf', 100, $2, $3,
                           NOT EXISTS (SELECT 1 FROM resumes WHERE user_id = $1 AND is_primary), $4, $5, $6) RETURNING id""",
                uuid.UUID(uid), f"users/{uid}/resumes/x.pdf", uuid.uuid4().hex, status, PARSED if status == "parsed" else None,
                "王小明\nwang@example.com\n後端工程師" if status == "parsed" else None))
    return client.portal.call(ins)


def _advised(client, since: dt.datetime, user: dict, rid: str) -> dict:
    _drain(client, since, ("screen_revision", "build_revision_advice"))
    return client.get(f"{API}/resume-revisions/{rid}", headers=user).json()


def _with_cards(client, since: dt.datetime, user: dict, rid: str) -> dict:
    """直接給建議之後，選擇「回答幾題補充」產生卡片。"""
    assert _advised(client, since, user, rid)["status"] == "advised"
    assert client.post(f"{API}/resume-revisions/{rid}/questions", headers=user).json()["status"] == "carding"
    _drain(client, since, ("build_revision_cards",))
    return client.get(f"{API}/resume-revisions/{rid}", headers=user).json()


# ---------- 純函式 ----------
def test_final_lines_applies_decisions():
    result = {"name": "小明", "headline": "", "contact": "", "sections": [{"title": "經歷", "entries": [{"title": "Acme", "meta": "", "lines": [
        {"id": "a", "text": "主導訂單 API 重構", "change": "edit", "original": "負責訂單 API", "reason": "", "card": -1},
        {"id": "b", "text": "用 Kubernetes 部署 12 個服務", "change": "new", "original": "", "reason": "", "card": 0},
        {"id": "c", "text": "維護 CI", "change": "keep", "original": "", "reason": "", "card": -1}]}]}]}
    doc = service.final_lines(result, {})
    assert doc["sections"][0]["entries"][0]["lines"] == ["主導訂單 API 重構", "用 Kubernetes 部署 12 個服務", "維護 CI"]
    doc = service.final_lines(result, {"a": {"accept": False}, "b": {"accept": False}, "c": {"accept": True, "text": "維護 [幾條] CI 流程"}})
    assert doc["sections"][0]["entries"][0]["lines"] == ["負責訂單 API", "維護 [幾條] CI 流程"]
    assert service._placeholders(doc) == 1


def test_answers_text_marks_skipped_as_unknown():
    cards = [{"kind": "gap", "context": "職缺要 Kubernetes", "question": "用過嗎？"}, {"kind": "missing", "context": "", "question": "還有嗎？"}]
    txt = rv.answers_text(cards, {"0": {"choice": "沒有", "text": "", "skipped": False}, "1": {"skipped": True}})
    assert "答：沒有" in txt and "跳過" in txt


def test_choices_follow_card_rules():
    multi = {"multi": True, "options": [{"label": "工作上用過", "exclusive": False}, {"label": "個人專案用過", "exclusive": False},
                                        {"label": "沒有", "exclusive": True}]}
    single = {"multi": False, "options": multi["options"]}
    assert service._choices(multi, {"choices": ["個人專案用過", "工作上用過", "亂填"]}) == ["工作上用過", "個人專案用過"]
    assert service._choices(multi, {"choices": ["工作上用過", "沒有"]}) == ["沒有"]
    assert service._choices(single, {"choices": ["個人專案用過", "工作上用過"]}) == ["工作上用過"]
    assert service._choices(single, {"choice": "沒有"}) == ["沒有"]             # 舊版前端
    assert service._choices(multi, {"choice": "亂填"}) == []


def test_docx_builds():
    import docx
    data = service.build_docx({"name": "小明", "headline": "後端工程師", "contact": "a@b.c",
                               "sections": [{"title": "技能", "entries": [{"title": "", "meta": "", "lines": ["Python、FastAPI"]}]}]})
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    assert "小明" in text and "Python、FastAPI" in text


# ---------- 完整流程 ----------
def test_revision_flow(client, dev_ai, files):
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rid_resume = _resume(client, uid)
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)

    r = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "target_ids": [tid], "goal": "target"})
    assert r.status_code == 202, r.text
    rev = r.json()
    assert rev["status"] == "carding" and rev["jobs"][0]["company_name"]
    rev = _with_cards(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["cards"]
    cards = rev["cards"]
    gap = next(i for i, c in enumerate(cards) if c["kind"] == "gap")
    missing = next(i for i, c in enumerate(cards) if c["kind"] == "missing")

    # 回答：亂填的選項會被清掉、超出範圍的卡片序號會被忽略
    answers = {str(gap): {"choice": cards[gap]["options"][0]["label"], "text": "在 Acme 用來部署 12 個服務"},
               str(missing): {"choice": "亂填", "text": "做了 AI 模擬面試網站"}, "99": {"text": "x"}}
    for i in range(len(cards)):
        answers.setdefault(str(i), {"skipped": True})
    rev = client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers}).json()
    assert "99" not in rev["answers"] and rev["answers"][str(missing)]["choice"] is None
    assert rev["answers"][str(gap)]["text"] == "在 Acme 用來部署 12 個服務"
    # 缺口卡可以複選；選了兩個存成兩個，choice 是連起來的字（整份回送也放得下）
    assert cards[gap]["multi"] and any(o["exclusive"] for o in cards[gap]["options"])
    answers[str(gap)] = {"choices": ["個人專案用過", "工作上用過"], "text": "在 Acme 用來部署 12 個服務"}
    rev = client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers}).json()
    assert rev["answers"][str(gap)]["choices"] == ["工作上用過", "個人專案用過"]
    assert rev["answers"][str(gap)]["choice"] == "工作上用過、個人專案用過"
    assert client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": rev["answers"]}).status_code == 200
    assert not next(c for c in cards if c["kind"] == "quantify")["multi"]

    rev = client.post(f"{API}/resume-revisions/{rev['id']}/generate", headers=user).json()
    assert rev["status"] == "generating"
    # 產生中不能再改回答
    assert client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": {}}).status_code == 409
    _drain(client, since, ("build_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "ready"
    lines = [ln for s in rev["result"]["sections"] for e in s["entries"] for ln in e["lines"]]
    new = [ln for ln in lines if ln["change"] == "new"]
    assert any("12 個服務" in ln["text"] for ln in new) and all(ln["id"] for ln in lines)

    # 還原一條新增、改寫一條
    keep = next(ln for ln in lines if ln["change"] == "keep")
    dec = {new[0]["id"]: {"accept": False}, keep["id"]: {"text": "主導訂單 API 開發，服務 [多少] 位使用者"}, "nope": {"accept": False}}
    rev = client.put(f"{API}/resume-revisions/{rev['id']}/decisions", headers=user, json={"decisions": dec}).json()
    assert set(rev["decisions"]) == {new[0]["id"], keep["id"]} and rev["placeholders"] == 1

    d = client.get(f"{API}/resume-revisions/{rev['id']}/docx", headers=user)
    assert d.status_code == 200 and d.headers["content-type"].startswith(service.DOCX)
    import docx
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(d.content)).paragraphs)
    assert "服務 [多少] 位使用者" in text and new[0]["text"] not in text

    # 存成新履歷（設為主要）：原本那份不動，多一份 docx、等待解析
    rev = client.post(f"{API}/resume-revisions/{rev['id']}/save", headers=user, json={"set_primary": True}).json()
    saved = rev["saved_resume"]
    assert saved and saved["parse_status"] == "pending" and len(files) == 1
    items = client.get(f"{API}/resumes", headers=user).json()["items"]
    assert {x["id"] for x in items} == {rid_resume, saved["id"]}
    assert next(x for x in items if x["id"] == saved["id"])["is_primary"]

    hist = client.get(f"{API}/resume-revisions", headers=user).json()["items"]
    assert hist[0]["id"] == rev["id"] and hist[0]["status"] == "ready"


def test_revision_without_jobs_has_no_gap_cards(client, dev_ai):
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rev = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": _resume(client, uid), "goal": "refresh"}).json()
    rev = _with_cards(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["jobs"] == []
    assert all(c["kind"] != "gap" for c in rev["cards"])


def test_revision_rejects_unparsed_resume_and_other_users(client, dev_ai):
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    other, _ = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": _resume(client, uid, "parsing")})
    assert r.status_code == 409 and r.json()["error"]["code"] == "RESOURCE_NOT_READY"
    rid = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": _resume(client, uid)}).json()["id"]
    assert client.get(f"{API}/resume-revisions/{rid}", headers=other).status_code == 404
    # 還沒完成不能下載、不能存
    assert client.get(f"{API}/resume-revisions/{rid}/docx", headers=user).status_code == 409


# ---------- GitHub 作品 ----------
REVIEW = {"purpose": "AI 模擬面試網站", "architecture": "FastAPI＋PostgreSQL＋arq worker", "tech_stack": ["Python", "FastAPI", "PostgreSQL"],
          "skills": [{"skill": "背景工作", "evidence": "backend/app/workers/queue.py 用 outbox"}], "practices": ["有測試"],
          "highlights": ["用 outbox＋arq 做可靠的背景工作"], "weaknesses": [], "maturity": "可上線的完整產品"}


def _evidence(url: str) -> dict:
    name = url.removeprefix("https://github.com/")
    if name.endswith("private-thing"):
        return {"url": url, "status": "failed", "error": "找不到這個 repo，可能是私人 repo 或網址打錯"}
    return {"url": url, "status": "ok", "kind": "repo", "files_read": ["a.py", "b.py"], "readme_read": True, "commits_read": 3,
            "repo": {"full_name": name, "url": url, "pushed_at": "2026-11-01T00:00:00Z", "languages": {"Python": 100}}, "analysis": REVIEW}


def test_revision_reads_github_and_writes_projects(client, dev_ai, monkeypatch):
    read = []

    async def fake_read(links, user_id):
        read.append(list(links))
        return [_evidence(u) for u in links]
    monkeypatch.setattr(service.career, "read_portfolio", fake_read)
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rid_resume = _resume(client, uid)

    # 只收 GitHub repo 網址；同一個 repo 不同寫法算一個
    bad = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "portfolio_links": ["https://gitlab.com/a/b"]})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    bad = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "portfolio_links": ["github.com/someone"]})
    assert bad.status_code == 400
    r = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "portfolio_links": [
        "github.com/me/ai-interview", "https://github.com/me/ai-interview/", "https://github.com/me/private-thing"]})
    assert r.status_code == 202, r.text
    rev = r.json()
    assert rev["setup"]["portfolio_links"] == ["https://github.com/me/ai-interview", "https://github.com/me/private-thing"]
    async def queue_of() -> str:
        async with db.connection() as conn:
            return await conn.fetchval("SELECT queue FROM background_jobs WHERE kind = 'screen_revision' AND payload->>'revision_id' = $1",
                                       rev["id"])
    assert client.portal.call(queue_of) == "default"         # 要先讀 GitHub：放逾時比較長的佇列

    rev = _with_cards(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["stage"] is None
    assert [p["status"] for p in rev["portfolio"]] == ["ok", "failed"] and rev["portfolio"][0]["files_read"] == 2
    assert "analysis" not in rev["portfolio"][0]                 # 完整審閱不回給前端
    first = rev["cards"][0]
    assert first["kind"] == "portfolio" and first["repo"] == "me/ai-interview" and "AI 模擬面試網站" in first["context"]
    assert sum(c["kind"] == "portfolio" for c in rev["cards"]) == 1          # 沒讀到的 repo 不出卡

    answers = {str(i): {"skipped": True} for i in range(len(rev["cards"]))}
    answers["0"] = {"choice": first["options"][0]["label"], "text": "有 50 位使用者"}
    client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers})
    client.post(f"{API}/resume-revisions/{rev['id']}/generate", headers=user)
    _drain(client, since, ("build_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "ready"
    proj = next(s for s in rev["result"]["sections"] if s["title"] == "專案")
    assert proj["entries"][0]["title"] == "ai-interview"
    assert all(ln["change"] == "new" and ln["card"] == 0 for ln in proj["entries"][0]["lines"])
    assert len(read) == 1                                         # 產生履歷時沿用讀過的結果，不重讀


def test_revision_github_repo_not_added_when_declined(client, dev_ai, monkeypatch):
    async def fake_read(links, user_id):
        return [_evidence(u) for u in links]
    monkeypatch.setattr(service.career, "read_portfolio", fake_read)
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rev = client.post(f"{API}/resume-revisions", headers=user,
                      json={"resume_id": _resume(client, uid), "portfolio_links": ["github.com/me/ai-interview"]}).json()
    rev = _with_cards(client, since, user, rev["id"])
    answers = {str(i): {"skipped": True} for i in range(len(rev["cards"]))}
    answers["0"] = {"choice": "不要放"}
    client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers})
    client.post(f"{API}/resume-revisions/{rev['id']}/generate", headers=user)
    _drain(client, since, ("build_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert all(s["title"] != "專案" for s in rev["result"]["sections"])


def test_github_repos_lists_public_repos(client, monkeypatch):
    async def fake_profile(owner):
        if owner == "ghost":
            raise service.github.ReadError("找不到這個 repo，可能是私人 repo 或網址打錯")
        return {"repos": [{"name": "ai-interview", "url": f"https://github.com/{owner}/ai-interview", "description": "", "language": "Python",
                           "stars": 3, "pushed_at": "2026-11-01T00:00:00Z"}]}
    monkeypatch.setattr(service.github, "read_profile", fake_profile)
    user, _ = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    r = client.get(f"{API}/resume-revisions/github-repos", headers=user, params={"owner": "https://github.com/me"})
    assert r.status_code == 200 and r.json()["owner"] == "me" and r.json()["repos"][0]["name"] == "ai-interview"
    assert client.get(f"{API}/resume-revisions/github-repos", headers=user, params={"owner": "@me"}).json()["owner"] == "me"
    r = client.get(f"{API}/resume-revisions/github-repos", headers=user, params={"owner": "ghost"})
    assert r.status_code == 400 and "找不到這個 GitHub 帳號" in r.json()["error"]["message"]
    assert client.get(f"{API}/resume-revisions/github-repos", headers=user, params={"owner": "bad name!"}).status_code == 400


# ---------- 刪減與初篩檢查 ----------
def test_final_lines_remove_and_drop_empty_entry():
    result = {"name": "小明", "headline": "", "contact": "", "sections": [{"title": "經歷", "entries": [
        {"title": "舊公司", "meta": "2010", "lines": [{"id": "a", "text": "打工", "change": "remove", "original": "", "reason": "", "card": 3}]},
        {"title": "學歷：台大", "meta": "", "lines": []}]}]}
    doc = service.final_lines(result, {})
    assert [e["title"] for e in doc["sections"][0]["entries"]] == ["學歷：台大"]        # 整段都刪掉 → 標題也拿掉
    doc = service.final_lines(result, {"a": {"accept": False}})                       # 保留這條
    assert doc["sections"][0]["entries"][0]["lines"] == ["打工"]


def test_rule_checks_find_personal_info_and_placeholders():
    from app.ai.knowledge import resume_screening as rs
    doc = {"name": "小明", "headline": "", "contact": "0912-345-678", "sections": [{"title": "工作經歷", "entries": [
        {"title": "工程師｜Acme", "meta": "", "lines": ["身分證 A123456789", "提升 [多少] 倍", "認真負責"]}]}]}
    titles = [x["title"] for x in rs.rule_checks(doc, language="zh", length="one")]
    assert "還有 1 個 [待補] 沒填" in titles and "沒有 Email" in titles and "有身分證字號" in titles
    assert "有經歷沒寫期間" in titles and "有填充詞" in titles
    assert rs.keywords_present(["FastAPI", "fastapi", "Kubernetes"], "用 FastAPI 開發") == [
        {"keyword": "FastAPI", "present": True}, {"keyword": "Kubernetes", "present": False}]


def test_revision_prune_cards_and_review(client, dev_ai):
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rid_resume = _resume(client, uid)
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    rev = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "target_ids": [tid]}).json()
    rev = _with_cards(client, since, user, rev["id"])
    kinds = [c["kind"] for c in rev["cards"]]
    assert kinds[-1] == "trim" and kinds[-2] == "prune"            # 先補再刪，最後讓使用者自己說要刪什麼
    prune = len(kinds) - 2
    assert rev["cards"][prune]["quote"] == "負責訂單 API 開發" and [o["label"] for o in rev["cards"][prune]["options"]] == ["刪掉", "縮成一句", "保留"]

    answers = {str(i): {"skipped": True} for i in range(len(kinds))}
    answers[str(prune)] = {"choice": "刪掉"}
    client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers})
    client.post(f"{API}/resume-revisions/{rev['id']}/generate", headers=user)
    _drain(client, since, ("build_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "ready" and rev["review_status"] == "pending"     # 新版好了就排初篩檢查
    removed = [ln for s in rev["result"]["sections"] for e in s["entries"] for ln in e["lines"] if ln["change"] == "remove"]
    assert removed and removed[0]["text"] == "負責訂單 API 開發" and removed[0]["card"] == prune
    d = client.get(f"{API}/resume-revisions/{rev['id']}/docx", headers=user)
    import docx
    assert "負責訂單 API 開發" not in "\n".join(p.text for p in docx.Document(io.BytesIO(d.content)).paragraphs)

    _drain(client, since, ("review_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    v = rev["review"]
    assert rev["review_status"] == "ready" and not rev["review_stale"]
    assert v["verdict"] in ("pass", "borderline", "reject") and 0 <= v["score_after"] <= 100
    assert any(k["present"] is False for k in v["keywords"])                  # 職缺的 Kubernetes 履歷沒寫
    assert any(i["perspective"] == "check" and i["title"] == "沒有 Email" for i in v["issues"])
    assert any(i["line_id"] for i in v["issues"] if i["perspective"] != "check")   # 審閱指的那一條對應得到

    # 改過之後提示重新檢查；重新檢查後不再過期
    line = next(ln for s in rev["result"]["sections"] for e in s["entries"] for ln in e["lines"] if ln["change"] == "keep")
    rev = client.put(f"{API}/resume-revisions/{rev['id']}/decisions", headers=user, json={"decisions": {line["id"]: {"text": "改過的內容"}}}).json()
    assert rev["review_stale"]
    rev = client.post(f"{API}/resume-revisions/{rev['id']}/review", headers=user).json()
    assert rev["review_status"] == "pending"
    _drain(client, since, ("review_revision",))
    assert not client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()["review_stale"]


def test_advice_first_then_optional_questions(client, dev_ai):
    """履歷健檢：初篩後直接給建議，不用先回答問題；想要更準再回答卡片、重新整理建議。"""
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rid_resume = _resume(client, uid)
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    rev = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": rid_resume, "target_ids": [tid], "goal": "target"}).json()
    assert rev["status"] == "carding"
    _drain(client, since, ("screen_revision",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "advising" and rev["cards"] is None          # 初篩完直接整理建議，不產生卡片
    s = rev["screening"]
    assert s["verdict"] in ("pass", "borderline", "reject") and 0 <= s["score"] <= 100 and s["issues"]
    assert all(i["perspective"] in ("hr", "manager", "check") for i in s["issues"])
    # 引用的原文一定出自原履歷（假 AI 引用「負責訂單 API 開發」，原文沒有就清空）
    assert all(not i["quote"] or i["quote"] in "負責訂單 API 開發" for i in s["issues"])

    rev = _advised(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["advice"]["items"] and rev["result"] is None
    assert all(i["card"] == -1 for i in rev["advice"]["items"])
    # 還沒有卡片：不能存回答；沒有補充回答時重按建議不會重做
    assert client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": {}}).status_code == 409
    assert client.post(f"{API}/resume-revisions/{rev['id']}/advise", headers=user).json()["status"] == "advised"

    # 選填：回答幾題補充
    rev = _with_cards(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["cards"] and rev["advice"]["items"]
    assert client.post(f"{API}/resume-revisions/{rev['id']}/questions", headers=user).json()["cards"] == rev["cards"]   # 再按沿用
    answers = {str(i): {"skipped": True} for i in range(len(rev["cards"]))}
    missing = next(i for i, c in enumerate(rev["cards"]) if c["kind"] == "missing")
    answers[str(missing)] = {"text": "做了 AI 模擬面試網站，有 50 位使用者"}
    client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": answers})

    rev = client.post(f"{API}/resume-revisions/{rev['id']}/advise", headers=user).json()
    assert rev["status"] == "advising"
    assert client.post(f"{API}/resume-revisions/{rev['id']}/advise", headers=user).json()["status"] == "advising"     # 重按不重排
    _drain(client, since, ("build_revision_advice",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "advised" and rev["result"] is None
    assert any("50 位使用者" in i["example"] and i["card"] == missing for i in rev["advice"]["items"])


def test_advice_failure_can_retry(client, dev_ai, monkeypatch):
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"rev-{uuid.uuid4().hex[:8]}@example.com")
    rev = client.post(f"{API}/resume-revisions", headers=user, json={"resume_id": _resume(client, uid), "goal": "refresh"}).json()

    async def boom(**_):
        raise RuntimeError("模型逾時")
    monkeypatch.setattr(service.rv, "advise", boom)
    rev = _advised(client, since, user, rev["id"])
    assert rev["status"] == "failed" and rev["screening"] and rev["advice"] is None
    monkeypatch.undo()
    monkeypatch.setattr(settings, "openai_api_key", "")
    assert client.post(f"{API}/resume-revisions/{rev['id']}/advise", headers=user).json()["status"] == "carding"    # 從頭再跑，初篩沿用
    rev = _advised(client, since, user, rev["id"])
    assert rev["status"] == "advised" and rev["advice"]["items"]
    before = rev["advice"]

    # 補充回答後重新整理建議失敗：退回原本的建議，不算整次失敗
    rev = _with_cards(client, since, user, rev["id"])
    client.put(f"{API}/resume-revisions/{rev['id']}/answers", headers=user, json={"answers": {"0": {"text": "補充"}}})
    monkeypatch.setattr(service.rv, "advise", boom)
    client.post(f"{API}/resume-revisions/{rev['id']}/advise", headers=user)
    _drain(client, since, ("build_revision_advice",))
    rev = client.get(f"{API}/resume-revisions/{rev['id']}", headers=user).json()
    assert rev["status"] == "advised" and rev["advice"] == before and "模型逾時" in rev["error"]
