"""使用者身分：所有 Yeep 軟體（LowTempAnalysis、Magic Tool、Tallomi…）共用一個檔案。

位置
    Windows  %LOCALAPPDATA%\\Yeep\\identity.json
    Mac      ~/Library/Application Support/Yeep/identity.json
    Linux    ~/.local/share/Yeep/identity.json
    （測試或特殊需要：環境變數 YEEP_IDENTITY 指定檔案路徑）

內容    {"name": "顯示名稱"}（其他軟體可以加別的欄位；這裡只讀寫 name，其他欄位原封不動）

規則：檔案已經存在就直接讀；不存在時才請使用者設定（由介面決定什麼時候問），不會在背景偷偷建立。
"""
from __future__ import annotations

import json
import os
import sys

ENV = "YEEP_IDENTITY"


def path() -> str:
    if os.environ.get(ENV):
        return os.environ[ENV]
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        base = os.environ["LOCALAPPDATA"]
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Yeep", "identity.json")


def load() -> dict | None:
    """讀身分檔；不存在或壞掉 → None。"""
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def name() -> str:
    """顯示名稱；沒有設定 → ""。"""
    data = load() or {}
    n = data.get("name")
    return n.strip() if isinstance(n, str) else ""


def exists() -> bool:
    return bool(name())


def save_name(new_name: str) -> str:
    """設定顯示名稱（保留檔案裡其他軟體寫的欄位）。回傳檔案路徑。"""
    new_name = str(new_name or "").strip()
    if not new_name:
        raise ValueError("名稱不能是空的")
    p = path()
    data = load() or {}
    data["name"] = new_name
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return p
