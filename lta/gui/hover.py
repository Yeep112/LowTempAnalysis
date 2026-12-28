"""滑鼠移到圖上時，顯示最近的資料點（曲線）或色圖的數值。適用於所有分析，不用個別寫。

讀值框用 blitting 畫（只重畫讀值框，不重畫整張圖），滑鼠移動很順；也不會被存進圖檔。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import numpy as np

from . import theme as T


def _look():
    """讀值框的顏色（v2.166.0）：深色版面用深底亮字；以前框是白的、字跟著主題是亮的，整個看不到。"""
    if T.DARK:
        return dict(color=T.PLOT_DARK["title"], fc=T.mix_color(T.PLOT_DARK["bg"], "#ffffff", 0.12), ec=T.PLOT_DARK["edge"], dot=T.PLOT_DARK["title"])
    return dict(color=T.PLOT_LIGHT["title"], fc="white", ec="gray", dot="black")


def _clean(label):
    from ..core.mathsafe import as_signs
    return as_signs(label).replace("$", "").replace(r"\mu", "μ").replace(r"\Omega", "Ω") \
        .replace(r"\log_{10}", "log10").replace(r"\perp", "⊥").replace("_", "").strip()


class Hover:
    def __init__(self, canvas, max_px=40):
        self.canvas = canvas
        self.max_px = max_px
        self.boxes = {}
        self.bg = None
        self.paused = False
        self.extra = []                  # v2.103.0：拖動中的框／範圍（animated，跟讀值框一起 blit，不重畫整張圖）
        self.pins = []                   # v2.106.0：釘住的點 [(ax, x, y, [artists])]（最多兩個，同一張子圖）
        self._hl = (None, None)          # v2.106.0：滑鼠在圖例的某一項上 → (那條線, 加粗的疊線)
        self.cid = canvas.mpl_connect("motion_notify_event", self.on_move)
        canvas.mpl_connect("draw_event", self._on_draw)

    def reset(self):
        """重畫圖（fig.clear()）之後呼叫。"""
        self.boxes = {}
        self.bg = None
        self.extra = []
        self.pins = []
        self._hl = (None, None)

    def rubber(self, ax, art):
        """拖動中的橡皮筋（框選的框、選範圍的色帶、分界線）：只重畫它，不重畫整張圖。成功回 True；
        還沒有背景（剛換圖、還沒畫完）→ False，呼叫的人退回 draw_idle。art 一開始要 animated（這裡會設）。"""
        if self.bg is None:
            return False
        try:
            if not art.get_animated():
                art.set_animated(True)
                self.bg = None                       # 剛變 animated：背景裡還有它舊的樣子，要整張重畫一次
                return False
            if not any(a is art for _x, a in self.extra):
                self.extra.append((ax, art))
            self._blit()
            return self.bg is not None
        except Exception:
            self.bg = None
            return False

    def rubber_done(self, art):
        """拖完了（artist 被拿掉或改回一般）：不再 blit 它。"""
        self.extra = [(x, a) for x, a in self.extra if a is not art]

    # ------------------------------------------------------------------ 圖例：滑鼠移到某一項 → 那條線加粗（v2.106.0）
    def _legend_line(self, event):
        if event.x is None:
            return None
        for ax in self.canvas.figure.axes:
            leg = ax.get_legend()
            if leg is None or not leg.get_visible() or not ax.get_visible():
                continue
            try:
                if not leg.get_window_extent().contains(event.x, event.y):
                    continue
                for t in leg.get_texts():
                    bb = t.get_window_extent()
                    if bb.y0 - 2 <= event.y <= bb.y1 + 2:
                        lab = t.get_text()
                        for ln in ax.lines:
                            if ln.get_visible() and ln.get_gid() != "nohover" and ln.get_label() == lab:
                                return ln
                        return None
            except Exception:
                return None
        return None

    def _highlight(self, line):
        cur, art = self._hl
        if line is cur:
            return False
        if art is not None:
            self.extra = [(x, a) for x, a in self.extra if a is not art]
            try:
                art.remove()
            except Exception:
                _swallowed()
        self._hl = (None, None)
        if line is not None:
            try:
                from matplotlib.lines import Line2D
                ax = line.axes
                ov = Line2D(*line.get_data(), color=line.get_color(), lw=line.get_linewidth() * 2.2 + 1.0,
                            ls=line.get_linestyle(), marker=line.get_marker(), ms=line.get_markersize() * 1.4,
                            zorder=line.get_zorder() + 0.5, gid="nohover", label="_hl", animated=True)
                ax.figure.add_artist(ov)               # 掛在 figure 上，不進 ax.lines：不影響範圍、圖例、其他工具
                ov.set_transform(line.get_transform())
                ov.set_clip_path(ax.patch)
                self.extra.append((ax, ov))
                self._hl = (line, ov)
            except Exception:
                self._hl = (None, None)
        return True

    # ------------------------------------------------------------------ 釘住讀值（v2.106.0）
    def current(self):
        """現在顯示的讀值框 → (ax, x, y)；沒有回 None。"""
        for ax, (ann, _dot) in self.boxes.items():
            if ann.get_visible():
                return ax, float(ann.xy[0]), float(ann.xy[1])
        return None

    def clear_pins(self):
        had = bool(self.pins)
        for _ax, _x, _y, arts in self.pins:
            for a in arts:
                try:
                    a.remove()
                except Exception:
                    _swallowed()
        self.pins = []
        if had:
            self.bg = None
            self.canvas.draw_idle()
        return had

    def pin(self):
        """把現在的讀值釘在圖上。回傳 None（沒有讀值、也沒有釘過）、"cleared"（清掉了）、
        ("pinned", x, y) 或 ("delta", dx, dy, 斜率或 None)（第二個點：畫虛線和 ΔX、ΔY、斜率）。換圖就清掉；存圖、複製圖時不放進去。"""
        cur = self.current()
        if cur is None:
            return "cleared" if self.clear_pins() else None
        ax, x, y = cur
        if len(self.pins) >= 2 or (self.pins and self.pins[0][0] is not ax):
            self.clear_pins()
        n = len(self.pins) + 1
        mark = ax.annotate("12"[n - 1], xy=(x, y), ha="center", va="center", fontsize=8, color="white", zorder=998,
                           annotation_clip=False, gid="nohover",
                           bbox=dict(boxstyle="circle,pad=0.2", fc="#dc2626", ec="white", lw=0.8))
        arts = [mark]
        out = ("pinned", x, y)
        if n == 2:
            _ax, x1, y1, _a = self.pins[0]
            dx, dy = x - x1, y - y1
            slope = (dy / dx) if dx else None
            txt = f"ΔX = {dx:+.4g}\nΔY = {dy:+.4g}" + (f"\nΔY/ΔX = {slope:.4g}" if slope is not None else "")
            arts.append(ax.annotate("", xy=(x, y), xytext=(x1, y1), annotation_clip=False, gid="nohover", zorder=997,
                                    arrowprops=dict(arrowstyle="-", linestyle="--", color="#dc2626", lw=1.0)))
            arts.append(ax.annotate(txt, xy=((x + x1) / 2, (y + y1) / 2), xytext=(8, 8), textcoords="offset points",
                                    fontsize=8, gid="nohover", zorder=998, annotation_clip=False,
                                    color=_look()["color"], bbox=dict(boxstyle="round", fc=_look()["fc"], ec="#dc2626", alpha=0.92)))
            out = ("delta", dx, dy, slope)
        self.pins.append((ax, x, y, arts))
        self.bg = None
        self.canvas.draw_idle()
        return out

    def _on_draw(self, event=None):
        try:
            self.bg = self.canvas.copy_from_bbox(self.canvas.figure.bbox)
        except Exception:
            self.bg = None

    def _blit(self):
        """只重畫讀值框；不支援時退回整張重畫。"""
        if self.bg is None:
            self.canvas.draw_idle()
            return
        try:
            self.canvas.restore_region(self.bg)
            for ax, art in self.extra:
                ax.draw_artist(art)
            for ax, (ann, dot) in self.boxes.items():
                if ann.get_visible():
                    ax.draw_artist(dot)
                    ax.draw_artist(ann)
            self.canvas.blit(self.canvas.figure.bbox)
        except Exception:
            self.bg = None
            self.canvas.draw_idle()

    def _box(self, ax):
        if ax not in self.boxes:
            ann = ax.annotate("", xy=(0, 0), xytext=(12, 12), textcoords="offset points",
                              fontsize=9, zorder=1000, annotation_clip=False, color=_look()["color"],
                              bbox=dict(boxstyle="round", fc=_look()["fc"], ec=_look()["ec"], alpha=0.92),
                              animated=True)
            ann.set_visible(False)
            dot, = ax.plot([], [], "o", ms=7, mfc="none", mec=_look()["dot"], mew=1.2,
                           zorder=999, gid="nohover", animated=True)
            self.boxes[ax] = (ann, dot)
        return self.boxes[ax]

    def _hide_all(self):
        changed = False
        for ann, dot in self.boxes.values():
            if ann.get_visible():
                ann.set_visible(False)
                dot.set_data([], [])
                changed = True
        return changed

    @staticmethod
    def _xlabel(ax):
        """共用 X 軸的上方子圖沒有 xlabel，借用同組的。"""
        lab = ax.get_xlabel()
        if not lab:
            for sib in ax.get_shared_x_axes().get_siblings(ax):
                if sib.get_xlabel():
                    return sib.get_xlabel()
        return lab

    def lookup(self, ax, event):
        """回傳 (x, y, 文字) 或 None。"""
        # 色圖
        for coll in list(ax.collections) + list(ax.images):
            grid = getattr(coll, "lta_grid", None)
            if grid is not None and len(grid) >= 5 and grid[4] == "2d":      # 斜的網格（雙閘極 n–D 等）
                X, Y, Z, zlabel = grid[:4]
                sx = np.nanmax(X) - np.nanmin(X) or 1.0
                sy = np.nanmax(Y) - np.nanmin(Y) or 1.0
                d = ((X - event.xdata) / sx) ** 2 + ((Y - event.ydata) / sy) ** 2
                if not np.isfinite(d).any():
                    continue
                i, j = np.unravel_index(int(np.nanargmin(d)), d.shape)
                return (event.xdata, event.ydata,
                        f"{_clean(self._xlabel(ax))} = {X[i, j]:+.4g}\n"
                        f"{_clean(ax.get_ylabel())} = {Y[i, j]:+.4g}\n"
                        f"{_clean(zlabel)} = {Z[i, j]:+.5g}")
            if grid is not None:
                X, Y, Z, zlabel = grid[:4]
                i = int(np.argmin(np.abs(X - event.xdata)))
                j = int(np.argmin(np.abs(Y - event.ydata)))
                return (event.xdata, event.ydata,
                        f"{_clean(self._xlabel(ax))} = {X[i]:+.4g}\n"
                        f"{_clean(ax.get_ylabel())} = {Y[j]:+.4g}\n"
                        f"{_clean(zlabel)} = {Z[i, j]:+.5g}")
        # 曲線與散點
        best = None
        mouse = np.array([event.x, event.y])
        cands = []
        for ln in ax.lines:
            if ln.get_gid() in ("nohover", "lta_live") or not ln.get_visible():
                continue
            if ln.get_transform() is not ax.transData:      # axvline/axhline 等參考線
                continue
            x, y = (np.asarray(a, float) for a in ln.get_data())
            if x.size:
                cands.append((x, y, ln.get_label()))
        for coll in ax.collections:
            if (getattr(coll, "lta_grid", None) is None and hasattr(coll, "get_offsets")
                    and coll.get_offset_transform() is ax.transData):
                off = np.asarray(coll.get_offsets(), float)
                if off.ndim == 2 and len(off):
                    cands.append((off[:, 0], off[:, 1], coll.get_label()))
        for x, y, label in cands:
            ok = np.isfinite(x) & np.isfinite(y)
            if not ok.any():
                continue
            pts = ax.transData.transform(np.column_stack([x[ok], y[ok]]))
            d = np.hypot(*(pts - mouse).T)
            k = int(np.argmin(d))
            if best is None or d[k] < best[0]:
                best = (d[k], x[ok][k], y[ok][k], label)
        if best is None or best[0] > self.max_px:
            return None
        _, x, y, label = best
        head = "" if (not label or label.startswith("_")) else f"{label}\n"
        return (x, y, f"{head}{_clean(self._xlabel(ax)) or 'x'} = {x:+.5g}\n"
                      f"{_clean(ax.get_ylabel()) or 'y'} = {y:+.5g}")

    def on_move(self, event):
        if self.paused:
            return
        ln = self._legend_line(event)
        if ln is not None or self._hl[0] is not None:        # 圖例上的某一項：那條線加粗（離開就還原）
            changed = self._highlight(ln)
            if ln is not None:
                if self._hide_all() or changed:
                    self._blit()
                return
            if changed:
                self._blit()
        ax = event.inaxes
        if ax is None or event.xdata is None or getattr(ax, "name", "") == "3d":   # 3D 圖用滑鼠拖曳旋轉，不顯示數值
            if self._hide_all():
                self._blit()
            return
        try:
            hit = self.lookup(ax, event)
        except Exception:
            hit = None
        for other, (ann, dot) in self.boxes.items():
            if other is not ax and ann.get_visible():
                ann.set_visible(False)
                dot.set_data([], [])
        ann, dot = self._box(ax)
        if hit is None:
            if ann.get_visible():
                ann.set_visible(False)
                dot.set_data([], [])
                self._blit()
            return
        x, y, text = hit
        ann.xy = (x, y)
        right = event.x > ax.bbox.x0 + 0.6 * ax.bbox.width
        top = event.y > ax.bbox.y0 + 0.7 * ax.bbox.height
        ann.set_position((-12 if right else 12, -12 if top else 12))
        ann.set_ha("right" if right else "left")
        ann.set_va("top" if top else "bottom")
        from ..core.mathsafe import drawable
        ann.set_text(drawable(text))                      # 舊 matplotlib 不會借字型：I⁺、− 會變方框（v2.185.0）
        ann.set_multialignment("left")
        ann.set_visible(True)
        has_grid = any(getattr(c, "lta_grid", None) is not None for c in list(ax.collections) + list(ax.images))
        dot.set_data([] if has_grid else [x], [] if has_grid else [y])
        self._blit()
