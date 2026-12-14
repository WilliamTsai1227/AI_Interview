"""點數錢包（2026-12-15 定案）：註冊贈點（驗證後一次）、固定價格扣點、點數不夠就擋、先扣會過期的、購買的永久有效、
預扣與結算、服務失敗退款、同時扣點不會超扣、異動紀錄、管理者補發與收回、等級到期、成本換算、管理後台 API。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_token_quota.py -q
"""
import asyncio
import datetime as dt
import uuid

import pytest

from app.core import db
from app.modules.membership import pricing, quota, rates, wallet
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


def _run(client, fn):
    async def go():
        async with db.transaction() as conn:
            return await fn(conn)
    return client.portal.call(go)


def _sql(client, sql, *args):
    async def go():
        async with db.connection() as conn:
            return await conn.execute(sql, *args)
    return client.portal.call(go)


def _wallet(client, user):
    r = client.get(f"{API}/wallet", headers=user)
    assert r.status_code == 200, r.text
    return r.json()


def test_welcome_gift_once_and_me(client, users):
    user, _, uid = users
    me = client.get(f"{API}/me", headers=user).json()
    assert me["membership"]["plan"] == "free" and me["membership"]["plan_name"] == "免費會員"
    assert me["usage"]["credits_remaining"] == 40 and me["usage"]["gift"] == 40 and me["usage"]["paid"] == 0
    assert me["usage"]["live_max_minutes"] == 8
    nx = me["usage"]["next_expiry"]
    assert nx["points"] == 40
    left = dt.datetime.fromisoformat(nx["at"]) - dt.datetime.now(dt.timezone.utc)
    assert abs(left - dt.timedelta(days=365)) < dt.timedelta(minutes=1)
    w = _wallet(client, user)
    assert w["available"] == 40 and w["held"] == 0 and w["welcome_granted"] is True
    # 再送一次（例如 Google 重新登入、重複呼叫）不會重發
    assert _run(client, lambda c: quota.welcome_gift(c, uuid.UUID(uid))) == 0
    assert _wallet(client, user)["available"] == 40
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert [(t["kind"], t["amount"], t["source"]) for t in tx] == [("grant", 40, "signup")]


def test_rates_are_public(client):
    r = client.get(f"{API}/wallet/rates")
    assert r.status_code == 200
    items = {i["key"]: i for i in r.json()["items"]}
    assert items["target_create"]["points"] == 6 and items["interview_quick"]["points"] == 8
    assert [o["max_points"] for o in items["live"]["options"]] == [23, 34, 50]
    assert r.json()["free"]


def test_fixed_price_and_insufficient(client, users):
    user, admin, uid = users
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD})
    assert r.status_code == 202, r.text
    w = _wallet(client, user)
    assert w["available"] == 34
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert tx[0]["kind"] == "charge" and tx[0]["amount"] == -6 and tx[0]["feature"] == "target_create"
    assert tx[0]["balance_after"] == 34 and tx[0]["charge"]["status"] == "settled"

    _set(client, admin, uid, add_credits=-31, reason="test")          # 剩 3 點
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD + "\n第二個"})
    assert r.status_code == 403
    e = r.json()["error"]
    assert e["code"] == "INSUFFICIENT_CREDITS" and e["details"] == {
        "feature": "target_create", "required": 6, "available": 3, "missing": 3, "alternatives": []}
    assert client.get(f"{API}/targets", headers=user).status_code == 200      # 只讀的 API 照常可用
    assert _wallet(client, user)["available"] == 3                             # 沒扣到

    out = _set(client, admin, uid, plan="unlimited")                           # 內部帳號：不扣點 → 放行
    assert out["unlimited"] is True and out["credits_remaining"] is None
    r = client.post(f"{API}/targets", headers=user, json={"raw_text": JD + "\n第三個"})
    assert r.status_code == 202, r.text


