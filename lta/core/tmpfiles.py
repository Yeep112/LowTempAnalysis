"""暫存資料：用完就刪，不在使用者電腦留下垃圾。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

規則（寫在兩個 repo 的 CLAUDE.md / AGENTS.md）：程式和測試要用暫存資料夾時一律用這裡的 mkdtemp()，
用完自己刪（remove），程式結束時再把還沒刪的全部刪掉（atexit）；當掉、測試中斷沒刪到的，
下次開軟體（或跑自我測試）時 sweep_old() 會清掉。

  mkdtemp(prefix)              在系統暫存資料夾建一個（prefix 用軟體自己的開頭，例如 "lta_perf_"、"magic_cal_"），並記下來
  remove(path)                 刪掉一個（不存在也沒關係），並從紀錄拿掉；刪不掉（Windows 檔案還開著）回傳 False
  tracked()                    這次執行建的、還沒刪的清單
  cleanup()                    刪掉這次執行建的、還沒刪的全部；回傳刪不掉的（atexit 會自動呼叫）
  sweep_old(prefix, max_age_s) 刪掉系統暫存資料夾裡 prefix 開頭、超過 max_age_s 秒沒動過的殘留；回傳刪了幾個
  find_old / clean(...)        「清理暫存」按鈕用：找到幾個、刪了幾個、空出多少（clean 回傳 dict）；describe() 變成一句話
  empty_tmp=True               也清「空的」tmpXXXXXXXX（舊版沒給 prefix 留下的；用 os.rmdir，有東西的一定刪不掉）

依賴：只用標準函式庫（os、re、shutil、tempfile、threading、atexit）；能在 Python 3.9 跑。這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import atexit
import os
import re
import shutil
import tempfile
import threading
import time

OLD_AGE_S = 2 * 86400            # 超過兩天沒動過的殘留才清（正在用的不會被清）

_lock = threading.Lock()
_made: list = []


def mkdtemp(prefix) -> str:
    if not prefix or not prefix.endswith("_"):
        raise ValueError("prefix 要用軟體自己的開頭並以 _ 結尾，例如 'lta_perf_'")
    d = tempfile.mkdtemp(prefix=prefix)
    with _lock:
        _made.append(d)
    return d


def remove(path) -> bool:
    if not path:
        return True
    try:
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
    gone = not os.path.exists(path)
    if gone:
        with _lock:
            if path in _made:
                _made.remove(path)
    return gone


def tracked() -> list:
    with _lock:
        return [d for d in _made if os.path.exists(d)]


def cleanup() -> list:
    with _lock:
        todo = list(_made)
    return [d for d in todo if not remove(d)]


atexit.register(cleanup)


# Python 的 tempfile.mkdtemp() 沒給 prefix 時的名字：tmp + 8 個字（a-z、0-9、_），例如 tmp_3uqqey1、tmpab12cd34
_PY_TMP = re.compile(r"^tmp[a-z0-9_]{8}$")
MANUAL_AGE_S = 3600              # 按「清理暫存」時：超過 1 小時沒動過的就算沒在用


def _size(p) -> int:
    if os.path.isfile(p):
        try:
            return os.path.getsize(p)
        except OSError:
            return 0
    total = 0
    for dp, _dn, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def find_old(prefix, max_age_s=OLD_AGE_S, root=None, now=None, empty_tmp=False) -> list:
    """找出可以清的殘留：prefix 開頭、超過 max_age_s 秒沒動過、不是這次執行建的。
    empty_tmp=True 時也算進「空的、名字是 Python 預設 tmpXXXXXXXX 的資料夾」（舊版沒給 prefix 留下的；空的才算，有東西的不碰）。"""
    if not prefix:
        raise ValueError("要給 prefix（例如 'lta_'），不然會刪到別人的暫存")
    root = root or tempfile.gettempdir()
    now = time.time() if now is None else now
    try:
        names = os.listdir(root)
    except OSError:
        return []
    with _lock:
        mine = set(_made)
    out = []
    for name in names:
        p = os.path.join(root, name)
        ours = name.startswith(prefix)
        empty_py = empty_tmp and not ours and _PY_TMP.match(name) and os.path.isdir(p)
        if not (ours or empty_py) or p in mine:
            continue
        try:
            if now - os.path.getmtime(p) < max_age_s:
                continue
            if empty_py and os.listdir(p):
                continue
        except OSError:
            continue
        out.append(p)
    return sorted(out)


def clean(prefix, max_age_s=OLD_AGE_S, root=None, now=None, empty_tmp=False) -> dict:
    """刪掉 find_old 找到的；回傳 {"found", "deleted", "failed", "bytes"}（failed = 刪不掉的，通常是別的視窗還開著）。
    空的 tmpXXXXXXXX 用 os.rmdir：裡面有東西就一定刪不掉，不會誤刪。"""
    found = find_old(prefix, max_age_s, root, now, empty_tmp)
    deleted, failed, freed = 0, [], 0
    for p in found:
        name = os.path.basename(p)
        size = _size(p)
        if not name.startswith(prefix):
            try:
                os.rmdir(p)
            except OSError:
                pass
        elif os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass
        if os.path.exists(p):
            failed.append(p)
        else:
            deleted += 1
            freed += size
    return {"found": len(found), "deleted": deleted, "failed": failed, "bytes": freed}


def sweep_old(prefix, max_age_s=OLD_AGE_S, root=None, now=None, empty_tmp=False) -> int:
    """clean() 的簡短版：回傳刪了幾個。只碰 prefix 開頭的（empty_tmp=True 時加上空的 tmpXXXXXXXX）；這次執行自己建的不碰。"""
    return clean(prefix, max_age_s, root, now, empty_tmp)["deleted"]


def describe(result) -> str:
    """給狀態列 / 對話框的一句話。"""
    kb = result["bytes"] / 1024
    size = f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb:.0f} KB"
    if not result["found"]:
        return "沒有要清的暫存（都很乾淨）"
    msg = f"找到 {result['found']} 個暫存，刪了 {result['deleted']} 個（{size}）"
    if result["failed"]:
        msg += f"；{len(result['failed'])} 個正在用、刪不掉（關掉其他視窗後再按一次）"
    return msg
