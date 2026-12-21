"""這台電腦要不要顯示「🔬 量測」（使用者 2026-12-21：一般使用者的電腦只要分析，目前只有量測電腦會用到量測）。

不用 Tk、不建資料夾、不連儀器、不掃描整顆硬碟：只看幾個固定的地方，很快。
- 設定 `measure_ui`：「on」一直顯示、「off」不顯示、「auto」（預設）自動判斷。
- 自動：這台電腦已經匯入量測授權 → 顯示；或者（Windows）裝了 qcodes 而且有實驗室的 `init_fridge.py` → 顯示。
"""
from __future__ import annotations

import importlib.util
import os
import sys

MODES = ("auto", "on", "off")
MODE_TEXT = {"auto": "自動（量測電腦才顯示）", "on": "一直顯示", "off": "不顯示"}
# 實驗室 notebook 的 `%run ..\..\..\..\init_fridge.py` 指到 D 槽最上層；舊的放在 C:\qcodes
INIT_FRIDGE = ("D:\\init_fridge.py", "C:\\qcodes\\init_fridge.py")


def _auth_file():
    from . import auth as A
    from . import paths as P
    return os.path.join(P.user_dir(create=False), A.FILE)


def detect(mode="auto", platform=None, exists=None, has_qcodes=None, auth_file=None):
    """(要不要顯示, 為什麼)。參數給測試用。"""
    mode = mode if mode in MODES else "auto"
    if mode == "on":
        return True, "設定成一直顯示"
    if mode == "off":
        return False, "設定成不顯示"
    exists = exists or os.path.exists
    try:
        if exists(auth_file or _auth_file()):
            return True, "這台電腦有量測授權"
    except Exception:
        pass
    if (platform or sys.platform).startswith("win"):
        hit = next((p for p in INIT_FRIDGE if exists(p)), None)
        if hit:
            if has_qcodes is None:
                try:
                    has_qcodes = importlib.util.find_spec("qcodes") is not None
                except (ImportError, ValueError):
                    has_qcodes = False
            if has_qcodes:
                return True, f"這台電腦有 qcodes 和 {hit}（量測電腦）"
    return False, "這台電腦沒有量測授權，也找不到量測用的 qcodes 環境（一般電腦只用分析）"
