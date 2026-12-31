"""履歷健檢（程式裡叫 revisions）：
設定 →（讀 GitHub）→ 用 HR／用人主管的角度初篩原履歷 → 直接給修改建議清單（不用先回答問題）
→（選填）想要更準：針對初篩問題產生挖掘卡片 → 使用者逐張回答 → 重新整理修改建議。

前端已經拿掉「改寫成新版履歷」；generate 與新版履歷的檢視、Word、存檔留著，給以前改寫過的紀錄用。

選了職缺才依職缺修；沒選就做整體改善（見 spec/features/resume-revision.md）。
"""
import hashlib
import io
import re
import uuid
from uuid import UUID

import structlog

from app.ai.agents import revision as rv
from app.ai.knowledge import resume_screening as rs
from app.core import db, purge, redis, storage
from app.core.config import settings
from app.core.errors import AppError, not_found
from app.modules.career import github
from app.modules.career import service as career
from app.modules.membership import rates, wallet
from app.modules.uploads import service as uploads
from app.workers.queue import enqueue, tx

log = structlog.get_logger()
MAX_TARGETS = 3
MAX_CARDS = 10              # AI 產生的卡片上限（GitHub 作品卡另外算，每個 repo 一張）
CHANGES = ("keep", "edit", "new", "remove")
KINDS = ("gap", "quantify", "missing", "clarify", "prune")
KIND_ORDER = {k: i for i, k in enumerate(("gap", "quantify", "clarify", "missing", "prune"))}
SEVERITY = {"high": 0, "medium": 1, "low": 2}
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PLACEHOLDER = re.compile(r"\[[^\[\]\n]{1,40}\]")


def _cards_job_queue(setup: dict) -> str:
    # 要先深入讀 GitHub（每個 repo 最多約 3 分鐘）時放到 default 佇列，它的逾時比 interactive 長
    return "default" if setup.get("portfolio_links") else "interactive"


async def github_repos(user_id: UUID, owner: str) -> dict:
    """列出 GitHub 帳號最近更新的公開 repo（不含 fork），給使用者勾選要讀哪些。"""
    owner = owner.strip().removeprefix("@")
    t = github.parse(owner) if "/" in owner or "." in owner else (owner, None)
    if not t or not github.NAME.match(t[0]):
        raise AppError(400, "VALIDATION_ERROR", "請輸入 GitHub 帳號或個人頁網址，例如 github.com/你的帳號", {"fields": {"owner": "invalid"}})
    await redis.rate_limit("github_list", str(user_id))
    try:
        prof = await github.read_profile(t[0])
    except github.ReadError as e:
        raise AppError(400, "GITHUB_UNAVAILABLE", str(e).replace("找不到這個 repo，可能是私人 repo 或網址打錯", "找不到這個 GitHub 帳號"))
    except Exception as e:
        log.warning("github_list_failed", owner=t[0], error=repr(e))
        raise AppError(503, "GITHUB_UNAVAILABLE", "連不到 GitHub，請稍後再試")
    return {"owner": t[0], "repos": prof["repos"], "max": settings.portfolio_max_repos}


# ---------- 建立 ----------
async def create(user_id: UUID, resume_id: UUID, target_ids: list[UUID], setup: dict) -> dict:
    target_ids = list(dict.fromkeys(target_ids))
    if len(target_ids) > MAX_TARGETS:
        raise AppError(400, "VALIDATION_ERROR", f"最多選 {MAX_TARGETS} 個職缺", {"fields": {"target_ids": "count"}})
    await redis.rate_limit("resume_revision", str(user_id))
    async with tx() as conn:
        r = await conn.fetchrow("SELECT id, parse_status FROM resumes WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL", resume_id, user_id)
        if not r:
            raise not_found("找不到這份履歷")
        if r["parse_status"] in ("pending", "parsing"):
            raise AppError(409, "RESOURCE_NOT_READY", "履歷還在解析，完成後再開始")
        if r["parse_status"] != "parsed":
            raise AppError(400, "VALIDATION_ERROR", "這份履歷沒有解析成功，請換一份或重新上傳", {"fields": {"resume_id": "unparsed"}})
        job_ids = []
        if target_ids:
            rows = await conn.fetch(
                """SELECT t.id, j.id AS job_id, j.parse_status FROM target_jobs t JOIN job_posts j ON j.id = t.job_post_id
                    WHERE t.id = ANY($1::uuid[]) AND t.user_id = $2 AND t.status = 'active' AND j.deleted_at IS NULL""",
                target_ids, user_id)
            if len(rows) != len(target_ids):
                raise not_found("找不到部分職缺，請重新整理後再選")
            if any(x["parse_status"] in ("pending", "parsing") for x in rows):
                raise AppError(409, "RESOURCE_NOT_READY", "有職缺還在整理內容，完成後再開始")
            by_id = {x["id"]: x["job_id"] for x in rows}
            job_ids = [by_id[t] for t in target_ids]
        rid = await conn.fetchval(
            "INSERT INTO resume_revisions (user_id, resume_id, target_job_ids, setup) VALUES ($1,$2,$3,$4) RETURNING id",
            user_id, resume_id, job_ids, setup)
        await wallet.hold(conn, user_id, "resume_revision", await rates.price(conn, "resume_revision"), ref_id=rid)
        await enqueue(conn, "screen_revision", {"revision_id": str(rid)}, queue=_cards_job_queue(setup), dedupe_key=f"revision_screen:{rid}")
    return await get(user_id, rid)


