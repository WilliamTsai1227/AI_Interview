-- 0031 點數錢包（使用者決定，2026-12-14、2026-12-15）
--   不再有每月點數，改成購買制；點數一律是整數。
--   credit_grants：每一筆入帳的點數（一個「批次」）。購買的點數永久有效（expires_at NULL）；
--     贈送的點數（註冊、加贈、邀請、活動碼、管理者補發）入帳一年後過期。扣點時先扣會過期的（最早到期的先扣），購買的最後扣。
--   credit_charges：每一次功能扣點。功能固定價格，開始前就告知；開始時先「預扣」（held），
--     完成時結算（settled，Live 依實際時間、提前結束依實際完成的題數，多扣的退回），服務失敗整筆退回（refunded）。
--     預扣當下就從批次扣掉，所以可用點數不含預扣中的點數；不會有負數或欠款。
--   credit_charge_lots：每一次扣點是從哪幾個批次扣的（結算、退款時退回原本的批次）。
--   credit_tx：點數異動紀錄（只新增、不修改），「使用紀錄」頁籤與對帳用。
--   app_settings：管理後台可以改的設定（註冊贈點、功能價格等），不用重新部署。
--   等級：free（免費會員，Live 有長度上限）、pro（付費會員：買過點數）、unlimited（內部帳號，不扣點）。
--   plans.monthly_credits 只剩「NULL = 不扣點」的意思；其他方案改成 0（舊欄位保留，滾動更新時舊版程式還會讀）。

