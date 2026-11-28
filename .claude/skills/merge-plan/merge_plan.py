#!/usr/bin/env python3
"""唯讀檢查：遠端還沒合併進 main 的分支、彼此的包含關係、會不會衝突、PR 狀態，並給一個基本的合併順序。

不會 merge、push、checkout 或改動任何檔案（只有 git fetch 會更新遠端分支的紀錄）。
用法：python3 .claude/skills/merge-plan/merge_plan.py [主分支，預設 main]
"""
import json
import re
import shutil
import subprocess
import sys
import urllib.request

REMOTE = "origin"
BASE = sys.argv[1] if len(sys.argv) > 1 else "main"
MAIN = f"{REMOTE}/{BASE}"


def git(*args, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit(f"!! git {' '.join(args)} 失敗：{r.stderr.strip()}")
    return r


def out(*args):
    return git(*args).stdout.strip()


def merges_clean(a, b):
    """回傳 (是否乾淨, 衝突檔案)。用 merge-tree 在記憶體裡試合，不碰工作目錄。"""
    r = git("merge-tree", "--write-tree", "--name-only", a, b, check=False)
    if r.returncode == 0:
        return True, []
    # 輸出：第一行 tree id，接著衝突檔名，空行後是說明訊息
    files = []
    for line in r.stdout.splitlines()[1:]:
        if not line.strip():
            break
        files.append(line.strip())
    return False, files


def open_prs():
    if shutil.which("gh") and subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0:
        r = subprocess.run(["gh", "pr", "list", "--state", "open", "--json", "number,headRefName,title,isDraft,mergeable"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return [(p["number"], p["headRefName"], p["title"] + ("（草稿）" if p["isDraft"] else "") + f"（mergeable={p['mergeable']}）")
                    for p in json.loads(r.stdout)]
    url = out("remote", "get-url", REMOTE)
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    if not m:
        return None
    try:
        with urllib.request.urlopen(f"https://api.github.com/repos/{m.group(1)}/pulls?state=open", timeout=10) as resp:
            return [(p["number"], p["head"]["ref"], p["title"]) for p in json.load(resp)]
    except Exception:
        return None   # 沒有 gh、repo 又是私人的


def main():
    top = out("rev-parse", "--show-toplevel")
    subprocess.run(["git", "-C", top, "fetch", "-q", "--prune", REMOTE])
    if git("rev-parse", "-q", "--verify", MAIN, check=False).returncode != 0:
        sys.exit(f"!! 找不到 {MAIN}")

    print(f"## {MAIN} 目前在：{out('log', '-1', '--format=%h %s（%cs）', MAIN)}\n")
    branches = [b[len(REMOTE) + 1:] for b in out("branch", "-r", "--no-merged", MAIN, "--format=%(refname:short)").splitlines()
                if b.startswith(REMOTE + "/") and not b.endswith("/HEAD")]
    if not branches:
        print(f"沒有還沒合併進 {BASE} 的遠端分支。")
        return

    # 1. 每個分支
    print(f"## 還沒合併進 {BASE} 的分支（{len(branches)} 個）")
    info = {}
    for b in branches:
        r = f"{REMOTE}/{b}"
        ok, files = merges_clean(MAIN, r)
        info[b] = {
            "ahead": int(out("rev-list", "--count", f"{MAIN}..{r}")),
            "behind": int(out("rev-list", "--count", f"{r}..{MAIN}")),
            "date": out("log", "-1", "--format=%cs", r),
            "nfiles": len(out("diff", "--name-only", f"{MAIN}...{r}").splitlines()),
            "commits": out("log", "--no-merges", "--format=%h %s", f"{MAIN}..{r}").splitlines(),
            "vs_main": "可以乾淨合併" if ok else f"⚠ 和 {BASE} 衝突：{', '.join(files)}",
            "contains": [], "contained_by": [],
        }
        i = info[b]
        print(f"\n### {b}\n- 領先 {i['ahead']} 個 commit、落後 {i['behind']} 個；最後更新 {i['date']}；改到 {i['nfiles']} 個檔案；{i['vs_main']}")
        print(f"- 還沒進 {BASE} 的 commit（不含 merge commit，可能包含其他分支的）：")
        for c in i["commits"]:
            print(f"  - {c}")

    # 2. 包含關係：x 包含 y ＝ y 的 commit 全都已經在 x 裡
    print(f"\n## 包含關係（合併前者時，後者會一起進 {BASE}）")
    for x in branches:
        for y in branches:
            if x != y and git("merge-base", "--is-ancestor", f"{REMOTE}/{y}", f"{REMOTE}/{x}", check=False).returncode == 0:
                info[x]["contains"].append(y)
                info[y]["contained_by"].append(x)
                print(f"- {x} 包含 {y}")
    if not any(info[b]["contains"] for b in branches):
        print("- 沒有，彼此獨立")

    # 3. 兩兩衝突（已經有包含關係的組合不可能衝突，略過）
    print("\n## 兩兩合併會不會衝突")
    found = False
    for i, x in enumerate(branches):
        for y in branches[i + 1:]:
            if y in info[x]["contains"] or x in info[y]["contains"]:
                continue
            ok, files = merges_clean(f"{REMOTE}/{x}", f"{REMOTE}/{y}")
            if not ok:
                found = True
                print(f"- ⚠ {x} ＋ {y}：衝突檔案 {', '.join(files) or '（無法判斷）'}")
    if not found:
        print("- 都不會衝突")

    # 4. PR
    print("\n## 開著的 PR")
    prs = open_prs()
    if prs is None:
        print("- 查不到（沒有登入的 gh，repo 也可能是私人的）；請到 GitHub 的 Pull requests 頁面確認")
    elif not prs:
        print("- 沒有")
    else:
        for n, head, title in prs:
            print(f"- #{n} {head}：{title}")

    # 5. 基本順序：拓撲排序——被包含的一定先合；同一層先合被越多分支依賴的，再依最後更新日期
    print("\n## 基本合併順序（只保證「被包含的先合」；最後順序依 SKILL.md 的規則調整）")
    order, left = [], set(branches)
    while left:
        ready = [b for b in left if not (set(info[b]["contains"]) & left)]
        ready.sort(key=lambda b: (-len(info[b]["contained_by"]), info[b]["date"], b))
        b = ready[0]
        order.append(b)
        left.remove(b)
    for n, b in enumerate(order, 1):
        i = info[b]
        extra = f"，已包含 {', '.join(i['contains'])}" if i["contains"] else ""
        print(f"{n}. {b}（{len(i['commits'])} 個 commit{extra}）")


if __name__ == "__main__":
    main()
