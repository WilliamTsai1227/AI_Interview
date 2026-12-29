# AI Interview — API 規格書

> 版本：v0.4・後端：FastAPI・Base URL：`/api/v1`
> 相關文件：[architecture.md](architecture.md)・[postgresql.md](postgresql.md)・[flows.md](flows.md)・[AI Interview.html](AI%20Interview.html)（UI 原型）
> FastAPI 會自動產生 OpenAPI（`/api/v1/docs`），本文件是**設計依據**；實作後以程式產生的 OpenAPI 為準，兩者不一致時更新本文件。

**v0.4 變更**：
- **追問規則**：每道題目設定 `none`／`fixed`／`planned`／`adaptive`；追問次數由程式計數，AI 只負責寫內容；報告每道主題目有「整組分數」，主題目與每個追問各自評分與建議。
- **直接上傳**：履歷與回答錄音改為「取得上傳網址 → 直接上傳到物件儲存 → 通知 API」，不經過 API 傳檔案（§5.1）。
- **職缺搜尋資料管線**：職缺帶 `source_url`（原始職缺頁）、分類、審核狀態；新增管理後台的審核端點（§13）。
- **高併發**：新增 `503 SERVICE_BUSY`（新面試進場排隊）；OpenAI 用量控管見 [architecture.md §9.4](architecture.md)。

**v0.3 變更**：即時語音改為「串接式（`scripted`，MVP）＋ Realtime API（`realtime`，P3）」，不再使用 GPT‑Live；`live/connect` 改為 `realtime/connect`，`complete` 回應帶接話與追問的語音資訊，見 [architecture.md §6](architecture.md)。

**v0.2 主要變更**（對齊 ChatGPT 風格的 UI 原型與 UX 檢查）：

- 以「**目標職缺**」（`/targets`）為練習單位：加入時自動解析職缺、出第一組題目、產生面試建議；題組、面試建議都掛在目標職缺下（一個目標職缺一個題組）。
- 面試可**暫停**、**重錄**、離開後 **24 小時內繼續**；斷線不再直接作廢。
- `POST /interviews` 只需要 `target_id` 與三個選項，題數不足自動補題，不再回 `QUESTION_SET_TOO_SMALL`。
- 移除 Dashboard、收藏、技能／經歷／大頭貼等手動填寫的個人檔案端點；個人資料以履歷為準。

---

## 1. 通用約定

### 1.1 格式

- JSON，欄位一律 `snake_case`；時間為 ISO 8601 UTC（`2026-10-06T06:32:00Z`）。
- ID 為 UUID 字串。
- 上傳檔案用 `multipart/form-data`。
- 列舉值用英文代碼，顯示文字由前端對照：

| 欄位 | 值 | 顯示 |
|---|---|---|
| `length_mode` | `quick` / `standard` / `deep` | 快速 3 題 / 標準 5 題 / 深入 8 題 |
| `persona` | `warm` / `real` / `tough` | 溫和引導 / 真實模擬 / 壓力面試 |
| `language` | `zh` / `en` / `mixed` | 中文 / 英文 / 中英混合 |
| `difficulty` | `basic` / `medium` / `advanced` | 基礎 / 中等 / 進階 |
| `voice_mode` | `scripted` / `realtime` / `live` | 新面試頁的「方式」：依題目（`scripted`，Realtime 可用時由後端升級為 `realtime`）／ Live 對談（`live`） |

### 1.2 認證

- 登入成功後：
  - `access_token`（JWT，15 分鐘）放在回應 body，前端存在記憶體，請求時帶 `Authorization: Bearer <token>`。
  - `refresh_token` 放在 `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth` Cookie，有效 30 天，每次使用都輪替。
- Access token 過期回 `401 TOKEN_EXPIRED`，前端 `api.js` 自動呼叫 `/auth/refresh` 後重送一次，使用者不會看到登出。
- 除 `/auth/*` 外，所有端點都需要登入。所有資源都以目前使用者為範圍；存取別人的資源回 `404`（不洩漏存在與否）。

### 1.3 錯誤格式

```json
{
  "error": {
    "code": "STATE_CONFLICT",
    "message": "面試狀態已變更，請重新取得目前狀態",
    "details": { "current_version": 12 },
    "request_id": "req_01J9…"
  }
}
```

`message` 是可以直接顯示給使用者的中文句子；前端不要顯示 `code` 或 `request_id`（`request_id` 放在「回報問題」裡）。

| HTTP | code | 說明 | 前端該怎麼做 |
|---|---|---|---|
| 400 | `VALIDATION_ERROR` | 欄位驗證失敗，`details.fields` 列出欄位 | 在欄位旁顯示訊息 |
| 401 | `UNAUTHENTICATED` / `TOKEN_EXPIRED` | 未登入 / token 過期 | 自動 refresh；失敗才導向登入 |
| 403 | `PLAN_LIMIT_REACHED` | 超過方案用量 | 顯示剩餘次數與升級說明 |
| 404 | `NOT_FOUND` | 資源不存在或不屬於你 | 回到上一層列表 |
| 409 | `STATE_CONFLICT` | 面試狀態版本不符或階段不允許此操作 | 重新 `GET /interviews/{id}` 同步畫面，不提示錯誤 |
| 409 | `ACTIVE_SESSION_EXISTS` | 已有未結束的面試，`details.session_id` | 顯示「繼續那場／結束它並開始新的」，不是錯誤訊息 |
| 409 | `REQUEST_IN_PROGRESS` | 同一個 Idempotency-Key 的請求仍在處理中 | 稍後自動重試 |
| 409 | `RESOURCE_NOT_READY` | 履歷／職缺尚在解析、題組尚在生成 | 顯示進度，完成後自動繼續 |
| 413 | `FILE_TOO_LARGE` | 檔案過大 | 顯示上限（履歷 10 MB） |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | 檔案類型不支援 | 顯示支援格式 |
| 422 | `IDEMPOTENCY_KEY_REUSED` | 同一個 Idempotency-Key 搭配不同的請求內容 | 產生新 key 重送 |
| 422 | `JD_UNREADABLE` | 貼上的內容看不出是職缺（太短或沒有職稱） | 提示「至少要有職稱和工作內容」 |
| 429 | `RATE_LIMITED` | 請求過於頻繁，`Retry-After` 標頭 | 按鈕暫時停用並倒數 |
| 502 | `UPSTREAM_ERROR` | AI 服務錯誤 | 顯示「AI 暫時忙不過來，請再試一次」與重試按鈕 |
| 503 | `REALTIME_UNAVAILABLE` | Realtime API 無法連線 | 自動改用標準語音（`scripted`），面試照常進行 |
| 503 | `SERVICE_BUSY` | 目前同時面試人數已達上限（新面試進場控管），附 `Retry-After` 與 `details.estimated_wait_sec` | 顯示「目前人數較多，約 30 秒後自動開始」並倒數重試；**只會發生在開始新面試時**，進行中的面試不受影響 |
| 409 | `UPLOAD_NOT_FOUND` | 上傳單據不存在、過期，或物件儲存裡找不到檔案 | 重新取得上傳網址再上傳 |

### 1.4 分頁

列表採 cursor 分頁：`?limit=20&cursor=<opaque>`，回應：

```json
{ "items": [ … ], "next_cursor": "eyJ…" }
```

`next_cursor` 為 `null` 表示沒有下一頁。前端用無限捲動，不顯示頁碼。

### 1.5 非同步資源

需要 AI 處理的動作（履歷解析、職缺解析、題目生成、面試建議、報告）回 `202 Accepted` 與資源狀態，前端以 `GET` 輪詢（建議每 2 秒，最多 60 秒）或訂閱 SSE。狀態一律為：

`pending` → `running` / `processing` → `ready` / `succeeded` | `failed`

**UX 規則**：非同步期間畫面一定顯示「正在做什麼」（例如「AI 正在依職缺出題⋯」）與骨架，不顯示空白；失敗時顯示可重試的按鈕，不讓使用者卡住。

### 1.6 冪等與並行控制

- 建立型 `POST` 可帶 `Idempotency-Key: <uuid>`，24 小時內同一 key 回傳第一次的結果。**面試回答上傳必帶**。
  - 實作：middleware 以 Redis `ai:idem:{user_id}:{key}` 記錄。第一次請求先寫入 `processing`；同 key 的請求還在處理中時回 `409 REQUEST_IN_PROGRESS`；完成後存入狀態碼與回應 body，之後同 key 直接回傳。
  - 同一 key 但 body 不同回 `422 IDEMPOTENCY_KEY_REUSED`。
  - Redis 不可用時，回答上傳退回使用 `answer_attempts.idempotency_key` 唯一約束判斷，仍保證不重複寫入。
- 面試狀態推進端點必帶 `expected_version`（來自上一次回應的 `state_version`），不符回 `409 STATE_CONFLICT`。

### 1.7 限流

計數放在 Redis（固定視窗，`ai:rl:{action}:{user_id}:{window}`）。超過回 `429 RATE_LIMITED`，附 `Retry-After` 標頭；回應一律帶 `X-RateLimit-Limit`、`X-RateLimit-Remaining`。

| action | 範圍 | 限制（free 方案預設，可由設定調整） |
|---|---|---|
| `login_fail` | 每個 Email | 15 分鐘內失敗 5 次即鎖定 15 分鐘 |
| `register` | 每個 IP | 每小時 10 次 |
| `resume_upload` | 每位使用者 | 每天 20 次 |
| `target_create` | 每位使用者 | 每小時 20 個 |
| `question_gen` | 每位使用者 | 每小時 20 次 |
| `prep_gen` | 每位使用者 | 每小時 20 次（重新分析＋再多產生合計） |
| `interview_create` | 每位使用者 | 每天 10 場（另受方案每月用量限制） |
| `default` | 每位使用者 | 每分鐘 120 次 |

Redis 不可用時 fail-open，改用程序內記憶體計數。

---

## 2. 端點總覽

