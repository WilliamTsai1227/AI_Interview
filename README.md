# AI Interview

針對目標職缺反覆練習的 AI 語音模擬面試。規格書在 [spec/](spec/)：[architecture.md](spec/architecture.md)、[api.md](spec/api.md)、[postgresql.md](spec/postgresql.md)、[flows.md](spec/flows.md)，UI 原型是 [spec/AI Interview.html](spec/AI%20Interview.html)。每個產品功能的用途、用法和測試方式在 [spec/features/](spec/features/README.md)。

| 部分 | 技術 |
|---|---|
| 前端 | 原生 HTML / CSS / JavaScript（ES Modules，無建置步驟）；畫面一律用 DOM API 建立，不使用 `innerHTML` |
| 後端 | FastAPI＋asyncpg，**手寫參數化 SQL**（不使用 ORM）；arq worker（Redis）＋PostgreSQL outbox |
| 資料 | PostgreSQL 16＋pgvector、Redis 7、S3 相容物件儲存（開發用 MinIO） |
| AI | OpenAI（文字 LLM、STT、TTS）；**沒有設定金鑰時使用本機假資料**，整個流程仍可走完 |

## 一行啟動（Docker）

```bash
docker compose up -d --build
```

打開 <http://localhost:8009>，註冊一個帳號就能開始用。

- 會啟動 `db`、`redis`、`minio`、`migrate`（建表，跑完就結束）、`api`（同時提供前端）、`worker`。
- 要用 OpenAI 或 Google 登入：`cp backend/.env.example backend/.env` 後填金鑰，再 `docker compose up -d` 重新套用。沒有 `.env` 也能跑（開發模式）。每個變數的意思見下方〈環境變數〉。
- 看 log：`docker compose logs -f api worker`；停止：`docker compose down`（加 `-v` 會一併刪除資料）。
- 改了程式碼要重新 build：`docker compose up -d --build api worker`。

## 用 k3s 部署（Kubernetes）

除了 docker compose，也可以部署到本機 Lima VM 裡的 k3s（輕量版 Kubernetes）。api 有 2 個 Pod、滾動更新不停機，worker 依佇列拆成兩個 Deployment。設定檔、部署步驟和常用指令見 [deploy/k3s/README.md](deploy/k3s/README.md)；從零開始（建 Lima VM、裝 kubectl、KUBECONFIG 連線、打包 image 上去）的完整教學見 [spec/deploy/k3s_deploy.md](spec/deploy/k3s_deploy.md)。

```bash
# 第一次才需要：安裝 kubectl（Mac 預設沒有，出現 command not found: kubectl 就是少這個）
brew install kubectl

# 第一次才需要：讓 Mac 上的 kubectl 連到 k3s（Lima VM 要先裝好 k3s）
mkdir -p ~/.kube
limactl shell k3s sudo cat /etc/rancher/k3s/k3s.yaml > ~/.kube/k3s.yaml

export KUBECONFIG=~/.kube/k3s.yaml
kubectl get nodes                  # 確認 lima-k3s 是 Ready
./deploy/k3s/deploy.sh             # 完成後打開 http://localhost:8009（跟 docker compose 同一個網址）
```

小提醒：

- `export KUBECONFIG=...` 只對目前的終端機有效；想永久生效，把那一行加進 `~/.zshrc`。
- 如果 `kubectl get nodes` 連不上，先看 `grep server ~/.kube/k3s.yaml`（預設 `https://127.0.0.1:6443`，需要 Lima 有轉發 6443 埠），並用 `limactl list` 確認 VM 在跑。
- 不想裝 kubectl 的話，也可以直接在 VM 裡執行：`limactl shell k3s sudo k3s kubectl get nodes`。

## 環境變數

後端的設定都放在 `backend/.env`（範本是 [backend/.env.example](backend/.env.example)，複製一份再改）。**沒寫的變數會用程式裡的預設值**（[backend/app/core/config.py](backend/app/core/config.py)），所以 `.env` 只需要寫你想改的。

改完 `.env` 要讓容器重新讀取：

```bash
docker compose up -d api worker     # 只用 restart 不會讀到新的 .env
```

