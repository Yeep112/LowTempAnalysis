"""+I、−I 兩張（好幾趟的先平均）拼成一張 |V| 的色圖，疊上描出來的 Ic（v2.225.0，使用者 2027-01-01「軟體要能分析這種平均後的數據」）。

掃場 notebook 量完畫的那張就是這樣：對數的顏色，接面的小電壓、更上面的大跳都看得到。JDE 那一頁按「加畫」才畫。
電流點每個磁場不一樣的（只細量 Ic 附近）也可以：換到同一組電流；這裡用的是沒有加雜訊的那一份（core/evenout.plain）。
"""
from __future__ import annotations

import numpy as np

from ..core import evenout as EO

MOST = 700      # 電流最多幾格：再細螢幕上也看不出來


def volts(items, side, g, B):
    """同一邊電流的幾張 → |V|（磁場 × 電流 g），先各自扣掉零電流的電壓、再平均。沒有量到的地方 = NaN。"""
    got = []
    for it in items:
        m = EO.plain(it.map2d())
        b, I, V = np.nanmedian(np.asarray(m.slow.values, float), axis=1), side * np.asarray(m.fast.values, float), side * np.asarray(m.z.values, float)
        rows = np.full((len(b), len(g)), np.nan)
        for r in range(len(b)):
            k = np.flatnonzero((I[r] >= -1e-15) & np.isfinite(V[r]))
            if len(k) < 5:
                continue
            k = k[np.argsort(I[r][k], kind="stable")]
            rows[r] = np.interp(g, I[r][k], V[r][k] - np.median(V[r][k][:3]), left=np.nan, right=np.nan)
        near = np.abs(B[:, None] - b[None, :])
        j = near.argmin(axis=1)
        cell = float(np.median(np.abs(np.diff(np.sort(b))))) if len(b) > 1 else np.inf
        got.append(np.where((near[np.arange(len(B)), j] <= 0.6 * cell)[:, None], rows[j], np.nan))
    Y = np.array(got)
    n = np.isfinite(Y).sum(axis=0)
    return np.abs(np.where(n > 0, np.nansum(Y, axis=0) / np.maximum(n, 1), np.nan))


def ready(a, b):
    """正、負兩條都是電流 → 電壓的圖，才畫得出來。"""
    from . import _average as AV
    return all(m["it"].map2d().z.unit == "V" for q in (a, b) for m in AV.members(q))


def draw(ax, plus, minus, lines, ss, fs, unit, cmap="magma"):
    """plus、minus：正、負電流的幾張（Run）；lines：[(磁場, 有正負號的 Ic)…]。→ 色階條；畫不出來（不是電壓、沒有訊號）→ None。"""
    from matplotlib.colors import LogNorm
    from ..core.measurement import Map2D
    maps = [it.map2d() for it in (*plus, *minus)]
    if not all(isinstance(m, Map2D) and m.z.unit == "V" for m in maps):
        return None
    tops = {s: max(float(np.nanmax(np.abs(m.fast.values))) for m in (it.map2d() for it in its)) for s, its in ((1, plus), (-1, minus))}
    steps = [d[d > 0] for m in maps for d in [np.abs(np.diff(np.asarray(m.fast.values, float), axis=1))]]
    fine = min(float(np.median(d)) for d in steps if len(d))
    B = np.unique(np.nanmedian(np.asarray(maps[0].slow.values, float), axis=1))
    g, Z = [], []
    for s, its in ((-1, minus), (1, plus)):
        x = np.linspace(0, tops[s], int(np.clip(round(tops[s] / fine), 40, MOST)) + 1)
        z = volts(its, s, x, B)
        g, Z = g + [s * x[::s]], Z + [z[:, ::s]]
    g, Z = np.concatenate([g[0][:-1], g[1]]), np.concatenate([Z[0][:, :-1], Z[1]], axis=1)
    ok = np.isfinite(Z)
    if not ok.any() or not np.nanmax(Z) > 0:
        return None
    top, low = float(np.percentile(Z[ok], 99.5)), float(np.percentile(Z[ok], 10))
    k, name = next((a, u) for a, u in ((1.0, "V"), (1e3, "mV"), (1e6, "μV"), (1e9, "nV")) if top * a >= 1 or u == "nV")
    norm = LogNorm(vmin=float(np.clip(low, top / 3e3, top / 30)) * k, vmax=top * k)
    pc = ax.pcolormesh(B / ss, g / fs, np.maximum(Z.T * k, norm.vmin), shading="nearest", cmap=cmap, norm=norm, rasterized=True)
    bar = ax.figure.colorbar(pc, ax=ax, label=f"|V| ({name})")
    for b, y in lines:
        ax.plot(b / ss, y / fs, ".", ms=3, color="#5ec8e5", gid="nohover")
    ax.set_ylabel(f"I ({unit})")
    return bar
