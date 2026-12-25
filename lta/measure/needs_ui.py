"""「📋 還缺什麼」視窗（v0.2.0）：每一項的狀態、去量測電腦哪裡找、怎麼給 Claude。

- 左邊清單（✓ 好了、✓？ 自動找到請看一眼、✗ 要你做、… 要先做別項），點一列右邊顯示說明；點整列都可以。
- 「🔍 掃描這台電腦」在背景跑 envcheck（只讀、最多約半分鐘），掃完自動更新；結果用佇列交回主執行緒（Tk 只在主執行緒碰）。
- 「🤖 複製給 Claude」（v2.89.0 改名，原本叫「⧉ 複製報告」）：清單＋掃描結果（位址遮掉），直接貼給 Claude；「⧉ 複製磁鐵查詢程式」：貼到 notebook 跑的那一格。
"""
from __future__ import annotations

import copy
import queue
import threading
import tkinter as tk
from tkinter import ttk

from ..core.quiet import swallowed as _swallowed
from . import look as LK
from . import auth as A
from . import config as C
from . import envcheck as E
from . import needs as N


class NeedsWindow:
    def __init__(self, master, rep=None, collect=None, on_close=None):
        self.master = master
        self.rep = rep
        self._collect = collect or (lambda: E.collect(cfg=C.load()))
        self._on_close = on_close
        self.q = queue.Queue()
        self.items = []
        self.scanning = False
        w = self.win = tk.Toplevel(master)
        w.title("還缺什麼（真實儀器之前要準備的）")
        w.minsize(640, 420)
        w.geometry("860x560")
        w.columnconfigure(0, weight=2)
        w.columnconfigure(1, weight=3)
        w.rowconfigure(1, weight=1)
        self.head = ttk.Label(w, text="", padding=(8, 6), anchor="w", justify="left")
        self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
        lf = ttk.Frame(w, padding=(8, 0, 4, 0))
        lf.grid(row=1, column=0, sticky="nsew")
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(lf, columns=("mark", "title"), show="headings", selectmode="browse")
        self.tree.heading("mark", text="")
        self.tree.heading("title", text="項目")
        self.tree.column("mark", width=40, stretch=False, anchor="center")
        self.tree.column("title", width=230, stretch=True)
        sb = ttk.Scrollbar(lf, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        rf = ttk.Frame(w, padding=(4, 0, 8, 0))
        rf.grid(row=1, column=1, sticky="nsew")
        rf.columnconfigure(0, weight=1)
        rf.rowconfigure(0, weight=1)
        self.text = tk.Text(rf, wrap="word", relief="flat", padx=8, pady=6, bg=LK.c("field"), fg=LK.c("text"))
        sb2 = ttk.Scrollbar(rf, command=self.text.yview)
        self.text.configure(yscrollcommand=sb2.set, state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        sb2.grid(row=0, column=1, sticky="ns")
        self.text.tag_configure("h", font=("TkDefaultFont", 11, "bold"))
        self.text.tag_configure("sub", foreground=LK.c("muted"))
        bar = ttk.Frame(w, padding=(8, 6))
        bar.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.btn_scan = ttk.Button(bar, style="Ghost.TButton", text="🔍 掃描這台電腦", command=self.scan)
        self.btn_scan.pack(side="left")
        ttk.Button(bar, style="Ghost.TButton", text="🤖 複製給 Claude", command=self.copy_report).pack(side="left", padx=(6, 0))
        ttk.Button(bar, style="Ghost.TButton", text="⧉ 複製磁鐵查詢程式", command=self.copy_magnet).pack(side="left", padx=(6, 0))
        ttk.Button(bar, style="Ghost.TButton", text="關閉", command=self.close).pack(side="right")
        self.msg = ttk.Label(bar, text="", anchor="w")
        self.msg.pack(side="left", padx=(10, 0), fill="x", expand=True)
        w.protocol("WM_DELETE_WINDOW", self.close)
        self._job = w.after(100, self._drain)
        self.refresh()

    # ---------------- 清單 ----------------
    def refresh(self):
        try:
            cfg = C.load()
        except (C.ConfigError, ValueError, OSError):
            cfg = copy.deepcopy(C.EMPTY)
        self.items = N.items(cfg, A.is_authorized(), self.rep)
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for it in self.items:
            self.tree.insert("", "end", iid=it["key"], values=(N.MARK[it["state"]], it["title"]))
        c = N.counts(self.items)
        self.head.configure(text=f"要你做的 {c[N.TODO]} 項、程式找到請你看一眼的 {c[N.AUTO]} 項、好了 {c[N.OK]} 項"
                                 + ("" if self.rep else "　——先按「🔍 掃描這台電腦」（只讀，不連儀器）"))
        sel = keep[0] if keep and keep[0] in self.tree.get_children() else None
        if sel is None:
            todo = [it["key"] for it in self.items if it["state"] in (N.TODO, N.AUTO)]
            sel = todo[0] if todo else self.items[0]["key"]
        self.tree.selection_set(sel)
        self.tree.see(sel)
        self.show()

    def show(self):
        s = self.tree.selection()
        it = next((x for x in self.items if s and x["key"] == s[0]), None)
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if it:
            self.text.insert("end", f"{N.MARK[it['state']]} {it['title']}\n", "h")
            self.text.insert("end", "\n現在：\n", "sub")
            self.text.insert("end", E.redact(it["detail"]) + "\n")
            self.text.insert("end", "\n去哪裡找、怎麼做：\n", "sub")
            self.text.insert("end", it["where"] + "\n")
        self.text.configure(state="disabled")

    # ---------------- 掃描（背景）----------------
    def scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.btn_scan.state(["disabled"])
        self.msg.configure(text="掃描中……（只讀，最多約半分鐘）")

        def work():
            try:
                self.q.put(("rep", self._collect()))
            except Exception as e:                      # 掃描失敗不能讓視窗壞掉
                self.q.put(("err", f"{type(e).__name__}：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                self.scanning = False
                self.btn_scan.state(["!disabled"])
                if kind == "rep":
                    self.rep = payload
                    try:                                  # v2.89.0：記下來給控制台「🤖 複製給 Claude」
                        E.save_last(N.to_text(N.items(C.load(), A.is_authorized(), payload)) + "\n\n" + E.to_text(payload))
                    except Exception:
                        _swallowed()
                    self.msg.configure(text=f"掃描完成（{payload.get('seconds', 0)} 秒）")
                    self.refresh()
                else:
                    self.msg.configure(text="掃描失敗：" + payload)
        except queue.Empty:
            pass
        try:
            self._job = self.win.after(150, self._drain)
        except tk.TclError:
            pass

    # ---------------- 複製 ----------------
    def report_text(self):
        from . import version
        body = f"（LowTempAnalysis v{version()} 的量測電腦檢查；位址已遮掉）\n" + N.to_text(self.items)
        if self.rep:
            body += "\n\n" + E.to_text(self.rep)
        return E.redact(body)

    def _copy(self, text, what):
        self.win.clipboard_clear()
        self.win.clipboard_append(text)
        self.msg.configure(text=f"已複製{what}")

    def copy_report(self):
        self._copy(self.report_text(), "報告：直接貼給 Claude")

    def copy_magnet(self):
        self._copy(E.MAGNET_CHECK, "磁鐵查詢程式：貼到初始化好、沒在量的 notebook，Shift+Enter")

    def close(self):
        try:
            self.win.after_cancel(self._job)
        except (tk.TclError, ValueError):
            pass
        self.win.destroy()
        if self._on_close:
            self._on_close()
