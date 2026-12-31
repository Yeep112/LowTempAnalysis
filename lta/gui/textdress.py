"""文字結果的排版（v2.213.0，使用者 2026-12-31「美化排版」）。

以前整塊是等寬字、同一個顏色、同一個行距：最重要的一句、表頭、次要的說明看起來一樣重。內容一個字都不改（複製、匯出、AI 連線照舊），只在畫面上分出輕重：
  · 介面的字型（表的每一欄本來就用定位點對齊，見 texttabs）；還是靠空格對齊的那幾行留著等寬字
  · 表頭淡一點、底下一條淡底；數字那幾行行距大一點
  · 結論（→ 開頭）用主色；⚠ 用警告色
  · 一行下面縮排好幾行：那一行是小標題（粗），下面照常；只縮排一行的是補充說明，淡一點
  · 段落之間空半行，不是一整行
"""
from __future__ import annotations

import re
import tkinter as tk

from . import theme as T

GAPS = re.compile(r"\S {2,}\S")
NUM = re.compile(r"\s*[+\-−±≈<>]?\s*\d")


def is_head(line, below):
    """表的第一行是表頭，還是每一行都一樣的清單（run 1　1.6 K　1001 點…）：表頭的格子裡數字比下一行少很多。"""
    many = lambda s: sum(bool(NUM.match(c)) for c in s.split("\t")[1:])      # noqa: E731
    return "\t" in below and many(line) < 0.5 * many(below)


def setup(t, accent):
    """字型、行距、各種行的樣子（換配色、換 1D/2D 主色時再叫一次）。"""
    t.configure(font=(T.FONT_FAMILY, 10), spacing1=T.px(1), spacing3=T.px(1))
    t.tag_configure("dgap", font=(T.FONT_FAMILY, 5), spacing1=0, spacing3=0)
    t.tag_configure("dhead", foreground=T.MUTED, background=T.mix_color(T.TEXT_BG, T.TEXT, 0.06), spacing1=T.px(3), spacing3=T.px(3))
    t.tag_configure("drow", spacing1=T.px(2), spacing3=T.px(2))
    t.tag_configure("dsub", foreground=T.MUTED)
    t.tag_configure("dkey", font=(T.FONT_FAMILY, 10, "bold"))
    t.tag_configure("dend", foreground=accent)
    t.tag_configure("dwarn", foreground=T.WARNING)
    t.tag_configure("dmono", font=(T.MONO_FAMILY, 10))


def kind(line, table=False, first=False):
    """這一行是什麼 → 標籤的名字；一般的句子 → None。table：表的一行，first：表頭。"""
    if table:
        return "dhead" if first else "drow"
    bare = line.lstrip(" ▸▾")
    if not bare:
        return "dgap"
    if bare.startswith("⚠"):
        return "dwarn"
    if bare.startswith("→"):
        return "dend"
    if GAPS.search(line.strip()):
        return "dmono"
    return "dsub" if line.startswith("  ") else None


KEY_LONG = 46                                             # 比這個長的一句話不當成小標題（整行粗的很重）


def kinds(lines, skip=1):
    """每一行的標籤（None = 一般的句子）。"""
    out, was = [], False
    for k, ln in enumerate(lines, 1):
        tab = "\t" in ln
        out.append(None if k <= skip else kind(ln, tab, tab and not was and is_head(ln, lines[k] if k < len(lines) else "")))
        was = tab
    k = skip
    while k < len(lines):
        end = k + 1
        while end < len(lines) and lines[end].startswith("  ") and out[end] in ("dsub", "dwarn", "dend"):
            end += 1
        if out[k] is None and lines[k].strip() and end - k > 2:                # 下面縮排兩行以上：那幾行就是內容，不是補充
            out[k] = "dkey" if len(lines[k]) <= KEY_LONG else None
            out[k + 1:end] = [None if q == "dsub" else q for q in out[k + 1:end]]
        k = max(end, k + 1)
    return out


def dress(t, skip=1):
    """照每一行的內容放標籤（文字放好、定位點也設好之後叫）。skip：最上面幾行不管（標題）。"""
    try:
        lines = t.get("1.0", "end-1c").split("\n")
        for k, name in enumerate(kinds(lines, skip), 1):
            if name and not (name == "dgap" and k == len(lines)):
                t.tag_add(name, f"{k}.0", f"{k + 1}.0")
        for name in ("dhead", "drow", "dsub", "dkey", "dend", "dwarn"):              # 小標題、⚠ 的短句、收起來的顏色照原本的（後設的蓋過先設的）
            t.tag_lower(name)
        t.tag_raise("sel")
    except tk.TclError:
        pass