# ---------- 讀取 ----------
def line_text(ln: dict, d: dict) -> str | None:
    """這一條套用使用者的決定後要顯示的文字；None＝不出現在新版履歷。"""
    if d.get("accept") is False:          # 還原：新增的拿掉、改寫的換回原文、建議刪掉的留下
        return None if ln["change"] == "new" else ln["original"] if ln["change"] == "edit" else ln["text"]
    if ln["change"] == "remove":
        return None
    return d.get("text") or ln["text"]


def final_lines(result: dict, decisions: dict) -> dict:
    """套用使用者的決定，回傳同結構、只剩 text 的新版履歷。整段的每一條都刪掉時，那一段（標題）也拿掉。"""
    sections = []
    for s in result.get("sections") or []:
        entries = []
        for e in s["entries"]:
            lines = [t.strip() for ln in e["lines"] if (t := line_text(ln, decisions.get(ln["id"]) or {})) and t.strip()]
            if lines or (e["title"] and not e["lines"]):
                entries.append({"title": e["title"], "meta": e["meta"], "lines": lines})
        if entries:
            sections.append({"title": s["title"], "entries": entries})
    return {"name": result.get("name") or "", "headline": result.get("headline") or "", "contact": result.get("contact") or "",
            "sections": sections}


def _placeholders(doc: dict) -> int:
    texts = [doc["headline"]] + [x for s in doc["sections"] for e in s["entries"] for x in [e["title"], e["meta"], *e["lines"]]]
    return sum(len(PLACEHOLDER.findall(t)) for t in texts)


async def _out(conn: db.Connection, r) -> dict:
    jobs = await conn.fetch(
        """SELECT j.company_name, j.title FROM unnest($1::uuid[]) WITH ORDINALITY AS x(id, n)
             JOIN job_posts j ON j.id = x.id ORDER BY x.n""", r["target_job_ids"]) if r["target_job_ids"] else []
    resume = await conn.fetchrow("SELECT id, filename, parsed_json FROM resumes WHERE id = $1", r["resume_id"]) if r["resume_id"] else None
    saved = await conn.fetchrow("SELECT id, filename, parse_status FROM resumes WHERE id = $1 AND deleted_at IS NULL",
                                r["saved_resume_id"]) if r["saved_resume_id"] else None
    final = final_lines(r["result"], r["decisions"]) if r["result"] else None
    # 讀了哪些 GitHub repo：只回摘要（完整審閱很長，只在產生卡片與履歷時用）
    portfolio = [{"url": e["url"], "status": e["status"], "error": e.get("error"), "name": (e.get("repo") or {}).get("full_name"),
                  "files_read": len(e.get("files_read") or []), "purpose": (e.get("analysis") or {}).get("purpose")}
                 for e in r["portfolio"] or []]
    return {
        "id": str(r["id"]), "status": r["status"], "stage": r["stage"], "setup": r["setup"], "error": r["error"], "portfolio": portfolio,
        "resume": {"id": str(resume["id"]), "filename": resume["filename"]} if resume else None,
        "jobs": [{"company_name": j["company_name"], "title": j["title"]} for j in jobs],
        "screening": r["screening"], "advice": r["advice"],
        "cards": r["cards"], "answers": r["answers"], "result": r["result"], "decisions": r["decisions"],
        "placeholders": _placeholders(final) if final else 0,
        "review": r["review"], "review_status": r["review_status"],
        "review_stale": bool(final and r["review"] and r["review"].get("doc_hash") != _doc_hash(final)),
        "saved_resume": {"id": str(saved["id"]), "filename": saved["filename"], "parse_status": saved["parse_status"]} if saved else None,
        "created_at": r["created_at"], "finished_at": r["finished_at"],
    }


async def _owned(conn: db.Connection, user_id: UUID, rid: UUID, lock: bool = False) -> db.Record:
    r = await conn.fetchrow(f"SELECT * FROM resume_revisions WHERE id = $1 AND user_id = $2{' FOR UPDATE' if lock else ''}", rid, user_id)
    if not r:
        raise not_found("找不到這次履歷健檢")
    return r


