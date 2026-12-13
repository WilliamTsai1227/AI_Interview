"""刪檔確認：刪資料的交易裡記下待刪檔案，S3 刪失敗（整批或部分）時保留紀錄由 worker 重試，刪成功才結案。"""
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core import db, purge, storage
from tests.conftest import API, register


class FakeS3:
    """模擬 DeleteObjects：fail 裡的 key 回報逐檔錯誤；down=True 時整批呼叫丟例外。"""
    def __init__(self):
        self.deleted: list[str] = []
        self.fail: set[str] = set()
        self.down = False

    async def delete(self, *keys):
        if self.down:
            raise ConnectionError("s3 unreachable")
        self.deleted += [k for k in keys if k not in self.fail]
        return {k: "AccessDenied: denied" for k in keys if k in self.fail}


@pytest.fixture()
def s3(monkeypatch):
    f = FakeS3()
    monkeypatch.setattr(storage, "delete", f.delete)
    return f


def _q(client, sql: str, *args):
    async def run():
        async with db.connection() as conn:
            return await conn.fetch(sql, *args)
    return client.portal.call(run)


def _pending(client, keys: list[str]) -> dict[str, dict]:
    return {r["key"]: dict(r) for r in _q(client, "SELECT * FROM storage_purges WHERE key = ANY($1::text[])", keys)}


def _make_due(client, keys: list[str]) -> None:
    _q(client, "UPDATE storage_purges SET next_at = now() - interval '1 second' WHERE key = ANY($1::text[])", keys)


def _seed_files(client, uid: str) -> list[str]:
    """直接寫一份履歷與一張上傳單（不經 S3），回傳它們的物件 key。"""
    resume_key, ticket_key = f"users/{uid}/resumes/{uuid.uuid4()}.pdf", f"users/{uid}/uploads/{uuid.uuid4()}"
    _q(client, """INSERT INTO resumes (user_id, filename, mime_type, size_bytes, file_key, sha256, is_primary)
                  VALUES ($1, 'cv.pdf', 'application/pdf', 10, $2, 'x', true)""", uuid.UUID(uid), resume_key)
    _q(client, """INSERT INTO upload_tickets (id, user_id, purpose, object_key, content_type, max_bytes, expires_at)
                  VALUES ($1, $2, 'resume', $3, 'application/pdf', 100, now() + interval '1 hour')""",
       uuid.uuid4(), uuid.UUID(uid), ticket_key)
    return [resume_key, ticket_key]


def test_account_delete_keeps_failed_keys_until_retry_succeeds(client, s3):
    user, uid = register(client, f"purge-{uuid.uuid4().hex[:8]}@example.com")
    resume_key, ticket_key = keys = _seed_files(client, uid)
    s3.fail = {resume_key}

    r = client.request("DELETE", f"{API}/me", headers=user, json={"password": "Passw0rd!x"})
    assert r.status_code == 202, r.text
    assert ticket_key in s3.deleted
    pending = _pending(client, keys)
    assert set(pending) == {resume_key}                  # 部分失敗：只有失敗的檔案留著待刪

    # worker 重試仍失敗：次數 +1、記錄原因、延後下次重試
    _make_due(client, keys)
    client.portal.call(purge.run_due)
    row = _pending(client, keys)[resume_key]
    assert row["attempts"] == 1 and "AccessDenied" in row["last_error"]
    assert _q(client, "SELECT next_at > now() AS later FROM storage_purges WHERE key = $1", resume_key)[0]["later"]

    # S3 恢復後重試成功才結案
    s3.fail = set()
    _make_due(client, keys)
    client.portal.call(purge.run_due)
    assert _pending(client, keys) == {}
    assert resume_key in s3.deleted


def test_s3_down_during_delete_keeps_every_key(client, s3):
    user, uid = register(client, f"purge-{uuid.uuid4().hex[:8]}@example.com")
    keys = _seed_files(client, uid)
    s3.down = True

    r = client.request("DELETE", f"{API}/me", headers=user, json={"password": "Passw0rd!x"})
    assert r.status_code == 202, r.text                  # 帳號照樣刪掉，檔案改由 worker 補刪
    assert _q(client, "SELECT count(*) AS n FROM users WHERE id = $1", uuid.UUID(uid))[0]["n"] == 0
    assert set(_pending(client, keys)) == set(keys)

    s3.down = False
    _make_due(client, keys)
    client.portal.call(purge.run_due)
    assert _pending(client, keys) == {}


def test_rolled_back_delete_leaves_nothing_to_purge(client, s3):
    key = f"tests/{uuid.uuid4()}"

    async def fail_midway():
        async with db.transaction() as conn:
            await purge.enqueue(conn, [key])
            raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        client.portal.call(fail_midway)
    assert _pending(client, [key]) == {}
    assert key not in s3.deleted


def test_presigned_put_signs_content_length():
    url = storage.presign_put("users/x/uploads/y", "application/pdf", 1234)
    signed = parse_qs(urlsplit(url).query)["X-Amz-SignedHeaders"][0].split(";")
    assert "content-length" in signed and "content-type" in signed
