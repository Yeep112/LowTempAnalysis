"""深色模式的圖（v2.83.0，改進清單第 12 項）：畫面上的圖區是深色，存圖、複製圖、筆記和簡報籃的圖照樣白底。

light_export(fig)：暫時把深色的底、軸、字、格線、圖例換成淺色版（theme.PLOT_LIGHT），離開時換回來。
只動「顏色跟著深色主題」的東西：資料線、色圖、使用者自己設的顏色不動。介面不是深色時什麼都不做。
darken(fig)（v2.166.0）：分析裡畫成黑色、深灰的線和點，在深色的底上看不到（擬合的虛線、門檻檢查的 I–V、TLM 的點…）→ 同一個色相調亮；
空心的點（填白）→ 填圖的底色；白底亮字的框 → 深底。記下原本的顏色，存圖（light_export）時換回去。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

from contextlib import contextmanager

from matplotlib.colors import to_hex, to_rgba

from . import theme as T


def _same(c, ref, tol=0.02):
    try:
        a, b = to_rgba(c), to_rgba(ref)
    except (ValueError, TypeError):
        return False
    return all(abs(x - y) <= tol for x, y in zip(a[:3], b[:3]))


NEED = 2.5            # 和底色的對比低於這個就看不清楚（資料用的色盤都在這之上，不會被改）
WORDS = 4.5           # 字要更清楚（v2.218.0）：軸的名字、刻度跟著曲線的顏色時，藍色在深底上只有 3.1：1
_NEW = {}


def _visible(c, bg, need=NEED):
    """看不清楚的顏色 → 調亮的（同一個色相，黑、灰 → 亮灰；透明度照舊）；看得清楚的、透明的、和底色一樣的（空心的點）→ None。"""
    from .colors import _from_hls, _hls, contrast
    try:
        r = to_rgba(c)
    except (ValueError, TypeError):
        return None
    if r[3] < 0.05:
        return None
    h = to_hex(r[:3])
    if (h, bg, need) not in _NEW:
        new = None
        if contrast(h, bg) < need and not _same(h, bg):
            hue, li, sat = _hls(h)
            new = T.PLOT_DARK["label"]
            if sat >= 0.15 and li > 0.04:
                while li < 0.95:
                    li += 0.04
                    new = _from_hls(hue, li, sat)
                    if contrast(new, bg) >= max(4.0, need):
                        break
        if len(_NEW) > 500:
            _NEW.clear()
        _NEW[(h, bg, need)] = new
    new = _NEW[(h, bg, need)]
    return None if new is None else to_rgba(new, r[3])


def _white(c):
    try:
        return min(to_rgba(c)[:3]) > 0.995 and to_rgba(c)[3] > 0.5
    except (ValueError, TypeError):
        return False


class _TickWords:
    """一個軸的刻度數字，當成一個可以換顏色的東西（刻度的短線、框線不動）。"""

    def __init__(self, axis):
        self.axis = axis

    def get_color(self):
        kw = getattr(self.axis, "_major_tick_kw", {})
        return kw.get("labelcolor") or next((t.get_color() for t in self.axis.get_ticklabels()), "none")

    def set_color(self, c):
        self.axis.set_tick_params(which="both", labelcolor=c)


def _on_map(ax):
    """座標軸上有色圖：線、字是配著色圖選的顏色，不動。"""
    from matplotlib.collections import QuadMesh
    return bool(ax.images) or any(isinstance(c, QuadMesh) or getattr(c, "lta_grid", None) is not None for c in ax.collections)


def darken(fig, keep=()):
    """深色版面：看不清楚的線、點、誤差棒、字調亮。keep = 使用者自己設的顏色（不動）。回傳改了幾個；可以重複呼叫（改過的不會再改）。"""
    if not T.DARK or getattr(fig, "_lta_light", False):
        return 0
    bg = to_hex(to_rgba(T.PLOT_DARK["bg"])[:3])
    keep = {to_hex(to_rgba(c)[:3]) for c in keep if c}
    n = 0

    def skip(c):
        try:
            return to_hex(to_rgba(c)[:3]) in keep
        except (ValueError, TypeError):
            return True

    def put(log, obj, getter, setter, new):
        nonlocal n
        try:
            old = getattr(obj, getter)()
            getattr(obj, setter)(new)
            log.append((obj, setter, old, new))
            n += 1
        except Exception:
            _swallowed()

    def line(log, ln):
        ls, mk = str(ln.get_linestyle()), str(ln.get_marker())
        c, face, edge = ln.get_color(), ln.get_markerfacecolor(), ln.get_markeredgecolor()
        drawn = ls not in ("None", "none", "", " ")
        if (drawn or mk not in ("None", "none", "", " ")) and not skip(c):
            new = _visible(c, bg)
            if new is not None:
                put(log, ln, "get_color", "set_color", new)
        if mk in ("None", "none", "", " "):
            return
        same_f, same_e = (str(getattr(ln, k, "")) == "auto" for k in ("_markerfacecolor", "_markeredgecolor"))      # 跟著線的顏色：線改了就好
        hollow = _white(face) or str(face) == "none" or _same(face, bg)
        if _white(face) and not same_f:
            put(log, ln, "get_markerfacecolor", "set_markerfacecolor", bg)
        elif not hollow and not same_f and not skip(face):
            new = _visible(face, bg)
            if new is not None:
                put(log, ln, "get_markerfacecolor", "set_markerfacecolor", new)
        if hollow and not same_e and not skip(edge):         # 有顏色的點配黑邊：點本身看得到，邊不動
            new = _visible(edge, bg)
            if new is not None:
                put(log, ln, "get_markeredgecolor", "set_markeredgecolor", new)

    def many(log, coll):
        if coll.get_array() is not None:
            return
        for getter, setter in (("get_edgecolor", "set_edgecolor"), ("get_facecolor", "set_facecolor")):
            try:
                cols = [tuple(c) for c in getattr(coll, getter)()]
            except (TypeError, ValueError):
                continue
            new = [c if c[3] < 0.35 or skip(c) else _visible(c, bg) or c for c in cols]
            if new != cols:
                put(log, coll, getter, setter, new)

    def patch(log, p):
        f, e = p.get_facecolor(), p.get_edgecolor()
        seen = p.get_fill() and to_rgba(f)[3] >= 0.35
        if seen and not skip(f) and _visible(f, bg) is not None:
            put(log, p, "get_facecolor", "set_facecolor", _visible(f, bg))
        if not seen and p.get_linewidth() and not skip(e) and _visible(e, bg) is not None:
            put(log, p, "get_edgecolor", "set_edgecolor", _visible(e, bg))

    def text(log, t, on_map=False):
        box = t.get_bbox_patch()
        if box is not None and to_rgba(box.get_facecolor())[3] > 0.4 and _is_light(box.get_facecolor()):
            if _is_light(t.get_color()):
                put(log, box, "get_facecolor", "set_facecolor", to_rgba(T.mix_color(bg, "#ffffff", 0.12), 0.94))
        elif not on_map and _visible(t.get_color(), bg, WORDS) is not None:                    # 字一定要看得到：和自己設的曲線同色的軸名也調，曲線不動
            put(log, t, "get_color", "set_color", _visible(t.get_color(), bg, WORDS))
        if getattr(t, "arrow_patch", None) is not None and not on_map:
            for g, st in (("get_edgecolor", "set_edgecolor"), ("get_facecolor", "set_facecolor")):
                new = _visible(getattr(t.arrow_patch, g)(), bg)
                if new is not None:
                    put(log, t.arrow_patch, g, st, new)
    from matplotlib.collections import Collection
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    def any_(log, a):
        (line if isinstance(a, Line2D) else many if isinstance(a, Collection) else patch if isinstance(a, Patch) else (lambda *_x: None))(log, a)
    try:
        for t in fig.texts:
            text(fig.__dict__.setdefault("_lta_dark", []), t)
        for ax in fig.axes:
            if getattr(ax, "name", "") == "3d" or not _same(ax.get_facecolor(), T.PLOT_DARK["bg"], 0.06):
                continue
            log, on_map = ax.__dict__.setdefault("_lta_dark", []), _on_map(ax)
            if not on_map:
                for a in list(ax.lines) + list(ax.collections) + list(ax.patches):
                    any_(log, a)
            for t in ax.texts:
                text(log, t, on_map)
            for t in (ax.title, ax._left_title, ax._right_title, ax.xaxis.label, ax.yaxis.label):      # 這些在圖的外面，底色是頁面的
                if t.get_text().strip():
                    text(log, t)
            for axis in (ax.xaxis, ax.yaxis):
                words = _TickWords(axis)
                new = _visible(words.get_color(), bg, WORDS)
                if new is not None:
                    put(log, words, "get_color", "set_color", new)
            leg = ax.get_legend()
            if leg is not None and not (leg.get_frame_on() and _is_light(leg.get_frame().get_facecolor())):
                for a in getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", None) or []:
                    any_(log, a)
                for t in leg.get_texts():
                    text(log, t)
    except Exception:
        _swallowed()
    return n


def _is_light(c):
    try:
        r, g, b, _a = to_rgba(c)
    except (ValueError, TypeError):
        return False
    return 0.299 * r + 0.587 * g + 0.114 * b > 0.62


@contextmanager
def light_export(fig, force=False):
    if not (T.DARK or force):
        yield fig
        return
    D, L = T.PLOT_DARK, T.PLOT_LIGHT
    undo = []
    was = getattr(fig, "_lta_light", False)
    fig._lta_light = True                                # 存圖途中也會畫：這時候不要又調亮
    lit = [r for a in [fig] + list(fig.axes) for r in a.__dict__.get("_lta_dark", ())]
    for obj, setter, old, _new in reversed(lit):         # 調亮的線、點：存圖（白底）用原本的顏色
        try:
            getattr(obj, setter)(old)
        except Exception:
            _swallowed()

    def setc(obj, getter, setter, new):
        try:
            old = getattr(obj, getter)()
            getattr(obj, setter)(new)
            undo.append((obj, setter, old))
        except Exception:
            _swallowed()

    def text_dark(t):                                    # 淺色的字（跟著深色主題的）→ 深色
        try:
            if _is_light(t.get_color()):
                setc(t, "get_color", "set_color", L["title"])
        except Exception:
            _swallowed()

    def on_white(t):                                     # 跟著曲線顏色的軸名、刻度：白底上看得清楚為止（和淺色版面的 common.word_ink 一樣）
        from .colors import legible
        try:
            c = to_hex(t.get_color())
            if legible(c, "#ffffff") != c:
                setc(t, "get_color", "set_color", legible(c, "#ffffff"))
        except (ValueError, TypeError):
            pass
    try:
        setc(fig.patch, "get_facecolor", "set_facecolor", L["bg"])
        for t in fig.texts:
            text_dark(t)
        if getattr(fig, "_suptitle", None) is not None:
            text_dark(fig._suptitle)
        for ax in fig.axes:
            if _same(ax.get_facecolor(), D["bg"]):
                setc(ax, "get_facecolor", "set_facecolor", L["bg"])
            for sp in ax.spines.values():
                if _same(sp.get_edgecolor(), D["edge"]):
                    setc(sp, "get_edgecolor", "set_edgecolor", L["edge"])
            for axis in [ax.xaxis, ax.yaxis] + ([ax.zaxis] if hasattr(ax, "zaxis") else []):
                text_dark(axis.label)
                on_white(axis.label)
                words = _TickWords(axis)
                text_dark(words)
                on_white(words)
                for tl in axis.get_ticklabels():
                    text_dark(tl)
                for tk_ in axis.get_ticklines():
                    if _same(tk_.get_color(), D["tick"]):
                        setc(tk_, "get_color", "set_color", L["tick"])
                for gl in axis.get_gridlines():
                    if _same(gl.get_color(), D["grid"]):
                        setc(gl, "get_color", "set_color", L["grid"])
                try:
                    axis.offsetText and text_dark(axis.offsetText)
                except Exception:
                    _swallowed()
            for t in (ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None)):
                if t is not None:
                    text_dark(t)
                    on_white(t)
            for t in ax.texts:
                text_dark(t)
            leg = ax.get_legend()
            if leg is not None:
                for t in leg.get_texts():
                    text_dark(t)
                try:
                    fr = leg.get_frame()
                    if _same(fr.get_facecolor(), D["bg"]):
                        setc(fr, "get_facecolor", "set_facecolor", L["bg"])
                except Exception:
                    _swallowed()
        yield fig
    finally:
        for obj, setter, old in reversed(undo):
            try:
                getattr(obj, setter)(old)
            except Exception:
                _swallowed()
        for obj, setter, _old, new in lit:
            try:
                getattr(obj, setter)(new)
            except Exception:
                _swallowed()
        fig._lta_light = was
