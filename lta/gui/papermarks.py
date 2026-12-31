"""拼圖上自己加的東西：文字、編號、箭頭、線、方框、圓、比例尺（v2.197.0，使用者 2026-12-29）。

  · 放在某一格上面的跟著那一格走：格子搬家、放大，它也在同一個地方（照片裁掉一邊也是，記的是在整張照片的哪裡）。
  · 畫成向量，字型和整張一樣。比例尺的長度由照片的倍率（一個像素幾 μm）算，不是自己拉的。
座標：跟著格子的 = 在那個框裡的比例（0–1，左上角是 0），沒有跟的 = 整張的公分（左上角是 0）。這個檔不碰 Tk。
"""
from __future__ import annotations

import numpy as np

from ..core import mathsafe as MS
from . import paperfig as PF

KINDS = {"text": "文字", "num": "編號", "arrow": "箭頭", "line": "線", "box": "方框", "oval": "圓", "bar": "比例尺"}
TWO = ("arrow", "line", "box", "oval")                         # 有兩個點的
MARK = dict(kind="text", on=0, x=0.0, y=0.0, x2=0.0, y2=0.0, text="", size=0.0, color="", lw=0.0, bold=False, dash=False, both=False, fill="", turn=0.0, um=10.0)
MOST = 80
LW = {"arrow": 1.0, "line": 1.0, "box": 1.0, "oval": 1.0, "bar": 2.5}


def marks_of(data, cells):
    """補齊、丟掉看不懂的；跟著的那一格不在了 → 一起拿掉。cells = {編號}。"""
    out, used = [], set()
    for m in (data if isinstance(data, list) else [])[:MOST]:
        if not isinstance(m, dict) or m.get("kind") not in KINDS:
            continue
        d = dict(MARK)
        for k, v in m.items():
            if k not in MARK:
                continue
            if isinstance(MARK[k], bool):
                d[k] = bool(v)
            elif isinstance(MARK[k], (int, float)):
                try:
                    v = float(v)
                    d[k] = type(MARK[k])(v) if np.isfinite(v) else MARK[k]
                except (TypeError, ValueError, OverflowError):
                    pass
            elif isinstance(v, str):
                d[k] = v[:400]
        for k in ("x", "y", "x2", "y2"):
            d[k] = float(np.clip(d[k], -100, 100))
        d["size"], d["lw"], d["um"] = float(np.clip(d["size"], 0, 80)), float(np.clip(d["lw"], 0, 20)), float(np.clip(d["um"], 0, 1e6)) or 10.0
        if d["on"] and d["on"] not in cells:
            continue
        k = m.get("id") if isinstance(m.get("id"), int) and m.get("id") not in used else max(used | {0}) + 1
        used.add(k)
        out.append({"id": k, **d})
    return out


# ---------------------------------------------------------------- 位置
def to_page(m, x, y, spots):
    """自己的座標 → 整張的公分。spots = {格的編號: (左, 上, 寬, 高, (裁左, 裁上, 裁右, 裁下))}，裁掉多少是 0–1。"""
    s = spots.get(m["on"])
    if s is None:
        return x, y
    a, b, c, d = s[4]
    return s[0] + (x - a) / max(1 - a - c, 1e-6) * s[2], s[1] + (y - b) / max(1 - b - d, 1e-6) * s[3]


def from_page(on, X, Y, spots):
    s = spots.get(on)
    if s is None:
        return X, Y
    a, b, c, d = s[4]
    return a + (X - s[0]) / max(s[2], 1e-6) * (1 - a - c), b + (Y - s[1]) / max(s[3], 1e-6) * (1 - b - d)


def points(m, spots):
    """[(X, Y), (X2, Y2)]：整張的公分；只有一個點的 → 一個。"""
    out = [to_page(m, m["x"], m["y"], spots)]
    return out + [to_page(m, m["x2"], m["y2"], spots)] if m["kind"] in TWO else out


def under(X, Y, spots, order):
    """這個地方在哪一格的框裡（最上面那一格）；都不在 → 0。"""
    for k in reversed(order):
        x, y, w, h, _c = spots[k]
        if x <= X <= x + w and y <= Y <= y + h:
            return k
    return 0


