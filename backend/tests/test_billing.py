"""付款（藍新幕前支付）：加密與驗章對官方範例向量、建立訂單、背景通知與導回、入帳點數、防重複處理。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_billing.py -q
"""
import datetime as dt
import json
import uuid
from urllib.parse import parse_qs

import pytest

from app.core import db
from app.core.config import settings
from app.modules.billing import newebpay
from tests.conftest import API, register

KEY, IV, MID = "A" * 32, "B" * 16, "MS_TEST_001"


# ---------- 加密與驗章（官方手冊範例向量，經開源實作 newebpay-kit 驗證） ----------
def test_official_vectors():
    # NDNP-1.0.8 §4.1 定期定額範例：同一套 AES 規則
    key, iv = "IaWudQJsuOT994cpHRWzv7Ge67yC1cE3", "C1dLm3nxZRVlmBSP"
    plain = ("RespondType=JSON&TimeStamp=1700033460&Version=1.5&LangType=zh-Tw&MerOrderNo=myorder1700033460"
             "&ProdDesc=Test+commssion&PeriodAmt=10&PeriodType=M&PeriodPoint=05&PeriodStartType=2&PeriodTimes=12"
             "&PayerEmail=test%40neweb.com.tw&PaymentInfo=Y&OrderInfo=N&EmailModify=1"
             "&NotifyURL=https%3A%2F%2Fwebhook.site%2Fb728e917-1bf7-478b-b0f9-73b56aeb44e0")
    cipher = ("45d5175feaa9ef2ea039f84afba34c6330e8fa21ae01ec40f15ab00073b4e935"
              "84cc1d3a7e2b26feb08216d14074dd4a83a64791e114cd15e200a88ef38720e7"
              "830d892953a25b84411abc8d0f86ff73719af52e0c303de9586c422702e806e5"
              "99ffd739086b0c3f8c3b995b2a6ba92902070f5f8c4c2916f72b0d9c1027ca05"
              "0799a6a55e78ff07c663e4b90aa3a84dfde353f1354fc5165ccc897f5ee0586a"
              "2852e2e5e1be1f3fa2f7a618377abdab9b6aa3af39eb005e461aaa2c8da4d2fd"
              "3af93bed9eb3438b01804a9a1bc39bcb6f7bd3a35bd275fe53923960bd76c4de"
              "f1175e8b1f60acb21cd4ebe9c03fe10df2c1a6aa455e21899c02cba501ce2fb8"
              "7c72a6cbb2a146ddd4688fd3ce9cf068bdb6f4f2c4351d78973d32268737e931"
              "def628d0f3f3aac038cd551a0f8c85e0d194542da74f6ba841c4068bab0f1445"
              "3dbac0d16dba1de2656368238855dc6351821380a3455532a2259c2c5caf4cac")
    assert newebpay.encrypt(plain, key, iv) == cipher
    assert newebpay.decrypt(cipher, key, iv) == plain
    assert newebpay.decrypt(cipher.upper(), key, iv) == plain
    # NDNF-1.2.6 §4.1.2 MPG 範例：TradeSha
    info = ("f79eac33c4f3245d58f17b544c5d38b09457a6d77e77bae6f10fcc7236fe153c"
            "cef1a80001c0746afc063a7570f80ad970d8a32c72332c9ec554741018800787"
            "6bdca2bafa52d07d31b6b183f2204d6e4feee6d245e286ab198cf95422ad5843"
            "c7696fc943cbb65979ad207607d4b5d97dac4a90ccd5e7a37adb7d7062e838be"
            "09d94e8c5dfa145c048e17feabe58c2e310792f0f50f5af32961ffb07ff6649a"
            "e1021ad558242551de5f09316e3182e198775e5d1ad5b66a70be290004de750f"
            "a85d86b0c2f087b40005d89e048be2ab6fd83f1c522494c093426a10a1f73fe4")
    assert newebpay.trade_sha(info, "Fs5cX1TGqYM2PpdbE14a9H83YQSQF5jn", "C6AcmfqJILwgnhIP") == \
        "84E4D9F96537E029F8450BE1E759080F9AF6995921B7F6F9AAFDDD2C36E7B287"


