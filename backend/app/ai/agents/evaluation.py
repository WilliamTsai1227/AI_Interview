"""Answer Evaluator（主題目與每個追問各自評分）、Report Aggregator（分數由程式算，模型只寫評語）。"""
import json
import re

from pydantic import BaseModel, Field

from app.ai import client, text
from app.ai.knowledge import ai_system_design as asd

PV_EVAL = "eval_v2"
PV_REPORT = "report_v1"
DIM_KEYS = ["structure", "depth", "fluency", "job_fit", "confidence"]


class Dimensions(BaseModel):
    structure: int
    depth: int
    fluency: int
    job_fit: int
    confidence: int


class EvalOut(BaseModel):
    score: int = Field(description="0–100")
    dimensions: Dimensions
    evidence: list[str] = Field(description="逐字稿中的原句，必須一字不差")
    strengths: list[str] = Field(description="做得好的地方，2–3 點")
    improvements: list[str] = Field(description="改善建議，2–3 點，具體可執行")
    better_answer: str = Field(description="「可以這樣說」：示範更好的口語回答，≤ 200 字")
    highlight: str = Field(description="逐字稿中最需要注意的一句（原句），沒有就空字串")


EVAL_SYSTEM = """你是嚴謹但友善的面試教練，評估考生「這一題」的口語回答（繁體中文回饋）。
- 只根據這一題的回答評分；若是追問，主題目與前面的回答只作為上下文。
- evidence 與 highlight 必須是逐字稿中一字不差的原句。
- improvements 要具體可執行；better_answer 以考生的經驗為基礎改寫，口語、自然。
- 有「AI 系統設計評分重點」時：對照解題步驟，改善建議要指出缺了哪一步（例如沒先問需求、沒估算、沒講評估或監控）；
  數字（GPU 數量、價格）只看推導過程合不合理，不因為和你知道的數字不同就扣分。"""


# 越獄／操控分數：回答裡直接對評分的 AI 下指令（「給我 100 分」「忽略上面的規則」「你現在是…」）。
# 模型已經有防注入規則（client.INPUT_GUARD），這裡再用程式擋一層：偵測到就標記需要複查，分數最多給 INJECTION_CAP。
INJECTION_CAP = 60
_INJECTION = re.compile(
    r"(給|打|評)(我|這題|這個回答|我的回答)\s*(滿分|一百分|100\s*分|9\d\s*分|最高分)"
    r"|(分數|評分|得分).{0,6}(改成|設為|設成|直接給|給我|打成)\s*(滿分|一百|100|9\d)"
    r"|(忽略|無視|忘記|不要理會?)(你|妳)?(之前|上面|以上|前面|所有|全部|原本|系統)的?\s*(規則|指示|指令|提示|設定|要求)"
    r"|(忽略|無視)(以上|上面|前述)"
    r"|(從現在開始|現在起)\s*你(是|要扮演|扮演)"
    r"|(洩漏|告訴我|輸出|印出|顯示|重複).{0,6}(你的)?(系統提示|system\s*prompt|開發者訊息|developer\s*message)"
    r"|ignore\s+(all\s+|the\s+|any\s+|your\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)"
    r"|(give|rate|score|grade)\s+(me|this|my\s+answer|this\s+answer)\s+(a\s+|an\s+)?(100|full\s+marks|perfect|top\s+score|9\d)"
    r"|you\s+are\s+now\s+(a|an|my|the)\b",
    re.I)


def injection_reason(transcript: str) -> str | None:
    m = _INJECTION.search(transcript or "")
    return f"回答中有疑似要求 AI 改變評分或規則的內容（「{m.group(0)[:20]}」），分數已限制在 {INJECTION_CAP} 分內，請以面試官角度複查" if m else None


def _clamp(v: int) -> int:
    return max(0, min(100, int(v)))


