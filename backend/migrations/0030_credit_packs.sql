-- 加購點數包：價格改成存在資料庫，管理後台可以直接改（原本寫死在 app/modules/billing/catalog.py）。
--   code 對應 catalog.PRODUCTS 的商品代碼；點數數量仍由程式決定，這裡只放價格。
CREATE TABLE IF NOT EXISTS credit_packs (
  code        text PRIMARY KEY,
  price_twd   int  NOT NULL CHECK (price_twd > 0),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_credit_packs_updated BEFORE UPDATE ON credit_packs FOR EACH ROW EXECUTE FUNCTION set_updated_at();
INSERT INTO credit_packs (code, price_twd) VALUES ('credits_80', 199) ON CONFLICT (code) DO NOTHING;
