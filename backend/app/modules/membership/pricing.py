"""AI 成本：依模型價格把每次呼叫換算成美元（llm_calls.cost_usd），再換成點數（1 點 = NT$1）。

價格來源：Notion「系統設計 / AI 模型」（OpenAI 官方價格，2026-11-23 查詢）。官方調價時兩邊一起改。
找不到的模型一律用最貴的文字模型價格計算（寧可多扣，不要漏算），並記一筆警告。
"""
import structlog

from app.core.config import settings

log = structlog.get_logger()
M = 1_000_000

# 文字與語音 token：每 1M tokens 的美元價格（輸入、快取輸入、輸出）
TOKEN_PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "text-embedding-3-small": (0.02, 0.02, 0.0),
    # 念題目：輸入是文字（$0.60），輸出幾乎都是聲音，用音訊輸出價格算（$20）
    "gpt-realtime-2.1-mini": (0.60, 0.06, 20.00),
    "gpt-realtime-2.1": (4.00, 0.40, 64.00),
}
# 按分鐘計費：語音轉文字（官方標示估計價格）、GPT-Live（說話中 $0.05、待機 $0.02，一律用說話中的價格）
MINUTE_PRICES: dict[str, float] = {
    "gpt-transcribe": 0.0045,
    "gpt-live-1.1": 0.05,
}
FALLBACK = TOKEN_PRICES["gpt-6.2-sol"]
STT_BYTES_PER_SEC = 3000          # 估錄音長度：瀏覽器錄音約 24–32 kbps，用 24 kbps 估（估長一點、寧可多扣）


def cost_usd(model: str, *, input_tokens: int | None = None, output_tokens: int | None = None,
             cached_tokens: int | None = None, audio_seconds: float | None = None) -> float:
    if model in ("fake", "simli"):        # 開發模式的假資料不花錢；擬真人像另外計價（未確認），目前不扣點
        return 0.0
    if model in MINUTE_PRICES:
        return (audio_seconds or 0) / 60 * MINUTE_PRICES[model]
    p = TOKEN_PRICES.get(model)
    if p is None:
        log.warning("unknown_model_price", model=model)
        p = FALLBACK
    inp, cached, out = input_tokens or 0, min(cached_tokens or 0, input_tokens or 0), output_tokens or 0
    return ((inp - cached) * p[0] + cached * p[1] + out * p[2]) / M


def credits(usd: float) -> float:
    return usd * settings.twd_per_usd


def stt_seconds(audio_bytes: int) -> float:
    return audio_bytes / STT_BYTES_PER_SEC


# ---------- 開始前的預估（點數不夠就不讓開始，避免做到一半） ----------
# 依 Notion「AI 功能成本」的典型用量估算；之後可以用 llm_calls 的實際平均值校正。
SCRIPTED_ESTIMATE = {"quick": 8, "standard": 12, "deep": 19}
LIVE_ANALYSIS = 10                # Live 面試除了通話費，還有開場準備、即時回饋、分段整理、評分、報告
CAREER_ESTIMATE = 15              # 能力落差分析（含讀 GitHub repo），只用來說明點數夠做幾次


def live_credits_per_min() -> float:
    return credits(MINUTE_PRICES.get(settings.live_model, 0.05))


def interview_estimate(voice_mode: str, length_mode: str, live_minutes: int) -> float:
    if voice_mode == "live":
        return round(live_minutes * live_credits_per_min() + LIVE_ANALYSIS, 1)
    return SCRIPTED_ESTIMATE.get(length_mode, 12)


def pack_estimate(credits: float, live_max_minutes: int | None = None) -> dict:
    """點數說明用：這些點數大約夠幾場標準面試、幾場 Live、幾次能力落差分析（依上面的預估，無條件捨去）。
    Live 用標準 15 分鐘；有長度上限（免費會員）就用上限內最接近標準的長度。"""
    from app.ai.agents.interviewer import LIVE_MINUTES
    out = {"interviews": int(credits // SCRIPTED_ESTIMATE["standard"]), "career": int(credits // CAREER_ESTIMATE),
           "live": 0, "live_minutes": None}
    if live_max_minutes != 0:
        fits = [(m, k) for k, m in LIVE_MINUTES.items() if live_max_minutes is None or m <= live_max_minutes]
        if fits:
            minutes, mode = min(fits, key=lambda x: abs(x[0] - LIVE_MINUTES["standard"]))
            out["live"] = int(credits // interview_estimate("live", mode, minutes))
            out["live_minutes"] = minutes
    return out
