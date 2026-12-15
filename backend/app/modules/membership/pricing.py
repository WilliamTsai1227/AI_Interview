"""AI 成本：依模型價格把每次呼叫換算成美元（llm_calls.cost_usd），再換成新台幣（統計與定價參考，不是扣使用者的點數；功能價格見 membership.rates）。

價格來源：Notion「系統設計 / AI 模型」（OpenAI 官方價格，2026-11-23 查詢）。官方調價時兩邊一起改。
找不到的模型一律用最貴的文字模型價格計算（寧可高估成本，不要漏算），並記一筆警告。
"""
import structlog

from app.core.config import settings

log = structlog.get_logger()
M = 1_000_000

# 文字與語音 token：每 1M tokens 的美元價格（輸入、快取輸入、輸出）
TOKEN_PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-luna": (0.10, 0.005, 0.50),       # 2026-12-15 查詢；快取輸入價照同系列 5% 估，待官方價目確認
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
STT_BYTES_PER_SEC = 3000          # 估錄音長度：瀏覽器錄音約 24–32 kbps，用 24 kbps 估（估長一點、寧可高估）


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
