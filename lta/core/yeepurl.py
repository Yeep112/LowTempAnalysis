"""yeep:// 網址：自製軟體之間、Telegram 訊息裡的「一鍵開啟」。

格式    yeep://<軟體>/<動作>?參數（參數要 URL 編碼）
例      yeep://lta/open?db=D%3A%5Cdata%5Cquad_002.db&run=153&guid=<GUID>
        yeep://lta/open?result=<結果檔路徑>

Windows 上，yeep 這個網址開頭由「第一個註冊的軟體」接手（HKCU\\Software\\Classes\\yeep，不用系統管理員權限），
它再看共用的 %LOCALAPPDATA%\\Yeep\\handlers.json，把網址轉給對應的軟體：

    {"lta": {"name": "LowTempAnalysis", "command": ["C:\\\\...\\\\pythonw.exe", "D:\\\\LowTempAnalysis\\\\LowTempAnalysis.pyw", "--url"]}}

每個軟體只要在 handlers.json 加上自己那一行（command 最後會接上網址），就能收到給自己的連結；
yeep 已經被別的軟體註冊時不會搶走，只加自己那一行。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

SCHEME = "yeep"
ENV_HANDLERS = "YEEP_HANDLERS"
APP_KEY = "lta"


def parse(url):
    """yeep://lta/open?run=153 → ("lta", "open", {"run": "153"})。不是 yeep:// → ValueError。"""
    url = str(url or "").strip().strip('"')
    parts = urlsplit(url)
    if parts.scheme.lower() != SCHEME:
        raise ValueError(f"不是 yeep:// 連結：{url[:60]}")
    app = (parts.netloc or "").lower()
    path = parts.path.strip("/")
    if not app and path:                                 # yeep:lta/open 也接受
        app, _, path = path.partition("/")
    if not app:
        raise ValueError("連結少了軟體名稱（yeep://<軟體>/<動作>）")
    q = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}   # parse_qs 已經解碼
    return app.lower(), path.lower(), q


def build(app, action, **params):
    """組出網址（給其他軟體、Telegram bot 用）。"""
    from urllib.parse import quote
    query = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items() if v not in (None, ""))
    return f"{SCHEME}://{app}/{action}" + (f"?{query}" if query else "")


# ---------------------------------------------------------------- handlers.json（共用的轉送表）
def handlers_path():
    if os.environ.get(ENV_HANDLERS):
        return os.environ[ENV_HANDLERS]
    from .identity import path as _identity_path
    return os.path.join(os.path.dirname(_identity_path()), "handlers.json")


def load_handlers():
    try:
        with open(handlers_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_handler(app, name, command):
    """加上 / 更新一個軟體的轉送（保留其他軟體的）。"""
    p = handlers_path()
    data = load_handlers()
    data[app] = {"name": name, "command": list(command)}
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return p


def remove_handler(app):
    data = load_handlers()
    if app in data:
        data.pop(app)
        with open(handlers_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def dispatch(url, popen=subprocess.Popen):
    """把不是給 LowTempAnalysis 的連結轉給對應的軟體。回傳 (成功?, 說明)。"""
    try:
        app, _action, _q = parse(url)
    except ValueError as e:
        return False, str(e)
    h = load_handlers().get(app)
    if not h or not h.get("command"):
        return False, f"這台電腦沒有可以開啟「{app}」連結的軟體（{handlers_path()} 裡沒有 {app}）"
    try:
        popen(list(h["command"]) + [url])
    except OSError as e:
        return False, f"開不起來「{h.get('name', app)}」：{e}"
    return True, f"已交給 {h.get('name', app)}"


# ---------------------------------------------------------------- Windows 登錄（HKCU，不需要系統管理員）
def lta_command(tool_root, pythonw):
    """LowTempAnalysis 收連結的指令（.pyw 會把工具資料夾加進 sys.path，從哪裡啟動都可以）。"""
    return [pythonw, os.path.join(tool_root, "LowTempAnalysis.pyw"), "--url"]


def _cmdline(command):
    return " ".join(f'"{c}"' for c in command) + ' "%1"'


def registered_command(scheme=SCHEME):
    """目前登錄的開啟指令（沒有註冊 → None）。只在 Windows 有意義。"""
    if os.name != "nt":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{scheme}\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None


def register_windows(command, scheme=SCHEME, force=False, mine=None):
    """在 HKCU 註冊 scheme://（已經被別的軟體註冊、而且不是 mine 認得的指令時不搶，除非 force）。
    回傳 "registered" / "kept"（別人的，留著）/ "same" / "unsupported"。"""
    if os.name != "nt":
        return "unsupported"
    import winreg
    want = _cmdline(command)
    cur = registered_command(scheme)
    if cur == want:
        return "same"
    if cur and not force and not (mine and mine(cur)):
        return "kept"
    base = rf"Software\Classes\{scheme}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f"URL:{scheme} Protocol")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, want)
    return "registered"


def unregister_windows(scheme=SCHEME, mine=None):
    """移除登錄（只移除自己註冊的：mine(目前指令) 為 True 才刪）。"""
    if os.name != "nt":
        return False
    import winreg
    cur = registered_command(scheme)
    if cur is None or (mine and not mine(cur)):
        return False
    for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{scheme}{sub}")
        except OSError:
            pass
    return True


def is_lta_command(cmd):
    """登錄裡的指令是不是某一份 LowTempAnalysis（可能是搬走前的舊資料夾）。"""
    return "lowtempanalysis.pyw" in str(cmd or "").lower()


def setup_lta(tool_root, pythonw=None, log=None):
    """LowTempAnalysis 啟動時呼叫：加上 handlers.json 的 lta 那一行；yeep:// 還沒人註冊（或是舊的 LTA）就註冊。
    回傳說明文字。不會丟例外（失敗就回傳原因）。"""
    try:
        pythonw = pythonw or _pythonw()
        cmd = lta_command(tool_root, pythonw)
        save_handler(APP_KEY, "LowTempAnalysis", cmd)
        st = register_windows(cmd, mine=is_lta_command)
        msg = {"registered": "已註冊 yeep:// 連結", "same": "yeep:// 連結已經設定好",
               "kept": "yeep:// 由別的軟體接手（它會依 handlers.json 轉給 LowTempAnalysis）",
               "unsupported": "這個系統不支援註冊 yeep://（只有 Windows）"}[st]
    except Exception as e:                               # 登錄被鎖、權限…：不影響軟體本身
        msg = f"yeep:// 連結沒有設定成功：{e}"
    if log:
        log(msg)
    return msg


def _pythonw():
    exe = sys.executable
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.exists(cand) else exe
