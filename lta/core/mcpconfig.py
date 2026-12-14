"""Claude Desktop 的設定檔（claude_desktop_config.json）：把自己的 MCP 伺服器加進去，而且確定加進去了（yeep-core 1.4.0）。

2026-12-14 使用者在 Yeep Hub 按「加進 Claude Desktop」，設定檔裡卻沒有 yeep-hub：
Claude Desktop 開著的時候自己也會把整份設定（包括它自己的 preferences）存回去，蓋掉別人剛寫的。
所以：
- 寫之前先看 Claude Desktop 是不是開著（`claude_running`），開著就請使用者先完全結束它（呼叫的人決定怎麼問）。
- 寫完馬上再讀一次（`add_server` 會檢查），之後也可以隨時看還在不在（`has_server`）。
- 只動 `mcpServers` 裡自己那一項，其他設定（別的伺服器、preferences）原封不動；改之前留一份 .bak。

Windows 的 Microsoft Store 版 Claude Desktop 讀的是 `%LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache\\Roaming\\Claude\\`，
一般版是 `%APPDATA%\\Claude\\`；兩個都在就兩個都寫（`config_paths`）。
測試用 `YEEP_CLAUDE_CONFIG` 指到暫存的檔，不碰這台電腦真的設定。

依賴：只用標準函式庫（json、glob、shutil、subprocess），Python 3.9 可以跑；讀寫一律 utf-8。不連網。
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys

ENV_OVERRIDE = "YEEP_CLAUDE_CONFIG"
FILE = "claude_desktop_config.json"
CREATE_NO_WINDOW = 0x08000000


class McpConfigError(Exception):
    pass


def config_paths(platform=None, env=None):
    """這台電腦上 Claude Desktop 可能讀的設定檔（第一個是主要的）。測試：YEEP_CLAUDE_CONFIG 指定一個檔。"""
    env = os.environ if env is None else env
    if env.get(ENV_OVERRIDE):
        return [env[ENV_OVERRIDE]]
    platform = platform or sys.platform
    if platform.startswith("win"):
        appdata = env.get("APPDATA") or os.path.expanduser("~")
        out = [os.path.join(appdata, "Claude", FILE)]
        local = env.get("LOCALAPPDATA")
        if local:
            for pkg in sorted(glob.glob(os.path.join(local, "Packages", "Claude_*"))):
                cand = os.path.join(pkg, "LocalCache", "Roaming", "Claude")
                if os.path.isdir(cand):          # Store 版：資料夾在才算（沒裝不要多建一個）
                    out.append(os.path.join(cand, FILE))
        return out
    if platform == "darwin":
        return [os.path.expanduser("~/Library/Application Support/Claude/" + FILE)]
    return [os.path.expanduser("~/.config/Claude/" + FILE)]


def config_path(platform=None, env=None):
    return config_paths(platform, env)[0]


def read(path):
    """整份設定（dict）；沒有檔或是空的 → {}；壞掉 → McpConfigError（不要拿壞掉的檔去覆蓋）。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read().strip()
        data = json.loads(text) if text else {}
    except (OSError, ValueError) as e:
        raise McpConfigError(f"讀不懂 {path}：{e}") from e
    if not isinstance(data, dict):
        raise McpConfigError(f"{path} 的格式不對（最外層不是 {{}}）")
    return data


def servers(path=None):
    path = path or config_path()
    data = read(path)
    s = data.get("mcpServers")
    return s if isinstance(s, dict) else {}


def same_entry(a, b):
    """兩個伺服器設定是不是一樣（command、args、env 都比）。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return (a.get("command") == b.get("command") and list(a.get("args") or []) == list(b.get("args") or [])
            and dict(a.get("env") or {}) == dict(b.get("env") or {}))


def has_server(name, entry=None, path=None):
    """設定檔裡有沒有這個伺服器（entry 有給的話還要一模一樣）。讀不懂也算沒有。"""
    try:
        cur = servers(path).get(name)
    except McpConfigError:
        return False
    if cur is None:
        return False
    return True if entry is None else same_entry(cur, entry)


def add_server(name, entry, path=None, all_paths=True):
    """把 name 加進（或更新成）entry；其他設定不動，改之前留 .bak。寫完再讀一次確認，沒有 → McpConfigError。
    all_paths：Windows 上 Store 版和一般版的設定都在時兩個都寫。回傳寫了哪些檔。"""
    targets = [path] if path else (config_paths() if all_paths else [config_path()])
    done = []
    for p in targets:
        data = read(p)
        if os.path.exists(p):
            shutil.copy2(p, p + ".bak")
        mcp = data.get("mcpServers")
        if not isinstance(mcp, dict):
            mcp = data["mcpServers"] = {}
        mcp[name] = entry
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        if not has_server(name, entry, p):
            raise McpConfigError(f"寫進 {p} 之後再讀一次，裡面沒有 {name}（可能被別的程式同時改掉了）")
        done.append(p)
    return done


def claude_running(runner=None, platform=None):
    """Claude Desktop 是不是開著：True / False；查不到 → None。只看程式名稱，不讀它的任何資料。"""
    runner = runner or subprocess.run
    platform = platform or sys.platform
    try:
        if platform.startswith("win"):
            p = runner(["tasklist", "/FI", "IMAGENAME eq claude.exe", "/FO", "CSV", "/NH"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=CREATE_NO_WINDOW)
            if getattr(p, "returncode", 1) != 0:
                return None
            return "claude.exe" in (p.stdout or "").lower()
        if platform == "darwin":
            p = runner(["pgrep", "-x", "Claude"], capture_output=True, text=True, timeout=15)
        else:
            p = runner(["pgrep", "-f", "claude-desktop"], capture_output=True, text=True, timeout=15)
        code = getattr(p, "returncode", None)
        if code == 0:
            return True
        if code == 1:
            return False
        return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


QUIT_HINT = {
    "win": "工作列右下角（時鐘旁邊、可能要按 ^ 展開）的 Claude 圖示按右鍵 →「結束」。只按視窗右上角的 ✕ 不算，它還在背景跑。",
    "darwin": "在 Claude 視窗按 ⌘Q（或選單列 Claude →「結束 Claude」）。",
    "linux": "從 Claude 的選單結束它。",
}


def quit_hint(platform=None):
    platform = platform or sys.platform
    return QUIT_HINT["win" if platform.startswith("win") else "darwin" if platform == "darwin" else "linux"]