def test_gifts_first_paid_last_and_expiry(client, users):
    user, admin, uid = users
    u = uuid.UUID(uid)
    _run(client, lambda c: wallet.grant(c, u, 25, "purchase", note="測試購買"))
    w = _wallet(client, user)
    assert (w["available"], w["paid"], w["gift"]) == (65, 25, 40)
    cid = _run(client, lambda c: wallet.hold(c, u, "career_plan", 45))       # 先扣 40 贈點、再扣 5 購買點數
    w = _wallet(client, user)
    assert (w["available"], w["paid"], w["gift"]) == (20, 20, 0)
    # 退款：先退回購買的（永久有效），再退贈送的
    assert _run(client, lambda c: wallet.refund(c, cid)) == 45
    assert _run(client, lambda c: wallet.refund(c, cid)) == 0                  # 不會重複退
    w = _wallet(client, user)
    assert (w["available"], w["paid"], w["gift"]) == (65, 25, 40)
    gs = {g["source"]: g for g in client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()["grants"]}
    assert gs["purchase"]["expires_at"] is None and gs["purchase"]["paid"] is True
    assert gs["signup"]["expires_at"] is not None
    # 贈點過期：不算進餘額，異動紀錄補一筆「到期」；購買的不受影響
    _sql(client, "UPDATE credit_grants SET expires_at = now() - interval '1 second' WHERE user_id = $1 AND source = 'signup'", u)
    w = _wallet(client, user)
    assert (w["available"], w["paid"], w["gift"], w["next_expiry"]) == (25, 25, 0, None)
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert tx[0]["kind"] == "expire" and tx[0]["amount"] == -40 and tx[0]["balance_after"] == 25
    # 收回的點數不能比剩下的多
    r = client.patch(f"{API}/admin/users/{uid}/membership", headers=admin, json={"add_credits": -26})
    assert r.status_code == 400
    assert _set(client, admin, uid, add_credits=-5)["credits_remaining"] == 20
    out = _set(client, admin, uid, add_credits=10, reason="補償")
    assert (out["credits_remaining"], out["gift"]) == (30, 10)


def test_hold_settle_and_refund(client, users):
    user, _, uid = users
    u = uuid.UUID(uid)
    ref = uuid.uuid4()
    cid = _run(client, lambda c: wallet.hold(c, u, "interview", 23, ref_id=ref, final=False))
    w = _wallet(client, user)
    assert (w["available"], w["held"]) == (17, 23)
    assert _run(client, lambda c: wallet.hold(c, u, "interview", 23, ref_id=ref, final=False)) == cid   # 同一個對象只扣一次
    out = _run(client, lambda c: wallet.settle(c, cid, 17))
    assert out == {"held": 23, "charged": 17, "returned": 6}
    assert _run(client, lambda c: wallet.settle(c, cid, 0)) is None              # 已結算不再處理
    w = _wallet(client, user)
    assert (w["available"], w["held"]) == (23, 0)
    tx = client.get(f"{API}/wallet/transactions", headers=user).json()["items"]
    assert [(t["kind"], t["amount"]) for t in tx[:2]] == [("release", 6), ("charge", -23)]
    assert tx[0]["charge"] == {"held": 23, "charged": 17, "status": "settled"}
    # 結算後發現服務失敗：整筆退回
    assert _run(client, lambda c: wallet.refund(c, cid)) == 17
    assert _wallet(client, user)["available"] == 40
    # 沒用到：結算 0 點 = 全數退回
    c2 = _run(client, lambda c: wallet.hold(c, u, "interview", 12, ref_id=uuid.uuid4(), final=False))
    assert _run(client, lambda c: wallet.settle(c, c2, 0))["returned"] == 12
    assert _wallet(client, user)["available"] == 40


def test_concurrent_holds_never_overspend(client, users):
    user, _, uid = users
    u = uuid.UUID(uid)

    async def one():
        try:
            async with db.transaction() as conn:
                await wallet.hold(conn, u, "target_create", 6)
            return True
        except wallet.Insufficient:
            return False

    async def go():
        return await asyncio.gather(*[one() for _ in range(10)])

    ok = client.portal.call(go)
    assert sum(ok) == 6                                    # 40 點只夠 6 次
    assert _wallet(client, user)["available"] == 4


