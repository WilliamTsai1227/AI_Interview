-- 0025 履歷健檢：先用 HR／用人主管的角度初篩「原履歷」，再問卡片補資訊，最後給修改建議；改寫成新版變成選用的最後一步。
--   screening：原履歷的初篩結果（產生卡片前先做，卡片針對它問）
--   advice：答完卡片後的修改建議清單
--   新狀態 advising（整理建議中）、advised（建議好了，可以選擇改寫）
-- 舊版程式不會產生新狀態，也不讀新欄位；滾動更新期間舊 Pod 照常運作
ALTER TABLE resume_revisions ADD COLUMN screening jsonb;
ALTER TABLE resume_revisions ADD COLUMN advice jsonb;
ALTER TABLE resume_revisions DROP CONSTRAINT resume_revisions_status_check;
ALTER TABLE resume_revisions ADD CONSTRAINT resume_revisions_status_check
  CHECK (status IN ('carding','answering','advising','advised','generating','ready','failed'));
