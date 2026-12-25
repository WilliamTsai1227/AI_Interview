"""貼職缺網址就讀出職缺內容（新增職缺時用），使用者確認後再照一般流程加入。

依網址分三種讀法：
  1. 招募系統的官方公開 API：Greenhouse、Lever、Ashby（給程式讀的 JSON，最準）。
  2. 一般網頁：先找頁面上給搜尋引擎的 schema.org JobPosting（<script type="application/ld+json">），
     沒有就取頁面的可見文字，交給之後的 AI 解析整理。
  3. 不開放自動讀取的求職網站（104、CakeResume、LinkedIn⋯）：不去讀，直接回「請貼上內容」。
     這些網站有機器人驗證、使用條款限制自動擷取（見 data/job_crawlers/README.md），不繞過。

這是使用者自己貼的一個網址、讀一次（像聊天軟體的連結預覽），不是爬蟲；遇到機器人驗證、429 就停，不重試、不偽裝。

安全（SSRF）：網址先過 app.core.urls.public_url；真正連線時在 network backend 解析 DNS、驗證每個 IP 都是公開位址，
再連到驗過的 IP（擋 DNS rebinding）；轉址自己跟，每一跳都重新檢查；回應最多讀 MAX_BYTES。
"""
import asyncio
import html as htmllib
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

import httpcore
import httpx
import structlog

from app.core import urls
from app.core.errors import AppError

log = structlog.get_logger()

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
RAW_CAP = 20_000          # 跟 TargetIn.raw_text 上限一致
MIN_TEXT = 100            # 讀到的文字少於這個字數，視為沒讀到職缺內容
UA = "Mozilla/5.0 (compatible; AIInterviewBot/1.0; +https://ai-interview.live) job-link-preview"

# 不開放自動讀取的求職網站：網域（含子網域）→ 顯示名稱
BLOCKED_SITES = {
    "104.com.tw": "104 人力銀行", "1111.com.tw": "1111 人力銀行", "518.com.tw": "518 熊班",
    "cakeresume.com": "CakeResume", "cake.me": "Cake", "linkedin.com": "LinkedIn", "lnkd.in": "LinkedIn",
    "indeed.com": "Indeed", "glassdoor.com": "Glassdoor", "yourator.co": "Yourator",
}


class ImportFailed(AppError):
    def __init__(self, reason: str, message: str, site: str | None = None):
        super().__init__(422, "JOB_IMPORT_FAILED", message, {"reason": reason, **({"site": site} if site else {})})


@dataclass
class Imported:
    source_url: str
    raw_text: str
    title: str | None = None
    company_name: str | None = None
    via: str = "page"            # greenhouse／lever／ashby／jsonld／page／browser（書籤小工具）

    def out(self) -> dict:
        return {"source_url": self.source_url, "raw_text": self.raw_text, "title": self.title,
                "company_name": self.company_name, "via": self.via}


# ---------- 安全連線 ----------
def _check_ip(ip: str) -> None:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if not a.is_global:
        raise ImportFailed("unsafe", "只能讀取公開網站的網址")


class SafeBackend(httpcore.AsyncNetworkBackend):
    """連線前解析 DNS、確認每個 IP 都是公開位址，再連到驗過的 IP（TLS 的 SNI 與憑證驗證仍用原本的網域）。"""

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None):
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ips = list(dict.fromkeys(i[4][0] for i in infos))
        if not ips:
            raise ImportFailed("unreachable", "找不到這個網站")
        for ip in ips:
            _check_ip(ip)
        return await self._inner.connect_tcp(ips[0], port, timeout=timeout, local_address=local_address,
                                             socket_options=socket_options)

    async def sleep(self, seconds):
        await self._inner.sleep(seconds)


def _transport() -> httpx.AsyncBaseTransport:
    t = httpx.AsyncHTTPTransport(trust_env=False)
    # httpx 沒有公開 network_backend 參數：換掉底層連線池，其餘（請求／回應轉換）沿用
    t._pool = httpcore.AsyncConnectionPool(ssl_context=httpx.create_ssl_context(), max_connections=4,
                                           network_backend=SafeBackend())
    return t


def blocked_site(url: str) -> str | None:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    for dom, name in BLOCKED_SITES.items():
        if host == dom or host.endswith("." + dom):
            return name
    return None