async def get(user_id: UUID, rid: UUID) -> dict:
    async with db.connection() as conn:
        return await _out(conn, await _owned(conn, user_id, rid))


async def list_(user_id: UUID) -> list[dict]:
    async with db.connection() as conn:
        rs = await conn.fetch(
            """SELECT v.id, v.status, v.setup, v.created_at, v.target_job_ids, r.filename AS resume,
                      COALESCE(jsonb_array_length(v.cards), 0) AS card_count,
                      (SELECT count(*) FROM jsonb_object_keys(v.answers)) AS answered
                 FROM resume_revisions v LEFT JOIN resumes r ON r.id = v.resume_id
                WHERE v.user_id = $1 ORDER BY v.created_at DESC LIMIT 30""", user_id)
        names = dict(await conn.fetch("SELECT id, company_name FROM job_posts WHERE id = ANY($1::uuid[])",
                                      list({j for r in rs for j in r["target_job_ids"]}))) if rs else {}
    return [{"id": str(r["id"]), "status": r["status"], "goal": r["setup"].get("goal"), "created_at": r["created_at"],
             "resume": r["resume"], "companies": [names[j] for j in r["target_job_ids"] if j in names],
             "card_count": r["card_count"], "answered": r["answered"]} for r in rs]


# ---------- 回答卡片 ----------
def _choices(card: dict, a: dict) -> list[str]:
    """回答選了哪些選項，照卡片上的順序。單選卡只留一個；複選卡選了「沒有」這類互斥選項就只留它。
    舊版前端只送 choice（一個選項），一樣接受。"""
    picked = set(a.get("choices") or []) or ({a["choice"]} if a.get("choice") else set())
    opts = [o for o in card.get("options") or [] if o["label"] in picked]
    if not card.get("multi"):
        opts = opts[:1]
    elif any(o.get("exclusive") for o in opts):
        opts = [next(o for o in opts if o.get("exclusive"))]
    return [o["label"] for o in opts]


async def put_answers(user_id: UUID, rid: UUID, answers: dict[str, dict]) -> dict:
    """存目前的回答（整份取代，前端每答一張就送一次）。已經有建議時也可以補充回答，之後再重新整理建議。"""
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] not in ("answering", "advised") or not r["cards"]:
            raise AppError(409, "STATE_CONFLICT", "這次修改已經不能再改回答了")
        n = len(r["cards"] or [])
        clean = {}
        for k, a in answers.items():
            if not k.isdigit() or int(k) >= n:
                continue
            choices = _choices(r["cards"][int(k)], a)
            clean[k] = {"choice": "、".join(choices) or None, "choices": choices, "text": (a.get("text") or "").strip()[:1000],
                        "skipped": bool(a.get("skipped"))}
        await conn.execute("UPDATE resume_revisions SET answers = $2 WHERE id = $1", rid, clean)
        r = await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid)
        return await _out(conn, r)


async def _recard(conn: db.Connection, r) -> None:
    await conn.execute("UPDATE resume_revisions SET status = 'carding', error = NULL WHERE id = $1", r["id"])
    await enqueue(conn, "build_revision_cards", {"revision_id": str(r["id"])}, queue=_cards_job_queue(r["setup"]),
                  dedupe_key=f"revision_cards:{r['id']}")


async def _restart(conn: db.Connection, r) -> None:
    """初篩或第一次建議沒成功：從頭再跑（讀過的 GitHub、做過的初篩會沿用）。"""
    await conn.execute("UPDATE resume_revisions SET status = 'carding', error = NULL WHERE id = $1", r["id"])
    await enqueue(conn, "screen_revision", {"revision_id": str(r["id"])}, queue=_cards_job_queue(r["setup"]),
                  dedupe_key=f"revision_screen:{r['id']}")


async def ask(user_id: UUID, rid: UUID) -> dict:
    """看完建議、想要更準 → 產生問題卡片（選填）。已經產生過就沿用，前端接著回答。"""
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] != "advised" or r["cards"]:
            return await _out(conn, r)
        await redis.rate_limit("revision_cards", str(user_id))
        await conn.execute("UPDATE resume_revisions SET status = 'carding', stage = 'cards', error = NULL WHERE id = $1", rid)
        await enqueue(conn, "build_revision_cards", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision_cards:{rid}")
        return await _out(conn, await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid))


