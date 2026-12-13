-- 使用者自己填（貼上職缺時填的、之後重新命名的）職稱與公司名稱：Ava 解析或重新出題時不覆蓋
ALTER TABLE job_posts
  ADD COLUMN IF NOT EXISTS title_locked boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS company_locked boolean NOT NULL DEFAULT false;