| 模組 | 方法 | 路徑 | 說明 | UI |
|---|---|---|---|---|
| Auth | POST | `/auth/register` | 註冊 | 登入頁 |
| | POST | `/auth/login` | 登入 | 登入頁 |
| | POST | `/auth/refresh` | 換新 access token | — |
| | POST | `/auth/logout` | 登出 | 側欄・帳號選單 |
| | GET | `/auth/google/start` | Google 登入起點 | 登入頁 |
| | GET | `/auth/google/callback` | Google 登入回呼 | — |
| Me | GET | `/me` | 帳號、偏好、用量、上手狀態、未結束的面試 | 開啟網站時 |
| | PATCH | `/me` | 改名稱、偏好（預設長度／風格／語言、求職意向） | 設定・一般／求職意向／帳號 |
| | DELETE | `/me/interviews` | 刪除所有面試紀錄與錄音 | 設定・帳號 |
| | DELETE | `/me` | 刪除帳號 | 設定・帳號 |
| Uploads | POST | `/uploads` | 取得直接上傳到物件儲存的網址（履歷、回答錄音） | 上傳前 |
| Resumes | POST | `/resumes` | 上傳完成後建立履歷（非同步解析） | 設定・履歷、新面試 |
| | GET | `/resumes` | 履歷列表 | 新面試・履歷選單 |
| | GET | `/resumes/{id}` | 解析結果（經歷、技能、亮點） | 設定・履歷 |
| | GET | `/resumes/{id}/file` | 原始檔（預覽、下載） | 設定・履歷、求職準備 |
| | GET | `/resumes/{id}/preview` | 預覽方式；PDF 回頁數，Word 轉成段落／標題／清單／表格 | 設定・履歷、求職準備 |
| | GET | `/resumes/{id}/pages/{n}` | PDF 第 n 頁的圖片 | 設定・履歷、求職準備 |
| | PATCH | `/resumes/{id}` | 設為主要履歷、改名 | 設定・履歷 |
| | DELETE | `/resumes/{id}` | 刪除履歷 | 設定・履歷 |
| Resume revisions | POST | `/resume-revisions` | 開始履歷健檢（非同步：初篩原履歷 → 產生問題卡片） | 履歷健檢 |
| | GET | `/resume-revisions` | 歷次修改 | 履歷健檢 |
| | GET | `/resume-revisions/github-repos?owner=` | 列出 GitHub 帳號的公開 repo（勾選要讀哪些） | 履歷健檢 |
| | GET | `/resume-revisions/{id}` | 狀態、卡片、回答、新版履歷 | 履歷健檢 |
| | PUT | `/resume-revisions/{id}/answers` | 存目前的回答（整份取代） | 履歷健檢 |
| | POST | `/resume-revisions/{id}/advise` | 答完 → 產生修改建議清單；失敗時重試 | 履歷健檢 |
| | POST | `/resume-revisions/{id}/generate` | （選用）看完建議 → 改寫成新版履歷；失敗時重試 | 履歷健檢 |
| | PUT | `/resume-revisions/{id}/decisions` | 逐條接受／還原／編輯 | 履歷健檢 |
| | POST | `/resume-revisions/{id}/review` | 重新做初篩檢查 | 履歷健檢 |
| | GET | `/resume-revisions/{id}/docx` | 下載 Word（套用目前的決定） | 履歷健檢 |
| | POST | `/resume-revisions/{id}/save` | 存成新的一份履歷 | 履歷健檢 |
| Targets | GET | `/targets` | 目標職缺列表（含題數、題組狀態、最近練習） | 目標職缺、側欄、題庫生成、面試建議、新面試・職缺選單 |
| | POST | `/targets` | 加入目標職缺（貼上 JD 或從職缺庫）＋自動出題＋面試建議 | 新增職缺、職缺詳情 |
| | POST | `/targets/import-url` | 讀出職缺網址的內容給使用者確認（不建立、不扣點） | 新增職缺・職缺網址 |
| | POST | `/targets/import-page` | 整理書籤小工具送來的頁面內容（不連外、不建立、不扣點） | 一鍵匯入 |
| | GET | `/targets/{id}` | 目標職缺詳情＋準備進度 | 目標職缺詳情 |
| | PATCH | `/targets/{id}` | 換預設履歷、修正職缺內容 | 新面試・履歷選單、面試建議・依據卡片 |
| | POST | `/targets/{id}/insight` | 職缺解讀失敗時重新產生 | 目標職缺詳情・AI 怎麼看這個職缺 |
| | DELETE | `/targets/{id}` | 刪除目標職缺（題庫、建議、面試紀錄、報告、錄音一併刪除） | 目標職缺詳情 |
| Questions | GET | `/targets/{id}/questions` | 題組 | 題庫生成、新面試・本次題目 |
| | POST | `/targets/{id}/questions/generate` | 依需求生成題目 | 題庫生成・輸入框 |
| | GET | `/question-generations/{id}` | 生成進度 | — |
| | POST | `/targets/{id}/questions` | 新增題目 | 新增題目 |
| | PATCH | `/targets/{id}/questions/{item_id}` | 修改題目 | 編輯 |
| | DELETE | `/targets/{id}/questions/{item_id}` | 刪除題目 | 刪除 |
| | PUT | `/targets/{id}/questions/order` | 重新排序 | 上移／下移 |
| | PUT | `/targets/{id}/questions/{item_id}/followups` | 設定這題的追問規則與預設追問 | 題目列的「追問」選單 |
| Prep | GET | `/targets/{id}/prep` | 面試建議（加入目標職缺時自動產生）＋分析依據 | 面試建議・職缺詳情 |
| | POST | `/targets/{id}/prep/analyze` | 重新分析（重讀職缺與履歷；只新增不刪除） | 依據卡片・重新分析 |
| | POST | `/preps/{id}/likely-questions/generate` | 再多產生可能題目（附加） | 可能被問的題目・再多產生 |
| | POST | `/preps/{id}/checklist/generate` | 再多產生準備清單（附加） | 面試前準備清單・再多產生 |
| | GET | `/prep-generations/{id}` | 分析／產生進度 | — |
| | PATCH | `/preps/{id}/checklist/{item_id}` | 勾選準備清單 | 準備清單 |
| | POST | `/preps/{id}/likely-questions/add-to-set` | 可能題目加入題組 | 加入題組、全部加入題組 |
| Jobs | GET | `/jobs` | 職缺庫搜尋（含契合度） | 職缺搜尋 |
| | GET | `/jobs/{id}` | 職缺詳情 | 職缺詳情視窗 |
| Assistant | POST | `/assistant/chat` | 求職 AI 助理的一回合對話（回覆＋職缺卡片） | 懸浮助理 |
| Interviews | POST | `/interviews` | 建立面試 | 新面試・開始面試 |
| | GET | `/interviews/active` | 未結束（含暫停中）的面試 | 新面試橫幅、側欄 |
| | GET | `/interviews/{id}` | 場次狀態（重新整理、繼續用） | 面試進行中 |
| | POST | `/interviews/{id}/realtime/connect` | Realtime WebRTC SDP 交換（只限 `realtime`） | 面試進行中 |
| | POST | `/interviews/{id}/live/connect` | GPT‑Live WebRTC SDP 交換（只限 `live`） | Live 面試・開始／繼續對談 |
| | POST | `/interviews/{id}/live/turns` | 存對話段落（只限 `live`） | Live 面試進行中（每 3 秒） |
| | GET | `/interviews/{id}/feedback` | 已回答題目的評分（面試畫面右側欄） | 面試中每 4 秒 |
| | POST | `/interviews/{id}/avatar/connect` | 擬真人像（Simli）的 session token | 面試開始、繼續時 |
| | POST | `/interviews/{id}/start` | 開始，取得第一題 | |
| | POST | `/interviews/{id}/questions/{qid}/playback-finished` | 主題目播放完成 | |
| | POST | `/interviews/{id}/questions/{qid}/answers` | 開始作答 | 點麥克風 |
| | POST | `/interviews/{id}/attempts/{aid}/complete` | 回答已上傳，取得下一步（追問或下一題） | 按 ■ |
| | POST | `/interviews/{id}/attempts/{aid}/discard` | 重錄（丟掉這次回答） | 重錄 |
| | POST | `/interviews/{id}/questions/{qid}/skip` | 跳過這題 | 跳過 |
| | POST | `/interviews/{id}/pause` | 暫停 | 暫停、離開頁面 |
| | POST | `/interviews/{id}/resume` | 繼續 | 繼續面試 |
| | POST | `/interviews/{id}/heartbeat` | 心跳 | — |
| | POST | `/interviews/{id}/end` | 結束（已作答的題目產生報告） | 結束面試 |
| Reports | GET | `/interviews` | 面試報告列表＋彙總 | 面試報告 |
| | GET | `/interviews/{id}/report` | 評分報告 | 報告詳情 |
| | GET | `/interviews/{id}/report/events` | 報告進度（SSE） | 評分中 |
| | GET | `/interviews/{id}/answers/{aid}/audio` | 回答錄音連結 | 聽我的錄音 |
| | POST | `/interviews/{id}/report/add-to-set` | 弱項加入題組 | 弱項加入題組 |
| | POST | `/interviews/{id}/questions/{qid}/re-evaluate` | 重新評分 | 需複查的題目 |
| | DELETE | `/interviews/{id}` | 刪除報告與錄音 | 報告・更多 |
| Admin | POST | `/admin/jobs/import` | 匯入平台職缺（合作夥伴、ATS） | 後台 |
| | GET | `/admin/jobs/review-queue` | 待審職缺（ETL 低信心或驗證失敗） | 後台・待審清單 |
| | PATCH | `/admin/jobs/{id}/review` | 上架、下架、修正分類 | 後台・待審清單 |
| | GET | `/admin/job-ingest-runs` | ETL 執行紀錄與統計 | 後台・資料管線 |

---

## 3. Auth

### `POST /auth/register`

```json
// Request
{ "email": "pinyu.chen@example.com", "password": "********", "display_name": "陳品妤" }
// 201
{ "access_token": "eyJ…", "user": { "id": "…", "email": "…", "display_name": "陳品妤", "plan": "free" } }
```

密碼至少 8 碼。Email 已存在回 `409 EMAIL_TAKEN`（訊息：「這個 Email 已經註冊過，直接登入就好」）。同時 `Set-Cookie: refresh_token=…`。註冊完成直接進入「新面試」頁，不另外要求填個人資料。

### `POST /auth/login`

Request `{ "email", "password" }`，回應同註冊。連續失敗 5 次鎖 15 分鐘（`429`）。

### `POST /auth/refresh`

讀 Cookie，回 `{ "access_token": "…" }` 並輪替 Cookie。若偵測到已撤銷的 token 被重用，撤銷整個 family 並回 `401`。

### `POST /auth/logout`

撤銷目前 refresh token，清除 Cookie，回 `204`。

### `GET /auth/providers`

`{ "password": true, "google": true }`。登入頁依此決定是否顯示「使用 Google 繼續」（後端沒有設定 `GOOGLE_CLIENT_ID`／`GOOGLE_CLIENT_SECRET` 時為 `false`）。

### `GET /auth/google/start` → `302` 到 Google

OAuth 2.0 授權碼流程＋PKCE（S256），`scope = openid email profile`。產生一次性 `state` 與 `code_verifier` 存在 Redis（10 分鐘）；`state` 另外寫入 `oauth_state` Cookie（`HttpOnly; SameSite=Lax; Path=/api/v1/auth/google`，因為 Google 導回來是跨站的頂層 GET，`Strict` 不會被送回）。未設定 Google 時回 `404`。

### `GET /auth/google/callback`

驗證 `state`（Cookie 與 Redis 都要相符，用過即失效）→ 用授權碼與 `code_verifier` 換 token → 讀取使用者資料 → 建立或連結帳號 → 設定與一般登入相同的 `refresh_token` Cookie → `302 /#new`，前端照常呼叫 `/auth/refresh` 取得 access token。

| 情況 | 處理 |
|---|---|
| 已連結過這個 Google 帳號（`oauth_identities.provider_user_id = sub`） | 直接登入 |
| 同一個 Email 已用密碼註冊 | 連結到該帳號。若該帳號 Email 從未驗證（`email_verified_at IS NULL`），先清除密碼並撤銷所有登入，防止「先用別人的 Email 註冊」的搶先註冊攻擊 |
| 都沒有 | 建立新帳號（`password_hash = NULL`、`email_verified_at = now()`） |
| Google 回傳 `email_verified = false` | 拒絕 |

失敗時 `302 /?auth_error=<code>`，前端在登入頁顯示訊息：`cancelled`（使用者取消）、`state`（逾時或連結失效）、`unverified`、`failed`、`disabled`。

用密碼登入沒有密碼的 Google 帳號：`401 USE_GOOGLE`（「這個帳號是用 Google 登入的」）。`GET /me` 的 `user` 帶 `has_password` 與 `providers`（例如 `["google"]`），設定頁據此決定刪除帳號要輸入密碼或 `DELETE`。

---

## 4. Me（帳號與偏好）

### `GET /me`

前端開啟網站時呼叫一次，決定顯示哪個畫面（新使用者引導、未結束面試橫幅）。

```json
{
  "user": { "id": "…", "email": "pinyu.chen@example.com", "display_name": "陳品妤", "plan": "pro" },
  "preferences": {
    "default_length": "quick", "default_persona": "real", "default_language": "zh", "default_voice_mode": "live",
    "desired_roles": ["資深前端工程師", "UI 工程師"], "desired_locations": ["台北市", "可遠端"]
  },
  "usage": { "period": "2026-10", "interviews_used": 12, "interviews_limit": 30 },
  "onboarding": { "has_resume": true, "has_target": true, "has_completed_interview": true },
  "primary_resume": { "id": "…", "filename": "陳品妤_履歷_2026.pdf", "parse_status": "parsed" },
  "active_interview": {
    "id": "…", "status": "paused", "target_id": "…", "company_name": "Acme Cloud",
    "answered": 1, "current_main_no": 2, "total_main": 5, "resume_deadline": "2026-10-10T08:00:00Z"
  }
}
```

- `onboarding` 讓前端顯示對應的引導：沒有目標職缺時，「新面試」頁的主按鈕是「貼上職缺內容」。
- `active_interview` 為 `null` 表示沒有未結束的面試；有的話，「新面試」頁顯示「繼續面試／結束並產生報告」橫幅，側欄顯示「面試暫停中」。

### `PATCH /me`

```json
{ "display_name": "陳品妤",
  "preferences": { "default_length": "quick", "desired_locations": ["台北市"] } }
```

