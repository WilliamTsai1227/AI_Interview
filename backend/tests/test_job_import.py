"""貼職缺網址讀出內容（app/modules/targets/importer.py）：不連真的網路，用 MockTransport 假造網站回應。"""
import asyncio
import json

import httpx
import pytest

from app.modules.targets import importer
from tests.conftest import API, register

JSONLD_PAGE = """<html><head><title>Backend Engineer | Acme</title>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"x"},
{"@type":"JobPosting","title":"Backend Engineer","hiringOrganization":{"@type":"Organization","name":"Acme 股份有限公司",
"description":"我們做電商物流平台"},"description":"&lt;p&gt;負責設計與維護 API&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python、PostgreSQL&lt;/li&gt;&lt;li&gt;三年以上經驗&lt;/li&gt;&lt;/ul&gt;",
"jobLocation":{"@type":"Place","address":{"addressLocality":"台北市","addressCountry":"TW"}},
"baseSalary":{"currency":"TWD","value":{"minValue":60000,"maxValue":90000,"unitText":"MONTH"}},"employmentType":"FULL_TIME"}]}
</script></head><body><nav>選單</nav><h1>Backend Engineer</h1></body></html>"""

PLAIN_PAGE = """<html><head><title>徵才｜資料工程師</title><style>.x{}</style></head><body>
<header>公司 LOGO 首頁 關於我們</header><main><h1>資料工程師</h1><p>工作內容：</p><ul><li>建置資料管線與排程</li>
<li>維護資料倉儲，與分析師合作定義指標</li></ul><p>條件要求：熟悉 SQL、Python，有 Airflow 或 dbt 經驗者佳。
具備雲端平台（AWS 或 GCP）實務經驗，能獨立排查資料品質問題。</p></main><footer>版權所有</footer>
<script>var tracking = 1;</script></body></html>"""


def run(url: str, handler) -> importer.Imported:
    return asyncio.run(importer.fetch_job(url, transport=httpx.MockTransport(handler)))


def html(body: str, status: int = 200, **headers) -> httpx.Response:
    return httpx.Response(status, text=body, headers={"content-type": "text/html; charset=utf-8", **headers})


def test_jsonld_job_posting():
    got = run("https://careers.acme.com/jobs/1", lambda r: html(JSONLD_PAGE))
    assert got.via == "jsonld"
    assert got.title == "Backend Engineer" and got.company_name == "Acme 股份有限公司"
    assert "地點：台北市, TW" in got.raw_text and "TWD 60000–90000 MONTH" in got.raw_text
    assert "- Python、PostgreSQL" in got.raw_text and "我們做電商物流平台" in got.raw_text
    assert "<" not in got.raw_text and got.source_url == "https://careers.acme.com/jobs/1"


def test_plain_page_text_skips_chrome_and_scripts():
    got = run("https://acme.com/careers/de", lambda r: html(PLAIN_PAGE))
    assert got.via == "page" and got.title is None
    assert got.raw_text.startswith("徵才｜資料工程師\n\n")
    assert "- 建置資料管線與排程" in got.raw_text
    for junk in ("LOGO", "版權所有", "tracking", ".x{}"):
        assert junk not in got.raw_text


def test_no_scheme_gets_https():
    seen = []
    got = run("acme.com/careers/de", lambda r: seen.append(str(r.url)) or html(PLAIN_PAGE))
    assert seen == ["https://acme.com/careers/de"] and got.source_url == "https://acme.com/careers/de"


def test_greenhouse_uses_public_api():
    seen = []

    def handler(r):
        seen.append(str(r.url))
        return httpx.Response(200, json={"title": "SRE", "company_name": "Appier", "location": {"name": "Taipei"},
                                         "content": "&lt;p&gt;Keep things running and automate everything you touch.&lt;/p&gt;"})
    got = run("https://job-boards.greenhouse.io/appier/jobs/123?gh_src=x", handler)
    assert seen == ["https://boards-api.greenhouse.io/v1/boards/appier/jobs/123"]
    assert got.via == "greenhouse" and got.title == "SRE" and got.company_name == "Appier"
    assert "Keep things running" in got.raw_text and got.source_url.startswith("https://job-boards.greenhouse.io/")


