"""Ctrl+K「找過的」：打什麼字、最後去了哪個功能（v2.143.0，使用者 2026-12-24「尋找介面可以紀錄曾經尋找過哪些功能 就不用重複尋找了」）。
只存在這台電腦（find_history.json，和 usage.json 放一起），不放進設定檔，所以「匯出設定」不會帶出去。"""
from __future__ import annotations

import json
import os
import time


class FindLog:
    MAX = 60                 # 記幾個功能（最舊的先丟）
    WORDS = 5                # 每個功能記幾個找過的字

    def __init__(self, path=None, clock=time.time):
        self.path, self.clock, self.rows = path, clock, []
        try:
            if path and os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
                self.rows = [dict(key=str(r["key"]), words=[str(w) for w in r.get("words") or []][:self.WORDS], t=float(r.get("t") or 0))
                             for r in d.get("rows") or [] if isinstance(r, dict) and r.get("key")][:self.MAX]
        except (OSError, ValueError, TypeError, AttributeError):
            self.rows = []                                   # 壞掉的檔：從頭記（不影響搜尋）

    def add(self, key, word=""):
        """找到並選了這個功能；同一個功能只留一列，移到最前面，記住這次打的字。"""
        if not key:
            return False
        word = " ".join(str(word or "").split())[:40]
        old = next((r for r in self.rows if r["key"] == key), None)
        words = [w for w in (old["words"] if old else []) if w.casefold() != word.casefold()]
        row = dict(key=str(key), words=(([word] if word else []) + words)[:self.WORDS], t=float(self.clock()))
        self.rows = [row] + [r for r in self.rows if r["key"] != key]
        del self.rows[self.MAX:]
        return self.save()

    def word(self, key):
        r = next((r for r in self.rows if r["key"] == key), None)
        return r["words"][0] if r and r["words"] else ""

    def matching(self, text):
        """以前打過一樣的字（或這幾個字開頭）找到的功能，最近的在前面。"""
        t = " ".join(str(text or "").split()).casefold()
        if not t:
            return []
        same = [r["key"] for r in self.rows if any(w.casefold() == t for w in r["words"])]
        return same + [r["key"] for r in self.rows if r["key"] not in same and any(w.casefold().startswith(t) for w in r["words"])]

    def remove(self, key):
        n = len(self.rows)
        self.rows = [r for r in self.rows if r["key"] != key]
        return len(self.rows) != n and (self.save() or True)

    def clear(self):
        self.rows = []
        return self.save()

    def save(self):
        if not self.path:
            return False
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"rows": self.rows}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False
