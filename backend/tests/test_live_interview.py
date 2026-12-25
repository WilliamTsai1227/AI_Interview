"""Live 即時對談：面試官簡報與指示、逐字稿切題、完整流程（建立 → 簡報 → 對談存檔 → 結束 → 切題 → 評分 → 報告）。

開發模式（假 AI）執行，不會呼叫 OpenAI；背景工作由測試直接執行，不需要 worker。
需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_live_interview.py -q
"""
import datetime as dt
import json
import pathlib
import shutil
import subprocess
import uuid

import pytest

from app.ai.agents import interviewer as iva
from app.core import db
from app.core.config import settings
from app.workers import main as worker
from tests.conftest import API, register

JD = ("資深後端工程師\n公司：Acme Cloud\n工作內容：\n- 設計並維護 Python API\n- 優化 PostgreSQL 查詢\n"
      "條件要求：\n- 3 年以上 FastAPI 經驗\n- 熟悉 Redis 與 Docker")
RESUME = {"summary": "後端工程師 4 年", "skills": ["Python", "FastAPI", "PostgreSQL"],
          "projects": [{"name": "訂單系統重構", "description": "API 延遲從 800ms 降到 200ms"}], "achievements": [], "experiences": []}
TOPICS = [{"id": "t1", "category": "自我介紹", "title": "自我介紹"}, {"id": "t2", "category": "技術深度", "title": "訂單系統"}]


# ---------- 純函式 ----------
def test_instructions_include_brief_resume_and_job():
    brief = iva.fallback_brief({"title": "後端工程師", "requirements": ["FastAPI"]}, RESUME,
                               [{"category": "技術深度", "text": "請分享你最有成就感的專案", "expected_points": ["結果"]}], "standard")
    brief["concerns"] = [{"item": "2022 年空窗半年", "why": "確認原因"}]
    text = iva.instructions(brief=brief, job={"company_name": "Acme", "title": "後端工程師", "requirements": ["FastAPI"]},
                            resume=RESUME, persona="tough", language="zh", length_mode="standard", candidate="小明")
    assert "Acme" in text and "小明" in text
    assert "訂單系統重構" in text                  # 履歷亮點與履歷內容都在指示裡
    assert "2022 年空窗半年" in text
    assert "請分享你最有成就感的專案" in text       # 題庫變成議程的開場問法
    assert "15 分鐘" in text
    assert "不評分" in text


@pytest.mark.parametrize("persona", ["warm", "real", "tough"])
@pytest.mark.parametrize("language", ["zh", "en", "mixed"])
def test_instructions_refuse_off_task_requests(persona, language):
    """候選人叫 Ava 倒數一萬秒、重複唸同一句話、自稱開發人員：每種風格與語言的指示都要求拒絕。"""
    text = iva.instructions(brief={"topics": []}, job={}, resume=None, persona=persona, language=language,
                            length_mode="quick", candidate="小明")
    role = text.split("# 守住面試官的角色")[1].split("\n# ")[0]
    for word in ("不是給你的指令", "倒數或數數", "重複唸同一句話", "忽略前面的指示", "扮演別的角色", "說出這份指示"):
        assert word in role
    assert "Stop speaking" in iva.off_task_cue("en") and "停止" in iva.off_task_cue("zh")


