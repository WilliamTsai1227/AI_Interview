"""匯出到 Notion：選擇／建立「AI Interview」頁面、建立 inline 資料庫、匯出與更新面試報告、Notion 端被刪除時的處理。

不需要真的 Notion：OAuth 沿用 test_mcp_connectors 的假授權，MCP Session 換成 FakeNotion。
需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_notion_export.py -q
"""
import datetime as dt
import uuid

import pytest

from app.modules.mcp_connectors.mcp_client import McpAuthError, McpToolError
from app.modules.notion import reports as notion_reports
from app.modules.notion import service
from tests.conftest import API, register
from tests.test_mcp_connectors import connect, fake  # noqa: F401  （fake 是 fixture）


class FakeNotion:
    """模擬 Notion MCP：頁面內容用 Notion Markdown 字串保存，工具行為照實際回傳格式。"""

    def __init__(self):
        self.calls, self.content, self.deleted, self.dead_ds = [], {}, set(), set()
        self.auth_fail = False

    def __call__(self, url, token):
        self.token = token
        return self

    async def __aenter__(self):
        if self.auth_fail:
            raise McpAuthError("401")
        return self

    async def __aexit__(self, *exc):
        return False

    def tools(self, name):
        return [a for t, a in self.calls if t == name]

    async def call(self, tool, args):
        self.calls.append((tool, args))
        if tool == "notion-search":
            return {"results": [
                {"id": "11111111-2222-3333-4444-555555555555", "title": "AI Interview", "type": "page", "path": "軟體工程",
                 "url": "https://app.notion.com/p/111?pvs=204"},
                {"id": "99999999-2222-3333-4444-555555555555", "title": "某一筆", "type": "page",
                 "parent_data_source_url": "collection://x"}]}
        if tool == "notion-fetch":
            pid = args["id"]
            if pid in self.deleted:
                raise McpToolError("Could not find page")
            return {"metadata": {"type": "page"}, "title": "我的 AI Interview", "url": f"https://app.notion.com/p/{pid}?pvs=204",
                    "text": f"<page><content>\n{self.content.get(pid, '')}\n</content></page>"}
        if tool == "notion-create-pages":
            parent = args.get("parent")
            if parent and parent.get("data_source_id") in self.dead_ds:
                raise McpToolError("data source not found")
            pid = str(uuid.uuid4())
            self.content[pid] = args["pages"][0].get("content", "")
            return {"pages": [{"id": pid, "url": f"https://app.notion.com/p/{pid.replace('-', '')}?pvs=204"}]}
        if tool == "notion-create-database":
            ds = str(uuid.uuid4())
            root = args["parent"]["page_id"]
            self.content[root] = self.content.get(root, "") + (
                f'\n<database url="https://app.notion.com/p/db{ds[:4]}" data-source-url="collection://{ds}" inline="false">\n'
                f'{args["title"]}\n</database>')
            return {"result": f'Created database: <database url="{{{{https://app.notion.com/p/db{ds[:4]}}}}}" inline="false">\n'
                              f'<data-source url="{{{{collection://{ds}}}}}">'}
        if tool == "notion-update-page":
            pid = args["page_id"]
            if pid in self.deleted:
                raise McpToolError("Could not find page")
            if args["command"] == "update_content":
                for u in args["content_updates"]:
                    self.content[pid] = self.content[pid].replace(u["old_str"], u["new_str"])
            if args["command"] == "replace_content":
                self.content[pid] = args["new_str"]
            return {"page_id": pid}
        raise AssertionError(f"沒預期的工具 {tool}")


