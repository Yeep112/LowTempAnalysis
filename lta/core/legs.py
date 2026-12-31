"""2D 是怎麼掃的：來回掃、蛇形掃、磁場在同一張裡來回（v2.208.0）。

  · 來回掃：每個磁場 0 → 最大 → 0（或 0 → +I → −I → 0）。往外掃跳上去的是切換電流，往回掃回到零電壓的是退回超導的電流，本來就比較小。
    找 Ic 的功能只用往外掃的那一半。以前兩半混在一起照電流大小排，描到的是退回的那一條（編的樣品：真的 326 寫 262 μA），一個字都沒有提。
  · 蛇形掃：一條往外、下一條往回（省掉電流回到 0 的時間）。讀檔時先把往回的那幾條翻過來（measurement.unfold），記在 Map2D.turned；
    以前色圖整張是空白的。沒有遲滯的時候每一條都可以用；有遲滯的，找 Ic 只用往外掃的那幾條，磁場格子粗一倍。
  · 磁場在同一張裡來回（−5 → 5 → −5 mT）：磁鐵有磁滯，兩段的中心不一樣（以前混在一起算：真的 −0.3 和 +0.3，寫 −0.01 mT；描線那頁直接出錯）。只用最長的那一段；
    描線、JDE 那兩頁把往上、往下當成兩張來比（`both`，v2.213.0）。

只用 numpy。不判斷是不是超導：看不到轉變就什麼都不說。
"""
from __future__ import annotations

import numpy as np

LEAST = 8                # 一段至少幾點
SAME = 0.03              # 往外、往回差不到這個比例（而且不到兩個電流點）= 沒有遲滯


def step_of(b):
    """中間的間距；同一個值量了好幾次的不算 0（v2.208.0：以前有兩頁直接出錯，中心的 ± 寫得太小）。"""
    b = np.unique(np.asarray(b, float))
    d = np.diff(b[np.isfinite(b)])
    d = d[d > 0.05 * d.sum() / max(len(d), 1)]
    return float(np.median(d)) if len(d) else 0.0


def _runs(on):
    e = np.flatnonzero(np.diff(np.concatenate([[0], np.asarray(on, int), [0]])))
    return [(int(a), int(b)) for a, b in zip(e[::2], e[1::2])]


def _one(A, axis):
    """2D 的一個軸 → 一條（axis = 1：每一欄的值、0：每一列的值）；每一列（欄）都一樣的時候直接拿第一條，不用算中位數。"""
    A = np.asarray(A, float)
    a, b = (A[0], A[-1]) if axis == 1 else (A[:, 0], A[:, -1])
    if np.isfinite(a).all() and np.array_equal(a, b):
        return a
    with np.errstate(all="ignore"):
        return np.nanmedian(A, axis=0 if axis == 1 else 1)


def pieces(y, part=0.2):
    """一路的走法 → [(從第幾個, 到第幾個, +1 往上 / −1 往下)…]；折回不到整段的兩成不算（讀值在抖）。"""
    y = np.asarray(y, float)
    if len(y) < 2 or not np.isfinite(y).all():
        return []
    d, need = np.diff(y), part * float(np.ptp(y))
    if not need > 0 or (d >= 0).all() or (d <= 0).all():
        return [(0, len(y) - 1, 1 if y[-1] > y[0] else -1)] if need > 0 else []
    out, way, a, lo, hi = [], 0, 0, 0, 0
    for j in range(1, len(y)):
        hi, lo = (j if y[j] > y[hi] else hi), (j if y[j] < y[lo] else lo)
        if way >= 0 and y[hi] - y[j] > need and hi > a or way <= 0 and y[j] - y[lo] > need and lo > a:      # 折回來了
            up = way > 0 or way == 0 and y[hi] - y[j] > need and hi > a
            end = hi if up else lo
            if abs(y[end] - y[a]) > need:
                out.append((a, end, 1 if up else -1))
            a, way = end, -1 if up else 1
            lo = hi = j
        elif way == 0 and max(y[j] - y[lo], y[hi] - y[j]) > need:
            a, way = (lo, 1) if y[j] - y[lo] > need else (hi, -1)
    end = hi if way >= 0 else lo
    return out + [(a, end, 1 if way >= 0 else -1)] if end > a else out