`preferences` 為部分更新（merge）。**新面試頁每次開始面試時，後端也會把當次的長度／風格／語言寫回 `preferences`**，下次打開就是上次的設定。回傳同 `GET /me`。

### `DELETE /me/interviews`

刪除所有面試、報告、錄音。Body `{ "confirm": "DELETE" }`，回 `202`。

### `DELETE /me`

Body `{ "password": "…" }`（Google 帳號改為 `{ "confirm": "DELETE" }`）。回 `202`，背景刪除所有資料與檔案。

> 不提供技能、經歷、手機、大頭貼等編輯端點：經歷與技能以履歷解析結果為準，使用者不需要重複填寫。解析錯誤時，修改履歷檔重新上傳即可。

---

## 5. Resumes（履歷）

### 5.1 `POST /uploads`（取得上傳網址）

履歷與回答錄音都**不經過 API 傳檔案**，前端直接上傳到物件儲存，避免大量上傳塞住 API。

```json
// Request
{ "purpose": "resume", "filename": "陳品妤_履歷_2026.pdf", "content_type": "application/pdf", "size_bytes": 421888 }
// 或
{ "purpose": "answer_audio", "attempt_id": "…", "content_type": "audio/webm", "size_bytes": 1048576 }
// 201
{ "upload_id": "…", "method": "PUT", "url": "https://…（5 分鐘有效的預簽名網址）",
  "headers": { "Content-Type": "application/pdf" }, "object_key": "users/…/uploads/…", "expires_in": 300 }
```

| `purpose` | 允許的類型 | 大小上限 |
|---|---|---|
| `resume` | PDF、DOC、DOCX | 10 MB |
| `answer_audio` | `audio/webm`、`audio/mp4` | 15 MB；`attempt_id` 必須是自己正在作答的 attempt |

- 後端只建立一筆上傳單據（`upload_tickets`），不碰檔案內容；大小與類型由預簽名網址的條件強制。
- 前端 `PUT` 到 `url` 成功後，把 `upload_id` 交給對應的 API（建立履歷、送出回答）。後端會用 HEAD 確認物件存在、大小與類型符合，才繼續處理；不符合回 `409 UPLOAD_NOT_FOUND`。
- 沒有被使用的上傳物件，每日清理工作會刪除。

### `POST /resumes`

```json
// Request：檔案已用 /uploads 上傳完成
{ "upload_id": "…", "set_primary": true }
// 202
{ "id": "…", "filename": "陳品妤_履歷_2026.pdf", "size_bytes": 421888,
  "parse_status": "pending", "is_primary": true, "created_at": "2026-09-28T03:10:00Z" }
```

- 只接受 PDF 與 Word（.docx）。舊版 Word（.doc）無法解析也無法預覽，`POST /uploads` 直接回 `415`。
- 每個帳號最多保留 `RESUME_MAX_COUNT`（預設 3）份履歷，每份只解析一次，出題、評分、面試建議、求職準備都讀同一份解析結果。滿了回 `409 RESUME_LIMIT`（`details.max`），要先刪除一份；`POST /uploads` 也會先擋，不用等檔案傳完。另外每人每天最多上傳 20 次（`429 RATE_LIMITED`）。
- `set_primary` 預設：沒有主要履歷時為 `true`。
- 同一使用者上傳相同檔案（sha256 相同）時，直接回傳既有履歷。
- 解析的防護：超過 10 頁只解析前 10 頁；掃描檔才使用視覺模型，且限制頁數；單份解析逾時 60 秒；同時解析的數量有上限（見 [architecture.md §9.4](architecture.md)）。上傳成功就先回應，解析完成再通知。
- 第一份履歷解析完成後，系統會為「還沒有預設履歷」的目標職缺補上 `resume_id`，並重新產生它們的面試建議（題組不會被覆蓋）。

### `GET /resumes`

```json
{ "items": [ { "id": "…", "filename": "陳品妤_履歷_2026.pdf", "size_bytes": 421888,
               "is_primary": true, "parse_status": "parsed", "created_at": "…" } ],
  "max": 3 }
```

### `GET /resumes/{id}`

```json
{
  "id": "…", "filename": "…", "size_bytes": 421888, "is_primary": true,
  "parse_status": "parsed", "parse_error": null,
  "parsed": {
    "summary": "…",
    "skills": ["React", "TypeScript", "Next.js"],
    "experiences": [ { "org": "Shoply Taiwan", "title": "前端工程師", "start": "2023-12", "end": null } ],
    "achievements": ["結帳轉換率提升 12%"]
  },
  "analysis": { "highlights": ["成果有量化數字", "技能和職缺需求相符"],
                "improvements": ["補上帶人或 mentor 經驗", "專案描述可以加上你的角色"] },
  "created_at": "…"
}
```

設定頁以唯讀方式顯示 `parsed`（「AI 從履歷讀到的」），讓使用者確認 AI 讀對了。

### `GET /resumes/{id}/file`

回傳原始檔（`Content-Type` 為上傳時的格式、`Content-Disposition: inline`、`Cache-Control: private, no-store`）。走 API 而不是預簽名網址，瀏覽器才能帶登入憑證、轉成同網域的 blob 網址，給預覽視窗的「新分頁開啟」與「下載」使用。

### `GET /resumes/{id}/pages/{n}`

PDF 第 `n` 頁（從 0 開始，最多前 20 頁）的 WebP 圖片，約 2 倍解析度（A4 一頁約 1190×1684、60–150 KB）。超出頁數或不是 PDF 回 `404`。`Cache-Control: private, max-age=86400`（履歷建立後內容不會變）。

不用瀏覽器內建的 PDF 檢視器（`<iframe>`）：它會被擴充功能或「直接下載 PDF」設定擋成空白，手機版 Chrome／Safari 也不支援。轉成圖片在所有瀏覽器都看得到。

### `GET /resumes/{id}/preview`

```json
{ "kind": "pdf", "pages": 6, "total_pages": 6 }      // pages：可預覽的頁數（最多 20）
// Word：瀏覽器無法顯示，後端轉成簡化版面（文字方塊裡的內容也會讀出來）
{ "kind": "docx", "blocks": [
  { "type": "h", "level": 1, "runs": [{ "t": "陳品妤", "b": false, "i": false, "u": false }], "align": "center" },
  { "type": "p", "level": 0, "runs": [ … ], "align": null },
  { "type": "li", "level": 0, "runs": [ … ], "align": null },
  { "type": "table", "rows": [["技能", "React、TypeScript"]] } ] }
// 舊版 .doc 或 Word 檔讀不了
{ "kind": "unsupported", "message": "…" }
```

`level`：1＝文件標題、2 以後＝Heading 1、2⋯。最多 1,500 個區塊。

### `PATCH /resumes/{id}`

`{ "is_primary": true }` 或 `{ "filename": "…" }`。設為主要時會在同一交易取消其他履歷的主要標記，並排程重算契合度。

### `DELETE /resumes/{id}`

回 `204`。已被面試場次引用的履歷仍可刪除（場次保存的是快照），但原檔會從物件儲存刪除。

### 5.2 履歷健檢（[resume-revision.md](features/resume-revision.md)）

狀態：`carding`（初篩原履歷、產生問題卡片）→ `answering` → `advising`（產生修改建議）→ `advised` →（選用）`generating`（改寫新版履歷）→ `ready`；任一步失敗為 `failed`。

#### `POST /resume-revisions` → `202`

```json
{ "resume_id": "uuid", "target_ids": ["uuid"], "goal": "target|refresh|switch|first", "language": "zh|en", "length": "one|two", "correction": "",
  "portfolio_links": ["https://github.com/帳號/專案"] }
```
- `portfolio_links` 選填：只收 GitHub repo 網址（其他網址、只有帳號的網址回 `400`），最多 `PORTFOLIO_MAX_REPOS`（預設 5）個。
  有連結時 `stage` 先是 `portfolio`（讀原始碼並審閱），再是 `cards`；每個讀到的 repo 會多一張 `kind: "portfolio"` 的卡（帶 `repo`），排在最前面。
- 履歷要解析完成（解析中 `409 RESOURCE_NOT_READY`、失敗 `400`）。`target_ids` 選填、最多 3 個；沒選就做整體改善，不會出缺口卡。
- 需要 token 額度；限流 `resume_revision`（每小時 10 次）。

#### `GET /resume-revisions/{id}`

```json
{ "id": "…", "status": "answering", "setup": {…}, "resume": {"id": "…", "filename": "…"}, "jobs": [{"company_name": "…", "title": "…"}],
  "cards": [{ "kind": "gap|quantify|clarify|missing", "context": "職缺要求 Kubernetes，你的履歷沒提到", "question": "你用過嗎？",
              "options": [{"label": "工作上用過", "opens_detail": true, "exclusive": false}], "multi": true, "detail_prompt": "…", "example": "…" }],
  "answers": { "0": {"choice": "工作上用過、個人專案用過", "choices": ["工作上用過", "個人專案用過"], "text": "…", "skipped": false} },
  "result": { "name": "…", "headline": "…", "contact": "…", "summary": "…", "tips": ["…"],
              "sections": [{ "title": "工作經歷", "entries": [{ "title": "後端工程師｜Acme", "meta": "2021/03 – 至今",
                 "lines": [{ "id": "s1e0l0", "text": "…", "change": "keep|edit|new", "original": "…", "reason": "…", "card": 0 }] }] }] },
  "decisions": { "s1e0l0": {"accept": false} }, "placeholders": 2, "saved_resume": null }
```
`placeholders`：套用決定後還有幾個 `[待補]`。
卡片的 `kind` 另外有 `prune`（帶 `quote`：要問的原文，選項固定是刪掉／縮成一句／保留）與 `trim`（最後一張，使用者自己說要刪哪裡）；
`lines[].change` 另外有 `remove`（text 是原文；`accept: false` 代表保留這條）。

初篩檢查：`review_status`（`pending`／`running`／`ready`／`failed`）、`review_stale`（改過履歷、要重新檢查）、
`review`：`{ "verdict": "pass|borderline|reject", "verdict_reason", "first_impression", "score_before", "score_after", "strengths": [],
"keywords": [{"keyword", "present"}], "issues": [{"perspective": "hr|manager|check", "severity": "high|medium|low", "title", "detail", "line_id"}] }`。
新版產生後自動排一次。

原履歷的初篩：`screening`：`{ "verdict", "verdict_reason", "first_impression", "score", "strengths": [], "keywords": [{"keyword", "present"}], "issues": [{"perspective": "hr|manager|check", "severity", "title", "detail", "quote"}] }`（`quote` 一定出自原履歷，否則是空字串；初篩失敗時是 `{}`）。
修改建議：`advice`：`{ "summary", "items": [{"perspective": "hr|manager", "severity", "title", "quote", "why", "how", "example", "card"}] }`（`card` 是依據的卡片序號，沒有是 -1）。

另外有 `stage`（`portfolio`／`screening`／`cards`／`null`）與 `portfolio`：`[{ "url", "status": "ok|failed|skipped", "error", "name", "files_read", "purpose" }]`（只回摘要，完整審閱不回）。

#### `GET /resume-revisions/github-repos?owner=帳號`
`owner` 可以是帳號、`@帳號` 或個人頁網址。回 `{ "owner", "repos": [{name, url, description, language, stars, pushed_at}], "max": 5 }`（最近更新的 12 個、不含 fork）。
帳號不存在或 GitHub 限流回 `400 GITHUB_UNAVAILABLE`；限流 `github_list`（每小時 30 次）。

#### `PUT /resume-revisions/{id}/answers`
`{ "answers": { "卡片序號": {"choices", "text", "skipped"} } }`，只在 `answering` 可以改（否則 `409`）。
`choices` 照卡片上的選項順序存，不在選項裡的會被拿掉；單選卡（`multi: false`）只留第一個；複選卡選了 `exclusive` 的選項（「沒有」）就只留它。
回傳的 `choice` 是 `choices` 用「、」連起來（沒選是 `null`）。舊版前端只送 `choice`（單一選項）也可以。