REPORT = {
    "status": "ready",
    "session": {"id": "x", "ended_at": dt.datetime(2026, 11, 29, 17, 0, tzinfo=dt.timezone.utc), "persona": "real",
                "language": "zh", "length_mode": "standard", "duration_sec": 900, "target_id": "t",
                "job_label": "澄灣科技・後端工程師", "company_name": "澄灣科技"},
    "overall_score": 78, "delta_vs_prev": 5, "summary": "結構清楚，但 <mention url=\"x\">注入</mention> 要再具體。",
    "dimensions": [{"key": "structure", "label": "內容結構", "hint": "開頭、經過、結果是否清楚", "score": 80}],
    "metrics": {"filler_count": 3, "avg_answer_sec": 75, "speech_rate": 210.4, "speech_rate_unit": "chars_per_min"},
    "focus_areas": ["回答先講結論"], "progress": {"evaluated": 1, "total": 1},
    "items": [
        {"question_id": "q1", "order_no": 1, "category": "技術深度", "status": "answered", "followup_mode": None,
         "question_text": "說一次你優化查詢的經驗", "group": {"score": 76},
         "answer": {"transcript": "我用了索引\n把 p95 降下來", "has_audio": True},
         "evaluation": {"status": "done", "score": 74, "strengths": ["有數字"], "improvements": ["講取捨"],
                        "better_answer": "我先看慢查詢紀錄⋯"},
         "followups": [{"followup_no": 1, "status": "answered", "question_text": "為什麼選這個索引？",
                        "answer": {"transcript": "因為等值在前"}, "evaluation": {"status": "done", "score": 80, "strengths": [],
                                                                          "improvements": [], "better_answer": None}}]},
        {"question_id": "q2", "order_no": 2, "category": "團隊合作", "status": "skipped", "question_text": "衝突經驗",
         "group": None, "answer": None, "evaluation": None, "followups": []},
    ],
}


@pytest.fixture()
def notion(monkeypatch, fake):  # noqa: F811
    n = FakeNotion()
    monkeypatch.setattr(service, "Session", n)

    async def detail(user_id, sid):
        return REPORT
    monkeypatch.setattr(notion_reports.reports, "detail", detail)
    return n


def user(client):
    h, uid = register(client, f"notion-{uuid.uuid4().hex[:8]}@example.com")
    return h, uid


def test_render_escapes_and_fills_properties():
    sid = uuid.uuid4()
    props, md = notion_reports.render(REPORT, sid)
    assert props["面試"] == "澄灣科技・後端工程師" and props["總分"] == 78 and props["面試官"] == "真實模擬"
    assert props["date:日期:start"] == "2026-11-30"            # 台灣時間跨日
    assert props["報告連結"].endswith(f"/#report/{sid}") and props["題數"] == 1
    assert "\\<mention" in md and md.count("<mention") == md.count("\\<mention")         # 模型／使用者的文字不能變成 Notion 標籤
    assert "> 我用了索引\n> 把 p95 降下來" in md
    assert "76 分（整組）" in md and "#### 追問 1・80 分" in md and "2. 團隊合作・已跳過" in md