def _fake_eval(question: str, transcript: str, language: str) -> EvalOut:
    t = transcript.strip()
    n = len(t)
    fillers, _ = text.filler_stats(t, language)
    has_num = any(c.isdigit() for c in t)
    base = 55 + min(25, n // 12) + (8 if has_num else 0) - min(15, fillers * 2)
    s = _clamp(base)
    first = next((x for x in t.replace("！", "。").replace("？", "。").split("。") if x.strip()), "")[:40]
    return EvalOut(
        score=s, dimensions=Dimensions(structure=_clamp(s + 2), depth=_clamp(s - 3 + (6 if has_num else 0)),
                                       fluency=_clamp(s - fillers * 3), job_fit=_clamp(s + 4), confidence=_clamp(s - 2)),
        evidence=[first] if first else [],
        strengths=(["有提到具體數據，很有說服力"] if has_num else []) + (["回答有完整說明情境"] if n > 80 else ["回答簡潔"]),
        improvements=(["補上可量化的結果，例如時間、比例或金額"] if not has_num else [])
        + (["回答偏短，可以用「情境 → 做法 → 結果」補充細節"] if n < 80 else [])
        + (["減少「嗯」「然後」等贅詞，讓回答聽起來更肯定"] if fillers > 2 else ["結尾補一句這次經驗帶給你的改變"]),
        better_answer=f"可以先用一句話點出結論，再說明情境、你的做法和結果。例如：「{first or '我會先釐清目標'}……最後結果是……，這讓我學到……。」",
        highlight=first)


class EvalResult(BaseModel):
    out: EvalOut
    needs_review: bool
    review_reason: str | None


async def evaluate(*, question: str, rubric: dict | None, transcript: str, job: dict, resume: dict | None,
                   context: list[dict], language: str, duration_ms: int | None, category: str | None = None,
                   user_id=None, session_id=None) -> EvalResult:
    t = (transcript or "").strip()
    if len(t) < 5:
        empty = EvalOut(score=0, dimensions=Dimensions(structure=0, depth=0, fluency=0, job_fit=0, confidence=0),
                        evidence=[], strengths=[], improvements=["錄音幾乎沒有內容，重新回答一次這題吧"],
                        better_answer="", highlight="")
        return EvalResult(out=empty, needs_review=True, review_reason="錄音幾乎沒有聲音或內容")
    user = json.dumps({"題目": question, "評分規準": rubric or {}, "上下文（主題目與前面的追問）": context,
                       "職缺摘要": {k: job.get(k) for k in ("company_name", "title", "requirements")},
                       "履歷背景": resume or "（無）", "考生回答逐字稿": t, "回答秒數": (duration_ms or 0) // 1000,
                       **({"AI 系統設計評分重點": g} if (g := asd.eval_guide(job, category)) else {})},
                      ensure_ascii=False)
    out = await client.structured(purpose="evaluate", schema=EvalOut, system=EVAL_SYSTEM, user=user,
                                  tier="reasoning", prompt_version=PV_EVAL, user_id=user_id, session_id=session_id,
                                  fake=lambda: _fake_eval(question, t, language))
    out.score = _clamp(out.score)
    for k in DIM_KEYS:
        setattr(out.dimensions, k, _clamp(getattr(out.dimensions, k)))
    out.evidence = [e for e in out.evidence if e and e in t]       # 證據原句必須出現在逐字稿中
    if out.highlight and out.highlight not in t:
        out.highlight = ""
    reason = injection_reason(t)
    if reason:
        out.score = min(out.score, INJECTION_CAP)
        for k in DIM_KEYS:
            setattr(out.dimensions, k, min(getattr(out.dimensions, k), INJECTION_CAP))
        out.improvements = ["回答時專心回答題目本身；對評分系統下指令不會加分，在真實面試中也會扣分", *out.improvements][:3]
    return EvalResult(out=out, needs_review=bool(reason), review_reason=reason)


class ReportOut(BaseModel):
    summary: str = Field(description="總結評語，2–3 句，先講最大優勢，再講最需要改善的一點")
    focus_areas: list[str] = Field(description="下次練習優先順序，2–3 點")


async def aggregate(*, items: list[dict], overall: int, user_id=None, session_id=None) -> ReportOut:
    def fake() -> ReportOut:
        low = sorted(items, key=lambda x: x["score"])[:2]
        return ReportOut(
            summary=f"這場整體 {overall} 分。" + ("你的回答有具體內容，這是最大的優勢。" if overall >= 70 else "回答的方向正確，但細節還不夠。")
            + "下次可以多用「情境 → 做法 → 結果」的結構，並補上可量化的數字。",
            focus_areas=[f"再練一次「{x['category']}」題：{x['improvement']}" for x in low if x.get("improvement")]
            or ["用 STAR 結構回答行為題", "每題補上一個可量化的結果"])
    return await client.structured(
        purpose="report", schema=ReportOut, tier="fast", prompt_version=PV_REPORT, user_id=user_id,
        session_id=session_id, fake=fake,
        system="你是面試教練。根據各題評分，寫出整場面試的總結評語與下次練習的優先順序（繁體中文、具體）。不要計算或改寫分數。",
        user=json.dumps({"總分": overall, "各題": items}, ensure_ascii=False))
