"""量測範圍不夠的三種情形（v2.206.0，使用者 2026-12-30「1-13」；以前都照樣給數字、沒有提醒）：

  沒掃到    電流掃到最大還沒有電壓：真正的 Ic 比掃到的大。編的一對：真的 I⁺ + I⁻ 最大 −236 μA，只掃到 260 μA 時寫成 +60 μA
  平掉      電壓到某個值就不再增加（放大器、電表的量程滿了）：微分變成 0，看起來像又回到超導；描線從 −236 變成 +132 μA
  超出量程  儀器寫的是代號（Keithley 的 9.9e37）：整張圖的刻度變成 10²⁶

平掉之後的點不拿來算（`trimmed`）、沒掃到的磁場不給 Ic（`reach`），一定寫出來、最大值那幾張結果卡標 ⚠（`gate`、`tell`）。只用 numpy。
"""
from __future__ import annotations

import functools
import re

import numpy as np

from .brief import brief

OVER = 9e36               # 儀器的「超出量程」代號（SCPI：9.9e37；不是數字：9.91e37）
SURE = 20.0               # 平掉的高度至少是雜訊的幾倍才判斷
NEAR = 0.015              # 平掉的那一段：和最大值差不到這麼多
RISE = 0.05               # 平掉：斜率 × 整個電流範圍還不到高度的這麼多。真的正常態 V ≈ R·I，這個比例接近 1
FEW = 0.03                # 2D：這麼多的磁場平掉才算（一兩條怪的不算）
_KEEP = {}                # 資料的指紋 → 算過的（同一筆換功能、改參數不用重算）


def unover(a):
    """超出量程的代號 → NaN。回傳 (陣列, 幾點)；沒有就是原本那一份。"""
    a = np.asarray(a, float)
    with np.errstate(invalid="ignore"):
        bad = np.abs(a) >= OVER
    n = int(bad.sum())
    return (np.where(bad, np.nan, a), n) if n else (a, 0)


def _noise(V):
    with np.errstate(all="ignore"):
        d = np.abs(np.diff(V, 2, axis=-1))
        d = d[np.isfinite(d)]
    return float(1.4826 * np.median(d) / np.sqrt(6)) if d.size else 0.0


def _kept(key, make):
    if key not in _KEEP:
        if len(_KEEP) > 3000:
            _KEEP.clear()
        _KEEP[key] = make()
    return _KEEP[key]


