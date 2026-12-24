"""設定包（v2.84.0，改進清單第 44 項）：把介面設定（樣式、分析組合、範本、釘選、欄位…）打包成一個 .zip，
換電腦、給學弟妹用一樣的設定時匯入。

不包：token、密碼、私鑰（本來就不在 gui_settings）、這台電腦才有意義的東西（資料夾路徑、最近開過的檔、視窗大小、
今天的計數、搜尋紀錄）—— 照 SKIP 的字比對鍵名。匯入是「有的鍵蓋過去、沒有的留著」，匯入前的設定存一份備份在同一個資料夾。"""
from __future__ import annotations

import json
import re
import time
import zipfile

FORMAT = "lta-settings-pack"
SKIP = re.compile(r"(token|secret|passw|signing|_key$|_dir$|_dirs$|_path$|_paths$|^recent|recent_|geometry|"
                  r"^today$|search_history|find_history|^last_|window|_pos$|sash|data_root|_favs$|startup_hist|^recent_(dbs|dbs_t|nbs)$)", re.I)


def shareable(settings):
    return {k: v for k, v in (settings or {}).items() if not SKIP.search(str(k))}


def export(settings, dest, app_version=""):
    """寫出 .zip，回傳 (路徑, 包了幾個鍵)。"""
    data = shareable(settings)
    man = {"format": FORMAT, "version": 1, "app_version": str(app_version or ""),
           "created": time.strftime("%Y-%m-%d %H:%M:%S"), "keys": len(data)}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(man, ensure_ascii=False, indent=1))
        z.writestr("gui_settings.json", json.dumps(data, ensure_ascii=False, indent=1))
    return dest, len(data)


def read(path):
    """讀設定包 → 可以合併的 dict（不是設定包 → ValueError）。"""
    try:
        with zipfile.ZipFile(path) as z:
            man = json.loads(z.read("manifest.json").decode("utf-8"))
            data = json.loads(z.read("gui_settings.json").decode("utf-8"))
    except (KeyError, OSError, ValueError, zipfile.BadZipFile) as e:
        raise ValueError(f"不是 LowTempAnalysis 的設定包：{e}")
    if man.get("format") != FORMAT or not isinstance(data, dict):
        raise ValueError("不是 LowTempAnalysis 的設定包")
    return shareable(data)


def merge(settings, incoming):
    """把設定包合併進目前的設定（就地改），回傳改了哪些鍵。"""
    changed = [k for k, v in incoming.items() if settings.get(k) != v]
    settings.update(incoming)
    return changed
