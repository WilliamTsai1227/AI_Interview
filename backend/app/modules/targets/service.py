"""目標職缺：練習單位。加入時一次完成「建立職缺 → 解析 → 出第一組題目 → 產生面試建議」。

使用者可以編輯自己貼上的原始職缺內容；存檔只改文字並標記 jd_outdated，不會自動呼叫 AI。
使用者按「依新內容重新出題」（regenerate）才重新解析職缺、換掉 Ava 出的題目、重新產生面試建議。
"""
from uuid import UUID

import structlog

from app.ai import text
from app.core import db, purge, redis
from app.core.errors import AppError, not_found
from app.modules.jobs import insight
from app.modules.jobs import service as jobs
from app.modules.membership import rates, wallet
from app.modules.resumes import service as resumes
from app.workers.queue import enqueue, tx

log = structlog.get_logger()

INITIAL_QUESTIONS = 8

_SELECT = """
SELECT t.*, j.source, j.company_name, j.title, j.location_text, j.city, j.tags, j.parse_status, j.salary_text,
       j.employment_type, j.work_mode, j.work_mode_note, j.about, j.summary, j.duties, j.requirements, j.source_site,
       j.source_url, j.last_verified_at, j.updated_at AS job_updated_at, j.raw_text,
       r.filename AS resume_filename,
       qs.id AS set_id, qs.status AS set_status,
       (SELECT count(*) FROM question_set_items i WHERE i.set_id = qs.id AND i.deleted_at IS NULL) AS item_count,
       (SELECT count(*) FROM question_set_items i WHERE i.set_id = qs.id AND i.deleted_at IS NULL AND i.source = 'user') AS custom_count,
       p.id AS prep_id, p.status AS prep_status, p.match_score,
       (SELECT count(*) FROM prep_likely_questions l WHERE l.prep_id = p.id) AS likely_count,
       (SELECT count(*) FILTER (WHERE c.is_checked) FROM prep_checklist_items c WHERE c.prep_id = p.id) AS checklist_done,
       (SELECT count(*) FROM prep_checklist_items c WHERE c.prep_id = p.id) AS checklist_total,
       lr.session_id AS last_session_id, lr.overall_score AS last_score, lr.ended_at AS last_ended_at,
       (SELECT count(*) FROM question_generations g WHERE g.set_id = qs.id AND g.status IN ('pending','running')) AS gen_running,
       ji.status AS insight_status, ji.insight
  FROM target_jobs t
  JOIN job_posts j ON j.id = t.job_post_id
  LEFT JOIN job_insights ji ON ji.job_post_id = t.job_post_id
  LEFT JOIN resumes r ON r.id = t.resume_id AND r.deleted_at IS NULL
  LEFT JOIN question_sets qs ON qs.target_job_id = t.id
  LEFT JOIN interview_preps p ON p.target_job_id = t.id
  LEFT JOIN LATERAL (
       SELECT s.id AS session_id, rep.overall_score, s.ended_at
         FROM interview_sessions s JOIN interview_reports rep ON rep.session_id = s.id AND rep.status = 'ready'
        WHERE s.target_job_id = t.id ORDER BY s.ended_at DESC NULLS LAST LIMIT 1) lr ON true
"""


