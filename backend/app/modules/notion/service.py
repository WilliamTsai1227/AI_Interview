"""匯出到 Notion（spec/features/mcp-connectors.md 階段 2）。

結構：使用者的 Notion 裡有一個「AI Interview」頁面（使用者選既有的，或讓我們建立），
每一類紀錄是這個頁面裡的一個 inline 資料庫（databases.py），每次匯出是資料庫裡的一頁。

不經過 LLM：要寫什麼、寫到哪裡都是程式決定好的，直接呼叫 Notion MCP 工具。
所以沒有提示注入的問題，也不花 AI 額度；寫入前由前端讓使用者確認（按「匯出」本身就是確認）。
"""
import re
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import structlog

from app.core import db, redis
from app.core.config import settings
from app.core.errors import AppError
from app.modules.mcp_connectors import service as connectors
from app.modules.mcp_connectors.mcp_client import McpAuthError, McpError, McpToolError, Session
from app.modules.notion import databases as dbs

log = structlog.get_logger()
PROVIDER = "notion"
PAGE_ID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")


def setup_required() -> AppError:
    return AppError(409, "NOTION_SETUP_REQUIRED", "請先選擇要放紀錄的 Notion 頁面")


def _clean_url(url: str | None) -> str | None:
    return url.split("?", 1)[0] if url else None


def _strings(obj) -> str:
    """工具回傳的所有文字接在一起（有的工具把 Markdown 放在 text，有的放在 result）。"""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return "\n".join(_strings(v) for v in obj.values())
    if isinstance(obj, list):
        return "\n".join(_strings(v) for v in obj)
    return ""


@asynccontextmanager
async def _session(user_id: UUID):
    token = await connectors.access_token(user_id, PROVIDER)      # 沒連接 → 409 MCP_NOT_CONNECTED
    try:
        async with Session(settings.notion_mcp_url, token) as s:
            yield s
    except McpAuthError:
        await connectors.mark_invalid(user_id, PROVIDER)
        raise connectors.not_connected(PROVIDER)
    except McpToolError as e:
        log.warning("notion_tool_failed", error=str(e)[:300])
        raise AppError(502, "NOTION_FAILED", "Notion 沒有完成這個動作，請稍後再試")
    except (McpError, httpx.HTTPError) as e:
        log.warning("notion_mcp_failed", error=repr(e)[:300])
        raise AppError(502, "MCP_UNAVAILABLE", "暫時連不上 Notion，請稍後再試")


def _lock(user_id: UUID):
    """同一個人同時只跑一個寫入動作：避免連按兩次建出兩個資料庫。"""
    return redis.lock(f"notion:{user_id}", 120,
                      raise_busy=AppError(409, "NOTION_BUSY", "上一個 Notion 動作還在進行，請稍候再試"))


async def _workspace(user_id: UUID):
    async with db.connection() as conn:
        return await conn.fetchrow("SELECT * FROM notion_workspaces WHERE user_id = $1", user_id)


async def _forget_workspace(user_id: UUID) -> None:
    async with db.transaction() as conn:
        await conn.execute("DELETE FROM notion_records WHERE user_id = $1", user_id)
        await conn.execute("DELETE FROM notion_workspaces WHERE user_id = $1", user_id)


# ---------- 狀態 ----------
async def status(user_id: UUID) -> dict:
    if not settings.mcp_connectors_enabled:
        return {"enabled": False}
    async with db.connection() as conn:
        c = await conn.fetchrow("SELECT status, account_label FROM mcp_connections WHERE user_id = $1 AND provider = $2",
                                user_id, PROVIDER)
        w = await conn.fetchrow("SELECT * FROM notion_workspaces WHERE user_id = $1", user_id)
    page = None
    if w:
        page = {"id": w["root_page_id"], "title": w["root_page_title"], "url": w["root_page_url"],
                "databases": [{"key": k, "title": dbs.DATABASES[k].title, "url": v.get("url")}
                              for k, v in (w["databases"] or {}).items() if k in dbs.DATABASES]}
    return {"enabled": True, "connected": c is not None, "status": c["status"] if c else None,
            "account_label": c["account_label"] if c else None, "page": page, "root_title": dbs.ROOT_TITLE}


async def record(user_id: UUID, key: str, ref_id: UUID) -> dict:
    async with db.connection() as conn:
        r = await conn.fetchrow("SELECT notion_url, exported_at FROM notion_records WHERE user_id = $1 AND database_key = $2 AND ref_id = $3",
                                user_id, key, ref_id)
    return {"url": r["notion_url"], "exported_at": r["exported_at"]} if r else {"url": None, "exported_at": None}