CREATE TABLE credit_grants (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source      text NOT NULL CHECK (source IN ('purchase', 'conversion', 'bonus', 'signup', 'admin', 'referral', 'promo')),
  amount      int NOT NULL CHECK (amount > 0),
  remaining   int NOT NULL CHECK (remaining >= 0 AND remaining <= amount),
  expires_at  timestamptz,                                          -- NULL = 永久有效（購買的點數）
  order_id    uuid REFERENCES payment_orders(id) ON DELETE SET NULL,
  created_by  uuid REFERENCES users(id) ON DELETE SET NULL,          -- 管理者補發時是誰
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_credit_grants_open ON credit_grants(user_id) WHERE remaining > 0;
CREATE INDEX ix_credit_grants_user ON credit_grants(user_id, created_at DESC);
CREATE UNIQUE INDEX ux_credit_grants_signup ON credit_grants(user_id) WHERE source = 'signup';           -- 註冊贈點每人一次
CREATE UNIQUE INDEX ux_credit_grants_order ON credit_grants(order_id, source) WHERE order_id IS NOT NULL;  -- 同一張訂單只入帳一次

CREATE TABLE credit_charges (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  feature     text NOT NULL,                                       -- 功能代碼（membership.rates）
  ref_id      uuid,                                                -- 面試場次、職缺、履歷等；同一個功能同一個對象只扣一次
  held        int NOT NULL CHECK (held > 0),                       -- 開始時扣的點數（固定價格或最高價格）
  charged     int CHECK (charged >= 0 AND charged <= held),        -- 結算後實際扣的點數
  refunded    int NOT NULL DEFAULT 0 CHECK (refunded >= 0 AND refunded <= held),
  status      text NOT NULL CHECK (status IN ('held', 'settled', 'refunded')),
  detail      jsonb NOT NULL DEFAULT '{}'::jsonb,                  -- 當時的價格（之後改價不影響這一筆）
  created_at  timestamptz NOT NULL DEFAULT now(),
  settled_at  timestamptz
);
CREATE UNIQUE INDEX ux_credit_charges_ref ON credit_charges(feature, ref_id) WHERE ref_id IS NOT NULL;
CREATE INDEX ix_credit_charges_user ON credit_charges(user_id, created_at DESC);
CREATE INDEX ix_credit_charges_held ON credit_charges(user_id) WHERE status = 'held';

CREATE TABLE credit_charge_lots (
  charge_id   uuid NOT NULL REFERENCES credit_charges(id) ON DELETE CASCADE,
  grant_id    uuid NOT NULL REFERENCES credit_grants(id) ON DELETE CASCADE,
  amount      int NOT NULL CHECK (amount >= 0),                    -- 目前還扣在這個批次上的點數（退回時減少）
  PRIMARY KEY (charge_id, grant_id)
);

CREATE TABLE credit_tx (
  id             bigserial PRIMARY KEY,
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind           text NOT NULL CHECK (kind IN ('grant', 'charge', 'release', 'refund', 'adjust', 'expire')),
  amount         int NOT NULL,                                      -- 入帳為正、扣點為負
  balance_after  int NOT NULL,                                      -- 異動後的可用點數
  feature        text,
  charge_id      uuid REFERENCES credit_charges(id) ON DELETE SET NULL,
  grant_id       uuid REFERENCES credit_grants(id) ON DELETE SET NULL,
  note           text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_credit_tx_user ON credit_tx(user_id, id DESC);

CREATE TABLE app_settings (
  key         text PRIMARY KEY,
  value       jsonb NOT NULL,
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_app_settings_updated BEFORE UPDATE ON app_settings FOR EACH ROW EXECUTE FUNCTION set_updated_at();
INSERT INTO app_settings (key, value) VALUES ('signup_credits', '40') ON CONFLICT (key) DO NOTHING;

-- 訂單記下當時的加贈點數（之後改商品不影響已付款的訂單）
ALTER TABLE payment_orders ADD COLUMN bonus_credits int NOT NULL DEFAULT 0;

-- 點數包：NT$59／149／299（價格管理後台可以改）
INSERT INTO credit_packs (code, price_twd) VALUES ('topup_starter', 59), ('topup_practice', 149), ('topup_intensive', 299)
ON CONFLICT (code) DO NOTHING;

-- ---------- 既有會員轉換（正式站還沒有人付過錢） ----------
-- 1. 原本的加購點數 → 永久有效的點數（比照購買）
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT id, 'conversion', ceil(bonus_credits)::int, ceil(bonus_credits)::int, NULL, '改成購買制：原本的加購點數'
  FROM users WHERE bonus_credits > 0 AND status <> 'deleted';
UPDATE users SET bonus_credits = 0 WHERE bonus_credits > 0;

-- 2. 管理者指派的 Plus／Pro（還沒到期）→ 這個月的方案點數換成永久有效的點數，等級改成付費會員、不會到期
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT u.id, 'conversion', ceil(p.monthly_credits)::int, ceil(p.monthly_credits)::int, NULL, '改成購買制：原本的 ' || p.name || ' 方案'
  FROM users u JOIN plans p ON p.code = u.plan
 WHERE u.plan IN ('pro', 'max') AND u.status <> 'deleted' AND p.monthly_credits > 0
   AND (u.plan_expires_at IS NULL OR u.plan_expires_at > now());
UPDATE users SET plan = 'pro', plan_expires_at = NULL
 WHERE plan IN ('pro', 'max') AND (plan_expires_at IS NULL OR plan_expires_at > now());
UPDATE users SET plan = 'free', plan_expires_at = NULL WHERE plan IN ('pro', 'max');

-- 3. 已驗證 Email 的既有會員補一次註冊贈點（新會員在 Google 登入驗證後才會拿到）
INSERT INTO credit_grants (user_id, source, amount, remaining, expires_at, note)
SELECT id, 'signup', 40, 40, now() + interval '365 days', '註冊贈點'
  FROM users WHERE status <> 'deleted' AND plan <> 'unlimited' AND email_verified_at IS NOT NULL
ON CONFLICT DO NOTHING;

-- 上面的入帳寫進異動紀錄
INSERT INTO credit_tx (user_id, kind, amount, balance_after, grant_id, note, created_at)
SELECT user_id, 'grant', amount, sum(amount) OVER (PARTITION BY user_id ORDER BY created_at, id), id, note, created_at
  FROM credit_grants;

-- 等級：free = 免費會員（Live 上限沿用 8 分鐘）、pro = 付費會員、max 停用
UPDATE plans SET name = '免費會員', monthly_credits = 0, monthly_interview_limit = NULL WHERE code = 'free';
UPDATE plans SET name = '付費會員', monthly_credits = 0, monthly_interview_limit = NULL, live_max_minutes = NULL, price_twd = 0,
                 is_active = true WHERE code = 'pro';
UPDATE plans SET monthly_credits = 0, is_active = false, price_twd = 0 WHERE code = 'max';
UPDATE plans SET name = '不限（內部）' WHERE code = 'unlimited';
