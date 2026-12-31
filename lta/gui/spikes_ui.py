"""⌫ 自動找跳點（v2.72.0，使用者 2026-12-17）。

選的每一筆一起找：圖上先用紅圈預覽、表格寫每一筆找到幾點，按「✓ 套用」才拿掉（記在那一筆資料上，core/spikes.py；原始 .db 不動）。
「◀ ▶」一筆一筆看（清單只選那一筆、重畫、再預覽），「全部」回到原本選的那幾筆。
找哪幾個通道：圖上交給橡皮擦的那幾條（_common.add_erasable）；圖上沒有就用每一筆目前的量測值。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import tkinter as tk
from tkinter import ttk

import numpy as np

from ..core import spikes as SP
from . import theme as T
from .widgets import Tooltip

PREVIEW = dict(marker="o", mfc="none", mec="#dc2626", ms=9, mew=1.4, ls="none", gid="nohover", zorder=19)


class SpikeFinder:
    def __init__(self, app):
        self.app = app
        self.orig_sel = list(app.tree.selection())
        self.found = {}                                  # (rid, 通道) -> [第幾點]
        self.use = {}                                    # (rid, 通道) -> 要不要套用
        self.pairs = self._pairs()
        self._arts = []
        self._fig_sig = None
        self._job = None
        self.win = w = tk.Toplevel(app.root)
        w.title("⌫ 自動找跳點")
        w.transient(app.root)
        w.minsize(460, 300)
        top = ttk.Frame(w, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        ttk.Label(top, text="靈敏度（越小找越多）").pack(side="left")
        self.k_var = tk.StringVar(value="6")
        sp = ttk.Spinbox(top, from_=2, to=30, increment=0.5, width=5, textvariable=self.k_var)
        sp.pack(side="left", padx=(4, 10))
        Tooltip(sp, "和附近幾點的中位數差超過「靈敏度 × 雜訊」才算跳點。雜訊用 MAD 估；台階（超導轉變）不會被當成跳點")
        ttk.Label(top, text="比較附近幾點").pack(side="left")
        self.w_var = tk.StringVar(value="7")
        sp2 = ttk.Spinbox(top, from_=3, to=51, increment=2, width=4, textvariable=self.w_var)
        sp2.pack(side="left", padx=(4, 10))
        Tooltip(sp2, "中位數用幾點（單數）。跳點連著好幾點時調大")
        b = ttk.Button(top, text="↻ 重新找", style="Small.TButton", command=self.find)
        b.pack(side="left")
        Tooltip(b, "照上面的靈敏度重新找一次（圖上的紅圈跟著換）")
        cols = ("use", "run", "T", "name", "ch", "n", "gone")
        frm = ttk.Frame(w, padding=(10, 0, 10, 0))
        frm.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(frm, columns=cols, show="headings", height=8, selectmode="browse")
        for c_, t_, wd in (("use", "套用", 44), ("run", "run", 50), ("T", "T (K)", 60), ("name", "名稱", 170),
                           ("ch", "通道", 150), ("n", "找到", 50), ("gone", "已移除", 56)):
            self.tree.heading(c_, text=t_)
            self.tree.column(c_, width=wd, anchor="w" if c_ in ("name", "ch") else "center", stretch=c_ in ("name", "ch"))
        ys = ttk.Scrollbar(frm, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        self.tree.bind("<ButtonRelease-1>", self._on_click, add="+")
        self.tree.bind("<Double-1>", lambda e: self.show_one(self._row_rid()), add="+")
        self.info = ttk.Label(w, text="", foreground=T.MUTED, padding=(10, 2), wraplength=T.px(520), justify="left")
        self.info.pack(fill="x")
        bot = ttk.Frame(w, padding=(10, 4, 10, 10))
        bot.pack(fill="x")
        self.prev_b = ttk.Button(bot, text="◀ 上一筆", style="Small.TButton", command=lambda: self.step(-1))
        self.next_b = ttk.Button(bot, text="下一筆 ▶", style="Small.TButton", command=lambda: self.step(1))
        self.all_b = ttk.Button(bot, text="全部", style="Small.TButton", command=self.show_all)
        for b_ in (self.prev_b, self.next_b, self.all_b):
            b_.pack(side="left", padx=(0, 4))
        Tooltip(self.prev_b, "一筆一筆檢查：清單只選上一筆、重畫，紅圈 = 這一筆找到的跳點")
        Tooltip(self.next_b, "一筆一筆檢查：清單只選下一筆、重畫")
        Tooltip(self.all_b, "回到原本選的那幾筆一起看")
        self.apply_b = ttk.Button(bot, style="Accent.TButton", text="✓ 套用", command=self.apply)
        self.apply_b.pack(side="right")
        Tooltip(self.apply_b, "把打 ✓ 的那幾筆找到的點拿掉（記在那一筆資料上，所有功能都一起拿掉；原始 .db 不動；Ctrl+Z 復原）")
        cb = ttk.Button(bot, style="Ghost.TButton", text="關閉", command=self.close)
        cb.pack(side="right", padx=(0, 6))
        Tooltip(cb, "關掉這個視窗（紅圈預覽拿掉；已經套用的不會變）")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.cur = None                                  # 正在一筆一筆看的 run（None = 全部）
        self.find()
        self._watch()

    # ------------------------------------------------------------------ 資料
    def _pairs(self):
        """要找的 (rid, 通道)：圖上交給橡皮擦的；沒有就每一筆目前的量測值。"""
        from ..analysis1d._common import erasable_of
        seen = []
        try:
            for _ax, rid, ch, *_ in erasable_of(self.app.fig):
                if (rid, ch) not in seen:
                    seen.append((rid, ch))
        except Exception:
            _swallowed()
        if not seen:
            for it in getattr(self.app, "last_items", None) or []:
                try:
                    seen.append((int(it.run_id), it.ds.curve(it.measured).y.name))
                except Exception:
                    continue
        info = {}
        for rid, _ch in seen:
            try:
                info[rid] = self.app.db.info(rid)
            except Exception:
                info[rid] = None
        T = lambda r: (getattr(info.get(r), "T_K", None) if info.get(r) is not None else None)
        return sorted(seen, key=lambda q: (T(q[0]) if T(q[0]) is not None else float("inf"), q[0], q[1]))

    def raw(self, rid, ch):
        ds = self.app._get_ds(rid)
        tbl = (getattr(ds, "tables", None) or {}).get(ch) or ds.data
        return np.asarray(tbl[ch], float)

    def _params(self):
        try:
            k = max(1.0, float(self.k_var.get()))
        except (TypeError, ValueError):
            k = 6.0
        try:
            w = int(float(self.w_var.get()))
            w = max(3, w + (w % 2 == 0))
        except (TypeError, ValueError):
            w = 7
        return k, w

    def find(self):
        k, w = self._params()
        self.found = {}
        for rid, ch in self.pairs:
            try:
                y = self.raw(rid, ch)
            except Exception:
                continue
            gone = SP.removed(rid, ch)
            self.found[(rid, ch)] = [i for i in SP.find(y, k, w) if i not in gone]
            self.use.setdefault((rid, ch), True)
        self.kept = self._keep_signals()
        self._fill()
        self.preview()
        return self.found

    def _keep_signals(self):
        """前後幾筆（照溫度排）在同一個地方都有的：是訊號，不拿掉（v2.205.0）→ 留下幾點。"""
        n = 0
        for ch in {c for _r, c in self.found}:
            keys, rows = [q for q in self.pairs if q in self.found and q[1] == ch], []
            for rid, _c in keys:
                try:
                    rows.append((self.app._get_ds(rid).curve(ch).x.values, self.raw(rid, ch), self.found[(rid, ch)]))
                except Exception:                                 # 這一筆讀不到橫軸：不比，照原本的
                    _swallowed()
                    rows.append(([], [], []))
            for key, keep in zip(keys, SP.signals(rows) if len(rows) > 2 else ()):
                n += len(keep)
                self.found[key] = [i for i in self.found[key] if i not in keep]
        return n

    def _fill(self):
        self.tree.delete(*self.tree.get_children())
        for rid, ch in self.pairs:
            if (rid, ch) not in self.found:
                continue
            try:
                r = self.app.db.info(rid)
                T = f"{r.T_K:g}" if r.T_K is not None else ""
                name = r.exp_name
            except Exception:
                T, name = "", ""
            self.tree.insert("", "end", iid=f"{rid}|{ch}", values=(
                "✓" if self.use.get((rid, ch), True) else "", rid, T, name, ch, len(self.found[(rid, ch)]),
                len(SP.removed(rid, ch))))
        n = self.n_selected()
        runs = len({r for r, _c in self.found})
        self.info.configure(text=f"{runs} 筆、找到 {sum(map(len, self.found.values()))} 點（打 ✓ 的 {n} 點會拿掉）。"
                                 "點「套用」那一格切換 ✓；點兩下 = 只看那一筆。紅圈 = 預覽，還沒拿掉。"
                                 + (f"另外 {self.kept} 點，前後幾筆在同一個地方都有：當成訊號，沒有選。" if getattr(self, "kept", 0) else ""))
        self.apply_b.configure(text=f"✓ 套用（拿掉 {n} 點）", state="normal" if n else "disabled")

    def n_selected(self):
        return sum(len(v) for kk, v in self.found.items() if self.use.get(kk, True))

    def _row_rid(self):
        sel = self.tree.selection()
        return int(sel[0].split("|")[0]) if sel else None

    def _on_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row or self.tree.identify_column(event.x) != "#1":
            return
        rid, ch = row.split("|", 1)
        key = (int(rid), ch)
        self.use[key] = not self.use.get(key, True)
        self._fill()
        self.preview()

    # ------------------------------------------------------------------ 預覽
    def _clear_preview(self):
        for a in self._arts:
            try:
                a.remove()
            except Exception:
                _swallowed()
        self._arts = []

    def preview(self):
        """紅圈畫在圖上（同一個點在好幾張圖都有，就每張都畫）。"""
        from ..analysis1d._common import erasable_of
        self._clear_preview()
        try:
            sets = erasable_of(self.app.fig)
        except Exception:
            sets = []
        for ax, rid, ch, xs, ys, idx in sets:
            want = set(self.found.get((rid, ch), ())) if self.use.get((rid, ch), True) else set()
            if not want:
                continue
            m = np.array([i in want for i in idx], bool)
            if m.any():
                ln, = ax.plot(xs[m], ys[m], **PREVIEW)
                self._arts.append(ln)
        self._fig_sig = self._sig()
        try:
            self.app.canvas.draw_idle()
        except Exception:
            _swallowed()
        return len(self._arts)

    def _sig(self):
        try:
            return tuple(id(a) for a in self.app.fig.axes)
        except Exception:
            return None

    def _watch(self):
        """重畫過（◀ ▶、改參數）：紅圈重畫。"""
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        if self._sig() != self._fig_sig:
            self.preview()
        self._job = self.win.after(250, self._watch)

    # ------------------------------------------------------------------ 一筆一筆看
    def runs(self):
        out = []
        for rid, _ch in self.pairs:
            if rid not in out:
                out.append(rid)
        return out

    def show_one(self, rid):
        if rid is None or not self.app.tree.exists(str(rid)):
            return None
        self.cur = rid
        self.app.tree.selection_set([str(rid)])
        self.app.tree.see(str(rid))
        n = sum(len(v) for (r, _c), v in self.found.items() if r == rid)
        self.app.status(f"⌫ 檢查跳點：run {rid}（{self.runs().index(rid) + 1} / {len(self.runs())}），找到 {n} 點", "info")
        return rid

    def step(self, d):
        rs = self.runs()
        if not rs:
            return None
        k = rs.index(self.cur) + d if self.cur in rs else (0 if d > 0 else len(rs) - 1)
        return self.show_one(rs[k % len(rs)])

    def show_all(self):
        self.cur = None
        keep = [i for i in self.orig_sel if self.app.tree.exists(i)]
        if keep:
            self.app.tree.selection_set(keep)

    # ------------------------------------------------------------------ 套用 / 關閉
    def apply(self):
        groups = {kk: v for kk, v in self.found.items() if v and self.use.get(kk, True)}
        if not groups:
            return None
        res = self.app.toggle_spikes(groups, on=True, msg_prefix="⌫ 自動找跳點：")
        self.find()
        return res

    def close(self):
        self._clear_preview()
        try:
            if self._job:
                self.win.after_cancel(self._job)
        except tk.TclError:
            pass
        try:
            self.app.canvas.draw_idle()
        except Exception:
            _swallowed()
        try:
            self.win.destroy()
        except tk.TclError:
            pass