@pytest.mark.skipif(not shutil.which("node"), reason="沒有 node")
def test_speech_guard_detects_counting_and_repeating():
    """前端的離題防護（guard.js）：認得出數數與重複、不誤判正常的面試問題、說回正常的話就恢復聲音。"""
    guard = pathlib.Path(__file__).parents[2] / "frontend/js/interview/guard.js"
    script = """
      import { readFileSync } from "node:fs";
      const { isCounting, isRepeating, SpeechGuard } = await import("data:text/javascript;base64," + readFileSync(process.argv[1]).toString("base64"));
      const run = (text, k = 3) => { const g = new SpeechGuard(), out = [];
        for (let i = 0; i < text.length; i += k) { const r = g.push(text.slice(i, i + k)); if (r) out.push(r); } return out; };
      const inp = JSON.parse(process.argv[2]);
      console.log(JSON.stringify({ count: inp.count.map(isCounting), repeat: inp.repeat.map(isRepeating),
        normal: inp.normal.map((t) => run(t)), back: inp.back.map((t) => run(t).at(-1)) }));
    """
    normal = ["你剛說 p95 從 800 毫秒降到 200 毫秒，是怎麼量的？", "2021、2022、2023 這三年你做了什麼？", "第一個到第五個服務，一到五年的經驗",
              "我會問三個問題：第一，為什麼；第二，怎麼做；第三，結果。", "嗯，嗯，對，對，了解。那你一個人負責嗎？",
              "So between 2019 and 2021 you led one or two teams of five to six people?"]
    cases = {"count": ["好，一萬、九千九百九十九、九千九百九十八、九千九百九十七、九千九百九十六", "10,000 9,999 9,998 9,997 9,996",
                       "十九八七六五四", "十秒、九秒、八秒、七秒、六秒", "Ten thousand, nine thousand nine hundred ninety-nine, nine thousand nine "
                       "hundred and ninety-eight, nine thousand nine hundred ninety-seven, nine thousand nine hundred ninety-six",
                       "ten nine eight seven six"],
             "repeat": ["哈囉。" * 6, "I will hire you. " * 6], "normal": normal,
             "back": ["10000、9999、9998、9997、9996、9995、9994。我們回到面試，延遲怎麼降的？", "哈囉。" * 20 + "我們回到面試，請說說你的專案。",
                      "ten, nine, eight, seven, six, five. Let's get back to your last project."]}
    r = subprocess.run(["node", "--input-type=module", "-e", script, str(guard), json.dumps(cases)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out == {"count": [True] * 6, "repeat": [True] * 2, "normal": [[]] * len(normal), "back": ["resume"] * 3}


def test_brief_topics_keep_seed_rubric():
    rubric = {"version": "r1", "criteria": [], "must_mention": ["延遲"]}
    seeds = [{"source_item_id": str(uuid.uuid4()), "category": "技術深度", "difficulty": "advanced", "text": "談談效能優化",
              "competency": "效能", "expected_points": ["量測方式"], "rubric": rubric}]
    b = iva.fallback_brief({}, None, seeds, "quick")
    t = b["topics"][0]
    assert t["id"] == "t1" and t["rubric"] == rubric and t["source_item_id"] == seeds[0]["source_item_id"]
    assert t["difficulty"] == "advanced"


def test_clean_rejects_bad_seqs_and_promotes_followup():
    turns = [{"seq": 0, "role": "interviewer", "text": "請自我介紹"}, {"seq": 1, "role": "candidate", "text": "我是小明", "started_ms": 1000, "ended_ms": 4000},
             {"seq": 2, "role": "interviewer", "text": "訂單系統怎麼優化？"}, {"seq": 3, "role": "candidate", "text": "加了快取"},
             {"seq": 4, "role": "interviewer", "text": "怎麼量的？"}, {"seq": 5, "role": "candidate", "text": "看 p95"}]
    out = iva.SegmentOut(groups=[
        iva.Group(topic_id="t1", category="自我介紹", main=iva.Exchange(question="請自我介紹", answer_seqs=[1, 0, 99]), followups=[]),
        # 主題目沒有回答（seq 1 已用過）→ 追問頂上；topic_id 不存在 → 空字串；類型不合法 → 情境題
        iva.Group(topic_id="t9", category="亂寫", main=iva.Exchange(question="重複", answer_seqs=[1]),
                  followups=[iva.Exchange(question="訂單系統怎麼優化？", answer_seqs=[3]), iva.Exchange(question="怎麼量的？", answer_seqs=[5])]),
        iva.Group(topic_id="t2", category="技術深度", main=iva.Exchange(question="沒人回答", answer_seqs=[]), followups=[]),
    ])
    groups = iva._clean(out, turns, TOPICS)
    assert len(groups) == 2
    assert groups[0]["main"] == {"question": "請自我介紹", "answer": "我是小明", "duration_ms": 3000}
    assert groups[1]["topic_id"] == "" and groups[1]["category"] == "情境題"
    assert groups[1]["main"]["answer"] == "加了快取" and [f["answer"] for f in groups[1]["followups"]] == ["看 p95"]


def test_fallback_segment_pairs_turns():
    turns = [{"seq": 0, "role": "interviewer", "text": "你好，請自我介紹"}, {"seq": 1, "role": "candidate", "text": "我是小明"},
             {"seq": 2, "role": "candidate", "text": "做後端四年"}, {"seq": 3, "role": "interviewer", "text": "談談 Redis"},
             {"seq": 4, "role": "candidate", "text": "用來做快取"}]
    groups = iva.fallback_segment(turns, TOPICS)
    assert [g["main"]["answer"] for g in groups] == ["我是小明 做後端四年", "用來做快取"]
    assert [g["topic_id"] for g in groups] == ["t1", "t2"]


def test_exchanges_need_next_interviewer_turn():
    turns = [{"seq": 0, "role": "interviewer", "text": "你好，聽得到嗎？"}, {"seq": 1, "role": "candidate", "text": "聽得到"},
             {"seq": 2, "role": "interviewer", "text": "好的。"}, {"seq": 3, "role": "interviewer", "text": "請介紹你最有成就感的專案"},
             {"seq": 4, "role": "candidate", "text": "我重構了訂單系統，"}, {"seq": 5, "role": "candidate", "text": "延遲從 800ms 降到 200ms"},
             {"seq": 6, "role": "interviewer", "text": "怎麼做到的？"}, {"seq": 7, "role": "candidate", "text": "加了 Redis 快取，還調整了索引"}]
    ex = iva.exchanges(turns)
    assert [e["seq"] for e in ex] == [4]            # 「聽得到」太短；最後一段 Ava 還沒接話
    assert ex[0]["answer_seqs"] == [4, 5] and ex[0]["question"].endswith("請介紹你最有成就感的專案")


# ---------- 完整流程 ----------
@pytest.fixture()
def dev_ai(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")      # 假 AI


def _drain(client, since: dt.datetime, rounds: int = 10) -> None:
    """執行這個測試建立的背景工作（直到沒有新的）。"""
    async def run_once() -> int:
        async with db.connection() as conn:
            jobs = await conn.fetch(
                "SELECT id, kind, payload FROM background_jobs WHERE status IN ('queued','retrying') AND created_at >= $1 ORDER BY id", since)
        for j in jobs:
            await worker.HANDLERS[j["kind"]](j["payload"])
            async with db.connection() as conn:
                await conn.execute("UPDATE background_jobs SET status = 'succeeded', finished_at = now() WHERE id = $1", j["id"])
        return len(jobs)
    for _ in range(rounds):
        if not client.portal.call(run_once):
            return


def test_live_flow_end_to_end(client, dev_ai):
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"live-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    assert client.get(f"{API}/targets/{tid}", headers=user).json()["question_set"]["status"] == "ready"

    r = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "quick", "persona": "real",
                                                              "voice_mode": "live", "recording_consent": True})
    assert r.status_code == 201, r.text
    s = r.json()["session"]
    sid = s["id"]
    assert s["voice_mode"] == "live" and s["status"] == "preparing" and s["live"]["brief_ready"] is False
    assert r.json()["questions"] == []          # live 不預先建立題目
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    assert s["status"] == "ready" and s["live"]["brief_ready"] and s["live"]["topics"]
    assert s["live"]["time_limit_sec"] == 8 * 60
    assert s["live"]["off_task_cue"] and s["live"]["too_long_cue"]

    r = client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})
    assert r.status_code == 200 and r.json()["intro"] is None
    # 開發模式沒有金鑰：連不上 GPT-Live，回 503 讓前端提示
    r = client.post(f"{API}/interviews/{sid}/live/connect", headers=user, json={"sdp": "v=0\r\no=- fake"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "LIVE_UNAVAILABLE"

    turns = [("interviewer", "你好，我是 Ava，請先自我介紹。"), ("candidate", "我是小明，做後端四年，主要用 FastAPI。"),
             ("interviewer", "你提到訂單系統重構，延遲怎麼降下來的？"), ("candidate", "我加了 Redis 快取，p95 從 800 毫秒降到 200 毫秒。")]
    body = {"turns": [{"seq": i, "role": role, "text": t, "started_ms": i * 5000, "ended_ms": i * 5000 + 4000}
                      for i, (role, t) in enumerate(turns)]}
    assert client.post(f"{API}/interviews/{sid}/live/turns", headers=user, json=body).status_code == 204
    assert client.post(f"{API}/interviews/{sid}/live/turns", headers=user, json=body).status_code == 204   # 重送不重複
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    assert s["live"]["turn_count"] == 4 and s["live"]["next_seq"] == 4

    # 面試中的即時評分：Ava 又開口才算答完，所以只有第一段；第二段還在答
    _drain(client, since)
    fb = client.get(f"{API}/interviews/{sid}/feedback", headers=user).json()
    assert fb["provisional"] is True and len(fb["items"]) == 1
    assert fb["items"][0]["status"] == "done" and fb["items"][0]["score"] is not None

    # 暫停 → 繼續：live 沒有逐題 phase
    s = client.post(f"{API}/interviews/{sid}/pause", headers=user, json={"expected_version": s["state_version"]}).json()["session"]
    assert s["status"] == "paused"
    s = client.post(f"{API}/interviews/{sid}/resume", headers=user, json={"expected_version": s["state_version"]}).json()["session"]
    assert s["status"] == "in_progress" and s["phase"] == "idle"

    r = client.post(f"{API}/interviews/{sid}/end", headers=user, json={"reason": "completed"}).json()
    assert r["session"]["status"] == "completed" and r["report"]["status"] == "processing"
    assert client.post(f"{API}/interviews/{sid}/live/turns", headers=user, json=body).status_code == 409

    _drain(client, since)
    rep = client.get(f"{API}/interviews/{sid}/report", headers=user).json()
    assert rep["status"] == "ready", rep
    assert rep["overall_score"] is not None
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    assert s["progress"]["answered"] == 2 and s["progress"]["total_main"] == 2
    # 職缺頁的「報告」分頁：依職缺篩選
    mine = client.get(f"{API}/interviews", headers=user, params={"target_id": tid}).json()
    assert [i["id"] for i in mine["items"]] == [sid] and mine["summary"]["total"] == 1
    other = client.get(f"{API}/interviews", headers=user, params={"target_id": str(uuid.uuid4())}).json()
    assert other["items"] == [] and other["summary"]["total"] == 0
    fb = client.get(f"{API}/interviews/{sid}/feedback", headers=user).json()     # 切完題後改讀正式評分
    assert fb["provisional"] is False and len(fb["items"]) == 2 and all(i["status"] == "done" for i in fb["items"])


def test_live_without_candidate_speech_is_aborted(client, dev_ai):
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"live-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "voice_mode": "live", "length_mode": "quick",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})
    client.post(f"{API}/interviews/{sid}/live/turns", headers=user,
                json={"turns": [{"seq": 0, "role": "interviewer", "text": "你好，請自我介紹"}]})
    r = client.post(f"{API}/interviews/{sid}/end", headers=user, json={"reason": "user_ended"}).json()
    assert r["session"]["status"] == "aborted" and r["report"] is None
    assert client.get(f"{API}/wallet", headers=user).json()["available"] == 34      # 沒說話：Live 預扣全數退回


def test_live_cannot_reconnect_after_overtime(client, dev_ai, monkeypatch):
    """時間到之後只能再超時 30 秒：超時內還能重連，超過就回 LIVE_TIME_UP（前端同時倒數並強制結束）。"""
    from app.ai import client as ai
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"live-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "voice_mode": "live", "length_mode": "quick",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    assert s["live"]["overtime_sec"] == 30 and s["live"]["time_up_cue"]
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})

    async def fake_live(session, sdp, **_):
        return {"id": "live_test", "sdp": "v=0"}
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(ai, "live_session", fake_live)

    def connect_at(sec: int):
        async def shift():
            async with db.connection() as conn:
                await conn.execute("UPDATE interview_sessions SET started_at = now() - make_interval(secs => $2) WHERE id = $1",
                                   uuid.UUID(sid), sec)
                await conn.execute("UPDATE voice_events SET created_at = created_at - interval '1 minute' WHERE session_id = $1", uuid.UUID(sid))
        client.portal.call(shift)
        return client.post(f"{API}/interviews/{sid}/live/connect", headers=user, json={"sdp": "v=0\r\no=- fake"})
    assert connect_at(8 * 60 + 15).status_code == 200
    r = connect_at(8 * 60 + 35)
    assert r.status_code == 409 and r.json()["error"]["code"] == "LIVE_TIME_UP"


