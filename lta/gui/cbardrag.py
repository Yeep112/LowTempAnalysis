"""色條上拖動調色階上下限（v2.106.0）。

在色圖的色條上按住拖：靠上半段 = 調上限、靠下半段 = 調下限（橫的色條：右半 = 上限、左半 = 下限）。
拖的時候只改顏色對應（不重算）；放開才把「色階範圍」設成手動、寫進手動下限 / 上限（Ctrl+Z 可以復原）。
目前的功能沒有 range / vmin / vmax 這三個參數就不動作。很輕：三個滑鼠事件，沒有常駐的工作。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

from . import style as ST

KEYS = ("range", "vmin", "vmax")
MANUAL = "手動"


class CbarDrag:
    def __init__(self, app):
        self.app = app
        self.d = None
        c = app.canvas
        c.mpl_connect("button_press_event", self.press)
        c.mpl_connect("motion_notify_event", self.motion)
        c.mpl_connect("button_release_event", self.release)

    def _vars(self):
        a = self.app.current.get(self.app.category)
        if a is None:
            return None
        v = self.app.param_vars.get(a.store_key, {})
        return v if all(k in v for k in KEYS) else None

    @staticmethod
    def mappable_of(fig, cax):
        for ax in fig.axes:
            for coll in list(ax.collections) + list(ax.images):
                cb = getattr(coll, "colorbar", None)
                if cb is not None and cb.ax is cax:
                    return coll, cb
        return None, None

    def press(self, event):
        self.d = None
        if event.button != 1 or event.inaxes is None or getattr(event, "dblclick", False):
            return
        if str(getattr(getattr(self.app, "toolbar", None), "mode", "") or ""):
            return                                          # 工具列的平移 / 框選放大開著：不搶
        fig = self.app.fig
        if event.inaxes not in ST.colorbar_axes(fig) or self._vars() is None:
            return
        m, cb = self.mappable_of(fig, event.inaxes)
        if m is None:
            return
        lo, hi = m.get_clim()
        bb = event.inaxes.bbox
        vert = getattr(cb, "orientation", "vertical") != "horizontal"
        frac = ((event.y - bb.y0) / max(bb.height, 1)) if vert else ((event.x - bb.x0) / max(bb.width, 1))
        self.d = dict(m=m, lo=float(lo), hi=float(hi), end="hi" if frac >= 0.5 else "lo", vert=vert,
                      p0=event.y if vert else event.x, size=max(bb.height if vert else bb.width, 1), moved=False,
                      new=(float(lo), float(hi)))

    def limits(self, d, p):
        """拖到像素位置 p 時的 (下限, 上限)：移動的比例 × 原本的範圍；上下限不能交叉。"""
        span = (d["hi"] - d["lo"]) or 1.0
        dv = (p - d["p0"]) / d["size"] * span
        lo, hi = d["lo"], d["hi"]
        if d["end"] == "hi":
            hi = max(hi + dv, lo + abs(span) * 1e-3)
        else:
            lo = min(lo + dv, hi - abs(span) * 1e-3)
        return lo, hi

    def motion(self, event):
        d = self.d
        if d is None or event.x is None:
            return
        p = event.y if d["vert"] else event.x
        if not d["moved"] and abs(p - d["p0"]) < 4:
            return
        d["moved"] = True
        d["new"] = self.limits(d, p)
        try:
            d["m"].set_clim(*d["new"])
            self.app.canvas.draw_idle()
        except Exception:
            _swallowed()

    def release(self, event):
        d, self.d = self.d, None
        if d is None or not d["moved"]:
            return
        self.commit(*d["new"])

    def commit(self, lo, hi):
        """寫進參數（色階範圍 = 手動、下限、上限），重畫。回傳有沒有寫。"""
        v = self._vars()
        if v is None:
            return False
        app = self.app
        app._begin_group()
        try:
            v["range"].set(MANUAL)
            v["vmin"].set(f"{lo:.4g}")
            v["vmax"].set(f"{hi:.4g}")
        finally:
            app._end_group()
        app.status(f"色階改成手動：{lo:.4g} ～ {hi:.4g}（Ctrl+Z 復原；「色階範圍」選回自動就還原）", "ok")
        app._schedule_plot(30)
        return True
