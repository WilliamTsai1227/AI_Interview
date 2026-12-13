"""刪 S3 物件，並確認每個檔案都真的刪掉了。

用法：在刪資料的同一個交易裡 enqueue(conn, keys)，交易提交後 await flush(keys)。
- 交易沒成功 → 待刪紀錄跟著回滾，檔案不會被誤刪。
- 交易成功但刪檔失敗（S3 連不上、某幾個檔案刪不掉）→ 紀錄留在 storage_purges，worker 定期重試（run_due）。
- 只有 S3 回報刪成功的 key 才會移除紀錄；重試次數過多會記 error log 供告警。
S3 刪除不存在的物件也算成功，所以重複刪是安全的。
"""
from collections.abc import Iterable

import structlog
from asyncpg import Connection

from app.core import db, storage

log = structlog.get_logger()
BATCH = 500
ALERT_AFTER = 5          # 失敗幾次後改記 error（告警）
LEASE = "10 minutes"     # worker 拿走一批後，這段時間內其他 worker 不會再拿


def _clean(keys: Iterable[str | None]) -> list[str]:
    return list(dict.fromkeys(k for k in keys if k))


async def enqueue(conn: Connection, keys: Iterable[str | None]) -> list[str]:
    """在呼叫端的交易裡記下要刪的 key，回傳整理過（去空值、去重）的清單給 flush。"""
    keys = _clean(keys)
    if keys:
        await conn.execute(
            "INSERT INTO storage_purges (key) SELECT unnest($1::text[]) ON CONFLICT (key) DO NOTHING", keys)
    return keys


async def _delete(keys: list[str]) -> dict[str, str]:
    """刪一批，回傳失敗的 {key: 原因}；成功的紀錄移除。"""
    try:
        failed = await storage.delete(*keys) or {}
    except Exception as e:
        failed = dict.fromkeys(keys, repr(e)[:300])
    ok = [k for k in keys if k not in failed]
    if ok:
        async with db.connection() as conn:
            await conn.execute("DELETE FROM storage_purges WHERE key = ANY($1::text[])", ok)
    return failed


async def flush(keys: Iterable[str | None]) -> dict[str, str]:
    """交易提交後立刻刪；失敗的保留紀錄等 worker 重試，不丟例外（使用者的刪除已經成功了）。"""
    keys = _clean(keys)
    failed: dict[str, str] = {}
    for i in range(0, len(keys), BATCH):
        failed |= await _delete(keys[i:i + BATCH])
    if failed:
        log.warning("storage_purge_deferred", failed=len(failed), sample=next(iter(failed.items())))
    return failed


async def later(keys: Iterable[str | None]) -> dict[str, str]:
    """沒有現成交易時（例如清掉寫到一半的新檔）：自己記一筆再刪。"""
    async with db.transaction() as conn:
        keys = await enqueue(conn, keys)
    return await flush(keys)


async def run_due(max_batches: int = 20) -> tuple[int, int]:
    """worker 定期呼叫：重試到期的待刪紀錄。回傳 (刪成功數, 失敗數)。"""
    done = bad = 0
    for _ in range(max_batches):
        async with db.transaction() as conn:
            rows = await conn.fetch(
                f"""UPDATE storage_purges SET attempts = attempts + 1, next_at = now() + interval '{LEASE}'
                     WHERE key IN (SELECT key FROM storage_purges WHERE next_at <= now()
                                    ORDER BY next_at LIMIT $1 FOR UPDATE SKIP LOCKED)
                 RETURNING key, attempts""", BATCH)
        if not rows:
            break
        keys = [r["key"] for r in rows]
        failed = await _delete(keys)
        done += len(keys) - len(failed)
        bad += len(failed)
        if failed:
            attempts = {r["key"]: r["attempts"] for r in rows}
            async with db.connection() as conn:
                # 退避：2、4、8… 分鐘，最多 6 小時
                await conn.executemany(
                    """UPDATE storage_purges SET last_error = $2,
                              next_at = now() + make_interval(mins => LEAST(power(2, LEAST(attempts, 9))::int, 360))
                        WHERE key = $1""", list(failed.items()))
            stuck = {k: e for k, e in failed.items() if attempts.get(k, 0) >= ALERT_AFTER}
            if stuck:
                log.error("storage_purge_stuck", count=len(stuck), sample=next(iter(stuck.items())))
        if len(rows) < BATCH:
            break
    return done, bad
