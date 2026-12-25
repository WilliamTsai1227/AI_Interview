# AI Interview — 各功能系統流程圖

> 版本：v0.5・所有圖皆為 Mermaid 格式・逐題面試用串接式（MVP）＋ Realtime API（P3）；使用者可另選 GPT‑Live 自由對談（§27）
> v0.4：履歷與錄音直接上傳到物件儲存（§3、§12、§16）、四種追問規則（§15）、職缺 ETL（§25）、准入控制與 OpenAI 限流（§26）
> 相關文件：[architecture.md](architecture.md)・[api.md](api.md)・[postgresql.md](postgresql.md)

## 目錄

1. [註冊與登入](#1-註冊與登入)
2. [Token 自動更新](#2-token-自動更新)
3. [履歷上傳與 AI 解析](#3-履歷上傳與-ai-解析)
4. [設定（偏好、履歷、帳號）](#4-設定偏好履歷帳號)
5. [職缺庫搜尋與契合度](#5-職缺庫搜尋與契合度)
6. [加入目標職缺（自動出題＋面試建議）](#6-加入目標職缺自動出題面試建議)
7. [面試建議](#7-面試建議)
8. [題目生成（Question Planner Agent）](#8-題目生成question-planner-agent)
9. [題目編輯與排序](#9-題目編輯與排序)
10. [開始面試（麥克風權限＋快照＋TTS）](#10-開始面試麥克風權限快照tts)
11. [Realtime 語音連線（P3）](#11-realtime-語音連線p3)
12. [語音面試：逐題主流程](#12-語音面試逐題主流程)
13. [面試狀態機](#13-面試狀態機)
14. [前端音訊路由](#14-前端音訊路由)
15. [追問決策](#15-追問決策)
16. [回答上傳失敗與重試](#16-回答上傳失敗與重試)
17. [暫停、離開、斷線與繼續](#17-暫停離開斷線與繼續)
18. [跳過、重錄與結束面試](#18-跳過重錄與結束面試)
19. [評分管線（轉錄 → 逐題評分 → 報告）](#19-評分管線轉錄--逐題評分--報告)
20. [面試報告：列表與詳情](#20-面試報告列表與詳情)
21. [新使用者上手流程](#21-新使用者上手流程)
22. [背景工作生命週期](#22-背景工作生命週期)
23. [AI 呼叫與 Log 記錄](#23-ai-呼叫與-log-記錄)
24. [使用者完整旅程](#24-使用者完整旅程)
25. [職缺 ETL 與定期檢查](#25-職缺-etl-與定期檢查)
26. [准入控制與 OpenAI 限流](#26-准入控制與-openai-限流)
27. [Live 即時對談（GPT‑Live）](#27-live-即時對談gptlive)

---

## 1. 註冊與登入

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端
    participant API as FastAPI
    participant DB as PostgreSQL

    alt Email 註冊
        U->>FE: 填寫 Email、密碼、名稱
        FE->>API: POST /auth/register
        API->>DB: 檢查 email 是否存在
        API->>DB: INSERT users、user_profiles
    else Email 登入
        U->>FE: 輸入 Email、密碼
        FE->>API: POST /auth/login
        API->>DB: 查 users，argon2 驗證
        API->>DB: 失敗次數 +1（超過 5 次鎖 15 分）
    else Google 登入
        FE->>API: GET /auth/google/start
        API-->>FE: 302 Google 授權頁
        U->>FE: 同意授權
        FE->>API: GET /auth/google/callback?code=…
        API->>DB: 查 oauth_identities，沒有就建立 users
    end
    API->>DB: INSERT refresh_tokens（雜湊）
    API->>DB: INSERT app_events auth.login
    API-->>FE: access_token + Set-Cookie refresh_token
    FE->>FE: access_token 存記憶體，導向新面試頁（不要求先填個人資料）
```

## 2. Token 自動更新

```mermaid
flowchart TD
    A["api.js 發出請求"] --> B{"回應 401 TOKEN_EXPIRED？"}
    B -- 否 --> Z["回傳結果"]
    B -- 是 --> C{"已有 refresh 進行中？"}
    C -- 是 --> D["等待同一個 refresh Promise"]
    C -- 否 --> E["POST /auth/refresh（帶 Cookie）"]
    E --> F{"成功？"}
    F -- 是 --> G["更新記憶體 access_token"]
    G --> H["重送原請求一次"]
    D --> H
    H --> Z
    F -- 否 --> I["清除狀態，導向登入頁"]
```

## 3. 履歷上傳與 AI 解析

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端（個人檔案）
    participant API as FastAPI
    participant OBJ as 物件儲存
    participant DB as PostgreSQL
    participant W as Worker
    participant AI as OpenAI

    U->>FE: 拖曳或選擇 PDF／Word
    FE->>FE: 檢查副檔名與 ≤ 10 MB
    FE->>API: POST /uploads（purpose=resume, content_type, size）
    API->>DB: INSERT upload_tickets（issued）
    API-->>FE: upload_id ＋ 預簽名 PUT 網址（5 分鐘）
    FE->>OBJ: PUT 檔案（直接上傳，不經過 API）
    FE->>API: POST /resumes（upload_id）
    API->>OBJ: HEAD 確認大小、讀前 4 KB 檢查 magic bytes、計算 sha256
    alt 物件不存在或不符
        API-->>FE: 409 UPLOAD_NOT_FOUND → 重新上傳
    else 相同檔案 7 天內已上傳過
        API-->>FE: 200 既有履歷
    else 新檔案
        API->>DB: INSERT resumes（pending）、ticket consumed ＋ background_jobs parse_resume（同一交易）
        API-->>FE: 202 parse_status=pending
    end
    FE->>FE: 顯示「Ava 正在解析內容」
    W->>DB: 取出 parse_resume
    W->>OBJ: 下載原檔
    W->>W: pdfplumber / python-docx 抽文字（≤ 10 頁、60 秒逾時、並行上限 4）
    alt 抽不到文字（掃描檔）
        W->>AI: 以視覺模型讀取頁面
    end
    W->>AI: Resume Parser Agent（Structured Outputs）
    AI-->>W: parsed_json + analysis_json
    W->>W: Pydantic 驗證
    W->>AI: Embedding
    W->>DB: UPDATE resumes（parsed, embedding）
    W->>DB: 排 compute_matches
    loop 每 2 秒
        FE->>API: GET /resumes/{id}
    end
    API-->>FE: parsed + analysis（履歷亮點／可以更好）
```

## 4. 設定（偏好、履歷、帳號）

不提供經歷、技能、手機等表單；個人資料以履歷為準。

```mermaid
flowchart LR
    subgraph 設定視窗
        A["一般：主題、預設長度／語言／風格"] -->|"PATCH /me preferences"| U[("users.preferences")]
        B["履歷：上傳、設為主要、刪除"] -->|"POST / PATCH / DELETE /resumes"| R[("resumes")]
        C["求職意向（選填）：職位、地點"] -->|"PATCH /me preferences"| U
        D["帳號：名稱、用量、刪除紀錄／帳號"] -->|"PATCH /me、DELETE /me/interviews、DELETE /me"| X[("users 與所有資料")]
    end
    R --> P["GET /resumes/{id}：唯讀顯示「Ava 從履歷讀到的」經歷、技能、亮點"]
    N["新面試頁每次開始面試"] -->|"自動寫回長度／風格／語言"| U
    U --> Q["下次打開新面試頁的預設值"]
```

## 5. 職缺搜尋與契合度

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端（職缺找尋）
    participant API as FastAPI
    participant DB as PostgreSQL
    participant W as Worker
    participant AI as OpenAI

    Note over W,DB: 背景：契合度預先計算
    W->>DB: 取出 compute_matches（resume_id）
    W->>DB: pgvector 以 cosine 找最相近的 200 個職缺
    W->>W: 相似度換算 0–100，加入規則加減分（年資、城市、遠端偏好）
    W->>DB: UPSERT job_matches

    U->>FE: 輸入關鍵字、地區、快速篩選
    FE->>API: GET /jobs?q=&city=&filters=&sort=match
    API->>DB: job_posts（trigram 搜尋）LEFT JOIN job_matches、target_jobs
    API-->>FE: 職缺列表（含 match_score、target_id）
    U->>FE: 點選職缺
    FE->>API: GET /jobs/{id}
    API-->>FE: 詳情視窗（關於、工作內容、條件）
    U->>FE: 練習這個職缺／題組／面試建議
    FE->>API: POST /targets { job_post_id }（已是目標職缺則直接使用）
    API-->>FE: 202 目標職缺（題組 preparing）
    FE->>FE: 前往新面試頁／題組頁／面試建議頁，顯示「Ava 正在出題⋯」
```

## 6. 加入目標職缺（自動出題＋面試建議）

使用者只做一件事：貼上職缺（或在職缺庫點「練習這個職缺」）。題組與面試建議由系統自動準備。

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端
    participant API as FastAPI
    participant DB as PostgreSQL
    participant W as Worker
    participant AI as OpenAI

    U->>FE: 「貼上新職缺」視窗貼上內容，按「加入目標職缺」
    FE->>API: POST /targets { raw_text }
    API->>API: 基本檢查（長度、是否有職稱字樣）
    alt 看不出是職缺
        API-->>FE: 422 JD_UNREADABLE
        FE->>U: 「至少要有職稱和工作內容」
    else 可以解析
        API->>DB: 交易：INSERT job_posts（source=user, pending）、target_jobs、question_sets（preparing）＋ outbox parse_job
        API-->>FE: 202 目標職缺物件
        FE->>U: 自動選好這個職缺；「本次題目」顯示「Ava 正在依職缺和履歷出題⋯」，開始按鈕暫時停用
        W->>AI: JD Parser
        W->>DB: UPDATE job_posts（parsed）＋ embedding
        par 自動準備
            W->>AI: Question Planner（initial，8 題，涵蓋各題型）
            W->>DB: INSERT question_set_items、question_sets.status=ready
        and
            W->>AI: Prep Analyzer
            W->>DB: INSERT interview_preps、prep_checklist_items
        end
        loop 每 2 秒（直到 question_set.status = ready）
            FE->>API: GET /targets/{id}
        end
        FE->>U: 題目預覽出現，「開始面試」可按；toast「Ava 已幫你準備 8 題」
    end
```

```mermaid
flowchart TD
    A{"從哪裡加入？"} -->|"貼上職缺內容"| B["POST /targets { raw_text }"]
    A -->|"職缺庫：練習這個職缺／題組／面試建議"| C["POST /targets { job_post_id }"]
    B --> D["parse_job"]
    D --> E{"解析成功？"}
    E -- 否 --> E1["重試一次；仍失敗：job_posts.parse_status=failed，目標職缺顯示「請修正職缺內容」與編輯表單（PATCH /targets）"]
    E -- 是 --> F["generate_questions(initial) ＋ generate_prep"]
    C --> F
    F --> G["題組 ready → 新面試可開始；面試建議頁有內容"]
    H{"已經是目標職缺？"} -.-> C
    H -- 是 --> I["回傳既有的目標職缺"]
```

## 7. 面試建議

先選目標職缺，再看該職缺的面試建議。面試建議在加入目標職缺時就自動產生；之後的「重新分析」與「再多產生」都**只新增、不刪除**。

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端（面試建議）
    participant API as FastAPI
    participant DB as PostgreSQL
    participant W as Worker
    participant AI as OpenAI

    U->>FE: 點側欄「面試建議」
    FE->>API: GET /targets
    API-->>FE: 目標職缺列表（契合度、可能題目數、分析時間或「分析中」）
    U->>FE: 點一個目標職缺
    FE->>API: GET /targets/{id}/prep
    API-->>FE: 依據（職缺、履歷、上次分析時間、是否過期）＋分析結果＋可能題目＋清單
    FE->>U: 最上方依據卡片與「重新分析」；資料過期時提示重新分析

    opt 按「重新分析」（或換了履歷）
        FE->>API: POST /targets/{id}/prep/analyze { resume_id? }
        W->>DB: 重新讀取職缺完整內容與履歷解析結果
        W->>AI: Prep Analyzer（附現有可能題目與清單，用來去重）
        W->>DB: 更新契合度／優勢／補強／方向；附加新發現的題目與清單（source=reanalyze）
        FE->>U: 「已重新分析，原本的都保留，新發現的放在最後」
    end

    opt 「可能被問的題目」旁按「再多產生」
        U->>FE: 小輸入框：想加強的方向、領域、數量
        FE->>API: POST /preps/{id}/likely-questions/generate { note, category, count }
        W->>AI: Prep Extender（職缺、履歷、現有可能題目與題組題目）
        W->>DB: 附加 prep_likely_questions（source=more）
        FE->>U: 新題目出現在最後並標「新」
    end

    opt 「面試前準備清單」旁按「再多產生」
        FE->>API: POST /preps/{id}/checklist/generate { note, count }
        W->>DB: 附加 prep_checklist_items（source=more，未勾選）
    end

    U->>FE: 勾選清單（樂觀更新）
    FE->>API: PATCH /preps/{id}/checklist/{item_id}
    U->>FE: 某一題「加入題組」或「全部加入題組」
    FE->>API: POST /preps/{id}/likely-questions/add-to-set { ids? }
    API->>DB: INSERT question_set_items source=prep（去重）＋ 排 build_rubric
    U->>FE: 「開始模擬面試」
    FE->>FE: 前往新面試頁（職缺已選好）
```

```mermaid
flowchart TD
    A["產生請求：重新分析／再多產生"] --> B["讀取職缺完整內容（含使用者修正過的內容）"]
    B --> C["讀取目前選的履歷解析結果（沒有履歷則略過）"]
    C --> D["讀取現有可能題目、清單、題組題目"]
    D --> E["LLM 產生候選"]
    E --> F["程式去重：與既有項目 trigram 相似度 > 0.6 剔除"]
    F --> G{"還有新項目？"}
    G -- 有 --> H["附加在最後，記錄 source 與 generation_id"]
    G -- 沒有 --> I["created_count=0：提示「沒有新的項目了，換個方向試試」"]
    H --> J["原本的項目、勾選狀態、已加入題組標記全部保留"]
```

## 8. 題目生成（Question Planner Agent）

```mermaid
flowchart TD
    A0["觸發：加入目標職缺（initial）／題庫生成輸入框／開始面試時題數不足"] --> A["參數：題型、難度、題數、使用者輸入的需求（都有預設值）"]
    A --> B["POST /targets/{id}/questions/generate"]
    B --> C{"該題組已有生成工作進行中？"}
    C -- 是 --> C1["409"]
    C -- 否 --> D["INSERT question_generations pending ＋ 工作 generate_questions"]
    D --> E["Worker 組裝輸入"]

    subgraph 輸入組裝
        E1["職缺：職稱、工作內容、條件、標籤"]
        E2["履歷：經歷、專案、量化成果、技能（沒有履歷則略過）"]
        E3["面試建議中的「需要補強」（若有）"]
        E4["題組既有題目（避免重複）"]
        E5["參數：題型、難度、題數、補充需求"]
    end
    E --> E1 & E2 & E3 & E4 & E5

    E1 & E2 & E3 & E4 & E5 --> F["LLM：Question Planner（Structured Outputs）"]
    F --> G["輸出 count + 3 題候選，每題含：類型、難度、題目、考察能力、預期要點、評分規準、出題理由"]
    G --> H["程式檢查"]

    subgraph 程式檢查
        H1["題型都在選定範圍內"]
        H2["長度 ≤ 120 字"]
        H3["與既有題目 trigram 相似度 > 0.6 剔除"]
        H4["候選之間互相去重"]
        H5["每個選定題型至少 1 題"]
    end
    H --> H1 --> H2 --> H3 --> H4 --> H5

    H5 --> I{"合格題數 ≥ count？"}
    I -- 是 --> J["取前 count 題，附加到題組最後"]
    I -- 否 --> K{"已重試？"}
    K -- 否 --> F
    K -- 是 --> L["寫入現有合格題目，status=succeeded，回報實際數量"]
    J --> M["question_generations succeeded"]
    L --> M
    M --> N["前端輪詢後重新載入題組，toast「新增了 N 題」"]
```

## 9. 題目編輯與排序

```mermaid
flowchart TD
    A["題組畫面"] --> B{"使用者動作"}
    A0["題庫生成：先選目標職缺"] --> A
    B -- 上移／下移 --> C["前端交換陣列"] --> C1["PUT /targets/{id}/questions/order"]
    C1 --> C2["交易內批次更新 order_no（可延遲唯一約束）"]
    B -- 編輯 --> D["PATCH items/{item_id}"] --> D1{"text 有變？"}
    D1 -- 是 --> D2["排 build_rubric 重新產生評分規準"]
    D1 -- 否 --> D3["只更新 category / difficulty"]
    B -- 新增 --> E["POST items（source=user）"] --> D2
    B -- 刪除 --> F["DELETE items/{item_id}"] --> F1["軟刪除＋剩餘題目重新排號"]
    B -- 用這組題目面試 --> G["前往新面試頁（職缺已選好）"]
```

## 10. 開始面試（麥克風權限＋快照＋TTS）

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端（新面試）
    participant API as FastAPI
    participant DB as PostgreSQL
    participant W as Worker
    participant AI as OpenAI
    participant OBJ as 物件儲存

    Note over FE: 預設帶入上次的職缺、履歷、方式、長度、風格、語言（第一次：Live・快速・真實・中文）
    U->>FE: 按「開始面試」
    alt 有暫停中的面試
        FE->>U: 「回到那場面試／結束它並開始新的」
    end
    FE->>FE: getUserMedia 取得麥克風權限（第一次會顯示說明）
    alt 權限被拒或沒有麥克風
        FE->>U: 說明如何在瀏覽器開啟麥克風，不建立場次
    else 取得權限
        FE->>API: POST /interviews { target_id, length_mode, persona, language, recording_consent }
        API->>DB: 檢查方案用量、未結束場次、題組狀態
        API->>DB: 讀取題組前 N 題
        alt 題數不足
            API->>AI: Question Planner 補題（同步，逾時 15 秒）
            API->>DB: 補的題目寫回題組
        end
        API->>DB: 交易：INSERT interview_sessions（快照）、session_questions × N、outbox synthesize_tts；寫回 preferences、last_practiced_at
        API-->>FE: 201 場次＋題目清單
        FE->>U: 對話區顯示「Ava 準備中⋯」
        W->>OBJ: TTS 快取命中就沿用，否則 TTS 後上傳
        W->>DB: 全部完成 → status=ready
        FE->>API: GET /interviews/{id}（輪詢到 ready）→（realtime 模式先 realtime/connect）→ start
    end
```

## 11. Realtime 語音連線（P3）

只有 `voice_mode = realtime` 的場次需要這一步；MVP（`scripted`）不建立任何即時語音連線。後端只代理一次 SDP 交換，**不維持長連線**。

```mermaid
sequenceDiagram
    autonumber
    participant FE as 前端 realtime.js
    participant API as FastAPI
    participant RT as Realtime API
    participant DB as PostgreSQL

    FE->>FE: new RTCPeerConnection，加入麥克風 track（先停用）與 data channel
    FE->>FE: createOffer → setLocalDescription
    FE->>API: POST /interviews/{id}/realtime/connect { sdp_offer }
    API->>RT: 以後端金鑰提交 SDP，並設定 session：turn_detection=null、輸入轉錄、voice、面試官指示
    alt 成功
        RT-->>API: sdp_answer ＋ call id
        API->>DB: UPDATE interview_sessions realtime_call_id
        API-->>FE: 200 sdp_answer
        FE->>FE: setRemoteDescription，連線建立（模型不會自己說話）
    else 失敗
        API->>DB: voice_mode=scripted，voice_mode_degraded_at=now()
        API-->>FE: 503 REALTIME_UNAVAILABLE
        FE->>FE: 不建立 WebRTC，改用 cues 與 tts_url；對話顯示「改用標準語音」
    end
    FE->>API: POST /interviews/{id}/start
```

## 12. 語音面試：逐題主流程

這是整個產品最關鍵的流程。主題目由**應用程式播放 TTS**；接話在使用者按停止的瞬間就播放；追問由後端決定內容。`realtime` 模式只是把接話與追問換成 Realtime 的語音，流程與 API 完全相同。

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端控制器
    participant API as FastAPI 狀態機
    participant DB as PostgreSQL
    participant STT as 快速轉錄
    participant RT as Realtime（P3）
    participant OBJ as 物件儲存
    participant W as Worker

    Note over FE,API: phase = asking
    FE->>FE: 麥克風關閉
    FE->>U: 播放 Q 的 TTS，畫面打字顯示題目
    FE->>API: POST questions/Q/playback-finished
    API->>DB: asked_at=now()，phase=awaiting_answer
    FE->>U: 「輪到你了，點麥克風開始回答」

    U->>FE: 點麥克風
    FE->>API: POST questions/Q/answers
    API->>DB: INSERT answer_attempts A，phase=answering
    API-->>FE: attempt A ＋ ack（這題結束時要說的接話）
    FE->>FE: 麥克風開啟，MediaRecorder.start()
    alt scripted
        FE->>U: 回答泡泡顯示波形（錄音中）
    else realtime
        U->>RT: 麥克風音訊（WebRTC），模型只聽不說
        RT-->>FE: 即時字幕（data channel）→ 回答泡泡
    end

    opt 靜音超過 12 秒
        FE->>U: 播放 cues.silence_prompt（realtime：response.create 一次）
    end

    U->>FE: 按停止（或「重錄」→ discard，回到「輪到你了」）
    FE->>FE: MediaRecorder.stop() 取得 Blob，麥克風關閉
    alt scripted
        FE->>U: 立即播放 ack.tts_url（「嗯，了解。」）
    else realtime
        FE->>RT: input_audio_buffer.commit → response.create（ack.realtime_instructions）
        RT-->>U: 一句自然的接話
    end
    FE->>API: POST /uploads（answer_audio）→ 預簽名 PUT
    FE->>OBJ: PUT 錄音（Blob 保留在本機直到 complete 成功）
    FE->>API: POST attempts/A/complete（upload_id、Idempotency-Key）
    API->>OBJ: HEAD 確認錄音
    API->>STT: 快速轉錄（同步）
    API->>DB: 交易：attempt saved（quick_transcript）、Q answered、outbox transcribe_attempt
    API->>API: 追問規則（§15）：程式計數，必要時呼叫 Writer／Decider（≤ 3 秒）
    API->>DB: 推進到追問或下一題，state_version+1
    API-->>FE: attempt.quick_transcript ＋ next
    FE->>FE: 回答泡泡換成快速轉錄文字

    par 背景
        W->>DB: transcribe_attempt（最終轉錄）→ evaluate_attempt
    end

    alt next.type = followup
        alt scripted
            FE->>U: 播放追問 tts_url
        else realtime
            FE->>RT: response.create（念出追問）
            RT-->>U: 追問
        end
        FE->>API: playback-finished(F)（realtime 帶 spoken_text）
    else next.type = question
        Note over FE: 等接話播完，回到開頭播放下一題 TTS
    else next.type = completed
        FE->>U: 播放結尾語，顯示報告卡片（評分中）
    end
```

## 13. 面試狀態機

### 13.1 場次生命週期（`status`）

```mermaid
stateDiagram-v2
    [*] --> preparing: POST /interviews
    preparing --> ready: TTS 全部完成
    preparing --> aborted: TTS 失敗且重試用盡
    ready --> in_progress: POST start
    ready --> aborted: 30 分鐘未開始
    in_progress --> paused: pause（按暫停／離開頁面）或心跳中斷 2 分鐘
    paused --> in_progress: resume（24 小時內）
    paused --> completed: 超過 24 小時且有作答
    paused --> aborted: 超過 24 小時且沒有作答
    paused --> completed: end（有作答）
    in_progress --> completed: 最後一題完成
    in_progress --> completed: end（有作答）
    in_progress --> aborted: end（沒有作答）
    completed --> [*]
    aborted --> [*]
```

### 13.2 題目階段（`phase`）

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> asking: start（第 1 題）
    asking --> awaiting_answer: playback-finished
    asking --> asking: skip（換下一題）
    awaiting_answer --> answering: answers（點麥克風）
    awaiting_answer --> asking: skip
    answering --> finalizing: complete 請求進入處理
    answering --> awaiting_answer: discard（重錄）或 pause
    finalizing --> answering: 上傳或入庫失敗
    finalizing --> asking: 成功，有追問或下一題
    finalizing --> done: 成功，沒有下一題
    answering --> awaiting_answer: 重連時 attempt 逾時，標記 interrupted
    asking --> done: end
    awaiting_answer --> done: end
    answering --> done: end（attempt 標記 interrupted）
    done --> [*]
```

### 13.3 作答紀錄（`answer_attempts.status`）

```mermaid
stateDiagram-v2
    [*] --> answering: 開始作答
    answering --> saved: 音訊與紀錄入庫
    answering --> discarded: 使用者按「重錄」或暫停
    answering --> interrupted: 斷線逾時、提前結束
    answering --> failed: 上傳重試用盡
    saved --> [*]: is_final = true，進入評分
    discarded --> [*]: 不評分，24 小時後刪除錄音
    interrupted --> [*]: 不評分
    failed --> [*]: 不評分
```

## 14. 前端音訊路由

`scripted` 模式只有「播放音檔」與「錄音」兩件事；`realtime` 模式多一條 WebRTC，但模型只在前端送 `response.create` 時說話，所以不需要音訊閘門。

```mermaid
flowchart TD
    subgraph 前端音訊
        MIC["麥克風 MediaStream"] --> REC["MediaRecorder（逐題錄音，兩種模式都有）"]
        MIC -.->|"realtime：track.enabled 依階段"| RTIN["WebRTC 上行"]
        FILES["TTS 音檔：主題目、接話、追問、結尾"] --> SPK["喇叭"]
        RTOUT["realtime：模型語音（只在 response.create 後）"] -.-> SPK
    end

    P{"目前階段"}
    P -->|"asking（主題目）"| S1["麥克風 OFF・播放 TTS 主題目"]
    P -->|"awaiting_answer"| S2["麥克風 OFF・等待使用者"]
    P -->|"answering"| S3["麥克風 ON・錄音（realtime 同時送上行、顯示即時字幕）"]
    P -->|"按停止的瞬間"| S4["麥克風 OFF・播放接話（音檔或 response.create）"]
    P -->|"追問"| S5["麥克風 OFF・播放追問（音檔或 response.create）"]
    P -->|"暫停"| S6["停止所有播放；丟棄未送出的錄音；realtime 關閉 WebRTC"]
```

## 15. 追問決策

每道主題目的追問規則（`none`／`fixed`／`planned`／`adaptive`）在開始面試時複製到 `session_questions`。**追問次數一律由程式計數**，AI 只負責寫內容或（`adaptive` 時）判斷要不要問。

```mermaid
flowchart TD
    A["complete：回答已入庫"] --> M["找出主題目 M（目前是主題目就是自己，是追問就取 parent）"]
    M --> N["asked = SELECT count(*) FROM session_questions WHERE parent_id = M"]
    N --> R{"M.followup_mode"}
    R -- none --> Z["下一道主題目"]
    R -- fixed --> F1{"asked < followup_target？"}
    F1 -- 否 --> Z
    F1 -- 是 --> F2["Follow-up Writer：依快速轉錄寫一題（≤ 3 秒）"]
    F2 --> F3{"成功且通過檢查？"}
    F3 -- 是 --> I1["followup_source = fixed_ai"]
    F3 -- 否 --> F4["通用追問（依題型的範本）"] --> I2["followup_source = fixed_fallback"]
    R -- planned --> P1{"還有第 asked+1 個預設追問？"}
    P1 -- 否 --> Z
    P1 -- 是 --> P2["取 question_set_followups 該題（不呼叫 AI）"] --> I3["followup_source = planned"]
    R -- adaptive --> D1{"asked < followup_target（上限）？"}
    D1 -- 否 --> Z
    D1 -- 是 --> D2["Follow-up Decider（≤ 3 秒）"]
    D2 --> D3{"逾時或 should_follow_up = false？"}
    D3 -- 是 --> Z
    D3 -- 否 --> D4["程式檢查：≤ 80 字、與主題目相關"]
    D4 -- 不通過 --> Z
    D4 -- 通過 --> I4["followup_source = adaptive_ai"]
    I1 & I2 & I3 & I4 --> I["INSERT session_questions kind=followup、parent_id=M、followup_no=asked+1"]
    I --> J{"voice_mode"}
    J -- realtime --> K["回傳 realtime_instructions，前端送 response.create 念出"]
    J -- scripted --> L["即時 TTS（planned 已預先合成），delivery=tts"]
```

進度顯示「第 2 題・追問 1／2」（`adaptive` 只顯示「追問 1」）；跳過主題目時，它的追問一併跳過。

**評分**：主題目與每個追問各自評分與給建議；報告產生時計算整組分數（主題目 60%＋追問平均 40%），寫入 `question_group_scores`。

```mermaid
flowchart LR
    E1["主題目評分 72"] --> G["整組分數 = 72×0.6 + avg(58, 64)×0.4 = 68"]
    E2["追問 1 評分 58"] --> G
    E3["追問 2 評分 64"] --> G
    G --> T["整場總分 = 各主題目整組分數平均"]
```

## 16. 回答上傳失敗與重試

```mermaid
flowchart TD
    A["MediaRecorder.stop() → Blob（保留在 IndexedDB）"] --> B["產生 Idempotency-Key（存在 sessionStorage）"]
    B --> U1["POST /uploads → 預簽名 PUT"]
    U1 --> U2["PUT 到物件儲存"]
    U2 --> U3{"成功？"}
    U3 -- 否 --> H
    U3 -- 是 --> C["POST complete（upload_id）"]
    C --> D{"結果"}
    D -->|"409 UPLOAD_NOT_FOUND"| U1
    D -- 200 --> E["清除暫存，處理 next"]
    D -->|"409 STATE_CONFLICT"| F["GET /interviews/{id}"]
    F --> F1{"attempt 已是 saved？"}
    F1 -- 是 --> E
    F1 -- 否 --> G["依伺服器狀態重設畫面"]
    D -->|"網路錯誤／5xx"| H{"重試次數 < 5？"}
    H -- 是 --> I["指數退避 1s、2s、4s…，相同 Idempotency-Key"] --> U1
    H -- 否 --> J["顯示「上傳失敗，重新上傳」，停在原題"]
    J --> K["使用者點重新上傳"] --> C
    D -->|"413／415"| L["提示重答本題（新 attempt）"]

    subgraph 伺服器端冪等
        S1["收到 complete"] --> S2{"Redis ai:idem 有這個 key？"}
        S2 -->|"done"| S3["回傳上次結果，不重複寫入"]
        S2 -->|"processing"| S5["409 REQUEST_IN_PROGRESS，前端稍後重試"]
        S2 -->|"沒有"| S6["SET NX 寫入 processing"]
        S2 -->|"Redis 不可用"| S7{"answer_attempts.idempotency_key 已存在？"}
        S7 -- 是 --> S3
        S7 -- 否 --> S4
        S6 --> S4["正常處理，完成後把結果存回 Redis"]
    end
```

## 17. 暫停、離開、斷線與繼續

任何中斷都進入「暫停」，24 小時內都能回來，不讓使用者白練。

```mermaid
flowchart TD
    A{"發生什麼"} --> B["按「暫停」"]
    A --> C["離開面試頁（點側欄、切到別頁）"]
    A --> D["重新整理／網路短斷"]
    A --> E["心跳中斷 2 分鐘"]
    A --> F["Realtime 連線中斷（P3）"]

    B & C --> P1{"正在錄音？"}
    P1 -- 是 --> P2["丟掉未送出的錄音（attempt discarded），回到「輪到你了」"]
    P1 -- 否 --> P3
    P2 --> P3["POST /pause（reason=user／page_leave）：status=paused，停止計時；realtime 關閉 WebRTC"]
    E --> P3
    P3 --> P4["側欄顯示「面試暫停中・繼續」；新面試頁顯示「繼續面試／結束並產生報告」"]

    D --> D1["GET /interviews/{id}"]
    D1 --> D2{"phase"}
    D2 -->|"asking / awaiting_answer"| D3["重新播放目前題目"]
    D2 -->|"answering"| D4{"本機還有錄音 Blob？"}
    D4 -- 是 --> D5["補送 complete"]
    D4 -- 否 --> D6["attempt 標記 interrupted，回到「輪到你了」"]
    D2 -->|"done"| D7["顯示報告卡片"]

    F --> F1["重新 realtime/connect 一次"]
    F1 --> F2{"成功？"}
    F2 -- 是 --> F3["繼續（模型的上下文以後端每次給的指示為準）"]
    F2 -- 否 --> F4["降級 scripted：改用 cues 與 TTS，狀態機不變；對話中顯示「改用標準語音」"]

    P4 --> R{"使用者回來？"}
    R -->|"24 小時內按「繼續」"| R1["POST /resume →（realtime）realtime/connect；對話插入「已回到面試・從第 N 題繼續」"]
    R1 --> R2{"目前題目已播放？"}
    R2 -- 是 --> R3["回到「輪到你了」"]
    R2 -- 否 --> R4["重新播放目前題目"]
    R -->|"超過 24 小時"| X{"有作答？"}
    X -- 有 --> X1["自動結束（expired），產生報告"]
    X -- 沒有 --> X2["aborted，不產生報告"]
```

## 18. 跳過、重錄與結束面試

```mermaid
flowchart TD
    A["按「跳過」（輪到你回答時）"] --> B["POST questions/{qid}/skip"]
    B --> D["session_questions.status=skipped，報告顯示「已跳過」"]
    D --> E["Ava：「沒關係，我們換下一題。」→ 下一題或結束"]

    R["錄音中按「重錄」"] --> R1["前端停止錄音、丟掉 Blob"]
    R1 --> R2["POST attempts/{aid}/discard"]
    R2 --> R3["attempt=discarded，phase 回到 awaiting_answer"]
    R3 --> R4["使用者再按麥克風 → attempt_no+1（不限次數，只評最後送出的那次）"]

    X["按「結束面試」"] --> Y["確認視窗：已回答 N 題會產生報告，未回答的 M 題不會評分"]
    Y -- 繼續面試 --> Y0["關閉視窗"]
    Y -- 結束 --> Z0{"正在錄音？"}
    Z0 -- 是 --> Z1["先送 complete 保留這題"]
    Z0 -- 否 --> Z
    Z1 --> Z["POST /interviews/{id}/end"]
    Z --> Z2{"有任何作答？"}
    Z2 -- 有 --> Z3["status=completed，realtime 關閉 WebRTC，前往報告詳情（評分中）"]
    Z2 -- 沒有 --> Z4["status=aborted，不產生報告，回到新面試頁"]
    Z3 --> Z5{"所有已存回答都評分完成？"}
    Z5 -- 是 --> Z6["立即排 build_report"]
    Z5 -- 否 --> Z7["等最後一個 evaluate_attempt 完成時排 build_report"]
```

## 19. 評分管線（轉錄 → 逐題評分 → 報告）

```mermaid
flowchart TD
    A["complete 成功"] --> B["transcribe_attempt（優先序 10）"]
    B --> C["從物件儲存下載該題音訊"]
    C --> D["STT 檔案轉錄（含時間段）"]
    D --> E{"品質檢查"}
    E -->|"無聲音／字數 < 10"| E1["transcript_status=low_quality"]
    E -- 正常 --> E2["final_transcript、transcript_segments"]
    E1 --> F
    E2 --> F["evaluate_attempt"]

    F --> G{"transcript_status"}
    G -- low_quality --> G1["evaluations.status=needs_review，review_reason=回答過短或聽不清楚"]
    G -- done --> H["組裝輸入：題目、評分規準、預期要點、職缺摘要、相關履歷背景、完整逐字稿、追問與回答"]
    H --> I["Answer Evaluator（Structured Outputs，temperature 低）"]
    I --> J["程式驗證"]

    subgraph 程式驗證
        J1["分數 0–100、五維度齊全"]
        J2["evidence 每句都必須出現在逐字稿中，否則剔除"]
        J3["highlight 必須是逐字稿子字串，否則改用第一條 evidence"]
        J4["strengths ≤ 3、improvements ≤ 4"]
    end
    J --> J1 --> J2 --> J3 --> J4

    J4 --> K["程式計算：贅詞次數、語速"]
    K --> L["INSERT evaluations status=done"]
    G1 --> M
    L --> M{"場次已結束 且 所有 final attempt 都評分完成？"}
    M -- 否 --> M1["等待"]
    M -- 是 --> N["build_report（dedupe_key＋Redis 鎖 ai:lock:report:{session_id}）"]
    N --> O["程式計算總分、五維度平均、平均作答時間、與上次差距"]
    O --> P["Report Aggregator：總結評語、下次練習重點"]
    P --> Q["interview_reports status=ready"]
    L --> L1["PUBLISH ai:evt:report:{session_id} evaluation_done"]
    Q --> R["PUBLISH report_ready"]
    R --> R1["持有 SSE 的 API 實例轉送給前端"]
```

## 20. 面試報告：列表與詳情

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端（面試報告）
    participant API as FastAPI
    participant DB as PostgreSQL
    participant RD as Redis
    participant W as Worker
    participant OBJ as 物件儲存

    U->>FE: 點側欄「面試報告」
    FE->>API: GET /interviews
    API->>DB: 已結束且有報告的場次＋彙總
    API-->>FE: 共 N 場、平均、最高；每列分數與比上次（評分中的列顯示「評分中」）
    FE->>U: 依時間分組（最近 7 天／更早），可搜尋職缺或公司
    U->>FE: 點一列
    FE->>API: GET /interviews/{id}/report
    alt status = processing
        API-->>FE: 已完成題目＋其餘骨架
        FE->>U: 「Ava 正在逐題轉錄和評分，通常不到一分鐘，完成後會通知你」
        FE->>API: GET /report/events（SSE）
        API->>RD: SUBSCRIBE ai:evt:report:{session_id}
        API-->>FE: event snapshot（目前進度）
        W->>RD: PUBLISH evaluation_done × N、report_ready
        API-->>FE: evaluation_done × N、report_ready
        FE->>API: GET /interviews/{id}/report
    end
    API-->>FE: 總分、比上次、總評、五個面向、逐題回顧
    U->>FE: 「聽我的錄音」
    FE->>API: GET /answers/{aid}/audio
    API->>OBJ: 5 分鐘預簽名 URL
    U->>FE: 「弱項加入題組」
    FE->>API: POST /report/add-to-set
    API->>DB: 分數 < 80 的題目加到該目標職缺題組最前面（source=report，去重）
    U->>FE: 「再練一次」
    FE->>FE: 前往新面試頁（同一個目標職缺已選好）
    opt 刪除報告
        U->>FE: 更多 → 刪除這份報告 → 確認
        FE->>API: DELETE /interviews/{id}
    end
```

## 21. 新使用者上手流程

目標：從註冊到開始第一場面試 **< 3 分鐘**，只需要貼上一段職缺內容。

```mermaid
flowchart TD
    A["註冊／Google 登入"] --> B["GET /me：onboarding = { has_resume: false, has_target: false }"]
    B --> C["新面試頁（引導狀態）：「先告訴 Ava 你想應徵哪個職缺」"]
    C --> D["主按鈕：「貼上職缺內容」；次要：「或從職缺庫挑選」"]
    C --> E["履歷列：「上傳履歷」（選填：沒有履歷也能練，題目只依職缺出）"]
    D --> F["POST /targets → 自動出題＋面試建議（約 10 秒，顯示進度）"]
    E -.-> E1["POST /resumes → 解析完成後補到目標職缺並更新面試建議"]
    F --> G["題目預覽出現，「開始面試」可按（長度／風格／語言已有預設值）"]
    G --> H["開始面試 → 麥克風權限說明 → 第一題"]
    H --> I["完成 → 報告卡片（評分中 → 完成通知）"]
    I --> J["報告：逐題建議 → 弱項加入題組 → 再練一次"]
```

| 畫面狀態 | 判斷依據 | 顯示 |
|---|---|---|
| 沒有目標職缺 | `onboarding.has_target = false` | 標題「先告訴 Ava 你想應徵哪個職缺」，主按鈕「貼上職缺內容」，開始按鈕停用並說明原因 |
| 題組出題中 | `question_set.status = preparing` | 題目預覽骨架＋「Ava 正在依職缺和履歷出題⋯」，開始按鈕停用 |
| 沒有履歷 | `onboarding.has_resume = false` | 履歷列顯示「上傳履歷」與「選填」說明；面試建議頁提示上傳後可看到優勢與落差 |
| 有暫停中的面試 | `active_interview != null` | 橫幅「你有一場暫停中的面試」：繼續面試／結束並產生報告 |
| 沒有任何報告 | 報告列表為空 | 「完成第一場面試後，逐題評分和改善建議會出現在這裡」＋「開始第一場面試」 |

## 22. 背景工作生命週期

佇列在 Redis（arq），PostgreSQL `background_jobs` 是 outbox 與執行紀錄。完整投遞時序見 [architecture.md §4.3.3](architecture.md)。

```mermaid
stateDiagram-v2
    [*] --> queued: INSERT（與業務資料同一交易）
    queued --> queued: COMMIT 後投遞 arq，寫 dispatched_at
    queued --> running: Worker 取得，條件更新成功
    running --> succeeded: handler 成功
    running --> retrying: 失敗且 attempts < max，arq Retry 指數退避
    retrying --> running: 重試時間到
    running --> dead: 失敗且 attempts ≥ max
    running --> retrying: started_at 超過 10 分鐘（卡住回收）
    succeeded --> [*]
    dead --> [*]: 告警，人工處理
```

```mermaid
flowchart LR
    subgraph PG["PostgreSQL"]
        OB[("background_jobs outbox")]
    end
    subgraph RD["Redis"]
        QI["arq:queue:interactive"]
        QD["arq:queue:default"]
    end
    API["FastAPI"] -->|"交易內寫入"| OB
    API -->|"COMMIT 後投遞"| QI & QD
    SW["sweep_outbox 每 30 秒"] -->|"未投遞或遺失"| OB
    SW -->|"重新投遞（相同 _job_id）"| QI & QD
    QI --> WI["interactive worker：TTS、轉錄"]
    QD --> WD["default worker：解析、生成、評分、報告、排程"]
    WI & WD -->|"更新狀態"| OB
```

```mermaid
flowchart LR
    T0["POST /targets"] --> J
    R["parse_resume"] --> M["compute_matches"]
    J["parse_job"] --> M
    J --> Q["generate_questions（initial）"]
    J --> P["generate_prep"]
    TQ["synthesize_tts"] --> RDY["場次 ready"]
    T["transcribe_attempt"] --> EV["evaluate_attempt"]
    EV --> RP["build_report（全部完成時）"]
    BR["build_rubric"]
    CRON["arq cron：sweep_outbox／pause_lost_sessions／expire_paused_sessions／purge_expired_audio／maintain_partitions"]
```

## 23. AI 呼叫與 Log 記錄

```mermaid
sequenceDiagram
    autonumber
    participant SVC as 任一 Agent / Worker
    participant LC as LLMClient
    participant AI as OpenAI
    participant DB as PostgreSQL
    participant LOG as stdout / Sentry

    SVC->>LC: call(purpose, model, prompt_version, schema, user_id, session_id)
    LC->>LC: 記錄開始時間、request_id
    LC->>AI: 請求（逾時、最多重試 2 次）
    alt 成功
        AI-->>LC: 結果＋用量
        LC->>LC: 依 Structured Outputs schema 解析
        LC->>DB: INSERT llm_calls（tokens、audio_seconds、cost_usd、latency_ms、status=ok）
        LC-->>SVC: 已驗證的物件
    else 失敗或逾時
        LC->>DB: INSERT llm_calls（status=error/timeout、error_code）
        LC->>LOG: 結構化錯誤 log＋Sentry
        LC-->>SVC: 拋出 UpstreamError（由工作重試機制處理）
    end
```

## 24. 使用者完整旅程

```mermaid
flowchart TD
    A["註冊／登入"] --> C{"有目標職缺？"}
    C -- 沒有 --> D["貼上職缺內容（或從職缺庫挑選）"]
    D --> E["Ava 自動出題＋產生面試建議"]
    C -- 有 --> F["新面試頁：上次的設定已選好"]
    E --> F
    B["上傳履歷（選填）"] -.-> E
    F --> G{"想先準備？"}
    G -- 看面試建議 --> P["面試建議：優勢、補強、可能題目 → 加入題組"]
    G -- 調整題目 --> Q["題庫生成：請 Ava 出題、編輯、排序"]
    P --> F
    Q --> F
    G -- 直接開始 --> H["面試：逐題播放、回答、可重錄／跳過／暫停"]
    H --> I["Ava 逐題評分（評分中 → 完成通知）"]
    I --> J["報告：逐題原題、逐字稿、聽錄音、做得好、改善建議、可以這樣說"]
    J --> K{"下一步"}
    K -- 弱項加入題組 --> F
    K -- 再練一次 --> F
    K -- 換職缺 --> C
```

## 25. 職缺 ETL 與定期檢查

只存事實與 Ava 寫的摘要，不轉貼原文；每筆平台職缺都附原始網址（詳情「前往原始職缺頁 ↗」）。

```mermaid
flowchart TD
    C["cron 每日（之後改 EventBridge＋Lambda）"] --> L{"取得 ai:lock:job_ingest:{category}？"}
    L -- 否 --> X["略過（已有執行中）"]
    L -- 是 --> R["INSERT job_ingest_runs（running）"]
    R --> S{"公司有公開 ATS API？"}
    S -- "是（Greenhouse／Lever）" --> A1["呼叫公開職缺 API"]
    S -- 否 --> A2["Job Extractor：Responses API web_search → JSON（含原始網址）"]
    A1 & A2 --> V["程式驗證：Schema、網域白名單、HEAD 200、公司與網域一致、網址正規化去重"]
    V -- 不通過 --> D["丟棄，計入統計"]
    V -- 通過 --> K["Job Classifier：分類、資歷、摘要、信心分數"]
    K --> Q{"信心 ≥ 0.7 且沒有警示？"}
    Q -- 是 --> P["UPSERT job_posts review_status = published"]
    Q -- 否 --> PR["UPSERT job_posts review_status = pending_review"]
    PR --> AD["後台審核佇列：上架／拒絕／修改分類"]
    P & PR --> F["UPDATE job_ingest_runs 統計與成本（succeeded）"]
```

```mermaid
flowchart TD
    V0["每日 cron：檢查 last_verified_at 最舊的 active 平台職缺"] --> V1["HEAD／GET source_url"]
    V1 --> V2{"結果"}
    V2 -- "200 且仍在刊登" --> V3["last_verified_at = now()"]
    V2 -- "404／已關閉" --> V4["status = closed"]
    V2 -- 逾時 --> V5{"連續失敗 3 次？"}
    V5 -- 是 --> V4
    V5 -- 否 --> V6["明天再試"]
    V3 --> V7{"刊登超過 30 天未再被搜尋到？"}
    V7 -- 是 --> V4
    V4 --> V8["已被設為目標職缺的保留，練習紀錄不受影響"]
    A0["每日 cron：Job Auditor 抽樣前一天上架的職缺"] --> A1["產生疑似錯誤清單"] --> A2["email 摘要給管理者（不自動修改）"]
```

## 26. 准入控制與 OpenAI 限流

瓶頸是 OpenAI 速率限制，因此優先保護**進行中的面試**。

```mermaid
flowchart TD
    N["POST /interviews（開始面試）"] --> N1{"ai:live_interviews 數量與 limiter 剩餘容量 < 門檻？"}
    N1 -- 否 --> N2["503 SERVICE_BUSY ＋ Retry-After"] --> N3["前端：「目前人數較多，約 N 分鐘後再試」"]
    N1 -- 是 --> N4["建立場次，ZADD ai:live_interviews"]
```

```mermaid
flowchart TD
    C["任何 OpenAI 呼叫（LLMClient）"] --> P{"優先順序"}
    P -- "面試中：追問、快速轉錄、TTS" --> S1["可使用全部名額（含保留的 30%）"]
    P -- "評分、報告" --> S2["只能用一般名額"]
    P -- "出題、建議" --> S2
    P -- "職缺 ETL" --> S3["最低優先，只在空閒時執行"]
    S1 & S2 & S3 --> T{"取得 ai:sem:openai:{model} 名額且 TPM 未超過？"}
    T -- 否 --> W["排隊等候（面試中最多等 2 秒，超過走降級）"]
    W --> T
    T -- 是 --> O["呼叫 OpenAI"]
    O --> R{"結果"}
    R -- 成功 --> Rel["釋放名額，寫入 llm_calls"]
    R -- "429／5xx" --> B["指數退避＋抖動，尊重 Retry-After，最多 3 次"]
    B --> T
    W -. "面試中逾時" .-> G["降級：fixed → 通用追問；adaptive → 不追問；面試不中斷"]
```

## 27. Live 即時對談（GPT‑Live）

使用者在新面試頁選「Live 對談」。和逐題模式的差別：**由 GPT‑Live 自己決定何時說話、可以被打斷**，所以面試官要知道的事在開始前準備好；結束後才把對話切成題目評分。設計見 [architecture.md §6.10](architecture.md)。

```mermaid
sequenceDiagram
    autonumber
    actor U as 使用者
    participant FE as 前端 pages/live.js
    participant API as FastAPI
    participant W as Worker
    participant AI as OpenAI（推理模型）
    participant GL as GPT‑Live

    U->>FE: 方式選「Live 對談」→ 開始 Live 面試（先取得麥克風權限）
    FE->>API: POST /interviews { voice_mode: live }
    API->>API: 題庫前 N 題存成 live_brief.seeds（不建立 session_questions）
    API->>W: prepare_live
    W->>AI: Interview Brief：讀職缺＋履歷＋種子 → 必考能力、履歷亮點／疑點、議程
    W->>API: live_brief 寫回，status = ready
    FE->>API: 輪詢到 ready，顯示「Ava 準備聊：…」
    U->>FE: 開始對談（使用者手勢，瀏覽器才允許播放聲音）
    FE->>API: POST /start（phase 固定 idle）
    FE->>FE: RTCPeerConnection＋麥克風 track＋data channel oai-events → offer（等 ICE）
    FE->>API: POST /live/connect { sdp }
    API->>GL: POST /v1/live/sessions { session: instructions＋input＋delegation, transport: webrtc }
    GL-->>API: SDP answer
    API-->>FE: sdp、時間上限
    GL-->>U: Ava 打招呼、請自我介紹
    loop 對談
        U->>GL: 直接說話（可以插話）
        GL-->>FE: input／output_transcript.delta（雙方字幕）
        FE->>FE: 換人說話就把上一段收尾
        FE->>API: 每 3 秒 POST /live/turns（seq 去重）
        opt 有委派模型
            GL-->>FE: response.event：mark_topic_done → 更新進度條
        end
    end
    FE->>GL: 剩 90 秒：session.instructions.append「請收尾、讓候選人反問、說結語」
    alt Ava 呼叫 end_interview
        FE->>FE: 等 3.5 秒讓結語說完
    else 使用者按「結束面試」或超時 30 秒（畫面上倒數）
        FE->>FE: 直接結束
    end
    FE->>GL: session.close → session.closed（usage.seconds）
    FE->>API: POST /live/turns（剩下的段落＋usage_seconds）
    FE->>API: POST /end
    API->>W: 候選人有說話 → completed，排 segment_live
    W->>AI: Transcript Segmenter：逐字稿 → 主題目＋追問（只回 seq）
    W->>W: 寫入 session_questions／answer_attempts（字幕即逐字稿）→ evaluate_attempt → build_report
```

暫停、斷線：前端先 `session.close` 並補送段落，再呼叫 `pause`；繼續時 `resume` → 重新 `live/connect`，後端帶回最近 30 段對話，Ava 用一句話歡迎回來、接著剛才的話題。WebRTC 斷線時顯示「重新連線」，對話不會遺失（已送出的段落都在 `session_turns`）。