> **兩個容器都要重啟**：網頁和 API 跑在 `api`，但履歷解析、出題、評分、職涯分析這些背景工作跑在 `worker`。AI 相關的設定大多是 `worker` 在用。

> **用 Docker 跑時，有幾個變數 `.env` 寫了也沒用**：[docker-compose.yml](docker-compose.yml) 會直接指定 `DATABASE_URL`、`REDIS_URL`、`S3_ENDPOINT`、`S3_PUBLIC_ENDPOINT`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`S3_BUCKET`、`BASE_URL`、`FRONTEND_DIR`，讓容器之間用服務名稱互連。要改這些，請改 `docker-compose.yml`。下表標「Docker 固定」的就是這些。

### 基本與網址

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `ENV` | `dev` | 執行環境。`dev`（開發）時限制比較寬鬆：每月面試次數不設上限，登入、職涯分析、建立面試的次數上限也放寬。**正式環境請改成 `prod`**（`dev` 以外的值都算正式環境）。 |
| `BASE_URL` | `http://localhost:8009` | 網站對外的網址。Google 登入的回呼網址會用它組出來，MinIO 也只允許這個網址的瀏覽器上傳檔案。正式環境要改成你的網域，例如 `https://interview.example.com`。（Docker 固定） |
| `FRONTEND_DIR` | `../frontend` | 前端檔案放在哪個資料夾。API 會順便提供這些網頁。一般不用改。（Docker 固定） |

### 資料庫與 Redis

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `DATABASE_URL` | `postgresql://ai:ai@localhost:5434/ai_interview` | PostgreSQL 的連線位址：帳號 `ai`、密碼 `ai`、資料庫 `ai_interview`。本機開發連 Docker 開出來的 5434 埠。（Docker 固定） |
| `DB_POOL_MIN` | `2` | 資料庫連線池最少保留幾條連線。 |
| `DB_POOL_MAX` | `10` | 資料庫連線池最多開幾條連線。同時使用的人很多、出現等連線的情況時再調高。 |
| `REDIS_URL` | `redis://localhost:6381/0` | Redis 的連線位址。Redis 負責背景工作佇列、即時通知、次數限制、短期快取。（Docker 固定） |
| `WORKER_DRAIN_SECONDS` | `0` | worker 收到關閉訊號（部署換版）後，最多等進行中的背景工作幾秒，沒做完的交還給新的 worker。`0` 表示等到工作的時限（面試相關 300 秒、其他 600 秒），k3s 用這個。docker compose 是先關舊的再開新的，等太久佇列會停擺，所以固定成 45 秒。 |

### 檔案儲存（S3／MinIO）

履歷和錄音不經過 API，由瀏覽器直接上傳到 S3 相容的儲存空間。開發時用本機的 MinIO，正式環境可以換成 AWS S3 或其他 S3 相容服務。

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `S3_ENDPOINT` | `http://localhost:9100` | 後端連 S3／MinIO 的位址。（Docker 固定，容器內用 `http://minio:9000`） |
| `S3_PUBLIC_ENDPOINT` | 空白（＝`S3_ENDPOINT`） | **瀏覽器**看到的 S3 位址。上傳和下載用的預簽名網址會用這個位址產生，所以必須是使用者的瀏覽器連得到的網址。安全標頭（CSP）也只放行這個來源。（Docker 固定） |
| `S3_REGION` | `us-east-1` | S3 區域。MinIO 隨便填都可以；AWS S3 要填 bucket 所在的區域。 |
| `S3_ACCESS_KEY` | `minioadmin` | S3 帳號（存取金鑰）。**正式環境一定要換掉。**（Docker 固定） |
| `S3_SECRET_KEY` | `minioadmin` | S3 密碼（私密金鑰）。**正式環境一定要換掉。**（Docker 固定） |
| `S3_BUCKET` | `ai-interview` | 檔案放在哪個 bucket（資料夾）。不存在時 API 啟動時會自動建立。（Docker 固定） |

