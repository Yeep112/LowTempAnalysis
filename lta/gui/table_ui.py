"""⊞ 數值表（v2.123.0，16 項清單的第 8 項）：這張圖算出來的數字列成一張表 —— 點表頭排序、點某一列把那一筆的線標出來、
複製成可以貼進 Excel 的表格。

資料就是分析功能本來就會算、「⇩ CSV」會存的那些表（Result.export：名稱 → (表頭, 列)），這裡只是直接在軟體裡看，
不另外算東西。有 run_id 那一欄的表（Ic vs T、每筆的峰、雜訊 σ…）點一列 = 圖上那一筆加粗（和逐筆設定表一樣）。

輕量：一個小視窗、一個 Treeview；列數很多時只顯示前 MAX_ROWS 列（完整的用「⇩ CSV」存）。重畫後自動更新。
"""
from __future__ import annotations

import math
import numpy as np
import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip, empty_note
from ..core.quiet import swallowed as _swallowed

MAX_ROWS = 2000
RUN_KEYS = ("run_id", "run", "run id", "runid")


def tables(result):
    """[(名稱, 表頭, 列)]：這張圖可以列成表的資料（沒有 = []）。"""
    out = []
    for name, val in (getattr(result, "export", None) or {}).items():
        try:
            header, rows = val
            header = [str(h) for h in header]
            rows = [list(r) for r in rows]
        except (TypeError, ValueError):
            continue
        if header:
            out.append((str(name), header, rows))
    from ..core import fitreport as FR
    ft = FR.table(getattr(result, "fits", None))          # v2.125.0：擬合參數（每個參數一列：值、± 誤差、單位、R²）
    if ft:
        out.append((FR.NAME, list(ft[0]), ft[1]))
    return out