def test_lever_leaves_company_to_ai():
    jid = "63e57021-d3ff-406c-be9d-339008bfa268"
    got = run(f"https://jobs.lever.co/pinkoi/{jid}", lambda r: httpx.Response(200, json={
        "text": "客服專員", "categories": {"location": "Taipei", "commitment": "Full-time"},
        "description": "<p>處理會員問題，維護信任與安全</p>", "lists": [{"text": "條件", "content": "<li>中英文流利</li>"}]}))
    assert got.via == "lever" and got.title == "客服專員" and got.company_name is None
    assert "條件：" in got.raw_text and "中英文流利" in got.raw_text


def test_ats_api_failure_falls_back_to_page():
    def handler(r):
        if "boards-api" in str(r.url):
            return httpx.Response(500, json={})
        return html(JSONLD_PAGE)
    assert run("https://boards.greenhouse.io/acme/jobs/9", handler).via == "jsonld"


@pytest.mark.parametrize("url,site", [("https://www.104.com.tw/job/8abcd", "104 人力銀行"),
                                      ("https://www.cake.me/companies/x/jobs/y", "Cake"),
                                      ("https://www.cakeresume.com/companies/x/jobs/y", "CakeResume"),
                                      ("https://tw.linkedin.com/jobs/view/123", "LinkedIn")])
def test_blocked_sites_are_never_requested(url, site):
    with pytest.raises(importer.ImportFailed) as e:
        run(url, lambda r: pytest.fail("不應該連線"))
    assert e.value.details == {"reason": "unsupported_site", "site": site}


def test_redirect_to_blocked_site_or_internal_is_stopped():
    with pytest.raises(importer.ImportFailed) as e:
        run("https://short.link/a", lambda r: httpx.Response(302, headers={"location": "https://www.104.com.tw/job/1"}))
    assert e.value.details["reason"] == "unsupported_site"
    with pytest.raises(importer.ImportFailed) as e:
        run("https://short.link/a", lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/latest"}))
    assert e.value.details["reason"] == "invalid_url" or e.value.status == 422


def test_relative_redirect_followed():
    def handler(r):
        return httpx.Response(301, headers={"location": "/jobs/2"}) if r.url.path == "/jobs/1" else html(PLAIN_PAGE)
    assert run("https://acme.com/jobs/1", handler).via == "page"


def test_too_many_redirects():
    with pytest.raises(importer.ImportFailed) as e:
        run("https://acme.com/a", lambda r: httpx.Response(302, headers={"location": "https://acme.com/a"}))
    assert e.value.details["reason"] == "redirects"


@pytest.mark.parametrize("resp,reason", [
    (lambda: html("Just a moment...", 403, server="cloudflare"), "blocked"),
    (lambda: html("", 429), "blocked"),
    (lambda: html("", 404), "not_found"),
    (lambda: html("", 401), "login"),
    (lambda: html("<html><body><div id=app></div></body></html>"), "no_content"),
    (lambda: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}), "not_html"),
])
def test_failures_have_reasons(resp, reason):
    with pytest.raises(importer.ImportFailed) as e:
        run("https://acme.com/jobs/1", lambda r: resp())
    assert e.value.details["reason"] == reason and e.value.status == 422


def test_unsafe_urls_rejected_before_any_request():
    for u in ("http://localhost/x", "http://10.0.0.1/", "ftp://acme.com/", "https://user@acme.com/", "http://db/"):
        with pytest.raises(importer.ImportFailed):
            run(u, lambda r: pytest.fail("不應該連線"))


def test_safe_backend_blocks_private_dns():
    backend = importer.SafeBackend()
    with pytest.raises(importer.ImportFailed) as e:
        asyncio.run(backend.connect_tcp("localhost", 80))
    assert e.value.details["reason"] == "unsafe"


def test_raw_text_capped():
    big = "<html><body><main>" + "<p>" + "很長的職缺內容。" * 5000 + "</p></main></body></html>"
    assert len(run("https://acme.com/j", lambda r: html(big)).raw_text) == importer.RAW_CAP


