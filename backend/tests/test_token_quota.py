"""點數（購買制）：註冊贈點、/me 顯示餘額、入口軟上限、LLMClient 硬上限（欠款緩衝）、先扣最早到期的、過期、
管理者補發與收回、等級到期、Live 限制、成本換算、管理後台 API。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_token_quota.py -q
"""
import datetime as dt
import uuid

import pytest

from app.ai import client as ai
from app.core import db
from app.modules.membership import pricing, quota
from tests.conftest import API, register

JD = "資深後端工程師\n公司：Acme\n工作內容：設計與維運 Python API、PostgreSQL 調校、雲端部署。\n條件：3 年以上 FastAPI 經驗。"


@pytest.fixture()
def users(client, console):
    user, uid = register(client, f"quota-{uuid.uuid4().hex[:8]}@example.com")
    return user, console[2], uid


def _set(client, admin, uid, **body):
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _spend(client, uid, n):
    async def go():
        async with db.transaction() as conn:
            await quota.record(conn, uuid.UUID(uid), 10, 10, credits=n)
    client.portal.call(go)


def _sql(client, sql, *args):
    async def go():
        async with db.connection() as conn:
            return await conn.execute(sql, *args)
    return client.portal.call(go)


def test_signup_gift_and_me(client, users):
    user, _, _ = users
    me = client.get(f"{API}/me", headers=user).json()
    assert me["membership"]["plan"] == "free" and me["membership"]["plan_name"] == "免費會員"
    assert me["usage"]["credits_remaining"] == 30 and me["usage"]["credits_used"] == 0
    assert me["usage"]["live_max_minutes"] == 8
    nx = me["usage"]["next_expiry"]
    assert nx["credits"] == 30
    left = dt.datetime.fromisoformat(nx["at"]) - dt.datetime.now(dt.timezone.utc)
    assert abs(left - dt.timedelta(days=365)) < dt.timedelta(minutes=1)


def test_soft_limit_blocks_new_ai_work(client, users):
    user, admin, uid = users
    _set(client, admin, uid, add_credits=-30, reason="test")
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"
    assert r.json()["error"]["details"]["remaining"] == 0
    r = client.post(f"{API}/career/plans", headers=user, json={"target_ids": []})
    assert r.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"
    assert client.get(f"{API}/targets", headers=user).status_code == 200      # 只讀的 API 照常可用

    out = _set(client, admin, uid, plan="unlimited")                           # 內部帳號：不扣點 → 放行
    assert out["unlimited"] is True and out["credits_remaining"] is None
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code in (200, 202), r.text


def test_debt_and_hard_limit(client, users):
    _, admin, uid = users
    u = uuid.UUID(uid)

    async def scenario():
        async with db.transaction() as conn:
            await quota.record(conn, u, 900, 100, 50, credits=35)      # 30 點用完，欠 5 點
        await quota.check_hard(u, "question_gen")                     # 欠 5 < 10 → 已經開始的工作還能跑
        async with db.transaction() as conn:
            await quota.record(conn, u, 150, 50, credits=5)           # 欠 10
        with pytest.raises(quota.QuotaExceeded):
            await quota.check_hard(u, "question_gen")
        await quota.check_hard(u, "evaluate")              # 面試收尾不受硬上限
        with pytest.raises(ai.QuotaExceeded):              # LLMClient 在呼叫前就擋（開發模式的假資料也一樣）
            await ai.structured(purpose="jd_parse", schema=quota_schema(), system="s", user="u",
                                fake=lambda: quota_schema()(ok=True), user_id=u)
        assert issubclass(ai.QuotaExceeded, ai.AIError)

    client.portal.call(scenario)
    usage = client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()
    assert usage["membership"]["credits_used"] == 40 and usage["membership"]["tokens_used"] == 1200
    assert usage["membership"]["debt"] == 10 and usage["membership"]["credits_remaining"] == -10
    assert usage["history"][0]["call_count"] == 2
    over = client.get(f"{API}/admin/users", headers=admin, params={"over_quota": "true", "limit": 200}).json()
    assert any(i["id"] == uid for i in over["items"])
    # 補發 25 點：先抵 10 點欠款，剩 15
    out = _set(client, admin, uid, add_credits=25, reason="補償")
    assert out["credits_remaining"] == 15 and out["debt"] == 0
    g = client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()["grants"][0]
    assert g["source"] == "admin" and g["credits"] == 25 and g["remaining"] == 15 and g["note"] == "補償"


