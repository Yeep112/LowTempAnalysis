"""可以互動的 HTML 圖（v2.77.0，使用者 2026-12-18，學 arbok-inspector 的 Plotly 圖；v2.200.0 重寫）。

matplotlib 的圖 → 一個 .html 檔，不用網路、不用裝套件。打開先看到的就是軟體畫的那張圖（整張存成圖片放在裡面：
誤差棒、色帶、3D、表格、註解、數學符號都和軟體一樣，不能跑程式的瀏覽器、郵件預覽也看得到）；
滑鼠移上去看數值、滾輪或框選放大的時候，才用檔案裡的資料在 canvas 上重畫那一格（線、點、誤差棒、色帶、色圖、註解）。
點圖例開關某條線、每張子圖一個「⬇ 下載 CSV」（v2.78.0）。簡報籃的 HTML 簡報用同一份（mount）。

以前（v2.77–v2.199）是用資料重畫整張，沒放進去的就不見了：誤差棒、色帶、垂直線的位置、右邊的軸、數學符號、3D。
"""
from __future__ import annotations

import base64
import html
import io
import json
import math
from contextlib import contextmanager

import numpy as np

MAX_LINE = 20000          # 每條線最多幾點（太多時平均抽樣；縮放時夠看，下載的 CSV 也是這些點）
MAX_ALL = 400000          # 整張圖的線加起來最多幾點：幾十筆很密的一起疊，檔案才不會大到打不開
MAX_MAP = 360             # 色圖最多幾 × 幾格
MAX_SEG = 6000            # 誤差棒、短線最多幾段（再多就不放，放大時不畫）
PIC_W = 1700              # 圖片大約多寬（像素）


def _num(a):
    out = []
    for x in np.asarray(a, float).ravel():
        out.append(None if not math.isfinite(x) else float(f"{x:.7g}"))
    return out


def _r(v, n=5):
    return round(float(v), n)


def _thin(x, y, most=MAX_LINE):
    x, y = np.asarray(x, float), np.asarray(y, float)
    if x.size > most:
        idx = np.linspace(0, x.size - 1, most).astype(int)
        x, y = x[idx], y[idx]
    return x, y


def _color(c, alpha=None):
    """顏色 → "#rrggbb"，半透明的 → "rgba(…)"；沒有顏色 → ""。"""
    from matplotlib.colors import to_hex, to_rgba
    try:
        if c is None or (isinstance(c, str) and c == "none"):
            return ""
        r, g, b, a = to_rgba(c)
    except (ValueError, TypeError):
        return "#333333"
    a = a if alpha is None else float(alpha)
    if a <= 0:
        return ""
    return to_hex((r, g, b)) if a >= 0.995 else f"rgba({round(r * 255)},{round(g * 255)},{round(b * 255)},{a:.3g})"


def _lut(cmap):
    from matplotlib import colormaps
    from matplotlib.colors import to_hex
    cm = colormaps[cmap] if isinstance(cmap, str) else cmap
    return [to_hex(cm(k / 255), keep_alpha=False) for k in range(256)]


def _norm(mappable):
    """顏色怎麼對到數值：線性、log，其他的（中間是白色的紅藍、SymLog…）給 257 個分界。"""
    n = mappable.norm
    vmin, vmax = n.vmin, n.vmax
    out = dict(vmin=None if vmin is None else float(vmin), vmax=None if vmax is None else float(vmax), kind="linear")
    kind = type(n).__name__
    if kind == "LogNorm":
        out["kind"] = "log"
    elif kind != "Normalize" and None not in (vmin, vmax):
        try:
            cut = np.asarray(n.inverse(np.linspace(0, 1, 257)), float)
            if np.isfinite(cut).all() and np.all(np.diff(cut) >= 0):
                out.update(kind="table", cut=_num(cut))
        except (ValueError, TypeError, NotImplementedError, AttributeError):
            pass
    return out


def _plain(text):
    """圖上的字 → 網頁上的字（$…$ 換成一般的字）。"""
    from .mathsafe import as_signs
    from .measurement import plain
    s = as_signs(str(text or "")).replace("\\$", "\uff04")          # 寫成 \$ 的是真的錢字號
    return (plain(s) if s.count("$") >= 2 else s).replace("\uff04", "$").strip()


# ---------------------------------------------------------------- 一個子圖裡的東西
class _Frame:
    """這個子圖的座標：任何東西 → 資料座標；跟著子圖走的那個方向（垂直線的高、貼在角落的字）→ 0–1 的位置。"""

    def __init__(self, ax):
        self.ax = ax
        self.data = ax.transData
        self.back = ax.transData.inverted()
        self.frac = ax.transAxes.inverted()

    def of(self, t, pts):
        """(x, y, x 是不是資料座標, y 是不是)。"""
        pts = np.asarray(pts, float).reshape(-1, 2)
        if t == self.data:
            return pts[:, 0], pts[:, 1], True, True
        try:
            dx, dy = t.contains_branch_seperately(self.data)
        except (AttributeError, TypeError):
            dx = dy = False
        with np.errstate(all="ignore"):
            px = t.transform(pts)
            d, f = self.back.transform(px), self.frac.transform(px)
        return (d if dx else f)[:, 0], (d if dy else f)[:, 1], bool(dx), bool(dy)


_MARK = {"o": "o", ".": "o", ",": "o", "s": "s", "D": "D", "d": "D", "^": "^", "v": "v", "<": "<", ">": ">", "x": "x", "X": "x", "+": "+", "P": "+", "*": "*",
         "|": "|", "_": "_", 2: "^", 3: "v"}
_DASH = {"-": [], "solid": [], "--": [6, 4], "dashed": [6, 4], ":": [2, 3], "dotted": [2, 3], "-.": [6, 3, 2, 3], "dashdot": [6, 3, 2, 3]}