def one_way(S):
    """慢軸（磁場、閘極）在同一張裡來回掃 → dict(rows = 最長的那一段是哪幾條, way, lo, hi)；只往一個方向 → None。"""
    b = _one(S, 0)
    d = np.diff(b)
    if len(b) < 2 * LEAST or (d >= 0).all() or (d <= 0).all():
        return None
    got = [q for q in pieces(b) if q[1] - q[0] >= LEAST - 1]
    if len({q[2] for q in got}) < 2:
        return None
    far = [abs(b[q[1]] - b[q[0]]) for q in got]
    a, z, way = got[next(k for k, x in enumerate(far) if x > 0.95 * max(far))]
    return dict(rows=np.arange(a, z + 1), way=way, lo=float(min(b[a], b[z])), hi=float(max(b[a], b[z])))


def loop(I):
    """每一條來回掃 → dict(out = 要用的那幾格（電流由小到大）, back = {哪一邊: 往回的那幾格（|I| 由小到大）}, ahead = {哪一邊: 往外的})；不是 → None。"""
    I = np.asarray(I, float)
    if I.ndim != 2 or I.shape[1] < 3 * LEAST:
        return None
    x = _one(I, 1)
    step = np.diff(x)
    if not np.isfinite(x).all() or (step >= 0).all() or (step <= 0).all():
        return None
    top = float(np.max(np.abs(x)))
    way = np.where(np.abs(step) > 1e-3 * float(np.median(np.abs(step))), np.sign(step), 0)
    ahead, back, only = {}, {}, {}
    for side in (1, -1):
        on = side * x[:-1] >= -1e-3 * top
        for a, b in _runs(on & (side * x[1:] >= -1e-3 * top) & (way == side)):
            if b - a >= LEAST - 1 and np.ptp(x[a:b + 1]) > 0.3 * top:
                ahead.setdefault(side, np.arange(a, b + 1))
        for a, b in _runs(on & (side * x[1:] >= -1e-3 * top) & (way == -side)):
            if b - a >= LEAST - 1 and np.ptp(x[a:b + 1]) > 0.3 * top:
                back.setdefault(side, np.arange(a, b + 1)[::-1])
        only[side] = ahead.get(side, back.get(side))
    if not any(s in ahead and s in back for s in (1, -1)):
        return None
    neg, pos = only[-1], only[1]
    out = np.concatenate([q for q in (None if neg is None else neg[::-1], pos) if q is not None])
    out = out[np.concatenate([[True], np.diff(x[out]) > 0])]                  # 兩邊都有 0 的時候只留一個
    return dict(out=out, back={s: q for s, q in back.items() if s in ahead}, ahead={s: q for s, q in ahead.items() if s in back})


def starts(g, V):
    """每一條從多少電流開始有電壓（|I| 由小到大；看不到 = NaN）。"""
    from . import ridge as RD
    V = np.asarray(V, float)
    noise = RD.noise_of(V)
    if not noise > 0:
        return np.full(len(V), np.nan)
    at = RD.leave_plateau(V - RD.base_slope(g, V, noise) * g, noise)
    return np.where((at >= 0) & (at < len(g) - 3), g[np.maximum(at, 0)], np.nan)


def less(out, back, step):
    """往回掃比往外掃小多少 → (差 A, 比例)；看不出來、或沒有遲滯 → None。"""
    ok = np.isfinite(out) & np.isfinite(back)
    if ok.sum() < 5:
        return None
    by, size = float(np.median((out - back)[ok])), float(np.median(out[ok]))
    return (by, by / size) if by > max(2.0 * step, SAME * size) else None


def of_loop(m, got):
    """來回掃：退回的電流小多少 → {哪一邊: 比例}（沒有遲滯的不列）。"""
    I, Z, out = np.asarray(m.fast.values, float), np.asarray(m.z.values, float), {}
    for side, a in got["ahead"].items():
        b = got["back"][side]
        ga, gb = (np.abs(np.nanmedian(I[:, q], axis=0)) for q in (a, b))
        n = min(len(ga), len(gb))
        r = less(starts(ga, Z[:, a]), starts(gb, Z[:, b]), float(np.median(np.diff(ga)))) if n >= LEAST else None
        if r:
            out[side] = r[1]
    return out


