"""0 → +I、0 → −I 分開掃的兩張 2D，看圖的時候拼成一張從 −I 到 +I 的（v2.224.0，使用者 2027-01-01「那我想同時看微分圖現在好像還做不到?」）。

只有「看圖」的色圖用（`Analysis.halves`）：選一對 → 一張；分析的功能（描線、JDE…）本來就是兩張分開看，不經過這裡。
同一種接法、溫度一樣、磁場大致同一段才拼；一邊沒有的磁場空著。好幾對一起選 → 第一對。只用 numpy。
"""
from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np

from .beside import Runs, ids_of


def side_of(info):
    """這一筆掃的是哪一邊（看清單記得的電流範圍，名字也可以）→ 1、−1；兩邊都有、不知道 → 0。"""
    for n in getattr(info, "setpoints", None) or ():
        r = (getattr(info, "ranges", None) or {}).get(n)
        if r is None or "current" not in n.lower() and not n.lower().startswith("i"):
            continue
        lo, hi = float(r[0]), float(r[1])
        top = max(abs(lo), abs(hi))
        if top > 0:
            return 1 if lo > -0.05 * top else -1 if hi < 0.05 * top else 0
    name = str(getattr(info, "exp_name", "") or "")
    return 1 if "I_0_I+" in name else -1 if "I_0_I-" in name else 0


def pair(infos):
    """→ 可以拼的第一對 [+ 那一筆的位置, − 那一筆的位置]；沒有 → None。"""
    from ..analysis2d.ic_trace import same_setup
    sides = [side_of(i) if getattr(i, "is_2d", True) else 0 for i in infos]
    for a, p in enumerate(infos):
        if not sides[a]:
            continue
        near = [b for b, q in enumerate(infos) if sides[b] == -sides[a] and same_setup(p, q) and (p.T_K is None or q.T_K is None or abs(p.T_K - q.T_K) < 0.02 * max(p.T_K, q.T_K) + 0.005)]
        if near:
            b = min(near, key=lambda b: abs(int(infos[b].run_id) - int(p.run_id)))       # noqa: B023
            return [a, b] if sides[a] > 0 else [b, a]
    return None


def use(items):
    """選的那幾筆裡，這一頁要看哪幾筆：有一對 → 那一對；沒有 → 照舊（第一筆，和接在它旁邊的）。"""
    from .beside import first
    got = pair([it.info for it in items]) if len(items) > 1 else None
    return [items[k] for k in got] if got and _lined(items[got[0]], items[got[1]]) else first(items)


def _axis(m, k):
    with np.errstate(all="ignore"):
        return np.nanmedian(np.asarray(m.slow.values, float), axis=1) if k else np.nanmedian(np.asarray(m.fast.values, float), axis=0)


def _lined(a, b):
    """磁場有一半以上對得上才拼。"""
    try:
        p, q = _axis(a.map2d(), 1), _axis(b.map2d(), 1)
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
        return False
    return len(p) > 1 and len(q) > 1 and sum(m is not None for m in _match(p, q)) >= 0.5 * min(len(p), len(q))


def _match(p, q):
    """p 的每一條對到 q 的第幾條（差不到半格）；沒有 → None。"""
    d = np.diff(np.unique(p[np.isfinite(p)]))
    near = 0.5 * float(np.median(d)) if len(d) else 0.0
    out, taken = [], set()
    for x in p:
        k = int(np.nanargmin(np.abs(q - x))) if np.isfinite(q).any() and np.isfinite(x) else -1
        ok = k >= 0 and abs(q[k] - x) <= near and k not in taken
        out.append(k if ok else None)
        if ok:
            taken.add(k)
    return out