async def _get(client: httpx.AsyncClient, url: str, *, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8") -> tuple[str, str]:
    """GET 並自己跟轉址（每一跳重新檢查）；回傳（最後的網址, 內容文字）。"""
    for _ in range(MAX_REDIRECTS + 1):
        try:
            url = urls.public_url(url)
        except urls.UnsafeUrl as e:
            raise ImportFailed("invalid_url", str(e)) from None
        if name := blocked_site(url):
            raise _blocked(name)
        try:
            async with client.stream("GET", url, headers={"User-Agent": UA, "Accept": accept,
                                                          "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"}) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code == 429 or r.headers.get("cf-mitigated") == "challenge" or (
                        r.status_code in (403, 503) and "cloudflare" in r.headers.get("server", "").lower()):
                    raise ImportFailed("blocked", "這個網站會擋系統自動讀取，請改用「一鍵匯入」或把職缺內容貼到下面")
                if r.status_code == 404 or r.status_code == 410:
                    raise ImportFailed("not_found", "這個網址找不到職缺，可能已經下架")
                if r.status_code in (401, 403):
                    raise ImportFailed("login", "這個網址要登入才看得到，請把職缺內容貼到下面")
                if r.status_code >= 400:
                    raise ImportFailed("http", f"讀取失敗（網站回應 {r.status_code}），請把職缺內容貼到下面")
                ctype = r.headers.get("content-type", "").lower()
                if ctype and not any(k in ctype for k in ("html", "json", "text/plain", "xml")):
                    raise ImportFailed("not_html", "這個網址不是網頁（可能是檔案），請把職缺內容貼到下面")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        break
                return url, bytes(buf[:MAX_BYTES]).decode(r.encoding or "utf-8", errors="replace")
        except (httpx.TimeoutException, httpcore.TimeoutException):
            raise ImportFailed("timeout", "網站太久沒有回應，請稍後再試或把職缺內容貼到下面") from None
        except httpx.HTTPError as e:
            log.info("job_import_http_error", url=url, error=type(e).__name__)
            raise ImportFailed("unreachable", "連不上這個網站，請確認網址或把職缺內容貼到下面") from None
    raise ImportFailed("redirects", "這個網址轉址太多次，請直接貼職缺頁的網址")


def _blocked(name: str) -> ImportFailed:
    return ImportFailed("unsupported_site", f"{name} 不開放其他網站自動讀取職缺，請改用「一鍵匯入」或把職缺內容貼到下面", site=name)


# ---------- HTML → 文字 ----------
_BLOCK = {"p", "div", "section", "article", "main", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6",
          "header", "footer", "dd", "dt", "dl", "blockquote", "pre", "hr"}
_SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "head", "nav", "form", "button", "select"}


class _Text(HTMLParser):
    def __init__(self, page: bool):
        super().__init__(convert_charrefs=True)
        self.page = page               # 整頁：額外跳過 header／footer／aside
        self.out: list[str] = []
        self.skip = 0
        self.title = ""
        self.meta: dict[str, str] = {}
        self.ld: list[str] = []
        self._in_title = self._in_ld = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and (a.get("type") or "").lower().strip() == "application/ld+json":
            self._in_ld, self._buf = True, []
            return
        if tag == "meta" and a.get("content"):
            k = (a.get("property") or a.get("name") or "").lower()
            if k in ("og:title", "og:site_name", "og:description", "description"):
                self.meta.setdefault(k, a["content"].strip())
        if tag == "title":
            self._in_title = True
        if tag in _SKIP or (self.page and tag in ("header", "footer", "aside")):
            self.skip += 1
            return
        if tag in _BLOCK:
            self.out.append("\n")
        if tag == "li" and not self.skip:
            self.out.append("- ")

    def handle_startendtag(self, tag, attrs):
        if tag in ("br", "hr"):
            self.out.append("\n")
        elif tag == "meta":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self.ld.append("".join(self._buf))
            self._in_ld = False
            return
        if tag == "title":
            self._in_title = False
        if tag in _SKIP or (self.page and tag in ("header", "footer", "aside")):
            self.skip = max(0, self.skip - 1)
            return
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_ld:
            self._buf.append(data)
        elif self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)

    def text(self) -> str:
        return _tidy("".join(self.out))


def _tidy(s: str) -> str:
    lines = [re.sub(r"[ \t 　]+", " ", ln).strip() for ln in s.splitlines()]
    out: list[str] = []
    for i, ln in enumerate(lines):
        if not ln and (not out or not out[-1]):
            continue
        # 清單項目之間不留空行
        if not ln and out[-1].startswith("- ") and next((x for x in lines[i + 1:] if x), "").startswith("- "):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def html_to_text(fragment: str) -> str:
    p = _Text(page=False)
    try:
        p.feed(htmllib.unescape(fragment) if "&lt;" in fragment else fragment)
        p.close()
    except Exception:
        pass
    return p.text()


# ---------- JSON-LD JobPosting ----------
def _loads(raw: str):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", re.sub(r"[\x00-\x1f]", " ", raw)))
        except ValueError:
            return None


def _jobs_in(data) -> list[dict]:
    out: list[dict] = []
    if isinstance(data, list):
        for x in data:
            out += _jobs_in(x)
    elif isinstance(data, dict):
        t = data.get("@type")
        if any(isinstance(x, str) and x.split("/")[-1] == "JobPosting" for x in (t if isinstance(t, list) else [t])):
            out.append(data)
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in data:
                out += _jobs_in(data[k])
    return out


