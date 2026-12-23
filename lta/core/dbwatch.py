"""資料庫有沒有真的被寫入（v2.84.0，改進清單第 41 項）：SQLite 的 PRAGMA data_version。

別的連線（量測程式）commit 了新資料才會變；檔案時間變了但沒有新資料（WAL checkpoint、別人只讀）不算。
用一條唯讀連線一直開著（data_version 只對同一條連線有意義）；看不了 → 當作有變（照以前的做法）。"""
from __future__ import annotations
from .quiet import swallowed as _swallowed

import sqlite3


class DataVersion:
    def __init__(self):
        self.con = None
        self.path = None
        self.last = None

    def changed(self, path):
        try:
            if self.con is None or self.path != path:
                self.close()
                self.con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
                self.path = path
                self.last = self.con.execute("PRAGMA data_version").fetchone()[0]
                return True
            v = self.con.execute("PRAGMA data_version").fetchone()[0]
            ch, self.last = v != self.last, v
            return ch
        except Exception:
            self.close()
            return True

    def close(self):
        if self.con is not None:
            try:
                self.con.close()
            except Exception:
                _swallowed()
        self.con = None