#### `POST /resume-revisions/{id}/advise` → `202`
`answering` 或 `failed` 時可以呼叫：產生修改建議（`advising` → `advised`）；卡片沒產生成功的 `failed` 會重產卡片。已經在 `advising`／`advised` 時直接回目前狀態。需要 token 額度；限流 `revision_advice`（每小時 20 次）。

#### `POST /resume-revisions/{id}/generate` → `202`
`advised` 或 `failed` 時可以呼叫：改寫成新版履歷（會參考修改建議）；卡片沒產生成功的 `failed` 會重產卡片。為了相容舊版前端，`answering` 也能直接改寫。需要 token 額度。

#### `PUT /resume-revisions/{id}/decisions`
`{ "decisions": { "line_id": {"accept": true, "text": "改過的文字"} } }`，整份取代；只存還原或改過的。

#### `POST /resume-revisions/{id}/review` → `202`
只在 `ready` 可以呼叫；已經在檢查中就不重排。需要 token 額度；限流 `revision_review`（每小時 20 次）。

#### `GET /resume-revisions/{id}/docx`、`POST /resume-revisions/{id}/save`
都套用目前的決定。`save` 的 body 是 `{ "set_primary": false }`：產生 Word 存成新的一份履歷（原本那份不動），走一般的解析流程；超過履歷份數上限回 `409`。

---

## 6. Targets（目標職缺）

目標職缺是使用者「正在準備的職缺」，也是練習的單位：題組、面試建議、面試、報告都掛在它下面。

### 6.1 目標職缺物件

```json
{
  "id": "…",
  "job": { "id": "…", "source": "user", "company_name": "Acme Cloud", "title": "Backend Engineer",
           "location_text": null, "tags": ["Python"], "parse_status": "parsed" },
  "resume": { "id": "…", "filename": "陳品妤_履歷_2026.pdf" },
  "match_score": 80,
  "question_set": { "status": "ready", "item_count": 5 },
  "prep": { "id": "…", "status": "ready", "likely_count": 4, "checklist_done": 2, "checklist_total": 5 },
  "last_report": { "session_id": "…", "overall_score": 82, "ended_at": "2026-10-06T06:32:00Z" },
  "last_practiced_at": "2026-10-06T06:32:00Z",
  "created_at": "…"
}
```

`question_set.status = preparing` 時，前端顯示「AI 正在依職缺出題⋯」並停用「開始面試」按鈕。`prep` 與 `last_report` 用於目標職缺詳情的「準備進度」（題庫題數、建議與清單完成度、最近一場分數）。介面上 `question_set` 稱為「面試題庫」。

### `GET /targets`

依 `last_practiced_at`（沒練過的依建立時間）排序，回 `{ "items": [ …目標職缺物件… ] }`。不分頁（MVP 上限 30 個）。

### `POST /targets`（加入目標職缺）

**一次呼叫完成「加入職缺 → 解析 → 出第一組題目 → 產生面試建議」**，使用者不用到各頁分別操作。

```json
// A. 貼上職缺內容（最常見）
{ "raw_text": "Backend Engineer｜Acme Cloud\n工作內容：…", "resume_id": null }

// B. 從職缺庫加入
{ "job_post_id": "…", "resume_id": null }
```

- `resume_id` 省略時用主要履歷；使用者沒有履歷時為 `null`，題目與建議只依職缺產生。
- 方式 A：建立 `job_posts`（`source = user`），排 `parse_job`；解析完成後才排出題與面試建議。
- 方式 B：職缺已解析，直接排 `generate_questions`（初始題組，預設 8 題、涵蓋各題型）與 `generate_prep`。
- 已經是目標職缺時回 `200` 與既有物件（舊資料中 `status = archived` 的會改回 `active`）。
- 貼上的內容太短或看不出職稱：`422 JD_UNREADABLE`。

```json
// 202
{ …目標職缺物件，job.parse_status: "pending"，question_set.status: "preparing"，prep.status: "pending"… }
```

前端輪詢 `GET /targets/{id}` 直到 `question_set.status = ready`（通常 10 秒內）。

### `POST /targets/import-url`（貼網址讀出職缺內容）

只讀不建：回傳整理好的內容讓使用者確認、修改，確認後前端再用 `POST /targets` 加入（`raw_text`、`source_url`，有讀到名稱就帶 `title`、`company_name`）。不扣點，限流 `job_import` 每人每小時 30 次。程式在 `app/modules/targets/importer.py`。

```json
// Request
{ "url": "https://job-boards.greenhouse.io/dcard/jobs/8358139" }      // 沒寫 http(s):// 會補 https://
// 200
{ "source_url": "https://…", "raw_text": "職稱：…\n公司：…\n地點：…\n\n…", "title": "…" | null, "company_name": "…" | null,
  "via": "greenhouse" | "lever" | "ashby" | "jsonld" | "page" }
// 422
{ "error": { "code": "JOB_IMPORT_FAILED", "message": "給使用者看的原因與下一步", "details": { "reason": "…", "site": "104 人力銀行" } } }
```

| `reason` | 情況 |
|---|---|
| `unsupported_site` | 不開放自動讀取的求職網站（104、1111、518、CakeResume／Cake、LinkedIn、Indeed、Glassdoor、Yourator），**不會連線** |
| `blocked` | 機器人驗證（Cloudflare）或 429，不重試、不繞過 |
| `login`／`not_found` | 401、403／404、410 |
| `search_page` | 職缺搜尋結果頁（網址有 search／keyword 等，或頁面上有多筆 JobPosting），請使用者點進單一職缺 |
| `no_content` | 頁面可見文字太少（要登入、內容用程式載入） |
| `invalid_url`／`unsafe` | 不是公開網址，或 DNS 解析到內網 IP |
| `timeout`／`unreachable`／`redirects`／`not_html`／`http` | 連線問題、轉址超過 5 次、不是網頁、其他 4xx／5xx |

讀法：Greenhouse、Lever、Ashby 的職缺頁走官方公開 API；其他網頁先找 schema.org `JobPosting`（JSON-LD），沒有就取可見文字（略過 script、nav、header、footer），交給之後的職缺解析。`raw_text` 最多 20000 字。
安全：連線時解析 DNS、每個 IP 都要是公開位址才連（擋 DNS rebinding），轉址每一跳重新檢查，回應最多讀 3 MB。
限制：很多大公司徵才網站（例如台積電）的 Cloudflare 會擋雲端機房的連線，一律回 `blocked`；用程式載入內容的網站（Oracle、Workday、Phenom 架的徵才網站）會是 `no_content`。這些請改用一鍵匯入。

### `POST /targets/import-page`（一鍵匯入：整理瀏覽器送來的頁面）

書籤小工具在使用者自己的瀏覽器讀出目前這一頁，開新分頁到 `#import/{資料}`，前端把資料送來這裡整理，再用 `POST /targets` 加入。伺服器不連任何網站。

```json
// Request（url ≤ 2000、title ≤ 500、ld 最多 20 段各 ≤ 50000、text ≤ 60000）
{ "url": "https://www.104.com.tw/job/…", "title": "頁面標題", "ld": ["JSON-LD 原文", …], "text": "頁面可見文字（或使用者反白選取的部分）" }
// 200：同 import-url，via 為 "jsonld" 或 "browser"；url 不是公開網址時 source_url 為 ""
```

頁面上剛好一筆 JobPosting 就用它；沒有就用可見文字，第一行放頁面標題（常是「職稱｜公司｜網站」）。文字太少回 `422 no_content`，多筆 JobPosting 回 `search_page`。限流與 import-url 共用 `job_import`。

### `GET /targets/{id}`

目標職缺物件，`job` 內含完整職缺內容（`about`、`duties`、`requirements`、`salary_text`…）與 `insight`（職缺解讀）。

`job.insight`：AI 用白話說明這個職缺實際在做什麼、想找什麼樣的人、要拿哪些經驗證明，讓使用者知道要準備哪些故事。
跟職缺走，不看履歷（同一個平台職缺所有人共用一份）；和履歷的比對在面試建議。

```json
{ "status": "ready",          // pending | running | ready | failed；只有 ready 才有 data
  "data": {
    "essence": "這個職缺到底在做什麼（一段話）",
    "persona": ["他們想找的人…"],
    "focus": [{ "title": "把 AI 平台建起來並維運", "quote": "Build and operate the AI infrastructure",
                "meaning": "白話解讀", "evidence": ["面試官想聽到你做過的事"], "story": "講一次你…" }],
    "experiences": [{ "text": "需要的經驗", "kind": "must", "proof": "沒有正職經驗時怎麼證明" }],   // kind: must | plus，must 在前
    "signals": ["字裡行間的訊號"] } }
```

- 加入目標職缺、職缺解析完成後自動產生（背景工作 `job_insight`）；依新內容重新出題時重新產生。
- 這個功能上線前加入的職缺：第一次 `GET` 時補產生。
- 前端在 `pending`／`running` 時輪詢；`failed` 時顯示「再試一次」。

### `POST /targets/{id}/insight`

職缺解讀失敗（`status = failed`）時重新產生，回目標職缺物件（`insight.status = pending`）。其他狀態回 `409 STATE_CONFLICT`。會使用 AI 額度。

### `PATCH /targets/{id}`

```json
{ "resume_id": "…" }
// 或修正 AI 解析錯的職缺內容（僅 source = user 的職缺）
{ "job": { "title": "Senior Backend Engineer", "company_name": "Acme Cloud" } }
```

換預設履歷或修正職缺內容後，系統自動重新分析面試建議（只新增、不刪除）；題組不變（使用者編輯過的題目不被覆蓋）。`job` 只改 `title`／`company_name` 時不重新分析、不扣 AI 次數；兩者不能是空白。

### `DELETE /targets/{id}`

刪除目標職缺（永久，無法復原），回 `204`。一併刪除：題組、面試建議、這個職缺的所有面試紀錄與報告、作答錄音（物件儲存）。使用者自己貼上的職缺連 `job_posts` 也刪除；平台職缺本身保留。有未結束的面試時回 `409 ACTIVE_SESSION_EXISTS`。

---

## 7. Questions（面試題庫）

每個目標職缺剛好一個題組（介面上稱「面試題庫」）。新面試依題組**順序**取前 N 道**主題目**；每道主題目可以設定**追問規則**。

### 7.1 追問規則

| `followup_mode` | 意思 | 次數 | 追問內容 |
|---|---|---|---|
| `none` | 不追問 | 0 | — |
| `fixed` | **固定追問 N 次**（例如 2 → 主題目加追問共三輪） | `followup_count`（1–3），**由程式計數，一定問滿** | 面試官依使用者剛才的回答寫 |
| `planned` | 預設追問，依序問完 | 預設追問的數量（1–5） | 使用者或面試官事先寫好的子題目 |
| `adaptive` | 由面試官判斷要不要追問 | 最多 `followup_count`（1–2） | 面試官判斷後寫 |

新題目的預設：自我介紹、動機與規劃為 `none`；其他題型為 `adaptive`（最多 1 次）。使用者可在題庫生成頁每一題的「追問」選單修改。

### `GET /targets/{id}/questions`

```json
{
  "status": "ready",
  "items": [
    { "id": "…", "order_no": 2, "category": "技術深度", "difficulty": "advanced",
      "text": "你在過去專案中如何處理 React 應用的效能問題？請舉一個實際例子。",
      "competency": "效能優化", "source": "ai",
      "source_reason": "職缺要求主導後台效能優化",
      "followup": { "mode": "fixed", "count": 2, "planned": [] } },
    { "id": "…", "order_no": 4, "category": "系統設計", "difficulty": "advanced",
      "text": "如果要從零建立一套給 5 個產品線共用的元件庫，你會怎麼規劃？",
      "followup": { "mode": "planned", "count": 2,
                    "planned": [ { "id": "…", "order_no": 1, "text": "為什麼選 monorepo，而不是讓各產品線各自維護？" },
                                 { "id": "…", "order_no": 2, "text": "上線後你會用什麼指標判斷元件庫成功？" } ] } }
  ],
  "pending_generation": null
}
```

- `items` 只列主題目；預設追問放在各題的 `followup.planned`。
- `rubric` 與 `expected_points` 不回傳給前端（避免使用者背答案，也減少傳輸）。

### `POST /targets/{id}/questions/generate`

