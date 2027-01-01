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
from . import look as LK
from . import ranges as R
from . import version

MIN_W, MIN_H = 760, 480
POLL_S = 0.5
TEMP_S = 30.0               # 溫度紀錄每分鐘一筆，30 秒讀一次就夠


UI_FILE = "ui.json"          # v2.92.0：控制台的介面選項（按鈕不用 emoji…）


def ui_prefs():
    from . import paths as P
    import json
    try:
        with open(P.path(UI_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_ui_prefs(**kw):
    from . import paths as P
    import json
    d = dict(ui_prefs(), **kw)
    with open(P.path(UI_FILE), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return d


def is_emoji(ch):
    o = ord(ch)
    return o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF


def plain(text):
    """「📋 還缺什麼」→「還缺什麼」（只拿掉開頭的 emoji；▶ ■ ＋ 這種一般符號留著）。"""
    t = str(text)
    i = 0
    while i < len(t) and (is_emoji(t[i]) or t[i] in "\ufe0f\u200d"):
        i += 1
    return t[i:].lstrip() if i else t


def bench_drag(master, texts, n=30):
    """拖曳視窗的速度（v2.92.0）：開一個小視窗放這些按鈕（同控制台的按鈕列），連續改大小 n 次，回傳每次幾 ms。"""
    w = tk.Toplevel(master)
    w.geometry("700x200")
    bar = FlowBar(w, padding=(6, 2))
    bar.pack(fill="x")
    for t in texts:
        bar.add(ttk.Button(bar, text=t))
    w.update()
    t0 = time.perf_counter()
    for i in range(n):
        w.geometry(f"{600 + 9 * (i % 20)}x{200 + 3 * (i % 20)}")
        w.update()
    ms = (time.perf_counter() - t0) * 1000 / n
    w.destroy()
    return ms


def fmt(v):
    if v is None:
        return "—"
    try:
        return f"{float(v):.6g}"
    except (TypeError, ValueError):
        return str(v)


_SI = [(1e-12, "p"), (1e-9, "n"), (1e-6, "μ"), (1e-3, "m"), (1.0, ""), (1e3, "k"), (1e6, "M")]
_SI_UNITS = ("A", "V", "T", "K", "Ω", "Ohm", "Hz", "S", "W")


def fmt_si(v, unit="", per=""):
    """v2.99.0（使用者建議 22）：數字照單位自動挑前綴，好讀：-3.88283e-10 V → '-388.3 pV'、1e-05 A → '10 μA'。
    per：後面接的（例如 '/s' → '2 μA/s'）。單位不是 A、V、T、K、Ω… 的照原本的寫法。"""
    if v is None:
        return "—"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    u = str(unit or "")
    if u not in _SI_UNITS or x != x:
        return f"{x:.6g}" + (f" {u}{per}" if u else "")
    if x == 0:
        return f"0 {u}{per}"
    p, pre = _SI[0]
    for p_, pre_ in _SI:
        if abs(x) / p_ >= 1:
            p, pre = p_, pre_
    return f"{x / p:.4g} {pre}{u}{per}"


class FlowBar(ttk.Frame):
    """按鈕列：放不下就換到下一行（視窗變窄時按鈕不會被切掉）。"""

    def __init__(self, master, **kw):
        super().__init__(master, **kw)
        self.items = []
        self._last_w = 0
        self.bind("<Configure>", self._reflow)

    def add(self, widget):
        self.items.append(widget)
        widget.bind("<Configure>", self._item_resized, add="+")
        self._reflow()
        return widget

    def _pad_x(self):
        """左右留白加起來幾 px（padding 可以是 1、2 或 4 個數字）。"""
        try:
            p = [int(float(str(v))) for v in (self.cget("padding") or ())]
        except (TypeError, ValueError, tk.TclError):
            return 0
        if not p:
            return 0
        return p[0] + p[2] if len(p) >= 4 else 2 * p[0]

    def _item_resized(self, e):
        """按鈕自己變寬變窄（換了字、換了縮放、溫度那一段變長）也要重排——以前只在整列的寬度變的時候排，
        按鈕後來才變寬就會凸出去被切掉（v2.148.0）。只看大小，位置變了不算（不然自己排自己會一直叫）。"""
        size = (e.width, e.height)
        if getattr(e.widget, "_flow_size", None) != size:
            e.widget._flow_size = size
            self._reflow()

    def _reflow(self, _e=None):
        """用 place 一顆一顆排：每一行各自從左邊排起（grid 會讓不同行的同一欄一樣寬，換行後反而更寬）。"""
        w = max(self.winfo_width(), 1)
        if w == self._last_w and _e is not None:
            return
        self._last_w = w
        w -= self._pad_x()                               # v2.148.0：扣掉左右的留白（以前沒扣，最右邊那顆剛好卡在邊上時會凸出去十幾 px）
        x = y = row_h = 0
        placed = getattr(self, "_placed", {})
        for it in self.items:
            need_w, need_h = it.winfo_reqwidth(), it.winfo_reqheight()
            if x and x + need_w > w - 4:
                x, y, row_h = 0, y + row_h + 4, 0
            pos = (x + 2, y + 2)
            if placed.get(str(it)) != pos:               # v2.91.0：位置沒變就不重新 place（拖曳視窗時少很多次重排）
                it.place(x=pos[0], y=pos[1])
                placed[str(it)] = pos
            x += need_w + 6
            row_h = max(row_h, need_h)
        self._placed = placed
        h = y + row_h + 4
        try:
            cur = int(float(str(self.cget("height") or 0)))      # 有些 Tk／佈景主題回傳 Tcl_Obj（Windows 上 int() 會失敗）
        except (TypeError, ValueError):
            cur = -1
        if cur != h:
            self.configure(height=h)


class Console:
    """root 可以是視窗（Tk／Toplevel）或主視窗裡的一個 Frame（v2.89.0：嵌在 LowTempAnalysis 的「🔬 量測」分頁）。
    on_open(db, run_id)：量完按「📈 在分析頁打開」時呼叫（LowTempAnalysis 給；單獨開的控制台另外開一個分析視窗）。
    actions：標題列右邊多放的按鈕 [(文字, 指令, 提示)]（嵌在主視窗時的「◂ 回到分析」「↗ 另開視窗」）。"""

    def __init__(self, root, mode="sim", info=None, ask=None, start=None, on_open=None, actions=(), on_telegram=None,
                 on_notebooks=None):
        self.root, self.mode = root, mode
        self.ask = ask or (lambda title, msg: messagebox.askyesno(title, msg, parent=root))
        self._start = start or (lambda m: CL.start_engine(m, python=CL.engine_python(m)))
        self.on_open = on_open
        self.on_judge = None                             # v2.224.0：看掃場 2D 判斷去哪裡量（主視窗給；單獨開控制台時沒有）
        self.on_activity = None                          # v2.115.0：量到第幾點（分析頁的動態島用；只是顯示）
        self.actions = list(actions)
        self.on_telegram = on_telegram
        self.on_notebooks = on_notebooks                 # v2.135.0：量過的 notebook（主視窗給；單獨開控制台時沒有）
        self.embedded = not isinstance(root, (tk.Tk, tk.Toplevel))
        self.q = queue.Queue()
        self.status = None
        self._shown = {}
        self._stop = threading.Event()
        self._wake = threading.Event()       # v2.95.0：按了按鈕馬上問一次狀態（不用等下一個 0.5 秒）
        self._drain_job = None
        self._data_n = 0
        self.plain = bool(ui_prefs().get("plain_labels"))          # v2.92.0：按鈕不用 emoji（舊電腦拖曳比較順）
        if not self.embedded:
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
        if not self.embedded:
            root.protocol("WM_DELETE_WINDOW", self.close)

    # ---------------- 畫面 ----------------
    def _build(self):
        r = self.root
        r.columnconfigure(0, weight=3)              # 視窗變窄時主要縮左邊的表格（表格縮得了），右邊的按鈕不被切掉
        r.columnconfigure(1, weight=1, minsize=280)
        r.rowconfigure(2, weight=1)

        L = self.L
        head = ttk.Frame(r, padding=(8, 6, 8, 0))
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text=L("🔬 量測控制台"), font=("TkDefaultFont", 13, "bold")).grid(row=0, column=0, sticky="w")
        self._build_strip(head)
        hb = ttk.Frame(head)
        hb.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self.action_btns = []
        for text, cmd, _tip in self.actions:
            b_ = ttk.Button(hb, style="Ghost.TButton", text=text, command=cmd)
            b_.pack(side="left", padx=(0, 4))
            self.action_btns.append(b_)
        # v2.89.0：安全停止一直在右上角（手動、1D 量測兩個分頁都看得到）。紅色是固定的，不跟主題變。
        self.btn_stop = tk.Button(hb, text="■ 安全停止", command=self.do_safe_stop, bg=LK.STOP_RED, fg=LK.STOP_TEXT,
                                  activebackground=LK.STOP_RED_DOWN, activeforeground=LK.STOP_TEXT,
                                  font=("TkDefaultFont", 11, "bold"), relief="flat", padx=10, pady=4)
        self.btn_stop.pack(side="left")

        # v2.148.0：第二列只留常用的兩顆，設定、解鎖、通知各收進一個選單（照「要做什麼」分，不叫「更多」）；溫度也放這一列
        # （以前標題下面一列溫度、再一列九顆按鈕，筆電上表單被擠到下面）。放不下會自己換行。
        self.bar = FlowBar(r, padding=(6, 2))
        self.bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.btn_need = self.bar.add(ttk.Button(self.bar, style="Ghost.TButton", text=L("📋 還缺什麼"), command=self.open_needs))
        self.btn_rng = self.bar.add(ttk.Button(self.bar, style="Ghost.TButton", text="range／gain…", command=self.open_ranges))
        if self.on_notebooks is not None:                 # 只是打開記住的清單，不碰儀器
            self.btn_nb = self.bar.add(ttk.Button(self.bar, style="Ghost.TButton", text=L("📓 量過的 notebook"), command=self.on_notebooks))
        self.btn_setup = self.bar.add(ttk.Menubutton(self.bar, text=L("⚙ 設定與解鎖")))
        setup = tk.Menu(self.btn_setup, tearoff=0)
        setup.add_command(label="從 init_BF1.py 匯入…", command=self.import_init)
        setup.add_command(label=L("🔓 解鎖真實模式…"), command=self.open_unlock)
        setup.add_command(label=L("✅ 真實儀器驗證…"), command=self.open_verify)
        setup.add_command(label="📄 看最近一份驗證紀錄", command=self.show_last_record)
        setup.add_separator()
        setup.add_command(label="申請授權（複製電腦代碼）", command=self.request_auth)
        setup.add_command(label="匯入授權檔…", command=self.import_auth)
        setup.add_command(label="打開設定檔（instruments.json）", command=self.open_config)
        setup.add_separator()
        setup.add_command(label="量拖曳視窗的速度（按鈕有／沒有 emoji 比一比）", command=self.measure_drag_speed)
        self._plain_var = tk.BooleanVar(value=self.plain)
        setup.add_checkbutton(label="按鈕不用 emoji（下次打開控制台生效）", variable=self._plain_var,
                              command=lambda: self.set_plain(self._plain_var.get()))
        self.btn_setup["menu"] = setup
        self.setup_menu = setup
        self.btn_tell = self.bar.add(ttk.Menubutton(self.bar, text=L("🔔 通知與回報")))
        tell = tk.Menu(self.btn_tell, tearoff=0)
        from . import notify as NT                        # v2.94.0：量完的 Telegram 通知
        np_ = NT.prefs()
        self._tg_vars = {}
        for key, label in (("each", "量完一筆就傳 Telegram"), ("queue", "整串排隊量完傳 Telegram（總結）"),
                           ("photo", "Telegram 附上最後一張圖"), ("temp", "輪到下一個溫度時傳 Telegram 提醒我去設（只寫溫度）")):
            v = tk.BooleanVar(value=np_[key])
            self._tg_vars[key] = v
            tell.add_checkbutton(label=label, variable=v, command=lambda k=key: self.set_notify(k, self._tg_vars[k].get()))
        tell.add_command(label="Telegram 設定（bot、聊天室；和分析頁共用）…", command=self.open_telegram)
        tell.add_separator()
        tell.add_command(label=L("🤖 複製給 Claude（還缺什麼＋檢查報告，位址遮掉）"), command=self.copy_for_claude)
        tell.add_command(label="📂 打開給 Claude 的報告檔（貼上有亂碼時用）", command=self.open_report_file)
        self.btn_tell["menu"] = tell
        self.tell_menu = tell
        try:
            from ..gui.widgets import Tooltip
            Tooltip(self.btn_setup, "第一次用真實儀器要做的：匯入 init 檔、🔓 解鎖真實模式（填安全數值）、✅ 真實儀器驗證、授權、設定檔；按鈕要不要 emoji")
            Tooltip(self.btn_tell, "量完要不要傳 Telegram（一筆、整串排隊、附圖）；把「還缺什麼＋檢查報告」複製給 Claude")
        except (ImportError, tk.TclError):               # 單獨開控制台、沒有主程式的元件：沒有提示而已
            pass
        self.btn_real = self.bar.add(ttk.Button(self.bar, style="Ghost.TButton", text="切換到真實儀器", command=self.switch_real))
        trow = ttk.Frame(self.bar)                            # v2.108.0：溫度文字＋最近 30 筆樣品溫度的小趨勢線
        self.temp_lab = ttk.Label(trow, text="溫度：讀取中…", anchor="w", foreground=LK.c("muted"))    # v0.2.0：Fridge log
        self.temp_lab.pack(side="left")
        self.btn_fridge = ttk.Button(trow, text="選資料夾…", style="Small.TButton", command=self.pick_fridge_log)    # v2.112.0：找不到 Fridge log 時才出現
        self.trend = tk.Canvas(trow, width=120, height=22, highlightthickness=0, bd=0)
        try:                                                  # 底色跟著視窗（預設的灰底在沒有資料時會變成一塊灰色）
            self.trend.configure(bg=ttk.Style(self.root).lookup("TFrame", "background") or self.root.cget("bg"))
        except tk.TclError:
            pass
        self.trend_vals = []                                  # v2.111.0：有資料才放上去（draw_trend）
        self.trow = self.bar.add(trow)                        # 溫度那一段變長變短，按鈕列會自己重排（放不下換行）

        self.tabs = ttk.Notebook(r)
        self.tabs.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=6)
        manual = ttk.Frame(self.tabs)
        manual.columnconfigure(0, weight=3)
        manual.columnconfigure(1, weight=1, minsize=280)
        manual.rowconfigure(0, weight=1)
        self.tabs.add(manual, text="手動控制")
        from . import sweep_ui
        self.sweep = sweep_ui.SweepPanel(self.tabs, self, dim=1)
        self.tabs.add(self.sweep.frame, text="1D 量測（IV、VI、閘極）")
        self.sweep2 = sweep_ui.SweepPanel(self.tabs, self, dim=2)            # v2.92.0：第 3 階段
        self.tabs.add(self.sweep2.frame, text="2D 量測（磁場、閘極）")
        self.panels = {1: self.sweep, 2: self.sweep2}
        left = ttk.Frame(manual, padding=(8, 4, 4, 4))
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=3)
        left.rowconfigure(3, weight=2)
        ttk.Label(left, text="輸出（一律斜坡＋上限）").grid(row=0, column=0, sticky="w")
        self.outs = self._tree(left, 1, ("name", "value", "unit", "max", "rate"),
                               ("名稱", "目前值", "單位", "上限 ±", "速率 /s"), (60, 80, 40, 60, 60))
        ttk.Label(left, text="讀值").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.rds = self._tree(left, 3, ("name", "value", "unit"), ("名稱", "數值", "單位"), (70, 90, 40))
        self.outs.bind("<<TreeviewSelect>>", self._pick_row)

        right = ttk.Frame(manual, padding=(4, 4, 8, 4))
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)
        right.rowconfigure(6, weight=1)
        ttk.Label(right, text="設定輸出").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(right, text="輸出").grid(row=1, column=0, sticky="w")
        self.pick = ttk.Combobox(right, state="readonly", width=10)
        self.pick.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(right, text="目標值").grid(row=2, column=0, sticky="w")
        tfr = ttk.Frame(right)
        tfr.grid(row=2, column=1, sticky="ew", pady=2)
        tfr.columnconfigure(0, weight=1)
        self.target = ttk.Entry(tfr, width=12)
        self.target.grid(row=0, column=0, sticky="ew")
        self.target_unit = ttk.Label(tfr, text="", width=3, foreground=LK.c("muted"))      # v2.99.0：單位跟著選的輸出
        self.target_unit.grid(row=0, column=1, sticky="w", padx=(4, 0))
        cf = ttk.Frame(right)
        cf.grid(row=5, column=0, columnspan=3, sticky="ew")
        self.cur_lab = ttk.Label(cf, text="", foreground=LK.c("muted"))
        self.cur_lab.pack(side="left")
        self.btn_cur = ttk.Button(cf, style="Small.TButton", text="⤓ 帶入現在值", command=self.fill_current)
        self.btn_cur.pack(side="left", padx=(6, 0))
        self.pick.bind("<<ComboboxSelected>>", lambda e: self.apply_status(self.status) if self.status else None, add="+")
        self.target.bind("<FocusIn>", lambda e: e.widget.after_idle(lambda: e.widget.icursor("end")))
        self.target.bind("<Return>", lambda e: self.do_set())
        self.btn_set = ttk.Button(right, style="Accent.TButton", text="設定（斜坡）", command=self.do_set)
        self.btn_set.grid(row=2, column=2, sticky="e", padx=(4, 0))
        self.prog = ttk.Progressbar(right, mode="determinate", maximum=100)
        self.prog.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.btn_abort = ttk.Button(right, style="Ghost.TButton", text="停止這次", command=self.do_abort)
        self.btn_abort.grid(row=3, column=2, sticky="e", padx=(4, 0), pady=(4, 0))
        self.job_lab = ttk.Label(right, text="", anchor="w")
        self.job_lab.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.rng_lab = ttk.Label(right, text="", anchor="w", foreground=LK.c("muted"))          # v0.2.0：目前的 range／gain
        self.rng_lab.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        logf = ttk.Frame(right)
        logf.grid(row=6, column=0, columnspan=3, sticky="nsew")
        logf.columnconfigure(0, weight=1)
        logf.rowconfigure(0, weight=1)
        self.log = tk.Text(logf, height=6, wrap="word", state="disabled", relief="flat", bg=LK.c("field"), fg=LK.c("text"),
                           highlightthickness=1, highlightbackground=LK.c("border"), highlightcolor=LK.c("border"))
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        self.why = ttk.Label(r, text="", anchor="w", justify="left", padding=(8, 2, 8, 6), cursor="hand2")
        self.why.grid(row=3, column=0, columnspan=2, sticky="ew")
        self._why_full, self._why_open = "", False        # v2.99.0：下方的說明平常一行，點一下展開（使用者建議 21）
        self.why.bind("<Button-1>", lambda e: self.toggle_why())
        # v2.91.0：綁在說明文字自己身上（綁在視窗上，視窗裡每個元件改大小都會叫一次，Windows 上連續改大小會慢）
        self.why.bind("<Configure>", self._wrap, add="+")
        self._refresh_mode()

    # ---------------- 狀態列（v2.148.0）----------------
    def _build_strip(self, head):
        """一直看得到的狀態列：模式、現在在做什麼、哪些輸出不是 0、輸出開關——在哪個分頁、表單捲到哪都看得到。
        高度固定、寬度跟著視窗（字變長變短不會把視窗撐大）；放不下的變「…」，滑鼠移上去看完整的。
        這裡只顯示引擎回報的狀態，不另外問儀器。"""
        import tkinter.font as tkfont
        try:
            line_h = int(tkfont.nametofont("TkDefaultFont").metrics("linespace"))
        except tk.TclError:
            line_h = 16
        s = tk.Frame(head, height=line_h + 10, width=120, highlightthickness=1, bd=0)
        s.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        s.pack_propagate(False)
        self.strip = s
        self.mode_lab = tk.Label(s, text="", font=("TkDefaultFont", 9, "bold"), padx=8)
        self.mode_lab.pack(side="left", fill="y")
        self.sw_lab = tk.Label(s, text="", padx=8)
        self.sw_lab.pack(side="right", fill="y")
        self.state_lab = tk.Label(s, text="", anchor="w", padx=8)
        self.state_lab.pack(side="left", fill="both", expand=True)
        self._mode_tip, self._strip_full, self._strip_kind = "", "", None
        try:
            from ..gui.widgets import Tooltip, one_line
            one_line(self.state_lab)
            Tooltip(self.mode_lab, lambda: self._mode_tip)
            Tooltip(self.sw_lab, "儀器輸出的開關（安全停止的最後一步會關掉）。真實儀器關著的時候不能開始量：軟體不替你打開，要自己到面板上開")
            self._one_line = one_line
        except (ImportError, tk.TclError):               # 單獨開控制台、沒有主程式的元件時：照樣顯示（只是沒有「…」）
            self._one_line = None
        self._strip_colors()

    def _strip_colors(self):
        real = self.mode == "real"
        bg = LK.c("real_bg") if real else LK.c("card")
        self.strip.configure(bg=bg, highlightbackground=LK.c("real_line") if real else LK.c("border"))
        self.mode_lab.configure(bg=LK.c("real_line") if real else LK.c("soft"), fg=LK.c("real_ink") if real else LK.c("info"))
        self.sw_lab.configure(bg=bg)
        self.state_lab.configure(bg=bg)

    def _set_mode(self, text, tip):
        self._mode_tip = tip
        if self.mode_lab.cget("text") != text:
            self.mode_lab.configure(text=text)
        self._strip_colors()

    @staticmethod
    def phase_text(st):
        """引擎現在在做的那一小段：「走到起點：BG → 3 V」「量完歸零：I → 0 A」；沒有 → ""。"""
        w = (st.get("job") or {}).get("wait") or {}
        if w.get("T"):                                    # v2.169.0：等你把冷凍機設到要的溫度
            from .sweep import fmt_T, fmt_seconds
            now = w.get("now")
            return (f"等樣品到 {fmt_T(w['T'])}（現在 " + (f"{now:.4g} K" if now is not None else "讀不到") + f"；已經等 {fmt_seconds(max(time.time() - float(w.get('since') or time.time()), 0))}，"
                    f"最多 {fmt_seconds(w.get('most') or 0)}）")
        ph = (st.get("job") or {}).get("phase") or {}
        if not ph.get("why"):
            return ""
        if ph.get("note"):                                # v2.222.0：方波寫現在是哪一段
            return ph["why"]
        if not ph.get("name"):
            return f"{ph['why']}：關輸出"
        unit = ((st.get("outputs") or {}).get(ph["name"]) or {}).get("unit", "")
        return f"{ph['why']}：{ph['name']} → {fmt_si(ph.get('target'), unit)}"

    @staticmethod
    def state_text(st, now=None):
        """狀態列中間那一句（現在在做什麼）。"""
        state, job = st.get("state"), (st.get("job") or {})
        ph = Console.phase_text(st)
        if state == "stopping":
            left = float(job.get("seconds") or 0) - ((now or time.time()) - float(job.get("t0") or (now or time.time())))
            eta = f"（還要約 {max(1, math.ceil(left))} 秒）" if left > 0.5 else ""
            return (ph or "安全停止中") + eta
        if state == "error":
            return "✗ 出錯了：" + str(st.get("error") or "").split("\n")[0] + "　→ 看過之後按「安全停止」回到待命"
        if state == "ramping":
            unit = ((st.get("outputs") or {}).get(job.get("name")) or {}).get("unit", "")
            return f"斜坡中：{job.get('name')} → {fmt_si(job.get('target'), unit)}"
        if state == "measuring":
            if job.get("steps"):
                count = f"量測中：第 {job.get('done', 0)} / {job['steps']} 點"
                return f"{ph}（{count[4:]}）" if ph else count
            return ph or "量測中"
        if state == "idle":
            return "待命（沒有在動）"
        return str(state or "")

    @staticmethod
    def outs_text(st):
        """哪些輸出不是 0：「TG 2 V、BG 8 V（其他是 0）」；都是 0 →「輸出都是 0」；讀不到的寫「？」。"""
        outs = st.get("outputs") or {}
        if not outs:
            return ""
        live = [f"{n} {fmt_si(d.get('value'), d.get('unit', '')) if d.get('value') is not None else '？'}"
                for n, d in outs.items() if d.get("value") is None or abs(float(d["value"])) > 0]
        if not live:
            return "輸出都是 0"
        return "、".join(live) + ("（其他是 0）" if len(live) < len(outs) else "")

    def _strip_say(self, text, kind=None):
        """狀態列中間換一句話。kind：idle／busy／stop／error（決定字的顏色）。"""
        if text != self._strip_full:
            self._strip_full = text
            if self._one_line is not None:
                self._one_line(self.state_lab, text)
            else:
                self.state_lab.configure(text=text)
        if kind != self._strip_kind:
            self._strip_kind = kind
            self.state_lab.configure(fg={"busy": LK.c("info"), "stop": LK.c("warn"), "error": LK.c("error")}.get(kind, LK.c("text")))

    def show_strip(self, st):
        state = st.get("state")
        kind = {"idle": "idle", "error": "error", "stopping": "stop"}.get(state, "busy")
        outs = self.outs_text(st)
        self._strip_say(self.state_text(st) + ("　｜　" + outs if outs else ""), kind)
        on = st.get("output_on")
        sw = {True: "輸出：開", False: "輸出：關"}.get(on, "")
        if self.sw_lab.cget("text") != sw:
            self.sw_lab.configure(text=sw, fg=LK.c("ok") if on else LK.c("muted"))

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
        w = max((e.width if e is not None else self.root.winfo_width()) - 20, 200)
        if abs(w - getattr(self, "_wrap_w", 0)) < 8:                 # 差一點點不重排（拖曳視窗時少很多次重排）
            return
        self._wrap_w = w
        self.why.configure(wraplength=w)
        jw = max(self.btn_set.winfo_width() * 2, 150)
        if jw != getattr(self, "_job_w", None):
            self._job_w = jw
            self.job_lab.configure(wraplength=jw)

    def set_why(self, text):
        self._why_full = str(text or "")
        lines = self._why_full.split("\n")
        if self._why_open or len(lines) <= 1:
            shown = self._why_full + ("　▴ 收起" if len(lines) > 1 else "")
        else:
            shown = f"{lines[0].rstrip('：:')}　▸ 展開（{len(lines) - 1} 項）"
        if self.why.cget("text") != shown:
            self.why.configure(text=shown)

    def toggle_why(self):
        self._why_open = not self._why_open
        self.set_why(self._why_full)
        return self._why_open

    def _refresh_mode(self):
        auth_ok, auth_msg = A.state()
        try:
            cfg = C.load()
            probs = C.real_mode_problems(cfg, auth_ok)
        except (C.ConfigError, ValueError, OSError) as e:
            probs = [f"設定檔讀不了：{e}"]
        self.real_ready = not probs
        if self.mode == "sim":
            self._set_mode("模擬（不碰儀器）", "模擬模式：不碰儀器，可以放心試。" + auth_msg)
            self.btn_real.state(["!disabled"] if self.real_ready else ["disabled"])
            if probs:
                more = f"\n・……還有 {len(probs) - 3} 項" if len(probs) > 3 else ""
                self.set_why("真實儀器模式還不能用（按「📋 還缺什麼」看每一項要去哪裡找）：\n・"
                             + "\n・".join(probs[:3]) + more)
            else:
                self.set_why("真實儀器模式可以用了：按「切換到真實儀器」。")
        else:
            self._set_mode("真實儀器", "正在控制真實儀器。" + auth_msg)
            self.btn_real.state(["disabled"])
            self.set_why("正在控制真實儀器：每個輸出都走斜坡和上限；有疑慮就按「安全停止」。")

    # ---------------- 狀態更新（背景問、主執行緒畫）----------------
    def _poll_loop(self):
        since, key = 0, None
        while not self._stop.is_set():
            cl = self.client
            if cl:
                try:
                    st = cl.call("status")
                    self.q.put(("status", st))
                    n = ((st or {}).get("status") or {}).get("data_n") or 0
                    if n < since:                                   # 新的一次量測：從頭拿
                        since = 0
                    if n > since:                                   # v2.89.0：即時曲線，只拿新的點
                        d = (cl.call("data", since=since) or {}).get("data") or {}
                        k = (d.get("db"), d.get("name"), d.get("run_id"), d.get("template"))
                        if k != key and since:
                            d = (cl.call("data", since=0) or {}).get("data") or {}
                            k = (d.get("db"), d.get("name"), d.get("run_id"), d.get("template"))
                        key = k
                        self.q.put(("data", d))
                        since = d.get("n", since)
                except (OSError, ValueError, CL.NoEngine) as e:
                    self.q.put(("lost", str(e)))
            self._wake.wait(POLL_S)
            self._wake.clear()

    def poke(self):
        """馬上更新一次狀態（送完指令後）。"""
        self._wake.set()

    def _temp_loop(self):
        """背景讀 Fridge log（Synology 隨選同步可能要等幾秒，不能在主執行緒讀）。"""
        while not self._stop.is_set():
            try:
                try:
                    cfg = C.load()
                except (C.ConfigError, ValueError, OSError):
                    cfg = {}
                root_ = FL.find_dir(cfg)
                self.q.put(("temp", FL.summary(root_)))
                self.q.put(("trend", [v for _t, v in FL.recent(root_, 30)]))
                if self.mode == "real":                          # v2.89.0：notebook kernel（開始量測前提醒用）
                    self.kernels(refresh=True)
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
                    self._fridge_btn("找不到 Fridge log" in item[1])
                elif item[0] == "trend":
                    self.draw_trend(item[1])
                elif item[0] == "data":
                    for p_ in self.panels.values():
                        p_.add_data(item[1])
                elif item[0] == "plan":
                    seq, ok, payload, dim = item[1]
                    self.panels[dim].show_plan(seq, ok, payload)
                elif item[0] == "sent":
                    self._sent(*item[1])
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

    def _fridge_btn(self, show):
        try:
            if show and not self.btn_fridge.winfo_manager():
                self.btn_fridge.pack(side="right", padx=(6, 0))
            elif not show and self.btn_fridge.winfo_manager():
                self.btn_fridge.pack_forget()
        except tk.TclError:
            pass

    def pick_fridge_log(self, folder=None):
        """選 BlueFors 溫度紀錄的資料夾（裡面是 26-12-22 這種每天一個資料夾）。只存這個位置，其他設定不動。"""
        if folder is None:
            folder = filedialog.askdirectory(parent=self.root, title="選 Fridge log 資料夾（裡面每天一個資料夾，例如 26-12-22）")
        if not folder:
            return False
        try:
            C.set_fridge_log(folder)
        except (C.ConfigError, ValueError, OSError) as e:
            self.say(f"✗ 存不了 Fridge log 的位置：{e}")
            return False
        self.temp_lab.configure(text="溫度：讀取中…")
        self._fridge_btn(False)
        self.say(f"Fridge log 資料夾：{folder}（半分鐘內會讀到溫度）")
        return True

    @staticmethod
    def trend_points(vals, w=120, h=22, pad=3):
        """小趨勢線的座標 [x0, y0, x1, y1, …]：最小～最大撐滿高度；全部一樣 → 一條水平線；少於 2 筆 → []。"""
        vals = [float(v) for v in vals if v is not None and v == v]
        if len(vals) < 2:
            return []
        lo, hi = min(vals), max(vals)
        span = (hi - lo) or 1.0
        n = len(vals)
        out = []
        for i, v in enumerate(vals):
            out += [pad + (w - 2 * pad) * i / (n - 1),
                    (h / 2.0) if hi == lo else (h - pad - (h - 2 * pad) * (v - lo) / span)]
        return out

    def draw_trend(self, vals):
        """樣品溫度（Fridge log）最近 30 筆的小趨勢線：看得出還在降、還是已經平了。沒有紀錄就空白。"""
        self.trend_vals = list(vals or [])
        try:
            c = self.trend
            c.delete("all")
            pts = self.trend_points(self.trend_vals, int(c.cget("width")), int(c.cget("height")))
            if pts and not c.winfo_manager():
                c.pack(side="right", padx=(6, 0))
            elif not pts and c.winfo_manager():
                c.pack_forget()
            if pts:
                col = LK.c("accent")
                c.create_line(*pts, fill=col, width=1.5)
                c.create_oval(pts[-2] - 2, pts[-1] - 2, pts[-2] + 2, pts[-1] + 2, fill=col, outline="")
        except tk.TclError:
            pass

    @staticmethod
    def stop_steps(lines):
        """最近一次安全停止做到哪：[(True / False, 文字)…]（從引擎的紀錄讀；只顯示，不影響收尾本身）。沒有 → []。"""
        start = None
        for i, ln in enumerate(lines or []):
            if "安全停止：開始" in ln:
                start = i
        if start is None:
            return []
        out = []
        for ln in lines[start + 1:]:
            if "安全停止：" not in ln:
                continue
            txt = ln.split("安全停止：", 1)[1].strip()
            if txt.startswith(("完成", "有項目沒完成")):
                break
            out.append(("✗" not in ln, txt))
        return out

    def apply_status(self, st):
        self.status = st
        self.show_strip(st)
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
            want_h = max(3, min(len(rows), 10))          # v2.99.0：表格照列數長高（以前固定 4 列，第 5 個輸出被切掉）
            if int(tree.cget("height")) != want_h:
                tree.configure(height=want_h)
            for name, d in rows.items():
                u = d.get("unit", "")
                vals = ((name, fmt_si(d["value"], u), u, fmt_si(d.get("max_abs"), u), fmt_si(d.get("rate"), u, "/s"))
                        if key == "o" else (name, fmt_si(d["value"], u), u))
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
            if not self.prog.winfo_manager():
                self.prog.grid()
            self.prog["value"] = 100.0 * job.get("done", 0) / max(job["steps"], 1)
            left = max(0.0, job.get("seconds", 0) * (1 - job.get("done", 0) / max(job["steps"], 1)))
            eta = f"（還要約 {max(1, math.ceil(left))} 秒）"
            if job.get("kind") == "sweep":               # 量測：和狀態列寫一樣的話（以前是「量測 IV（…）→ 1e-06」，看不懂）
                self.job_lab.configure(text=self.state_text(st) + eta)
            else:
                unit = ((st.get("outputs") or {}).get(job.get("name")) or {}).get("unit", "")
                self.job_lab.configure(text=f"{job['name']} → {fmt_si(job['target'], unit)}{eta}")
        else:
            self.prog["value"] = 0
            if self.prog.winfo_manager():                # v2.99.0：沒在動的時候不顯示灰色的一整條（看起來像壞掉），寫「待命」
                self.prog.grid_remove()
            steps = self.stop_steps(st.get("log")) if st["state"] == "stopping" else []     # v2.108.0：做到哪一步
            stop_txt = "安全停止中…" + ("　" + "　".join(("✓ " if ok else "✗ ") + t for ok, t in steps) + "　（繼續中）"
                                      if steps else "")
            self.job_lab.configure(text={"stopping": stop_txt, "error": "✗ " + st.get("error", "")}.get(
                st["state"], "● 待命（沒有在動）" if st["state"] == "idle" else ""))
        cur = (st["outputs"].get(self.pick.get()) or {}) if self.pick.get() else {}
        ut = cur.get("unit", "")                         # v2.99.0：目標值旁邊寫單位、現在值
        if self.target_unit.cget("text") != ut:
            self.target_unit.configure(text=ut)
        ct = ("現在 " + fmt_si(cur.get("value"), ut)) if cur else ""
        if self.cur_lab.cget("text") != ct:
            self.cur_lab.configure(text=ct)
        busy = st["state"] in ("ramping", "measuring", "stopping")
        self.btn_set.state(["disabled"] if busy else ["!disabled"])
        self.btn_abort.state(["!disabled"] if st["state"] in ("ramping", "measuring") else ["disabled"])
        for p_ in self.panels.values():
            p_.apply_status(st)
        lines = st.get("log") or []
        if lines != getattr(self, "_log_lines", None):
            self._log_lines = lines
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", "\n".join(lines))
            self.log.see("end")
            self.log.configure(state="disabled")

    def fill_current(self):
        """⤓ 帶入現在值：目標值填成選的輸出現在的值（從這裡微調，不用自己打）。"""
        d = ((self.status or {}).get("outputs") or {}).get(self.pick.get()) or {}
        if d.get("value") is None:
            self.say("先選輸出（現在值讀不到）")
            return None
        txt = f"{float(d['value']):.6g}"
        self.target.delete(0, "end")
        self.target.insert(0, txt)
        self.target.icursor("end")
        return txt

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
            r = self.client.call(cmd, **kw)
            if cmd not in ("status", "data", "plan", "queue_get"):
                self.poke()
            return r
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

    def _send_now(self, cmd):
        """安全停止、停止這次：在背景送出去（v2.148.0）。引擎忙、連線慢都不會讓視窗卡住；有沒有送到回到主執行緒再寫（_sent）。
        以前在主執行緒等引擎回答：引擎要先把電流降完才回，視窗最多卡 5 秒，還會寫「連不到量測引擎」。"""
        cl = self.client
        if not cl:
            self.say("✗ 量測引擎沒有開")
            return None

        def work():
            try:
                r = cl.call(cmd)
            except (OSError, ValueError, CL.NoEngine) as e:
                r = {"ok": False, "error": f"連不到量測引擎：{e}"}
            self.q.put(("sent", (cmd, r)))
            self._wake.set()
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t

    def _sent(self, cmd, r):
        what = "安全停止" if cmd == "safe_stop" else "停止這次"
        if (r or {}).get("ok"):                           # 送到了：做到哪一步看狀態列和下面的紀錄（引擎自己會寫）
            return True
        self.say(f"✗ {what}沒有送到量測引擎（{(r or {}).get('error') or '沒有回應'}）"
                 + ("——請直接到儀器上把輸出降下來" if cmd == "safe_stop" else ""))
        self._strip_say(f"✗ {what}沒有送到量測引擎", "error")
        return False

    def do_abort(self):
        self._strip_say("停止這次：已送出…", "stop")
        return self._send_now("abort")

    def do_safe_stop(self):
        self.say("安全停止：已送出")
        self._strip_say("安全停止：已送出…", "stop")
        return self._send_now("safe_stop")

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

    def L(self, text):
        return plain(text) if self.plain else text

    def set_notify(self, key, on):
        from . import notify as NT
        NT.set_pref(key, on)
        self.say({"each": "量完一筆", "queue": "整串排隊量完", "photo": "附圖", "temp": "輪到下一個溫度"}[key] + ("：會傳 Telegram" if on else "：不傳")
                 if key != "photo" else ("Telegram 通知附上最後一張圖" if on else "Telegram 通知不附圖"))

    def open_telegram(self):
        if self.on_telegram:
            return self.on_telegram()
        self.say("Telegram 的 bot、聊天室在分析頁設定：▾ 工具 →「📨 Telegram 通知…」（和量測共用）")
        return None

    def set_plain(self, on):
        self.plain = bool(on)
        save_ui_prefs(plain_labels=self.plain)
        self.say("按鈕" + ("不用 emoji" if on else "照舊用 emoji") + "：下次打開控制台生效")
        return self.plain

    def measure_drag_speed(self, n=30, ask=True):
        """⏱ 拖曳視窗的速度：同樣的按鈕列，有 emoji 和沒有 emoji 各量一次。差很多就建議改成沒有 emoji。"""
        texts = ["📋 還缺什麼", "range／gain…", "📓 量過的 notebook", "⚙ 設定與解鎖", "🔔 通知與回報", "切換到真實儀器",
                 "🔬 量測控制台", "📈 在分析頁打開"]
        emo = bench_drag(self.root, texts, n)
        pla = bench_drag(self.root, [plain(t) for t in texts], n)
        self.say(f"⏱ 拖曳視窗：有 emoji 每次 {emo:.1f} ms、沒有 emoji 每次 {pla:.1f} ms")
        better = emo > pla * 1.25 and emo - pla > 3
        if better and not self.plain and ask and self.ask(
                "按鈕改成不用 emoji？", f"這台電腦上，按鈕有 emoji 時拖曳視窗每次 {emo:.1f} ms，沒有 emoji {pla:.1f} ms。\n\n"
                                    "要把控制台的按鈕改成不用 emoji 嗎？（下次打開控制台生效，「⚙ 設定與解鎖」可以改回來）"):
            self._plain_var.set(True)
            self.set_plain(True)
        return {"emoji_ms": emo, "plain_ms": pla, "suggest_plain": better}

    def open_verify(self):
        """✅ 真實儀器驗證清單（v2.92.0）：先接 1 kΩ 假負載、和 notebook 對照，一項一項打勾。"""
        from . import verify_ui
        w = getattr(self, "verify_win", None)
        try:
            if w is not None and w.win.winfo_exists():
                w.win.lift()
                return w
        except tk.TclError:
            pass
        self.verify_win = verify_ui.VerifyWindow(self.root, console=self)
        return self.verify_win

    def open_unlock(self):
        """🔓 真實模式解鎖精靈（v2.89.0）：照「還缺什麼」一步一步填輸出接法、安全數值，最後確認。"""
        from . import unlock_ui
        w = getattr(self, "unlock_win", None)
        try:
            if w is not None and w.win.winfo_exists():
                w.win.lift()
                return w
        except tk.TclError:
            pass
        rep = getattr(self.needs_win, "rep", None) if self.needs_win else None
        self.unlock_win = unlock_ui.UnlockWizard(self.root, on_done=lambda saved: (
            self.say("✓ 安全數值確認好了") if saved else None, self._refresh_mode()), rep=rep)
        return self.unlock_win

    def show_last_record(self):
        """v2.95.0：在控制台直接看最近一份驗證紀錄（不用開資料夾）。回傳那個小視窗（沒有紀錄 → None）。"""
        from . import verify as V
        rec = V.latest_record()
        if not rec:
            self.say("還沒有驗證紀錄：「⚙ 設定與解鎖」→「✅ 真實儀器驗證…」全部打勾時會自動存一份（也可以按「📄 存一份紀錄」）")
            return None
        old = getattr(self, "_rec_win", None)
        try:
            if old is not None and old.winfo_exists():
                old.destroy()
        except tk.TclError:
            pass
        w = self._rec_win = tk.Toplevel(self.root)
        w.title(f"📄 驗證紀錄 {rec.get('date', '')}（{rec.get('done', 0)}/{rec.get('total', 0)}）")
        w.geometry("640x520")
        w.minsize(420, 300)
        w.columnconfigure(0, weight=1)
        w.rowconfigure(0, weight=1)
        t = tk.Text(w, wrap="word", font=("TkFixedFont", 10), padx=8, pady=6)
        t.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(w, orient="vertical", command=t.yview)
        sb.grid(row=0, column=1, sticky="ns")
        t.configure(yscrollcommand=sb.set)
        t.insert("1.0", V.record_text(rec))
        t.configure(state="disabled")
        bar = ttk.Frame(w, padding=(8, 6))
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(V.record_text(rec))
            self.say("驗證紀錄已複製")
        ttk.Button(bar, style="Small.TButton", text="複製", command=copy).pack(side="left")
        ttk.Button(bar, style="Ghost.TButton", text="📂 打開資料夾", command=lambda: self._open_path(V.record_dir())).pack(side="left", padx=(6, 0))
        ttk.Button(bar, style="Ghost.TButton", text="關閉", command=w.destroy).pack(side="right")
        w._text = t
        return w

    def _open_path(self, d):
        import os
        import subprocess
        import sys
        if os.environ.get("LTM_NO_OPEN"):
            return d
        try:
            if sys.platform.startswith("win"):
                os.startfile(d)                                  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", d])
            else:
                subprocess.Popen(["xdg-open", d])
        except OSError as e:
            self.say(f"✗ 打不開：{e}")
        return d

    def report_for_claude(self):
        """🤖 複製給 Claude：還缺什麼＋上一次量測電腦檢查的報告（位址都遮掉）。"""
        from . import envcheck as E
        from . import needs as N
        from . import paths as P
        try:
            cfg = C.load()
        except (C.ConfigError, ValueError, OSError):
            cfg = {}
        rep = getattr(self.needs_win, "rep", None) if self.needs_win else None
        body = [f"（LowTempAnalysis v{version()} 的量測控制台：{'模擬模式' if self.mode == 'sim' else '真實儀器'}；位址已遮掉）",
                N.to_text(N.items(cfg, A.is_authorized(), rep))]
        if rep:
            body.append(E.to_text(rep))
        else:
            try:
                with open(P.path(E.LAST_REPORT), encoding="utf-8") as f:
                    body.append(f.read())
            except OSError:
                body.append("（還沒掃描過這台電腦：按「📋 還缺什麼 → 🔍 掃描這台電腦」，或執行 python -m lta measure check）")
        from . import verify as V                          # v2.95.0：最近一份真實儀器驗證紀錄
        rec = V.latest_record()
        body.append("【最近一份真實儀器驗證紀錄】\n" + (V.record_text(rec) if rec else "（還沒有：✅ 真實儀器驗證清單全部打勾時會自動存）"))
        return E.redact("\n\n".join(body))

    def copy_for_claude(self):
        txt = self.report_for_claude()
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        try:                                       # v2.102.0：同時存成文字檔（貼上萬一有亂碼，可以直接把檔案拖進對話）
            with open(self.report_path(), "w", encoding="utf-8") as f:
                f.write(txt)
        except OSError:
            pass
        self.say("已複製給 Claude（還缺什麼＋量測電腦檢查＋最近一份驗證紀錄，位址已遮掉）：直接貼到對話；"
                 "貼上有亂碼 →「🔔 通知與回報」→「📂 打開給 Claude 的報告檔」")
        return txt

    @staticmethod
    def report_path():
        from . import paths as P
        return P.path("給Claude的報告.txt")

    def open_report_file(self):
        """📂 打開給 Claude 的報告檔所在的資料夾（還沒複製過就先產生一份）。"""
        import os
        p = self.report_path()
        if not os.path.exists(p):
            self.copy_for_claude()
        self._open_path(os.path.dirname(p))
        return p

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

    # ---------------- v2.89.0：notebook 同時連儀器的提醒、在分析頁打開 ----------------
    def kernels(self, refresh=False):
        """正在跑的 notebook kernel（背景每 30 秒更新一次；refresh=True 現在查，最多幾秒）。"""
        from . import procs
        if refresh or getattr(self, "_kernels", None) is None:
            self._kernels = procs.notebook_kernels()
        return self._kernels

    def before_real_action(self, what):
        """真實儀器的動作（切過去、開始量測）之前：有 notebook kernel 在跑就先問。模擬模式不問。"""
        if self.mode != "real" and what != "切換到真實儀器":
            return True
        from . import procs
        msg = procs.warning(self.kernels(refresh=(what == "切換到真實儀器")))
        if not msg:
            return True
        return self.ask(f"{what}：notebook 還開著", msg + f"\n\n確定要{what}嗎？")

    def open_in_analysis(self, db, run_id):
        """量完的 run 在分析頁打開：在 LowTempAnalysis 裡就直接切過去；單獨開的控制台另外開一個分析視窗。"""
        runs = [int(r) for r in (run_id if isinstance(run_id, (list, tuple)) else [run_id])]
        if self.on_open:
            self.on_open(db, runs if len(runs) > 1 else runs[0])
            return True
        run_id = runs[-1]                                # 命令列一次只開一筆
        import subprocess
        import sys
        from . import ROOT
        try:
            subprocess.Popen([sys.executable, "-m", "lta", "app", "--db", db, "--run", str(run_id)], cwd=ROOT)
            self.say(f"在分析頁打開 run {run_id}")
            return True
        except OSError as e:
            self.say(f"✗ 打不開分析頁：{e}")
            return False

    def switch_real(self):
        self._refresh_mode()
        if not self.real_ready:
            return
        if not self.ask("切換到真實儀器", "會關掉模擬引擎、連線真實儀器。確定嗎？"):
            return
        if not self.before_real_action("切換到真實儀器"):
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
        self._wake.set()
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