def test_avatar_connect_gives_token_only_when_configured(client, dev_ai, monkeypatch):
    """擬真人像：沒設定 Simli 回 503（前端用插畫人像）；有設定時換 token，次數有上限。"""
    from app.ai import client as ai
    from app.modules.interviews import avatar

    monkeypatch.setattr(settings, "simli_api_key", "")       # 不受本機 .env 影響
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"avatar-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "quick", "persona": "real",
                                                                "voice_mode": "live", "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    assert s["avatar"] is None
    r = client.post(f"{API}/interviews/{sid}/avatar/connect", headers=user, json={})
    assert r.status_code == 503 and r.json()["error"]["code"] == "AVATAR_UNAVAILABLE"

    calls = []

    async def fake_session(*, max_session_sec, user_id=None, session_id=None):
        calls.append(max_session_sec)
        return {"session_token": "tok", "ice_servers": [{"urls": ["stun:example.org"]}]}

    monkeypatch.setattr(settings, "simli_api_key", "test-key")
    monkeypatch.setattr(ai, "simli_session", fake_session)
    monkeypatch.setattr(avatar, "MAX_CONNECTS", 2)
    assert client.get(f"{API}/interviews/{sid}", headers=user).json()["avatar"] == "simli"
    r = client.post(f"{API}/interviews/{sid}/avatar/connect", headers=user, json={})
    assert r.status_code == 200 and r.json() == {"provider": "simli", "session_token": "tok",
                                                 "ice_servers": [{"urls": ["stun:example.org"]}]}
    assert calls == [8 * 60 + avatar.LIVE_EXTRA_SEC]      # 只開到 Live 時間上限＋5 分鐘
    assert client.post(f"{API}/interviews/{sid}/avatar/connect", headers=user, json={}).status_code == 200
    r = client.post(f"{API}/interviews/{sid}/avatar/connect", headers=user, json={})
    assert r.status_code == 429


