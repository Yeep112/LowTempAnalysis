"""把好幾張論文圖拼成一張：(a) 照片 (b) IV (c) 色圖…（v2.195.0，使用者 2026-12-29）。

做法：每一格各自是一張 paperfig.Paper（各自的 matplotlib 圖），大小就是那一格的公分數；整張是一張空的圖，畫的時候把每一格的圖搬到它的位置、
用同一個畫筆畫上去 —— 不是貼圖片，所以存 PDF、SVG 還是向量、字還是字。
  · 對齊：先問每一格的字要佔多寬，同一欄的左邊、同一列的上下取最大的，再排一次 → 旁邊的框上下左右對齊。
  · 每一格自己的設定照舊（顏色、範圍、圖例…）；COMMON 這些（字型、大小、框線、刻度）整張用同一組。
這個檔不碰 Tk；視窗在 sheet_ui.py。
"""
from __future__ import annotations

import json
import os
import re

import numpy as np
from matplotlib.artist import Artist
from matplotlib.figure import Figure

from . import paperfig as PF

FORMAT, SHEET_EXT = "lta-paper-sheet", ".sheet.json"
COMMON = ("font", "label", "tick", "legend", "letter", "letters", "letter_at", "letter_bold", "bold", "italic", "lang", "frame", "frame_lw", "tick_dir", "tick_len", "tick_w",
          "mirror", "minor", "grid", "lw", "legend_frame", "runs", "dpi", "transparent")
WHOLE = ("letters", "letter", "letter_at", "letter_bold", "dpi", "transparent")      # 就算每一格用自己的樣式，這些也是整張的事
SHEET = dict(w=17.8, cols=2, heights="", gap_x=0.35, gap_y=0.35, align=True, one_style=True, one_colour=True)
MOST = 12
PICTURES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")


def sheet_of(data=None):
    """補齊、丟掉看不懂的。"""
    d = data if isinstance(data, dict) else {}
    out = dict(SHEET)
    for k, v in d.items():
        if k in SHEET and isinstance(SHEET[k], bool):
            out[k] = bool(v)
        elif k in SHEET and isinstance(SHEET[k], (int, float)):
            try:
                out[k] = type(SHEET[k])(float(v))
            except (TypeError, ValueError, OverflowError):
                pass
        elif k in SHEET and isinstance(v, str):
            out[k] = v
    out["w"], out["cols"] = float(np.clip(out["w"], 3.0, 60.0)) if np.isfinite(out["w"]) else 17.8, int(np.clip(out["cols"], 1, 6))
    for k in ("gap_x", "gap_y"):
        out[k] = float(np.clip(out[k], 0.0, 5.0)) if np.isfinite(out[k]) else 0.35
    st = PF.spec_of(d.get("style"))
    out["style"] = {k: st[k] for k in COMMON}
    out["cells"], used = [], set()
    for c in (d.get("cells") if isinstance(d.get("cells"), list) else [])[:MOST]:
        if isinstance(c, dict) and (c.get("name") or c.get("image")):
            k = c.get("id") if isinstance(c.get("id"), int) and c.get("id") not in used else max(used | {0}) + 1      # 換順序、復原的時候認得是哪一格
            used.add(k)
            crop = c.get("crop") if isinstance(c.get("crop"), (list, tuple)) and len(c["crop"]) == 4 else (0, 0, 0, 0)
            out["cells"].append(dict(id=k, name=str(c.get("name") or ""), image=os.path.basename(str(c.get("image") or "")), cs=int(np.clip(_int(c.get("cs")), 1, 6)), rs=int(np.clip(_int(c.get("rs")), 1, 6)),
                                     aspect=_part(c.get("aspect"), 10), crop=[_part(x, 95) for x in crop], spec=PF.spec_of(c["spec"]) if isinstance(c.get("spec"), dict) else None))
    return out


def _part(v, top):
    try:
        v = float(v or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return float(np.clip(v, 0, top)) if np.isfinite(v) else 0.0


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError, OverflowError):
        return 1


