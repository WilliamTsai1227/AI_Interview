-- 0022 點數制額度：1 點 = 我們的 AI 成本 NT$1
--   原本的額度只看 token 數：推理模型、語音的單價比快速模型貴好幾倍卻算一樣，Live 面試（按分鐘計費）完全沒算進去。
--   改成每次呼叫依模型價格算出成本（llm_calls.cost_usd），換成點數累加；token 欄位保留做統計。
--   plans.monthly_credits      ：每月點數（NULL = 不限）
--   plans.live_max_minutes     ：可以開的 Live 面試最長幾分鐘（NULL = 不限、0 = 不能用 Live）
--   users.credit_limit_override：個人每月點數上限（客服補額度、特殊合約）；取代 token_limit_override
--   users.bonus_credits        ：加購點數，不會每月重置；每月點數用完後才扣
--   user_token_usage.credits_used ：本月花掉的點數（含加購點數）；bonus_spent：其中由加購點數支付的部分

ALTER TABLE plans
  ADD COLUMN monthly_credits  numeric(10,2) CHECK (monthly_credits IS NULL OR monthly_credits >= 0),
  ADD COLUMN live_max_minutes int CHECK (live_max_minutes IS NULL OR live_max_minutes >= 0);

ALTER TABLE users
  ADD COLUMN credit_limit_override numeric(10,2) CHECK (credit_limit_override IS NULL OR credit_limit_override >= 0),
  ADD COLUMN bonus_credits         numeric(10,2) NOT NULL DEFAULT 0 CHECK (bonus_credits >= 0);

ALTER TABLE user_token_usage
  ADD COLUMN credits_used numeric(12,4) NOT NULL DEFAULT 0,
  ADD COLUMN bonus_spent  numeric(12,4) NOT NULL DEFAULT 0;

ALTER TABLE user_plan_changes
  ADD COLUMN credit_limit_override numeric(10,2),
  ADD COLUMN bonus_credits_added   numeric(10,2);

-- 方案：Free 25 點（Live 只開放 8 分鐘）、Plus NT$399 150 點、Pro NT$799 350 點。
-- 面試次數不再另外限制（點數已經反映成本）；代碼 pro 沿用（顯示名稱是 Plus），新的 Pro 用代碼 max。
UPDATE plans SET monthly_credits = 25,  live_max_minutes = 8,    monthly_interview_limit = NULL WHERE code = 'free';
UPDATE plans SET monthly_credits = 150, live_max_minutes = NULL, monthly_interview_limit = NULL, price_twd = 399 WHERE code = 'pro';
UPDATE plans SET monthly_credits = NULL, live_max_minutes = NULL WHERE code = 'unlimited';
INSERT INTO plans (code, name, monthly_token_limit, monthly_interview_limit, monthly_credits, live_max_minutes, price_twd, sort_order)
VALUES ('max', 'Pro', NULL, NULL, 350, NULL, 799, 30)
ON CONFLICT (code) DO NOTHING;