### 登入與安全

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `JWT_SECRET` | `dev-secret-change-me` | 簽發登入憑證、面試語音網址簽章用的密鑰。**正式環境一定要換成一長串隨機字**（例如 `openssl rand -hex 32` 產生的值）。換掉後所有人都要重新登入。 |
| `ACCESS_TOKEN_MINUTES` | `15` | 登入憑證（access token）幾分鐘過期。過期後前端會自動用 refresh token 換新的，使用者不會感覺到。 |
| `REFRESH_TOKEN_DAYS` | `30` | 「保持登入」幾天。超過這個天數沒用，就要重新登入。 |
| `COOKIE_SECURE` | `false` | 登入用的 Cookie 是否只在 HTTPS 傳送。**正式環境（HTTPS）請設 `true`**；本機用 http 時保持 `false`，否則會登入不了。 |
| `GOOGLE_CLIENT_ID` | 空白 | Google 登入的用戶端 ID。跟下面的密鑰都有填，登入頁才會出現「使用 Google 繼續」。設定方式見下方〈Google 登入〉。 |
| `GOOGLE_CLIENT_SECRET` | 空白 | Google 登入的用戶端密鑰（`GOCSPX-` 開頭）。要跟上面的 Client ID 是同一組；對不起來時 Google 會回 `invalid_client`。 |
| `ADMIN_GOOGLE_EMAILS` | 空白 | 可以進管理後台（`/#admin`）的帳號 Email，逗號分隔。還要「這次是用 Google 登入」並輸入下面的後台帳密才進得去；同一個帳號用密碼登入看不到後台。三個管理後台變數任一留白 → 後台關閉。 |
| `ADMIN_CONSOLE_USERNAME` | 空白 | 管理後台的帳號（Google 登入後還要再輸入一次）。 |
| `ADMIN_CONSOLE_PASSWORD` | 空白 | 管理後台的密碼。用長一點的隨機字串（`openssl rand -base64 24`）。換掉後，已經進後台的人會立刻被登出。密碼錯 5 次鎖 15 分鐘。 |
| `ADMIN_CONSOLE_MINUTES` | `30` | 輸入後台密碼後可以用幾分鐘，之後要重新輸入。 |
| `GOOGLE_REDIRECT_URI` | 空白（＝`BASE_URL` + `/api/v1/auth/google/callback`） | Google 登入完成後導回來的網址。一般留空即可，會自動用 `BASE_URL` 組出來。必須跟 Google Cloud 上填的「已授權的重新導向 URI」完全一樣。 |
| `DEMO_LOGIN_ENABLED` | `false` | 本機 Demo 登入。設成 `true` 且 `ENV=dev` 時，登入頁才會出現「Demo 登入」，進入固定的示範帳號（不走 Google）。**`ENV` 不是 `dev` 時即使設成 `true` 也不會開啟**，API 啟動時會記一筆警告。見〈本機 Demo〉。 |

### OpenAI 與 AI 模型

模型的選擇考量、每個模型用在哪些功能，請看下一節〈AI 模型與推理強度〉。

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `OPENAI_API_KEY` | 空白 | OpenAI 金鑰。**沒有填時整個網站改用本機假資料**（開發模式），所有流程都走得完，但題目、評分都是假的。 |
| `LLM_MODEL_REASONING` | `gpt-6.2-sol` | 「需要想清楚」的工作用的模型：出題、評分、面試建議、職涯分析。 |
| `LLM_MODEL_FAST` | `gpt-6.1-terra` | 「要快、要便宜」的工作用的模型：面試中的追問、解析履歷和職缺、評分規準、報告總結、追加建議。 |
| `LLM_EFFORT_REASONING` | `low` | 上面 reasoning 模型的推理強度。 |
| `LLM_EFFORT_FAST` | `none` | 上面 fast 模型的推理強度。 |
| `LLM_TIMEOUT_REASONING` | `150` | reasoning 模型每次呼叫最多等幾秒，超過就算失敗（會重試）。 |
| `LLM_TIMEOUT_FAST` | `60` | fast 模型每次呼叫最多等幾秒。（面試中的追問另外有 3 秒上限，見 `FOLLOWUP_TIMEOUT_SEC`） |
| `STT_MODEL_FAST` | `gpt-transcribe` | 語音轉文字（快速版）。面試中使用者講完話時馬上轉一份文字，讓 AI 決定要不要追問。 |
| `STT_MODEL` | `gpt-transcribe` | 語音轉文字（準確版）。每題回答完後在背景再轉一次，評分和報告都以這份為準。 |
| `TTS_MODEL` | `gpt-realtime-2.1-mini` | 文字轉語音：面試官 Ava 念題目、念追問的聲音。填 `gpt-realtime-*` 時用 Realtime 語音模型照稿念（語調比 `gpt-4o-mini-tts` 自然，後者 2027-01-06 停用），後端即時編碼成 mp3。 |
| `TTS_VOICE` | `marin` | Ava 的聲音。官方建議最自然的是 `marin`（女聲）或 `cedar`（男聲）。換聲音後，舊的語音快取不會再被使用，會重新產生。 |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | 把履歷和職缺轉成「向量」的模型，目前只存進資料庫，給之後的職缺契合度計算用（尚未實作）。 |
| `REALTIME_MODEL` | `gpt-realtime-2.1` | 即時語音面試用的模型。**目前沒有使用**（即時語音尚未實作）。 |

