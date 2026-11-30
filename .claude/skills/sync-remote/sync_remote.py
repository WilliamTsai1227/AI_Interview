#!/usr/bin/env python3
"""把 GitHub（origin）上所有分支的進度同步到本地。

會做的：
  - git fetch --prune
  - 遠端有、本地沒有的分支 → 建立同名的本地分支並追蹤遠端
  - 本地只是落後（可以快轉）→ 直接快轉；分支正在某個工作目錄裡使用時，那個目錄要沒有未 commit 的改動才快轉

不會做的（只回報，交給使用者決定）：
  - 兩邊都有新 commit（分岔）→ 列出兩邊的 commit，並在記憶體裡試合，列出會衝突的檔案
  - 本地有還沒推上去的 commit、遠端已經刪掉的分支、只在本地的分支
  - 不 push、不刪分支、不 reset、不強制覆蓋任何東西

用法：python3 .claude/skills/sync-remote/sync_remote.py [--dry-run]
"""
import subprocess
import sys

REMOTE = "origin"
DRY = "--dry-run" in sys.argv


def git(*args, cwd=None, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)
    if check and r.returncode != 0:
        sys.exit(f"!! git {' '.join(args)} 失敗：{r.stderr.strip()}")
    return r


def out(*args, cwd=None):
    return git(*args, cwd=cwd).stdout.strip()


def worktrees() -> dict[str, str]:
    """分支名稱 → 正在使用它的工作目錄。"""
    res, path = {}, None
    for line in out("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = line[9:]
        elif line.startswith("branch refs/heads/"):
            res[line[18:]] = path
    return res


def dirty(path: str) -> list[str]:
    """已追蹤檔案的未 commit 改動（未追蹤的新檔案不影響快轉）。"""
    return [ln for ln in git("status", "--porcelain", "--untracked-files=no", cwd=path).stdout.splitlines() if ln.strip()]


def conflicts(a: str, b: str) -> tuple[bool, list[str]]:
    r = git("merge-tree", "--write-tree", "--name-only", a, b, check=False)
    if r.returncode == 0:
        return True, []
    files = []
    for line in r.stdout.splitlines()[1:]:
        if not line.strip():
            break
        files.append(line.strip())
    return False, files


def commits(rng: str, n: int = 8) -> list[str]:
    return out("log", f"-{n}", "--format=%h %s（%an，%cs）", rng).splitlines()


def main():
    top = out("rev-parse", "--show-toplevel")
    print(f"## 同步 {REMOTE} → 本地{'（試跑，不會改動任何東西）' if DRY else ''}\n")
    f = git("-C", top, "fetch", "--prune", REMOTE, check=False)
    if f.returncode != 0:
        sys.exit(f"!! fetch 失敗（網路或權限）：{f.stderr.strip()}")

    remote = [r[len("refs/remotes/") + len(REMOTE) + 1:] for r in
              out("for-each-ref", f"refs/remotes/{REMOTE}", "--format=%(refname)").splitlines()
              if r != f"refs/remotes/{REMOTE}/HEAD"]
    local = {}
    for line in out("for-each-ref", "refs/heads", "--format=%(refname:short)|%(upstream:short)|%(upstream:track)").splitlines():
        name, up, track = line.split("|", 2)
        local[name] = (up, track)
    wt = worktrees()

    created, ffwd, same, ahead, diverged, blocked, other_up = [], [], [], [], [], [], []
    for b in sorted(remote):
        rb = f"{REMOTE}/{b}"
        if b not in local:
            if not DRY:
                git("branch", "--track", b, rb)
            created.append(b)
            continue
        up, _ = local[b]
        if up != rb:
            other_up.append((b, up or "（沒有追蹤）"))
            continue
        a, behind = (int(x) for x in out("rev-list", "--left-right", "--count", f"{b}...{rb}").split())
        if a == 0 and behind == 0:
            same.append(b)
        elif a == 0:
            path = wt.get(b)
            if path and dirty(path):
                blocked.append((b, behind, path, dirty(path)))
                continue
            if not DRY:
                if path:
                    git("merge", "--ff-only", "-q", rb, cwd=path)
                else:
                    git("update-ref", f"refs/heads/{b}", out("rev-parse", rb), out("rev-parse", b))
            ffwd.append((b, behind, path))
        elif behind == 0:
            ahead.append((b, a))
        else:
            ok, files = conflicts(b, rb)
            diverged.append((b, a, behind, ok, files, wt.get(b)))

    gone = [n for n, (up, track) in local.items() if track == "[gone]"]
    only_local = [n for n, (up, _) in local.items() if not up]

    verb = "會" if DRY else "已"
    print(f"### ✅ {verb}建立的本地分支（{len(created)}）")
    print("\n".join(f"- {b}" for b in created) or "- 沒有")
    print(f"\n### ✅ {verb}快轉到遠端最新（{len(ffwd)}）")
    print("\n".join(f"- {b}：拉進 {n} 個 commit{f'（工作目錄 {p}）' if p else ''}" for b, n, p in ffwd) or "- 沒有")
    print(f"\n### ✅ 已經一致（{len(same)}）")
    print("- " + "、".join(same) if same else "- 沒有")

    print(f"\n### ⚠ 分岔：本地和遠端各有新 commit，沒有動（{len(diverged)}）")
    for b, a, behind, ok, files, path in diverged:
        print(f"\n#### {b}（本地多 {a} 個、遠端多 {behind} 個{f'；工作目錄 {path}' if path else ''}）")
        print(f"- 試合結果：{'可以乾淨合併' if ok else '⚠ 會衝突：' + '、'.join(files or ['（無法判斷）'])}")
        print("- 只在本地的 commit：")
        print("\n".join(f"  - {c}" for c in commits(f"{REMOTE}/{b}..{b}")))
        print("- 只在遠端的 commit：")
        print("\n".join(f"  - {c}" for c in commits(f"{b}..{REMOTE}/{b}")))
    if not diverged:
        print("- 沒有")

    print(f"\n### ⚠ 有未 commit 的改動，沒有快轉（{len(blocked)}）")
    for b, n, p, files in blocked:
        print(f"- {b}：遠端多 {n} 個 commit；{p} 有改動：{'、'.join(x[3:] for x in files[:8])}{' ⋯' if len(files) > 8 else ''}")
    if not blocked:
        print("- 沒有")

    print(f"\n### ℹ 本地有還沒推上去的 commit（{len(ahead)}）")
    print("\n".join(f"- {b}：多 {n} 個" for b, n in ahead) or "- 沒有")
    print(f"\n### ℹ 遠端已經刪掉、本地還在的分支（{len(gone)}）")
    print("\n".join(f"- {b}" for b in sorted(gone)) or "- 沒有")
    print(f"\n### ℹ 只在本地、沒有追蹤遠端的分支（{len(only_local)}）")
    print("\n".join(f"- {b}" for b in sorted(only_local)) or "- 沒有")
    if other_up:
        print(f"\n### ℹ 本地同名分支追蹤的不是 {REMOTE} 上的同名分支，沒有動（{len(other_up)}）")
        print("\n".join(f"- {b}：追蹤 {u}" for b, u in other_up))

    cur = out("branch", "--show-current")
    print(f"\n目前所在分支：{cur or '（detached HEAD）'}")
    if diverged or blocked:
        sys.exit(2)          # 有需要使用者決定的項目


if __name__ == "__main__":
    main()
