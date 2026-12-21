"""量測控制台（第 1 階段的介面）：看儀器狀態、手動設定輸出（一律斜坡＋上限）、安全停止、授權與設定。

- 介面只送指令給量測引擎（另一個程式）；這個視窗關掉，引擎和正在做的斜坡照常跑完。
- 畫面更新：背景執行緒每 0.5 秒問一次狀態，結果丟進佇列；主執行緒每 0.1 秒拿最新的一筆畫（只畫有變的列），拖曳視窗不卡。
- 排版：全部用 grid＋weight；按鈕列會依寬度自動換行；說明文字的換行寬度跟著欄寬。最小 760×480。
"""
from __future__ import annotations

import math
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import auth as A
from . import client as CL
from . import config as C
from . import fridgelog as FL
from . import ranges as R
from . import version

MIN_W, MIN_H = 760, 480
POLL_S = 0.5
TEMP_S = 30.0               # 溫度紀錄每分鐘一筆，30 秒讀一次就夠


def fmt(v):
    if v is None:
        return "—"
    try:
        return f"{float(v):.6g}"
    except (TypeError, ValueError):
        return str(v)


class FlowBar(ttk.Frame):
    """按鈕列：放不下就換到下一行（視窗變窄時按鈕不會被切掉）。"""

    def __init__(self, master, **kw):
        super().__init__(master, **kw)
        self.items = []
        self._last_w = 0
        self.bind("<Configure>", self._reflow)

    def add(self, widget):
        self.items.append(widget)
        self._reflow()
        return widget

    def _reflow(self, _e=None):
        """用 place 一顆一顆排：每一行各自從左邊排起（grid 會讓不同行的同一欄一樣寬，換行後反而更寬）。"""
        w = max(self.winfo_width(), 1)
        if w == self._last_w and _e is not None:
            return
        self._last_w = w
        x = y = row_h = 0
        for it in self.items:
            need_w, need_h = it.winfo_reqwidth(), it.winfo_reqheight()
            if x and x + need_w > w - 4:
                x, y, row_h = 0, y + row_h + 4, 0
            it.place(x=x + 2, y=y + 2)
            x += need_w + 6
            row_h = max(row_h, need_h)
        h = y + row_h + 4
        try:
            cur = int(float(str(self.cget("height") or 0)))      # 有些 Tk／佈景主題回傳 Tcl_Obj（Windows 上 int() 會失敗）
        except (TypeError, ValueError):
            cur = -1
        if cur != h:
            self.configure(height=h)