def flow(cells, cols):
    """照順序放進格子：[(列, 欄, 佔幾欄, 佔幾列)]，前面的空格先補滿。回傳 (位置, 總共幾列)。"""
    used, out = set(), []
    for c in cells:
        cs, rs = min(c["cs"], cols), c["rs"]
        r = 0
        while True:
            at = next((k for k in range(cols - cs + 1) if not any((r + i, k + j) in used for i in range(rs) for j in range(cs))), None)
            if at is not None:
                break
            r += 1
        used |= {(r + i, at + j) for i in range(rs) for j in range(cs)}
        out.append((r, at, cs, rs))
    return out, max((r + rs for r, _c, _cs, rs in out), default=0)


def heights_of(text, n, auto):
    v = []
    for x in re.split(r"[:：,，;；\s]+", str(text or "").strip()):
        try:
            h = float(x)
        except ValueError:
            continue
        if 0.5 <= h <= 60:
            v.append(h)
    return (v + [v[-1] if v else auto] * n)[:n]


class Picture:
    """一格放照片（光學影像、示意圖）。和 Paper 一樣可以 apply、量邊、檢查。"""

    def __init__(self, path):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        self.whole = self.pixels = np.asarray(_photo(path))
        self.fig = Figure(figsize=(3, 3), dpi=100)
        FigureCanvasAgg(self.fig)
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_axis_off()
        self.crop = None
        self.groups, self.least, self.margins, self.lettered, self.spec, self._mine = [None], None, None, True, PF.spec_of(), []
        self.cut((0, 0, 0, 0))

    def cut(self, crop):
        """裁掉左、上、右、下各百分之幾。"""
        crop = tuple(crop)
        if crop == self.crop:
            return False
        self.crop = crop
        h, w = self.whole.shape[:2]
        x0, y0 = int(w * crop[0] / 100), int(h * crop[1] / 100)
        x1, y1 = max(w - int(w * crop[2] / 100), x0 + 2), max(h - int(h * crop[3] / 100), y0 + 2)
        self.pixels = self.whole[y0:y1, x0:x1] if min(x1 - x0, y1 - y0) >= 2 and x0 < w - 2 and y0 < h - 2 else self.whole
        for im in list(self.ax.images):
            im.remove()
        self.ax.imshow(self.pixels, interpolation="none", aspect="auto")
        self.ax.set_axis_off()
        return True

    def apply(self, data):
        spec = self.spec = PF.spec_of(data)
        for a in self._mine:
            a.remove()
        self._mine = []
        W, H = spec["w"] / 2.54, (spec["h"] or spec["w"] * self.pixels.shape[0] / self.pixels.shape[1]) / 2.54
        em = spec["letter"] / 72
        out = spec["letter_at"] == "out" and spec["letters"] in PF.LETTERS[1:]
        L, R, B, Tp = 0.035, 0.035, 0.035, 0.035 + (1.05 * em if out else 0.0)
        self.margins = (L, R, B, Tp)
        if self.least:
            B, Tp = max(B, self.least[2]), max(Tp, self.least[3])   # 上下和同一列的框對齊；左右不用留（照片沒有刻度）
        self.fig.set_size_inches(W, H, forward=False)
        w, h = max(W - L - R, 0.1), max(H - B - Tp, 0.1)
        k = min(w / self.pixels.shape[1], h / self.pixels.shape[0])
        pw, ph = self.pixels.shape[1] * k, self.pixels.shape[0] * k
        box = [(L + (w - pw) / 2) / W, (B + (h - ph)) / H, pw / W, ph / H]
        self.ax.set_position(box)
        self.boxes = [(pw, ph)]
        if self.lettered and spec["letters"] in PF.LETTERS[1:]:
            with PF.paper_rc(spec) as fam:
                up = self.ax.get_position()
                x, y = up.x0 + (0.45 * em / W if not out else -0.0), up.y1 + ((-0.35 if not out else 0.15) * em) / H
                corner = self.pixels[: max(self.pixels.shape[0] // 8, 1), : max(self.pixels.shape[1] // 8, 1)].mean(axis=(0, 1)) @ [0.299, 0.587, 0.114]
                t = self.fig.text(x, y, PF.Paper._letter_text(self, 0, spec), ha="left", va="bottom" if out else "top", fontsize=spec["letter"], fontweight="bold" if spec["letter_bold"] else "normal",
                                  color="white" if corner < 128 and not out else "black", zorder=20)
                t.set_fontfamily(fam)
                self._mine.append(t)
        return self

    def problems(self):
        w, h = self.boxes[0]
        dpi = min(self.pixels.shape[1] / w, self.pixels.shape[0] / h)
        return [f"照片只有 {dpi:.0f} dpi：期刊一般要 300 以上"] if dpi < 250 else []

    def hit(self, _x, _y):
        return None


class Blank:
    """圖板上已經沒有的那一格：灰的，寫名字。"""

    def __init__(self, name):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        self.name = name
        self.fig = Figure(figsize=(3, 3), dpi=100)
        FigureCanvasAgg(self.fig)
        self.fig.text(0.5, 0.5, f"{name} ?", ha="center", va="center", fontsize=9, color="#888888")
        self.groups, self.least, self.margins, self.lettered, self.spec = [None], None, (0.0, 0.0, 0.0, 0.0), True, PF.spec_of()

    def apply(self, data):
        self.spec = PF.spec_of(data)
        self.fig.set_size_inches(self.spec["w"] / 2.54, (self.spec["h"] or self.spec["w"]) / 2.54, forward=False)
        return self

    def problems(self):
        return ["圖板上已經沒有這張（改名或移除了）"]

    def hit(self, _x, _y):
        return None


def _photo(path, most=3000):
    """讀照片：照手機記的方向轉正；太大的縮小（四千萬像素存進 PDF 只會變大，不會變清楚）。"""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        im.thumbnail((most, most))
        return im


def bring(path, folder):
    """把選的照片放進論文圖板的資料夾（只有影像本身：手機寫在照片裡的位置、時間、機型都不帶過去）。回傳檔名。"""
    from ..core.common import safe_name
    os.makedirs(folder, exist_ok=True)
    im = _photo(path)
    clean = im.copy()
    clean.info = {}
    stem, ext = os.path.splitext(os.path.basename(path))
    ext = ".jpg" if ext.lower() in (".jpg", ".jpeg") else ".png"
    base = "photo_" + (safe_name(stem) or "1")
    n, name = 1, base + ext
    while os.path.exists(os.path.join(folder, name)):
        n += 1
        name = f"{base}_{n}{ext}"
    clean.save(os.path.join(folder, name), **({"quality": 95} if ext == ".jpg" else {}))
    return name


class _Cell(Artist):
    """整張圖上的一格：把那一格的圖搬到它的位置畫。"""

    def __init__(self, kid, box):
        super().__init__()
        self.kid, self.box = kid, box                             # box = 左、下、寬、高（吋）

    def draw(self, renderer):
        fig, (x, y, w, h) = self.kid.fig, self.box
        was = fig.bbox_inches.get_points().copy()
        fig.patch.set_visible(False)
        fig.suppressComposite = True
        fig.bbox_inches.set_points(np.array([[x, y], [x + w, y + h]]))
        try:
            with PF.paper_rc(self.kid.spec):
                fig.draw(renderer)
        finally:
            fig.bbox_inches.set_points(was)
            fig.patch.set_visible(True)


class Page(Figure):
    """整張：自己換解析度的時候（存 PDF、色圖轉成影像），每一格也要跟著換。"""

    def __init__(self, *a, **kw):
        self._lta_kids = []
        super().__init__(*a, **kw)

    def _set_page_dpi(self, dpi, forward=True):
        Figure._set_dpi(self, dpi, forward)
        for k in self._lta_kids:
            k.fig._set_dpi(dpi, forward=False)
    dpi = property(Figure._get_dpi, _set_page_dpi)


class Sheet:
    """kids：和 cells 一樣長的 Paper / Picture / Blank（換順序、少一格就換一份 kids 再 apply）。
    kid.base = 圖板上那張自己的設定；cell["spec"] = 在拼圖裡另外改過的（None = 跟著圖板）。"""

    def __init__(self, kids=()):
        self.kids, self.page = list(kids), None

    def _own(self, sheet, cell, kid, w, h, start):
        st = sheet["style"]
        spec = PF.spec_of({**(cell["spec"] or getattr(kid, "base", None) or {}), **{k: st[k] for k in (COMMON if sheet["one_style"] else WHOLE)}})
        spec.update(w=w, h=h, letter_start=start)
        spec["aspect"] = float(cell.get("aspect") or 0.0)         # 一格就是一格：框填滿；要方形另外指定
        return spec

    def apply(self, data):
        sheet = self.sheet = data if "style" in data and "cells" in data else sheet_of(data)
        cells, cols = sheet["cells"], sheet["cols"]
        at, rows = flow(cells, cols)
        cw = (sheet["w"] - sheet["gap_x"] * (cols - 1)) / cols
        hs = heights_of(sheet["heights"], rows, max(0.72 * cw, 2.0))
        size = [(cs * cw + (cs - 1) * sheet["gap_x"], sum(hs[r:r + rs]) + (rs - 1) * sheet["gap_y"]) for r, _c, cs, rs in at]
        specs, n = [], 0
        for kid, cell, (w, h) in zip(self.kids, cells, size):
            kid.lettered = True
            if isinstance(kid, Picture) and kid.cut(cell["crop"]):
                forget(kid)
            specs.append(self._own(sheet, cell, kid, w, h, chr(97 + n % 26)))
            n += len(kid.groups)
        self.specs = specs
        self._mates(sheet)
        # 先各自排一次，看字要佔多寬
        for k, (kid, spec) in enumerate(zip(self.kids, specs)):
            sig = json.dumps(spec, sort_keys=True) + str(getattr(kid, "mates", ""))
            if getattr(kid, "_natural", ("",))[0] != sig:
                kid.least = None
                kid.apply(spec)
                kid._natural, kid._last = (sig, kid.margins), (sig, None)
        least = [None] * len(self.kids)
        if sheet["align"] and len(self.kids) > 1:
            m = [k._natural[1] for k in self.kids]
            side = lambda i, key, me: max(m[j][i] for j in range(len(m)) if key(j) == key(me) and not (i < 2 and isinstance(self.kids[j], Picture))) if not isinstance(self.kids[me], Picture) or i > 1 else m[me][i]      # noqa: E731
            least = [(side(0, lambda j: at[j][1], k), side(1, lambda j: at[j][1] + at[j][2], k), side(2, lambda j: at[j][0] + at[j][3], k), side(3, lambda j: at[j][0], k)) for k in range(len(m))]
        for k, (kid, spec) in enumerate(zip(self.kids, specs)):
            sig = (json.dumps(spec, sort_keys=True) + str(getattr(kid, "mates", "")), least[k])
            if kid._last != sig:
                kid.least = least[k]
                kid.apply(spec)
                kid._last = sig
        H = sum(hs) + sheet["gap_y"] * (rows - 1) if rows else 3.0
        if self.page is None:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            self.page = Page(figsize=(sheet["w"] / 2.54, H / 2.54), dpi=100, facecolor="white")
            FigureCanvasAgg(self.page)
        page = self.page
        page.set_size_inches(sheet["w"] / 2.54, H / 2.54, forward=False)
        for a in list(page.artists):
            a.remove()
        page._lta_kids = self.kids
        self.rects = []
        for kid, (r, c, _cs, _rs), (w, h) in zip(self.kids, at, size):
            x, y = c * (cw + sheet["gap_x"]), H - sum(hs[:r]) - r * sheet["gap_y"] - h
            self.rects.append((x, y, w, h))
            page.add_artist(_Cell(kid, (x / 2.54, y / 2.54, w / 2.54, h / 2.54)))
        page.dpi = page.dpi                                       # 新的格子換到一樣的解析度
        self.H = H
        return self

    def _mates(self, sheet):
        """同一個溫度（磁場）在每一格同一個顏色：把每一格有的值湊在一起給它們排顏色。"""
        have = []
        for kid, spec in zip(self.kids, self.specs):
            got = PF.values([n for n, _c in kid.curves() if not (spec["curves"].get(n) or {}).get("hide")]) if isinstance(kid, PF.Paper) else []
            have.append({v for v in got if v})
        for k, kid in enumerate(self.kids):
            if isinstance(kid, PF.Paper):
                units = {u for u, _x in have[k]}
                rest = {v for j, h in enumerate(have) if j != k for v in h if v[0] in units} if sheet["one_colour"] else set()
                kid.mates = tuple(sorted(rest | have[k])) if rest else ()

    def size_cm(self):
        return float(self.sheet["w"]), float(self.H)

    def letters(self, k):
        """第 k 格的編號：(b)，或好幾張子圖 (d)–(e)。"""
        st, n = self.sheet["style"]["letters"], sum(len(x.groups) for x in self.kids[:k])
        if st not in PF.LETTERS[1:]:
            return f"{k + 1}."
        a, b = (PF.Paper._letter_text(self, i, {**self.sheet["style"], "letter_start": "a"}) for i in (n, n + len(self.kids[k].groups) - 1))
        return a if a == b else f"{a}–{b}"

    def problems(self):
        out = []
        for k, kid in enumerate(self.kids):
            out += [f"{self.name(k)}：{x}" for x in kid.problems() if "超過一頁" not in x and "代替" not in x]
        if self.H > 24:
            out.append(f"整張高 {self.H:.0f} cm，超過一頁（約 24 cm）")
        font, sub = PF.font_of(self.sheet["style"]["font"])
        if sub:
            out.append(f"這台電腦沒有 {self.sheet['style']['font']}，先用 {font} 代替")
        return out

    def name(self, k):
        return title_of(self.sheet["cells"][k])

    def hit(self, fx, fy):
        """點在整張的哪裡（0–1）→ (第幾格, 那一格裡點到什麼)；空的地方 → None。"""
        x, y = fx * self.sheet["w"], fy * self.H
        for k, (x0, y0, w, h) in enumerate(self.rects):
            if x0 <= x <= x0 + w and y0 <= y <= y0 + h:
                return k, self.kids[k].hit((x - x0) / w, (y - y0) / h)
        return None

    def save(self, path, dpi=None):
        st = self.sheet["style"]
        kw = dict(dpi=int(dpi or st["dpi"]))
        kw.update(transparent=True) if st["transparent"] else kw.update(facecolor="white")
        low = str(path).lower()
        if low.endswith((".tif", ".tiff")):
            kw["pil_kwargs"] = {"compression": "tiff_lzw"}
        with PF.paper_rc(PF.spec_of(st)):
            self.page.savefig(path, **kw)
        self.page.dpi = 100
        w, h = self.size_cm()
        return f"{w:.1f} × {h:.1f} cm" + ("，向量" if low.endswith((".pdf", ".svg", ".eps")) else f"，{kw['dpi']} dpi")


def forget(kid):
    """這一格在別的地方改過了（「改這張…」）：下次重新排。"""
    kid._natural, kid._last = ("",), None


# ---------------------------------------------------------------- 檔案
def write(folder, name, sheet):
    data = {"format": FORMAT, "version": 1, **sheet}
    p = os.path.join(folder, name + SHEET_EXT)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)
    return p


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return sheet_of(d) if isinstance(d, dict) and d.get("format") == FORMAT else None
    except (OSError, ValueError):
        return None


def sheets(folder):
    """圖板上拼好的：[{name, sheet, png, pdf, t, parts}]。"""
    out = []
    if folder and os.path.isdir(folder):
        for f in sorted(os.listdir(folder)):
            d = read(os.path.join(folder, f)) if f.endswith(SHEET_EXT) else None
            if d:
                name = f[:-len(SHEET_EXT)]
                out.append(dict(name=name, sheet=os.path.join(folder, f), png=os.path.join(folder, name + ".png"), pdf=os.path.join(folder, name + ".pdf"), t=os.path.getmtime(os.path.join(folder, f)),
                                parts=[title_of(c) for c in d["cells"]]))
    return out


def tidy(folder, images):
    """這些照片的複本已經沒有哪一張拼圖在用 → 刪掉（原本的照片在使用者自己的地方，不動）。"""
    if not images or not os.path.isdir(folder):
        return
    all_ = [read(os.path.join(folder, f)) for f in os.listdir(folder) if f.endswith(SHEET_EXT)]
    if None in all_:                                              # 有一張讀不到（同步中、被鎖住）：不知道它有沒有在用，都不刪
        return
    used = {c["image"] for d in all_ for c in d["cells"]}
    for name in images:
        if name.startswith("photo_") and name not in used:
            try:
                os.remove(os.path.join(folder, os.path.basename(name)))
            except OSError:
                pass


def title_of(cell):
    """這一格叫什麼：圖板上的名字；照片 → 原本的檔名。"""
    return cell["name"] or "照片 " + re.sub(r"^photo_", "", os.path.splitext(cell["image"])[0])
