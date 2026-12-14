"""資安深入測試（第二輪）：付款、點數計算、LLM 呼叫。

和 test_security_abuse.py 不同，這裡用「假的 OpenAI 回應」走真正的呼叫路徑（不是開發模式的假資料），
驗證每一筆 AI 用量都照模型價格扣點，包括失敗、拒答、做到一半逾時的呼叫。不會連到 OpenAI、不花錢。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_security_deep.py -q
"""
import asyncio
import datetime as dt
import json
import uuid
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from app.ai import client as ai
from app.ai.agents import evaluation as ev
from app.core import db
from app.core.config import DEV_JWT_SECRET, Settings, settings
from app.modules.billing import newebpay
from app.modules.membership import quota
from tests.conftest import API, register
from tests.test_live_interview import JD, _drain

KEY, IV, MID = "A" * 32, "B" * 16, "MS_TEST_001"


# ---------- 假的 OpenAI ----------
def _resp(inp=0, out=0, cached=0, parsed=None, output=None, text=""):
    usage = SimpleNamespace(input_tokens=inp, output_tokens=out, input_tokens_details=SimpleNamespace(cached_tokens=cached))
    return SimpleNamespace(usage=usage, output_parsed=parsed, output=output or [], output_text=text)


class FakeOpenAI:
    """記下每次呼叫；parse／create 依序回傳 script 裡的東西（例外就丟出）。"""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.responses = SimpleNamespace(parse=self._call, create=self._call)

    async def _call(self, **kw):
        self.calls.append(kw)
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture()
def real_ai(monkeypatch):
    """讓 LLMClient 走真正的路徑（ai_enabled），但 OpenAI 換成假的。"""
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")

    def install(script):
        fake = FakeOpenAI(script)
        monkeypatch.setattr(ai, "_openai", lambda: fake)
        return fake
    return install


class Out(BaseModel):
    ok: bool


def _usage(client, uid):
    async def q():
        async with db.connection() as conn:
            u = await conn.fetchrow(
                """SELECT COALESCE(sum(credits_used), 0)::float AS credits, COALESCE(sum(input_tokens), 0) AS inp
                     FROM user_token_usage WHERE user_id = $1""", uuid.UUID(uid))
            calls = await conn.fetch("SELECT purpose, status, cost_usd::float AS usd FROM llm_calls WHERE user_id = $1 ORDER BY created_at",
                                     uuid.UUID(uid))
            return u, [dict(c) for c in calls]
    return client.portal.call(q)


def _uid(client):
    return register(client, f"deep-{uuid.uuid4().hex[:8]}@example.com")


# ---------- 點數計算：每一筆 AI 用量都照模型價格扣 ----------
def test_structured_call_charged_at_model_price(client, real_ai):
    user, uid = _uid(client)
    fake = real_ai([_resp(10_000, 2_000, 4_000, parsed=Out(ok=True))])
    client.portal.call(lambda: ai.structured(purpose="jd_parse", schema=Out, system="s", user="u", fake=lambda: Out(ok=False),
                                             tier="reasoning", user_id=uuid.UUID(uid)))
    # gpt-6.2-sol：未快取 6000 × $2 + 快取 4000 × $0.1 + 輸出 2000 × $10（每 1M）= $0.0324
    usage, calls = _usage(client, uid)
    assert calls[-1]["status"] == "ok" and calls[-1]["usd"] == pytest.approx(0.0324)
    assert usage["credits"] == pytest.approx(0.0324 * settings.twd_per_usd, abs=1e-3)
    # 每次呼叫都附上防提示注入的規則
    assert fake.calls[0]["input"][0]["content"].endswith(ai.INPUT_GUARD)


def test_refused_or_malformed_output_is_still_charged(client, real_ai):
    """模型拒答／格式不符（output_parsed 是空的）：OpenAI 照樣收錢，不扣點的話可以故意觸發來白用。"""
    user, uid = _uid(client)
    real_ai([_resp(5_000, 1_000, parsed=None)])
    with pytest.raises(ai.AIError):
        client.portal.call(lambda: ai.structured(purpose="question_gen", schema=Out, system="s", user="u",
                                                 fake=lambda: Out(ok=False), tier="fast", user_id=uuid.UUID(uid), attempts=1))
    usage, calls = _usage(client, uid)
    expected = (5_000 * 1 + 1_000 * 5) / 1e6          # gpt-6.1-terra
    assert calls[-1]["status"] == "error" and calls[-1]["usd"] == pytest.approx(expected)
    assert usage["credits"] == pytest.approx(expected * settings.twd_per_usd, abs=1e-3)