# ---------------------------------------------------------------- 平掉（純數值）
def cut_at(g, V, noise=None):
    """V[條, 電流]（往外掃、翻成正的）：每一條從第幾格開始平掉（平掉的第一格還留著，跳上去的邊才看得到）；沒有平掉 = 最後一格。
    回傳 (每一條的格數, 平在多少 V)；沒有 → (None, nan)。"""
    g, V = np.asarray(g, float), np.asarray(V, float)
    n, m = V.shape
    if m < 16:
        return None, np.nan
    s = _noise(V) if noise is None else noise
    out, high = np.full(n, m), np.full(n, np.nan)
    for r in range(n):
        ok = np.flatnonzero(np.isfinite(V[r]))
        if len(ok) < 16:
            continue
        y, x = np.abs(V[r][ok]), g[ok]
        k = max(6, len(ok) // 25)
        top = float(np.median(y[-k:]))
        if not top > SURE * s or not top > 0:
            continue
        near = np.abs(y - top) < max(NEAR * top, 4 * s)
        miss = np.cumsum(~near[::-1])                                      # 從最後往前：九成以上都在同一個高度的那一段
        run = np.flatnonzero(miss <= 0.1 * np.arange(1, len(y) + 1))
        run = int(run[-1]) + 1 if len(run) else 0
        while run and not near[len(y) - run]:
            run -= 1
        if run < k:
            continue
        a, b = x[-run:] - x[-run:].mean(), y[-run:]
        with np.errstate(all="ignore"):
            slope = float((a * b).sum() / (a ** 2).sum())
            err = max(s, 1e-3 * top) / float(np.sqrt((a ** 2).sum()))
        if (abs(slope) + 2 * err) * x[-1] < RISE * top + err * x[-1] and err * x[-1] < 0.2 * top:
            out[r], high[r] = ok[len(ok) - run] + 1, top
    on = out < m
    if not on.any():
        return None, np.nan
    level = float(np.median(high[on]))
    same = on & (np.abs(high - level) < 0.04 * level + 4 * s)              # 量程滿了是同一個高度；每一條高度都不一樣的不是
    if same.sum() < max(1, 0.6 * on.sum()):
        return None, np.nan
    return np.where(same, out, m), level


def reach(g, V, noise, start=0):
    """每一條：電流有沒有掃到 Ic → 0 = 有；1 = 到最大電流都還沒有電壓；2 = 只有一點點電壓（先跳的小台階、慢慢抬起來的），主要那一跳還沒到。
    2 的分法：最後的電壓不到別的磁場的 15 %，而且最後那一小段的斜率不到正常態電阻的一半（剛跳起來的那一條，電壓也小、可是很陡）。
    V：扣掉串聯電阻、往外掃、翻成正的。"""
    V = np.asarray(V, float)
    n, m = V.shape
    code = np.zeros(n, int)
    if m - start < 16 or not noise > 0:
        return code
    k, n0, w = max(3, m // 40), max(3, min(int(0.03 * m), 12)), max(8, m // 14)
    end, steep = np.full(n, np.nan), np.full(n, np.nan)
    with np.errstate(all="ignore"):
        base = np.nanmedian(V[:, start:start + n0], axis=1)
        for r in range(n):
            ok = np.flatnonzero(np.isfinite(V[r]))
            if len(ok) >= k:
                end[r] = float(np.median(V[r][ok[-k:]])) - base[r]
                last = ok[-min(w, len(ok)):]
                z = np.convolve(V[r][last], np.ones(3) / 3, "valid")                # 三點平均：一點雜訊不要看成很陡
                steep[r] = float(np.max(z) - np.min(z)) / (g[last[-1]] - g[last[0]])
        none = end < 1.25 * 6 * noise / np.sqrt(k) + 1.5 * noise
        full = end[end > SURE * noise]
        big = float(np.median(full)) if len(full) >= 3 else np.nan
        code[none] = 1
        low = ~none & (end < 0.15 * big)
        code[low & (steep < 0.5 * big / g[-1])] = 2
        near = np.convolve(np.pad((code > 0).astype(float), 3), np.ones(7), "valid") - (code > 0)
        code[low & (code == 0) & (near >= 4)] = 2                          # 前後三個磁場大多都沒掃到、自己的電壓也一樣小：同一種
    code[~np.isfinite(end)] = 0
    return code


def late_start(g):
    """電流不是從 0 開始掃（起點在三格以上、最大電流的 2 % 以上）。"""
    return len(g) >= 24 and g[0] > max(3.0 * float(np.median(np.diff(g))), 0.02 * g[-1])


def begun(g, W, noise, at, slope=False, stop=None):
    """電流不是從 0 開始掃（例如只掃 150 ~ 800 μA）：哪幾條一開始就有電阻 = Ic 比起點還小（或就在起點），看不到（v2.208.0）。
    每一條的零點是用最前面幾點減掉的，以前會寫成「Ic = 起點」：編的樣品 I⁺ + I⁻ 真的 −236 μA，寫 +164，沒有提醒。
    分法：真的在第 at 格跳上去的，前面是平的、後面很陡；一開始就有電阻的，標的那一格前後一樣陡。離起點太近、雜訊又大，分不出來的也算（一樣只知道不會比起點大多少）。
    W：扣掉串聯電阻、往外掃、翻成正的（slope：本身就是 dV/dI）；at：標在第幾格（−1 = 沒有）；stop：橫線（引線的轉變）以下。"""
    n, m = W.shape
    out = np.zeros(n, bool)
    if not late_start(g) or not noise > 0:
        return out
    stop, n0 = m if stop is None else max(min(int(stop), m), 24), max(3, min(int(0.03 * m), 12))

    def steep(r, a, b):
        x, y = g[a:b], W[r, a:b]
        ok = np.isfinite(y)
        if ok.sum() < 4:
            return np.nan, np.inf
        x, y = x[ok] - x[ok].mean(), y[ok]
        return (float(np.median(y)), 1.25 * noise / np.sqrt(len(y))) if slope else (float((x * y).sum() / (x * x).sum()), noise / float(np.sqrt((x * x).sum())))
    for r in range(n):
        k = int(at[r]) if at[r] >= 0 else 12
        if k < 3:
            out[r] = True
        elif k + 9 <= stop:
            (s1, e1), (s2, _e2) = steep(r, 0, k + 1), steep(r, k + 1, min(2 * k + 6, stop))
            s0 = steep(r, 0, k // 2 + 1)[0] if k >= 12 else s1
            out[r] = k <= n0 and e1 > 0.2 * s2 or s1 > 0.4 * s2 and s1 > (2.0 if at[r] >= 0 else 3.0) * e1 and s0 > 0.4 * s2
    return few(out)


# ---------------------------------------------------------------- 平掉的那一筆：換成拿掉那一段的
def _biased(x, y):
    from ..analysis1d._common import pre_order
    return x.unit == "A" and y.unit == "V" and not pre_order(y)


def _sides(I, V):
    """2D（掃描, 電流）→ [(哪一邊, idx[掃描, 第幾格]（往外）, g, W（翻成正的）)…]；一筆正負都掃的有兩邊。"""
    out = []
    for side in (1, -1):
        with np.errstate(invalid="ignore"):
            on = side * I > 0
        if on.mean() < 0.2:
            continue
        o = np.argsort(np.where(on, side * I, np.inf), axis=1, kind="stable")
        n = int(np.median(on.sum(axis=1)))
        idx = o[:, :n]
        with np.errstate(all="ignore"):
            g = np.nanmedian(np.take_along_axis(side * I, idx, 1), axis=0)
        out.append((side, idx, g, np.take_along_axis(side * V, idx, 1)))
    return out


def _beyond(W, s):
    """W（往外掃、翻成正的）：最後面那一段空的（儀器寫「超出量程」）→ 當作一個很大的電壓，才看得到是從哪裡跳上去的。"""
    ok = np.isfinite(W)
    if ok.all() or not ok.any():
        return W
    tail = ~(np.cumsum(ok[:, ::-1], axis=1)[:, ::-1] > 0)
    return np.where(tail & ok.any(axis=1)[:, None], max(1.2 * float(np.max(np.abs(W[ok]))), 100.0 * s), W)


def clip_map(m, over=False):
    """→ dict(z = 平掉之後改成 NaN 的, level = 平在多少 V, sides = {哪一邊: 平掉的磁場比例})；沒有 → None。
    over：這一筆有儀器寫「超出量程」的點（讀檔的時候改成空的）。"""
    if m.mode != "current_bias" or not _biased(m.fast, m.z):
        return None
    I, V = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)
    if I.ndim != 2 or I.shape != V.shape:
        return None
    from .ivkind import _print

    def make():
        z, level, sides = None, [], {}
        for side, idx, g, W in _sides(I, V):
            W = _beyond(W, _noise(W)) if over else W
            cut, top = cut_at(g, W)
            n = len(g)
            if cut is None or np.mean(cut < n) < FEW:
                continue
            z = V.copy() if z is None else z
            np.put_along_axis(z, idx, side * np.where(np.arange(n)[None, :] >= cut[:, None], np.nan, W), 1)
            level.append(top)
            sides[side] = float(np.mean(cut < n))
        return None if z is None else dict(z=z, level=max(level), sides=sides)
    return _kept(("map", over, _print(I, V)), make)


def extended(m):
    """平掉的那一段換成「照 V/I 的斜率一直往上」（v2.206.0）：給一列一列看「裡面是超導、外面是正常態」的找法用；只拿來找邊界，不畫、不算電阻。"""
    I, V, level = np.asarray(m.fast.values, float), np.asarray(m.z.values, float).copy(), getattr(m, "flat", None)
    if not level:
        return V
    for side, idx, g, W in _sides(I, V):
        ok = np.isfinite(W)
        tail = ~(np.cumsum(ok[:, ::-1], axis=1)[:, ::-1] > 0) & ok.any(axis=1)[:, None]
        if tail.any():
            at = g[np.argmax(tail, axis=1) - 1][:, None]                     # 平掉的第一格在多少電流
            np.put_along_axis(V, idx, side * np.where(tail, level * g[None, :] / np.maximum(at, g[1]), W), 1)
    return V


def clip_curve(c, over=False):
    """→ dict(y = 平掉之後改成 NaN 的, level, sides)；沒有 → None。"""
    I, V = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
    if I.ndim != 1 or I.shape != V.shape:
        return None
    from .ivkind import _print
    if c.mode not in ("current_bias", None) or not _biased(c.x, c.y):      # 轉移曲線、R(T)、霍爾…（v2.207.0）
        got = _kept(("stuck", _print(I, V)), lambda: stuck(I, V)) if c.y.unit in WHAT and c.x.unit in ("V", "K", "T") else None
        if got and c.x.unit == "T" and WHAT[c.y.unit] == "電阻" and hall_step(got["level"]):      # 量子霍爾平台本來就是平的
            return None
        return dict(got, what=WHAT[c.y.unit], unit=c.y.unit, axis=c.x.unit) if got else None

    def make():
        ok, level, sides, y = np.isfinite(I) & np.isfinite(V), [], {}, V.copy()
        if ok.sum() < 16:
            return None
        s = _noise(V[ok][None, :])
        for side in (1, -1):
            i = np.flatnonzero(np.isfinite(I) & (side * I > 0))
            i = i[np.argsort(side * I[i], kind="stable")]
            if ok[i].sum() < 16:
                continue
            W = side * V[i][None, :]
            W = _beyond(W, s) if over else W
            cut, top = cut_at(side * I[i], W, s)
            if cut is not None:
                y[i] = side * np.where(np.arange(len(i)) >= cut[0], np.nan, W[0])
                level.append(top)
                sides[side] = 1.0
        return dict(y=y, level=max(level), sides=sides) if level else None
    return _kept(("curve", over, _print(I, V)), make)


def _step(w):
    """量化成一格一格的資料，一格多大；不是 → 0。"""
    d = np.diff(np.unique(w))
    if len(d) < 6 or not d.min() > 1e-7 * np.max(np.abs(w)):
        return 0.0
    k = d / d.min()
    return float(d.min()) if np.mean(np.abs(k - np.round(k)) < 0.05) > 0.95 else 0.0


def stuck(x, y):
    """不是 I–V 的一條（電流對閘極、電阻對溫度、R_xy 對磁場、中性點的峰）停在最大值不動 → dict(y = 那一段改成 NaN, level, sides, at = [(從, 到)…])；沒有 → None（v2.207.0）。
    Tc 以上、臨界磁場以上的電阻本來就是平的，但是雜訊還在；量程滿了是雜訊也一起不見，而且是忽然停住的。所以：停在最大值、連續六點以上，
    (a) 每一點一模一樣；或 (b) 起伏不到別的地方的四分之一。兩種都要「停住之前還在照一樣的速度變大」：轉變到正常態是慢慢變平的。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if x.ndim != 1 or x.shape != y.shape:
        return None
    i = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
    if len(i) < 24:
        return None
    w, out, level, at, sides = y[i], y.copy(), [], [], {}
    big, step = float(np.max(np.abs(w))), _step(w)
    for side in (1, -1):
        q = side * w
        top = float(np.max(q))
        if not top > 0.2 * big:
            continue
        near = q >= top * (1 - 2e-4)
        e = np.flatnonzero(np.diff(np.concatenate([[0], near.astype(int), [0]])))
        runs = [(a, b) for a, b in zip(e[::2], e[1::2]) if b - a >= max(6, 0.01 * len(w))]
        rest = q[q < 0.97 * top]
        if not runs or len(rest) < 12:
            continue
        s, inside = _noise(rest[None, :]), (q > 0.3 * top) & (q < 0.97 * top)
        k = max(3, int(inside.sum()) // 6)
        both = np.flatnonzero(inside[:-k] & inside[k:]) if inside.sum() >= 12 and inside.sum() >= 0.08 * len(q) else []
        usual = float(np.median(np.abs(q[both + k] - q[both]))) if len(both) >= 4 else np.nan        # 停住之前平常每 k 點變多少
        if not s > max(1e-7 * top, 2 * step):                              # 別的地方也沒有雜訊（算出來的、或解析度不夠、一格一格的）：分不出來
            continue
        good = []
        for a, b in runs:
            v = q[a:b]
            steep = [top - q[j] for j in (a - 1 - k, b + k) if 0 <= j < len(q)]
            if any(abs(lv - top) < 1e-3 * top for lv in level):            # 另一邊停在同樣大小的：同一件事
                ok = True
            else:
                ok = bool(steep) and max(steep) > 0.3 * usual and (np.ptp(v) <= 1e-9 * top or _noise(v[None, :]) < 0.25 * s and max(steep) > 5 * float(np.ptp(v)))
            if ok:
                good.append((a, b))
        for a, b in good:
            out[i[a:b]] = np.nan
            at.append(tuple(sorted((float(x[i[a]]), float(x[i[b - 1]])))))
        if good:
            level.append(top)
            sides[side] = float(sum(b - a for a, b in good)) / len(w)
    return dict(y=out, level=max(level), sides=sides, at=sorted(set(at)), stuck=True) if level else None


def stuck_map(m):
    """不是 I–V 的色圖（兩個閘極、閘極 × 磁場、溫度 × 閘極…）量測值停在最大值不動 → dict(level, share = 幾成的點, stuck, what, unit)；沒有 → None（v2.213.0，使用者 2026-12-31「1-10」）。
    整張圖是同一台電表量的，停住的地方每一條掃描都是同一個大小：先挑停在最大值大約四分之一的、和停最久的各五條，用 `stuck` 一條一條看，三條以上都是才算。"""
    x, z = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)
    if m.z.unit not in WHAT or m.fast.unit not in ("V", "K", "T") or z.ndim != 2 or x.shape != z.shape or z.shape[1] < 24 or len(z) < 3 or not np.isfinite(z).any():
        return None
    from .ivkind import _print

    def make():
        a = np.abs(z)
        top = float(np.nanmax(a))
        many = np.sum(a >= top * (1 - 2e-4), axis=1)
        rows = dict.fromkeys(int(k) for how in (np.abs(many - 0.25 * z.shape[1]), -many) for k in np.argsort(how, kind="stable")[:5] if many[k] >= 6)      # 停住之前要有夠長的一段可以比：不能只挑停最久的
        if len(rows) < 3:
            return None
        got = [q["level"] for k in rows for q in [stuck(x[k], z[k])] if q]
        if len(got) < 3 or max(got) - min(got) > 1e-3 * top or WHAT[m.z.unit] == "電阻" and hall_step(top):      # 量子霍爾平台本來就是平的
            return None
        return dict(level=top, share=float(np.mean(a[np.isfinite(a)] >= top * (1 - 2e-4))), stuck=True, what=WHAT[m.z.unit], unit=m.z.unit)
    return _kept(("stuckmap", _print(x, z)), make)


def hall_step(R):
    """這個電阻是不是 h/νe²（ν = 1～10，差不到百分之一）→ ν；不是 → 0。"""
    nu = 25812.807 / abs(R) if R else 0.0
    return int(round(nu)) if 0.5 < nu < 10.5 and abs(nu / round(nu) - 1) < 0.01 else 0


WHAT = {"A": "電流", "V": "電壓", "Ω": "電阻", "Ohm": "電阻", "ohm": "電阻", "S": "電導"}


class Trimmed:
    """平掉之後的點拿掉的同一筆（只有真的平掉的才會用到）。其他的都照原本那一筆。"""

    def __init__(self, it, got):
        self.__dict__.update(_it=it, clipped=got["level"], over=_over(it), hold=got if got.get("stuck") else None)

    def __getattr__(self, name):
        if name.startswith("__") or name == "_it":                         # copy.copy 還沒把內容放回來的時候
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        """算過的東西是照這個記的：和沒有拿掉的那一份分開。"""
        return f"{getattr(self._it, 'proc_key', '')}#clip"

    def sharp(self):
        f = getattr(self._it, "sharp", None)
        q = f() if callable(f) else self._it
        return self if q is self._it else trimmed(q)

    def map2d(self, *a, **k):
        from dataclasses import replace
        m = self._it.map2d(*a, **k)
        got = clip_map(m, self.over)
        if got is not None:
            m = replace(m, z=replace(m.z, values=got["z"].copy()))
            m.flat = got["level"]                                         # 描線照原始的 V 那一種：平掉的那一段電壓很大，不是不知道
        return m

    def curve(self, *a, **k):
        from dataclasses import replace
        c = self._it.curve(*a, **k)
        got = clip_curve(c, self.over)
        return c if got is None else replace(c, y=replace(c.y, values=got["y"].copy()))

    def iv(self):
        c = self.curve()
        return c.x.values, c.y.values


def _over(it):
    """這一筆用的量測值有沒有「超出量程」的點。"""
    ds = getattr(it, "ds", None)
    got = getattr(ds, "over", None) or {}
    return bool(got) and (getattr(it, "measured", None) or next(iter(getattr(ds, "dependents", None) or []), "")) in got


def _flat(it):
    """這一筆平掉了沒有 → clip_map／clip_curve 的結果；沒有、或不是「給電流量電壓」→ None。"""
    try:
        two = getattr(it.info, "is_2d", None) if getattr(it, "info", None) is not None else None
        if two or not hasattr(it, "curve"):
            m = it.map2d()
            return clip_map(m, _over(it)) if m.mode == "current_bias" else stuck_map(m)
        return clip_curve(it.curve(), _over(it))
    except (ValueError, KeyError, AttributeError, IndexError, TypeError):
        return None


def trimmed(it):
    """平掉的那一筆 → 換成拿掉平掉那一段的；沒有平掉（絕大多數）→ 就是原本那一筆。"""
    if isinstance(it, Trimmed):
        return it
    got = _flat(it)
    return it if got is None else Trimmed(it, got)


# ---------------------------------------------------------------- 說
def spans(B, on, unit=1e-3, name="mT", gap=2):
    """連在一起的那幾段磁場 → "−20 ~ −2、3 mT"。"""
    B = np.asarray(B, float)
    o = np.argsort(B, kind="stable")
    i = np.flatnonzero(np.asarray(on, bool)[o])
    if not len(i):
        return ""
    say = lambda x: f"{float(f'{x / unit:.3g}'):g}".replace("-", "−")      # noqa: E731
    got = [(B[o][q[0]], B[o][q[-1]]) for q in np.split(i, np.flatnonzero(np.diff(i) > gap) + 1)]
    return "、".join(say(a) if a == b else f"{say(a)} ~ {say(b)}" for a, b in got[:3]) + (" …" if len(got) > 3 else "") + f" {name}"


def amount(v, unit, digits=3):
    """2.25e-6, "A" → 「2.25 μA」：單位照這個數字自己挑（不會寫成 2.3e+03 nA）。"""
    pick = [(s, p) for s, p in ((1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "μ"), (1e-9, "n"), (1e-12, "p")) if s <= 1 or unit not in ("A", "V")]
    s, p = next(((s, p) for s, p in pick if abs(v) >= 0.9995 * s), pick[-1])
    return f"{float(f'{v / s:.{digits}g}'):g} {p}{unit}".replace("-", "−")


def volts(v):
    a = abs(v)
    return f"{v * 1e3:.3g} mV" if a >= 1e-3 else f"{v * 1e6:.3g} μV"


def _runs(ids, most=8):
    ids = list(dict.fromkeys(str(i) for i in ids))
    return "run " + "、".join(ids[:most]) + (f" …共 {len(ids)} 筆" if len(ids) > most else "")


def held(got, trim=True):
    """stuck 的結果 → 「電流到 0.6 μA 就停住不動（20 ~ 60 V），…」。"""
    if "share" in got:                                                    # 色圖：說圖上多大一片
        return f"{got['what']}到 {amount(got['level'], got['unit'])} 就停住不動（圖上 {100 * got['share']:.2g} % 的點，放大器或電表的量程滿了），那一片不是真的值"
    small = got["axis"] == "T" and max(abs(v) for q in got["at"] for v in q) < 0.5
    ax, au = (1e-3, "mT") if small else (1.0, got["axis"])
    say = lambda v: f"{float(f'{v / ax:.3g}'):g}".replace("-", "−")      # noqa: E731
    where = "、".join(f"{say(a)} ~ {say(b)}" for a, b in got["at"][:3]) + (" …" if len(got["at"]) > 3 else "")
    return f"{got['what']}到 {amount(got['level'], got['unit'])} 就停住不動（{where} {au}，放大器或電表的量程滿了）" + ("，那一段沒有拿來算" if trim else "，不是真的值")


def flat_words(items, trim):
    """平掉的那幾筆 → 一行（樣子一樣的寫在一起）。"""
    same, held_ = {}, {}
    for it in items:
        if isinstance(it, Trimmed) and it.hold:
            held_.setdefault(held(it.hold, trim), []).append(it.run_id)
        elif isinstance(it, Trimmed) and not it.over:                     # 超出量程的在 over_words 說
            same.setdefault(volts(it.clipped), []).append(it.run_id)
    tail = "平掉之後的點沒有拿來算" if trim else "那一段的微分是 0，不是又回到超導"
    return [f"⚠ {_runs(ids)}：{v}。換大一點的量程再量" for v, ids in held_.items()] + [f"⚠ {_runs(ids)}：電壓到 {v} 就不再增加（放大器或電表的量程滿了，或電流源到了電壓上限），{tail}。要看更大的電流：換大一點的量程再量" for v, ids in same.items()]


def over_words(items):
    got = {}
    for it in items:
        for name, n in (getattr(getattr(it, "ds", None), "over", None) or {}).items():
            got.setdefault(name, []).append((it.run_id, n))
    return [f"⚠ {_runs([r for r, _n in q])}：{name} 有 {sum(n for _r, n in q)} 點是儀器寫的「超出量程」（9.9e37）：不是真的電壓，沒有畫。換大一點的量程再量" for name, q in got.items()]


def missed(it, p=None, quick=False):
    """2D 的一筆：哪幾個磁場（閘極）電流沒掃到 Ic → [dict(side, S = 慢軸的值, on = 哪幾列, small = 裡面只看得到一點點電壓的, top = 掃到多少 A, unit = 慢軸單位)…]；都有掃到 → []。
    磁場的照描線的結果（`ic_trace.item_parts`，描過的留著、不會重算；p：用哪一個 Ic）；quick：不描線，只看哪幾列完全沒有電壓。"""
    from . import ridge as RD
    from .ivkind import _print
    try:
        if not getattr(getattr(it, "info", None), "is_2d", None) and hasattr(it, "curve") and not hasattr(it, "map2d"):
            return []
        it = trimmed(it)                                                   # 平掉、超出量程的：那裡的電壓很大，不是沒有
        f = getattr(it, "sharp", None)
        m = (f() if callable(f) else it).map2d()
        if m.mode != "current_bias" or m.fast.unit != "A":
            return []
        if m.slow.unit == "T" and len(m.z.values) >= 5 and not quick:
            return _from_trace(m, p or {}, getattr(it, "run_id", None))
        if not _biased(m.fast, m.z):
            return []
        I, V, S, unit = np.asarray(m.fast.values, float), np.asarray(m.z.values, float), np.nanmedian(np.asarray(m.slow.values, float), axis=1), m.slow.unit
        if I.ndim != 2 or I.shape != V.shape or len(I) < 5:
            return []
    except (ValueError, KeyError, AttributeError, IndexError, TypeError):
        return []

    def make():
        out = []
        for side, _idx, g, W in _sides(I, V):
            s = RD.noise_of(W)
            if not s > 0 or len(g) < 16:
                continue
            on = few(reach(g, W - RD.base_slope(g, W, s) * g, s) == 1)       # 閘極：電阻本來就會差很多倍，只看完全沒有電壓的
            if on.any() and not on.all():
                out.append(dict(side=side, S=S, on=on, small=np.zeros(len(on), bool), top=float(g[-1]), unit=unit))
        return out
    return _kept(("missed", unit, _print(I, V)), make)


def few(on):
    """佔不到百分之二的不算。"""
    return on if on.sum() >= max(1, 0.02 * len(on)) else np.zeros(len(on), bool)


_TRACE = ("tr_lo", "tr_hi", "tr_static", "tr_keep", "tr_k", "tr_on", "tr_use", "tr_fix", "tr_exclude", "tr_i0", "tr_fill")      # 描線的設定裡，會影響「有沒有掃到」的（其他的改了不用重看）


def _from_trace(m, p, run):
    from ..analysis2d.ic_trace import item_parts
    from .ivkind import _print
    from .measurement import si_scale
    mine, S = {k: p[k] for k in _TRACE if k in p}, np.asarray(m.slow.values, float)

    def make():
        B, out = np.nanmedian(S, axis=1), []
        for q in item_parts(m, mine, si_scale(m.fast.values, "A", name=m.fast.name)[0] or 1.0, run):
            if q["beyond"].any() and not (q["beyond"].all() and q["Rs"] * q["g"][-1] > 20 * q["noise"]):      # 每個磁場都是一條直線、又有電阻：就是一般的電阻，不是沒掃到
                on, small = np.zeros(len(B), bool), np.zeros(len(B), bool)
                on[q["idx"]], small[q["idx"]] = q["beyond"], q["beyond"] & (q["short"] == 2)
                out.append(dict(side=q["side"], S=B, on=on, small=small, top=float(q["g"][-1]), unit="T"))
            if q["late"].any():                                             # 電流不是從 0 開始掃、Ic 比起點還小（low；v2.208.0）
                on = np.zeros(len(B), bool)
                on[q["idx"]] = q["late"] & ~np.isfinite(np.asarray(q["v"], float))
                out.append(dict(side=q["side"], S=B, on=on, small=np.zeros(len(B), bool), top=float(q["g"][0]), unit="T", low=True))
        return out
    return _kept(("trace", run, _print(np.asarray(m.fast.values, float), np.asarray(m.z.values, float), S), tuple(sorted((k, str(v)) for k, v in mine.items()))), make)      # 同一頁要看好幾次（每一張圖的箭頭、文字）


def _open(q, filled):
    """沒掃到的磁場，扣掉已經用另一筆補上的那一段 filled = (從, 到)（v2.225.0）。"""
    on = np.asarray(q["on"], bool)
    return on if not filled else on & ~((np.asarray(q["S"], float) >= filled[0]) & (np.asarray(q["S"], float) <= filled[1]))


def past(it, p, side, S, filled=None):
    """S（慢軸的值，SI、沒有平移過）裡面哪幾個磁場、這一邊的電流沒掃到 Ic → bool 陣列；畫線時不能接過去（gapless，v2.216.0）。看不出來 → 全部 False。"""
    S = np.asarray(S, float)
    out, step = np.zeros(len(S), bool), np.diff(np.unique(S[np.isfinite(S)]))
    for q in missed(it, p) if len(step) else ():
        at = np.asarray(q["S"], float)[_open(q, filled)]
        if q["side"] == side and len(at):
            with np.errstate(invalid="ignore"):
                out |= np.nanmin(np.abs(S[:, None] - at[None, :]), axis=1) <= 0.3 * float(np.median(step))
    return out


def arrows(ax, it, p, sx, sy, color, signed=False, origin=0.0, label=True, filled=None):
    """沒掃到 Ic 的磁場：在掃到的最大電流畫往上的小箭頭（真正的 Ic 在上面）；開始掃的電流就比 Ic 大的：在起點畫往下的（真正的在下面，v2.208.0）。
    color：{1: 正電流的顏色, -1: 負電流的}；signed：負電流畫在 0 的下面。→ 畫到多高（畫面上的單位；沒有 = 0）。"""
    top, named = 0.0, set()
    for q in missed(it, p):
        on, low = _open(q, filled), bool(q.get("low"))
        if color.get(q["side"]) is None or not on.any():
            continue
        s = q["side"] if signed else 1
        ax.plot((q["S"][on] - origin) / sx, np.full(int(on.sum()), s * q["top"] / sy), "^" if (s > 0) != low else "v", ms=3.6, mfc="none", mec=color[q["side"]], mew=0.8, ls="none", gid="nohover",
                label=("電流從這裡開始掃（真正的更小）" if low else "電流沒掃到 Ic（真正的更大）") if label and low not in named else "_nolegend_")
        named.add(low)
        top = max(top, q["top"] / sy)
    return top


_MOST = re.compile(r"最大|差最多|η|ΔI|I⁺ ?\+ ?I⁻|J_c|β_c|R_N|Ic·")             # 沒掃到的時候會不對的那幾張結果卡
LOW = re.compile(r"差最多|η|I⁺ ?\+ ?I⁻")                                     # 開始掃的電流就比 Ic 大的：最大的 Ic 沒有錯，錯的是差多少（v2.208.0）
PEAK = re.compile(r"最大|差最多|η|ΔI|I⁺ ?\+ ?I⁻")                               # 1D 有幾個溫度沒掃到：只有「最大的」會不對，其他每一筆自己的（R_N…）照舊


def reach_words(items, p, filled=None):
    """哪幾筆、哪一段磁場電流沒掃到 Ic → 一行（沒有 → []）。filled：{(run, 哪一邊): (從, 到)}，那一段已經用補掃的換掉了（v2.225.0）。"""
    from ..analysis2d._common import fmt_current
    said, step, gate = [], False, False
    for it in items:
        for q in missed(it, p):
            on, field = _open(q, (filled or {}).get((int(it.run_id), q["side"]))), q["unit"] == "T"
            if q.get("low") or not on.any():
                continue
            gate |= not field
            step |= bool(q["small"].any())
            said.append(f"run {it.run_id}（{'I⁺' if q['side'] > 0 else 'I⁻'}，掃到 {fmt_current(q['top'])}）{spans(q['S'], on) if field else spans(q['S'], on, 1.0, q['unit'])}")
    if not said:
        return []
    who = dict.fromkeys(w.split("run ")[1].split("（")[0] for w in said)
    return [brief(f"⚠ 電流沒掃到 Ic 的{'閘極電壓' if gate else '磁場'}：" + "；".join(said[:6]) + (f" …共 {len(said)} 筆" if len(said) > 6 else "") + "。那裡真正的 Ic 比掃到的電流大，沒有給點"
            + ("（有些磁場看得到一點點電壓，主要那一跳還沒到）" if step else "") + "，所以最大的 Ic、I⁺ 和 I⁻ 差多少都不準：電流掃大一點再量",
                  f"run {'、'.join(list(who)[:6])}{' …' if len(who) > 6 else ''} 有些{'閘極電壓' if gate else '磁場'}電流沒掃到 Ic")]


def late_words(items, p):
    """哪幾筆不是從 0 開始掃、哪一段磁場的 Ic 比起點還小 → 一行（沒有 → []；v2.208.0）。"""
    from ..analysis2d._common import fmt_current
    got = [(it, q) for it in items for q in missed(it, p) if q.get("low") and q["on"].any()]
    if not got:
        return []
    said, who = [f"run {it.run_id}（{'I⁺' if q['side'] > 0 else 'I⁻'}，從 {fmt_current(q['top'])} 開始）{spans(q['S'], q['on'])}" for it, q in got], dict.fromkeys(str(it.run_id) for it, _q in got)
    return [brief("⚠ 電流不是從 0 開始掃，這些磁場一開始就有電阻，Ic 比起點還小（或就在起點）：" + "；".join(said[:6]) + (f" …共 {len(said)} 筆" if len(said) > 6 else "")
                  + "。看不到、沒有給點，所以 I⁺ 和 I⁻ 差最多多少、η 最大多少都不準：那一段磁場從 0 開始掃再量",
                  f"run {'、'.join(list(who)[:6])}{' …' if len(who) > 6 else ''} 有些磁場的 Ic 比開始掃的電流還小")]


def tell(res, lines, why="", cards=None):
    """寫進結果：接在最前面（空行以下會收起來）；why：這幾張結果卡（預設：最大值、差多少）標 ⚠ 的理由。"""
    from .registry import Result
    if not isinstance(res, Result) or not lines:
        return res
    old = str(res.text or "")
    lines = [w for w in lines if w not in old]
    res.text = "\n".join([*lines, old]).strip() if lines else old
    if why:
        for name, _text in res.cards or ():
            if (cards or _MOST).search(str(name)):
                res.doubt.setdefault(name, why)
    return res


def health(ds):
    """清單的「△」（core/health）：超出量程、平掉、電流沒掃到 Ic；給電流量電壓以外的，最大值有一段一模一樣的也算平掉。"""
    from types import SimpleNamespace
    from ..analysis2d._common import fmt_current
    if getattr(ds, "info", None) is None:
        return []
    it = SimpleNamespace(ds=ds, info=ds.info, run_id=ds.run_id, measured=None, map2d=ds.map2d, curve=ds.curve)
    out = [f"{name}：{n} 點是儀器寫的「超出量程」（9.9e37），當作沒有量到" for name, n in (getattr(ds, "over", None) or {}).items()]
    got = _flat(it)
    if got is not None and got.get("stuck"):
        out.append(f"{held(got, None)}：換大一點的量程再量".replace("，不是真的值", ""))
    elif got is not None and not _over(it):
        out.append(f"電壓到 {volts(got['level'])} 就不再增加（放大器、電表的量程滿了，或電流源到了電壓上限）：換大一點的量程再量")
    elif got is None:
        for name in list(getattr(ds, "dependents", None) or [])[:1]:
            y = np.abs(np.asarray(ds.data.get(name, []), float))
            y = y[np.isfinite(y)]
            if y.size < 50:
                continue
            e = np.flatnonzero(np.diff(np.concatenate([[0], (y == y.max()).astype(int), [0]])))
            n = int((e[1::2] - e[::2]).max())                          # 連續幾點停在同一個最大值（數位化的雜訊也會重複，可是不會連在一起）
            if max(6, 0.01 * y.size) <= n < 0.5 * y.size and y.max() > 20 * float(np.median(np.abs(np.diff(y)))):
                out.append(f"{name}：連續 {n} 點停在同一個最大值，可能是量程滿了、或到了電流（電壓）上限")
    if getattr(ds.info, "is_2d", False):
        for q in missed(it, quick=True):                                      # （quick 只看完全沒有電壓的，沒有 low）
            out.append(f"有 {int(q['on'].sum())} / {len(q['on'])} 個{'磁場' if q['unit'] == 'T' else '閘極電壓'}電流掃到 {fmt_current(q['top'])} 還沒有電壓（{'I⁺' if q['side'] > 0 else 'I⁻'}）：Ic 比掃到的大")
    return out


def gate(func, trim=False, twins=False):
    """每一個功能都包這一層：平掉的那幾筆換成拿掉那一段的（trim），結果寫出來。twins：磁場在同一張裡來回掃的，往上、往下當兩張（v2.213.0）。"""
    @functools.wraps(func)
    def run(fig, items, p):
        from . import evenout, legs, onescan
        from .order_t import with_fix
        items, sofar = onescan.level(items) if trim else (items, [])       # 同一次量測還沒量完的：只看量完的磁場、量完的那幾趟（v2.224.0）
        got = [trimmed(it) for it in items]
        use = [w for it in got for w in (legs.both(evenout.grained(it)) if twins else [legs.outward(evenout.grained(it))])] if trim else items      # 每一條來回掃的只用往外掃的那一半（v2.208.0）
        res = with_fix(func(fig, use, p), infos=[i for i in (getattr(it, "info", None) for it in items) if i is not None])
        if sofar:
            res.text = "\n".join([*sofar, str(res.text or "")])
        if trim and "tr_use" in p:
            _lockin(res, use, p)
        return tell(res, flat_words(got, trim) + over_words(items) + evenout.words(items) + (legs.words(use) if trim else legs.fixed_words(legs.was_fixed(items), brief=True)))
    return run


def _lockin(res, items, p):
    """選的是 lock-in、先跳的那一小步要看直流電壓才有 → 說出來、給按鈕、結果卡標 ⚠（v2.219.0）。"""
    from .registry import Result
    from ..analysis2d import _small as SM
    got = SM.behind_lockin(items, p) if isinstance(res, Result) else None
    if got:
        line, button = SM.lockin_words(got)
        tell(res, [line], "lock-in 看不到先跳的那一小步（見下面的說明），這裡都是主要那一跳")
        res.actions = [button, *(res.actions or [])]


def gate_fn(fn):
    """背景計算、每一筆的預設值：和畫圖用同一份（平掉的拿掉）。"""
    @functools.wraps(fn)
    def run(items, *a, **k):
        from . import evenout, legs, onescan
        use = [legs.outward(evenout.grained(trimmed(it))) for it in onescan.level(items)[0]]
        out = fn(use, *a, **k)
        if a and isinstance(a[0], dict) and "tr_use" in a[0] and len(a) > 1:       # 背景先看好（畫圖的時候直接拿）
            from ..analysis2d._small import behind_lockin
            behind_lockin(use, a[0])
        return out
    return run