def join(a, b):
    """+ 那一張、− 那一張（Map2D）→ 一張，快軸由 −I 到 +I，慢軸照 + 那一張的順序；− 那邊多出來的磁場接在對的位置。"""
    p, q = _axis(a, 1), _axis(b, 1)
    hit = _match(p, q)
    rest = [k for k in range(len(q)) if k not in set(hit) and np.isfinite(q[k])]
    rows = [(x, i, k) for i, (x, k) in enumerate(zip(p, hit))] + [(q[k], None, k) for k in rest]
    if rest:
        down = len(p) > 1 and p[-1] < p[0]
        rows.sort(key=lambda r: -r[0] if down else r[0])

    def half(m, side):
        """一張 → (電流由小到大的那一組順序, 每一條缺的時候用的電流)。"""
        g = _axis(m, 0)
        o = np.argsort(g, kind="stable")
        return o[side * g[o] > -0.02 * np.nanmax(np.abs(g))], g
    (oa, ga), (ob, gb) = half(a, 1), half(b, -1)
    step = np.median(np.abs(np.diff(ga[oa])))
    if len(oa) and len(ob) and abs(ga[oa[0]] - gb[ob[-1]]) < 0.3 * step:             # 兩邊都量了 0：留一個
        oa = oa[1:]

    def put(name, k, m, o):
        v = np.asarray(getattr(m, name).values, float)
        return v[k][o] if k is not None else np.full(len(o), np.nan)
    F = np.array([np.r_[put("fast", k, b, ob) if k is not None else gb[ob], put("fast", i, a, oa) if i is not None else ga[oa]] for _x, i, k in rows])
    Z = np.array([np.r_[put("z", k, b, ob), put("z", i, a, oa)] for _x, i, k in rows])
    S = np.repeat(np.array([r[0] for r in rows])[:, None], F.shape[1], axis=1)
    even, ev = None, [getattr(m, "even", None) for m in (a, b)]
    if any(ev):
        at = [np.asarray(e["at"], bool) if e else np.zeros(np.shape(m.z.values), bool) for e, m in zip(ev, (a, b))]
        made = np.array([np.r_[at[1][k][ob] if k is not None else np.zeros(len(ob), bool), at[0][i][oa] if i is not None else np.zeros(len(oa), bool)] for _x, i, k in rows])
        one = next(e for e in ev if e)
        even = {**{k: v for k, v in one.items() if k != "plain"}, "n": len(rows), "few": min(e["few"] for e in ev if e), "many": max(e["many"] for e in ev if e),
                "filled": float(made.sum() / max(np.isfinite(Z).sum(), 1)), "at": made}
    return replace(a, slow=replace(a.slow, values=S), fast=replace(a.fast, values=F), z=replace(a.z, values=Z), turned=None, even=even)


class Both:
    """一對拼成的那一張，給看圖的功能用；沒有另外寫的都照 + 那一筆。"""

    def __init__(self, a, b):
        ids = Runs(sorted([*ids_of(a), *ids_of(b)]))
        info = copy.copy(a.info)
        info.run_id, info.ranges = ids, dict(getattr(a.info, "ranges", None) or {})
        for n, r in (getattr(b.info, "ranges", None) or {}).items():
            if n in info.ranges:
                info.ranges[n] = (min(float(r[0]), float(info.ranges[n][0])), max(float(r[1]), float(info.ranges[n][1])))
        info.n_points = (getattr(a.info, "n_points", 0) or 0) + (getattr(b.info, "n_points", 0) or 0)
        self.__dict__.update(_it=a, parts=[a, b], run_id=ids, info=info, label=a.label)

    def __getattr__(self, name):
        if name.startswith("__") or name in ("_it", "parts"):
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        return "|".join(f"{int(it.run_id)}:{getattr(it, 'proc_key', '')}" for it in self.parts)

    def sharp(self):
        got = [it.sharp() if callable(getattr(it, "sharp", None)) else it for it in self.parts]
        return self if all(x is y for x, y in zip(got, self.parts)) else Both(*got)

    def map2d(self, *a, **k):
        return join(*(it.map2d(*a, **k) for it in self.parts))


def one(items):
    """給色圖的那一筆：一對 → 拼好的；其他 → 第一筆。"""
    got = pair([it.info for it in items]) if len(items) > 1 else None
    return Both(items[got[0]], items[got[1]]) if got and _lined(items[got[0]], items[got[1]]) else items[0]