class Outward:
    """來回掃的同一筆：電流只留往外掃的那一半（loop）、磁場只留最長的那一段（part）；其他的都照原本那一筆。twin：磁場往上、往下當成兩張用的其中一張（0 = 先掃的）。"""

    def __init__(self, it, got, part=None, twin=None):
        self.__dict__.update(_it=it, loop=got, part=part, twin=twin)

    def __getattr__(self, name):
        if name.startswith("__") or name == "_it":
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        return f"{getattr(self._it, 'proc_key', '')}#out{'' if self.part is None else self.part['rows'][0]}"

    def sharp(self):
        f = getattr(self._it, "sharp", None)
        q = f() if callable(f) else self._it
        return self if q is self._it else Outward(q, self.loop, self.part, self.twin)

    @property
    def color(self):
        c = getattr(self._it, "color", None)
        return turned_hue(c) if self.twin else c                             # 後掃的那一段：同一筆另一個顏色

    def map2d(self, *a, **k):
        from dataclasses import replace
        m = self._it.map2d(*a, **k)
        i, j = slice(None) if self.loop is None else self.loop["out"], slice(None) if self.part is None else self.part["rows"]
        cut = lambda v: np.asarray(v)[j][:, i]      # noqa: E731
        got = replace(m, slow=replace(m.slow, values=cut(m.slow.values)), fast=replace(m.fast, values=cut(m.fast.values)), z=replace(m.z, values=cut(m.z.values)),
                      turned=None if m.turned is None else np.asarray(m.turned)[j],
                      even={**m.even, **{k: cut(m.even[k]) for k in ("at", "plain") if k in m.even}} if m.even else None)
        if getattr(m, "flat", None) is not None:
            got.flat = m.flat
        got.first = 0 if self.part is None else int(self.part["rows"][0])      # 手動刪、拖的點記的是整張圖的第幾條：往上、往下兩段才不會混在一起
        return got


def turned_hue(c):
    """同樣深淺、對面的顏色（一筆分成兩張畫的時候分得出來）。看不懂的顏色照舊。"""
    import colorsys
    from matplotlib.colors import to_hex, to_rgb
    try:
        h, s, v = colorsys.rgb_to_hsv(*to_rgb(c))
    except (ValueError, TypeError):
        return c
    return to_hex(colorsys.hsv_to_rgb((h + 0.5) % 1.0, max(s, 0.6), min(max(v, 0.45), 0.85)))


def outward(it):
    """給電流的 2D、每一條來回掃（或磁場來回掃）→ 只留往外掃的（同一個方向的）；其他（絕大多數）→ 就是原本那一筆。"""
    if isinstance(it, Outward) or not getattr(getattr(it, "info", None), "is_2d", False):
        return it
    try:
        m = it.map2d()
        got, part = (loop(m.fast.values), one_way(m.slow.values)) if m.fast.unit == "A" else (None, None)
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
        return it
    return it if got is None and part is None else Outward(it, got, part)


def both(it):
    """磁場在同一張裡來回掃、兩段差不多一樣寬 → [先掃的那一段, 掃回來的那一段]，當兩張用（v2.213.0，使用者 2026-12-31「1-10」）；其他 → [outward(it)]。"""
    one = outward(it)
    if not isinstance(one, Outward) or one.part is None:
        return [one]
    s = one._it.map2d().slow
    b = _one(s.values, 0)
    got = [q for q in pieces(b) if q[1] - q[0] >= LEAST - 1]
    far = [abs(b[q[1]] - b[q[0]]) for q in got]
    two = {}
    for q, x in zip(got, far):
        if x > 0.6 * max(far):
            two.setdefault(q[2], dict(rows=np.arange(q[0], q[1] + 1), way=q[2], lo=float(min(b[q[0]], b[q[1]])), hi=float(max(b[q[0]], b[q[1]]))))
    return [Outward(one._it, one.loop, part, k) for k, part in enumerate(two.values())] if s.unit == "T" and len(two) == 2 else [one]


