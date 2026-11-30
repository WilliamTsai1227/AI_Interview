-- 0023 付款訂單（藍新金流幕前支付，一次付清）
--   一張訂單 = 一次付款：買 30 天／365 天的方案，或加購點數包。付款成功（藍新背景通知或付款後導回，先到的那個）
--   才延長方案或加點，同一張訂單只會處理一次（fulfilled_at）。
--   使用者刪除帳號後訂單保留（user_id 改成 NULL），對帳與報稅用。
--   之後要加定期定額或其他金流（例如 Paddle）時，沿用這張表，用 provider 區分。

CREATE TABLE payment_orders (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  order_no          text NOT NULL UNIQUE,                   -- 送給藍新的 MerchantOrderNo（英數底線，最多 30 字）
  user_id           uuid REFERENCES users(id) ON DELETE SET NULL,
  provider          text NOT NULL DEFAULT 'newebpay',
  product           text NOT NULL,                          -- plus_month / pro_year / credits_80 …（app/modules/billing/catalog.py）
  plan_code         text REFERENCES plans(code) ON UPDATE CASCADE,   -- 買方案時：要升級成的方案
  days              int CHECK (days IS NULL OR days > 0),            -- 買方案時：延長幾天
  credits           numeric(10,2) CHECK (credits IS NULL OR credits > 0),   -- 買點數包時：加幾點
  amount_twd        int NOT NULL CHECK (amount_twd > 0),
  status            text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'failed')),
  provider_trade_no text,                                   -- 藍新交易序號 TradeNo
  payment_type      text,                                   -- CREDIT …
  failure_message   text,
  paid_at           timestamptz,
  fulfilled_at      timestamptz,                            -- 已經延長方案／加點的時間；非 NULL 就不會再處理
  plan_expires_at   timestamptz,                            -- 處理後方案的新到期日（客服查詢用）
  notify_payload    jsonb,                                  -- 解密後的藍新回傳內容（不含卡號）
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_payment_orders_updated BEFORE UPDATE ON payment_orders FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX ix_payment_orders_user ON payment_orders(user_id, created_at DESC);