class PairLine(tk.Canvas):
    """收成一行的結果卡：名稱淡、數值粗，一組一組隔開（以前是一整串同樣粗細的字，用「·」隔）。用起來像 Label：cget("text")、configure(text=…, width=0／1)。"""

    def __init__(self, parent, bg=None, font=None, **kw):
        self._o = dict(text="", fg=T.TEXT, pairs=(), tail="", font=font or T.font(9))
        super().__init__(parent, bg=bg or T.CARD, highlightthickness=0, bd=0, **kw)
        self._bold = T.font(9, "bold")
        self._wide = 1
        self.configure(height=self._line() + T.px(4), width=1)
        self.bind("<Configure>", lambda e: self._paint(), add="+")

    def _line(self):
        import tkinter.font as tkfont
        try:
            return tkfont.Font(root=self, font=self._bold).metrics("linespace")
        except tk.TclError:
            return T.px(16)

    def _size(self, text, bold=False):
        from .widgets import text_width
        f = self._bold if bold else self._o["font"]
        return text_width(f if isinstance(f, str) else " ".join(["{%s}" % f[0], *map(str, f[1:])]), text)

    def show(self, pairs, tail="", warn=False):
        """pairs：[(名稱, 數值)…]；tail：接在後面的一句（不可信的理由）。"""
        self._o.update(pairs=tuple(pairs), tail=tail, fg=T.WARNING if warn else T.TEXT, text="▸ " + " · ".join(f"{n} {v}" for n, v in pairs) + (f"　{tail}" if tail else ""))
        if self._wide == 0:
            super().configure(width=self.need())
        self._paint()

    def need(self):
        """整行寫得完要多寬。"""
        return sum(self._size(f"{n} ") + self._size(str(v), True) + T.px(16) for n, v in self._o["pairs"]) + (self._size(self._o["tail"]) if self._o["tail"] else 0) + T.px(6)

    def _paint(self):
        self.delete("all")
        W, y, x = max(self.winfo_width(), self.winfo_reqwidth() if self._wide == 0 else 1), max(self.winfo_height(), self.winfo_reqheight()) // 2, T.px(2)
        words = [w for n, v in self._o["pairs"] for w in ((f"{n} ", T.MUTED if self._o["fg"] == T.TEXT else self._o["fg"], False), (str(v), self._o["fg"], True))]
        words += [(self._o["tail"], self._o["fg"], False)] if self._o["tail"] else []
        for k, (text, color, bold) in enumerate(words):
            wide = self._size(text, bold)
            room = W - x - (T.px(12) if k < len(words) - 1 else 0)
            if wide > room:                                                    # 放不下的寫「…」（停著看完整的）
                while text and self._size(text + "…", bold) > W - x:
                    text = text[:-1]
                self.create_text(x, y, text=text.rstrip() + "…", anchor="w", fill=color, font=self._bold if bold else self._o["font"])
                return
            self.create_text(x, y, text=text, anchor="w", fill=color, font=self._bold if bold else self._o["font"])
            x += wide + (T.px(16) if bold else 0)

    def configure(self, cnf=None, **kw):
        if cnf is None and not kw:
            return super().configure()
        kw = {**(cnf or {}), **kw}
        if "text" in kw:
            self._o.update(text=str(kw.pop("text")), pairs=())
            self._o["tail"] = self._o["text"]
        if "fg" in kw:
            self._o["fg"] = kw.pop("fg")
        if "font" in kw:
            self._o["font"] = kw.pop("font")
        if "width" in kw and kw["width"] in (0, 1):
            self._wide = kw["width"]
            kw["width"] = self.need() if self._wide == 0 else 1
        super().configure(**kw)
        if self.winfo_exists():
            self._paint()
    config = configure

    def cget(self, key):
        if key == "font":
            f = self._o["font"]
            return f if isinstance(f, str) else " ".join(["{%s}" % f[0], *map(str, f[1:])])
        return self._wide if key == "width" else self._o[key] if key in ("text", "fg") else super().cget(key)


class Blank:
    """輸入框空白的時候，裡面淡淡寫「空白 = 什麼」（v2.213.0）。打字、點進去就不見；值照舊是空的。"""

    def __init__(self, entry, var, text):
        self.entry, self.var, self.full, self.here = entry, var, text, False
        self.lab = tk.Label(entry, text="", bg=T.FIELD, fg=T.FAINT, font=T.font(9), bd=0, padx=0, pady=0, cursor="xterm", anchor="w")
        self.lab._lta_plain = True
        self.lab.bind("<Button-1>", lambda e: (entry.focus_set(), entry.icursor("end"), "break")[-1])
        self.lab.bind("<Button-3>", lambda e: entry.event_generate("<Button-3>", x=e.x, y=e.y, rootx=e.x_root, rooty=e.y_root))
        for ev, here in (("<FocusIn>", True), ("<FocusOut>", False), ("<Configure>", None)):
            entry.bind(ev, lambda e, h=here: self.refresh(h), add="+")
        entry._lta_blank = self                                               # 變成不能填的時候（app._refresh_active）要跟著換底色
        self._tr = var.trace_add("write", lambda *a: self.refresh())
        entry.bind("<Destroy>", lambda e: self._gone(), add="+")
        self.refresh()

    def _gone(self):
        try:
            self.var.trace_remove("write", self._tr)
        except (tk.TclError, ValueError):
            pass

    def refresh(self, here=None):
        self.here = self.here if here is None else here
        try:
            room = self.entry.winfo_width() - T.px(14)
            if self.here or self.var.get() != "" or room < T.px(20):
                if self.lab.winfo_manager():
                    self.lab.place_forget()
                return
            from .widgets import text_width
            text, font = self.full, str(self.lab.cget("font"))
            if text_width(font, text) > room:
                while len(text) > 1 and text_width(font, text + "…") > room:
                    text = text[:-1]
                text += "…"
            bg = T.mix_color(T.FIELD, T.TEXT, 0.04) if self.entry.instate(["disabled"]) else T.FIELD      # 和 skin 的 field:d 同一個顏色
            if self.lab.cget("text") != text or str(self.lab.cget("bg")) != bg:
                self.lab.configure(text=text, bg=bg)
            if not self.lab.winfo_manager():
                self.lab.place(x=T.px(7), rely=0.5, anchor="w")
        except tk.TclError:
            pass
