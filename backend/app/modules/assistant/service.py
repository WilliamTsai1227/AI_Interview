"""懸浮助理（spec/features/assistant.md）：一次對話回合＝模型回覆＋這回合查到的職缺卡片。對話紀錄只存在瀏覽器。"""
from uuid import UUID

from app.ai import client as ai
from app.ai.agents import assistant as agent
from app.core import db, redis
from app.modules.membership import rates, wallet
from app.modules.jobs import service as jobs
from app.modules.targets import service as targets

CARDS = 6


def _brief_job(j: dict) -> dict:
    """給模型看的職缺摘要：只放挑職缺需要的欄位，省 token。"""
    return {"title": j["title"], "company": j["company_name"], "city": j["city"], "work_mode": j["work_mode"],
            "salary": j["salary_text"], "foreign": j["is_foreign"], "match_score": j.get("match_score"),
            "tags": j["tags"][:5], "in_my_targets": bool(j.get("target_id"))}


def _fake_args(text: str) -> dict:
    """開發模式（沒有 OpenAI 金鑰）：從訊息裡挑出類別和篩選條件，流程照樣走完。"""
    words = {"後端": "backend", "backend": "backend", "前端": "frontend", "frontend": "frontend", "全端": "fullstack",
             "資料": "data", "data": "data", "ai": "ml", "機器學習": "ml", "設計": "design", "產品": "pm", "pm": "pm",
             "devops": "devops", "sre": "devops", "測試": "qa", "qa": "qa", "app": "mobile", "行動": "mobile"}
    t = text.lower()
    cat = next((v for k, v in words.items() if k in t), "")
    filters = [f for f, k in (("foreign", "外商"), ("remote", "遠端"), ("hybrid", "混合")) if k in t]
    return {"keyword": "", "category": cat, "filters": filters}


async def chat(user_id: UUID, messages: list[dict]) -> dict:
    await redis.rate_limit("assistant_chat", str(user_id))
    found: dict = {"jobs": None, "targets": None}

    async def run_tool(name: str, args: dict) -> dict:
        if name == "search_jobs":
            cat = args.get("category") or None
            r = await jobs.search(user_id, q=(args.get("keyword") or "").strip() or None, city=None,
                                  category=cat if cat in agent.CATEGORIES else None, seniority=None,
                                  filters=[f for f in args.get("filters") or [] if f in agent.FILTERS],
                                  sort="match", limit=CARDS, offset=0)
            found["jobs"] = r["items"]
            return {"total": r["total"], "shown": [_brief_job(j) for j in r["items"]]}
        if name == "my_targets":
            ts = (await targets.list_(user_id))[:CARDS]
            found["targets"] = ts
            return {"targets": [{"title": t["job"]["title"], "company": t["job"]["company_name"]} for t in ts]}
        return {"error": f"沒有這個工具：{name}"}

    async def fake() -> str:
        last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if any(k in last for k in ("面試", "練習")):
            await run_tool("my_targets", {})
            if found["targets"]:
                return "這些是你正在準備的職缺，按「開始面試」就能開始練習。"
        r = await run_tool("search_jobs", _fake_args(last))
        return f"幫你找到 {r['total']} 個職缺，先看看這幾個。" if r["total"] else "目前沒有符合的職缺，換個條件試試看。"

    async with db.transaction() as conn:
        cid = await wallet.hold(conn, user_id, "assistant_chat", await rates.price(conn, "assistant_chat"))
    try:
        reply = await ai.tool_chat(purpose="assistant", system=agent.SYSTEM, messages=messages, tools=agent.TOOLS,
                                   run_tool=run_tool, fake=fake, prompt_version=agent.PV, user_id=user_id)
    except Exception:
        async with db.transaction() as conn:
            await wallet.refund(conn, cid, "回覆失敗，全數退回")
        raise
    return {"reply": reply or "我剛剛沒有整理好回覆，可以再說一次嗎？", "jobs": found["jobs"], "targets": found["targets"]}
