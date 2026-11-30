"""會員方案與點數額度：/me 顯示用量、入口軟上限、LLMClient 硬上限、加購點數、方案到期、Live 限制、成本換算、管理後台 API。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_token_quota.py -q
"""
import datetime as dt
import uuid

import pytest

from app.ai import client as ai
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


def test_me_shows_plan_and_usage(client, users):
    user, _, _ = users
    me = client.get(f"{API}/me", headers=user).json()
    assert me["membership"]["plan"] == "free"
    assert me["usage"]["credits_used"] == 0
    assert me["usage"]["credits_limit"] == 25 and me["usage"]["credits_remaining"] == 25
    assert me["usage"]["live_max_minutes"] == 8 and me["usage"]["interviews_limit"] is None


def test_soft_limit_blocks_new_ai_work(client, users):
    user, admin, uid = users
    _set(client, admin, uid, credit_limit_override=0, reason="test")
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"
    assert r.json()["error"]["details"]["limit"] == 0
    r = client.post(f"{API}/career/plans", headers=user, json={"target_ids": []})
    assert r.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"
    # 只讀的 API 照常可用
    assert client.get(f"{API}/targets", headers=user).status_code == 200

    # 換成不限額度的方案、清掉覆寫 → 放行
    out = _set(client, admin, uid, plan="unlimited", credit_limit_override=None)
    assert out["credits_limit"] is None and out["credits_remaining"] is None
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code in (200, 202), r.text


def test_usage_recorded_and_hard_limit(client, users):
    _, admin, uid = users
    u = uuid.UUID(uid)
    _set(client, admin, uid, credit_limit_override=10)   # 硬上限 = 10 × 1.2 = 12 點

    async def scenario():
        from app.core import db
        async with db.transaction() as conn:
            await quota.record(conn, u, 900, 100, 50, credits=10)     # 剛好到軟上限
        await quota.check_hard(u, "question_gen")          # 10 < 12 → 還能跑
        async with db.transaction() as conn:
            await quota.record(conn, u, 150, 50, credits=2)           # 12
        with pytest.raises(quota.QuotaExceeded):
            await quota.check_hard(u, "question_gen")
        await quota.check_hard(u, "evaluate")              # 面試收尾不受硬上限
        with pytest.raises(ai.QuotaExceeded):              # LLMClient 在呼叫前就擋（開發模式的假資料也一樣）
            await ai.structured(purpose="jd_parse", schema=quota_schema(), system="s", user="u",
                                fake=lambda: quota_schema()(ok=True), user_id=u)
        assert issubclass(ai.QuotaExceeded, ai.AIError)

    client.portal.call(scenario)
    usage = client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()
    assert usage["membership"]["credits_used"] == 12 and usage["membership"]["tokens_used"] == 1200
    assert usage["membership"]["hard_limit"] == 12
    assert usage["history"][0]["call_count"] == 2
    assert usage["plan_changes"][0]["credit_limit_override"] == 10
    over = client.get(f"{API}/admin/users", headers=admin, params={"over_quota": "true", "limit": 200}).json()
    assert any(i["id"] == uid for i in over["items"])


def test_plan_expiry_falls_back_to_free(client, users):
    user, admin, uid = users
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
    _set(client, admin, uid, plan="pro", plan_expires_at=past)
    me = client.get(f"{API}/me", headers=user).json()
    assert me["user"]["plan"] == "pro" and me["membership"]["plan"] == "free"
    assert me["usage"]["credits_limit"] == 25


def test_admin_only_and_plan_validation(client, users):
    user, admin, uid = users
    assert client.get(f"{API}/admin/plans", headers=user).status_code == 404   # 不在名單：不透露後台存在
    plans = {p["code"]: p for p in client.get(f"{API}/admin/plans", headers=admin).json()["items"]}
    assert plans["free"]["monthly_credits"] == 25 and plans["free"]["live_max_minutes"] == 8
    assert plans["pro"]["monthly_credits"] == 150 and plans["pro"]["price_twd"] == 399
    assert plans["max"]["monthly_credits"] == 350 and plans["max"]["price_twd"] == 799
    assert plans["unlimited"]["monthly_credits"] is None
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"plan": "nope"})
    assert r.status_code == 400
    code = f"t_{uuid.uuid4().hex[:8]}"
    r = client.put(f"{API}/admin/plans/{code}", headers=admin,
                   json={"name": "Team", "monthly_credits": 500, "live_max_minutes": 0, "is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert r.json()["monthly_credits"] == 500 and r.json()["live_max_minutes"] == 0
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"plan": code})
    assert r.status_code == 400   # 停用的方案不能指派

    async def cleanup():
        from app.core import db
        async with db.connection() as conn:
            await conn.execute("DELETE FROM plans WHERE code = $1", code)
    client.portal.call(cleanup)


def test_bonus_credits_used_after_monthly(client, users):
    user, admin, uid = users
    u = uuid.UUID(uid)
    out = _set(client, admin, uid, credit_limit_override=10, add_bonus_credits=5, reason="補償")
    assert out["credits_remaining"] == 15 and out["bonus_credits"] == 5

    async def spend(n):
        from app.core import db
        async with db.transaction() as conn:
            await quota.record(conn, u, 10, 10, credits=n)

    client.portal.call(spend, 8)            # 每月點數 10 → 剩 2，加購點數不動
    me = client.get(f"{API}/me", headers=user).json()["usage"]
    assert me["credits_remaining"] == 7 and me["bonus_credits"] == 5
    client.portal.call(spend, 4)            # 超出 2 點 → 從加購點數扣
    me = client.get(f"{API}/me", headers=user).json()["usage"]
    assert me["credits_remaining"] == 3 and me["bonus_credits"] == 3
    assert client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).status_code in (200, 202)   # 還有加購點數 → 放行
    client.portal.call(spend, 3)            # 加購點數用完
    me = client.get(f"{API}/me", headers=user).json()["usage"]
    assert me["credits_remaining"] == 0 and me["bonus_credits"] == 0
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"
    # 收回的點數不能比剩下的多
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"add_bonus_credits": -1})
    assert r.status_code == 400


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