def run_col(header):
    """哪一欄是 run 編號（沒有 = None）。"""
    for i, h in enumerate(header):
        if str(h).strip().lower() in RUN_KEYS:
            return i
    return None


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def fmt_cell(v):
    """表格裡的字：整數照寫；小數 5 位有效數字（很大 / 很小用科學記號）；空的、NaN = 空白。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, int):
        return str(v)
    f = _num(v)
    if f is None:
        s = str(v)
        return "" if s.lower() in ("nan", "none") else s
    if f == int(f) and abs(f) < 1e9:
        return str(int(f))
    return f"{f:.5g}"


def sort_rows(rows, col, reverse=False):
    """照某一欄排序：數字照大小、文字照字母；空的 / 不是數字的一律排最後（正反向都是）。回傳新的清單。"""
    nums, texts, empty = [], [], []
    for r in rows:
        v = r[col] if col < len(r) else None
        f = _num(v)
        if f is not None:
            nums.append((f, r))
        elif v is None or str(v).strip() == "" or str(v).lower() == "nan":
            empty.append(r)
        else:
            texts.append((str(v), r))
    nums.sort(key=lambda t: t[0], reverse=reverse)
    texts.sort(key=lambda t: t[0], reverse=reverse)
    return [r for _k, r in nums] + [r for _k, r in texts] + empty


def text_width(s):
    """大概幾個半形字寬（中文算兩個）。"""
    return sum(2 if ord(c) > 0x2E7F else 1 for c in str(s))


def find_points(fig, header, row, limit=12):
    """這一列畫在圖上的哪裡：[(ax, x, y)]（v2.133.0）。找一條線上的點，x、y 剛好都是這一列的兩個數字（可以差 10³ 的倍數：表是 A、圖是 nA）。
    不猜欄位名稱：兩個座標都要對上才算；對到太多點（> limit，例如整欄都一樣的表）= 分不出來 → []。"""
    rc = run_col(header)
    vals = [(i, _num(v)) for i, v in enumerate(row) if i != rc]
    vals = [(i, v) for i, v in vals if v is not None]
    if len(vals) < 2:
        return []

    def same(data, v):
        """data 裡和 v 一樣的（差 10^3k 倍也算）；0 只對 0。"""
        if v == 0:
            top = float(np.nanmax(np.abs(data))) if data.size else 0.0
            return np.abs(data) <= 1e-9 * top
        with np.errstate(divide="ignore", invalid="ignore"):
            r = data / v
            k = np.round(np.log10(np.where(r > 0, r, np.nan)) / 3.0)
            return np.abs(r / 10.0 ** (3 * k) - 1) < 2e-5
    out, seen = [], set()
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        for ln in ax.lines:
            if not ln.get_visible() or ln.get_transform() != ax.transData:
                continue
            try:
                x = np.asarray(ln.get_xdata(orig=False), float).ravel()
                y = np.asarray(ln.get_ydata(orig=False), float).ravel()
            except (TypeError, ValueError):
                continue
            if x.size < 2 or x.size != y.size or x.size > 200000:
                continue
            hx = [(i, same(x, v)) for i, v in vals]
            for i, mx in hx:
                if not mx.any() or mx.all():                 # 每一點都一樣的 x：不是這一列的座標
                    continue
                for j, v in vals:
                    if j == i:
                        continue
                    for k in np.flatnonzero(mx)[:50]:
                        key = (id(ax), float(x[k]), float(y[k]))
                        if key not in seen and same(y[k:k + 1], v)[0] and (v != 0 or i < j):
                            seen.add(key)
                            out.append((ax, float(x[k]), float(y[k])))
                            if len(out) > limit:
                                return []
    return out


def clear_marks(fig):
    """拿掉圈起來的點。有拿掉東西 → True。"""
    marks = getattr(fig, "_lta_table_marks", None) or []
    fig._lta_table_marks = []
    for m in marks:
        try:
            m.remove()
        except (ValueError, NotImplementedError, AttributeError):       # 圖已經重畫過：本來就不在了
            continue
    return bool(marks)


def mark_points(fig, pts):
    """在圖上圈出這幾點（畫在整張圖上，不進 ax.lines：不影響座標範圍、拖拉、圖例）；存圖時不會存進去（legendhide.clean_legends）。"""
    from matplotlib.lines import Line2D
    clear_marks(fig)
    for ax, x, y in pts:
        for size, color, lw in ((15, "white", 4.0), (15, "#E11D48", 2.0)):
            m = Line2D([x], [y], ls="", marker="o", ms=size, mfc="none", mec=color, mew=lw, transform=ax.transData, zorder=60, gid="nohover")
            fig.add_artist(m)
            m.set_clip_path(ax.patch)
            fig._lta_table_marks.append(m)


def as_tsv(header, rows):
    """貼進 Excel / Google 試算表用（Tab 分隔，數字不四捨五入）。"""
    def cell(v):
        return "" if v is None else str(v).replace("\t", " ").replace("\n", " ")
    return "\n".join(["\t".join(header)] + ["\t".join(cell(v) for v in r) for r in rows])


class TableWindow:
    """app._table_win。open(app) 打開（已經開著就拿到前面）；refresh() 重畫後叫。"""

    def __init__(self, app):
        self.app = app
        self.sort = (None, False)             # (第幾欄, 反向)
        self.name = None
        self.win = win = tk.Toplevel(app.root)
        win.title("⊞ 數值表")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            _swallowed()
        pad = T.px(10)
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=pad, pady=(pad, 4))
        tk.Label(top, text="表", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.pick_var = tk.StringVar()
        self.pick = ttk.Combobox(top, textvariable=self.pick_var, state="readonly", width=22)
        self.pick.pack(side="left", padx=(6, 10))
        self.pick.bind("<<ComboboxSelected>>", lambda e: self.show(self.pick_var.get()))
        b = ttk.Button(top, text="⧉ 複製（貼到 Excel）", style="Small.TButton", command=self.copy)
        b.pack(side="right")
        Tooltip(b, "把這張表（照現在的排序）複製到剪貼簿：Tab 分隔，直接貼進 Excel、Google 試算表、Origin")
        b2 = ttk.Button(top, text="⇩ 存 CSV", style="Small.TButton", command=app.export_csv)
        b2.pack(side="right", padx=(0, 6))
        self.trend_btn = b3 = ttk.Button(top, text="📈 畫趨勢", style="Small.TButton", command=app.open_fit_plot)
        b3.pack(side="right", padx=(0, 6))
        Tooltip(b3, "擬合參數（n、R_N、ΔB…）對溫度、閘極畫成一張圖，帶誤差棒：要選 2 筆以上一起擬合")
        Tooltip(b2, "和中間最下面的「⇩ CSV」一樣：把這張圖的數據存成檔案（全部的列）")
        foot = tk.Frame(win, bg=T.CARD)                       # 先放下面這兩行，表格用剩下的高度（以前表格把它們擠到視窗外面）
        foot.pack(side="bottom", fill="x", padx=pad, pady=(0, pad))
        self.info = tk.Label(foot, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w")
        self.info.pack(fill="x")
        body = tk.Frame(win, bg=T.CARD)
        body.pack(fill="both", expand=True, padx=pad, pady=(0, 4))
        self.tree = ttk.Treeview(body, show="headings", height=14, selectmode="browse")
        sy = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        sx = ttk.Scrollbar(body, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.hint = tk.Label(foot, text="點表頭排序（再點一次反過來）；點一列 = 圖上圈出那一點（有畫在圖上的話），有 run 編號的那一筆加粗。", bg=T.CARD, fg=T.FAINT,
                             font=T.font(8), anchor="w", justify="left", wraplength=T.px(600))
        self.hint.pack(fill="x")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self._rows = []
        self._header = []
        self.refresh()
        try:
            win.geometry(f"{T.px(640)}x{T.px(420)}")
            win.minsize(T.px(520), T.px(220))
        except tk.TclError:
            _swallowed()

    # ------------------------------------------------------------------
    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        try:
            if clear_marks(self.app.fig):
                self.app.canvas.draw_idle()
            self.app._clear_item_highlight()
        except Exception:
            _swallowed()
        try:
            self.win.destroy()
        except tk.TclError:
            _swallowed()
        if getattr(self.app, "_table_win", None) is self:
            self.app._table_win = None

    def refresh(self):
        """圖重畫了：表也換成新的（留在同一張表、同一個排序，如果還有的話）。"""
        if not self.alive():
            return
        tabs = tables(getattr(self.app, "result", None))
        names = [n for n, _h, _r in tabs]
        self.pick.configure(values=names)
        if not names:
            self.name = None
            self.pick_var.set("")
            self._fill([], [])
            self.info.configure(text="")
            empty_note(self.tree, "這個分析功能沒有可以列成表的數字。\n換成有算出數字的功能（例如 Ic vs B、電阻），這裡會自動換成那張表")
            return
        self.show(self.name if self.name in names else names[0], keep_sort=self.name in names)

    def show(self, name, keep_sort=False):
        tabs = {n: (h, r) for n, h, r in tables(getattr(self.app, "result", None))}
        if name not in tabs:
            return
        self.name = name
        self.pick_var.set(name)
        header, rows = tabs[name]
        if not keep_sort or self.sort[0] is None or self.sort[0] >= len(header):
            self.sort = (None, False)
        self._header, self._all = header, rows
        self._apply()

    def _apply(self):
        rows = self._all
        col, rev = self.sort
        if col is not None:
            rows = sort_rows(rows, col, rev)
        self._rows = rows
        self._fill(self._header, rows[:MAX_ROWS])
        empty_note(self.tree, "這張表是空的")
        more = f"（只顯示前 {MAX_ROWS} 列，全部用「⇩ 存 CSV」）" if len(rows) > MAX_ROWS else ""
        self.info.configure(text=f"{len(rows)} 列 × {len(self._header)} 欄{more}")

    def _fill(self, header, rows):
        tr = self.tree
        tr.delete(*tr.get_children())
        cols = [f"c{i}" for i in range(len(header))]
        tr.configure(columns=cols)
        col, rev = self.sort
        for i, h in enumerate(header):
            arrow = (" ▼" if rev else " ▲") if col == i else ""
            tr.heading(cols[i], text=h + arrow, command=lambda i=i: self.sort_by(i))
            chars = max([text_width(h) + 3] + [text_width(fmt_cell(r[i])) + 1 for r in rows[:60] if i < len(r)])     # 文字長的欄（擬合名稱…）不要被切掉
            tr.column(cols[i], width=T.px(max(70, min(8 * chars, 260))), anchor="e" if i else "w", stretch=True)
        for k, r in enumerate(rows):
            tr.insert("", "end", iid=str(k), values=[fmt_cell(v) for v in list(r) + [None] * (len(header) - len(r))])

    def sort_by(self, col):
        """點表頭：照這一欄排（同一欄再點一次 = 反過來）。"""
        if col is None or col >= len(self._header):
            return
        self.sort = (col, (not self.sort[1]) if self.sort[0] == col else False)
        self._apply()

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        rc = run_col(self._header)
        if not sel:
            return
        try:
            row = self._rows[int(sel[0])]
        except (ValueError, IndexError):
            return
        fig = self.app.fig
        had = clear_marks(fig)
        pts = find_points(fig, self._header, row)            # 這一列的數字有畫在圖上 → 圈出那一點
        if pts:
            mark_points(fig, pts)
        if pts or had:
            self.app.canvas.draw_idle()
        if rc is None:
            return
        try:
            rid = int(float(row[rc]))
        except (ValueError, IndexError, TypeError):
            return
        try:
            if any(int(it.run_id) == rid for it in getattr(self.app, "last_items", [])):
                self.app._highlight_item(rid)
        except Exception:
            _swallowed()

    def copy(self):
        text = as_tsv(self._header, self._rows)
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
        except tk.TclError:
            _swallowed()
        self.app.status(f"已複製數值表「{self.name or ''}」（{len(self._rows)} 列）：到 Excel 按 Ctrl+V", "ok")
        return text


def open_window(app):
    win = getattr(app, "_table_win", None)
    if win is not None and win.alive():
        win.refresh()
        try:
            win.win.lift()
        except tk.TclError:
            _swallowed()
        return win
    if getattr(app, "result", None) is None:
        app.status("先畫一張圖，才有數值可以列", "warn")
        return None
    app._table_win = TableWindow(app)
    return app._table_win