def target_out(r, detail: bool = False) -> dict:
    r = dict(r)
    job = {"id": str(r["job_post_id"]), "source": r["source"], "company_name": r["company_name"], "title": r["title"],
           "location_text": r["location_text"], "city": r["city"], "tags": list(r["tags"] or []),
           "parse_status": r["parse_status"], "salary_text": r["salary_text"], "employment_type": r["employment_type"],
           "work_mode": r["work_mode"], "work_mode_note": r["work_mode_note"], "source_site": r["source_site"],
           "source_site_label": jobs.SITE_LABEL.get(r["source_site"] or "", r["source_site"]),
           "source_url": r["source_url"], "last_verified_at": r["last_verified_at"], "updated_at": r["job_updated_at"]}
    if detail:
        job.update({"about": r["about"], "summary": r["summary"], "duties": r["duties"] or [],
                    "requirements": r["requirements"] or [],
                    "insight": insight.out(r["insight_status"], r["insight"]),
                    # 平台職缺的原文只給 AI 用，不回傳給前端；使用者自己貼的才回傳
                    "raw_text": r["raw_text"] if r["source"] == "user" else None})
    set_status = r["set_status"] or "preparing"
    if r["gen_running"] and set_status == "ready" and not r["item_count"]:
        set_status = "preparing"
    return {
        "id": str(r["id"]), "status": r["status"], "job": job,
        "resume": {"id": str(r["resume_id"]), "filename": r["resume_filename"]} if r["resume_id"] else None,
        "match_score": r["match_score"],
        "question_set": {"id": str(r["set_id"]) if r["set_id"] else None, "status": set_status,
                         "item_count": r["item_count"] or 0, "custom_count": r["custom_count"] or 0},
        "prep": {"id": str(r["prep_id"]) if r["prep_id"] else None, "status": r["prep_status"] or "pending",
                 "likely_count": r["likely_count"] or 0, "checklist_done": r["checklist_done"] or 0,
                 "checklist_total": r["checklist_total"] or 0},
        "last_report": {"session_id": str(r["last_session_id"]), "overall_score": r["last_score"],
                        "ended_at": r["last_ended_at"]} if r["last_session_id"] else None,
        "jd_outdated": r["jd_outdated"], "last_practiced_at": r["last_practiced_at"], "created_at": r["created_at"],
        "application": {"status": r["application_status"], "applied_at": r["applied_at"],
                        "updated_at": r["application_updated_at"]},
    }


async def fetch(conn: db.Connection, user_id: UUID, target_id: UUID, *, active_only: bool = False) -> db.Record:
    r = await conn.fetchrow(f"{_SELECT} WHERE t.id = $1 AND t.user_id = $2", target_id, user_id)
    if not r or (active_only and r["status"] != "active"):
        raise not_found("找不到這個目標職缺")
    return r


async def list_(user_id: UUID) -> list[dict]:
    async with db.connection() as conn:
        rs = await conn.fetch(
            f"{_SELECT} WHERE t.user_id = $1 AND t.status = 'active' "
            "ORDER BY COALESCE(t.last_practiced_at, t.created_at) DESC LIMIT 30", user_id)
    return [target_out(r) for r in rs]


async def get(user_id: UUID, target_id: UUID) -> dict:
    async with db.connection() as conn:
        r = await fetch(conn, user_id, target_id)
    if r["insight_status"] is None and (r["source"] != "user" or r["parse_status"] in ("parsed", "failed")):
        # 這個功能上線前加入的職缺：第一次打開時補產生解讀
        async with tx() as conn:
            await insight.start(conn, user_id, r["job_post_id"])
            r = await fetch(conn, user_id, target_id)
    return target_out(r, detail=True)


async def retry_insight(user_id: UUID, target_id: UUID) -> dict:
    async with tx() as conn:
        r = await fetch(conn, user_id, target_id)
        if r["insight_status"] != "failed":
            raise AppError(409, "STATE_CONFLICT", "職缺解讀不需要重新產生")
        await insight.start(conn, user_id, r["job_post_id"], force=True)
        r = await fetch(conn, user_id, target_id)
    return target_out(r, detail=True)


async def _create_children(conn: db.Connection, user_id: UUID, target_id: UUID, job_id: UUID,
                           resume_id: UUID | None, job_ready: bool, charge_id: UUID | None = None) -> None:
    set_id = await conn.fetchval(
        "INSERT INTO question_sets (user_id, target_job_id) VALUES ($1, $2) RETURNING id", user_id, target_id)
    from app.modules.bank import service as bank
    if await bank.auto_apply(conn, user_id):          # 設定了「新增職缺時自動加入常用題目」
        await bank.copy_into(conn, user_id, set_id)
    prep_id = await conn.fetchval(
        "INSERT INTO interview_preps (user_id, target_job_id, job_post_id, resume_id) VALUES ($1, $2, $3, $4) RETURNING id",
        user_id, target_id, job_id, resume_id)
    if job_ready:
        await _start_initial(conn, user_id, set_id, prep_id, resume_id, job_id, charge_id=charge_id)


