-- 0021 匯出到 Notion（spec/features/mcp-connectors.md 階段 2）
--   notion_workspaces：每個使用者一筆，記住放紀錄的 Notion 頁面（預設叫「AI Interview」），
--                      以及頁面裡每一類紀錄的 inline 資料庫（databases：{"interview_reports": {"data_source_id", "url"}}）
--   notion_records：哪一筆我們的資料匯出成了哪一個 Notion 頁面，再匯出一次時更新同一頁，不會重複新增
-- 新表，舊版程式不會讀寫，滾動更新期間不影響舊版 Pod
CREATE TABLE IF NOT EXISTS notion_workspaces (
  user_id         uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  root_page_id    text NOT NULL,
  root_page_title text NOT NULL,
  root_page_url   text,
  databases       jsonb NOT NULL DEFAULT '{}',
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS trg_notion_workspaces_updated ON notion_workspaces;
CREATE TRIGGER trg_notion_workspaces_updated BEFORE UPDATE ON notion_workspaces FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE IF NOT EXISTS notion_records (
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  database_key   text NOT NULL,            -- app/modules/notion/databases.py 的 key，例如 interview_reports
  ref_id         uuid NOT NULL,            -- 我們這邊的資料 id，例如面試 session id
  notion_page_id text NOT NULL,
  notion_url     text,
  exported_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, database_key, ref_id)
);