def _line(ln, F, pt, most=MAX_LINE):
    x, y, dx, dy = F.of(ln.get_transform(), np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
    x, y = _thin(x, y, most)
    if x.size == 0:
        return None
    a = ln.get_alpha()
    ls, mk = ln.get_linestyle(), ln.get_marker()
    lab = str(ln.get_label() or "")
    out = dict(x=_num(x), y=_num(y), color=_color(ln.get_color(), a) or "#333333", lw=_r((ln.get_linewidth() or 1) * pt, 3), label="" if lab.startswith("_") else _plain(lab),
               dash=_DASH.get(ls, []), line=ls not in ("None", "", " ", "none"))
    if mk not in (None, "None", "", " ", "none"):
        out.update(mk=_MARK.get(mk, "o") if isinstance(mk, (str, int)) else "o", ms=_r((ln.get_markersize() or 3) * pt * (0.5 if mk in (".", ",") else 1), 3),
                   face=_color(ln.get_markerfacecolor(), a), edge=_color(ln.get_markeredgecolor(), a), ew=_r((ln.get_markeredgewidth() or 0) * pt, 3))
        every = ln.get_markevery()
        if every is not None and len(x) == len(ln.get_xdata()):   # 每隔幾點才畫一個記號
            k = np.arange(len(x))
            try:
                k = k[every[0]::every[1]] if isinstance(every, tuple) and len(every) == 2 and all(isinstance(q, (int, np.integer)) for q in every) else \
                    k[::int(every)] if isinstance(every, (int, np.integer)) else k[every]
                out["at"] = [int(q) for q in k]
            except (TypeError, ValueError, IndexError):        # 照畫面上的距離隔開的（小數）：全部都畫
                pass
    if not dx:
        out["ax"] = 1                                          # x 是子圖裡的位置（水平線）
    if not dy:
        out["ay"] = 1
    st = str(ln.get_drawstyle())
    if st.startswith("steps"):
        out["step"] = {"steps-mid": "mid", "steps-post": "post"}.get(st, "pre")
    if ln.get_gid() == "nohover" or not (dx and dy):
        out["quiet"] = 1                                       # 滑鼠移上去不讀它的數值
    return out


def _paths(c):
    """collection 的每一塊 → (點, 有沒有封起來)。"""
    for p in c.get_paths():
        for poly in p.to_polygons(closed_only=False):
            if len(poly) >= 2:
                yield np.asarray(poly, float)


def _shapes(c, F, pt):
    """誤差棒、色帶、等高線、長方形…：[(框線, 底色, 線寬, x, y)]。"""
    from matplotlib.collections import LineCollection
    out = []
    a = c.get_alpha() if not isinstance(c.get_alpha(), np.ndarray) else None
    ec, fc, lw = c.get_edgecolors(), c.get_facecolors(), np.atleast_1d(c.get_linewidths())
    seg = isinstance(c, LineCollection)
    for k, poly in enumerate(_paths(c)):
        if k >= MAX_SEG:
            break
        x, y, dx, dy = F.of(c.get_transform(), poly)
        out.append(dict(x=_num(x), y=_num(y), edge=_color(ec[k % len(ec)], a) if len(ec) else "", fill="" if seg or not len(fc) else _color(fc[k % len(fc)], a),
                        lw=_r(float(lw[k % len(lw)] if len(lw) else 1) * pt, 3), **({} if dx else {"ax": 1}), **({} if dy else {"ay": 1})))
    return out


def _patch(p, F, pt):
    out = []
    for poly in p.get_path().to_polygons(p.get_patch_transform(), closed_only=False):
        if len(poly) < 2:
            continue
        x, y, dx, dy = F.of(p.get_data_transform(), poly)
        out.append(dict(x=_num(x), y=_num(y), edge=_color(p.get_edgecolor()), fill=_color(p.get_facecolor()) if p.get_fill() else "", lw=_r((p.get_linewidth() or 0) * pt, 3),
                        **({} if dx else {"ax": 1}), **({} if dy else {"ay": 1})))
    return out


def _kin(ax):
    """誤差棒那一組：{線、帽、棒: (編號, 名稱, 是不是帽)}。"""
    out = {}
    for k, c in enumerate(ax.containers):
        if type(c).__name__ == "ErrorbarContainer":
            lab = str(c.get_label() or "")
            data, caps, sticks = c.lines
            for a, cap in [(data, False)] + [(q, True) for q in tuple(caps) + tuple(sticks)]:
                if a is not None:
                    out[a] = (1000 + k, "" if lab.startswith("_") else _plain(lab), cap)
    return out


def _even(edges):
    d = np.diff(edges)
    return bool(d.size) and float(np.ptp(d)) <= 0.01 * abs(float(np.mean(d)))


def _regular(xs, ys, Z):
    """斜的、歪的網格 → 換成一樣大的格子（最近的那一格；原本的外框外面留空）。"""
    from matplotlib.path import Path
    from scipy.spatial import cKDTree
    cx, cy = (0.25 * (q[1:, 1:] + q[1:, :-1] + q[:-1, 1:] + q[:-1, :-1]) for q in (xs, ys))
    ok = np.isfinite(cx) & np.isfinite(cy)
    x0, x1, y0, y1 = (float(f(q)) for q in (xs, ys) for f in (np.nanmin, np.nanmax))
    ny, nx = (min(2 * n, MAX_MAP) for n in Z.shape)
    gx, gy = np.meshgrid(x0 + (np.arange(nx) + 0.5) / nx * (x1 - x0), y0 + (np.arange(ny) + 0.5) / ny * (y1 - y0))
    sx, sy = (x1 - x0) / Z.shape[1] or 1.0, (y1 - y0) / Z.shape[0] or 1.0
    _far, at = cKDTree(np.column_stack([cx[ok] / sx, cy[ok] / sy])).query(np.column_stack([gx.ravel() / sx, gy.ravel() / sy]))
    rim = np.column_stack([np.r_[q[0, :], q[1:, -1], q[-1, -2::-1], q[-2:0:-1, 0]] for q in (xs, ys)])
    rim = rim[np.isfinite(rim).all(axis=1)]
    z = np.where(Path(rim).contains_points(np.column_stack([gx.ravel(), gy.ravel()])), Z[ok][at], np.nan).reshape(ny, nx)
    return x0, x1, y0, y1, z


def _map(m):
    """一張色圖（QuadMesh 或 imshow）→ {"x0","x1","y0","y1","nx","ny","z","lut","norm"}，格子不一樣大的多 "xe"、"ye"。"""
    from matplotlib.collections import QuadMesh
    xe = ye = None
    if isinstance(m, QuadMesh):
        Z = np.ma.filled(np.ma.asarray(m.get_array(), float), np.nan)
        c = np.asarray(np.ma.filled(m.get_coordinates(), np.nan), float)          # (ny+1, nx+1, 2)
        xs, ys = c[..., 0], c[..., 1]
        ny, nx = c.shape[0] - 1, c.shape[1] - 1
        Z = Z.reshape(ny, nx) if Z.ndim == 1 else Z
        if Z.shape != (ny, nx):
            return None
        wx, wy = float(np.nanmax(xs) - np.nanmin(xs)) or 1.0, float(np.nanmax(ys) - np.nanmin(ys)) or 1.0
        if np.nanmax(np.abs(xs - xs[:1])) > 1e-6 * wx or np.nanmax(np.abs(ys - ys[:, :1])) > 1e-6 * wy:
            x0, x1, y0, y1, Z = _regular(xs, ys, Z)
        else:
            xe, ye = xs[0], ys[:, 0]
            if xe[0] > xe[-1]:
                xe, Z = xe[::-1], Z[:, ::-1]
            if ye[0] > ye[-1]:
                ye, Z = ye[::-1], Z[::-1, :]
            x0, x1, y0, y1 = float(xe[0]), float(xe[-1]), float(ye[0]), float(ye[-1])
            xe, ye = (None if _even(e) else e for e in (xe, ye))
    else:
        Z = np.ma.filled(np.ma.asarray(m.get_array(), float), np.nan)
        if Z.ndim != 2:
            return None
        left, right, b, t = m.get_extent()
        x0, x1, y0, y1 = min(left, right), max(left, right), min(b, t), max(b, t)
        if (m.origin == "upper") != (b > t):
            Z = Z[::-1, :]
        if left > right:
            Z = Z[:, ::-1]
    sy, sx = (max(1, int(math.ceil(n / MAX_MAP))) for n in Z.shape)
    if sy > 1 or sx > 1:
        n = Z.shape
        Z = Z[::sy, ::sx]
        xe = None if xe is None else np.r_[xe[:-1][::sx], xe[-1]]
        ye = None if ye is None else np.r_[ye[:-1][::sy], ye[-1]]
        x1, y1 = (x1 if xe is not None else x0 + (x1 - x0) * Z.shape[1] * sx / n[1]), (y1 if ye is not None else y0 + (y1 - y0) * Z.shape[0] * sy / n[0])
    nm = _norm(m)
    if nm["vmin"] is None or nm["vmax"] is None:
        fin = Z[np.isfinite(Z)]
        nm["vmin"], nm["vmax"] = (float(fin.min()), float(fin.max())) if fin.size else (0.0, 1.0)
    out = dict(x0=float(x0), x1=float(x1), y0=float(y0), y1=float(y1), ny=int(Z.shape[0]), nx=int(Z.shape[1]), z=_num(Z), lut=_lut(m.get_cmap()), norm=nm)
    if xe is not None or ye is not None:
        out["xe"] = _num(xe if xe is not None else np.linspace(x0, x1, Z.shape[1] + 1))
        out["ye"] = _num(ye if ye is not None else np.linspace(y0, y1, Z.shape[0] + 1))
    return out


def _axis(ax, which, pt):
    """刻度寫在哪一邊、有沒有寫、朝裡朝外、是不是自己給的字；軸的名稱。"""
    axis = getattr(ax, which + "axis")
    ticks = [t for t in axis.get_major_ticks() if t.label1.get_visible() or t.label2.get_visible()]
    text = [t for t in axis.get_ticklabels() + axis.get_ticklabels(which="minor") if t.get_visible() and t.get_text()]
    seen = axis.get_visible()                                  # 疊在右邊那根軸的 X 是藏起來的
    out = dict(on=bool(seen and ticks and text), marks=seen and any(t.tick1line.get_visible() or t.tick2line.get_visible() for t in axis.get_major_ticks()), far=axis.get_ticks_position() in ("right", "top"))
    if ticks:
        t = ticks[0].label2 if out["far"] else ticks[0].label1
        line = ticks[0].tick2line if out["far"] else ticks[0].tick1line
        out.update(fs=_r(t.get_fontsize() * pt, 3), color=_color(t.get_color()) or "#333333", len=_r(line.get_markersize() * pt, 3), tw=_r(line.get_markeredgewidth() * pt, 3),
                   inside=getattr(ticks[0], "_tickdir", "out") == "in", both=bool(ticks[0].tick1line.get_visible() and ticks[0].tick2line.get_visible()))
    if type(axis.get_major_formatter()).__name__ in ("FixedFormatter", "FuncFormatter", "StrCategoryFormatter") and out["on"]:
        vis = [(float(p), _plain(t.get_text())) for p, t in zip(axis.get_majorticklocs(), axis.get_ticklabels()) if t.get_text()]
        if 0 < len(vis) <= 60:
            out["given"] = [[_r(p, 9), s] for p, s in vis]
    return out


def _texts(ax, F, pt):
    out = []
    for t in ax.texts:
        s = _plain(t.get_text())
        if not (s and t.get_visible()):
            continue
        try:
            x, y, dx, dy = F.of(t.get_transform(), [[float(v) for v in t.get_unitless_position()]])
        except (TypeError, ValueError):
            continue
        box = t.get_bbox_patch()
        q = dict(s=s, x=_num(x)[0], y=_num(y)[0], color=_color(t.get_color(), t.get_alpha()) or "#333333", fs=_r(t.get_fontsize() * pt, 3), ha=t.get_ha(), va=t.get_va(), rot=_r(t.get_rotation(), 1), b=_bold(t),
                 **({} if dx else {"ax": 1}), **({} if dy else {"ay": 1}))
        if box is not None:
            q["bg"] = _color(box.get_facecolor())
        if hasattr(t, "xy") and getattr(t, "arrow_patch", None) is not None and t.xycoords == "data":
            q["to"] = [_r(v, 9) for v in map(float, t.xy)]
            q["ac"] = _color(t.arrow_patch.get_edgecolor()) or "#333333"
        if None not in (q["x"], q["y"]):
            out.append(q)
    return out


def _bold(t):
    w = t.get_fontweight()
    return w >= 600 if isinstance(w, (int, float)) else w in ("bold", "heavy", "semibold", "demibold", "demi", "black", "extra bold")


def _inside(a, b):
    """框 a 整個在框 b 裡面（小圖）。"""
    return a is not b and a.x0 > b.x0 + 1 and a.x1 < b.x1 - 1 and a.y0 > b.y0 + 1 and a.y1 < b.y1 - 1


def _over(a, b):
    """兩個框（左, 上, 寬, 高）有沒有疊到。"""
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def figure_spec(fig, title=""):
    """圖 → JSON 可以存的 dict（給 to_html；也給測試看）。位置都是整張圖的幾分之幾（左上角是 0, 0）。"""
    from matplotlib.collections import PathCollection, QuadMesh
    fig.canvas.draw()
    W, H = float(fig.bbox.width), float(fig.bbox.height)       # 不能用 canvas.get_width_height()：螢幕放大 125–200 % 的電腦上它是縮小過的大小
    r = fig.canvas.get_renderer()
    pt = fig.dpi / 72.0                                        # 1 pt = 幾個像素
    frac = lambda b: [_r(b.x0 / W), _r(1 - b.y1 / H), _r(b.width / W), _r(b.height / H)]      # noqa: E731
    count = [len(ln.get_xdata()) for ax in fig.axes for ln in ax.get_lines()]
    most = MAX_LINE if sum(count) <= MAX_ALL else int(np.clip(MAX_ALL // max(sum(n > 500 for n in count), 1), 500, MAX_LINE))
    bars, ends = {}, {}
    for ax in fig.axes:
        for c in list(ax.collections) + list(ax.images):
            cb = getattr(c, "colorbar", None)
            if cb is not None:
                bars[cb.ax] = c
    panels = []
    for ax in fig.axes:
        ends[ax] = ax.get_window_extent(r)
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        bb = ends[ax]
        try:
            tb = ax.get_tightbbox(r) or bb
        except Exception:                                      # 排不出來的東西（空的註解…）：用軸的框
            tb = bb
        box, outer = frac(bb), frac(tb)
        if ax in bars:
            panels.append(dict(kind="cbar", box=box, outer=outer, label=_plain(ax.get_ylabel() or ax.get_xlabel()), norm=_norm(bars[ax])))
            continue
        if getattr(ax, "name", "") == "3d" or not ax.axison or getattr(ax, "name", "rectilinear") != "rectilinear" or {ax.get_xscale(), ax.get_yscale()} - {"linear", "log"}:
            panels.append(dict(kind="still", box=box, outer=outer, title=_plain(ax.get_title())))      # 只當圖片看（3D、說明的字、別種刻度）
            continue
        F = _Frame(ax)
        kin = _kin(ax)
        lines, shapes, maps = [], [], []
        for k, ln in enumerate(ax.get_lines()):
            q = _line(ln, F, pt, most) if ln.get_visible() else None
            if q:
                q["g"] = k
                if ln in kin:                                  # 有誤差棒的：名稱、開關跟著整組
                    q["g"], name, cap = kin[ln]
                    q.update(quiet=1) if cap else q.update(label=name)
                lines.append(q)
        for m in list(ax.images) + list(ax.collections):
            if not m.get_visible():
                continue
            if isinstance(m, QuadMesh) or m in ax.images:
                q = _map(m)
                if q:
                    maps.append(q)
            elif isinstance(m, PathCollection):
                off = np.ma.filled(np.ma.asarray(m.get_offsets(), float), np.nan)
                if off.ndim != 2 or not off.size:
                    continue
                x, y, dx, dy = F.of(m.get_offset_transform() if hasattr(m, "get_offset_transform") else ax.transData, off)
                fc, ec, sz = m.get_facecolors(), m.get_edgecolors(), np.atleast_1d(m.get_sizes())
                lab = str(m.get_label() or "")
                q = dict(x=_num(x), y=_num(y), color=(_color(fc[0]) if len(fc) else _color(ec[0]) if len(ec) else "") or "#333333", lw=0, label="" if lab.startswith("_") else _plain(lab), dash=[],
                         line=False, mk="o", ms=_r(math.sqrt(float(sz[0]) if len(sz) else 20.0) * pt, 3), face=_color(fc[0]) if len(fc) else "", edge=_color(ec[0]) if len(ec) else "",
                         ew=_r(float(np.atleast_1d(m.get_linewidths())[0] if len(np.atleast_1d(m.get_linewidths())) else 0) * pt, 3))
                q["g"] = 5000 + len(lines)
                if len(fc) == len(q["x"]) > 1:
                    q["each"] = [_color(c) for c in fc]        # 每一點自己的顏色
                if len(ec) == len(q["x"]) > 1:
                    q["rims"] = [_color(c) for c in ec]
                shape = m.get_paths()[0] if len(m.get_paths()) else None
                if shape is not None and 3 <= len(shape.vertices) <= 24 and (shape.codes is None or max(shape.codes[:-1]) <= 2):      # 方的、三角的…（圓的是曲線）
                    q["poly"] = [[_r(u, 4), _r(v, 4)] for u, v in shape.vertices[:len(shape.vertices) - (0 if shape.codes is None else 1)]]
                lines.append(q)
            else:
                got = _shapes(m, F, pt)
                if m in kin:
                    for q in got:
                        q["g"] = kin[m][0]
                shapes += got
        for p in ax.patches:
            if p.get_visible():
                shapes += _patch(p, F, pt)
        keep = [q for q in ([ax.get_legend()] if ax.get_legend() is not None else []) + list(ax.tables) if q.get_visible()]
        keep = [frac(q.get_window_extent(r)) for q in keep]
        keep += [frac(q.get_tightbbox(r) or q.get_window_extent(r)) for q in getattr(ax, "child_axes", ()) if q.get_visible()]
        keep += [frac(q.get_tightbbox(r) or ends[q]) for q in fig.axes if q.get_visible() and _inside(ends[q], bb)]
        # 軸的名稱、標題：縮放不會變，重畫時從圖片貼回來——下標、斜體、粗體都和原本一樣
        names = [t for t, on in ((ax.xaxis.label, ax.xaxis.get_visible()), (ax.yaxis.label, ax.yaxis.get_visible()), (ax.title, True), (ax._left_title, True), (ax._right_title, True)) if on and t.get_visible() and t.get_text()]
        keep += [frac(t.get_window_extent(r).padded(1.5)) for t in names]
        edge = ax.spines["left"]
        panels.append(dict(kind="axes", box=box, outer=outer, xlim=[float(v) for v in ax.get_xlim()], ylim=[float(v) for v in ax.get_ylim()], xscale=ax.get_xscale(), yscale=ax.get_yscale(),
                           xlabel=_plain(ax.get_xlabel()), ylabel=_plain(ax.get_ylabel()), title=_plain(ax.get_title()), lines=lines, shapes=shapes, maps=maps,
                           texts=_texts(ax, F, pt), keep=keep, xa=_axis(ax, "x", pt), ya=_axis(ax, "y", pt), rim=[_color(edge.get_edgecolor()) or "#4b5563", _r(edge.get_linewidth() * pt, 3)],
                           grid=bool(any(gl.get_visible() for gl in ax.xaxis.get_gridlines())), spines=[ax.spines[k].get_visible() for k in ("left", "right", "bottom", "top")],
                           bar=next((_plain(c.colorbar.ax.get_ylabel() or c.colorbar.ax.get_xlabel()) for c in list(ax.images) + list(ax.collections) if getattr(c, "colorbar", None) is not None), ""),
                           gx=min(k for k, q in enumerate(fig.axes) if q is ax or ax.get_shared_x_axes().joined(ax, q)), gy=min(k for k, q in enumerate(fig.axes) if q is ax or ax.get_shared_y_axes().joined(ax, q))))
    real = [p for p in panels if p["kind"] == "axes"]
    for p in real:
        twin = next((k for k, q in enumerate(panels) if q["kind"] == "axes" and q is not p and np.allclose(q["box"], p["box"], atol=1e-4)), None)
        p["twin"] = twin if twin is not None and twin < panels.index(p) else None
        for q in panels:                                       # 色條的字伸進這一格的範圍：重畫之後從圖片貼回來
            if q["kind"] == "cbar" and _over(q["outer"], p["outer"]) and not _over(q["outer"], p["box"]):
                p["keep"].append(q["outer"])
    sup = getattr(fig, "_suptitle", None)
    return dict(w=int(W), h=int(H), title=_plain(title or (sup.get_text() if sup is not None else "")), panels=panels)


@contextmanager
def _still(fig):
    """存圖片時不要重新排版：框的位置要和 figure_spec 量到的一模一樣。"""
    new = hasattr(fig, "get_layout_engine")
    was = fig.get_layout_engine() if new else fig.get_constrained_layout()
    try:
        if new and was is not None:
            fig.set_layout_engine("none")
        elif not new:
            fig.set_constrained_layout(False)
        yield
    finally:
        if new and was is not None:
            fig.set_layout_engine(was)
        elif not new:
            fig.set_constrained_layout(was)


def picture(fig):
    """整張圖 → PNG（bytes），大約 PIC_W 像素寬。"""
    w = float(fig.bbox.width)
    buf = io.BytesIO()
    with _still(fig):
        fig.savefig(buf, format="png", dpi=fig.dpi * min(max(PIC_W / max(w, 1), 1.0), 3.0), facecolor="white")
    return buf.getvalue()


# ---------------------------------------------------------------- 網頁那一邊
# 寫法照顧舊的瀏覽器（只用 ES5）；不能跑的時候，圖片照樣看得到。
JS = r"""
function ltaFigure(root, S) {
  'use strict';
  var wrap = root.querySelector('.ltafig'), img = wrap.querySelector('img'), tip = root.querySelector('.ltatip');
  var all = S.panels, mains = [], k = 1, PAD = 4;               // PAD：字比量到的高一點也不會被切掉
  function el(tag, cls, parent) { var e = document.createElement(tag); if (cls) e.className = cls; if (parent) parent.appendChild(e); return e; }
  function lg(v) { return Math.log(v) / Math.LN10; }
  function fmt(v) { if (v === null || !isFinite(v)) return '—'; var a = Math.abs(v); if (a !== 0 && (a < 1e-3 || a >= 1e5)) return v.toExponential(3); return String(+v.toPrecision(5)); }
  function nice(a, b, n) {
    var lo = Math.min(a, b), hi = Math.max(a, b), span = (hi - lo) || 1, ten = Math.pow(10, Math.floor(lg(span / n))), e = span / n / ten - 1e-9, out = [], i;      // 和 matplotlib 一樣的選法
    var S5 = [1, 2, 2.5, 5, 10], at = e <= 1 ? 0 : e <= 2 ? 1 : e <= 2.5 ? 2 : e <= 5 ? 3 : 4, s, step;
    for (var t = 0; t < 6; t++) {                                    // 至少兩個刻度
      s = S5[at]; step = s * ten; out = [];
      for (i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push([+(i * step).toPrecision(12), '']);
      if (out.length > 1) break;
      if (--at < 0) { at = 3; ten /= 10; }
    }
    var big = Math.max(Math.abs(lo), Math.abs(hi)), dec = Math.max(0, -Math.floor(lg(step) + 1e-9) + (s === 2.5 ? 1 : 0)), p10 = Math.floor(lg(big) + 1e-9);
    out.forEach(function (t) { t[1] = (big >= 1e5 || big < 1e-3 ? (t[0] === 0 ? '0' : t[0].toExponential(Math.max(0, p10 + dec))) : t[0].toFixed(Math.min(dec, 8))).replace('-', '−'); });
    return out;
  }
  function ticks(lim, sc, given, n) {
    var lo = Math.min(lim[0], lim[1]), hi = Math.max(lim[0], lim[1]), out = [], e;
    if (given) { out = given.filter(function (t) { return t[0] >= lo && t[0] <= hi; }); if (out.length > 1) return out; out = []; }
    if (sc === 'log' && lo > 0 && lg(hi / lo) >= 1.5) {
      var every = Math.max(1, Math.ceil(lg(hi / lo) / 8));
      for (e = Math.ceil(lg(lo) - 1e-9); e <= lg(hi) + 1e-9; e += every) out.push([Math.pow(10, e), '10' + String(e).replace(/./g, function (q) { return '⁻⁰¹²³⁴⁵⁶⁷⁸⁹'.charAt('-0123456789'.indexOf(q)); })]);
      return out;
    }
    return nice(lo, hi, n);
  }
  function tf(v, lim, sc) { return sc === 'log' ? (v > 0 ? (lg(v) - lg(lim[0])) / (lg(lim[1]) - lg(lim[0])) : NaN) : (v - lim[0]) / (lim[1] - lim[0]); }
  function inv(f, lim, sc) { return sc === 'log' ? Math.pow(10, lg(lim[0]) + f * (lg(lim[1]) - lg(lim[0]))) : lim[0] + f * (lim[1] - lim[0]); }
  function X(p, a, v, own) { return p.px.x + (own ? v : tf(v, a.xl, a.xscale)) * p.px.w; }
  function Y(p, a, v, own) { return p.px.y + p.px.h - (own ? v : tf(v, a.yl, a.yscale)) * p.px.h; }

  // ---- 色圖
  function zcol(m, z) {
    if (z === null) return -1;
    var n = m.norm, f, lo, hi, mid;
    if (n.kind === 'log') { if (z <= 0) return -1; f = (lg(z) - lg(n.vmin)) / (lg(n.vmax) - lg(n.vmin)); }
    else if (n.kind === 'table') { lo = 0; hi = 256; while (hi - lo > 1) { mid = (lo + hi) >> 1; if (n.cut[mid] <= z) lo = mid; else hi = mid; } f = lo / 255; }
    else f = (z - n.vmin) / ((n.vmax - n.vmin) || 1);
    return Math.max(0, Math.min(255, Math.floor(f * 256)));
  }
  function sheet(m) {
    if (m.cv) return m.cv;
    var cv = document.createElement('canvas'); cv.width = m.nx; cv.height = m.ny;
    var c = cv.getContext('2d'), d = c.createImageData(m.nx, m.ny), rgb = m.lut.map(function (h) { var v = parseInt(h.slice(1), 16); return [v >> 16, (v >> 8) & 255, v & 255]; });
    for (var i = 0; i < m.z.length; i++) { var q = zcol(m, m.z[i]); if (q >= 0) { d.data[4 * i] = rgb[q][0]; d.data[4 * i + 1] = rgb[q][1]; d.data[4 * i + 2] = rgb[q][2]; d.data[4 * i + 3] = 255; } }
    c.putImageData(d, 0, 0); m.cv = cv; return cv;
  }
  function edge(m, which, i) { return m[which + 'e'] ? m[which + 'e'][i] : m[which + '0'] + (m[which + '1'] - m[which + '0']) * i / m['n' + which]; }
  function drawMap(c, p, a, m) {
    if (!m.xe && a.xscale !== 'log' && a.yscale !== 'log') {
      var x0 = X(p, a, m.x0), x1 = X(p, a, m.x1), y0 = Y(p, a, m.y0), y1 = Y(p, a, m.y1);
      c.save(); c.translate(x0, y0); c.scale((x1 - x0) / m.nx, (y1 - y0) / m.ny); c.imageSmoothingEnabled = c.msImageSmoothingEnabled = false; c.drawImage(sheet(m), 0, 0); c.restore(); return;
    }
    for (var j = 0; j < m.ny; j++) {
      var ya = Y(p, a, edge(m, 'y', j)), yb = Y(p, a, edge(m, 'y', j + 1));
      if (!(Math.max(ya, yb) >= p.px.y && Math.min(ya, yb) <= p.px.y + p.px.h)) continue;
      for (var i = 0; i < m.nx; i++) {
        var q = zcol(m, m.z[j * m.nx + i]); if (q < 0) continue;
        var xa = X(p, a, edge(m, 'x', i)), xb = X(p, a, edge(m, 'x', i + 1));
        c.fillStyle = m.lut[q]; c.fillRect(Math.min(xa, xb), Math.min(ya, yb), Math.abs(xb - xa) + 0.6, Math.abs(yb - ya) + 0.6);
      }
    }
  }
  function cell(m, which, v) {
    var n = m['n' + which], i;
    if (!m[which + 'e']) return Math.floor((v - m[which + '0']) / (m[which + '1'] - m[which + '0']) * n);
    for (i = 0; i < n; i++) if (v >= m[which + 'e'][i] && v < m[which + 'e'][i + 1]) return i;
    return -1;
  }
  function mapz(a, x, y) {
    for (var q = a.maps.length - 1; q >= 0; q--) {
      var m = a.maps[q], i = cell(m, 'x', x), j = cell(m, 'y', y);
      if (i >= 0 && j >= 0 && i < m.nx && j < m.ny) { var z = m.z[j * m.nx + i]; if (z !== null) return z; }
    }
    return null;
  }

  // ---- 線、點、誤差棒、字
  function mark(c, kind, x, y, r) {
    c.beginPath();
    if (kind === 's') c.rect(x - r, y - r, 2 * r, 2 * r);
    else if (kind === 'D') { c.moveTo(x, y - r * 1.3); c.lineTo(x + r * 1.3, y); c.lineTo(x, y + r * 1.3); c.lineTo(x - r * 1.3, y); c.closePath(); }
    else if (kind === '^' || kind === 'v') { var s = kind === '^' ? 1 : -1; c.moveTo(x, y - s * r * 1.1); c.lineTo(x + r, y + s * r * 0.8); c.lineTo(x - r, y + s * r * 0.8); c.closePath(); }
    else if (kind === '<' || kind === '>') { var h = kind === '<' ? 1 : -1; c.moveTo(x - h * r * 1.1, y); c.lineTo(x + h * r * 0.8, y - r); c.lineTo(x + h * r * 0.8, y + r); c.closePath(); }
    else if (kind === 'x') { c.moveTo(x - r, y - r); c.lineTo(x + r, y + r); c.moveTo(x + r, y - r); c.lineTo(x - r, y + r); }
    else if (kind === '+') { c.moveTo(x - r, y); c.lineTo(x + r, y); c.moveTo(x, y - r); c.lineTo(x, y + r); }
    else if (kind === '|') { c.moveTo(x, y - r); c.lineTo(x, y + r); }
    else if (kind === '_') { c.moveTo(x - r, y); c.lineTo(x + r, y); }
    else if (kind === '*') { for (var i = 0; i < 10; i++) { var g = -Math.PI / 2 + i * Math.PI / 5, q = i % 2 ? r * 0.45 : r * 1.1; c[i ? 'lineTo' : 'moveTo'](x + q * Math.cos(g), y + q * Math.sin(g)); } c.closePath(); }
    else c.arc(x, y, r, 0, 7);
  }
  function trace(c, p, a, L) {
    var pen = false, x0 = 0, y0 = 0, i, x, y;
    c.beginPath();
    for (i = 0; i < L.x.length; i++) {
      if (L.x[i] === null || L.y[i] === null) { pen = false; continue; }
      x = X(p, a, L.x[i], L.ax); y = Y(p, a, L.y[i], L.ay);
      if (!isFinite(x) || !isFinite(y)) { pen = false; continue; }
      x = Math.max(-1e5, Math.min(1e5, x)); y = Math.max(-1e5, Math.min(1e5, y));
      if (!pen) c.moveTo(x, y);
      else if (L.step === 'mid') { c.lineTo((x0 + x) / 2, y0); c.lineTo((x0 + x) / 2, y); c.lineTo(x, y); }
      else if (L.step === 'post') { c.lineTo(x, y0); c.lineTo(x, y); }
      else if (L.step) { c.lineTo(x0, y); c.lineTo(x, y); }
      else c.lineTo(x, y);
      pen = true; x0 = x; y0 = y;
    }
  }
  function drawLine(c, p, a, L) {
    if (L.line) { c.strokeStyle = L.color; c.lineWidth = Math.max(0.6, L.lw * k); c.setLineDash((L.dash || []).map(function (d) { return d * Math.max(0.7, L.lw * k * 0.6); })); trace(c, p, a, L); c.stroke(); c.setLineDash([]); }
    if (!L.mk) return;
    var r = Math.max(1.1, L.ms * k / 2), open = 'x+|_'.indexOf(L.mk) >= 0;
    c.lineWidth = Math.max(0.6, (L.ew || 1) * k); c.strokeStyle = L.edge || L.color; c.fillStyle = L.face || L.color;
    for (var n = L.at ? L.at.length : L.x.length, j = 0; j < n; j++) {
      var i = L.at ? L.at[j] : j;
      if (L.x[i] === null || L.y[i] === null) continue;
      var x = X(p, a, L.x[i], L.ax), y = Y(p, a, L.y[i], L.ay);
      if (!(x > p.px.x - 20 && x < p.px.x + p.px.w + 20 && y > p.px.y - 20 && y < p.px.y + p.px.h + 20)) continue;
      if (L.poly) { c.beginPath(); L.poly.forEach(function (q, s) { c[s ? 'lineTo' : 'moveTo'](x + q[0] * L.ms * k, y - q[1] * L.ms * k); }); c.closePath(); } else mark(c, L.mk, x, y, r);
      if (L.each) c.fillStyle = L.each[i] || 'rgba(0,0,0,0)';
      if (L.rims) c.strokeStyle = L.rims[i] || 'rgba(0,0,0,0)';
      if (!open && L.face) c.fill();
      if (open || L.edge) c.stroke();
    }
  }
  function drawShape(c, p, a, q) {
    trace(c, p, a, q);
    if (q.fill) { c.fillStyle = q.fill; c.fill(); }
    if (q.edge && q.lw) { c.strokeStyle = q.edge; c.lineWidth = Math.max(0.6, q.lw * k); c.stroke(); }
  }
  function font(c, px, bold) { c.font = (bold ? 'bold ' : '') + Math.max(8, px * k).toFixed(1) + "px 'Microsoft JhengHei','PingFang TC','Noto Sans TC',Arial,sans-serif"; }
  function say(c, s, x, y, rot) {
    var rows = String(s).split('\n'), h = parseFloat(/([\d.]+)px/.exec(c.font)[1]) * 1.2;
    c.save(); c.translate(x, y); if (rot) c.rotate(-rot * Math.PI / 180);
    rows.forEach(function (t, i) { c.fillText(t, 0, (c.textBaseline === 'middle' ? i - (rows.length - 1) / 2 : c.textBaseline === 'bottom' ? i - rows.length + 1 : i) * h); });
    c.restore();
  }
  function drawText(c, p, a, t) {
    var x = X(p, a, t.x, t.ax), y = Y(p, a, t.y, t.ay);
    if (!isFinite(x) || !isFinite(y)) return;
    if (!t.ax && (x < p.px.x || x > p.px.x + p.px.w) || !t.ay && (y < p.px.y || y > p.px.y + p.px.h)) return;
    font(c, t.fs, t.b);
    if (t.to) { c.strokeStyle = t.ac; c.lineWidth = 1; c.beginPath(); c.moveTo(x, y); c.lineTo(X(p, a, t.to[0]), Y(p, a, t.to[1])); c.stroke(); }
    c.textAlign = t.ha; c.textBaseline = t.va === 'center' || t.va === 'center_baseline' ? 'middle' : t.va === 'top' ? 'top' : 'bottom';
    if (t.bg && !t.rot) {
      var rows = t.s.split('\n'), w = Math.max.apply(null, rows.map(function (s) { return c.measureText(s).width; })), h = Math.max(8, t.fs * k) * 1.2 * rows.length;
      c.fillStyle = t.bg; c.fillRect(x - (t.ha === 'center' ? w / 2 : t.ha === 'right' ? w : 0) - 2, y - (c.textBaseline === 'middle' ? h / 2 : c.textBaseline === 'bottom' ? h : 0) - 1, w + 4, h + 2);
    }
    c.fillStyle = t.color; say(c, t.s, x, y, t.rot);
  }

  // ---- 一格
  function many(len, fs, w) { return Math.max(1, Math.min(9, Math.floor(len / (Math.max(8, (fs || 10) * k) * w)))); }
  function out(q) { return q.marks && !q.inside ? (q.len || 0) * k : 0; }                       // 刻度朝外：數字要讓開
  function nubs(c, b, q, at, up) {                                    // 刻度的小短線：朝裡或朝外、一邊或兩邊
    if (!q.marks) return;
    var n = Math.max(3, (q.len || 4) * k), lo = up ? b.y : b.x, hi = lo + (up ? b.h : b.w);
    c.lineWidth = Math.max(0.8, (q.tw || 1) * k); c.beginPath();
    at.forEach(function (v) {
      if (!(v >= lo - 1 && v <= hi + 1)) return;
      [0, 1].forEach(function (end) {
        if (!q.both && end !== (q.far ? 1 : 0)) return;
        var e = up ? (end ? b.x + b.w : b.x) : (end ? b.y : b.y + b.h), s = (end ? 1 : -1) * (up ? 1 : -1) * (q.inside ? -1 : 1);
        if (up) { c.moveTo(e, v); c.lineTo(e + s * n, v); } else { c.moveTo(v, e); c.lineTo(v, e + s * n); }
      });
    });
    c.stroke();
  }
  function hidden(a, L) { return L.g !== undefined && a.off[L.g]; }
  function draw(p) {
    var c = p.cv.getContext('2d'), d = p.dpr, b = p.px, W = p.w, H = p.h;
    c.setTransform(d, 0, 0, d, 0, 0); c.clearRect(0, 0, W, H); c.textBaseline = 'alphabetic';
    if (p.live) {
      c.fillStyle = '#ffffff'; c.fillRect(PAD, PAD, W - 2 * PAD, H - 2 * PAD);
      p.axes.forEach(function (a) {
        c.save(); c.beginPath(); c.rect(b.x, b.y, b.w, b.h); c.clip();
        a.maps.forEach(function (m) { drawMap(c, p, a, m); });
        var xt = ticks(a.xl, a.xscale, a.xa.given, many(b.w, a.xa.fs, 3)), yt = ticks(a.yl, a.yscale, a.ya.given, many(b.h, a.ya.fs, 2));
        if (a.grid) { c.strokeStyle = 'rgba(120,130,150,.22)'; c.lineWidth = 1; xt.forEach(function (t) { var x = X(p, a, t[0]); c.beginPath(); c.moveTo(x, b.y); c.lineTo(x, b.y + b.h); c.stroke(); }); yt.forEach(function (t) { var y = Y(p, a, t[0]); c.beginPath(); c.moveTo(b.x, y); c.lineTo(b.x + b.w, y); c.stroke(); }); }
        a.shapes.forEach(function (q) { if (!hidden(a, q)) drawShape(c, p, a, q); });
        a.lines.forEach(function (L) { if (!hidden(a, L)) drawLine(c, p, a, L); });
        c.restore();
        a.texts.forEach(function (t) { drawText(c, p, a, t); });
        c.strokeStyle = a.rim[0]; c.lineWidth = Math.max(1, a.rim[1] * k); c.beginPath();
        if (a.spines[0]) { c.moveTo(b.x, b.y); c.lineTo(b.x, b.y + b.h); } if (a.spines[1]) { c.moveTo(b.x + b.w, b.y); c.lineTo(b.x + b.w, b.y + b.h); }
        if (a.spines[2]) { c.moveTo(b.x, b.y + b.h); c.lineTo(b.x + b.w, b.y + b.h); } if (a.spines[3]) { c.moveTo(b.x, b.y); c.lineTo(b.x + b.w, b.y); } c.stroke();
        nubs(c, b, a.xa, xt.map(function (t) { return X(p, a, t[0]); }), 0); nubs(c, b, a.ya, yt.map(function (t) { return Y(p, a, t[0]); }), 1);
        if (a.xa.on) { font(c, a.xa.fs); c.fillStyle = a.xa.color; c.textAlign = 'center'; c.textBaseline = a.xa.far ? 'bottom' : 'top'; xt.forEach(function (t) { var x = X(p, a, t[0]); if (x >= b.x - 1 && x <= b.x + b.w + 1) say(c, t[1], x, a.xa.far ? b.y - 3 - out(a.xa) : b.y + b.h + 4 + out(a.xa)); }); }
        if (a.ya.on) { font(c, a.ya.fs); c.fillStyle = a.ya.color; c.textAlign = a.ya.far ? 'left' : 'right'; c.textBaseline = 'middle'; yt.forEach(function (t) { var y = Y(p, a, t[0]); if (y >= b.y - 1 && y <= b.y + b.h + 1) say(c, t[1], a.ya.far ? b.x + b.w + 4 + out(a.ya) : b.x - 4 - out(a.ya), y); }); }
        a.keep.forEach(function (q) { var nw = img.naturalWidth, nh = img.naturalHeight; if (nw) c.drawImage(img, q[0] * nw, q[1] * nh, q[2] * nw, q[3] * nh, q[0] * S.w * k - p.x, q[1] * S.h * k - p.y, q[2] * S.w * k, q[3] * S.h * k); });
      });
    }
    if (p.box) { c.strokeStyle = '#2563eb'; c.lineWidth = 1; c.fillStyle = 'rgba(37,99,235,.10)'; c.fillRect(p.box[0], p.box[1], p.box[2] - p.box[0], p.box[3] - p.box[1]); c.strokeRect(p.box[0], p.box[1], p.box[2] - p.box[0], p.box[3] - p.box[1]); }
    if (p.at) { c.strokeStyle = '#111827'; c.lineWidth = 1.5; c.beginPath(); c.arc(p.at[0], p.at[1], 5, 0, 7); c.stroke(); c.strokeStyle = '#ffffff'; c.lineWidth = 1; c.beginPath(); c.arc(p.at[0], p.at[1], 6.2, 0, 7); c.stroke(); }
  }
  function nearest(p, mx, my) {
    var best = null, bd = 196;
    p.axes.forEach(function (a) { a.lines.forEach(function (L) {
      if (L.quiet || hidden(a, L)) return;
      for (var i = 0; i < L.x.length; i++) { if (L.x[i] === null || L.y[i] === null) continue; var x = X(p, a, L.x[i]), y = Y(p, a, L.y[i]), d = (x - mx) * (x - mx) + (y - my) * (y - my); if (d < bd) { bd = d; best = [a, L, i, x, y]; } }
    }); });
    return best;
  }
  function same(u, v) { return u[0] === v[0] && u[1] === v[1]; }
  function refresh() {
    mains.forEach(function (p) {
      var was = p.live;
      p.live = p.axes.some(function (a) { return !same(a.xl, a.xlim) || !same(a.yl, a.ylim) || Object.keys(a.off).some(function (g) { return a.off[g]; }); });
      if (was !== p.live && p.hold) p.cv.style.touchAction = p.live ? 'none' : 'pan-x pan-y';
      draw(p);
    });
  }
  function zoom(p, fx, fy) {                                         // fx、fy：新的範圍是現在的哪一段（0–1）；null = 不動；同一根軸的格子一起
    p.axes.forEach(function (a) {
      var nx = fx && [inv(fx[0], a.xl, a.xscale), inv(fx[1], a.xl, a.xscale)], ny = fy && [inv(fy[0], a.yl, a.yscale), inv(fy[1], a.yl, a.yscale)];
      a.nx = nx; a.ny = ny;
    });
    p.axes.forEach(function (a) { all.forEach(function (q) { if (q.kind !== 'axes') return; if (a.nx && q.gx === a.gx) q.xl = a.nx.slice(); if (a.ny && q.gy === a.gy) q.yl = a.ny.slice(); }); });
    refresh();
  }
  function reset(p) { p.axes.forEach(function (a) { all.forEach(function (q) { if (q.kind !== 'axes') return; if (q.gx === a.gx) q.xl = q.xlim.slice(); if (q.gy === a.gy) q.yl = q.ylim.slice(); }); }); refresh(); }
  function layout() {
    var W = wrap.clientWidth; if (!W) return;
    k = W / S.w;
    mains.forEach(function (p) {
      var o = p.outer; p.x = o[0] * W - PAD; p.y = o[1] * S.h * k - PAD; p.w = o[2] * W + 2 * PAD; p.h = o[3] * S.h * k + 2 * PAD; p.dpr = window.devicePixelRatio || 1;
      p.cv.style.left = p.x + 'px'; p.cv.style.top = p.y + 'px'; p.cv.style.width = p.w + 'px'; p.cv.style.height = p.h + 'px'; p.cv.width = Math.round(p.w * p.dpr); p.cv.height = Math.round(p.h * p.dpr);
      p.px = { x: p.box0[0] * W - p.x, y: p.box0[1] * S.h * k - p.y, w: p.box0[2] * W, h: p.box0[3] * S.h * k }; draw(p);
    });
  }
  function listen(p) {
    var cv = p.cv, drag = null, wait = 0;
    function at(e) { var r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
    function inside(m) { return m[0] >= p.px.x && m[0] <= p.px.x + p.px.w && m[1] >= p.px.y && m[1] <= p.px.y + p.px.h; }
    function gone() { tip.style.display = 'none'; if (p.at) { p.at = null; draw(p); } }
    cv.addEventListener('mousemove', function (e) {
      var m = at(e), b = p.px;
      if (drag) return;
      if (!inside(m)) { gone(); return; }
      var a = p.axes[0], hit = nearest(p, m[0], m[1]), t = '', was = p.at;
      if (hit) { t = (hit[1].label ? hit[1].label + '\n' : '') + (hit[0].xlabel || 'x') + ' = ' + fmt(hit[1].x[hit[2]]) + '\n' + (hit[0].ylabel || 'y') + ' = ' + fmt(hit[1].y[hit[2]]); p.at = [hit[3], hit[4]]; }
      else {
        var xv = inv((m[0] - b.x) / b.w, a.xl, a.xscale), yv = inv(1 - (m[1] - b.y) / b.h, a.yl, a.yscale), z = mapz(a, xv, yv);
        t = (a.xlabel || 'x') + ' = ' + fmt(xv) + '\n' + (a.ylabel || 'y') + ' = ' + fmt(yv) + (z !== null ? '\n' + (p.bar || 'z') + ' = ' + fmt(z) : ''); p.at = null;
      }
      if (was || p.at) { if (!wait) { wait = 1; (window.requestAnimationFrame || setTimeout)(function () { wait = 0; draw(p); }); } }
      tip.textContent = t; tip.style.display = 'block';
      var r = root.getBoundingClientRect(), x = e.clientX - r.left + 14, y = e.clientY - r.top + 14;
      if (x + tip.offsetWidth > r.width) x = Math.max(0, x - tip.offsetWidth - 26);
      tip.style.left = x + 'px'; tip.style.top = y + 'px';
    });
    cv.addEventListener('mouseleave', function () { if (!drag) gone(); });
    cv.addEventListener('mousedown', function (e) { var m = at(e); if (!inside(m)) return; gone(); drag = { m: m, pan: e.button !== 0 || e.shiftKey, last: m }; e.preventDefault(); });
    cv.addEventListener('contextmenu', function (e) { e.preventDefault(); });
    window.addEventListener('mousemove', function (e) {
      if (!drag) return;
      var m = at(e);
      if (drag.pan) { var dx = (m[0] - drag.last[0]) / p.px.w, dy = (m[1] - drag.last[1]) / p.px.h; drag.last = m; zoom(p, [-dx, 1 - dx], [dy, 1 + dy]); } else { p.box = [drag.m[0], drag.m[1], m[0], m[1]]; draw(p); }
    });
    window.addEventListener('mouseup', function () {
      if (!drag) return;
      var b = p.box; drag = null; p.box = null;
      if (b && Math.abs(b[2] - b[0]) > 5 && Math.abs(b[3] - b[1]) > 5) { var cl = function (f) { return Math.max(0, Math.min(1, f)); }; zoom(p, [cl((Math.min(b[0], b[2]) - p.px.x) / p.px.w), cl((Math.max(b[0], b[2]) - p.px.x) / p.px.w)], [cl(1 - (Math.max(b[1], b[3]) - p.px.y) / p.px.h), cl(1 - (Math.min(b[1], b[3]) - p.px.y) / p.px.h)]); } else draw(p);
    });
    cv.addEventListener('wheel', function (e) {
      var m = at(e); if (!inside(m)) return; e.preventDefault(); gone();
      var s = e.deltaY < 0 ? 0.8 : 1.25, fx = (m[0] - p.px.x) / p.px.w, fy = 1 - (m[1] - p.px.y) / p.px.h;
      zoom(p, e.shiftKey ? null : [fx - fx * s, fx + (1 - fx) * s], e.altKey ? null : [fy - fy * s, fy + (1 - fy) * s]);
    }, { passive: false });
    cv.addEventListener('dblclick', function () { reset(p); });
  }
  function touch(p) {                                                 // 手機、平板：兩指縮放、放大之後一指拖、點一下看數值、快點兩下回到原本
    var cv = p.cv, was = null, tap = 0;
    function spot(t) { var r = cv.getBoundingClientRect(); return [t.clientX - r.left, t.clientY - r.top]; }
    function pose(e) {
      var a = spot(e.touches[0]), b = e.touches.length > 1 ? spot(e.touches[1]) : a;
      return { x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2, dx: Math.abs(a[0] - b[0]), dy: Math.abs(a[1] - b[1]), n: e.touches.length };
    }
    function set(z, on) { cv.style.touchAction = z; root.className = root.className.replace(/ ?ltahold/g, '') + (on ? ' ltahold' : ''); }
    p.hold = function () { set(p.live ? 'none' : 'pan-x pan-y', false); };
    p.hold();
    cv.addEventListener('touchstart', function (e) {
      was = pose(e);
      if (was.n > 1 || p.live) { root.className = root.className.replace(/ ?ltahold/g, '') + ' ltahold'; if (was.n > 1) e.preventDefault(); }
    }, { passive: false });
    cv.addEventListener('touchmove', function (e) {
      var q = pose(e), b = p.px;
      if (!was || q.n !== was.n) { was = q; return; }
      if (q.n < 2 && !p.live) return;                                  // 還沒放大：讓網頁自己捲
      e.preventDefault(); tip.style.display = 'none'; p.at = null;
      var one = function (now, old, d, d0, lo, len, flip) {            // 手指底下的那一點要跟著手指
        var s = q.n > 1 && d0 > 24 && d > 24 ? d0 / d : 1, f = (old - lo) / len, g = (now - lo) / len;
        if (flip) { f = 1 - f; g = 1 - g; }
        return [f - g * s, f + (1 - g) * s];
      };
      zoom(p, one(q.x, was.x, q.dx, was.dx, b.x, b.w, false), one(q.y, was.y, q.dy, was.dy, b.y, b.h, true));
      was = q;
    }, { passive: false });
    cv.addEventListener('touchend', function (e) {
      var now = Date.now(), t = e.changedTouches[0], m = spot(t);
      if (e.touches.length) { was = pose(e); return; }
      if (was && was.n === 1 && Math.abs(m[0] - was.x) + Math.abs(m[1] - was.y) < 10) { if (now - tap < 320) { reset(p); tap = 0; e.preventDefault(); } else tap = now; }
      was = null; setTimeout(function () { p.hold(); }, 60);
    });
  }
  function csv(a, bar) {
    function q(v) { v = String(v === null || v === undefined ? '' : v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
    var out = [], real = a.lines.filter(function (L) { return !L.quiet; });
    if (real.length) { out.push(['線', a.xlabel || 'x', a.ylabel || 'y'].map(q).join(',')); real.forEach(function (L, i) { var n = q(L.label || '線 ' + (i + 1)); for (var j = 0; j < L.x.length; j++) out.push([n, L.x[j] === null ? '' : L.x[j], L.y[j] === null ? '' : L.y[j]].join(',')); }); }
    a.maps.forEach(function (m) {
      if (out.length) out.push('');
      out.push([a.xlabel || 'x', a.ylabel || 'y', bar || 'z'].map(q).join(','));
      for (var j = 0; j < m.ny; j++) for (var i = 0; i < m.nx; i++) { var z = m.z[j * m.nx + i]; out.push([+((edge(m, 'x', i) + edge(m, 'x', i + 1)) / 2).toPrecision(7), +((edge(m, 'y', j) + edge(m, 'y', j + 1)) / 2).toPrecision(7), z === null ? '' : z].join(',')); }
    });
    return out.join('\r\n');
  }
  function download(name, text) {
    var b = new Blob(['\ufeff' + text], { type: 'text/csv;charset=utf-8' });
    if (window.navigator && navigator.msSaveBlob) { navigator.msSaveBlob(b, name); return; }
    var a = el('a', '', document.body); a.href = URL.createObjectURL(b); a.download = name; a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); document.body.removeChild(a); }, 500);
  }

  all.forEach(function (a, i) {
    if (a.kind !== 'axes') return;
    a.xl = a.xlim.slice(); a.yl = a.ylim.slice(); a.off = {};
    if (a.twin !== null) { var m = mains.filter(function (p) { return p.id === a.twin; })[0]; if (m) { m.axes.push(a); var o = m.outer, x1 = Math.max(o[0] + o[2], a.outer[0] + a.outer[2]), y1 = Math.max(o[1] + o[3], a.outer[1] + a.outer[3]), x0 = Math.min(o[0], a.outer[0]), y0 = Math.min(o[1], a.outer[1]); m.outer = [x0, y0, x1 - x0, y1 - y0]; return; } }
    mains.push({ id: i, axes: [a], outer: a.outer.slice(), box0: a.box, cv: null, live: false, at: null, box: null, bar: a.bar });
  });
  mains.sort(function (p, q) { return q.box0[2] * q.box0[3] - p.box0[2] * p.box0[3]; });      // 大的在下面：小圖蓋在上面，滑鼠點得到
  mains.forEach(function (p) { p.cv = el('canvas', 'ltapn', wrap); listen(p); if ('ontouchstart' in window || (window.navigator && navigator.maxTouchPoints)) touch(p); });
  var legends = root.querySelector('.ltalegend'), tools = root.querySelector('.ltatools');
  var names = [];                                                    // 名稱、顏色一樣的（上下兩張都有的同一筆）只寫一次，一起開關
  all.forEach(function (a) {
    if (a.kind === 'axes') a.lines.forEach(function (L) {
      if (!L.label) return;
      var col = L.line ? L.color : (L.face || L.edge || L.color), key = L.label + '|' + col, n = names.filter(function (q) { return q.key === key; })[0];
      if (!n) names.push(n = { key: key, col: col, label: L.label, line: L.line, of: [] });
      n.of.push([a, L.g]);
    });
  });
  if (legends && names.length) {
    var row = el('div', 'ltalg', legends);
    names.forEach(function (n) {
      var it = el('span', '', row), sw = el('i', n.line ? '' : 'dot', it), off = false;
      sw.style.background = n.col; it.appendChild(document.createTextNode(n.label)); it.title = '點一下開／關這一條';
      it.onclick = function () { off = !off; n.of.forEach(function (q) { q[0].off[q[1]] = off; }); it.className = off ? 'off' : ''; refresh(); };
    });
  }
  var got = all.filter(function (a) { return a.kind === 'axes' && (a.maps.length || a.lines.some(function (L) { return !L.quiet; })); });
  if (tools) got.forEach(function (a, i) {
    var b = el('button', '', tools); b.type = 'button'; b.textContent = '⬇ 下載 CSV' + (got.length > 1 ? '（子圖 ' + (i + 1) + (a.ylabel ? '：' + a.ylabel : '') + '）' : '');
    b.title = '這張子圖的資料（每條線的 x、y；色圖的 x、y、z）存成 CSV，Excel 打得開';
    b.onclick = function () { download((S.title || 'figure').replace(/[\\/:*?"<>|]/g, '_') + (got.length > 1 ? '_' + (i + 1) : '') + '.csv', csv(a, a.bar)); };
  });
  window.addEventListener('resize', layout); if (!img.complete) img.addEventListener('load', layout);
  layout();
  return { layout: layout, mains: mains, csv: csv, zoom: zoom, reset: reset };
}
"""

CSS = (".ltaroot{position:relative}.ltafig{position:relative;width:100%;line-height:0}.ltafig img{width:100%;height:auto;display:block}"
       ".ltapn{position:absolute;cursor:crosshair}.ltatip{position:absolute;display:none;background:#111827;color:#fff;line-height:1.45;"
       "font-size:12px;padding:4px 8px;border-radius:6px;white-space:pre;pointer-events:none;z-index:9;box-shadow:0 4px 14px rgba(17,24,39,.25)}"
       ".ltalg{display:flex;flex-wrap:wrap;font-size:12px;line-height:1.5;margin:6px 0}.ltalg span{cursor:pointer;-webkit-user-select:none;-ms-user-select:none;user-select:none;margin:0 14px 4px 0}"
       ".ltalg i{display:inline-block;width:16px;height:3px;margin-right:5px;vertical-align:middle;border-radius:2px}.ltalg i.dot{width:8px;height:8px;border-radius:50%}"
       ".ltalg .off{opacity:.35;text-decoration:line-through}.ltatools button{font:inherit;font-size:12px;margin:4px 8px 4px 0;"
       "padding:4px 10px;border:1px solid #cbd5e1;border-radius:6px;background:#f8fafc;color:#1f2937;cursor:pointer}"
       ".ltatools button:hover{background:#eef2ff;border-color:#6366f1}@media print{.ltatools,.ltalegend,.ltatip,.ltapn,.ltahow{display:none!important}}")

HOW = "滑鼠移上去看數值 · 滾輪縮放（Shift：只縮 Y、Alt：只縮 X）· 拖曳框選放大 · 右鍵（或 Shift）拖曳平移 · 點兩下回到原本 · 點圖例開關線（手機：點一下看數值、兩指縮放、放大後一指拖、快點兩下回到原本）"


def in_script(data):
    """dict → 可以放在 <script type='application/json'> 裡的文字。"""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def block(spec, png, alt="", bare=False):
    """一張圖那一塊（圖片＋資料＋圖例和按鈕的位置；bare：不要圖例和按鈕，簡報用）；網頁最後要有 JS 和 START。"""
    src = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return (f"<div class='ltaroot'><div class='ltafig'><img src='{src}' alt='{html.escape(alt or spec['title'] or '圖', quote=True)}'></div>"
            + ("" if bare else "<div class='ltalegend'></div><div class='ltatools'></div>") + "<div class='ltatip'></div>"
            f"<script type='application/json' class='ltaspec'>{in_script(spec)}</script></div>")


START = ("(function(){var r=document.querySelectorAll('.ltaroot');window.ltaFigures=[];for(var i=0;i<r.length;i++){try{window.ltaFigures.push("
         "ltaFigure(r[i],JSON.parse(r[i].querySelector('.ltaspec').textContent)))}catch(e){if(window.console)console.error(e);window.ltaFigures.push(null)}}})();")


def to_html(fig, title="", note=""):
    """圖 → 一整個 .html 檔的文字。"""
    spec = figure_spec(fig, title)
    e = html.escape
    t = spec["title"] or title or "LowTempAnalysis 圖"
    return ("<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{e(t)}</title><style>"
            "body{font-family:'Microsoft JhengHei','PingFang TC','Noto Sans TC',sans-serif;margin:16px auto;max-width:1200px;"
            "color:#1f2937;background:#fff;padding:0 12px}h1{font-size:18px;margin:0 0 2px}.sub{color:#6b7280;font-size:12px;margin-bottom:8px}"
            f"{CSS}</style></head><body><h1>{e(t)}</h1><div class='sub'>{e(note)}<span class='ltahow'>　{HOW}</span></div>"
            f"{block(spec, picture(fig), t)}<script>{JS}\n{START}</script></body></html>")
