"""暫存資料：用完就刪，不在使用者電腦留下垃圾。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

規則（寫在兩個 repo 的 CLAUDE.md / AGENTS.md）：程式和測試要用暫存資料夾時一律用這裡的 mkdtemp()，
用完自己刪（remove），程式結束時再把還沒刪的全部刪掉（atexit）；當掉、測試中斷沒刪到的，
下次開軟體（或跑自我測試）時 sweep_old() 會清掉。

  mkdtemp(prefix)              在系統暫存資料夾建一個（prefix 用軟體自己的開頭，例如 "lta_perf_"、"magic_cal_"），並記下來
  remove(path)                 刪掉一個（不存在也沒關係），並從紀錄拿掉；刪不掉（Windows 檔案還開著）回傳 False
  tracked()                    這次執行建的、還沒刪的清單
  cleanup()                    刪掉這次執行建的、還沒刪的全部；回傳刪不掉的（atexit 會自動呼叫）
  sweep_old(prefix, max_age_s) 刪掉系統暫存資料夾裡 prefix 開頭、超過 max_age_s 秒沒動過的殘留；回傳刪了幾個

依賴：只用標準函式庫（os、shutil、tempfile、threading、atexit）；能在 Python 3.9 跑。這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import atexit
import os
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


def sweep_old(prefix, max_age_s=OLD_AGE_S, root=None, now=None) -> int:
    """只碰 prefix 開頭的；這次執行自己建的不碰。"""
    if not prefix:
        raise ValueError("要給 prefix（例如 'lta_'），不然會刪到別人的暫存")
    root = root or tempfile.gettempdir()
    now = time.time() if now is None else now
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    with _lock:
        mine = set(_made)
    n = 0
    for name in names:
        if not name.startswith(prefix):
            continue
        p = os.path.join(root, name)
        if p in mine:
            continue
        try:
            if now - os.path.getmtime(p) < max_age_s:
                continue
        except OSError:
            continue
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass
        if not os.path.exists(p):
            n += 1
    return n