### 面試與流量

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `ANSWER_MAX_SEC` | `300` | 每一題最多能回答幾秒（5 分鐘），時間到會自動結束錄音。 |
| `SILENCE_PROMPT_SEC` | `12` | 錄音中使用者安靜超過幾秒，Ava 會用語音提醒一次（例如請使用者開始回答）。 |
| `HEARTBEAT_SEC` | `15` | 面試中前端每幾秒回報一次「我還在」。超過 2 分鐘沒回報（例如關掉分頁、斷線），面試會自動暫停，之後可以繼續。 |
| `FOLLOWUP_TIMEOUT_SEC` | `3.0` | 面試中產生追問最多等幾秒。超過就改用備用追問（題庫裡預先寫好的追問，沒有的話用通用追問），不讓使用者乾等。 |
| `GROUP_WEIGHT_MAIN` | `0.6` | 一題的分數裡，主題目佔多少比重（0.6＝60%），其餘 40% 由追問平均。 |
| `MAX_LIVE_INTERVIEWS` | `200` | 全站同時進行中的面試最多幾場。滿了新的面試會請使用者稍候，避免 OpenAI 用量爆掉。 |
| `OPENAI_CONCURRENCY` | `32` | 每個模型同時最多送幾個請求給 OpenAI。 |
| `OPENAI_RESERVED_RATIO` | `0.3` | 上面的名額保留幾成給「面試中」的呼叫（追問、語音）。背景工作（出題、解析）最多只能用剩下的 7 成，確保正在面試的人不會因為背景工作太多而卡住。 |

### 上傳限制

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `RESUME_MAX_COUNT` | `3` | 每個帳號最多保留幾份履歷。每份只解析一次，出題、評分、面試建議、求職準備都共用解析結果。滿了要先刪除一份才能再上傳。 |
| `RESUME_MAX_BYTES` | `10485760`（10 MB） | 履歷檔案大小上限。 |
| `AUDIO_MAX_BYTES` | `15728640`（15 MB） | 每段回答錄音的大小上限。 |
| `RESUME_MAX_PAGES` | `10` | PDF 履歷最多讀幾頁，超過的頁數會被忽略。 |

### 求職準備：讀取 GitHub 作品集

職涯分析前，後端會用 GitHub API 實際讀取使用者作品集裡的 repo（README、完整目錄、設定檔、主要原始碼、最近 commit），交給 AI 審閱。說明見 [spec/features/career-plan.md](spec/features/career-plan.md)。

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `GITHUB_TOKEN` | 空白 | GitHub 存取權杖。**正式環境一定要設**：沒設時整台伺服器（所有使用者共用同一個 IP）每小時只能呼叫 GitHub API 60 次，每個 repo 要 4 次，大約每小時 5 次分析就用完；設了之後是 5,000 次。用完時會改用該 repo 上次讀到的結果，沒有的話畫面會標「讀取失敗」。建立方式：GitHub → Settings → Developer settings → Fine-grained tokens，權限只要 Public repositories（唯讀）。 |
| `PORTFOLIO_MAX_REPOS` | `5` | 一次分析最多深入讀幾個 repo，超過的會標「未讀取」。每多一個 repo 就多一次 reasoning 呼叫（約 4 萬 input tokens）。 |
| `PORTFOLIO_REPO_CHARS` | `120000` | 每個 repo 最多讀多少字的設定檔＋原始碼（README 另計，最多 1.5 萬字）。調高讀得更完整，但更慢更貴；單一檔案最多讀 1 萬字。 |