async def _start_initial(conn: db.Connection, user_id: UUID, set_id: UUID, prep_id: UUID, resume_id: UUID | None,
                         job_id: UUID, replace: bool = False, charge_id: UUID | None = None) -> None:
    from app.modules.preps import service as preps
    from app.modules.questions import service as questions
    await questions.start_generation(conn, user_id, set_id, {"categories": [], "difficulty": "medium",
                                                             "count": INITIAL_QUESTIONS, "note": "", "initial": True,
                                                             "replace_ai": replace,
                                                             **({"charge_id": str(charge_id)} if charge_id else {})})
    await preps.start_generation(conn, prep_id, "analyze",
                                 {"resume_id": str(resume_id) if resume_id else None, "initial": True}, quiet=True)
    # 職缺解讀跟職缺走：平台職缺已經有人產生過就直接共用；依新內容重新出題時重新產生
    await insight.start(conn, user_id, job_id, force=replace)


async def after_job_ready(conn: db.Connection, target_id: UUID, replace: bool = False, charge_id: UUID | None = None) -> None:
    t = await conn.fetchrow(
        """
        SELECT t.user_id, t.resume_id, t.job_post_id, qs.id AS set_id, p.id AS prep_id FROM target_jobs t
          JOIN question_sets qs ON qs.target_job_id = t.id JOIN interview_preps p ON p.target_job_id = t.id
         WHERE t.id = $1
        """, target_id)
    if t:
        await _start_initial(conn, t["user_id"], t["set_id"], t["prep_id"], t["resume_id"], t["job_post_id"], replace, charge_id)


async def create(user_id: UUID, raw_text: str | None, job_post_id: UUID | None, resume_id: UUID | None,
                 source_url: str | None = None, title: str | None = None, company_name: str | None = None) -> tuple[int, dict]:
    await redis.rate_limit("target_create", str(user_id))
    async with tx() as conn:
        if resume_id:
            await resumes.owned(conn, user_id, resume_id)
        else:
            resume_id = await resumes.primary_id(conn, user_id)
        if job_post_id:
            job = await conn.fetchrow(
                """SELECT * FROM job_posts WHERE id = $1 AND deleted_at IS NULL
                     AND ((source = 'catalog' AND review_status = 'published') OR owner_user_id = $2)""",
                job_post_id, user_id)
            if not job:
                raise not_found("找不到這個職缺")
            existing = await conn.fetchrow("SELECT id, status FROM target_jobs WHERE user_id = $1 AND job_post_id = $2",
                                           user_id, job_post_id)
            if existing:
                if existing["status"] != "active":
                    await conn.execute("UPDATE target_jobs SET status = 'active' WHERE id = $1", existing["id"])
                return 200, target_out(await fetch(conn, user_id, existing["id"]), detail=True)
            tid = await conn.fetchval(
                "INSERT INTO target_jobs (user_id, job_post_id, resume_id) VALUES ($1, $2, $3) RETURNING id",
                user_id, job_post_id, resume_id)
            cid = await _charge_create(conn, user_id, tid)
            await _create_children(conn, user_id, tid, job_post_id, resume_id, job_ready=True, charge_id=cid)
        else:
            raw = _check_raw(raw_text or "")
            p = text.rough_parse_jd(raw)
            company, ttl = (company_name or p["company_name"])[:120], (title or p["title"])[:120]
            jid = await conn.fetchval(
                """
                INSERT INTO job_posts (source, owner_user_id, company_name, title, raw_text, parse_status, tags, search_text,
                                       source_url, title_locked, company_locked)
                VALUES ('user', $1, $2, $3, $4, 'pending', $5, $6, $7, $8, $9) RETURNING id
                """, user_id, company, ttl, raw[:20000], p["tags"],
                jobs.search_text(company, ttl, p["tags"]), source_url or None, bool(title), bool(company_name))
            tid = await conn.fetchval(
                "INSERT INTO target_jobs (user_id, job_post_id, resume_id) VALUES ($1, $2, $3) RETURNING id",
                user_id, jid, resume_id)
            cid = await _charge_create(conn, user_id, tid)
            await _create_children(conn, user_id, tid, jid, resume_id, job_ready=False)
            await enqueue(conn, "parse_job", {"job_post_id": str(jid), "target_id": str(tid),
                                              **({"charge_id": str(cid)} if cid else {})},
                          dedupe_key=f"parse_job:{jid}")
        r = await fetch(conn, user_id, tid)
    return 202, target_out(r, detail=True)