def test_tool_chat_failing_midway_charges_finished_rounds(client, real_ai):
    """求職助理多輪工具呼叫，第二輪失敗：第一輪已經花掉的 token 要扣點。"""
    user, uid = _uid(client)
    call = SimpleNamespace(type="function_call", name="my_targets", arguments="{}", call_id="c1")
    fake = real_ai([_resp(3_000, 200, output=[call]), RuntimeError("upstream broke"), RuntimeError("upstream broke")])

    async def run_tool(name, args):
        return {"items": []}

    async def no_fake():
        return ""
    with pytest.raises(ai.AIError):
        client.portal.call(lambda: ai.tool_chat(purpose="assistant", system="s", messages=[{"role": "user", "content": "hi"}],
                                                tools=[], run_tool=run_tool, fake=no_fake, user_id=uuid.UUID(uid)))
    usage, calls = _usage(client, uid)
    assert calls[-1]["status"] == "error" and calls[-1]["usd"] == pytest.approx((3_000 * 1 + 200 * 5) / 1e6)
    assert usage["credits"] > 0
    assert fake.calls[0]["input"][0]["content"].endswith(ai.INPUT_GUARD)


async def _record(uid, credits):
    async with db.transaction() as conn:
        await quota.record(conn, uuid.UUID(uid), 1, 1, credits=credits)


def test_ai_usage_records_cost_but_does_not_spend_points(client):
    """功能固定價格：每次 AI 呼叫只記成本（統計、定價參考），不另外扣使用者的點數，也不會變成欠款。"""
    user, uid = _uid(client)

    async def burst():
        await asyncio.gather(*[_record(uid, 2) for _ in range(30)])
    client.portal.call(burst)
    usage, _ = _usage(client, uid)
    assert usage["credits"] == pytest.approx(60)
    assert client.get(f"{API}/wallet", headers=user).json()["available"] == 40


def test_dead_job_refunds_its_charge(client):
    """背景工作重試到放棄 = 服務失敗：扣的點數整筆退回，重複處理不會重複退。"""
    from app.modules.membership import wallet
    from app.workers import main as worker
    user, uid = _uid(client)

    async def charge():
        async with db.transaction() as conn:
            return await wallet.hold(conn, uuid.UUID(uid), "target_regenerate", 3)
    cid = client.portal.call(charge)
    assert client.get(f"{API}/wallet", headers=user).json()["available"] == 37
    job = {"id": 0, "kind": "parse_job", "payload": {"charge_id": str(cid)}}
    client.portal.call(lambda: worker._refund_dead(job))
    client.portal.call(lambda: worker._refund_dead(job))
    assert client.get(f"{API}/wallet", headers=user).json()["available"] == 40
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert [(t["kind"], t["amount"]) for t in tx[:2]] == [("refund", 3), ("charge", -3)]


def test_interview_needs_its_price_up_front(client, console):
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = _uid(client)
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    left = client.get(f"{API}/wallet", headers=user).json()["available"]
    client.patch(f"{API}/admin/users/{uid}/membership", headers=console[2], json={"add_credits": -(left - 10)})   # 剩 10 點
    r = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "standard", "recording_consent": True})
    assert r.status_code == 403
    d = r.json()["error"]["details"]
    assert r.json()["error"]["code"] == "INSUFFICIENT_CREDITS" and (d["required"], d["available"], d["missing"]) == (12, 10, 2)
    assert d["alternatives"] == [{"voice_mode": "scripted", "length_mode": "quick", "points": 8, "label": "標準面試（3 題）"}]

    async def ev_props():
        async with db.connection() as conn:
            return await conn.fetchval(
                "SELECT properties FROM app_events WHERE user_id = $1 AND event_name = 'credits.insufficient'", uuid.UUID(uid))
    assert client.portal.call(ev_props)["missing"] == 2       # 點數不夠也記一筆事件（交易回滾後另外寫入）
    r = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "quick", "recording_consent": True})
    assert r.status_code == 201
    w = client.get(f"{API}/wallet", headers=user).json()
    assert (w["available"], w["held"]) == (2, 8)
    # 一題都沒答就結束：全數退回
    sid = r.json()["session"]["id"]
    client.post(f"{API}/interviews/{sid}/end", headers=user, json={"reason": "user_ended"})
    w = client.get(f"{API}/wallet", headers=user).json()
    assert (w["available"], w["held"]) == (10, 0)


