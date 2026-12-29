"""拼圖：把好幾張論文圖拼成一張 (a) 照片 (b) IV (c) 色圖…（v2.195.0，使用者 2026-12-29；自由擺、標註：v2.197.0）。

做法：每一格各自是一張 paperfig.Paper（各自的 matplotlib 圖），大小就是那一格的公分數；整張是一張空的圖，畫的時候把每一格的圖搬到它的位置、
用同一個畫筆畫上去 —— 不是貼圖片，所以存 PDF、SVG 還是向量、字還是字。
  · 對齊：先問每一格的字要佔多寬，同一欄的左邊、同一列的上下取最大的，再排一次 → 旁邊的框上下左右對齊。
  · 每一格自己的設定照舊（顏色、範圍、圖例…）；COMMON 這些（字型、大小、框線、刻度）整張用同一組。
  · 自由擺（mode="free"）：每一格記的是「框」在哪裡、多大（cell["box"]，公分），刻度數字和名稱長在框外面 → 字變大、數字變寬，框都不會跑掉。
  · 標註（文字、箭頭、比例尺…）在 papermarks.py，吸附、對齊在 papersnap.py。
  · 預覽：每一格各自畫成一張小圖記著（preview），搬位置只要重新疊，不用重畫。
這個檔不碰 Tk；視窗在 sheet_ui.py。
"""
from __future__ import annotations

import json
import os
import re

import numpy as np
from matplotlib.artist import Artist
from matplotlib.figure import Figure

from . import papermarks as PM, paperfig as PF, papersnap as SN

FORMAT, SHEET_EXT = "lta-paper-sheet", ".sheet.json"
COMMON = ("font", "label", "tick", "legend", "letter", "letters", "letter_at", "letter_bold", "bold", "italic", "lang", "frame", "frame_lw", "tick_dir", "tick_len", "tick_w",
          "mirror", "minor", "grid", "lw", "legend_frame", "runs", "dpi", "transparent")
WHOLE = ("letters", "letter", "letter_at", "letter_bold", "dpi", "transparent")      # 就算每一格用自己的樣式，這些也是整張的事
SHEET = dict(w=17.8, h=0.0, mode="grid", cols=2, widths="", heights="", gap_x=0.35, gap_y=0.35, align=True, snap=True, one_style=True, one_colour=True, caption="", caption_lang="en")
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
    out["mode"] = "free" if out["mode"] == "free" else "grid"
    out["h"] = float(np.clip(out["h"], 1.0, 60.0)) if np.isfinite(out["h"]) and out["h"] > 0 else 0.0      # 0 = 剛好包住（自由擺才用）
    st = PF.spec_of(d.get("style"))
    out["style"] = {k: st[k] for k in COMMON}
    out["cells"], used = [], set()
    for c in (d.get("cells") if isinstance(d.get("cells"), list) else [])[:MOST]:
        if isinstance(c, dict) and (c.get("name") or c.get("image")):
            k = c.get("id") if isinstance(c.get("id"), int) and c.get("id") not in used else max(used | {0}) + 1      # 換順序、復原的時候認得是哪一格
            used.add(k)
            crop = c.get("crop") if isinstance(c.get("crop"), (list, tuple)) and len(c["crop"]) == 4 else (0, 0, 0, 0)
            out["cells"].append(dict(id=k, name=str(c.get("name") or ""), image=os.path.basename(str(c.get("image") or "")), cs=int(np.clip(_int(c.get("cs")), 1, 6)), rs=int(np.clip(_int(c.get("rs")), 1, 6)),
                                     aspect=_part(c.get("aspect"), 10), crop=[_part(x, 95) for x in crop], box=_box(c.get("box")), z=int(np.clip(_num(c.get("z")), -99, 99)), back=bool(c.get("back", False)),
                                     letter=bool(c.get("letter", True)), um=float(np.clip(_num(c.get("um")), 0, 1e6)), spec=PF.spec_of(c["spec"]) if isinstance(c.get("spec"), dict) else None))
    out["marks"] = PM.marks_of(d.get("marks"), used)
    return out


