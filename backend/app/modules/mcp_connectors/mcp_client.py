"""最小的 MCP client（Streamable HTTP）：initialize → tools/call → 結束 session。

只做我們用得到的部分：JSON-RPC 請求，回應可能是 application/json 或 text/event-stream（一次回完）。
token 由呼叫端傳入，不在這裡存取資料庫，方便測試時整個換掉（見 tests/test_notion_export.py）。
"""
import itertools
import json

import httpx

TIMEOUT = httpx.Timeout(45, connect=10)
PROTOCOL = "2025-06-18"
CLIENT_INFO = {"name": "AI Interview", "version": "1.0"}


class McpError(Exception):
    pass


class McpAuthError(McpError):
    """token 失效（401／403）：要使用者重新連接。"""


class McpToolError(McpError):
    """工具執行失敗（isError），例如頁面已經被刪除、沒有權限。"""


def _parse(r: httpx.Response, rid: int) -> dict:
    if "text/event-stream" in r.headers.get("content-type", ""):
        for block in r.text.split("\n\n"):
            data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
            if not data:
                continue
            msg = json.loads(data)
            if msg.get("id") == rid:
                return msg
        raise McpError("MCP 回應裡沒有這個請求的結果")
    return r.json()


class Session:
    """async with Session(url, token) as s: await s.call("notion-search", {...})"""

    def __init__(self, url: str, token: str):
        self.url, self.token = url, token
        self.sid: str | None = None
        self.version = PROTOCOL
        self._ids = itertools.count(1)
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._http = httpx.AsyncClient(timeout=TIMEOUT)
        try:
            res = await self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT_INFO})
            self.version = res.get("protocolVersion") or PROTOCOL
            await self._rpc("notifications/initialized", None, notify=True)
        except BaseException:
            await self._http.aclose()
            raise
        return self

    async def __aexit__(self, *exc):
        try:
            if self.sid:
                await self._http.delete(self.url, headers=self._headers())
        except httpx.HTTPError:
            pass
        finally:
            await self._http.aclose()

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": self.version}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        return h

    async def _rpc(self, method: str, params: dict | None, *, notify: bool = False) -> dict:
        body: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        rid = None if notify else next(self._ids)
        if rid is not None:
            body["id"] = rid
        r = await self._http.post(self.url, json=body, headers=self._headers())
        if r.status_code in (401, 403):
            raise McpAuthError(f"MCP 授權失效（{r.status_code}）")
        r.raise_for_status()
        self.sid = r.headers.get("mcp-session-id") or self.sid
        if notify:
            return {}
        msg = _parse(r, rid)
        if msg.get("error"):
            raise McpError(str(msg["error"].get("message") or msg["error"])[:300])
        return msg.get("result") or {}

    async def call(self, tool: str, args: dict) -> dict:
        """呼叫工具，回傳解析過的結果：文字是 JSON 就回 dict，否則回 {"text": 原文}。"""
        res = await self._rpc("tools/call", {"name": tool, "arguments": args})
        text = "\n".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text")
        if res.get("isError"):
            raise McpToolError(text[:300] or f"{tool} 失敗")
        try:
            out = json.loads(text)
        except ValueError:
            return {"text": text}
        return out if isinstance(out, dict) else {"data": out}