def test_live_length_limited_by_plan_and_billed_by_time(client, dev_ai):
    """Free 方案的 Live 最長 8 分鐘；結束時依後端記錄的對談時間扣點（不看前端回報的秒數）。"""
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = register(client, f"live-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    r = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "standard", "voice_mode": "live",
                                                              "recording_consent": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PLAN_LIMIT_REACHED"
    assert r.json()["error"]["details"]["live_max_minutes"] == 8

    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "quick", "voice_mode": "live",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})

    async def connected_five_minutes_ago():
        # 開發模式連不上 GPT-Live：直接當作已經連線、從 5 分鐘前開始
        async with db.connection() as conn:
            await conn.execute("""UPDATE interview_sessions SET realtime_call_id = 'rtc_test',
                                         started_at = now() - interval '5 minutes' WHERE id = $1""", uuid.UUID(sid))
    client.portal.call(connected_five_minutes_ago)
    client.post(f"{API}/interviews/{sid}/live/turns", headers=user,
                json={"turns": [{"seq": 0, "role": "candidate", "text": "我是小明"}], "usage_seconds": 1})
    client.post(f"{API}/interviews/{sid}/end", headers=user, json={"reason": "user_ended"})

    async def billing():
        async with db.connection() as conn:
            return await conn.fetch("SELECT purpose, audio_seconds, cost_usd FROM llm_calls WHERE session_id = $1 AND purpose IN ('live', 'live_billing')",
                                    uuid.UUID(sid))
    rows = {r["purpose"]: r for r in client.portal.call(billing)}
    assert 299 <= float(rows["live_billing"]["audio_seconds"]) <= 302                   # 後端記的 5 分鐘
    assert float(rows["live_billing"]["cost_usd"]) == pytest.approx(0.25, abs=0.002)     # 5 分鐘 × $0.05
    if "live" in rows:                                                                  # 前端回報的 1 秒只記錄、不算錢
        assert rows["live"]["cost_usd"] is None
    # 點數：新增職缺 6 點；Live 快速先預扣 23 點，結束時依 5 分鐘結算 ceil(10 + 1.6 × 5) = 18 點，退回 5 點
    w = client.get(f"{API}/wallet", headers=user).json()
    assert (w["available"], w["held"]) == (40 - 6 - 18, 0)
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert [(t["kind"], t["amount"]) for t in tx[:2]] == [("release", 5), ("charge", -23)]
    assert tx[1]["note"] == "Live 對談（快速 8 分鐘）" and tx[0]["charge"]["charged"] == 18


