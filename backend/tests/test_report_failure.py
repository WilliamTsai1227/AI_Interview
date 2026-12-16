"""報告產生失敗：上一場沒有總分也能產生報告；工作放棄後報告標成 failed，可以重新產生（需要本機 db＋redis）。"""
import uuid

from app.core import db
from app.ai.agents import evaluation as ev
from app.modules.reports import pipeline
from app.workers import main
from tests.conftest import API, register

JD = ("資深後端工程師\n公司：Acme Cloud\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Kubernetes 與 Docker")


def _run(client, fn):
    return client.portal.call(fn)


def _session(client, uid: str, tid: str, *, ended: int, report: str, overall=None, score: int | None = None) -> uuid.UUID:
    """一場已結束的面試＋報告；score 有給就加一題評分完成的主題目。"""
    async def ins():
        async with db.connection() as conn:
            t = await conn.fetchrow("SELECT job_post_id FROM target_jobs WHERE id = $1", uuid.UUID(tid))
            sid = await conn.fetchval(
                """INSERT INTO interview_sessions (user_id, target_job_id, job_post_id, length_mode, persona, language,
                                                   voice_mode, status, job_snapshot, resume_snapshot, planned_question_count, ended_at)
                   VALUES ($1, $2, $3, 'quick', 'warm', 'zh', 'scripted', 'completed', '{}', '{}', 1, now() - make_interval(mins => $4))
                   RETURNING id""", uuid.UUID(uid), uuid.UUID(tid), t["job_post_id"], ended)
            await conn.execute("INSERT INTO interview_reports (session_id, user_id, status, overall_score) VALUES ($1, $2, $3, $4)",
                               sid, uuid.UUID(uid), report, overall)
            if score is not None:
                qid = await conn.fetchval(
                    """INSERT INTO session_questions (session_id, kind, order_no, followup_mode, category, difficulty, text, status)
                       VALUES ($1, 'main', 1, 'none', 'behavioral', 'medium', '自我介紹', 'answered') RETURNING id""", sid)
                aid = await conn.fetchval(
                    """INSERT INTO answer_attempts (session_id, session_question_id, attempt_no, answer_started_at, is_final, status)
                       VALUES ($1, $2, 1, now(), true, 'saved') RETURNING id""", sid, qid)
                await conn.execute(
                    """INSERT INTO evaluations (attempt_id, session_id, session_question_id, status, score)
                       VALUES ($1, $2, $3, 'done', $4)""", aid, sid, qid, score)
            return sid
    return _run(client, ins)


def _target(client, user) -> str:
    return client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]


def test_previous_report_without_score_does_not_break_delta(client, monkeypatch):
    async def no_ai(**_):
        raise RuntimeError("no ai in test")
    monkeypatch.setattr(ev, "aggregate", no_ai)
    user, uid = register(client, f"rep-{uuid.uuid4().hex[:8]}@example.com")
    tid = _target(client, user)
    _session(client, uid, tid, ended=2880, report="ready", overall=None)       # 上一場：ready 但沒有總分
    sid = _session(client, uid, tid, ended=1, report="processing", score=80)

    async def build():
        async with db.connection() as conn:
            s = await conn.fetchrow("SELECT * FROM interview_sessions WHERE id = $1", sid)
        await pipeline._build(s)
    _run(client, build)

    r = client.get(f"{API}/interviews/{sid}/report", headers=user).json()
    assert r["status"] == "ready" and r["overall_score"] == 80 and r["delta_vs_prev"] is None


def test_dead_report_job_marks_failed_and_can_retry(client):
    user, uid = register(client, f"rep-{uuid.uuid4().hex[:8]}@example.com")
    tid = _target(client, user)
    sid = _session(client, uid, tid, ended=1, report="processing", score=70)
    assert client.post(f"{API}/interviews/{sid}/report/retry", headers=user).status_code == 409    # 還在產生中，不能重來

    async def dead():
        async with db.connection() as conn:
            jid = await conn.fetchval(
                """INSERT INTO background_jobs (kind, queue, payload, dedupe_key, status, attempts)
                   VALUES ('build_report', 'default', $1, $2, 'dead', 5) RETURNING id""",
                {"session_id": str(sid)}, f"build_report:{sid}")
        await main._fail_report({"id": jid, "kind": "build_report", "payload": {"session_id": str(sid)}}, TypeError("boom"))
    _run(client, dead)
    assert client.get(f"{API}/interviews/{sid}/report", headers=user).json()["status"] == "failed"
    items = client.get(f"{API}/interviews", headers=user).json()["items"]
    assert next(x for x in items if x["id"] == str(sid))["report_status"] == "failed"

    other, _ = register(client, f"rep-{uuid.uuid4().hex[:8]}@example.com")
    assert client.post(f"{API}/interviews/{sid}/report/retry", headers=other).status_code == 404     # 別人的報告

    r = client.post(f"{API}/interviews/{sid}/report/retry", headers=user)
    assert r.status_code == 202, r.text
    assert client.get(f"{API}/interviews/{sid}/report", headers=user).json()["status"] == "processing"

    async def queued():
        async with db.connection() as conn:
            return await conn.fetchval(
                "SELECT count(*) FROM background_jobs WHERE dedupe_key = $1 AND status IN ('queued','running','retrying','succeeded')",
                f"build_report:{sid}")
    assert _run(client, queued) == 1
