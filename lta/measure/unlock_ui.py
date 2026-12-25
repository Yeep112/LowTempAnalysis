"""🔓 真實模式解鎖精靈（v2.89.0）：五步，一步一頁；資料規則在 unlock.py。

- 每一頁可以捲動（小視窗也放得下）；「下一步」先檢查這一頁，有問題寫在下面，不會跳過去。
- 上限、速率、compliance 一律空白，旁邊灰字是 notebook 用過的值（只給參考）。
- 第 5 步打勾＋「確認並儲存」才寫進設定檔；中途「先存起來（還不確認）」只存接法和數值，真實模式還是鎖著。
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from . import auth as A
from . import config as C
from . import look as LK
from . import unlock as U


class UnlockWizard:
    def __init__(self, master, on_done=None, rep=None, collect=None, cfg=None):
        self.master, self.on_done = master, on_done
        self.cfg = cfg if cfg is not None else C.load()
        self.rep = rep
        self.step = 0
        self.saved = False
        w = self.win = tk.Toplevel(master)
        w.title("🔓 真實模式解鎖精靈")
        w.minsize(560, 420)
        w.geometry("720x560")
        w.columnconfigure(0, weight=1)
        w.rowconfigure(1, weight=1)
        self.head = ttk.Label(w, text="", padding=(10, 8), font=("TkDefaultFont", 12, "bold"))
        self.head.grid(row=0, column=0, sticky="ew")
        from ..gui.widgets import ScrollFrame
        self.sf = ScrollFrame(w)
        self.sf.grid(row=1, column=0, sticky="nsew", padx=8)
        self.msg = ttk.Label(w, text="", foreground=LK.c("error"), padding=(10, 2), justify="left")
        self.msg.grid(row=2, column=0, sticky="ew")
        bar = ttk.Frame(w, padding=(8, 6))
        bar.grid(row=3, column=0, sticky="ew")
        self.btn_back = ttk.Button(bar, style="Ghost.TButton", text="◂ 上一步", command=self.back)
        self.btn_back.pack(side="left")
        self.btn_save = ttk.Button(bar, style="Ghost.TButton", text="先存起來（還不確認）", command=self.save_draft)
        self.btn_save.pack(side="left", padx=(6, 0))
        self.btn_next = ttk.Button(bar, style="Ghost.TButton", text="下一步 ▸", command=self.next)
        self.btn_next.pack(side="right")
        ttk.Button(bar, style="Ghost.TButton", text="關閉", command=self.close).pack(side="right", padx=(0, 6))
        w.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(w.winfo_width() - 30, 200)), add="+")
        w.protocol("WM_DELETE_WINDOW", self.close)
        if rep is None and collect is not False:            # notebook 用過的值：背景掃描（只讀），掃完更新提示
            self._scan(collect)
        self.show()

    def _scan(self, collect):
        from . import envcheck as E

        box = []

        def work():                                       # 背景只掃描；Tk 一律在主執行緒碰（下面的 poll）
            try:
                box.append((collect or (lambda: E.collect(cfg=self.cfg)))())
            except Exception:
                box.append(None)
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not box:
                try:
                    self.win.after(200, poll)
                except tk.TclError:
                    pass
                return
            if box[0] is not None:
                self._got_rep(box[0])
        self.win.after(200, poll)

    def _got_rep(self, rep):
        self.rep = rep
        try:
            if self.step == 2 and self.win.winfo_exists():
                self.show()
        except tk.TclError:
            pass

    # ---------------- 頁面 ----------------
    def _clear(self):
        for c in self.sf.body.winfo_children():
            c.destroy()
        self.msg.configure(text="")

    def show(self):
        self._clear()
        self.head.configure(text=f"第 {self.step + 1} / {len(U.STEPS)} 步：{U.STEPS[self.step]}")
        self.btn_back.state(["disabled"] if self.step == 0 else ["!disabled"])
        self.btn_next.configure(text="✓ 確認並儲存" if self.step == len(U.STEPS) - 1 else "下一步 ▸")
        getattr(self, f"_page{self.step}")(self.sf.body)

    def _note(self, f, text, row, fg=None):
        lab = ttk.Label(f, text=text, foreground=fg or LK.c("muted"), justify="left", wraplength=620)
        lab.grid(row=row, column=0, columnspan=6, sticky="w", pady=(2, 6))
        return lab

    def _page0(self, f):
        self._note(f, "真實儀器會照你填的數字動。先確認下面兩項，再一步一步填輸出接法和安全數值。", 0)
        for k, (text, ok) in enumerate(U.pre_items(self.cfg, A.is_authorized()), start=1):
            ttk.Label(f, text=("✓ " if ok else "✗ ") + text, foreground=LK.c("ok") if ok else LK.c("error")).grid(
                row=k, column=0, columnspan=6, sticky="w", pady=2)
        self._note(f, "沒有授權：控制台「⚙ 設定與解鎖」→「申請授權」把電腦代碼傳給 Yeep。沒有儀器設定：同一個選單的「從 init_BF1.py 匯入…」。\n"
                      "這兩項沒好也可以先往下填（存起來），最後一步才會檢查。", 4)

    def _page1(self, f):
        self._note(f, "每一列是一個會輸出的東西。「參數」寫成「儀器.參數」（和 notebook 裡一樣，例如 ivvi.dac1、keithley_24.volt）；"
                      "參數空白的列不會存（不用的輸出）。換算倍率：儀器上的值 = 物理值 × 倍率（例如分壓）。", 0)
        heads = ("名稱", "種類", "參數", "單位", "倍率")
        for c, h in enumerate(heads):
            ttk.Label(f, text=h).grid(row=1, column=c, sticky="w", padx=2)
        f.columnconfigure(2, weight=1)
        insts = sorted((self.cfg.get("instruments") or {}).keys())
        self.rows = []
        for k, r in enumerate(U.output_rows(self.cfg), start=2):
            self._out_row(f, k, r, insts)
        self._add_row_btn = ttk.Button(f, style="Ghost.TButton", text="＋ 加一列", command=lambda: self._out_row(f, 2 + len(self.rows),
                                                                                       {"name": "", "kind": "gate",
                                                                                        "param": "", "unit": "V",
                                                                                        "scale": 1.0}, insts))
        self._add_row_btn.grid(row=200, column=0, columnspan=2, sticky="w", pady=6)

    def _out_row(self, f, k, r, insts):
        e_name = ttk.Entry(f, width=6)
        e_name.insert(0, r["name"])
        kind = ttk.Combobox(f, state="readonly", width=8, values=list(C.KINDS))
        kind.set(r["kind"])
        par = ttk.Combobox(f, values=[i + "." for i in insts])
        par.set(r["param"])
        unit = ttk.Entry(f, width=4)
        unit.insert(0, r["unit"])
        sc = ttk.Entry(f, width=7)
        keep_sc = r["scale"] if isinstance(r["scale"], dict) else None
        sc.insert(0, "（range）" if keep_sc else f"{r['scale']:g}")
        if keep_sc:
            sc.state(["disabled"])
        for c, w in enumerate((e_name, kind, par, unit, sc)):
            w.grid(row=k, column=c, sticky="ew", padx=2, pady=1)
        self.rows.append((e_name, kind, par, unit, sc, keep_sc))

    def _rows_value(self):
        return [{"name": a.get(), "kind": b.get(), "param": c.get(), "unit": d.get(), "scale": keep if keep else e.get()}
                for a, b, c, d, e, keep in self.rows]

    def _page2(self, f):
        self._note(f, "每個輸出的上限（±，超過就擋）和升降速率（每秒最多改多少）。程式不給預設值：請你（或老師、學長姐）決定。"
                      "灰字是 notebook 用過的值，只給參考。", 0)
        hints = U.hints(self.rep, self.cfg)
        if self.rep is None:
            self._note(f, "（正在讀量測 notebook 用過的值……）", 1)
        for c, h in enumerate(("輸出", "上限 ±", "", "速率 /s", "")):
            ttk.Label(f, text=h).grid(row=2, column=c, sticky="w", padx=2)
        self.lims = {}
        row = 3
        for n, o in (self.cfg.get("outputs") or {}).items():
            u = o.get("unit", "")
            ttk.Label(f, text=f"{n}（{o.get('kind')}）").grid(row=row, column=0, sticky="w", padx=2)
            e1, e2 = ttk.Entry(f, width=10), ttk.Entry(f, width=10)
            for e, key in ((e1, "max_abs"), (e2, "rate")):
                if o.get(key) not in (None, ""):
                    e.insert(0, f"{o[key]:g}")
            e1.grid(row=row, column=1, sticky="w", padx=2, pady=1)
            ttk.Label(f, text=u).grid(row=row, column=2, sticky="w")
            e2.grid(row=row, column=3, sticky="w", padx=2, pady=1)
            ttk.Label(f, text=f"{u}/s").grid(row=row, column=4, sticky="w")
            self.lims[n] = (e1, e2)
            row += 1
            if hints.get(n):
                ttk.Label(f, text="　" + hints[n], foreground=LK.c("muted")).grid(row=row, column=0, columnspan=6, sticky="w")
                row += 1
        if not self.lims:
            self._note(f, "還沒有輸出：回上一步填「輸出接法」。", row, LK.c("error"))

    def _page3(self, f):
        hints = U.hints(self.rep, self.cfg)
        self._note(f, "閘極電壓源（2400、2440…）的 compliance：電流超過就限制住，保護介電層。空白 = 這裡不設（用儀器上現在的）。", 0)
        self.comp = {}
        cur = self.cfg.get("compliance") or {}
        row = 1
        for inst in U.sources(self.cfg) or []:
            ttk.Label(f, text=inst).grid(row=row, column=0, sticky="w", padx=2)
            e = ttk.Entry(f, width=10)
            if inst in cur:
                e.insert(0, f"{cur[inst]:g}")
            e.grid(row=row, column=1, sticky="w", padx=2, pady=1)
            ttk.Label(f, text="A").grid(row=row, column=2, sticky="w")
            self.comp[inst] = e
            row += 1
        if not self.comp:
            self._note(f, "（儀器設定裡沒有找到 2400／2440 這類電壓源）", row)
            row += 1
        if hints.get("_compliance"):
            ttk.Label(f, text="　" + hints["_compliance"], foreground=LK.c("muted")).grid(row=row, column=0, columnspan=6, sticky="w")
            row += 1
        s = self.cfg.get("safety") or {}
        ttk.Label(f, text="閘極一次改超過多少 V 要先問：").grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 2))
        self.jump = ttk.Entry(f, width=8)
        self.jump.insert(0, f"{float((s.get('big_change') or {}).get('gate', 5.0)):g}")
        self.jump.grid(row=row, column=2, sticky="w", pady=(10, 2))
        row += 1
        self.zero_field = tk.BooleanVar(value=bool(s.get("zero_field_on_stop")))
        ttk.Checkbutton(f, text="安全停止時磁場也慢慢歸零（不勾：磁場不動，只歸零電流和閘極）",
                        variable=self.zero_field).grid(row=row, column=0, columnspan=6, sticky="w", pady=2)

    def _page4(self, f):
        self._note(f, "最後確認：真實儀器會照下面的數字動。看過每一行（最好請老師或學長姐也看一下），打勾再按「✓ 確認並儲存」。", 0)
        txt = tk.Text(f, height=10, wrap="word", relief="flat", bg=LK.c("field"), fg=LK.c("text"))
        txt.insert("end", "\n".join(U.summary(self.cfg)))
        txt.configure(state="disabled")
        txt.grid(row=1, column=0, columnspan=6, sticky="nsew", pady=4)
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="確認的人").grid(row=2, column=0, sticky="w", pady=2)
        self.who = ttk.Entry(f, width=16)
        self.who.grid(row=2, column=1, sticky="w", pady=2)
        self.agree = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="我（或老師、學長姐）確認過這些數值", variable=self.agree).grid(
            row=3, column=0, columnspan=6, sticky="w", pady=4)
        import copy
        probs = C.real_mode_problems(C.confirm_limits(copy.deepcopy(self.cfg)), A.is_authorized())
        if probs:
            self._note(f, "確認之後真實模式還是不能用，因為：\n・" + "\n・".join(probs), 4, LK.c("error"))

    # ---------------- 按鈕 ----------------
    def _apply_page(self):
        """把這一頁的內容放進 self.cfg（有問題丟 UnlockError）。"""
        if self.step == 1:
            self.cfg = U.apply_outputs(self.cfg, self._rows_value())
        elif self.step == 2:
            self.cfg = U.apply_limits(self.cfg, {n: (a.get().strip(), b.get().strip()) for n, (a, b) in self.lims.items()})
        elif self.step == 3:
            self.cfg = U.apply_safety(self.cfg, {k: e.get().strip() for k, e in self.comp.items()}, self.zero_field.get(),
                                      self.jump.get().strip())

    def next(self):
        try:
            self._apply_page()
        except U.UnlockError as e:
            self.msg.configure(text="✗ " + str(e))
            return False
        if self.step < len(U.STEPS) - 1:
            self.step += 1
            self.show()
            return True
        if not self.agree.get():
            self.msg.configure(text="✗ 先打勾「確認過這些數值」")
            return False
        C.save(C.confirm_limits(self.cfg, self.who.get().strip()))
        self.saved = True
        self.close()
        return True

    def back(self):
        try:
            self._apply_page()
        except U.UnlockError:
            pass                                       # 往回走不擋（這一頁的錯，回來再改）
        self.step = max(0, self.step - 1)
        self.show()

    def save_draft(self):
        try:
            self._apply_page()
        except U.UnlockError as e:
            self.msg.configure(text="✗ " + str(e))
            return False
        C.save(self.cfg)
        self.msg.configure(text="已存起來（還沒確認：真實模式還鎖著）", foreground=LK.c("ok"))
        self.after_msg = self.win.after(3000, lambda: self.msg.configure(foreground=LK.c("error")))
        return True

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.on_done:
            self.on_done(self.saved)
