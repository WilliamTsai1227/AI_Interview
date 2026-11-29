"""面試報告 → Notion「面試報告」資料庫的一筆：欄位（properties）＋內容（Notion Markdown）。"""
import datetime as dt
from uuid import UUID
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.errors import AppError
from app.modules.notion import service
from app.modules.reports import service as reports

KEY = "interview_reports"
TZ = ZoneInfo("Asia/Taipei")
PERSONAS = {"warm": "溫和引導", "real": "真實模擬", "tough": "壓力面試"}


def esc(text: str | None) -> str:
    """使用者的回答、模型的評語都是純文字：跳脫 Notion 的標籤，避免被當成 <mention>、<database> 之類的區塊。"""
    return (text or "").replace("\\", "\\\\").replace("<", "\\<").strip()


def _quote(text: str | None) -> str:
    lines = [ln for ln in esc(text).splitlines() if ln.strip()] or ["（沒有內容）"]
    return "\n".join(f"> {ln}" for ln in lines)


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {esc(x)}" for x in items if x)


def _score(st: str, ev: dict | None, group: dict | None = None) -> str:
    if st == "skipped":
        return "已跳過"
    if st != "answered":
        return "未作答"
    if group and group.get("score") is not None:
        return f"{group['score']} 分（整組）"
    if ev and ev["status"] in ("needs_review", "failed"):
        return "需複查"
    return f"{ev['score']} 分" if ev and ev.get("score") is not None else "-"


def _answer(st: str, ans: dict | None, ev: dict | None) -> list[str]:
    if st != "answered":
        return []
    out = ["**你的回答**", _quote(ans["transcript"] if ans else "")]
    if not ev or ev["status"] != "done":
        return out
    if ev["strengths"]:
        out += ["**做得好的地方**", _bullets(ev["strengths"])]
    if ev["improvements"]:
        out += ["**改善建議**", _bullets(ev["improvements"])]
    if ev.get("better_answer"):
        out += [f'<callout icon="💬" color="gray_bg">\n可以這樣說：{esc(ev["better_answer"]).replace(chr(10), " ")}\n</callout>']
    return out


def _local_date(v) -> str:
    v = v if isinstance(v, dt.datetime) else dt.datetime.now(dt.timezone.utc)
    return v.astimezone(TZ).date().isoformat()


def render(r: dict, sid: UUID) -> tuple[dict, str]:
    s, m = r["session"], r["metrics"]
    answered = sum(1 for it in r["items"] if it["status"] == "answered")
    props = {"面試": s["job_label"] or "模擬面試", "公司": s.get("company_name") or "", "總分": r["overall_score"],
             "比上次": r["delta_vs_prev"], "面試官": PERSONAS.get(s["persona"]), "題數": answered,
             "date:日期:start": _local_date(s["ended_at"]), "date:日期:is_datetime": 0,
             "報告連結": f"{settings.base_url.rstrip('/')}/#report/{sid}"}
    props = {k: v for k, v in props.items() if v is not None}

    delta = r["delta_vs_prev"]
    head = f"總分 {r['overall_score'] if r['overall_score'] is not None else '-'} / 100・" + (
        f"比上次 {'+' if delta >= 0 else ''}{delta} 分" if delta is not None else "第一次練習")
    out = [f'<callout icon="🎯" color="gray_bg">\n{head}\n</callout>']
    if r["summary"]:
        out += ["## 總評", esc(r["summary"])]
    if r["focus_areas"]:
        out += ["## 下次練習的重點", _bullets(r["focus_areas"])]
    out += ["## 五個面向", "| 面向 | 看什麼 | 分數 |\n|---|---|---|\n" + "\n".join(
        f"| {d['label']} | {d['hint']} | {d['score'] if d['score'] is not None else '-'} |" for d in r["dimensions"])]
    stats = []
    if m["filler_count"] is not None:
        stats.append(f"贅詞 {m['filler_count']} 次")
    if m["avg_answer_sec"]:
        stats.append(f"平均每題 {m['avg_answer_sec'] // 60}:{m['avg_answer_sec'] % 60:02d}")
    if m["speech_rate"]:
        stats.append(f"語速 {round(m['speech_rate'])} {'詞' if m['speech_rate_unit'] == 'words_per_min' else '字'}/分")
    if stats:
        out += ["## 表現數據", _bullets(stats)]
    out.append("## 逐題回顧")
    for it in r["items"]:
        out += [f"### {it['order_no']}. {esc(it['category'])}・{_score(it['status'], it['evaluation'], it['group'])}",
                f"**題目**：{esc(it['question_text'])}"]
        out += _answer(it["status"], it["answer"], it["evaluation"])
        for f in it["followups"]:
            if f["status"] == "pending" and not f["answer"]:
                continue
            out += [f"#### 追問 {f['followup_no']}・{_score(f['status'], f['evaluation'])}", f"**題目**：{esc(f['question_text'])}"]
            out += _answer(f["status"], f["answer"], f["evaluation"])
    out.append(f"[在 AI Interview 看完整報告與錄音]({props['報告連結']})")
    return props, "\n\n".join(out)


async def export(user_id: UUID, sid: UUID) -> dict:
    r = await reports.detail(user_id, sid)          # 不是自己的報告 → 404
    if r["status"] != "ready":
        raise AppError(409, "STATE_CONFLICT", "報告還在評分，完成後再匯出")
    props, content = render(r, sid)
    return await service.upsert_record(user_id, KEY, sid, properties=props, content=content, icon="🎤")
