"""發佈前檢查（收更新.bat、publish.bat 共用；所有 Yeep 軟體同一套規則）。

任何一項沒過就停下來、說明原因，不簽章、不上傳：
  1. 這次要發佈的 commit 作者 email 都是 GitHub 的 noreply 地址（公開 repo 不要露出真的 email）
  2. CLAUDE.md、AGENTS.md、docs/README.md、docs/data-format.md、docs/worklog.md 都在
  3. 要發佈的檔案裡沒有量測資料（.db）、token / 私鑰格式的字串、寫死的 IP、Google Sheet 網址
  4. 本機沒有還沒推上 GitHub 的版本（由 updater 在合併前檢查）
  5. 自我測試全部通過（由 updater 接著跑）

檢查用的樣式刻意拆開寫，這個檔案本身才不會被自己擋下來。
"""
from __future__ import annotations

import os
import re

REQUIRED_DOCS = ("CLAUDE.md", "AGENTS.md", os.path.join("docs", "README.md"), os.path.join("docs", "data-format.md"),
                 os.path.join("docs", "worklog.md"))
DATA_EXT = (".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm")
TEXT_EXT = (".py", ".pyw", ".md", ".txt", ".toml", ".json", ".yml", ".yaml", ".bat", ".command", ".sh", ".ipynb",
            ".cfg", ".ini", ".html", ".js", ".csv")
SKIP_FILES = {"lta/release_check.py", "release_manifest.json"}
MAX_BYTES = 2_000_000

_GH = "gh" + "p_"
_PAT = "github" + "_pat_"
_KEY = "PRIVATE" + " KEY-----"
_SHEET = "docs.google.com/" + "spreadsheets/d/"
PATTERNS = [
    ("GitHub token", re.compile(re.escape(_GH) + r"[A-Za-z0-9]{30,}|" + re.escape(_PAT) + r"[A-Za-z0-9_]{20,}")),
    ("私鑰", re.compile(r"-----BEGIN [A-Z ]*" + re.escape(_KEY))),
    ("Telegram bot token", re.compile(r"(?<![0-9])[0-9]{8,10}:" + r"AA[A-Za-z0-9_-]{30,}")),
    ("Google API key", re.compile("AI" + r"za[0-9A-Za-z_-]{35}")),
    ("Google Sheet 網址", re.compile(re.escape(_SHEET) + r"[A-Za-z0-9_-]{20,}")),
    ("寫死的 IP", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])\.){3}"
                           r"(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])(?![0-9.])")),
]
ALLOWED_IP = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}


def is_noreply(email):
    e = str(email or "").strip().lower()
    return e.endswith("@users.noreply.github.com") or e.startswith("noreply@") or e.endswith(".noreply.github.com")


def scan_text(text):
    """一段文字裡的問題：[(種類, 片段)]。"""
    out = []
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            frag = m.group(0)
            if kind == "寫死的 IP" and frag in ALLOWED_IP:
                continue
            out.append((kind, frag[:12] + "…" if len(frag) > 14 else frag))
    return out


def scan_files(root, files):
    """要發佈的檔案（相對路徑）裡的問題：[說明]。"""
    probs = []
    for rel in files:
        norm = rel.replace("\\", "/")
        if norm in SKIP_FILES:
            continue
        if norm.lower().endswith(DATA_EXT):
            probs.append(f"{norm}：量測資料檔（.db）不能放進公開的 repo")
            continue
        if not norm.lower().endswith(TEXT_EXT) and "." in os.path.basename(norm):
            continue
        p = os.path.join(root, rel)
        try:
            if os.path.getsize(p) > MAX_BYTES:
                continue
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for kind, frag in scan_text(text)[:3]:
            probs.append(f"{norm}：看起來有{kind}（{frag}）")
    return probs


def missing_docs(root):
    return [d.replace("\\", "/") for d in REQUIRED_DOCS if not os.path.isfile(os.path.join(root, d))]


def check(run, root, base_ref=None, untracked=False):
    """發佈前檢查。run = updater._git_runner(...)；base_ref：只檢查 base_ref..HEAD 這些新 commit 的作者；
    untracked=True：連還沒加進 git、等一下會一起上傳的新檔案也檢查（publish.bat）。
    回傳問題清單（空的 = 全部通過）。"""
    probs = []
    if base_ref:
        out = run("log", "--format=%h %ae", f"{base_ref}..HEAD", check=False, quiet=True)
        for line in (out.stdout or "").splitlines():
            sha, _, email = line.partition(" ")
            if email and not is_noreply(email):
                probs.append(f"commit {sha} 的作者 email 不是 GitHub 的 noreply 地址（公開 repo 會露出 email）。"
                             "→ GitHub Desktop：File → Options → Git，email 選 …@users.noreply.github.com")
    for d in missing_docs(root):
        probs.append(f"缺少 {d}")
    args = ("ls-files", "--cached", "--others", "--exclude-standard") if untracked else ("ls-files",)
    out = run(*args, check=False, quiet=True, extra=("-c", "core.quotepath=off"))
    files = [f for f in (out.stdout or "").splitlines() if f.strip()]
    probs += scan_files(root, files)
    return probs
