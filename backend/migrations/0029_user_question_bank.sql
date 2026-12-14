-- 預設題庫：使用者自己準備、每個職缺都想練的題目（例如自我介紹、離職原因）。
-- 套用到職缺時複製一份進那個職缺的題組（source = 'user'），之後在職缺裡改不會影響預設題庫
CREATE TABLE IF NOT EXISTS user_questions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  order_no    int  NOT NULL,
  category    text NOT NULL DEFAULT '自訂',
  text        text NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_user_questions_user ON user_questions (user_id, order_no);
CREATE TRIGGER trg_user_questions_updated BEFORE UPDATE ON user_questions FOR EACH ROW EXECUTE FUNCTION set_updated_at();
