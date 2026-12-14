"""查 GitHub API 時借用這台電腦已經登入的帳號（yeep-core 1.2.0；使用者 2026-12-14 同意）。

沒登入的程式查 api.github.com 一小時只有 60 次，而且同一台電腦的 Yeep Hub、各軟體的收更新一起算；
「讀不到雲端測試結果（HTTP 403: rate limit exceeded）」就是用完了。借用 GitHub Desktop／Git 已經登入的帳號是一小時 5000 次。

    from yeep_core import ghauth
    req = urllib.request.Request(url, headers=ghauth.headers(url, {"User-Agent": "x"}))

- 從哪裡拿：環境變數 GITHUB_TOKEN／GH_TOKEN，沒有就問 `git credential fill`（GitHub Desktop、Git for Windows 的
  Credential Manager 存的那一份）。不會跳出登入視窗（GIT_TERMINAL_PROMPT=0、GCM_INTERACTIVE=never），拿不到就當沒登入。
- 只放在記憶體（這個程式結束就沒了）：不寫檔、不印、不放進紀錄；只加在 https://api.github.com/ 的請求上，別的網址不加。
- YEEP_NO_GH_TOKEN=1 → 不借用（測試一律設；使用者也可以用它關掉）。
- rate_limited(err)：HTTP 403／429 是不是「查詢次數用完」→ 幾點恢復（epoch 秒）；reset_text(t) → 「12:45」。
- 依賴：只用標準函式庫（os、shutil、subprocess、sys、time）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

API = "https://api.github.com/"
_cache = {"done": False, "token": None}


def _git():
    exe = shutil.which("git")
    if exe:
        return exe
    if sys.platform.startswith("win"):          # 沒裝 Git for Windows：用 GitHub Desktop 自己帶的 git
        desk = os.path.join(os.environ.get("LOCALAPPDATA", ""), "GitHubDesktop")
        try:
            apps = sorted((d for d in os.listdir(desk) if d.startswith("app-")), reverse=True)
        except OSError:
            apps = []
        for d in apps:
            exe = os.path.join(desk, d, "resources", "app", "git", "cmd", "git.exe")
            if os.path.isfile(exe):
                return exe
    return None


def _from_git(run=None, git=None, timeout=10):
    git = git or _git()
    if not git and run is None:
        return None
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="")
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = 0x08000000           # CREATE_NO_WINDOW
    try:
        p = (run or subprocess.run)([git or "git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=timeout, env=env, **kw)
    except Exception:  # noqa: BLE001 — 沒有 git、逾時：當沒登入
        return None
    if getattr(p, "returncode", 1) != 0:
        return None
    for line in (p.stdout or "").splitlines():
        if line.startswith("password="):
            tok = line[len("password="):].strip()
            return tok or None
    return None


def token(environ=None, run=None, git=None, refresh=False):
    """這台電腦登入 GitHub 的 token；沒有回傳 None。同一個程式只問一次。"""
    env = os.environ if environ is None else environ
    if env.get("YEEP_NO_GH_TOKEN"):
        return None
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        if env.get(k):
            return env[k].strip()
    if _cache["done"] and not refresh:
        return _cache["token"]
    _cache["token"] = _from_git(run=run, git=git)
    _cache["done"] = True
    return _cache["token"]


def forget():
    """token 不能用了（401）：丟掉，下次重新問。"""
    _cache["done"], _cache["token"] = False, None


def headers(url, base=None, environ=None, run=None):
    """base 加上 Authorization（只有 api.github.com 才加）。"""
    out = dict(base or {})
    if str(url).startswith(API):
        tok = token(environ=environ, run=run)
        if tok:
            out["Authorization"] = f"Bearer {tok}"
    return out


def rate_limited(err, now=None):
    """HTTP 403／429 而且是查詢次數用完 → 幾點恢復（epoch 秒）；不是 → None。"""
    code = getattr(err, "code", None) or getattr(err, "status", None)
    hdr = getattr(err, "headers", None)
    if code not in (403, 429):
        return None
    now = time.time() if now is None else now
    remaining = str(hdr.get("X-RateLimit-Remaining", "")) if hdr is not None else ""
    msg = str(getattr(err, "reason", "") or err)
    if remaining != "0" and code != 429 and "rate limit" not in msg.lower():
        return None
    try:
        reset = int((hdr.get("X-RateLimit-Reset") if hdr is not None else 0) or 0)
        if not reset and hdr is not None and hdr.get("Retry-After"):
            reset = int(now) + int(hdr.get("Retry-After"))
    except (TypeError, ValueError):
        reset = 0
    return reset or int(now) + 3600


def reset_text(reset):
    return time.strftime("%H:%M", time.localtime(reset))
