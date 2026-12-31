"""還在算的時候，圖的位置不要放著不相干的東西（v2.216.0，使用者 2026-12-31 傳來的介面技巧：Skeleton、Scrim）。

以前選好資料、換了功能，標題馬上換成新的，下面卻還是起始頁「選一筆資料…」或上一個功能的圖，要等一兩秒才換：看起來像沒有反應，也會把舊的圖看成新的。
  · 還沒有圖：照這個功能上次的排法，先畫灰色的圖框（每張子圖就在等一下會出現的位置，換成真的圖時不會跳）。
  · 畫面上是別的功能、別的 run 的圖：蓋一層淡淡的底色，看得出是舊的。
  · 同一張圖只改參數：不動（照舊，改了多少才看得出來）。
很快就好的（0.35 秒以內）不出現，不會每點一下閃一次。算好、畫好之後才拿掉。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T
from ..core.quiet import swallowed as _swallowed

WAIT_MS = 200                                             # 進度條出來（0.15 秒）之後再等這麼久
MOST = 8                                                  # 最多畫幾個框
ONE = ((0.07, 0.10, 0.90, 0.80),)                         # 沒看過這個功能：一張


def _ids(items):
    return tuple(it.run_id for it in items)


def want(app):
    """"frame" = 還沒有圖；"veil" = 畫面上是別的功能、別的 run；"" = 同一張（只改參數），不用。"""
    job = getattr(app, "_compute_job", None)
    now = (job["a"].name, _ids(job["items"])) if job is not None else (app.current[app.category].name, tuple(r.run_id for r in app._selected_infos()))
    shown = getattr(app, "_shown_with", None)
    if app.result is None or shown is None or getattr(app, "_open_card", None) is not None:
        return "frame"
    return "" if (shown[0].name, _ids(shown[1])) == now else "veil"


def busy(app):
    return getattr(app, "_compute_job", None) is not None or (getattr(app, "_loading", None) is not None and app._loading == app._compute_gen)


def arm(app):
    """進度開始顯示的時候叫：再等一下還沒好才畫。"""
    if app.__dict__.get("_skel_job") is None and app.__dict__.get("_skel") is None and app.__dict__.get("_skel_off") != app._compute_gen and not app._dead:
        try:
            app._skel_job = app.root.after(WAIT_MS, lambda: show(app))
        except tk.TclError:
            app._skel_job = None


def show(app, how=None):
    """→ "frame"、"veil"、""（不用）。"""
    app._skel_job = None
    try:
        if app._dead or (how is None and not busy(app)):
            return ""
        how = want(app) if how is None else how
        if how == "frame":
            app._skel = ("frame", _frames(app))
        elif how == "veil":
            cv = app.canvas.get_tk_widget()
            if cv.tk.call("tk", "windowingsystem") != "aqua":                # Mac 的 Tk 不畫網點（整塊塗滿會把圖蓋掉）：那裡只把字變淡
                cv.create_rectangle(0, 0, 9999, 9999, fill=_back(), outline="", stipple="gray50", tags="lta_veil")
            app._skel = ("veil", cv)
            _stale(app, True)
        return how
    except (tk.TclError, AttributeError, KeyError):
        _swallowed()
        return ""


def drop(app, partial=False):
    """算好了、畫好了、取消了：拿掉。partial：先畫了算好的那幾筆 → 畫面上已經是這個功能的圖，這一次不再蓋。"""
    if partial:
        app._skel_off = app._compute_gen
    job, app._skel_job = app.__dict__.get("_skel_job"), None
    got, app._skel = app.__dict__.get("_skel"), None
    try:
        if job is not None:
            app.root.after_cancel(job)
        if got is None:
            return False
        if got[0] == "veil":
            got[1].delete("lta_veil")
            _stale(app, False)
        else:
            got[1].destroy()
        return True
    except tk.TclError:
        return False


def idle(app):
    """進度結束了：沒有接著畫圖（取消、出錯）也要拿掉。真的在畫的時候這個排在畫完之後。"""
    if app.__dict__.get("_skel_job") is not None or app.__dict__.get("_skel") is not None:
        try:
            app.root.after(1, lambda: None if app._dead or busy(app) else drop(app))
        except tk.TclError:
            _swallowed()


def _stale(app, on):
    """蓋著的時候：標題下面那一行白話換成新的功能；結果的數字、文字結果也變淡（還是上一張圖的）。"""
    from . import plainbar
    try:
        if on and app._plain_bar.winfo_ismapped():
            plainbar.refresh(app)
        if on or app._compact_lab.cget("fg") == T.FAINT:                     # 新的結果已經換好了（不可信的是警告色）：不要蓋掉
            app._compact_lab.configure(fg=T.FAINT if on else T.TEXT)
        if on:
            app.text.tag_configure("stale", foreground=T.FAINT)
            app.text.tag_add("stale", "1.0", "end")
            app.text.tag_raise("stale")
        else:
            app.text.tag_remove("stale", "1.0", "end")
    except (tk.TclError, AttributeError):
        _swallowed()


def _back():
    return T.PLOT_DARK["bg"] if T.DARK else "#ffffff"


# ---------------------------------------------------------------- 每個功能上次怎麼排
def remember(app, name):
    """畫好之後記：每張子圖的框在哪裡（比例）、圖多高（100 % 時的像素）。只記位置，和數據無關。"""
    from .panels import groups
    try:
        fig = app.fig
        boxes = [[round(float(v), 3) for v in g["main"].get_position().bounds] for g in groups(fig) if g["main"].get_visible()][:MOST]
        if boxes:
            app.gui_settings.setdefault("frames", {})[name] = [round(float(fig.bbox.height) / max(T.PX, 0.1)), boxes]
    except Exception:
        _swallowed()


def layout(app, name, W, H):
    """→ [(x0, y0, x1, y1)]（像素，y 往下）。"""
    try:
        tall, boxes = app.gui_settings.get("frames", {})[name]
        tall = max(float(tall) * T.PX, 60.0)
        tall = H if tall <= H * 1.15 else tall                              # 上次剛好一整頁：照現在的高度
        got = [(b[0] * W, (1 - b[1] - b[3]) * tall, (b[0] + b[2]) * W, (1 - b[1]) * tall) for b in boxes]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        got = [(b[0] * W, (1 - b[1] - b[3]) * H, (b[0] + b[2]) * W, (1 - b[1]) * H) for b in ONE]
    return [b for b in got if b[2] - b[0] > T.px(40) and b[3] - b[1] > T.px(30) and b[1] < H]


def _frames(app):
    host = app.plot_host
    W, H = max(host.winfo_width(), 60), max(host.winfo_height(), 60)
    job = getattr(app, "_compute_job", None)
    name = job["a"].name if job is not None else app.current[app.category].name
    back = _back()
    cv = tk.Canvas(host, bg=back, highlightthickness=0, bd=0)
    line, soft = T.mix_color(back, T.MUTED, 0.30), T.mix_color(back, T.MUTED, 0.16)
    bar = lambda x, y, w, h: cv.create_line(x + h / 2, y, x + max(w - h / 2, h / 2 + 1), y, width=h, capstyle="round", fill=soft)      # noqa: E731
    h = T.px(7)
    for x0, y0, x1, y1 in layout(app, name, W, H):
        cv.create_rectangle(x0, y0, x1, y1, outline=line)
        for k in range(1, 4):                                               # 格線
            cv.create_line(x0, y0 + (y1 - y0) * k / 4, x1, y0 + (y1 - y0) * k / 4, fill=soft)
        for k in range(5):                                                  # 刻度數字、軸的名稱
            bar(x0 - T.px(34), y0 + (y1 - y0) * k / 4, T.px(24), h)
            bar(x0 + (x1 - x0) * (0.08 + 0.21 * k) - T.px(12), y1 + T.px(14), T.px(24), h)
        bar((x0 + x1) / 2 - T.px(34), y1 + T.px(32), T.px(68), h + 1)
    cv.place(x=0, y=0, relwidth=1.0, relheight=1.0)
    tk.Misc.lift(cv)                                                        # Canvas 自己的 lift 是搬畫布裡的東西
    return cv
