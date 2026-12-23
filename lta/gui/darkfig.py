"""深色模式的圖（v2.83.0，改進清單第 12 項）：畫面上的圖區是深色，存圖、複製圖、筆記和簡報籃的圖照樣白底。

light_export(fig)：暫時把深色的底、軸、字、格線、圖例換成淺色版（theme.PLOT_LIGHT），離開時換回來。
只動「顏色跟著深色主題」的東西：資料線、色圖、使用者自己設的顏色不動。介面不是深色時什麼都不做。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

from contextlib import contextmanager

from matplotlib.colors import to_rgba

from . import theme as T


def _same(c, ref, tol=0.02):
    try:
        a, b = to_rgba(c), to_rgba(ref)
    except (ValueError, TypeError):
        return False
    return all(abs(x - y) <= tol for x, y in zip(a[:3], b[:3]))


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
