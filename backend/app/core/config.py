"""所有設定由環境變數提供（.env），模型名稱、上限都不寫死在程式中。"""
from functools import lru_cache
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict


DEV_JWT_SECRET = "dev-secret-change-me"
ADMIN_PASSWORD_MIN = 16      # 管理後台密碼最短長度（對外上線時不到就拒絕啟動）


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: str = "dev"
    base_url: str = "http://localhost:8009"
    frontend_dir: str = "../frontend"

    database_url: str = "postgresql://ai:ai@localhost:5434/ai_interview"
    db_pool_min: int = 2
    db_pool_max: int = 10
    redis_url: str = "redis://localhost:6381/0"
    # worker 收到關閉訊號後，最多等進行中的工作幾秒（0 = 等到該佇列的 job_timeout）。
    # 要比部署平台給的寬限時間短（k3s 的 terminationGracePeriodSeconds、docker compose 的 stop_grace_period）
    worker_drain_seconds: int = 0

    s3_endpoint: str = "http://localhost:9100"
    s3_public_endpoint: str = ""          # 瀏覽器看到的位址；空白時同 s3_endpoint
    s3_region: str = "us-east-1"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "ai-interview"

    jwt_secret: str = DEV_JWT_SECRET
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    cookie_secure: bool = False           # 正式環境（HTTPS）設為 true

    # Google 登入（OAuth 2.0 授權碼＋PKCE）；沒有設定時登入頁不顯示 Google 按鈕
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""         # 空白時 = base_url + /api/v1/auth/google/callback
    # Email＋密碼註冊與登入：正式環境只用 Google 登入（Email 由 Google 驗證過，不需要自己寄驗證信、處理忘記密碼）。
    # 只給本機開發與測試用；對外上線時開著會拒絕啟動。關閉時，之前用密碼登入的工作階段也會失效。
    password_auth_enabled: bool = False

    # 管理後台（/#admin）：三個條件都要符合才能進
    #   1. 帳號 Email 在 ADMIN_GOOGLE_EMAILS（逗號分隔）  2. 這次是用 Google 登入  3. 輸入後台帳號密碼
    # 三個值任一沒設定 → 後台整個關閉
    admin_google_emails: str = ""
    admin_console_username: str = ""
    admin_console_password: str = ""
    admin_console_minutes: int = 30       # 輸入後台密碼後可以用多久（之後要重新輸入）

    # MCP 連接器（spec/features/mcp-connectors.md）：使用者授權自己的 Notion 給 AI 使用
    # 正式環境沒設定 MCP_CONNECTOR_ENC_KEY → 連接器整個關閉；開發環境由 JWT_SECRET 推導金鑰
    mcp_connector_enc_key: str = ""
    notion_mcp_url: str = "https://mcp.notion.com/mcp"

    # OpenAI：沒有金鑰時改用本機假資料（開發用），整個流程仍可走完
    openai_api_key: str = ""
    # gpt-5／gpt-5-mini 2026-12-11 停用；6 系列：sol 日常主力、terra 快速（gpt-5-mini 的官方替代）
    llm_model_reasoning: str = "gpt-6.2-sol"
    llm_model_fast: str = "gpt-6.1-terra"
    # 推理強度（只對支援的推理模型送出；空白＝不送）。6 系列沒有 minimal：sol 最低 low；terra 可用 none（追問要 3 秒內回應）
    llm_effort_reasoning: str = "low"
    llm_effort_fast: str = "none"
    llm_timeout_reasoning: float = 150
    # 個別功能改用別的模型（只限 OpenAI Responses API 的模型），JSON：{"jd_parse": "gpt-6-luna"}；沒列的照 reasoning／fast 分級。
    # 功能代碼見 llm_calls.purpose（jd_parse、resume_parse、rubric、report、prep_more、revision_cards…）
    llm_models: dict[str, str] = {}
    # 個別功能的推理強度，JSON：{"jd_parse": "low"}；沒列的照 reasoning／fast 分級；"" ＝不送（模型預設）
    llm_efforts: dict[str, str] = {}
    llm_timeout_fast: float = 60
    stt_model_fast: str = "gpt-transcribe"     # gpt-4o-*-transcribe 2027-02-26 停用
    stt_model: str = "gpt-transcribe"
    # gpt-realtime-*：用 Realtime 語音模型念稿（比 gpt-4o-mini-tts 自然；後者 2027-01-06 停用），後端編碼成 mp3
    tts_model: str = "gpt-realtime-2.1-mini"
    tts_voice: str = "marin"              # 官方建議最自然的是 marin（女聲）或 cedar（男聲）
    embedding_model: str = "text-embedding-3-small"
    twd_per_usd: float = 32.0             # 點數換算：1 點 = NT$1 的 AI 成本（app/modules/membership/pricing.py）
    # 藍新金流（NewebPay）幕前支付：三個都有值才開放付款。測試環境用 ccore.newebpay.com，正式環境 NEWEBPAY_ENV=production
    newebpay_merchant_id: str = ""
    newebpay_hash_key: str = ""           # 32 字元
    newebpay_hash_iv: str = ""            # 16 字元
    newebpay_env: str = "test"
    newebpay_mpg_version: str = "2.3"     # 官方手冊參數表寫 2.3、範例程式寫 2.0；測試環境先確認
    # 服務條款、隱私權政策、退款政策（/terms、/privacy、/refund）上顯示的經營者名稱與客服 Email；空白時頁面顯示「[待填]」
    legal_operator_name: str = ""
    support_email: str = ""
    realtime_model: str = "gpt-realtime-2.1"
    # Live 即時對談（GPT-Live 全雙工）：後端代理 SDP 交換，API 金鑰不給前端
    live_url: str = "https://api.openai.com/v1/live/sessions"
    live_model: str = "gpt-live-1.1"
    live_voice: str = ""                  # 空白＝GPT-Live 預設聲音；對談中不能換
    # Responses delegation 的後端模型：面試官靠它呼叫 end_interview／mark_topic_done（另計 token 費用）。
    # 空白＝不委派，結束靠時間上限或使用者按「結束面試」
    live_delegate_model: str = "gpt-6.1-terra"
    live_wrap_up_sec: int = 90            # 剩這麼多秒時提醒 Ava 收尾；時間到之後最多超時 30 秒就強制結束
    # 面試官的擬真人像（Simli，依分鐘計費）：後端用金鑰換 5 分鐘有效的 session token 給瀏覽器；空白＝用瀏覽器內的插畫人像
    simli_api_key: str = ""
    simli_face_id: str = "084479bf-de7c-4df0-8d9c-5484193ecd27"   # Simli 預設臉 Mei（華人女性，像 HR）；後台可以換其他臉
    simli_url: str = "https://api.simli.ai"

    # 面試
    answer_max_sec: int = 300
    silence_prompt_sec: int = 12
    heartbeat_sec: int = 15
    followup_timeout_sec: float = 4.0     # 追問判斷約 2.5–3.2 秒（模型實測）；接話短句會蓋過等待時間
    group_weight_main: float = 0.6
    max_live_interviews: int = 200        # 准入控制門檻（§9.4）
    openai_concurrency: int = 32          # 每個模型的同時呼叫上限
    openai_reserved_ratio: float = 0.3    # 保留給面試中呼叫的比例

    # 職涯規劃讀取作品集（GitHub）：沒有 token 時 GitHub API 每個 IP 每小時 60 次，有 token 5000 次
    github_token: str = ""
    portfolio_max_repos: int = 5          # 一次分析最多深入讀幾個 repo
    portfolio_repo_chars: int = 120_000   # 每個 repo 最多讀多少字的設定檔＋原始碼（不含 README）

    # 上傳
    resume_max_count: int = 3             # 每個帳號最多保留幾份履歷（每份解析一次，給出題、評分、職涯規劃共用）
    resume_max_bytes: int = 10 * 1024 * 1024
    audio_max_bytes: int = 15 * 1024 * 1024
    resume_max_pages: int = 10

    # 只給效能測試用：所有壓測使用者都從同一個 IP 發出，次數限制會先擋住測試。只有 ENV=dev 時才有效，正式環境設了也不會關
    rate_limits_enabled: bool = True

    # 功能開關（正式環境第一版先關閉，之後要開把環境變數改成 true 並重啟即可）
    feature_job_search: bool = False      # 職缺搜尋頁；關閉時職缺詳情（職涯規劃、面試建議會用到）照常運作

    @property
    def ai_enabled(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def simli_enabled(self) -> bool:
        return bool(self.simli_api_key)

    @property
    def admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_google_emails.split(",") if e.strip()}

    @property
    def admin_console_enabled(self) -> bool:
        return bool(self.admin_emails and self.admin_console_username and self.admin_console_password)

    @property
    def is_public(self) -> bool:
        """不是開發環境，或 BASE_URL 不是本機：視為對外上線（ENV 預設是 dev，正式環境忘了設也要擋得住）。"""
        host = (urlsplit(self.base_url).hostname or "").lower()
        return not self.is_dev or host not in ("localhost", "127.0.0.1", "::1")

    def security_problems(self) -> list[str]:
        """對外上線時不能用的設定；有任何一項，API 拒絕啟動（app.main.lifespan）。"""
        if not self.is_public:
            return []
        out = []
        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < 32:
            out.append("JWT_SECRET 還是預設值或太短（至少 32 字元）：任何人都能偽造登入")
        if self.base_url.startswith("https://") and not self.cookie_secure:
            out.append("BASE_URL 是 HTTPS 但 COOKIE_SECURE=false：登入 Cookie 可能走明文")
        if self.newebpay_env == "production" and not self.base_url.startswith("https://"):
            out.append("藍新正式環境需要 HTTPS 的 BASE_URL（付款通知會送到這裡）")
        if self.password_auth_enabled:
            out.append("PASSWORD_AUTH_ENABLED=true：正式環境只能用 Google 登入（密碼註冊不驗證 Email，可被用來大量刷免費點數）")
        pw = self.admin_console_password
        if pw and (len(pw) < ADMIN_PASSWORD_MIN or pw == self.admin_console_username):
            out.append(f"ADMIN_CONSOLE_PASSWORD 太短（至少 {ADMIN_PASSWORD_MIN} 字元）或跟帳號相同：可用 openssl rand -base64 24 產生")
        if self.is_dev and self.openai_api_key:
            out.append("ENV=dev 但 BASE_URL 不是本機：正式環境要設 ENV=prod（開發模式會放寬限流與面試次數）")
        return out

    @property
    def payments_enabled(self) -> bool:
        return bool(self.newebpay_merchant_id and len(self.newebpay_hash_key) == 32 and len(self.newebpay_hash_iv) == 16)

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def google_callback(self) -> str:
        return self.google_redirect_uri or f"{self.base_url.rstrip('/')}/api/v1/auth/google/callback"

    @property
    def mcp_connectors_enabled(self) -> bool:
        return bool(self.mcp_connector_enc_key) or self.is_dev

    def mcp_callback(self, provider: str) -> str:
        return f"{self.base_url.rstrip('/')}/api/v1/mcp-connectors/{provider}/callback"

    @property
    def is_dev(self) -> bool:
        return self.env == "dev"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
