-- 0032 邀請碼與活動碼（使用者決定，2026-12-14、2026-12-15）
--   邀請碼：每個使用者一組（users.invite_code，第一次打開「邀請朋友」時才產生）。
--     被邀請的人在註冊後 90 天內可以填一次；填碼後先記成 pending，等被邀請的人「完成第一場面試」才雙方各拿點數（qualified）。
--     每個邀請人每月最多拿 referral_monthly_cap 次（超過的仍然算邀請成功，只是不給邀請人點數）。
--   活動碼：管理者建立，設定送幾點、總共能用幾次、到期日、可以隨時停用；每個人每個碼只能兌換一次，兌換當下就入帳。
--   拿到的點數都是贈送的點數（credit_grants.source = referral／promo），入帳一年後過期。
--   點數與上限都放在 app_settings，管理後台可以改。

ALTER TABLE users
  ADD COLUMN invite_code text,
  ADD COLUMN referred_by uuid REFERENCES users(id) ON DELETE SET NULL,
  ADD COLUMN referred_at timestamptz;
CREATE UNIQUE INDEX ux_users_invite_code ON users(invite_code) WHERE invite_code IS NOT NULL;
CREATE INDEX ix_users_referred_by ON users(referred_by) WHERE referred_by IS NOT NULL;

CREATE TABLE promo_codes (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code        text NOT NULL UNIQUE CHECK (code ~ '^[A-Z0-9_-]{3,32}$'),
  credits     int NOT NULL CHECK (credits > 0),
  max_uses    int CHECK (max_uses IS NULL OR max_uses > 0),        -- NULL = 不限次數
  used_count  int NOT NULL DEFAULT 0 CHECK (used_count >= 0),
  expires_at  timestamptz,                                         -- NULL = 不到期
  is_active   boolean NOT NULL DEFAULT true,
  note        text,
  created_by  uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_promo_codes_updated BEFORE UPDATE ON promo_codes FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- 每一次兌換（邀請碼或活動碼）
CREATE TABLE code_redemptions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind             text NOT NULL CHECK (kind IN ('referral', 'promo')),
  promo_id         uuid REFERENCES promo_codes(id) ON DELETE CASCADE,
  inviter_id       uuid REFERENCES users(id) ON DELETE SET NULL,
  code             text NOT NULL,                                  -- 當時填的碼（客服查詢用）
  status           text NOT NULL DEFAULT 'qualified' CHECK (status IN ('pending', 'qualified')),
  credits          int NOT NULL DEFAULT 0,                         -- 兌換的人拿到幾點
  inviter_credits  int NOT NULL DEFAULT 0,                         -- 邀請人拿到幾點（超過每月上限就是 0）
  qualified_at     timestamptz,                                    -- 邀請：被邀請的人完成第一場面試的時間
  created_at       timestamptz NOT NULL DEFAULT now(),
  CHECK ((kind = 'promo') = (promo_id IS NOT NULL)),
  CHECK ((status = 'qualified') = (qualified_at IS NOT NULL))
);
CREATE UNIQUE INDEX ux_redemptions_referral ON code_redemptions(user_id) WHERE kind = 'referral';
CREATE UNIQUE INDEX ux_redemptions_promo ON code_redemptions(user_id, promo_id) WHERE kind = 'promo';
CREATE INDEX ix_redemptions_inviter ON code_redemptions(inviter_id, qualified_at) WHERE inviter_id IS NOT NULL;
CREATE INDEX ix_redemptions_promo ON code_redemptions(promo_id, created_at DESC) WHERE promo_id IS NOT NULL;

INSERT INTO app_settings (key, value) VALUES
  ('referral_invitee_credits', '30'),
  ('referral_inviter_credits', '30'),
  ('referral_monthly_cap', '6'),
  ('referral_window_days', '90')
ON CONFLICT (key) DO NOTHING;