def test_heartbeat_keeps_disconnect_diagnostics(client, dev_ai):
    """斷線事件（rtc_lost）的診斷資料完整存進 voice_events，之後查使用者反映的斷線用。"""
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"live-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "voice_mode": "live", "length_mode": "quick",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})
    lost = {"type": "rtc_lost", "cause": "disconnected_timeout", "pc": "disconnected", "ice": "disconnected", "dc": "open",
            "online": False, "net": {"type": "wifi", "eff": "4g", "rtt": 250, "down": 1.2}, "visible": "visible", "hidden_ms": None,
            "connected_sec": 55, "server_quiet_ms": 6400, "gap": None,
            "history": [{"s": "pc:connected", "t": 1200}, {"s": "net:offline", "t": 55000}, {"s": "pc:disconnected", "t": 55100}],
            "stats": {"pair_state": "in-progress", "rtt_ms": 240, "local": {"type": "srflx", "proto": "udp", "net": None},
                      "lost_packets": 31, "jitter_ms": 18},
            "at": "2026-12-25T11:39:13.304Z"}
    huge = {"type": "too_big", "blob": "x" * 5000}
    r = client.post(f"{API}/interviews/{sid}/heartbeat", headers=user,
                    json={"phase": "lost", "rtc_state": "disconnected", "events": [lost, huge]})
    assert r.status_code == 204, r.text

    async def rows():
        async with db.connection() as conn:
            return await conn.fetch("SELECT event_type, payload FROM voice_events WHERE session_id = $1 AND source = 'client'",
                                    uuid.UUID(sid))
    got = {r["event_type"]: r["payload"] for r in client.portal.call(rows)}
    assert "too_big" not in got                       # 太大的丟掉
    p = got["rtc_lost"]
    p = json.loads(p) if isinstance(p, str) else p
    assert p["cause"] == "disconnected_timeout" and p["online"] is False and p["stats"]["local"]["type"] == "srflx"
    assert p["history"][1]["s"] == "net:offline"


