"""介面上的中文換行（v2.166.0，使用者 2026-12-26：所有介面都可以繼續美化）。

Tk 只會在空白的地方換行：中文句子裡有一個空白就提早斷、右邊空一大塊；沒有空白時英文字、數字會從中間切開（「Fr」「aunhofer」）；
句號、右括號還會自己跑到下一行。這裡在標籤（tk.Label、ttk.Label）有寬度上限（wraplength）時，先照排版的規矩分好行（core/textfit.wrap_lines）再交給 Tk。

做法和單色圖示（monoicons）一樣：一個地方換 —— tkinter 建元件、configure 都會經過 `Misc._options`，程式裡不用改。
cget("text") 照舊回傳原本那一整段（比對、提示、測試都不受影響）；要拿分好行的用 shown(標籤)。沒有中文的、沒有寬度上限的都不動。
"""
from __future__ import annotations

import re

from ..core.quiet import swallowed as _swallowed
from ..core.textfit import clamp_lines, even_lines, has_wide, wrap_lines

_ORIG = {}
ON = {"on": False}
_RUN = re.compile(r"[\u4e00-\u9fff]+|[0-9]+| +|[A-Za-z_./:\\-]+|.", re.S)


SPARE = 3            # 分行時先少算這幾個像素：字寬量出來都是整數，一行加起來會差一兩個；差一個像素 Tk 就會自己再斷一次，多出一行


def measurer(font):
    """這個字型的量法：中文字、數字各自都一樣寬（只量一種），英文一個字一個字量、記住。
    一次問 Tk 要將近 1 ms（中文要找備用字型），整段直接量的話，開一個視窗光分行就要一兩百 ms。
    同一個字量 20 個再除以 20：只量一個的話四捨五入，50 個字就差十幾個像素（說明提早斷行、多空一行）。"""
    from .widgets import text_width

    def one(c):
        return text_width(font, c * 20) / 20.0
    han, dig, sp = one("中"), one("0"), one(" ")

    def m(t):
        w = 0.0
        for run in _RUN.findall(t):
            c = run[0]
            if "\u4e00" <= c <= "\u9fff":
                w += len(run) * han
            elif "0" <= c <= "9":
                w += len(run) * dig
            elif c == " ":
                w += len(run) * sp
            elif len(run) == 1:
                w += one(c)
            else:
                w += text_width(font, run)
        return w
    return m


def fold(text, font, width, even=False):
    """一段字照寬度分好行（還是一整段，中間是 \\n）。even：每一行差不多長（粗的標題、滑鼠提示）。"""
    return "\n".join((even_lines if even else wrap_lines)(text, width - SPARE, measurer(font)))


def clamp(text, font, width, lines):
    """最多幾行，放不下加「…」→ (分好行的字, 有沒有切掉)。"""
    return clamp_lines(text, width - SPARE, lines, measurer(font))


def shown(label):
    """標籤現在畫面上的字（分好行的）；沒有分過就是原本的字。"""
    got = getattr(label, "_lta_wrap", None)
    return got[1] if got else label.cget("text")


def _pixels(w, v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return int(w.winfo_fpixels(v))


def _label(w, res):
    """res = 要交給 Tk 的 ("-選項", 值, …)；標籤的文字、寬度、字型有變就重新分行。
    寬度、字型記在標籤上（都會經過這裡），沒有寬度上限的標籤（大多數）只多查一次字典。"""
    opt = dict(zip(res[::2], res[1::2]))
    if "-wraplength" in opt:
        v = opt["-wraplength"]
        w._lta_wl = _pixels(w, v) if v not in (None, "", 0, "0") else 0
    if opt.get("-font"):
        w._lta_wf = opt["-font"]
    old = getattr(w, "_lta_wrap", None)
    width = getattr(w, "_lta_wl", 0)
    raw = opt.get("-text")
    if raw is not None:
        raw = w._lta_wt = raw if isinstance(raw, str) else str(raw)      # 先記著：很多標籤是先有字，之後視窗多寬才設寬度上限
    if not old and width < 24:
        return res
    if not ({"-text", "-wraplength", "-font"} & opt.keys()) or opt.get("-textvariable"):
        return res
    if raw is None:
        raw = old[0] if old else getattr(w, "_lta_wt", "")       # 只換寬度：用原本那一段字重新分行
    w._lta_wrap = None
    text = raw
    if width >= 24 and has_wide(raw):
        font = getattr(w, "_lta_wf", "") or _style_font(w) or "TkDefaultFont"
        text = fold(raw, font, width, even="bold" in str(font))
        if text != raw:
            w._lta_wrap = (raw, text)
    if "-text" in opt:
        return tuple(x for k, v in opt.items() for x in (k, text if k == "-text" else v)) if text != raw else res
    return res + ("-text", text) if (old or text != raw) else res


def _style_font(w):
    """ttk 的標籤沒有自己指定字型：用樣式的。"""
    if getattr(w, "widgetName", "") != "ttk::label":
        return ""
    from tkinter import ttk
    try:
        return ttk.Style(w).lookup(str(getattr(w, "_lta_ws", "") or "TLabel"), "font") or ""
    except Exception:
        _swallowed()
        return ""


def install(on=True):
    """打開 / 關掉（可以重複呼叫）。回傳現在的狀態。"""
    import tkinter
    from tkinter import ttk
    if "_options" not in _ORIG:
        if getattr(getattr(tkinter, "Misc", None), "_options", None) is None or not isinstance(getattr(tkinter, "Label", None), type):
            ON["on"] = False                                     # 不是標準的 tkinter（測試用的假 Tk）：不換
            return False
        prev = _ORIG["_options"] = tkinter.Misc._options
        base_cget = tkinter.Misc.cget

        def _options(self, cnf, kw=None):
            res = prev(self, cnf, kw)
            if ON["on"] and getattr(self, "widgetName", "") in ("label", "ttk::label"):
                try:
                    return _label(self, res)
                except Exception:
                    _swallowed()
            return res

        def cget(self, key):
            got = getattr(self, "_lta_wrap", None)
            return got[0] if got and key == "text" else base_cget(self, key)

        tkinter.Misc._options = _options
        for cls in (tkinter.Label, ttk.Label):
            cls.cget = cget
            cls.__getitem__ = cget
    ON["on"] = bool(on)
    return ON["on"]
