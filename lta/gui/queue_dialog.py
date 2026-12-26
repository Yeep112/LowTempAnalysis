"""狀態列右下角 →「📋 待同步清單」：還沒傳出去的 Telegram 通知一則一則列出來，可以全部送出、只送選的、刪掉選的。

和 Magic Tool 的 ☁ 待送清單一樣的用法；同一台電腦的 Magic Tool 排隊的東西（共用的待同步摘要 core/sharedqueue.py）
也列在下面（只能看，要在 Magic Tool 送）。網路的事都在背景做（app._bg），結果回主執行緒才碰畫面。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import time
import tkinter as tk
from tkinter import messagebox, ttk

from ..core import sharedqueue as SQ
from ..core import telegram as TG
from . import theme as T
from .widgets import Flow, Tooltip


class QueueDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("待同步清單")
        self.configure(bg=T.CARD, padx=12, pady=10)
        try:
            self.transient(app.root)
        except Exception:
            _swallowed()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(T.px(620), int(sw * 0.9))}x{min(T.px(440), int(sh * 0.85))}")
        self.minsize(T.px(400), T.px(300))
        bot = tk.Frame(self, bg=T.CARD)                       # 按鈕先放最下面（視窗矮時不會被擠掉）
        bot.pack(side="bottom", fill="x", pady=(8, 0))
        self.mode_var = tk.BooleanVar(value=app.offline_mode())
        cb = ttk.Checkbutton(bot, text="✈ 離線模式（只在收更新、你自己按的時候連網）", variable=self.mode_var,
                             command=lambda: self.app.set_offline_mode(self.mode_var.get()))
        cb.pack(side="top", anchor="w")
        Tooltip(cb, "和 Magic Tool 共用同一個開關；開著時按「全部送出」「送出選的」一樣會送（是你按的），送完還是離線模式")
        br = Flow(bot, bg=T.CARD, gap=T.px(6), pady=T.px(2))     # 窄的時候按鈕自動換行（125%、150% 也不會被切掉）
        br.pack(side="top", fill="x", pady=(6, 0))
        self.all_btn = ttk.Button(br.group(right=True), text="⇪ 全部送出", style="Accent.TButton", command=self.send_all)
        self.all_btn.pack(side="left")
        Tooltip(self.all_btn, "現在連網把排隊的通知都傳出去（離線模式開著也會送）")
        self.sel_btn = ttk.Button(br.group(right=True), text="⇪ 送出選的", style="Small.TButton", command=self.send_selected)
        self.sel_btn.pack(side="left")
        Tooltip(self.sel_btn, "只傳清單裡選起來的那幾則（Ctrl / Shift 可以多選）")
        self.del_btn = ttk.Button(br.group(right=True), text="✕ 刪除選的", style="Small.TButton", command=self.delete_selected)
        self.del_btn.pack(side="left")
        Tooltip(self.del_btn, "不傳了，從排隊裡拿掉（會先問你）")
        b3 = ttk.Button(br.group(right=True), text="關閉", style="Small.TButton", command=self.destroy)
        b3.pack(side="left")
        Tooltip(b3, "關掉這個視窗（排隊的還在，連上網路會自動補傳）")
        self.head = tk.Label(self, text="", bg=T.CARD, fg=T.TEXT, font=T.font(10), anchor="w", justify="left",
                             wraplength=T.px(560))
        self.head.pack(fill="x")
        self.head.bind("<Configure>", lambda e: self.head.configure(wraplength=max(e.width - 8, 200)))
        self.others = tk.Label(self, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left",
                               wraplength=T.px(560))
        self.others.pack(side="bottom", fill="x", pady=(6, 0))
        self.others.bind("<Configure>", lambda e: self.others.configure(wraplength=max(e.width - 8, 200)))
        tf = tk.Frame(self, bg=T.CARD)
        tf.pack(fill="both", expand=True, pady=(8, 0))
        sb = ttk.Scrollbar(tf, orient="vertical")
        sb.pack(side="right", fill="y")
        self.tree = ttk.Treeview(tf, columns=("when", "kind", "what"), show="headings", selectmode="extended",
                                 height=8, yscrollcommand=sb.set)
        for col, name, w, st in (("when", "時間", 90, False), ("kind", "種類", 100, False), ("what", "內容", 320, True)):
            self.tree.heading(col, text=name, anchor="w")
            self.tree.column(col, width=T.px(w), minwidth=T.px(60), stretch=st, anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)
        sb.configure(command=self.tree.yview)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._buttons())
        self.bind("<Escape>", lambda e: self.destroy())
        self.fill()

    # ------------------------------------------------------------------ 顯示
    def alive(self):
        try:
            ex = self.winfo_exists()
            return not (ex is not None and not ex)
        except tk.TclError:
            return False

    def fill(self):
        if not self.alive():
            return
        app = self.app
        rows = TG.items()
        self.mode_var.set(app.offline_mode())
        n = TG.queued()
        net = "離線模式（不自動連網）" if app.offline_mode() else \
            {None: "還沒檢查", True: "連得上", False: "連不上"}.get(app._net_state(), "還沒檢查")
        lines = [f"網路：{net}　Telegram 通知排隊 {n} 則" + ("" if n else "（都傳出去了）")]
        stale = SQ.stale(TG.summary_items())
        if stale:
            lines.append(f"⏰ {SQ.stale_text(stale)}")
        last = getattr(app, "_sync_last", "")
        if last:
            lines.append(f"上一次：{last}")
        self.head.configure(text="\n".join(lines))
        keep = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        for x in rows:
            what = x["title"] + (f"（{x['merged']} 則合併）" if x.get("merged") else "")
            self.tree.insert("", "end", iid=x["id"], values=(time.strftime("%m/%d %H:%M", time.localtime(x["t"])),
                                                              "Telegram 通知", what))
        self.tree.selection_set([i for i in keep if self.tree.exists(i)])
        from .widgets import empty_note
        empty_note(self.tree, "沒有排隊的通知，都傳出去了")
        other = SQ.read_all(exclude="lta")
        if other:
            parts = []
            for d in other.values():
                head = f"{d['name']}：{d['count']} 筆待同步（要在 {d['name']} 送：點它狀態列右下角 ☁）"
                items = [f"　{time.strftime('%m/%d %H:%M', time.localtime(x['t'])) if x.get('t') else ''}　"
                         f"{x['kind']}　{x['label']}" for x in d["items"][:6]]
                more = [f"　…還有 {d['count'] - 6} 筆"] if d["count"] > 6 else []
                parts.append("\n".join([head] + items + more))
            self.others.configure(text="\n".join(parts))
        else:
            self.others.configure(text="這台電腦的其他軟體（Magic Tool）沒有排隊的東西。")
        self._buttons()

    def _buttons(self):
        has = bool(self.tree.get_children())
        sel = bool(self.tree.selection())
        self.all_btn.state(["!disabled"] if has else ["disabled"])
        for b in (self.sel_btn, self.del_btn):
            b.state(["!disabled"] if sel else ["disabled"])

    # ------------------------------------------------------------------ 動作
    def send_all(self):
        self.head.configure(text="送出中…")
        self.app.sync_now()

    def send_selected(self):
        ids = list(self.tree.selection())
        if ids:
            self.head.configure(text=f"送出選的 {len(ids)} 則…")
            self.app.sync_now(ids=ids)
        return ids

    def delete_selected(self, confirm=True):
        ids = list(self.tree.selection())
        if not ids:
            return 0
        if confirm and not messagebox.askyesno("刪除排隊的通知", f"這 {len(ids)} 則通知不傳了，從排隊裡拿掉？", parent=self):
            return 0
        n = TG.remove(ids)
        self.app.status(f"已從排隊拿掉 {n} 則 Telegram 通知", "ok")
        self.app._refresh_net()
        self.fill()
        return n


def open_dialog(app):
    d = getattr(app, "_queue_dlg", None)
    try:
        if d is not None and d.alive():
            d.lift()
            d.fill()
            return d
    except tk.TclError:
        pass
    app._queue_dlg = QueueDialog(app)
    return app._queue_dlg
