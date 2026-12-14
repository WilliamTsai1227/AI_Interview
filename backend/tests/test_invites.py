"""邀請碼與活動碼：我的邀請碼、填邀請碼（被邀請的人完成第一場面試後雙方拿點數、每月上限、只能填一次、期限、
不能填自己或互填）、活動碼（次數上限、到期、停用、每人一次）、管理後台。

需要 docker compose 的 PostgreSQL 與 Redis。執行：.venv/bin/pytest tests/test_invites.py -q
"""
import uuid

import pytest

from app.core import db
from app.modules.invites import service as invites
from tests.conftest import API, register


def _new(client):
    return register(client, f"inv-{uuid.uuid4().hex[:8]}@example.com")


def _credits(client, h):
    return client.get(f"{API}/me", headers=h).json()["usage"]["credits_remaining"]


def _finish_interview(client, uid):
    """被邀請的人完成一場面試（interviews.service._finish 會呼叫這個；完整流程見 test_referral_paid_after_real_interview）。"""
    async def go():
        async with db.transaction() as conn:
            return await invites.on_interview_completed(conn, uuid.UUID(uid))
    return client.portal.call(go)


def _sql(client, sql, *args):
    async def go():
        async with db.connection() as conn:
            return await conn.execute(sql, *args)
    return client.portal.call(go)


def test_invite_code_gives_both_sides_credits_once(client):
    inviter, iid = _new(client)
    me = client.get(f"{API}/me/invite", headers=inviter).json()
    code = me["code"]
    assert len(code) == 8 and me["link"].endswith(f"/?invite={code}")
    assert client.get(f"{API}/me/invite", headers=inviter).json()["code"] == code       # 同一組
    assert me["invitee_credits"] == 30 and me["inviter_credits"] == 30 and me["monthly_cap"] == 6
    assert me["can_enter_invite_code"] is True

    friend, fid = _new(client)
    r = client.post(f"{API}/me/redeem", headers=friend, json={"code": f"  {code.lower()} "})   # 大小寫、空白都可以
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "referral" and r.json()["credits"] == 0 and r.json()["pending"] is True
    assert "完成第一場面試" in r.json()["message"]
    assert _credits(client, friend) == 40 and _credits(client, inviter) == 40          # 還沒完成面試：雙方都還沒拿
    st = client.get(f"{API}/me/invite", headers=inviter).json()
    assert st["invited"] == 1 and st["pending"] == 1 and st["rewarded_this_month"] == 0
    # 完成第一場面試 → 雙方各 30 點；再完成一場不會重發
    assert _finish_interview(client, fid) == 30
    assert _finish_interview(client, fid) == 0
    assert _credits(client, friend) == 70 and _credits(client, inviter) == 70
    st = client.get(f"{API}/me/invite", headers=inviter).json()
    assert st["invited"] == 1 and st["pending"] == 0 and st["rewarded_this_month"] == 1 and st["earned"] == 30
    f = client.get(f"{API}/me/invite", headers=friend).json()
    assert f["can_enter_invite_code"] is False and f["redeemed"][0]["kind"] == "referral"
    assert f["redeemed"][0]["status"] == "qualified" and f["redeemed"][0]["credits"] == 30

    # 每個帳號只能填一次邀請碼
    other, _ = _new(client)
    oc = client.get(f"{API}/me/invite", headers=other).json()["code"]
    r = client.post(f"{API}/me/redeem", headers=friend, json={"code": oc})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_REFERRED"
    # 不能填自己的、不能互填
    r = client.post(f"{API}/me/redeem", headers=inviter, json={"code": code})
    assert r.status_code == 400
    fc = client.get(f"{API}/me/invite", headers=friend).json()["code"]
    r = client.post(f"{API}/me/redeem", headers=inviter, json={"code": fc})
    assert r.status_code == 400 and r.json()["error"]["details"]["fields"]["code"] == "mutual"
    assert _credits(client, inviter) == 70


def test_inviter_reward_capped_per_month(client):
    inviter, _ = _new(client)
    code = client.get(f"{API}/me/invite", headers=inviter).json()["code"]
    for i in range(7):
        friend, fid = _new(client)
        r = client.post(f"{API}/me/redeem", headers=friend, json={"code": code})
        assert r.status_code == 200
        _finish_interview(client, fid)
        assert _credits(client, friend) == 70                              # 被邀請的人一定拿到
    st = client.get(f"{API}/me/invite", headers=inviter).json()
    assert st["invited"] == 7 and st["rewarded_this_month"] == 6
    assert _credits(client, inviter) == 40 + 6 * 30