def test_abandoned_live_interview_is_billed_when_it_expires(client, monkeypatch):
    """開了 Live、聊完直接關分頁不回來：24 小時後自動結束時照樣扣點（最多到時間上限）。"""
    monkeypatch.setattr(settings, "openai_api_key", "")
    since = dt.datetime.now(dt.timezone.utc)
    user, uid = _uid(client)
    tid = client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=user, json={"target_id": tid, "length_mode": "quick", "voice_mode": "live",
                                                                "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=user).json()
    client.post(f"{API}/interviews/{sid}/start", headers=user, json={"expected_version": s["state_version"]})
    client.post(f"{API}/interviews/{sid}/live/turns", headers=user, json={"turns": [{"seq": 0, "role": "candidate", "text": "你好"}]})

    async def abandon_and_expire():
        from app.modules.interviews import service as itv
        async with db.connection() as conn:
            await conn.execute("""UPDATE interview_sessions SET realtime_call_id = 'rtc_x', status = 'paused',
                                         started_at = now() - interval '30 hours', paused_at = now() - interval '25 hours'
                                   WHERE id = $1""", uuid.UUID(sid))
            await conn.execute("""INSERT INTO voice_events (created_at, session_id, source, event_type, payload)
                                  VALUES (now() - interval '30 hours', $1, 'server', 'live_connected', '{}')""", uuid.UUID(sid))
        return await itv.expire_paused_sessions()
    assert client.portal.call(abandon_and_expire) >= 1
    usage, calls = _usage(client, uid)
    billing = [c for c in calls if c["purpose"] == "live_billing"]
    assert len(billing) == 1 and billing[0]["usd"] == pytest.approx((8 * 60 + 180) / 60 * 0.05)   # 成本封頂：8 分鐘＋3 分鐘
    assert usage["credits"] == pytest.approx(billing[0]["usd"] * settings.twd_per_usd, abs=0.05)
    w = client.get(f"{API}/wallet", headers=user).json()
    assert (w["available"], w["held"]) == (40 - 6 - 23, 0)          # 扣點不超過開始時預扣的 23 點


# ---------- LLM 輸出不能直接相信 ----------
def test_evaluator_sanitizes_model_output(client, real_ai):
    """模型被話術騙到、給出超出範圍的分數或捏造的證據：程式要擋下來。"""
    bad = ev.EvalOut(score=150, dimensions=ev.Dimensions(structure=999, depth=-5, fluency=100, job_fit=200, confidence=50),
                     evidence=["我帶領 100 人團隊", "我負責後端"], strengths=["很好"], improvements=["無"],
                     better_answer="", highlight="我從來沒說過這句")
    real_ai([_resp(1_000, 500, parsed=bad)])
    t = "我負責後端系統，把延遲從 800ms 降到 200ms，也建立了監控。"
    res = client.portal.call(lambda: ev.evaluate(question="q", rubric=None, transcript=t, job={}, resume=None, context=[],
                                                 language="zh", duration_ms=60_000))
    assert res.out.score == 100
    assert res.out.dimensions.structure == 100 and res.out.dimensions.depth == 0 and res.out.dimensions.job_fit == 100
    assert res.out.evidence == ["我負責後端"] and res.out.highlight == ""


# ---------- 付款 ----------
def _cb(no, amt, key=KEY, iv=IV, merchant=MID, status="SUCCESS"):
    body = {"Status": status, "Message": "ok", "Result": {"MerchantID": merchant, "Amt": amt, "TradeNo": "T1",
                                                          "MerchantOrderNo": no, "PaymentType": "CREDIT"}}
    info = newebpay.encrypt(json.dumps(body), key, iv)
    return {"MerchantID": merchant, "Status": status, "TradeInfo": info, "TradeSha": newebpay.trade_sha(info, key, iv)}


@pytest.fixture()
def pay(monkeypatch):
    monkeypatch.setattr(settings, "newebpay_merchant_id", MID)
    monkeypatch.setattr(settings, "newebpay_hash_key", KEY)
    monkeypatch.setattr(settings, "newebpay_hash_iv", IV)


def test_callbacks_rejected_when_payments_not_configured(client, monkeypatch):
    """沒設定金鑰時 HashKey 是空字串，攻擊者算得出「正確」的章：一律拒絕。"""
    for k in ("newebpay_merchant_id", "newebpay_hash_key", "newebpay_hash_iv"):
        monkeypatch.setattr(settings, k, "")
    info = "00" * 32
    form = {"MerchantID": "", "TradeInfo": info, "TradeSha": newebpay.trade_sha(info, "", "")}
    assert client.post(f"{API}/billing/newebpay/notify", data=form).status_code == 400
    r = client.post(f"{API}/billing/newebpay/return", data=form, follow_redirects=False)
    assert r.headers["location"] == "/?payment=unknown#new"


@pytest.mark.parametrize("amt,ok", [("149", True), (149, True), ("149.0", True), (" 149 ", True), ("149.5", False),
                                    ("0149", True), ("NaN", False), ("Infinity", False), ("", False), ("1.49e2", True),
                                    ("150", False), ("-149", False)])
def test_paid_amount_must_match_order_exactly(client, pay, amt, ok):
    user, uid = _uid(client)
    c = client.post(f"{API}/billing/checkout", headers=user, json={"product": "topup_practice"}).json()
    assert client.post(f"{API}/billing/newebpay/notify", data=_cb(c["order_no"], amt)).status_code == 200
    o = client.get(f"{API}/billing/orders/{c['order_no']}", headers=user).json()
    assert (o["status"] == "paid") is ok


def test_oversized_callback_rejected(client, pay):
    r = client.post(f"{API}/billing/newebpay/notify", data={"TradeInfo": "a" * (1024 * 1024 + 10), "TradeSha": "x"})
    assert r.status_code == 413


def test_checkout_is_rate_limited(client, pay, monkeypatch):
    user, _ = _uid(client)
    monkeypatch.setattr(settings, "rate_limits_enabled", True)
    codes = [client.post(f"{API}/billing/checkout", headers=user, json={"product": "topup_starter"}).status_code for _ in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429


def test_payment_after_account_deleted_is_kept_for_accounting(client, pay):
    user, uid = _uid(client)
    c = client.post(f"{API}/billing/checkout", headers=user, json={"product": "topup_starter"}).json()
    assert client.request("DELETE", f"{API}/me", headers=user, json={"password": "Passw0rd!x"}).status_code == 202
    assert client.post(f"{API}/billing/newebpay/notify", data=_cb(c["order_no"], 59)).status_code == 200

    async def q():
        async with db.connection() as conn:
            return await conn.fetchrow("SELECT user_id, status FROM payment_orders WHERE order_no = $1", c["order_no"])
    o = client.portal.call(q)
    assert o["user_id"] is None and o["status"] == "paid"


# ---------- 上線設定防呆 ----------
def test_unsafe_production_config_refuses_to_start():
    ok_secret = "x" * 40
    assert Settings(env="dev", base_url="http://localhost:8009", jwt_secret=DEV_JWT_SECRET).security_problems() == []
    assert Settings(env="prod", base_url="https://ai.example.com", jwt_secret=DEV_JWT_SECRET, cookie_secure=True).security_problems()
    assert Settings(env="prod", base_url="https://ai.example.com", jwt_secret="short", cookie_secure=True).security_problems()
    # 正式環境忘了設 ENV（預設 dev），但 BASE_URL 是對外網址：一樣要擋
    assert Settings(env="dev", base_url="https://ai.example.com", jwt_secret=DEV_JWT_SECRET, cookie_secure=True).security_problems()
    assert Settings(env="prod", base_url="https://ai.example.com", jwt_secret=ok_secret, cookie_secure=False).security_problems()
    assert Settings(env="prod", base_url="http://ai.example.com", jwt_secret=ok_secret, newebpay_env="production").security_problems()
    assert Settings(env="prod", base_url="https://ai.example.com", jwt_secret=ok_secret, cookie_secure=True,
                    password_auth_enabled=False, admin_console_password="").security_problems() == []    # 本機 .env 開著密碼登入，這裡明確關掉
