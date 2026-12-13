-- 使用者自己標記「已經應徵這個職缺」：記應徵日期，NULL ＝還沒應徵
ALTER TABLE target_jobs ADD COLUMN applied_at timestamptz;
