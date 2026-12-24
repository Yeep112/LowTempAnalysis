"""量過的 notebook（v2.135.0，使用者 2026-12-24「量測那邊也是，可以記憶之前量過的 notebook」）。

只讀：找出和資料庫放在一起的量測 notebook（內容有 `%run …init_fridge.py` 或 init_database.py）、記住位置，不改、不執行。
實驗室的 init_database.py 會把 .db 放在 notebook 的資料夾，所以開一個資料庫就知道是哪個 notebook 量的；
資料庫不在同一個資料夾的（舊的規則），看 notebook 裡的寫法推（measure/envcheck.resolve_notebook）。
"""
from __future__ import annotations

import os

MAX = 10                                    # 最多記幾個
MARKS = (b"init_fridge", b"init_database")
MAX_BYTES = 60 * 1024 * 1024                # 比這個大的不讀（圖很多的 notebook 可以到幾十 MB）


def norm(p):
    return os.path.normcase(os.path.normpath(str(p)))


def mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def is_measure(path):
    """是不是量測 notebook（分段讀，不把整個檔放進記憶體）。"""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return False
        tail = b""
        with open(path, "rb") as f:
            while True:
                part = f.read(1 << 20)
                if not part:
                    return False
                if any(m in tail + part for m in MARKS):
                    return True
                tail = part[-32:]
    except OSError:
        return False


def beside(db_path, limit=3):
    """和這個資料庫放在同一個資料夾的量測 notebook，最近改過的在前。"""
    d = os.path.dirname(str(db_path))
    try:
        found = [os.path.join(d, n) for n in os.listdir(d) if n.lower().endswith(".ipynb") and "checkpoint" not in n.lower()]
    except OSError:
        return []
    out = []
    for p in sorted(found, key=mtime, reverse=True)[:12]:
        if is_measure(p):
            out.append(p)
            if len(out) >= limit:
                break
    return out


def merge(old, new):
    """把 new 加進記住的清單：同一個只留一次，照最後修改（= 上次量測）排，找不到的檔案排後面，最多 MAX 個。"""
    out, seen = [], set()
    for p in list(new) + list(old or []):
        if isinstance(p, str) and p and norm(p) not in seen:
            seen.add(norm(p))
            out.append(p)
    order = {p: k for k, p in enumerate(out)}
    return sorted(out, key=lambda p: (-mtime(p), order[p]))[:MAX]


def databases(nb_path):
    """這個 notebook 量的資料庫，最新的在前：先看同一個資料夾，沒有再照 notebook 的寫法推。"""
    def dbs(d):
        try:
            return sorted((os.path.join(d, n) for n in os.listdir(d) if n.lower().endswith(".db")), key=mtime, reverse=True)
        except OSError:
            return []
    out = dbs(os.path.dirname(nb_path))
    if out or not os.path.isfile(nb_path):
        return out
    try:
        from ..measure.envcheck import resolve_notebook
        d = resolve_notebook(nb_path).get("db_dir")
    except Exception:
        d = None
    return dbs(d) if d else []