def put(m, pts, spots, order):
    """搬到整張的這個地方：看現在在哪一格上面，換成跟著那一格。箭頭看尖的那一頭。"""
    X, Y = pts[-1] if m["kind"] in ("arrow", "line") else (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    m["on"] = m["on"] if m["kind"] == "bar" else under(X, Y, spots, order)      # 比例尺屬於那張照片：搬出去也還是它的
    m["x"], m["y"] = from_page(m["on"], *pts[0], spots)
    if m["kind"] in TWO:
        m["x2"], m["y2"] = from_page(m["on"], *pts[1], spots)


# ---------------------------------------------------------------- 比例尺
def nice(width_um):
    """照片寬這麼多 μm → 比例尺畫多長：大約四分之一寬以內的 1、2、5。"""
    best = 0.0
    top = max(width_um, 1e-9) / 4
    for e in range(-5, 7):
        for b in (1, 2, 5):
            v = b * 10.0 ** e
            if best < v <= top * 1.05:
                best = v
    return best or top


def length(um):
    """「10 μm」「500 nm」「1 mm」。"""
    return f"{um * 1000:.4g} nm" if um < 1 else f"{um / 1000:.4g} mm" if um >= 1000 else f"{um:.4g} μm"


def bar_cm(m, scale):
    """這條比例尺在整張上多長（cm）；照片還沒有量過倍率 → 0。scale = {格的編號: 一公分幾 μm}。"""
    s = scale.get(m["on"], 0.0)
    return m["um"] / s if s > 0 else 0.0


# ---------------------------------------------------------------- 畫
def _cjk(text):
    return any("⺀" <= ch <= "鿿" or "＀" <= ch <= "￯" for ch in text)


def _words(m, spec):
    s = m["text"] or (length(m["um"]) if m["kind"] == "bar" else "")
    return MS.drawable(PF.in_words(s) if spec["italic"] and not _cjk(s) else s)      # 中文放不進數學式：照原本的字


def draw(fig, marks, spots, H, spec, scale=None, ink=None, zorder=50):
    """畫到 fig（整張，大小已經設好）。H = 整張高（cm）；ink = {編號: 沒有指定顏色的時候用什麼}。要包在 paper_rc 裡。回傳 {編號: [artist]}。"""
    from matplotlib.patches import Ellipse, FancyArrowPatch, Rectangle
    from matplotlib.lines import Line2D
    from matplotlib.text import Text
    import matplotlib as mpl
    fam = mpl.rcParams["font.family"]
    tr, out, drew = fig.dpi_scale_trans, {}, []
    at = lambda X, Y: (X / 2.54, (H - Y) / 2.54)                                  # noqa: E731

    def words(m, X, Y, ha, va, size, color):
        s = _words(m, spec)
        t = Text(*at(X, Y), s, ha=ha, va=va, fontsize=size, color=color, fontweight="bold" if m["bold"] else "normal", rotation=m["turn"], rotation_mode="anchor", transform=tr)
        t.set_fontfamily([*[f for f in fam if f not in (fam[0], "DejaVu Sans")], fam[0]] if _cjk(s) and "$" not in s else fam)      # 有中文字：中文字型放前面（matplotlib 3.5 不會一個字一個字換）
        t.set_linespacing(1.15)
        return t
    for n, m in enumerate(marks):
        pts, kind = points(m, spots), m["kind"]
        color = m["color"] or (ink or {}).get(m["id"]) or "black"
        lw, size = m["lw"] or LW.get(kind, 1.0), m["size"] or spec["label"]
        a, ls = [], (0, (4, 2.5)) if m["dash"] else "-"
        X, Y = pts[0]
        if kind in ("text", "num"):
            if m["text"]:
                a.append(words(m, X, Y, "center" if kind == "num" else "left", "center" if kind == "num" else "top", size, color))
        elif kind == "bar":
            n_cm = bar_cm(m, scale or {})
            if n_cm:
                x0, y0 = at(X, Y)
                a.append(Rectangle((x0, y0 - lw / 72), n_cm / 2.54, lw / 72, facecolor=color, edgecolor="none", linewidth=0, transform=tr))
                a.append(words({**m, "turn": 0.0}, X + n_cm / 2, Y - 0.05, "center", "bottom", size, color))
        elif kind in ("arrow", "line"):
            (x0, y0), (x1, y1) = at(*pts[0]), at(*pts[1])
            if abs(x1 - x0) + abs(y1 - y0) > 1e-4:
                if kind == "line":
                    a.append(Line2D([x0, x1], [y0, y1], color=color, linewidth=lw, linestyle=ls, solid_capstyle="butt", transform=tr))
                else:
                    head = "head_length=0.62,head_width=0.26"
                    a.append(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle=("<|-|>," if m["both"] else "-|>,") + head, mutation_scale=6 + 4 * lw, linewidth=lw, linestyle=ls, color=color, shrinkA=0, shrinkB=0,
                                             joinstyle="miter", capstyle="butt", transform=tr))
        else:
            (x0, y0), (x1, y1) = at(*pts[0]), at(*pts[1])
            kw = dict(facecolor=m["fill"] or "none", edgecolor=color, linewidth=lw, linestyle=ls, transform=tr)
            a.append(Rectangle((min(x0, x1), min(y0, y1)), abs(x1 - x0), abs(y1 - y0), **kw) if kind == "box" else Ellipse(((x0 + x1) / 2, (y0 + y1) / 2), abs(x1 - x0), abs(y1 - y0), **kw))
        for k, art in enumerate(a):
            art.set_zorder(zorder + n + 0.1 * k)
            art.set_clip_on(False)
            fig.add_artist(art)
            drew.append(art)
        out[m["id"]] = a
    return out