class Console:
    def __init__(self, root, mode="sim", info=None, ask=None, start=None):
        self.root, self.mode = root, mode
        self.ask = ask or (lambda title, msg: messagebox.askyesno(title, msg, parent=root))
        self._start = start or (lambda m: CL.start_engine(m))
        self.q = queue.Queue()
        self.status = None
        self._shown = {}
        self._stop = threading.Event()
        self._drain_job = None
        root.title(f"🔬 量測控制台 · LowTempAnalysis v{version()}")
        root.minsize(MIN_W, MIN_H)
        self._build()
        self.client = None
        try:
            self.client = CL.Client(info or self._start(mode))
        except (CL.NoEngine, OSError) as e:
            self.say(f"✗ 量測引擎沒有開起來：{e}")
        self._poller = threading.Thread(target=self._poll_loop, daemon=True)
        self._poller.start()
        self.needs_win = None
        self._temp_thread = threading.Thread(target=self._temp_loop, daemon=True)
        self._temp_thread.start()
        self._drain_job = root.after(100, self._drain)
        root.protocol("WM_DELETE_WINDOW", self.close)

    # ---------------- 畫面 ----------------
    def _build(self):
        r = self.root
        r.columnconfigure(0, weight=3)              # 視窗變窄時主要縮左邊的表格（表格縮得了），右邊的按鈕不被切掉
        r.columnconfigure(1, weight=1, minsize=280)
        r.rowconfigure(2, weight=1)

        head = ttk.Frame(r, padding=(8, 6, 8, 0))
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="量測控制台", font=("TkDefaultFont", 13, "bold")).grid(row=0, column=0, sticky="w")
        self.mode_lab = ttk.Label(head, text="", anchor="e")
        self.mode_lab.grid(row=0, column=1, sticky="e")
        self.temp_lab = ttk.Label(head, text="溫度：讀取中…", anchor="w", foreground="#555555")    # v0.2.0：Fridge log
        self.temp_lab.grid(row=1, column=0, columnspan=2, sticky="ew")

        self.bar = FlowBar(r, padding=(6, 2))
        self.bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.btn_need = self.bar.add(ttk.Button(self.bar, text="📋 還缺什麼", command=self.open_needs))
        self.btn_rng = self.bar.add(ttk.Button(self.bar, text="range／gain…", command=self.open_ranges))
        self.btn_req = self.bar.add(ttk.Button(self.bar, text="申請授權", command=self.request_auth))
        self.btn_imp = self.bar.add(ttk.Button(self.bar, text="匯入授權檔…", command=self.import_auth))
        self.btn_init = self.bar.add(ttk.Button(self.bar, text="從 init_BF1.py 匯入…", command=self.import_init))
        self.btn_cfg = self.bar.add(ttk.Button(self.bar, text="打開設定檔", command=self.open_config))
        self.btn_ok = self.bar.add(ttk.Button(self.bar, text="確認安全數值…", command=self.confirm_limits))
        self.btn_real = self.bar.add(ttk.Button(self.bar, text="切換到真實儀器", command=self.switch_real))

        left = ttk.Frame(r, padding=(8, 4, 4, 4))
        left.grid(row=2, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=3)
        left.rowconfigure(3, weight=2)
        ttk.Label(left, text="輸出（一律斜坡＋上限）").grid(row=0, column=0, sticky="w")
        self.outs = self._tree(left, 1, ("name", "value", "unit", "max", "rate"),
                               ("名稱", "目前值", "單位", "上限 ±", "速率 /s"), (60, 80, 40, 60, 60))
        ttk.Label(left, text="讀值").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.rds = self._tree(left, 3, ("name", "value", "unit"), ("名稱", "數值", "單位"), (70, 90, 40))
        self.outs.bind("<<TreeviewSelect>>", self._pick_row)

        right = ttk.Frame(r, padding=(4, 4, 8, 4))
        right.grid(row=2, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)
        right.rowconfigure(6, weight=1)
        ttk.Label(right, text="設定輸出").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(right, text="輸出").grid(row=1, column=0, sticky="w")
        self.pick = ttk.Combobox(right, state="readonly", width=10)
        self.pick.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(right, text="目標值").grid(row=2, column=0, sticky="w")
        self.target = ttk.Entry(right, width=12)
        self.target.grid(row=2, column=1, sticky="ew", pady=2)
        self.target.bind("<FocusIn>", lambda e: e.widget.after_idle(lambda: e.widget.icursor("end")))
        self.target.bind("<Return>", lambda e: self.do_set())
        self.btn_set = ttk.Button(right, text="設定（斜坡）", command=self.do_set)
        self.btn_set.grid(row=2, column=2, sticky="e", padx=(4, 0))
        self.prog = ttk.Progressbar(right, mode="determinate", maximum=100)
        self.prog.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.btn_abort = ttk.Button(right, text="停止這次", command=self.do_abort)
        self.btn_abort.grid(row=3, column=2, sticky="e", padx=(4, 0), pady=(4, 0))
        self.job_lab = ttk.Label(right, text="", anchor="w")
        self.job_lab.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.rng_lab = ttk.Label(right, text="", anchor="w", foreground="#555555")          # v0.2.0：目前的 range／gain
        self.rng_lab.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.btn_stop = tk.Button(right, text="■ 安全停止", command=self.do_safe_stop, bg="#c62828", fg="white",
                                  activebackground="#8e0000", activeforeground="white", font=("TkDefaultFont", 12, "bold"),
                                  relief="flat", padx=8, pady=6)
        self.btn_stop.grid(row=5, column=0, columnspan=3, sticky="ew", pady=6)
        logf = ttk.Frame(right)
        logf.grid(row=6, column=0, columnspan=3, sticky="nsew")
        logf.columnconfigure(0, weight=1)
        logf.rowconfigure(0, weight=1)
        self.log = tk.Text(logf, height=6, wrap="word", state="disabled", relief="flat")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        self.why = ttk.Label(r, text="", anchor="w", justify="left", padding=(8, 2, 8, 6))
        self.why.grid(row=3, column=0, columnspan=2, sticky="ew")
        r.bind("<Configure>", self._wrap, add="+")
        self._refresh_mode()

    def _tree(self, parent, row, cols, heads, widths):
        f = ttk.Frame(parent)
        f.grid(row=row, column=0, sticky="nsew")
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        t = ttk.Treeview(f, columns=cols, show="headings", height=4, selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            t.heading(c, text=h)
            t.column(c, width=w, minwidth=40, stretch=True, anchor="e" if c != "name" else "w")
        sb = ttk.Scrollbar(f, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        return t

    def _wrap(self, e=None):
        if e is not None and e.widget is not self.root:
            return
        w = max(self.root.winfo_width() - 20, 200)
        self.why.configure(wraplength=w)
        self.job_lab.configure(wraplength=max(self.btn_stop.winfo_width(), 150))

    def _refresh_mode(self):
        auth_ok, auth_msg = A.state()
        try:
            cfg = C.load()
            probs = C.real_mode_problems(cfg, auth_ok)
        except (C.ConfigError, ValueError, OSError) as e:
            probs = [f"設定檔讀不了：{e}"]
        self.real_ready = not probs
        if self.mode == "sim":
            self.mode_lab.configure(text="模擬模式（不碰儀器）　" + auth_msg, foreground="#1565c0")
            self.btn_real.state(["!disabled"] if self.real_ready else ["disabled"])
            if probs:
                more = f"\n・……還有 {len(probs) - 3} 項" if len(probs) > 3 else ""
                self.why.configure(text="真實儀器模式還不能用（按「📋 還缺什麼」看每一項要去哪裡找）：\n・"
                                        + "\n・".join(probs[:3]) + more)
            else:
                self.why.configure(text="真實儀器模式可以用了：按「切換到真實儀器」。")
        else:
            self.mode_lab.configure(text="真實儀器　" + auth_msg, foreground="#c62828")
            self.btn_real.state(["disabled"])
            self.why.configure(text="正在控制真實儀器：每個輸出都走斜坡和上限；有疑慮就按「安全停止」。")

    # ---------------- 狀態更新（背景問、主執行緒畫）----------------
    def _poll_loop(self):
        while not self._stop.is_set():
            if self.client:
                try:
                    self.q.put(("status", self.client.call("status")))
                except (OSError, ValueError, CL.NoEngine) as e:
                    self.q.put(("lost", str(e)))
            self._stop.wait(POLL_S)

    def _temp_loop(self):
        """背景讀 Fridge log（Synology 隨選同步可能要等幾秒，不能在主執行緒讀）。"""
        while not self._stop.is_set():
            try:
                try:
                    cfg = C.load()
                except (C.ConfigError, ValueError, OSError):
                    cfg = {}
                self.q.put(("temp", FL.summary(FL.find_dir(cfg))))
            except Exception as e:                              # 讀不到溫度不能讓控制台壞掉
                self.q.put(("temp", f"溫度：讀不到（{type(e).__name__}）"))
            self._stop.wait(TEMP_S)

    def _drain(self):
        last = None
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "temp":
                    self.temp_lab.configure(text=item[1])
                else:
                    last = item
        except queue.Empty:
            pass
        if last:
            kind, payload = last
            if kind == "status" and payload.get("ok"):
                self.apply_status(payload["status"])
            elif kind == "lost":
                self.job_lab.configure(text="連不到量測引擎：" + payload)
        if not self._stop.is_set():
            self._drain_job = self.root.after(100, self._drain)

    def apply_status(self, st):
        self.status = st
        rg = st.get("ranges") or {}
        txt = "range／gain：" + ("、".join(f"{k} {R.fmt(v)}" for k, v in rg.items()) if rg else "還沒選")
        if self.rng_lab.cget("text") != txt:
            self.rng_lab.configure(text=txt)
        names = list(st["outputs"])
        if list(self.pick["values"]) != names:
            self.pick["values"] = names
            if names and not self.pick.get():
                self.pick.set(names[0])
        for tree, rows, key in ((self.outs, st["outputs"], "o"), (self.rds, st["readings"], "r")):
            for name, d in rows.items():
                vals = ((name, fmt(d["value"]), d.get("unit", ""), fmt(d.get("max_abs")), fmt(d.get("rate")))
                        if key == "o" else (name, fmt(d["value"]), d.get("unit", "")))
                iid = f"{key}:{name}"
                if self._shown.get(iid) == vals:
                    continue
                if tree.exists(iid):
                    tree.item(iid, values=vals)
                else:
                    tree.insert("", "end", iid=iid, values=vals)
                self._shown[iid] = vals
        job = st.get("job")
        if job and job.get("steps"):
            self.prog["value"] = 100.0 * job.get("done", 0) / max(job["steps"], 1)
            left = max(0.0, job.get("seconds", 0) * (1 - job.get("done", 0) / max(job["steps"], 1)))
            self.job_lab.configure(text=f"{job['name']} → {fmt(job['target'])}（還要約 {max(1, math.ceil(left))} 秒）")
        else:
            self.prog["value"] = 0
            self.job_lab.configure(text={"stopping": "安全停止中…", "error": "✗ " + st.get("error", "")}.get(st["state"], ""))
        busy = st["state"] in ("ramping", "stopping")
        self.btn_set.state(["disabled"] if busy else ["!disabled"])
        self.btn_abort.state(["!disabled"] if st["state"] == "ramping" else ["disabled"])
        lines = st.get("log") or []
        if lines != getattr(self, "_log_lines", None):
            self._log_lines = lines
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", "\n".join(lines))
            self.log.see("end")
            self.log.configure(state="disabled")

    def _pick_row(self, _e=None):
        sel = self.outs.selection()
        if sel and sel[0].startswith("o:"):
            self.pick.set(sel[0][2:])

    def say(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", ("\n" if self.log.get("1.0", "end").strip() else "") + msg)
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------------- 動作 ----------------
    def _call(self, cmd, **kw):
        if not self.client:
            self.say("✗ 量測引擎沒有開")
            return None
        try:
            return self.client.call(cmd, **kw)
        except (OSError, ValueError, CL.NoEngine) as e:
            self.say(f"✗ 連不到量測引擎：{e}")
            return None

    def do_set(self):
        name, val = self.pick.get(), self.target.get().strip()
        if not name or not val:
            self.say("先選輸出、填目標值")
            return
        r = self._call("set", name=name, value=val)
        if r and not r.get("ok") and r.get("need_confirm"):
            if self.ask("確認大幅改變", r["error"] + "\n\n確定要改嗎？（一樣會走斜坡）"):
                r = self._call("set", name=name, value=val, confirm=True)
            else:
                self.say("已取消")
                return
        if r and not r.get("ok"):
            self.say("✗ " + r.get("error", "不能設定"))

    def do_abort(self):
        self._call("abort")

    def do_safe_stop(self):
        r = self._call("safe_stop")
        if r and r.get("ok"):
            self.say("安全停止：已送出")

    def request_auth(self):
        txt = A.request_text()
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        self.say("已複製電腦代碼，貼給 Yeep：" + A.machine_code())

    def import_auth(self):
        p = filedialog.askopenfilename(parent=self.root, title="選授權檔", filetypes=[("授權檔", "*.json")])
        if not p:
            return
        try:
            ok, msg = A.import_file(p)
            self.say(("✓ " if ok else "✗ ") + msg)
        except (OSError, ValueError) as e:
            self.say(f"✗ 授權檔不能用：{e}")
        self._refresh_mode()

    def import_init(self):
        from . import initimport as II
        p = filedialog.askopenfilename(parent=self.root, title="選 init_BF1.py（實驗室的 fridge_specific 資料夾）",
                                       filetypes=[("Python", "*.py")])
        if not p:
            return
        try:
            with open(p, encoding="utf-8") as f:
                found = II.parse(f.read())
            cfg = II.to_config(found, C.load())
            C.save(cfg)
            on = [k for k, d in found.items() if d["enabled"]]
            self.say(f"✓ 匯入 {len(found)} 台儀器（啟用 {len(on)} 台：{'、'.join(on)}）。輸出和上限要在設定檔填。")
        except (OSError, SyntaxError, ValueError) as e:
            self.say(f"✗ 匯入失敗：{e}")
        self._refresh_mode()

    def open_config(self):
        p = C.path()
        if not os.path.exists(p):
            C.save(C.load())
        try:
            os.startfile(p)                                   # Windows：用預設的編輯器打開
        except (AttributeError, OSError):
            self.say("設定檔在：" + p)
        self._refresh_mode()

    def confirm_limits(self):
        cfg = C.load()
        miss = C.missing_limits(cfg) + C.validate(cfg)
        if miss or not cfg.get("outputs"):
            self.say("✗ 還不能確認：" + "；".join(miss or ["還沒有設定輸出"]))
            return
        lines = [f"{n}（{o['kind']}）：上限 ±{o['max_abs']} {o.get('unit', '')}、速率 {o['rate']} {o.get('unit', '')}/s"
                 for n, o in cfg["outputs"].items()]
        if self.ask("確認安全數值", "請逐項確認（真實儀器會照這些數字動）：\n\n" + "\n".join(lines)):
            C.save(C.confirm_limits(cfg))
            self.say("✓ 已確認安全數值")
        self._refresh_mode()

    def open_needs(self, scan=False):
        """📋 還缺什麼：每一項的狀態、去量測電腦哪裡找。已經開著就拿到前面。"""
        from . import needs_ui
        w = self.needs_win
        try:
            if w is not None and w.win.winfo_exists():
                w.win.lift()
                if scan:
                    w.scan()
                return w
        except tk.TclError:
            pass
        self.needs_win = needs_ui.NeedsWindow(self.root, on_close=self._refresh_mode)
        if scan:
            self.needs_win.scan()
        return self.needs_win

    def current_ranges(self):
        if self.status and self.status.get("ranges") is not None:
            return dict(self.status["ranges"])
        try:
            return dict(C.load(sim=(self.mode == "sim")).get("ranges") or {})
        except (C.ConfigError, ValueError, OSError):
            return {}

    def apply_ranges(self, changed):
        """送給引擎（沒有在動才換得了）→ 真實模式存進設定檔。回傳 (成功?, 訊息)。"""
        if self.client:
            res = self._call("ranges", ranges=changed)
            if not res or not res.get("ok"):
                return False, (res or {}).get("error") or "引擎沒有回應"
        if self.mode != "sim":
            try:
                cfg = C.load()
                cfg["ranges"] = dict(cfg.get("ranges") or {}, **changed)
                C.save(cfg)
            except (C.ConfigError, ValueError, OSError) as e:
                return False, f"存不了設定檔：{e}"
        self.say("✓ range／gain：" + "、".join(f"{k} {R.fmt(v)}" for k, v in changed.items()))
        self._refresh_mode()
        return True, ""

    def open_ranges(self):
        from . import ranges_ui
        return ranges_ui.RangesDialog(self.root, self.current_ranges(), self.apply_ranges, ask=self.ask)

    def switch_real(self):
        self._refresh_mode()
        if not self.real_ready:
            return
        if not self.ask("切換到真實儀器", "會關掉模擬引擎、連線真實儀器。確定嗎？"):
            return
        self._call("shutdown")
        time.sleep(0.5)
        try:
            self.client = CL.Client(self._start("real"))
            self.mode = "real"
        except (CL.NoEngine, OSError) as e:
            self.say(f"✗ 真實儀器引擎開不起來：{e}")
        self._refresh_mode()

    def close(self, shutdown_sim=True):
        """關視窗：模擬引擎一起關；真實儀器的引擎留著（正在做的斜坡照常做完，下次打開控制台接回去）。"""
        self._stop.set()
        if self._drain_job:
            try:
                self.root.after_cancel(self._drain_job)
            except tk.TclError:
                pass
        if shutdown_sim and self.mode == "sim" and self.client:
            try:
                self.client.call("shutdown")
            except (OSError, ValueError, CL.NoEngine):
                pass
        self.root.destroy()


def main(mode="sim"):
    root = tk.Tk()
    Console(root, mode=mode)
    root.mainloop()
