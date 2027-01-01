"""哪幾筆是同一次量測（v2.224.0，使用者 2027-01-01「量測相對複雜許多 可以在資料那邊想辦法標註一下哪些是同時做的一筆量測的嗎 另外有時量測也會隔日」）。

一次量測常常存成好幾筆：+I、−I 各一筆（同時開著輪流掃，或一筆接一筆），整段磁場再走好幾趟、每一趟各存各的。清單上是一長串看起來一樣的 run。
這裡只看清單上就有的（不讀資料），把它們認出來：

- 同一趟：同時開始輪流量的（core/onescan），或正電流量完接著量負電流的。
- 同一次、下一趟：條件一模一樣（接點、溫度、閘極、電流多大、磁場走的範圍和方向、一格多大），而且上一趟量完 15 分鐘內就開始。
- 分成好幾筆接著量的一張圖（core/beside）算一筆。

隔日：只看「隔多久」，不看日期。晚上量到隔天早上的是同一次；隔了幾個小時再補一趟的不算——中間溫度、磁通的狀態都可能變了，要不要一起平均由使用者決定。
"""
from __future__ import annotations

from datetime import datetime
from math import isfinite, nan
from typing import NamedTuple

from . import beside as BS
from . import measurement as M
from . import onescan as OS

GAP_S = 900.0               # 上一趟量完多久之內開始的，算同一次


class Set(NamedTuple):
    """一次量測：passes = 每一趟的 run 編號；start、end = 從什麼時候到什麼時候（秒；還在量、中斷的 end = nan）。"""
    passes: tuple
    start: float
    end: float

    @property
    def ids(self):
        return tuple(sorted(i for p in self.passes for i in p))

    def nth(self, run):
        """這一筆在第幾趟（1 開始）；不在裡面 → 0。"""
        return next((k for k, p in enumerate(self.passes, 1) if run in p), 0)


class _One:
    """清單的一筆 → 認的時候要看的。"""

    def __init__(self, info, start):
        self.info, self.start = info, start
        d = getattr(info, "duration_s", None)
        self.end = start + float(d) if d is not None and isfinite(float(d)) else nan
        self.two = bool(getattr(info, "is_2d", False))
        self.side = frozenset(OS._sides(info)) if self.two or " I_0_I" in str(getattr(info, "exp_name", "")) else frozenset({0})
        r = getattr(info, "ranges", None) or {}
        fast = next(((n, v) for n, v in r.items() if len(v) > 3), (None, None))
        slow = next(((n, v) for n, v in r.items() if len(v) < 4 and n != fast[0]), (None, None)) if fast[0] else (None, None)
        self.top = self.lo = self.hi = self.step = self.n = None
        self.up = True
        if slow[0]:
            from .db import grid_shape
            self.n, rows = grid_shape(r, getattr(info, "n_points", 0) or 0)
            a, b = float(fast[1][0]), float(fast[1][1])
            self.top = (max(abs(a), abs(b)),) if "current" in fast[0] or M.symbol(fast[0], "A").startswith("I") else (a, b)      # 正、負電流：看多大就好
            self.lo, self.hi = float(slow[1][0]), float(slow[1][1])
            self.step = (self.hi - self.lo) / (rows - 1) if rows and rows > 1 else None
            path = slow[1][2] if len(slow[1]) > 2 else None
            self.up = not path or path[-1] >= path[0]


def _alike(a, b):
    """接點和方向、溫度、閘極、掃什麼都一樣（不看範圍）。"""
    from ..analysis2d._common import near_T
    from ..analysis2d.ic_trace import gates, same_setup
    p, q = a.info, b.info
    return a.two == b.two and list(getattr(p, "setpoints", None) or []) == list(getattr(q, "setpoints", None) or []) and near_T(p.T_K, q.T_K) and gates(p) == gates(q) and same_setup(p, q)


def _near(x, y, tol):
    return abs(x - y) <= tol


