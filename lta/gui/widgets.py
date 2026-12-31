"""自訂元件：卡片、可捲動區塊、1D/2D 切換鈕、功能卡片清單。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import re
import tkinter as tk
from tkinter import ttk

from . import theme as T
from .colors import legible

CURSOR_END_CLASSES = ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text")


def _cursor_end(event):
    """點進（或 Tab 進）輸入框：游標放在文字最後、不全選（使用者 2026-12-11 的規則，所有 Yeep 軟體都一樣）。
    等滑鼠點下去的預設動作（把游標放在點的位置）做完才移，所以用 after_idle。"""
    w = event.widget

    def later():
        try:
            if str(w.cget("state")) in ("disabled", "readonly"):
                return                                    # 只能看的（唯讀的下拉選單、顯示用的文字框）不動
            if isinstance(w, tk.Text):
                w.mark_set("insert", "end-1c")
                return
            w.selection_clear()
            w.icursor("end")
            w.xview_moveto(1.0)                           # 字很長時看得到最後面
        except (tk.TclError, AttributeError):
            pass
    try:
        w.after_idle(later)
    except (tk.TclError, AttributeError):
        pass


def install_cursor_end(root):
    """所有文字輸入框（之後才建的也算）：點進去游標放在文字最後。用 bind_class 一次套全部，建立 App 之前呼叫一次。"""
    if getattr(root, "_lta_cursor_end", False):
        return
    for cls in CURSOR_END_CLASSES:
        root.bind_class(cls, "<FocusIn>", _cursor_end, add="+")
    root._lta_cursor_end = True


def install_unique_callbacks():
    """每一個交給 Tk 的函式，名字都不重複（v2.166.0）。
    tkinter 用物件的位址取名；元件關掉了，它的計時器（after）還留在 Tk 裡，位址剛好又分給新的元件時，時間一到會叫到別的按鈕、別的事件（自我測試遇到過一次）。
    名字不重複的話，留下來的計時器找不到人就算了。可以重複呼叫。"""
    import itertools
    import tkinter
    real = getattr(getattr(tkinter, "Misc", None), "_register", None)
    if real is None or getattr(real, "_lta_unique", False):
        return False
    count = itertools.count(1)

    def _register(self, func, subst=None, needcleanup=1):
        f = tkinter.CallWrapper(func, subst, self).__call__
        name = f"cb{next(count)}_{getattr(func, '__name__', type(func).__name__)}"
        self.tk.createcommand(name, f)
        if needcleanup:
            if self._tclCommands is None:
                self._tclCommands = []
            self._tclCommands.append(name)
        return name
    _register._lta_unique = True
    tkinter.Misc._register = tkinter.Misc.register = _register
    return True


_WIDE_COMBO = r"""
if {[llength [info commands ::ttk::combobox::PlacePopdown]] && ![llength [info commands ::ttk::combobox::LtaPlacePopdown]]} {
    rename ::ttk::combobox::PlacePopdown ::ttk::combobox::LtaPlacePopdown
    proc ::ttk::combobox::PlacePopdown {cb popdown} {
        ::ttk::combobox::LtaPlacePopdown $cb $popdown
        catch {
            set lb $popdown.f.l
            $lb configure -width 0
            set w [winfo width $cb]
            set need [expr {[winfo reqwidth $lb] + ([$lb size] > [$lb cget -height] ? [winfo reqwidth $popdown.f.sb] : 0) + 8}]
            if {$need > $w} {
                set x [winfo rootx $cb]
                set y [winfo rooty $cb]
                set W [winfo screenwidth $cb]
                if {$x + $w <= $W && $x + $need > $W} { set x [expr {$W > $need ? $W - $need : 0}] }
                set H [winfo reqheight $popdown]
                set Y [expr {$y + [winfo height $cb] + $H > [winfo screenheight $popdown] ? $y - $H : $y + [winfo height $cb]}]
                wm geometry $popdown ${need}x${H}+${x}+${Y}
            }
        }
    }
}
"""


def install_wide_combo(root):
    """下拉選單打開時，選項比格子長就把清單加寬（v2.166.0；以前照格子的寬度切掉，「扣掉熱擾動（圓的轉折…」看不到後面）。換不成就照 Tk 原本的。"""
    try:
        # 只載入那一段程式，不能真的叫 PopdownWindow：以前寫成 PopdownWindow . ，建了一半就出錯，留下一個標題是 popdown 的空視窗（v2.166.0～v2.172.0，
        # 使用者 2026-12-27：「為什麼更新會開啟 popdown 這個東西」）
        root.tk.eval("catch {auto_load ::ttk::combobox::PlacePopdown}")
        root.tk.eval(_WIDE_COMBO)
        return bool(root.tk.eval("info commands ::ttk::combobox::LtaPlacePopdown"))
    except (tk.TclError, AttributeError):
        _swallowed()
        return False


def _align_heads(event):
    """表格第一次出現時：欄位標題跟著那一欄靠左、靠右（v2.180.0：以前標題一律置中，數字靠右，標題和數字對不起來）。自己指定過的不動。"""
    tr = event.widget
    try:
        for c in tr["columns"]:
            side = str(tr.column(c, "anchor"))
            if side in ("w", "e") and str(tr.heading(c, "anchor")) == "center":
                tr.heading(c, anchor=side)
    except (tk.TclError, AttributeError):
        pass                                             # 用文字路徑找不到的元件（Tk 內部自己建的）


def install_heads(root):
    root.bind_class("Treeview", "<Map>", _align_heads, add="+")


def empty_note(tree, text):
    """清單是空的時候，在中間寫一句「為什麼是空的、要怎麼做」（v2.166.0；以前是一整片白，不知道是壞掉還是還沒有）。有東西就收起來。每次重填完叫一次。"""
    lab = getattr(tree, "_lta_empty", None)
    try:
        if tree.get_children():
            if lab is not None:
                lab.place_forget()
            return False
        if lab is None:
            lab = tree._lta_empty = tk.Label(tree, bg=T.CARD, fg=T.MUTED, font=T.font(10), justify="center", wraplength=T.px(420))
        lab.configure(text=text, bg=T.CARD, fg=T.MUTED)
        lab.place(relx=0.5, rely=0.45, anchor="center")
        return True
    except tk.TclError:
        return False


class WrapCheck(ttk.Checkbutton):
    """字太長會換行的勾選（v2.166.0；ttk 的勾選放不下就直接切掉）。configure(wraplength=寬度) 用法和標籤一樣；cget("text") 照舊是原本那一整段。"""

    BOX = 30                                            # 勾勾那一格和間隔

    def __init__(self, parent, text="", wraplength=0, **kw):
        self._raw, self._wl = str(text), 0
        super().__init__(parent, text=text, **kw)
        if wraplength:
            self.configure(wraplength=wraplength)

    def configure(self, cnf=None, **kw):
        kw = dict(cnf or {}, **kw) if isinstance(cnf, dict) or cnf is None else kw
        if not kw:
            return super().configure(cnf)
        if "text" in kw:
            self._raw = str(kw["text"])
        if "wraplength" in kw:
            self._wl = int(float(kw.pop("wraplength") or 0))
        elif "text" not in kw:
            return super().configure(**kw)
        from .wrapfix import fold
        room = self._wl - T.px(self.BOX)
        kw["text"] = fold(self._raw, ttk.Style(self).lookup("TCheckbutton", "font") or "TkDefaultFont", room) if room > T.px(60) else self._raw
        return super().configure(**kw)

    config = configure

    def cget(self, key):
        return self._raw if key == "text" else super().cget(key)

    __getitem__ = cget


def nudge_text(text, direction, big=False):
    """數字字串往上 / 往下調一格（最後一位數；big = 十倍）。不是單純的數字回 None。
    "0.35" ↑ → "0.36"；"12" ↑ → "13"；"1.5e-6" ↑ → "1.6e-6"；小數位數照原本的。"""
    m = re.fullmatch(r"\s*([+-]?)(\d+)(?:\.(\d+))?(?:([eE])([+-]?\d+))?\s*", text or "")
    if not m:
        return None
    sign, ip, fp, e, ex = m.groups()
    nd = len(fp or "")
    val = int(sign + ip + (fp or ""))
    val += (10 if big else 1) * (1 if direction > 0 else -1)
    neg = val < 0
    digits = str(abs(val)).rjust(nd + 1, "0")
    out = ("-" if neg else "") + (digits[:-nd] + "." + digits[-nd:] if nd else digits)
    return out + (e + ex if e else "")


def _nudge(event, direction):
    w = event.widget
    try:
        if str(w.cget("state")) in ("readonly", "disabled"):
            return None
        new = nudge_text(w.get(), direction, big=bool(event.state & 0x0001))
        if new is None:
            return None
        tv = str(w.cget("textvariable") or "")
        if tv:
            w.setvar(tv, new)                    # 一次寫好（先刪再打會讓參數短暫變成空白）
        else:
            w.delete(0, "end")
            w.insert(0, new)
        w.icursor("end")
        w.event_generate("<<LtaNudged>>")
    except Exception:
        return None
    return "break"


def install_number_nudge(root):
    """所有單行輸入框：裡面是數字時，↑ / ↓ 調最後一位數，Shift 一次十格（v2.105.0）。不是數字的不動作。
    自己另外綁了 ↑ / ↓ 的輸入框（搜尋、Ctrl+K）照它自己的。"""
    if getattr(root, "_lta_nudge", False):
        return
    for cls in ("TEntry", "Entry"):
        root.bind_class(cls, "<Up>", lambda e: _nudge(e, 1), add="+")
        root.bind_class(cls, "<Down>", lambda e: _nudge(e, -1), add="+")
        root.bind_class(cls, "<Shift-Up>", lambda e: _nudge(e, 1), add="+")
        root.bind_class(cls, "<Shift-Down>", lambda e: _nudge(e, -1), add="+")
    root._lta_nudge = True


NO_WHEEL_CLASSES = ("TCombobox", "TSpinbox", "Spinbox")


def _wheel_pass(event):
    """下拉選單、數字框上滾滾輪：不換選項、不改數字（使用者 2026-12-16 影片：捲參數區時色盤從 hot 變 magma、cividis），
    交給外面的可以捲動的區塊捲（ScrollFrame 用 bind_all 收）。不回傳 "break"，事件會繼續傳到 all。"""
    return None


def install_no_wheel_change(root):
    """所有下拉選單、數字框（之後才建的也算）：滾輪不改值，照樣捲動整個參數區。用 bind_class 蓋掉 ttk 預設的「滾輪換選項」。"""
    if getattr(root, "_lta_no_wheel", False):
        return
    for cls in NO_WHEEL_CLASSES:
        for ev in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                root.bind_class(cls, ev, _wheel_pass)
            except tk.TclError:
                pass
    root._lta_no_wheel = True


def card(parent, pad=12):
    """白色卡片（細邊框）。回傳外框與內容框。"""
    pad = T.px(pad)                                                           # v2.213.0：跟著螢幕縮放（以前固定 10 個像素，200 % 的螢幕上按鈕貼著邊、角被圓角蓋掉一塊）
    outer = tk.Frame(parent, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER,
                     highlightcolor=T.BORDER, bd=0)
    # v2.115.0：卡片下緣一條淡淡的陰影線（看起來浮在底色上面一點）；外觀效果關掉時和卡片同色 = 看不到
    sh = tk.Frame(outer, bg=shadow_color(), height=2)
    sh.pack(side="bottom", fill="x")
    del SHADOWS[:-63]
    SHADOWS.append(sh)
    inner = tk.Frame(outer, bg=T.CARD)
    inner.pack(fill="both", expand=True, padx=pad, pady=pad)
    round_corners(outer)
    return outer, inner


SHADOWS: list = []
CORNERS: list = []          # [(卡片外框, [四個角的 Label])]：外觀效果開 / 關時顯示 / 藏起來
CARD_RADIUS = 9


def _behind(widget):
    """卡片後面的底色（卡片的上一層；ttk 的框拿不到就用視窗底色）。"""
    try:
        return str(widget.master.cget("bg"))
    except (tk.TclError, AttributeError):
        return T.BG


def round_corners(outer, radius=None):
    """v2.116.0：卡片四個角蓋上小小的圓角圖（外面 = 後面的底色、弧線 = 邊框色）。只是四個小 Label，不改卡片的結構；
    外觀效果關掉 → 藏起來（回到直角）。回傳四個角。"""
    from . import fx as _FX
    r = T.px(radius or CARD_RADIUS)
    back = _behind(outer)
    labs = []
    for where, kw in (("nw", dict(relx=0, rely=0, x=-1, y=-1, anchor="nw")), ("ne", dict(relx=1, rely=0, x=1, y=-1, anchor="ne")),
                      ("sw", dict(relx=0, rely=1, x=-1, y=1, anchor="sw")), ("se", dict(relx=1, rely=1, x=1, y=1, anchor="se"))):
        lab = tk.Label(outer, bd=0, padx=0, pady=0, highlightthickness=0, bg=T.CARD)
        lab._lta_corner = (where, kw, r)
        labs.append(lab)
    del CORNERS[:-63]
    CORNERS.append((outer, labs))
    _paint_corners(outer, labs)
    return labs


def _paint_corners(outer, labs):
    from . import fx as _FX
    back = _behind(outer)
    for lab in labs:
        where, kw, r = lab._lta_corner
        if _FX.ON:
            img = _FX.corner(lab, r, back, T.BORDER, T.CARD, where)
            lab._img = img
            lab.configure(image=img, bg=T.CARD)
            lab.place(**kw)
            lab.lift()
        else:
            lab.place_forget()


def repaint_corners():
    n = 0
    for outer, labs in list(CORNERS):
        try:
            if outer.winfo_exists():
                _paint_corners(outer, labs)
                n += 1
            else:
                CORNERS.remove((outer, labs))
        except tk.TclError:
            try:
                CORNERS.remove((outer, labs))
            except ValueError:
                pass
    return n


def _pixels(widget, value):
    """元件選項的長度 → 像素（Windows 的 cget 回傳 Tcl 物件、也可能是 "3p" 這種寫法：一律交給 Tk 換算）。"""
    try:
        return int(widget.winfo_pixels(str(value)))
    except (tk.TclError, ValueError, TypeError):
        return 0


def shadow_color():
    from . import fx as _FX
    return T.BORDER if _FX.ON else T.CARD                                    # v2.213.0：和邊框同一個顏色（以前深一點，到圓角那裡斷掉，看得到一截一截的）


def repaint_shadows():
    """外觀效果開 / 關：卡片的陰影線換顏色（已經關掉的視窗跳過）。"""
    c = shadow_color()
    n = 0
    for sh in list(SHADOWS):
        try:
            if sh.winfo_exists():
                sh.configure(bg=c)
                n += 1
            else:
                SHADOWS.remove(sh)
        except tk.TclError:
            SHADOWS.remove(sh)
    return n


def section_title(parent, text, icon=None, color=None):
    row = tk.Frame(parent, bg=T.CARD)
    if icon:
        tk.Label(row, text=icon, bg=T.CARD, fg=color or T.MUTED, font=T.font(12, "bold")).pack(side="left", padx=(0, 6))
    lab = tk.Label(row, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"))
    lab.pack(side="left")
    return row, lab


def round_box(fr, back=None, fill=None, radius=8, line=None):
    """v2.141.0：一塊有底色的 Frame 變成圓角（四個角蓋上小圖）。顏色變了再叫一次就好；外觀效果關掉 → 直角。"""
    from . import fx as _FX
    labs = getattr(fr, "_lta_round", None)
    fr._lta_round_args = (back, fill, radius, line)
    if not _FX.ON:
        for lab in labs or ():
            lab.destroy()
        fr._lta_round = None
        return fr
    fill, back = str(fill or fr.cget("bg")), str(back or T.CARD)
    r = T.px(radius)
    hl = int(str(fr.cget("highlightthickness")) or 0)
    sig = (fill, back, r, line)
    if labs and getattr(fr, "_lta_round_sig", None) == sig:
        return fr
    if labs is None:
        labs = fr._lta_round = [tk.Label(fr, bd=0, padx=0, pady=0, highlightthickness=0) for _ in range(4)]
        px, py = (0 if isinstance(fr, tk.Label) else int(str(fr.cget(k)) or 0) for k in ("padx", "pady"))      # place 從內距裡面算起：往外推回邊上（Label 不是）
        for lab, (where, rx, ry) in zip(labs, (("nw", 0, 0), ("ne", 1, 0), ("sw", 0, 1), ("se", 1, 1))):
            lab._where = where
            lab.place(relx=rx, rely=ry, x=(px + hl) * (1 if rx else -1), y=(py + hl) * (1 if ry else -1), anchor=where)
    for lab in labs:
        lab._img = _FX.corner(lab, r, back, line or fill, fill, lab._where)
        lab.configure(image=lab._img, bg=fill)
    fr._lta_round_sig = sig
    return fr


def repaint_round(root):
    """外觀效果開 / 關之後：圓角的框、膠囊標籤照現在的狀態重畫。"""
    n, stack = 0, [root]
    while stack:
        w = stack.pop()
        try:
            stack += w.winfo_children()
            if isinstance(w, Pill):
                w.configure(text=w._o["text"])
                n += 1
            elif getattr(w, "_lta_round_args", None) is not None:
                round_box(w, *w._lta_round_args)
                n += 1
        except tk.TclError:
            continue
    return n


def paint_now(top):
    """這個元件（和裡面的）現在就畫出來，不等回到主迴圈（v2.172.0）：剛出現的小視窗，主執行緒馬上又要忙（畫圖）的話，會先看到一個空框。
    只叫它們自己重畫，不處理別的事件，所以不會在畫到一半時收到滑鼠、鍵盤。"""
    try:
        top.update_idletasks()
        todo = [top]
        while todo:
            w = todo.pop()
            if w.winfo_ismapped():
                todo += w.winfo_children()
                w.event_generate("<Expose>", x=0, y=0, width=w.winfo_width(), height=w.winfo_height())
        top.update_idletasks()
    except tk.TclError:
        _swallowed()


def conf_new(w, **kw):
    """設定元件，和現在一樣的就不設（設一次 Tk 就重畫、重排一次；問一次便宜得多）。回傳有沒有真的設。"""
    new = {k: v for k, v in kw.items() if str(w.cget(k)) != str(v)}
    if new:
        w.configure(**new)
    return bool(new)


_PILL_SIZE: dict = {}


def _measure(w, font, text):
    from tkinter import font as tkfont
    key = (w.tk, str(font), text)                           # 同樣的字量一次就好（問 Tk 一次要 1–2 ms，切換 1D／2D 有上百個）
    got = _PILL_SIZE.get(key)
    if got is None:
        fk = (w.tk, str(font))
        f = _PILL_SIZE.get(fk)
        if f is None:
            f = _PILL_SIZE[fk] = tkfont.Font(root=w, font=font)
            f._line = f.metrics("linespace")
        if len(_PILL_SIZE) > 3000:
            _PILL_SIZE.clear()
        got = _PILL_SIZE[key] = (f.measure(text), f._line)
    return got


class Pill(tk.Label):
    """膠囊形的小標籤（v2.141.0）：用起來和 tk.Label 一樣（configure / cget 的 bg、padx、pady 都照舊），底色畫成圓的。
    外觀效果關掉 → 就是普通的 Label。"""
    MINE = {"bg", "background", "padx", "pady", "text", "font", "highlightbackground", "highlightcolor", "highlightthickness", "back", "radius"}

    def __init__(self, parent, back=None, radius=None, **kw):
        self._o = dict(bg=T.CHIP, padx=0, pady=0, text="", font=T.font(9), line=None, back=back or T.CARD, radius=radius)
        super().__init__(parent, bd=0)
        self.configure(**kw)

    def configure(self, cnf=None, **kw):
        kw = dict(cnf or {}, **kw)
        if not kw:
            return super().configure()
        o = self._o
        mine = {k: kw.pop(k) for k in list(kw) if k in self.MINE}
        for k, v in mine.items():
            k = {"background": "bg", "highlightbackground": "line", "highlightcolor": None, "highlightthickness": None}.get(k, k)
            if k:
                o[k] = v
        if mine:
            kw.update(self._render(o))
        was = self.__dict__.setdefault("_was", {})           # 和現在一樣的就不設：設一次 Tk 就重畫一次（v2.172.0）
        kw = {k: v for k, v in kw.items() if k not in was or was[k] != v}
        was.update(kw)
        return super().configure(**kw) if kw else None

    config = configure

    def _render(self, o):
        from . import fx as _FX
        text, bg, back = str(o["text"]), str(o["bg"]), str(o["back"])
        px, py = int(float(str(o["padx"]))), int(float(str(o["pady"])))
        plain = dict(text=text, font=o["font"], bg=bg, padx=px, pady=py, image="", highlightthickness=1 if o["line"] else 0)
        if o["line"]:
            plain.update(highlightbackground=o["line"], highlightcolor=o["line"])
        if not _FX.ON or not text or not bg.startswith("#") or bg == back and not o["line"]:
            self._img = None
            return plain
        from . import skin
        w, h = _measure(self, o["font"], text)
        lines = text.count("\n") + 1
        img = skin.pill(self, w + 2 * px + T.px(4), h * lines + 2 * py, bg, back, o["line"], T.px(o["radius"]) if o["radius"] else None)
        self._img = img
        return dict(text=text, font=o["font"], bg=back, padx=0, pady=0, image=str(img), compound="center", highlightthickness=0)

    def cget(self, key):
        k = {"background": "bg", "highlightbackground": "line"}.get(key, key)
        if k in ("bg", "padx", "pady", "text", "font"):
            return self._o[k]
        if k == "line":
            return self._o["line"] or super().cget(key)
        return super().cget(key)

    __getitem__ = cget


class Chip(Pill):
    """小標籤，例如「13 筆」「I→V」。"""

    def __init__(self, parent, text="", fg=None, bg=None, **kw):
        self._bg_last = bg or T.CHIP
        super().__init__(parent, text=text, fg=fg or T.MUTED, bg=self._bg_last if text else T.CARD, font=T.font(9, "bold"), padx=8 if text else 0,
                         pady=2, **kw)

    def set(self, text, fg=None, bg=None):
        """空字串 = 看不到（以前還留著一個灰色的空格子，v2.134.0）。"""
        if not text:
            self.configure(text="", bg=T.CARD, padx=0)
            return
        self._bg_last = bg or self._bg_last
        self.configure(text=text, padx=8, bg=self._bg_last)
        if fg:
            self.configure(fg=fg)


_WHEEL_READY = set()
_SELF_SCROLLING = ("Treeview", "Text", "Listbox", "TCombobox", "TSpinbox", "Spinbox", "Scale", "TScale")


def scroll_dialog(win, bg=None, max_frac=0.88):
    """對話框的內容放進可以用滾輪捲動的區塊（螢幕小、125% 縮放也看得到全部）。
    回傳 ScrollFrame；內容放在 .body，建完之後呼叫 .fit() 讓視窗剛好包住內容、但不超過螢幕。"""
    sf = ScrollFrame(win, bg=bg or T.CARD)
    sf.pack(fill="both", expand=True)

    def bar(**pack):
        """最下面那一排按鈕：在捲動區的外面，內容再長都整個看得到（v2.166.0；以前跟著內容一起捲，視窗放不下時只露出上半截）。"""
        f = tk.Frame(win, bg=bg or T.CARD)
        f.pack(side="bottom", fill="x", before=sf, **pack)
        return f
    sf.bar = bar

    def fit(min_w=0):
        try:
            win.update_idletasks()
            out = []
            for c in win.pack_slaves():                      # 捲動區外面那一排按鈕也要放得下
                if c is not sf:
                    pad = [int(n) for n in re.findall(r"\d+", str(c.pack_info().get("padx", 0)))]
                    out.append(int(c.winfo_reqwidth()) + (sum(pad) if len(pad) > 1 else 2 * sum(pad)))
            w = max([sf.body.winfo_reqwidth() + sf.sb.winfo_reqwidth() + 6, int(min_w)] + out)
            rest = max(win.winfo_reqheight() - sf.winfo_reqheight(), 0)      # 捲動區塊以外的（色帶、按鈕列）：以前沒算進去，最下面的按鈕被切掉（v2.166.0）
            h = sf.body.winfo_reqheight() + 6 + rest
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            w, h = min(w, int(sw * max_frac)), min(h, int(sh * max_frac))
            x = max((sw - w) // 2, 0)
            y = max((sh - h) // 3, 0)
            win.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            _swallowed()
    sf.fit = fit
    return sf


def fit_scroll_dialog(win, sf, bottom=None, place=None, max_frac=0.88, min_size=(260, 160)):
    """可以調大小的對話框：內容在 ScrollFrame（sf.body），按鈕列（bottom）固定在最下面。
    視窗剛好包住內容、但不超過螢幕的 max_frac（150% 縮放、768 高也放得下，放不下就捲動）；可以拖大拖小。
    place(w, h) → (x, y) 決定位置（沒給就置中偏上）。回傳 (w, h)。"""
    try:
        win.update_idletasks()
        # 視窗要的大小 = 視窗現在要的（含按鈕列和它的間距）− 捲動區塊預設的大小 + 內容真正要的
        bw = bottom.winfo_reqwidth() + 6 if bottom is not None else 0
        w = max(sf.body.winfo_reqwidth() + sf.sb.winfo_reqwidth() + 6, bw)
        h = win.winfo_reqheight() - sf.winfo_reqheight() + sf.body.winfo_reqheight() + 4
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(w, int(sw * max_frac)), min(h, int(sh * max_frac))
        if place is not None:
            x, y = place(w, h)
        else:
            x, y = (sw - w) // 2, (sh - h) // 3
        x, y = min(max(int(x), 0), max(sw - w, 0)), min(max(int(y), 0), max(sh - h, 0))
        win.resizable(True, True)
        win.minsize(min(T.px(min_size[0]), w), min(T.px(min_size[1]), h))
        win.geometry(f"{w}x{h}+{x}+{y}")
        return w, h
    except Exception:
        return 0, 0


class ScrollFrame(tk.Frame):
    """可上下捲動的區塊；內容放在 self.body。

    滾輪：整個程式共用一個處理函式，找滑鼠底下最近的 ScrollFrame 來捲動，所以滑鼠停在文字、按鈕、
    子元件上也能捲（不用先移到空白處），對話框、更新視窗也一樣。"""

    def __init__(self, parent, bg=None, **kw):
        bg = bg or T.CARD
        super().__init__(parent, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        from . import edges
        edges.attach(self.canvas, self.sb.set, bg=bg)     # v2.216.0：上面、下面還有東西的時候，靠邊有一條淡淡的陰影
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        key = str(self.tk)
        if key not in _WHEEL_READY:
            _WHEEL_READY.add(key)
            self.bind_all("<MouseWheel>", ScrollFrame._dispatch, add="+")
            self.bind_all("<Button-4>", lambda e: ScrollFrame._dispatch(e, 120), add="+")
            self.bind_all("<Button-5>", lambda e: ScrollFrame._dispatch(e, -120), add="+")

    @staticmethod
    def _dispatch(e, delta=None):
        if int(getattr(e, "state", 0) or 0) & 0x0004:          # Ctrl+滾輪留給圖的放大縮小
            return None
        try:
            w = e.widget.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return None
        first = w
        while w is not None and not isinstance(w, ScrollFrame):
            try:
                w = w.master
            except Exception:
                return None
        if w is None:
            return None
        try:                                                    # 清單、文字框自己還能捲的時候讓它自己捲
            if first is not None and first.winfo_class() in _SELF_SCROLLING and hasattr(first, "yview"):   # 下拉選單、數字框沒有 yview：照舊捲外面那一塊
                top, bottom = first.yview()
                if top > 0 or bottom < 1:
                    return None
        except Exception:
            _swallowed()
        w._scroll(delta if delta is not None else getattr(e, "delta", 0))
        return "break"

    def _scroll(self, delta):
        top, bottom = self.canvas.yview()
        if (top <= 0 and bottom >= 1) or not delta:
            return
        step = -1 if delta > 0 else 1
        n = max(1, abs(int(delta)) // 120) if abs(int(delta)) >= 120 else 1   # Mac 的滾輪 delta 很小
        self.canvas.yview_scroll(step * n * 2, "units")

    def _on_wheel(self, e):
        self._scroll(getattr(e, "delta", 0))

    def to_top(self):
        self.canvas.yview_moveto(0)


def notes_dialog(parent, title, head, blocks, buttons, sub=None, accent=None, width=560, extra=None, collapse_from=None):
    """有很多段說明的對話框（例如一次跳過好幾版的更新內容）：說明區可以用滾輪捲動，按鈕固定在最下面，
    內容再多也不會超出螢幕。

    blocks  = [(小標題, [說明…]), …]
    buttons = [(文字, 回傳值, ttk 樣式), …]（由右到左排，第一個是主要按鈕）
    extra   = 可以在按鈕列左邊加東西的函式 extra(frame)
    collapse_from = 第幾段之後先收起來（v2.100.0：一次跳好幾版時只展開最新的，其他的只有一行「▸ v2.19.0（3 項）」，點一下展開）
    回傳按下的按鈕的值；按右上角關閉或 Esc = None。"""
    a = accent or T.ACCENTS["1D"]
    main = a.get("main", "#2563eb")
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=T.CARD)
    try:
        if parent.winfo_toplevel().winfo_viewable():      # 主視窗藏著時不要附在它上面（會一起看不到）
            win.transient(parent.winfo_toplevel())
        else:
            win.attributes("-topmost", True)
    except Exception:
        _swallowed()
    result = {"v": None}
    hd = tk.Frame(win, bg=main, padx=18, pady=12)
    hd.pack(side="top", fill="x")
    tk.Label(hd, text=head, bg=main, fg=a.get("on", "white"), font=T.font(13, "bold"),
             justify="left", anchor="w", wraplength=T.px(width - 40)).pack(anchor="w", fill="x")
    if sub:
        tk.Label(hd, text=sub, bg=main, fg=a.get("on", "white"), font=T.font(9), justify="left", anchor="w",
                 wraplength=T.px(width - 40)).pack(anchor="w", fill="x")
    bf = tk.Frame(win, bg=T.CARD, padx=16, pady=10)
    bf.pack(side="bottom", fill="x")                       # 先放按鈕列：視窗再矮按鈕都看得到
    tk.Frame(win, bg=T.BORDER, height=1).pack(side="bottom", fill="x")

    def done(v):
        result["v"] = v
        win.destroy()
    for k, (text, value, style) in enumerate(buttons):
        ttk.Button(bf, text=text, style=style or "TButton", command=lambda v=value: done(v)).pack(
            side="right", padx=(T.px(6), 0))
    if extra:
        extra(bf)
    box = ScrollFrame(win)
    box.pack(side="top", fill="both", expand=True, padx=16, pady=(10, 4))
    body = box.body
    body.columnconfigure(1, weight=1)
    labels, r, n_lines = [], 0, 0
    win._lta_blocks = []
    for k, (title_txt, notes) in enumerate(blocks):
        shut = collapse_from is not None and k >= collapse_from and bool(title_txt)
        head_lab = None
        if title_txt:
            head_lab = tk.Label(body, text=title_txt, bg=T.CARD, fg=a.get("text", T.TEXT), font=T.font(10, "bold"),
                                anchor="w")
            head_lab.grid(row=r, column=0, columnspan=2, sticky="w", pady=(10 if k else 0, 3))
            r += 1
            n_lines += 1
        rows = []
        for n in notes:
            star = tk.Label(body, text="✦", bg=T.CARD, fg=main, font=T.font(9))
            star.grid(row=r, column=0, sticky="nw", padx=(2, 6), pady=1)
            lab = tk.Label(body, text=n, bg=T.CARD, fg=T.TEXT, font=T.font(10), wraplength=T.px(width - 90),
                           justify="left", anchor="w")
            lab.grid(row=r, column=1, sticky="we", pady=1)
            labels.append(lab)
            rows += [star, lab]
            r += 1
            if not shut:
                n_lines += 1 + len(str(n)) // 38
        if head_lab is not None and collapse_from is not None:
            blk = dict(head=head_lab, rows=rows, title=title_txt, n=len(notes), open=not shut)

            def show(b=blk):
                b["head"].configure(text=("▾ " if b["open"] else "▸ ") + b["title"]
                                    + ("" if b["open"] else f"（{b['n']} 項，點一下展開）"))
                for w_ in b["rows"]:
                    (w_.grid if b["open"] else w_.grid_remove)()

            def toggle(e=None, b=blk, show=show):
                b["open"] = not b["open"]
                show()
            head_lab.configure(cursor="hand2")
            head_lab.bind("<Button-1>", toggle)
            blk["toggle"] = toggle
            show()
            win._lta_blocks.append(blk)

    def rewrap(e):                                          # 視窗拉寬 / 拉窄時文字跟著換行
        wl = max(e.width - T.px(40), T.px(200))
        for lab in labels:
            try:
                lab.configure(wraplength=wl)
            except tk.TclError:
                pass
    box.canvas.bind("<Configure>", lambda e: (box.canvas.itemconfigure(box._win, width=e.width), rewrap(e)), add="+")
    try:
        sh = win.winfo_screenheight()
        h = min(T.px(150) + T.px(24) * n_lines, int(sh * 0.75))
        h = max(h, T.px(260))
        win.geometry(f"{T.px(width)}x{h}")
        win.minsize(T.px(360), T.px(240))
        win.update_idletasks()
        top = parent.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - T.px(width)) // 2
        y = top.winfo_rooty() + max((top.winfo_height() - h) // 3, 20)
        win.geometry(f"+{max(x, 0)}+{max(min(y, sh - h - 60), 0)}")
    except Exception:
        _swallowed()
    win.bind("<Escape>", lambda e: done(None))
    win.protocol("WM_DELETE_WINDOW", lambda: done(None))
    try:
        win.grab_set()
        win.focus_set()
        parent.wait_window(win)
    except Exception:
        _swallowed()
    return result["v"]


class Segmented(tk.Frame):
    """大型切換鈕（1D / 2D）。"""

    def __init__(self, parent, options, command):
        super().__init__(parent, bg=T.CHIP, padx=3, pady=3)
        self.command = command
        self.buttons = []
        self.active = 0
        for i, (key, title, sub) in enumerate(options):
            b = tk.Frame(self, bg=T.CHIP, cursor="hand2", padx=10, pady=7)
            t = tk.Label(b, text=title, bg=T.CHIP, fg=T.MUTED, font=T.font(11, "bold"), cursor="hand2")
            s = tk.Label(b, text=sub, bg=T.CHIP, fg=T.MUTED, font=T.font(8), cursor="hand2")
            t.pack(anchor="w")
            s.pack(anchor="w")
            b.grid(row=0, column=i, sticky="nsew", padx=1)
            self.columnconfigure(i, weight=1, uniform="seg")
            for w in (b, t, s):
                w.bind("<Button-1>", lambda e, i=i: self.select(i))
            self.buttons.append((key, b, t, s))
            t._full, t._short = title, f"{key} 分析"
        self._compact = None
        self.bind("<Configure>", self._fit)
        self.paint()

    def _fit(self, event):
        """太窄時改成短標題、藏起副標，不會被切掉。"""
        compact = event.width < T.px(290)
        if compact == self._compact:
            return
        self._compact = compact
        for key, b, t, s in self.buttons:
            t.configure(text=t._short if compact else t._full)
            if compact:
                s.pack_forget()
            else:
                s.pack(anchor="w")

    def select(self, i, notify=True):
        if i == self.active and notify:
            return
        self.active = i
        self.paint()
        if notify:
            self.command(self.buttons[i][0])

    def paint(self):
        for i, (key, b, t, s) in enumerate(self.buttons):
            if i == self.active:
                a = T.ACCENTS[key]
                for w in (b, t, s):
                    w.configure(bg=a["main"])
                on = a.get("on", "#ffffff")
                t.configure(fg=on)
                s.configure(fg=legible(T.mix_color(on, a["main"], 0.25), a["main"]))
            else:
                for w in (b, t, s):
                    w.configure(bg=T.CHIP)
                t.configure(fg=T.MUTED)
                s.configure(fg=T.MUTED)
            round_box(b, back=T.CHIP, fill=str(b.cget("bg")), radius=7)
        round_box(self, fill=T.CHIP, radius=9)


class ChoiceBar(tk.Frame):
    """一組可點選的選項（標題 + 副標）。量測方式（4 點 / 2 點）用橫排，圖的種類（1D / 2D 磁場 / 2D 電場）用直排。
    options: [(key, 標題, 副標, 顏色 "1D"/"2D")]

    v2.98.0（使用者建議 4、5）：
    - compact：一行的小標籤（「2D 磁場 · 2」），直排的改成一列兩個；副標放在滑鼠提示 —— 矮螢幕時分析功能清單多很多空間；
    - 沒有資料（dim）的：平常縮成一行灰字（不顯示副標），compact 時藏起來（正在選的那個除外）。"""

    def __init__(self, parent, options, command, vertical=False):
        super().__init__(parent, bg=T.CARD)
        self.command = command
        self.vertical = vertical
        self.compact = False
        self.items = {}
        self.order = []
        self.active = options[0][0]
        for i, (key, title, sub, accent) in enumerate(options):
            b = tk.Frame(self, bg=T.CHIP, cursor="hand2", padx=T.px(9), pady=T.px(5))
            t = tk.Label(b, text=title, bg=T.CHIP, fg=T.MUTED, font=T.font(10, "bold"), cursor="hand2", anchor="w")
            sl = tk.Label(b, text=sub, bg=T.CHIP, fg=T.MUTED, font=T.font(8), cursor="hand2", anchor="w",
                          justify="left")
            t.pack(anchor="w", fill="x")
            sl.pack(anchor="w", fill="x")
            for w in (b, t, sl):
                w.bind("<Button-1>", lambda e, k=key: self.select(k))
            self.items[key] = dict(frame=b, title=t, sub=sl, accent=accent, visible=True, dim=False, name=title, text=sub)
            Tooltip(t, lambda k=key: self._tip(k))
            self.order.append(key)
            from . import fx as _FX                      # v2.115.0：沒選的滑過去換底色、按下變深
            _FX.hover(b, normal=lambda: T.CHIP, over=lambda: T.HOVER, also=(t, sl),
                      active=lambda k=key: k == self.active)
            b.bind("<Configure>", lambda e, k=key: k == self.active and self._overlay_soon(), add="+")
        # v2.115.0：正在選的那一個用漸層底、圓角（蓋在上面的一張畫布；底下的標籤照舊，外觀效果關掉就不蓋）
        self._ov = tk.Canvas(self, highlightthickness=0, bd=0, bg=T.CARD, cursor="hand2")
        self._ov_img = None
        self._ov_job = None
        Tooltip(self._ov, lambda: self._tip(self.active))
        self._layout()
        self.paint()

    def _tip(self, key):
        it = self.items[key]
        if it["sub"].winfo_manager():                    # 副標看得到就不用提示
            return ""
        return f"{it['name']}：{it['text']}" if it["text"] else ""

    @staticmethod
    def _count(text):
        import re as _re
        m = _re.search(r"(\d+)\s*筆", str(text or ""))
        return m.group(1) if m else ""

    def set_compact(self, on):
        on = bool(on)
        if on != self.compact:
            self.compact = on
            self._layout()
            self.paint()
        return self.compact

    def _layout(self):
        n = 0
        for c in range(4):
            self.columnconfigure(c, weight=0, uniform="")
        for key in self.order:
            it = self.items[key]
            it["frame"].grid_forget()
            show = it["visible"] and not (self.compact and it["dim"] and key != self.active)
            if not show:
                continue
            one_line = self.compact or (it["dim"] and key != self.active)
            if one_line:
                it["sub"].pack_forget()
            elif not it["sub"].winfo_manager():
                it["sub"].pack(anchor="w", fill="x")
            cnt = self._count(it["text"])
            short = it["name"].replace(" × ", "×") if self.compact else it["name"]     # 精簡時省空白（兩欄放得下）
            it["title"].configure(text=f"{short} · {cnt}" if (self.compact and cnt) else short,
                                  font=T.font(9 if self.compact else 10, "bold"))
            it["frame"].configure(pady=T.px(2 if one_line else 5), padx=T.px(7 if self.compact else 9))
            if self.vertical and not self.compact:
                it["frame"].grid(row=n, column=0, sticky="ew", pady=(0, T.px(3)))
            elif self.vertical:                          # compact：一列兩個
                it["frame"].grid(row=n // 2, column=n % 2, sticky="ew", padx=(0, T.px(3)), pady=(0, T.px(3)))
                self.columnconfigure(n % 2, weight=1, uniform="choice")
            else:
                it["frame"].grid(row=0, column=n, sticky="nsew", padx=(0, T.px(3)))
                self.columnconfigure(n, weight=1, uniform="choice")
            n += 1
        if self.vertical and not self.compact:
            self.columnconfigure(0, weight=1)

    def select(self, key, notify=True):
        if key not in self.items:
            return
        changed = key != self.active
        self.active = key
        if changed:
            self._layout()
        self.paint()
        if notify and changed:
            self.command(key)

    def set_sub(self, key, text, dim=False):
        it = self.items.get(key)
        if it:
            relayout = bool(dim) != it["dim"] or (self.compact and self._count(text) != self._count(it["text"]))
            it["sub"].configure(text=text)
            it["text"] = text
            it["dim"] = dim
            if relayout:
                self._layout()
            self.paint()

    def set_visible(self, key, visible):
        it = self.items.get(key)
        if it and it["visible"] != bool(visible):
            it["visible"] = bool(visible)
            self._layout()

    def set_wrap(self, width):
        for it in self.items.values():
            it["sub"].configure(wraplength=max(width, 80))

    def paint(self):
        for key, it in self.items.items():
            ws = (it["frame"], it["title"], it["sub"])
            if key == self.active:
                a = T.ACCENTS.get(it["accent"], next(iter(T.ACCENTS.values())))
                on = a.get("on", "#ffffff")
                for w in ws:
                    w.configure(bg=a["main"])
                it["title"].configure(fg=on)
                it["sub"].configure(fg=legible(T.mix_color(on, a["main"], 0.25), a["main"]))
            else:
                for w in ws:
                    w.configure(bg=T.CHIP)
                it["title"].configure(fg=T.BORDER if it["dim"] else T.MUTED)
                it["sub"].configure(fg=T.FAINT if it["dim"] else T.MUTED)
                round_box(it["frame"], fill=T.CHIP, radius=7)
        self._overlay_soon()

    def _overlay_soon(self):
        if getattr(self, "_ov", None) is None or self._ov_job is not None:
            return
        try:
            self._ov_job = self.after_idle(self._overlay)
        except tk.TclError:
            self._ov_job = None

    def _overlay(self):
        """正在選的那一個：蓋上一張漸層底、圓角的畫布，字照底下標籤的位置畫（回傳有沒有蓋）。"""
        from . import fx as _FX
        self._ov_job = None
        try:
            it = self.items.get(self.active)
            fr = it and it["frame"]
            if not _FX.ON or fr is None or not fr.winfo_manager() or fr.winfo_width() <= 2 or fr.winfo_height() <= 2:
                self._ov.place_forget()
                return False
            w, h = fr.winfo_width(), fr.winfo_height()
            a = T.ACCENTS.get(it["accent"], next(iter(T.ACCENTS.values())))
            on = a.get("on", "#ffffff")
            from . import skin
            self._ov_img = skin.pill(self, w, h, a["main"], T.CARD, r=T.px(7))      # v2.141.0：一塊實心的主色（漸層換掉了）
            cv = self._ov
            cv.configure(bg=T.CARD)
            cv.delete("all")
            cv.create_image(0, 0, image=self._ov_img, anchor="nw")
            for lab, fg in ((it["title"], on), (it["sub"], legible(T.mix_color(on, a["main"], 0.25), a["main"]))):
                if not lab.winfo_manager():
                    continue
                inset = _pixels(lab, lab.cget("bd")) + _pixels(lab, lab.cget("padx"))
                wrap = _pixels(lab, lab.cget("wraplength"))
                from .wrapfix import shown                      # 分好行的字（畫布自己換行的話，斷的地方會不一樣）
                cv.create_text(lab.winfo_x() + inset, lab.winfo_y() + lab.winfo_height() / 2.0, text=shown(lab),
                               anchor="w", fill=fg, font=lab.cget("font"), justify="left", width=wrap or 0)
            # place 的原點在框的內距裡面：往外推回內距，蓋滿整個框
            px_, py_ = _pixels(fr, fr.cget("padx")), _pixels(fr, fr.cget("pady"))
            cv.place(in_=fr, x=-px_, y=-py_, width=w, height=h)
            tk.Misc.tkraise(cv)                          # （Canvas.lift 是畫布裡的圖形用的）
            return True
        except (tk.TclError, TypeError, ValueError):     # 蓋不上去就不蓋（底下的標籤本來就有主色底）
            try:
                self._ov.place_forget()
            except tk.TclError:
                pass
            return False


class ChipBar(tk.Frame):
    """一排可點選的小標籤（外加條件：全部 / 磁場 / 電場 / 無外加），每個可顯示筆數。"""

    def __init__(self, parent, options, command, accent="1D"):
        super().__init__(parent, bg=T.CARD)
        self.command = command
        self.accent = accent
        self.active = options[0][0]
        self.items = {}
        self.counts = {}
        for i, (key, text, tip) in enumerate(options):
            lab = Pill(self, text=text, bg=T.CHIP, fg=T.MUTED, font=T.font(9, "bold"), padx=T.px(7),
                           pady=T.px(3), cursor="hand2")
            lab.grid(row=0, column=i, sticky="ew", padx=(0, T.px(3)))
            self.columnconfigure(i, weight=1)
            lab.bind("<Button-1>", lambda e, k=key: self.select(k))
            lab.bind("<Enter>", lambda e, k=key: self._hover(k, True))
            lab.bind("<Leave>", lambda e, k=key: self._hover(k, False))
            self.items[key] = dict(label=lab, text=text, tip=tip, enabled=True)
        self.paint()

    def _hover(self, key, inside):
        it = self.items[key]
        if key != self.active and it["enabled"]:
            it["label"].configure(bg=T.HOVER if inside else T.CHIP)

    def select(self, key, notify=True):
        if key not in self.items:
            return
        changed = key != self.active
        self.active = key
        self.paint()
        if notify and changed:
            self.command(key)

    def set_counts(self, counts):
        """counts: key -> 筆數（None = 不顯示數字）。0 筆的分類變淡，但還是可以點。"""
        self.counts = dict(counts)
        self.paint()

    def set_accent(self, accent):
        self.accent = accent
        self.paint()

    def paint(self):
        acc = T.ACCENTS.get(self.accent, next(iter(T.ACCENTS.values())))
        for key, it in self.items.items():
            n = self.counts.get(key)
            text = it["text"] + (f" {n}" if n is not None else "")
            on = key == self.active
            it["enabled"] = n is None or n > 0 or on
            it["label"].configure(text=text, bg=acc["main"] if on else T.CHIP,
                                  fg=acc.get("on", "#ffffff") if on else (T.MUTED if it["enabled"] else T.BORDER))


def short_name(name):
    """功能的短名稱（括號前面那段）：「超電流分布 J(x)（Dynes–Fulton）」→「超電流分布 J(x)」。"""
    from ..core.flow import short
    return short(name)


class FeatureList(tk.Frame):
    """依分組列出分析功能的卡片清單。"""

    def __init__(self, parent, on_select):
        super().__init__(parent, bg=T.CARD)
        self.on_select = on_select
        self.cards = {}
        self.selected = None
        self.accent = "1D"
        self._wrap_labels = []
        self._wrap = T.px(210)
        self._why, self._fold_open, self._fold_labs = {}, False, []               # v2.176.0：現在用不到的收成一列
        self._pages, self._page = {}, None                   # v2.165.0：每一類（1D、2D 磁場…）建好的卡片留著，換回來不用重建
        self.bind("<Configure>", self._rewrap)

    def _rewrap(self, event=None):
        """文字寬度跟著欄寬走（欄變窄也不會被切掉）。"""
        w = max((event.width if event is not None else self.winfo_width()) - T.px(70), 120)
        if abs(w - self._wrap) < 6:
            return
        self._wrap = w
        self._wrap_page()

    def _wrap_page(self):
        """現在這一頁的字照現在的欄寬換行。"""
        w = self._wrap
        if self._page is not None:
            self._page["wrap"] = w
        for lab in self._fold_labs:
            try:
                lab.configure(wraplength=self._fold_wrap())
            except tk.TclError:
                pass
        for lab in self._wrap_labels:
            try:
                lab.configure(wraplength=w)
                if getattr(lab, "_lta_desc", None):
                    self._set_desc(lab, lab._lta_desc)
            except tk.TclError:
                pass

    def _set_desc(self, lab, text):
        """功能的說明最多兩行（v2.134.0；以前有的長到六行，一個畫面只看得到三四個功能）；完整的在滑鼠提示。"""
        lab._lta_desc = text
        if getattr(lab, "_lta_desc_tip", None) is None:
            lab._lta_desc_tip = Tooltip(lab, lambda: lab._lta_desc if lab.cget("text").endswith("…") else "")
        try:
            from . import wrapfix as WF
            if WF.ON["on"] and self._wrap >= 24:
                lab.configure(text=WF.clamp(text, lab.cget("font"), self._wrap, 2)[0])
                return
            font_ = lab.cget("font")
            measure = lambda t: text_width(font_, t)         # noqa: E731
            lab.configure(text=T.cjk_wrap(fit_text(text, 2 * self._wrap - T.px(24), measure)))
        except (tk.TclError, TypeError):
            lab.configure(text=T.cjk_wrap(text))

    def set_items(self, analyses, accent, selected_name, probe=None, pins=(), recent=(), on_pin=None,
                  merge_last=None, on_merge=None, frequent=()):
        """pins：⭐ 釘選的功能；recent：最近用過的（新的在前）。兩者放在最上面一列小按鈕（點一下就切過去）。
        on_pin(name)：卡片右鍵「⭐ 釘選 / 取消釘選」。"""
        self.probe = probe
        self.on_pin = on_pin
        self.on_merge = on_merge
        self.accent = accent
        self._names = {a.name: a for a in analyses}
        if getattr(self, "_quick_fr", None) is None:
            self._quick_fr = tk.Frame(self, bg=T.CARD)
            self._quick_fr.pack(fill="x")
        self.refresh_quick(pins, recent, frequent)
        key = (accent, probe, tuple(a.name for a in analyses))
        if self._page is not None and self._page["key"] != key:
            self._page["frame"].pack_forget()
        pg = self._pages.pop(key, None)
        if pg is None:
            pg = self._page = dict(key=key, frame=tk.Frame(self, bg=T.CARD), cards={}, wraps=[], step=None, wrap=self._wrap, order=[], fold=None, foldbox=None)
            self.merge_last = dict(merge_last or {})        # v2.68.0：合起來的卡片上次選哪一種（卡片名稱 → 功能名稱）
            self.cards, self._wrap_labels = pg["cards"], pg["wraps"]
            self._build_page(analyses)
        else:                                                # 建過的：拿出來用，只補會變的（上次選哪一種、欄寬）
            self._page = pg
            self.cards, self._wrap_labels = pg["cards"], pg["wraps"]
            self._drop_step_card()
            self.merge_last = dict(merge_last or {})
            for c in self._uniq():
                last = self.merge_last.get(c.get("merged"))
                if c.get("merged") and last in c["members"] and last != c["active"]:
                    c["active"] = last
                    self._merged_desc(c)
            if pg["wrap"] != self._wrap:
                self._wrap_page()
        self._pages[key] = pg                                # 最近用的排最後
        while len(self._pages) > self.PAGES:
            old = self._pages.pop(next(iter(self._pages)))
            old["frame"].destroy()
        if not pg["frame"].winfo_manager():
            pg["frame"].pack(fill="x")
        self.select(selected_name, notify=False)

    PAGES = 5                   # 最多留幾頁（每頁約 200 個元件）

    def _build_page(self, analyses):
        group = None
        from ..core.flow import merge_map
        from ..core.pipeline import DETAIL
        mmap = merge_map()
        self._as_steps = set(DETAIL.values())             # v2.68.0：背景相減、線性化改成資料處理的步驟，不單獨列卡片
        for a in analyses:
            if a.name in self.cards:                       # 已經在合起來的卡片裡
                continue
            if a.name in self._as_steps:                   # 正在用（從「↗ 詳細」打開）才在最下面列出來
                continue
            if a.group != group:
                group = a.group
                head = tk.Label(self._page["frame"], text=group, bg=T.CARD, fg=T.NOTE, font=T.font(9, "bold"), anchor="w")
                head.pack(fill="x", pady=(10, 3), padx=2)
                self._page["order"].append((head, None))
            m = mmap.get(a.name)
            here = [(n, lab) for n, lab in (m[2] if m else []) if n in self._names]
            if len(here) >= 2:                             # v2.68.0：相近的功能合成一張卡片，上面選一種
                card = self._make_merged_card(m[0], m[1], here)
                for n, _lab in here:
                    self.cards[n] = card
            else:
                card = self.cards[a.name] = self._make_card(a)
            self._page["order"].append((card["frame"], card))

    # ---------------------------------------------------------------- 現在用不到的收成一列（v2.176.0，使用者 2026-12-27「有更聰明的整理方式嗎」）
    def set_relevance(self, why):
        """why：{功能名稱: 為什麼現在用不到}（core/relevance）。那些卡片收成最下面一列「其他 N 個」，點開看得到每一個和原因，點一下照樣可以用。"""
        self._why = dict(why or {})
        pg = self._page
        if pg is None:
            return
        off = [c for c in self._uniq() if all(self._why.get(n) for n in c["members"]) and self.selected not in c["members"]
               and not (pg.get("step") and set(c["members"]) & set(pg["step"]["names"]))]
        said = tuple((c.get("merged") or c["members"][0], self._why[c["active"] if c.get("active") in self._why else c["members"][0]]) for c in off)
        if pg.get("fold") == said:
            if off and pg["foldbox"] is not None:            # 在別頁點開、收起來過：這一頁跟著
                self._fold_paint()
            return
        pg["fold"] = said
        gone, shown = {id(c) for c in off}, set()
        for w, _c in pg["order"]:
            w._lta_pack = getattr(w, "_lta_pack", None) or {k: v for k, v in w.pack_info().items() if k != "in"} if w.winfo_manager() else getattr(w, "_lta_pack", {"fill": "x"})
            w.pack_forget()
        head = None
        for w, c in pg["order"]:
            if c is None:
                head = w                                     # 這一組一張都沒有剩：組名也不寫
                continue
            if id(c) in gone:
                continue
            if head is not None:
                head.pack(**head._lta_pack)
                head = None
            w.pack(**w._lta_pack)
            shown.add(id(c))
        self._fold_row(off)
        if pg.get("step"):                                   # 暫時列出來的前處理卡片一直在最下面
            pg["step"]["label"].pack_forget()
            pg["step"]["label"].pack(fill="x", pady=(10, 3), padx=2)
            for n in pg["step"]["names"]:
                f = self.cards[n]["frame"]
                kw = {k: v for k, v in f.pack_info().items() if k != "in"} if f.winfo_manager() else {"fill": "x"}
                f.pack_forget()
                f.pack(**kw)

    def _fold_wrap(self):
        w = self.winfo_width()
        return max(T.px(60), (w if w > T.px(60) else self._wrap) - T.px(24))

    def folded(self):
        """現在收起來的：[(名稱, 原因)…]。"""
        return list((self._page or {}).get("fold") or ())

    def _fold_row(self, off):
        """最下面那一列：每一頁只建一次，換一筆只改字；點開才建裡面的內容（換 run 不用新建元件，不會變慢）。"""
        pg = self._page
        fb = pg["foldbox"]
        if fb is None:
            box = tk.Frame(pg["frame"], bg=T.CARD)
            row = tk.Frame(box, bg=T.SUBTLE, cursor="hand2")
            row.pack(fill="x", padx=2)
            text = tk.Label(row, bg=T.SUBTLE, fg=T.MUTED, font=T.font(9), anchor="w", cursor="hand2", padx=T.px(8), pady=T.px(5))
            text.pack(fill="x")
            fb = pg["foldbox"] = dict(box=box, text=text, inner=tk.Frame(box, bg=T.CARD), off=[], made=None)
            for w in (row, text):                             # 整列都可以點（不只有字）
                w.bind("<Button-1>", self._fold_toggle)
        fb["off"] = off
        fb["box"].pack_forget()
        if off:
            fb["box"].pack(fill="x", pady=(T.px(8), T.px(2)))
            self._fold_paint()

    def _fold_toggle(self, _event=None):
        self._fold_open = not self._fold_open
        self._fold_paint()

    def _fold_paint(self):
        fb = self._page["foldbox"]
        off, inner = fb["off"], fb["inner"]
        conf_new(fb["text"], text=f"{'▾' if self._fold_open else '▸'} 其他 {len(off)} 個（現在選的用不到）")
        if not self._fold_open:
            if inner.winfo_manager():
                inner.pack_forget()
            return
        if fb["made"] != self._page["fold"]:
            fb["made"], self._fold_labs = self._page["fold"], []
            for w in inner.winfo_children():
                w.destroy()
            for c in off:
                name = c["active"] if c.get("merged") else c["members"][0]
                line = tk.Frame(inner, bg=T.CARD, cursor="hand2")
                line.pack(fill="x", padx=2)
                why = self._why.get(name) or next((self._why[n] for n in c["members"] if self._why.get(n)), "")
                for k, (t, fg, size) in enumerate(((short_name(c.get("merged") or name), T.TEXT, 9), (why, T.NOTE, 8))):
                    lab = tk.Label(line, text=t, bg=T.CARD, fg=fg, font=T.font(size), anchor="w", justify="left", padx=T.px(8), cursor="hand2", wraplength=self._fold_wrap())
                    lab.pack(fill="x", pady=(0 if k else T.px(4), 0))
                    self._fold_labs.append(lab)
                for w in (line, *line.winfo_children()):
                    w.bind("<Button-1>", lambda e, n=name: self.select(n))
        if not inner.winfo_manager():
            inner.pack(fill="x")

    def _drop_step_card(self):
        """拿掉暫時列在最下面的「前處理」卡片（換別的功能、換頁之後就不見）。"""
        st = self._page.get("step") if self._page else None
        if not st:
            return
        for n in st["names"]:
            c = self.cards.pop(n, None)
            if c is not None:
                for lab in (c["title"], c["desc"]):
                    if lab in self._wrap_labels:
                        self._wrap_labels.remove(lab)
                c["frame"].destroy()
        st["label"].destroy()
        self._page["step"] = None

    def _show_step_card(self, name):
        """資料處理的步驟（背景相減、線性化）被打開時，暫時在清單最下面列一張卡片（換別的功能後下次重建就不見）。"""
        a = self._names.get(name)
        if a is None or name in self.cards:
            return
        if not self._page["step"]:
            lab = tk.Label(self._page["frame"], text="前處理（平常在 🧪 資料處理）", bg=T.CARD, fg=T.NOTE,
                           font=T.font(9, "bold"), anchor="w")
            lab.pack(fill="x", pady=(10, 3), padx=2)
            self._page["step"] = dict(label=lab, names=[])
        self.cards[name] = self._make_card(a)
        self._page["step"]["names"].append(name)

    def _uniq(self):
        out, seen = [], set()
        for c in self.cards.values():
            if id(c) not in seen:
                seen.add(id(c))
                out.append(c)
        return out

    def _make_merged_card(self, title, icon_text, members):
        """一張卡片、幾個選項（例如「IV 曲線」：曲線｜微分｜上下對照）；點選項 = 選那個功能，點卡片 = 上次選的那一種。"""
        acc = T.ACCENTS[self.accent]
        names = [n for n, _l in members]
        last = self.merge_last.get(title)
        c = dict(members=names, active=last if last in names else names[0], chips={}, enabled=True, merged=title)
        fr = tk.Frame(self._page["frame"], bg=T.CARD, cursor="hand2")
        fr.pack(fill="x", pady=2)
        bar = tk.Frame(fr, bg=T.CARD, width=4)
        bar.pack(side="left", fill="y")
        icon = tk.Label(fr, text=icon_text, bg=T.CARD, fg=acc["main"], font=T.font(15, "bold"), width=2, cursor="hand2")
        icon.pack(side="left", padx=(6, 4), pady=6)
        txt = tk.Frame(fr, bg=T.CARD, cursor="hand2")
        txt.pack(side="left", fill="x", expand=True, pady=6, padx=(0, 6))
        tl = tk.Label(txt, text=T.cjk_wrap(title), bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w",
                      justify="left", wraplength=self._wrap, cursor="hand2")
        tl.pack(fill="x")
        chips = Flow(txt, bg=T.CARD, gap=T.px(3), pady=T.px(1))
        chips.pack(fill="x", pady=(2, 0))
        for n, lab in members:
            ch = Pill(chips.group(), text=lab, bg=T.CHIP, fg=T.TEXT, font=T.font(8), padx=T.px(6), pady=T.px(2),
                      cursor="hand2")
            ch.pack()
            ch.bind("<Button-1>", lambda e, n_=n: (self.select(n_), "break")[1])
            ch.bind("<Button-3>", lambda e, n_=n: self._pin_menu(e, n_))
            a = self._names.get(n)
            Tooltip(ch, (a.help.split("。")[0] if a is not None and a.help else n) + f"（{n}）")
            c["chips"][n] = ch
        desc = tk.Label(txt, text="", bg=T.CARD, fg=T.MUTED, font=T.font(T.desc_size()), anchor="w", justify="left",
                        wraplength=self._wrap, cursor="hand2")
        desc.pack(fill="x")
        self._wrap_labels += [tl, desc]
        c.update(frame=fr, bar=bar, icon=icon, title=tl, desc=desc, txt=txt, flow=chips, glyph=icon_text)
        self._look(c, False)
        for w in (fr, txt, icon, tl, desc):
            w.bind("<Button-1>", lambda e, c_=c: self.select(c_["active"]))
            w.bind("<Button-3>", lambda e, c_=c: self._pin_menu(e, c_["active"]))
            w.bind("<Enter>", lambda e, c_=c: self._hover(c_["active"], True))
            w.bind("<Leave>", lambda e, c_=c: self._hover(c_["active"], False))
        self._merged_desc(c)
        return c

    def _merged_desc(self, c):
        a = self._names.get(c["active"])
        text = (a.help.split("。")[0] if a is not None and a.help else "")
        if a is not None and a.modes is not None:
            text = f"[{a.modes_text}] " + text
        try:
            self._set_desc(c["desc"], text)
        except tk.TclError:
            pass

    def refresh_quick(self, pins=(), recent=(), frequent=None):
        """只重做最上面的「⭐ 釘選」「★ 常用」「🕘 最近用過」（不重建整個清單，換功能時不會閃、不會捲回最上面）。
        frequent = None：沿用上次的（換功能時只更新最近用過）。"""
        names = getattr(self, "_names", {})
        fr = getattr(self, "_quick_fr", None)
        if fr is None:
            return
        for w in fr.winfo_children():
            w.destroy()
        self.pins = [n for n in pins if n in names]
        if frequent is not None:
            self._frequent_src = list(frequent)
        self.frequent = [n for n in getattr(self, "_frequent_src", []) if n in names and n not in self.pins][:3]
        self.recent = [n for n in recent if n in names and n not in self.pins and n not in self.frequent][:4]
        self.quick = {}
        self._quick_row(fr, "⭐ 釘選", self.pins, names)
        self._quick_row(fr, "★ 常用", self.frequent, names)
        self._quick_row(fr, "🕘 最近用過", self.recent, names)
        if self.selected:
            acc = T.ACCENTS[self.accent]
            for lab in self.quick.get(self.selected, []):
                lab.configure(bg=acc["soft"], fg=acc["text"])

    def _quick_row(self, parent, title, lst, names):
        """最上面的捷徑：一行標題 + 每個功能一個小按鈕（圖示 + 短名稱；換行，窄欄也不會被切掉）。"""
        if not lst:
            return
        tk.Label(parent, text=title, bg=T.CARD, fg=T.NOTE, font=T.font(9, "bold"), anchor="w").pack(
            fill="x", pady=(6, 2), padx=2)
        flow = Flow(parent, bg=T.CARD, gap=T.px(4), pady=T.px(1))
        flow.pack(fill="x", padx=2)
        for n in lst:
            a = names[n]
            from . import icons as IC
            lab = Pill(flow.group(), text=short_name(n) if IC.on() else f"{a.icon} {short_name(n)}", bg=T.CHIP, fg=T.TEXT, font=T.font(9),
                       padx=T.px(8), pady=T.px(3), cursor="hand2")
            lab.pack()
            lab.bind("<Button-1>", lambda e, n=n: self.select(n))
            if title.startswith("⭐"):
                lab.bind("<Button-3>", lambda e, n=n: self._pin_menu(e, n))
            Tooltip(lab, n + ("（右鍵：取消釘選）" if title.startswith("⭐") else
                              "（這台電腦用得最多的；不想要：⚙ 設定 →「外觀」）" if title.startswith("★") else ""))
            self.quick.setdefault(n, []).append(lab)

    def _pin_menu(self, event, name):
        if self.on_pin is None:
            return
        m = tk.Menu(self, tearoff=0)
        pinned = name in getattr(self, "pins", [])
        m.add_command(label="取消釘選" if pinned else "⭐ 釘選到最上面", command=lambda: self.on_pin(name))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _make_card(self, a):
        acc = T.ACCENTS[self.accent]
        fr = tk.Frame(self._page["frame"], bg=T.CARD, cursor="hand2")
        fr.pack(fill="x", pady=2)
        bar = tk.Frame(fr, bg=T.CARD, width=4)
        bar.pack(side="left", fill="y")
        icon = tk.Label(fr, text=a.icon, bg=T.CARD, fg=acc["main"], font=T.font(15, "bold"),
                        width=2, cursor="hand2")
        icon.pack(side="left", padx=(6, 4), pady=6)
        txt = tk.Frame(fr, bg=T.CARD, cursor="hand2")
        txt.pack(side="left", fill="x", expand=True, pady=6, padx=(0, 6))
        title = tk.Label(txt, text=T.cjk_wrap(a.title(getattr(self, "probe", None)) if hasattr(a, "title") else a.name),
                         bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"),
                         anchor="w", justify="left", wraplength=self._wrap, cursor="hand2")
        title.pack(fill="x")
        desc_text = (a.help.split("。")[0] if a.help else "")
        if a.modes is not None:
            desc_text = f"[{a.modes_text}] " + desc_text
        desc = tk.Label(txt, text=T.cjk_wrap(desc_text), bg=T.CARD, fg=T.MUTED, font=T.font(T.desc_size()),
                        anchor="w", justify="left", wraplength=self._wrap, cursor="hand2")
        desc.pack(fill="x")
        self._set_desc(desc, desc_text)
        self._wrap_labels += [title, desc]
        widgets = (fr, txt, icon, title, desc)
        for w in widgets:
            w.bind("<Button-1>", lambda e, n=a.name: self.select(n))
            w.bind("<Button-3>", lambda e, n=a.name: self._pin_menu(e, n))
            w.bind("<Enter>", lambda e, n=a.name: self._hover(n, True), add="+")      # add：說明那一行自己有滑鼠提示（_set_desc），以前被這裡蓋掉、看不到完整的（v2.166.0）
            w.bind("<Leave>", lambda e, n=a.name: self._hover(n, False), add="+")
        c = dict(frame=fr, bar=bar, icon=icon, title=title, desc=desc, txt=txt, enabled=True, members=[a.name], glyph=a.icon)
        self._look(c, False)
        return c

    def _look(self, c, on, over=False):
        """v2.141.0：一張功能卡片的底色和圖示。選到的 = 圓角淡主色底＋實心的圖示；圖示是這個分析畫出來的形狀（icons.py）。"""
        from . import icons as IC
        acc = T.ACCENTS[self.accent]
        bg = acc["soft"] if on else T.HOVER if over else T.CARD
        from . import fx as _FX
        sig = (bg, on, c["enabled"], acc["main"], IC.on(), _FX.ON)
        if c.get("sig") == sig:
            return
        c["sig"] = sig
        for k in ("frame", "icon", "title", "desc", "txt"):
            c[k].configure(bg=bg)
        fl = c.get("flow")
        if fl is not None:
            fl.bg = bg
            for w in [fl] + [g for g, _r in fl.groups]:
                w.configure(bg=bg)
            for ch in c["chips"].values():
                ch.configure(back=bg)
        drawn = False
        if IC.on():
            ok = c["enabled"]
            pic = IC.feature(self.accent, c.get("merged") or c["members"][0])
            drawn = IC.put(c["icon"], pic, c["glyph"], box=34, size=22, r=9, back=bg, fill=acc["main"] if on else acc["soft"] if ok else T.SUBTLE,
                           color=acc["on"] if on else acc["text"] if ok else T.FAINT)
            if drawn:
                c["icon"].configure(width=0)
        c["bar"].configure(bg=bg if drawn else acc["main"] if on else T.CARD)
        round_box(c["frame"], fill=bg, radius=9)

    def _paint(self, name, bg):
        self._look(self.cards[name], False, over=bg != T.CARD)

    def _hover(self, name, inside):
        if name not in self.cards or self.selected in self.cards[name]["members"]:
            return
        self._paint(name, T.HOVER if inside else T.CARD)

    def select(self, name, notify=True):
        acc = T.ACCENTS[self.accent]
        if name not in self.cards and name in getattr(self, "_as_steps", ()):
            self._show_step_card(name)
        for c in self._uniq():
            on = name in c["members"]
            if on and c.get("merged"):
                if c["active"] != name or self.merge_last.get(c["merged"]) != name:
                    self.merge_last[c["merged"]] = name
                    if self.on_merge is not None:
                        try:
                            self.on_merge(c["merged"], name)
                        except Exception:
                            _swallowed()
                c["active"] = name
                self._merged_desc(c)
            self._look(c, on)
            c["title"].configure(fg=acc["text"] if on else (T.TEXT if c["enabled"] else T.FAINT))
            for n, ch in (c.get("chips") or {}).items():
                act = on and n == name
                try:
                    ch.configure(bg=acc["main"] if act else T.CARD if on else T.CHIP, fg=acc["on"] if act else
                                 (T.TEXT if c.get("en", {}).get(n, True) else T.FAINT))
                except tk.TclError:
                    pass
        for n, labs in (getattr(self, "quick", None) or {}).items():
            for lab in labs:
                try:
                    lab.configure(bg=acc["soft"] if n == name else T.CHIP, fg=acc["text"] if n == name else T.TEXT)
                except tk.TclError:
                    pass
        self.selected = name
        if name in self.cards and any(all(self._why.get(n) for n in c["members"]) and name in c["members"] for c in self._uniq()):
            if self._page.get("fold"):                        # 選了收起來的那一個（搜尋、下一步、點「其他」）：卡片回到原本的位置
                self.set_relevance(self._why)
        if notify:
            self.on_select(name)

    def set_enabled(self, enabled: dict):
        """依目前選取的資料，把不支援的功能變淡。enabled: 名稱 -> bool（合起來的卡片：有一種可以用就算可以）"""
        acc = T.ACCENTS[self.accent]
        for c in self._uniq():
            en = {n: enabled.get(n, True) for n in c["members"]}
            ok = any(en.values())
            c["enabled"], c["en"] = ok, en
            conf_new(c["icon"], fg=acc["main"] if ok else T.BORDER)
            self._look(c, self.selected in c["members"])
            if self.selected not in c["members"]:
                conf_new(c["title"], fg=T.TEXT if ok else T.FAINT)
            conf_new(c["desc"], fg=T.MUTED if ok else T.BORDER)
            for n, ch in (c.get("chips") or {}).items():
                if not (self.selected == n):
                    try:
                        ch.configure(fg=T.TEXT if en[n] else T.FAINT)
                    except tk.TclError:
                        pass


class Paned(tk.PanedWindow):
    """可拖曳的分隔區塊。拖曳時只顯示一條線，放開才重新排版 → 不會卡頓（ttk.Panedwindow 會一直重畫）。"""

    def __init__(self, parent, orient="horizontal"):
        super().__init__(parent, orient=orient, opaqueresize=False, sashwidth=T.px(8), sashrelief="flat",
                         bg=T.BG, bd=0, showhandle=False, sashpad=0)
        self._horizontal = orient == "horizontal"

    def add_pane(self, child, stretch=True, size=None, minsize=120):
        kw = {"stretch": "always" if stretch else "never", "minsize": minsize}
        if size:
            kw["width" if self._horizontal else "height"] = size
        self.add(child, **kw)

    def get_sash(self, i):
        try:
            x, y = self.sash_coord(i)
            return int(x if self._horizontal else y)
        except (tk.TclError, TypeError, ValueError):
            return None

    def set_sash(self, i, pos):
        try:
            x, y = self.sash_coord(i)
            if self._horizontal:
                self.sash_place(i, int(pos), y)
            else:
                self.sash_place(i, x, int(pos))
        except (tk.TclError, TypeError, ValueError):
            pass


class Tooltip:
    """滑鼠停在元件上 0.7 秒顯示說明。

    v2.97.0（使用者 2026-12-21：提示蓋住參數區、停在那裡沒收掉）：
    - 只在滑鼠「真的動過」之後才出現：版面變動讓元件剛好跑到停著的滑鼠下面（沒有移動）不顯示；
    - 要顯示時再確認滑鼠真的在這個元件上；同一時間只有一個提示；8 秒後自己收起；捲動、按鍵也收。"""

    DELAY_MS = 700
    AUTO_HIDE_MS = 8000
    _current = None                  # 現在顯示的那一個（同一時間只有一個）
    _last_motion = 0.0               # 整個程式最後一次滑鼠移動的時間
    last_user = 0.0                  # 使用者最後一次動滑鼠、按鍵的時間（v2.165.0：背景讀檔看這個讓路）
    _press = None                    # 最後一次按下：(時間, x, y)
    _hooked = set()                  # 已經掛上「滑鼠移動」紀錄的視窗

    def __init__(self, widget, text, wrap=480):
        self.widget, self.text, self.wrap = widget, text, wrap
        try:
            widget._lta_tip = self                       # v2.67.0：「這是什麼？」讀得到說明
        except Exception:
            _swallowed()
        self.win = None
        self.job = None
        self.hide_job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Motion>", self._moved, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<MouseWheel>", self._hide, add="+")
        try:
            top = widget.winfo_toplevel()
            if str(top) not in Tooltip._hooked:
                Tooltip._hooked.add(str(top))
                top.bind_all("<Motion>", Tooltip._note_motion, add="+")
                top.bind_all("<ButtonPress>", Tooltip._note_press, add="+")
                top.bind_all("<KeyPress>", Tooltip._note_key, add="+")
        except Exception:
            _swallowed()

    @staticmethod
    def _note_motion(event=None):
        import time as _t
        Tooltip._last_motion = Tooltip.last_user = _t.monotonic()

    @staticmethod
    def _note_key(event=None):
        import time as _t
        Tooltip.last_user = _t.monotonic()
        Tooltip.hide_current()

    @staticmethod
    def _note_press(event=None):
        """按過了就不用再提示（v2.137.0）：滑鼠離開按下的位置 12 px 以上才會再出現，不然提示會蓋住剛打開的視窗。"""
        import time as _t
        Tooltip._press = (_t.monotonic(), getattr(event, "x_root", 0), getattr(event, "y_root", 0))
        Tooltip.last_user = Tooltip._press[0]
        Tooltip.hide_current()

    @staticmethod
    def pressed_within(sec):
        """使用者在幾秒內按過滑鼠（分得出「使用者點的」還是程式自己切換的）。"""
        import time as _t
        return Tooltip._press is not None and _t.monotonic() - Tooltip._press[0] < sec

    @classmethod
    def hide_current(cls):
        cur = cls._current
        if cur is not None:
            cur._hide()

    def _moved(self, event=None):
        self._note_motion()
        if self.win is None:
            self._schedule()

    def _schedule(self, event=None):
        self._cancel()
        try:
            self.job = self.widget.after(self.DELAY_MS, self._show)
        except Exception:
            self.job = None

    def _cancel(self):
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except Exception:
                _swallowed()
            self.job = None

    def _pointer_on_widget(self):
        try:
            px, py = self.widget.winfo_pointerxy()
            w = self.widget.winfo_containing(px, py)
            while w is not None:
                if w is self.widget:
                    return True
                w = w.master
        except Exception:
            return False
        return False

    def _show(self, force=False):
        import time as _t
        self.job = None
        if self.win is not None:
            return
        if not force:
            if _t.monotonic() - Tooltip._last_motion > (self.DELAY_MS / 1000.0) + 1.5:
                return                                  # 滑鼠沒動（是版面變動讓元件跑到滑鼠下面）
            if not self._pointer_on_widget():
                return
            if Tooltip._press is not None:
                px, py = self.widget.winfo_pointerxy()
                if abs(px - Tooltip._press[1]) + abs(py - Tooltip._press[2]) < T.px(12):
                    return                              # 剛按過、滑鼠還停在原地
                Tooltip._press = None
        try:
            text = self.text() if callable(self.text) else self.text      # 也可以給函式（每次顯示時才算）
            if not text:                                                     # 沒有要說的（例如一行就放得下）不顯示空框
                return
            Tooltip.hide_current()
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.win = tk.Toplevel(self.widget)
            self.win.wm_overrideredirect(True)
            self.win.wm_geometry(f"+{x}+{y}")
            from . import wrapfix as WF
            if WF.ON["on"]:                                                 # v2.216.0：每一行差不多長（以前第一行塞滿、最後一行剩幾個字）
                text = WF.fold(text, T.font(9), T.px(self.wrap), even=True)
            tk.Label(tip_box(self.win), text=text, bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                     wraplength=T.px(self.wrap), padx=T.px(10), pady=T.px(6)).pack()
            paint_now(self.win)
            Tooltip._current = self
            self.hide_job = self.widget.after(self.AUTO_HIDE_MS, self._hide)
        except Exception:
            self.win = None

    def _hide(self, event=None):
        self._cancel()
        if self.hide_job is not None:
            try:
                self.widget.after_cancel(self.hide_job)
            except Exception:
                _swallowed()
            self.hide_job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                _swallowed()
            self.win = None
        if Tooltip._current is self:
            Tooltip._current = None


def tip_box(win):
    """滑鼠提示的框（v2.166.0）：細的淡色邊線（以前是黑框），Windows 11 小圓角（winlook）。回傳放內容的 Frame。"""
    win._lta_tip = True
    box = tk.Frame(win, bg=T.CARD, bd=0, highlightthickness=1, highlightbackground=T.mix_color(T.BORDER, T.TEXT, 0.22))
    box.pack()
    return box


class RowTip:
    """清單（Treeview）的列提示：滑鼠停在某一列 0.5 秒，顯示 text_for(列 id) 回傳的文字（空字串 = 不顯示）。"""

    def __init__(self, tree, text_for, delay=500, ahead=None):
        """ahead(列 id)：滑鼠停 0.12 秒就先叫（提示出現之前先在背景把縮圖畫好；一路掃過去的列不會叫）。"""
        self.tree, self.text_for, self.delay, self.ahead = tree, text_for, delay, ahead
        self.win, self.job, self.row, self.ahead_job = None, None, None, None
        tree.bind("<Motion>", self._move, add="+")
        tree.bind("<Leave>", self.hide, add="+")
        tree.bind("<ButtonPress>", self.hide, add="+")
        tree.bind("<MouseWheel>", self.hide, add="+")

    def _move(self, e):
        try:
            row = self.tree.identify_row(e.y)
        except Exception:
            return
        if row == self.row:
            return
        self.hide()
        self.row = row
        if row:
            self.job = self.tree.after(self.delay, lambda: self._show(row, e.x_root, e.y_root))
            if self.ahead is not None:
                self.ahead_job = self.tree.after(120, lambda: self._go_ahead(row))

    def _go_ahead(self, row):
        self.ahead_job = None
        if row == self.row:
            try:
                self.ahead(row)
            except Exception:
                _swallowed()

    def refresh(self):
        """內容變了（例如縮圖畫好了）：在原位置重新顯示。"""
        if self.row and getattr(self, "_pos", None):
            row, (x, y) = self.row, self._pos
            if self.win is not None:
                try:
                    self.win.destroy()
                except Exception:
                    _swallowed()
                self.win = None
            self._show(row, x, y)

    def _show(self, row, x, y):
        self.job = None
        self._pos = (x, y)
        if self.win is not None:                     # 還有上一個：先關掉（不然會留在畫面上）
            try:
                self.win.destroy()
            except Exception:
                _swallowed()
            self.win = None
        if not self._still(row):                     # 等的時候清單捲走了：那一列已經不在滑鼠下面
            self.row = None
            return
        try:
            text = self.text_for(row)
        except Exception:
            text = ""
        image = None
        if isinstance(text, tuple):                  # (文字, 縮圖)
            text, image = text
        if not text and image is None:
            return
        try:
            self.win = tk.Toplevel(self.tree)
            self.win.wm_overrideredirect(True)
            box = tip_box(self.win)
            if image is not None:
                tk.Label(box, image=image, bg=T.CARD, borderwidth=0).pack(side="top", padx=6, pady=(6, 0))
            if text:
                tk.Label(box, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                         wraplength=T.px(320 if image is not None else 460), padx=T.px(10), pady=T.px(6)).pack(side="top", anchor="w")
            self.win.update_idletasks()
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
            yy = y + 18 if y + 18 + h < sh - 40 else max(y - h - 12, 0)      # 底部放不下就放到滑鼠上方
            self.win.wm_geometry(f"+{min(x + 14, sw - w - 8)}+{yy}")
            paint_now(self.win)
            self.tree.after(250, lambda w_=self.win: self._watch(w_, row))
        except Exception:
            if self.win is not None:
                try:
                    self.win.destroy()
                except Exception:
                    _swallowed()
            self.win = None

    def _still(self, row):
        """滑鼠現在還在那一列上嗎（清單用捲軸、鍵盤、重新整理捲走時，滑鼠沒動也會換列）。"""
        t = self.tree
        try:
            return t.identify_row(t.winfo_pointery() - t.winfo_rooty()) == row
        except Exception:
            return False

    def _watch(self, win, row):
        """提示開著時每 0.25 秒看一次：滑鼠下面已經不是那一列 → 收起來（v2.143.0：以前會留著別筆的小圖）。"""
        if self.win is not win or win is None:
            return
        try:
            if self._still(row):
                self.tree.after(250, lambda: self._watch(win, row))
            else:
                self.hide()
                self.row = None
        except Exception:
            _swallowed()

    def hide(self, e=None):
        for name in ("job", "ahead_job"):
            if getattr(self, name) is not None:
                try:
                    self.tree.after_cancel(getattr(self, name))
                except Exception:
                    _swallowed()
                setattr(self, name, None)
        if e is not None:                        # 離開、按下、捲動：下次移動時重新計時
            self.row = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                _swallowed()
            self.win = None


def _both(pad):
    """pack 的 padx／pady：一個數字 = 兩邊各這麼多，兩個 = (左, 右)。回傳兩邊加起來。"""
    v = [float(x) for x in (pad if isinstance(pad, (tuple, list)) else str(pad).split())]
    return int(sum(v) if len(v) > 1 else 2 * sum(v))


def req_size(w):
    """這個框要多大。剛建好、Tk 還沒排過的會說要 1 px → 從裡面 pack 的元件加起來（v2.168.0）。
    不然第一次會照 1 px 排成一直條、撐高好幾列再縮回來，圖跟著被推下去又彈回來：每次重畫都閃一下。"""
    rw, rh = int(w.winfo_reqwidth()), int(w.winfo_reqheight())
    if rw > 1:
        return rw, rh
    total_w = total_h = 0
    for c in w.pack_slaves():
        q = c.pack_info()
        cw, ch = req_size(c)
        cw, ch = cw + _both(q.get("padx", 0)) + _both(q.get("ipadx", 0)), ch + _both(q.get("pady", 0)) + _both(q.get("ipady", 0))
        if q.get("side") in ("left", "right"):
            total_w, total_h = total_w + cw, max(total_h, ch)
        else:
            total_w, total_h = max(total_w, cw), total_h + ch
    return (total_w, total_h) if total_w else (rw, rh)


def _pads(v):
    """padx 的值（4、(0, 4)、"0 4"）→ (左, 右)。"""
    q = [int(float(x)) for x in re.findall(r"-?[0-9.]+", str(v))] or [0]
    return q[0], q[-1]


def pack_row(managed, want):
    """一排按鈕照順序排好（v2.169.0）。managed：這一排由我們決定要不要出現的全部按鈕；want：[(按鈕, padx)] 要出現的、照順序。
    已經在位置上的完全不動，只拿掉不要的、插進少的：全部拿掉再放回去的話，要等回到主迴圈才會畫出來，那一排會空白一下
    （1D ↔ 2D 切換時工具列以前空白 0.05～0.2 秒）。回傳動了幾顆。"""
    n, ids = 0, {id(b) for b, _p in want}
    for b in managed:
        if id(b) not in ids and b.winfo_manager() == "pack":
            b.pack_forget()
            n += 1
    rows = {}
    for b, pad in want:
        rows.setdefault(str(b.master), []).append((b, pad))
    for row in rows.values():
        mine = {str(b) for b, _p in row}
        now = [str(w) for w in row[0][0].master.pack_slaves() if str(w) in mine]
        if now != [str(b) for b, _p in row if str(b) in now]:                     # 順序不一樣：整排重排
            for b, _p in row:
                b.pack_forget()
            now = []
        first = next((b for b, _p in row if str(b) in now), None)
        prev = None
        for b, pad in row:
            if str(b) in now:
                if _pads(b.pack_info().get("padx", 0)) != _pads(pad):
                    b.pack_configure(padx=pad)
            else:
                where = dict(after=prev) if prev is not None else dict(before=first) if first is not None else {}
                b.pack(side="left", padx=pad, **where)
                n += 1
            prev = b
    return n


class Flow(tk.Frame):
    """會自動換行的一列：放不下時，後面的群組換到下一行（不會被切掉）。
    用法：g = flow.group(); 在 g 裡 pack 標籤與元件。right=True 的群組靠右（同一行放得下時）。"""

    def __init__(self, parent, bg, gap=None, pady=None, **kw):
        super().__init__(parent, bg=bg, **kw)
        self.bg = bg
        self.gap = T.px(10) if gap is None else gap
        self.vpad = T.px(3) if pady is None else pady
        self.groups = []
        self._last = None
        self.bind("<Configure>", lambda e: self.reflow())

    def group(self, right=False):
        g = tk.Frame(self, bg=self.bg)
        self.groups.append((g, right))
        self.after_idle(self.reflow)
        # 群組裡之後才放進 / 拿掉元件（例如座標範圍的子圖選單）時寬度會變：重新排，才不會和旁邊的群組疊在一起
        g.bind("<Configure>", lambda e: self.after_idle(self.reflow), add="+")
        return g

    def clear(self):
        """拿掉全部的群組（重建內容用；v2.68.0）。"""
        for g, _r in self.groups:
            try:
                g.destroy()
            except tk.TclError:
                pass
        self.groups = []
        self._last = None

    def reflow(self, event=None):
        try:
            width = int(self.winfo_width())
        except (tk.TclError, TypeError, ValueError):
            return
        alive = []
        for g, r in self.groups:                       # 被拿掉的群組（元件已經不在）不排
            try:
                gone = g.winfo_exists() in (0, False)
            except tk.TclError:
                gone = True
            if not gone:
                alive.append((g, r))
        self.groups = alive
        shown = []
        for g, r in alive:                             # 裡面的元件全部收起來的群組不佔位置（Tk 會留著原本的大小，以前空一整列；v2.143.0）
            try:
                empty = bool(g.winfo_children()) and not (g.pack_slaves() or g.grid_slaves() or g.place_slaves())
            except (tk.TclError, AttributeError):
                empty = False
            if empty:
                g.place_forget()
            else:
                shown.append((g, r))
        if width <= 1:                                 # 剛建好、還沒排過：用外框的寬度；外框也還沒有就先當作一行放得下
            w = self.master
            while w is not None and width <= 1:
                width, w = int(w.winfo_width()), getattr(w, "master", None)
            width = width if width > 1 else 100000
        sizes = []
        for g, right in shown:
            try:
                sizes.append(req_size(g))
            except (tk.TclError, TypeError, ValueError):
                sizes.append((100, 24))
        key = (width, tuple(sizes), tuple(str(g) for g, _r in shown))
        if key == self._last:
            return
        self._last = key
        rows, row, x = [], [], self.gap // 2
        for (g, right), (w, h) in zip(shown, sizes):
            if row and x + w > width - self.gap // 2:
                rows.append(row)
                row, x = [], self.gap // 2
            row.append((g, right, w, h, x))
            x += w + self.gap
        if row:
            rows.append(row)
        y = self.vpad
        for row in rows:
            rh = max(h for _, _, _, h, _ in row)
            right_items = [it for it in row if it[1]]
            rx = width - self.gap // 2
            for g, right, w, h, x in reversed(right_items):
                rx -= w
                if rx < x:
                    rx = x
                g.place(x=rx, y=y + (rh - h) // 2)
                rx -= self.gap
            for g, right, w, h, x in row:
                if not right:
                    g.place(x=x, y=y + (rh - h) // 2)
            y += rh + self.vpad
        try:
            if int(self.cget("height") or 0) != y:
                self.configure(height=y)
        except (tk.TclError, TypeError, ValueError):
            pass


from ..core.textfit import fit_text  # noqa: E402  （v2.85.0：不用 Tk 也能測）


def two_lines(full, width, measure):
    """v2.97.0：放不下一行時拆成兩行，第二行還放不下才加「…」。先找「（」前面、「、」「·」「：」後面這種自然的地方（第一行至少要佔一半），
    沒有就照中文換行的規矩（v2.166.0：以前第二行會用「、」開頭，或只剩一個「率」）。"""
    if measure(full) <= width:
        return full
    best = 0
    for k, ch in enumerate(full):
        cut = k if ch in "（(" else k + 1 if ch in "、·：" else 0
        if cut and measure(full[:cut].rstrip()) <= width:
            best = cut
    if best and measure(full[:best]) >= 0.5 * width and measure(full[best:].lstrip()) <= width:
        return full[:best].rstrip() + "\n" + full[best:].lstrip()
    from ..core.textfit import clamp_lines
    return clamp_lines(full, width, 2, measure)[0]


_FONTS, _WIDTHS = {}, {}


def text_width(font, text):
    """文字寬度（像素），有快取（v2.138.0）。一次量測要問 Tk 一趟，中文字型要找備用字型、特別慢；
    一行提示要二分搜尋量 7 次，每畫一張圖有十幾行 → 量到佔畫圖時間的一成多。"""
    import tkinter.font as tkfont
    fk = (str(font), id(getattr(tk, "_default_root", None)))     # 換了視窗（測試）：字型物件不能共用
    key = (fk, text)
    v = _WIDTHS.get(key)
    if v is None:
        f = _FONTS.get(fk)
        if f is None:
            if len(_FONTS) > 60:
                _FONTS.clear()
            f = _FONTS[fk] = tkfont.Font(font=font)
        if len(_WIDTHS) > 6000:
            _WIDTHS.clear()
        v = _WIDTHS[key] = f.measure(text)
    return v


def one_line(label, text=None, expand=False, lines=1):
    """v2.85.0（第二份清單「圖上方併成 1–2 列」「功能說明一行」）：Label 平常只佔一行，放不下的部分變「…」，
    滑鼠移上去看完整的。expand=True：點一下展開成完整的幾行，再點一下收回一行（記在 label._lta_open）。
    one_line(label) 安裝；one_line(label, 文字) 換文字（完整的記在 label._lta_full）。"""
    if not getattr(label, "_lta_one", False):
        label._lta_one = True
        label._lta_open = False
        label._lta_full = label.cget("text")
        label.configure(wraplength=0)

        def refit(e=None):
            try:
                w = (e.width if e is not None else label.winfo_width()) - T.px(6)
                if label._lta_open:
                    label.configure(text=label._lta_full, wraplength=max(w, 80))
                    return
                font = label.cget("font")
                ww = w if w > 20 else 10 ** 6
                key = (label._lta_full, ww, str(font), getattr(label, "_lta_lines", 1))
                if key == getattr(label, "_lta_fit", (None,))[:4] and label.cget("text") == label._lta_fit[4]:
                    return                                   # 一樣的字、一樣的寬度：不用再量
                m = lambda t: text_width(font, t)            # noqa: E731
                txt = (two_lines(label._lta_full, ww, m) if getattr(label, "_lta_lines", 1) >= 2
                       else fit_text(label._lta_full, ww, m))
                label.configure(wraplength=0, text=txt)
                label._lta_fit = key + (txt,)
            except tk.TclError:
                pass
        label._lta_refit = refit
        label.bind("<Configure>", refit, add="+")
        if getattr(label, "_lta_tip", None) is None:
            Tooltip(label, lambda: label._lta_full if (label.cget("text") != label._lta_full and not label._lta_open) else "")
        if expand:
            def toggle(e=None):
                label._lta_open = not label._lta_open
                refit()
            label.bind("<Button-1>", toggle, add="+")
            label.configure(cursor="hand2")
            label._lta_toggle = toggle
    if lines != 1 or not hasattr(label, "_lta_lines"):
        label._lta_lines = int(lines or 1)
    if text is not None:
        label._lta_full = str(text)
        label._lta_refit()
    return label