def boxes(drawn, marks, spots, fig, H):
    """每一個在整張上佔多大：{編號: [左, 上, 寬, 高]}（cm）。"""
    ren, k = fig.canvas.get_renderer(), 2.54 / fig.dpi
    out = {}
    for m in marks:
        got = []
        for a in drawn.get(m["id"], ()):
            b = a.get_window_extent(ren)
            if np.isfinite(b.extents).all():
                got.append(b.extents)
        if got:
            g = np.array(got)
            x0, y0, x1, y1 = g[:, 0].min() * k, g[:, 1].min() * k, g[:, 2].max() * k, g[:, 3].max() * k
            out[m["id"]] = [x0, H - y1, x1 - x0, y1 - y0]
        else:                                                    # 空的文字、還沒量過倍率的比例尺：點得到就好
            X, Y = points(m, spots)[0]
            out[m["id"]] = [X, Y, 0.4, 0.4]
    return out


def hit(m, box, X, Y, spots, near=0.12):
    """點到了嗎（X、Y、near 都是 cm）。線、框點在線上才算；有填顏色的點裡面也算。"""
    if m["kind"] in ("arrow", "line"):
        (x0, y0), (x1, y1) = points(m, spots)
        dx, dy = x1 - x0, y1 - y0
        t = np.clip(((X - x0) * dx + (Y - y0) * dy) / max(dx * dx + dy * dy, 1e-12), 0, 1)
        return float(np.hypot(X - x0 - t * dx, Y - y0 - t * dy)) <= near + 0.05
    x, y, w, h = box
    if not (x - near <= X <= x + w + near and y - near <= Y <= y + h + near):
        return False
    if m["kind"] not in ("box", "oval") or m["fill"]:
        return True
    if m["kind"] == "box":
        return min(abs(X - x), abs(X - x - w), abs(Y - y), abs(Y - y - h)) <= near
    r = np.hypot((X - x - w / 2) / max(w / 2, 1e-6), (Y - y - h / 2) / max(h / 2, 1e-6))
    return abs(r - 1) * min(w, h) / 2 <= near


def name_of(m):
    """清單上寫什麼。"""
    s = m["text"] or (length(m["um"]) if m["kind"] == "bar" else "")
    s = s.replace("\n", " ")
    return KINDS[m["kind"]] + (f"：{s[:16]}{'…' if len(s) > 16 else ''}" if s else "")