### 功能開關

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `RATE_LIMITS_ENABLED` | `true` | 次數限制（登入、註冊、出題、建立面試等的每小時上限）。**只給效能測試環境用**：設 `false` 會關掉所有次數限制，但只有 `ENV=dev` 時才有效，正式環境設了也不會關。見 [test/performance](test/performance/README.md)。 |
| `FEATURE_JOB_SEARCH` | `false` | 職缺搜尋頁。第一版先關閉：側邊欄、選單、全站搜尋都看不到，搜尋 API 回 404。改成 `true` 並重啟 `api` 就會打開。 |

### 職缺爬蟲排程（`data/scheduler/.env`）

爬蟲排程讀的是自己資料夾裡的 `.env`（範本 [data/scheduler/.env.example](data/scheduler/.env.example)），跟後端分開。目前沒有使用平台職缺，平常不需要設定。

| 變數 | 預設值 | 白話說明 |
|---|---|---|
| `DATABASE_URL` | `postgresql://ai:ai@localhost:5434/ai_interview` | 爬到的職缺要寫進哪個資料庫。 |
| `OPENAI_API_KEY` | 空白 | 有填才會用 AI 整理職缺摘要與重點。 |
| `CRAWLER_SUMMARIZE` | `true` | 是否用 AI 整理摘要（需要上面的金鑰）。 |
| `CRAWLER_SUMMARY_MODEL` | `gpt-6.1-terra` | 整理摘要用的模型。 |
| `CRAWLER_USER_AGENT` | 範例字串 | 爬蟲對網站自我介紹的名稱和聯絡方式，請改成你的網域和信箱。 |
| `CRAWLER_DELAY_SEC` | `2` | 每次抓網頁之間等幾秒，避免對網站造成負擔。 |
| `CRAWLER_MAX_PAGES_PER_SITE` | `60` | 每個公司網站最多抓幾頁。 |
| `CRAWLER_MAX_JOBS_PER_SITE` | `50` | 每個公司網站最多存幾筆職缺。 |
| `SOURCES_FILE` | 空白（＝`data/job_crawlers/sources/companies.json`） | 要爬的公司清單檔案。 |
| `CRAWL_AT` | `02:00` | 每天幾點自動爬，多個時間用逗號分隔，空白＝不排程。 |
| `VERIFY_AT` | `04:00` | 每天幾點檢查已存的職缺是否還在招募。 |
| `VERIFY_LIMIT` | `300` | 每次最多檢查幾筆職缺。 |
| `RUN_ON_START` | `false` | 啟動排程時是否先立刻爬一次。 |

## AI 模型與推理強度

### 為什麼分成兩種模型

AI 工作的需求不一樣：有的要快（使用者正在等），有的要準（影響評分可信度）。所以程式把文字模型分成兩「級」，每級可以各自換模型和推理強度：

| 級別 | 設定 | 預設模型 | 預設推理強度 | 選擇考量 |
|---|---|---|---|---|
| **fast**（快速） | `LLM_MODEL_FAST`、`LLM_EFFORT_FAST` | `gpt-6.1-terra` | `none` | 面試中的追問必須在 4 秒內回應，所以要小模型＋幾乎不思考。其他「照內容整理」的工作（解析履歷、職缺）也不需要深度推理，用便宜的小模型就夠。 |
| **reasoning**（推理） | `LLM_MODEL_REASONING`、`LLM_EFFORT_REASONING` | `gpt-6.2-sol` | `low` | 出題、評分、面試建議直接影響使用者對產品的信任，要用能力較強的模型。這些都在背景執行，使用者可以等，所以慢一點沒關係；推理強度用 `low` 是在品質和速度之間取平衡。 |