def _s(v) -> str:
    if isinstance(v, dict):
        return _s(v.get("name") or v.get("value") or "")
    if isinstance(v, list):
        return ", ".join(x for x in (_s(i) for i in v) if x)
    return str(v).strip() if v is not None else ""


def _location(job: dict) -> str:
    parts = []
    for loc in job.get("jobLocation") or [] if isinstance(job.get("jobLocation"), list) else [job.get("jobLocation") or {}]:
        a = (loc or {}).get("address") if isinstance(loc, dict) else None
        if isinstance(a, dict):
            parts.append(", ".join(x for x in (_s(a.get("addressLocality")), _s(a.get("addressRegion")),
                                               _s(a.get("addressCountry"))) if x))
        elif a:
            parts.append(_s(a))
    if job.get("jobLocationType") == "TELECOMMUTE":
        parts.append("遠端")
    return "；".join(dict.fromkeys(p for p in parts if p))


def _salary(job: dict) -> str:
    s = job.get("baseSalary")
    if not isinstance(s, dict):
        return _s(s)
    v = s.get("value") if isinstance(s.get("value"), dict) else {"value": s.get("value")}
    lo, hi, one = v.get("minValue"), v.get("maxValue"), v.get("value")
    amt = f"{lo}–{hi}" if lo and hi else _s(lo or hi or one)
    return " ".join(x for x in (_s(s.get("currency")), amt, _s(v.get("unitText"))) if x)


def compose(title: str, company: str, description: str, *, location: str = "", salary: str = "", employment: str = "",
            about: str = "") -> str:
    head = [f"{k}：{v}" for k, v in (("職稱", title), ("公司", company), ("地點", location), ("薪資", salary),
                                    ("雇用型態", employment)) if v]
    body = "\n\n".join(x for x in ("\n".join(head), f"公司簡介：\n{about}" if about else "", description) if x)
    return body[:RAW_CAP]


def from_jsonld(job: dict) -> Imported | None:
    title = _s(job.get("title"))
    company = _s(job.get("hiringOrganization"))
    desc = html_to_text(_s(job.get("description")))
    for k, label in (("responsibilities", "工作內容"), ("qualifications", "條件要求"), ("skills", "技能"),
                     ("experienceRequirements", "經驗要求"), ("educationRequirements", "學歷要求")):
        if job.get(k):
            desc += f"\n\n{label}：\n{html_to_text(_s(job[k]))}"
    if not title or len(desc) < 40:
        return None
    org = job.get("hiringOrganization") if isinstance(job.get("hiringOrganization"), dict) else {}
    raw = compose(title, company, desc.strip(), location=_location(job), salary=_salary(job),
                  employment=_s(job.get("employmentType")), about=html_to_text(_s(org.get("description"))))
    return Imported("", raw, title[:120] or None, company[:120] or None, "jsonld")


# ---------- 招募系統 ----------
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def ats_api(url: str) -> tuple[str, str, str] | None:
    """招募系統職缺頁 → (系統, API 網址, 職缺代號)；不是就回 None。"""
    u = urlsplit(url)
    host, parts = (u.hostname or "").lower(), [p for p in u.path.split("/") if p]
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"):
        jid = (parse_qs(u.query).get("gh_jid") or [None])[0]
        if len(parts) >= 3 and parts[1] == "jobs" and parts[2].isdigit():
            jid = parts[2]
        if parts and jid and str(jid).isdigit():
            return "greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{parts[0]}/jobs/{jid}", str(jid)
    if host == "jobs.lever.co" and len(parts) >= 2 and re.fullmatch(_UUID, parts[1], re.I):
        return "lever", f"https://api.lever.co/v0/postings/{parts[0]}/{parts[1]}", parts[1]
    if host == "jobs.ashbyhq.com" and len(parts) >= 2 and re.fullmatch(_UUID, parts[1], re.I):
        return "ashby", f"https://api.ashbyhq.com/posting-api/job-board/{parts[0]}?includeCompensation=true", parts[1]
    return None