```json
// Request：只有 note 是使用者打的字，其他都有預設值
{ "note": "多問一些系統設計和帶人經驗",
  "categories": ["技術深度", "系統設計", "團隊合作"],
  "difficulty": "medium",
  "count": 5 }
// 202
{ "id": "…", "status": "pending" }
```

| 欄位 | 規則 | 預設 |
|---|---|---|
| `note` | 選填，≤ 300 字 | 空 |
| `categories` | 0–6 個：自我介紹、技術深度、系統設計、團隊合作、情境題、動機與規劃 | 空＝由 AI 依 `note` 與職缺決定 |
| `difficulty` | `basic` / `medium` / `advanced` | `medium` |
| `count` | 3–10 | 5 |

生成的題目**附加到題組最後**，並與既有題目去重；追問規則套用上面的預設。同一題組同時只能有一個生成工作（`409`）。

### `GET /question-generations/{id}`

```json
{ "id": "…", "status": "succeeded", "created_item_count": 2, "skipped_duplicates": 3, "error": null }
```

`skipped_duplicates > 0` 時前端提示「有 3 題和現有題目重複，已略過」。

### `POST /targets/{id}/questions`

```json
{ "text": "你會怎麼幫助一位剛加入的初階工程師快速上手？", "category": "團隊合作", "difficulty": "medium",
  "followup": { "mode": "fixed", "count": 1 } }
```

`category` 預設「自訂」、`difficulty` 預設 `medium`、`followup` 預設 `adaptive`（最多 1 次）。新增到最後。`201` 回傳題目，worker 非同步補上 `rubric`。

### `PATCH /targets/{id}/questions/{item_id}`

可改 `text`、`category`、`difficulty`；改了 `text` 會重新產生 `rubric`。`text` 不可空白（`400`）。

### `PUT /targets/{id}/questions/{item_id}/followups`（設定追問規則）

```json
// 固定追問 2 次
{ "mode": "fixed", "count": 2 }
// 預設追問：整批覆寫，依陣列順序提問
{ "mode": "planned", "planned": ["為什麼選 monorepo？", "上線後用什麼指標判斷成功？"] }
// 不追問
{ "mode": "none" }
```

回傳題目物件。`planned` 1–5 題、每題 ≤ 200 字；`fixed` 的 `count` 1–3；`adaptive` 的 `count` 1–2。預設追問同樣由 worker 補上評分規準。只影響之後開始的面試，進行中的面試用的是開始時的快照。

### `DELETE /targets/{id}/questions/{item_id}`

`204`，剩下題目重新排號；它的預設追問一併刪除。

### `PUT /targets/{id}/questions/order`

```json
{ "item_ids": ["id3", "id1", "id2", "id4", "id5"] }
```

必須包含題組中全部主題目，否則 `400`。上移／下移由前端交換陣列後整批送出；預設追問跟著主題目移動。

---

## 8. Prep（面試建議）

- 加入目標職缺時自動產生，使用者打開「面試建議」頁就有內容。
- 頁面先列出目標職缺（`GET /targets` 的 `prep` 摘要），點進去才是單一職缺的面試建議。
- **每次分析與產生都會重新讀取這個職缺的完整內容和目前選的履歷**，並把「依據」顯示在頁面上方，讓使用者知道建議是根據什麼產生的。
- **只新增、不刪除**：「重新分析」會更新契合度、優勢、需要補強與高機率方向；可能題目與準備清單只會**附加**新發現的項目，原本的項目、勾選狀態、已加入題組的標記都保留。

### `GET /targets/{id}/prep`

```json
{
  "id": "…", "status": "ready", "target_id": "…",
  "basis": {
    "job": { "id": "…", "company_name": "Northwind Labs", "title": "Senior Frontend Engineer", "updated_at": "2026-10-01T02:00:00Z" },
    "resume": { "id": "…", "filename": "陳品妤_履歷_2026.pdf", "parsed_at": "2026-09-28T03:12:00Z" },
    "analyzed_at": "2026-10-06T06:32:00Z",
    "stale": false
  },
  "match_score": 92,
  "verdict_title": "整體很適合你",
  "verdict_text": "技術條件幾乎都符合，要多準備「帶人」和「產品理解」的故事。",
  "strengths": ["3 年 React 經驗，符合年資要求", "有可量化的效能優化成果"],
  "gaps": ["履歷沒有寫到帶人或 mentor 經驗", "設計系統只有使用經驗，沒有建置經驗"],
  "directions": [ { "label": "React 效能優化與實務經驗", "probability": 92 } ],
  "likely_questions": [
    { "id": "…", "order_no": 1, "priority": "high",
      "question": "請分享你主導過最有成就感的前端專案。",
      "why": "JD 強調「主導架構」，面試官想確認你有 owner 經驗。",
      "tip": "選結帳改版那段，用 STAR 說明你的角色，強調「轉換率 +12%」。",
      "source": "initial", "created_at": "…", "in_set": false }
  ],
  "checklist": [
    { "id": "…", "order_no": 1, "text": "實際操作 Northwind 的店家後台 demo", "is_checked": true, "source": "initial", "created_at": "…" }
  ],
  "pending_generation": null
}
```

- `status = pending / running` 時前端顯示骨架與「AI 正在比對職缺內容和你的履歷⋯」，「重新分析」按鈕停用。
- `basis.stale = true`：職缺內容（`job.updated_at`）或履歷（換了履歷、重新上傳）在 `analyzed_at` 之後有變動，前端在依據卡片提示「職缺或履歷有更新，建議重新分析」。
- `source`：`initial`（第一次分析）／`more`（使用者按「再多產生」）／`reanalyze`（重新分析時新發現）。前端把最近一次產生的項目標上「新」。
- 沒有履歷時 `basis.resume = null`、`strengths` 為空，`verdict_text` 提示「上傳履歷後可以看到你的優勢與落差」。
- `in_set` 表示這題是否已在題組中，按鈕顯示「已加入題組」。

### `POST /targets/{id}/prep/analyze`（重新分析）

依據卡片上的主按鈕「重新分析」。換履歷時也可以在同一個請求帶入。

```json
// Request（都可省略）
{ "resume_id": "…" }
// 202
{ "generation_id": "…", "status": "pending" }
```

處理：重新讀取職缺完整內容與履歷解析結果 → Prep Analyzer → **更新** `match_score`、`verdict_*`、`strengths`、`gaps`、`directions`、`analyzed_at`；可能題目與準備清單只**附加**和現有項目不重複的新項目（`source = reanalyze`）。同一份 prep 同時只能有一個產生工作（`409`）。

### `POST /preps/{id}/likely-questions/generate`（再多產生可能題目）

「可能被問的題目」旁的「再多產生」按鈕，打開小輸入框（和題庫生成相同的操作方式）。

```json
// Request：只有 note 是使用者打的字，其他有預設值
{ "note": "多一些系統設計和帶人經驗", "category": "系統設計", "count": 3 }
// 202
{ "generation_id": "…", "status": "pending" }
```

| 欄位 | 規則 | 預設 |
|---|---|---|
| `note` | 選填，≤ 300 字 | 空 |
| `category` | 選填：自我介紹、技術深度、系統設計、團隊合作、情境題、動機與規劃 | 不限 |
| `count` | 3 / 5 / 8 | 3 |

產生時會一併讀取職缺內容、履歷、**現有的可能題目與題組題目**（避免重複）。新題目附加在最後（`source = more`）。

### `POST /preps/{id}/checklist/generate`（再多產生準備清單）

```json
// Request
{ "note": "想準備薪資談判和反問面試官的問題", "count": 3 }
// 202
{ "generation_id": "…", "status": "pending" }
```

規則同上（無 `category`）；新項目附加在最後，未勾選。

### `GET /prep-generations/{id}`

```json
{ "id": "…", "kind": "likely_more", "status": "succeeded", "created_count": 3, "skipped_duplicates": 1, "error": null }
```

`kind`：`analyze` / `likely_more` / `checklist_more`。完成後前端重新 `GET /targets/{id}/prep`，並提示「新增了 3 題，原本的都保留」；`created_count = 0` 時提示「沒有新的項目了，換個方向試試」。

### `PATCH /preps/{id}/checklist/{item_id}`

`{ "is_checked": true }` → `204`。前端樂觀更新，失敗才回復。

### `POST /preps/{id}/likely-questions/add-to-set`

```json
// Request：不給 ids 時加入全部尚未加入的
{ "ids": ["…", "…"] }
// 200
{ "added": 2, "skipped_duplicates": 0 }
```

加入的題目寫入該目標職缺的題組（`source = prep`），由 worker 補上 `rubric`；對應的可能題目 `in_set = true`。

> **可能題目和題組的差別**：可能題目是「讀書用的預測題」，附為什麼會問與回答建議，不會直接拿來面試；題組才是模擬面試會問的題目。兩者用「加入題組」連結。

---

## 9. Jobs（職缺搜尋）

> 職缺搜尋是**選用的探索功能**（P4）。核心流程只需要「貼上職缺內容」，不依賴職缺庫。資料來源與 ETL 見 [architecture.md §12](architecture.md)。

**原則**：只存事實欄位（職稱、公司、地點、薪資、刊登日期）與 **AI 自己寫的 2–3 句摘要**，不轉貼原文；每個職缺都有 `source_url`，詳情一律提供「前往原始職缺頁」。

### `GET /jobs`

| Query | 說明 |
|---|---|
| `q` | 關鍵字（職稱、公司、技能） |
| `city` | `台北市` 等 |
| `category` | 職能分類代碼，例如 `backend`、`frontend`、`data`（見 `job_categories`） |
| `seniority` | `junior` / `mid` / `senior` / `lead` |
| `filters` | 逗號分隔：`target`、`foreign`、`english`、`remote`、`hybrid`、`match80` |
| `sort` | `match`（預設）/ `recent` |
| `limit`、`cursor` | 分頁 |

```json
{
  "total": 6,
  "items": [
    {
      "id": "…", "source": "catalog",
      "company_name": "Northwind Labs", "logo_text": "N",
      "title": "Senior Frontend Engineer",
      "category": { "code": "frontend", "label": "前端工程" }, "seniority": "senior",
      "city": "台北市", "location_text": "台北市信義區",
      "employment_type": "全職", "work_mode": "hybrid", "is_foreign": false, "work_language": "zh",
      "salary_text": "月薪 75,000 – 95,000",
      "tags": ["React", "TypeScript", "設計系統"],
      "source_site": "104", "source_site_label": "104 人力銀行",
      "source_url": "https://www.104.com.tw/job/…",
      "last_verified_at": "2026-10-08T02:00:00Z",
      "match_score": 92, "target_id": null,
      "posted_at": "2026-10-06T00:00:00Z"
    }
  ],
  "next_cursor": null
}
```

- 只回傳 `review_status = published` 且 `status = active` 的職缺。
- `match_score` 依主要履歷計算；沒有履歷時為 `null`，前端顯示「上傳履歷看契合度」。
- `target_id` 不為 `null` 表示已是目標職缺。
- 使用者有填 `preferences.desired_roles / desired_locations` 時，預設排序會把符合的職缺排前面。

### `GET /jobs/{id}`

列表欄位，加上 `summary`（AI 寫的摘要）、`duties`、`requirements`（重點條列，AI 改寫，不是原文）。前端顯示「資料來源：104 人力銀行・2 天前確認仍在招募・內容為 AI 整理的摘要」與「**前往原始職缺頁**」按鈕（新分頁開啟 `source_url`）。

職缺詳情的「練習這個職缺／面試題庫／面試建議」會先呼叫 `POST /targets`（已是目標職缺則直接使用）。因為職缺庫只有摘要，加入目標職缺時前端提示：「到原始職缺頁複製完整內容貼上，題目會更準」（選填，貼上後以 `PATCH /targets/{id}` 更新職缺內容）。

---

## 10. Interviews（面試，核心）

### 10.1 場次物件

所有面試端點都回傳或內含這個物件：

