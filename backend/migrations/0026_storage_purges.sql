-- 待刪除的 S3 物件：刪資料的交易裡寫入，交易提交後才刪檔；刪失敗的留在這裡由 worker 重試，刪成功才移除。
CREATE TABLE storage_purges (
  key         text PRIMARY KEY,
  attempts    int NOT NULL DEFAULT 0,
  last_error  text,
  next_at     timestamptz NOT NULL DEFAULT now(),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX storage_purges_next_at ON storage_purges (next_at);
