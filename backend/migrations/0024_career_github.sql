-- 0024 個人資料記住 GitHub 帳號：能力落差分析、履歷修改直接列出這個帳號的公開 repo，不用每次貼網址。
ALTER TABLE career_profiles ADD COLUMN github_username text NOT NULL DEFAULT '';