async def advise(user_id: UUID, rid: UUID) -> dict:
    """（重新）整理修改建議：回答完卡片、或失敗了再按一次。"""
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] in ("carding", "advising", "generating"):
            return await _out(conn, r)
        if r["status"] == "ready":
            raise AppError(409, "STATE_CONFLICT", "這次健檢已經完成了")
        if r["status"] == "advised" and not r["answers"]:
            return await _out(conn, r)          # 沒有補充回答：建議不會變，不用重做
        if r["status"] == "failed" and r["advice"] is None and not r["cards"]:
            await _restart(conn, r)
        else:
            await redis.rate_limit("revision_advice", str(user_id))
            await conn.execute("UPDATE resume_revisions SET status = 'advising', error = NULL WHERE id = $1", rid)
            await enqueue(conn, "build_revision_advice", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision_advice:{rid}")
        return await _out(conn, await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid))


async def generate(user_id: UUID, rid: UUID) -> dict:
    """看完建議、選擇「幫我改寫」→ 產生新版履歷。失敗的可以再按一次：卡片沒產生成功就重產卡片，否則重產履歷。
    舊版前端答完卡片會直接呼叫這裡（answering → generating），照樣可以用。"""
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] in ("carding", "advising", "generating"):
            return await _out(conn, r)
        if r["status"] == "ready":
            raise AppError(409, "STATE_CONFLICT", "新版履歷已經產生了")
        if r["status"] == "failed" and not r["cards"]:
            await _recard(conn, r)
        else:
            await conn.execute("UPDATE resume_revisions SET status = 'generating', error = NULL WHERE id = $1", rid)
            await enqueue(conn, "build_revision", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision:{rid}")
        return await _out(conn, await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid))


# ---------- 結果 ----------
async def put_decisions(user_id: UUID, rid: UUID, decisions: dict[str, dict]) -> dict:
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] != "ready":
            raise AppError(409, "STATE_CONFLICT", "新版履歷還沒產生")
        ids = {ln["id"] for s in r["result"]["sections"] for e in s["entries"] for ln in e["lines"]}
        clean = {}
        for k, d in decisions.items():
            if k not in ids:
                continue
            item = {"accept": d.get("accept") is not False}
            if text := (d.get("text") or "").strip()[:1000]:
                item["text"] = text
            if not item["accept"] or "text" in item:
                clean[k] = item
        await conn.execute("UPDATE resume_revisions SET decisions = $2 WHERE id = $1", rid, clean)
        return await _out(conn, await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid))


def _filename(r) -> str:
    base = (r["result"].get("name") or "履歷").strip()[:40]
    return f"{base}_履歷_{r['created_at']:%Y%m%d}.docx"


def build_docx(doc: dict) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    d = docx.Document()
    style = d.styles["Normal"]
    style.font.size = Pt(10.5)
    style.font.name = "Microsoft JhengHei"
    # 中文字型要另外設定 eastAsia，否則 Word 會用預設的新細明體
    style.element.rPr.rFonts.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}eastAsia", "Microsoft JhengHei")
    for sec in d.sections:
        sec.top_margin = sec.bottom_margin = Pt(42)
        sec.left_margin = sec.right_margin = Pt(50)
    p = d.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(doc["name"] or "履歷")
    run.bold = True
    run.font.size = Pt(20)
    for extra in (doc["headline"], doc["contact"]):
        if extra:
            q = d.add_paragraph(extra)
            q.alignment = WD_ALIGN_PARAGRAPH.CENTER
            q.paragraph_format.space_after = Pt(2)
    for s in doc["sections"]:
        hd = d.add_paragraph()
        hd.paragraph_format.space_before = Pt(12)
        hr = hd.add_run(s["title"])
        hr.bold = True
        hr.font.size = Pt(13)
        hr.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        for e in s["entries"]:
            if e["title"] or e["meta"]:
                t = d.add_paragraph()
                t.paragraph_format.space_before = Pt(6)
                t.paragraph_format.space_after = Pt(2)
                if e["title"]:
                    t.add_run(e["title"]).bold = True
                if e["meta"]:
                    m = t.add_run(f"　{e['meta']}")
                    m.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            flat = not e["title"] and len(e["lines"]) == 1
            for line in e["lines"]:
                para = d.add_paragraph(line) if flat else d.add_paragraph(line, style="List Bullet")
                para.paragraph_format.space_after = Pt(1)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def docx_file(user_id: UUID, rid: UUID) -> tuple[bytes, str]:
    async with db.connection() as conn:
        r = await _owned(conn, user_id, rid)
    if r["status"] != "ready":
        raise AppError(409, "STATE_CONFLICT", "新版履歷還沒產生")
    return build_docx(final_lines(r["result"], r["decisions"])), _filename(r)