def _again(a, b):
    """b 是不是照 a 一模一樣再掃一次：電流多大、一條幾點、磁場一格多大、往哪邊走都一樣，範圍在 a 裡面、從同一頭開始（還在量的、提早停的只有前面一段）。
    範圍還沒讀到 → 不知道，先不算。"""
    if a.top is None or b.top is None or len(a.top) != len(b.top) or not a.n or not b.n:
        return False
    wide, big = a.hi - a.lo, max(map(abs, a.top))
    tol = max(1.5 * a.step if a.step else 0.0, 0.02 * wide)
    t, u = a.info.T_K, b.info.T_K
    if t is not None and u is not None and abs(t - u) > max(0.005 * abs(t), 1e-3):      # 一趟接一趟升溫的：差 2 % 也是下一個溫度
        return False
    if not wide > 0 or not all(_near(x, y, 0.05 * big) for x, y in zip(a.top, b.top)) or abs(a.n - b.n) > 0.1 * a.n:
        return False
    if b.step is not None and a.step and abs(b.step - a.step) > 0.1 * a.step or b.step is not None and a.up != b.up:
        return False
    head = _near(b.lo, a.lo, tol) if a.up else _near(b.hi, a.hi, tol)
    return head and b.lo >= a.lo - tol and b.hi <= a.hi + tol


def sets(infos):
    """清單上的每一筆 → [Set…]，照開始的時間；只有一筆的不列。"""
    runs = []
    for i in BS.listed(list(infos)):
        try:
            runs.append(_One(i, datetime.strptime(str(i.start)[:19], "%Y-%m-%d %H:%M:%S").timestamp()))
        except (ValueError, TypeError, AttributeError):
            continue                                                 # 沒有時間的：看不出來
    runs.sort(key=lambda q: (q.start, int(q.info.run_id)))
    out = []                                                         # [[趟, 趟…]…]，一趟 = [_One…]
    for q in runs:
        for s in reversed(out[-6:]):                                 # 只可能接在最近的幾次後面
            last = s[-1]
            if not _alike(last[0], q):
                continue
            if any(OS.together(m.info, q.info) and (q.two or m.end == m.end) and m.start <= q.start and (not m.end == m.end or q.start < m.end) for m in last):
                last.append(q)                                       # 同時開著、輪流量的
                break
            ended = max(m.end for m in last) if all(m.end == m.end for m in last) else nan
            if not (q.two and -2.0 <= q.start - ended <= GAP_S and _again(last[0], q)):
                continue
            had = frozenset().union(*(m.side for m in last))
            if not had & q.side and len(last) == 1:                  # 正電流那張量完，接著量負電流的：同一趟
                last.append(q)
            else:
                s.append([q])
            break
        else:
            out.append([[q]])
    got = []
    for s in out:
        ones = [m for p in s for m in p]
        ids = [tuple(sorted(j for m in p for j in BS.ids_of(m.info))) for p in s]
        if sum(map(len, ids)) > 1:
            got.append(Set(tuple(ids), ones[0].start, max(m.end for m in s[-1]) if all(m.end == m.end for m in s[-1]) else nan))
    return got


_LAST = {}


def find(infos):
    """sets，同一份清單沒有變就不用再算（捲動、換選取都會問）→ {run: Set}。"""
    see = lambda i, *names: tuple(getattr(i, n, None) for n in names)      # noqa: E731
    key = (len(infos), hash(tuple((int(i.run_id), *see(i, "start", "n_points", "T_K", "exp_name"), getattr(i, "ranges", None) is not None, OS._done(i)) for i in infos)))
    if _LAST.get("key") != key:
        _LAST.update(key=key, got={j: s for s in sets(infos) for j in s.ids}, born={int(i.run_id): getattr(i, "start", None) for i in infos})
    return _LAST["got"]


def same(infos):
    """選的這幾筆是不是同一次量測（可以只選其中幾趟）→ 那一次（Set）；不是 → None。先看整份清單認出來的（只選第 1、3 趟時中間隔得久）。"""
    infos = list(infos)
    ids = {int(j) for i in infos for j in BS.ids_of(i)}
    if len(ids) < 2:
        return None
    s = (_LAST.get("got") or {}).get(min(ids))
    if s is not None and ids <= set(s.ids) and all(_LAST["born"].get(int(i.run_id)) == getattr(i, "start", None) for i in infos):
        return s
    got = sets(infos)
    return got[0] if len(got) == 1 and ids <= set(got[0].ids) else None
