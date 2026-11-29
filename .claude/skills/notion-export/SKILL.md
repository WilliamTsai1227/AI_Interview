---
name: notion-export
description: 在 AI Interview 產品裡新增一類「匯出到使用者 Notion」的紀錄（例如題庫、面試建議、能力落差分析），照「AI Interview 頁面＋每類一個 inline 資料庫」的慣例實作。使用者說「把 X 也匯出到 Notion」「Notion 加一個資料庫」時用這個。跟 notion-dev／notion-design 這類把開發紀錄寫進「我們自己」Notion 的 skill 無關。
---

為 AI Interview 的使用者新增一類可以匯出到他自己 Notion 的紀錄。

規格見 `spec/features/mcp-connectors.md` 的〈階段 2：匯出到 Notion〉。動手前先讀，再讀這幾個檔案：

- `backend/app/modules/notion/databases.py`：所有紀錄分類的定義
- `backend/app/modules/notion/service.py`：`upsert_record()`，負責找頁面、建資料庫、新增或更新一筆
- `backend/app/modules/notion/reports.py`：面試報告的實作，新的一類照抄它的結構
- `frontend/js/components/notion.js`：`exportToNotion()`，負責檢查連線、選頁面、確認、顯示結果

## 慣例（不要改）

- 使用者的 Notion 裡有一個放紀錄的頁面，預設叫「AI Interview」。這個頁面可能是使用者自己選的既有頁面，也可能是我們建的。
- **每一類紀錄是這個頁面裡的一個 inline 資料庫**，每次匯出是資料庫裡的一筆。不要另外建頁面或資料夾。
- 同一筆資料再匯出一次時，是**更新同一頁**，不是新增一筆（`notion_records` 記住對應關係）。
- 寫入前一定讓使用者確認：前端 `exportToNotion()` 會先顯示確認框。
- 不經過 LLM，資料直接轉成 Notion 頁面。使用者或模型產生的文字一律先用 `reports.esc()` 跳脫，避免變成 Notion 的標籤。

## 步驟

1. **定義資料庫**：在 `databases.py` 的 `DATABASES` 加一筆，要填 `key`、`title`、`icon`、`description`、`schema`。
   - `schema` 用 `notion-create-database` 的 `CREATE TABLE` 語法；第一個欄位是 TITLE。
   - 欄位名稱一旦上線就不能改：使用者 Notion 裡已經建好的資料庫不會跟著改，寫入會失敗。要改只能新增欄位。
   - `title` 會被拿來在使用者選的頁面裡找同名資料庫，所以要取一個穩定、不容易撞名的名稱。
2. **轉換資料**：在 `backend/app/modules/notion/` 新增一個模組，例如 `questions.py`。
   - `render(data) -> (properties, content)`，`properties` 的鍵要跟 `schema` 的欄位名稱一致。
   - 日期用 `date:欄位:start` 加 `date:欄位:is_datetime`，數字直接給 number，SELECT 給選項名稱。
   - `export(user_id, ref_id)` 先用既有的 service 讀資料。這一步會檢查資料是不是這個使用者的，不是就回 404。讀到之後呼叫 `service.upsert_record(user_id, KEY, ref_id, properties=…, content=…, icon=…)`。
3. **API**：在 `notion/router.py` 加 `POST /notion/export/<種類>/{ref_id}`。
   - `GET /notion/records/{key}/{ref_id}` 是通用的，不用另外加。
4. **前端**：在對應頁面加一顆「匯出到 Notion」按鈕，呼叫 `exportToNotion({ key, refId, dbTitle, label, run })`。
   - 只有 `GET /notion` 回 `enabled: true` 時才顯示這顆按鈕，做法參考 `pages/report.js` 的 `notionOn`。
5. **測試**：在 `backend/tests/test_notion_export.py` 用 `FakeNotion` 加測試，至少涵蓋：
   - 第一次匯出會建立資料庫並新增一筆
   - 再匯出一次是更新同一頁
   - 文字有跳脫
6. **文件**：更新 `spec/features/mcp-connectors.md`，在〈紀錄分類〉表格加一列。

## Notion MCP 工具的實際格式（2026-11 實測）

- `notion-create-database` 建在頁面底下的資料庫是 `inline="false"`。`service._make_inline()` 會把頁面內容裡的標籤改成 `inline="true"`。
- `notion-create-pages` 回 `{"pages": [{"id", "url"}]}`，網址會帶 `?pvs=204`，存之前要去掉。
- `notion-fetch` 的頁面內容裡，資料庫長這樣：`<database url="…" data-source-url="collection://…" inline="…">名稱</database>`。
- 在資料庫新增一筆時，`parent` 要用 `{"type": "data_source_id", "data_source_id": …}`，不是 `database_id`。

## 不要做

- 不要把 Notion token 傳到前端或寫進 log。
- 不要開放刪除、移動頁面、改權限這類工具。
- 不要在使用者確認前寫入任何東西。
