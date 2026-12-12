---
name: deploy-ec2
description: 同步遠端（/sync-remote）→ 切到最新的 main → 執行 ./deploy/ec2/deploy-ec2.sh 部署到 AWS EC2 的正式環境 → 打 health check 確認。使用者打 /deploy-ec2，或說「部署到 EC2」「上正式環境」時使用。
disable-model-invocation: true
---

把 GitHub 上最新的 `main` 部署到 EC2（正式環境）。只有使用者自己下指令才跑，不要主動部署。

## 步驟

### 1. 同步遠端
```bash
~/.claude/skills/sync-remote/sync_remote.sh
```
用一兩行回報結果（`main` 前進了幾個 commit、有沒有被略過的分支）。

### 2. 部署前檢查（有任何一項不符合就停下來，說明狀況並問使用者，不要自己修）
- **工作目錄要乾淨**：`git status --porcelain` 有任何輸出就停。不要自己 stash 或 commit，問使用者要先 commit、stash 還是放棄。
- 記下目前所在的分支（`git branch --show-current`），最後回報時提醒使用者。
- 切到 main：`git switch main`
- **main 要跟 origin/main 一樣**：`git rev-parse main` 和 `git rev-parse origin/main` 不同就停。
  - 本地 main 領先（有沒推上去的 commit）：問要不要先推，或先不部署。
  - 跟遠端分岔：說明狀況，由使用者決定。不要 reset、不要 force push。
- 列出這次要部署的內容：
  ```bash
  git log --oneline -10 main
  ls backend/migrations | tail -5
  ```
  有新的 migration 要特別說，部署腳本會自動跑。

### 3. 部署
```bash
./deploy/ec2/deploy-ec2.sh
```
- 在專案根目錄執行。會 build image 推到 GHCR、跑 migration、等滾動更新，第一次 build 可能超過 10 分鐘：用 `run_in_background` 跑，等完成通知，不要輪詢。
- image 的 tag 是目前 commit 的前 12 碼；GHCR 已經有同一個 tag 就會略過 build。
- 腳本自己會檢查：`deploy/ec2/settings.env`、`backend/.env.prod` 存在且沒進 Git、`.env.prod` 沒有行尾註解、連到的叢集就是 EC2 那台。它說錯誤就照錯誤訊息回報，不要改設定檔繞過去。
- 失敗時：貼出最後幾行錯誤，說明卡在哪一步（build／推 GHCR／SSH tunnel／migration／滾動更新）。不要重試超過一次，也不要自己回滾。

### 4. 確認
```bash
DOMAIN=$(grep '^DOMAIN=' deploy/ec2/settings.env | cut -d= -f2-)
curl -s -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/api/v1/health"
```
- 200 才算成功。不是 200 就把狀況告訴使用者，看 `deploy/ec2/README.md` 的〈驗證〉找原因。
- 不要把 `settings.env`、`.env.prod` 的值印出來（網域可以說，金鑰、帳號不行）。

### 5. 回報
- 部署的 commit（`git log --oneline -1`）、image tag、health check 結果、有沒有跑新的 migration。
- 如果一開始不在 main，提醒使用者現在停在 main，原本在哪個分支。

## 出問題要回滾時
不要自己做，先問使用者。回滾方式：切到上一個正常的 commit（`git switch --detach <commit>`）再跑一次 `./deploy/ec2/deploy-ec2.sh`，GHCR 有那個 tag 會直接用。
注意 migration 不會倒回去，新版加的欄位會留著（舊版程式不讀它，通常沒問題）。
