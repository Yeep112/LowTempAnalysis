"""雲端測試用：和另一個 repo 比對共用程式碼的指紋（Magic Tool ↔ LowTempAnalysis，見 docs/shared-code.md）。

自己這份共用檔案（例如 netstate.py）的指紋，要和**另一個 repo 的 main 或 pending** 紀錄的指紋其中一個一樣；
兩邊都不一樣 = 一邊改了、另一邊沒跟上 → 失敗，說清楚是哪個檔案、兩邊各是什麼。
另一邊的表格還沒有這個模組（還沒開始用）就略過。讀不到另一個 repo（GitHub 暫時連不上）只提醒、不算失敗。
兩個 repo 的這個檔案一模一樣（自己判斷是哪個 repo）；只用標準函式庫，Python 3.9 可以跑。

    python tools/check_shared_remote.py
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPOS = {"magic": ("Yeep112/MagicTool", "magic/yeep_core"), "lta": ("Yeep112/LowTempAnalysis", "lta/core")}


def fingerprint(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()[:12]


def recorded(text):
    """{模組: 指紋}（docs/shared-code.md「共用的程式碼」表格，每一列最後一個 12 碼）。"""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\|\s*`([\w.]+\.py)`", line)
        fps = re.findall(r"`([0-9a-f]{12})`", line)
        if m and fps:
            out[m.group(1)] = fps[-1]
    return out


def fetch(repo, branch):
    url = f"https://raw.githubusercontent.com/{repo}/{branch}/docs/shared-code.md"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return r.read().decode("utf-8")
    except Exception as e:                                # noqa: BLE001
        print(f"  （讀不到 {repo} 的 {branch}：{e}）")
        return None


def main():
    me = "magic" if os.path.isdir(os.path.join(ROOT, "magic")) else "lta"
    other = "lta" if me == "magic" else "magic"
    folder = os.path.join(ROOT, *REPOS[me][1].split("/"))
    with open(os.path.join(ROOT, "docs", "shared-code.md"), encoding="utf-8") as f:
        mine = recorded(f.read())
    theirs = {}
    for br in ("main", "pending"):
        t = fetch(REPOS[other][0], br)
        if t is not None:
            theirs[br] = recorded(t)
    if not theirs:
        print(f"⚠ 讀不到 {REPOS[other][0]} 的 docs/shared-code.md（網路？）：這次先不比對，不算失敗")
        return 0
    bad = []
    for name in sorted(mine):
        p = os.path.join(folder, name)
        if not os.path.exists(p):
            continue                                       # 這邊還沒用
        fp = fingerprint(p)
        other_fps = {br: d[name] for br, d in theirs.items() if name in d}
        if not other_fps:
            print(f"  {name}：{REPOS[other][0]} 還沒有這個模組，略過")
            continue
        if fp in other_fps.values():
            print(f"  ✓ {name} {fp}（和 {REPOS[other][0]} 的 {'、'.join(b for b, v in other_fps.items() if v == fp)} 一樣）")
        else:
            bad.append(f"{name}：這邊 {fp}，{REPOS[other][0]} " +
                       "、".join(f"{b} 是 {v}" for b, v in other_fps.items()))
    if bad:
        print("✗ 和另一個 repo 的共用程式碼對不上（一邊改了另一邊沒跟上；照 docs/shared-code.md 兩邊一起改）：")
        for b in bad:
            print("  " + b)
        return 1
    print("共用程式碼兩個 repo 一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