def test_invite_code_window(client):
    inviter, _ = _new(client)
    code = client.get(f"{API}/me/invite", headers=inviter).json()["code"]
    late, lid = _new(client)
    _sql(client, "UPDATE users SET created_at = now() - interval '91 days' WHERE id = $1", uuid.UUID(lid))
    assert client.get(f"{API}/me/invite", headers=late).json()["can_enter_invite_code"] is False
    r = client.post(f"{API}/me/redeem", headers=late, json={"code": code})
    assert r.status_code == 410 and r.json()["error"]["code"] == "REDEEM_WINDOW_PASSED"
    r = client.post(f"{API}/me/redeem", headers=late, json={"code": "NOPE-NOPE"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "CODE_NOT_FOUND"


def test_promo_codes(client, console):
    _, _, admin = console
    user, _ = _new(client)
    code = f"FRIENDS{uuid.uuid4().hex[:6].upper()}"
    assert client.post(f"{API}/admin/promo-codes", headers=user, json={"code": code, "credits": 100}).status_code == 404
    assert client.post(f"{API}/admin/promo-codes", headers=admin, json={"code": "有中文", "credits": 100}).status_code == 400
    r = client.post(f"{API}/admin/promo-codes", headers=admin, json={"code": code.lower(), "credits": 100, "max_uses": 2, "note": "親友"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["code"] == code and p["used_count"] == 0
    assert client.post(f"{API}/admin/promo-codes", headers=admin, json={"code": code, "credits": 5}).status_code == 409

    a, _ = _new(client)
    b, _ = _new(client)
    c, _ = _new(client)
    r = client.post(f"{API}/me/redeem", headers=a, json={"code": code})
    assert r.status_code == 200 and r.json() == {"kind": "promo", "credits": 100, "pending": False,
                                                 "message": "兌換成功，已加入 100 點（一年內有效）"}
    assert _credits(client, a) == 140
    r = client.post(f"{API}/me/redeem", headers=a, json={"code": code})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_REDEEMED"
    assert client.post(f"{API}/me/redeem", headers=b, json={"code": code}).status_code == 200
    r = client.post(f"{API}/me/redeem", headers=c, json={"code": code})                   # 2 次用完
    assert r.status_code == 410 and r.json()["error"]["code"] == "CODE_USED_UP"
    # 活動碼不影響填邀請碼
    inv, _ = _new(client)
    icode = client.get(f"{API}/me/invite", headers=inv).json()["code"]
    assert client.post(f"{API}/me/redeem", headers=a, json={"code": icode}).status_code == 200

    # 調高次數 → c 可以兌換；停用 → 不行；有到期日
    r = client.patch(f"{API}/admin/promo-codes/{p['id']}", headers=admin, json={"max_uses": None})
    assert r.status_code == 200 and r.json()["max_uses"] is None
    client.patch(f"{API}/admin/promo-codes/{p['id']}", headers=admin, json={"is_active": False})
    r = client.post(f"{API}/me/redeem", headers=c, json={"code": code})
    assert r.status_code == 410 and r.json()["error"]["code"] == "CODE_EXPIRED"
    client.patch(f"{API}/admin/promo-codes/{p['id']}", headers=admin, json={"is_active": True, "expires_at": "2020-01-01T00:00:00Z"})
    assert client.post(f"{API}/me/redeem", headers=c, json={"code": code}).status_code == 410
    client.patch(f"{API}/admin/promo-codes/{p['id']}", headers=admin, json={"expires_at": None})
    assert client.post(f"{API}/me/redeem", headers=c, json={"code": code}).status_code == 200

    rs = client.get(f"{API}/admin/promo-codes/{p['id']}/redemptions", headers=admin).json()["items"]
    assert len(rs) == 3 and all(x["credits"] == 100 for x in rs)
    listed = {x["code"]: x for x in client.get(f"{API}/admin/promo-codes", headers=admin).json()["items"]}
    assert listed[code]["used_count"] == 3
    # 點數記成活動碼，一年後過期
    uid = rs[-1]["user_id"]
    g = [x for x in client.get(f"{API}/admin/users/{uid}/usage", headers=admin).json()["grants"] if x["source"] == "promo"]
    assert g and g[0]["note"] == f"活動碼 {code}"


def test_admin_referral_settings(client, console):
    _, _, admin = console
    s = client.get(f"{API}/admin/credit-settings", headers=admin).json()
    assert s["referral_invitee_credits"] == 30 and s["referral_monthly_cap"] == 6 and s["referral_window_days"] == 90
    try:
        r = client.put(f"{API}/admin/credit-settings", headers=admin, json={"referral_invitee_credits": 50, "referral_monthly_cap": 1})
        assert r.status_code == 200 and r.json()["referral_invitee_credits"] == 50 and r.json()["signup_credits"] == 40
        assert client.get(f"{API}/billing/products").json()["free"]["invite_credits"] == 50
        inviter, _ = _new(client)
        code = client.get(f"{API}/me/invite", headers=inviter).json()["code"]
        for _ in range(2):
            f, fid = _new(client)
            client.post(f"{API}/me/redeem", headers=f, json={"code": code})
            _finish_interview(client, fid)
            assert _credits(client, f) == 90
        assert _credits(client, inviter) == 70          # 每月上限改成 1 次
    finally:
        client.put(f"{API}/admin/credit-settings", headers=admin, json={"referral_invitee_credits": 30, "referral_monthly_cap": 6})


@pytest.mark.parametrize("raw", ["", "   "])
def test_empty_code_rejected(client, raw):
    u, _ = _new(client)
    r = client.post(f"{API}/me/redeem", headers=u, json={"code": raw or " "})
    assert r.status_code == 400


def test_referral_paid_after_real_interview(client, monkeypatch):
    """實際跑一場面試（假 AI）：結束時發邀請獎勵；已經完成過面試的人填碼當下就發。"""
    import datetime as dt
    from app.core.config import settings
    from tests.test_live_interview import JD, _drain
    monkeypatch.setattr(settings, "openai_api_key", "")
    since = dt.datetime.now(dt.timezone.utc)
    inviter, _ = _new(client)
    code = client.get(f"{API}/me/invite", headers=inviter).json()["code"]
    friend, _ = _new(client)
    assert client.post(f"{API}/me/redeem", headers=friend, json={"code": code}).json()["pending"] is True
    tid = client.post(f"{API}/targets", headers=friend, json={"raw_text": JD}).json()["id"]
    _drain(client, since)
    sid = client.post(f"{API}/interviews", headers=friend, json={"target_id": tid, "voice_mode": "live", "length_mode": "quick",
                                                                  "recording_consent": True}).json()["session"]["id"]
    _drain(client, since)
    s = client.get(f"{API}/interviews/{sid}", headers=friend).json()
    client.post(f"{API}/interviews/{sid}/start", headers=friend, json={"expected_version": s["state_version"]})
    client.post(f"{API}/interviews/{sid}/live/turns", headers=friend,
                json={"turns": [{"seq": 0, "role": "candidate", "text": "我是小明，做後端四年"}]})
    assert client.post(f"{API}/interviews/{sid}/end", headers=friend, json={"reason": "completed"}).status_code == 200
    assert _credits(client, inviter) == 70
    w = client.get(f"{API}/wallet", headers=friend).json()
    assert w["available"] == 40 - 6 - 10 + 30                  # 職缺 6、Live 沒連上只算基本 10 點、邀請獎勵 30
    # 已經完成過面試的人：填碼當下就發
    other, _ = _new(client)
    ocode = client.get(f"{API}/me/invite", headers=other).json()["code"]
    late, lid = _new(client)
    _sql(client, """INSERT INTO interview_sessions (user_id, target_job_id, job_post_id, question_set_id, length_mode, persona,
                           language, voice_mode, job_snapshot, resume_snapshot, planned_question_count, status, phase, ended_at)
                    SELECT $1, target_job_id, job_post_id, question_set_id, length_mode, persona, language, voice_mode,
                           job_snapshot, resume_snapshot, planned_question_count, 'completed', 'done', now()
                      FROM interview_sessions WHERE id = $2""", uuid.UUID(lid), uuid.UUID(sid))
    r = client.post(f"{API}/me/redeem", headers=late, json={"code": ocode}).json()
    assert r["pending"] is False and r["credits"] == 30 and _credits(client, other) == 70
