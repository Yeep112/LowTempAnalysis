"""命令列直接開某一個 run（例如之後「實驗室助手」在 Telegram 按「用 LTA 開啟」）。

    LowTempAnalysis --db "D:\\data\\王小明\\TaS2_01\\quad_002.db" --run 153
    LowTempAnalysis --db "D:\\data" --guid aaaaaaaa-0000-...      （--db 給資料夾：在裡面的 .db 找這個 GUID）
    LowTempAnalysis --guid aaaaaaaa-0000-...                      （沒給 --db：在設定的資料夾 data_root 找）
    LowTempAnalysis "D:\\...\\quad_002.db"                         （舊用法：只開資料庫，照樣可以）

找不到檔案、run 或 GUID 時不當掉：照常開軟體，狀態列說明哪裡不對（resolve 回傳的 problem）。
"""
from __future__ import annotations

import glob
import os
import sqlite3
from dataclasses import dataclass

MAX_SCAN = 400                    # 找 GUID 時最多看幾個 .db（資料夾很大時不要卡住）


@dataclass
class OpenRequest:
    db: str | None = None         # .db 檔或資料夾
    run: int | None = None
    guid: str | None = None
    problem: str = ""             # 參數本身的錯誤（例如 --run 後面不是數字）


def parse_args(argv):
    """解析啟動參數。argv：sys.argv 後面的部分（不含程式名稱）。"""
    req = OpenRequest()
    args = [a for a in (argv or []) if a is not None]
    i = 0
    while i < len(args):
        a = str(args[i]).strip().strip('"')
        key, _, val = a.partition("=")
        if key in ("--db", "--run", "--guid"):
            if not val:
                i += 1
                val = str(args[i]).strip().strip('"') if i < len(args) else ""
            if not val:
                req.problem = f"{key} 後面要接值"
            elif key == "--db":
                req.db = val
            elif key == "--guid":
                req.guid = val.strip("{}").lower()
            else:
                try:
                    req.run = int(val)
                except ValueError:
                    req.problem = f"--run 後面要是 run 編號（數字），收到「{val}」"
        elif a.startswith("--"):
            req.problem = f"不認得的參數 {a}（可以用 --db、--run、--guid）"
        elif a and req.db is None:
            req.db = a                                  # 舊用法：第一個參數就是 .db
        i += 1
    return req


def _guid_in(path, guid):
    """這個 .db 裡 GUID = guid 的 run 編號；沒有 → None。"""
    try:
        uri = "file:" + path.replace("\\", "/").replace("?", "%3f").replace("#", "%23") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            row = con.execute("select run_id from runs where lower(guid) = ?", (guid.lower(),)).fetchone()
        finally:
            con.close()
        return int(row[0]) if row else None
    except sqlite3.Error:
        return None


def find_guid(guid, folders):
    """在資料夾（含子資料夾）裡的 .db 找 GUID，新的檔案先看。回傳 (db 路徑, run) 或 (None, None)。"""
    seen = 0
    for folder in [f for f in folders if f and os.path.isdir(f)]:
        files = glob.glob(os.path.join(folder, "**", "*.db"), recursive=True)
        files.sort(key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0, reverse=True)
        for p in files:
            seen += 1
            if seen > MAX_SCAN:
                return None, None
            rid = _guid_in(p, guid)
            if rid is not None:
                return os.path.abspath(p), rid
    return None, None


def resolve(req, data_root=None):
    """決定要開哪個 .db、選哪個 run。回傳 (db 路徑或 None, run 或 None, 問題說明)。

    · run 有沒有在資料庫裡，等資料庫打開後由介面再確認（那時候才知道有哪些 run）"""
    if req.problem:
        return (req.db if req.db and os.path.isfile(req.db) else None), None, req.problem
    db = os.path.abspath(os.path.expanduser(req.db)) if req.db else None
    if req.guid:
        if db and os.path.isfile(db):
            rid = _guid_in(db, req.guid)
            if rid is not None:
                return db, rid, ""
            folders = [os.path.dirname(db)]
        elif db and os.path.isdir(db):
            folders = [db]
        elif db:
            return None, None, f"找不到 {req.db}"
        else:
            folders = []
        if data_root:
            folders.append(data_root)
        path, rid = find_guid(req.guid, folders)
        if path:
            return path, rid, ""
        where = "、".join(folders) if folders else "（沒有給 --db，也沒有設定資料夾 data_root）"
        return (db if db and os.path.isfile(db) else None), None, f"找不到 GUID {req.guid}：已在 {where} 找過"
    if db and os.path.isdir(db):
        return None, None, f"--db 給的是資料夾（{req.db}）；要開某一個 run 請給 .db 檔，或用 --guid 在資料夾裡找"
    if db and not os.path.isfile(db):
        return None, None, f"找不到 {req.db}"
    return db, req.run, ""