# ---------- 選擇或建立「AI Interview」頁面 ----------
async def search_pages(user_id: UUID, q: str | None) -> dict:
    await redis.rate_limit("notion_search", str(user_id))
    async with _session(user_id) as s:
        r = await s.call("notion-search", {"query": (q or "").strip()[:100] or dbs.ROOT_TITLE, "page_size": 10,
                                           "max_highlight_length": 0})
    items = [{"id": x["id"], "title": x.get("title") or "（未命名）", "url": _clean_url(x.get("url")), "path": x.get("path") or ""}
             for x in r.get("results") or []
             if x.get("type") == "page" and x.get("id") and not x.get("parent_data_source_url")]   # 資料庫裡的一筆不算
    return {"items": items}


async def setup(user_id: UUID, page_id: str | None) -> dict:
    """page_id：使用者選的既有頁面；None：在 workspace 建立一個私人的「AI Interview」頁面。換頁面時舊的匯出對應一併清掉。"""
    if page_id is not None and not PAGE_ID.match(page_id):
        raise AppError(422, "VALIDATION_ERROR", "頁面 ID 格式不對")
    await redis.rate_limit("notion_write", str(user_id))
    async with _lock(user_id):
        async with _session(user_id) as s:
            if page_id:
                try:
                    r = await s.call("notion-fetch", {"id": page_id})
                except McpToolError:
                    raise AppError(404, "NOT_FOUND", "找不到這個 Notion 頁面，或沒有權限")
                if (r.get("metadata") or {}).get("type") != "page":
                    raise AppError(422, "VALIDATION_ERROR", "請選擇一般頁面，不是資料庫")
                pid, title, url = page_id, r.get("title") or dbs.ROOT_TITLE, r.get("url")
            else:
                r = await s.call("notion-create-pages", {"pages": [{"properties": {"title": dbs.ROOT_TITLE}, "icon": dbs.ROOT_ICON,
                                                                    "content": dbs.ROOT_INTRO}], "allow_async": False})
                p = (r.get("pages") or [{}])[0]
                if not p.get("id"):
                    raise AppError(502, "NOTION_FAILED", "Notion 沒有完成這個動作，請稍後再試")
                pid, title, url = p["id"], dbs.ROOT_TITLE, p.get("url")
        async with db.transaction() as conn:
            await conn.execute("DELETE FROM notion_records WHERE user_id = $1", user_id)
            await conn.execute(
                """INSERT INTO notion_workspaces (user_id, root_page_id, root_page_title, root_page_url, databases)
                   VALUES ($1, $2, $3, $4, '{}')
                   ON CONFLICT (user_id) DO UPDATE SET root_page_id = EXCLUDED.root_page_id, root_page_title = EXCLUDED.root_page_title,
                     root_page_url = EXCLUDED.root_page_url, databases = '{}'""",
                user_id, pid, title[:200], _clean_url(url))
    log.info("notion_setup", user_id=str(user_id), created=page_id is None)
    return await status(user_id)


# ---------- 資料庫 ----------
def _find_database(text: str, title: str) -> tuple[str, str | None] | None:
    """在頁面內容裡找同名的資料庫：<database url="…" data-source-url="collection://…">名稱</database>"""
    for m in re.finditer(r"<database\b([^>]*)>\s*(.*?)\s*</database>", text, re.S):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1)))
        ds = attrs.get("data-source-url", "")
        if m.group(2).strip() == title and ds.startswith("collection://"):
            return ds.removeprefix("collection://"), attrs.get("url")
    return None


async def _make_inline(s: Session, page_id: str, ds: str) -> None:
    """notion-create-database 建出來的是子頁面形式；把頁面內容裡的標籤改成 inline="true"，資料庫就直接顯示在頁面裡。"""
    try:
        text = _strings(await s.call("notion-fetch", {"id": page_id}))
        m = re.search(rf'<database\b[^>]*data-source-url="collection://{re.escape(ds)}"[^>]*>', text)
        if m and 'inline="false"' in m.group(0):
            await s.call("notion-update-page", {"page_id": page_id, "command": "update_content", "allow_async": False,
                                                "content_updates": [{"old_str": m.group(0),
                                                                     "new_str": m.group(0).replace('inline="false"', 'inline="true"')}]})
    except McpToolError as e:            # 沒改成 inline 也能用，只是顯示成子頁面
        log.info("notion_inline_failed", error=str(e)[:200])