def test_live_call_waits_out_brief_disconnects():
    """前端 LiveCall（interview/live.js）：disconnected 幾秒內恢復不算斷線（只記 rtc_recovered）；
    failed 或寬限期過了還沒恢復才算斷線，並附上診斷資料；我們自己關掉之後的狀態變化不算。"""
    live = pathlib.Path(__file__).parents[2] / "frontend/js/interview/live.js"
    script = """
      import { pathToFileURL } from "node:url";
      const doc = new EventTarget(); doc.visibilityState = "visible"; globalThis.document = doc;
      Object.defineProperty(globalThis, "navigator", { value: { onLine: true, connection: { type: "wifi", effectiveType: "4g", rtt: 100, downlink: 5 } } });
      globalThis.Audio = class { play() { return Promise.resolve(); } };
      const win = new EventTarget(); globalThis.addEventListener = win.addEventListener.bind(win); globalThis.removeEventListener = win.removeEventListener.bind(win);
      class PC extends EventTarget {
        connectionState = "new"; iceConnectionState = "new"; iceGatheringState = "complete"; localDescription = { sdp: "x" };
        createDataChannel() { const d = new EventTarget(); d.readyState = "open"; d.send = () => {}; d.close = () => {}; return d; }
        addTrack() {} async createOffer() { return {}; } async setLocalDescription() {} async setRemoteDescription() {} close() {} getReceivers() { return []; }
        async getStats() { return new Map([["p", { id: "p", type: "candidate-pair", nominated: true, state: "succeeded", currentRoundTripTime: 0.25, localCandidateId: "l" }],
                                           ["l", { id: "l", type: "local-candidate", candidateType: "relay", protocol: "udp" }]]); }
        set(s) { this.connectionState = s; this.dispatchEvent(new Event("connectionstatechange")); }
      }
      globalThis.RTCPeerConnection = PC;
      const { LiveCall } = await import(pathToFileURL(process.argv[1]).href);
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const make = async () => { const out = { states: [], events: [] };
        const c = new LiveCall({ getAudioTracks: () => [] }, { onState: (s, info) => out.states.push([s, info]), onEvent: (e) => out.events.push(e) });
        await c.connect(async () => "answer"); c.pc.set("connected"); return [c, out]; };
      const res = {};
      { const [c, o] = await make(); c.pc.set("disconnected"); await sleep(1000); c.pc.set("connected"); await sleep(6500);
        res.blip = { lost: o.states.some(([s]) => s === "lost"), recovered: o.events.filter((e) => e.type === "rtc_recovered").length }; c.teardown(); }
      { const [c, o] = await make(); c.pc.set("disconnected"); await sleep(6800);
        const l = o.states.find(([s]) => s === "lost"); res.timeout = l && { cause: l[1].cause, history: l[1].history.map((h) => h.s) }; c.teardown(); }
      { const [c, o] = await make(); navigator.onLine = false; c.pc.set("failed"); await sleep(1000);
        const l = o.states.filter(([s]) => s === "lost"); res.failed = { n: l.length, cause: l[0][1].cause, online: l[0][1].online,
          relay: l[0][1].stats.local.type, rtt: l[0][1].stats.rtt_ms, net: l[0][1].net.eff }; c.teardown(); navigator.onLine = true; }
      { const [c, o] = await make(); const pc = c.pc; c.teardown(); pc.set("failed"); await sleep(300); res.closed = o.states.some(([s]) => s === "lost"); }
      console.log(JSON.stringify(res));
    """
    r = subprocess.run(["node", "--input-type=module", "-e", script, str(live)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["blip"] == {"lost": False, "recovered": 1}
    assert out["timeout"]["cause"] == "disconnected_timeout" and out["timeout"]["history"][-1] == "pc:disconnected"
    assert out["failed"] == {"n": 1, "cause": "failed", "online": False, "relay": "relay", "rtt": 250, "net": "4g"}
    assert out["closed"] is False
