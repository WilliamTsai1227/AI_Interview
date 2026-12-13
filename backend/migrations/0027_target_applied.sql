-- 使用者自己記錄的應徵進度：NULL ＝還沒應徵；applied_at 是第一次標成應徵的日期，application_updated_at 是最近一次改狀態的日期
ALTER TABLE target_jobs
  ADD COLUMN application_status text CHECK (application_status IN ('applied', 'interviewing', 'offer', 'rejected')),
  ADD COLUMN applied_at timestamptz,
  ADD COLUMN application_updated_at timestamptz;
