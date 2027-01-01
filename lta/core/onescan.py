"""一次掃磁場，同時開好幾筆存的（v2.224.0，使用者 2027-01-01「分析軟體也要能分析這類的數據」）。

每個磁場 +I、−I 輪流各掃好幾條再走下一個磁場的量法，一次會存成 2 × 幾條 筆 2D：同時開始、同時結束、條件一模一樣。
它們是同一個狀態量的（磁通卡的位置一樣），所以：要一起選、可以平均，正、負電流的差也不是「分開掃、磁通狀態不同」。
認法只看清單上就有的（不讀資料）：同樣條件的 2D、開始的時間差不到兩分鐘、而且前一筆還沒量完下一筆就開始了。
"""
from __future__ import annotations

from datetime import datetime
from math import isfinite

import numpy as np

from . import measurement as M

NEAR_S = 120.0              # 一起開的幾筆，開始的時間最多差幾秒


def _start(info):
    try:
        return datetime.strptime(str(getattr(info, "start", ""))[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def _done(info):
    """量完了（有結束的時間）嗎。"""
    d = getattr(info, "duration_s", 0.0)
    return d is not None and d == d


def together(a, b):
    """兩筆是不是同一次掃、輪流量的（只看時間）。還沒量完、中斷的沒有結束時間：開始的時間差不多就算。"""
    s, t = _start(a), _start(b)
    if s is None or t is None or abs(s - t) > NEAR_S:
        return False
    first, last = (a, t - s) if s <= t else (b, s - t)
    long = float(getattr(first, "duration_s", None) or 0.0)
    return not long > 0 or not isfinite(long) or last < 0.5 * long or last < 2.0 and long > 4.0


def _sides(info):
    """電流掃哪一邊 → {1}、{−1}、{1, −1}；清單還沒讀到範圍（剛開資料庫）就先信描述裡寫的 I_0_I+。"""
    from ..analysis2d.ic_trace import _scan
    from .jdeplan import _sides as by_name
    q = _scan(info)
    return set(by_name(info)) if q is None else {1, -1} if q[0] == 0 else {q[0]}


def mates(info, infos):
    """和 info 同一次掃、輪流量的（含它自己）→ [RunInfo…]，照編號；只有它自己 → []。"""
    from ..analysis2d._common import near_T
    from ..analysis2d.ic_trace import _scan, gates, same_setup
    if not getattr(info, "is_2d", False) or not any(M.is_field(n, "") for n in getattr(info, "setpoints", None) or []):
        return []
    got, me = [info], _scan(info)
    for r in infos:
        if r.run_id == info.run_id or not r.is_2d or abs(r.run_id - info.run_id) > 60 or getattr(r, "db_path", "") != getattr(info, "db_path", "") or not together(info, r):
            continue
        q = _scan(r)
        if list(getattr(r, "setpoints", None) or []) == list(info.setpoints) and near_T(r.T_K, info.T_K) and gates(r) == gates(info) and same_setup(r, info) and (None in (q, me) or abs(q[1] - me[1]) <= 0.1 * me[1]):
            got.append(r)
    return sorted(got, key=lambda r: r.run_id) if len(got) > 1 else []


def both_sides(infos):
    """這幾筆裡正、負電流都有嗎。"""
    return set().union(*(_sides(i) for i in infos)) >= {1, -1} if infos else False


def one_scan(infos):
    """選的這幾筆是不是剛好都是同一次掃、正負輪流量的。"""
    infos = list(infos)
    return len(infos) > 1 and both_sides(infos) and len(mates(infos[0], infos)) == len(infos)


class Level:
    """同一次掃、還在量的其中一筆：只留每一筆都量完的那幾個磁場；其他的都照原本那一筆。"""

    def __init__(self, it, rows):
        self.__dict__.update(_it=it, rows=rows)

    def __getattr__(self, name):
        if name.startswith("__") or name == "_it":
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        return f"{getattr(self._it, 'proc_key', '')}#level{len(self.rows)}"

    def sharp(self):
        f = getattr(self._it, "sharp", None)
        q = f() if callable(f) else self._it
        return self if q is self._it else Level(q, self.rows)

    def map2d(self, *a, **k):
        from dataclasses import replace
        m, j = self._it.map2d(*a, **k), self.rows
        cut = lambda v: np.asarray(v)[j]      # noqa: E731
        return replace(m, slow=replace(m.slow, values=cut(m.slow.values)), fast=replace(m.fast, values=cut(m.fast.values)), z=replace(m.z, values=cut(m.z.values)),
                       turned=None if m.turned is None else cut(m.turned), src=m.src and {n: cut(q) for n, q in m.src.items()},
                       even={**m.even, **{n: cut(m.even[n]) for n in ("at", "plain") if n in m.even}} if m.even else None)


def _rows(items):
    """同一趟、還在量的 → 每一筆都量完的那幾個磁場：(新的 items, 幾個磁場)；看不出來 → (items, None)。"""
    try:
        maps = [it.map2d() for it in items]
        B = [np.round(np.asarray(m.slow.values, float)[:, 0], 9) for m in maps]
        full = [np.isfinite(np.asarray(m.z.values, float)).sum(axis=1) for m in maps]
        good = [set(b[n >= 0.9 * np.median(n)]) for b, n in zip(B, full)]
        both = set.intersection(*good)
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
        return items, None
    if not both:
        return items, None
    rows = [np.flatnonzero(np.isin(b, list(both))) for b in B]
    return [it if len(r) == len(b) else Level(it, r) for it, r, b in zip(items, rows, B)], len(both)


def _span(info):
    """磁場量了哪一段 (T)；不知道 → None。"""
    r = next((r for n, r in (getattr(info, "ranges", None) or {}).items() if M.is_field(n, "")), None)
    return None if r is None else (float(r[0]), float(r[1]))


def level(items):
    """選的裡面還沒量完的同一次量測 → (要看的 items, [說明…])。
    · 第一趟還在量：幾筆寫進資料庫的時間差一點，有的多一兩個磁場 → 只看每一筆都量完的磁場（以前 v2.223.0 會寫「磁場範圍不一樣」、平均不起來，每十秒換一種說法）。
    · 前面幾趟量完了、最後一趟還在量或提早停了 → 先不看最後那一趟；寫出是哪幾筆。"""
    infos = [getattr(it, "info", None) for it in items]
    if len(items) < 2 or any(getattr(i, "run_id", None) is None for i in infos):
        return items, []
    from . import rounds as RN
    for it, i in zip(items, infos):                                       # 清單的背景還沒讀到這一筆：範圍現在補上（資料已經在手上了）
        if len(items) > 2 and getattr(i, "ranges", 0) is None and getattr(it, "ds", None) is not None:
            from .db import compute_ranges
            try:
                i.ranges = compute_ranges(it.ds)
            except (AttributeError, KeyError, ValueError, TypeError):      # 看不出範圍：當成各自一次
                continue
    at, drop, new, said = {int(i.run_id): k for k, i in enumerate(infos)}, set(), {}, []
    for s in RN.sets(infos):
        passes = [[at[j] for j in p if j in at] for p in s.passes]
        whole = _span(infos[passes[0][0]])
        for n, p in enumerate(passes[1:], 2):
            who = "、".join(str(infos[k].run_id) for k in p)
            part = [_span(infos[k]) for k in p]
            if not all(_done(infos[k]) for k in p):
                said.append(f"第 {n} 趟（run {who}）還在量：先看前面量完的 {n - 1} 趟，量完會自己加進來")
                drop.update(p)
            elif whole and None not in part and min(hi - lo for lo, hi in part) < 0.9 * (whole[1] - whole[0]):
                lo, hi = (f"{1e3 * f(q[j] for q in part):.4g}".replace("-", "−") for j, f in ((0, min), (1, max)))
                said.append(f"第 {n} 趟（run {who}）提早停了，只量了 {lo} ~ {hi} mT：沒有放進來；要看就單獨選那幾筆")
                drop.update(p)
        first = passes[0]
        if len(first) > 1 and not any(_done(infos[k]) for k in first) and both_sides([infos[k] for k in first]):
            use, sofar = _rows([items[k] for k in first])
            if sofar:
                new.update(zip(first, use))
                said.append(f"同一次量測的 {len(first)} 筆還在量：先看每一筆都量完的 {sofar} 個磁場，會自己更新")
    return ([new.get(k, it) for k, it in enumerate(items) if k not in drop], said) if said else (items, [])