async def _charge_create(conn: db.Connection, user_id: UUID, target_id: UUID) -> UUID | None:
    """新增職缺扣點（解析、出題、職缺解讀、面試建議一起算）。出題失敗時退回（questions.handle_generate）。"""
    return await wallet.hold(conn, user_id, "target_create", await rates.price(conn, "target_create"),
                             ref_id=target_id)


async def patch(user_id: UUID, target_id: UUID, resume_id: UUID | None, clear_resume: bool, job: dict | None,
                raw_text: str | None = None, source_url: str | None = None, application_status: str | None = None) -> dict:
    from app.modules.preps import service as preps
    async with tx() as conn:
        t = await fetch(conn, user_id, target_id, active_only=True)
        changed = False
        if application_status is not None:
            # 應徵進度（使用者自己的紀錄，平台職缺也可以標）："none" 清除。
            # applied_at 記第一次應徵的日期，之後改成面試中、錄取都保留；狀態有變才更新 application_updated_at
            st = None if application_status == "none" else application_status
            await conn.execute(
                """UPDATE target_jobs SET application_status = $2::text,
                          applied_at = CASE WHEN $2::text IS NULL THEN NULL ELSE COALESCE(applied_at, now()) END,
                          application_updated_at = CASE WHEN $2::text IS NULL THEN NULL
                                                        WHEN application_status IS DISTINCT FROM $2::text THEN now()
                                                        ELSE application_updated_at END
                    WHERE id = $1""", target_id, st)
        if source_url is not None:
            if t["source"] != "user":
                raise AppError(400, "VALIDATION_ERROR", "平台職缺的網址不能修改")
            # 使用者職缺不填 source_url_norm：那是平台職缺去重用的，不同使用者貼同一個網址不能互相衝突
            await conn.execute("UPDATE job_posts SET source_url = $2 WHERE id = $1", t["job_post_id"], source_url or None)
        if raw_text is not None:
            if t["source"] != "user":
                raise AppError(400, "VALIDATION_ERROR", "平台職缺的內容不能修改")
            raw = _check_raw(raw_text)
            if raw != (t["raw_text"] or ""):
                # 只存文字：不重新解析、不重新出題，等使用者自己按「依新內容重新出題」
                await conn.execute("UPDATE job_posts SET raw_text = $2, updated_at = now() WHERE id = $1", t["job_post_id"], raw)
                await conn.execute("UPDATE target_jobs SET jd_outdated = true WHERE id = $1", target_id)
        if resume_id or clear_resume:
            if resume_id:
                await resumes.owned(conn, user_id, resume_id)
            await conn.execute("UPDATE target_jobs SET resume_id = $2 WHERE id = $1", target_id, resume_id)
            changed = True
        if job:
            if t["source"] != "user":
                raise AppError(400, "VALIDATION_ERROR", "平台職缺的內容不能修改")
            fields = {k: v for k, v in job.items() if v is not None}
            if fields:
                sets, args = [], [t["job_post_id"]]
                for k, v in fields.items():
                    args.append(v)
                    sets.append(f"{k} = ${len(args)}")
                    if k in ("title", "company_name"):     # 自己改過的名稱：之後重新出題、重新解析都不覆蓋
                        sets.append(f"{'title' if k == 'title' else 'company'}_locked = true")
                await conn.execute(f"UPDATE job_posts SET {', '.join(sets)} WHERE id = $1", *args)
                j = await conn.fetchrow("SELECT company_name, title, tags FROM job_posts WHERE id = $1", t["job_post_id"])
                await conn.execute("UPDATE job_posts SET search_text = $2 WHERE id = $1", t["job_post_id"],
                                   jobs.search_text(j["company_name"], j["title"], list(j["tags"] or [])))
                # 只改名稱（公司、職稱）不用重新分析面試建議，也不扣 AI 次數
                changed = changed or bool(set(fields) - {"company_name", "title"})
        if changed and t["prep_id"]:
            await redis.rate_limit("prep_gen", str(user_id))     # 這裡會觸發 AI 重新分析，算進面試建議的次數
            running = await conn.fetchval(
                "SELECT 1 FROM prep_generations WHERE prep_id = $1 AND status IN ('pending','running')", t["prep_id"])
            if not running:
                await preps.start_generation(conn, t["prep_id"], "analyze",
                                             {"resume_id": str(resume_id) if resume_id else None}, quiet=True)
        r = await fetch(conn, user_id, target_id)
    return target_out(r, detail=True)