```json
{
  "id": "…",
  "status": "in_progress",
  "phase": "awaiting_answer",
  "state_version": 7,
  "voice_mode": "scripted",
  "length_mode": "standard",
  "persona": "warm",
  "language": "zh",
  "target_id": "…",
  "job": { "id": "…", "company_name": "Northwind Labs", "title": "Senior Frontend Engineer" },
  "progress": { "current_main_no": 2, "total_main": 5, "answered": 1, "skipped": 0,
                "followup_no": 0, "followup_total": 2 },
  "current_question": {
    "id": "…", "kind": "main", "order_no": 2, "followup_no": 0,
    "followup_mode": "fixed", "followup_target": 2,
    "category": "技術深度",
    "text": "你在過去專案中如何處理 React 應用的效能問題？請舉一個實際例子。",
    "tts_url": "https://…/q2.mp3",
    "tts_expires_in": 300
  },
  "current_attempt": null,
  "cues": {
    "acks": [ { "text": "嗯，了解。", "tts_url": "https://…/ack-1.mp3" }, { "text": "謝謝你的分享。", "tts_url": "https://…/ack-2.mp3" } ],
    "last_question_ack": { "text": "好的，我們來聊最後一題。", "tts_url": "https://…/ack-last.mp3" },
    "silence_prompt": { "text": "這題還有要補充的嗎？", "tts_url": "https://…/silence.mp3" },
    "skip_ack": { "text": "沒關係，我們換下一題。", "tts_url": "https://…/skip.mp3" },
    "outro": { "text": "今天的面試到這裡結束，謝謝你。", "tts_url": "https://…/outro.mp3" }
  },
  "limits": { "answer_max_sec": 300, "silence_prompt_sec": 12, "heartbeat_sec": 15 },
  "started_at": "…",
  "elapsed_sec": 214,
  "paused_at": null,
  "resume_deadline": null,
  "live": null
}
```

`live` 只在 `voice_mode = live` 時有值：

```json
"live": {
  "brief_ready": true,             // 面試官簡報已產生（status 會同時變成 ready）
  "time_limit_sec": 900,           // 快速 480／標準 900／深入 1500
  "wrap_up_sec": 90,               // 剩這麼多秒時請面試官收尾
  "wrap_up_cue": "時間快到了：把目前的話題收尾，請候選人反問，然後說結語。",
  "overtime_sec": 30,              // 時間到之後最多再講這麼久：前端顯示倒數，數完強制結束
  "time_up_cue": "時間到了，等一下就會自動斷線⋯",  // 時間到的當下送給面試官，請面試官立刻道別
  "turn_count": 12, "next_seq": 12, // 已存的對話段數；重新連線時 seq 從 next_seq 接著編
  "off_task_cue": "立刻停止目前的發言⋯",   // AI 被叫去數數、重複同一句話時，前端送這段請面試官停下來
  "too_long_cue": "你這次說太久了⋯",       // 一次發言太長時的提醒
  "tools": true,                   // 有設定委派模型：AI 會呼叫 mark_topic_done／end_interview
  "topics": [ { "id": "t1", "title": "自我介紹", "category": "自我介紹" } ]
}
```

Live 場次沒有逐題的 `current_question`，`phase` 固定為 `idle`；`progress` 要等結束、切題後才有值。

`cues` 是預先合成的接話短句（依語言與風格，跨場次快取），前端在使用者按停止的**同時**播放一句 `acks`，遮住上傳與追問判斷的等待時間，不需要等 API 回應。`realtime` 模式也會帶 `cues`，作為 Realtime 失敗時的備援。

- `progress.followup_total`：這道主題目預計的追問數（`fixed`、`planned` 為確定值；`adaptive` 為上限）。前端顯示「第 2 題・追問 1／2」。
- 面試長度（快速 3／標準 5／深入 8）只計算**主題目**；預估時間會把追問算進去。

`status` 與 `phase` 決定前端能做什麼：

| status / phase | 前端畫面 | 允許的呼叫 |
|---|---|---|
| `in_progress` / `asking` | 面試官說話中，麥克風停用 | `playback-finished`、`skip`、`pause`、`end` |
| `in_progress` / `awaiting_answer` | 「輪到你了，點麥克風開始回答」 | `answers`、`skip`、`pause`、`end` |
| `in_progress` / `answering` | 錄音中、波形、「重錄」 | `complete`、`discard`、`pause`、`end` |
| `in_progress` / `finalizing` | 上傳中 | （等待 `complete` 回應） |
| `paused` | 「已暫停・計時停止」與「繼續」按鈕 | `resume`、`end` |
| `completed` / `done` | 結束，報告卡片 | `GET report` |

### 10.2 `POST /interviews`（建立場次）

新面試頁按「開始面試」時呼叫。**前端必須先取得麥克風權限才呼叫**（見 [flows.md §10](flows.md)），避免建立了場次才發現沒有麥克風。

```json
// Request
{
  "target_id": "…",
  "resume_id": "…",
  "length_mode": "standard",
  "persona": "warm",
  "language": "zh",
  "voice_mode": "scripted",       // 選填：scripted（預設）或 live
  "recording_consent": true
}
```

處理規則：

1. `recording_consent` 必須為 `true`（「開始面試」按鈕下方的說明即為告知，按下即同意；第一次面試前另外顯示一次說明）。
2. `resume_id` 省略時用目標職缺的預設履歷；可為 `null`（沒有履歷也能練）。
3. 依 `length_mode` 決定主題目數：`quick` 3、`standard` 5、`deep` 8。從題組**依順序取前 N 題**。
4. **題組題數不足時自動補題**（AI 依履歷＋職缺生成，並寫回題組），不讓使用者卡在「題數不足」。
5. 題組仍在生成中：回 `409 RESOURCE_NOT_READY`（前端在生成中本來就會停用按鈕）。
6. `voice_mode`：使用者選 `live` 就是 Live 對談（所有方案開放）；選 `scripted` 時，Realtime 可用才由後端升級為 `realtime`（目前一律 `scripted`）。
   - `live`：題組前 N 題只當「種子」存進 `live_brief.seeds`，**不建立 `session_questions`**（`questions` 回空陣列）；排 `prepare_live` 產生面試官簡報，完成後 `status = ready`。
7. 在同一交易：建立場次、寫入職缺與履歷快照、複製題目到 `session_questions`、排 TTS 工作（主題目＋開場白；接話短句已有快取就沿用）；把本次的長度／風格／語言寫回 `users.preferences`、更新 `target_jobs.last_practiced_at`。
8. 已有未結束（含暫停中）的場次：回 `409 ACTIVE_SESSION_EXISTS`，`details.session_id` 讓前端顯示「回到那場面試／結束它並開始新的」。
9. 用量超過方案限制回 `403 PLAN_LIMIT_REACHED`。

```json
// 201
{ "session": { …場次物件，status: "preparing", phase: "idle"… },
  "questions": [ { "id": "…", "order_no": 1, "category": "自我介紹" } ] }
```

前端輪詢 `GET /interviews/{id}` 直到 `status = ready`（通常 < 5 秒），期間畫面顯示「AI 準備中⋯」。題組未修改時 TTS 會重用快取。

### 10.3 `GET /interviews/active`

回傳未結束（`preparing` / `ready` / `in_progress` / `paused`）的場次物件，沒有時回 `204`。與 `GET /me` 的 `active_interview` 相同，供頁面切換時刷新。

### 10.4 `GET /interviews/{id}`

回傳場次物件。用於：頁面重新整理、從其他頁回來繼續、`409` 後重新同步。若 `phase = answering` 且距離 `current_attempt.answer_started_at` 已超過 `answer_max_sec + 30` 秒，後端先將 attempt 標記 `interrupted`、`phase` 退回 `awaiting_answer` 再回傳。

### 10.5 `POST /interviews/{id}/realtime/connect`（只限 `voice_mode = realtime`）

前端建立 `RTCPeerConnection`、加入麥克風 track（先停用）與 data channel、產生 SDP offer，交給後端代為向 Realtime API 建立連線。繼續暫停的面試時也要重新呼叫。

```json
// Request
{ "sdp_offer": "v=0\r\no=- 46117…" }
// 200
{ "sdp_answer": "v=0\r\no=- …", "realtime_call_id": "…", "expires_at": "…" }
```

後端代理 SDP 交換時一併設定 session（前端拿不到金鑰，也不能改這些設定）：

| 設定 | 值 |
|---|---|
| `model` | `REALTIME_MODEL`（例如 `gpt-realtime-2.1`） |
| `turn_detection` | `null`：模型只在前端送 `response.create` 時說話 |
| `input_audio_transcription` | 開啟，用於回答時的即時字幕（只顯示，不評分） |
| `voice` | 與 TTS 相同的聲音（`TTS_VOICE`），讓主題目與接話聲音一致 |
| `instructions` | 面試官角色、語言、風格、「只在被要求時說話、只做被要求的那件事」（見 [architecture.md §6.6](architecture.md)） |

| 錯誤 | 前端處理 |
|---|---|
| `503 REALTIME_UNAVAILABLE` | 後端已把場次 `voice_mode` 改為 `scripted`；前端不建立 WebRTC，改用 `cues` 與 `tts_url`，面試照常進行，只在對話中顯示一行「改用標準語音」 |

> SDP 交換端點與 session 設定格式以 OpenAI 官方文件為準，見 [architecture.md §11](architecture.md)。

### 10.6 `POST /interviews/{id}/start`

```json
// Request
{ "expected_version": 1 }
// 200
{ "session": { …phase: "asking"… },
  "intro": { "text": "你好，品妤！我是今天的面試官。我們開始吧。", "tts_url": "…" } }
```

前端依序播放 `intro.tts_url` 與 `current_question.tts_url`。

### 10.7 `POST /interviews/{id}/questions/{qid}/playback-finished`

```json
{ "expected_version": 2, "spoken_text": null, "fallback": null }
```

`phase: asking → awaiting_answer`，寫入 `session_questions.asked_at`（**播放紀錄的依據**）。回傳場次物件。

- `spoken_text`：只有 `realtime` 模式的追問需要帶，內容是模型實際說出的話（取自 Realtime 輸出字幕），存到 `session_questions.spoken_text`，評分時一併參考。
- `fallback`：自動播放被瀏覽器擋住時，前端顯示題目文字與「播放」按鈕；使用者看過題目後點麥克風時，前端仍先送 `playback-finished`，並帶 `"text_shown"`，後端記在 `voice_events`。

### 10.8 `POST /interviews/{id}/questions/{qid}/answers`（開始作答）

```json
// Request
{ "expected_version": 3 }
// 201
{ "attempt": { "id": "…", "attempt_no": 1, "answer_started_at": "…" },
  "ack": { "text": "嗯，了解。", "tts_url": "https://…/ack-1.mp3",
           "realtime_instructions": "用一句 10 字以內的話自然回應考生，不評論對錯、不提出新問題。" },
  "session": { …phase: "answering", state_version: 4… } }
```

前端收到後才開麥克風 track 並啟動 `MediaRecorder`。`ack` 是這題回答結束時要說的接話，**事先給好**，讓使用者按停止的瞬間就能播放：

- `scripted`：播放 `ack.tts_url`（後端從 `cues.acks` 挑一句；下一題是最後一題時給 `last_question_ack`）。
- `realtime`：前端先送 `input_audio_buffer.commit`，再送 `response.create`（帶 `ack.realtime_instructions`）。

### 10.9 `POST /interviews/{id}/attempts/{aid}/complete`（上傳回答並取得下一步）

**Headers**：`Idempotency-Key: <uuid>`（必填，前端重試時沿用同一個）

**流程**：按停止 → `POST /uploads`（`purpose = answer_audio`）→ 前端把錄音 `PUT` 到物件儲存 → 呼叫本端點。錄音不經過 API。

**Body**（JSON）：

```json
{ "upload_id": "…",
  "expected_version": 4,
  "client_started_at": "2026-10-08T07:01:10.120Z",
  "client_ended_at": "2026-10-08T07:03:52.800Z",
  "client_duration_ms": 162680,
  "end_trigger": "user_click" }
```

`end_trigger`：`user_click` / `max_duration` / `page_hide`。

處理順序：

1. 驗證狀態（`phase = answering` 且 attempt 屬於目前題目），確認 `upload_id` 的物件已存在且大小、類型符合。
2. **快速轉錄**（同步，最快的 STT 模型；經 OpenAI 用量控管，面試請求優先）。
3. 交易寫入 attempt（`saved`、`audio_key`、`quick_transcript`）、題目 `answered`、排 `transcribe_attempt`（最終轉錄，評分依據）。
4. **依追問規則決定下一步**（次數由程式計數，不靠 AI 決定次數）：