def snake(h, turned):
    """一邊的每一條（|I| 由小到大）：有的往外、有的往回 → 往回的小多少（比例），沒有遲滯 → None。h = dict(B, rows)，turned = 哪幾條是往回掃的。"""
    n = int(np.median([len(r[0]) for r in h["rows"]]))
    ref = next(r[0] for r in h["rows"] if len(r[0]) == n) if any(len(r[0]) == n for r in h["rows"]) else h["rows"][0][0]
    a = starts(ref, np.array([np.interp(ref, x, y) for x, y in h["rows"]]))
    B, back = np.asarray(h["B"], float), np.asarray(turned, bool)
    o = np.argsort(B, kind="stable")
    ok = o[~back[o] & np.isfinite(a[o])]
    if len(ok) < 5 or back.sum() < 5:
        return None
    r = less(np.interp(B[back], B[ok], a[ok], left=np.nan, right=np.nan), a[back], float(np.median(np.diff(ref))))
    return r[1] if r else None


def fixed_words(fixed, brief=False):
    """[(run, 磁場／閘極電壓)…] → 固定電流掃的那幾筆，一種一行。brief：色圖那幾頁只說軸換過了。"""
    out = []
    for what in dict.fromkeys(w for _r, w in fixed):
        ids = [r for r, w in fixed if w == what]
        out.append(f"run {'、'.join(ids[:8])}{' …' if len(ids) > 8 else ''}：固定電流、掃{what}量的，換成每個{what}一條 I–V 來看"
                   + ("。接面有遲滯的話，磁場掃進圓頂那一側量到的是退回超導的電流（比較小）、掃出來那一側是切換電流：左右不對稱不一定是真的" if what == "磁場" and not brief else ""))
    return out


def was_fixed(items):
    """選的裡面固定電流掃磁場（閘極）量的 → [(run, 磁場／閘極電壓)…]（v2.213.0）。"""
    out = []
    for it in items:
        try:
            m = it.map2d() if getattr(getattr(it, "info", None), "is_2d", False) else None
        except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
            continue
        if getattr(m, "fixed", False):
            out.append((str(it.run_id), "磁場" if m.slow.unit == "T" else "閘極電壓"))
    return out


def words(items):
    """每一筆怎麼掃的、用了哪一半 → 幾行（沒有來回、蛇形、固定電流掃的 → []）。"""
    from .measurement import si_scale
    out, twins = [], []
    for it in items:
        if isinstance(it, Outward):
            s = it._it.map2d().slow
            what = "磁場" if s.unit == "T" else "閘極電壓" if s.unit == "V" else "慢軸"
            if it.loop is not None:
                less_ = of_loop(it._it.map2d(), it.loop)
                say = f"往回掃是退回超導的電流，小 {100 * max(less_.values()):.0f} %，沒有混進來" if less_ else "往回掃的一樣，沒有用到"
                out.append(f"run {it.run_id}：每個{what}來回掃，這裡用往外掃的那一半（{say}）")
            if it.twin is not None:                                          # 兩段都用：好幾筆寫成一行
                twins += [] if it.twin else [str(it.run_id)]
            elif it.part is not None:
                q, (k, u) = it.part, si_scale(s.values, s.unit, name=s.name)
                out.append(f"run {it.run_id}：{what}在同一張裡來回掃，這裡只用往{'上' if q['way'] > 0 else '下'}掃的那一段（" + f"{q['lo'] / k:.3g} ~ {q['hi'] / k:.3g}".replace("-", "−")
                           + f" {u}，{len(q['rows'])} 條）" + ("：磁鐵有磁滯，兩段的中心不一樣，混在一起會算錯" if what == "磁場" else ""))
            continue
        if not getattr(getattr(it, "info", None), "is_2d", False):
            continue
        try:
            m = it.map2d()
        except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
            continue
        if getattr(m, "turned", None) is None or m.fast.unit != "A":
            continue
        from ..analysis2d._common import halves
        got = [h["snake"] for h in halves(m).values() if h.get("snake")]
        if got:
            out.append(f"run {it.run_id}：電流一條往外、下一條往回掃，往回的是退回超導的電流（小 {100 * max(got):.0f} %）：這裡只用往外掃的那幾條，磁場格子粗一倍")
    out += fixed_words(was_fixed(items))
    return out + ([f"run {'、'.join(twins[:8])}{' …' if len(twins) > 8 else ''}：磁場在同一張裡來回掃，往上、往下各當一張比（磁鐵有磁滯，兩段的中心不一樣）"] if twins else [])
