"""個別功能指定模型（LLM_MODELS／LLM_EFFORTS）、最終轉錄沿用快速轉錄。"""
import datetime as dt
import uuid

import pytest

from app.ai import client as ai
from app.core import db
from app.core.config import settings
from app.modules.reports import pipeline
from tests.conftest import API, register
from tests.test_live_interview import JD, _drain
from tests.test_security_deep import Out, _resp, _usage, real_ai  # noqa: F401  （real_ai 是 fixture）


def test_model_for_uses_purpose_override(monkeypatch):
    monkeypatch.setattr(settings, "llm_models", {"jd_parse": "gpt-6-luna"})
    assert ai.model_for("fast", "jd_parse") == "gpt-6-luna"
    assert ai.model_for("fast", "followup") == settings.llm_model_fast          # 沒列的照分級
    assert ai.model_for("reasoning") == settings.llm_model_reasoning


def test_purpose_override_changes_model_effort_and_price(client, real_ai, monkeypatch):
    monkeypatch.setattr(settings, "llm_models", {"jd_parse": "gpt-6-luna"})
    monkeypatch.setattr(settings, "llm_efforts", {"jd_parse": "low"})
    _, uid = register(client, f"route-{uuid.uuid4().hex[:8]}@example.com")
    fake = real_ai([_resp(10_000, 2_000, parsed=Out(ok=True)), _resp(10_000, 2_000, parsed=Out(ok=True))])
    for purpose in ("jd_parse", "rubric"):
        client.portal.call(lambda p=purpose: ai.structured(purpose=p, schema=Out, system="s", user="u",
                                                           fake=lambda: Out(ok=False), tier="fast", user_id=uuid.UUID(uid)))
    assert fake.calls[0]["model"] == "gpt-6-luna" and fake.calls[0]["reasoning"] == {"effort": "low"}
    assert fake.calls[1]["model"] == settings.llm_model_fast
    _, calls = _usage(client, uid)
    # gpt-6-luna：10000 × $0.10 + 2000 × $0.50（每 1M）＝ $0.002；照模型實際價格記成本
    assert calls[0]["usd"] == pytest.approx(0.002)


def _live_attempts(client, monkeypatch):
    """跑一場 Live（假 AI）到結束，回傳還沒評分的作答 id。"""
    monkeypatch.setattr(settings, "openai_api_key", "")
    since = dt.datetime.now(dt.timezone.utc)
    user, _ = register(client, f"stt-{uuid.uuid4().hex[:8]}@example.com")
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "voice_mode": "live", "length_mode": "quick",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})
    client.post(f"{API}/interviews/{sid}/live/turns", headers=user, json={"turns": [
        {"seq": 0, "role": "interviewer", "text": "請先簡單介紹你自己"},
        {"seq": 1, "role": "candidate", "text": "我是小明，做後端四年，主要負責訂單系統"},
        {"seq": 2, "role": "interviewer", "text": "好的，謝謝"}]})
    assert client.post(f"{API}/interviews/{sid}/end", headers=user, json={"reason": "completed"}).status_code == 200
    _drain(client, since, rounds=1)          # 只切分段落、建立作答；評分工作不跑

    async def go():
        async with db.connection() as conn:
            rows = await conn.fetch(
                """SELECT a.id FROM answer_attempts a JOIN evaluations e ON e.attempt_id = a.id
                    WHERE a.session_id = $1 AND a.quick_transcript <> '' AND e.status NOT IN ('done','needs_review')""",
                uuid.UUID(sid))
            await conn.execute("UPDATE answer_attempts SET final_transcript = NULL WHERE session_id = $1", uuid.UUID(sid))
            return [r["id"] for r in rows]
    return client.portal.call(go)


def _final(client, aid):
    async def go():
        async with db.connection() as conn:
            return await conn.fetchrow("SELECT quick_transcript, final_transcript, transcript_status FROM answer_attempts WHERE id = $1", aid)
    return client.portal.call(go)


@pytest.mark.parametrize("same_model", [True, False])
def test_final_transcript_reuses_quick_when_same_model(client, monkeypatch, same_model):
    aids = _live_attempts(client, monkeypatch)
    assert aids
    calls = []

    async def stt(*a, **kw):
        calls.append(kw)
        return "重新轉錄的結果"
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")       # 走真的路徑（ai_enabled）
    monkeypatch.setattr(ai, "transcribe", stt)
    monkeypatch.setattr(pipeline.storage, "read", lambda key: _bytes())
    monkeypatch.setattr(settings, "stt_model", settings.stt_model_fast if same_model else "another-stt")
    client.portal.call(lambda: pipeline.handle_transcribe({"attempt_id": str(aids[0])}))
    r = _final(client, aids[0])
    if same_model:
        assert calls == [] and r["final_transcript"] == r["quick_transcript"].strip() and r["transcript_status"] == "done"
    else:
        assert len(calls) == 1 and calls[0]["fast"] is False and r["final_transcript"] == "重新轉錄的結果"


async def _bytes():
    return b"audio"
