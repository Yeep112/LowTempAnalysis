"""滑鼠點得到的，鍵盤也點得到（1.20.0，使用者 2026-12-31「給別人用之前的 20 件事」第 15 項）。

tkinter 的按鈕本來就能用 Tab、空白鍵；但是很多「一塊可以點的方塊」是 Frame、Label 綁 <Button-1> 拼的，Tab 會直接跳過。
install(root) 之後，凡是綁了 <Button-1>（或放開）、游標是手（cursor="hand2"）的 Frame／Label：
  Tab 走得到（一整塊只停一次；裡面另外有別的動作的，那一個也停）、Enter 或空白鍵＝在它中間點一下、走到時周圍有一圈框、
  在捲動區外面會自己捲進來。按下去之後那一塊被重建了，焦點回到同一個位置的那一塊。
不用改每一個地方；沒有手游標的（例如整個背景的點擊）不算。要跳過某一個：widget._key_skip = True。
依賴：只用標準函式庫（tkinter；沒有的電腦 install() 回傳 False）。
"""
from __future__ import annotations

TAG = "YeepKeyClick"
CLICKS = ("<Button-1>", "<ButtonRelease-1>", "<ButtonPress-1>", "<1>")
KINDS = ("frame", "label")
_COLOR = [lambda: "#2563eb"]
_PROC = "yeep_key_ok"


def _same(a, b):
    """兩個點擊函式是不是做同一件事（一整塊的每個小元件常常各綁一次同一個 lambda）。"""
    if a is b or a == b:
        return True
    ca, cb = getattr(a, "__code__", None), getattr(b, "__code__", None)
    if ca is None or ca is not cb:
        return False
    try:
        cells = [tuple(c.cell_contents for c in (f.__closure__ or ())) for f in (a, b)]
        return a.__defaults__ == b.__defaults__ and all(x is y or x == y for x, y in zip(*cells))
    except (ValueError, TypeError):
        return False


def _live(w):
    try:
        return bool(getattr(w, "_key_func", None)) and not getattr(w, "_key_skip", False) and str(w.cget("cursor")) == "hand2" and bool(w.winfo_viewable())
    except Exception:
        return False


def ok(w):
    """Tab 要不要停在這裡：外面那一塊做的是同一件事 → 停在外面那一塊就好。"""
    if not _live(w):
        return False
    p = w.master
    while p is not None:
        if _live(p) and _same(p._key_func, w._key_func):
            return False
        p = p.master
    return True


def install(root, color=None):
    """開視窗之前叫一次（同一個 root 可以重複叫）。color()：框的顏色。回傳這次有沒有接上。"""
    try:
        import tkinter as tk
    except ImportError:
        return False
    if color is not None:
        _COLOR[0] = color
    if not getattr(tk.Misc.bind, "_yeep_key", False):
        real = tk.Misc.bind

        def bind(self, sequence=None, func=None, add=None):
            r = real(self, sequence, func, add)
            if func is not None and sequence in CLICKS and getattr(self, "widgetName", "") in KINDS and not isinstance(func, str):
                _mark(self, func)
            return r
        bind._yeep_key = True
        tk.Misc.bind = bind
    if getattr(root, "_key_ready", False):
        return False
    root._key_ready = True

    def ask(path):
        try:
            return "1" if ok(root.nametowidget(path)) else "0"
        except Exception:
            return "0"
    root.tk.createcommand(_PROC, ask)
    root.bind_class(TAG, "<FocusIn>", lambda e: _ring(e.widget), add="+")
    root.bind_class(TAG, "<FocusOut>", lambda e: _unring(e.widget), add="+")
    for k in ("<Return>", "<KP_Enter>", "<space>"):
        root.bind_class(TAG, k, press, add="+")
    return True


def _mark(w, func):
    first = getattr(w, "_key_func", None) is None
    w._key_func = func
    if not first:
        return
    try:
        if str(w.cget("takefocus")) in ("0", ""):            # 軟體自己設過的不動
            w.configure(takefocus=_PROC)
            w.bindtags((TAG,) + tuple(w.bindtags()))
    except Exception:
        pass


def press(e):
    """Enter、空白鍵：在正中間點一下（按下和放開都送，綁哪一個都會動）。"""
    w = e.widget
    if not _live(w):
        return None
    top = w.winfo_toplevel()
    x, y = w.winfo_width() // 2, w.winfo_height() // 2
    rx, ry = w.winfo_rootx() + x, w.winfo_rooty() + y
    w.event_generate("<Button-1>", x=x, y=y, rootx=rx, rooty=ry)
    try:
        w.event_generate("<ButtonRelease-1>", x=x, y=y, rootx=rx, rooty=ry)
    except Exception:                                        # 按下去就把自己換掉了
        pass
    try:
        top.after(60, lambda: _back(top, w, rx, ry))
    except Exception:
        pass
    return "break"


def _back(top, w, rx, ry):
    """那一塊被重建了：焦點放回同一個位置的那一塊，不用從頭再按一輪 Tab。"""
    try:
        now = top.focus_get()
        if w.winfo_exists() and _live(w):
            if now is w:
                _ring(w)
            return
        if now is not None and now is not top and now is not w:
            return                                           # 已經有別人拿走焦點（開了小視窗、輸入框）
        x = top.winfo_containing(rx, ry)
        while x is not None:
            if ok(x):
                x.focus_set()
                return
            x = x.master
    except Exception:
        pass


def _ring(w):
    """周圍一圈框：四條細的 Frame 疊在上面，不佔位置、不會讓裡面重排。"""
    import tkinter as tk
    try:
        top = w.winfo_toplevel()
        lines = getattr(top, "_key_lines", None)
        if lines is None or not lines[0].winfo_exists():
            lines = top._key_lines = [tk.Frame(top, bd=0, highlightthickness=0, takefocus=0) for _ in range(4)]
        see(w)
        col = _COLOR[0]()
        for ln, how in zip(lines, (dict(relx=0, rely=0, relwidth=1, height=2), dict(relx=0, rely=1, y=-2, relwidth=1, height=2),
                                   dict(relx=0, rely=0, relheight=1, width=2), dict(relx=1, rely=0, x=-2, relheight=1, width=2))):
            ln.configure(bg=col)
            ln.place_forget()
            ln.place(in_=w, **how)
            ln.tkraise()
    except Exception:
        pass


def _unring(w):
    try:
        for ln in getattr(w.winfo_toplevel(), "_key_lines", None) or ():
            ln.place_forget()
    except Exception:
        pass


def see(w):
    """外面有會捲的 Canvas、這一塊在看不到的地方 → 捲進來。"""
    p, chain = w.master, w
    while p is not None:
        if getattr(p, "widgetName", "") == "canvas" and str(p.cget("yscrollcommand")):
            box = p.bbox("all")
            if box and box[3] > box[1]:
                a, h, view = w.winfo_rooty() - p.winfo_rooty(), w.winfo_height(), p.winfo_height()
                move = a - 8 if a < 0 else (min(a - 8, a + h + 8 - view) if a + h > view else 0)
                if move:
                    p.yview_moveto(max(0.0, (p.canvasy(0) + move - box[1]) / (box[3] - box[1])))
                    p.update_idletasks()
        chain, p = p, p.master
    return chain