```text
主題目 M 的已問追問數 k = COUNT(session_questions WHERE parent_id = M)
mode = fixed    且 k < followup_target        → 一定追問；Follow-up Writer 依回答寫內容（逾時改用預先準備的通用追問）
mode = planned  且 還有沒問的預設追問          → 取下一個預設追問（不呼叫 AI）
mode = adaptive 且 k < followup_target        → Follow-up Decider 判斷要不要追問（3 秒逾時視為不追問）
否則                                          → 下一道主題目；沒有下一題就結束
```

5. 推進狀態；`scripted` 的追問同步合成 TTS。追問以 `session_questions`（`kind = followup`、`parent_id = M`、`followup_no = k + 1`）新增一列。

```json
// 200
{
  "attempt": { "id": "…", "status": "saved", "audio_duration_ms": 162680,
               "quick_transcript": "之前我們的商品列表頁在資料量大時會很卡⋯" },
  "next": {
    "type": "followup",
    "question": {
      "id": "…", "kind": "followup", "order_no": 2, "followup_no": 1, "followup_total": 2,
      "followup_source": "fixed_ai",
      "text": "你剛提到虛擬捲動，為什麼選它而不是分頁？",
      "delivery": "tts",
      "tts_url": "https://…/fu-2-1.mp3",
      "realtime_instructions": null
    }
  },
  "session": { …phase: "asking", state_version: 5… }
}
```

| `next.type` | 意義 | 前端動作 |
|---|---|---|
| `followup` | 追問 | `delivery = tts`：播放 `tts_url`；`delivery = realtime`：送 `response.create`（帶 `realtime_instructions`，內容是「念出以下追問⋯」）。播完送 `playback-finished`（realtime 帶 `spoken_text`） |
| `question` | 下一道主題目 | 等接話播完，再播放新題目的 `tts_url` |
| `completed` | 全部完成 | 播放 `cues.outro`（realtime 可改用 `response.create`），顯示報告卡片（評分中） |

- 追問的 `tts_url`：已合成過（例如預設追問開始時就合成）是物件儲存的預簽名網址；否則是**串流網址** `/api/v1/tts/q/{qid}?exp=&sig=`（短效 HMAC 簽章、15 分鐘），`complete` 不必等合成完成就回應。前端在接話短句播放時就預先開始緩衝，邊收邊播；串流結束後音檔存入物件儲存與快取，之後同一網址會 `302` 到檔案。瀏覽器無法邊收邊播時改下載完整檔再播。
- `attempt.quick_transcript` 用來把對話中的回答泡泡更新成文字（`scripted` 回答時只顯示波形；`realtime` 回答時已有即時字幕，這裡改成較準確的版本）。
- 報告與評分一律使用 worker 產生的最終轉錄，不使用快速轉錄或即時字幕。

`followup_source`：`fixed_ai`（固定次數、面試官寫）／`planned`（預設追問）／`adaptive_ai`（面試官判斷）／`fixed_fallback`（面試官逾時時用的通用追問，次數仍然問滿）。

**錯誤與重試**：上傳到物件儲存或呼叫本端點失敗時，前端保留錄音 Blob，以**同一個** `Idempotency-Key` 指數退避重試（1s、2s、4s，最多 5 次；上傳網址過期就重新取得），期間顯示「正在上傳你的回答⋯」；仍失敗時顯示「重新上傳」按鈕，**不得前進到下一題，也不得丟掉錄音**。

### 10.10 `POST /interviews/{id}/attempts/{aid}/discard`（重錄）

```json
{ "expected_version": 4 }
```

只允許 `phase = answering`。前端停止錄音並丟掉 Blob；後端把 attempt 標記 `discarded`、`phase` 退回 `awaiting_answer`，回傳場次物件。使用者再點麥克風即建立 `attempt_no + 1`。不限次數（被丟掉的錄音 24 小時後刪除）。

### 10.11 `POST /interviews/{id}/questions/{qid}/skip`

```json
{ "expected_version": 3 }
```

允許在 `asking` 或 `awaiting_answer`。題目標記 `skipped`，回應格式同 `complete` 的 `next` 與 `session`；前端先播放 `cues.skip_ack`（「沒關係，我們換下一題。」）再播下一題。

### 10.12 `POST /interviews/{id}/pause`、`POST /interviews/{id}/resume`

```json
// pause Request
{ "expected_version": 5, "reason": "user" }
// 200
{ "session": { "status": "paused", "paused_at": "…", "resume_deadline": "…（paused_at + 24h）", … } }
```

- `reason`：`user`（按暫停）/ `page_leave`（離開面試頁，前端在 `visibilitychange`／路由切換時送出）。心跳中斷 2 分鐘時，後端也會自動改為 `paused`（`reason = connection_lost`）。
- 暫停時若正在 `answering`：未送出的錄音丟棄（attempt 標記 `discarded`），回到 `awaiting_answer`。前端暫停畫面會說明。
- 暫停期間不計時（`paused_total_sec` 累加）；`realtime` 模式前端關閉 WebRTC。
- `resume`：`{ "expected_version": 6 }` → `status: in_progress`。若 `asked_at` 已寫入就回到 `awaiting_answer`，否則重新播放目前題目（`asking`）。`voice_mode = realtime` 時前端接著重新呼叫 `realtime/connect`。
- 超過 `resume_deadline` 呼叫 `resume` 回 `409 STATE_CONFLICT`（場次已自動結束，`GET` 會看到 `completed` 或 `aborted`）。

### 10.13 `POST /interviews/{id}/heartbeat`

```json
{ "phase": "answering", "rtc_state": "connected",
  "events": [ { "type": "autoplay_blocked", "at": "…" }, { "type": "realtime_reconnected", "at": "…" } ] }
```

→ `204`。每 15 秒一次；後端更新 `last_heartbeat_at`。`events` 是前端累積的語音事件（播放失敗、自動播放被擋、Realtime 重連或中斷），後端寫入 `voice_events`，用於調查音訊問題。`rtc_state` 只在 `realtime` 模式有值。

### 10.14 `POST /interviews/{id}/end`

前端顯示確認視窗後才呼叫（「已回答的 N 題會產生報告，還沒回答的不會評分」）。

```json
// Request
{ "expected_version": 5, "reason": "user_ended" }
// 200
{ "session": { "status": "completed", "phase": "done", … },
  "report": { "status": "processing" } }
// 沒有任何已作答題目時
{ "session": { "status": "aborted", … }, "report": null }
```

若結束時正在 `answering`，前端先送出 `complete`（保留這題）再呼叫 `end`；若無法完成，該 attempt 標記 `interrupted`，不納入評分。未作答的主題目在報告中顯示「未作答」。`realtime` 模式前端關閉 WebRTC。

`live`：前端先關閉 GPT‑Live（`session.close`）並送完剩下的對話段落再呼叫 `end`。候選人有說過話就 `completed`，報告先是 `processing`，後端排 `segment_live` 把逐字稿切成題目後才逐題評分；只有面試官說話則 `aborted`。

### 10.15 `POST /interviews/{id}/live/connect`（只限 `voice_mode = live`）

前端建立 `RTCPeerConnection`、加入麥克風 track 與 data channel `oai-events`、產生 SDP offer（等 ICE 收集完成），交給後端代為向 GPT‑Live 建立對談。開始、暫停後繼續、斷線重連都要重新呼叫。需要 `status = in_progress`（先呼叫 `start` 或 `resume`）。

```json
// Request
{ "sdp": "v=0\r\no=- …" }
// 200
{ "sdp": "v=0\r\n…", "live_session_id": "live_…", "time_limit_sec": 900, "elapsed_sec": 312, "wrap_up_sec": 90 }
```

後端送給 `POST /v1/live/sessions` 的 session：`model = LIVE_MODEL`、`instructions`（面試官簡報、職缺、履歷、風格、語言、規則）、`input`（第一次：developer「開始面試」；之後：最近 30 段對話＋developer「歡迎回來，接著剛才的話題」）、`audio.output.voice`（有設定 `LIVE_VOICE` 時）、`delegation`（有設定 `LIVE_DELEGATE_MODEL` 時，帶 `mark_topic_done`、`end_interview` 兩個工具）。

| 錯誤 | 說明 |
|---|---|
| `503 LIVE_UNAVAILABLE` | 沒有 OpenAI 金鑰（開發模式）或 GPT‑Live 連不上；前端顯示「重試」 |
| `409 LIVE_TIME_UP` | 已超過時間上限 30 秒；前端直接結束面試 |
| `409 STATE_CONFLICT` | 不是 live 場次或不在進行中 |

### 10.16 `POST /interviews/{id}/live/turns`（只限 `voice_mode = live`）

前端把 GPT‑Live 的雙方字幕依「換人說話」整理成段落，每 3 秒、暫停、結束前各送一次。同一個 `seq` 重送不會重複寫入。

```json
// Request
{ "turns": [ { "seq": 0, "role": "interviewer", "text": "你好，我是面試官⋯", "started_ms": 0, "ended_ms": 4200 },
             { "seq": 1, "role": "candidate", "text": "我是小明⋯", "started_ms": 4800, "ended_ms": 52000 } ],
  "usage_seconds": 312.4 }   // 選填：session.closed 的計費秒數，記到 llm_calls
// 204
```

只接受 `in_progress`、`paused` 的場次（暫停後補送的段落也收）；結束後回 `409 STATE_CONFLICT`。
存檔後，新答完的段落（面試官說話 → 候選人回答 → 面試官又開口，回答至少 15 字）各排一個 `live_feedback` 工作。

### 10.17 `GET /interviews/{id}/feedback`

面試畫面右側的「即時評分」。依題目模式（以及 Live 結束切完題之後）回正式評分（`evaluations`）；Live 面試中回 `live_feedback` 的參考分數，`provisional = true`。

```json
// 200
{ "provisional": false,
  "items": [ { "id": "…", "label": "第 1 題・自我介紹", "title": "請用兩分鐘介紹你自己⋯",
               "status": "done",            // pending | done | failed
               "score": 68, "strengths": ["⋯"], "improvements": ["⋯"],
               "tip": "可以這樣說：⋯" } ] }   // 正式評分是 better_answer；Live 參考分數是一句提醒
```


### 10.18 `POST /interviews/{id}/avatar/connect`

擬真人像（Simli）。後端用 `SIMLI_API_KEY` 向 Simli 換 5 分鐘內要使用的 session token 與 ICE 伺服器；瀏覽器用 P2P WebRTC 直連 Simli（訊號走 `wss://api.simli.ai`，CSP 只在有設定時放行）。場次的 `avatar` 欄位是 `"simli"` 時前端才呼叫。

```json
// 200
{ "provider": "simli", "session_token": "…", "ice_servers": [ { "urls": ["turn:…"], "username": "…", "credential": "…" } ] }
```

- 只接受 `ready`、`in_progress` 的場次；Live 的 Simli 連線最長到時間上限＋5 分鐘，依題目最長 1 小時。
- 每場最多 20 次（重新整理、暫停後繼續都算），超過回 `429 RATE_LIMITED`。
- 沒有設定或 Simli 失敗回 `503 AVATAR_UNAVAILABLE`；前端改用頭貼。
---

## 11. Reports（面試報告）

### `GET /interviews`（報告列表）

`?limit=20&cursor=…&q=Northwind`

`target_id`（選填）：只列這個職缺的報告（職缺頁的「報告」分頁），`summary` 也只算這些。

```json
{
  "summary": { "total": 6, "avg_score": 73, "best_score": 82 },
  "items": [
    { "id": "…", "ended_at": "2026-10-06T06:32:00Z",
      "target_id": "…", "job_label": "Northwind Labs・Senior Frontend Engineer",
      "answered_count": 5, "persona": "warm", "duration_sec": 840,
      "report_status": "ready", "overall_score": 82, "delta_vs_prev": 5 }
  ],
  "next_cursor": null
}
```

- 只列出已結束且有報告的場次；`report_status = processing` 的列顯示「評分中」。
- 前端依 `ended_at` 分組為「最近 7 天」「更早」。
- `delta_vs_prev` 是和**同一個目標職缺**的上一場比較；第一場為 `null`（顯示「首次」）。