def from_ats(kind: str, data, jid: str, board: str) -> Imported | None:
    if kind == "greenhouse" and isinstance(data, dict):
        title, desc = data.get("title") or "", html_to_text(data.get("content") or "")
        company = data.get("company_name") or board
        raw = compose(title, company, desc, location=_s((data.get("location") or {}).get("name")))
    elif kind == "lever" and isinstance(data, dict):
        title = data.get("text") or ""
        cat = data.get("categories") or {}
        lists = "\n\n".join(f"{x.get('text', '')}：\n{html_to_text(x.get('content', ''))}" for x in data.get("lists") or [])
        desc = "\n\n".join(x for x in (html_to_text(data.get("description") or ""), lists,
                                       html_to_text(data.get("additional") or "")) if x)
        company = board
        raw = compose(title, company, desc, location=_s(cat.get("location")), employment=_s(cat.get("commitment")))
    elif kind == "ashby" and isinstance(data, dict):
        job = next((j for j in data.get("jobs") or [] if str(j.get("id", "")).lower() == jid.lower()
                    or jid.lower() in str(j.get("jobUrl", "")).lower()), None)
        if not job:
            return None
        title = job.get("title") or ""
        desc = html_to_text(job.get("descriptionHtml") or "") or (job.get("descriptionPlain") or "")
        company = board
        raw = compose(title, company, desc, location=_s(job.get("location")), employment=_s(job.get("employmentType")))
    else:
        return None
    if not title or len(desc) < 20:
        return None
    # Lever／Ashby 的 API 沒有公司名稱，代號（例如 dcard）不一定是正式名稱：交給 AI 從內容判斷
    return Imported("", raw, title[:120], company[:120] if kind == "greenhouse" else None, kind)


# ---------- 主流程 ----------
_SEARCH_PATH = re.compile(r"search|results|/jobs/?$|/careers/?$|/openings/?$", re.I)
_SEARCH_QUERY = {"keyword", "keywords", "q", "query", "search", "kw", "location", "lastselectedfacet"}


def looks_like_search(url: str) -> bool:
    """職缺搜尋結果頁（一頁很多個職缺）：路徑有 search／results，或網址參數是關鍵字、篩選條件。"""
    u = urlsplit(url)
    return bool(_SEARCH_PATH.search(u.path) or _SEARCH_QUERY & {k.lower() for k in parse_qs(u.query)})


def _search_page() -> ImportFailed:
    return ImportFailed("search_page", "這是職缺搜尋結果頁，裡面有很多個職缺。請先點進你要的那一個職缺，再複製那一頁的網址")


def _one_job(ld_blocks: list[str]) -> Imported | None:
    """頁面上剛好一筆 JobPosting 才採用；好幾筆代表是職缺列表。"""
    jobs = [j for raw in ld_blocks for j in _jobs_in(_loads(raw))]
    if len(jobs) > 1:
        raise _search_page()
    return from_jsonld(jobs[0]) if jobs else None


def from_page(html: str, url: str = "") -> Imported:
    p = _Text(page=True)
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    if got := _one_job(p.ld):
        return got
    body = p.text()
    if len(body) < MIN_TEXT:
        if url and looks_like_search(url):
            raise _search_page()
        raise ImportFailed("no_content", "這個網頁讀不到職缺內容（可能要登入，或內容是用程式載入的），請把職缺內容貼到下面")
    title = p.meta.get("og:title") or p.title.strip()
    head = f"{title}\n\n" if title else ""      # 頁面標題常是「職稱｜公司｜網站」：放第一行，粗解析就能先抓到職稱和公司
    return Imported("", (head + body)[:RAW_CAP], None, None, "page")


def from_browser(url: str, title: str, ld: list[str], text: str) -> Imported:
    """書籤小工具從使用者自己的瀏覽器送來的頁面內容（已經載入完成、通過網站的驗證）。不連任何網站。"""
    try:
        src = urls.public_url(url)
    except urls.UnsafeUrl:
        src = ""
    got = _one_job(ld)
    if not got:
        body = _tidy(text)
        if len(body) < MIN_TEXT:
            raise ImportFailed("no_content", "這一頁讀不到職缺內容，請確認已經打開職缺頁，或把職缺內容貼上")
        head = f"{title.strip()}\n\n" if title.strip() else ""
        got = Imported("", (head + body)[:RAW_CAP], None, None, "browser")
    got.source_url = src
    return got


async def fetch_job(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> Imported:
    try:
        url = urls.public_url(url, assume_https=True)
    except urls.UnsafeUrl as e:
        raise ImportFailed("invalid_url", str(e)) from None
    if name := blocked_site(url):
        raise _blocked(name)
    async with httpx.AsyncClient(transport=transport or _transport(), timeout=TIMEOUT, follow_redirects=False) as client:
        if ats := ats_api(url):
            kind, api, jid = ats
            board = [p for p in urlsplit(url).path.split("/") if p][0]
            try:
                _, body = await _get(client, api, accept="application/json")
                got = from_ats(kind, json.loads(body), jid, board)
            except (ImportFailed, ValueError) as e:
                if isinstance(e, ImportFailed) and e.details.get("reason") == "not_found":
                    raise
                got = None
            if got:
                got.source_url = url
                return got
        final, body = await _get(client, url)
        got = from_page(body, final)
        got.source_url = url
        log.info("job_import_ok", host=urlsplit(final).hostname, via=got.via, chars=len(got.raw_text))
        return got