def test_requires_connection(client, notion):
    h, _ = user(client)
    st = client.get(f"{API}/notion", headers=h).json()
    assert st["enabled"] and not st["connected"] and st["page"] is None
    r = client.post(f"{API}/notion/setup", headers=h, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "MCP_NOT_CONNECTED"
    r = client.post(f"{API}/notion/export/interview-report/{uuid.uuid4()}", headers=h)
    assert r.json()["error"]["code"] == "NOTION_SETUP_REQUIRED"


def test_create_root_then_export_and_update(client, notion):
    h, _ = user(client)
    connect(client, h)
    st = client.post(f"{API}/notion/setup", headers=h, json={}).json()
    assert st["page"]["title"] == "AI Interview"
    created = notion.tools("notion-create-pages")[0]
    assert "parent" not in created and created["pages"][0]["properties"] == {"title": "AI Interview"}
    assert notion.token == "at-1"

    sid = uuid.uuid4()
    assert client.get(f"{API}/notion/records/interview_reports/{sid}", headers=h).json()["url"] is None
    r = client.post(f"{API}/notion/export/interview-report/{sid}", headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["updated"] is False and out["database"] == "面試報告" and "?" not in out["url"]
    db = notion.tools("notion-create-database")[0]
    assert db["parent"]["page_id"] == st["page"]["id"] and db["title"] == "面試報告"
    assert 'inline="true"' in notion.content[st["page"]["id"]]          # 改成 inline 資料庫
    row = notion.tools("notion-create-pages")[1]
    assert "data_source_id" in row["parent"] and row["pages"][0]["properties"]["總分"] == 78

    again = client.post(f"{API}/notion/export/interview-report/{sid}", headers=h).json()
    assert again["updated"] is True and again["url"] == out["url"]
    assert len(notion.tools("notion-create-pages")) == 2 and len(notion.tools("notion-create-database")) == 1
    assert [a["command"] for a in notion.tools("notion-update-page")][-2:] == ["update_properties", "replace_content"]
    assert client.get(f"{API}/notion/records/interview_reports/{sid}", headers=h).json()["url"] == out["url"]
    st = client.get(f"{API}/notion", headers=h).json()
    assert st["page"]["databases"][0]["title"] == "面試報告"


def test_pick_existing_page_reuses_its_database(client, notion):
    h, _ = user(client)
    connect(client, h)
    found = client.get(f"{API}/notion/pages?q=AI", headers=h).json()["items"]
    assert [p["title"] for p in found] == ["AI Interview"] and found[0]["url"] == "https://app.notion.com/p/111"
    pid = found[0]["id"]
    notion.content[pid] = ('<database url="https://app.notion.com/p/old" data-source-url="collection://aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" '
                           'inline="true">\n面試報告\n</database>')
    st = client.post(f"{API}/notion/setup", headers=h, json={"page_id": pid}).json()
    assert st["page"]["title"] == "我的 AI Interview"
    client.post(f"{API}/notion/export/interview-report/{uuid.uuid4()}", headers=h)
    assert not notion.tools("notion-create-database")
    assert notion.tools("notion-create-pages")[0]["parent"]["data_source_id"] == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert client.post(f"{API}/notion/setup", headers=h, json={"page_id": "not-an-id"}).status_code == 422


def test_deleted_in_notion(client, notion):
    h, _ = user(client)
    connect(client, h)
    root = client.post(f"{API}/notion/setup", headers=h, json={}).json()["page"]["id"]
    sid = uuid.uuid4()
    first = client.post(f"{API}/notion/export/interview-report/{sid}", headers=h).json()
    # 使用者在 Notion 刪了那一筆 → 再匯出會重建一筆
    notion.deleted.add(next(p for p in notion.content if p.replace("-", "") in first["url"]))
    second = client.post(f"{API}/notion/export/interview-report/{sid}", headers=h).json()
    assert second["updated"] is False and second["url"] != first["url"]
    # 資料庫被刪 → 重新建立資料庫
    ds = notion.tools("notion-create-pages")[-1]["parent"]["data_source_id"]
    notion.dead_ds.add(ds)
    notion.content[root] = ""
    third = client.post(f"{API}/notion/export/interview-report/{uuid.uuid4()}", headers=h)
    assert third.status_code == 200 and len(notion.tools("notion-create-database")) == 2


def test_root_page_gone_requires_setup(client, notion):
    h, _ = user(client)
    connect(client, h)
    root = client.post(f"{API}/notion/setup", headers=h, json={}).json()["page"]["id"]
    notion.deleted.add(root)
    r = client.post(f"{API}/notion/export/interview-report/{uuid.uuid4()}", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOTION_SETUP_REQUIRED"
    assert client.get(f"{API}/notion", headers=h).json()["page"] is None


def test_token_rejected_marks_connection_invalid(client, notion):
    h, _ = user(client)
    connect(client, h)
    notion.auth_fail = True
    r = client.get(f"{API}/notion/pages", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "MCP_NOT_CONNECTED"
    assert client.get(f"{API}/notion", headers=h).json()["status"] == "error"


def test_disconnect_forgets_notion_setup(client, notion):
    h, _ = user(client)
    connect(client, h)
    sid = uuid.uuid4()
    client.post(f"{API}/notion/setup", headers=h, json={})
    client.post(f"{API}/notion/export/interview-report/{sid}", headers=h)
    assert client.delete(f"{API}/mcp-connectors/notion", headers=h).status_code == 204
    st = client.get(f"{API}/notion", headers=h).json()
    assert not st["connected"] and st["page"] is None
    assert client.get(f"{API}/notion/records/interview_reports/{sid}", headers=h).json()["url"] is None
