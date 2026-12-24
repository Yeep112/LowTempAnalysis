"""圖上的數據 → 表格（v2.140.0）：任何分析畫出來的曲線、色圖都能複製到 Excel／Origin 或存 CSV。

以前「⇩ CSV」只有分析自己有交出來的表：上下對照、疊圖、上下掃比較、所有色圖都是「沒有可匯出的數據」，FFT 只有峰的位置。
這裡直接讀圖：看到什麼就給什麼（藏起來的線、收起來的子圖不算），單位和圖上的軸一樣。

  · 曲線：每一筆一欄；橫軸都一樣 → 共用第一欄，不一樣（掃的範圍不同）→ 每一筆自己的 X、Y 兩欄（Origin 可以直接畫）
  · 色圖：第一列是橫軸、第一欄是縱軸的矩陣；斜的網格（n–D）→ X、Y、Z 三欄
"""
from __future__ import annotations

import numpy as np

from .measurement import plain

MIN_POINTS = 2


def _text(s):
    return plain(str(s or "")).replace("\n", " ").strip()


def _is_mark(ln, ax):
    """參考線（axhline / axvline）、選取的記號、只在畫面上的東西：不是數據。"""
    if not ln.get_visible() or ln.get_gid() in ("nohover", "lta_live"):
        return True
    if any(getattr(ln, k, None) for k in ("lta_spike_mark", "lta_split", "lta_split_label")) or getattr(ln, "lta_drag", None) is not None:
        return True
    try:
        return ln.get_transform() != ax.transData
    except Exception:
        return True


def _lines(ax):
    """[(名稱, x, y)]；抽點顯示的線給全部的點。"""
    out = []
    for ln in ax.get_lines():
        if _is_mark(ln, ax):
            continue
        x, y = getattr(ln, "lta_full", None) or (ln.get_xdata(orig=True), ln.get_ydata(orig=True))
        try:
            x, y = np.asarray(x, float).ravel(), np.asarray(y, float).ravel()
        except (TypeError, ValueError):
            continue
        if x.size != y.size or np.isfinite(x * y).sum() < MIN_POINTS:
            continue
        lab = _text(ln.get_label())
        out.append(["" if lab.startswith("_") else lab, x, y])
    return out


def _same_x(ls):
    x0 = ls[0][1]
    span = float(np.nanmax(x0) - np.nanmin(x0)) or 1.0
    return all(x.size == x0.size and np.allclose(x, x0, rtol=0, atol=1e-9 * span, equal_nan=True) for x in (row[1] for row in ls[1:]))


def _line_table(ax):
    ls = _lines(ax)
    if not ls:
        return None
    xl = ax.get_xlabel()
    if not xl:                                              # 上下共用橫軸：名稱只寫在下面那張
        try:
            sib = list(ax.get_shared_x_axes().get_siblings(ax)) + list(ax._twinned_axes.get_siblings(ax))
            xl = next((a.get_xlabel() for a in sib if a.get_xlabel()), "")
        except Exception:
            xl = ""
    xl, yl = _text(xl) or "x", _text(ax.get_ylabel()) or "y"
    seen = {}
    for k, row in enumerate(ls):                            # 去程、回程、擬合線沒有自己的圖例名稱：跟著前一條，加編號
        name = row[0] or (ls[k - 1][3] if k else "")
        n = seen[name] = seen.get(name, 0) + 1
        row.append(name)
        row[0] = (f"{name}" if name else "曲線") + (f" #{n}" if n > 1 else "")
    many = len(ls) > 1
    if many and _same_x(ls):
        header = [xl] + [f"{n} | {yl}" for n, _x, _y, _b in ls]
        cols = [ls[0][1]] + [y for _n, _x, y, _b in ls]
    else:
        header, cols = [], []
        for n, x, y, _b in ls:
            header += [f"{n} | {xl}" if many else xl, f"{n} | {yl}" if many else yl]
            cols += [x, y]
    return dict(name=_text(ax.get_title()) or yl, kind="lines", header=header, cols=cols, n=len(ls))


def _map_table(ax):
    art = next((c for c in list(ax.images) + list(ax.collections) if getattr(c, "lta_grid", None) is not None and c.get_visible()), None)
    if art is None:
        return None
    X, Y, Z = (np.asarray(v, float) for v in art.lta_grid[:3])
    zl = _text(art.lta_grid[3] if len(art.lta_grid) > 3 else "") or "z"
    xl, yl = _text(ax.get_xlabel()) or "x", _text(ax.get_ylabel()) or "y"
    if X.ndim == 2:
        return dict(name=zl, kind="map", header=[xl, yl, zl], cols=[X.ravel(), Y.ravel(), Z.ravel()], n=Z.size)
    if Z.shape != (X.size, Y.size):
        return None
    return dict(name=zl, kind="map", header=[f"{zl}：直 {yl}、橫 {xl}"] + [_num(v) for v in X],
                cols=[Y] + [Z[i] for i in range(X.size)], n=Z.size)


def _num(v):
    return "" if v is None or not np.isfinite(v) else f"{v:.10g}"


def tables(fig):
    """看得到的每一張子圖一個表：[dict(name, kind, header, cols, n)]。沒有數據 → []。"""
    cbars = set()
    for ax in fig.axes:
        for c in list(ax.collections) + list(ax.images):
            cb = getattr(c, "colorbar", None)
            if cb is not None:
                cbars.add(id(cb.ax))
    out = []
    for ax in fig.axes:
        if not ax.get_visible() or id(ax) in cbars or getattr(ax, "lta_inset", False) or getattr(ax, "name", "") == "3d":
            continue
        for t in (_map_table(ax), _line_table(ax)):
            if t is not None:
                out.append(t)
    return out


def to_rows(tabs, prefix=""):
    """好幾張表左右並排成一張（中間空一欄）：(header, rows)，全部是文字。prefix：欄名前面加的字（例如「原始」）。"""
    header, cols = [], []
    for t in tabs:
        if header:
            header.append("")
            cols.append([])
        header += [f"{prefix}{h}" if prefix and k == 0 or prefix and t["kind"] == "lines" else h for k, h in enumerate(t["header"])]
        cols += [[_num(v) for v in c] for c in t["cols"]]
    n = max((len(c) for c in cols), default=0)
    return header, [[c[i] if i < len(c) else "" for c in cols] for i in range(n)]


def beside(a, b):
    """兩張 (header, rows) 左右並排，中間空一欄。"""
    (ha, ra), (hb, rb) = a, b
    n = max(len(ra), len(rb))
    ea, eb = [""] * len(ha), [""] * len(hb)
    return ha + [""] + hb, [(ra[i] if i < len(ra) else ea) + [""] + (rb[i] if i < len(rb) else eb) for i in range(n)]


def as_tsv(header, rows):
    """Tab 分隔：直接貼進 Excel、Origin、Google 試算表。"""
    clean = lambda v: str(v).replace("\t", " ").replace("\n", " ")                # noqa: E731
    return "\n".join("\t".join(clean(v) for v in r) for r in [header] + rows)


def describe(tabs):
    """「8 條線 × 1001 點」這種一句話。"""
    ln = sum(t["n"] for t in tabs if t["kind"] == "lines")
    mp = sum(1 for t in tabs if t["kind"] == "map")
    out = ([f"{ln} 條線"] if ln else []) + ([f"{mp} 張色圖"] if mp else [])
    return "、".join(out)