### 每個功能用哪個模型

| 功能 | 什麼時候執行 | 級別 | 預設模型 | 使用者在等嗎 | 目前實測耗時 |
|---|---|---|---|---|---|
| 面試中的即時追問 | 使用者每回答完一題 | fast | `gpt-6.1-terra` | **是，正在面試** | 約 2.5–3.2 秒，上限 4 秒 |
| 解析職缺 | 貼上職缺、按「依新內容重新出題」 | fast | `gpt-6.1-terra` | 間接（解析完才開始出題） | 約 5 秒 |
| 解析履歷 | 上傳履歷 | fast | `gpt-6.1-terra` | 否，背景 | 約 12 秒 |
| 評分規準 | 每題出好之後，替它準備評分標準 | fast | `gpt-6.1-terra` | 否，背景 | 約 11 秒 |
| 面試報告總結 | 每題評分完後，彙整整場的總評 | fast | `gpt-6.1-terra` | 等報告時 | 約 3 秒 |
| 追加建議 | 面試建議頁的可能題目／準備清單按「再多產生」 | fast | `gpt-6.1-terra` | **是** | 尚無紀錄 |
| 出題 | 加入目標職缺、題庫頁按「生成題目」、按「依新內容重新出題」 | reasoning | `gpt-6.2-sol` | 否，背景 | 約 40 秒 |
| 回答評分 | 每題回答完後在背景評分（面試進行中就開始） | reasoning | `gpt-6.2-sol` | 等報告時 | 約 11 秒／題 |
| 面試建議分析 | 加入目標職缺、換履歷、按「重新分析」 | reasoning | `gpt-6.2-sol` | 否，背景 | 約 22 秒 |
| 作品集 repo 審閱 | 求職準備分析前，每個 GitHub repo 一次（同時進行；程式碼沒變時 7 天內沿用結果） | reasoning | `gpt-6.2-sol` | 是（畫面會顯示進度） | 約 25 秒／repo，每次約 4 萬 input tokens |
| 求職準備分析 | 求職準備頁選好履歷和 1–5 個職缺後按「開始分析」 | reasoning | `gpt-6.2-sol` | 是（畫面會顯示進度） | 約 25 秒（加上讀作品集共約 1 分鐘） |

> 耗時來自資料庫 `llm_calls` 表的實際紀錄（2026 年 10 月，樣本數不多），僅供參考。每次 AI 呼叫的模型、耗時、token 數都會記在這張表。

語音和向量用的是專用模型，跟上面三級無關：

| 功能 | 設定 | 預設模型 | 考量 |
|---|---|---|---|
| Ava 念題目、念追問 | `TTS_MODEL`、`TTS_VOICE` | `gpt-realtime-2.1-mini`、`marin` | 語音對話模型照稿念，語調比 TTS 模型自然；可以用文字指示語氣（溫和、真實、嚴格三種面試官）。追問用串流播放，約 3 秒開始出聲。 |
| 面試中快速轉文字 | `STT_MODEL_FAST` | `gpt-transcribe` | 要快，讓 AI 盡快決定要不要追問。 |
| 每題回答後準確轉文字 | `STT_MODEL` | `gpt-transcribe` | 評分以這份為準，所以用較準的模型；在背景執行，慢一點沒關係。 |
| 履歷、職缺轉向量 | `EMBEDDING_MODEL` | `text-embedding-3-small` | 便宜。目前只存起來，給之後的契合度計算用。 |

### 推理強度是什麼

推理強度決定模型回答前「先想多久」。想越久通常越準，但越慢、越貴（思考也算 token 費用）。只有 GPT-5、GPT-6 系列這類推理模型才有這個設定。6 系列沒有 `minimal`：`gpt-6.2-sol` 最低是 `low`，`gpt-6.1-terra` 最低是 `none`。