def test_plan_expiry_falls_back_to_free(client, users):
    user, admin, uid = users
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()
    _set(client, admin, uid, plan="unlimited", plan_expires_at=past)
    me = client.get(f"{API}/me", headers=user).json()
    assert me["user"]["plan"] == "unlimited" and me["membership"]["plan"] == "free"
    assert me["usage"]["credits_remaining"] == 40 and me["usage"]["live_max_minutes"] == 8


def test_admin_only_plans_settings_and_rates(client, users):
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
        assert r.status_code == 200 and r.json()["signup_credits"] == 0 and r.json()["gift_valid_days"] == 365
        u2, _ = register(client, f"quota-{uuid.uuid4().hex[:8]}@example.com")
        me = client.get(f"{API}/me", headers=u2).json()["usage"]
        assert me["credits_remaining"] == 0 and me["next_expiry"] is None
        assert client.get(f"{API}/billing/products").json()["free"]["signup_credits"] == 0
    finally:
        client.put(f"{API}/admin/credit-settings", headers=admin, json={"signup_credits": 40})
    assert client.get(f"{API}/admin/credit-settings", headers=admin).json()["signup_credits"] == 40
    # 功能價格：管理後台可以改，之後開始的功能用新價格
    assert client.get(f"{API}/admin/credit-rates", headers=user).status_code == 404
    assert client.put(f"{API}/admin/credit-rates", headers=admin, json={"rates": {"nope": 1}}).status_code == 400
    try:
        r = client.put(f"{API}/admin/credit-rates", headers=admin, json={"rates": {"target_create": 4}})
        assert r.status_code == 200 and r.json()["rates"]["target_create"] == 4
        assert {i["key"]: i for i in client.get(f"{API}/wallet/rates").json()["items"]}["target_create"]["points"] == 4
        assert client.post(f"{API}/targets", headers=user, json={"raw_text": JD}).status_code == 202
        assert _wallet(client, user)["available"] == 36
    finally:
        client.put(f"{API}/admin/credit-rates", headers=admin, json={"rates": {"target_create": 6}})


def test_cost_pricing_and_rates():
    # 推理模型 1M 輸入＋1M 輸出 = $2 + $10；快取的輸入用快取價格
    assert pricing.cost_usd("gpt-6.2-sol", input_tokens=1_000_000, output_tokens=1_000_000) == pytest.approx(12.0)
    assert pricing.cost_usd("gpt-6.1-terra", input_tokens=1_000_000, cached_tokens=1_000_000) == pytest.approx(0.05)
    assert pricing.cost_usd("gpt-live-1.1", audio_seconds=600) == pytest.approx(0.5)          # 10 分鐘 × $0.05
    assert pricing.cost_usd("fake", input_tokens=10**6) == 0
    assert pricing.cost_usd("nope-model", output_tokens=1_000_000) == pytest.approx(10.0)  # 不認得的模型用最貴的價格
    assert pricing.credits(1) == 32
    r = dict(rates.DEFAULTS)
    live = rates.interview_price(r, "live", "quick")
    assert live["points"] == 23 and live["minutes"] == 8
    assert rates.interview_price(r, "live", "standard")["points"] == 34
    assert rates.interview_price(r, "live", "deep")["points"] == 50
    assert rates.interview_final(live, live_seconds=240) == 17                    # ceil(10 + 1.6 × 4)
    assert rates.interview_final(live, live_seconds=3600) == 23                   # 不超過預扣
    std = rates.interview_price(r, "scripted", "standard")
    assert std["points"] == 12
    assert rates.interview_final(std, answered=5, planned=5) == 12
    assert rates.interview_final(std, answered=2, planned=5) == 5                 # ceil(12 × 2 / 5)
    assert rates.interview_final(std, answered=0, planned=5) == 0