def test_oldest_expiring_first_and_expiry(client, users):
    user, admin, uid = users
    _set(client, admin, uid, add_credits=20)
    # 註冊贈點改成 10 天後到期、補發的 20 點保持一年：應該先扣註冊贈點
    _sql(client, "UPDATE credit_grants SET expires_at = now() + interval '10 days' WHERE user_id = $1 AND source = 'signup'",
         uuid.UUID(uid))
    _spend(client, uid, 25)
    gs = {g["source"]: g for g in client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()["grants"]}
    assert gs["signup"]["remaining"] == 5 and gs["admin"]["remaining"] == 20
    me = client.get(f"{API}/me", headers=user).json()["usage"]
    assert me["credits_remaining"] == 25 and me["next_expiry"]["credits"] == 5
    # 註冊贈點過期：不再算進餘額
    _sql(client, "UPDATE credit_grants SET expires_at = now() - interval '1 second' WHERE user_id = $1 AND source = 'signup'",
         uuid.UUID(uid))
    me = client.get(f"{API}/me", headers=user).json()["usage"]
    assert me["credits_remaining"] == 20 and me["next_expiry"]["credits"] == 20
    _spend(client, uid, 3)                                     # 過期的那筆不會再被扣
    gs = {g["source"]: g for g in client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()["grants"]}
    assert gs["signup"]["remaining"] == 5 and gs["signup"]["expired"] is True and gs["admin"]["remaining"] == 17
    # 收回的點數不能比剩下的多；收回時先收最早到期的
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"add_credits": -18})
    assert r.status_code == 400
    assert _set(client, admin, uid, add_credits=-7)["credits_remaining"] == 10


def test_plan_expiry_falls_back_to_free(client, users):
    user, admin, uid = users
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
    _set(client, admin, uid, plan="unlimited", plan_expires_at=past)
    me = client.get(f"{API}/me", headers=user).json()
    assert me["user"]["plan"] == "unlimited" and me["membership"]["plan"] == "free"
    assert me["usage"]["credits_remaining"] == 30 and me["usage"]["live_max_minutes"] == 8


def test_admin_only_plans_and_settings(client, users):
    user, admin, uid = users
    assert client.get(f"{API}/admin/plans", headers=user).status_code == 404   # 不在名單：不透露後台存在
    plans = {p["code"]: p for p in client.get(f"{API}/admin/plans", headers=admin).json()["items"]}
    assert plans["free"]["live_max_minutes"] == 8 and plans["free"]["unlimited"] is False
    assert plans["pro"]["live_max_minutes"] is None and plans["pro"]["name"] == "付費會員"
    assert plans["unlimited"]["unlimited"] is True and plans["max"]["is_active"] is False
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"plan": "nope"})
    assert r.status_code == 400
    assert client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"plan": "max"}).status_code == 400  # 停用的不能指派
    assert client.put(f"{API}/admin/plans/nope", headers=admin, json={"name": "x"}).status_code == 404
    try:
        r = client.put(f"{API}/admin/plans/free", headers=admin, json={"name": "免費會員", "live_max_minutes": 15})
        assert r.status_code == 200 and r.json()["live_max_minutes"] == 15
        assert client.get(f"{API}/me", headers=user).json()["usage"]["live_max_minutes"] == 15
    finally:
        client.put(f"{API}/admin/plans/free", headers=admin, json={"name": "免費會員", "live_max_minutes": 8})
    # 註冊贈點可以改，之後註冊的新帳號才用新的點數
    assert client.get(f"{API}/admin/credit-settings", headers=user).status_code == 404
    try:
        assert client.put(f"{API}/admin/credit-settings", headers=admin, json={"signup_credits": -1}).status_code == 400
        r = client.put(f"{API}/admin/credit-settings", headers=admin, json={"signup_credits": 0})
        assert r.status_code == 200 and r.json()["signup_credits"] == 0 and r.json()["valid_days"] == 365
        u2, _ = register(client, f"quota-{uuid.uuid4().hex[:8]}@example.com")
        me = client.get(f"{API}/me", headers=u2).json()["usage"]
        assert me["credits_remaining"] == 0 and me["next_expiry"] is None
        assert client.get(f"{API}/billing/products").json()["free"]["signup_credits"] == 0
    finally:
        client.put(f"{API}/admin/credit-settings", headers=admin, json={"signup_credits": 30})
    assert client.get(f"{API}/admin/credit-settings", headers=admin).json()["signup_credits"] == 30


def test_cost_pricing():
    # 推理模型 1M 輸入＋1M 輸出 = $2 + $10；快取的輸入用快取價格
    assert pricing.cost_usd("gpt-6.2-sol", input_tokens=1_000_000, output_tokens=1_000_000) == pytest.approx(12.0)
    assert pricing.cost_usd("gpt-6.1-terra", input_tokens=1_000_000, cached_tokens=1_000_000) == pytest.approx(0.05)
    assert pricing.cost_usd("gpt-live-1.1", audio_seconds=600) == pytest.approx(0.5)          # 10 分鐘 × $0.05
    assert pricing.cost_usd("fake", input_tokens=10**6) == 0
    assert pricing.cost_usd("nope-model", output_tokens=1_000_000) == pytest.approx(10.0)  # 不認得的模型用最貴的價格
    assert pricing.credits(1) == 32
    assert pricing.interview_estimate("live", "quick", 8) <= 25 < pricing.interview_estimate("live", "standard", 15)


def quota_schema():
    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool
    return Out