async def _ensure_database(s: Session, user_id: UUID, w, key: str) -> str:
    """回傳這類紀錄的 data source id：記過的直接用；頁面裡已經有同名資料庫就沿用；都沒有才建立。"""
    known = (w["databases"] or {}).get(key)
    if known:
        return known["data_source_id"]
    d = dbs.get(key)
    try:
        page = await s.call("notion-fetch", {"id": w["root_page_id"]})
    except McpToolError:                 # 頁面被刪了或沒有權限：要使用者重新選
        await _forget_workspace(user_id)
        raise setup_required()
    found = _find_database(_strings(page), d.title)
    if found:
        ds, url = found
    else:
        r = _strings(await s.call("notion-create-database", {"parent": {"type": "page_id", "page_id": w["root_page_id"]},
                                                             "title": d.title, "description": d.description, "schema": d.schema}))
        m = re.search(r"collection://([0-9a-fA-F-]{32,36})", r)
        if not m:
            raise McpError("建立資料庫沒有回傳 data source")
        ds = m.group(1)
        um = re.search(r'<database url="\{*(https://[^"}]+)', r)
        url = um.group(1) if um else None
        await _make_inline(s, w["root_page_id"], ds)
    async with db.transaction() as conn:
        await conn.execute("UPDATE notion_workspaces SET databases = databases || jsonb_build_object($2::text, $3::jsonb) WHERE user_id = $1",
                           user_id, key, {"data_source_id": ds, "url": _clean_url(url)})
    return ds


async def _forget_database(user_id: UUID, key: str) -> None:
    async with db.transaction() as conn:
        await conn.execute("UPDATE notion_workspaces SET databases = databases - $2 WHERE user_id = $1", user_id, key)
        await conn.execute("DELETE FROM notion_records WHERE user_id = $1 AND database_key = $2", user_id, key)


# ---------- 寫入一筆紀錄 ----------
async def upsert_record(user_id: UUID, key: str, ref_id: UUID, *, properties: dict, content: str, icon: str | None = None) -> dict:
    """把一筆資料寫進對應的資料庫：匯出過就更新同一頁（頁面被刪了就重建），沒匯出過就新增。"""
    d = dbs.get(key)
    await redis.rate_limit("notion_write", str(user_id))
    async with _lock(user_id):
        w = await _workspace(user_id)
        if not w:
            raise setup_required()
        async with db.connection() as conn:
            rec = await conn.fetchrow("SELECT * FROM notion_records WHERE user_id = $1 AND database_key = $2 AND ref_id = $3",
                                      user_id, key, ref_id)
        async with _session(user_id) as s:
            ds = await _ensure_database(s, user_id, w, key)
            page = None
            if rec:
                try:
                    await s.call("notion-update-page", {"page_id": rec["notion_page_id"], "command": "update_properties",
                                                        "properties": properties, "allow_async": False})
                    await s.call("notion-update-page", {"page_id": rec["notion_page_id"], "command": "replace_content",
                                                        "new_str": content, "allow_async": False})
                    page = {"id": rec["notion_page_id"], "url": rec["notion_url"]}
                except McpToolError as e:            # 使用者在 Notion 刪了這頁：重新建立
                    log.info("notion_record_update_failed", error=str(e)[:200])

            async def create(ds: str) -> dict:
                r = await s.call("notion-create-pages", {"parent": {"type": "data_source_id", "data_source_id": ds}, "allow_async": False,
                                                         "pages": [{"properties": properties, "content": content,
                                                                    **({"icon": icon} if icon else {})}]})
                p = (r.get("pages") or [{}])[0]
                if not p.get("id"):
                    raise McpError("建立頁面沒有回傳 id")
                return {"id": p["id"], "url": _clean_url(p.get("url"))}

            updated = page is not None
            if page is None:
                try:
                    page = await create(ds)
                except McpToolError as e:            # 資料庫被刪了或欄位被改名：重新找／建資料庫再試一次
                    log.info("notion_record_create_failed", error=str(e)[:200])
                    await _forget_database(user_id, key)
                    ds = await _ensure_database(s, user_id, await _workspace(user_id), key)
                    page = await create(ds)
        async with db.transaction() as conn:
            await conn.execute(
                """INSERT INTO notion_records (user_id, database_key, ref_id, notion_page_id, notion_url) VALUES ($1, $2, $3, $4, $5)
                   ON CONFLICT (user_id, database_key, ref_id) DO UPDATE SET notion_page_id = EXCLUDED.notion_page_id,
                     notion_url = EXCLUDED.notion_url, exported_at = now()""",
                user_id, key, ref_id, page["id"], page["url"])
    log.info("notion_record_saved", user_id=str(user_id), database=key, updated=updated)
    return {"url": page["url"], "updated": updated, "page_title": w["root_page_title"], "database": d.title}