def test_endpoint_requires_login_and_returns_preview(client, monkeypatch):
    async def fake(url):
        return importer.Imported(url, "職稱：X\n\n" + "內容" * 50, "X", "Acme", "jsonld")
    monkeypatch.setattr(importer, "fetch_job", fake)
    assert client.post(f"{API}/targets/import-url", json={"url": "https://acme.com/j"}).status_code == 401
    h, _ = register(client, f"imp-{id(client)}@example.com")
    r = client.post(f"{API}/targets/import-url", json={"url": "https://acme.com/j"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"source_url": "https://acme.com/j", "raw_text": "職稱：X\n\n" + "內容" * 50, "title": "X",
                        "company_name": "Acme", "via": "jsonld"}
    # 只是預覽：沒有建立職缺
    assert client.get(f"{API}/targets", headers=h).json()["items"] == []


def test_endpoint_failure_shape(client):
    h, _ = register(client, f"imp2-{id(client)}@example.com")
    r = client.post(f"{API}/targets/import-url", json={"url": "https://www.104.com.tw/job/1"}, headers=h)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "JOB_IMPORT_FAILED" and err["details"]["reason"] == "unsupported_site"


# ---------- 搜尋結果頁 ----------
def test_search_page_url_gets_specific_hint():
    shell = "<html><body><div id=app></div></body></html>"
    for u in ("https://careers.cisco.com/global/en/search-results?keywords=Software&from=10",
              "https://enterpriseplatform.dell.com/hcmUI/CandidateExperience/en/sites/careers/jobs?keyword=Software"):
        with pytest.raises(importer.ImportFailed) as e:
            run(u, lambda r: html(shell))
        assert e.value.details["reason"] == "search_page"


def test_many_job_postings_means_list_page():
    one = json.dumps({"@type": "JobPosting", "title": "A", "description": "x" * 50})
    page = f'<script type="application/ld+json">[{one},{one}]</script>'
    with pytest.raises(importer.ImportFailed) as e:
        run("https://acme.com/careers/list", lambda r: html(page))
    assert e.value.details["reason"] == "search_page"


# ---------- 書籤小工具（瀏覽器送來的頁面內容） ----------
def test_from_browser_prefers_jsonld():
    ld = JSONLD_PAGE.split('<script type="application/ld+json">')[1].split("</script>")[0]
    got = importer.from_browser("https://careers.tsmc.com/job/461", "IT Software Engineer", [ld], "無關的頁面文字")
    assert got.via == "jsonld" and got.title == "Backend Engineer" and got.source_url == "https://careers.tsmc.com/job/461"


def test_from_browser_uses_visible_text():
    text = "資深後端工程師\n\n\n工作內容\n負責 104 上看到的這些職責。" + "熟悉 Go 與 Kubernetes，" * 20
    got = importer.from_browser("https://www.104.com.tw/job/8abcd", "資深後端工程師｜某公司｜104", [], text)
    assert got.via == "browser" and got.raw_text.startswith("資深後端工程師｜某公司｜104\n\n資深後端工程師\n\n工作內容")
    assert got.source_url == "https://www.104.com.tw/job/8abcd" and got.title is None


def test_from_browser_rejects_empty_and_drops_unsafe_url():
    with pytest.raises(importer.ImportFailed) as e:
        importer.from_browser("https://a.com/j", "", [], "太短")
    assert e.value.details["reason"] == "no_content"
    assert importer.from_browser("http://10.0.0.1/x", "", [], "內容" * 100).source_url == ""


def test_import_page_endpoint(client):
    h, _ = register(client, f"imp3-{id(client)}@example.com")
    body = {"url": "https://www.cake.me/companies/x/jobs/y", "title": "PM", "ld": [], "text": "產品經理工作內容。" * 30}
    assert client.post(f"{API}/targets/import-page", json=body).status_code == 401
    r = client.post(f"{API}/targets/import-page", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["via"] == "browser" and r.json()["source_url"] == body["url"]
    assert client.get(f"{API}/targets", headers=h).json()["items"] == []
