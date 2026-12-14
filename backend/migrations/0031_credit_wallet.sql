-- 0031 點數改成購買制（使用者決定，2026-12-14）
--   不再有每月點數。每一筆點數（購買、註冊贈點、管理者補發）各自從入帳起算一年後過期，扣點時先扣最早到期的。
--   credit_grants：每一筆入帳的點數；remaining 是這筆還剩多少。過期的不刪，只是不再算進餘額。
--   users.credit_debt：點數不夠付已經開始的工作（面試收尾、評分、報告）時先記欠款，下次入帳先抵。
--   app_settings：管理後台可以改的設定（註冊贈點等），不用重新部署。
--   等級：free（免費會員，Live 有長度上限）、pro（付費會員：買過點數，Live 不限長度）、unlimited（內部帳號，不扣點）。
--   plans.monthly_credits 只剩「NULL = 不扣點」的意思；其他方案改成 0（舊欄位保留，滾動更新時舊版程式還會讀）。

CREATE TABLE credit_grants (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source      text NOT NULL CHECK (source IN ('purchase', 'signup', 'admin', 'referral', 'promo', 'conversion')),
  amount      numeric(10,2) NOT NULL CHECK (amount > 0),
  remaining   numeric(12,4) NOT NULL   -- 每次 AI 呼叫可能只扣零點幾點，用 4 位小數才不會被捨去
  CHECK (remaining >= 0 AND remaining <= amount),
  expires_at  timestamptz NOT NULL,
  order_id    uuid REFERENCES payment_orders(id) ON DELETE SET NULL,
  created_by  uuid REFERENCES users(id) ON DELETE SET NULL,     -- 管理者補發時是誰
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_credit_grants_open ON credit_grants(user_id, expires_at) WHERE remaining > 0;
CREATE INDEX ix_credit_grants_user ON credit_grants(user_id, created_at DESC);

ALTER TABLE users ADD COLUMN credit_debt numeric(12,4) NOT NULL DEFAULT 0 CHECK (credit_debt >= 0);

CREATE TABLE app_settings (
  key         text PRIMARY KEY,
  value       jsonb NOT NULL,
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_app_settings_updated BEFORE UPDATE ON app_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at();
INSERT INTO app_settings (key, value) VALUES ('signup_credits', '30') ON CONFLICT (key) DO NOTHING;

-- 點數包：80／200／500 點（價格管理後台可以改）
INSERT INTO credit_packs (code, price_twd) VALUES ('credits_200', 449), ('credits_500', 999) ON CONFLICT (code) DO NOTHING;

-- ---------- 既有會員轉換（正式站還沒有人付過錢） ----------
-- 1. 原本的加購點數 → 一筆一年後過期的點數
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT id, 'conversion', bonus_credits, bonus_credits, now() + interval '365 days', '改成購買制：原本的加購點數'
  FROM users WHERE bonus_credits > 0 AND status <> 'deleted';
UPDATE users SET bonus_credits = 0 WHERE bonus_credits > 0;

-- 2. 管理者指派的 Plus／Pro（還沒到期）→ 這個月的方案點數換成一筆點數，等級改成付費會員、不會到期
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT u.id, 'conversion', p.monthly_credits, p.monthly_credits, now() + interval '365 days', '改成購買制：原本的 ' || p.name || ' 方案'
  FROM users u JOIN plans p ON p.code = u.plan
 WHERE u.plan IN ('pro', 'max') AND u.status <> 'deleted' AND p.monthly_credits > 0
   AND (u.plan_expires_at IS NULL OR u.plan_expires_at > now());
UPDATE users SET plan = 'pro', plan_expires_at = NULL
 WHERE plan IN ('pro', 'max') AND (plan_expires_at IS NULL OR plan_expires_at > now());
UPDATE users SET plan = 'free', plan_expires_at = NULL WHERE plan IN ('pro', 'max');

-- 3. 每個既有會員都補一次註冊贈點（新會員註冊時才會拿到，舊會員在這裡補）
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT id, 'signup', 30, 30, now() + interval '365 days', '改成購買制：註冊贈點'
  FROM users WHERE status <> 'deleted' AND plan <> 'unlimited';

-- 等級：free = 免費會員（Live 上限沿用 8 分鐘）、pro = 付費會員、max 停用
UPDATE plans SET name = '免費會員', monthly_credits = 0, monthly_interview_limit = NULL WHERE code = 'free';
UPDATE plans SET name = '付費會員', monthly_credits = 0, monthly_interview_limit = NULL, live_max_minutes = NULL, price_twd = 0,
                 is_active = true WHERE code = 'pro';
UPDATE plans SET monthly_credits = 0, is_active = false, price_twd = 0 WHERE code = 'max';
UPDATE plans SET name = '不限（內部）' WHERE code = 'unlimited';