def test_decrypt_accepts_32_byte_padding():
    """藍新回傳的內容用 32 bytes 補齊（pad 值可能大於 16），標準 PKCS7 解不開，要能處理。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    plain = b'{"Status":"SUCCESS","Message":"ok"}'       # 35 bytes → 用 32 bytes 規則補 29 個 0x1d（標準 PKCS7 只會補 13）
    n = 32 - len(plain) % 32
    assert n > 16
    data = plain + bytes([n]) * n
    e = Cipher(algorithms.AES(KEY.encode()), modes.CBC(IV.encode())).encryptor()
    hex_text = (e.update(data) + e.finalize()).hex()
    assert newebpay.decrypt(hex_text, KEY, IV) == plain.decode()
    with pytest.raises(newebpay.SignatureError):
        newebpay.decrypt(hex_text, "C" * 32, IV)        # 金鑰錯：解出來是亂碼


# ---------- API ----------
@pytest.fixture()
def pay(monkeypatch):
    monkeypatch.setattr(settings, "newebpay_merchant_id", MID)
    monkeypatch.setattr(settings, "newebpay_hash_key", KEY)
    monkeypatch.setattr(settings, "newebpay_hash_iv", IV)
    monkeypatch.setattr(settings, "newebpay_env", "test")


def _callback(order_no: str, amt: int, status: str = "SUCCESS") -> dict:
    """模擬藍新送來的 Notify／Return 表單。"""
    body = {"Status": status, "Message": "授權成功" if status == "SUCCESS" else "授權失敗",
            "Result": {"MerchantID": MID, "Amt": str(amt), "TradeNo": "24113012345678", "MerchantOrderNo": order_no,
                       "PaymentType": "CREDIT", "PayTime": "2026-11-30 12:00:00", "Card4No": "1111"}}
    info = newebpay.encrypt(json.dumps(body, ensure_ascii=False))
    return {"Status": status, "MerchantID": MID, "Version": "2.3", "TradeInfo": info, "TradeSha": newebpay.trade_sha(info)}


def _user_plan(client, uid):
    async def q():
        async with db.connection() as conn:
            return await conn.fetchrow("SELECT plan, plan_expires_at FROM users WHERE id = $1", uuid.UUID(uid))
    return client.portal.call(q)


def _grants(client, uid, source="purchase"):
    async def q():
        async with db.connection() as conn:
            return await conn.fetch("SELECT * FROM credit_grants WHERE user_id = $1 AND source = $2 ORDER BY created_at",
                                    uuid.UUID(uid), source)
    return client.portal.call(q)


def test_products_public_and_disabled_without_keys(client, monkeypatch):
    monkeypatch.setattr(settings, "newebpay_merchant_id", "")
    r = client.get(f"{API}/billing/products").json()
    assert r["enabled"] is False and r["valid_days"] == 365
    items = {p["code"]: p for p in r["items"]}
    assert set(items) == {"credits_80", "credits_200", "credits_500"}
    assert items["credits_80"]["amount_twd"] == 199 and items["credits_80"]["credits"] == 80
    assert items["credits_200"]["amount_twd"] == 449 and items["credits_500"]["amount_twd"] == 999
    assert items["credits_500"]["per_credit_twd"] == 2.0
    user, _ = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_80"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "PAYMENTS_UNAVAILABLE"
    r = client.post(f"{API}/billing/checkout", headers=user, json={"product": "plus_month"})   # 月繳方案已經拿掉
    assert r.status_code == 400


def test_checkout_notify_grants_credits_once(client, pay):
    user, uid = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")
    assert client.get(f"{API}/me", headers=user).json()["features"]["payments"] is True
    r = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_200"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["action"] == "https://ccore.newebpay.com/MPG/mpg_gateway" and c["amount_twd"] == 449
    f = c["fields"]
    assert f["MerchantID"] == MID and f["TradeSha"] == newebpay.trade_sha(f["TradeInfo"])
    sent = parse_qs(newebpay.decrypt(f["TradeInfo"]))
    assert sent["MerchantOrderNo"] == [c["order_no"]] and sent["Amt"] == ["449"] and sent["CREDIT"] == ["1"]
    assert sent["NotifyURL"][0].endswith("/api/v1/billing/newebpay/notify") and len(c["order_no"]) <= 30

    # 驗章錯誤：不處理
    bad = _callback(c["order_no"], 449) | {"TradeSha": "0" * 64}
    assert client.post(f"{API}/billing/newebpay/notify", data=bad).status_code == 400
    assert _user_plan(client, uid)["plan"] == "free" and not _grants(client, uid)

    # 背景通知成功 → 入帳 200 點（一年後過期），升成付費會員（Live 不限長度）
    assert client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 449)).status_code == 200
    u = _user_plan(client, uid)
    assert u["plan"] == "pro" and u["plan_expires_at"] is None
    g = _grants(client, uid)
    assert len(g) == 1 and float(g[0]["amount"]) == 200 and g[0]["order_id"] is not None
    assert abs(g[0]["expires_at"] - dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=365)) < dt.timedelta(minutes=1)
    me = client.get(f"{API}/me", headers=user).json()
    assert me["membership"]["plan"] == "pro" and me["usage"]["credits_remaining"] == 230
    assert me["usage"]["live_max_minutes"] is None

    # 導回與重送：同一張訂單不會再入帳
    r = client.post(f"{API}/billing/newebpay/return", data=_callback(c["order_no"], 449), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/?payment={c['order_no']}#new"
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 449))
    assert len(_grants(client, uid)) == 1
    o = client.get(f"{API}/billing/orders/{c['order_no']}", headers=user).json()
    assert o["status"] == "paid" and o["credits"] == 200 and o["plan_expires_at"] is not None

    # 再買一包：另一筆點數，各自過期
    c2 = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_80"}).json()
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c2["order_no"], 199))
    assert len(_grants(client, uid)) == 2
    assert client.get(f"{API}/me", headers=user).json()["usage"]["credits_remaining"] == 310
    # 別人看不到這張訂單
    other, _ = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")
    assert client.get(f"{API}/billing/orders/{c['order_no']}", headers=other).status_code == 404


def test_failed_payment_and_amount_checked(client, pay):
    user, uid = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")
    c = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_80"}).json()
    assert c["amount_twd"] == 199
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 199, status="MPG03009"))
    o = client.get(f"{API}/billing/orders/{c['order_no']}", headers=user).json()
    assert o["status"] == "failed" and not _grants(client, uid)
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 1))      # 金額不符：不入帳
    assert not _grants(client, uid) and _user_plan(client, uid)["plan"] == "free"
    # 失敗後重新付款同一張單（藍新允許重試）→ 成功就加點
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 199))
    assert len(_grants(client, uid)) == 1
    assert client.get(f"{API}/me", headers=user).json()["usage"]["credits_remaining"] == 110
    assert client.get(f"{API}/billing/orders", headers=user).json()["items"][0]["status"] == "paid"


def test_purchase_pays_debt_first(client, pay):
    """點數用完時已經開始的工作會先欠著，買點數後先抵欠款。"""
    user, uid = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")

    async def spend():
        from app.modules.membership import quota
        async with db.transaction() as conn:
            await quota.record(conn, uuid.UUID(uid), 1, 1, credits=34)
    client.portal.call(spend)
    assert client.get(f"{API}/me", headers=user).json()["usage"]["credits_remaining"] == -4
    c = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_80"}).json()
    client.post(f"{API}/billing/newebpay/notify", data=_callback(c["order_no"], 199))
    assert client.get(f"{API}/me", headers=user).json()["usage"]["credits_remaining"] == 76
    assert float(_grants(client, uid)[0]["remaining"]) == 76


def test_products_show_free_tier_and_estimates(client):
    r = client.get(f"{API}/billing/products").json()
    assert r["free"]["signup_credits"] == 30 and r["free"]["live_max_minutes"] == 8 and r["free"]["name"] == "免費會員"
    assert r["free"]["estimate"] == {"interviews": 2, "career": 2, "live": 1, "live_minutes": 8}
    items = {p["code"]: p for p in r["items"]}
    assert items["credits_80"]["estimate"] == {"interviews": 6, "career": 5, "live": 2, "live_minutes": 15}
    assert items["credits_500"]["estimate"]["live"] == 14


def test_admin_changes_credit_pack_price(client, console, pay):
    _, _, h = console
    try:
        assert client.get(f"{API}/admin/credit-packs", headers=h).json()["items"] == [
            {"code": "credits_80", "credits": 80, "price_twd": 199}, {"code": "credits_200", "credits": 200, "price_twd": 449},
            {"code": "credits_500", "credits": 500, "price_twd": 999}]
        assert client.put(f"{API}/admin/credit-packs/credits_80", headers=h, json={"price_twd": 0}).status_code == 400
        assert client.put(f"{API}/admin/credit-packs/nope", headers=h, json={"price_twd": 99}).status_code == 404
        assert client.put(f"{API}/admin/credit-packs/credits_80", headers=h, json={"price_twd": 249}).status_code == 200
        items = {p["code"]: p for p in client.get(f"{API}/billing/products").json()["items"]}
        assert items["credits_80"]["amount_twd"] == 249
        user, _ = register(client, f"pay-{uuid.uuid4().hex[:8]}@example.com")
        c = client.post(f"{API}/billing/checkout", headers=user, json={"product": "credits_80"}).json()
        assert c["amount_twd"] == 249
    finally:
        client.put(f"{API}/admin/credit-packs/credits_80", headers=h, json={"price_twd": 199})