| 強度 | 白話說明 | 速度與費用 | 適合 |
|---|---|---|---|
| `none`（舊模型是 `minimal`） | 幾乎不思考，直接回答 | 最快、最便宜 | 照格式整理、抽資料、即時回應（追問） |
| `low` | 先想一小段再回答 | 快 | 需要一點判斷的工作：出題、評分、分析 |
| `medium` | 想得比較完整 | 中等，明顯變慢 | 需要多步驟推理的工作；本專案目前沒有用到 |
| `high` | 想很久 | 最慢、最貴 | 很難的推理問題；本專案目前沒有用到 |

**這三種寫法的結果不一樣，要特別注意：**

| `.env` 的寫法 | 結果 |
|---|---|
| 整行不寫（例如沒有 `LLM_EFFORT_FAST` 這行） | 用程式預設值：fast＝`none`、reasoning＝`low` |
| 寫了值（例如 `LLM_EFFORT_FAST=low`） | 用你寫的值 |
| 留空白（例如 `LLM_EFFORT_FAST=`） | **不送推理強度**，改用 OpenAI 模型自己的預設（GPT-6 系列多半是 `medium`），會明顯變慢、變貴。不建議。 |

### 調整推理強度會影響哪些功能

| 改這個設定 | 會影響 | 調高（例如 `none`→`low`） | 調低 |
|---|---|---|---|
| `LLM_EFFORT_FAST` | 即時追問、解析履歷、解析職缺、評分規準、報告總結、追加建議 | 解析比較不容易放錯欄位、追加建議比較不重複；但**追問會變慢**，容易超過 4 秒上限而改用備用追問（題目比較不貼合使用者剛才的回答） | 已經是最低（`none`） |
| `LLM_EFFORT_REASONING` | 出題、回答評分、面試建議、求職準備分析 | 題目更貼近職缺、評分理由更完整；但出題和報告要等更久、費用增加 | `gpt-6.2-sol` 已經是最低（`low`）；要更快只能換成 terra 這類快速模型，但題目和評分容易變得空泛 |

> 即時追問和其他 fast 功能共用 `LLM_EFFORT_FAST`，目前無法只調其中一個。如果想讓背景的解析用 `low`、追問維持 `none`，需要把設定拆開。

## 本機開發（API 在本機跑，可自動重載）

需要 Docker 與 Python 3.12+。

```bash
# 1. 只啟動基礎設施：PostgreSQL（5434）、Redis（6381）、MinIO（9100，主控台 9101）
docker compose up -d db redis minio

# 2. 後端環境
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env            # 要用真的 AI 就填 OPENAI_API_KEY

# 3. 建立資料表
.venv/bin/python -m app.core.migrate

# 4. 啟動 API（同時提供前端）與 worker（兩個終端機）
.venv/bin/uvicorn app.main:app --port 8009 --reload
.venv/bin/python -m app.workers.main
```

打開 <http://localhost:8009>。API 文件在 <http://localhost:8009/api/v1/docs>。

### Google 登入（選用）

