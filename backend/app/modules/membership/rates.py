"""功能價格（點數，2026-12-15 定案）：每個 AI 功能固定價格，開始前就告訴使用者要扣幾點。

點數不再跟著每次 AI 呼叫的實際成本扣（llm_calls 只記成本、做統計與定價參考）。
價格預設寫在這裡，管理後台可以改（app_settings.credit_rates，只存改過的項目）；
扣點當下把價格記在 credit_charges.detail，之後改價不影響已經開始的服務。

Live：開始前先預扣 ceil(live_base + live_per_minute × 長度上限)，結束後依實際通話時間
ceil(live_base + live_per_minute × 秒數 / 60) 結算，不超過預扣的點數，多的退回。
固定面試：完成所有題目扣全額；提前結束依完成的主題目比例扣 ceil(價格 × 完成題數 / 題數)；一題都沒答不扣。
"""
import math

from app.ai.agents.interviewer import LIVE_MINUTES
from app.core import db

# 預設價格。key 是功能代碼（credit_charges.feature 也用這些代碼，面試例外：feature = "interview"）
DEFAULTS: dict[str, float] = {
    "target_create": 6,          # 新增職缺：解析職缺、出題、評分標準、職缺解讀、面試建議
    "target_regenerate": 3,      # 職缺內容改了，依新內容重新出題
    "questions_generate": 2,     # 題庫「請 Ava 再出題」
    "prep_more": 1,              # 面試建議：再多幾題可能被問的問題／準備清單
    "interview_quick": 8,        # 標準面試（逐題作答）3 題
    "interview_standard": 12,    # 5 題
    "interview_deep": 19,        # 8 題
    "live_base": 10,             # Live 對談：開場準備、整理逐字稿、評分、報告
    "live_per_minute": 1.6,      # Live 對談：每分鐘通話
    "career_plan": 15,           # 能力落差分析
    "resume_revision": 8,        # 履歷修改（一次完整流程：健檢、建議、新版履歷、HR 初篩）
    "resume_parse": 1,           # 上傳履歷（讀取與分析）
    "assistant_chat": 1,         # 找職缺助理：每問一次
}

# 「扣點說明」頁籤：使用者看得到的價目表（順序照這裡）
LABELS: list[tuple[str, str, str]] = [
    ("target_create", "新增職缺", "解析職缺內容、出面試題目、職缺解讀與面試建議"),
    ("interview_quick", "標準面試（快速 3 題）", "逐題作答、含評分與報告"),
    ("interview_standard", "標準面試（5 題）", "逐題作答、含評分與報告"),
    ("interview_deep", "標準面試（深入 8 題）", "逐題作答、含評分與報告"),
    ("live", "Live 對談", "開始前先預扣最高點數，結束後依實際通話時間結算，多的退回"),
    ("career_plan", "能力落差分析", "比對履歷、作品集與目標職缺"),
    ("resume_revision", "履歷修改", "一次完整流程：健檢、修改建議、新版履歷、HR 初篩"),
    ("resume_parse", "上傳履歷", "讀取與分析履歷內容"),
    ("target_regenerate", "依新內容重新出題", "職缺內容改了之後重新解析並出題"),
    ("questions_generate", "請 Ava 再出題", "在題庫多出幾題"),
    ("prep_more", "再多幾題建議", "面試建議裡的可能被問問題、準備清單"),
    ("assistant_chat", "找職缺助理", "每問一次"),
]
FREE_ITEMS = ["查看報告、歷史紀錄與題庫", "自己新增題目、編輯題庫", "評分失敗時重新評分", "職缺解讀失敗時重新產生",
              "更換履歷後重新分析面試建議"]

LENGTH_LABEL = {"quick": "快速", "standard": "標準", "deep": "深入"}


async def get(conn: db.Connection) -> dict[str, float]:
    v = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'credit_rates'")
    out = dict(DEFAULTS)
    for k, x in (v or {}).items():
        if k in out and isinstance(x, (int, float)) and x >= 0:
            out[k] = x
    return out


async def put(conn: db.Connection, changes: dict[str, float]) -> dict[str, float]:
    v = dict(await conn.fetchval("SELECT value FROM app_settings WHERE key = 'credit_rates'") or {})
    v.update({k: x for k, x in changes.items() if k in DEFAULTS})
    await conn.execute(
        """INSERT INTO app_settings (key, value) VALUES ('credit_rates', $1)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", v)
    return await get(conn)


def points(r: dict, feature: str) -> int:
    return int(math.ceil(r.get(feature, DEFAULTS.get(feature, 0))))


def live_points(base: float, per_minute: float, seconds: float) -> int:
    return int(math.ceil(base + per_minute * max(0.0, seconds) / 60 - 1e-9))


def interview_price(r: dict, voice_mode: str, length_mode: str) -> dict:
    """這場面試開始時要扣的點數與計價方式（記在 credit_charges.detail）。"""
    if voice_mode == "live":
        minutes = LIVE_MINUTES.get(length_mode, 15)
        return {"points": live_points(r["live_base"], r["live_per_minute"], minutes * 60), "mode": "live", "length": length_mode,
                "minutes": minutes, "base": r["live_base"], "per_minute": r["live_per_minute"]}
    return {"points": points(r, f"interview_{length_mode}"), "mode": "scripted", "length": length_mode}


def interview_final(detail: dict, *, live_seconds: float | None = None, answered: int = 0, planned: int = 0) -> int:
    """結算：Live 依通話秒數；標準面試依完成的主題目比例。不超過開始時扣的點數。"""
    held = int(detail["points"])
    if detail.get("mode") == "live":
        return min(held, live_points(detail["base"], detail["per_minute"], live_seconds or 0))
    if planned <= 0 or answered >= planned:
        return held if answered else 0
    return min(held, int(math.ceil(held * answered / planned)))


def public(r: dict) -> dict:
    """公開的價目表（扣點說明、開始前確認）。"""
    items = []
    for key, name, desc in LABELS:
        if key == "live":
            items.append({"key": "live", "name": name, "desc": desc, "base": r["live_base"], "per_minute": r["live_per_minute"],
                          "options": [{"length": k, "label": LENGTH_LABEL[k], "minutes": m,
                                       "max_points": live_points(r["live_base"], r["live_per_minute"], m * 60)}
                                      for k, m in LIVE_MINUTES.items()]})
        else:
            items.append({"key": key, "name": name, "desc": desc, "points": points(r, key)})
    return {"items": items, "free": FREE_ITEMS}


async def price(conn: db.Connection, feature: str) -> int:
    return points(await get(conn), feature)
