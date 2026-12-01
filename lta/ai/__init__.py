"""AI 連線（MCP）：讓 Claude 等 AI 看得到軟體畫面、讀設定，經過使用者同意後也可以操作。

  bridge.py      軟體裡的本機連線（只接受 127.0.0.1 + 隨機金鑰；預設關閉）
  tools.py       AI 可以用的工具（看畫面、讀設定、選 run、改參數、重畫、存圖…）
  mcp_server.py  `python -m lta mcp`：給 Claude Desktop / Claude Code 啟動的 MCP 伺服器（stdio），
                 把 AI 的要求轉給開著的軟體
"""
import json
import os

PERMS = ("read", "ask", "write")
PERM_LABELS = {"read": "只能看", "ask": "可以修改（每次先問我）", "write": "可以修改（不用問）"}
SERVER_NAME = "lowtemp-analysis"


def info_path():
    """和 batch.runner.user_dir() 同一個資料夾（這裡自己算，MCP 伺服器啟動時才不用載入 numpy 等）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "LowTempAnalysis")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "ai_bridge.json")


def read_info():
    try:
        with open(info_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


_OWNER = {}


def is_owner():
    """擁有者的電腦 = 有「真的」發佈私鑰的那台：私鑰算出的公鑰要和程式附的 lta/release_key.pub 一樣
    （只放一個同名的假檔案不算）。擁有者：AI 可以修改（經過同意），也能讀 CI 結果與診斷紀錄；
    其他使用者：AI 只能看，不能改任何東西。結果依私鑰檔的時間快取（純 Python 的 Ed25519 要算一下）。"""
    from .. import signing
    path = signing.key_path()
    try:
        stamp = (path, os.path.getmtime(path), os.path.getsize(path))
    except OSError:
        return False
    if _OWNER.get("stamp") == stamp:
        return _OWNER["ok"]
    ok = False
    try:
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        sk, pub = signing.load_private_key(path), signing.read_public_key(root)
        ok = bool(sk and pub and signing.public_key(sk) == pub)
    except Exception:
        ok = False
    _OWNER.update(stamp=stamp, ok=ok)
    return ok
