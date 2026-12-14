"""推 pending 之前的檢查（yeep-core 1.3.0；使用者 2026-12-14：「其他 repo 也放推送前檢查」）。

Claude 每次推某個軟體的 pending 之前跑一次（各軟體的 `tools/prepush.py` 呼叫這裡）：

    python tools/prepush.py            # 先 git fetch，再檢查；有問題印 ✗、回傳 1（不要推）

檢查：
1. 版本號比 GitHub 上 main 的新：main 已經是這一版 = 使用者已經收了（發佈了），要往下一個號碼做
   （2026-12-14：Yeep Hub v0.9.0 已經收了，又推了同版號的修正，雲端才擋下來）。
   兩個 launcher 版本號沒變時只更新 main、不發 Release，所以同版號可以（`same_version_ok`），
   但那個版本的 tag（`v1.2.3`）已經在 GitHub 上 = 發佈過了，同事收不到，要改版號（`tag_prefix`）。
2. 現在要推的 commit 接在 GitHub 上最新的 pending 後面（pending 只疊不蓋，multi-chat 規則；別的對話剛推了就先 rebase）。
3. 也接在 GitHub 上最新的 main 後面（收更新只接受往前接；LowTempAnalysis 發佈時 main 多一個簽章 commit，要先 rebase）。
只讀 git，不改任何東西；離線（fetch 失敗）時說一聲、用上次抓到的資料檢查。
- 依賴：只用標準函式庫（json、re、subprocess、sys）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

VERSION_RE = r'^VERSION\s*=\s*"(\d+\.\d+\.\d+)"'


def parse_version(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v))[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def _git(root, *args):
    try:
        p = subprocess.run(["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return 1, str(e)
    return p.returncode, p.stdout.strip()


def release_json(root, ref, path="release.json", key="version"):
    """那個 commit 的 release.json 版本號（讀不到 → None）。"""
    code, out = _git(root, "show", f"{ref}:{path}")
    if code != 0:
        return None
    try:
        return json.loads(out).get(key)
    except ValueError:
        return None


def regex_file(root, ref, path, pattern=VERSION_RE):
    """那個 commit 的某個檔案裡，第一個符合 pattern 的版本號（例如 launcher 的 `VERSION = "1.2.3"`）。"""
    code, out = _git(root, "show", f"{ref}:{path}")
    if code != 0:
        return None
    m = re.search(pattern, out, re.M)
    return m.group(1) if m else None


def _next(v):
    a, b, c = parse_version(v)
    return f"{a}.{b}.{c + 1}"


def check(root, read_version=None, fetch=True, same_version_ok=False, tag_prefix=None, log=print):
    """→ 問題清單（空的 = 可以推）。read_version(ref) → 版本號；預設讀 release.json。"""
    read_version = read_version or (lambda ref: release_json(root, ref))
    problems = []
    if fetch and _git(root, "fetch", "-q", "--tags", "origin")[0] != 0:
        log("（git fetch 失敗：用上次抓到的 GitHub 資料檢查）")
    mine = read_version("HEAD")
    if not mine:
        return ["讀不到這個 commit 的版本號"]
    has_main = _git(root, "rev-parse", "--verify", "-q", "origin/main")[0] == 0
    main = read_version("origin/main") if has_main else None
    if main:
        older = parse_version(mine) < parse_version(main)
        same = parse_version(mine) == parse_version(main)
        if older or (same and not same_version_ok):
            problems.append(f"版本號是 v{mine}，GitHub 上的 main 已經是 v{main}（使用者收過了）："
                            f"改成下一個版本號（例如 v{_next(main)}），更新說明另開一版")
    if tag_prefix and _git(root, "rev-parse", "--verify", "-q", f"refs/tags/{tag_prefix}{mine}")[0] == 0:
        problems.append(f"{tag_prefix}{mine} 已經發佈過了（GitHub 上有這個 tag）：同版號只會更新 main、大家收不到新版，"
                        f"要發佈就改成 v{_next(mine)}")
    if _git(root, "rev-parse", "--verify", "-q", "origin/pending")[0] == 0 and \
            _git(root, "merge-base", "--is-ancestor", "origin/pending", "HEAD")[0] != 0:
        problems.append("沒有接在 GitHub 上最新的 pending 後面（別的對話剛推了？）：先 git rebase origin/pending，"
                        "重跑受影響的測試再推；永遠不要 --force")
    if has_main and _git(root, "merge-base", "--is-ancestor", "origin/main", "HEAD")[0] != 0:
        problems.append("沒有接在 GitHub 上最新的 main 後面（使用者剛收了、main 多了 commit？）：先 git rebase origin/main")
    return problems


def main(root, argv=None, **kw):
    """各軟體 tools/prepush.py 的進入點：印結果、回傳 0（可以推）或 1。argv 有 --no-fetch 就不 fetch。"""
    argv = sys.argv[1:] if argv is None else argv
    problems = check(root, fetch="--no-fetch" not in argv, **kw)
    if problems:
        for p in problems:
            print(f"✗ {p}")
        return 1
    print("✓ 可以推 pending")
    return 0
