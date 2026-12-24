"""圖上可以拖的點、線：點一下選起來，用方向鍵一格一格微調（v2.142.0，使用者 2026-12-24「自動尋找後也要能手動微調」）。

拖曳在 ±1 mA 的圖上一個像素就好幾 μA，調不細。點一下（不拖）→ 選起來（外面一個圈），← → 或 ↑ ↓ 移一格、Shift = 10 格；Esc 或點別的地方取消。
一格 = 分析給的 Drag.step（例如量測的電流間隔），沒給 = 座標軸範圍的 1/500。所有用 lta_drag 的分析都能用。
圈畫在 Tk 的畫布上，不在 matplotlib 的圖裡：存圖、複製圖不會有它。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T
from ..core.quiet import swallowed as _swallowed

RING = "lta_nudge_ring"
TYPING = ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text", "Listbox", "Treeview", "TScale", "Scale", "TNotebook")


def _line(app):
    """現在選的那一點（重畫之後照 group 再找一次）。"""
    got = getattr(app, "_nudge", None)
    if not got:
        return None
    return next((ln for ln in getattr(app, "_draggables", None) or [] if app._drag_spec(ln).gid == got["gid"]), None)


def _pos(ln, axis):
    v = ln.get_ydata() if axis == "y" else ln.get_xdata()
    return float(v[0])


def select(app, ln):
    spec = app._drag_spec(ln)
    app._nudge = {"gid": spec.gid, "v": _pos(ln, spec.axis)}
    try:
        app.canvas.get_tk_widget().focus_set()                   # 方向鍵才收得到
    except tk.TclError:
        _swallowed()
    ring(app)
    keys = "↑ ↓" if spec.axis == "y" else "← →"
    app.status(f"選了 {spec.tip.split('：')[0] if spec.tip else f'run {spec.run_id}'}：{keys} 移一格、Shift 十格，Esc 取消", "info")
    return True


def clear(app):
    had, app._nudge = getattr(app, "_nudge", None), None
    try:
        app.canvas.get_tk_widget().delete(RING)
    except (tk.TclError, AttributeError):
        _swallowed()
    return had is not None


def ring(app, _event=None):
    """選起來的點外面畫一個圈（每次畫好圖重新對位置）。"""
    try:
        cv = app.canvas.get_tk_widget()
        cv.delete(RING)
        ln = _line(app)
        if ln is None or not ln.axes.get_visible():
            return False
        spec = app._drag_spec(ln)
        xd, yd = ln.get_xdata(), ln.get_ydata()
        ax = ln.axes
        if ln.get_transform() is ax.transData:
            x, y = ax.transData.transform((float(xd[0]), float(yd[0])))
        elif spec.axis == "y":                                    # axhline / axvline：圈放在線的中間
            x, y = ax.bbox.x0 + ax.bbox.width / 2, ax.transData.transform((0, float(yd[0])))[1]
        else:
            x, y = ax.transData.transform((float(xd[0]), 0))[0], ax.bbox.y0 + ax.bbox.height / 2
        y, r = app.fig.bbox.height - y, T.px(9)                   # 圖的像素 = Tk 的像素（不用除 device_pixel_ratio）
        cv.create_oval(x - r, y - r, x + r, y + r, outline=T.ACCENTS[app.category]["main"], width=max(T.px(2), 2), tags=RING)
        return True
    except Exception:                                             # 圖正在換：下一次畫好再畫圈
        _swallowed()
        return False


def key(app, event, d, axis):
    """方向鍵。游標在輸入框、清單裡，或沒有選東西 → 不搶（回傳 None）。"""
    if getattr(app, "_dead", False) or not getattr(app, "_nudge", None):
        return None
    try:
        if event is not None and (event.widget.winfo_toplevel() is not app.root or event.widget.winfo_class() in TYPING):
            return None
    except (AttributeError, tk.TclError):
        _swallowed()
    ln = _line(app)
    if ln is None or app._drag_spec(ln).axis != axis:
        return None
    big = bool(event is not None and int(getattr(event, "state", 0) or 0) & 1)
    return move(app, d * (10 if big else 1))


def move(app, n):
    """選起來的點移 n 格。"""
    ln = _line(app)
    if ln is None:
        return None
    spec = app._drag_spec(ln)
    ax = ln.axes
    lo, hi = ax.get_ylim() if spec.axis == "y" else ax.get_xlim()
    step = spec.step or abs(hi - lo) / 500
    v = app._nudge["v"] = app._nudge["v"] + n * step
    for q in app._draggables:                                     # 先移畫面上的，等一下再重算
        if q.axes is ax and app._drag_spec(q).gid == spec.gid:
            (q.set_ydata if spec.axis == "y" else q.set_xdata)([v] * len(q.get_xdata()))
    app.canvas.draw_idle()
    return "break" if app.apply_drag(spec, v, delay=350) else None


def install(app):
    """建立主視窗時叫一次。"""
    for k, d, axis in (("<Left>", -1, "x"), ("<Right>", 1, "x"), ("<Down>", -1, "y"), ("<Up>", 1, "y")):
        app.root.bind(k, lambda e, d=d, a=axis: key(app, e, d, a), add="+")
    app.root.bind("<Escape>", lambda e: clear(app) and None, add="+")

    def drawn(_e):
        """畫好了：放圈。排版（constrained layout）在畫完之後還會動幾個像素，過一下再對一次位置。"""
        if getattr(app, "_nudge", None):
            ring(app)
            app.root.after(150, lambda: getattr(app, "_dead", False) or ring(app))
    app.canvas.mpl_connect("draw_event", drawn)
