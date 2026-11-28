---
name: merge-plan
description: 檢查 GitHub 上還有哪些分支沒合併進 main，排出合併順序並給出逐步的 SOP（只檢查、不合併）。使用者說「哪些分支要合併」「合併順序」「merge plan」時用這個。
argument-hint: [主分支名稱，預設 main]
---

檢查遠端還沒合併進主分支的分支，排出合併順序，寫出可以照做的 SOP。

使用者補充說明：$ARGUMENTS

## 最高規則：只檢查，不動手

- **不要** merge、push、rebase、checkout、開或合併 PR、刪分支。這個 skill 只產出報告。
- 使用者看完報告、明確說「幫我合併 X」之後，才可以另外動手，而且一次只做他說的那一步。
- commit 訊息、PR 說明都不加任何協作者或工具標註（同 commit-push 的規則）。

## 步驟

### 1. 跑檢查腳本

```bash
python3 .claude/skills/merge-plan/merge_plan.py $ARGUMENTS
```

腳本會 `git fetch --prune`，然後在記憶體裡試合（`git merge-tree`），不碰工作目錄。它輸出：
每個未合併分支（領先／落後幾個 commit、和 main 會不會衝突）、**包含關係**、**兩兩衝突**、開著的 PR、一個基本的合併順序。

PR 查詢：有登入的 `gh` 就用 `gh`；沒有就用 GitHub 公開 API（私人 repo 會查不到，請使用者到網頁確認）。

### 2. 決定最後的順序

腳本的順序只保證「被包含的分支先合」。再依下面的規則調整，並說明理由：

1. **被包含的先合**：A 包含 B 時，B 一定排在 A 前面。也可以只合 A（B 會一起進去），但分開合 PR 比較好審，main 的歷史也比較清楚。
2. **會衝突的兩個獨立分支**：比較大、比較多人依賴的先合；比較小的那個排後面，合之前先把 main 合進來解衝突。
3. **落後 main 的分支**（behind > 0）：合之前要先把 main 合進來、重跑測試。
4. **只有設計稿、文件的分支**可以往前排；動到資料庫 migration 的分支要注意彼此的編號順序。
5. 有開著的 PR，順序以 PR 為單位講。看到草稿 PR 或已經關掉的分支，要提醒使用者。

每個要合的分支，順便看一下它的 commit 和改到的檔案（`git diff --stat origin/main...origin/<分支>`），一句話說明它在做什麼。

### 3. 輸出報告（繁體中文）

依序寫這幾段：

1. **一覽表**：分支｜在做什麼｜領先 commit 數｜包含哪些分支｜和誰衝突
2. **建議順序**：編號清單，每個附一句理由
3. **SOP**：照下面的範本，把分支名稱、衝突檔案換成實際的值；沒有衝突的步驟就省略解衝突那段
4. **注意事項**：衝突怎麼解（指出是哪幾行、建議保留哪邊）、哪些分支合完之後就可以刪

### SOP 範本（每個分支重複一次）

```bash
# 0. 同步
git fetch --prune origin

# 1. 落後 main 或排在衝突對象後面時：先把最新的 main 合進分支
git switch <分支> && git pull
git merge origin/main          # 有衝突就在這一步解，解完 git add + git commit
# 2. 跑測試（後端需要 docker compose up -d db redis）
cd backend && .venv/bin/pytest -q && cd ..
git push

# 3. 到 GitHub 開 PR：base 選 main、compare 選 <分支>，等 CI 通過、自己看過 diff
# 4. 合併時選「Create a merge commit」
# 5. 合完更新本機的 main，刪掉已合併的分支
git switch main && git pull
git branch -d <分支> && git push origin --delete <分支>
```

**為什麼要選「Create a merge commit」、不要選 Squash／Rebase：** 後面的分支常常包含前面分支的 commit。用 merge commit 合，這些 commit 在 main 上還是同一批，後面的 PR 只會顯示自己新增的部分；用 squash 或 rebase 會產生內容相同、但編號不同的新 commit，後面的分支合的時候會出現一堆重複的改動，甚至衝突。（這個 repo 一直都是用 merge commit。）

每合完一個分支，建議再跑一次這個 skill，確認剩下的分支狀態有沒有變。