def _check_raw(raw_text: str) -> str:
    raw = raw_text.strip()
    if len(raw) < 20 or len(raw.splitlines()[0]) < 2:
        raise AppError(422, "JD_UNREADABLE", "內容太短，至少要有職稱和工作內容")
    return raw[:20000]


async def regenerate(user_id: UUID, target_id: UUID) -> dict:
    """依目前的原始職缺內容重新解析 → 換掉 Ava 出的題目（使用者自己加的保留）→ 重新產生面試建議。"""
    await redis.rate_limit("question_gen", str(user_id))
    async with tx() as conn:
        t = await fetch(conn, user_id, target_id, active_only=True)
        if t["source"] != "user":
            raise AppError(400, "VALIDATION_ERROR", "平台職缺不能重新出題")
        busy = t["gen_running"] or await conn.fetchval(
            "SELECT 1 FROM background_jobs WHERE dedupe_key = $1 AND status IN ('queued','running','retrying')",
            f"parse_job:{t['job_post_id']}")
        if busy:
            raise AppError(409, "RESOURCE_NOT_READY", "Ava 正在出題，完成後再試一次")
        cid = await wallet.hold(conn, user_id, "target_regenerate",
                                await rates.price(conn, "target_regenerate"), detail={"target_id": str(target_id)})
        await conn.execute("UPDATE job_posts SET parse_status = 'pending' WHERE id = $1", t["job_post_id"])
        await conn.execute("UPDATE question_sets SET status = 'preparing' WHERE id = $1", t["set_id"])
        await conn.execute("UPDATE target_jobs SET jd_outdated = false WHERE id = $1", target_id)
        await enqueue(conn, "parse_job", {"job_post_id": str(t["job_post_id"]), "target_id": str(target_id), "replace": True,
                                          **({"charge_id": str(cid)} if cid else {})},
                      dedupe_key=f"parse_job:{t['job_post_id']}")
        r = await fetch(conn, user_id, target_id)
    return target_out(r, detail=True)


async def delete(user_id: UUID, target_id: UUID) -> None:
    """從我的職缺移出 = 永久刪除：題庫、面試建議、這個職缺的所有面試紀錄與報告、作答錄音都一起刪掉。
    使用者自己貼上的職缺連 job_posts 也刪；平台職缺本身保留（其他人還在用）。"""
    async with db.transaction() as conn:
        t = await conn.fetchrow("SELECT job_post_id FROM target_jobs WHERE id = $1 AND user_id = $2 FOR UPDATE",
                                target_id, user_id)
        if not t:
            raise not_found("找不到這個目標職缺")
        active = await conn.fetchval(
            "SELECT id FROM interview_sessions WHERE target_job_id = $1 AND status IN ('preparing','ready','in_progress','paused')",
            target_id)
        if active:
            raise AppError(409, "ACTIVE_SESSION_EXISTS", "這個職缺還有未結束的面試", {"session_id": str(active)})
        keys = await purge.enqueue(conn, [r["audio_key"] for r in await conn.fetch(
            """SELECT a.audio_key FROM answer_attempts a JOIN interview_sessions s ON s.id = a.session_id
                WHERE s.target_job_id = $1 AND a.audio_key IS NOT NULL""", target_id)])
        await conn.execute(
            """UPDATE upload_tickets SET attempt_id = NULL WHERE attempt_id IN
                 (SELECT a.id FROM answer_attempts a JOIN interview_sessions s ON s.id = a.session_id
                   WHERE s.target_job_id = $1)""", target_id)
        # 面試紀錄沒有 ON DELETE CASCADE 到 target_jobs，要先刪；題庫、面試建議會跟著 target_jobs 一起刪
        await conn.execute("DELETE FROM interview_sessions WHERE target_job_id = $1", target_id)
        await conn.execute("DELETE FROM target_jobs WHERE id = $1", target_id)
        await conn.execute("DELETE FROM job_posts WHERE id = $1 AND source = 'user' AND owner_user_id = $2",
                           t["job_post_id"], user_id)
    await purge.flush(keys)