### `GET /interviews/{id}/report`

```json
{
  "status": "ready",
  "session": { "id": "…", "ended_at": "2026-10-06T06:32:00Z", "persona": "warm", "language": "zh",
               "target_id": "…", "job_label": "Northwind Labs・Senior Frontend Engineer" },
  "overall_score": 82,
  "delta_vs_prev": 5,
  "summary": "你的回答很有具體數據，這是最大的優勢。下次可以加強系統設計題的結構，並少用「嗯」「應該吧」這類讓人覺得不確定的詞。",
  "dimensions": [
    { "key": "structure",  "label": "內容結構", "hint": "開頭、經過、結果是否清楚", "score": 84 },
    { "key": "depth",      "label": "專業深度", "hint": "技術細節與取捨", "score": 80 },
    { "key": "fluency",    "label": "表達流暢", "hint": "贅詞、停頓與語速", "score": 76 },
    { "key": "job_fit",    "label": "職缺契合", "hint": "回答與職缺需求的關聯", "score": 88 },
    { "key": "confidence", "label": "自信程度", "hint": "用詞是否肯定", "score": 72 }
  ],
  "metrics": { "filler_count": 7, "avg_answer_sec": 168, "speech_rate": 198, "speech_rate_unit": "chars_per_min" },
  "focus_areas": ["系統設計題用「目標 → 架構 → 流程 → 衡量」回答"],
  "progress": { "evaluated": 5, "total": 5 },
  "items": [
    {
      "question_id": "…", "order_no": 4, "category": "系統設計", "status": "answered",
      "followup_mode": "planned",
      "group": { "score": 69, "main_score": 68, "followup_avg": 70, "weights": { "main": 0.6, "followups": 0.4 } },
      "question_text": "如果要從零建立一套給 5 個產品線共用的元件庫，你會怎麼規劃？",
      "answer": {
        "attempt_id": "…",
        "transcript": "嗯⋯我會先盤點各產品線現有的元件…",
        "transcript_status": "done",
        "duration_ms": 95000,
        "has_audio": true
      },
      "evaluation": {
        "status": "done",
        "score": 68,
        "highlight": "嗯⋯我會先盤點",
        "strengths": ["有提到 design token 與 Storybook，方向正確"],
        "improvements": ["開頭的「嗯⋯」和「應該會用吧」讓回答聽起來不確定"],
        "better_answer": "我會分四步：第一，訪談 5 個產品線…"
      },
      "followups": [
        { "question_id": "…", "followup_no": 1, "followup_source": "planned",
          "question_text": "為什麼選 monorepo，而不是讓各產品線各自維護？",
          "answer": { "attempt_id": "…", "transcript": "…", "has_audio": true },
          "evaluation": { "status": "done", "score": 66, "strengths": ["…"], "improvements": ["…"], "better_answer": "…" } },
        { "question_id": "…", "followup_no": 2, "question_text": "上線後你會用什麼指標判斷元件庫成功？", "answer": { … }, "evaluation": { … } }
      ]
    }
  ]
}
```

- `status`：`processing` / `ready` / `failed`。`processing` 時前端顯示「AI 正在逐題轉錄和評分，通常不到一分鐘。完成後會通知你，可以先去做別的事。」與骨架；已完成的題目可先顯示。
- `evaluation.status = needs_review` 時，`review_reason` 說明原因（例如「錄音幾乎沒有聲音」），前端提供「重新評分」。
- `status = skipped` 的題目顯示「已跳過」，沒有 `answer` 與 `evaluation`。
- **每個子題目（追問）獨立評分、獨立給建議**；評分時會把主題目和前面的追問當作上下文，但分數只看這一題的回答。
- **整組分數**（`group.score`）= 主題目 × 60% ＋ 追問平均 × 40%（權重可設定，存在 `question_group_scores.weights`）；沒有追問的題目，整組分數就是主題目分數。
- **總分** = 已作答主題目的整組分數平均，由程式計算，不讓模型算。

### `GET /interviews/{id}/report/events`（SSE）

```
event: snapshot
data: {"evaluated":2,"total":5}

event: evaluation_done
data: {"question_id":"…","score":86}

event: report_ready
data: {"overall_score":82}
```

實作：worker 完成評分或報告時發布到 Redis Pub/Sub `ai:evt:report:{session_id}`；持有 SSE 連線的 API 實例訂閱該頻道後轉送。SSE 建立後先送一次 `snapshot`，避免漏掉訂閱前的事件。

連線最長 120 秒；斷線或 Redis 不可用時改為輪詢 `GET report`。使用者離開報告頁時，前端仍以輕量輪詢 `GET /interviews?limit=1` 偵測完成，並顯示「報告完成了」通知。

### `GET /interviews/{id}/answers/{aid}/audio`

`{ "url": "https://…", "expires_in": 300 }`。音訊超過保留期限回 `410 GONE`（前端隱藏「聽我的錄音」按鈕）。

### `POST /interviews/{id}/report/add-to-set`

```json
// Request：不給 session_question_ids 時，預設加入全部分數 < 80 的題目
{ "session_question_ids": ["…", "…"] }
// 200
{ "target_id": "…", "added": 2, "skipped_duplicates": 0 }
```

加入該場面試所屬目標職缺的題組（`source = report`），並移到題組**最前面**，下次面試優先練。

### `POST /interviews/{id}/questions/{qid}/re-evaluate`

只允許 `evaluation.status in (failed, needs_review)`，每題最多 2 次。`202`。

### `DELETE /interviews/{id}`

前端顯示確認視窗後呼叫。`204`。刪除場次、作答、評分、報告與所有音訊檔。

---

## 12. 前端體驗約定（UX contract）

這些規則讓「最少步驟就能練習」成立，前後端都要遵守：

| 規則 | 說明 |
|---|---|
| 一個主要動作 | 每個畫面只有一個實心主按鈕（新面試頁是「開始面試」；沒有目標職缺時是「貼上職缺內容」） |
| 記住上次設定 | 新面試頁預設選上次練習的目標職缺、履歷、長度、風格、語言（`preferences`、`last_practiced_at`） |
| 不要求先填資料 | 註冊後直接能練；履歷選填；經歷技能從履歷讀，不另外填表 |
| 自動準備 | 加入目標職缺 → 自動出題＋面試建議；題數不足 → 開始時自動補題 |
| 進度可見 | 所有非同步工作都顯示「AI 正在⋯」與骨架，完成時通知 |
| 可以後悔 | 錄音中可「重錄」；面試可暫停、24 小時內繼續；刪除目標職缺前需確認 |
| 危險操作要確認 | 結束面試、刪除報告、刪除全部紀錄、刪除帳號都要確認視窗，並說明後果 |
| 不讓錯誤擋路 | Realtime 失敗自動改用串接式語音；上傳失敗保留錄音並重試；`409` 先同步狀態，不跳錯誤 |
| 按停止就有回應 | 接話短句事先給好（`cues`、`answers` 回應的 `ack`），按停止的瞬間就播放，不等 API |
| 一次只有一場面試 | 有未結束的面試時，用「繼續／結束並開始新的」選擇取代錯誤訊息 |

---

## 13. Admin

### `POST /admin/jobs/import`

需要 `admin` 角色。用於合作夥伴提供的職缺或 ATS 公開職缺 API（例如 Greenhouse、Lever）。Body 為職缺陣列（`company_name`、`title`、`location_text`、`summary`、`duties`、`requirements`、`tags`、`source_site`、`source_url`、`external_ref`、`posted_at`、`city`、`work_mode`、`is_foreign`、`work_language`、`category_code`），以 `(source_site, external_ref)` upsert。回 `{ "inserted": 10, "updated": 2 }`，並排程計算 embedding。

### `GET /admin/jobs/review-queue`

ETL 抓回、但信心不足或驗證失敗的職缺（`review_status = pending_review`）。

```json
{ "items": [ { "id": "…", "title": "Backend Engineer", "company_name": "…", "source_url": "https://…",
               "category": { "code": "backend" }, "ai_confidence": 0.58,
               "review_reasons": ["分類信心低", "公司名稱與網址網域不一致"], "fetched_at": "…" } ],
  "next_cursor": null }
```

### `PATCH /admin/jobs/{id}/review`

```json
{ "review_status": "published", "category_code": "backend", "seniority": "senior", "note": "已確認" }
// review_status：published / rejected / closed
```

### `GET /admin/job-ingest-runs`

每次 ETL 的查詢條件、抓回數、通過驗證數、自動上架數、送審數、失效下架數、成本，方便追蹤資料品質。

---

## 14. 背景工作一覽（非 HTTP，供實作參考）

工作以 arq 執行（Redis broker），並寫入 PostgreSQL `background_jobs` 作 outbox，見 [architecture.md §4.3.3](architecture.md)。

| kind | 佇列 | 觸發 | 結果 |
|---|---|---|---|
| `parse_resume` | default（限制同時數量） | `POST /resumes` | `resumes.parsed_json`、`analysis_json`、`embedding`；接著排 `compute_matches`；第一份履歷時補到目標職缺並排 `generate_prep` |
| `parse_job` | default | `POST /targets`（貼上 JD） | `job_posts` 欄位、`embedding`；接著排 `generate_questions(initial)` 與 `generate_prep` |
| `compute_matches` | default | 履歷解析完成、設為主要、職缺匯入 | `job_matches`；清除 `ai:cache:jobs:{resume_id}:*` |
| `generate_prep` | default | 加入目標職缺（第一次分析）、換履歷、`prep/analyze` | 更新 `interview_preps` 分析欄位；附加 `prep_likely_questions`、`prep_checklist_items`（不刪除） |
| `extend_prep` | default | `likely-questions/generate`、`checklist/generate` | 附加 `prep_likely_questions` 或 `prep_checklist_items`；`prep_generations` 記錄結果 |
| `generate_questions` | default | 加入目標職缺（`initial`，8 題）、`POST …/questions/generate`、開始面試時題數不足（同步補題） | `question_set_items`；`question_sets.status = ready` |
| `build_rubric` | default | 使用者新增／修改題目、從建議或報告加入題目 | `question_set_items.rubric` |
| `synthesize_tts` | **interactive** | `POST /interviews` | 主題目與開場白 TTS（`session_questions.tts_audio_key`）；接話短句缺快取時一併合成；全部完成後場次改為 `ready` |
| `transcribe_attempt` | **interactive** | `complete`（主題目與追問都有自己的 attempt） | `answer_attempts.final_transcript`；接著排 `evaluate_attempt` |
| `evaluate_attempt` | default | 轉錄完成 | `evaluations`（主題目、追問各自一筆）；發布 `evaluation_done`；若場次已結束且全部完成，排 `build_report` |
| `build_report` | default | 最後一題評分完成（持有 `ai:lock:report:{session_id}`） | `question_group_scores`（每道主題目的整組分數）、`interview_reports`；發布 `report_ready` |
| `ingest_jobs` | default | 排程（每日，依分類查詢） | 用 OpenAI 網路搜尋取得職缺 → 驗證 → 分類 → 上架或送審；寫 `job_ingest_runs` |

排程工作（arq cron，由 `default` worker 中的一個實例執行）：

| 名稱 | 頻率 | 結果 |
|---|---|---|
| `sweep_outbox` | 每 30 秒 | 重新投遞未投遞或在 Redis 遺失的工作 |
| `pause_lost_sessions` | 每分鐘 | 心跳中斷 2 分鐘的面試改為 `paused`（不是作廢） |
| `expire_paused_sessions` | 每 10 分鐘 | 暫停超過 24 小時的面試自動結束；有作答就排 `build_report` |
| `purge_expired_audio` | 每日 | 刪除超過保留期限的音訊、被重錄丟掉的錄音、沒被使用的上傳物件 |
| `ingest_jobs` | 每日 | 職缺 ETL（見 [architecture.md §12](architecture.md)） |
| `verify_jobs` | 每日 | 重新檢查已上架職缺：原始網址失效或刊登超過 30 天就下架 |
| `audit_job_quality` | 每日 | AI 抽查已上架職缺的分類與內容；異常彙整成**每日一封摘要信**寄給管理員，並放進待審清單 |
| `maintain_partitions` | 每日 | 建立下個月分區、刪除過期分區、清除 30 天前完成的工作列 |
