"""預設題庫：使用者自己準備、每個職缺都想練的題目。可以套用到職缺（複製進那個職缺的題組），
新增職缺時自動加入（偏好 bank_auto_apply），開始面試時也能選「預設題庫」只練這些題目。"""
from uuid import UUID

from app.core import db
from app.core.errors import bad_request, not_found
from app.modules.questions import service as questions
from app.workers.queue import tx

MAX_ITEMS = 100


def item_out(r) -> dict:
    return {"id": str(r["id"]), "order_no": r["order_no"], "category": r["category"], "text": r["text"]}


async def rows(conn: db.Connection, user_id: UUID) -> list:
    return await conn.fetch("SELECT * FROM user_questions WHERE user_id = $1 ORDER BY order_no, created_at", user_id)


async def auto_apply(conn: db.Connection, user_id: UUID) -> bool:
    return bool(await conn.fetchval("SELECT (preferences->>'bank_auto_apply')::boolean FROM users WHERE id = $1", user_id))


async def list_(user_id: UUID) -> dict:
    async with db.connection() as conn:
        return {"items": [item_out(r) for r in await rows(conn, user_id)], "auto_apply": await auto_apply(conn, user_id)}


async def _renumber(conn: db.Connection, user_id: UUID, ids: list[UUID]) -> None:
    for i, iid in enumerate(ids, start=1):
        await conn.execute("UPDATE user_questions SET order_no = $3 WHERE id = $1 AND user_id = $2", iid, user_id, i)


async def add(user_id: UUID, texts: list[str], category: str) -> dict:
    clean = questions.clean_lines(texts)
    async with tx() as conn:
        await conn.execute("SELECT 1 FROM users WHERE id = $1 FOR UPDATE", user_id)     # 同時新增時不會超過上限或撞號
        cur = await rows(conn, user_id)
        seen = {questions.norm(r["text"]) for r in cur}
        new = []
        for t in clean:
            if questions.norm(t) not in seen:
                seen.add(questions.norm(t))
                new.append(t)
        if len(cur) + len(new) > MAX_ITEMS:
            raise bad_request(f"預設題庫最多 {MAX_ITEMS} 題", {"texts": f"≤ {MAX_ITEMS}"})
        for i, t in enumerate(new):
            await conn.execute("INSERT INTO user_questions (user_id, order_no, category, text) VALUES ($1, $2, $3, $4)",
                               user_id, len(cur) + i + 1, (category or "自訂")[:20], t)
        return {"added": len(new), "skipped": len(clean) - len(new), "items": [item_out(r) for r in await rows(conn, user_id)]}


async def _owned(conn: db.Connection, user_id: UUID, item_id: UUID):
    r = await conn.fetchrow("SELECT * FROM user_questions WHERE id = $1 AND user_id = $2", item_id, user_id)
    if not r:
        raise not_found("找不到這一題")
    return r


async def patch(user_id: UUID, item_id: UUID, text: str | None, category: str | None) -> dict:
    async with tx() as conn:
        await _owned(conn, user_id, item_id)
        if text is not None:
            t = " ".join(text.split())
            if not t:
                raise bad_request("題目內容不能是空的", {"text": "required"})
            dup = await conn.fetchval(
                "SELECT 1 FROM user_questions WHERE user_id = $1 AND id <> $2 AND lower(regexp_replace(text, '\\s+', ' ', 'g')) = $3",
                user_id, item_id, questions.norm(t))
            if dup:
                raise bad_request("預設題庫裡已經有這一題了", {"text": "duplicate"})
            await conn.execute("UPDATE user_questions SET text = $2 WHERE id = $1", item_id, t[:500])
        if category:
            await conn.execute("UPDATE user_questions SET category = $2 WHERE id = $1", item_id, category[:20])
        return item_out(await _owned(conn, user_id, item_id))


async def delete(user_id: UUID, item_id: UUID) -> None:
    async with tx() as conn:
        await _owned(conn, user_id, item_id)
        await conn.execute("DELETE FROM user_questions WHERE id = $1", item_id)
        await _renumber(conn, user_id, [r["id"] for r in await rows(conn, user_id)])


async def reorder(user_id: UUID, item_ids: list[UUID]) -> dict:
    async with tx() as conn:
        cur = {r["id"] for r in await rows(conn, user_id)}
        if set(item_ids) != cur or len(item_ids) != len(cur):
            raise bad_request("排序要包含預設題庫的全部題目")
        await _renumber(conn, user_id, item_ids)
        return {"items": [item_out(r) for r in await rows(conn, user_id)]}


async def set_auto_apply(user_id: UUID, on: bool) -> dict:
    async with db.connection() as conn:
        await conn.execute(
            "UPDATE users SET preferences = COALESCE(preferences, '{}'::jsonb) || jsonb_build_object('bank_auto_apply', $2::boolean) WHERE id = $1",
            user_id, on)
    return {"auto_apply": on}


async def copy_into(conn: db.Connection, user_id: UUID, set_id: UUID) -> list[UUID]:
    """把預設題庫複製進一個職缺的題組（已經有的題目跳過）。要在交易裡呼叫。"""
    bank = await rows(conn, user_id)
    return await questions.add_user_items(conn, set_id, [(r["text"], r["category"]) for r in bank]) if bank else []


async def apply(user_id: UUID, target_ids: list[UUID] | None) -> dict:
    """套用到指定職缺；target_ids 是 None 時套用到全部進行中的職缺。"""
    async with tx() as conn:
        if not await rows(conn, user_id):
            raise bad_request("預設題庫還沒有題目", {"items": "empty"})
        sets = await conn.fetch(
            """SELECT qs.id, t.id AS target_id FROM question_sets qs JOIN target_jobs t ON t.id = qs.target_job_id
                WHERE t.user_id = $1 AND t.status = 'active' AND ($2::uuid[] IS NULL OR t.id = ANY($2::uuid[]))""",
            user_id, target_ids)
        if target_ids is not None and len(sets) != len(set(target_ids)):
            raise not_found("找不到這個目標職缺")
        added = 0
        for s in sets:
            added += len(await copy_into(conn, user_id, s["id"]))
    return {"added": added, "targets": len(sets)}