def _num(v):
    try:
        v = float(v or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return v if np.isfinite(v) else 0.0


def _box(v):
    """自由擺的框 [左, 上, 寬, 高]（cm）；沒有、看不懂 → None（排的時候幫它找地方）。"""
    try:
        v = [float(x) for x in v]
    except (TypeError, ValueError):
        return None
    if len(v) != 4 or not np.isfinite(v).all():
        return None
    return [float(np.clip(v[0], -60, 100)), float(np.clip(v[1], -60, 200)), float(np.clip(v[2], SN.LEAST, 60)), float(np.clip(v[3], SN.LEAST, 60))]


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


def widths_of(text, cols, room):
    """每一欄多寬（cm）：「2:1」是比例；沒寫的那幾欄算 1。"""
    r = PF.Paper._ratios(text, cols)
    return [room * x / sum(r) for x in r]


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
        L, R, B, Tp = 0.035, 0.035, 0.035, 0.035 + (1.05 * em if out and self.lettered else 0.0)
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

    def __init__(self, kid, box, z=0):
        super().__init__()
        self.kid, self.box = kid, box                             # box = 左、下、寬、高（吋）
        self.set_zorder(1 + 0.1 * z)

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


def frame_of(kid):
    """這一格的框（好幾張子圖 = 全部包起來）在它自己裡面的哪裡：(左, 上, 寬, 高)，cm。"""
    W, H = (float(x) * 2.54 for x in kid.fig.get_size_inches())
    at = [kid.ax.get_position()] if isinstance(kid, Picture) else [g["main"].get_position() for g in kid.groups] if isinstance(kid, PF.Paper) else []
    if not at:
        return 0.0, 0.0, W, H
    x0, x1, y0, y1 = min(b.x0 for b in at), max(b.x1 for b in at), min(b.y0 for b in at), max(b.y1 for b in at)
    return x0 * W, (1 - y1) * H, (x1 - x0) * W, (y1 - y0) * H


def _paste(out, pix, x, y, back=False):
    """把一張有透明度的小圖疊到 out 的 (x, y)；超出去的不管。back = 下面先墊白的。"""
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + pix.shape[1], out.shape[1]), min(y + pix.shape[0], out.shape[0])
    if x1 <= x0 or y1 <= y0:
        return
    a, b = pix[y0 - y:y1 - y, x0 - x:x1 - x], out[y0:y1, x0:x1]
    k = a[..., 3:4].astype(np.uint32)
    b[...] = ((a[..., :3] * k + (255 if back else b) * (255 - k) + 127) // 255).astype(np.uint8)


class Sheet:
    """kids：和 cells 一樣長的 Paper / Picture / Blank（換順序、少一格就換一份 kids 再 apply）。
    kid.base = 圖板上那張自己的設定；cell["spec"] = 在拼圖裡另外改過的（None = 跟著圖板）。
    排好之後：rects = 每一格連字一起佔的（左、下、寬、高），frames = 框（左、上、寬、高），都是 cm；order = 從下面疊到上面的順序。"""

    def __init__(self, kids=()):
        self.kids, self.page, self.over = list(kids), None, None
        self.rects, self.frames, self.order, self.mark_boxes = [], [], [], {}

    def _own(self, sheet, cell, kid, w, h, start):
        st = sheet["style"]
        spec = PF.spec_of({**(cell["spec"] or getattr(kid, "base", None) or {}), **{k: st[k] for k in (COMMON if sheet["one_style"] else WHOLE)}})
        spec.update(w=w, h=h, letter_start=start)
        spec["aspect"] = float(cell.get("aspect") or 0.0) if sheet["mode"] == "grid" else 0.0      # 一格就是一格：框填滿；要方形另外指定。自由擺：框就是你拉的那個大小
        if not cell["letter"]:
            spec["letters"] = PF.LETTERS[0]
        return spec

    def apply(self, data):
        sheet = self.sheet = data if "marks" in data and "cells" in data and "style" in data else sheet_of(data)
        cells, free = sheet["cells"], sheet["mode"] == "free"
        for kid in self.kids:
            if not free and (getattr(kid, "bare", False) or getattr(kid, "capped", False)):      # 換回照格子排：X 軸回來
                kid.bare = kid.capped = False
                forget(kid)
        size = None if free else self._grid(sheet)
        specs, n = [], 0
        for k, (kid, cell) in enumerate(zip(self.kids, cells)):
            kid.lettered = True
            if isinstance(kid, Picture) and kid.cut(cell["crop"]):
                forget(kid)
            specs.append(self._own(sheet, cell, kid, *(size[k] if size else (8.0, 6.0)), chr(97 + n % 26)))
            n += len(kid.groups) if cell["letter"] else 0
        self.specs = specs
        self._mates(sheet)
        if free:
            self._place_free(sheet)
        else:
            self._place_grid(sheet, size)
        self.order = sorted(range(len(cells)), key=lambda k: (cells[k]["z"] if free else 0, k))
        self.spots = {c["id"]: (*f, tuple(x / 100 for x in c["crop"])) for c, f in zip(cells, self.frames)}
        self.scale = {c["id"]: c["um"] * kid.pixels.shape[1] / f[2] for c, kid, f in zip(cells, self.kids, self.frames) if isinstance(kid, Picture) and c["um"] and f[2] > 0}
        self._compose(sheet)
        return self

    # -------- 照格子排
    def _grid(self, sheet):
        """每一格多大 [(寬, 高)]。"""
        cells, cols = sheet["cells"], sheet["cols"]
        self._at, self._rows = flow(cells, cols)
        self._cw = widths_of(sheet["widths"], cols, sheet["w"] - sheet["gap_x"] * (cols - 1))
        self._hs = heights_of(sheet["heights"], self._rows, max(0.72 * sum(self._cw) / cols, 2.0))
        return [(sum(self._cw[c:c + cs]) + (cs - 1) * sheet["gap_x"], sum(self._hs[r:r + rs]) + (rs - 1) * sheet["gap_y"]) for r, c, cs, rs in self._at]

    def _place_grid(self, sheet, size):
        at, specs = self._at, self.specs
        # 先各自排一次，看字要佔多寬
        for kid, spec in zip(self.kids, specs):
            sig = json.dumps(spec, sort_keys=True) + str(getattr(kid, "mates", ""))
            if getattr(kid, "_natural", ("",))[0] != sig:
                kid.least = None
                self._do(kid, spec)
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
                self._do(kid, spec)
                kid._last = sig
        hs = self._hs
        self.H = sum(hs) + sheet["gap_y"] * (self._rows - 1) if self._rows else 3.0
        self.rects, self.frames = [], []
        for kid, (r, c, _cs, _rs), (w, h) in zip(self.kids, at, size):
            x, top = sum(self._cw[:c]) + c * sheet["gap_x"], sum(hs[:r]) + r * sheet["gap_y"]
            f = frame_of(kid)
            self.rects.append((x, self.H - top - h, w, h))
            self.frames.append((x + f[0], top + f[1], f[2], f[3]))

    # -------- 自由擺
    def _place_free(self, sheet):
        cells, new = sheet["cells"], []
        out = [None] * len(cells)
        for k, c in enumerate(cells):
            if c["box"] is None:
                new.append(k)
            else:
                out[k] = self._fit(k, c["box"])
        for k in new:                                             # 剛加進來的：幫它找一個空的地方
            kid = self.kids[k]
            n = len(kid.groups)
            size = (5.0, 5.0) if isinstance(kid, Picture) else (6.0, 4.5 if n == 1 else min(3.4 * n, 14.0))
            box = cells[k]["box"] = SN.spot([(cells[j]["box"], o) for j, o in enumerate(out) if o], sheet["w"], size)
            o = self._fit(k, box)
            box[0] += max(-o[0], 0.0) - max(min(o[0] + o[2] - sheet["w"], o[0]), 0.0)
            box[1] += max(-o[1], 0.0)
            out[k] = self._fit(k, box)
        below = {k: self._below(k, cells) for k, kid in enumerate(self.kids) if isinstance(kid, PF.Paper)}
        for k in below:                                           # 上下兩格的框貼在一起、X 軸一樣 → 上面那格不寫 X
            kid, now = self.kids[k], (below[k] is not None, k in below.values())
            if (kid.bare, kid.capped) != now:
                kid.bare, kid.capped = now
                out[k] = self._fit(k, cells[k]["box"])
        self.H = sheet["h"] or max([o[1] + o[3] for o in out] + [1.0])
        self.outer = out
        self.frames = [tuple(c["box"]) for c in cells]

    def _below(self, k, cells):
        """第 k 格下面緊貼著哪一格（框一樣寬、左邊對齊，X 軸的名稱、範圍都一樣）；沒有 → None。範圍不一樣的不能共用：X 照寫。"""
        a, up = cells[k]["box"], self.kids[k]
        one = up.groups[max(i for i, _rc in enumerate(up._grid(self.specs[k])))]["main"]
        for j, c in enumerate(cells):
            b, low = c["box"], self.kids[j]
            if j == k or not isinstance(low, PF.Paper) or max(abs(a[0] - b[0]), abs(a[2] - b[2])) > 0.03 or abs(a[1] + a[3] - b[1]) > 0.06:
                continue
            two = low.groups[0]["main"]
            if "3d" not in (getattr(one, "name", ""), getattr(two, "name", "")) and one.get_xscale() == two.get_xscale() and one.get_xlabel() == two.get_xlabel() and np.allclose(one.get_xlim(), two.get_xlim(), rtol=1e-6, atol=1e-12):
                return j
        return None

    def _fit(self, k, box):
        """框剛好是 box 那麼大 → 這一格連字一起要多大（框外面的字要多寬，排了才知道）。回傳連字一起的 [左, 上, 寬, 高]。"""
        kid, spec = self.kids[k], self.specs[k]
        if isinstance(kid, Picture):                              # 照片不能壓扁：高照寬算
            box[3] = box[2] * kid.pixels.shape[0] / kid.pixels.shape[1]
        want = (box[2], box[3])
        sig = (json.dumps({**spec, "w": 0, "h": 0}, sort_keys=True) + str(getattr(kid, "mates", "")) + str((getattr(kid, "bare", 0), getattr(kid, "capped", 0))), round(want[0], 4), round(want[1], 4))
        if getattr(kid, "_last", None) != sig:
            kid.least = None
            ex, ey = getattr(kid, "_extra", (0.18, 0.18) if isinstance(kid, Picture) else (1.7, 1.4))
            for _turn in range(5):
                spec.update(w=want[0] + ex, h=want[1] + ey)
                self._do(kid, spec)
                f = frame_of(kid)
                dx, dy = want[0] - f[2], want[1] - f[3]
                if abs(dx) < 0.004 and abs(dy) < 0.004:
                    break
                ex, ey = ex + dx, ey + dy
            kid._extra, kid._natural, kid._last = (spec["w"] - f[2], spec["h"] - f[3]), ("",), sig
            kid._framed = (f, spec["w"], spec["h"])
        f, spec["w"], spec["h"] = kid._framed
        if abs(f[2] - box[2]) > 0.02 or abs(f[3] - box[3]) > 0.02:      # 小到放不下字：用真的做得到的大小
            box[2], box[3] = f[2], f[3]
        w, h = (float(x) * 2.54 for x in kid.fig.get_size_inches())
        return [box[0] - f[0], box[1] - f[1], w, h]

    @staticmethod
    def _do(kid, spec):
        kid.apply(spec)
        kid._turn = getattr(kid, "_turn", 0) + 1                  # 預覽的小圖、檢查的結果都要重做

    # -------- 整張
    def _compose(self, sheet):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.patches import Rectangle
        if self.page is None:
            self.page = Page(figsize=(sheet["w"] / 2.54, 3.0), dpi=100, facecolor="white")
            FigureCanvasAgg(self.page)
        page, marks = self.page, sheet["marks"]
        self.ink = {m["id"]: self._ink(m) for m in marks if not m["color"]}
        for _turn in range(2):
            page.set_size_inches(sheet["w"] / 2.54, self.H / 2.54, forward=False)
            for a in list(page.artists):
                a.remove()
            with PF.paper_rc(PF.spec_of(sheet["style"])):
                drawn = PM.draw(page, marks, self.spots, self.H, sheet["style"], self.scale, self.ink)
                self.mark_boxes = PM.boxes(drawn, marks, self.spots, page, self.H)
            low = max([b[1] + b[3] for b in self.mark_boxes.values()], default=0.0)
            if sheet["mode"] != "free" or sheet["h"] or low <= self.H + 1e-6:
                break
            self.H = low + 0.05                                   # 標註比圖還低：整張跟著長
        if sheet["mode"] == "free":
            self.rects = [(o[0], self.H - o[1] - o[3], o[2], o[3]) for o in self.outer]
        page._lta_kids = self.kids
        for z, k in enumerate(self.order):
            box = tuple(v / 2.54 for v in self.rects[k])
            if sheet["mode"] == "free" and sheet["cells"][k]["back"]:
                page.add_artist(Rectangle(box[:2], box[2], box[3], facecolor="white", edgecolor="none", linewidth=0, transform=page.dpi_scale_trans, zorder=0.95 + 0.1 * z))
            page.add_artist(_Cell(self.kids[k], box, z))
        page.dpi = page.dpi                                       # 新的格子換到一樣的解析度

    def _ink(self, m):
        """沒有指定顏色的標註：放在暗的照片上用白的，其他用黑的。"""
        k = next((k for k, c in enumerate(self.sheet["cells"]) if c["id"] == m["on"]), None)
        if k is None or not isinstance(self.kids[k], Picture):
            return "black"
        x, y, w, h = self.frames[k]
        pts = PM.points(m, self.spots)
        n = PM.bar_cm(m, self.scale) if m["kind"] == "bar" else 0.0
        X0, X1 = min(p[0] for p in pts), max(p[0] for p in pts) + (n or (0.8 if m["kind"] == "text" else 0.0))
        Y0, Y1 = min(p[1] for p in pts) - (0.4 if m["kind"] == "bar" else 0.0), max(p[1] for p in pts) + (0.35 if m["kind"] == "text" else 0.0)
        px = self.kids[k].pixels
        r = [int(np.clip(v, 0, 1) * n_) for v, n_ in (((X0 - 0.1 - x) / w, px.shape[1]), ((X1 + 0.1 - x) / w, px.shape[1]), ((Y0 - 0.1 - y) / h, px.shape[0]), ((Y1 + 0.1 - y) / h, px.shape[0]))]
        part = px[r[2]:max(r[3], r[2] + 1), r[0]:max(r[1], r[0] + 1)]
        return "white" if part.size and part.reshape(-1, 3).mean(axis=0) @ [0.299, 0.587, 0.114] < 128 else "black"

    def tags(self, k):
        """第 k 格每張子圖的編號：["(b)", "(c)"]；不編號 → []。"""
        st, cells = self.sheet["style"], self.sheet["cells"]
        if not cells[k]["letter"] or st["letters"] not in PF.LETTERS[1:]:
            return []
        n = sum(len(x.groups) for x, c in zip(self.kids[:k], cells) if c["letter"])
        return [PF.Paper._letter_text(self, n + i, {**st, "letter_start": "a"}) for i in range(len(self.kids[k].groups))]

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
        """第 k 格的編號：(b)，或好幾張子圖 (d)–(e)；這一格不要編號 → 空的。"""
        cells, st = self.sheet["cells"], self.sheet["style"]["letters"]
        if not cells[k]["letter"]:
            return ""
        if st not in PF.LETTERS[1:]:
            return f"{k + 1}."
        got = self.tags(k)
        return got[0] if len(got) == 1 else f"{got[0]}–{got[-1]}"

    # -------- 預覽：每一格一張小圖，疊起來
    def _pixels(self, k, dpi):
        kid = self.kids[k]
        key = (getattr(kid, "_turn", 0), round(float(dpi), 3))
        if getattr(kid, "_pix", (None,))[0] != key:
            fig, was = kid.fig, kid.fig.dpi
            fig.set_dpi(dpi)
            fig.patch.set_visible(False)
            try:
                with PF.paper_rc(kid.spec):
                    fig.canvas.draw()
                    kid._pix = (key, np.array(fig.canvas.buffer_rgba()))
            finally:
                fig.patch.set_visible(True)
                fig.set_dpi(was)
        return kid._pix[1]

    def corner(self, k, dpi):
        """第 k 格在預覽上從哪個像素開始（左、上）。"""
        x, y, _w, h = self.rects[k]
        return int(round(x / 2.54 * dpi)), int(round((self.H - y - h) / 2.54 * dpi))

    def preview(self, dpi):
        """整張的影像（高 × 寬 × 3）。"""
        W, H = (max(int(round(v / 2.54 * dpi)), 1) for v in self.size_cm())
        out = np.full((H, W, 3), 255, np.uint8)
        for k in self.order:
            _paste(out, self._pixels(k, dpi), *self.corner(k, dpi), back=self.sheet["mode"] == "free" and self.sheet["cells"][k]["back"])
        if self.sheet["marks"]:
            _paste(out, self._top(dpi), 0, 0)
        return out

    def _top(self, dpi):
        """標註那一層（透明的）。"""
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        key = (json.dumps([self.sheet["marks"], self.sheet["style"]], sort_keys=True), str(self.spots), str(self.scale), self.size_cm(), round(float(dpi), 3))
        if self.over is None or self.over[0] != key:
            fig = Figure(figsize=[v / 2.54 for v in self.size_cm()], dpi=dpi)
            FigureCanvasAgg(fig)
            fig.patch.set_visible(False)
            with PF.paper_rc(PF.spec_of(self.sheet["style"])):
                PM.draw(fig, self.sheet["marks"], self.spots, self.H, self.sheet["style"], self.scale, self.ink)
                fig.canvas.draw()
                self.over = (key, np.array(fig.canvas.buffer_rgba()))
        return self.over[1]

    # -------- 檢查
    def problems(self):
        out = []
        for k, kid in enumerate(self.kids):
            turn = getattr(kid, "_turn", 0)
            if getattr(kid, "_bad", (None,))[0] != turn:
                kid._bad = (turn, kid.problems())
            out += [f"{self.name(k)}：{x}" for x in kid._bad[1] if "超過一頁" not in x and "代替" not in x]
        self.tangled = self._clash() if self.sheet["mode"] == "free" or any(m["kind"] in ("text", "num") for m in self.sheet["marks"]) else []
        out += [c[3] for c in self.tangled]
        W, H = self.size_cm()
        for m in self.sheet["marks"]:
            x, y, w, h = self.mark_boxes[m["id"]]
            if m["kind"] == "bar" and m["id"] and not PM.bar_cm(m, self.scale):
                out.append("比例尺：這張照片還沒有量過倍率")
            elif x < -0.03 or y < -0.03 or x + w > W + 0.03 or y + h > H + 0.03:
                out.append(f"{PM.name_of(m)} 超出整張")
        if self.H > 24:
            out.append(f"整張高 {self.H:.0f} cm，超過一頁（約 24 cm）")
        font, sub = PF.font_of(self.sheet["style"]["font"])
        if sub:
            out.append(f"這台電腦沒有 {self.sheet['style']['font']}，先用 {font} 代替")
        return out

    LOOK = 150.0                                                 # 檢查疊到用的解析度：固定的，和螢幕大小、縮放無關

    def _inks(self, k):
        """第 k 格哪些像素有東西：(有線或字的, 會蓋住底下的, 框線)，解析度 LOOK。色圖、照片裡面整片都是顏色 → 只看框外面的字。"""
        kid = self.kids[k]
        turn = getattr(kid, "_turn", 0)
        if getattr(kid, "_ink", (None,))[0] != turn:
            keep = getattr(kid, "_pix", None)
            p = self._pixels(k, self.LOOK)
            if keep is not None:                                  # 預覽那一張留著，不用再畫
                kid._pix = keep
            on = (p[..., 3] > 90) & ~(p[..., :3] > 225).all(axis=-1)
            x0, y0, fw, fh = (v / 2.54 * self.LOOK for v in frame_of(kid))
            x0, y0, x1, y1 = max(int(x0) - 1, 0), max(int(y0) - 1, 0), int(x0 + fw) + 2, int(y0 + fh) + 2
            if not isinstance(kid, PF.Paper) or kid.maps():
                on[y0:y1, x0:x1] = False
            edge = np.zeros(on.shape, bool)                       # 框線
            edge[y0:y1, x0:x1] = True
            edge[y0 + 4:max(y1 - 4, 0), x0 + 4:max(x1 - 4, 0)] = False
            kid._ink = (turn, on, p[..., 3] > 130, edge)
        return kid._ink[1:]

    def clashes(self):
        """疊到的、超出去的：[("out", 第幾格, None)、("over", 上面那格, 下面那格)、("mark", 標註編號, 第幾格)]（挪開用；v2.199.0）。"""
        return [c[:3] for c in self._clash()]

    def _clash(self, most=4):
        """→ [(種類, a, b, 一句話)]。哪一格的字超出整張、哪一格蓋到別格的線或字、自己加的字疊到線（看畫出來的像素；色圖、照片裡面放小圖不算）。沒有碰到別人的格子不用看。"""
        dpi, out = self.LOOK, []
        W, H = (int(round(v / 2.54 * dpi)) for v in self.size_cm())
        n = len(self.kids)
        at = [self.corner(k, dpi) for k in range(n)]
        size = [(int(round(r[2] / 2.54 * dpi)), int(round(r[3] / 2.54 * dpi))) for r in self.rects]
        name = lambda k: self.letters(k) if self.tags(k) else f"「{self.name(k)}」"      # noqa: E731

        def both(a, b):
            """兩塊（左、上、寬、高）重疊的地方 → 左、上、右、下；沒有 → None。"""
            L, T, R, B = max(a[0], b[0]), max(a[1], b[1]), min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
            return (L, T, R, B) if R > L and B > T else None

        def part(k, box, which=0):
            """那一塊在第 k 格裡的像素（四捨五入差一點的補空白）。"""
            q = self._inks(k)[which]
            (x, y), (L, T, R, B) = at[k], box
            out_ = np.zeros((B - T, R - L), bool)
            got = q[max(T - y, 0):max(B - y, 0), max(L - x, 0):max(R - x, 0)]
            out_[:got.shape[0], :got.shape[1]] = got
            return out_
        for k in range(n):
            (x, y), (w, h) = at[k], size[k]
            if x < 0 or y < 0 or x + w > W or y + h > H:
                on = self._inks(k)[0]
                inside = np.zeros(on.shape, bool)
                inside[max(-y, 0):max(H - y, 0), max(-x, 0):max(W - x, 0)] = True
                x0, y0, fw, fh = self.frames[k]
                if int((on & ~inside).sum()) > most or min(x0, y0) < -0.02 or x0 + fw > self.sheet["w"] + 0.02 or y0 + fh > self.H + 0.02:
                    out.append(("out", k, None, f"{name(k)} 超出整張"))
        for a, low in enumerate(self.order):
            for top in self.order[a + 1:]:
                box = both((*at[low], *size[low]), (*at[top], *size[top]))
                if box is None:
                    continue
                solid = np.ones((box[3] - box[1], box[2] - box[0]), bool) if self.sheet["cells"][top]["back"] else part(top, box, 1)
                same = part(low, box, 2) & part(top, box, 2)      # 兩格的框貼在一起（共用 X 軸）是故意的
                if int((part(low, box) & solid & ~same).sum()) > most:
                    out.append(("over", top, low, f"{name(top)} 蓋到 {name(low)} 的線或字"))
        words = [m for m in self.sheet["marks"] if m["kind"] in ("text", "num") and m["text"]]
        if words:
            keep = self.over
            over = self._top(dpi)[..., 3] > 90
            self.over = keep if keep is not None else self.over
            for m in words:
                x, y, w, h = (int(v / 2.54 * dpi) for v in self.mark_boxes[m["id"]])
                mine = both((x - 1, y - 1, w + 3, h + 3), (0, 0, over.shape[1], over.shape[0]))
                for k in range(n) if mine else ():
                    box = both((mine[0], mine[1], mine[2] - mine[0], mine[3] - mine[1]), (*at[k], *size[k]))
                    if box and int((part(k, box) & over[box[1]:box[3], box[0]:box[2]]).sum()) > most:
                        out.append(("mark", m["id"], k, f"{PM.name_of(m)} 疊到 {name(k)} 的線或字"))
                        break
        return out

    def name(self, k):
        return title_of(self.sheet["cells"][k])

    # -------- 點
    def hit(self, fx, fy):
        """點在整張的哪裡（0–1）→ (第幾格, 那一格裡點到什麼)；空的地方 → None。疊在一起的：最上面那一格。"""
        x, y = fx * self.sheet["w"], fy * self.H
        for k in reversed(self.order):
            x0, y0, w, h = self.rects[k]
            if x0 <= x <= x0 + w and y0 <= y <= y0 + h:
                return k, self.kids[k].hit((x - x0) / w, (y - y0) / h)
        return None

    def hit_mark(self, X, Y, near=0.12):
        """點到哪一個標註（編號）；X、Y 是 cm，左上角是原點。"""
        return next((m["id"] for m in reversed(self.sheet["marks"]) if PM.hit(m, self.mark_boxes[m["id"]], X, Y, self.spots, near)), None)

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


def loosen(sheet, S):
    """照格子排 → 自由擺：框留在現在的位置、一樣大（S = 剛排好的 Sheet）。"""
    for c, f in zip(sheet["cells"], S.frames):
        c["box"] = [round(float(v), 3) for v in f]
    sheet["mode"], sheet["h"] = "free", 0.0


def forget(kid):
    """這一格在別的地方改過了（「改這張…」）：下次重新排。"""
    kid._natural, kid._last = ("",), None
    kid._turn = getattr(kid, "_turn", 0) + 1


# ---------------------------------------------------------------- 檔案
def write(folder, name, sheet):
    data = {"format": FORMAT, "version": 2, **sheet}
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
