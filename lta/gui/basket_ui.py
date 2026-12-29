"""🧺 簡報籃（v2.82.0，改進清單第 32 項＋使用者 18:40「一次輸出成一份 PowerPoint」）。

看到要的圖按一下「🧺 加入簡報籃」：存一張 PNG（藏起來的曲線、圖例項目都不放）＋ 標題、分析、run、結果卡、改過的參數、
一句備註，還有圖上的線和色圖（v2.200.0，HTML 簡報縮放、看數值用）。最後輸出成 PowerPoint、PDF 或 HTML 簡報（core/slidedeck.py，
三種內容一樣；電腦不用裝 PowerPoint）。籃子放在這台電腦的設定資料夾（user_dir/basket），關掉軟體還在。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import gzip
import json
import os
import time

import tkinter as tk
from tkinter import ttk, filedialog

from . import theme as T
from .widgets import Tooltip

MAX_ITEMS = 60


def folder():
    from ..core.paths import user_dir
    d = os.environ.get("LTA_BASKET_DIR") or os.path.join(user_dir(), "basket")
    os.makedirs(d, exist_ok=True)
    return d


def _index_path():
    return os.path.join(folder(), "basket.json")


def load():
    try:
        with open(_index_path(), encoding="utf-8") as f:
            items = json.load(f)
        return [x for x in items if isinstance(x, dict) and os.path.isfile(os.path.join(folder(), x.get("png", "")))]
    except (OSError, ValueError):
        return []


def save(items):
    p = _index_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items[:MAX_ITEMS], f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def add(app, note=""):
    """目前的圖加進籃子。回傳新的那一項（dict）；沒有圖 → None。"""
    if getattr(app, "result", None) is None:
        app.status("目前沒有圖可以加進簡報籃", "warn")
        return None
    items = load()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name = f"fig_{stamp}_{len(items)}.png"
    path = os.path.join(folder(), name)
    from . import legendhide as LH, darkfig as DF
    try:
        app.hover._hide_all()
    except Exception:
        _swallowed()
    from ..core import figtext as FT, htmlfig as HF
    data = None
    with LH.clean_legends(app.fig), DF.light_export(app.fig):
        try:                                            # 圖上的線、色圖一起留著：HTML 簡報可以縮放、看數值
            with FT.swapped(app.fig, getattr(app.fig, "_lta_lang", "zh")):
                spec, pic = HF.figure_spec(app.fig), HF.picture(app.fig)
            with open(path, "wb") as f:
                f.write(pic)
            data = name[:-4] + ".json.gz"
            with gzip.open(os.path.join(folder(), data), "wt", encoding="utf-8", compresslevel=5) as f:
                json.dump(spec, f, ensure_ascii=False, separators=(",", ":"))
        except Exception:                               # 讀不出來的圖：只留圖片
            _swallowed()
            data = None
            app.fig.savefig(path, dpi=150, facecolor="white")
    try:
        app.canvas.draw_idle()
    except Exception:
        _swallowed()
    a = app.current[app.category]
    ids = [it.run_id for it in getattr(app, "last_items", [])]
    db = os.path.basename(getattr(app.db, "path", "") or "")
    temps, proc = [], None
    try:                                                # v2.122.0：投影片的小字多寫溫度和有沒有處理過
        tk_ = [float(t) for t in (getattr(getattr(it, "info", None), "T_K", None) for it in getattr(app, "last_items", []))
               if t is not None and t == t]
        temps = [min(tk_), max(tk_)] if tk_ else []
        proc = "原始" if getattr(app, "raw_mode", False) else " · ".join(app.proc_tags(items=app.last_items))
    except Exception:
        _swallowed()
    entry = dict(png=name, t=time.time(), title=a.title(app.probe), db=db, runs=ids[:40], temps=temps, proc=proc,
                 cards=[[str(c[0]), str(c[1])] for c in (getattr(app.result, "cards", None) or [])][:10],
                 params=[[str(k), str(v)] for k, v in app.changed_params()][:12], note=str(note or ""), origins=origins(app.result), data=data)
    items.append(entry)
    if len(items) > MAX_ITEMS:                          # 最舊的拿掉（圖檔也刪）
        for old in items[:-MAX_ITEMS]:
            _remove_png(old)
        items = items[-MAX_ITEMS:]
    save(items)
    app.status(f"🧺 加進簡報籃（現在 {len(items)} 張）：⬆ 輸出 → 放進別的地方 → 「🧺 簡報籃」排順序、輸出 PowerPoint、PDF 或 HTML", "ok")
    return entry


def _remove_png(e):
    for f in (e.get("png"), e.get("data")):
        try:
            os.remove(os.path.join(folder(), os.path.basename(str(f or ""))))
        except OSError:
            pass


def remove(index):
    items = load()
    if 0 <= index < len(items):
        _remove_png(items.pop(index))
        save(items)
    return items


def move(index, step):
    items = load()
    j = index + step
    if 0 <= index < len(items) and 0 <= j < len(items):
        items[index], items[j] = items[j], items[index]
        save(items)
    return items


def clear():
    for e in load():
        _remove_png(e)
    save([])


def origins(result):
    """文字結果裡「↔ 原點」那幾行（磁場軸平移過）→ 投影片小字用的短句，例如「run 58：0 = 原本的 B⊥ = +2 mT」。沒平移 = []。"""
    from ..analysis2d._common import ORIGIN_MARK
    out = []
    for ln in str(getattr(result, "text", "") or "").splitlines():
        if ln.startswith(ORIGIN_MARK):
            out.append(ln[len(ORIGIN_MARK):].split("；")[0].replace("：平移後的 ", "：", 1).strip().lstrip("：").strip())
    return out[:6]


def sub_line(e):
    """投影片標題下面那行小字：run、溫度（一個值或範圍）、處理（「原始」/ 有哪些 / 沒有）。舊的項目沒有記溫度、處理 → 只寫 run。"""
    parts = []
    runs = e.get("runs") or []
    if runs:
        from ..core.runfilter import run_span
        parts.append(run_span(runs))
    t = e.get("temps") or []
    if len(t) == 2:
        lo, hi = float(t[0]), float(t[1])
        parts.append(f"T = {lo:.3g} K" if abs(hi - lo) < 1e-9 else f"T = {lo:.3g}–{hi:.3g} K")
    if e.get("proc") is not None:
        parts.append("原始資料（沒有處理）" if e["proc"] == "原始" else ("處理：" + e["proc"] if e["proc"] else "沒有平滑、扣背景等處理"))
    og = [str(o) for o in (e.get("origins") or [])]
    if og:                                              # v2.133.0：磁場軸平移過，看投影片的人要知道原本的原點在哪
        parts.append("↔ 磁場軸平移過，" + "、".join(og[:3]) + ("…" if len(og) > 3 else ""))
    return "　·　".join(parts)


def _data(e):
    """這張圖的線、色圖（HTML 簡報用）；舊的項目沒有、壞掉 → None（只放圖片）。"""
    if not e.get("data"):
        return None
    try:
        with gzip.open(os.path.join(folder(), os.path.basename(str(e["data"]))), "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return None


def pages(items, live=False):
    """籃子裡的 → core/slidedeck 的一頁一頁。"""
    return [dict(title=(e.get("title") or "圖") + (f"　{e['db']}" if e.get("db") else ""), sub=sub_line(e), png=os.path.join(folder(), e["png"]), cards=e.get("cards"),
                 params=e.get("params"), note=e.get("note"), spec=_data(e) if live else None) for e in items]


def export(path, items=None, title="LowTempAnalysis 圖", live=True, elsewhere=None):
    """輸出：照副檔名是 PowerPoint、PDF 或 HTML 簡報；封面一頁 + 每張圖一頁。回傳 (真正存的位置, 頁數, 為什麼換了名字或位置)。
    live：HTML 簡報的圖可以縮放、看數值（圖上的數據會在檔案裡）。"""
    from ..core import slidedeck as SD
    items = load() if items is None else items
    who = ""
    try:
        from ..core import identity
        who = identity.name() or ""
    except Exception:
        _swallowed()
    html_ = os.path.splitext(path)[1].lower() in (".html", ".htm")
    return SD.write(path, pages(items, live and html_), title, who, live, elsewhere)


class BasketWindow:
    """簡報籃視窗：每一張一列（縮圖的名字、標題、備註）；↑ ↓ 排順序、✕ 拿掉；輸出 PowerPoint、PDF、HTML 簡報。"""

    def __init__(self, app):
        self.app = app
        win = self.win = tk.Toplevel(app.root)
        win.title("🧺 簡報籃")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        pad = T.px(10)
        tk.Label(win, text="看到要的圖按「🧺 加入簡報籃」（⬆ 輸出 → 放進別的地方，或 Ctrl+B）；這裡排順序、寫備註，最後一次輸出成一份 PowerPoint、PDF 或 HTML 簡報。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(560), justify="left").pack(anchor="w", padx=pad, pady=(pad, 4))
        self.tree = ttk.Treeview(win, columns=("k", "title", "runs", "note"), show="headings", height=12)
        for c, h, w in (("k", "#", 36), ("title", "圖", 260), ("runs", "run", 120), ("note", "備註（點兩下改）", 220)):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=T.px(w), anchor="w")
        self.tree.pack(fill="both", expand=True, padx=pad)
        self.tree.bind("<Double-Button-1>", lambda e: self.edit_note())
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=pad, pady=pad)
        for text, cmd, tip in (("↑", lambda: self._move(-1), "往前移"), ("↓", lambda: self._move(1), "往後移"),
                               ("✕ 拿掉", self._remove, "從籃子拿掉這一張"), ("清空", self._clear, "全部拿掉")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 4))
            Tooltip(b, tip)
        b = ttk.Button(bar, text="＋ 加入目前的圖", style="Small.TButton", command=lambda: (add(app), self.refresh()))
        b.pack(side="left", padx=(8, 0))
        Tooltip(b, "把現在畫的圖加進來")
        out = tk.Frame(win, bg=T.CARD)
        out.pack(fill="x", padx=pad, pady=(0, T.px(4)))
        tk.Label(out, text="輸出成", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 6))
        self.out_btns = {}
        for ext, text, style, tip in ((".pptx", "PowerPoint", "Accent.TButton", "每頁一張圖，右邊是結果卡和改過的參數，下面是備註；字、表格都可以再改。這台電腦不用裝 PowerPoint"),
                                      (".pdf", "PDF", "Small.TButton", "每台電腦、手機都打得開，字型不會跑掉；內容和 PowerPoint 一樣"),
                                      (".html", "HTML 簡報", "Small.TButton", "一個檔案，瀏覽器打開就能一頁一頁放（← →、F 全螢幕），不用網路；圖可以縮放、看數值")):
            b = self.out_btns[ext] = ttk.Button(out, text=text, style=style, command=lambda e=ext: self.export_dialog(kind=e))
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        self.live = tk.BooleanVar(win, bool(app.gui_settings.get("deck_live", True)))
        c = ttk.Checkbutton(out, text="HTML 的圖可以縮放、看數值（圖上的數據會放進檔案）", variable=self.live, command=self._keep_live)
        c.pack(side="left", padx=(T.px(8), 0))
        Tooltip(c, "關掉：HTML 裡只有圖片，拿到檔案的人看不到每一點的數值")
        self.done = tk.Frame(win, bg=T.CARD)                 # 存好了、存到哪裡、存不進去的原因：寫在這個視窗裡（主畫面的狀態列會被它蓋住）
        self.done.pack(fill="x", padx=pad, pady=(0, pad))
        self.refresh()

    def _keep_live(self):
        self.app.gui_settings["deck_live"] = bool(self.live.get())
        self.app._save_gui()

    def tell(self, text, kind="ok", path=None):
        """視窗下面那一行：結果；有檔案的話加「打開」「打開資料夾」。"""
        for w in self.done.winfo_children():
            w.destroy()
        color = {"ok": T.TEXT, "warn": T.WARNING, "error": T.ERROR}.get(kind, T.TEXT)
        tk.Label(self.done, text=text, bg=T.CARD, fg=color, font=T.font(9), justify="left", anchor="w", wraplength=T.px(560)).pack(fill="x")
        if path:
            row = tk.Frame(self.done, bg=T.CARD)
            row.pack(fill="x", pady=(T.px(4), 0))
            for t, p in (("打開", path), ("打開資料夾", os.path.dirname(path))):
                ttk.Button(row, text=t, style="Small.TButton", command=lambda q=p: self._open(q)).pack(side="left", padx=(0, 6))
        self.app.status(text.replace("\n", "　"), kind)

    def _open(self, path):
        if self.app._open_path(path) is False:
            ext = os.path.splitext(path)[1].lower()
            more = "：這台電腦沒有可以打開它的程式。給別人看或在這台放，改按「PDF」或「HTML 簡報」" if ext == ".pptx" else ""
            self.tell(f"打不開{more}\n檔案在 {path}", "warn")

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        from ..core.runfilter import run_span
        from ..core.slidedeck import clean
        for k, e in enumerate(load()):
            runs = e.get("runs") or []
            self.tree.insert("", "end", iid=str(k), values=(k + 1, e.get("title", ""),
                                                             run_span(runs).replace("run ", "", 1),
                                                             " ".join(clean(e.get("note", "")).split())))
        from .widgets import empty_note
        empty_note(self.tree, "還沒有圖：在主畫面看到要的圖按 Ctrl+B，或按下面的「＋ 加入目前的圖」")

    def _sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def _move(self, step):
        k = self._sel()
        if k is None:
            return
        move(k, step)
        self.refresh()
        j = min(max(k + step, 0), len(load()) - 1)
        if j >= 0:
            self.tree.selection_set(str(j))

    def _remove(self):
        k = self._sel()
        if k is not None:
            remove(k)
            self.refresh()

    def _clear(self):
        clear()
        self.refresh()

    def edit_note(self, text=None):
        k = self._sel()
        if k is None:
            return
        items = load()
        if text is None:
            from tkinter import simpledialog
            text = simpledialog.askstring("備註", "這一頁下面寫什麼：", initialvalue=items[k].get("note", ""),
                                          parent=self.win)
            if text is None:
                return
        items[k]["note"] = text
        save(items)
        self.refresh()
        self.tree.selection_set(str(k))

    def export_dialog(self, path=None, kind=".pptx"):
        """輸出：path 沒給就問存哪裡（kind = 先選好的種類）。回傳真正存的位置；沒存 → None。"""
        from ..core import slidedeck as SD
        items = load()
        if not items:
            self.tell("簡報籃是空的：在主畫面看到要的圖按 Ctrl+B", "warn")
            return None
        if path is None:
            base = self.app._out_dir() if self.app.db else os.getcwd()
            kinds = [(n, "*" + x) for x, n in sorted(SD.KINDS.items(), key=lambda q: q[0] != kind)]
            path = filedialog.asksaveasfilename(parent=self.win, defaultextension=kind, initialdir=base, title=f"輸出{SD.KINDS[kind]}",
                                                initialfile=os.path.splitext(default_pptx_name(items))[0] + kind, filetypes=kinds)
            if not path:
                return None
        try:
            dst, n, why = export(path, items, live=bool(self.live.get()))
        except SD.CannotSave as e:
            self.tell(str(e), "error")
            return None
        except Exception as e:                              # 不能按了沒反應：寫出原因，並記進錯誤紀錄
            _swallowed()
            self.tell(f"沒有輸出成功：{type(e).__name__}：{e}\n先試另外兩種（PDF、HTML 簡報）；內容一樣", "error")
            return None
        name = SD.KINDS.get(os.path.splitext(dst)[1].lower(), "PowerPoint")
        self.tell((why + "\n" if why else "") + f"存好了：{name}，{n} 頁，{os.path.basename(dst)}", "warn" if why else "ok", dst)
        return dst


def default_pptx_name(items, today=None):
    """v2.94.0：簡報檔名帶 run 編號（例如 LTA_run12-15_20261221.pptx）；沒有 run → LTA_日期.pptx。"""
    ids = sorted({int(r) for e in items or () for r in (e.get("runs") or []) if str(r).lstrip("-").isdigit()})
    day = today or time.strftime("%Y%m%d")
    if not ids:
        return f"LTA_{day}.pptx"
    tag = f"run{ids[0]}" if len(ids) == 1 else (f"run{ids[0]}-{ids[-1]}" if len(ids) > 3 else "run" + "_".join(map(str, ids)))
    return f"LTA_{tag}_{day}.pptx"


def open_window(app):
    w = getattr(app, "_basket_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
            w.win.lift()
            return w
    except tk.TclError:
        pass
    app._basket_win = BasketWindow(app)
    return app._basket_win
