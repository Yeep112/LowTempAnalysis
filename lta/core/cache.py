"""有記憶體上限的資料快取：最近用到的 run 留在記憶體，超過上限就先丟掉最久沒用的那筆。

舊版是把所有 run 全部讀進記憶體，資料庫很大、電腦記憶體又小的時候會記憶體不足而閃退。
"""
from __future__ import annotations

import threading
from collections import OrderedDict

import numpy as np


def ds_nbytes(ds) -> int:
    """一筆資料大約佔多少記憶體（所有陣列加起來）。"""
    seen, total = set(), 0

    def add(arr):
        nonlocal total
        if isinstance(arr, np.ndarray) and id(arr) not in seen:
            seen.add(id(arr))
            total += int(arr.nbytes)
    for v in getattr(ds, "data", {}).values():
        add(v)
    for t in getattr(ds, "tables", {}).values():
        for v in t.values():
            add(v)
    return total + 4096


class RunCache:
    """像 dict 一樣用（get / in / [] / pop），但總大小不超過 budget。執行緒安全。

    pin(keys)：目前選取、正在畫的 run 不會被丟掉。"""

    def __init__(self, budget: int):
        self.budget = int(budget)
        self._d: OrderedDict = OrderedDict()
        self._size: dict = {}
        self._pinned: set = set()
        self._lock = threading.RLock()
        self.total = 0
        self.evicted = 0

    # ---- dict 介面
    def get(self, key, default=None):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
            return default

    def __contains__(self, key):
        with self._lock:
            return key in self._d

    def __getitem__(self, key):
        v = self.get(key, _MISSING)
        if v is _MISSING:
            raise KeyError(key)
        return v

    def __setitem__(self, key, ds):
        n = ds_nbytes(ds)
        with self._lock:
            if key in self._d:
                self.total -= self._size.pop(key, 0)
                del self._d[key]
            self._d[key] = ds
            self._size[key] = n
            self.total += n
            self._shrink()

    def pop(self, key, default=None):
        with self._lock:
            if key in self._d:
                self.total -= self._size.pop(key, 0)
                return self._d.pop(key)
            return default

    def keys(self):
        with self._lock:
            return list(self._d.keys())

    def __len__(self):
        with self._lock:
            return len(self._d)

    def clear(self):
        with self._lock:
            self._d.clear()
            self._size.clear()
            self.total = 0

    # ---- 上限
    def fits(self, ds, fraction=1.0) -> bool:
        """放進來之後還在 budget × fraction 之內嗎（背景預讀只用到 60%，留空間給使用者點的資料）。"""
        with self._lock:
            return self.total + ds_nbytes(ds) <= self.budget * fraction

    def set_budget(self, budget: int):
        with self._lock:
            self.budget = int(budget)
            self._shrink()

    def pin(self, keys):
        with self._lock:
            self._pinned = set(keys)

    def _shrink(self):
        while self.total > self.budget and len(self._d) > 1:
            victim = next((k for k in self._d if k not in self._pinned), None)
            if victim is None:
                break
            self.total -= self._size.pop(victim, 0)
            del self._d[victim]
            self.evicted += 1

    def usage_text(self) -> str:
        mb = 1024 ** 2
        return f"記憶體快取 {self.total / mb:.0f} / {self.budget / mb:.0f} MB（{len(self)} 筆）"


_MISSING = object()