1. Google Cloud Console → API 和服務 → OAuth 同意畫面：設定應用程式名稱、支援 Email；測試階段把自己的帳號加進「測試使用者」。
2. 憑證 → 建立憑證 → OAuth 用戶端 ID → 應用程式類型「網頁應用程式」。
3. 已授權的重新導向 URI 填 `http://localhost:8009/api/v1/auth/google/callback`（正式環境改成你的網域，並設定 `BASE_URL`、`COOKIE_SECURE=true`）。
4. 把用戶端 ID 與密鑰填進 `backend/.env` 的 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`，重啟 API。登入頁就會出現「使用 Google 繼續」。

### 開發模式（沒有 OpenAI 金鑰）

- 出題、面試建議、評分使用以職缺內容產生的範例資料。
- Ava 的語音改用瀏覽器語音合成；回答文字來自瀏覽器語音辨識（Chrome），沒有的話使用標示為「開發模式」的範例回答。
- 追問次數、狀態機、上傳、評分管線、報告與正式模式完全相同。

## 本機 Demo

給行銷或本機展示用：不設定 Google、也不需要 OpenAI 金鑰，就能登入一個已經有履歷、職缺、題庫、模擬面試和報告的帳號。人名（陳予安）和公司（澄灣科技、北岸雲端、楓橋數位、岸灣大學）都是虛構的。

1. `backend/.env` 維持 `ENV=dev`，並加上 `DEMO_LOGIN_ENABLED=true`（範本見 [backend/.env.example](backend/.env.example)）。`ENV` 不是 `dev` 時，這個旗標不會生效。
2. 資料庫要已經跑過遷移（`docker compose up -d` 會自動跑；只開基礎設施時見上方〈本機開發〉的第 3 步）。
3. 寫入示範資料（可重複執行，再跑一次會更新同一批資料，不會越積越多）：

```bash
cd backend
.venv/bin/python -m scripts.seed_demo
```

腳本用 `.env` 裡的 `DATABASE_URL`。在你自己的電腦上跑時，這應該是 `localhost:5434`（Docker 對外的埠），不是容器內部的 `db:5432`。

4. 重啟 API，讓它讀到新的環境變數：`docker compose up -d api`，或是把本機的 `uvicorn` 重新開一次。`worker` 不用為了這份資料另外跑，seed 寫好的內容已經是完成狀態。
5. 打開 <http://localhost:8009>。登入頁只有在後端回報 demo 登入可用時才會出現「Demo 登入」。點下去會進入 `demo@harborline.example`（陳予安），session 與一般登入相同。

登入後可以看：

- 履歷修改（已完成的修改建議與初篩檢查）
- 澄灣科技・後端工程師：職缺解讀、面試建議（能力落差）、題庫
- 一場已完成的模擬面試報告（逐題問答與評分）
- 能力落差分析

這個帳號沒有密碼。示範履歷只存解析後的內容，沒有上傳原始 PDF，設定頁裡點「預覽原始檔」會失敗；修改建議、職缺、題庫和報告不需要那個檔案。正式環境不要開 `DEMO_LOGIN_ENABLED`；就算開了，API 也會拒絕並在啟動日誌留下 `demo_login_disabled`。

## 測試

```bash
cd backend
.venv/bin/python tests/e2e_api.py      # 對執行中的 API＋worker 走完整流程（含追問規則與整組分數）
.venv/bin/pytest -q                    # 單元測試：含 Demo 登入、Google 登入、額度、管理後台、worker 平滑關閉、migration 相容性（需要 docker compose up -d db redis）
```

部署不中斷的演練（一邊跑面試、上傳、評分、登入，一邊實際部署到 k3s）見 [deploy/k3s/README.md](deploy/k3s/README.md#部署不中斷使用者)。

效能測試（負載、壓力）用 Locust，在獨立的壓測環境跑，見 [test/performance/README.md](test/performance/README.md)。

## 目錄

```
backend/
  app/core/          設定、asyncpg 連線池、遷移 runner、Redis、物件儲存、安全、錯誤格式
  app/modules/       auth、account、uploads、resumes、targets、jobs、questions、preps、interviews、voice、reports、admin
  app/ai/            LLMClient（重試、用量控管、llm_calls）、各 Agent、文字工具
  app/workers/       outbox 投遞、arq worker、排程
  migrations/        純 SQL 遷移
  scripts/seed_demo.py  本機示範資料（可重複執行；見〈本機 Demo〉）
frontend/
  index.html、css/app.css
  js/                dom.js（DOM 建構）、api.js、router.js、pages/、components/、interview/（錄音與播放）
deploy/k3s/          k3s（Kubernetes）部署：manifests、kustomization、deploy.sh
data/job_crawlers/   職缺爬蟲（AWS Lambda）：公司官網 schema.org JobPosting → job_posts
data/scheduler/      在本機手動或定時執行爬蟲（讀資料夾內 .env）
spec/                規格書與 UI 原型；features/ 是每個產品功能的說明
test/performance/    效能測試（Locust）：負載、壓力測試腳本與獨立的壓測環境
```

## 尚未實作

- Realtime 語音（P3）：`realtime/connect` 目前固定回 `503 REALTIME_UNAVAILABLE`，前端自動使用標準語音。
- 職缺：已有公司官網爬蟲（[data/job_crawlers](data/job_crawlers/)），公司清單需自行填寫；104／CakeResume 需官方授權才能接。契合度計算（`compute_matches`）尚未實作。
- 方案付費。