async def save(user_id: UUID, rid: UUID, set_primary: bool) -> dict:
    """存成新的一份履歷（Word），走一般的解析流程；原本那份不動。"""
    async with db.connection() as conn:
        r = await _owned(conn, user_id, rid)
    if r["status"] != "ready":
        raise AppError(409, "STATE_CONFLICT", "新版履歷還沒產生")
    data = build_docx(final_lines(r["result"], r["decisions"]))
    new_id = uuid.uuid4()
    key = f"users/{user_id}/resumes/{new_id}.docx"
    await storage.put(key, data, DOCX)
    try:
        async with tx() as conn:
            await conn.execute("SELECT 1 FROM users WHERE id = $1 FOR UPDATE", user_id)
            if await uploads.resume_count(conn, user_id) >= settings.resume_max_count:
                raise uploads.resume_limit_error()
            if set_primary:
                await conn.execute("UPDATE resumes SET is_primary = false WHERE user_id = $1 AND is_primary", user_id)
            primary = set_primary or not await conn.fetchval(
                "SELECT 1 FROM resumes WHERE user_id = $1 AND is_primary AND deleted_at IS NULL", user_id)
            await conn.execute(
                """INSERT INTO resumes (id, user_id, filename, mime_type, size_bytes, file_key, sha256, is_primary)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                new_id, user_id, _filename(r), DOCX, len(data), key, hashlib.sha256(data).hexdigest(), primary)
            await conn.execute("UPDATE resume_revisions SET saved_resume_id = $2 WHERE id = $1", rid, new_id)
            await enqueue(conn, "parse_resume", {"resume_id": str(new_id)}, dedupe_key=f"parse_resume:{new_id}")
    except Exception:
        await purge.later([key])
        raise
    return await get(user_id, rid)


def _doc_hash(doc: dict) -> str:
    return hashlib.sha256(rs.doc_text(doc).encode()).hexdigest()[:16]


async def start_review(user_id: UUID, rid: UUID) -> dict:
    """重新做初篩檢查（使用者改過履歷之後）。"""
    await redis.rate_limit("revision_review", str(user_id))
    async with tx() as conn:
        r = await _owned(conn, user_id, rid, lock=True)
        if r["status"] != "ready":
            raise AppError(409, "STATE_CONFLICT", "新版履歷還沒產生")
        if r["review_status"] not in ("pending", "running"):
            await conn.execute("UPDATE resume_revisions SET review_status = 'pending' WHERE id = $1", rid)
            await enqueue(conn, "review_revision", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision_review:{rid}")
        return await _out(conn, await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1", rid))


# ---------- worker ----------
async def _inputs(conn: db.Connection, r) -> tuple[dict | None, str | None, list[dict]]:
    res = await conn.fetchrow("SELECT parsed_json, parsed_text FROM resumes WHERE id = $1", r["resume_id"]) if r["resume_id"] else None
    jobs = await conn.fetch(
        """SELECT j.* FROM unnest($1::uuid[]) WITH ORDINALITY AS x(id, n) JOIN job_posts j ON j.id = x.id
            WHERE j.deleted_at IS NULL ORDER BY x.n""", r["target_job_ids"]) if r["target_job_ids"] else []
    return (res["parsed_json"] if res else None, res["parsed_text"] if res else None,
            [{"company_name": j["company_name"], "title": j["title"], "duties": list(j["duties"] or []),
              "requirements": list(j["requirements"] or []), "tags": list(j["tags"] or [])} for j in jobs])


async def _fail(rid: UUID, e: Exception) -> None:
    log.warning("revision_failed", revision_id=str(rid), error=repr(e))
    async with db.transaction() as conn:
        # 已經給過建議（之後補充回答、重新整理建議失敗）：退回原本的建議，點數不退，使用者可以再試
        if await conn.execute("UPDATE resume_revisions SET status = 'advised', stage = NULL, error = $2 WHERE id = $1 AND advice IS NOT NULL",
                              rid, str(e)[:300] or "產生失敗") != "UPDATE 0":
            return
        await conn.execute("UPDATE resume_revisions SET status = 'failed', stage = NULL, error = $2 WHERE id = $1", rid, str(e)[:300] or "產生失敗")
        await wallet.refund_ref(conn, "resume_revision", rid, "履歷修改失敗，全數退回")


async def _prepare(r, parsed: dict | None, raw: str | None, jobs: list[dict]) -> tuple[list | None, dict]:
    """讀 GitHub、初篩原履歷；重試時沿用已經做過的結果。"""
    rid = r["id"]
    portfolio = r["portfolio"]
    links = r["setup"].get("portfolio_links") or []
    if links and portfolio is None:          # 重試時不重讀：已經讀過的結果存在 portfolio
        async with db.connection() as conn:
            await conn.execute("UPDATE resume_revisions SET stage = 'portfolio' WHERE id = $1", rid)
        portfolio = await career.read_portfolio(links, r["user_id"])
        async with db.connection() as conn:
            await conn.execute("UPDATE resume_revisions SET portfolio = $2 WHERE id = $1", rid, portfolio)
    screening = r["screening"]
    if screening is None:                    # 先初篩原履歷，卡片再針對初篩的問題問；重試時不重做
        async with db.connection() as conn:
            await conn.execute("UPDATE resume_revisions SET stage = 'screening' WHERE id = $1", rid)
        screening = await _screen(r, parsed, raw, jobs)
        async with db.connection() as conn:
            await conn.execute("UPDATE resume_revisions SET screening = $2 WHERE id = $1", rid, screening)
    return portfolio, screening


async def handle_screen(payload: dict) -> None:
    """建立後的第一步：讀 GitHub → 初篩 → 直接整理修改建議（不用先回答問題）。"""
    rid = UUID(payload["revision_id"])
    async with db.connection() as conn:
        r = await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1 AND status = 'carding'", rid)
        if not r:
            return
        parsed, raw, jobs = await _inputs(conn, r)
    await _prepare(r, parsed, raw, jobs)
    async with tx() as conn:
        done = await conn.execute("UPDATE resume_revisions SET status = 'advising', stage = NULL WHERE id = $1 AND status = 'carding'", rid)
        if done != "UPDATE 0":
            await enqueue(conn, "build_revision_advice", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision_advice:{rid}")


async def handle_cards(payload: dict) -> None:
    """選填的問題卡片（看完建議後想要更準）。舊版建立的健檢也走這裡：沒有初篩就先初篩。"""
    rid = UUID(payload["revision_id"])
    async with db.connection() as conn:
        r = await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1 AND status = 'carding'", rid)
        if not r:
            return
        parsed, raw, jobs = await _inputs(conn, r)
    portfolio, screening = await _prepare(r, parsed, raw, jobs)
    async with db.connection() as conn:
        await conn.execute("UPDATE resume_revisions SET stage = 'cards' WHERE id = $1", rid)
    try:
        out = await rv.build_cards(setup=r["setup"], parsed=parsed, raw=raw, jobs=jobs, portfolio=portfolio,
                                   screening=screening or None, user_id=r["user_id"])
    except Exception as e:
        return await _fail(rid, e)
    found = []
    for c in out.cards[:MAX_CARDS]:
        kind = c.kind if c.kind in KINDS else "missing"
        if kind == "gap" and not jobs:          # 沒選職缺不該有缺口卡
            continue
        if kind == "prune":                     # 刪減卡：一定要指出原文；選項固定
            if not c.quote.strip():
                continue
            opts = [{"label": lb, "opens_detail": od} for lb, od in rv.PRUNE_OPTIONS]
        else:
            opts = [{"label": o.label.strip()[:16], "opens_detail": o.opens_detail, "exclusive": o.exclusive}
                    for o in c.options[:4] if o.label.strip()]
        multi = kind != "prune" and c.multi and len(opts) > 2 and sum(not o["exclusive"] for o in opts) >= 2
        if not multi:
            for o in opts:
                o["exclusive"] = False
        card = {"kind": kind, "context": c.context.strip()[:80], "question": c.question.strip()[:100], "options": opts, "multi": multi,
                "detail_prompt": c.detail_prompt.strip()[:80], "example": c.example.strip()[:100]}
        if kind == "prune":
            card["quote"] = c.quote.strip()[:120]
        found.append(card)
    found.sort(key=lambda c: KIND_ORDER[c["kind"]])          # 先補再刪
    cards = rv.portfolio_cards(portfolio) + found + ([dict(rv.TRIM_CARD)] if found else [])
    if not cards:
        return await _fail(rid, RuntimeError("AI 沒有想到要問的問題，請再試一次"))
    async with db.connection() as conn:
        # 已經有建議（選填的補充問題）：狀態留在 advised，前端接著問；舊流程還沒有建議 → answering
        await conn.execute("""UPDATE resume_revisions SET status = CASE WHEN advice IS NULL THEN 'answering' ELSE 'advised' END,
                                     stage = NULL, cards = $2 WHERE id = $1 AND status = 'carding'""", rid, cards)


def original_doc(parsed: dict | None, raw: str | None) -> dict:
    """原履歷 → 跟新版同樣的結構，給規則檢查用（經歷有沒有日期看解析結果，其他看原文）。"""
    p = parsed or {}
    exp = [{"title": "｜".join(x for x in (e.get("title"), e.get("org")) if x), "meta": " – ".join(x for x in (e.get("start"), e.get("end")) if x),
            "lines": []} for e in p.get("experiences") or []]
    lines = [x.strip() for x in (raw or "").splitlines() if x.strip()]
    return {"name": p.get("name") or "", "headline": "", "contact": "",
            "sections": [{"title": "工作經歷", "entries": exp}, {"title": "原文", "entries": [{"title": "", "meta": "", "lines": lines}]}]}


def _quote_original(raw: str | None, quote: str) -> str:
    """初篩指出的原文：要真的出現在原履歷裡才留著（模型有時會改寫引用）。"""
    q = quote.strip()[:120]
    return q if len(re.sub(r"\s+", "", q)) >= 4 and re.sub(r"\s+", "", q) in re.sub(r"\s+", "", raw or "") else ""


async def _screen(r, parsed: dict | None, raw: str | None, jobs: list[dict]) -> dict:
    """初篩原履歷。失敗不擋後面的流程：回傳 {}（卡片照樣產生，畫面上不顯示初篩）。"""
    setup = r["setup"]
    rules = [x for x in rs.rule_checks(original_doc(parsed, raw), language=setup.get("language", "zh"), length=setup.get("length", "one"))
             if "待補" not in x["title"]]           # 原履歷不會有待補標記，方括號多半是原文本來就有的
    try:
        out = await rv.screen(setup=setup, parsed=parsed, raw=raw, jobs=jobs, rules=rules, user_id=r["user_id"])
    except Exception as e:
        log.warning("revision_screen_failed", revision_id=str(r["id"]), error=repr(e))
        return {}
    issues = [{"perspective": i.perspective if i.perspective in ("hr", "manager") else "hr",
               "severity": i.severity if i.severity in SEVERITY else "medium", "title": i.title.strip()[:40], "detail": i.detail.strip()[:140],
               "quote": _quote_original(raw, i.quote)} for i in out.issues[:8] if i.title.strip()]
    issues += [{"perspective": "check", **x, "quote": ""} for x in rules]
    issues.sort(key=lambda x: SEVERITY[x["severity"]])
    return {"verdict": out.verdict if out.verdict in rs.VERDICTS else "borderline", "verdict_reason": out.verdict_reason.strip()[:100],
            "first_impression": out.first_impression.strip()[:120], "score": max(0, min(100, out.score)),
            "strengths": [x.strip()[:60] for x in out.strengths[:3] if x.strip()], "issues": issues,
            # 關鍵字比對原文＋解析出的技能（有些履歷的技能在表格或圖片裡，原文抽不到）
            "keywords": rs.keywords_present(out.keywords[:15], f"{raw or ''}\n{' '.join((parsed or {}).get('skills') or [])}") if jobs else [],
            "prompt_version": rv.PV_SCREEN}


async def handle_advice(payload: dict) -> None:
    rid = UUID(payload["revision_id"])
    async with db.connection() as conn:
        r = await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1 AND status = 'advising'", rid)
        if not r:
            return
        parsed, raw, jobs = await _inputs(conn, r)
    cards = r["cards"] or []
    try:
        out = await rv.advise(setup=r["setup"], parsed=parsed, raw=raw, jobs=jobs, cards=cards, answers=r["answers"],
                              screening=r["screening"] or None, portfolio=r["portfolio"], user_id=r["user_id"])
    except Exception as e:
        return await _fail(rid, e)
    items = [{"perspective": i.perspective if i.perspective in ("hr", "manager") else "hr",
              "severity": i.severity if i.severity in SEVERITY else "medium", "title": i.title.strip()[:40],
              "quote": _quote_original(raw, i.quote), "why": i.why.strip()[:140], "how": i.how.strip()[:160],
              "example": i.example.strip()[:300], "card": i.card if 0 <= i.card < len(cards) else -1}
             for i in out.items[:10] if i.title.strip()]
    items.sort(key=lambda x: SEVERITY[x["severity"]])
    advice = {"summary": out.summary.strip()[:200], "items": items, "prompt_version": rv.PV_ADVICE}
    async with db.connection() as conn:
        await conn.execute("UPDATE resume_revisions SET status = 'advised', advice = $2, error = NULL WHERE id = $1 AND status = 'advising'",
                           rid, advice)


def _clean_result(out: rv.RevisionOut, n_cards: int) -> dict:
    sections = []
    for si, s in enumerate(out.sections[:8]):
        entries = []
        for ei, e in enumerate(s.entries[:12]):
            lines = []
            for li, ln in enumerate(e.lines[:12]):
                if not ln.text.strip():
                    continue
                change = ln.change if ln.change in CHANGES else "keep"
                if change == "edit" and not ln.original.strip():
                    change = "keep"
                lines.append({"id": f"s{si}e{ei}l{li}", "text": ln.text.strip()[:600], "change": change,
                              "original": ln.original.strip()[:600] if change == "edit" else "",
                              "reason": ln.reason.strip()[:80] if change != "keep" else "",
                              "card": ln.card if change != "keep" and 0 <= ln.card < n_cards else -1})
            entries.append({"title": e.title.strip()[:120], "meta": e.meta.strip()[:80], "lines": lines})
        sections.append({"title": s.title.strip()[:30] or "其他", "entries": entries})
    return {"name": out.name.strip()[:60], "headline": out.headline.strip()[:120], "contact": out.contact.strip()[:200],
            "sections": sections, "summary": out.summary.strip()[:200], "tips": [t.strip()[:80] for t in out.tips[:3] if t.strip()]}


async def handle_build(payload: dict) -> None:
    rid = UUID(payload["revision_id"])
    async with db.connection() as conn:
        r = await conn.fetchrow("SELECT * FROM resume_revisions WHERE id = $1 AND status = 'generating'", rid)
        if not r:
            return
        parsed, raw, jobs = await _inputs(conn, r)
    try:
        out = await rv.build_resume(setup=r["setup"], parsed=parsed, raw=raw, jobs=jobs, cards=r["cards"] or [], answers=r["answers"],
                                    portfolio=r["portfolio"], advice=r["advice"], user_id=r["user_id"])
    except Exception as e:
        return await _fail(rid, e)
    async with tx() as conn:
        done = await conn.execute(
            """UPDATE resume_revisions SET status = 'ready', result = $2, decisions = '{}', prompt_version = $3, finished_at = now(),
                      review = NULL, review_status = 'pending'
                WHERE id = $1 AND status = 'generating'""", rid, _clean_result(out, len(r["cards"] or [])), rv.PV_RESUME)
        if done != "UPDATE 0":                   # 新版好了就接著做初篩檢查（使用者先看到新版，檢查結果幾十秒後出現）
            await enqueue(conn, "review_revision", {"revision_id": str(rid)}, queue="interactive", dedupe_key=f"revision_review:{rid}")


def _quote_line(result: dict, decisions: dict, quote: str) -> str | None:
    """審閱指出的那一條（逐字引用）→ line id，前端點了可以直接跳過去編輯。"""
    q = re.sub(r"\s+", "", quote)
    if len(q) < 4:
        return None
    for s in result["sections"]:
        for e in s["entries"]:
            for ln in e["lines"]:
                t = re.sub(r"\s+", "", line_text(ln, decisions.get(ln["id"]) or {}) or "")
                if t and (q in t or t in q):
                    return ln["id"]
    return None


async def handle_review(payload: dict) -> None:
    rid = UUID(payload["revision_id"])
    async with db.connection() as conn:
        r = await conn.fetchrow(
            """UPDATE resume_revisions SET review_status = 'running' WHERE id = $1 AND status = 'ready'
                  AND review_status IN ('pending','running') RETURNING *""", rid)
        if not r:
            return
        parsed, raw, jobs = await _inputs(conn, r)
    setup = r["setup"]
    doc = final_lines(r["result"], r["decisions"])
    rules = rs.rule_checks(doc, language=setup.get("language", "zh"), length=setup.get("length", "one"))
    try:
        out = await rv.review(setup=setup, parsed=parsed, raw=raw, jobs=jobs, doc=doc, rules=rules, user_id=r["user_id"])
    except Exception as e:
        log.warning("revision_review_failed", revision_id=str(rid), error=repr(e))
        async with db.connection() as conn:
            await conn.execute("UPDATE resume_revisions SET review_status = 'failed' WHERE id = $1", rid)
        return
    issues = [{"perspective": i.perspective if i.perspective in ("hr", "manager") else "hr",
               "severity": i.severity if i.severity in SEVERITY else "medium", "title": i.title.strip()[:40], "detail": i.detail.strip()[:140],
               "line_id": _quote_line(r["result"], r["decisions"], i.quote)} for i in out.issues[:8] if i.title.strip()]
    issues += [{"perspective": "check", **x, "line_id": None} for x in rules]
    issues.sort(key=lambda x: SEVERITY[x["severity"]])
    review = {"verdict": out.verdict if out.verdict in rs.VERDICTS else "borderline", "verdict_reason": out.verdict_reason.strip()[:100],
              "first_impression": out.first_impression.strip()[:120],
              "score_before": max(0, min(100, out.score_before)), "score_after": max(0, min(100, out.score_after)),
              "strengths": [x.strip()[:60] for x in out.strengths[:3] if x.strip()], "issues": issues,
              "keywords": rs.keywords_present(out.keywords[:15], rs.doc_text(doc)) if jobs else [],
              "doc_hash": _doc_hash(doc), "prompt_version": rv.PV_REVIEW}
    async with db.connection() as conn:
        await conn.execute("UPDATE resume_revisions SET review = $2, review_status = 'ready' WHERE id = $1 AND review_status = 'running'",
                           rid, review)
