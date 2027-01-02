"""低溫量測分析介面（Tkinter）。

    python -m lta gui [db 路徑]

版面：
  頂部       資料庫選擇、重新整理、自動更新
  左欄       1D / 2D 切換 → 功能卡片清單（依分組）
  中欄       run 清單（篩選、多選、排序）→ 參數 → 繪圖 / 存圖 / 匯出
  右欄       圖（工具列、滑鼠讀值、點擊切線）→ 文字結果
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import csv
import os
import queue
import re
import sqlite3
import threading
import time
import traceback

import numpy as np

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from matplotlib.figure import Figure
from matplotlib import colormaps
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

from ..core.db import QDB, compute_ranges, is_empty
from ..core.cache import RunCache
from ..core import figtext as FT
from ..core import sysinfo
from ..core.common import fmt_T, safe_name, ensure_dir
from ..core import measurement as M
from ..core import pipeline as PL
from ..core import logorder as LOGO
from ..core import snapshot as SNP
from ..core.measurement import MODES, CONDITIONS
from ..core.registry import load_analyses, Book, Item, Drag, P, group_params
from ..batch.runner import load_settings, TOOL_ROOT
from ..catalog import find_dbs, db_mtime
from .hover import Hover
from .app_output import OutputMixin
from .app_measure import MeasureMixin
from .app_raw import RawMixin
from .app_runs import RunsMixin
from .app_cond import CondMixin
from .app_db import DbMixin, CATS             # v2.118.0：「資料庫」那一區搬到 app_db.py
from . import theme as T
from . import style as ST
from . import channels_ui
from . import icons as IC
from . import condchips, crumb
from . import skeleton as SKEL
from . import keysel, kinkmark, nudge, pairbar, pickbar, postproc, shift_ui, skin, workbar
from .colors import legible, parse_color, mix, rgb_text
import json
import math
import subprocess
import sys


def flat_toolbar(tb):
    """🏠←→✥🔍 平的按鈕（滑鼠移上去才有框）：matplotlib 3.6 起預設就是這樣；量測電腦的 3.5 是凸起的粗框，
    和軟體其他按鈕不搭、看起來像跑版。回傳改了幾個。"""
    n = 0
    for w in list(getattr(tb, "winfo_children", lambda: [])()):
        try:
            cls = w.winfo_class()
            if cls == "Button":
                w.configure(relief="flat", overrelief="groove", borderwidth=1, highlightthickness=0)
            elif cls == "Checkbutton":
                w.configure(relief="flat", offrelief="flat", overrelief="groove", borderwidth=1, highlightthickness=0)
            else:
                continue
            n += 1
        except (tk.TclError, AttributeError):
            continue
    return n


TOOL_GLYPHS = {"Home": "⌂", "Back": "←", "Forward": "→", "Pan": "✥", "Zoom": "⌕"}
TOOL_ICONS = {"Home": "home", "Back": "back", "Forward": "forward", "Pan": "pan", "Zoom": "search"}


def glyph_toolbar(tb):
    """v2.83.0（使用者 18:40：工具列還是 matplotlib 黑色的大圖示，和淡色介面不搭）：🏠 ← → ✥ 🔍 換成和介面一樣的淡色線條字形、
    同樣大小；選中的平移 / 放大用介面的強調色。回傳換了幾個。"""
    n = 0
    bs = getattr(tb, "_buttons", None)
    if not isinstance(bs, dict):
        return 0
    for name, w in bs.items():
        g = TOOL_GLYPHS.get(name)
        if not g:
            continue
        try:
            # width / height 原本是圖示的「18p」（像素）：拿掉圖示要同時換成文字的字數 / 行數，不然 Tk 不肯
            w.configure(image="", text=g, font=T.font(12), fg=T.MUTED, bg=T.CARD, activebackground=T.HOVER,
                        activeforeground=T.TEXT, width=2, height=1, padx=0, pady=0)
            if w.winfo_class() == "Checkbutton":
                w.configure(selectcolor=T.ACCENTS["1D"]["soft"], indicatoron=False)
            w._lta_glyph = g
            img = IC.image(w, TOOL_ICONS[name], 17, T.MUTED) if IC.on() else None      # v2.180.0：和其他按鈕同一套自己畫的圖示（以前是字型的符號，粗細大小都不一樣）
            if img is not None:
                w._lta_img = img
                w.configure(image=img, text="", width=T.px(26), height=T.px(24))
            if hasattr(w, "_image_file"):                # 換 DPI 時 matplotlib 不會再把圖示換回來
                try:
                    del w._image_file
                except AttributeError:
                    pass
            n += 1
        except (tk.TclError, AttributeError):
            continue
    return n


def physics_of(key):
    """「加畫」選項的物理意義，接在提示後面（lta/physics.py 的 AUX，v2.224.0）；沒有 → ""。"""
    from .. import physics as PHY
    return PHY.aux(key)


class FitToolbar(NavigationToolbar2Tk):
    """Home 鍵：回到剛畫好時的範圍，並讓圖剛好填滿視窗。
    只留 🏠 ← → ✥ 🔍：存圖用軟體自己的「💾 存圖 / Ctrl+S」，邊界由自動排版處理（工具列窄一點，窄螢幕放得進一行）。"""
    toolitems = tuple(t for t in getattr(NavigationToolbar2Tk, "toolitems", ())
                      if t[0] in ("Home", "Back", "Forward", "Pan", "Zoom"))

    def __init__(self, canvas, window, on_home, **kw):
        self._on_home = on_home
        super().__init__(canvas, window, **kw)
        flat_toolbar(self)                        # 每個工具列（主畫面、另開的視窗）都一樣平
        glyph_toolbar(self)                       # v2.83.0：淡色線條字形，不用 matplotlib 的黑色圖示

    def set_history_buttons(self):
        """上一步、下一步不能按的時候：圖示變淡（Tk 停用有圖的按鈕會蓋一層網點，很醜）。"""
        super().set_history_buttons()
        for name in ("Back", "Forward"):
            w = (getattr(self, "_buttons", None) or {}).get(name)
            if w is None or not getattr(w, "_lta_img", None):
                continue
            can = str(w.cget("state")) != "disabled"
            img = IC.image(w, TOOL_ICONS[name], 17, T.MUTED if can else T.BORDER)
            w._lta_img = img
            w.configure(state="normal", image=img, cursor="hand2" if can else "arrow")

    def home(self, *args):
        self._on_home()
from .widgets import card, section_title, Chip, ChipBar, ChoiceBar, ScrollFrame, Segmented, FeatureList, Paned, Tooltip, Flow, notes_dialog, RowTip, scroll_dialog, one_line, round_box, text_width, Pill, WrapCheck, req_size, pack_row, conf_new, paint_now
from ..core import beside as BESIDE
from ..core import bgdraw as BG
from ..core import tmpfiles as TMP


def ctrl_zoom(canvas, toolbar, event, delta=None):
    """Ctrl + 滾輪：以滑鼠指的位置為中心放大 / 縮小滑鼠底下那張子圖（曲線、色圖、log 軸都可以）。
    工具列的 🏠 回到原本的範圍。"""
    d = delta if delta is not None else getattr(event, "delta", 0)
    if not d:
        return "break"
    fig = canvas.figure
    try:
        w = canvas.get_tk_widget()
        # Windows 的滾輪事件座標是相對螢幕的，一律用 x_root / y_root 換算成圖上的像素
        px = w.canvasx(event.x_root - w.winfo_rootx())
        py = fig.bbox.height - w.canvasy(event.y_root - w.winfo_rooty())
        x, y = float(px), float(py)
    except Exception:
        return "break"
    cbars = ST.colorbar_axes(fig)
    target = None
    for ax in fig.axes:
        if ax in cbars or not (ax.axison or getattr(ax, "name", "") == "3d") or not ax.get_navigate() \
                or not ax.get_visible():
            continue
        if ax.bbox.contains(x, y):
            target = ax
    if target is None:
        return "break"
    f = 0.8 if d > 0 else 1.25
    if getattr(target, "name", "") == "3d":                    # 3D 圖：範圍縮小，立方體、軸名稱、刻度留在原地（v2.169.0，waterfall3d.Zoom3D）
        z = getattr(target, "_lta_zoom3d", None)
        if z is not None and z.zoom(f, x, y):
            canvas.draw_idle()
        return "break"
    try:
        if toolbar is not None:
            toolbar.push_current()
    except Exception:
        _swallowed()
    xd, yd = target.transData.inverted().transform((x, y))
    for axis, c, get, setl in ((target.xaxis, xd, target.get_xlim, target.set_xlim),
                               (target.yaxis, yd, target.get_ylim, target.set_ylim)):
        tr = axis.get_transform()
        lo, hi = tr.transform(get())
        tc = tr.transform([c])[0]
        nlo, nhi = tc + (lo - tc) * f, tc + (hi - tc) * f
        setl(*tr.inverted().transform([nlo, nhi]))
    canvas.draw_idle()
    return "break"


def install_ctrl_zoom(canvas, toolbar_getter):
    """讓這張圖支援 Ctrl + 滾輪縮放。圖本身和它所在的視窗都綁定（Windows 的滾輪事件有時候送到有焦點的元件，
    所以在視窗層再檢查一次滑鼠是不是在圖上）。"""
    w = canvas.get_tk_widget()

    def on_widget(e, delta=None):
        return ctrl_zoom(canvas, toolbar_getter(), e, delta)

    def on_window(e, delta=None):
        try:
            under = w.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return None
        if under is not w:
            return None
        return ctrl_zoom(canvas, toolbar_getter(), e, delta)
    w.bind("<Control-MouseWheel>", on_widget)
    w.bind("<Control-Button-4>", lambda e: on_widget(e, 120))
    w.bind("<Control-Button-5>", lambda e: on_widget(e, -120))
    try:
        top = w.winfo_toplevel()
        top.bind("<Control-MouseWheel>", on_window, add="+")
        top.bind("<Control-Button-4>", lambda e: on_window(e, 120), add="+")
        top.bind("<Control-Button-5>", lambda e: on_window(e, -120), add="+")
    except Exception:
        _swallowed()


class SmoothCanvas(FigureCanvasTkAgg):
    """拉動視窗、分隔線時，等停下來 0.15 秒才重畫圖（不會每移動一點就整張重畫而卡頓）。"""
    _resize_job = None

    def resize(self, event):
        w = self.get_tk_widget()
        if self._resize_job is not None:
            try:
                w.after_cancel(self._resize_job)
            except Exception:
                _swallowed()
        self._resize_job = w.after(150, lambda e=event: self._do_resize(e))

    _drawn = None                                    # 上次畫的時候圖多大（像素）

    def draw(self):
        super().draw()
        self._drawn = tuple(self.figure.bbox.size)

    def _do_resize(self, event):
        self._resize_job = None
        if self._drawn is not None and abs(self._drawn[0] - event.width) < 1 and abs(self._drawn[1] - event.height) < 1 and tuple(self.figure.bbox.size) == self._drawn:
            return                                   # 已經照這個大小畫好了（_draw_now 畫之前先對齊過）：「換大小」的事件晚一點才到，不用整張再畫一次（v2.172.0）
        try:
            FigureCanvasTkAgg.resize(self, event)
        except Exception:
            _swallowed()

LEGENDS = ["自動 (run)", "溫度 (run)", "溫度", "磁場 (run)", "日期 (run)", "run", "實驗描述"]      # 自動：只寫和別筆不同的條件＋ run（相同的寫在標題）
CMAP_CHOICES = ["自動", "turbo", "viridis", "plasma", "coolwarm", "tab10", "tab20", "jet"]
SORTS = ["溫度", "磁場", "run"]
STACK_DIRS = ["由低溫往上", "由高溫往上"]
ASSETS = os.path.join(TOOL_ROOT, "assets")


class _Cancelled(Exception):
    """背景計算已經過時（參數又改了），停止。"""



# v2.68.0：步驟列什麼時候打 ✓（干涉圖案：① 有描到邊、② 看過每一筆、③ 算出 ΔB、④ 疊過圖）
STEP_DONE_TIP = {"①": "描到邊界（至少一邊有 Ic）", "②": "在這一步看過每一筆（選好幾筆時是選的每一筆）",
                 "③": "算出週期 ΔB", "④": "兩筆以上疊在一起"}


def _skip_layout(renderer=None):
    """matplotlib 3.5：排好了，下次重畫不要再排一次（App._freeze_layout 換上去、_relayout_next 拿掉）。"""


def _as_drawn(fn):
    """量圖上的字有多寬、放不放得下的函式：圖上的字用英文時，要照畫出來的英文量（figtext 只在畫的那一瞬間換字；v2.191.1）。"""
    from functools import wraps

    @wraps(fn)
    def go(self, *a, **k):
        with FT.swapped(self.fig, getattr(self.fig, "_lta_lang", "zh")):
            return fn(self, *a, **k)
    return go


class App(RunsMixin, CondMixin, DbMixin, RawMixin, OutputMixin, MeasureMixin):
    UPDATE_INTERVAL_MS = 30 * 60 * 1000      # 執行中每 30 分鐘檢查一次新版本

    def __init__(self, root, db_path=None, restore=None, open_run=None, open_problem="", open_request=None):
        self.root = root
        self._dead = False
        App._made = getattr(App, "_made", 0) + 1          # v2.122.0：第幾個 App（查「畫面不在的 App 還在輪詢」用）
        self._made_no, self._born, self._rebuilt_at = App._made, time.time(), None
        req = dict(open_request or {})
        if open_run is not None:
            req.setdefault("runs", [open_run])
        if open_problem:
            req.setdefault("problem", open_problem)
        self._open_req = req if (req.get("runs") or req.get("problem") or req.get("analysis")) else None
        self.settings = load_settings()
        self.analyses = load_analyses()
        self.root.after(3000, self._plugin_notice)        # 外部擴充有壞掉的：狀態列提醒（軟體照常用）
        self.db = None
        self.cache = None                # RunCache：建好 gui_settings 之後再建（上限依電腦記憶體）
        self.all_runs = []
        self.category = "1D"
        self.current = {c: self.analyses[c][0] for c in CATS if self.analyses[c]}
        self.param_vars = {}            # 設定群組 -> {參數 -> tk 變數}
        self.saved_params = {}          # 設定群組 -> {參數 -> 文字}（和預設不同的值，存在樣品資料夾）
        self.labels = {}                # 分析名稱 -> {"suptitle": 文字, "axes": {序號: {title/xlabel/ylabel}}}
        self._view = {}                 # 上次的畫面：分類、功能、選取的 run（依資料庫）
        self._param_defs = {}           # (群組, 參數) -> P
        self._text_boxes = {}           # (群組, 參數) -> 多行文字框
        self._save_job = None
        self._loading_params = False
        self.result = None
        self.last_items = []
        from .perflog import PerfLog
        self.perf = PerfLog(root)             # 效能紀錄（只存在這台電腦；AI 連線可以讀）
        self._t_init = time.time()
        self._layout_saved = None             # 排版凍結（_freeze_layout）時存的排版引擎
        from . import panels as _PN
        _PN.guard_layout()                   # 排版排壞（好幾張疊在一起）就自己排（v2.227.0）
        self._layout_memo = {}                # 圖的結構 → 上次完整排版的子圖位置（快速預覽用）
        self._layout_known = {}               # (圖的結構, 座標範圍) 和 (圖的結構, 圖上影響排版的字) → 完整排版的位置：排過的就不用再排、再畫一次
        self._last_draw = (0.0, False)
        self._pipeline = PL.normalize(None)   # 還沒開資料庫時也要有（AI 讀狀態會用到）
        self._notes = []
        self._ai = None                 # AI 連線（lta/ai/bridge.py）；None = 關閉
        self._ai_jobs = queue.Queue()
        self._ai_log = []
        self._ai_allow_session = False
        self._click_cid = None
        self._plot_job = None
        self._compute_gen = 0
        self._per_run_saved, self._per_run_todo = {}, set()      # 逐筆設定：上次存的內容、背景還沒寫的（_save_per_run）
        self._per_run_lock, self._per_run_saver = threading.Lock(), None
        self._compute_job = None
        self._history, self._redo = [], []
        self._undoing = False
        self._setting_log = []          # 最近改過的設定（🕘 狀態列）：dict(t, store, name, key, label, old, new, kind)
        self._param_last = {}           # (store, key) -> 上一次的值（記錄改之前是什麼）
        self._restoring = False
        self._draw_est = {}             # 功能名稱 -> 上次畫圖花的秒數（決定要不要先顯示進度條）
        self._legdrag = None
        self._suspend = False
        self._held_sel, self._last_fill_sel = set(), None    # 被篩選暫時藏起來的選取（取消篩選時選回來）
        self._work_open, self._work_bar = set(), None        # v2.140.0：圖上方「處理」「輸出」那兩列哪個開著
        self._only_sel = None                                # 「只看選取」：按下時選的 run（None = 沒開）
        self._gen = 0
        self._queue = queue.Queue()
        self._db_paths = {}
        self._mtime = None
        self._sort = ("run", False)
        self._filters = {c: "" for c in CATS}
        self.cond = {c: "all" for c in CATS}   # 外加條件篩選：all / field / gate / none（依 1D、2D 各自記住）
        self.probe = "4"                         # 量測方式："4"（4 點）/ "2"（2 點）
        self._axes = {}                 # 這個資料庫的閘極設定：參數名稱 -> bottom / top / gate
        self._gatecal = {}              # 這個資料庫的閘極換算（介電層、Dirac 點）：參數名稱 -> dict（core/gatecal.py）
        self._lockin_amp = {}           # 這個資料庫每一筆手動填的 lock-in 交流激發振幅：run_id -> 數值
        self._eraser_on = False         # v2.72.0「⌫ 修 noise」：開著時點圖 = 拿掉最近的原始點（core/spikes.py）
        self._symbols = {}              # 這個資料庫自訂的軸名稱：參數名稱 -> 符號（例如 appl_voltage -> V_ds）
        self._param_units = {}          # v2.96.0：這個資料庫每一軸固定的顯示單位（參數名稱 -> "nA"）
        self._param_kinds = {}          # v2.96.0：使用者選的數據種類（參數名稱 -> "current"…）
        self.run_labels = {}            # 這個資料庫自訂的圖例名稱：run_id -> 文字（所有圖都用）
        self._snap_col_vals = {}        # run 清單「ⓘ 儀器設定」那一欄的值（背景讀）
        self._param_conds = None
        self.gui_settings = ST.load_settings()
        self._default_ui_mode()                           # v2.78.0：🔰 簡單 / 🧰 完整（一開始就要知道，按鈕照它排）
        self._migrate_clean_ui()
        self._migrate_look()
        from ..core import repair as _RPf
        _RPf.FIT_USES_FIXED[0] = bool(self.gui_settings.get("fit_uses_fixed", False))
        from ..analysis1d._common import SHOW_REMOVED
        SHOW_REMOVED["on"] = bool(self.gui_settings.get("show_removed", False))
        from ..core import registry as _RG
        _RG.HIDDEN_PARAMS.clear()                # 右鍵隱藏的選項（例如「扣背景」）：所有分析頁都不顯示、當作預設值
        _RG.HIDDEN_PARAMS.update(self.gui_settings.get("hidden_params") or [])
        self.cache = RunCache(self._cache_budget())
        self._thumb_png = {}            # (run_id, 點數) -> 縮圖 PNG（背景算好的）
        self._thumb_busy = set()
        self._apply_lite_rc()
        self.plot_style = ST.load_style(self.gui_settings)
        self.per_run = {}               # 分析名稱 -> {參數 -> {run_id: 文字}}（存在樣品資料夾）
        self._drag = None
        self._draggables = []
        self._restyle_job = None
        self._shared_look_job = None
        self._home_limits = {}
        self.run_colors = {}            # run_id -> '#rrggbb'（使用者自訂，存在樣品資料夾）
        self.run_marks = {}             # run_id -> "star" / "x"（挑資料用，存在樣品資料夾）
        self.run_tags = {}              # v2.77.0：run_id -> ["論文", "降溫 2", …]（🏷 標籤；搜尋框打 #論文）
        self.style = ttk.Style(root)
        from . import fx as _FX                 # v2.115.0：外觀效果（回饋性按鈕、漸層、動態島）；⚙ 設定可以關
        _FX.set_on(self.gui_settings.get("fx", True))
        _FX.install_feedback(root)
        from ..core import physics as _PH
        _PH.set_resid(self.gui_settings.get("fit_resid", True))     # v2.125.0：擬合的殘差小圖
        PL.set_ref_loader(self._ref_data)       # v2.121.0：資料處理的「參考 run」從這個資料庫讀另一筆
        T.setup_ttk(self.style, "1D")

        root.title("低溫量測分析 Low-Temperature Analysis")
        try:
            sw, sh = int(root.winfo_screenwidth()), int(root.winfo_screenheight())
        except Exception:
            sw, sh = 1920, 1080
        root.geometry(f"{min(T.px(1600), sw - 40)}x{min(T.px(940), sh - 80)}")
        root.minsize(1200, 720)
        root.configure(bg=T.BG)
        self._build()
        self._show_export_row(not self.ui_simple())
        if restore:
            self._load_feature_list()
        else:
            # 左欄的功能卡、參數區（含說明卡）在視窗出現之後才補上：先讓使用者看到畫面（啟動快約 0.5 秒）
            root.after(1, self._load_feature_list)
        self._welcome()
        self._poll_job = root.after(200, self._poll_queue)
        root.after(4000, self._setup_yeep_links)
        root.after(6000, self._sweep_temp)                 # 清掉以前當掉 / 測試中斷留下的暫存（超過兩天的 lta_*）
        root.after(5000, self._net_start)                  # 狀態列的網路狀態：開軟體時看一次（離線模式不連網）
        root.after(10000, self._auto_update)
        root.after(self.live_s() * 1000, self._live_loop)        # 量測中自動更新：每幾秒看一次資料庫（⚙ 設定可以改）
        root.after(2500, self._gc_idle)                          # v2.165.0：垃圾回收挑使用者停手的時候做
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._init_usage()
        if restore:
            self._restore(restore)
            self._measure_reopen(restore.get("measure"))
        else:
            if self.gui_settings.get("auto_update_check", True):
                root.after(3000, self.check_update)
            if db_path:
                self.open_db(db_path)
            self._scan_dbs(open_newest=not db_path)
        self._update_job = root.after(self.UPDATE_INTERVAL_MS, self._periodic_update_check)
        if not restore:
            root.after(1500, self._maybe_whats_new)

    # ---------------------------------------------------------------- v2.67.0：用了幾次（找功能：最常用、最近用過、匯出）
    def _init_usage(self):
        """用了幾次、找不到的字（yeep-core findhelp；只存在這台電腦的使用者資料夾，不上傳）。"""
        from ..core import findhelp as FH
        from ..core.paths import user_dir
        try:
            base = user_dir()
        except Exception:
            base = None
        self.usage = FH.UseLog(os.path.join(base, "usage.json") if base else None)
        from ..core.findlog import FindLog
        self.found = FindLog(os.path.join(base, "find_history.json") if base else None)     # v2.143.0：Ctrl+K 找過的
        self.misses = FH.MissLog(os.path.join(base, "search_misses.json") if base else None)
        self.synonyms_path = os.path.join(base, "synonyms.json") if base else None     # 自己加的同義字
        self._btn_actions = []
        try:
            from .. import helptext as H
            for _t, _d, _k, code, where in H.ACTIONS:
                c, _det = H.split_where(where)
                tok = H.where_token(where).rstrip("…").strip()
                if c not in ("tools", "settings", "listmenu", "keys", "figure") and len(tok) >= 2:
                    self._btn_actions.append((tok, code))
            root = self.root
            root._lta_count_click = self._count_click             # 換配色會重建整個介面：類別上只綁一次、永遠叫最新的那個（v2.166.0：以前換幾次就多記幾次）
            if not getattr(root, "_lta_counting", False):
                root._lta_counting = True
                for cls in ("TButton", "Button", "TCheckbutton", "Label"):
                    root.bind_class(cls, "<ButtonRelease-1>", lambda e: root._lta_count_click(e), add="+")
        except Exception:
            _swallowed()
        self._usage_job = self.root.after(60000, self._save_usage_loop)

    INTRO_TOUR = [
        ("🗺 功能地圖（F1）", "按 F1，說明中心最上面的「🗺 功能地圖」照主視窗由上往下、由左往右列出每一區有什麼；"
                           "藍字點了直接帶你過去，「👁 指給我看」閃那一區。", "map"),
        ("🔍 我想要…（Ctrl+K）", "打幾個字找功能、按鈕、參數（口語、英文、打錯一個字也可以）：Enter 直接做，"
                              "Shift+Enter 只帶你過去閃一下。常用的會排到最上面。", "palette"),
        ("❓ 這是什麼？（Shift+F1）", "按 Shift+F1 再點畫面上任何地方：說那一區叫什麼、點到的是什麼、可以怎麼改。", "whatis"),
    ]

    def show_intro_tour(self, step=0):
        """三張小卡（功能地圖、Ctrl+K、這是什麼），每張有「試試看」。v2.134.0：第一次開軟體不再自己跳出來（蓋住清單），從「📘 說明」打開；
        起始頁下面那一行有寫 Ctrl+K 和 Shift+F1。回傳視窗。"""
        old = getattr(self, "_intro_win", None)
        try:
            if old is not None:
                old.destroy()
        except tk.TclError:
            pass
        if step >= len(self.INTRO_TOUR):
            self.gui_settings["intro_seen"] = True
            try:
                ST.save_settings(self.gui_settings)
            except Exception:
                _swallowed()
            self._intro_win = None
            return None
        title, body, what = self.INTRO_TOUR[step]
        win = self._intro_win = tk.Toplevel(self.root)
        win.title("找功能的三個方法")
        win.configure(bg=T.CARD, padx=14, pady=12, highlightthickness=2,
                      highlightbackground=T.ACCENTS[self.category]["main"])
        try:
            win.transient(self.root)
            win.resizable(False, False)
            r = self.root
            win.geometry(f"+{r.winfo_rootx() + T.px(80)}+{r.winfo_rooty() + T.px(90)}")
        except Exception:
            _swallowed()
        tk.Label(win, text=f"{step + 1} / {len(self.INTRO_TOUR)}　{title}", bg=T.CARD,
                 fg=T.ACCENTS[self.category]["text"], font=T.font(12, "bold"), anchor="w").pack(fill="x")
        tk.Label(win, text=body, bg=T.CARD, fg=T.TEXT, font=T.font(10), justify="left", anchor="w",
                 wraplength=T.px(380)).pack(fill="x", pady=(6, 10))
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x")
        G = self._guide()
        tries = {"map": lambda: G.HelpCenter(self, ("map", None)), "palette": lambda: G.CommandPalette(self),
                 "whatis": lambda: G.WhatIs(self)}
        b_try = ttk.Button(bf, text="試試看", style="Small.TButton", command=tries[what])
        b_try.pack(side="left")
        b_next = ttk.Button(bf, text="下一個 ›" if step + 1 < len(self.INTRO_TOUR) else "知道了 ✓", style="Accent.TButton",
                            command=lambda: self.show_intro_tour(step + 1))
        b_next.pack(side="right")
        b_skip = ttk.Button(bf, text="不用了", style="Small.TButton", command=lambda: self.show_intro_tour(len(self.INTRO_TOUR)))
        b_skip.pack(side="right", padx=(0, 6))
        Tooltip(b_try, "現在打開看看（這個小卡不會關）")
        Tooltip(b_next, "下一張；最後一張按了就不再跳（📘 說明選單可以再看）")
        Tooltip(b_skip, "不看了，以後也不再跳（📘 說明選單可以再看）")
        win.protocol("WM_DELETE_WINDOW", lambda: self.show_intro_tour(len(self.INTRO_TOUR)))
        return win

    def use(self, key):
        """用了一次（功能、按鈕、參數…）；一分鐘存一次、關掉時存。"""
        u = getattr(self, "usage", None)
        if u is not None and key:
            u.add(key)

    def _count_click(self, event):
        """按了主視窗上的按鈕：對得到 ACTIONS 的就記一次（例如「🎚 色階」→ action:clim）。"""
        try:
            text = str(event.widget.cget("text") or "").strip()
        except Exception:
            return None
        if not text:
            return None
        from .monoicons import mono
        for tok, code in getattr(self, "_btn_actions", ()):
            tok = mono(tok)                                     # v2.83.0：單色圖示開著時按鈕上的字是換過的
            if text.startswith(tok) or (len(text) <= 3 and tok.startswith(text)):     # 窄的時候按鈕只剩圖示（「📌」）
                self.use(f"action:{code}")
                break
        return None

    def _save_usage_loop(self):
        if self._dead:                                            # 換過配色：新的介面自己會存，舊的不能把它蓋掉
            return
        try:
            self.usage.save()
        except Exception:
            _swallowed()
        try:
            self._usage_job = self.root.after(60000, self._save_usage_loop)
        except Exception:
            _swallowed()

    def _main_visible(self):
        try:
            return bool(self.root.winfo_viewable())
        except Exception:
            return True

    # ================================================================== 更新後：這版新增了什麼
    def _maybe_whats_new(self, tries=0):
        """更新（或手動換成新版）後第一次開啟 → 跳出這次新增的功能。"""
        if self._dead:
            return
        if not self._main_visible() and tries < 120:      # 主視窗還沒出現（啟動畫面還在）：等一下再跳
            self.root.after(500, lambda: self._maybe_whats_new(tries + 1))
            return
        from .. import updater
        cfg = self.gui_settings
        running = self._running_version
        since = cfg.pop("updated_from", None) or cfg.get("last_seen_version")
        cfg["last_seen_version"] = running
        ST.save_settings(cfg)
        if not since or updater.parse_version(running) <= updater.parse_version(since):
            return
        if not cfg.get("show_whats_new", True):
            return
        rel = updater.read_release()
        entries = [(v, d, n) for v, d, n in updater.all_notes(rel)
                   if updater.parse_version(since) < updater.parse_version(v) <= updater.parse_version(running)]
        if entries:
            self.show_whats_new(entries, since)

    def show_whats_new(self, entries, since=None):
        a = T.ACCENTS[self.category]
        dont = tk.BooleanVar(value=False)
        blocks = [(f"v{v}" + (f"　{d}" if d else ""), notes) for v, d, notes in entries]
        ans = notes_dialog(self.root, "這版新增了什麼", f"已更新到 v{entries[0][0]}", blocks,
                           [("知道了", "ok", "Accent.TButton"), ("完整更新記錄", "log", "Ghost.TButton")],
                           sub=f"上次使用的是 v{since}，以下是這段期間新增的功能（{len(entries)} 個版本）" if since else None,
                           accent=a,
                           extra=lambda f: ttk.Checkbutton(f, text="以後更新時不要自動顯示", variable=dont).pack(side="left"))
        if dont.get():
            self.gui_settings["show_whats_new"] = False
            ST.save_settings(self.gui_settings)
        if ans == "log":
            self.open_settings(tab="更新")
        return ans

    # ================================================================== 換配色：重建畫面
    def rebuild(self):
        """套用新配色：在同一個視窗裡重建整個介面，資料、選取、功能都保留（不用重新開啟）。"""
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_per_run(wait=True)
        for job in (self._plot_job, self._restyle_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    _swallowed()
        state = dict(db=self.db.path if self.db else None, cache=self.cache, category=self.category,
                     current={c: a.name for c, a in self.current.items()},
                     selection=list(self.tree.selection()), filters=dict(self._filters),
                     filter=self.filter_var.get(), db_paths=dict(self._db_paths),
                     update_info=self._update_info, prompted=self._prompted_version,
                     history=(self._history, self._redo), cond=dict(self.cond), probe=self.probe,
                     dates=self._date_filter, group=self._group_filter,      # v2.218.0：換深色、換配色之後，日期和 🏷 的篩選也留著
                     measure=self._measure_keep())           # v2.148.0：量測控制台開著的話，重建完開回來（引擎不關）
        self._save_sash()
        self._gc_back()
        self._release_db()
        self._dead = True
        self._rebuilt_at = time.time()
        self._gen += 1
        try:
            self.usage.save()                              # 新的介面從檔案讀起：先把用了幾次存好
        except Exception:
            _swallowed()
        self._unbind_root()
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        apply_look(self.root, self.gui_settings)          # 自己的設定＋（有的話）Yeep Hub 共用的外觀
        T.apply_mpl_style()
        self.root.configure(bg=T.BG)
        from . import winlook
        winlook.install(self.root)                        # 標題列、之後開的視窗的底色跟著新的配色
        return App(self.root, restore=state)

    def _unbind_root(self):
        """主視窗上的快捷鍵、「大小改變」、關視窗、很久才做一次的計時、「這一格改了就重畫」：都是這個介面加的，新的介面會自己再加一次。
        v2.166.0：以前沒拿掉 → 換一次配色，舊的介面就還會跟著每個按鍵、每次改大小做事，而且一直留在記憶體裡。回傳拿掉幾個。"""
        n = 0
        for name in ("_usage_job", "_update_job"):
            job = self.__dict__.pop(name, None)
            if job is not None:
                self.root.after_cancel(job)
        try:
            close = str(self.root.protocol("WM_DELETE_WINDOW") or "")
            if close:
                self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
                self.root.deletecommand(close)
                n += 1
        except (tk.TclError, ValueError):
            _swallowed()

        def untrace(o, deep=4):                                   # 「這一格改了就重畫」：Tcl 那邊一直記著舊的介面，Python 收不掉
            if isinstance(o, tk.Variable):
                for modes, name in o.trace_info():
                    if name in (getattr(o, "_tclCommands", None) or ()):
                        o.trace_remove(modes, name)
                    else:                                         # 元件自己掛的（下拉選單的 textdress.Chosen；v2.218.0）：Python 的 trace_remove 不認得
                        self.root.tk.call("trace", "remove", "variable", str(o), modes, name)
            elif deep and isinstance(o, (dict, list, tuple)):
                for v in list(o.values() if isinstance(o, dict) else o):
                    untrace(v, deep - 1)
        try:
            for v in list(self.__dict__.values()):
                untrace(v)
        except (tk.TclError, ValueError):
            _swallowed()
        try:
            for seq in list(self.root.bind() or ()):
                names = re.findall(r"\[(\S+) %#", str(self.root.bind(seq)))
                self.root.unbind(seq)
                for name in names:
                    try:
                        self.root.deletecommand(name)
                        n += 1
                    except (tk.TclError, ValueError):
                        _swallowed()
        except tk.TclError:
            _swallowed()
        return n

    def _restore(self, st):
        self._db_paths = st["db_paths"]
        self.db_combo["values"] = list(self._db_paths)
        if st["db"]:
            self.cache = st["cache"]
            self.open_db(st["db"], cache=st["cache"])
        self.cond.update(st.get("cond") or {})
        self.probe = st.get("probe", self.probe)
        self.cond_bar.select(self.cond.get(self.category, "all"), notify=False)
        self._filters = st["filters"]
        if st["category"] != self.category:
            self.segment.select(0 if st["category"] == "1D" else 1, notify=False)
            self._on_category(st["category"])
        for c, name in st["current"].items():
            a = next((x for x in self.analyses.get(c, []) if x.name == name), None)
            if a:
                self.current[c] = a
        self._load_feature_list()
        if st["db"] and "dates" in st:
            if self._group_filter != st["group"]:
                self.set_group_filter(st["group"])
            if self._date_filter != st["dates"]:
                self.set_date_filter(st["dates"])
        self.filter_var.set(st["filter"])
        sel = [i for i in st["selection"] if self.tree.exists(i)]
        if sel:
            self.tree.selection_set(sel)
            self._on_select()
        self._prompted_version = st["prompted"]
        self._history, self._redo = st.get("history", ([], []))
        if st["update_info"]:
            self._on_update_info(st["update_info"], False, None)

    # ================================================================== 版面
    def _build(self):
        bt = self._build_times = {}                      # v2.111.0：建立視窗每一塊花多久（開啟軟體的效能紀錄用）
        t_ = time.perf_counter()

        def lap(name):
            nonlocal t_
            now = time.perf_counter()
            bt[name] = now - t_
            t_ = now
        self._build_lap = lap
        self._build_header()
        lap("視窗：上方列")                              # （有再細分時，這一項是剩下的：右邊那排按鈕）
        body = tk.Frame(self.root, bg=T.BG)
        body.pack(fill="both", expand=True, padx=10, pady=(10, 6))
        self._body = body                                      # v2.89.0：🔬 量測分頁切換時藏起來
        pw = Paned(body, orient="horizontal")
        pw.pack(fill="both", expand=True)
        self._main_paned = pw

        left_o, left = card(pw, pad=10)
        mid_o, mid = card(pw, pad=10)
        right_o, right = card(pw, pad=10)
        pw.add_pane(left_o, stretch=False, size=T.px(300), minsize=T.px(270))
        pw.add_pane(mid_o, stretch=False, size=T.px(470), minsize=T.px(400))
        pw.add_pane(right_o, stretch=True, minsize=T.px(400))
        self._panes_lmr = (left_o, mid_o, right_o)
        pw.bind("<ButtonPress-1>", lambda e: setattr(self, "_main_press", [pw.get_sash(i) for i in range(2)]), add="+")
        pw.bind("<ButtonRelease-1>", lambda e: self.root.after_idle(self._main_dragged), add="+")
        self._left_inner = left
        left._lta_region = "left"
        lap("視窗：版面")
        self._build_left(left)
        lap("視窗：左欄")
        self._build_middle(mid)
        lap("視窗：中欄")
        self._build_right(right)
        from .island import Island                       # v2.115.0：動態島（圖區上方中間；外觀效果關掉就不顯示）
        self.island = Island(right_o)
        self.island.on_click = lambda: self._island_click()
        self.island.free = self._island_free
        self.island.place()
        lap("視窗：右欄（圖）")
        self._build_status()
        lap("視窗：狀態列")

        def _head_resize(e):                               # 視窗拉高 / 拉矮：自動決定要不要收成一行
            if e.widget is not self.root or self.gui_settings.get("cards_open") is not None:
                return
            now = self._cards_compact_auto()
            if now != getattr(self, "_compact_auto_last", None):
                self._compact_auto_last = now
                self._relayout_head()
                if getattr(self, "_compute_job", None) is None:     # 不是在畫圖中：直接顯示提醒
                    tip = self._take_hint_pending()
                    if tip:
                        self.status(tip, "info")
        self.root.bind("<Configure>", _head_resize, add="+")
        self.root.bind("<Configure>", lambda e: self._schedule_auto_width() if e.widget is self.root else None, add="+")

        self.root.bind("<F5>", lambda e: self.refresh())
        self.root.bind("<Control-b>", lambda e: (None if self._focus_is_text() else self.add_to_basket()))   # v2.82.0
        self.root.bind("<Control-s>", lambda e: self.save_figure())
        self.root.bind("<Control-o>", lambda e: self.open_file())
        self.root.bind("<Control-S>", lambda e: self.edit_export())     # Ctrl+Shift+S：改大小再存
        self.root.bind("<Control-k>", lambda e: (self._guide().CommandPalette(self), "break")[1])
        self.root.bind("<F1>", lambda e: (self._guide().HelpCenter(self, ("feature", self.current[self.category].name)),
                                          "break")[1])
        self.root.bind("<Shift-F1>", lambda e: (self._guide().WhatIs(self), "break")[1])     # v2.67.0：這是什麼？
        self.root.bind("<Control-K>", lambda e: (self._guide().CommandPalette(self), "break")[1])
        self.root.bind("<Delete>", self._delete_cut, add="+")
        self.root.bind("<BackSpace>", self._delete_cut, add="+")
        self.root.bind("<F11>", self.toggle_focus)
        self.root.bind("<Left>", lambda e: self._step_cut(e, -1), add="+")     # v2.106.0：← → 把選取的切線移一格
        self.root.bind("<Right>", lambda e: self._step_cut(e, 1), add="+")
        self.root.bind("<Shift-Left>", lambda e: self._step_cut(e, -5), add="+")
        self.root.bind("<Shift-Right>", lambda e: self._step_cut(e, 5), add="+")
        self.root.bind("<Escape>", self._cancel_load, add="+")          # v2.108.0：Esc 取消還在讀的資料
        for _c in ("<KeyPress-p>", "<KeyPress-P>"):          # v2.106.0：P = 把現在的讀值釘在圖上（兩個點看 ΔX、ΔY、斜率）
            self.root.bind(_c, self._key_pin, add="+")
        for _c in ("<KeyPress-c>", "<KeyPress-C>"):          # v2.105.0：C = 收起 / 顯示切線圖（打字中、沒有切線圖時不動作）
            self.root.bind(_c, self._key_cut_panel, add="+")
        # 別的軟體傳來的訊息（yeep-core yeepmsg，v2.54.0）：打開時、視窗回到前面時看一次收件匣（不輪詢）
        self.root.bind("<FocusIn>", lambda e: e.widget is self.root and self._check_inbox(), add="+")
        self.root.after(1500, self._check_inbox)
        self.root.bind("<KeyPress-question>", self._key_cheatsheet, add="+")
        self.root.bind("<Escape>", lambda e: self.toggle_focus() if getattr(self, "_focus", None) else None, add="+")
        self.root.bind("<Control-c>", lambda e: self._ctrl_c(e, vector=False))
        self.root.bind("<Control-C>", lambda e: self._ctrl_c(e, vector=True))      # Ctrl+Shift+C：向量圖
        if sys.platform == "darwin":
            self.root.bind("<Command-c>", lambda e: self._ctrl_c(e, vector=False))
            self.root.bind("<Command-C>", lambda e: self._ctrl_c(e, vector=True))
        self.root.bind("<Control-z>", self.undo)
        self.root.bind("<Escape>", self._eraser_key, add="+")          # v2.73.0：⌫ 修 noise 選好的點按 Enter 套用、Esc 取消
        self.root.bind("<Control-y>", self.redo)
        self.root.bind("<Control-Z>", self.redo)
        for _k in ("<Return>", "<KP_Enter>"):
            self.root.bind(_k, self._enter_key)

    def _build_header(self):
        h = tk.Frame(self.root, bg=T.HEADER, height=T.px(64))
        h.pack(fill="x")
        h._lta_region = "header"                         # v2.67.0：區域（helptext.REGIONS；F1 功能地圖、盤點表）
        self._header = h
        from . import fx as _FX
        if _FX.ON:                                       # v2.115.0：標題列下面一條漸層細線（1D 的顏色 → 2D 的顏色）
            gilt = T.HEADER_TEXT != T.TEXT and T.GOLD != T.ACCENTS["1D"]["main"]       # v2.141.0：深色標題列下面一條鍍金的線
            self._header_line = _FX.GradLine(self.root, T.GOLD if gilt else T.ACCENTS["1D"]["main"], T.GOLD_DARK if gilt else T.ACCENTS["2D"]["main"], height=T.px(2 if gilt else 3),
                                             off_color=T.BORDER if T.header_is_light() else T.HEADER)
            self._header_line.pack(fill="x")
        elif T.header_is_light():                        # v2.76.0：白色標題列下面一條細線（不用整塊深色分開）
            self._header_line = tk.Frame(self.root, bg=T.BORDER, height=1)
            self._header_line.pack(fill="x")
        self._header_art = tk.Label(h, bg=T.HEADER, bd=0, highlightthickness=0) if _FX.ON else None     # v2.141.0：刻在標題列上的干涉紋（brand.py）
        logo = tk.Frame(h, bg=T.HEADER)
        logo.pack(side="left", padx=(16, 24), pady=8)
        self.logo_mark = tk.Label(logo, text="◢", bg=T.HEADER, fg=T.ACCENTS["1D"]["main"],
                                  font=T.font(22, "bold"))
        try:                                   # 有圖示檔就用圖示
            from . import brand
            path_ = os.path.join(ASSETS, "icon_40.png")
            self._logo_img = (brand.logo(self.root, path_) if self._header_art is not None else None) or tk.PhotoImage(file=path_)
            self.logo_mark.configure(image=self._logo_img, text="")
        except Exception:
            _swallowed()
        self.logo_mark.pack(side="left", padx=(0, 10))
        getattr(self, "_build_lap", lambda n: None)("上方列·圖示")
        tf = tk.Frame(logo, bg=T.HEADER)
        tf.pack(side="left")
        tk.Label(tf, text="低溫量測分析", bg=T.HEADER, fg=T.HEADER_TEXT, font=T.font(15, "bold")).pack(anchor="w")
        sub = tk.Frame(tf, bg=T.HEADER)
        sub.pack(anchor="w")
        self._subtitle = tk.Label(sub, text="Low-Temperature Analysis", bg=T.HEADER, fg=T.HEADER_MUTED, font=T.font(9))
        self._subtitle.pack(side="left")
        from .. import __version__
        self.version_badge = Pill(sub, back=T.HEADER, text=f"v{__version__}", bg=T.HEADER_2, fg=T.HEADER_MUTED,
                                      font=T.num(9, "bold"), padx=6, cursor="hand2")
        self.version_badge.pack(side="left", padx=(8, 0))
        self.version_badge.bind("<Button-1>", lambda e: self._badge_click())
        self._running_version = __version__
        getattr(self, "_build_lap", lambda n: None)("上方列·標題文字")
        self._build_measure_btn(sub)                    # v2.88.0：🔬 量測（只有量測電腦；取代英文副標，標題列不會變寬）
        getattr(self, "_build_lap", lambda n: None)("上方列·量測按鈕")

        right = tk.Frame(h, bg=T.HEADER)
        right.pack(side="left", fill="x", expand=True, pady=12, padx=(0, 16))
        tk.Label(right, text="資料庫", bg=T.HEADER, fg=T.HEADER_MUTED, font=T.font(10)).pack(side="left", padx=(0, 8))
        self.db_var = tk.StringVar()
        self.db_combo = ttk.Combobox(right, textvariable=self.db_var, state="readonly", font=T.font(10), style="Header.TCombobox")
        self.db_combo.pack(side="left", fill="x", expand=True, ipady=2)
        getattr(self, "_build_lap", lambda n: None)("上方列·資料庫選單")
        self.db_combo.bind("<<ComboboxSelected>>", lambda e: self.open_db(self._db_paths.get(self.db_var.get())))
        # v2.85.0：點下拉選單 → 可以打字搜尋、⭐ 常用排前面的小視窗（資料庫很多也找得到）；設定 db_picker 關掉 = 原本的下拉
        self.db_combo.bind("<Button-1>", lambda e: self.open_db_picker() if self.gui_settings.get("db_picker", True) else None,
                           add="+")
        Tooltip(self.db_combo, lambda: (self._db_paths.get(self.db_var.get()) or (self.db.path if self.db else ""))
                or "還沒開啟資料庫")
        self._build_find_box(right)                     # v2.76.0：🔍 找功能（Ctrl+K 的搜尋框直接放在上面，看得到）
        getattr(self, "_build_lap", lambda n: None)("上方列·找功能")
        self._mode_btn = ttk.Button(right, text=self._hdr_text("mode"), style="Header.TButton",
                                    command=lambda: self.set_ui_mode("完整" if self.ui_simple() else "簡單"))
        self._mode_btn.pack(side="left", padx=(8, 0))
        Tooltip(self._mode_btn, "🔰 簡單：圖上方只留常用的按鈕、參數只顯示常用的（其他在「畫面 ▾」、進階設定），第一次用的人看得懂；"
                                "🧰 完整：全部的按鈕和參數。點一下切換（記住）")
        self._open_btn = ttk.Button(right, text="▤ 開啟舊檔", style="Header.TButton", command=self.open_file)
        self._open_btn.pack(side="left", padx=(8, 4))
        self._sheet_btn = ttk.Button(right, text="◫ 拼圖", style="Header.TButton", command=self.open_sheets)      # v2.197.0
        self._sheet_btn.pack(side="left", padx=4)
        self._refresh_btn = ttk.Button(right, text="⟳ 重新整理", style="Header.TButton", command=self.refresh)
        self._refresh_btn.pack(side="left", padx=4)
        self.tools_btn = ttk.Button(right, text="▾ 工具", style="Header.TButton",
                                    command=lambda: self._tools_menu(self.tools_btn))
        self.tools_btn.pack(side="left", padx=4)
        self.help_btn = ttk.Button(right, text="📘 說明", style="Header.TButton",
                                   command=lambda: self._guide().help_menu(self, self.help_btn))
        self.help_btn.pack(side="left", padx=4)
        self._settings_btn = ttk.Button(right, text="⚙ 設定", style="Header.TButton", command=self.open_settings)
        self._settings_btn.pack(side="left", padx=4)
        self.update_btn = ttk.Button(right, text="⬆ 有新版本", style="Accent.TButton",
                                     command=lambda: self._prompt_update(self._update_info))
        self._update_info = None
        self._prompted_version = None
        self.auto_var = tk.BooleanVar(value=True)
        acb = tk.Checkbutton(right, text="量測中自動更新", variable=self.auto_var, bg=T.HEADER, fg=T.HEADER_TEXT,
                             selectcolor=T.HEADER_2, activebackground=T.HEADER, activeforeground=T.HEADER_TEXT,
                             font=T.font(10), bd=0, highlightthickness=0, command=self._update_live_badge)
        acb.pack(side="left", padx=(10, 0))
        self._auto_cb = acb
        self._refresh_btn.pack_forget()                  # v2.98.0：「⟳ 重整」和「自動更新」放在一起（都是重新讀資料）
        self._refresh_btn.pack(side="left", padx=(10, 0), before=acb)
        acb.pack_configure(padx=(4, 0))
        self._hdr_right, self._logo_box = right, logo
        self._hdr_compact = False
        self._hdr_level = 0
        self._hdr_full_need = 0
        h.bind("<Configure>", lambda e: self._fit_header_later(), add="+")   # v2.89.0：放不下就把按鈕縮成圖示
        acb.bind("<Button-3>", lambda e: self._live_menu(e.x_root, e.y_root))
        acb.bind("<Button-2>", lambda e: self._live_menu(e.x_root, e.y_root))
        Tooltip(acb, lambda: f"量測中自動更新：每 {self.live_s()} 秒看一次資料庫有沒有新的點，有就重新讀、重畫；"
                             "正在量的那筆在圖的左上角標「● 量測中…」。按右鍵（或 ⚙ 設定 →「資料與輸出」）改成幾秒看一次")

    # ---------------------------------------------------------------- v2.89.0：標題列放不下 → 按鈕縮成圖示
    # v2.98.0（使用者建議 1）：三段：完整 → 短（兩個字，看得懂）→ 只有圖示（真的放不下才用）
    HDR_TEXT = {"open": ("▤ 開啟舊檔", "▤ 開檔", "▤"), "sheet": ("◫ 拼圖", "◫ 拼圖", "◫"), "refresh": ("⟳ 重新整理", "⟳ 重整", "⟳"),
                "tools": ("▾ 工具", "▾ 工具", "▾ 工具"), "help": ("📘 說明", "📘 說明", "📘"),
                "settings": ("⚙ 設定", "⚙ 設定", "⚙"), "auto": ("量測中自動更新", "自動更新", "自動更新")}
    FIND_SHORT = "🔍 找功能"

    def _hdr_text(self, key):
        c = int(getattr(self, "_hdr_level", 0) or 0)
        if key == "mode":
            return ("🔰 模式：簡單", "模式：簡單", "🔰")[c] if self.ui_simple() else ("🧰 模式：完整", "模式：完整", "🧰")[c]
        return self.HDR_TEXT[key][c]

    def _hdr_widgets(self):
        return {"open": getattr(self, "_open_btn", None), "sheet": getattr(self, "_sheet_btn", None), "refresh": getattr(self, "_refresh_btn", None),
                "tools": getattr(self, "tools_btn", None), "help": getattr(self, "help_btn", None),
                "settings": getattr(self, "_settings_btn", None), "auto": getattr(self, "_auto_cb", None),
                "mode": getattr(self, "_mode_btn", None)}

    def _fit_header_later(self):
        if getattr(self, "_hdr_fit_job", None) is None:
            try:
                self._hdr_fit_job = self.root.after(120, self.fit_header)
            except tk.TclError:
                pass

    def fit_header(self, width=None):
        """標題列的按鈕放不下（小螢幕、字比較寬的系統）：先換成短的名稱（兩個字），還放不下才只留圖示；
        放得下了再一段一段展開。回傳現在是不是縮起來。"""
        self._hdr_fit_job = None
        h = getattr(self, "_header", None)
        if h is None:
            return False
        try:
            w = width or h.winfo_width()
        except tk.TclError:
            return False
        if w <= 1:
            return self._hdr_compact
        needs = self.__dict__.setdefault("_hdr_needs", {})
        lv = int(getattr(self, "_hdr_level", 0) or 0)
        try:
            h.update_idletasks()
            needs[lv] = h.winfo_reqwidth() - getattr(self, "_art_gap", 0)
        except tk.TclError:
            return self._hdr_compact
        if self._art_ok() and lv < 1 and w >= T.px(1180) and needs[lv] + T.px(210) > w:      # v2.141.0：名稱縮成兩個字就放得下招牌 → 縮一段
            lv = 1
            self._set_hdr_level(lv)
            h.update_idletasks()
            needs[lv] = h.winfo_reqwidth() - getattr(self, "_art_gap", 0)
        while needs[lv] > w and lv < 2:                  # 放不下：縮一段
            lv += 1
            self._set_hdr_level(lv)
            try:
                h.update_idletasks()
                needs[lv] = h.winfo_reqwidth() - getattr(self, "_art_gap", 0)
            except tk.TclError:
                break
        room = T.px(210) if self._art_ok() and lv == 1 else T.px(8)
        while lv > 0 and lv - 1 in needs and w >= needs[lv - 1] + room:   # 放得下：展開一段
            lv -= 1
            self._set_hdr_level(lv)
        if lv == 0:
            self._hdr_full_need = needs.get(0, 0)
        self._place_header_art(w, w - needs.get(lv, w))
        return self._hdr_compact

    def _art_ok(self):
        return getattr(self, "_header_art", None) is not None and self.gui_settings.get("fx", True) and T.GOLD != T.ACCENTS["1D"]["main"]

    def _place_header_art(self, w, spare):
        """招牌右邊留一塊放干涉紋：標題列夠寬、有剩下的地方才放（按鈕、資料庫選單優先）。"""
        art = getattr(self, "_header_art", None)
        if art is None:
            return
        try:
            old = getattr(self, "_art_gap", 0)
            gap = min(T.px(230), int(spare - T.px(80))) if self._art_ok() else 0
            gap = gap if gap >= T.px(110) else 0
            if abs(gap - old) < T.px(16) and (gap > 0) == (old > 0):
                return
            self._art_gap = gap
            self._hdr_right.pack_configure(padx=(gap, 16))
            if not gap:
                art.place_forget()
                return
            from . import brand
            x0 = self._logo_box.winfo_x() + self._logo_box.winfo_width() - T.px(70)
            width, h = gap + T.px(94), self._header.winfo_height()
            img = brand.backdrop(art, width, h)
            if img is None:
                return
            art._img = img
            art.configure(image=img)
            art.place(x=x0, y=0, width=width, height=h)
            art.lower()
        except (tk.TclError, AttributeError):
            _swallowed()

    def _set_hdr_compact(self, on):
        self._set_hdr_level(2 if on else 0)

    def _set_hdr_level(self, level):
        self._hdr_level = max(0, min(2, int(level)))
        self._hdr_compact = self._hdr_level > 0
        for key, wdg in self._hdr_widgets().items():
            if wdg is not None:
                try:
                    wdg.configure(text=self._hdr_text(key))
                    if isinstance(wdg, ttk.Button):              # 標題列按鈕的樣式有固定寬度：縮成圖示時改成剛好放得下
                        icon_only = self._hdr_level >= 2 and key in ("open", "sheet", "refresh", "help", "settings", "mode")
                        wdg.configure(width=3 if icon_only else "")
                except tk.TclError:
                    pass
        for wdg, full, short in ((getattr(self, "find_entry", None), self._find_chars(), 9), (getattr(self, "db_combo", None), 20, 14)):
            if wdg is not None:                                  # 搜尋框、資料庫選單也縮窄（滑鼠停著看得到全名）
                try:
                    wdg.configure(width=short if self._hdr_compact else full)
                except tk.TclError:
                    pass
        fv = getattr(self, "_find_var", None)                    # v2.98.0：搜尋框縮窄時只寫「🔍 找功能」（不會被切成「找功能、設…」）
        if fv is not None and fv.get() in (self.FIND_HINT, self.FIND_SHORT):
            fv.set(self.FIND_SHORT if self._hdr_compact else self.FIND_HINT)
        if not getattr(self, "_hdr_tips", False):                    # 縮成圖示時滑鼠停著看得到名稱
            self._hdr_tips = True
            for key in ("open", "sheet", "refresh", "settings"):
                wdg = self._hdr_widgets()[key]
                if wdg is not None:
                    Tooltip(wdg, lambda k=key: self.HDR_TEXT[k][0] + {"open": "：最近開過的 10 個（寫在電腦的哪裡）、常用、資料夾裡的全部、量過的 notebook；也可以選別的檔案（Ctrl+O）", "refresh": "：重新讀資料庫（F5）",
                                                                         "sheet": "：把好幾張圖、照片拼成論文的一張 (a)(b)(c)。每一格可以拖位置、拉大小，也可以加文字、箭頭、比例尺",
                                                                         "settings": "：外觀、資料與輸出、AI 連線…"}[k])

    def _migrate_look(self):
        """v2.141.0 一次性：以前用「預設藍」（預設的那個）的人換成新的預設「液氦」；自己選過別的顏色的不動。⚙ 設定 → 外觀可以換回去。"""
        g = self.gui_settings
        if g.get("look_v2141"):
            return False
        g["look_v2141"] = True
        if str(g.get("theme_base") or "").lower() in ("#eef2f8", "預設藍"):
            g.pop("theme_base", None)
        try:
            ST.save_settings(g)
        except Exception:
            _swallowed()
        return True

    def _migrate_clean_ui(self):
        """v2.76.0 一次性：以前記住「樣式列都展開」「說明卡展開」的，改成新的乾淨版面（都收起來，之後照使用者自己開的記）。"""
        g = self.gui_settings
        if g.get("ui_clean_v276"):
            return False
        g["ui_clean_v276"] = True
        g["style_rows_by"] = {}
        g["style_rows_open"] = []
        g.pop("help_open", None)
        g.pop("rows_one_at_a_time", None)
        try:
            ST.save_settings(g)
        except Exception:
            _swallowed()
        return True

    # ---------------------------------------------------------------- 🔰 簡單 / 🧰 完整（v2.78.0）
    def ui_simple(self):
        """簡單模式：一般人、第一次用的人（使用者 2026-12-18：一般人也要一目瞭然）。
        圖上方圖的設定三顆收進「畫面 ▾」、不顯示「＋ 輔助」、參數只顯示常用的（進階設定收起來）。
        完整模式 = 原本的全部。"""
        return (getattr(self, "gui_settings", None) or {}).get("ui_mode") == "簡單"

    def set_ui_mode(self, mode):
        mode = "簡單" if mode == "簡單" else "完整"
        self.gui_settings["ui_mode"] = mode
        ST.save_settings(self.gui_settings)
        self._adv_session = set()
        self._apply_ui_mode()
        self.status("🔰 簡單模式：只留常用的按鈕和參數（其他在「畫面 ▾」、進階設定）" if mode == "簡單"
                    else "🧰 完整模式：全部的按鈕和參數", "info")
        return mode

    def _apply_ui_mode(self):
        self._place_disp()
        try:
            self._mode_btn.configure(text=self._hdr_text("mode"))
        except (tk.TclError, AttributeError):
            pass
        if hasattr(self, "_icon_btns"):
            self._apply_overflow()
        try:
            self._show_aux()                                  # 「輔助：」有哪幾顆兩種模式不一樣（v2.169.0）；裡面會重排標題下面那幾列
            self._apply_adv()
        except (tk.TclError, AttributeError):
            pass

    def _show_export_row(self, on):
        """「自動重畫」「存圖大小」那兩組：簡單模式不佔地方（存圖的視窗也能改大小；自動重畫關著時留著），參數區多一列。
        這一欄很矮的時候和圖例、顏色一起收在「圖例、顏色、存圖 ▾」（v2.213.0）。"""
        on = on and (not getattr(self, "_mid_is_tight", False) or self._disp_open)
        rows = ((getattr(self, "_autoplot_row", None), on or not self.autoplot_var.get()), (getattr(self, "_export_row", None), on))
        for g, show in rows:
            if g is None:
                continue
            try:
                flow = g.master
                has = any(x is g for x, _r in flow.groups)
                if show and not has:
                    flow.groups.append((g, False))
                elif not show and has:
                    flow.groups = [(x, r) for x, r in flow.groups if x is not g]
                    g.place_forget()
                flow._last = None
                flow.reflow()
            except (tk.TclError, AttributeError):
                _swallowed()

    def _default_ui_mode(self):
        """第一次打開（設定是空的）→ 簡單；已經在用的人 → 完整（照舊）；自我測試 → 完整。"""
        g = self.gui_settings
        if g.get("ui_mode") in ("簡單", "完整"):
            return g["ui_mode"]
        fresh = len([k for k in g if not str(k).startswith("ui_")]) <= 2 and not os.environ.get("LTA_SELFTEST")
        g["ui_mode"] = "簡單" if fresh else "完整"
        return g["ui_mode"]

    FIND_HINT = "🔍 找功能、設定（Ctrl+K）"

    def _find_chars(self):
        """搜尋框要幾個字寬，裡面的提示才寫得完（v2.218.0：以前固定 22，最後的「）」被切掉；每種字型寬度不同，用量的）。"""
        from .widgets import text_width
        f = T.font(10)
        return max(18, -(-(text_width(f, self.FIND_HINT) + T.px(3)) // max(text_width(f, "0"), 1)))

    def _build_find_box(self, parent):
        """標題列的「🔍 找功能」搜尋框（使用者 2026-12-18：功能放在哪，使用者也要能用關鍵字找到）。
        點進去或打字 → 打開 Ctrl+K「我想要…」，打的字帶過去；結果每一項都寫「在：哪一區 › 哪個按鈕」，Shift+Enter 閃一下在哪裡。"""
        var = tk.StringVar(value=self.FIND_HINT)
        # readonly：只是看起來像搜尋框，點了 / 打字都是打開 Ctrl+K（字不會打在這裡；也就沒有游標位置的問題）
        e = ttk.Entry(parent, textvariable=var, width=self._find_chars(), style="Find.TEntry", font=T.font(10), state="readonly",
                      cursor="xterm")
        e.pack(side="left", padx=(10, 0), ipady=1)
        self.find_entry, self._find_var = e, var

        def open_with(text=""):
            var.set(self.FIND_SHORT if getattr(self, "_hdr_compact", False) else self.FIND_HINT)
            try:
                self.root.focus_set()
            except tk.TclError:
                pass
            return self._guide().CommandPalette(self, query=text)

        def on_key(ev):
            ch = getattr(ev, "char", "") or ""
            if ev.keysym in ("Return", "KP_Enter", "Down"):
                open_with("")
                return "break"
            if ch and ch.isprintable():
                open_with(ch)
                return "break"
            return None
        e.bind("<Button-1>", lambda ev: (open_with(""), "break")[1])
        e.bind("<Key>", on_key)
        self._find_open = open_with
        Tooltip(e, "找功能、按鈕、設定、參數在哪裡：打關鍵字（例如 跳點、單位、平移、存圖、Ic、扣背景），"
                   "每一項都寫「在：哪一區 › 哪個按鈕」；Enter 直接做、Shift+Enter 閃一下告訴你在哪裡。"
                   "也可以按 Ctrl+K；不知道從哪開始 → 📘 說明 →「🗺 功能地圖」")
        return e

    KINDS = [("1D", "1D 曲線", "1D"), ("2D:field", "2D 磁場", "2D"), ("2D:gate", "2D 電場 × 電流", "2D"),
             ("2D:dualgate", "2D 電場 × 電場", "2D"), ("2D:none", "2D 其他", "2D")]

    def _build_left(self, parent):
        # 1D / 2D 與外加條件的切換元件（不顯示；畫面上用下面的「量測方式」「圖的種類」操作它們）
        self.segment = Segmented(parent, [("1D", "1D 資料分析", "曲線：IV、VI…"),
                                          ("2D", "2D 資料分析", "色圖：磁場、閘極 × 電流…")], self._on_category)
        self.cond_bar = ChipBar(parent, [("all", "全部", ""), ("field", "⊗ 磁場", ""), ("gate", "⚡ 電場 × 電流", ""),
                                         ("dualgate", "⚡⚡ 電場 × 電場", ""), ("none", "○ 無外加", "")], self._on_condition, "1D")

        def head(text, top):
            tk.Label(parent, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"),     # v2.100.0：區塊標題大一點
                     anchor="w").pack(fill="x", pady=(top, 2))
        hr = tk.Frame(parent, bg=T.CARD)
        hr.pack(fill="x", pady=(0, 2))
        tk.Label(hr, text="① 量測方式", bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"), anchor="w").pack(side="left")
        b = ttk.Button(hr, text="◂ 縮成圖示", style="Small.TButton", command=self.toggle_left_rail)
        b.pack(side="right")
        Tooltip(b, "熟悉之後可以把左欄縮成一排圖示（滑鼠停在圖示上看名稱），中間和右邊就有更多空間")
        self._rail = tk.Frame(parent, bg=T.CARD)          # 縮成圖示時顯示的那一排（平常不顯示）
        self._rail_pages = {}                             # 1D、2D 各一排（_fill_rail）
        self._left_rail = False
        self.probe_bar = ChoiceBar(parent, [("4", "4 點量測", "給 I 量 V", "1D"), ("2", "2 點量測", "給 V 量 I", "1D")],
                                   self._on_probe)
        self.probe_bar.pack(fill="x")
        head("② 圖的種類", 10)
        self.kind_bar = ChoiceBar(parent, [(k, t, "", acc) for k, t, acc in self.KINDS], self._on_kind, vertical=True)
        self.kind_bar.pack(fill="x")
        self.gate_line = tk.Label(parent, text="", bg=T.CARD, fg=T.ACCENTS["2D"]["text"], font=T.font(8, "underline"),
                                  anchor="w", justify="left", cursor="hand2", wraplength=T.px(280))
        self.gate_line.bind("<Button-1>", lambda e: self.edit_gate_roles())
        parent.bind("<Configure>", lambda e: (self.gate_line.configure(wraplength=max(e.width - T.px(10), 120)),
                                              self.kind_bar.set_wrap(e.width - T.px(30)),
                                              self.probe_bar.set_wrap(e.width // 2 - T.px(24))), add="+")
        self._kind_anchor = self.kind_bar
        self.apply_left_compact()                       # v2.98.0：矮螢幕 → 量測方式、圖的種類改成一行的小標籤
        tk.Label(parent, text="③ 分析功能", bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"),
                 anchor="w").pack(fill="x", pady=(12, 0))
        tk.Label(parent, text="常用在上面；變淡的功能不支援目前選取的資料", bg=T.CARD, fg=T.NOTE,
                 font=T.font(8), anchor="w").pack(fill="x")
        sf = ScrollFrame(parent)
        sf.pack(fill="both", expand=True, pady=(2, 0))
        self.features = FeatureList(sf.body, self._on_feature)
        self.features.pack(fill="both", expand=True)
        self._feature_scroll = sf

    # ---------------------------------------------------------------- v2.98.0：量測方式、圖的種類精簡（一行的小標籤）
    def left_compact(self):
        """設定 left_compact：True / False；沒設 = 自動（矮螢幕精簡）。"""
        v = self.gui_settings.get("left_compact")
        return self._small_screen() if v is None else bool(v)

    def apply_left_compact(self, on=None):
        on = self.left_compact() if on is None else bool(on)
        for bar in (getattr(self, "probe_bar", None), getattr(self, "kind_bar", None)):
            if bar is not None:
                bar.set_compact(on)
        return on

    def set_left_compact(self, on):
        self.gui_settings["left_compact"] = None if on is None else bool(on)
        ST.save_settings(self.gui_settings)
        return self.apply_left_compact()

    # ---------------------------------------------------------------- 左欄縮成一排圖示
    def _left_min(self):
        return T.px(50) if getattr(self, "_left_rail", False) else T.px(270)

    def toggle_left_rail(self):
        if getattr(self, "_focus", None):
            self.toggle_focus()
        self._auto_rail = False                         # 自己按的：不再自動切換
        self._set_left_rail(not self._left_rail)
        self.gui_settings["left_rail"] = self._left_rail
        ST.save_settings(self.gui_settings)

    # ---------------------------------------------------------------- v2.80.0：欄寬照視窗寬度自動調整
    PLOT_MIN_FRAC = 0.5          # 圖至少佔視窗寬度的一半
    PLOT_BIG_FRAC = 0.6          # v2.163.0「⤢ 圖放大」（預設開）：至少六成 → 1600、1920 寬的螢幕左欄也會縮成圖示

    def big_plot(self):
        return bool(self.gui_settings.get("big_plot", True))

    def set_big_plot(self, on=None):
        """「畫面 ▾ → ⤢ 圖放大」：開 = 左欄縮成圖示、視窗不高時結果卡收成一行；關 = 回到以前的樣子。"""
        on = (not self.big_plot()) if on is None else bool(on)
        self.gui_settings["big_plot"] = on
        self.gui_settings.pop("left_rail", None)                 # 以前自己收過、展開過左欄的：照這次按的
        ST.save_settings(self.gui_settings)
        if getattr(self, "_focus", None):
            self.toggle_focus()
        if on:
            self.auto_width()
        elif self._left_rail:
            self._auto_rail = False
            self._set_left_rail(False)
        self._compact_auto_last = None
        self._relayout_head()
        self._schedule_layout()
        self.status("圖放大：左欄縮成圖示（按 » 展開）" if on else "回到原本的大小：左欄展開；窄的視窗還是會自動縮", "ok")
        return on

    def _schedule_auto_width(self):
        if os.environ.get("LTA_SELFTEST") and not getattr(self, "_auto_width_test", False):
            return
        job = getattr(self, "_auto_width_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self._auto_width_job = self.root.after(400, self.auto_width)
        except tk.TclError:
            pass

    def auto_width(self, width=None):
        """視窗窄（筆電 1366 寬、125% 縮放）：左欄自動縮成圖示、中欄變窄，讓圖至少佔一半寬度；
        視窗變寬再把左欄展開（只恢復自動縮的；自己按「◂ 縮成圖示」的照你的）。回傳做了什麼（測試用）。"""
        self._auto_width_job = None
        if getattr(self, "_focus", None) or not self.gui_settings.get("auto_width", True):
            return ""
        try:
            W = int(width or self.root.winfo_width())
            a, b = self._main_paned.get_sash(0), self._main_paned.get_sash(1)
        except (tk.TclError, TypeError, ValueError):
            return ""
        if not W or W < 400 or not a or not b:
            return ""
        want = int(W * (self.PLOT_BIG_FRAC if self.big_plot() else self.PLOT_MIN_FRAC))
        done = ""
        # 自己按過「»」展開左欄的（left_rail 記成 False）：照你的，不再自動縮（v2.163.0；以前視窗一動又縮回去）
        if W - b < want and not self._left_rail and "left_rail" not in self.gui_settings:
            self._set_left_rail(True)                     # 1) 左欄縮成圖示
            self._auto_rail = True
            done = "rail"
            try:
                self.root.update_idletasks()
                a, b = self._main_paned.get_sash(0), self._main_paned.get_sash(1)
            except (tk.TclError, TypeError):
                return done
        elif (getattr(self, "_auto_rail", False) and self._left_rail
              and W - b - (getattr(self, "_left_width", None) or T.px(300)) + T.px(74) >= want):
            self._auto_rail = False                       # 視窗夠寬了：展開回來
            self._set_left_rail(False)
            return "unrail"
        if a and b and W - b < want:                      # 2) 中欄變窄（至少留 380）
            nb = max(a + T.px(380), W - want)
            if nb < b:
                self._main_paned.set_sash(1, nb)
                done = (done + "+mid") if done else "mid"
        if done:
            self.status("左欄先縮成圖示、中欄變窄，讓圖大一點（按 » 展開，或「畫面 ▾」關掉「圖放大」）" if self.big_plot() else
                        "視窗比較窄：左欄先縮成圖示、中欄變窄，圖至少佔一半寬度（⚙ 設定 →「外觀」可以關掉；視窗變寬會展開回來）", "info")
        return done

    # ---------------------------------------------------------------- v2.80.0：中欄「資料」「參數」一鍵放大
    def mid_focus(self, which=None):
        """which = "list"（run 清單用整個中欄，參數收成一行）、"params"（參數用整個中欄）、None（回到原本的）。
        再按一次同一個 = 回到原本的。回傳現在的狀態。"""
        vp = getattr(self, "_mid_paned", None)
        if vp is None:
            return None
        cur = getattr(self, "_mid_focus", None)
        if which == cur:
            which = None
        data, prm = self._mid_panes
        try:
            h = int(vp.winfo_height() or 0)
        except (tk.TclError, TypeError):
            h = 0
        if cur is None and which is not None:
            self._mid_saved = vp.get_sash(0)
        try:
            if which is None:
                vp.paneconfigure(data, minsize=T.px(150))
                vp.paneconfigure(prm, minsize=T.px(260))
                pos = getattr(self, "_mid_saved", None)
                if pos:
                    vp.set_sash(0, pos)
            else:
                small = T.px(34)
                vp.paneconfigure(data, minsize=small)
                vp.paneconfigure(prm, minsize=small)
                if h > 2 * small:
                    vp.set_sash(0, h - small if which == "list" else small)
        except tk.TclError:
            pass
        self._mid_focus = which
        for key, btn in (getattr(self, "_mid_btns", None) or {}).items():
            try:
                btn.configure(text="⇲ 還原" if which == key else "⇱ 放大")
            except tk.TclError:
                pass
        self.status({"list": "run 清單用整個中欄（參數收成一行；再按一次「⇲ 還原」）",
                     "params": "參數用整個中欄（清單收成一行；再按一次「⇲ 還原」）"}.get(which, "中欄回到原本的分配"), "info")
        return which

    def _set_left_rail(self, on):
        on = bool(on)
        if on == self._left_rail:
            return
        left, pw = self._left_inner, self._main_paned
        left_o = self._panes_lmr[0]
        a, b = pw.get_sash(0), pw.get_sash(1)
        gap = (b - a) if a and b else None
        if on:
            self._left_saved = []
            for w in left.pack_slaves() or []:
                if w is self._rail:
                    continue
                try:
                    info = dict(w.pack_info())
                except tk.TclError:
                    continue
                info.pop("in", None)
                self._left_saved.append((w, info))
                w.pack_forget()
            if a:
                self._left_width = a
            self._left_rail = True
            self._rail.pack(fill="both", expand=True)
            width = T.px(74)
            self._fill_rail()
        else:
            self._rail.pack_forget()
            self._left_rail = False
            for w, info in getattr(self, "_left_saved", []):
                try:
                    w.pack(**info)
                except tk.TclError:
                    pass
            width = getattr(self, "_left_width", None) or T.px(300)
            self._update_conditions()
        try:
            pw.paneconfigure(left_o, minsize=self._left_min())
        except tk.TclError:
            pass

        def put():
            pw.set_sash(0, width)
            if gap:
                pw.set_sash(1, width + gap)
        if not getattr(self, "_focus", None):
            self.root.after(20, put)

    def _feature_tiles(self):
        """現在能用的功能一格一格：[dict(名稱、短名稱、哪一組、圖示、選著、變淡、點了做什麼…)]。圖示那一排、標題下面的「在哪裡」（crumb）共用。"""
        from ..core.flow import merge_map, rail_label
        cards, mmap, done, feats = getattr(self.features, "cards", {}) or {}, merge_map(), set(), []
        for a in self._feature_items():
            c = cards.get(a.name)
            if c is None or id(c) in done:                 # 和展開時的清單一樣：相近的功能一格（合起來的卡片）
                continue
            done.add(id(c))
            names = list(c.get("members") or [a.name])
            title = c.get("merged") or a.name
            glyph, lab = rail_label(self.category, title, a.icon)
            opts = dict(mmap[names[0]][2]) if len(names) > 1 else {}
            feats.append(dict(text=glyph, label=lab, group=a.group, pic=IC.feature(self.category, title), size=12, name=title, names=names, on=self.features.selected in names,
                              dim=not c.get("enabled", True), cmd=self._rail_pick(names, opts) if opts else lambda n=a.name: self.features.select(n),
                              tip=f"{title}：{'、'.join(opts.get(n, n) for n in names)}\n點一下打開；已經打開時再點一下選別的" if opts else
                              f"{a.title(self.probe)}\n{(a.help or '').split('。')[0]}"))
        return feats

    def _fill_rail(self):
        """左欄縮成圖示的那一排。v2.172.0：以前每點一筆資料就整排拆掉重建四十幾個元件（Windows 上建一個元件要 1 ms 以上），
        現在同一排留著（1D、2D 各一排），只有「選著」「變淡」不一樣的那幾格重畫。"""
        if not getattr(self, "_left_rail", False) or not hasattr(self, "features"):
            return
        acc = T.ACCENTS.get(self.category, T.ACCENTS["1D"])
        pr, cur = getattr(self, "probe", "4"), self._current_kind()
        top = [dict(text="»", tip="展開左欄（量測方式、圖的種類、功能清單）", size=12, cmd=self.toggle_left_rail),
               dict(text="4P" if pr == "4" else "2P", label="4 點" if pr == "4" else "2 點", pic="p4" if pr == "4" else "p2", size=10,
                    tip=f"量測方式：{'4 點（給 I 量 V）' if pr == '4' else '2 點（給 V 量 I）'}，點一下切換", cmd=lambda: self.probe_bar.select("2" if self.probe == "4" else "4"))]
        for key, title, _a in self.KINDS:
            item = getattr(self.kind_bar, "items", {}).get(key) or {}
            if not item.get("visible", True):
                continue
            glyph, lab = {"1D": ("∿", "1D 曲線"), "2D:field": ("⊗", "磁場"), "2D:gate": ("⚡", "閘極"), "2D:dualgate": ("⚡²", "雙閘極"),
                          "2D:none": ("○", "其他 2D")}[key]
            top.append(dict(text=glyph, label=lab, pic=IC.KIND.get(key), size=11, tip=f"圖的種類：{title}", on=key == cur, dim=bool(item.get("dim")),
                            cmd=lambda k=key: self.kind_bar.select(k)))
        feats = self._feature_tiles()
        if not feats and self._feature_items():             # 換 1D ↔ 2D 換到一半：功能清單還是另一種的，換好會再叫一次
            return
        shape = (T.CARD, T.TEXT, T.px(100), T.font(8), acc["main"], acc["soft"], IC.on(),
                 tuple((d["text"], d.get("label"), d.get("pic"), d["tip"]) for d in top), tuple((d["name"], d["text"], d["label"], d["pic"], d["tip"], d["group"]) for d in feats))
        pages = self._rail_pages
        page = pages.get(self.category)
        for k, q in pages.items():
            if k != self.category and q["frame"].winfo_manager():
                q["frame"].pack_forget()
        if page is None or page["shape"] != shape:
            if page is not None:
                page["frame"].destroy()
            fr = tk.Frame(self._rail, bg=T.CARD)
            page = pages[self.category] = dict(shape=shape, frame=fr, looks=[])
            for d in top:
                page["looks"].append(self._rail_tile(fr, d, acc)[1])
            tk.Frame(fr, bg=T.BORDER, height=1).pack(fill="x", pady=4)
            sf = ScrollFrame(fr)
            sf.pack(fill="both", expand=True)
            sf.canvas.bind("<Configure>", lambda e: self.root.after_idle(self._rail_see), add="+")      # 剛出現、視窗變高變矮：那時候才知道放得下幾格
            page["items"], page["scroll"], group = {}, sf, None
            for d in feats:
                if d["group"] != group:                    # v2.186.0：一長排圖示中間寫「看圖」「找 Ic」「比較」…，和展開的清單同一組
                    group = d["group"]
                    tk.Label(sf.body, text=str(group).partition("（")[0], bg=T.CARD, fg=T.NOTE, font=T.font(7, "bold")).pack(fill="x", pady=(T.px(7), T.px(1)))
                page["items"][d["name"]], look = self._rail_tile(sf.body, d, acc)
                page["looks"].append(look)
        for look, d in zip(page["looks"], top + feats):
            look(bool(d.get("on")), bool(d.get("dim")))
        if not page["frame"].winfo_manager():
            page["frame"].pack(fill="both", expand=True)
        self._rail_items = page["items"]
        self.root.after_idle(self._rail_see)

    def _rail_see(self):
        """選著的功能捲到看得見的地方（v2.180.0：以前從別的地方換到排在下面的功能，圖示那一排停在上面，只露出一條邊）。"""
        page = self._rail_pages.get(self.category)
        fr = (page or {}).get("items", {}).get(next((d for d in (page or {}).get("items", {}) if self._rail_holds(d)), None))
        if fr is None or not self._left_rail:
            return
        try:
            cv = page["scroll"].canvas
            total, view = page["scroll"].body.winfo_height(), cv.winfo_height()
            y, h = fr.winfo_y(), fr.winfo_height()
            top = cv.canvasy(0)
            if total <= view or h < 2 or (y >= top and y + h <= top + view):
                return
            cv.yview_moveto(max(0.0, min((y - view / 2 + h / 2) / total, 1.0)))
        except tk.TclError:
            pass

    def _rail_holds(self, name):
        """圖示那一格是不是現在的功能（合起來的卡片：裡面任何一個都算）。"""
        now, cards = self.features.selected, getattr(self.features, "cards", {}) or {}
        return name == now or any((c.get("merged") or n) == name and now in (c.get("members") or [n]) for n, c in cards.items())

    def _rail_pick(self, names, opts):
        """合起來的那一格：點一下打開；已經打開時再點一下，跳出選單選別的。"""
        def cmd(fr):
            if self.features.selected not in names:
                c = (getattr(self.features, "cards", {}) or {}).get(names[0]) or {}
                self.features.select(c.get("active") or names[0])
                return
            m = tk.Menu(self.root, tearoff=0)
            for n in names:
                m.add_command(label=("✓ " if n == self.features.selected else "　 ") + opts.get(n, n), command=lambda n_=n: self.features.select(n_))
            try:
                m.tk_popup(fr.winfo_rootx() + fr.winfo_width(), fr.winfo_rooty())
            finally:
                m.grab_release()
        cmd._rail_menu = True
        return cmd

    def _rail_tile(self, master, d, acc):
        """一格：圖示 + 下面的短名稱（v2.135.0，不用滑過去就認得出來），整格都可以點。回傳 (框, look(選著, 變淡))；look 沒變就什麼都不做。"""
        text, label, pic, cmd = d["text"], d.get("label", ""), d.get("pic"), d["cmd"]
        fr = tk.Frame(master, bg=T.CARD, cursor="hand2")
        fr._lta_rail = label or text
        now = [None]
        if pic and IC.on():                                # v2.141.0：自己畫的圖示＋短名稱；選到的是整塊主色（圓角），一眼看得到現在在哪
            fr.pack(fill="x", pady=T.px(1))
            w, h = T.px(54), T.px(48)
            cv = tk.Canvas(fr, width=w, height=h, bg=T.CARD, highlightthickness=0, bd=0, cursor="hand2")
            cv.pack()
            parts = [cv]

            def plate(fill):
                cv.delete("plate")
                if fill:
                    cv.create_image(0, 0, image=skin.pill(cv, w, h, fill, T.CARD, r=T.px(10)), anchor="nw", tags="plate")
                    cv.tag_lower("plate")

            def look(on, dim):
                if now[0] == (on, dim):
                    return
                now[0] = (on, dim)
                cv.delete("all")
                img = IC.image(cv, pic, 22, T.FAINT if dim else acc["on"] if on else T.TEXT, None if on or dim else acc["main"], 0.30 if on else 0.34)
                cv.create_image(w // 2, T.px(17), image=img)
                cv.create_text(w // 2, T.px(38), text=label or text, fill=T.FAINT if dim else acc["on"] if on else T.MUTED, font=T.font(8, "bold" if on else "normal"))
                plate(acc["main"] if on else None)
            cv.bind("<Enter>", lambda e: None if now[0][0] else plate(acc["soft"]), add="+")
            cv.bind("<Leave>", lambda e: None if now[0][0] else plate(None), add="+")
        else:
            fr.pack(fill="x", pady=1)
            a = tk.Label(fr, text=text, font=T.font(d.get("size", 14), "bold"), width=3, pady=0 if label else 3, cursor="hand2")
            a.pack(fill="x")
            b = tk.Label(fr, text=label, pady=0, cursor="hand2") if label else None
            if b is not None:
                b.pack(fill="x", pady=(0, T.px(2)))
            parts = [w_ for w_ in (fr, a, b) if w_ is not None]

            def look(on, dim):
                if now[0] == (on, dim):
                    return
                now[0] = (on, dim)
                bg = acc["soft"] if on else T.CARD
                fr.configure(bg=bg)
                a.configure(bg=bg, fg=T.BORDER if dim else (acc["text"] if on else acc["main"]))
                if b is not None:
                    b.configure(bg=bg, fg=T.FAINT if dim else (acc["text"] if on else T.MUTED), font=T.font(8, "bold" if on else "normal"))
        for x in parts:
            x.bind("<Button-1>", lambda e: cmd(fr) if getattr(cmd, "_rail_menu", False) else cmd())
            Tooltip(x, d["tip"])
        return fr, look

    def _build_middle(self, parent):
        vp = Paned(parent, orient="vertical")
        vp.configure(bg=T.CARD)
        vp.pack(fill="both", expand=True)
        self._mid_paned = vp
        data = tk.Frame(vp, bg=T.CARD)
        prm = tk.Frame(vp, bg=T.CARD)
        data._lta_region, prm._lta_region = "list", "params"
        vp.add_pane(data, stretch=True, minsize=T.px(150))
        vp.add_pane(prm, stretch=True, minsize=T.px(260))
        self._mid_panes = (data, prm)
        vp.bind("<ButtonRelease-1>", lambda e: self.root.after_idle(self._mid_dragged), add="+")
        vp.bind("<Configure>", lambda e: self._mid_resized(e) if e.widget is vp else None, add="+")
        self._mid_btns = {}

        def big_btn(parent, key):                    # v2.80.0：⇱ 放大（清單或參數用整個中欄）
            lb = tk.Label(parent, text="⇱ 放大", bg=T.CARD, fg=T.NOTE, font=T.font(8), cursor="hand2")
            lb.bind("<Button-1>", lambda e: self.mid_focus(key))
            Tooltip(lb, "這一區用整個中欄（另一區收成一行），小螢幕好用；再按一次還原。也可以點兩下標題")
            self._mid_btns[key] = lb
            return lb

        # ---- 資料 ----
        row, _t = section_title(data, "資料", "☰", T.MUTED)
        row.pack(fill="x")
        big_btn(row, "list").pack(side="right", padx=(6, 0))
        for w_ in (row, _t):
            w_.bind("<Double-Button-1>", lambda e: self.mid_focus("list"))
        self.count_chip = Chip(row, "")
        self.count_chip.pack(side="right")
        self.count_chip.configure(cursor="hand2")
        self.count_chip.bind("<Button-1>", lambda e: self.toggle_only_selected())
        Tooltip(self.count_chip, lambda: (self.selection_summary() + "\n" if self.selection_summary() else "") + (
                "點一下回到全部的 run" if getattr(self, "_only_sel", None) is not None else
                "點一下「只看選取」：清單只列選取的 run，檢查有沒有選錯（取消選取的還留著，可以再選回來）"))
        self._list_head = row
        fr = tk.Frame(data, bg=T.CARD)
        fr.pack(fill="x", pady=(8, 2))
        IC.lead(tk.Label(fr, bg=T.CARD, fg=T.MUTED, font=T.font(10), padx=0, bd=0), "search", "⌕", size=13).pack(side="left")
        self.filter_var = tk.StringVar()
        self._filter_entry = ttk.Entry(fr, textvariable=self.filter_var, width=7)    # v2.124.0：要的寬度小一點（照樣填滿剩下的空間），右邊的 🏷、方向選單才不會被擠掉
        self._filter_entry.pack(side="left", fill="x", expand=True, padx=(4, 0))
        search_tip = ("搜尋的寫法：\n"
                      "・文字：名稱裡有這段字，例如 T_1.6K、I+_1、By\n"
                      "・261, 289-290, 316：run 編號（逗號或空白分開）→ 按 Enter 全部選起來疊圖，Ctrl+Enter 加到已經選的\n"
                      "・BG=20、BG=-20..20、BG=-20~0、TG=..0、TG=500mV：名稱裡的閘極電壓（單位自動換算）\n"
                      "・T=1..2、T=40..60mK：溫度範圍；T=0.35|0.8|1.6：其中一個就算\n"
                      "・好幾個條件用空白分開 = 全部都要符合\n"
                      "・按 ↓ 叫出最近用過的搜尋（按 Enter 或離開搜尋框時記住）")
        Tooltip(self._filter_entry, search_tip)
        from . import textdress as TXD
        TXD.Blank(self._filter_entry, self.filter_var, "編號、名稱、溫度")
        self.filter_var.trace_add("write", lambda *a: self._filter_typed())
        self._filter_entry.bind("<Down>", lambda e: (self.show_search_history(), "break")[1])
        for k_ in ("Return", "KP_Enter"):                    # v2.140.0：Enter = 找到的全部選起來疊圖、Ctrl+Enter = 加到已選的
            self._filter_entry.bind(f"<{k_}>", lambda e: (pickbar.pick(self), "break")[1])
            self._filter_entry.bind(f"<Control-{k_}>", lambda e: (pickbar.pick(self, add=True), "break")[1])
        self._filter_entry.bind("<Escape>", lambda e: (self.filter_var.set(""), "break")[1])
        self._filter_entry.bind("<FocusIn>", lambda e: pickbar._focus(self, True), add="+")
        self._filter_entry.bind("<FocusOut>", lambda e: pickbar._focus(self, False), add="+")
        self.root.bind("<Control-f>", lambda e: (self.focus_search(), "break")[1])
        self._filter_entry.bind("<FocusOut>", lambda e: self._remember_search(), add="+")
        self._clear_x = tk.Label(fr, text="✕", bg=T.CARD, fg=T.MUTED, font=T.font(10), cursor="hand2", padx=T.px(4))      # 有字才出現
        self._clear_x.bind("<Button-1>", lambda e: (self.filter_var.set(""), self._filter_entry.focus_set()))
        Tooltip(self._clear_x, "清掉搜尋（Esc）：清單回到全部，選的那幾筆留著")
        self._pick_btn = ttk.Button(fr, text="▾", style="Small.TButton", width=0, command=self.show_search_history)
        self._pick_btn.pack(side="left", padx=(2, 0))
        Tooltip(self._pick_btn, "▾ 選過的組合：記住現在選的這幾筆（可以取名字）、最近選過的幾組、最近的搜尋")
        side = self._search_side = tk.Frame(fr, bg=T.CARD)       # 這些篩選放一起：點進搜尋框時先讓開（pickbar.widen）
        side.pack(side="left")
        self._mark_cks = {}
        for w_ in (fr, side):                             # v2.166.0：放不下就把「只看」「藏」兩個字拿掉（只剩 ⭐、✗），右邊的方向選單才不會被切掉一半
            w_.bind("<Configure>", lambda e: pickbar.fit_side(self), add="+")
        # ⭐ / ✗：挑資料用（點清單最左邊那格、或選好後按 S / X）；只看 ⭐、藏起 ✗
        self.only_star_var = tk.BooleanVar(value=False)
        self.hide_x_var = tk.BooleanVar(value=False)
        b = self._mark_cks["star"] = ttk.Checkbutton(side, text="只看 ⭐", variable=self.only_star_var, command=self._on_mark_filter)
        b.pack(side="left", padx=(6, 0))
        Tooltip(b, "只列出標了 ⭐ 的 run（點清單最左邊那格，或選好後按 S 標星號）")
        b = self._mark_cks["x"] = ttk.Checkbutton(side, text="藏 ✗", variable=self.hide_x_var, command=self._on_mark_filter)
        b.pack(side="left", padx=(4, 0))
        self._date_filter = None                         # v2.77.0：📅 只看某幾天（大的資料庫一開只列最近 7 天）
        self._date_auto = False                          # 是軟體自己篩的（剛開大的資料庫），不是他點的
        self._day_making = False                         # 正在排那幾天的小圖
        self._date_btn = ttk.Button(side, text="📅", style="Small.TButton", width=0, command=self.date_menu)
        self._date_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._date_btn, lambda: "📅 月曆：有量的日子有顏色，量越多越深；點一天只看那天，拖過去 = 一段，也有最近 3 / 7 天。鍵盤：方向鍵、Enter、Esc。"
                                        f"超過 {self.BIG_DB} 筆的大資料庫一開只列最近 7 天，背景也只先讀那幾天的資料。目前："
                                        + self.date_filter_text())
        self._group_filter = None                        # v2.124.0：🏷 只看某一組（第幾次降溫、標籤）
        self._group_btn = ttk.Button(side, text="🏷", style="Small.TButton", width=0, command=self.group_menu)
        self._group_btn.pack(side="left", padx=(4, 0))
        # v2.149.0：清單要顯示哪些欄（以前只有在欄位標題上按右鍵，沒有人知道；使用者 2026-12-25「點數等等也要顯示出來」）
        self._cols_btn = ttk.Button(side, text="⊞", style="Small.TButton", width=0, command=self.tree_cols_popup)
        self._cols_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._cols_btn, lambda: "⊞ 清單要顯示哪些欄：點數、每步（掃描的間隔）、時間、量了多久、標籤、降溫…勾了就一直顯示。"
                                        "現在顯示：" + "、".join(self._tree_heads.get(c, c) for c in (getattr(self, "_tree_shown", None) or [])
                                                             if c not in ("mk", "run", "name"))
                                        + ("；視窗太窄先收起來的：" + "、".join(self._tree_heads.get(c, c) for c in self._tree_hidden)
                                           if getattr(self, "_tree_hidden", None) else ""))
        Tooltip(self._group_btn, lambda: "🏷 只看某一組：這一類的 run 依樣品（接點）、「第幾次降溫」和「標籤」各有幾筆，點一個就只列那一組"
                                         "（標籤在 run 上按右鍵「🏷 標籤…」加；降溫次數要先設定冷凍機 log）。目前：" + self.group_filter_text())
        self.dir_var = tk.StringVar(value=self.DIR_FILTERS[0])     # 只看 B⊥ / 只看 B∥（有 x/y/z 磁場的資料庫才出現）
        self._dir_cb = ttk.Combobox(side, textvariable=self.dir_var, values=list(self.DIR_FILTERS), state="readonly",
                                    width=8, font=T.font(9))
        self._dir_cb.bind("<<ComboboxSelected>>", lambda e: self._fill_tree())
        Tooltip(self._dir_cb, lambda: "磁場方向：只看垂直樣品（B⊥，out-of-plane）或只看平行樣品（B∥，in-plane）的量測；"
                                      f"依樣品的 holder（目前 {self.holder()}，有分段時照每一段）。沒有 x / y / z 磁場的 run 會藏起來")
        Tooltip(b, "藏起打 ✗ 的 run（壞掉、中斷、不要的量測；選好後按 X 打叉）")
        # 只放最常用的兩個例子（1366 寬也放得下）；其他寫法在滑鼠提示，太窄時換行而不是被切掉
        self._search_ex_text = "打 run 編號（261, 289-290）、名稱或 T=1..2，按 Enter 就全部選起來疊圖　（其他寫法：滑鼠移到搜尋框）"
        ex = tk.Label(data, text=self._search_ex_text, bg=T.CARD, fg=T.NOTE,
                      font=T.font(8), anchor="w", justify="left")
        self._search_ex = ex
        self._search_row = fr
        Tooltip(ex, search_tip)                          # 這一行只有打錯的時候出現（v2.216.0）；平常的寫法、可以點的條件在 condchips
        condchips.build(self, data)                      # v2.216.0：這個檔案裡真的有的溫度、磁場、閘極，點一下只看那幾筆
        pickbar.build(self, data)                        # v2.140.0：找到幾筆 · 疊圖 · 加到已選的
        one_line(ex)                                    # v2.85.0：範例只佔一行（看不懂的條件才展開成完整的警告）
        self._build_holder_bar(data)                    # 🧲 樣品放在哪一種 holder（有磁場資料、還沒回答時才出現）
        from . import device_ui
        device_ui.build(self, data)                       # v2.166.0：一個資料庫好幾個樣品時才出現（依接點分）
        channels_ui.build_bar(self, data)                 # 🔌 主要的軸認不出來時才出現（v2.130.0）
        tf = tk.Frame(data, bg=T.CARD)
        tf.pack(fill="both", expand=True, pady=(4, 0))
        self._tree_frame = tf
        # run 在最左邊、緊接著點數（判斷量測有沒有中斷）；自訂顏色的 run 整列文字用那個顏色
        cols = ("mk", "run", "pts", "mode", "T", "B", "gv", "rng", "step", "rng2", "snap", "time", "name", "dur", "tags", "cd", "sh")
        heads = ("★", "run", "點數", "量測", "T (K)", "磁場", "閘極 (V)", "掃描範圍", "每步", "I 範圍", "儀器設定", "時間", "實驗描述",
                 "量了多久", "標籤", "降溫", "偏移 (mT)")
        widths = tuple(T.px(w) for w in (26, 46, 56, 74, 50, 84, 80, 112, 64, 96, 96, 88, 250, 64, 110, 56, 64))
        self.tree = keysel.RunTree(tf, columns=cols, show="headings", selectmode="extended", style="Runs.Treeview")
        for c, hd, w in zip(cols, heads, widths):
            self.tree.heading(c, text=hd, command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width=w if c != "name" else T.px(420), minwidth=T.px(40), stretch=False,
                             anchor="w" if c in ("name", "mode", "time") else ("center" if c == "mk" else "e"))
        self.tree.column("mk", minwidth=T.px(22))
        self._tree_heads = dict(zip(cols, heads))
        for c, w in (self.gui_settings.get("tree_widths") or {}).items():   # v2.80.0：自己拉過的欄寬
            if c in cols and c != "name":
                try:
                    self.tree.column(c, width=int(w) + (0 if self.gui_settings.get("tree_pad") else 2 * T.px(3)))
                except (tk.TclError, TypeError, ValueError):
                    pass
        self.gui_settings["tree_pad"] = 1                      # v2.213.0：格子左右多留一點，以前拉過的欄寬加一次
        self.tree.bind("<ButtonRelease-1>", self._remember_col_widths, add="+")
        if self.gui_settings.get("tree_sort"):                             # v2.80.0：上次的排序
            try:
                c_, d_ = self.gui_settings["tree_sort"]
                if c_ in cols:
                    self._sort = (c_, bool(d_))
            except (TypeError, ValueError):
                pass
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(tf, orient="horizontal", command=self.tree.xview)
        from . import dayrail, setrail
        sets = self._set_rail = setrail.Rail(self, tf, self.tree)      # v2.224.0：同一次量測的框在一起（沒有的檔案不出現）
        rail = self._day_rail = dayrail.Rail(self, tf, self.tree)      # v2.216.0：左邊照日期分段（量了兩天以上才出現）
        self.tree.configure(yscrollcommand=lambda *a_: (sb.set(*a_), self._place_seg_marks(), rail.paint(), sets.paint(), self._key_sel.place()),
                            xscrollcommand=hsb.set)
        self.tree.bind("<Configure>", lambda e: self._place_seg_marks(), add="+")
        self.tree.grid(row=0, column=2, sticky="nsew")
        sb.grid(row=0, column=3, sticky="ns")
        hsb.grid(row=1, column=2, sticky="ew")          # 描述太長時可以左右捲動
        tf.rowconfigure(0, weight=1)
        tf.columnconfigure(2, weight=1)
        self.tree.tag_configure("odd", background=T.STRIPE)
        self.tree.tag_configure("crossed", foreground=T.FAINT)
        for m, col in T.MODE_COLORS.items():
            self.tree.tag_configure(f"m_{m}", foreground=col)
        self.tree.tag_configure("empty", foreground=T.FAINT)       # v2.150.0：還沒有資料點的 run（放在量測方式的顏色後面 = 蓋過它）
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Control-a>", lambda e: (self._select_all(), "break")[1])
        for key, step in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -10), ("<Next>", 10)):
            self.tree.bind(key, lambda e, d=step: self._nav_runs(d))
        for key, step in (("<Up>", -1), ("<Down>", 1)):
            self.root.bind(key, lambda e, d=step: self._nav_from_anywhere(e, d), add="+")
        self.tree.bind("<Home>", lambda e: self._nav_runs(-10 ** 6))
        self.tree.bind("<End>", lambda e: self._nav_runs(10 ** 6))
        self._key_sel = keysel.KeySelect(self, self.tree)      # v2.216.0：Shift／Ctrl＋↑↓ 多選、空白鍵拿掉一筆
        self.tree.bind("<Button-1>", self._tree_click_mark, add="+")
        self.tree.bind("<Button-1>", lambda e: pickbar.click_add(self, e), add="+")     # 「＋ 點選累加」
        for key, mark in (("s", "star"), ("x", "x"), ("S", "star"), ("X", "x")):
            self.tree.bind(f"<KeyPress-{key}>", lambda e, m=mark: (self.toggle_run_mark(m), "break")[1])
        self.tree.bind("<Double-1>", self._tree_double, add="+")
        self.tree.bind("<F2>", lambda e: (self.edit_run_labels(), "break")[1])
        self.tree.bind("<Button-3>", self._tree_menu)
        self.tree.bind("<Button-2>", self._tree_menu)
        self.tree.bind("<Motion>", self._tree_motion, add="+")
        self.tree.bind("<Configure>", self._schedule_fit_tree, add="+")
        self._row_tip = RowTip(self.tree, self._row_tip_text, ahead=self._thumb_ahead)
        # v2.75.1（使用者 2026-12-17「實驗描述因為排版看不到完整資訊」）：清單下面一行寫完整的實驗描述（滑鼠指的那筆，不然選的第一筆），會自己換行
        self.desc_line = tk.Label(data, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left",
                                  width=1, cursor="hand2")
        self.desc_line.pack(fill="x", pady=(2, 0))
        self.desc_line.bind("<Configure>", lambda e: self.desc_line.configure(wraplength=max(e.width - T.px(4), 120)),
                            add="+")
        self.desc_line.bind("<Button-1>", lambda e: self._copy_desc_line(), add="+")
        Tooltip(self.desc_line, "完整的實驗描述（清單那一欄放不下的也看得到）；點一下複製")
        self.tree.bind("<Leave>", lambda e: self._show_desc(None), add="+")
        bf = tk.Frame(data, bg=T.CARD)
        bf.pack(fill="x", pady=(6, 4))
        self._list_tail = (self.desc_line, bf)               # 放不下時先讓出來的（和以前一樣）
        ttk.Button(bf, text="全選", style="Small.TButton", command=self._select_all).pack(side="left")
        ttk.Button(bf, text="清除", style="Small.TButton", command=self._clear_sel).pack(side="left", padx=4)
        self.click_add_var = tk.BooleanVar(value=False)
        cab = ttk.Checkbutton(bf, text="點選累加", variable=self.click_add_var)
        cab.pack(side="left", padx=(0, 4))
        Tooltip(cab, "勾起來：在清單上點一下就加選，再點一下取消那一筆，不用一直按 Ctrl。"
                     "用鍵盤：Shift＋↑／↓ 連著選，Ctrl＋↑／↓ 再加一筆，空白鍵拿掉現在這一筆。"
                     "要選很多筆：在搜尋框打 run 編號（261, 289-290, 316）按 Enter 更快")
        self.color_btn = ttk.Button(bf, text="● 顏色", style="Small.TButton",
                                    command=lambda: self._color_menu_at(self.color_btn))
        self.color_btn.pack(side="left")
        self.dedup_btn = ttk.Button(bf, text="⧉ 同溫度留一筆", style="Small.TButton",
                                    command=lambda: self._dedup_menu(self.dedup_btn))
        self.dedup_btn.pack(side="left", padx=4)
        self.load_chip = Chip(self._list_head, "")
        self.load_chip.pack(side="right", padx=(0, 6))
        self._load_tip_text = ""
        Tooltip(self.load_chip, lambda: self._load_tip_text or "背景讀取每一筆的範圍與縮圖")

        # ---- 參數 ----
        head = tk.Frame(prm, bg=T.CARD)
        head.pack(fill="x", pady=(8, 0))
        self.prm_icon = tk.Label(head, text="•", bg=T.CARD, fg=T.ACCENTS["1D"]["main"], font=T.font(13, "bold"))
        self.prm_icon.pack(side="left", padx=(0, 6))
        self.prm_title = tk.Label(head, text="參數", bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"),
                                  anchor="w", justify="left", width=1)
        self.prm_title.pack(side="left", fill="x", expand=True)
        one_line(self.prm_title)
        ttk.Button(head, text="恢復預設", style="Small.TButton", command=self._reset_params).pack(side="right")
        big_btn(head, "params").pack(side="right", padx=(0, 6))
        self.prm_title.bind("<Double-Button-1>", lambda e: self.mid_focus("params"))
        self.preset_btn = ttk.Button(head, text="☰ 組合", style="Small.TButton",
                                     command=lambda: self._preset_popup(self.preset_btn))
        self.preset_btn.pack(side="right", padx=(0, 4))
        self._pf_btn = ttk.Button(head, text="⌕", width=3, style="Small.TButton", command=self._toggle_filter_row)      # 矮的時候才出現（_mid_tight）
        Tooltip(self._pf_btn, "篩選參數：打幾個字只留相關的。這一欄比較矮，平常收起來，把位置留給參數")
        Tooltip(self.preset_btn, "設定組合：把這個功能目前的一組參數取名字存起來（例如「小訊號 Ic」），之後一鍵套用；"
                                 "每個功能各自記，存在這台電腦")
        self.prm_changed = tk.Label(head, text="", bg=T.CARD, fg=T.WARNING, font=T.font(9), cursor="hand2")
        self.prm_changed.pack(side="right", padx=(0, 6))
        self.prm_changed.bind("<Button-1>", lambda e: self._show_changed())
        Tooltip(self.prm_changed, "這個功能有幾個參數和預設不一樣；點一下「只看改過的」（再點一下回到全部）。"
                                  "每個改過的參數最右邊有 ●，點它只改回那一項；「恢復預設」全部改回")
        self.help_lab = tk.Label(prm, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w",
                                 justify="left", wraplength=T.px(430))
        self.help_lab.pack(fill="x", pady=(2, 4))
        one_line(self.help_lab, expand=True)              # v2.85.0：功能說明平常一行，點一下看完整的
        # v2.67.0：參數多的功能上面一個「篩選參數」小搜尋框（打幾個字只留相關的；同義字、打錯一個字也找得到）
        pf = self._pf_frame = tk.Frame(prm, bg=T.CARD)
        IC.lead(tk.Label(pf, bg=T.CARD, fg=T.MUTED, font=T.font(9)), "search", "⌕").pack(side="left")
        self.param_filter_var = tk.StringVar()
        self._pf_entry = ttk.Entry(pf, textvariable=self.param_filter_var, width=16)
        self._pf_entry.pack(side="left", fill="x", expand=True, padx=(4, 4))
        self._pf_clear = ttk.Button(pf, text="✕", width=3, style="Small.TButton",
                                    command=lambda: self.param_filter_var.set(""))
        from . import textdress as TXD                  # v2.213.0：說明寫在框裡，「✕」有字的時候才出現
        self._pf_blank = TXD.Blank(self._pf_entry, self.param_filter_var, "篩選參數")
        self.param_filter_var.trace_add("write", lambda *a: self._pf_clear.pack(side="left") if self.param_filter_var.get() else self._pf_clear.pack_forget())
        Tooltip(self._pf_blank.lab, "打幾個字（例如「門檻」「平滑」）只留下名稱或說明有這些字的參數")
        Tooltip(self._pf_entry, "打幾個字（例如「門檻」「平滑」「Fraunhofer」）只留下名稱或說明有這些字的參數；"
                                "收在「進階設定」、收起來那一區的也找得到。清空就回到原本的樣子")
        Tooltip(self._pf_clear, "清掉篩選，回到原本的參數區")
        self._pf_active = False
        self._pf_n = None
        self.param_filter_var.trace_add("write", lambda *a: self._apply_param_filter())
        self._first_hint = tk.Frame(prm, bg=T.SUBTLE, padx=T.px(6), pady=T.px(3))   # v2.68.0：第一次打開某個功能的提示
        self._first_hint_shown = None
        self._step_bar = Flow(prm, bg=T.CARD, gap=T.px(4), pady=T.px(2))   # v2.68.0：有步驟的功能（干涉圖案）的步驟列
        pairbar.build(self, prm)                         # v2.186.0：好幾個溫度疊在一起比的那幾頁：直接選溫度
        self._step_shown = False
        self._step_btns = []
        self._step_i = {}                               # 功能 → 現在在第幾步（None = 全部）
        self._steps_done = {}                           # 功能 → 真的做完的步驟（v2.68.0：圖回傳 step_marks 才算）
        self._preset_used = {}                          # v2.68.0：設定群組 → 最後套用 / 存的組合（結果檔記下來）
        self._steps_seen = {}                           # 功能 → {步驟: 在那一步看過的 run、"_drawn": 畫過的 run}
        self.param_scroll = ScrollFrame(prm)
        self.param_scroll.pack(fill="both", expand=True)
        self._param_root = self.param_scroll.body          # 每個功能的參數區是這裡面的一個框（建過的留著）
        self.param_frame = self._param_root
        self._wrap_labels = []

        def rewrap_params(e):
            for lab in list(getattr(self, "_wrap_labels", [])):
                try:
                    lab.configure(wraplength=max(e.width - T.px(12) - getattr(lab, "_lta_less", 0), T.px(120)))
                except tk.TclError:
                    pass
        self._param_root.bind("<Configure>", rewrap_params, add="+")

        disp = Flow(prm, bg=T.CARD, gap=T.px(8), pady=T.px(2))     # 放不下時自動換行（125% 也不會被切掉）
        disp.pack(side="bottom", fill="x", pady=(6, 0), before=self.param_scroll)
        self._disp_parts, self._disp_open = [], False
        self.legend_var = tk.StringVar(value=LEGENDS[0])
        self.cmap_var = tk.StringVar(value="自動")
        self.sort_var = tk.StringVar(value=SORTS[0])
        for lab, var, ch, w in (("圖例", self.legend_var, LEGENDS, 10), ("顏色", self.cmap_var, CMAP_CHOICES, 8),
                                ("排序", self.sort_var, SORTS, 6)):
            g = disp.group()
            tk.Label(g, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
            cb = ttk.Combobox(g, textvariable=var, values=ch, state="readonly", width=w)
            cb.pack(side="left")
            self._disp_parts.append((g.pack_slaves()[0], cb))
            if lab == "圖例":
                self.legend_cb = cb
                Tooltip(cb, "自動 (run)：每一條只寫和別條不同的條件，加上 run 編號（By −0.5 mT (53)）；都一樣的接點、溫度、磁場寫在圖的標題。\n其他：一律寫溫度、磁場、run 或整段實驗描述")
            cb.bind("<<ComboboxSelected>>", lambda e: self._schedule_plot(20))
        self.autoplot_var = tk.BooleanVar(value=True)
        g = self._autoplot_row = disp.group()
        ttk.Checkbutton(g, text="自動重畫", variable=self.autoplot_var).pack(side="left")
        exr = self._export_row = disp.group()
        self._export_lab = tk.Label(exr, text="存圖大小", bg=T.CARD, fg=T.MUTED, font=T.font(9))
        self._export_lab.pack(side="left", padx=(0, 4))
        self.export_var = tk.StringVar()
        self.export_cb = ttk.Combobox(exr, textvariable=self.export_var, state="readonly", width=18)
        self.export_cb.pack(side="left")
        self.export_cb.bind("<<ComboboxSelected>>", self._on_export_choice)
        self._export_btn = ttk.Button(exr, text="⚙ 存圖設定", style="Small.TButton", command=self.edit_export)
        self._export_btn.pack(side="left", padx=(6, 0))
        Tooltip(self._export_btn, lambda: "複製圖、存圖的大小、格式、解析度。現在：" + str(self.export_var.get()) +
                "\n固定（每張一樣大）：不管視窗多寬，貼到投影片都是同樣的形狀、同樣大的字（數字在「多張圖・大小」的寬、高改）\n同畫面大小：畫面多扁就存多扁")
        self._mid_is_tight = False
        self._pf_open = False
        prm.bind("<Configure>", lambda e: self._mid_tight(e.height) if e.widget is prm else None, add="+")
        self._refresh_export_choice()
        # v2.143.0（使用者 2026-12-24「疊圖設定那邊 設定標題的功能要保留 不要移除」）：標題直接放在圖例、顏色、排序這一列，任何模式都看得到
        g = self._title_row = disp.group()
        tk.Label(g, text="標題", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
        self.title_var = tk.StringVar()
        self.title_entry = ttk.Entry(g, textvariable=self.title_var, width=18, font=T.font(9))
        self.title_entry.pack(side="left")
        for k_ in ("<Return>", "<KP_Enter>"):
            self.title_entry.bind(k_, lambda e: (self.set_fig_title(self.title_var.get()), "break")[1])
        self.title_entry.bind("<FocusOut>", lambda e: self.set_fig_title(self.title_var.get(), quiet=True), add="+")
        self.title_entry.bind("<Escape>", lambda e: (self._sync_title(force=True), "break")[1])
        Tooltip(self.title_entry, lambda: "圖的標題（疊圖也可以設）：打好按 Enter；清空 = 自動；打「-」= 不顯示。\n"
                                          "疊圖的幾筆名稱不一樣時，自動的標題是空白的，要自己打。\n"
                                          + ("現在改的是：這個分析的所有圖" if self.label_scope() == "analysis" else "現在改的是：只有這張圖（同樣這幾筆 run）")
                                          + "（按 ✎ 可以換、改軸標籤）")
        b_t = ttk.Button(g, text="✎", width=3, style="Small.TButton", command=self.edit_labels)
        b_t.pack(side="left", padx=(4, 0))
        Tooltip(b_t, "標題、軸標籤與每張子圖的範圍；也可以選「這個分析的所有圖」都用同一個標題")
        self._disp_btn = ttk.Button(g, text="圖例、顏色 ▾", style="Small.TButton", command=self._toggle_disp)      # 矮的時候才出現（_mid_tight）
        Tooltip(self._disp_btn, "圖例、顏色、排序、存圖設定：這一欄比較矮的時候收起來，把位置留給參數；點一下打開 / 收起")

        btn = tk.Frame(prm, bg=T.CARD)
        btn.pack(side="bottom", fill="x", pady=(8, 0), before=disp)
        btn._lta_region = disp._lta_region = "plotbar"
        from . import fx as _FX                         # v2.115.0：主要按鈕用漸層底（滑過變亮、按下變深、放開閃一下）
        self.plot_btn = _FX.GradButton(btn, "▶  繪圖", command=self.plot, accent=self.category, gold=T.GOLD != T.ACCENTS["1D"]["main"])
        self.plot_btn.pack(side="left", fill="x", expand=True)
        Tooltip(self.plot_btn, "▶ 繪圖：照現在選的 run 和參數重新畫（改參數、換 run 時通常會自動畫；自動繪圖關掉時按這裡）")
        ttk.Button(btn, text="⬇ 存圖", style="Ghost.TButton", command=self.save_figure).pack(side="left", padx=(6, 0))
        ttk.Button(btn, text="⇩ CSV", style="Ghost.TButton", command=self.export_csv).pack(side="left", padx=(6, 0))
        b_pop = ttk.Button(btn, text="⧉", width=3, style="Ghost.TButton", command=self.pop_out)   # v2.97.0：窄的時候被切掉 → 只放圖示
        b_pop.pack(side="left", padx=(6, 0))
        Tooltip(b_pop, "⧉ 新視窗：這張圖另外開一個視窗（可以放到另一個螢幕、和別張並排比較）")

    def _build_right(self, parent):
        head = tk.Frame(parent, bg=T.CARD)
        head.pack(fill="x")
        head._lta_region = "figtitle"
        self.plot_icon = tk.Label(head, text="◢", bg=T.ACCENTS["1D"]["soft"], fg=T.ACCENTS["1D"]["main"],
                                  font=T.font(16, "bold"), width=2, pady=2)
        self.plot_icon.pack(side="left", padx=(0, 10))
        tt = tk.Frame(head, bg=T.CARD)
        tt.pack(side="left", fill="x", expand=True)
        # width=1：長標題不會把右邊的「7 筆」「I→V」擠出去；提示文字太長就換行（不會被切掉）
        self.plot_title = tk.Label(tt, text="尚未繪圖", bg=T.CARD, fg=T.TEXT, font=T.font(13, "bold"), anchor="w",
                                   width=1)
        self.plot_title.pack(fill="x")
        subrow = tk.Frame(tt, bg=T.CARD)
        subrow.pack(fill="x")
        self.plot_sub = tk.Label(subrow, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self.plot_sub.pack(side="left", fill="x", expand=True)
        crumb.build(self, subrow)                        # v2.216.0：最前面寫這個功能在左欄的哪一組，點一下換同一組的
        one_line(self.plot_sub)                          # v2.146.0：放不下寫「…」、停著看完整的（以前字被切一半）
        # 提示、結果卡、一鍵按鈕放在標題列下面、整個寬度（不擠在標題那一欄：窄螢幕時才不會一個一行把圖擠掉）
        self._head_extra = tk.Frame(parent, bg=T.CARD)
        self._head_extra.pack(fill="x")
        self._head_extra._lta_region = "cards"

        def tight_or_not(e):                             # 視窗拉矮、拉高：「輔助」要收成選單還是攤開（v2.213.0）
            now = self._head_tight()
            if e.widget is parent and now != getattr(self, "_head_was_tight", now) and self.cards_compact():
                self.root.after_idle(self._relayout_head)
            self._head_was_tight = now
        parent.bind("<Configure>", tight_or_not, add="+")
        self.plot_hint = tk.Label(self._head_extra, text="", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], font=T.font(9),
                                  anchor="w", justify="left", width=1)
        self.plot_title.configure(justify="left")
        # v2.85.0（第二份清單「圖上方併成 1–2 列」）：標題、提示都只佔一行，放不下的變「…」，滑鼠移上去看完整的
        Tooltip(self.plot_title, lambda: self.title_text() if self.plot_title.cget("text").replace("\n", "") != self.title_text() else "")
        one_line(self.plot_title, lines=2)                 # v2.97.0：功能名稱放不下時換成兩行（以前只有一行加「…」）
        self._hint_tip = Tooltip(self.plot_hint, lambda: getattr(self, "_hint_full", "") or "")
        one_line(self.plot_hint)
        from . import plainbar as _PLB                            # v2.137.0：💬 白話（簡單模式預設開）
        _PLB.build(self, self._head_extra)
        self.cards_row = tk.Frame(self._head_extra, bg=T.CARD)   # 結果卡：最重要的幾個數字（點一下複製）
        self.fix_bar = tk.Frame(parent, bg=T.CARD)               # 一鍵按鈕（出錯、筆數不夠、把結果填進設定…）
        self.aux_bar = tk.Frame(self._head_extra, bg=T.CARD)     # v2.73.0「＋ 輔助」：圖上另外加的標記，預設關、一顆一顆開
        self.fix_bar._lta_region = "cards"
        self._aux_n = 0
        self._bar_inline = {"fix": False, "strip": False}          # v2.135.0：放得下時和「⋯ 更多」同一列（_place_bars）
        # 矮螢幕：提示、結果卡、一鍵按鈕收成一行（點一下展開），圖區多一點高度
        self.compact_row = tk.Frame(parent, bg=T.CARD)           # v2.164.0：寬度夠時放在標題右邊的空位（_put_compact）
        self.compact_row._lta_region = "cards"
        self._compact_inline = False
        self._compact_btn = ttk.Button(self.compact_row, text="▾ 展開", style="Small.TButton",
                                       command=lambda: self.set_cards_open(True))
        self._compact_btn.pack(side="right", padx=(T.px(4), 0))
        self._compact_fix = ttk.Button(self.compact_row, text="", style="SmallAccent.TButton")   # 第一個一鍵動作
        self._compact_fix_tip = Tooltip(self._compact_fix, lambda: getattr(self, "_compact_fix_full", ""))
        self._aux_menu_btn = ttk.Button(self.compact_row, text="＋ 加畫 ▾", style="Small.TButton", command=self.show_aux_menu)      # 矮的時候代替「輔助：」那一兩列
        Tooltip(self._aux_menu_btn, "圖上另外加的標記、比對線（「輔助」那幾顆）：視窗矮的時候收成這一顆選單，把高度留給圖")
        from .textdress import PairLine
        self._compact_lab = PairLine(self.compact_row, cursor="hand2")      # v2.213.0：名稱淡、數值粗
        self._compact_lab.pack(side="left", fill="x", expand=True)
        self._compact_lab.bind("<Button-1>", lambda e: self.set_cards_open(True))
        Tooltip(self._compact_lab, lambda: self._compact_tip())
        self._cards_n = self._fix_n = 0
        self._hint_on = False
        self._done_msg = ""
        self._done_row = tk.Frame(self._head_extra, bg="#dcfce7")
        self._done_undo = tk.Label(self._done_row, text="↶ 復原", bg="#dcfce7", fg="#166534", font=(T.FONT_FAMILY, 9, "bold underline"),
                                   cursor="hand2", padx=T.px(8))
        self._done_undo.pack(side="right")
        self._done_undo.bind("<Button-1>", lambda e: self.undo_done())
        self._done_lab = tk.Label(self._done_row, text="", bg="#dcfce7", fg="#166534", font=T.font(9, "bold"),
                                  anchor="w", padx=T.px(8), pady=T.px(2), width=1)
        self._done_lab.pack(side="left", fill="x", expand=True)
        self.mode_chip = Chip(head, "")
        self.mode_chip.pack(side="right", padx=(6, 0))
        self.chan_var = tk.StringVar(value="")           # 一筆 run 有好幾個量測通道（DC 的 K2、lock-in…）時選用哪個
        self.chan_row = tk.Frame(parent, bg=T.CARD)      # 自己一整行（v2.142.0：以前塞在標題那一欄，小筆電上只看得到「meas_」）
        self.chan_row._lta_region = "figtitle"
        tk.Label(self.chan_row, text="量測通道", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.chan_cb = ttk.Combobox(self.chan_row, textvariable=self.chan_var, state="readonly", width=18)
        self.chan_cb.pack(side="left", padx=(6, 0))
        self.chan_cb.bind("<<ComboboxSelected>>", lambda e: self.set_channel(self.chan_var.get()))
        Tooltip(self.chan_cb, "量測通道：這筆資料同時記了好幾個量測值（例如 DC 的 meas_voltage_K2 和 lock-in 的 "
                "meas_voltage_Lockin1），選要分析哪一個；lock-in 通道可以在資料處理加「lock-in → dV/dI」。"
                "有 X、Y 兩個通道時多兩個算出來的：R = √(X²+Y²)（振幅）、θ = atan2(Y, X)（相位，度）")
        self.n_chip = Chip(head, "")
        self.n_chip.pack(side="right")
        self._plot_head = head
        self.proc_chip = Chip(head, "", cursor="hand2")      # 有資料處理時才出現，點一下打開設定
        self.proc_chip.bind("<Button-1>", lambda e: self._chip_click())
        Tooltip(self.proc_chip, lambda: self._chip_tip())      # v2.115.0：有作用的處理都列出來（不只資料處理的步驟）

        self._build_style_bar(parent)
        # 文字結果的標題列放在最下面（不在可拖曳區裡）：收起來時只剩這一行，還看得到第一行結果
        tbar = tk.Frame(parent, bg=T.CARD)
        tbar.pack(side="bottom", fill="x", pady=(4, 0))
        self._text_toggle = ttk.Button(tbar, text="", style="Small.TButton", width=3, command=self.toggle_text)
        self._text_toggle.pack(side="left")
        self._text_title = tk.Label(tbar, text="≡ 文字結果", bg=T.CARD, fg=T.MUTED, font=T.font(9, "bold"), cursor="hand2")
        self._text_title.pack(side="left", padx=(6, 6))
        self._advice_btn = Pill(tbar, text="量測建議", bg=T.CHIP, fg=T.TEXT, font=T.font(9, "bold"), padx=T.px(8), pady=T.px(2), cursor="hand2")
        self._advice_btn.bind("<Button-1>", lambda e: (self.show_advice(), "break")[1])      # 有建議的時候才出現（_set_text）；v2.172.0
        Tooltip(self._advice_btn, "跳到下面文字的「量測建議」：同樣條件還缺哪一張、固定磁場量 IV 時磁場要設多少。再按一次回到最上面")
        pop = ttk.Button(tbar, text="↗ 視窗", style="Small.TButton", command=self.show_text_window)
        pop.pack(side="right")
        Tooltip(pop, "在獨立視窗看文字結果（不佔圖的空間；換圖時跟著更新，可以放到另一個螢幕）")
        self._text_summary = tk.Label(tbar, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self._text_summary.pack(side="left", fill="x", expand=True)
        one_line(self._text_summary)                     # v2.213.0：放不下寫「…」（以前右邊的字被「視窗」按鈕切掉一半）
        # 整列都可以點：展開 ↔ 收起（不只小三角形；兩個按鈕各做自己的事）
        self._text_bar = tbar
        tbar.configure(cursor="hand2")
        for w in (tbar, self._text_title, self._text_summary):
            w.bind("<Button-1>", lambda e: self.toggle_text())
        vp = Paned(parent, orient="vertical")
        vp.configure(bg=T.CARD)
        vp.pack(fill="both", expand=True, pady=(4, 0))
        figf = tk.Frame(vp, bg=T.CARD)
        txtf = tk.Frame(vp, bg=T.CARD)
        vp.add_pane(figf, stretch=True, minsize=T.px(200))
        vp.add_pane(txtf, stretch=False, minsize=T.px(110))
        self._right_paned = vp
        self._txt_pane = txtf
        self._text_open = True
        self._warn_open = set()                          # 打開過的 ⚠（短句）：換圖、改參數之後同一個問題照這樣
        self.root.after(400, self._init_sash)
        self.root.after(900, self._warm_matplotlib)      # 視窗出來之後再在背景準備（不拖慢啟動）
        self.fig = Figure(figsize=(4, 3), layout="constrained")
        self.fig._lta_gui = True                         # v2.100.0：畫面上的圖（窄的時候圖例放下面；存圖不受影響）
        # 圖放在可捲動的區域裡：多張圖時每張保持最小尺寸，不夠放就出現捲軸，不會被壓扁
        host = tk.Frame(figf, bg=T.CARD)
        self.plot_host = tk.Canvas(host, bg=T.PLOT_DARK["bg"] if T.DARK else "white", highlightthickness=0, bd=0)
        self._vscroll = ttk.Scrollbar(host, orient="vertical", command=self.plot_host.yview)
        self._hscroll = ttk.Scrollbar(host, orient="horizontal", command=self.plot_host.xview)
        from . import edges as EDG
        EDG.attach(self.plot_host, self._vscroll.set, self._hscroll.set)
        self.plot_host.grid(row=0, column=0, sticky="nsew")
        host.rowconfigure(0, weight=1)
        host.columnconfigure(0, weight=1)
        self.canvas = SmoothCanvas(self.fig, master=self.plot_host)
        self.canvas.get_tk_widget().configure(width=320, height=240)
        self._plot_win = self.plot_host.create_window(0, 0, window=self.canvas.get_tk_widget(), anchor="nw")
        self._plot_need = (0, 0)
        self.plot_host.bind("<Configure>", lambda e: self._schedule_layout())
        w = self.canvas.get_tk_widget()
        w.bind("<MouseWheel>", self._plot_wheel, add="+")
        w.bind("<Shift-MouseWheel>", lambda e: self._plot_wheel(e, horizontal=True), add="+")
        w.bind("<Button-4>", lambda e: self._plot_wheel(e, delta=120), add="+")
        w.bind("<Button-5>", lambda e: self._plot_wheel(e, delta=-120), add="+")
        install_ctrl_zoom(self.canvas, lambda: getattr(self, "toolbar", None))
        self.toolbar = FitToolbar(self.canvas, self._tb_group, self._fit_view, pack_toolbar=False)
        tb_bg = T.CARD                                      # v2.83.0：字形圖示，深色模式也看得到，不用另外墊淺色
        try:
            self.toolbar.configure(background=tb_bg)
            for w in self.toolbar.winfo_children():
                w.configure(background=tb_bg)
        except Exception:
            _swallowed()
        self.toolbar.update()
        try:                                                # 座標文字不用（滑鼠移到線上會顯示數值）；留著會把這排撐寬
            self.toolbar._message_label.pack_forget()
            for w in self.toolbar.pack_slaves():            # 兩行高的空白標籤也拿掉（只為了放座標文字）
                if isinstance(w, tk.Label):
                    w.pack_forget()
            # matplotlib 預設把工具列固定成「圖的寬度」（pack_propagate(False)）→ 只有 5 個按鈕也佔滿一整行；改成照按鈕寬度
            self.toolbar.pack_propagate(True)
        except Exception:
            _swallowed()
        self.toolbar.pack(side="left")
        try:
            self.root.after_idle(self._icon_row.reflow)
        except Exception:
            _swallowed()
        Tooltip(self.toolbar, "🏠 回到原本的範圍　← → 上一個 / 下一個範圍　✥ 拖曳平移　🔍 框選放大（存圖用下面的「⬇ 存圖」或 Ctrl+S）")
        # 畫圖進度：圖上方一條細的進度條（平常是空白，不會讓圖跳動）＋工具列右邊的文字
        self.draw_bar = tk.Canvas(figf, height=T.px(4), bg=T.CARD, highlightthickness=0, bd=0)
        self.draw_bar.pack(side="top", fill="x")
        self.draw_lab = tk.Label(self._plot_head, text="", bg=T.CARD, fg=T.ACCENTS["1D"]["text"],
                                 font=T.font(9, "bold"))
        self.draw_lab.pack(side="right", padx=(T.px(6), T.px(6)))
        try:                                               # 標題欄最後才排：右邊的「1 筆」「I→V」等小標籤先拿到位置，不會被擠出去
            tt.pack_forget()
            tt.pack(side="left", fill="x", expand=True)
            self._plot_tt = tt
        except tk.TclError:
            pass
        self._draw_anim = None
        self._draw_on = False
        self.panel_strip = tk.Frame(parent, bg=T.CARD)     # 多張圖：每張可以摺疊（隱藏）、其他的放大填滿
        host.pack(side="top", fill="both", expand=True)
        self._panel_host = host
        self.hover = Hover(self.canvas)
        self.canvas.mpl_connect("draw_event", lambda e: self._dark_marks(again=True))      # 深色版面：畫完才加上去的記號也要看得到
        from .cbardrag import CbarDrag                    # v2.106.0：色條上拖動調色階上下限
        self._cbar_drag = CbarDrag(self)
        nudge.install(self)                               # v2.142.0：圖上的點選起來用方向鍵微調
        self.canvas.mpl_connect("draw_event", self._on_draw_event)
        self.canvas.mpl_connect("resize_event", lambda e: self._relayout_next())
        self.canvas.mpl_connect("button_release_event",
                                lambda e: self._schedule_relayout() if str(getattr(self.toolbar, "mode", "")) else None)
        self.canvas.get_tk_widget().bind("<Control-MouseWheel>", lambda e: self._schedule_relayout(), add="+")
        self.canvas.get_tk_widget().bind("<Control-Button-4>", lambda e: self._schedule_relayout(), add="+")
        self.canvas.get_tk_widget().bind("<Control-Button-5>", lambda e: self._schedule_relayout(), add="+")
        self.canvas.mpl_connect("button_press_event", self._drag_press)
        self.canvas.mpl_connect("motion_notify_event", self._drag_motion)
        self.canvas.mpl_connect("button_release_event", self._drag_release)
        self.canvas.mpl_connect("motion_notify_event", self._axcopy_motion)     # 每張子圖右上角的 ⧉（像 plottr 的 Copy Figure）
        self.canvas.mpl_connect("figure_leave_event", lambda e: self._axcopy_hide_later(900))
        self.canvas.mpl_connect("figure_leave_event", lambda e: self._label_tip(None))

        tbox = tk.Frame(txtf, bg=T.CARD)
        txtf._lta_region = "text"
        tbox.pack(fill="both", expand=True, pady=(6, 0))
        self.text = tk.Text(tbox, height=5, font=(T.MONO_FAMILY, 10), wrap="none", bg=T.TEXT_BG,
                            fg=T.TEXT, bd=0, highlightthickness=1, highlightbackground=T.BORDER,
                            padx=10, pady=8)
        tys = ttk.Scrollbar(tbox, orient="vertical", command=self.text.yview)
        txs = ttk.Scrollbar(tbox, orient="horizontal", command=self.text.xview)
        EDG.attach(self.text, tys.set, txs.set, sticky=True)      # v2.216.0：還有東西的那一邊淡淡的陰影；表捲下去表頭留著
        self.text.grid(row=0, column=0, sticky="nsew")
        tys.grid(row=0, column=1, sticky="ns")
        txs.grid(row=1, column=0, sticky="ew")
        tbox.rowconfigure(0, weight=1)
        tbox.columnconfigure(0, weight=1)

        def whole_lines(e=None):
            """最後一行不要只露出半行：多出來的高度留在框的下面（v2.185.0，使用者的影片）。每一行的高度照真的畫出來的（中文比英文高）。"""
            self._lines_job = None
            try:
                last, idx, top = None, "@0,0", self.text.dlineinfo("@0,0")
                while True:
                    d = self.text.dlineinfo(idx)
                    if d is None or (last is not None and d[1] <= last[1]):
                        break
                    last, idx = d, self.text.index(f"{idx} +1 display lines")
                now = int(self.text.grid_info().get("pady", (0, 0))[1]) if isinstance(self.text.grid_info().get("pady"), tuple) else 0
                if top is None or last is None or last[3] <= 0:
                    return
                end = int(self.text.winfo_height()) + now - 1 - int(str(self.text.cget("pady")))       # 沒有留空的時候，字最多畫到哪裡
                gap = (end - (last[1] + last[3])) % last[3]
                gap = gap if end > 4 * last[3] else 0
                if gap != now:
                    self.text.grid_configure(pady=(0, gap))
            except (tk.TclError, ValueError, TypeError):
                pass

        def later(e=None):
            if getattr(self, "_lines_job", None) is None and not self._dead:
                self._lines_job = self.root.after(60, whole_lines)
        self._whole_lines = later
        tbox.bind("<Configure>", later, add="+")
        from . import textdress as TXD
        TXD.setup(self.text, T.ACCENTS["1D"]["text"])
        self.text.tag_configure("head", foreground=T.ACCENTS["1D"]["text"], font=(T.FONT_FAMILY, 10, "bold"), elide=True)      # 和圖的標題寫的一樣：這裡不再寫一次（字還在，複製得到）
        self.text.tag_configure("err", foreground=T.ERROR)
        self._text_wait = tk.Label(self.text, text="畫好圖之後，算出來的數字、提醒、量測建議寫在這裡", bg=T.TEXT_BG, fg=T.MUTED, font=T.font(9), padx=0, pady=0, cursor="arrow")
        self._text_wait.place(x=0, y=0)                   # v2.216.0：還沒有圖的時候以前是一塊空的灰色
        opened = self.gui_settings.get("text_open")
        self._set_text_open(not self._small_screen() if opened is None else bool(opened), save=False)

    # ---------------------------------------------------------------- 文字結果收起 / 展開
    def _set_text_open(self, opened, save=True):
        vp, pane = self._right_paned, self._txt_pane
        if opened and not self._text_open:
            try:
                vp.add(pane, stretch="never", minsize=T.px(80))
                h = int(vp.winfo_height() or 0)
                want = int((self.gui_settings.get("panes") or {}).get("right_text") or T.px(150))
                if h > T.px(300):
                    self.root.after(30, lambda: vp.set_sash(0, max(h - want, T.px(200))))
            except tk.TclError:
                pass
        elif not opened and self._text_open:
            try:
                h, pos = int(vp.winfo_height() or 0), vp.get_sash(0)
                if h and pos:
                    self.gui_settings.setdefault("panes", {})["right_text"] = max(h - pos, T.px(80))
                vp.forget(pane)
            except (tk.TclError, TypeError):
                pass
        self._text_open = bool(opened)
        self._text_toggle.configure(text="▾" if opened else "▸")
        self._update_text_summary()
        if save:
            self.gui_settings["text_open"] = self._text_open
            ST.save_settings(self.gui_settings)
        self._schedule_layout() if hasattr(self, "_plot_win") else None

    def toggle_text(self):
        self._rows_manual = True
        self._text_auto_closed = False                    # 自己按過就照自己的（不再自動打開）
        if getattr(self, "_focus", None):
            self.toggle_focus()
            if self._text_open:
                return
        if self.text_peek_open():                         # 浮動的小面板開著：收起
            return self.hide_text_peek()
        if not self._text_open and self._text_space_small():
            return self.show_text_peek()                  # v2.97.0：圖的空間不夠：浮在圖下方的小面板，不擠圖
        self._set_text_open(not self._text_open)

    # ---- v2.97.0（使用者建議 16）：螢幕矮的時候，文字結果用浮在圖下方的小面板看（不把圖擠小）
    def _text_space_small(self):
        try:
            return int(self.plot_host.winfo_height() or 0) < T.px(380)
        except (tk.TclError, AttributeError, ValueError):
            return False

    def text_peek_open(self):
        p = getattr(self, "_text_peek", None)
        try:
            return p is not None and p.winfo_exists() and p.winfo_ismapped()
        except tk.TclError:
            return False

    def show_text_peek(self):
        parent = self._text_bar.master
        p = getattr(self, "_text_peek", None)
        if p is None or not p.winfo_exists():
            p = self._text_peek = tk.Frame(parent, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
            head = tk.Frame(p, bg=T.CARD)
            head.pack(side="top", fill="x", padx=6, pady=(4, 2))
            tk.Label(head, text="≡ 文字結果", bg=T.CARD, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left")
            ttk.Button(head, text="✕ 收起", style="Small.TButton", command=self.hide_text_peek).pack(side="right")
            ttk.Button(head, text="↗ 視窗", style="Small.TButton",
                       command=lambda: (self.hide_text_peek(), self.show_text_window())).pack(side="right", padx=(0, 6))
            body = tk.Frame(p, bg=T.CARD)
            body.pack(side="top", fill="both", expand=True, padx=6, pady=(0, 6))
            t = tk.Text(body, wrap="word", font=self.text.cget("font"), bg=T.CARD, fg=T.TEXT, relief="flat", height=8)
            sb = ttk.Scrollbar(body, orient="vertical", command=t.yview)
            from . import edges as EDG
            EDG.attach(t, sb.set, sticky=True)
            sb.pack(side="right", fill="y")
            t.pack(side="left", fill="both", expand=True)
            p._text = t
            p.bind("<Escape>", lambda e: self.hide_text_peek())
            t.bind("<Escape>", lambda e: self.hide_text_peek())
        t = p._text
        t.configure(state="normal")
        t.delete("1.0", "end")
        try:
            from . import textdress as TXD
            TXD.setup(t, T.ACCENTS[self.category]["text"])
            t.insert("1.0", self._text_plain(self.text).rstrip())
            self._put_tabs(t)
            TXD.dress(t)
            self._fold_warnings(t)
        except tk.TclError:
            pass
        t.configure(state="disabled")
        try:
            h = max(T.px(140), min(T.px(280), int(parent.winfo_height() * 0.45)))
        except (tk.TclError, ValueError):
            h = T.px(200)
        # 貼在「≡ 文字結果」那一列的正上方（以那一列為準，不用自己算邊距：Windows、Mac 的間距不一樣）
        p.place(in_=self._text_bar, relx=0, rely=0, y=-T.px(2), relwidth=1.0, height=h, anchor="sw")
        p.lift()
        p.update_idletasks()                              # v2.202.0：第一次打開時還沒有大小，馬上捲（量測建議）會捲到差一點的地方
        t.focus_set()
        one_line(self._text_summary, "▾ 點這一列收起（文字結果浮在圖上；「↗ 視窗」可以放到旁邊）").configure(fg=T.NOTE)
        return p

    def hide_text_peek(self):
        p = getattr(self, "_text_peek", None)
        if p is not None:
            try:
                p.place_forget()
            except tk.TclError:
                pass
        self._update_text_summary()
        return None

    def _update_text_summary(self):
        """收起時在標題列顯示有幾個 ⚠、和結果的第一行（點一下展開）。"""
        from ..core import brief as BR
        from . import textdress as TXD
        if self._text_open:
            one_line(self._text_summary, "▾ 點這一列收起（拖曳上方分隔線可以放大）").configure(fg=T.NOTE, cursor="hand2")
            return
        try:
            lines = [ln.strip() for ln in self._text_plain(self.text).splitlines() if ln.strip()]
        except (tk.TclError, AttributeError):
            lines = []
        odd = [ln for ln in lines[1:] if BR.is_warning(ln)] if not getattr(self, "_text_err", False) else []
        real = [ln for ln in lines[1:] if ln not in odd]             # v2.207.0：第一行是 ⚠ 的時候，以前收起來只看得到半句提醒，看不到結果
        first = real[0] if real else lines[1] if len(lines) > 1 else (lines[0] if lines else "")
        if TXD.only_names(first):                                    # 第一行是表頭：寫結果卡的前兩個數字，沒有就寫表的第一列（v2.218.0）
            got = [f"{c[0]} {c[1]}" for c in (getattr(getattr(self, "result", None), "cards", None) or [])[:2]]
            first = "、".join(got) or (real[1] if len(real) > 1 else first)
        org = [ln for ln in lines if ln.startswith("↔ 原點")]       # v2.130.0：軸平移過 → 收起來也看得到原本 / 平移後的原點
        if org and org[0] != first:
            first = org[0] + (f"（還有 {len(org) - 1} 筆，展開看）" if len(org) > 1 else "") + "｜" + first
        if odd:
            head = f"⚠ {len(odd)} 個問題" if len(odd) > 1 else BR.short_of(odd[0]) or odd[0]
            first = head + (f"｜{first}" if real else "")
        if len(first) > 110:
            first = first[:108] + "…"
        err = bool(getattr(self, "_text_err", False))
        # v2.97.0：「點一下展開」放前面（以前放在最後，第一行太長時被切掉，看不出可以點）
        one_line(self._text_summary, ("▸ 展開｜" + first) if first else "▸ 點一下展開").configure(fg=T.ERROR if err else T.MUTED, cursor="hand2")

    # ---------------------------------------------------------------- 專注模式（F11）
    def toggle_focus(self, event=None):
        """暫時藏起左欄、中欄、樣式列、文字結果，圖放到最大；再按一次回到原本的樣子。"""
        pw = self._main_paned
        left_o, mid_o, right_o = self._panes_lmr
        if not getattr(self, "_focus", None):
            self._focus = {"sash": [pw.get_sash(i) for i in range(2)], "rows": set(self._rows_open),
                           "text": self._text_open}
            for w in (left_o, mid_o):
                try:
                    pw.forget(w)
                except tk.TclError:
                    pass
            self._set_style_rows(set())
            if self._text_open:
                self._set_text_open(False, save=False)
            self._set_icon_text("focus", "⛶ 離開專注 (Esc)", "⛶ Esc")
            self._icon_row.after_idle(self._icon_row.reflow)
            self.status("專注模式：F11 或 Esc 回到原本的畫面；樣式按鈕還是可以用", "ok")
        else:
            st, self._focus = self._focus, None
            try:
                pw.add(left_o, before=right_o, stretch="never", minsize=self._left_min(),
                       width=st["sash"][0] or T.px(300))
                pw.add(mid_o, before=right_o, stretch="never", minsize=T.px(400))
            except tk.TclError:
                pass
            sash = st["sash"]

            def put():
                if sash[0]:
                    pw.set_sash(0, sash[0])
                if sash[1]:
                    pw.set_sash(1, sash[1])
            self.root.after(30, put)
            self._set_style_rows(st["rows"])
            if st["text"]:
                self._set_text_open(True, save=False)
            self._set_icon_text("focus", "⛶ 專注", "⛶")
            self._icon_row.after_idle(self._icon_row.reflow)
            self.status("已離開專注模式", "ok")
        self._schedule_layout()
        return "break"

    LIST_MIN_ROWS = 5
    LIST_TALL = 840                  # 中欄這麼高才保證 8 列；以前是 640：1366×768、1920×1080 的 125% 時清單佔掉一半以上，參數只剩兩三行（v2.184.0）
    PARAM_ROOM = 240                 # 參數區盡量看得到這麼高（v2.184.0）

    def _list_cap(self, h):
        """v2.184.0：清單那一塊最多多高，參數區才看得到 PARAM_ROOM。中欄高 h → 像素。
        清單至少留 5 列（中欄夠高時 8 列）＋下面那兩排，再不夠就是參數區少一點；很矮的螢幕那兩排先讓開（和以前一樣）。"""
        data, prm = self._mid_panes
        fixed = sum(int(w.winfo_reqheight()) for w in prm.winfo_children()
                    if w.winfo_manager() and w not in (self.param_scroll, self._first_hint, self._step_bar, self._pair_bar, self.help_lab))      # 只有某些功能才有的那幾列不算，換功能時分隔線才不會跳
        row_h = int(ttk.Style().lookup("Treeview", "rowheight") or T.px(22))
        tail = sum(int(w.winfo_reqheight()) + T.px(8) for w in getattr(self, "_list_tail", ()))
        rows = self.LIST_MIN_ROWS + (3 if h >= T.px(self.LIST_TALL) else 0)
        least = int(data.winfo_reqheight()) + T.px(2) + row_h * (rows - int(self.tree.cget("height")))
        if h - fixed - least < T.px(150):
            least -= tail
        return max(h - fixed - T.px(self.PARAM_ROOM + 24), least)

    def _list_least(self):
        """再怎麼矮的螢幕，清單也要看得到三列（不到三筆就幾列）→ 清單那一塊至少多高（v2.216.0）。參數區的下限跟著讓，不然分隔線拉不下去。"""
        vp, prm = self._mid_paned, self._mid_panes[1]
        h, row_h = int(vp.winfo_height() or 0), int(ttk.Style().lookup("Treeview", "rowheight") or T.px(22))
        least = int(self._tree_frame.winfo_y()) + T.px(48) + row_h * min(max(len(self.tree.get_children()), 1), 3)      # 48：標題列、下面的捲軸
        low = min(T.px(260), max(h - least - T.px(6), T.px(130)))
        if h > T.px(200) and low != getattr(self, "_prm_low", T.px(260)):      # 設成一樣的值 Tk 也會整個重排一次
            self._prm_low = low
            vp.paneconfigure(prm, minsize=low)
        return min(least, h - low)

    def _mid_resized(self, e):
        """v2.184.0：中欄的高度變了（最大化、換螢幕）→ 等拖完再重新分清單和參數區的高度。"""
        h, old = int(e.height), getattr(self, "_mid_h", 0)
        if abs(h - old) <= T.px(8) or self._dead:
            return
        self._mid_h = h
        if old > 1 and getattr(self, "_mid_fitted", None) is not None:      # 原本的位置跟著比例走，不然放大之後清單還是縮著的
            self._mid_base = int(min(self._mid_base / old, 0.58) * h)      # 縮小視窗時兩塊各少一樣多，清單佔的比例會越來越大：最多回到預設的 0.58
        job = getattr(self, "_midh_job", None)
        if job is not None:
            self.root.after_cancel(job)
        self._midh_job = self.root.after(350, self._mid_settled)

    def _mid_settled(self):
        self._midh_job = None
        if self._dead:
            return
        fitted = getattr(self, "_mid_fitted", None)
        if not getattr(self, "_mid_manual", False) and not getattr(self, "_mid_focus", None) and not (self.gui_settings.get("panes") or {}).get("mid_own"):
            pos = int(self._mid_paned.get_sash(0) or 0)
            if fitted is None:
                self._mid_base = min(pos, int(0.58 * self._mid_h))
            self._mid_fitted = pos                                          # 分隔線是跟著視窗動的，不是使用者拖的：照 _mid_base 重新排
        self._fit_list_soon()

    def _ensure_list_rows(self):
        """v2.164.0：螢幕夠高時至少 8 列（以前存過的位置只要不是自己拖的也算；以前關過一次軟體之後這裡就不作用了）。
        v2.85.0：run 清單至少看得到 LIST_MIN_ROWS 列（1366×768、125% 時搜尋列、holder 問題把清單擠到只剩標題）；
        參數區至少留 240 px。只在開啟時、holder 列出現 / 收起時調一次，使用者自己拖過的不動。"""
        vp, tf = getattr(self, "_mid_paned", None), getattr(self, "_tree_frame", None)
        if vp is None or tf is None or (self.gui_settings.get("panes") or {}).get("mid_own") or getattr(self, "_mid_manual", False) \
                or getattr(self, "_mid_focus", None) or getattr(self, "_mid_fitted", None) is not None:
            return                                       # 使用者自己拖過分隔線：照他的
        try:
            h = int(vp.winfo_height() or 0)
            pos = int(vp.get_sash(0) or 0)
            row_h = int(ttk.Style().lookup("Treeview", "rowheight") or T.px(22))
            many = h >= T.px(self.LIST_TALL)
            want = tf.winfo_y() + T.px(30) + row_h * (self.LIST_MIN_ROWS + 3 if many else self.LIST_MIN_ROWS) \
                + (sum(int(w.winfo_reqheight()) + T.px(8) for w in getattr(self, "_list_tail", ())) if many else 0)
            if h > 0 and pos < want:
                new = min(want, int(h * 0.55) if many else max(h - T.px(240), self._list_least()))
                if new > pos:                            # 這裡只會讓清單變高：很矮的螢幕算出來比現在還小，以前照樣設，1366×768、150 % 有一半機會只剩不到一列（v2.216.0）
                    vp.set_sash(0, new)
                self._fit_list_soon()
        except (tk.TclError, TypeError, ValueError):
            pass

    # ---------------------------------------------------------------- v2.138.0：run 很少時清單縮矮，高度讓給參數
    LIST_FIT_MAX = 10

    def _fit_list_soon(self):
        job = getattr(self, "_fitlist_job", None)
        if job is None and not self._dead:
            self._fitlist_job = self.root.after(120, self._fit_list)

    def _fit_list(self):
        """清單只有幾筆時：不留空白列，分隔線往上移；筆數變多就回到原本的位置（_mid_base）。自己拖過分隔線 → 這次開著就不再自動動。
        只改畫面，存起來的永遠是原本的位置。"""
        self._fitlist_job = None
        vp, data = getattr(self, "_mid_paned", None), (getattr(self, "_mid_panes", None) or (None,))[0]
        if self._dead or vp is None or data is None or getattr(self, "_mid_focus", None) or getattr(self, "_focus", None) \
                or getattr(self, "_mid_manual", False) or self.db is None:
            return None
        try:
            n = len(self.tree.get_children())
            pos = int(vp.get_sash(0) or 0)
            # v2.165.0：和上次一模一樣（筆數都超過一頁、分隔線和視窗大小沒變）就不用再排一次：下面要叫三次 update_idletasks，每次都把整個畫面排過
            sig = lambda p_: (min(n, self.LIST_FIT_MAX), p_, int(vp.winfo_height() or 0), int(self.param_scroll.winfo_height() or 0), int(self.tree.cget("height")),      # noqa: E731
                              tuple(int(w.winfo_reqheight()) for w in getattr(self, "_list_tail", ())), T.PX)
            if getattr(self, "_fit_sig", None) == sig(pos):
                return None
            picked = self.tree.selection()
            seen = any(self.tree.bbox(i) for i in picked[:200])
            self._list_rows(max(3, min(n or self.LIST_FIT_MAX, self.LIST_FIT_MAX)))
            fitted = getattr(self, "_mid_fitted", None)
            if fitted is None or abs(pos - fitted) > 3:      # 現在的位置就是原本的（不是上次縮的）
                self._mid_base = pos
            base = self._mid_base
            data.update_idletasks()
            full = int(data.winfo_reqheight()) + T.px(4)
            tail = sum(int(w.winfo_reqheight()) + T.px(8) for w in getattr(self, "_list_tail", ()))
            tight = int(self.param_scroll.winfo_height() or 0) + pos - base < T.px(260)      # 參數區本來就矮（筆電）：先給參數
            want = base if not 0 < n < self.LIST_FIT_MAX else (full - tail if tight or full > base else full)
            if not (self.gui_settings.get("panes") or {}).get("mid_own"):      # 以前自己拖過的照他的
                want = min(want, self._list_cap(int(vp.winfo_height() or 0)))
            new = max(min(base, want), T.px(150), self._list_least())
            if abs(new - pos) > 3:
                vp.set_sash(0, new)
            self._mid_fitted = new if new < base - 3 else None
            self._fit_rows(new)
            if new < pos - 3 and seen and not any(self.tree.bbox(i) for i in picked[:200]):      # 清單變矮，本來看得到的那幾筆被擠到看不到：捲過去（v2.185.0）。本來就捲到別的地方在看的不要拉回來（v2.218.0：看完一天按回全部，又跳回最上面）
                self.tree.see(picked[-1])
                self.tree.see(picked[0])
            self._fit_sig = sig(int(vp.get_sash(0) or 0))
            return new
        except (tk.TclError, TypeError, ValueError):
            return None

    def _list_rows(self, rows):
        """清單畫幾列；一樣就不動（v2.170.0：設成一樣的值 Tk 也會把整個畫面重排一次）。"""
        if int(self.tree.cget("height")) != int(rows):
            self.tree.configure(height=int(rows))

    def _fit_rows(self, pane):
        """v2.164.0：清單下面的描述、「全選 清除…」那兩排不要只露出一半：少畫一兩列讓它們放得下（至少留 LIST_MIN_ROWS 列，
        放不下那麼多的照舊）。pane = 清單那一塊的高度。"""
        data = self._mid_panes[0]
        self._list_rows(max(3, min(len(self.tree.get_children()) or self.LIST_FIT_MAX, self.LIST_FIT_MAX)))
        data.update_idletasks()
        over = int(data.winfo_reqheight()) - int(pane)
        if over > 0:
            row_h = int(ttk.Style().lookup("Treeview", "rowheight") or T.px(22))
            rows = int(self.tree.cget("height")) - -(-over // max(row_h, 1))
            if rows >= self.LIST_MIN_ROWS:
                self._list_rows(rows)
        data.update_idletasks()
        if abs(int(self._mid_paned.get_sash(0) or 0) - int(pane)) > 1:      # 清單的高度變了，分隔線會自己跟著跑：放回去
            self._mid_paned.set_sash(0, int(pane))

    def _mid_dragged(self, e=None):
        """放開分隔線：真的移動過才算「自己拖的」。"""
        pos = self._mid_paned.get_sash(0)
        ref = getattr(self, "_mid_fitted", None) or getattr(self, "_mid_base", None)
        if pos is not None and ref is not None and abs(pos - ref) > 3 and not getattr(self, "_mid_focus", None):
            self._mid_manual, self._mid_fitted = True, None
            try:
                self._fit_rows(pos)
            except (tk.TclError, TypeError, ValueError):
                _swallowed()

    def _init_sash(self, tries=0):
        """分隔線位置：用上次關閉時的位置，沒有就用預設比例。視窗還沒排好（電腦忙的時候）就等一下再放：
        以前照 1 px 的高度算，清單有一半機會變得很矮，1366×768、150 % 只剩不到一列（v2.216.0）。"""
        if self._dead:
            return
        if tries < 30 and int(self._mid_paned.winfo_height() or 0) <= 200:
            self.root.after(100, lambda: self._init_sash(tries + 1))
            return
        saved = self.gui_settings.get("panes") or {}
        try:
            if saved.get("main"):
                a, b = saved["main"]
                a = max(int(a), T.px(280))               # 舊版存的位置可能太窄 → 至少留給文字的寬度
                b = max(int(b), a + T.px(410))
                self._main_paned.set_sash(0, a)
                self._main_paned.set_sash(1, b)
            h = int(self._mid_paned.winfo_height() or 0)
            if saved.get("mid"):                       # 參數區至少留 320 px（舊版存的位置可能讓參數被擠掉）
                mid = int(saved["mid"])
                if h > 500:
                    mid = min(mid, h - T.px(320))
                self._mid_paned.set_sash(0, max(mid, T.px(150)))
            elif h > 200:                              # 螢幕矮：參數區多留一點
                self._mid_paned.set_sash(0, int(h * (0.42 if self._small_screen() else 0.58)))
            self._mid_base = self._mid_fitted = self._fit_sig = None      # 視窗還沒排好的時候算過的都不算：從這裡重新開始
            self._fit_list_soon()
            self.root.after(300, self._ensure_list_rows)
            h = int(self._right_paned.winfo_height() or 0)
            if saved.get("right"):
                self._right_paned.set_sash(0, min(int(saved["right"]), max(h - T.px(130), T.px(200)) if h > 300
                                                  else int(saved["right"])))
            elif h > 200:
                self._right_paned.set_sash(0, int(h * 0.80))
        except Exception:
            _swallowed()
        if self.gui_settings.get("left_rail") and not self._left_rail:
            self._set_left_rail(True)
        self.root.after(60, self._restore_mid_w)         # 左欄縮成圖示排好之後（那裡等 20 ms）
        self.root.after(2600, self._guard_plot_space)   # 視窗排好之後檢查一次：圖太矮就先收起樣式列
        self._schedule_auto_width()                      # v2.80.0：視窗窄時圖至少佔一半
        if not os.environ.get("LTA_SELFTEST"):
            self.root.after(3000, self.perf.start_watchdog)  # 啟動完才開始偵測「畫面卡住」
        if (self.gui_settings.get("ai_enabled") and self.gui_settings.get("ai_consent")
                and not os.environ.get("LTA_SELFTEST") and self._ai is None):
            self.start_ai()                            # 上次關掉軟體時 AI 連線是開的 → 照樣開（狀態列看得到）

    def _main_dragged(self):
        """自己拖過中欄旁邊的分隔線：記住中欄多寬（100 % 時的像素），下次打開一樣寬。以前左欄縮成圖示的時候（大螢幕也會自動縮）沒有記，每次打開都回到預設（v2.216.0）。"""
        was, self._main_press = getattr(self, "_main_press", None), None
        if self._dead or not was or getattr(self, "_focus", None):
            return None
        a, b = (self._main_paned.get_sash(i) for i in range(2))
        if a is None or b is None or None in was or abs((b - a) - (was[1] - was[0])) <= 2:
            return None
        self.gui_settings["mid_w"] = round((b - a) / max(T.PX, 0.1))
        return self.gui_settings["mid_w"]

    def _restore_mid_w(self):
        """打開時：中欄回到上次的寬度；視窗比較窄的話 auto_width 會再縮（圖照樣留一半以上）。"""
        w = self.gui_settings.get("mid_w")
        try:
            a, W = self._main_paned.get_sash(0), int(self.root.winfo_width())
            if self._dead or not w or a is None or W < 400 or getattr(self, "_focus", None):
                return None
            at = max(min(a + int(float(w) * T.PX), W - T.px(410)), a + T.px(380))
            self._main_paned.set_sash(1, at)
            self._schedule_auto_width()
            return at
        except (tk.TclError, TypeError, ValueError):
            _swallowed()
            return None

    def _save_sash(self):
        try:
            old = dict(self.gui_settings.get("panes") or {})
            if getattr(self, "_focus", None):             # 專注模式中：存進入專注前的位置
                main = list(self._focus["sash"])
            elif getattr(self, "_left_rail", False):      # 左欄縮成圖示：中欄的位置照舊
                main = [old.get("main", [None, None])[0], None]
                a, b = (self._main_paned.get_sash(i) for i in range(2))
                if a and b and main[0]:
                    main[1] = main[0] + (b - a)
            else:
                main = [self._main_paned.get_sash(i) for i in range(2)]
            mid = (getattr(self, "_mid_saved", None) if getattr(self, "_mid_focus", None)
                   else self._mid_paned.get_sash(0))          # 放大中：存放大之前的位置
            if getattr(self, "_mid_fitted", None) is not None and mid is not None and abs(mid - self._mid_fitted) <= 3:
                mid = self._mid_base                          # 筆數少而自動縮矮的：存原本的位置
            panes = dict(old, mid=mid)
            if all(v is not None for v in main):          # 左欄一直是圖示、從來沒存過中欄寬度：其他的照樣存（v2.184.0，以前全部都沒存）
                panes["main"] = main
            if getattr(self, "_mid_manual", False):
                panes["mid_own"] = True                       # 自己拖過的：以後不自動調
            if self._text_open and not getattr(self, "_focus", None):
                panes["right"] = self._right_paned.get_sash(0)
            if panes["mid"]:
                self.gui_settings["panes"] = panes
                ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    # ---------------------------------------------------------------- 標題與軸標籤
    def _label_axes(self, fig=None):
        """標題、圖例（隱藏 / 改名 / 位置）、範圍用的子圖編號。摺起來的子圖（多張圖點掉的）也算在內，
        編號才不會因為摺起來一張就跑掉（v2.79.0：摺起來時點掉的圖例項目，打開後跑到別張圖）。"""
        fig = fig or self.fig
        return [ax for ax in fig.axes if (ax.axison or getattr(ax, "name", "") == "3d")
                and not getattr(ax, "lta_inset", False)                    # v2.81.0：擬合殘差的小圖不算
                and (ax.get_visible() or getattr(ax, "_lta_folded", False))]

    @staticmethod
    def _label_value(text):
        return "" if text.strip() == "-" else text

    def _dark_marks(self, again=False):
        """深色版面（v2.166.0）：分析裡畫成黑色的擬合線、點、字調亮（darkfig.darken）；自己設的顏色不動。淺色版面什麼都不做。"""
        if not T.DARK or self._dead:
            return 0
        from . import darkfig as DF
        n = DF.darken(self.fig, [getattr(it, "color", None) for it in (self.last_items or [])])
        if not again:
            self._dark_more = 0
        elif n and self.__dict__.get("_dark_more", 0) < 3:          # 每次重畫最多再補畫三次（不會一直畫下去）
            self._dark_more = self.__dict__.get("_dark_more", 0) + 1
            self.canvas.draw_idle()
        return n

    def _guard_mathtext(self, fig):
        """數學式（$...$）寫錯的標籤、標題、圖例：先當一般文字顯示，狀態列說哪裡要改（不再整張圖畫不出來）。"""
        from ..core import mathsafe as MS
        MS.harden_parser()                       # 解析器一次一個執行緒、看不懂之後清快取（舊 matplotlib 會連帶壞掉）
        found = MS.texts(fig)
        n_fix = MS.fix_glyphs(fig, found)        # −、₀ 這些字型裡沒有的字換成畫得出來的寫法
        bad = MS.sanitize(fig, found)
        msg = kind = None
        if bad:                                  # 等「完成：…」那一行之後再說（不然馬上被蓋掉）
            msg = f"⚠ 這個數學式看不懂，先照原樣顯示：{bad[0][:40]}　→ 到「✎ 標題、軸標籤與範圍」改（{MS.HINT}）"
            kind = "warn"
            self._mathtext_warn = msg
        elif n_fix and MS.needs_glyph_fix() and not getattr(self, "_glyph_told", False):   # 舊 matplotlib：每次開軟體只說一次，免得以為標籤被改掉
            self._glyph_told = True
            msg, kind = MS.GLYPH_NOTE, "info"
        if msg:
            try:
                self.root.after(1, lambda: self.status(msg, kind))
            except Exception:
                self.status(msg, kind)
        return bad

    # ---------------------------------------------------------------- 座標範圍（通用：每個功能、每張子圖各自記住）
    @staticmethod
    def _parse_lim(pair):
        out = []
        for x in (pair or [None, None])[:2]:
            try:
                out.append(float(x) if x not in (None, "") else None)
            except (TypeError, ValueError):
                out.append(None)
        while len(out) < 2:
            out.append(None)
        return out

    @staticmethod
    def _axis_key(lab):
        """「套到同類」用的軸名稱：舊 matplotlib 畫完會把「−」「₀」換成畫得出來的寫法（mathsafe.fix_glyphs），
        換之前、換之後要當成同一個名稱。"""
        from ..core import mathsafe as MS
        return MS.safe_glyphs(str(lab or "").strip())

    def _shared_ranges(self):
        """「套到同類」設定的範圍：{軸名稱（例如 'B⊥ (μT)'）: [下限, 上限]}，所有功能裡同樣軸名稱的圖都用（存在這個資料庫）。"""
        return self._view.setdefault("shared_ranges", {}) if isinstance(getattr(self, "_view", None), dict) else {}

    @staticmethod
    def _ykey(ax):
        """記住 Y 範圍用的名字（v2.159.0）：再處理過的圖 Y 是別的量，和原本的分開記（"ylim@diff→log"）；拿掉再處理就用回原本的。"""
        post = getattr(ax, "_lta_post", None)
        return "ylim@" + "→".join(post) if post else "ylim"

    def _effective_lims(self, a, k, ax):
        """一張子圖實際要用的範圍：這個功能自己設定的 > 同類（依軸名稱）> 自動。回傳 {"xlim": (值, 來源), …}。"""
        own = ((self.labels.get(a.name) or {}).get("axes") or {}).get(str(k), {})
        shared = self._shared_ranges()
        out = {}
        for key, getlab in (("xlim", ax.get_xlabel), ("ylim", ax.get_ylabel)):
            mine = self._ykey(ax) if key == "ylim" else key
            if own.get(mine) and self._parse_lim(own.get(mine)) != [None, None]:
                out[key] = (own[mine], "own")
            else:
                try:
                    lab = getlab().strip()
                except Exception:
                    lab = ""
                got = (shared.get(self._axis_key(lab)) or shared.get(lab)) if lab else None
                if got:
                    out[key] = (got, "shared")
        return out

    def _apply_ranges(self, a, fig=None):
        """把使用者設定的 X / Y 範圍套到各子圖（色條不套）：這個功能自己的設定優先，沒有的話用「同類」（依軸名稱）。"""
        fig = fig or self.fig
        axes = self._label_axes(fig)
        cbars = ST.colorbar_axes(fig)
        for k, ax in enumerate(axes):
            if ax in cbars:
                continue
            d = {key: val for key, (val, _src) in self._effective_lims(a, k, ax).items()}
            if not d:
                continue
            for key, setter in (("xlim", ax.set_xlim), ("ylim", ax.set_ylim)):
                lo, hi = self._parse_lim(d.get(key))
                if lo is not None and hi is not None and lo == hi:
                    continue
                if lo is not None:
                    setter(left=lo) if key == "xlim" else setter(bottom=lo)
                if hi is not None:
                    setter(right=hi) if key == "xlim" else setter(top=hi)
                    if key == "xlim":
                        ax._lta_xfixed = True                 # 右邊界是使用者定的：曲線旁的字不要再把它往外推（_room_for_end_labels）

    @staticmethod
    def _fmt_lim(v):
        """座標範圍的數字：有效位數夠用但不冗長（例如 -800、0.0123、1.5e-07）。"""
        try:
            v = float(v)
        except (TypeError, ValueError):
            return ""
        if not np.isfinite(v):
            return ""
        return f"{v:.4g}"

    def _range_axes_list(self, fig=None):
        """可以調範圍的子圖：[(在 _label_axes 裡的編號, 顯示名稱)]（色條不算）。"""
        fig = fig or self.fig
        axes = self._label_axes(fig)
        cbars = ST.colorbar_axes(fig)
        out = []
        for k, ax in enumerate(axes):
            if ax in cbars:
                continue
            t = (ax.get_title() or ax.get_ylabel() or "").strip().replace("\n", " ")
            t = re.sub(r"\$[^$]*\$", "", t).strip()
            out.append((k, f"{len(out) + 1}. {t[:14]}" if t else f"第 {len(out) + 1} 張"))
        return out

    def _range_typed(self, ev, key):
        if ev.keysym in ("Return", "KP_Enter", "Tab", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        self._range_dirty.add(key)                       # 使用者正在改：畫面更新時不要把他打的字蓋掉
        try:
            self.range_entries[key].configure(style="TEntry")
        except (tk.TclError, KeyError):
            pass

    def _on_range_axis(self):
        names = [n for _k, n in self._range_ax_map]
        try:
            i = names.index(self._range_ax_var.get())
        except ValueError:
            i = 0
        self._range_ax_idx = self._range_ax_map[i][0] if self._range_ax_map else 0
        self._range_dirty.clear()
        self._refresh_range_row(live=True)

    def _refresh_range_row(self, a=None, live=None):
        """座標範圍那一列：使用者設定的值（黑字）；自動的那邊填現在顯示的範圍（灰字，看得到整張圖的範圍，可以直接改）。
        live=False：還沒畫圖（剛換功能），自動的那邊先空著。"""
        a = a or self.current.get(self.category)
        if a is None or not hasattr(self, "range_vars"):
            return
        if live is None:
            live = True
        fig_axes = self._label_axes(self.fig) if live else []
        self._range_ax_map = self._range_axes_list() if live else self._range_ax_map
        if self._range_ax_map and self._range_ax_idx not in [k for k, _n in self._range_ax_map]:
            self._range_ax_idx = self._range_ax_map[0][0]
        try:
            names = [n for _k, n in self._range_ax_map]
            cur = next((n for k, n in self._range_ax_map if k == self._range_ax_idx), "")
            self._range_ax_var.set(cur)
            self._range_ax_box.configure(values=names)       # （那一列還沒展開過 = None → AttributeError，下面接住）
            if len(names) > 1:
                if not self._range_ax_box.winfo_ismapped():
                    self._range_ax_box.pack(side="left", padx=(4, 0), after=self._range_ax_group.winfo_children()[0])
            else:
                self._range_ax_box.pack_forget()
        except (tk.TclError, IndexError, AttributeError):
            pass
        d = ((self.labels.get(a.name) or {}).get("axes") or {}).get(str(self._range_ax_idx), {})
        ax = fig_axes[self._range_ax_idx] if self._range_ax_idx < len(fig_axes) else None
        eff = self._effective_lims(a, self._range_ax_idx, ax) if ax is not None else {}
        self._range_auto = {}
        self._range_from_shared = {k[0] for k, (_v, src) in eff.items() if src == "shared"}
        for axis in ("x", "y"):
            store = self._ykey(ax) if axis == "y" and ax is not None else axis + "lim"
            fixed = self._parse_lim((eff.get(axis + "lim") or (d.get(store), ""))[0])
            cur = None
            if ax is not None:
                try:
                    cur = ax.get_xlim() if axis == "x" else ax.get_ylim()
                except Exception:
                    cur = None
            for j, end in enumerate(("lo", "hi")):
                key = (axis, end)
                if key in self._range_dirty:
                    continue
                if fixed[j] is not None:
                    txt, style = self._fmt_lim(fixed[j]), "TEntry"
                else:
                    txt = self._fmt_lim(cur[j]) if cur is not None else ""
                    style = "Auto.TEntry"
                    self._range_auto[key] = txt
                self.range_vars[key].set(txt)
                try:
                    self.range_entries[key].configure(style=style)
                except (tk.TclError, KeyError):
                    pass

    def _range_follow_view(self):
        """用工具列縮放 / 平移後：自動的那幾格跟著顯示現在看到的範圍（和整張圖不一樣時變黑字，按「套用」就固定下來）。"""
        if not hasattr(self, "range_vars") or not self._range_ax_map:
            return
        axes = self._label_axes(self.fig)
        if self._range_ax_idx >= len(axes):
            return
        ax = axes[self._range_ax_idx]
        try:
            lims = {"x": ax.get_xlim(), "y": ax.get_ylim()}
        except Exception:
            return
        for (axis, end), auto in list(self._range_auto.items()):
            key = (axis, end)
            if key in self._range_dirty:
                continue
            txt = self._fmt_lim(lims[axis][0 if end == "lo" else 1])
            if self.range_vars[key].get() != txt:
                self.range_vars[key].set(txt)
            try:
                self.range_entries[key].configure(style="Auto.TEntry" if txt == auto else "TEntry")
            except (tk.TclError, KeyError):
                pass

    def focus_axis_range(self):
        """Ctrl+K「調整圖的顯示範圍」：打開「⚙ 通用・範圍」那一列，游標放在 X 的下限。"""
        if "general" not in getattr(self, "_rows_open", set()):
            try:
                self._toggle_row("general")
            except Exception:
                _swallowed()
        try:
            self.range_entries[("x", "lo")].focus_set()
        except (tk.TclError, KeyError, AttributeError):
            pass
        self.status("座標範圍：灰字是現在整張圖的範圍，改成想要的數字按 Enter；好幾張子圖時先在左邊選哪一張", "info")

    def range_fixed(self, a=None):
        """這個功能目前固定了哪些範圍：{子圖編號: {"xlim": [lo, hi], "ylim": [...]}}（None = 自動）。"""
        a = a or self.current.get(self.category)
        return ((self.labels.get(a.name) or {}).get("axes") or {}) if a is not None else {}

    def _set_range_from_row(self, clear=False, replot=True):
        a = self.current.get(self.category)
        if a is None:
            return
        idx = str(getattr(self, "_range_ax_idx", 0))
        if clear:                                        # 「自動」：同類（依軸名稱）設定的這張圖的軸也一起取消
            axes = self._label_axes(self.fig)
            k = int(idx)
            if k < len(axes):
                sh = self._shared_ranges()
                for lab in (axes[k].get_xlabel().strip(), axes[k].get_ylabel().strip()):
                    if lab and (sh.pop(self._axis_key(lab), None) is not None) | (sh.pop(lab, None) is not None):
                        self.status(f"「{lab}」的同類範圍也取消了", "info")
        d = self.labels.setdefault(a.name, {}).setdefault("axes", {}).setdefault(idx, {})
        changed = []
        axes_ = self._label_axes(self.fig)
        ykey = self._ykey(axes_[int(idx)]) if int(idx) < len(axes_) else "ylim"
        for axis in ("x", "y"):
            store = ykey if axis == "y" else "xlim"
            old = self._parse_lim(d.get(store))
            lim = []
            for j, end in enumerate(("lo", "hi")):
                key = (axis, end)
                txt = "" if clear else self.range_vars[key].get().strip()
                if not txt:
                    lim.append(None)
                elif key in self._range_auto and txt == self._range_auto[key] and old[j] is None:
                    lim.append(None)                     # 灰字沒改 = 還是自動
                else:
                    try:
                        lim.append(float(txt.replace("−", "-")))
                    except ValueError:
                        self.status(f"座標範圍「{txt}」不是數字", "error")
                        return
            if lim[0] is not None and lim[1] is not None and lim[0] == lim[1]:
                self.status(f"{axis.upper()} 的兩端一樣（{lim[0]:g}），看不到東西：改一下", "warn")
                return
            if lim == [None, None]:
                d.pop(store, None)
            else:
                d[store] = lim
            if lim != old:
                changed.append(axis.upper())
        if not d:
            self.labels[a.name]["axes"].pop(idx, None)
        self._range_dirty.clear()
        self._save_per_run()
        which = next((n for k, n in self._range_ax_map if str(k) == idx), "") if len(self._range_ax_map) > 1 else ""
        self.status(("座標範圍：回到整張圖" if clear else "已套用座標範圍（依功能記住）")
                    + (f"　{which}" if which else ""), "ok")
        if replot and (self.result is not None or self.tree.selection()):
            self.plot()

    def share_range(self):
        """「套到同類」：這張圖現在設定的範圍，套到所有功能裡「軸名稱一樣」的圖（例如 X 軸是 B⊥ (μT) 的色圖、切換電流…）。"""
        a = self.current.get(self.category)
        if a is None:
            return None
        self._set_range_from_row(replot=False)           # 先把格子裡的值存起來
        axes = self._label_axes(self.fig)
        k = int(getattr(self, "_range_ax_idx", 0))
        if k >= len(axes):
            return None
        ax = axes[k]
        eff = self._effective_lims(a, k, ax)
        sh = self._shared_ranges()
        done = []
        for key, getlab in (("xlim", ax.get_xlabel), ("ylim", ax.get_ylabel)):
            if key in eff:
                lab = getlab().strip()
                if lab:
                    sh.pop(lab, None)
                    sh[self._axis_key(lab)] = list(self._parse_lim(eff[key][0]))
                    done.append((key[0].upper(), lab))
        if not done:
            self.status("先在這張圖設定範圍（改數字按 Enter），再按「套到同類」", "warn")
            return None
        self._save_per_run()
        txt = "、".join(f"{ax_} 軸是「{M.plain(lab)}」" for ax_, lab in done)
        self.status(f"已套用到所有 {txt} 的圖（換到其他功能也會用這個範圍；那張圖自己改過的優先；「自動」= 一起取消）", "ok")
        if self.result is not None or self.tree.selection():
            self.plot()
        return dict(done)

    # ---------------------------------------------------------------- 通用設定：疊圖平移、Y log、平滑、電流單位
    YLOG_FALLBACK = P("_ylog", "Y 軸 log", False)

    @staticmethod
    def _general_map(a):
        """這個功能的哪些參數由「通用設定」那一列控制。"""
        keys = {q.key for q in a.global_params}
        off = next((k for k in ("offset", "d2_offset") if k in keys), None)
        if "smooth" in keys:
            sm = "smooth"
        elif "window" in keys and "method" in keys:
            sm = "window+method"
        else:
            sm = None
        log = ("ylog" if "ylog" in keys else "log" if "log" in keys      # 色圖：log10 dV/dI（色階＋切線）
               else ("_ylog" if a.category == "1D" else None))
        return {"offset": off, "smooth": sm, "ylog": log}

    def _general_hidden(self, a):
        g = self._general_map(a)
        hide = {g["offset"], g["ylog"]} - {None}
        if g["smooth"] == "window+method":
            hide |= {"window", "method"}
        elif g["smooth"]:
            hide.add(g["smooth"])
        return hide

    def _bind_general(self, a):
        if not hasattr(self, "gen_vars"):
            return
        g = self._general_map(a)
        store = a.store_key
        defs = {q.key: q for q in a.global_params}
        try:
            self.gen_widgets["offset"].configure(increment=self._offset_step())
        except (tk.TclError, AttributeError, KeyError):
            pass
        self._gen_loading = True
        try:
            if "offset_auto" in self.gen_widgets:
                self.gen_widgets["offset_auto"].state(["!disabled"] if g["offset"] else ["disabled"])
            for extra in ("stack_dir", "end_labels"):
                if extra in self.gen_widgets:
                    self.gen_widgets[extra].state(["!disabled"] if g["offset"] else ["disabled"])
            try:                                             # 色圖的 log 是取 log10（色階和右邊切線一起）
                self.gen_widgets["ylog"].configure(text="log₁₀（色階＋切線）" if g["ylog"] == "log" else "Y 軸 log")
            except (tk.TclError, KeyError):
                pass
            if "offset_each" in self.gen_widgets:
                self.gen_widgets["offset_each"].state(["!disabled"] if g["offset"] else ["disabled"])
            for name, key in g.items():
                w = self.gen_widgets.get(name)               # 那一列還沒展開過：只更新數值
                if w is not None:
                    w.state(["disabled"] if key is None else ["!disabled"])
                if key is None:
                    self.gen_vars[name].set(False if name == "ylog" else "")
                    continue
                if name == "ylog":
                    q = defs.get(key, self.YLOG_FALLBACK)
                    self.gen_vars[name].set(bool(q.parse(self._param_var(store, q).get())))
                elif key == "window+method":
                    meth = self._param_var(store, defs["method"]).get()
                    win = self._param_var(store, defs["window"]).get()
                    self.gen_vars[name].set(win if "Savitzky" in meth else "0")
                else:
                    self.gen_vars[name].set(self._param_var(store, defs[key]).get())
        finally:
            self._gen_loading = False

    def _wheel_offset(self, event, direction=None):
        """疊圖平移：滑鼠滾輪一格加減一個「適當的步長」（依目前圖的 Y 範圍）。"""
        if "disabled" in str(self.gen_widgets["offset"].state()):
            return "break"
        d = direction if direction is not None else (1 if getattr(event, "delta", 0) > 0 else -1)
        step = self._offset_step()
        try:
            v = float(self.gen_vars["offset"].get() or 0)
        except ValueError:
            v = 0.0
        self.gen_vars["offset"].set(f"{round(v + d * step, 10):g}")
        self._commit_general()
        return "break"

    def _offset_step(self):
        """Y 範圍的 1/20，取 1、2、5 × 10ⁿ 的整數步長。"""
        try:
            ax = self._label_axes()[0]
            lo, hi = ax.get_ylim()
            span = abs(hi - lo) / 20
        except Exception:
            span = 1.0
        if not np.isfinite(span) or span <= 0:
            return 1.0
        e = 10 ** np.floor(np.log10(span))
        for m in (1, 2, 5, 10):
            if span <= m * e:
                return float(m * e)
        return float(10 * e)

    def _commit_general(self, event=None):
        if getattr(self, "_gen_loading", False):
            return
        a = self.current.get(self.category)
        if a is None:
            return
        g = self._general_map(a)
        store = a.store_key
        defs = {q.key: q for q in a.global_params}
        if g["offset"]:
            v = self.gen_vars["offset"].get().strip() or "0"
            var = self._param_var(store, defs[g["offset"]])
            if var.get() != v:
                var.set(v)
        if g["ylog"]:
            var = self._param_var(store, defs.get(g["ylog"], self.YLOG_FALLBACK))
            if bool(var.get()) != bool(self.gen_vars["ylog"].get()):
                var.set(bool(self.gen_vars["ylog"].get()))
        if g["smooth"]:
            try:
                n = int(float(self.gen_vars["smooth"].get().strip() or 0))
            except ValueError:
                n = 0
            if g["smooth"] == "window+method":
                from ..analysis1d._common import METHODS as DM
                mv = self._param_var(store, defs["method"])
                want = DM[1] if n >= 3 else DM[0]
                if n >= 3:
                    wv = self._param_var(store, defs["window"])
                    if wv.get() != str(n):
                        wv.set(str(n))
                if mv.get() != want:
                    mv.set(want)
            else:
                var = self._param_var(store, defs[g["smooth"]])
                if var.get() != str(n):
                    var.set(str(n))

    def _apply_current_unit(self):
        """電流單位、磁場單位（v2.56.0）→ M.UNIT_OVERRIDE（所有圖、run 清單的範圍都照它）。"""
        have = hasattr(self, "gen_vars")
        scale = M.UNIT_CHOICES.get(self.gen_vars["unit"].get() if have else self.gui_settings.get("current_unit", "自動"))
        bscale = M.FIELD_CHOICES.get(self.gen_vars["bunit"].get() if have else self.gui_settings.get("field_unit", "自動"))
        vscale = M.VOLT_CHOICES.get(self.gen_vars["vunit"].get() if have and "vunit" in self.gen_vars
                                    else self.gui_settings.get("volt_unit", "自動"))
        M.UNIT_OVERRIDE.clear()
        if scale is not None:
            M.UNIT_OVERRIDE["A"] = scale
        if bscale is not None:
            M.UNIT_OVERRIDE["T"] = bscale
        if vscale is not None:
            M.UNIT_OVERRIDE["V"] = vscale

    def _on_current_unit(self, event=None):
        self.gui_settings["current_unit"] = self.gen_vars["unit"].get()
        ST.save_settings(self.gui_settings)
        self._apply_current_unit()
        self.status(f"電流單位：{self.gen_vars['unit'].get()}（所有圖）", "ok")
        try:
            self._fill_tree()                                 # run 清單的範圍欄也換單位（v2.56.0）
        except Exception:
            _swallowed()
        if self.result is not None or self.tree.selection():
            self.plot()

    def _on_volt_unit(self, event=None):
        """電壓單位（v2.74.0，使用者 2026-12-17「增加平常常用的選項，例如電壓」）：所有圖量到的電壓、偏壓（閘極電壓照自動）。"""
        self.gui_settings["volt_unit"] = self.gen_vars["vunit"].get()
        ST.save_settings(self.gui_settings)
        self._apply_current_unit()
        self.status(f"電壓單位：{self.gen_vars['vunit'].get()}（所有圖的電壓；閘極電壓照自動）", "ok")
        try:
            self._fill_tree()
        except Exception:
            _swallowed()
        if self.result is not None or self.tree.selection():
            self.plot()

    def _on_field_unit(self, event=None):
        """磁場單位（v2.56.0，使用者 2026-12-15「磁場的大小也要能更改 mT、μT 等等」）：所有圖的磁場軸、run 清單的 B 範圍。"""
        self.gui_settings["field_unit"] = self.gen_vars["bunit"].get()
        ST.save_settings(self.gui_settings)
        self._apply_current_unit()
        self.status(f"磁場單位：{self.gen_vars['bunit'].get()}（所有圖）", "ok")
        try:
            self._fill_tree()                                 # run 清單的「B 範圍」也換單位（選取保留）
        except Exception:
            _swallowed()
        if self.result is not None or self.tree.selection():
            self.plot()

    def _apply_fallback_log(self, a, fig=None):
        """1D 功能本身沒有「Y 軸 log」時，由通用設定直接把 Y 軸改成 log。"""
        fig = fig or self.fig
        if self._general_map(a)["ylog"] != "_ylog":
            return
        var = self.param_vars.get(a.store_key, {}).get("_ylog")
        on = bool(var.get()) if var is not None else bool(self.saved_params.get(a.store_key, {}).get("_ylog"))
        if not on:
            return
        cbars = ST.colorbar_axes(fig)
        for ax in self._label_axes(fig):
            if ax not in cbars:
                ax.set_yscale("log")

    # ---------------------------------------------------------------- 整張圖的標題：預設用資料名稱（實驗描述），可以改
    def auto_title(self, items=None):
        """沒改過標題時用的「資料名稱」：選的資料都是同一個名稱（實驗描述）→ 那個名稱；名稱不一樣 → 寫相同的那幾段（接點、溫度…；
        不同的在圖例，v2.174.0，使用者 2026-12-27「相同的東西可以寫在標題裡」）；沒有相同的 → 空白。
        ⚙ 標題視窗的「沒填時用資料名稱當標題」取消勾選 → 一律空白（使用者 2026-12-15）。"""
        if not self.gui_settings.get("auto_title", True):
            return ""
        items = self.last_items if items is None else items
        names, ids = [], []
        for it in items or ():
            info = getattr(it, "info", None)
            n = str(getattr(info, "exp_name", "") or "").strip()
            if n and n not in names:
                names.append(n)
            rid = getattr(info, "run_id", None)
            if rid is not None and rid not in ids:
                ids.append(int(rid))
        if len(names) > 1:
            from ..core.runfilter import common_name
            same = common_name([it.info for it in items if getattr(it, "info", None) is not None])
            return self.run_title(same, ids) if same else ""
        return self.run_title(names[0], ids) if names else ""      # v2.92.1（使用者 2026-12-21）：標題標第幾個 run

    def _short_title(self, auto, items=None):
        """(短標題, 圖下方的小字)：自動標題比圖寬時 →（「run 9 · 1.6 K」, 完整名稱）；放得下 → ("", "")。"""
        try:
            from matplotlib.textpath import TextToPath
            from matplotlib.font_manager import FontProperties
            w_pt = TextToPath().get_text_width_height_descent(auto, FontProperties(size=11), ismath=False)[0]
            if w_pt <= self.fig.get_figwidth() * 72 * 0.92:
                return "", ""
        except Exception:
            if len(auto) <= 45:
                return "", ""
        items = self.last_items if items is None else items
        infos = [getattr(it, "info", None) for it in items or ()]
        ids = sorted({int(i.run_id) for i in infos if i is not None and getattr(i, "run_id", None) is not None})
        from ..core.runfilter import shared
        tag = " · ".join(t for t in (self.run_title("", ids) if ids else "", shared(infos)) if t)      # 相同的溫度、磁場、閘極（v2.174.0；以前只有溫度）
        if not tag:
            return "", ""
        names = {str(getattr(i, "exp_name", "") or "").strip() for i in infos if i is not None}
        return tag, (next(iter(names)) if len(names) == 1 else auto)

    @staticmethod
    def run_title(name, ids):
        """「run 12 · 名稱」；好幾筆同名：「run 7, 8 · 名稱」，超過 4 筆「run 7–15（9 筆）· 名稱」。"""
        from ..core.runfilter import run_span
        tag = run_span(ids)
        if not tag:
            return name
        return f"{tag} · {name}" if name else tag

    # ---------------------------------------------------------------- 文字標籤改在哪裡：這張圖 / 這個分析的所有圖（使用者 2026-12-15）
    TEXT_KEYS = ("title", "xlabel", "ylabel", "zlabel")

    def _plot_key(self, items=None):
        """「這張圖」= 這個分析 + 選的這幾筆資料（run 編號排好）。"""
        items = self.last_items if items is None else items
        ids = sorted({int(getattr(getattr(it, "info", None), "run_id", 0) or 0) for it in items or ()})
        return "runs:" + ",".join(str(i) for i in ids) if ids else ""

    def _plot_labels(self, a, items=None, create=False):
        """只給這張圖的標題、軸標籤：labels[分析]["plots"][「runs:16」或「runs:7,8」]（比這個分析的設定優先）。"""
        key = self._plot_key(items)
        if not key:
            return {}
        if create:
            return self.labels.setdefault(a.name, {}).setdefault("plots", {}).setdefault(key, {})
        return ((self.labels.get(a.name) or {}).get("plots") or {}).get(key) or {}

    def _drop_plot_labels(self, a, items=None, keys=None, k=None):
        """這張圖自己的設定拿掉（改成「這個分析的所有圖」時），空了就整個刪掉。"""
        plots = (self.labels.get(a.name) or {}).get("plots") or {}
        key = self._plot_key(items)
        d = plots.get(key)
        if not d:
            return
        if keys is None or "suptitle" in keys:
            d.pop("suptitle", None)
        for idx, ad in list((d.get("axes") or {}).items()):
            if k is not None and str(k) != idx:
                continue
            for kk in (keys or self.TEXT_KEYS):
                ad.pop(kk, None)
            if not ad:
                d["axes"].pop(idx, None)
        if not d.get("axes"):
            d.pop("axes", None)
        if not d:
            plots.pop(key, None)

    def label_scope(self):
        """上次選的「改在哪裡」：plot = 只有這張圖（預設）、analysis = 這個分析的所有圖。"""
        return "analysis" if self.gui_settings.get("label_scope") == "analysis" else "plot"

    def _set_label_scope(self, scope):
        if scope != self.gui_settings.get("label_scope"):
            self.gui_settings["label_scope"] = scope
            ST.save_settings(self.gui_settings)

    def _scope_text(self, a, items=None):
        ids = self._plot_key(items)[5:]
        return (f"只有這張圖（run {ids}）" if ids else "只有這張圖"), f"「{a.name}」的所有圖（換資料也一樣）"

    def _suptitle_for(self, a, items=None):
        """(要顯示的標題, 自動的標題, 有沒有自己改過)。存的標題剛好是這個資料庫「另一筆」資料的名稱
        （以前要自己打資料名稱，換一筆資料標題就不對了）→ 當成沒改過，用這一筆的名稱。"""
        auto = self.auto_title(items)
        own = str(self._plot_labels(a, items).get("suptitle") or "").strip()
        if own:                                          # 只給這張圖的標題最優先
            return own, auto, True
        saved = str((self.labels.get(a.name) or {}).get("suptitle") or "").strip()
        if saved and saved != auto:                      # 存的是某一筆的資料名稱（或「run N · 名稱」）→ 當成沒改過
            names = {str(getattr(r, "exp_name", "") or "").strip() for r in self.all_runs}
            if saved in names or (" · " in saved and saved.startswith("run ") and saved.split(" · ", 1)[1] in names):
                saved = ""
        return (saved or auto), auto, bool(saved)

    def _sync_title(self, a=None, items=None, force=False):
        """左邊「標題」欄位寫現在這張圖的標題；正在打字時不動它。"""
        if not hasattr(self, "title_var"):
            return
        try:
            if not force and self.root.focus_get() is self.title_entry:
                return
        except (KeyError, tk.TclError):
            pass
        a = a or self.current[self.category]
        shown = self._suptitle_for(a, items)[0]
        self._title_shown = shown
        self.title_var.set(shown)

    def focus_title(self):
        """Ctrl+K「圖的標題」：游標放到「標題」那一格（收起來時改開 ✎ 視窗）。"""
        if self.title_entry.winfo_ismapped():
            self.title_entry.focus_set()
            self.title_entry.icursor("end")
            self.status("打標題，按 Enter 套用；清空 = 自動", "info")
            return True
        self.edit_labels()
        return False

    def set_fig_title(self, text, quiet=False):
        """改整張圖的標題（左邊「標題」欄位）：清空或和自動的一樣 → 回到自動。和 ✎ 視窗存在同一個地方。回傳有沒有改。"""
        text = " ".join(str(text or "").split())
        if text == str(getattr(self, "_title_shown", "") or "").strip():
            return False
        if not getattr(self, "last_items", None):
            if not quiet:
                self.status("先畫出圖，再設定標題", "warn")
            return False
        a = self.current[self.category]
        own = "" if text == self.auto_title() else text
        if own and self.label_scope() == "plot":
            self._plot_labels(a, create=True)["suptitle"] = own
        else:                                            # 這個分析的所有圖、或回到自動：這張圖自己的也拿掉
            self._drop_plot_labels(a, keys=("suptitle",))
            if own or (self.labels.get(a.name) or {}).get("suptitle"):
                self.labels.setdefault(a.name, {})["suptitle"] = own
        self._save_per_run()
        self._title_shown = own or self.auto_title()
        self.title_var.set(self._title_shown)
        self.status(f"標題：{own}" if own else "標題回到自動", "ok")
        self.plot()
        return True

    def _drop_dup_titles(self):
        """v2.112.0：圖的大標題已經寫了「run 9 · 1.6 K」，子圖又只寫「run 9」→ 重複的那一行拿掉（只有一張子圖有標題、
        而且它的字整個包含在大標題裡才拿；改過名字的、好幾張子圖各有標題的不動）。回傳拿掉幾個。"""
        st = getattr(self.fig, "_suptitle", None)
        sup = (st.get_text() if st is not None else "").strip()
        if not sup:
            return 0
        titled = [ax_ for ax_ in self.fig.axes if ax_.get_visible() and ax_.get_title().strip()]
        if len(titled) != 1:
            return 0
        t = titled[0].get_title().strip()
        if t and t != sup and t in sup:
            titled[0].set_title("")
            return 1
        return 0

    def _apply_labels(self, a, items=None):
        self.fig._lta_legend = self.gui_settings.get("legend_place", "auto")
        for ax_ in self.fig.axes:                        # v2.97.0：子圖標題、軸標籤比圖寬時自動換行（不被切掉）
            try:
                ax_.title.set_wrap(True)
                ax_.xaxis.label.set_wrap(True)
            except Exception:
                _swallowed()
        ov = self.labels.get(a.name) or {}
        shown, auto, custom = self._suptitle_for(a, items)
        if custom:
            self.fig.suptitle(self._label_value(shown))
        elif auto and not getattr(self.fig, "_suptitle", None):          # 功能自己沒有標題：用資料名稱
            short, foot = self._short_title(auto, items)
            if short:                                    # v2.97.0：太長（要換行）→ 標題只放 run 和溫度，名稱放在圖下方的小字
                self.fig.suptitle(short, fontsize=11)
                if getattr(self.fig, "_supxlabel", None) is None:
                    self.fig.supxlabel(foot, fontsize=7.5, color="#666666", wrap=True)
            else:
                self.fig.suptitle(auto, fontsize=11, wrap=True)
        self._drop_dup_titles()
        self.tags_into_title(custom)                                     # v2.153.0：做了哪些處理接在標題後面
        line = self.snap_fig_line(items)                                 # ⓘ 儀器設定「加到圖上」：標題下面一行
        if line:
            st = getattr(self.fig, "_suptitle", None)
            old = st.get_text() if st is not None else ""
            if not old.endswith(line):
                if st is None:
                    self.fig.suptitle(line, fontsize=10)
                else:
                    st.set_text((old + "\n" if old else "") + line)
        axes = self._label_axes()
        for idx, pos in (ov.get("legend") or {}).items():
            k = int(idx)
            if k < len(axes) and axes[k].get_legend() is not None:
                self._place_saved_legend(axes[k], pos)
        self._apply_legend_titles(ov)                                   # v2.153.0：改過的圖例標題
        for idx, names in (ov.get("legend_names") or {}).items():      # 點兩下圖例改的名字（只改這張圖）
            k = int(idx)
            leg = axes[k].get_legend() if k < len(axes) else None
            if leg is None:
                continue
            for t in leg.get_texts():
                orig = getattr(t, "lta_orig", t.get_text())
                if orig in names and names[orig]:
                    t.lta_orig = orig
                    t.set_text(self._label_value(names[orig]))
        for idx, hidden in (ov.get("hidden") or {}).items():
            k = int(idx)
            if k < len(axes) and hidden:
                self._apply_hidden(axes[k], hidden, rescale=False)
                axes[k].relim(visible_only=True)
                axes[k].autoscale_view()
        for idx, d in (ov.get("axes") or {}).items():
            k = int(idx)
            if k >= len(axes):
                continue
            ax = axes[k]
            setters = [("title", ax.set_title), ("xlabel", ax.set_xlabel), ("ylabel", ax.set_ylabel)]
            if hasattr(ax, "set_zlabel"):                         # 3D 圖的 Z 軸
                setters.append(("zlabel", ax.set_zlabel))
            for key, setter in setters:
                if d.get(key):
                    setter(self._label_value(d[key]))
        for idx, d in (self._plot_labels(a, items).get("axes") or {}).items():   # 只給這張圖的（最優先）
            k = int(idx)
            if k >= len(axes):
                continue
            ax = axes[k]
            for key in self.TEXT_KEYS:
                if d.get(key):
                    setter = {"title": ax.set_title, "xlabel": ax.set_xlabel, "ylabel": ax.set_ylabel,
                              "zlabel": getattr(ax, "set_zlabel", None)}[key]
                    if setter is not None:
                        setter(self._label_value(d[key]))

    def edit_labels(self):
        """✎ 修改圖的標題與軸標籤（依資料庫、分析各自記住；空白 = 自動，「-」= 不顯示）。"""
        a = self.current[self.category]
        if self.result is None:
            ov = self.labels.get(a.name) or {}
            if any(ov.get(k) for k in ("axes", "suptitle", "legend_names")):   # 可能就是存的標籤讓圖畫不出來：給一條路救回來
                if messagebox.askyesno("標題、軸標籤與範圍",
                                       f"這張圖現在畫不出來，所以打不開這個視窗。\n\n要把「{a.name}」存的標題、軸標籤、範圍、"
                                       "圖例名稱都恢復自動，再畫一次嗎？（只改這個分析，其他分析不動）", parent=self.root):
                    for k in ("axes", "suptitle", "legend_names"):
                        ov.pop(k, None)
                    self._save_per_run()
                    self.plot()
                    self.status(f"「{a.name}」的標題、軸標籤、範圍已恢復自動", "ok")
                return
            self.status("先畫出圖，再修改標題與軸標籤", "warn")
            return
        ov = self.labels.setdefault(a.name, {})
        win = tk.Toplevel(self.root)
        win.title(f"標題、軸標籤與範圍 — {a.name}")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(self.root)
        tk.Label(dlg, text="整張圖的標題預設是資料名稱（實驗描述），可以直接改；空白 = 自動（灰字是目前的自動文字）；"
                 "輸入「-」= 不顯示；可用 $...$ 寫數學式，例如 $I_c$ (mA)。\n"
                 "範圍用圖上的單位，只填一邊也可以（例如 Y 範圍 0 ~ 空白 = 只看正的部分）。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(680), justify="left").pack(anchor="w", padx=12, pady=(10, 4))
        own = self._plot_labels(a)
        scope_var = tk.StringVar(value="plot" if own else self.label_scope())
        sc = tk.Frame(dlg, bg=T.CARD)
        sc.pack(fill="x", padx=12, pady=(0, 4))
        tk.Label(sc, text="標題、軸標籤改在：", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).pack(side="left")
        t_plot, t_ana = self._scope_text(a)
        for val, txt, tip in (("plot", t_plot, "只改現在選的這幾筆資料的這張圖；換別筆資料不受影響"),
                              ("analysis", t_ana, "這個分析的每一張圖都用這些標籤（換一筆資料也一樣）；這張圖自己改過的會改回跟著這裡")):
            rb_ = ttk.Radiobutton(sc, text=txt, value=val, variable=scope_var)
            rb_.pack(side="left", padx=(8, 0))
            Tooltip(rb_, tip)
        tk.Label(dlg, text="範圍（X / Y 範圍）一律是這個分析的所有圖；所有圖裡同一個參數一起改名：用「✎ 軸名稱（所有圖）」。",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8), justify="left").pack(anchor="w", padx=12)
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="both", expand=True, padx=12)
        entries = {}
        sup_shown, sup_auto, _sup_custom = self._suptitle_for(a)
        sup_var = tk.StringVar(value=sup_shown)             # 先填好資料名稱（或改過的標題），直接改就好
        tk.Label(body, text="整張圖的標題", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).grid(row=0, column=0, sticky="w", padx=(0, T.px(6)))
        sup_ent = ttk.Entry(body, textvariable=sup_var, width=50)
        sup_ent.grid(row=0, column=1, columnspan=2, sticky="ew", pady=3)
        auto_var = tk.BooleanVar(value=bool(self.gui_settings.get("auto_title", True)))
        tr = tk.Frame(body, bg=T.CARD)
        tr.grid(row=1, column=1, columnspan=2, sticky="w")
        tk.Label(tr, text=f"資料名稱：{sup_auto[:60]}" if sup_auto else "資料名稱：（選的資料名稱不一樣或沒有名稱，不自動加標題）",
                 bg=T.CARD, fg=T.NOTE, font=T.font(9)).pack(side="left")
        rb = ttk.Button(tr, text="↺ 用資料名稱", style="Ghost.TButton",
                        command=lambda: sup_var.set(self.auto_title() if auto_var.get() else ""))
        rb.pack(side="left", padx=6)
        Tooltip(rb, "把上面的標題換回資料名稱（實驗描述）；之後換一筆資料，標題會跟著換")
        acb = ttk.Checkbutton(tr, text="沒填時用資料名稱當標題（所有圖）", variable=auto_var)
        acb.pack(side="left", padx=6)
        Tooltip(acb, "勾選：沒改過標題的圖，自動用資料名稱（實驗描述）當整張圖的標題；取消勾選：不自動加標題")
        cbars = ST.colorbar_axes(self.fig)
        row = 2
        saved_axes = ov.get("axes") or {}
        for k, ax in enumerate(self._label_axes()):
            kind = "色條" if ax in cbars else "子圖"
            tk.Label(body, text=f"{kind} {k + 1}", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                     font=T.font(10, "bold")).grid(row=row, column=0, sticky="w", pady=(8, 0))
            row += 1
            keys = (("ylabel", "標籤"),) if ax in cbars else (("title", "標題"), ("xlabel", "X 標籤"), ("ylabel", "Y 標籤"))
            if hasattr(ax, "get_zlabel"):
                keys = keys + (("zlabel", "Z 標籤"),)
            if ax not in cbars:
                for key, lab, cur in (("xlim", "X 範圍", ax.get_xlim()), (self._ykey(ax), "Y 範圍", ax.get_ylim())):
                    lo, hi = self._parse_lim(saved_axes.get(str(k), {}).get(key))
                    fr = tk.Frame(body, bg=T.CARD)
                    tk.Label(body, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=row, column=0, sticky="w", padx=(12, 0))
                    fr.grid(row=row, column=1, sticky="w", pady=2)
                    vlo = tk.StringVar(value="" if lo is None else f"{lo:g}")
                    vhi = tk.StringVar(value="" if hi is None else f"{hi:g}")
                    ttk.Entry(fr, textvariable=vlo, width=10).pack(side="left")
                    tk.Label(fr, text=" ~ ", bg=T.CARD, fg=T.MUTED).pack(side="left")
                    ttk.Entry(fr, textvariable=vhi, width=10).pack(side="left")
                    tk.Label(body, text=f"目前 {cur[0]:.4g} ~ {cur[1]:.4g}", bg=T.CARD, fg=T.NOTE,
                             font=T.font(9)).grid(row=row, column=2, sticky="w", padx=8)
                    entries[(k, key)] = (vlo, vhi)
                    row += 1
            for key, lab in keys:
                auto = {"title": ax.get_title(), "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel(),
                        "zlabel": ax.get_zlabel() if hasattr(ax, "get_zlabel") else ""}[key]
                var = tk.StringVar(value=((own.get("axes") or {}).get(str(k), {}) or {}).get(key)
                                   or saved_axes.get(str(k), {}).get(key, ""))
                tk.Label(body, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=row, column=0, sticky="w", padx=(12, 0))
                ttk.Entry(body, textvariable=var, width=36).grid(row=row, column=1, sticky="ew", pady=2)
                tk.Label(body, text=auto[:40], bg=T.CARD, fg=T.NOTE, font=T.font(9)).grid(row=row, column=2, sticky="w", padx=8)
                entries[(k, key)] = var
                row += 1
        body.columnconfigure(1, weight=1)

        def apply(close=False):
            from ..core import mathsafe as MS
            bad = [v_.get().strip() for v_ in [sup_var] + [x for x in entries.values() if not isinstance(x, tuple)]
                   if not MS.ok(v_.get().strip())]
            if bad:                                          # 數學式寫錯：不存，說哪裡要改（存了會整張圖畫不出來）
                try:
                    err_lab.configure(text=f"⚠ 這個看不懂：{bad[0][:50]}\n{MS.HINT}")
                except tk.TclError:
                    pass
                return False
            try:
                err_lab.configure(text="")
            except tk.TclError:
                pass
            if bool(auto_var.get()) != bool(self.gui_settings.get("auto_title", True)):
                self.gui_settings["auto_title"] = bool(auto_var.get())
                ST.save_settings(self.gui_settings)
            v = sup_var.get().strip()
            sup_val = "" if v == self.auto_title() else v      # 和資料名稱一樣 = 沒改（換一筆資料會跟著換）
            scope = scope_var.get()
            self._set_label_scope(scope)
            old = ov.get("axes") or {}
            ranges, texts = {}, {}
            for i, d in old.items():                      # 別種再處理記的 Y 範圍（這個視窗沒有列出來的）留著
                for kk, vv in d.items():
                    if kk.startswith("ylim") and (int(i), kk) not in entries:
                        ranges.setdefault(i, {})[kk] = vv
            for (k, key), var in entries.items():
                if isinstance(var, tuple):
                    lim = self._parse_lim([var[0].get().strip(), var[1].get().strip()])
                    if lim != [None, None]:
                        ranges.setdefault(str(k), {})[key] = lim
                elif var.get().strip():
                    texts.setdefault(str(k), {})[key] = var.get().strip()
            if scope == "plot":                       # 只有這張圖：和這個分析的設定一樣的不另外存（之後那邊改了還會跟著）
                axes = {i: dict(d) for i, d in ranges.items()}
                for i, d in old.items():
                    for kk in self.TEXT_KEYS:
                        if d.get(kk):
                            axes.setdefault(i, {})[kk] = d[kk]
                ov["axes"] = axes
                pl = self._plot_labels(a, create=True)
                base_sup = str(ov.get("suptitle") or "")
                if sup_val and sup_val != base_sup:
                    pl["suptitle"] = sup_val
                else:
                    pl.pop("suptitle", None)
                own_axes = {}
                for i, d in texts.items():
                    for kk, vv in d.items():
                        if vv != (old.get(i) or {}).get(kk, ""):
                            own_axes.setdefault(i, {})[kk] = vv
                if own_axes:
                    pl["axes"] = own_axes
                else:
                    pl.pop("axes", None)
                if not pl:
                    self._drop_plot_labels(a)
            else:                                     # 這個分析的所有圖：這張圖自己改過的也改回跟著這裡
                ov["suptitle"] = sup_val
                axes = {i: dict(d) for i, d in ranges.items()}
                for i, d in texts.items():
                    axes.setdefault(i, {}).update(d)
                ov["axes"] = axes
                self._drop_plot_labels(a)
            self._save_per_run()
            if close:
                win.destroy()
            self.plot()
            return True

        def reset():
            self._drop_plot_labels(a)
            sup_var.set(self.auto_title())
            for var in entries.values():
                for v_ in (var if isinstance(var, tuple) else (var,)):
                    v_.set("")
            apply()
        bf = _sf.bar(padx=12, pady=10)
        err_lab = tk.Label(win, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), anchor="w", justify="left")
        err_lab.pack(side="bottom", fill="x", padx=12, before=_sf)
        ttk.Button(bf, text="完成", style="Accent.TButton", command=lambda: apply(True)).pack(side="right")
        ttk.Button(bf, text="套用", style="Ghost.TButton", command=apply).pack(side="right", padx=6)
        ttk.Button(bf, text="全部恢復自動", style="Ghost.TButton", command=reset).pack(side="left")

        def restore_legends():
            ov.pop("legend", None)
            ov.pop("hidden", None)
            self._save_per_run()
            self.plot()
        def restore_legend_names():
            ov.pop("legend_names", None)
            ov.pop("legend_title", None)
            self._save_per_run()
            self.plot()
        ttk.Button(bf, text="圖例名稱恢復自動", style="Ghost.TButton", command=restore_legend_names).pack(
            side="left", padx=6)
        ttk.Button(bf, text="顯示隱藏的曲線、圖例回原位", style="Ghost.TButton",
                   command=restore_legends).pack(side="left", padx=6)
        ttk.Button(bf, text="✎ 軸名稱（所有圖一起改，例如 V → V_ds）", style="Ghost.TButton",
                   command=lambda: (win.destroy(), self.edit_gate_roles())).pack(side="left", padx=6)
        _sf.fit()
        win._title_var, win._auto_var, win._apply = sup_var, auto_var, apply      # （自我測試用）
        win._entries, win._err, win._scope = entries, err_lab, scope_var
        return win

    # ---------------------------------------------------------------- 圖例：點一下隱藏 / 顯示，拖曳移動
    @staticmethod
    def _legend_handles(leg):
        return list(getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []))

    def _legend_at(self, event):
        """滑鼠下面的圖例 → (legend, axes) 或 None。"""
        if event.x is None:
            return None
        fig = getattr(getattr(event, "canvas", None), "figure", None) or self.fig
        for ax in fig.axes:
            leg = ax.get_legend()
            if leg is None or not leg.get_visible() or not ax.get_visible():
                continue
            try:
                if leg.get_window_extent().contains(event.x, event.y):
                    return leg, ax
            except Exception:
                _swallowed()
        return None

    def _legend_press(self, event):
        hit = self._legend_at(event)
        if hit is None:
            return False
        leg, ax = hit
        bb = leg.get_window_extent()
        self._legdrag = dict(leg=leg, ax=ax, x=event.x, y=event.y, x0=bb.x0, y0=bb.y0, moved=False, bg=None)
        return True

    @staticmethod
    def _place_legend(leg, ax, xa, ya):
        leg.set_bbox_to_anchor((xa, ya), transform=ax.transAxes)
        try:
            leg.set_loc("lower left")
        except Exception:
            leg._loc = 3

    def _place_saved_legend(self, ax, pos):
        """圖例放到使用者拖過的位置（v2.154.0）。圖例如果是「圖窄 → 放下面、排成好幾欄」那種形狀，照樣搬過去會是很寬的一塊：
        搬到圖的右邊外面時，自動排版要替它留位置，圖就被擠成一小條（實際重現過：座標軸只剩 13 % 寬）。
        所以：(1) 好幾欄的先重排成一欄（超過 20 項兩欄）再放；(2) 放在座標軸外面而且比整張圖的 42 % 還寬 → 這次不照存的位置，放回右邊預設的地方。"""
        from ..analysis1d._common import relegend, legend_ncols
        leg = ax.get_legend()
        n = len(leg.get_texts())
        if legend_ncols(leg) > (1 if n <= 20 else 2):
            leg = relegend(ax, leg, ncol=1 if n <= 20 else 2) or leg
        self._place_legend(leg, ax, *pos)
        try:
            outside = not (-0.02 <= float(pos[0]) <= 1.0 and -0.02 <= float(pos[1]) <= 1.0)
            wide = leg.get_window_extent(self.canvas.get_renderer()).width > 0.42 * float(self.fig.bbox.width)
        except Exception:
            _swallowed()
            return leg
        if outside and wide:
            leg.set_bbox_to_anchor((1.01, 1), transform=ax.transAxes)
            leg._loc = 2
            self.status("圖例太寬，放在你拖過的位置會把圖擠掉：這次先放回右邊（把圖例拖進圖裡面就不會擠到圖）", "info")
        return leg

    # ---------------------------------------------------------------- v2.154.0：圖的大小要跟著畫面
    def _schedule_size_check(self, delay=700):
        job = self.__dict__.get("_size_job")
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()
        try:
            self._size_job = self.root.after(delay, self._check_fig_size)
        except tk.TclError:
            self._size_job = None

    def _check_fig_size(self, again=None):
        """圖（matplotlib 的畫布）有沒有跟上畫面上那一塊的大小。使用者 2026-12-25 的截圖：圖只佔左邊七成、右邊一塊空白，
        圖例還是「圖很窄」時的排法——像是圖的大小停在舊的。雲端重現不出來，所以這裡不猜原因：停下來之後量一次，
        差超過 3 %（隔 0.5 秒再量還是一樣）就照畫面的大小重新調整、重排、重畫，並記一筆（錯誤記錄裡看得到，下次才知道是什麼情況）。
        順便：圖例是「圖窄才放下面」的排法、現在圖夠寬了 → 重畫一次（放回右邊一欄）。回傳有沒有調整。"""
        self._size_job = None
        if self._dead:
            return False
        try:
            w = self.canvas.get_tk_widget()
            ww, hh = int(w.winfo_width()), int(w.winfo_height())
            fw, fh = (float(v) for v in self.fig.bbox.size)
        except (tk.TclError, TypeError, ValueError):
            return False
        if ww < 50 or hh < 50 or getattr(self.canvas, "_resize_job", None) is not None or not w.winfo_viewable() \
                or getattr(self, "_exporting", False) or self._drag is not None or self._legdrag is not None:
            return False
        if abs(fw - ww) <= max(8, 0.03 * ww) and abs(fh - hh) <= max(8, 0.03 * hh):
            return self._legend_form_check()
        if again != (ww, hh):                              # 可能只是還在調整：等一下再量一次
            try:
                self._size_job = self.root.after(500, lambda: self._check_fig_size((ww, hh)))
            except tk.TclError:
                pass
            return False
        from ..core import quiet as _Q
        _Q.note("app._check_fig_size", f"圖 {fw:.0f}×{fh:.0f} 和畫面上的 {ww}×{hh} 不一樣：重新調整")
        try:
            FigureCanvasTkAgg.resize(self.canvas, type("E", (), {"width": ww, "height": hh})())
            self._relayout_next()
            self.canvas.draw_idle()
        except Exception:
            _swallowed()
        self._schedule_size_check(900)                     # 調完再看圖例要不要重排
        return True

    def _legend_form_check(self):
        """圖例是因為「圖窄」才放在下面排成好幾欄的，現在圖夠寬了（例如視窗放大、進專注模式）→ 重畫，放回右邊。"""
        if self.result is None or (self.gui_settings.get("legend_place") or "auto") != "auto":
            return False
        from ..analysis1d._common import LEGEND_BELOW_PX, dot
        try:
            if float(self.fig.bbox.width) < 1.1 * LEGEND_BELOW_PX * dot(self.fig):
                return False
            if not any(getattr(ax.get_legend(), "_lta_below", False) for ax in self.fig.axes if ax.get_legend() is not None):
                return False
        except Exception:
            _swallowed()
            return False
        self._schedule_plot(delay=30)
        return True

    def _legend_motion(self, event):
        d = self._legdrag
        if event.x is None:
            return
        dx, dy = event.x - d["x"], event.y - d["y"]
        if not d["moved"]:
            if abs(dx) + abs(dy) < 4:
                return
            d["moved"] = True
            self.hover.paused = True
            self.hover._hide_all()
            try:
                d["leg"].set_animated(True)
                self.canvas.draw()
                d["bg"] = self.canvas.copy_from_bbox(self.fig.bbox)
            except Exception:
                d["bg"] = None
        xa, ya = d["ax"].transAxes.inverted().transform((d["x0"] + dx, d["y0"] + dy))
        self._place_legend(d["leg"], d["ax"], xa, ya)
        d["pos"] = (float(xa), float(ya))
        if d["bg"] is not None:
            try:
                self.canvas.restore_region(d["bg"])
                d["ax"].draw_artist(d["leg"])
                self.canvas.blit(self.fig.bbox)
                return
            except Exception:
                d["bg"] = None
        self.canvas.draw_idle()

    def _legend_release(self, event):
        d, self._legdrag = self._legdrag, None
        self.hover.paused = False
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        axes = self._label_axes()
        idx = str(axes.index(d["ax"])) if d["ax"] in axes else None
        if d["moved"]:
            d["leg"].set_animated(False)
            if idx is not None and "pos" in d:
                ov.setdefault("legend", {})[idx] = [round(v, 4) for v in d["pos"]]
                self._save_per_run()
            self._relayout_next()
            self.canvas.draw_idle()
            self.status("圖例已移動（會記住位置；✎ 標題與軸標籤 → 圖例回到原位）", "ok")
            return
        # 沒有移動 = 點一下：隱藏 / 顯示那一項
        leg = d["leg"]
        label = None
        for t, h in zip(leg.get_texts(), self._legend_handles(leg)):
            try:
                if t.get_window_extent().contains(d["x"], d["y"]) or h.get_window_extent().contains(d["x"], d["y"]):
                    label = getattr(t, "lta_orig", t.get_text())
                    break
            except Exception:
                continue
        if label is None or idx is None:
            return
        # v2.71.0：等一下再隱藏（點兩下 = 改名，不會先把那條線藏起來；使用者 2026-12-17「隱藏和改名分開」）
        self._cancel_leg_toggle()
        try:
            self._leg_toggle_job = self.root.after(self.LEG_DBL_MS, lambda: self._toggle_legend_item(d["ax"], idx, label))
        except tk.TclError:
            self._toggle_legend_item(d["ax"], idx, label)

    LEG_DBL_MS = 380                                  # 點一下圖例：等這麼久沒有第二下才隱藏 / 顯示

    def _cancel_leg_toggle(self):
        job = getattr(self, "_leg_toggle_job", None)
        self._leg_toggle_job = None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def _toggle_legend_item(self, ax, idx, label):
        """隱藏 / 顯示圖例的一項（點一下、或右鍵選單）。"""
        self._leg_toggle_job = None
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        hidden = ov.setdefault("hidden", {}).setdefault(idx, [])
        from . import legendhide as LH
        now_hidden = LH.toggle(hidden, label)               # v2.79.0：「−」「-」兩種寫法當成同一個
        self._last_leg_toggle = (time.time(), idx, label, ax)        # 點兩下太慢：改名時把這一下的隱藏還原
        self._apply_hidden(ax, hidden)
        self._save_per_run()
        self._relayout_next()
        self.canvas.draw_idle()
        self.status(f"「{label}」{'已隱藏' if now_hidden else '已顯示'}（點一下圖例切換；點兩下或右鍵改名；存圖、複製圖也不會有它）", "ok")
        return now_hidden

    def _legend_menu(self, event, lh):
        """圖例的一項按右鍵：改名、隱藏 / 顯示、全部顯示（和點一下的隱藏分開）。"""
        leg, ax, k, t, orig = lh
        a = self.current[self.category]
        hidden = ((self.labels.get(a.name) or {}).get("hidden") or {}).get(str(k), []) if k is not None else []
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=f"✎ 改名「{orig[:24]}」…", command=lambda: self._rename_legend(lh))
        if k is not None:
            from . import legendhide as LH
            m.add_command(label=("👁 顯示" if LH.in_hidden(orig, hidden) else "🚫 隱藏") + f"「{orig[:24]}」",
                          command=lambda: self._toggle_legend_item(ax, str(k), orig))
            if hidden:
                m.add_command(label=f"👁 全部顯示（{len(hidden)} 項藏著）", command=lambda: self._show_all_legend(ax, str(k)))
        try:
            m.tk_popup(int(self.canvas.get_tk_widget().winfo_rootx() + event.x),
                       int(self.canvas.get_tk_widget().winfo_rooty() + self.canvas.get_tk_widget().winfo_height() - event.y))
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass
        return m

    def _show_all_legend(self, ax, idx):
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        hidden = ov.setdefault("hidden", {}).setdefault(idx, [])
        hidden.clear()
        self._apply_hidden(ax, hidden)
        self._save_per_run()
        self._relayout_next()
        self.canvas.draw_idle()
        self.status("圖例全部顯示", "ok")

    def _apply_hidden(self, ax, hidden, rescale=True):
        """把圖例名稱在 hidden 裡的曲線藏起來（同色、沒名字的點 / 誤差帶跟著藏），圖例那一項變淡；Y 範圍只算看得到的資料。"""
        from . import legendhide as LH
        changed = LH.apply(ax, hidden)
        if changed and rescale and not any(getattr(c, "lta_grid", None) is not None for c in list(ax.collections) + list(ax.images)):
            ax.relim(visible_only=True)
            ax.autoscale_view()
            self._home_limits[ax] = (ax.get_xlim(), ax.get_ylim())

    # ---------------------------------------------------------------- Ctrl + 滾輪：以滑鼠位置為中心縮放
    def _zoom_wheel(self, event, delta=None):
        return ctrl_zoom(self.canvas, self.toolbar, event, delta)

    # ---------------------------------------------------------------- 多張圖的排版與捲動
    def _primary_axes(self, fig=None):
        fig = fig or self.fig
        from .panels import spec_of
        return [ax for ax in fig.axes if spec_of(ax) is not None and (ax.axison or getattr(ax, "name", "") == "3d") and ax.get_visible()]   # 3D 的 axison 一直是 False

    # ---------------------------------------------------------------- 多張圖：摺疊 / 顯示每一張
    def _panels_key(self, a):
        """收起來的是哪幾張，記在哪一格：分頁看的功能（JDE 的五頁，v2.230.0）一頁記一份，換頁不會藏錯張。"""
        page = getattr(self.fig, "_lta_page", None)
        return a.store_key if not page else f"{a.store_key}｜{page}"

    def _hidden_panels(self, a=None):
        a = a or self.current.get(self.category)
        if a is None:
            return []
        out = pairbar.only_view(self, a, [int(k) for k in ((self._view.get("panels_hidden") or {}).get(self._panels_key(a)) or [])])
        runs = (self._view.get("panels_hidden_runs") or {}).get(self._panels_key(a))
        if runs:                                         # 一筆一張的圖：記的是哪一筆 run，換了選取也不會藏到別筆（v2.130.0）
            from . import panels as PN
            out += [k for k, g in enumerate(PN.groups(self.fig)) if g["run"] in runs and k not in out]
        return sorted(out)

    def _apply_panel_hide(self, a, items=()):
        from . import panels as PN
        for g in PN.groups(self.fig):                    # 小標題寫的是那一筆的圖例名稱（「1.6 K (3)」）→ 記下是哪一筆 run
            t = str(g["main"].get_title() or "")
            hit = [it for it in items if it.label and t.startswith(str(it.label))]
            if hit:
                g["main"]._lta_run = max(hit, key=lambda it: len(str(it.label))).run_id
        hid = self._hidden_panels(a)
        n = PN.hide(self.fig, hid) if hid else 0
        if not n:
            PN.fix_ticks(self.fig)                       # 7 筆排 2 欄：最後一格是空的那一欄也要有 X 刻度
        self._panels_hidden_now = n
        try:
            pairbar.refresh(self)                        # 「看哪張」亮的是現在真的看到的那一張（從一列一個溫度換回來的時候，標題那一次用的還是舊圖；v2.224.0）
        except tk.TclError:
            _swallowed()
        return n

    def _folded_hint(self, res):
        """有子圖收起來時的提示：不要再講看不到的那張（v2.131.0）。沒有收、或沒有特別要說的 → ""。"""
        if not getattr(self, "_panels_hidden_now", 0):
            return ""
        k = self.cut_panel_index()
        if k is not None and k in self._hidden_panels():
            return "切線圖收著：點色圖會記住位置，按上面「多張圖」的「✂ 切線圖」（或 C）打開就看得到"
        return res.hint_folded

    def _panel_ticks(self):
        """摺疊之後補上去的軸名稱：換成使用者改過的名稱、照現在的排法（上下／左右）。"""
        from . import panels as PN
        PN.fix_ticks(self.fig)

    def set_panel_hidden(self, k, hidden=True, replot=True):
        """第 k 張子圖（0 起算）摺疊 / 顯示；記在這個資料庫、這個功能。"""
        a = self.current.get(self.category)
        if a is None:
            return
        from . import panels as PN
        gs_now = PN.groups(self.fig)
        n = len(gs_now)
        cur = set(self._hidden_panels(a))
        if hidden:
            cur.add(int(k))
        else:
            cur.discard(int(k))
        if n and len([i for i in cur if i < n]) >= n:
            self.status("至少要留一張圖", "warn")
            return
        now = {i: g["run"] for i, g in enumerate(gs_now) if g["run"] is not None}
        allr = dict(self._view.get("panels_hidden_runs") or {})
        key = self._panels_key(a)
        runs = [r for r in allr.get(key) or [] if r not in now.values()] + [now[i] for i in sorted(cur) if i in now]
        for name, d, val in (("panels_hidden", dict(self._view.get("panels_hidden") or {}), sorted(i for i in cur if i not in now)),
                             ("panels_hidden_runs", allr, sorted(runs))):
            if val:
                d[key] = val
            else:
                d.pop(key, None)
            self._view[name] = d
        self._save_per_run()
        if replot and self.result is not None:
            self.plot()

    def cut_panel_index(self):
        """目前的圖裡「點擊切線」的切線面板是第幾張（沒有 → None）。"""
        from . import panels as PN
        for k, g in enumerate(PN.groups(self.fig)):
            if getattr(g["main"], "_lta_cutpanel", False):
                return k
        return None

    def _key_pin(self, event=None):
        if event is not None and (self._focus_is_text() or (event.state & 0x000C)
                                  or event.widget.winfo_toplevel() is not self.root):
            return None
        r = self.hover.pin()
        if r is None:
            self.status("P = 釘住讀值：先把滑鼠移到曲線或色圖上（出現讀值框）再按 P；釘兩個點看 ΔX、ΔY、斜率", "info")
        elif r == "cleared":
            self.status("釘住的點清掉了", "info")
        elif r[0] == "pinned":
            self.status("📌 釘住第 1 點：移到另一個點再按 P 看 ΔX、ΔY、斜率（滑鼠移開圖再按 P = 清掉）", "info")
        else:
            _k, dx, dy, sl = r
            self.status(f"📌 ΔX = {dx:+.5g}　ΔY = {dy:+.5g}" + (f"　斜率 ΔY/ΔX = {sl:.5g}" if sl is not None else "")
                        + "（軸上的單位；滑鼠移開圖再按 P = 清掉）", "ok")
        return "break"

    def _key_cut_panel(self, event=None):
        if event is not None and (self._focus_is_text() or (event.state & 0x000C)        # 打字中、Ctrl／Alt 組合鍵 → 不是這個
                                  or event.widget.winfo_toplevel() is not self.root):
            return None
        if self.cut_panel_index() is None:
            return None
        self.toggle_cut_panel()
        return "break"

    def toggle_cut_panel(self, show=None):
        """v2.102.0：收起 / 顯示色圖下面（或右邊）的切線圖；收起來時點色圖照樣加切線（記著），色圖放大填滿。"""
        k = self.cut_panel_index()
        if k is None:
            self.status("目前的圖沒有切線圖（2D 的「色圖 + 點擊切線」才有）", "info")
            return None
        hidden = k in self._hidden_panels()
        show = hidden if show is None else bool(show)
        msg = ("切線圖顯示了" if show else "切線圖收起來了：色圖放大；點色圖照樣加切線，"
               "上面「多張圖」的「✂ 切線圖」或 ✂ 切線 選單再打開")
        if not getattr(self, "_after_plot_once", None):          # 畫完再寫（不然被「完成：…」蓋掉）
            self._after_plot_once = lambda: self.status(msg, "ok")
        self.set_panel_hidden(k, not show)
        self.status(msg, "ok")
        return show

    def show_all_panels(self):
        a = self.current.get(self.category)
        found = False
        for name in ("panels_hidden", "panels_hidden_runs"):
            d = dict(self._view.get(name) or {})
            if a is not None and d.pop(self._panels_key(a), None) is not None:
                self._view[name] = d
                found = True
        if found:
            self._save_per_run()
            if self.result is not None:
                self.plot()

    def _refresh_panel_strip(self):
        """圖的正上方：每張子圖一個開關（✓ = 顯示、淡的 = 收起來）。只有 2 張以上才出現。"""
        from . import panels as PN
        strip = self.panel_strip
        gs_all = PN.groups(self.fig)
        skey, thumbs = getattr(self.current.get(self.category), "store_key", ""), getattr(self, "_panel_thumbs", {})
        sig = (self.category, skey, self.layout_now(), tuple((bool(g["main"].get_visible()), bool(getattr(g["main"], "_lta_cutpanel", False))) for g in gs_all)) \
            if len(gs_all) > 1 else None
        try:
            if sig is not None and sig == getattr(self, "_strip_sig", None) and strip.winfo_children() and all(b.winfo_exists() for b in self._panel_buttons):
                for k, (b, g) in enumerate(zip(self._panel_buttons, gs_all)):      # 同樣幾張圖：按鈕留著，只換字和縮圖；新的縮圖還沒好先用舊的（v2.168.0）
                    img, b._lta_name = thumbs.get((skey, k, g["label"])), g["label"]
                    text = ("✓ " if g["main"].get_visible() else "") + g.get("short", g["label"])
                    if str(b.cget("text")) != text:
                        b.configure(text=text)
                    if img is not None and str(b.cget("image")) != str(img):
                        b.configure(image=img, compound="left")
                self._place_bars_later()
                self._thumbs_later()
                return
            self._strip_sig = sig
            for w in strip.winfo_children():
                w.destroy()
        except tk.TclError:
            return
        if len(gs_all) < 2:
            try:
                strip.pack_forget()
            except tk.TclError:
                pass
            self._panel_buttons = []
            self._strip_flow = None
            self._place_bars_later()
            return
        acc = T.ACCENTS[self.category]
        flow = self._strip_flow = Flow(strip, bg=T.CARD, gap=T.px(4), pady=T.px(1))
        flow.pack(fill="x")
        tk.Label(flow.group(), text="多張圖：", bg=T.CARD, fg=T.MUTED, font=T.font(8)).pack()
        self._panel_buttons = []
        for k, g in enumerate(gs_all):
            vis = g["main"].get_visible()
            b = tk.Label(flow.group(), text=("✓ " if vis else "") + g.get("short", g["label"]), cursor="hand2",
                         bg=acc["soft"] if vis else T.SUBTLE, fg=acc["text"] if vis else T.MUTED,
                         font=T.font(8, "bold" if vis else "normal"), padx=T.px(8), pady=T.px(3), bd=0)
            round_box(b, radius=7)                               # v2.213.0：和上面選溫度的膠囊同一種樣子
            img = thumbs.get((skey, k, g["label"]))              # v2.101.0：小縮圖（摺起來的用上次看到的樣子）
            if img is not None:
                b.configure(image=img, compound="left")
            b.pack()
            b.bind("<Button-1>", lambda e, k=k, v=vis: self.set_panel_hidden(k, v))
            b._lta_name = g["label"]
            say = "：" + ("點一下摺疊這張圖（其他的放大填滿）" if vis else "點一下顯示這張圖") \
                + ("；收起來時點色圖還是會記住切線，再點一下就看得到" if getattr(g["main"], "_lta_cutpanel", False) else "") + "；存圖時可以選要存哪幾張"
            Tooltip(b, lambda b=b, say=say: b._lta_name + say)
            self._panel_buttons.append(b)
        if any(not g["main"].get_visible() for g in gs_all):
            b = tk.Label(flow.group(), text="全部顯示", cursor="hand2", bg=T.CARD, fg=acc["text"],
                         font=T.font(8, "underline"))
            b.pack()
            b.bind("<Button-1>", lambda e: self.show_all_panels())
        # v2.151.0（使用者 2026-12-25「多張圖 放上下挺好的」）：上下排／左右排直接在這裡切，不用進「▦ 多張圖・大小」找
        stacked = self.layout_now() == ST.LAYOUTS[1]
        b = self._stack_btn = round_box(tk.Label(flow.group(), text="⇆ 改左右排" if stacked else "⇅ 改上下排", cursor="hand2", bg=T.SUBTLE, fg=T.TEXT,
                                                 font=T.font(8), padx=T.px(8), pady=T.px(3), bd=0), radius=7)
        b.pack()
        b.bind("<Button-1>", lambda e: self.toggle_stack())
        Tooltip(b, ("現在多張圖是上下排。點一下改回左右並排。" if stacked else "現在多張圖是左右並排。點一下改成上下排：每張圖都用整個寬度，色圖和切線的橫軸比較好讀。")
                + "\n只記在現在這個功能（別的功能各記各的）。所有功能一起改：「▦ 多張圖・大小」的「多張圖」。")
        if not self._bar_inline["strip"]:
            self._pack_bar("strip")
        self._place_bars_later()
        self._thumbs_later()

    def _thumbs_later(self):
        job = getattr(self, "_thumb_job", None)
        if job:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self._thumb_job = self.root.after(400, self._grab_panel_thumbs)

    def layout_now(self):
        """現在這個功能的多張圖怎麼排：這個功能自己切過（⇅ 那一顆）就用它的，沒有就用「▦ 多張圖・大小」選的（v2.152.0）。"""
        a = self.current.get(self.category) if getattr(self, "current", None) else None
        own = (self.gui_settings.get("layout_by") or {}).get(getattr(a, "store_key", None))
        return own if own in ST.LAYOUTS else self.plot_style.get("layout")

    def toggle_stack(self):
        """多張圖：上下排 ↔ 左右並排。只記在現在這個功能（v2.152.0：色圖適合上下排，別的功能不一定）；
        「▦ 多張圖・大小」選的是沒有自己切過的功能用的，在那裡重選會把這個功能自己記的清掉。"""
        a = self.current.get(self.category)
        if a is None:
            return
        new = ST.LAYOUTS[0] if self.layout_now() == ST.LAYOUTS[1] else ST.LAYOUTS[1]
        by = dict(self.gui_settings.get("layout_by") or {})
        if new == self.plot_style.get("layout"):
            by.pop(a.store_key, None)
        else:
            by[a.store_key] = new
        self.gui_settings["layout_by"] = by
        ST.save_settings(self.gui_settings)
        if self.result is not None:
            self._schedule_plot(delay=10)
        self.status(f"「{a.name}」的多張圖改成上下排（每張用整個寬度；只有這個功能，再點一次改回來）" if new == ST.LAYOUTS[1]
                    else f"「{a.name}」的多張圖改回左右並排", "ok")

    PANEL_THUMB_H = 16          # 多張圖開關上的小縮圖高度（px，再乘螢幕縮放）

    def _grab_panel_thumbs(self):
        """v2.101.0（建議 17）：從畫好的圖（Agg 的畫面緩衝）切出每張看得到的子圖，縮小放在「多張圖」的開關上。
        不重新畫圖；摺起來的那張留著上次的縮圖。"""
        self._thumb_job = None
        from . import panels as PN
        try:
            import numpy as np
            buf = np.asarray(self.canvas.buffer_rgba())
        except Exception:
            return
        try:
            gs_all = PN.groups(self.fig)
            H, W = buf.shape[0], buf.shape[1]
            sx = W / max(self.fig.bbox.width, 1)
            a_cur = self.current.get(self.category)
            skey = getattr(a_cur, "store_key", "")
            cache = getattr(self, "_panel_thumbs", {})
            th = T.px(self.PANEL_THUMB_H)
            for k, g in enumerate(gs_all):
                ax = g["main"]
                if not ax.get_visible():
                    continue
                if getattr(ax, "_lta_cutpanel", False) and not ax.lines:     # v2.105.0：還沒有切線 → 不放空白縮圖（名稱已經有 ✂）
                    cache.pop((skey, k, g["label"]), None)
                    continue
                bb = ax.get_window_extent()
                x0, x1 = int(max(bb.x0 * sx, 0)), int(min(bb.x1 * sx, W))
                y0, y1 = int(max(H - bb.y1 * sx, 0)), int(min(H - bb.y0 * sx, H))
                if x1 - x0 < 8 or y1 - y0 < 8:
                    continue
                small = PN.thumb(buf[y0:y1, x0:x1, :3], th, int(th * 1.6))      # 每張都一樣大：高度差一兩 px，那一列跟著變高變矮、整張圖重排一次（v2.168.0）；寬度也是（v2.213.0）
                import base64
                import io as _io
                import matplotlib.image as _mimg
                bio = _io.BytesIO()
                _mimg.imsave(bio, small.astype("uint8"), format="png")
                cache[(skey, k, g["label"])] = tk.PhotoImage(master=self.root, data=base64.b64encode(bio.getvalue()).decode("ascii"))
                if len(cache) > 60:                               # 快取有上限
                    for old in list(cache)[:len(cache) - 60]:
                        cache.pop(old, None)
            self._panel_thumbs = cache
            for k, b in enumerate(getattr(self, "_panel_buttons", []) or []):
                if k < len(gs_all):
                    img = cache.get((skey, k, gs_all[k]["label"]))
                    if img is not None and b.winfo_exists():
                        b.configure(image=img, compound="left")
            self._place_bars_later()                          # 有縮圖之後寬一點：重新看放不放得進同一列
        except (tk.TclError, ValueError, IndexError, OSError):
            pass

    def _relayout_panels(self):
        """「上下排列」：把一列並排的子圖改成一欄（不改分析程式）。
        「左右並排」但圖的欄位太窄（左右捲動才看得完）→ 自動暫時改成上下排，拉寬後自動回到左右並排。"""
        self._auto_stacked = False
        self._panel_orig = None
        self._stack_blocks = 0
        layout = self.layout_now()
        if layout not in (ST.LAYOUTS[0], ST.LAYOUTS[1]):
            return
        prim = self._primary_axes()
        if len(prim) < 2:
            return
        specs = [ax.get_subplotspec() for ax in prim]
        gs = specs[0].get_gridspec()
        if any(sp.get_gridspec() is not gs for sp in specs) or gs.ncols < 2 \
                or any(sp.colspan.stop - sp.colspan.start > 1 for sp in specs):
            return                                       # 有子圖橫跨好幾欄：不能拆成上下排
        if layout == ST.LAYOUTS[0]:
            if self._fixed_size():
                return
            self._panel_orig = (list(zip(prim, specs)), gs.ncols)
            if self._want_auto_stack(gs.ncols):
                self._stack_panels(True)
            return
        self._stack_panels_to(prim, specs, gs)

    def _stack_panels_to(self, prim, specs, gs):
        """每一欄變成一塊、由上往下排（欄裡原本的上下分割照舊，例如 TLM 的「擬合 + 殘差」）。"""
        nr, nc = gs.nrows, gs.ncols
        if nr == 1:
            heights = list(gs.get_width_ratios() or [1] * nc)
        else:
            hr = list(gs.get_height_ratios() or [1] * nr)
            heights = [h / sum(hr) for _c in range(nc) for h in hr]
        cells = [(sp.rowspan.start, sp.colspan.start) for sp in specs]
        order = {c: i for i, c in enumerate(sorted(set(cells)))}
        if nr > 1 and len(order) >= 4 and len(set(gs.get_height_ratios() or [1])) == 1 \
                and all(sp.rowspan.stop - sp.rowspan.start == 1 for sp in specs):
            # 一筆一張的格子：照原本的先後（1、2、3…）由上往下排，不要先排完左欄再排右欄（v2.130.0）；左右軸在同一格
            new = self.fig.add_gridspec(len(order), 1)
            for ax, c in zip(prim, cells):
                ax.set_subplotspec(new[order[c], 0])
            self._stack_blocks = nc
            return
        new = self.fig.add_gridspec(nr * nc, 1, height_ratios=heights)
        for ax, sp in zip(prim, specs):
            c = sp.colspan.start
            ax.set_subplotspec(new[c * nr + sp.rowspan.start:c * nr + sp.rowspan.stop, 0])
        self._stack_blocks = nc

    def _want_auto_stack(self, ncols):
        if not self.gui_settings.get("auto_stack", True):
            return False
        try:
            aw = int(self.plot_host.winfo_width())
        except (tk.TclError, TypeError, ValueError):
            return False
        if aw < 50:
            return False
        need = ncols * self._panel_w_px(ncols)
        # 有一點遲滯：改成上下排的門檻比改回來的門檻寬一點，拖分隔線時不會一直跳來跳去
        return need > aw * (0.95 if getattr(self, "_auto_stacked", False) else 1.08)

    def _stack_panels(self, on):
        orig = getattr(self, "_panel_orig", None)
        if not orig:
            return
        pairs, ncols = orig
        if on:
            gs = pairs[0][1].get_gridspec()
            self._stack_panels_to([a for a, _ in pairs], [sp for _, sp in pairs], gs)
        else:
            for ax, sp in pairs:
                ax.set_subplotspec(sp)
            self._stack_blocks = 0
        self._auto_stacked = bool(on)

    def _check_auto_stack(self):
        """視窗或分隔線改變大小後：該上下排就改成上下排，夠寬了就回到左右並排（不用重新計算）。"""
        orig = getattr(self, "_panel_orig", None)
        if not orig or self.layout_now() != ST.LAYOUTS[0] or self._fixed_size():
            return False
        try:
            if any(ax.figure is not self.fig for ax, _ in orig[0]):
                self._panel_orig = None
                return False
        except Exception:
            return False
        want = self._want_auto_stack(orig[1])
        if want == bool(getattr(self, "_auto_stacked", False)):
            return False
        self._stack_panels(want)
        self._panel_ticks()                              # 換了排法：最下面那張才寫 X 刻度和名稱
        self._plot_need = self._panel_need()
        self._relayout_next()
        self.canvas.draw_idle()
        if want:
            self.status("圖的欄位太窄：多張圖暫時改成上下排（拉寬後自動回到左右並排；設定 → 可以關掉）", "info")
        return True

    def _fixed_size(self):
        return self.plot_style.get("size_mode") == ST.SIZE_MODES[1]

    def _freeze_size(self):
        """把目前看到的圖的大小設成固定大小（之後改視窗、分隔線都不會變）。"""
        try:
            w = int(self.canvas.get_tk_widget().winfo_width() / T.PX)
            h = int(self.canvas.get_tk_widget().winfo_height() / T.PX)
        except Exception:
            return
        if w < 100 or h < 100:
            return
        self.style_vars["fig_w"].set(str(w))
        self.style_vars["fig_h"].set(str(h))
        self.style_vars["size_mode"].set(ST.SIZE_MODES[1])
        ex = ST.export_cfg(self.gui_settings)
        note = "存圖也是這個比例" if ex["mode"] != "fixed" else f"存圖仍用「{ST.export_label(ex)}」"
        self.status(f"圖的大小固定為 {w} × {h} px（{note}）", "ok")

    def _panel_w_px(self, ncols):
        """並排時每張圖最少幾像素寬。v2.134.0：兩欄、而且上下排會高到要捲動（筆電）→ 八成也並排，一眼看到全部；自己調過寬度的照舊。"""
        pw = int(self.plot_style.get("panel_w", 520))
        w = int(pw * T.PX)                                              # 設定值以 100% 大小為準
        try:
            if ncols == 2 and pw == ST.DEFAULT_STYLE["panel_w"] and self.layout_now() == ST.LAYOUTS[0] and \
                    self.plot_host.winfo_height() < 2 * int(self.plot_style.get("panel_h", 380)) * T.PX:
                return int(w * 0.8)
        except (tk.TclError, TypeError, ValueError):
            _swallowed()
        return w

    SHARE_PX = 175                         # 共用 X 軸：每張至少這麼高（連小標題）才縮進一個畫面

    def _panel_need(self):
        """這張圖需要的最小像素大小 (寬, 高)；0 = 跟視窗一樣大。上下排的共用一條 X 軸：整張一眼看得到才共用，
        要往下捲的照舊每張自己寫（不然看上面那張的時候不知道橫軸是多少；v2.182.0）。"""
        w, h = self._panel_need_own()
        from . import panels as PN
        try:
            PN.share_x(self.fig, False)
            rows = max((len(c) for c in PN.stacked(self.fig)), default=0)
            self._share_rows = rows
            if rows < 2:
                return w, h
            ah = int(self.plot_host.winfo_height())
            if self._fixed_size() or self.layout_now() == ST.LAYOUTS[2]:
                PN.share_x(self.fig, True)
                return w, h
            grown = self.__dict__.get("_need_more", {}).get(self._need_key(), 0)
            if h > ah >= T.px(self.SHARE_PX) * rows + T.px(50) and grown <= ah and int(self.plot_style.get("panel_h", 380)) == ST.DEFAULT_STYLE["panel_h"]:
                h = ah                                       # 省下來的刻度、名稱剛好讓整張放得進來
            PN.share_x(self.fig, h <= ah)
        except (tk.TclError, AttributeError, TypeError, ValueError):
            _swallowed()
        return w, h

    def _panel_need_own(self):
        """每張圖自己寫 X 軸時要多大。"""
        if self._fixed_size():
            return (int(self.plot_style.get("fig_w", 800) * T.PX), int(self.plot_style.get("fig_h", 500) * T.PX))
        if self.layout_now() == ST.LAYOUTS[2]:
            return (0, 0)
        prim = self._primary_axes()
        if len(prim) < 2:
            return (0, 0)
        rows = cols = 1
        for ax in prim:
            gs = ax.get_subplotspec().get_topmost_subplotspec().get_gridspec()
            hr = gs.get_height_ratios()
            nr = 1 if hr is not None and len(set(hr)) > 1 else gs.nrows   # 上下不等高（例如擬合 + 殘差）算一列
            rows, cols = max(rows, nr, int(getattr(ax, "_lta_rows", 0) or 0)), max(cols, gs.ncols)
        if getattr(self, "_stack_blocks", 0):              # 上下排（手動或自動）：每一欄一塊
            rows, cols = self._stack_blocks, 1
        pw = self._panel_w_px(cols)
        ph = int(int(self.plot_style.get("panel_h", 380)) * T.PX)
        if getattr(self, "_auto_stacked", False):        # 自動上下排：每張大約一個畫面高，往下捲一張看一張
            try:
                ah = int(self.plot_host.winfo_height())
            except (tk.TclError, TypeError, ValueError):
                ah = ph
            ah = self._need_ah = self._steady_ah(ah)
            ph = max(T.px(240), min(ph, ah - 4))
        need_w, need_h = cols * pw if cols > 1 else 0, rows * ph if rows > 1 else 0
        if getattr(self, "_auto_stacked", False) and need_h > ah:
            need_h = min(need_h, self._first_panel_h(prim, ah) or need_h)
        need_h = max(need_h, self.__dict__.get("_need_more", {}).get(self._need_key(), 0))
        if self.layout_now() == ST.LAYOUTS[0]:   # v2.135.0：只差一點點就放得下 → 縮一點放進來，不要為了幾個像素出現捲軸
            try:
                aw, ah = int(self.plot_host.winfo_width()), int(self.plot_host.winfo_height())
            except (tk.TclError, TypeError, ValueError):
                return need_w, need_h
            if aw < need_w <= aw * 1.08:                     # 和「要不要改成上下排」同一個容許範圍（_want_auto_stack）
                need_w = aw
            if rows == 2 and not any(getattr(ax, "_lta_rows", 0) for ax in prim) and not getattr(self, "_auto_stacked", False) and ah < need_h and ah >= 2 * T.px(205) \
                    and int(self.plot_style.get("panel_h", 380)) == ST.DEFAULT_STYLE["panel_h"]:
                need_h = ah                                  # 上下兩張（曲線＋微分…）：每張還有 205 以上（v2.137.0：多了白話那一行，原本 225）就一次看到兩張
        return need_w, need_h

    def _steady_ah(self, ah):
        """看得到的高度差幾個像素（上面的按鈕高一點、矮一點）：照上次的，整張圖不要跟著抖一下。"""
        was = self.__dict__.get("_need_ah")
        return was if was is not None and -T.px(3) <= ah - was <= T.px(12) else ah

    def _first_panel_h(self, prim, ah):
        """自動上下排、放不下一個畫面時：整張圖多高，第一張（最高的那一張）連標題、X 軸剛好在一個畫面裡（v2.166.0）。
        以前每張平均算，色圖分到的比較多，X 軸掉在畫面下面，要往下捲才看得到橫軸是什麼。第一張至少 210、最小的那張至少 168（v2.167.0：以前每張都要 210，畫面矮的時候第一張又被撐到放不下）。"""
        try:
            gs = prim[0].get_subplotspec().get_topmost_subplotspec().get_gridspec()
            hr = [float(v) for v in (gs.get_height_ratios() or [1] * gs.nrows)]
            n = max(int(getattr(self, "_stack_blocks", 0) or len(hr)), 1)
            k = max(len(hr) // n, 1)
            blocks = [sum(hr[i * k:(i + 1) * k]) for i in range(n)]
            t = getattr(self.fig, "_suptitle", None)
            top = (t.get_fontsize() * 1.9 * self.fig.dpi / 72 * (t.get_text().count("\n") + 1)) if t is not None and t.get_text() else 0.0
            return int(top + max((ah - 4 - top) / max(blocks), T.px(210) / max(blocks), T.px(168) / min(blocks)) * sum(blocks))
        except (AttributeError, ValueError, ZeroDivisionError, IndexError):
            return None

    # 常用的數學式軸標籤（第一次開軟體、還沒有自己的紀錄時先準備這些）
    _MATH_DEFAULT = ("$dV/dI$ (Ω)", "$d^{2}V/dI^{2}$", "$dI/dV$ (S)", "$d^{2}I/dV^{2}$", "$dI/dV_{g}$",
                     "$d^{2}I/dV_{g}^{2}$", "$I_{c}$ (μA)", "$B_{\\perp}$ (mT)", "$V_{g}$ (V)", "$R$ (Ω)")

    def _remember_math(self):
        """記住最近的圖用到的數學式（軸標籤、標題、色條），下次開軟體先在背景畫好。回傳這張圖有沒有數學式。"""
        found = []
        try:
            for ax in self.fig.axes:
                for t in (ax.xaxis.label, ax.yaxis.label, ax.title):
                    txt = t.get_text()
                    if "$" in txt and txt not in found:
                        found.append(txt)
        except Exception:
            return False
        if found:
            old = list(self.gui_settings.get("math_recent") or [])
            new = (found + [t for t in old if t not in found])[:24]
            if new != old:
                self.gui_settings["math_recent"] = new        # 跟其他設定一起存（不為了這個多寫一次檔）
        return bool(found)

    def _warm_texts(self):
        recent = [t for t in (self.gui_settings.get("math_recent") or []) if isinstance(t, str)]
        return (recent + [t for t in self._MATH_DEFAULT if t not in recent])[:24]

    @staticmethod
    def _warm_figure(texts, size):
        """離螢幕畫一張小圖，把數學式解析器、中文字型、數學字型都載入一次。"""
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig = Figure(figsize=(3, 2))
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        ax.set_title("中文 溫度 1.6 K", fontsize=size)
        ax.plot([0, 1], [0, 1], label="1.6 K (12)")
        ax.legend()
        for i, t in enumerate(texts):
            try:
                ax.text(0.02, (i % 10) / 10, t, fontsize=size)
            except Exception:
                _swallowed()
        try:
            fig.canvas.draw()
        except Exception:                                  # 某一個寫壞的數學式 → 一個一個試，壞的跳過
            for t in list(ax.texts):
                t.remove()
            for t in texts:
                txt = ax.text(0.1, 0.5, t, fontsize=size)
                try:
                    fig.canvas.draw()
                except Exception:
                    _swallowed()
                txt.remove()

    def _warm_matplotlib(self):
        """先把 matplotlib 的數學式解析器、字型準備好：第一次畫有 dV/dI 這種數學式的圖時不用等。
        兩段：背景執行緒載入 scipy、建好數學式文法（大家共用）；
        matplotlib 的字型快取是「每個執行緒各一份」→ 再趁畫面閒著時在主執行緒畫一張小圖（約 0.1–0.3 秒），
        用的是你最近的圖實際出現過的數學式和目前的字級。"""
        if os.environ.get("LTA_NO_WARM"):
            return
        texts = self._warm_texts()
        try:
            size = float(self.plot_style.get("xlabel", 12))
        except (TypeError, ValueError):
            size = 12.0
        t_start = time.perf_counter()

        def main_step(tries=0):
            if self._dead:
                return
            busy = self._at_work() or self._plot_job is not None or getattr(self, "_drag", None)
            if busy and tries < 20:                        # 正在算 / 畫 / 拖曳 → 晚一點再做
                self.root.after(500, lambda: main_step(tries + 1))
                return
            if self.__dict__.get("_plotted_once"):         # 已經畫過圖：主執行緒的字型早就載入了
                self._warm_done = True
                return
            t = time.perf_counter()
            try:
                self._warm_figure(texts, size)
            except Exception:
                _swallowed()
            self._warm_done = True
            try:
                self.perf.record("warm", s=time.perf_counter() - t, what="主執行緒預先載入字型與數學式", total_s=time.perf_counter() - t_start,
                                 n_math=len(texts))
            except Exception:
                _swallowed()

        def work():
            try:
                from ..core.lazy import preload           # scipy 也先載入（第一次微分、擬合不用等）
                preload()
            except Exception:
                _swallowed()
            try:
                self._warm_figure(texts[:4], size)        # 數學式文法是共用的，在背景建好最花時間的部分
            except Exception:
                _swallowed()
            self._queue.put(("warm_main", main_step))     # 回到主執行緒（Tk 只能在主執行緒操作）
        BG.start(work, "warm-mpl")

    def _draw_now(self):
        """畫圖到畫面上，而且只畫一次：先把圖的大小對齊畫布（不等 0.15 秒的延遲），畫完取消已經排隊的重畫。"""
        self._draw_n = getattr(self, "_draw_n", 0) + 1       # 畫了幾次（_gc_idle 看有沒有舊的圖要收）
        c = self.canvas
        self._guard_mathtext(c.figure)
        self._dark_marks()
        w = c.get_tk_widget()
        job = getattr(c, "_resize_job", None)
        if job is not None:
            try:
                w.after_cancel(job)
            except Exception:
                _swallowed()
            c._resize_job = None
        try:
            ww, hh = int(w.winfo_width()), int(w.winfo_height())
            fw, fh = (c.figure.get_size_inches() * c.figure.dpi).tolist()
            if ww > 20 and hh > 20 and (abs(fw - ww) > 1 or abs(fh - hh) > 1):
                if hasattr(c, "_resize_figure_for_canvas_size"):
                    c._resize_figure_for_canvas_size(ww, hh)
                else:                                   # 舊版 matplotlib
                    FigureCanvasTkAgg.resize(c, type("E", (), {"width": ww, "height": hh})())
        except Exception:
            _swallowed()
        t = time.perf_counter()
        try:
            self._tidy_legends()                         # 圖例先放到上一張同樣的圖最後放的地方，下面才找得到同一種排版（v2.168.0）
        except Exception:
            _swallowed()
        memo = self._layout_memo_get()
        if memo is not None:
            # 快速預覽：圖的結構和上一張一樣（同樣幾張子圖、色條、同樣大小）→ 先用上次算好的位置直接畫（快 5–10 倍），
            # 停下來 0.45 秒後再完整排版一次（連續按 ↓ 換下一筆時只有最後一張會完整排版；軸名稱被切掉的話 0.18 秒）
            self._relayout_next()
            self._freeze_layout()
            self._freeze_after_draw = False
            for ax, pos in zip(self.fig.axes, memo):
                try:
                    # 不能用 set_position：它會順便把這張子圖「移出自動排版」，之後完整排版也不管它（圖例被切掉）
                    setp = getattr(ax, "_set_position", None)
                    if setp is not None:
                        setp(pos)
                    else:
                        ax.set_position(pos)
                        ax.set_in_layout(True)
                except Exception:
                    _swallowed()
            self._seat_titles()
            c.draw()
            cut = self._label_cut()
            same = not cut and self._layout_same(memo)
            self._schedule_relayout(180 if cut else 450, check=same)       # 這一筆的刻度字比較寬、名稱超出圖了：早一點排好（連續按 ↓ 時還是只排最後一張）
            self._last_draw = (time.perf_counter() - t, True)
        else:
            self._relayout_next()                        # 這次要排版；畫完自動凍結（之後的互動不再重算排版）
            if self._shape() in self.__dict__.get("_two_pass", ()):
                self._layout_once()
            c.draw()
            self._last_draw = (time.perf_counter() - t, False)
        self._cancel_idle_draw()

    def _seat_titles(self):
        """大標題、最下面和最左邊的小字放到完整排版會放的地方（v2.213.0）。快速預覽以前只換子圖的位置，標題留在「整張圖的 98 %」：
        很高的圖（好幾張上下排）就低了一截，壓在第一張圖的框上，上面反而空一大塊。"""
        fig, eng = self.fig, getattr(self, "_layout_saved", None)
        try:
            pads = eng.get()
            w, h = pads["w_pad"] / fig.get_figwidth(), pads["h_pad"] / fig.get_figheight()
        except (AttributeError, KeyError, TypeError, ZeroDivisionError):
            return
        for name, k, at in (("_suptitle", 1, 1 - h), ("_supxlabel", 1, h), ("_supylabel", 0, w)):
            t = getattr(fig, name, None)
            if t is not None and getattr(t, "_autopos", False):
                pos = list(t.get_position())
                pos[k] = at
                t.set_position(pos)

    # ---- 排版只在需要時算：畫完就凍結，縮放、拖曳、滑鼠提示、隱藏圖例都不用重算整張圖的排版
    def _freeze_layout(self):
        try:
            from matplotlib.layout_engine import ConstrainedLayoutEngine, TightLayoutEngine
        except ImportError:                                  # 量測電腦的 matplotlib 3.5 沒有排版引擎可以換：把「畫之前先排版」那一步換成什麼都不做，下次要排再換回來（v2.196.0：重畫快大約一倍）
            if self.fig.get_constrained_layout():
                self.fig.execute_constrained_layout = _skip_layout
            return
        fig = self.fig
        eng = fig.get_layout_engine()
        if isinstance(eng, (ConstrainedLayoutEngine, TightLayoutEngine)):
            fig.set_layout_engine("none")
            self._layout_saved, self._layout_hold = eng, fig.get_layout_engine()

    @_as_drawn
    def _tidy_legends(self, drawn=False):
        """圖例擋到資料就換位置（設定「圖例位置」= 自動時）；使用者自己拖過的不動。回傳移了幾個。"""
        if self.gui_settings.get("legend_place", "auto") != "auto":
            return 0
        from ..analysis1d._common import tidy_legends
        placed = ((self.labels.get(self.current[self.category].name) or {}).get("legend") or {}) if self.__dict__.get("labels") else {}
        axes = self._label_axes() if placed else []
        memo, size = self.__dict__.setdefault("_legend_low", {}), tuple(int(v) for v in self.fig.bbox.size)      # 這種圖、這個大小：哪幾張的圖例最後放在下面（v2.168.0）

        def key(i, ax):
            txt = [t.get_text() for t in ax.get_legend().get_texts()]
            return self.current[self.category].name, size, len(self.fig.axes), i, len(txt), max(map(len, txt), default=0) // 4
        have = [(i, ax) for i, ax in enumerate(self.fig.axes) if ax.get_legend() is not None]
        n = tidy_legends(self.fig, self.canvas.get_renderer(), skip=[axes[int(k)] for k in placed if int(k) < len(axes)], drawn=drawn,
                         low=() if drawn else [ax for i, ax in have if memo.get(key(i, ax))])
        for i, ax in have:
            if getattr(ax.get_legend(), "_lta_under", False):
                memo[key(i, ax)] = True
        while len(memo) > 80:
            memo.pop(next(iter(memo)))
        return n

    @_as_drawn
    def _tidy_after_draw(self):
        """v2.146.0：排好版才知道座標軸真正多大（窄的時候改成上下排、圖例換行都會變）→ 畫完再看一次，還擋到就再排一次；同一張圖最多兩次。"""
        key = (id(self.result), tuple(int(v) for v in self.fig.bbox.size))
        last, n = self.__dict__.get("_tidy_seen", (None, 0))
        n = n + 1 if last == key else 1
        self._tidy_seen = (key, n)
        if n > 2:
            if n == 3 and self._slide_labels():
                self.root.after(20, lambda: None if self._dead else self.canvas.draw_idle())
            return
        if not self._tidy_legends(drawn=True):
            if not self._label_cut():
                return
            twice = self.__dict__.setdefault("_two_pass", set())
            twice.clear() if len(twice) > 60 else None
            twice.add(self._shape())                     # 這種圖、這個大小要排兩次：下次先排好再畫，只畫一次
        self.root.after(20, lambda: None if self._dead else (self._relayout_next(), self.canvas.draw_idle()))

    def _shape(self):
        return self.current[self.category].name, len(self.fig.axes), tuple(int(v) for v in self.fig.bbox.size)

    def _layout_once(self):
        """先排一次、不畫（v2.230.0）：窄的視窗第一次排，色條的名稱會超出圖，要再排一次才對。沒有快速預覽的舊 matplotlib 3.5 以前每換一筆都整張畫兩次。"""
        try:
            old = getattr(self.fig, "execute_constrained_layout", None)
            if old is not None and self.fig.get_constrained_layout():
                old(self.canvas.get_renderer())
            elif old is None and self.fig.get_layout_engine() is not None:
                self.fig.get_layout_engine().execute(self.fig)
        except Exception:
            _swallowed()

    @_as_drawn
    def _label_cut(self):
        """剛排好版：軸名稱、色條名稱有沒有超出圖的邊（v2.166.0）。排版只算兩輪，色條的數字變寬、上下排改了高度時會差幾個像素，最右邊的名稱被切掉一點 → 再排一次就好。"""
        r, W, H = self.canvas.get_renderer(), self.fig.bbox.width, self.fig.bbox.height
        for ax in self.fig.axes:
            if not ax.get_visible():
                continue
            for t in (ax.xaxis.label, ax.yaxis.label):
                if t.get_visible() and t.get_text().strip():
                    b = t.get_window_extent(r)
                    if b.x0 < -0.5 or b.y0 < -0.5 or b.x1 > W + 0.5 or b.y1 > H + 0.5:
                        return True
        return False

    @_as_drawn
    def _slide_labels(self):
        """軸名稱比那張圖還高（或還寬），排了兩次還是伸到圖外：順著軸往裡面移一點，整個名稱看得到（v2.167.0）。回傳移了幾個。"""
        r, n = self.canvas.get_renderer(), 0
        for ax in self.fig.axes:
            if not ax.get_visible():
                continue
            for axis, k, top in ((ax.xaxis, 0, self.fig.bbox.width), (ax.yaxis, 1, self.fig.bbox.height)):
                t = axis.label
                if not t.get_visible() or not t.get_text().strip() or not getattr(axis, "_autolabelpos", True):
                    continue
                b = t.get_window_extent(r)
                lo, hi = (b.x0, b.x1) if k == 0 else (b.y0, b.y1)
                if (lo >= -0.5 and hi <= top + 0.5) or hi - lo > top:
                    continue
                pos = list(t.get_position())
                t.__dict__.setdefault("_lta_at", (k, pos[k]))
                pos[k] += ((1 - lo) if lo < 0 else (top - 1 - hi)) / (ax.bbox.width if k == 0 else ax.bbox.height)
                t.set_position(pos)
                n += 1
        return n

    @_as_drawn
    def _relayout_next(self):
        """下一次重畫要重新排版（換圖、改大小、改字、改標籤、點擊）；畫完會再凍結。"""
        fig = self.fig
        for ax in fig.axes:                                  # 上次往裡面移過的名稱：放回中間再重新排
            for t in (ax.xaxis.label, ax.yaxis.label):
                at = t.__dict__.pop("_lta_at", None)
                if at is not None:
                    pos = list(t.get_position())
                    pos[at[0]] = at[1]
                    t.set_position(pos)
        try:
            from ..analysis1d._common import free_inner_legends, tidy_ylabels
            tidy_ylabels(fig, self.canvas.get_renderer())
            self._tidy_legends()
            free_inner_legends(fig)
        except Exception:
            _swallowed()
        fig.__dict__.pop("execute_constrained_layout", None)      # matplotlib 3.5 凍結的（_freeze_layout）
        saved = getattr(self, "_layout_saved", None)
        if saved is not None:
            if fig.get_layout_engine() is getattr(self, "_layout_hold", None):
                try:
                    fig.set_layout_engine(saved)
                except Exception:
                    _swallowed()
            self._layout_saved = None
        self._freeze_after_draw = True

    def _need_key(self):
        try:
            return self.current[self.category].name, len(self._primary_axes()), int(self.plot_host.winfo_width()) // 20
        except (tk.TclError, KeyError, AttributeError, TypeError):
            return None

    def _layout_failed(self):
        """圖區太矮時 constrained 排版會整個放棄（不是排得擠，是完全不排）：軸名稱被切掉、色條壓在圖中間。看座標軸是不是還在沒排過的位置。"""
        fig, prim = self.fig, self._primary_axes()
        try:
            from matplotlib.layout_engine import ConstrainedLayoutEngine
            on = isinstance(fig.get_layout_engine(), ConstrainedLayoutEngine)
        except ImportError:                                  # 量測電腦的 matplotlib 3.5 還沒有 layout_engine
            on = bool(fig.get_constrained_layout())
        if len(prim) < 2 or not on:
            return False
        return all(abs(a - b) < 1e-6 for ax in prim for a, b in zip(ax.get_position(original=True).bounds, ax.get_subplotspec().get_position(fig).bounds))

    def _unstack(self):
        """兩張不同格子的圖疊在同一個地方（使用者 2027-01-02 的截圖：一列一個溫度，每一列都跑到第一列）→ 照格子自己排一次（v2.227.0）。
        自動排版排完就先看過了（panels.guard_layout）；這裡是第二道：排完之後才跑掉的。有發生就記在流暢度紀錄（哪一版的 matplotlib），才找得到為什麼。"""
        from . import panels as PN
        n = PN.on_top(self.fig)
        said = self.fig.__dict__.pop("_lta_seated", 0)
        key = (id(self.fig), id(self.result), tuple(int(v) for v in self.fig.bbox.size))
        if n and self.__dict__.get("_unstacked") == key:                     # 同一張圖只排一次：還是疊著就不是排版的問題，不要一直重畫
            return 0
        if not n and not said:
            return 0
        if n:
            self._unstacked = key
            PN.seat(self.fig, T.PX)
            self.root.after(1, lambda: None if self._dead else self.canvas.draw_idle())      # 這一次畫完才排下一次（_draw_now 最後會取消已經排的）
        try:
            import kiwisolver
            import matplotlib
            self.perf.record("overlap", s=0.0, what=f"{n or said} 張疊在一起，改用自己的排法（{'排完之後才跑掉' if n else '自動排版排壞'}）", n_axes=len(self.fig.axes),
                             px=round(float(T.PX), 2), mpl=matplotlib.__version__, kiwi=kiwisolver.__version__, size=[int(v) for v in self.fig.bbox.size])
        except Exception:
            _swallowed()
        return n or said

    FLAT_PX, FLAT_WANT = 90, 125           # 座標軸矮到這樣就看不出東西；加高到最矮的那張有這麼高（再乘螢幕縮放）

    @_as_drawn
    def _flat_need(self):
        """小視窗、好幾張圖：有一張被壓得太扁 → 整張圖要多高它才看得清楚；不用加高 → 0（v2.170.0：1600×860 時「描出隨磁場變的 Ic」只剩 63 px 高）。
        多出來的高度照每一列現在的高度分（標題、軸名稱那些不會跟著變），所以看它在自己那一欄佔幾成。"""
        if self._fixed_size() or self.layout_now() == ST.LAYOUTS[2]:
            return 0
        box = [ax.bbox for ax in self._primary_axes() if getattr(ax, "name", "") != "3d" and ax.get_label() != "<colorbar>"]
        if len(box) < 2:
            return 0
        low = min(box, key=lambda b: b.height)
        if low.height >= T.px(self.FLAT_PX):
            return 0
        rows = {}
        for b in box:                                        # 同一欄、每一列一個（左右 Y 軸疊在同一個位置的只算一次）
            if min(b.x1, low.x1) - max(b.x0, low.x0) > 0.3 * min(b.width, low.width):
                rows[round(b.y0)] = max(rows.get(round(b.y0), 0), b.height)
        share = max(low.height, 1.0) / max(sum(rows.values()), 1.0)
        share = max(share, 0.5 / len(rows))                  # 快要沒有高度的時候比例不準
        return int(self.fig.bbox.height + (T.px(self.FLAT_WANT) - low.height) / share)

    @_as_drawn
    def _grow_plot(self, want=0):
        """排不下 → 圖高一點、往下捲（v2.144.0）；記住這種圖在這個寬度要多高，下次直接用。want：知道要多高就直接加到那麼高（_flat_need）。"""
        self._grow_job = None
        if self._dead or self._fixed_size() or self.layout_now() == ST.LAYOUTS[2]:
            return
        h, key, memo = float(self.fig.bbox.height), self._need_key(), self.__dict__.setdefault("_need_more", {})
        top = (3 if want else 2) * max(int(self.plot_host.winfo_height()), T.px(600))
        if key is None or memo.get(key, 0) >= top:           # 加高也排不下（不是高度的問題）：到此為止，不要一直重畫
            return
        if len(memo) > 60:
            memo.clear()
        if h < memo.get(key, 0) - 4 and not self.__dict__.get("_grow_wait"):       # 已經說要加高、視窗還沒變過來就先畫了：等它，不要再加
            self._grow_wait = True
            self._plot_need = self._panel_need()
            self._layout_plot()
            self._grow_job = self.root.after(120, self._grow_again)
            return
        self._grow_wait = False
        memo[key] = min(max(int(want), int(memo.get(key, 0) * 1.05) + 1) if want else int(max(h, memo.get(key, 0)) * 1.25) + 1, top)
        self._plot_need = self._panel_need()
        self._layout_plot()
        self._relayout_next()
        self.canvas.draw_idle()

    def _grow_again(self):
        self._grow_job = None
        if not self._dead:
            self._relayout_next()
            self.canvas.draw_idle()

    def _on_draw_event(self, event):
        if getattr(event, "canvas", None) is self.canvas:
            try:
                self._range_follow_view()
            except Exception:
                _swallowed()
        if getattr(event, "canvas", None) is self.canvas and not getattr(self, "_freeze_after_draw", False):
            try:
                self._unstack()                            # 快速預覽、捲動後的重畫也看一次
            except Exception:
                _swallowed()
        if getattr(self, "_freeze_after_draw", False) and getattr(event, "canvas", None) is self.canvas:
            self._freeze_after_draw = False
            try:
                failed = self._layout_failed()
                flat = 0 if failed else self._flat_need()
                if failed or flat > self.fig.bbox.height + 4:       # 排不下、或有一張被壓扁了（v2.170.0）：加高、往下捲。放在 _freeze_layout 前面：量測電腦的 matplotlib 3.5 沒有那個模組，會直接跳到最下面
                    if self.__dict__.get("_grow_job") is None:
                        self._grow_job = self.root.after(30, self._grow_plot) if failed else self.root.after(1, lambda: self._grow_plot(flat))
                    self._freeze_layout()
                    return
                self._grow_wait = False                    # 排好了：下次又先畫到小的那一張，要重新等一次，不是直接再加高
                self._unstack()
                self._freeze_layout()
                try:
                    self._tidy_after_draw()
                except Exception:
                    _swallowed()
                if self._layout_saved is not None:        # 剛完整排版過 → 記住位置，下一張同樣結構的圖可以先用
                    key = self._layout_key()
                    if key is not None:
                        memo = self.__dict__.setdefault("_layout_memo", {})
                        memo[key] = [ax.get_position().frozen() for ax in self.fig.axes]
                        known = self._layout_known
                        known[key, self._layout_lims()] = known[key, self._layout_sig()] = memo[key]
                        while len(known) > 160:
                            known.pop(next(iter(known)))
                        while len(memo) > 40:
                            memo.pop(next(iter(memo)))
            except Exception:
                self._layout_saved = None

    def _layout_key(self):
        """圖的「結構」：子圖的種類與數量、有沒有圖例、畫布大小。一樣的話排版結果幾乎一樣。"""
        try:
            from matplotlib.layout_engine import ConstrainedLayoutEngine
        except ImportError:                                  # 量測電腦的 matplotlib 3.5 還沒有 layout_engine：沒有快速預覽
            return None
        fig = self.fig
        axes = fig.axes
        if not axes:
            return None
        eng = getattr(self, "_layout_saved", None) or fig.get_layout_engine()
        if not isinstance(eng, ConstrainedLayoutEngine):
            return None                                   # 只有 constrained 排版的圖才用快速預覽
        try:
            size = tuple(int(round(v)) for v in (fig.get_size_inches() * fig.dpi))
            def leg_w(ax):                                # 圖例最長那行的字數（圖例在圖外時會影響圖的寬度）
                lg = ax.get_legend()
                if lg is None:
                    return -1
                return max((len(t.get_text()) for t in lg.get_texts()), default=0) + (1000 if getattr(lg, "_lta_under", False) else 0)
            sig = tuple((type(ax).__name__, leg_w(ax), bool(ax.get_title()),
                         bool(ax.get_xlabel()) and ax.xaxis.label.get_visible(), bool(ax.get_ylabel()), ax.get_visible()) for ax in axes)
            return size, sig, len(fig.legends), bool(getattr(fig, "_suptitle", None)), getattr(fig, "_lta_lang", "zh")      # 英文的字長短不一樣：中文、英文各記各的位置（v2.191.1）
        except Exception:
            return None

    def _layout_memo_get(self):
        if os.environ.get("LTA_NO_PREVIEW") or not self.gui_settings.get("fast_preview", True):
            return None
        memo = getattr(self, "_layout_memo", None)
        if not memo:
            return None
        try:
            from matplotlib.layout_engine import ConstrainedLayoutEngine
        except ImportError:
            return None
        eng = self.fig.get_layout_engine()
        if not isinstance(eng, ConstrainedLayoutEngine) and eng is not getattr(self, "_layout_hold", None):
            return None
        if eng is getattr(self, "_layout_hold", None) and not isinstance(getattr(self, "_layout_saved", None),
                                                                         ConstrainedLayoutEngine):
            return None
        key = self._layout_key()
        pos = self._layout_known.get((key, self._layout_lims())) or memo.get(key) if key is not None else None
        return pos if pos is not None and len(pos) == len(self.fig.axes) else None

    def _layout_lims(self):
        """每張子圖的座標範圍（色條不算）：畫之前就知道，用來找「上次這種範圍排好的位置」。正電流和負電流的刻度數字不一樣寬，所以分開記。"""
        return tuple(f"{v:.3g}" for ax in self.fig.axes if ax.get_label() != "<colorbar>" for v in (*ax.get_xlim(), *ax.get_ylim()))

    def _layout_same(self, used):
        """現在用的位置和完整排版會排出來的一樣（差不到一個像素）。"""
        sig = self._layout_sig()
        pos = self._layout_known.get((self._layout_key(), sig)) if sig is not None else None
        if pos is None or len(pos) != len(used):
            return False
        W, H = self.fig.bbox.width, self.fig.bbox.height
        return all(abs(a - b) * k < 1.0 for p, q in zip(pos, used) for a, b, k in zip(p.bounds, q.bounds, (W, H, W, H)))

    def _layout_sig(self):
        """這張圖上會影響排版的字：每張子圖的標題、軸名稱、看得到的刻度數字、圖例、子圖外面的字。和上次完整排版時一模一樣 → 排出來的位置也一樣，
        不用再排一次、整張再畫一次（v2.172.0：以前每換一筆都畫兩次，第二次正好卡在你移動滑鼠的時候）。看不準 → None（照舊再排一次）。"""
        try:
            out = [t.get_text() for t in self.fig.texts]
            for ax in self.fig.axes:
                row = [ax.get_visible(), ax.get_title(), ax.get_title(loc="left"), ax.get_title(loc="right")]
                if row[0]:
                    for axis, (lo, hi) in ((ax.xaxis, sorted(ax.get_xlim())), (ax.yaxis, sorted(ax.get_ylim()))):
                        pad = 1e-9 * (hi - lo)
                        row += [axis.label.get_text(), axis.label.get_visible(), axis.get_offset_text().get_text(),
                                tuple(t.label1.get_text() + "|" + t.label2.get_text() for t in axis.get_major_ticks() if lo - pad <= t.get_loc() <= hi + pad)]
                    lg = ax.get_legend()
                    row.append(None if lg is None else (lg.get_visible(), getattr(lg, "_lta_under", False), tuple(t.get_text() for t in lg.get_texts())))
                    row += [(t.get_text(), t.get_position()) for t in ax.texts if t.get_in_layout() and not t.get_clip_on()]
                out.append(tuple(row))
            return tuple(out)
        except Exception:
            _swallowed()
            return None

    def _schedule_relayout(self, delay=400, check=False):
        """縮放 / 平移停下來之後才重排一次（刻度字變長時不會壓到軸標籤）。check：排版會和現在一樣（_layout_sig）→ 只看圖例有沒有擋到資料，沒有就不重畫。"""
        job = getattr(self, "_relayout_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()

        def go():
            self._relayout_job = None
            if self._dead or getattr(self, "_drag", None):
                return
            if check and not self._tidy_legends(drawn=True):
                return
            self._relayout_next()
            self.canvas.draw_idle()
        self._relayout_job = self.root.after(delay, go)

    def _cancel_idle_draw(self):
        c = self.canvas
        jid = getattr(c, "_idle_draw_id", None)
        if jid:
            try:
                c._tkcanvas.after_cancel(jid)
            except Exception:
                _swallowed()
            c._idle_draw_id = None

    def _after_resize_redraw(self):
        """大小改變後（等畫布調整完）重新排版重畫。"""
        try:
            self._fit_view(limits={})          # 保留目前的縮放範圍
        except Exception:
            _swallowed()

    def _schedule_layout(self):
        """拉動視窗時合併成一次排版（等停下來 0.08 秒）。"""
        job = getattr(self, "_layout_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()
        self._layout_job = self.root.after(80, self._layout_plot)

    def _guard_plot_space(self):
        """圖的區域太矮（例如 768 高的螢幕又展開了樣式列）→ 自動收起樣式列、文字結果（不改記住的設定）。"""
        if getattr(self, "_focus", None) or not hasattr(self, "_rows_open"):
            return
        now = time.time()
        if now - self.__dict__.setdefault("_t_start", now) < 2.0:          # 剛開啟、視窗還在排版
            return
        if getattr(self, "_rows_manual", False):        # 你自己展開的：照你的意思（換功能後才會再自動）
            return
        try:
            h = int(self.plot_host.winfo_height())
            if not self.root.winfo_ismapped():
                return
        except (tk.TclError, TypeError, ValueError):
            return
        if h >= T.px(190):                 # h = 1 代表圖整個被擠掉了（也要處理）
            return
        changed = []
        if self._rows_open:
            self._set_style_rows(set())
            changed.append("樣式列")
        if self._text_open:
            self._set_text_open(False, save=False)
            changed.append("文字結果")
        if changed:
            self.status(f"圖的空間太小：先收起{'、'.join(changed)}（上面的小按鈕可以再展開；F11 專注模式讓圖最大）",
                        "warn")

    def _layout_plot(self):
        self._layout_job = None
        self._guard_plot_space()
        try:
            self._check_auto_stack()
        except Exception:
            _swallowed()
        self._size_plot()

    def _size_plot(self, before=False):
        """圖的那一塊照現在的空間調大小。before：正要畫圖——上面的列數剛換過（1D ↔ 2D 多一列、少一列），現在就對齊；
        不然先照舊的大小畫一次，0.2 秒後再照新的整張重畫（v2.172.0）。"""
        try:
            aw, ah = int(self.plot_host.winfo_width() or 0), int(self.plot_host.winfo_height() or 0)
        except (tk.TclError, TypeError, ValueError):
            return
        if aw < 20 or ah < 20 or before and (aw, ah) == self.__dict__.get("_sized"):
            return
        self._sized = (aw, ah)
        if self.__dict__.get("_share_rows", 0) > 1 and abs(ah - self.__dict__.get("_share_ah", -99)) > T.px(3):
            self._share_ah = ah
            self._plot_need = self._panel_need()             # 看得到的高度變了：要不要共用 X 軸重新決定（v2.182.0）
        elif getattr(self, "_auto_stacked", False) and self._steady_ah(ah) != self.__dict__.get("_need_ah", ah):
            self._plot_need = self._panel_need()             # 自動上下排的高度跟著看得到的高度走：上面多一列、少一列之後要重算
        nw, nh = self._plot_need
        if self._fixed_size() and nw and nh:
            W, H = nw, nh                       # 固定大小：不拉伸、不壓縮，放不下就捲動
        else:
            # 填滿視窗，但不小於最小尺寸（視窗很矮時改成捲動，不把圖壓扁）
            # 最小寬度不能太大：1366×768、125% 時圖的欄只有約 465 px，舊的 525 px 下限會讓右邊（圖例）被切到要捲動才看得到
            # 只有一張圖、畫面矮（筆電 125%）：230 以上就縮進來，X 軸名稱不用往下捲才看得到（v2.166.0；以前最少 300，差幾個像素也要捲）
            low = T.px(300) if nh or ah < T.px(230) else min(ah, T.px(300))
            W, H = max(aw, nw, T.px(320)), max(ah, nh, low)
        self.plot_host.itemconfigure(self._plot_win, width=W, height=H)
        self.plot_host.configure(scrollregion=(0, 0, W, H))
        for sb, need, kw in ((self._hscroll, W > aw, dict(row=1, column=0, sticky="ew")),
                             (self._vscroll, H > ah, dict(row=0, column=1, sticky="ns"))):
            if need:
                sb.grid(**kw)
            else:
                sb.grid_remove()
        if W <= aw:
            self.plot_host.xview_moveto(0)
        if H <= ah:
            self.plot_host.yview_moveto(0)
        if before:
            self.root.update_idletasks()                    # 圖的畫布現在就變成新的大小（_draw_now 照它畫）
        self._schedule_size_check()                         # v2.154.0：停下來之後確認圖有跟上這個大小

    def _plot_wheel(self, event, horizontal=False, delta=None):
        d = delta if delta is not None else getattr(event, "delta", 0)
        step = -1 if d > 0 else 1
        nw, nh = self._plot_need
        aw, ah = int(self.plot_host.winfo_width() or 0), int(self.plot_host.winfo_height() or 0)
        if horizontal or (nh <= ah and nw > aw):
            if nw > aw:
                self.plot_host.xview_scroll(step * 3, "units")
        elif nh > ah:
            self.plot_host.yview_scroll(step * 3, "units")

    def _remember_view(self, fig=None):
        fig = fig or self.fig
        return {ax: (ax.get_xlim(), ax.get_ylim()) for ax in fig.axes}

    def _fit_view(self, fig=None, canvas=None, toolbar=None, limits=None):
        """回到剛畫好時的範圍，並把圖調成剛好填滿可見區域。"""
        fig = fig or self.fig
        canvas = canvas or self.canvas
        toolbar = toolbar or self.toolbar
        limits = self._home_limits if limits is None else limits
        try:
            w = canvas.get_tk_widget()
            ww, hh = int(w.winfo_width()), int(w.winfo_height())
            if ww > 20 and hh > 20:
                fig.set_size_inches(ww / fig.dpi, hh / fig.dpi, forward=False)
        except Exception:
            _swallowed()
        for ax, (xl, yl) in (limits or {}).items():
            if ax in fig.axes:
                ax.set_xlim(xl)
                ax.set_ylim(yl)
        for ax in fig.axes:
            if getattr(ax, "_lta_zoom3d", None) is not None:           # 3D 圖還有高度那一軸，線也要放回全部
                ax._lta_zoom3d.reset()
        if fig is self.fig:
            self._relayout_next()
        canvas.draw_idle()
        try:
            toolbar.update()
        except Exception:
            _swallowed()

    @staticmethod
    def _rows_set(value):
        """舊版存的是 True / False（全開 / 全收），新版存開著的列名。"""
        if value is True:
            return {"style", "size", "general"}
        if not value:
            return set()
        try:
            return {k for k in value if k in ("style", "size", "general")}
        except TypeError:
            return set()

    def _set_style_rows(self, opened):
        rows = self._style_rows
        want = self._rows_set(opened)
        self._rows_open = want
        self._style_rows_open = bool(want)
        for key in want:
            self._ensure_row(key)
        for key in ("style", "size", "general"):
            rows[key].pack_forget()
        for key in ("style", "size", "general"):          # 依固定順序重新排，才不會亂掉
            if key in want:
                rows[key].pack(fill="x")
        if not want:                                        # Tk：最後一個子元件拿掉後框框會維持原本大小 → 縮回 1 px
            try:
                self._rows_box.configure(height=1)
            except (tk.TclError, AttributeError):
                pass
        if want:
            rows[[k for k in ("style", "size", "general") if k in want][0]].pack_configure(pady=(4, 0))
        self._refresh_row_btns()
        self._apply_rows_side()

    # ---------------------------------------------------------------- v2.83.0：圖拖出成獨立視窗（放到第二個螢幕）
    def undock_figure(self, on=None):
        """右邊整塊（圖、結果、文字）變成獨立視窗（Tk 的 wm manage），主視窗只留清單和參數；關掉那個視窗 = 放回來。
        回傳現在是不是獨立視窗。這台的 Tk 不支援時開一個圖的快照視窗。"""
        right = self._panes_lmr[2]
        pw = self._main_paned
        cur = bool(getattr(self, "_undocked", False))
        on = (not cur) if on is None else bool(on)
        if on == cur:
            return cur
        try:
            if on:
                self._dock_sash = [pw.get_sash(0), pw.get_sash(1)]
                pw.forget(right)
                self.root.tk.call("wm", "manage", right)
                self.root.tk.call("wm", "title", right, "LowTempAnalysis — 圖")
                self.root.tk.call("wm", "protocol", right, "WM_DELETE_WINDOW",
                                  self.root.register(lambda: self.undock_figure(False)))
                w, h = max(self.root.winfo_width() // 2, T.px(700)), max(self.root.winfo_height(), T.px(500))
                self.root.tk.call("wm", "geometry", right, f"{w}x{h}")
            else:
                self.root.tk.call("wm", "forget", right)
                pw.add_pane(right, stretch=True, minsize=T.px(400))
                s0 = getattr(self, "_dock_sash", None) or []
                if len(s0) == 2 and all(s0):
                    self.root.after(50, lambda: (pw.set_sash(0, s0[0]), pw.set_sash(1, s0[1])))
        except (tk.TclError, AttributeError) as e:
            self.status(f"這台的 Tk 不能把圖拖出來（{e}）：開一個圖的快照視窗", "warn")
            return self._figure_snapshot_window()
        self._undocked = on
        self.status("圖在獨立視窗裡（可以拖到第二個螢幕）；關掉那個視窗就放回來" if on else "圖放回主視窗", "ok")
        return on

    def _figure_snapshot_window(self):
        import pickle
        try:
            fig = pickle.loads(pickle.dumps(self.fig))
        except Exception:
            return False
        win = tk.Toplevel(self.root)
        win.title("LowTempAnalysis — 圖（快照）")
        cv = FigureCanvasTkAgg(fig, master=win)
        cv.get_tk_widget().pack(fill="both", expand=True)
        cv.draw()
        return False

    # ---------------------------------------------------------------- v2.83.0：設定列放在圖的右邊（側欄，不把圖往下擠）
    SIDE_W = 380

    def rows_side(self):
        v = self.gui_settings.get("rows_side")
        if v is None:                                       # 沒選過：自我測試照舊放上面，平常放右邊
            return not os.environ.get("LTA_SELFTEST")
        return bool(v)

    def set_rows_side(self, on=None):
        on = (not self.rows_side()) if on is None else bool(on)
        self.gui_settings["rows_side"] = on
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._apply_rows_side()
        self.status("設定列（樣式、多張圖、通用）放在圖的右邊，打開時不會把圖往下擠" if on else "設定列放回圖的上面", "ok")
        return on

    def _apply_rows_side(self):
        """側欄：樣式、多張圖、通用三列浮在圖的右上角（固定位置、寬 SIDE_W，太長可以捲）；關掉 → 回到圖上面。"""
        box = getattr(self, "_rows_box", None)
        host = getattr(self, "plot_host", None)
        if box is None or host is None:
            return
        side = self.rows_side() and bool(getattr(self, "_rows_open", None))
        try:
            if side:
                if box.winfo_manager() == "pack":
                    box.pack_forget()
                box.configure(highlightthickness=1, highlightbackground=T.BORDER)
                self._seat_rows(box, host)
                box.lift()
            else:
                if box.winfo_manager() == "place":
                    box.place_forget()
                    box.configure(highlightthickness=0)
                    box.pack(fill="x", after=self._icon_row)
        except (tk.TclError, AttributeError):
            pass

    def _seat_rows(self, box, host):
        """設定的小視窗放哪裡才不會擋到圖（v2.225.0，使用者 2027-01-01 的影片：選「圖的大小」時，小視窗蓋住標題和右邊那張圖）：
        圖比那一塊小（固定大小）→ 放在右邊或下面空的地方；圖填滿 → 蓋在下面的文字結果上；都放不下才照以前放在圖的右上角。回傳放在哪裡。"""
        w, h = T.px(self.SIDE_W), 0
        box.place_configure(in_=host, relx=1.0, rely=0.0, x=-T.px(4), y=T.px(4), anchor="ne", width=w)
        try:
            self.root.update_idletasks()
            h, pad = box.winfo_reqheight(), T.px(4)
            W, H = host.winfo_width(), host.winfo_height()
            fw, fh = self.canvas.get_tk_widget().winfo_width(), self.canvas.get_tk_widget().winfo_height()
            if W - fw >= w + 2 * pad or W < 50:
                return "right"
            if H - fh >= h + 2 * pad:
                box.place_configure(rely=1.0, y=-pad, anchor="se")
                return "below"
            t = getattr(self, "text_box", None) or getattr(self, "text", None)
            if t is not None and t.winfo_ismapped() and t.winfo_height() >= 0.8 * h:
                top = t.winfo_rooty() + t.winfo_height() - host.winfo_rooty() - h        # 貼著文字結果的下緣，不要蓋到更下面的按鈕
                if top >= H - 0.1 * h:
                    box.place_configure(rely=0.0, y=top, anchor="ne")
                    return "text"
        except (tk.TclError, AttributeError):
            pass
        return "over"

    ROW_SHORT = {"style": "樣式", "size": "多張圖", "general": "範圍"}      # 很擠時的短名字（完整的在滑鼠提示）

    def _row_btn_text(self, key, text, tier):
        """圖上方那三顆的字：0 = 圖示＋全名、1 = 只有全名、2 = 短名字。"""
        if tier <= 0:
            return text
        bare = text.split(" ", 1)[-1]
        return bare if tier == 1 else self.ROW_SHORT.get(key, bare)

    def _row_tier_now(self):
        """v2.166.0：右邊的工具列（放大鏡、複製、專注）只差一點放不進同一列時，三顆按鈕先不放圖示、再換成短名字；
        還是差一點就把「複製圖」「專注」收進「輸出」「畫面」（第 3 級），圖就多一整列的高度。都不夠：反正要兩列，照第 2 級。
        用按鈕真正要的寬度算（同樣的字只量一次），不看現在排成怎樣 → 不會改來改去。"""
        if not getattr(self, "_icons_compact", False):
            return 0
        row, right = self._icon_row, self._icon_group_right
        try:
            W = int(row.winfo_width())
            own = [g for g, _r in row.groups if not getattr(g, "_lta_inline", False)]
            if any(b.winfo_manager() for b in (self._icon_btns["copy"], self._icon_btns["focus"])):
                self._right_need = sum(int(b.winfo_reqwidth()) + 4 for b in right.pack_slaves()) + row.gap      # 收起來之後就量不到了：先記著
            extra = 0 if getattr(self, "_icons_tiny", False) else getattr(self, "_right_need", 0)
            rest = row.gap + extra + sum(int(g.winfo_reqwidth()) + row.gap for g in own[1:] if g is not right and g.pack_slaves())
            if W < 60:
                return self._row_tier
            memo = self.__dict__.setdefault("_row_tier_w", {})
            dot = any("•" in str(b.cget("text")) for b, _t in self._row_btns.values())
            for tier in (0, 1, 2):
                key = (tier, T.PX, str(T.font(9)), dot)
                if key not in memo:
                    need = 0
                    for k, (_b, text) in self._row_btns.items():
                        t = ttk.Button(row, text=self._row_btn_text(k, text, tier) + (" • ▾" if dot and k == "general" else " ▾"), style="Small.TButton", width=0)
                        need += int(t.winfo_reqwidth()) + 4
                        t.destroy()
                    memo[key] = need
                if rest + memo[key] + row.gap <= W:
                    return tier
            return 3 if extra and rest - extra + memo[key] + row.gap <= W else 2
        except (tk.TclError, AttributeError, TypeError, ValueError, KeyError):
            return 0

    def _check_row_tier(self):
        """寬度變了：要不要換短一點的字（換了才動）。"""
        self._tier_job = None
        if self._dead:
            return
        t, was = self._row_tier_now(), self._row_tier
        if t != was:
            self._row_tier = t
            self._refresh_row_btns()
            if (t >= 3) != (was >= 3):
                self._apply_overflow()

    def _check_row_tier_later(self):
        if getattr(self, "_tier_job", None) is None:
            try:
                self._tier_job = self.root.after_idle(self._check_row_tier)
            except tk.TclError:
                pass

    def _refresh_row_btns(self):
        badge = self._general_badge() if hasattr(self, "range_vars") else False
        for key, (b, text) in getattr(self, "_row_btns", {}).items():
            on = key in getattr(self, "_rows_open", set())
            mark = " •" if key == "general" and badge and not on else ""
            try:
                conf_new(b, text=f"{self._row_btn_text(key, text, self._row_tier)}{mark} {'▴' if on else '▾'}")
            except tk.TclError:
                pass
        row = getattr(self, "_icon_row", None)
        if row is not None:
            row.after_idle(row.reflow)

    def _general_badge(self):
        """通用設定那一列收起來時，有改過的值（座標範圍、Y log、平移）就在按鈕上加一個點提醒。"""
        try:
            if any(v and kk.startswith(("xlim", "ylim")) for d in self.range_fixed().values() for kk, v in d.items()):
                return True
            if bool(self.gen_vars["ylog"].get()):
                return True
            off = str(self.gen_vars["offset"].get()).strip()
            return bool(off) and float(off) != 0
        except (ValueError, TypeError, KeyError, tk.TclError):
            return False

    def _remember_rows(self):
        a = self.current.get(self.category) if hasattr(self, "current") else None
        by = self.gui_settings.setdefault("style_rows_by", {})
        keep = sorted(self._rows_open)
        if a is not None:
            by[a.name] = keep
        self.gui_settings["style_rows_open"] = keep       # 還沒設定過的功能用最後一次的選擇
        ST.save_settings(self.gui_settings)
        self._schedule_layout() if hasattr(self, "_schedule_layout") else None

    def _toggle_row(self, key):
        self._rows_manual = True
        if getattr(self, "_focus", None):
            self.toggle_focus()                            # 專注模式中按樣式按鈕 → 先回到一般畫面
        rows = set(self._rows_open)
        if key in rows:
            rows.discard(key)
        elif self._rows_exclusive():                       # 小螢幕：一次只展開一列，展開另一列時自動收起前一列
            rows = {key}
        else:
            rows.add(key)
        self._set_style_rows(rows)
        self._remember_rows()

    def _rows_exclusive(self):
        """一次只展開一列（v2.76.0 起預設：設定像抽屜，開一個、其他自己收起來，圖才有空間）。"""
        v = self.gui_settings.get("rows_one_at_a_time")
        return True if v is None else bool(v)

    def _rows_limit(self, rows):
        """一次只展開一列時，記住的「多列展開」只留第一列（依 樣式 → 多張圖 → 通用 的順序）。"""
        rows = set(rows)
        if len(rows) > 1 and self._rows_exclusive():
            rows = {next(k for k in ("style", "size", "general") if k in rows)}
        return rows

    def _toggle_style_rows(self):
        """全部收起 / 全部展開；依功能各自記住（例如色圖展開、曲線收起）。一次只展開一列時，展開的是「樣式」。"""
        self._rows_manual = True
        self._set_style_rows(set() if self._rows_open else self._rows_limit({"style", "size", "general"}))
        self._remember_rows()

    def _apply_style_rows_for(self, a):
        if not hasattr(self, "_style_rows") or a is None or getattr(self, "_focus", None):
            return
        self._rows_manual = False
        want = (self.gui_settings.get("style_rows_by") or {}).get(a.name)
        if want is None:
            want = self.gui_settings.get("style_rows_open", sorted(getattr(self, "_rows_open", set())))
        want = self._rows_limit(self._rows_set(want))
        if want != getattr(self, "_rows_open", None):
            self._set_style_rows(want)
            self._schedule_layout() if hasattr(self, "_schedule_layout") else None

    # ---------------------------------------------------------------- 疊圖方向、曲線旁寫圖例
    def _on_stack_dir(self, event=None):
        self.gui_settings["stack_dir"] = self.stack_var.get()
        ST.save_settings(self.gui_settings)
        self.status(f"疊圖方向：{self.stack_var.get()}", "ok")
        if self.tree.selection():
            self.plot()

    def _on_end_labels(self):
        self.gui_settings["end_labels"] = bool(self.endlab_var.get())
        ST.save_settings(self.gui_settings)
        if self.tree.selection():
            self.plot()

    def _apply_end_labels(self, a, items, fig=None):
        """疊圖時在每條曲線右端寫它的圖例名字（不同的條件＋ run；字依高度錯開，不會疊在一起），並收起圖例。"""
        fig = fig or self.fig
        if not self.gui_settings.get("end_labels") or not self._general_map(a).get("offset"):
            return
        import numpy as np
        ax, lines = self._curve_lines(fig, len(items))
        lines = [ln for ln in lines if ln.get_visible()]
        if ax is None or len(lines) < 2:
            return
        names = {}
        for i, it in enumerate(items):
            names[it.label] = it.label                          # v2.174.0：以前只寫溫度，同一個溫度、磁場不一樣的分不出來，也看不到是哪一筆
            if i < len(lines) and lines[i].get_label() not in names:
                names[lines[i].get_label()] = it.label
        lo, hi = sorted(ax.get_xlim())
        ends = []
        for ln in lines:
            x = np.asarray(ln.get_xdata(), float)
            y = np.asarray(ln.get_ydata(), float)
            ok = np.isfinite(x) & np.isfinite(y) & (x >= lo) & (x <= hi)
            if not ok.any():
                continue
            k = np.flatnonzero(ok)[np.argmax(x[ok])]
            ends.append([ln, x[k], y[k]])
        if len(ends) < 2:
            return
        fs = float(self.plot_style.get("legend", 8) or 8)
        try:
            disp = ax.transData.transform([(e[1], e[2]) for e in ends])[:, 1]
        except Exception:
            disp = np.zeros(len(ends))
        gap = fs * 1.25 * fig.dpi / 72                          # 字的高度（像素）
        order = np.argsort(disp)
        placed = disp.copy()
        for i in range(1, len(order)):
            prev, cur = order[i - 1], order[i]
            placed[cur] = max(placed[cur], placed[prev] + gap)
        notes = []
        for (ln, xe, ye), d0, d1 in zip(ends, disp, placed):
            ann = ax.annotate(names.get(ln.get_label(), ln.get_label()), (xe, ye),
                              xytext=(5, (d1 - d0) * 72 / fig.dpi), textcoords="offset points",
                              color=ln.get_color(), fontsize=fs, va="center", ha="left", annotation_clip=False)
            ann.lta_endlabel = True
            notes.append(ann)
        leg = ax.get_legend()
        if leg is not None:
            leg.remove()
        self._room_for_end_labels(ax, notes, max(e[1] for e in ends))

    @staticmethod
    def _room_for_end_labels(ax, notes, x_end):
        """曲線右端的字整個放進框裡：右邊的範圍多留一點（v2.166.0；以前最後一個字壓在框線上、被圖的邊切掉）。使用者自己固定的範圍之後才套用，不受影響。"""
        try:
            fig, (lo, hi) = ax.figure, ax.get_xlim()
            if ax.get_xscale() != "linear" or not lo < x_end <= hi or not notes or getattr(ax, "_lta_xfixed", False):
                return
            r = fig.canvas.get_renderer() if hasattr(fig.canvas, "get_renderer") else None
            need = max(n.get_window_extent(r).width for n in notes) + 11 * fig.dpi / 72
            W = float(ax.bbox.width)
            if 0 < need < 0.4 * W:
                ax.set_xlim(lo, max(hi, lo + (x_end - lo) * W / (W - need)))
        except (ValueError, AttributeError, RuntimeError):
            _swallowed()

    # ---------------------------------------------------------------- 一鍵自動平移
    @staticmethod
    def _curve_lines(fig, n):
        """圖裡前 n 條曲線（第一張非色條的子圖、有名字的線）。"""
        cbars = ST.colorbar_axes(fig)
        axs = [a_ for a_ in fig.axes if getattr(a_, "_lta_offset_ax", False)] + list(fig.axes)   # 指定的那張先（lock-in 三張的 dV/dI）
        for ax in axs:
            if ax in cbars:
                continue
            lines = [ln for ln in ax.lines if not str(ln.get_label()).startswith("_") and len(ln.get_xdata()) > 3]
            if lines:
                return ax, lines[:n]
        return None, []

    @staticmethod
    def _offset_for(lines, xlim=None, offsets=None):
        """曲線依序往上平移 k × d 時，剛好不重疊的 d（再留 5% 高度的空隙；忽略最尖的 0.5% 點）。
        offsets：每條目前已經加上的平移（會先扣掉）。"""
        import numpy as np
        segs = []
        for k, ln in enumerate(lines):
            x = np.asarray(ln.get_xdata(), float)
            y = np.asarray(ln.get_ydata(), float) - (offsets[k] if offsets else 0.0)
            ok = np.isfinite(x) & np.isfinite(y)
            if xlim is not None:
                lo, hi = min(xlim), max(xlim)
                ok &= (x >= lo) & (x <= hi)
            if ok.sum() >= 2:
                segs.append(y[ok])
        if len(segs) < 2:
            return None
        # 用 0.5% / 99.5% 分位數代替最大 / 最小：幾個雜訊尖峰不會讓平移量變得超大
        top = [float(np.percentile(sg, 99.5)) for sg in segs]
        bot = [float(np.percentile(sg, 0.5)) for sg in segs]
        need = max(top[k] - bot[k + 1] for k in range(len(segs) - 1))
        gap = 0.05 * float(np.median([t - b for t, b in zip(top, bot)]))
        d = max(need + gap, 0.0)
        return float(f"{d:.3g}") if d else 0.0

    # ---------------------------------------------------------------- ✎ 逐條平移
    def _curves_info(self):
        """目前這張圖可以逐條平移的曲線：(info dict 或 None, 錯誤訊息)。"""
        import numpy as np
        a = self.current.get(self.category)
        res = self.result
        if a is None or res is None:
            return None, "先畫一張圖"
        cv = getattr(res, "curves", None)
        if callable(cv):
            cv = cv()
        if cv:
            if len(cv.get("labels", [])) < 2:
                return None, "這張圖目前只有一條曲線（2D 色圖：先在色圖上多點幾條切線）"
            return cv, ""
        g = self._general_map(a)
        items = self.last_items or []
        if not g.get("offset") or len(items) < 2:
            return None, "這張圖沒有多條疊在一起的曲線"
        params = self._params()
        step = float(params.get(g["offset"]) or 0.0)
        from ..core.registry import item_value
        offs = [float(item_value(params, "item_offset", it, k * step) or 0.0) for k, it in enumerate(items)]
        ax, lines = self._curve_lines(self.fig, len(items))
        raws = []
        for k, ln in enumerate(lines):
            raws.append(np.asarray(ln.get_ydata(orig=True), float) - (offs[k] if k < len(offs) else 0.0))
        return dict(key="item_offset", labels=[it.label for it in items], colors=[it.color for it in items],
                    offsets=offs, step=step, base=0.0, raws=raws, run_ids=[it.run_id for it in items]), ""

    def edit_curve_offsets(self):
        """✎ 逐條：每條曲線的平移量（預設等距、可以逐條改）。"""
        info, err = self._curves_info()
        if info is None:
            self.status(err, "warn")
            return
        from ..core import stacking
        a = self.current[self.category]
        acc = T.ACCENTS[self.category]
        win = tk.Toplevel(self.root)
        win.title(f"逐條平移：{a.name}")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        tk.Label(win, text="每條曲線往上移多少（Y 軸單位）", bg=T.CARD, fg=acc["text"],
                 font=T.font(11, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(win, text="預設是等距；改了數字按「套用」。想讓曲線剛好不重疊按「自動（不重疊）」。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(anchor="w", padx=14)
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=14, pady=8)
        tk.Label(top, text="每條間距", bg=T.CARD, fg=T.MUTED).pack(side="left")
        step_var = tk.StringVar(value=f"{float(info.get('step') or 0):.6g}")
        ttk.Entry(top, textvariable=step_var, width=9).pack(side="left", padx=4)
        base = float(info.get("base") or 0.0)
        vars_ = []

        def fill_equal():
            try:
                st = float(step_var.get())
            except ValueError:
                return
            for k, v in enumerate(vars_):
                v.set(f"{base + k * st:.6g}")

        def fill_auto():
            st = stacking.auto_step(info.get("raws") or [])
            step_var.set(f"{st:.6g}")
            fill_equal()

        def fill_zero():
            step_var.set("0")
            for v in vars_:
                v.set("0")
        ttk.Button(top, text="等距套用", style="Small.TButton", command=fill_equal).pack(side="left", padx=4)
        ttk.Button(top, text="自動（不重疊）", style="Small.TButton", command=fill_auto).pack(side="left", padx=4)
        ttk.Button(top, text="全部 0", style="Small.TButton", command=fill_zero).pack(side="left", padx=4)
        box = ScrollFrame(win)
        box.pack(fill="both", expand=True, padx=14)
        for k, (lab, col, off) in enumerate(zip(info["labels"], info["colors"], info["offsets"])):
            try:
                import matplotlib.colors as mcolors
                hexcol = mcolors.to_hex(col)
            except Exception:
                hexcol = T.TEXT
            tk.Label(box.body, text="━━", bg=T.CARD, fg=hexcol, font=T.font(10, "bold")).grid(row=k, column=0, padx=(0, 6))
            tk.Label(box.body, text=str(lab), bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w").grid(row=k, column=1, sticky="w")
            v = tk.StringVar(value=f"{float(off):.6g}")
            ttk.Entry(box.body, textvariable=v, width=10).grid(row=k, column=2, padx=(10, 0), pady=1)
            vars_.append(v)
        box.body.columnconfigure(1, weight=1)

        def apply(clear=False):
            try:
                vals = [float(v.get()) for v in vars_]
                st = float(step_var.get() or 0)
            except ValueError:
                self.status("平移量只能填數字", "error")
                return
            g = self._general_map(a)
            equal = all(abs(vals[k] - (base + k * st)) <= 1e-9 * max(1.0, abs(vals[k])) for k in range(len(vals)))
            if g.get("offset"):                       # 間距寫回通用設定的「疊圖平移」
                self.gen_vars["offset"].set(f"{st:g}")
                self._commit_general()
            if info["key"] == "curve_offsets":
                var = self.param_vars.get(a.store_key, {}).get("curve_offsets")
                if var is not None:
                    var.set("" if (clear or equal) else stacking.format_offsets(vals))
            else:                                     # 1D：存在每一筆 run 的逐筆設定（可以 Ctrl+Z）
                for rid, val in zip(info["run_ids"], vals):
                    self.set_item_value("item_offset", rid, "" if (clear or equal) else f"{val:g}")
            win.destroy()
            self.status("已套用逐條平移" if not (clear or equal) else f"已改成等距：每條 {st:g}", "ok")
            self.plot()
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x", padx=14, pady=10)
        ttk.Button(bf, text="套用", style="Accent.TButton", command=apply).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=6)
        ttk.Button(bf, text="清除逐條設定（回到等距）", style="Ghost.TButton",
                   command=lambda: apply(clear=True)).pack(side="left")
        n = len(vars_)
        try:
            win.geometry(f"{T.px(460)}x{min(T.px(190) + T.px(26) * n, int(win.winfo_screenheight() * 0.7))}")
        except Exception:
            _swallowed()
        win.bind("<Escape>", lambda e: win.destroy())
        self._offset_dialog = (win, vars_, step_var, apply, fill_auto)

    def auto_offset(self):
        """⇕ 自動：算出讓曲線剛好不重疊的疊圖平移量。"""
        a = self.current.get(self.category)
        g = self._general_map(a) if a is not None else {}
        if a is None or not g.get("offset"):
            self.status("這個功能沒有疊圖平移", "warn")
            return
        items = list(self.last_items or [])
        if len(items) < 2:
            self.status("至少要畫兩條曲線才需要平移", "warn")
            return
        defs = {q.key: q for q in a.global_params}
        xlim = None
        cur_ax, _ = self._curve_lines(self.fig, len(items))
        if cur_ax is not None:
            if cur_ax.get_yscale() == "log":
                self.status("Y 軸是 log 時不能用加法平移；請先關掉 Y 軸 log", "warn")
                return
            xlim = cur_ax.get_xlim()                    # 只看目前顯示的範圍（縮放、座標範圍）
        d = None
        if a.compute is None:                          # 不平移重畫一次（在背景的圖上，不影響畫面）
            try:
                from matplotlib.figure import Figure
                params = dict(self._plot_params())
                params[g["offset"]] = 0.0
                if "item_offset" in params:
                    params["item_offset"] = {}
                tmp = Figure(figsize=(6, 4))
                a.func(tmp, items, params)
                _, lines = self._curve_lines(tmp, len(items))
                d = self._offset_for(lines, xlim)
            except Exception:
                traceback.print_exc()
                d = None
        if d is None and cur_ax is not None:           # 退而求其次：扣掉目前的平移後估算
            try:
                shown = getattr(self.result, "curves", None)      # 畫面上真的移了多少（預設的平移不適合這個樣品時，分析自己會改；v2.177.0）
                cur = float(shown["step"] if isinstance(shown, dict) and "step" in shown else self._param_var(a.store_key, defs[g["offset"]]).get() or 0)
            except (TypeError, ValueError):
                cur = 0.0
            _, lines = self._curve_lines(self.fig, len(items))
            d = self._offset_for(lines, xlim, [k * cur for k in range(len(lines))])
        if d is None:
            self.status("找不到可以計算的曲線", "warn")
            return
        # 逐筆平移會蓋過整體平移 → 清掉選取 run 的逐筆平移（可以 Ctrl+Z 復原）
        cleared = 0
        if any(q.key == "item_offset" for q in a.per_item_params):
            vals = self.per_run.get(a.store_key, {}).get("item_offset", {})
            ids = {int(it.run_id) for it in items}
            self._begin_group()
            for rid in list(vals):
                if rid in ids:
                    self._set_raw(a.store_key, "item_offset", rid, "")
                    cleared += 1
            self._end_group()
            if cleared:
                self._save_per_run()
                self._refresh_item_table()
        self.gen_vars["offset"].set(f"{d:g}")
        self._commit_general()
        self._schedule_plot(delay=50)
        self.status(f"自動平移：每條 {d:g}（Y 軸單位）" + (f"，已清除 {cleared} 筆逐筆平移（Ctrl+Z 可復原）" if cleared else ""),
                    "ok")

    def _build_style_bar(self, parent):
        """圖上方的三列：圖表樣式、多張圖與圖的大小、通用設定與座標範圍。
        每一列都會自動換行：視窗太窄時後面的項目換到下一行，不會被切掉。"""
        # 一排小圖示：每個按鈕開關底下的一列（小螢幕預設全部收起，圖才有空間）
        icons = Flow(parent, bg=T.CARD, gap=T.px(4), pady=T.px(2))      # 放不下時自動換行（125% 的小螢幕也不會被切掉）
        icons.pack(fill="x", pady=(6, 0))
        self._icon_row = icons
        icons._lta_region = "icons"
        rows_box = tk.Frame(parent, bg=T.CARD, height=1)
        rows_box.pack(fill="x")
        self._rows_box = rows_box
        self._row_btns = {}
        g = icons.group()
        for key, text, tip in (("style", "🎨 樣式", "圖表樣式：格線、字的大小、線寬…"),
                               ("size", "▦ 多張圖・大小", "多張圖的排列、圖的大小、標題與軸標籤"),
                               ("general", "⚙ 通用・範圍", "通用設定（疊圖平移、Y log、微分前平滑、電流 / 電壓 / 磁場單位）與座標範圍")):
            b = ttk.Button(g, text=text, style="Small.TButton", width=0, command=lambda k=key: self._toggle_row(k))
            b.pack(side="left", padx=(0, 4))
            Tooltip(b, f"{text.split(' ', 1)[-1]}：{tip}。點一下展開 / 收起這一列（依功能各自記住）")
            self._row_btns[key] = (b, text)
        g = icons.group()
        self._pipe_btn = ttk.Button(g, text="🧪 處理", style="Small.TButton", command=lambda: workbar.toggle(self, "proc"))
        self._pipe_btn.pack(side="left")
        self._raw_btn = ttk.Button(g, text="◇ 原始", style="Small.TButton", command=self.toggle_raw)   # v2.115.0
        self._raw_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._raw_btn, lambda: "◇ 原始資料模式：一次把會動到資料的東西先關掉（找 B₀ 平移、平滑、扣背景、資料處理的步驟、去跳點、"
                "移除的點），圖的角落標「原始」；再按一次回到原本的設定（設定都沒改，只是先不套用）。目前：" +
                ("開" if self.raw_mode else "關"))
        self._notes_btn = ttk.Button(g, text="📝 筆記", style="Small.TButton", command=self.open_notes)
        self._notes_btn.pack(side="left", padx=(4, 0))
        self._clim_btn = ttk.Button(g, text="🎚 色階", style="Small.TButton", command=self.open_clim)
        self._clim_btn.pack(side="left", padx=(4, 0))
        self._submean_btn = ttk.Button(g, text="Δ 減平均", style="Small.TButton", command=self.toggle_submean)
        self._submean_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._submean_btn, lambda: "一鍵開關「減平均」（資料處理裡的「減平均（每條 / 每欄）」）：每條掃描減掉自己的平均，"
                "細小的變化比較看得出來；要改成每欄減、中位數，打開「🧪 資料處理」。目前：" +
                ("開" if self.submean_on() else "關") + "（Ctrl+Z 復原）")
        self._erase_btn = ttk.Button(g, text="⌫ 修 noise", style="Small.TButton", command=self.toggle_eraser)
        self._erase_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._erase_btn, lambda: "⌫ 修 noise：任何分析的圖（原始、微分、取 log、色圖…）都可以。打開後在圖上點一下或拖曳框一段，"
                "上面選平滑、直線補、接回去、拿掉；可以修在原始資料（所有分析一起變），或只修這張圖。原始 .db 不動，Ctrl+Z 復原。"
                "右鍵：自動找跳點、全部放回、匯出／讀回。目前：" + ("開" if self._eraser_on else "關"))
        self._erase_btn.bind("<Button-3>", lambda e: self._eraser_menu(e.x_root, e.y_root), add="+")
        self._cut_btn = ttk.Button(g, text="✂ 切線", style="Small.TButton",
                                   command=lambda: self._cuts_ui().cut_menu(self, self._cut_btn))
        self._cut_btn.pack(side="left", padx=(4, 0))
        # v2.140.0（使用者 2026-12-24「非常多功能都藏在更多裡面…要一個一個尋找」）：不再有「⋯ 更多」，照要做的事分：輸出、比較、畫面
        self._out_btn = ttk.Button(g, text="⬆ 輸出", style="Small.TButton", width=0, command=lambda: workbar.toggle(self, "out"))
        Tooltip(self._out_btn, "複製圖、存圖、把數字複製到 Excel／Origin、存 CSV；可以選「現在看到的」或「單純疊圖（原始）」。"
                               "簡報籃、論文圖板、HTML、Python、傳給 Magic Tool 也在這裡")
        self._group_btns = {}
        for key in ("cmp", "view"):
            b = ttk.Button(g, text=self.MENU_TEXT[key], style="Small.TButton", width=0, command=lambda k=key: self._group_menu(k))
            self._group_btns[key] = b
            Tooltip(b, lambda k=key: "、".join(re.sub(r"（.*?）", "", lab).lstrip("✓ ").strip() for lab, _f in self._menu_items(k) if lab))
        self._icon_group_main = g
        Tooltip(self._cut_btn, "2D 色圖的切線：一次產生一組（起點、終點、間距，可以用色盤上色）、複製 / 貼上切線位置"
                               "（貼到別的 run、「指定位置的疊圖」也可以）、斜率清單（Ctrl + 拖曳畫斜線量斜率）")
        Tooltip(self._clim_btn, "色階：看色圖的數值分布（直方圖），拖曳上下限、調 gamma（弱訊號不用 log 也看得到）；"
                                "依功能記住。也可以在色條上點兩下打開")
        Tooltip(self._notes_btn, "分析筆記：每個資料庫一份，自己寫的想法和 AI 給的建議都記在這（附當時的功能、run、圖），"
                                 "也存成 Markdown 檔放在樣品資料夾")
        Tooltip(self._pipe_btn, lambda: "選好的這幾筆要怎麼處理：平滑、減背景、減平均、對齊 0、微分、正規化、log，一按就好；"
                                "每個分析都會跟著變，依資料庫記住。現在：" + (PL.describe(self.steps_now()) or "沒有處理"))
        self._tb_group = icons.group(right=True)          # matplotlib 的工具列（🏠←→✥🔍）自己一組：放不下時整組換行，不會被切掉
        g = icons.group(right=True)
        self._icon_group_right = g
        b = ttk.Button(g, text="✎ 標籤", style="Small.TButton", command=self.edit_labels)
        b.pack(side="left", padx=(0, 4))
        Tooltip(b, "標題、軸標籤與每張子圖的範圍（也可以直接在圖上的字點兩下改名）")
        self._icon_btns = {"labels": b}
        b = ttk.Button(g, text="⧉ 複製圖", style="Small.TButton", command=self.copy_figure)
        b.pack(side="left", padx=(0, 4))
        self._icon_btns["copy"] = b
        Tooltip(b, "Ctrl+C：把目前的圖複製到剪貼簿（PNG，依「存圖大小」與 dpi），直接到 PowerPoint / Word 按 Ctrl+V。"
                   "Ctrl+Shift+C：複製向量圖（Windows / Linux 是 SVG，Mac 是 PDF），放大不會糊")
        self._pin_btn = ttk.Button(g, text="📌 釘選", style="Small.TButton", command=self.pin_figure)
        self._pin_btn.pack(side="left", padx=(0, 4))
        self._icon_btns["pin"] = self._pin_btn
        Tooltip(self._pin_btn, "把目前的圖釘起來：改參數之後在「📌 比較」視窗和目前的圖並排看（A/B），不用存圖再開")
        self._focus_btn = ttk.Button(g, text="⛶ 專注", style="Small.TButton", command=self.toggle_focus)
        self._focus_btn.pack(side="left")
        self._icon_btns.update(focus=self._focus_btn, pipe=self._pipe_btn, notes=self._notes_btn, clim=self._clim_btn,
                               cut=self._cut_btn, submean=self._submean_btn, erase=self._erase_btn, raw=self._raw_btn)
        self._icon_texts = {"labels": ("✎ 標籤", "✎"), "copy": ("⧉ 複製圖", "⧉"), "focus": ("⛶ 專注", "⛶"),
                            "pipe": ("🧪 處理", "處理"), "out": ("⬆ 輸出", "輸出"), "notes": ("📝 筆記", "📝"), "clim": ("🎚 色階", "🎚"), "cut": ("✂ 切線", "✂"),
                            "pin": ("📌 釘選", "📌"), "submean": ("Δ 減平均", "Δ"), "erase": ("⌫ 修 noise", "修 noise"),
                            "raw": ("◇ 原始", "◇原")}
        self._icon_btns["out"] = self._out_btn
        self._icons_compact = False
        self._icons_tiny = False
        self._row_tier = 0                                # v2.166.0：三顆樣式按鈕的字現在縮到第幾級（_row_tier_now）
        for key in self._icon_texts:
            self._apply_icon_text(key)
        self._apply_overflow()                            # v2.76.0：少用的收進「比較」「畫面」、只在 1D / 2D 有用的只在那邊出現
        icons.bind("<Configure>", self._on_icons_resize, add="+")
        Tooltip(self._focus_btn, "專注模式（F11，或在圖的空白處點兩下）：暫時藏起左欄、中欄、樣式列和文字結果，"
                                 "圖放到最大；再按一次 F11 或 Esc 回來")

        # v2.127.0：這三列平常收著，裡面 88 個元件（全部的四分之一；Windows 上建一個約 4 ms）改成第一次展開才建（_ensure_row）。
        # 變數要先有：畫圖、換功能、復原都會讀寫它們，不管那一列有沒有展開過
        self._row_vars()
        # 三列都可以收起來，讓圖有更多空間（螢幕矮時預設全部收起，只留一排小圖示）
        self._style_rows = {}
        for key in ("style", "size", "general"):
            fr = Flow(rows_box, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
            round_box(fr, line=T.BORDER, radius=9)
            self._style_rows[key] = fr
        self._style_rows["general"]._lta_region = "general"
        for var in list(self.range_vars.values()) + [self.gen_vars["ylog"], self.gen_vars["offset"]]:
            var.trace_add("write", lambda *a: self._refresh_row_btns())
        opened = self.gui_settings.get("style_rows_open")
        if opened is None:
            opened = []                                   # v2.76.0：預設都收起來（只留一排按鈕，圖最大）
        self._set_style_rows(self._rows_limit(self._rows_set(opened)))

    # v2.127.0：圖上方三列設定 —— 變數開軟體時就有，元件第一次展開才建
    def _row_vars(self):
        self.style_preset_var = tk.StringVar(value=self.gui_settings.get("style_preset") or list(ST.STYLE_PRESETS)[0])
        okabe = "色盲也分得出來（Okabe–Ito）"
        self.cycle_var = tk.StringVar(value=okabe if self.gui_settings.get("cycle") == ST.CYCLES[okabe] else "預設")
        sty = self.plot_style
        self.style_vars = {"grid": tk.BooleanVar(value=bool(sty["grid"]))}
        for key, _label in ST.FIELDS:
            self.style_vars[key] = tk.StringVar(value=f"{float(sty[key]):g}")
        self.style_vars["layout"] = tk.StringVar(value=sty.get("layout", ST.LAYOUTS[0]))
        self.style_vars["size_mode"] = tk.StringVar(value=sty.get("size_mode", ST.SIZE_MODES[0]))
        for key in ("fig_w", "fig_h"):
            self.style_vars[key] = tk.StringVar(value=str(int(sty.get(key, ST.DEFAULT_STYLE[key]))))
        for var in self.style_vars.values():
            var.trace_add("write", lambda *a: self._schedule_restyle())
        self.gen_vars = dict(offset=tk.StringVar(), ylog=tk.BooleanVar(), smooth=tk.StringVar(),
                             unit=tk.StringVar(value=self.gui_settings.get("current_unit", "自動")),
                             bunit=tk.StringVar(value=self.gui_settings.get("field_unit", "自動")),
                             vunit=tk.StringVar(value=self.gui_settings.get("volt_unit", "自動")))
        self.stack_var = tk.StringVar(value=self.gui_settings.get("stack_dir", STACK_DIRS[0]))
        self.endlab_var = tk.BooleanVar(value=bool(self.gui_settings.get("end_labels", False)))
        self._holder_var = tk.StringVar(value="平行板")
        self._range_ax_var = tk.StringVar()
        self.range_vars = {(axis, end): tk.StringVar() for axis in ("x", "y") for end in ("lo", "hi")}
        self._range_auto, self._range_dirty, self._range_ax_idx, self._range_ax_map = {}, set(), 0, []
        self.gen_widgets, self.range_entries = {}, {}    # 還沒展開過 = 空的（用的地方都要能處理）
        self._range_ax_box = self._range_ax_group = None
        self._row_todo = {"style": self._build_row_style, "size": self._build_row_size, "general": self._build_row_general}
        self._apply_current_unit()

    def _ensure_row(self, key):
        """這一列還沒建過就現在建（第一次展開）。回傳這次有沒有建。"""
        fn = self._row_todo.pop(key, None)
        if fn is None:
            return False
        fn(self._style_rows[key])
        if key == "general":                             # 收著的時候錯過的：變灰、文字、座標範圍
            a = self.current.get(self.category)
            if a is not None:
                self._bind_general(a)
                self._refresh_range_row(a, live=self.result is not None)
        return True

    @staticmethod
    def _row_label(master, text, bold=False, fg=None):
        tk.Label(master, text=text, bg=T.CARD, fg=fg or T.MUTED,
                 font=T.font(9, "bold" if bold else "normal")).pack(side="left", padx=(0, 4))

    def _build_row_style(self, bar):
        lab = self._row_label
        # ---- 第一列：圖表樣式
        g = bar.group()
        lab(g, "圖表樣式", True)
        cbp = ttk.Combobox(g, textvariable=self.style_preset_var, values=list(ST.STYLE_PRESETS), state="readonly",
                           width=17, font=T.font(9))
        cbp.pack(side="left", padx=(0, 6))
        cbp.bind("<<ComboboxSelected>>", lambda e: self.apply_style_preset(self.style_preset_var.get()))
        Tooltip(cbp, "一鍵換整組：字的大小、資料線寬、存圖大小一起換（論文單欄 8.5 cm、雙欄 17 cm、簡報 16:9）")
        g = bar.group()                                  # v2.127.0：自己一組，窄的時候整組換行（以前「格線」會被切掉）
        cbc = ttk.Combobox(g, textvariable=self.cycle_var, values=list(ST.CYCLES), state="readonly", width=12,
                           font=T.font(9))
        cbc.pack(side="left", padx=(0, 6))
        cbc.bind("<<ComboboxSelected>>", lambda e: self.set_color_cycle(self.cycle_var.get()))
        Tooltip(cbc, "曲線的顏色順序：「色盲也分得出來（Okabe–Ito）」紅綠色盲、黑白列印也分得出來")
        tk.Checkbutton(g, text="格線", variable=self.style_vars["grid"], bg=T.CARD, fg=T.TEXT,
                       activebackground=T.CARD, selectcolor=T.FIELD, font=T.font(9), bd=0,
                       highlightthickness=0).pack(side="left")
        for key, label in ST.FIELDS:
            g = bar.group()
            lab(g, label)
            var = self.style_vars[key]
            ttk.Spinbox(g, from_=5, to=40, width=4, textvariable=var, command=self._schedule_restyle).pack(side="left")
        g = bar.group(right=True)
        ttk.Button(g, text="恢復預設", style="Small.TButton", command=self._reset_style).pack(side="left")

    def _build_row_size(self, bar2):
        lab = self._row_label
        # ---- 第二列：多張圖、圖的大小
        g = bar2.group()
        lab(g, "多張圖", True)
        ttk.Combobox(g, textvariable=self.style_vars["layout"], values=ST.LAYOUTS, state="readonly",
                     width=18, font=T.font(9)).pack(side="left")
        g = bar2.group()
        lab(g, "圖的大小", True)
        ttk.Combobox(g, textvariable=self.style_vars["size_mode"], values=ST.SIZE_MODES, state="readonly",
                     width=9, font=T.font(9)).pack(side="left")
        g = bar2.group()
        for key, label in (("fig_w", "寬"), ("fig_h", "高")):
            lab(g, label)
            var = self.style_vars[key]
            ttk.Spinbox(g, from_=300, to=6000, increment=50, width=5, textvariable=var,
                        command=self._schedule_restyle).pack(side="left", padx=(0, 6))
        tk.Label(g, text="px", bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(side="left")
        g = bar2.group()
        ttk.Button(g, text="用目前大小", style="Small.TButton", command=self._freeze_size).pack(side="left")
        g = bar2.group(right=True)
        ttk.Button(g, text="✎ 標題、軸標籤與範圍", style="Small.TButton", command=self.edit_labels).pack(side="left")
        ttk.Button(g, text="✎ 軸名稱（所有圖）", style="Small.TButton", command=self.edit_gate_roles).pack(
            side="left", padx=(6, 0))

    def _build_row_general(self, bar3):
        lab = self._row_label
        # ---- 第三列：通用設定（每個功能都在這裡）＋ 座標範圍
        g = bar3.group()
        lab(g, "通用設定", True)
        lab(g, "疊圖平移")
        w = ttk.Spinbox(g, textvariable=self.gen_vars["offset"], width=8, from_=-1e9, to=1e9, increment=1,
                        command=self._commit_general)
        w.pack(side="left")
        w.bind("<MouseWheel>", self._wheel_offset)
        w.bind("<Button-4>", lambda e: self._wheel_offset(e, +1))
        w.bind("<Button-5>", lambda e: self._wheel_offset(e, -1))
        self.gen_widgets["offset"] = w
        tk.Label(g, text="/條", bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(side="left", padx=(2, 0))
        g = bar3.group()                                     # v2.127.0：太寬的組拆開（Mac 的元件比較寬，以前會被切掉）
        w = ttk.Button(g, text="⇕ 自動", style="Small.TButton", command=self.auto_offset)
        w.pack(side="left")
        self.gen_widgets["offset_auto"] = w
        w = ttk.Button(g, text="✎ 逐條", style="Small.TButton", command=self.edit_curve_offsets)
        w.pack(side="left", padx=(4, 0))
        Tooltip(w, "每條曲線分別設定平移量：預設等距（剛好不重疊），可以逐條改數字；"
                   "適用所有有多條曲線疊在一起的圖（1D 疊圖、指定位置疊圖、色圖右邊的切線…）")
        self.gen_widgets["offset_each"] = w
        g = bar3.group()
        w = ttk.Combobox(g, textvariable=self.stack_var, values=STACK_DIRS, state="readonly", width=10, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_stack_dir)
        self.gen_widgets["stack_dir"] = w
        Tooltip(w, "疊圖的方向：由低溫往上 = 最低溫在最下面；由高溫往上 = 最高溫在最下面。"
                   "排序選 run 時是 run 由小 / 由大往上。不用重新排序資料，顏色也不會變")
        Tooltip(w, "依每條曲線的高度算出剛好不重疊的平移量（只看目前顯示的 X 範圍；忽略最尖的 0.5% 雜訊尖峰），"
                   "並清除逐筆平移（Ctrl+Z 可復原）")
        g = bar3.group()
        w = ttk.Checkbutton(g, text="Y 軸 log", variable=self.gen_vars["ylog"], command=self._commit_general)
        w.pack(side="left")
        self.gen_widgets["ylog"] = w
        w = ttk.Checkbutton(g, text="曲線旁寫圖例", variable=self.endlab_var, command=self._on_end_labels)
        w.pack(side="left", padx=(10, 0))
        self.gen_widgets["end_labels"] = w
        Tooltip(w, "在每條曲線右端寫溫度（例如 1.6 K），並收起圖例；沒有溫度的 run 寫圖例上的名字。"
                   "只用在疊圖（有疊圖平移的功能）")
        g = bar3.group()
        lab(g, "微分前平滑")
        w = ttk.Spinbox(g, textvariable=self.gen_vars["smooth"], width=4, from_=0, to=201, increment=2,
                        command=self._commit_general)
        w.pack(side="left")
        self.gen_widgets["smooth"] = w
        tk.Label(g, text="點", bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(side="left", padx=(2, 0))
        for key in ("offset", "smooth"):
            self.gen_widgets[key].bind("<Return>", self._commit_general)
            self.gen_widgets[key].bind("<FocusOut>", self._commit_general)
        g = bar3.group()
        lab(g, "電流單位")
        w = ttk.Combobox(g, textvariable=self.gen_vars["unit"], values=list(M.UNIT_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_current_unit)
        g = bar3.group()
        lab(g, "電壓單位")                                   # v2.74.0
        w = ttk.Combobox(g, textvariable=self.gen_vars["vunit"], values=list(M.VOLT_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_volt_unit)
        self.gen_widgets["vunit"] = w
        Tooltip(w, "所有圖的電壓（量到的 V、偏壓、dV/dI 對 V 的橫軸）用這個單位；自動 = 照大小挑。閘極電壓（V_g、BG、TG）照自動")
        g = bar3.group()
        lab(g, "磁場單位")                                   # v2.56.0
        w = ttk.Combobox(g, textvariable=self.gen_vars["bunit"], values=list(M.FIELD_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_field_unit)
        self.gen_widgets["bunit"] = w
        g = bar3.group()                                     # 🧲 樣品的 holder（每個資料庫）：B⊥ / B∥ 是哪個方向
        lab(g, "樣品 holder")
        w = ttk.Combobox(g, textvariable=self._holder_var, values=list(M.HOLDERS), state="readonly", width=7,
                         font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", lambda e: self.set_holder(self._holder_var.get()))
        Tooltip(w, lambda: "樣品放在哪一種量測 holder（這個資料庫）：平行板 = y 垂直樣品（B⊥）、x、z 平行（B∥x、B∥z）；"
                           "垂直板 = z 垂直樣品（B⊥）、x、y 平行（B∥x、B∥y）。清單、所有圖的軸名稱跟著改。目前：" + self.holder())
        self._holder_cb = w
        tip = ("通用設定：數值依功能各自記住（例如 IV 的平移是 mV、dV/dI 是 Ω），變灰 = 這個功能沒有。"
               "疊圖平移可以用滑鼠滾輪調整；要單獨移動某一條，在逐筆設定表改「平移（這一筆）」。"
               "座標範圍：灰字 = 現在自動的範圍（整張圖），直接改成想要的數字按 Enter；有好幾張子圖時先在左邊選哪一張；"
               "用工具列放大鏡框選後按「套用」可以固定那個範圍；「自動」= 回到整張圖。每個功能、每張子圖各自記住。")
        info = tk.Label(g, text="ⓘ", bg=T.CARD, fg=T.NOTE, font=T.font(10), cursor="question_arrow")
        info.pack(side="left", padx=(8, 0))
        Tooltip(info, tip)
        for axis in ("x", "y"):
            g = bar3.group()
            if axis == "x":
                lab(g, "座標範圍", True)
                # 哪一張子圖（色圖、右邊的切線…每張各自記住）；只有一張圖時不顯示
                self._range_ax_box = ttk.Combobox(g, textvariable=self._range_ax_var, state="readonly", width=10,
                                                  font=T.font(9))
                self._range_ax_box.bind("<<ComboboxSelected>>", lambda e: self._on_range_axis())
                Tooltip(self._range_ax_box, "要調整哪一張圖的範圍（每張子圖各自記住）")
                self._range_ax_group = g
            tk.Label(g, text=axis.upper(), bg=T.CARD, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left", padx=(4, 2))
            for end in ("lo", "hi"):
                var = self.range_vars[(axis, end)]
                e = ttk.Entry(g, textvariable=var, width=7, style="Auto.TEntry")
                e.pack(side="left")
                e.bind("<Return>", lambda ev: self._set_range_from_row())
                e.bind("<KP_Enter>", lambda ev: self._set_range_from_row())
                e.bind("<Key>", lambda ev, k=(axis, end): self._range_typed(ev, k), add="+")
                Tooltip(e, "灰字 = 現在自動的範圍（看得到整張圖）；直接改成想要的數字，按 Enter 或「套用」。"
                           "用工具列的放大鏡框選後按「套用」也可以把那個範圍固定下來；「自動」= 回到整張圖")
                self.range_entries[(axis, end)] = e
                if end == "lo":
                    tk.Label(g, text="~", bg=T.CARD, fg=T.MUTED).pack(side="left")
        g = bar3.group()
        ttk.Button(g, text="套用", style="Small.TButton", command=self._set_range_from_row).pack(side="left")
        ttk.Button(g, text="自動", style="Small.TButton",
                   command=lambda: self._set_range_from_row(clear=True)).pack(side="left", padx=(4, 0))
        sb = ttk.Button(g, text="套到同類", style="Small.TButton", command=self.share_range)
        sb.pack(side="left", padx=(4, 0))
        Tooltip(sb, "把這張圖的範圍套到所有「軸名稱一樣」的圖：例如 X 軸是 B⊥ (μT) → 所有磁場色圖、切換電流、疊圖…都只看這段；"
                    "那張圖自己改過的優先；按「自動」一起取消")

    def _on_icons_resize(self, e):
        """那排小按鈕太窄（例如 1366×768、125%）→ 右邊幾個按鈕只顯示圖示，工具列就能和它們擠進同一行。"""
        row = self._icon_row
        if not self._icons_compact:                       # 完整文字時量一次整排需要多寬
            try:
                own = [g for g, _ in row.groups if not getattr(g, "_lta_inline", False)]      # 併進來的「一鍵」「多張圖」不算
                need = sum(int(g.winfo_reqwidth()) for g in own) + row.gap * (len(own) + 1)
                if need > 50:
                    self._icons_full_need = need
            except Exception:
                _swallowed()
        need = getattr(self, "_icons_full_need", None) or T.px(640)
        self._place_bars_later()
        tiny = e.width < T.px(520)                       # 很窄（1366 × 125%）：圖的設定三顆收進「畫面 ▾」，少佔一排
        if tiny != getattr(self, "_icons_tiny", False):
            self._icons_tiny = tiny
            self._apply_overflow()
        compact = e.width < need
        if compact != self._icons_compact:
            self._icons_compact = compact
            for key in self._icon_texts:
                self._apply_icon_text(key)
            self._apply_overflow()
            self._icon_row.after_idle(self._icon_row.reflow)
        self._check_row_tier_later()

    # v2.76.0（使用者 2026-12-18「按鈕介面太複雜，一般人也要一目瞭然」）：圖上方那排按鈕
    #   · 只在 1D / 2D 有用的只在那邊出現（色階、切線是 2D 的；橡皮擦是 1D 的）
    #   · 比較少用的（標籤、釘選、筆記）在「比較」「畫面」裡（ICON_IN）；窄螢幕再多收幾個
    ICON_ORDER = {"main": ("pipe", "erase", "clim", "cut", "raw", "submean", "notes", "out"),
                  "right": ("labels", "copy", "pin", "focus")}
    ICON_ONLY = {"clim": "2D", "cut": "2D"}
    MENU_TEXT = {"out": "⬆ 輸出", "cmp": "比較 ▾", "view": "畫面 ▾", "proc": "🧪 處理"}
    #  沒有自己的按鈕、放在哪一個裡面：原始、減平均 → 「處理」那一列；標籤 → 畫面；釘選、筆記 → 比較
    ICON_IN = {"raw": "proc", "submean": "proc", "labels": "view", "pin": "cmp", "notes": "cmp"}
    SIMPLE_IN = {"clim": "view", "cut": "view", "focus": "view"}       # 簡單模式再收這幾個
    OVERFLOW = {"clim": "view", "cut": "view"}                         # 窄螢幕時收進去的
    # 很窄時這兩顆自己佔掉一整行（v2.146.0）：複製圖就是「輸出」那一列的第一個（Ctrl+C 也可以），專注在「畫面」裡（F11 也可以）
    TINY_IN = {"copy": "out", "focus": "view"}

    def icon_shown(self, key):
        """圖上方那排按鈕現在有沒有直接顯示（沒有 → 在哪個選單，或這一類資料用不到）。"""
        return self.icon_where(key) == "bar"

    def icon_where(self, key):
        """按鈕在哪裡（Ctrl+K「只帶我去」、找功能用）："bar"（直接看得到）、"proc" / "cmp" / "view"（在哪一個裡面）、"1D" / "2D"（要切過去才有）。"""
        only = self.ICON_ONLY.get(key)
        if only and only != getattr(self, "category", "1D"):
            return only
        if key in self.ICON_IN:
            return self.ICON_IN[key]
        if self.ui_simple() and key in self.SIMPLE_IN:
            return self.SIMPLE_IN[key]
        if getattr(self, "_icons_compact", False) and key in self.OVERFLOW:
            return self.OVERFLOW[key]
        if self._icons_tight() and key in self.TINY_IN:
            return self.TINY_IN[key]
        return "bar"

    def _icons_tight(self):
        """「複製圖」「專注」現在要不要收進「輸出」「畫面」：很窄，或只差這兩顆就能排成一列（_row_tier_now 的第 3 級）。"""
        return self._icons_tiny or (self._row_tier >= 3 and self._icons_compact)

    def menu_btn(self, where):
        """「處理」「輸出」「比較」「畫面」那個按鈕。"""
        return {"proc": self._pipe_btn, "out": self._out_btn}.get(where) or self._group_btns.get(where)

    def _icon_anchor(self, key):
        """選單要從哪個按鈕下面跳出來：按鈕收起來了就從收它的那一個。"""
        w = self.icon_where(key)
        return self._icon_btns[key] if w == "bar" else (self.menu_btn(w) or self._out_btn)

    def _apply_overflow(self):
        btns = getattr(self, "_icon_btns", {})
        try:
            simple = self.ui_simple() or getattr(self, "_icons_tiny", False)
            rows_ = [b for b, _t in (getattr(self, "_row_btns", None) or {}).values()]
            want = [] if simple else [(b, (0, 4)) for b in rows_]                    # 簡單模式：圖的設定三顆收進「畫面」
            for grp, keys in self.ICON_ORDER.items():          # 照固定的順序（不會因為收起來又放回去而亂掉）
                pad = (4, 0) if grp == "main" else (0, 4)
                want += [(btns[k], pad) for k in keys if btns.get(k) is not None and self.icon_shown(k)]
                if grp == "main":
                    want += [(b, (4, 0)) for b in self._group_btns.values()]
            managed = rows_ + [btns[k] for keys in self.ICON_ORDER.values() for k in keys if btns.get(k) is not None] + list(self._group_btns.values())
            pack_row(managed, want)                            # 已經在位置上的不動（1D ↔ 2D 切換時那一排不要空白一下）
            row = getattr(self, "_icon_row", None)
            if row is not None:
                row.after_idle(row.reflow)
        except (tk.TclError, AttributeError):
            pass

    MENU_GROUPS = ("out", "cmp", "view")

    def _menu_items(self, key):
        """「輸出 → 放進別的地方」「比較」「畫面」裡有什麼：[(文字, 動作)]；("", None) = 分隔線。每一個不要超過十項，新功能照「要做的事」放。"""
        from . import plainbar as _PLB
        inside = lambda k: self.icon_where(k) == key                               # noqa: E731
        items = []
        if key == "out":
            items = [("🧺 加入簡報籃（Ctrl+B）", self.add_to_basket),
                     *([("🧺 每個溫度各一頁，一次放進簡報籃", self.add_each_temp)] if self._each_ready() else []),
                     ("🧺 簡報籃：排順序、輸出 PowerPoint／PDF／HTML", self.open_basket),
                     ("📄 加到論文圖板（Fig 名稱，之後一鍵全部重新匯出）", self.add_to_paper),
                     ("🌐 存成互動 HTML（對方用瀏覽器縮放、看數值）", self.save_html_dialog),
                     ("", None),
                     ("📜 複製成 Python 程式碼（貼進 Jupyter 畫出一樣的圖）", self.copy_python),
                     ("🧾 複製方法段落（功能、參數、處理、版本 → 貼進論文／紀錄）", self.copy_methods),
                     ("", None),
                     (("✓ " if self.fig_lang() == "en" else "") + "Aa 圖上的字用英文（畫面、存圖、複製都一樣）", self.toggle_fig_lang),
                     ("🗂 成果庫（存過的圖、CSV、結果檔、筆記、論文圖板）", self.open_library)]
        elif key == "cmp":
            items = [("🗂 歷史圖（每次畫的圖都記著：勾選幾筆疊在一起比較）", self.open_history),
                     ("📌 釘選目前的圖（改參數後並排比較）", self.pin_figure),
                     ("", None),
                     ("⊞ 數值表（這張圖算出來的數字：點表頭排序、點一列標出那一筆）", self.open_value_table),
                     ("📈 擬合參數對溫度、閘極（選好幾筆一起擬合 → 畫趨勢，帶誤差棒）", self.open_fit_plot),
                     ("📊 分析範本：套到很多筆 → 總表、報告", lambda: self.open_summary()),
                     ("", None),
                     (self._icon_texts.get("notes", ("📝 筆記", ""))[0].replace("📝 筆記", "📝 分析筆記"), self.open_notes),
                     ("🌡 冷凍機 log（量測時的溫度）", lambda: self.open_fridge()),
                     ("🧪 樣品總覽（製程、標籤、這個資料庫的 run）", self.open_sample_overview)]
        elif key == "view":
            items = [("✎ 標題、軸標籤、每張子圖的範圍", self.edit_labels)]
            if self.ui_simple() or getattr(self, "_icons_tiny", False):     # 簡單模式、很窄時：圖的設定三列也從這裡開
                for k_, (_b, text) in (getattr(self, "_row_btns", None) or {}).items():
                    items.append((text + "（圖的設定）", lambda k=k_: self._toggle_row(k)))
            if inside("clim"):
                items.append(("🎚 色階（直方圖 · gamma）", self.open_clim))
            if inside("cut"):
                items.append(("✂ 切線（一組切線、複製貼上、斜率）…",
                              lambda: self._cuts_ui().cut_menu(self, self.menu_btn("view"))))
            items.append(("", None))
            if self.rows_side() or not getattr(self, "_icons_tiny", False):       # 圖已經很窄時放右邊只會更擠：不列（開著的還是列出來，才關得掉）
                items.append((("✓ " if self.rows_side() else "") + "▤ 設定列放在圖的右邊（不把圖往下擠）", self.set_rows_side))
            if not (self.ui_simple() or getattr(self, "_icons_tiny", False)):     # 選單已經很長時不放（⚙ 設定 → 外觀也有）
                items.append((("✓ " if self.big_plot() else "") + "⤢ 圖放大（左欄縮成圖示、結果收成一行）", self.set_big_plot))
            if inside("focus"):
                items.append(("⛶ 專注（只看圖）", self._icon_btns["focus"].invoke))
            items += [((("✓ " if getattr(self, "_undocked", False) else "") + "⧉ 圖拖出成獨立視窗（第二個螢幕）"), self.undock_figure),
                      ("🌙 深色模式" + ("（開著：點一下回到淺色）" if T.DARK else "（存圖照樣白底）"), self.toggle_dark),
                      ((("✓ " if _PLB.is_on(self) else "") + "ⓘ 白話說明（圖的標題下面一行）"), lambda: _PLB.toggle(self))]
        return items

    def _more_items(self):
        """三個選單全部的項目（檢查功能地圖記的位置用）。"""
        return [it for k in self.MENU_GROUPS for it in self._menu_items(k)]

    def save_html(self, path=None, fig=None):
        """存成可以互動的 HTML（v2.77.0，學 arbok-inspector）：瀏覽器打開可以縮放、看數值，不用網路、不用裝軟體。回傳說明。"""
        from ..core import htmlfig as HF
        fig = fig or self.fig
        if path is None:
            path = filedialog.asksaveasfilename(title="存成互動 HTML", initialdir=self._fig_dir(),
                                                initialfile=self._default_name() + ".html", defaultextension=".html",
                                                filetypes=[("HTML", "*.html")])
            if not path:
                return None
        a = self.current.get(self.category)
        ids = [it.run_id for it in (getattr(self, "last_items", None) or [])]
        note = (f"{self.db.name if self.db else ''}　{a.title(self.probe) if a else ''}　run "
                + ", ".join(str(i) for i in ids[:12]) + ("…" if len(ids) > 12 else ""))
        with FT.swapped(fig, getattr(fig, "_lta_lang", "zh")):
            text = HF.to_html(fig, title=(a.title(self.probe) if a else ""), note=note)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return "互動 HTML：瀏覽器打開可以縮放、看數值"

    def save_html_dialog(self):
        """輸出 →「🌐 存成互動 HTML」：和存圖一樣（全部的點、量測中的線不存），只是格式是 HTML。"""
        if self.result is None:
            self.status("先畫一張圖，再存成 HTML", "warn")
            return None
        path = filedialog.asksaveasfilename(title="存成互動 HTML", initialdir=self._fig_dir(),
                                            initialfile=self._default_name() + ".html", defaultextension=".html",
                                            filetypes=[("HTML（可以互動：縮放、看數值）", "*.html")])
        return self._save_with(None, path=path) if path else None

    def open_summary(self, runs=None):
        """📊 分析範本（v2.77.0）：功能＋參數存成範本，套到很多筆 → 總表、結果對溫度、CSV、HTML 報告。"""
        from . import summary_ui
        return summary_ui.SummaryWindow(self, runs)

    def copy_python(self):
        """📜 複製成 Python 程式碼（v2.77.0）：這張圖的功能、run（GUID）、參數、資料處理、範圍 → 貼進 Jupyter 用 lta.api 畫出一樣的圖。"""
        from . import codegen_ui
        return codegen_ui.show(self)

    def _toggle_work(self, key, on=None):
        """「🧪 處理」「⬆ 輸出」那一列（workbar）。"""
        return workbar.toggle(self, key, on)

    def _press_proc(self, key):
        """打開「處理」裡的某一個（已經開著就不動）。"""
        if not PL.quick_state(getattr(self, "_pipeline", None), self.category).get(key):
            workbar.press(self, key)

    def focus_search(self):
        """Ctrl+F：到搜尋框打 run 編號、名稱。"""
        self._filter_entry.focus_set()
        self._filter_entry.icursor("end")
        self.status("打 run 編號（261, 289-290, 316）、名稱或 T=1..2，按 Enter 全部選起來疊圖；Ctrl+Enter 加到已經選的", "info")

    def _group_menu_build(self, key):
        """「輸出 → 放進別的地方」「比較」「畫面」的選單（只建、不跳出來）。"""
        m = tk.Menu(self.root, tearoff=0)
        for label, fn in self._menu_items(key):
            if not label:
                m.add_separator()
            else:
                m.add_command(label=label, command=fn)
        if key == "out":
            sample = self.current_sample()               # v2.55.0：不用回到 Yeep Hub 再按
            m.add_command(label=f"📤 把樣品 {sample} 傳給 Magic Tool" if sample else "📤 傳給 Magic Tool（檔名看不出樣品編號）",
                          command=self.send_sample_to_magictool, state="normal" if sample else "disabled")
        self._last_more_menu = m                          # 測試用
        return m

    def _popup_menu_at(self, m, widget):
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def _group_menu(self, key):
        self._popup_menu_at(self._group_menu_build(key), self.menu_btn(key))

    def _set_icon_text(self, key, full, short):
        self._icon_texts[key] = (full, short)
        self._apply_icon_text(key)

    def _apply_icon_text(self, key):
        b = getattr(self, "_icon_btns", {}).get(key)
        if b is None:
            return
        full, short = self._icon_texts[key]
        try:
            # width=0：照文字的實際寬度（ttk 按鈕預設至少 11 個字寬，只放圖示時會留一大片空白）
            b.configure(text=short if self._icons_compact else full, width=0)
        except tk.TclError:
            pass

    def _small_screen(self):
        """螢幕矮（例如 1366×768 加上 125% 縮放）→ 預設把樣式列、文字結果收起來。"""
        try:
            return self.root.winfo_screenheight() / max(T.PX, 0.5) < 850
        except (tk.TclError, TypeError, ValueError):
            return False

    def _read_style(self):
        st = {"grid": bool(self.style_vars["grid"].get()), "layout": self.style_vars["layout"].get()}
        st["size_mode"] = self.style_vars["size_mode"].get()
        for key in ("panel_w", "panel_h"):
            st[key] = self.plot_style.get(key, ST.DEFAULT_STYLE[key])
        for key in ("fig_w", "fig_h"):
            try:
                st[key] = int(max(300, min(6000, float(self.style_vars[key].get()))))
            except (TypeError, ValueError):
                st[key] = self.plot_style.get(key, ST.DEFAULT_STYLE[key])
        for key, _ in ST.FIELDS:
            try:
                st[key] = max(4, min(60, float(self.style_vars[key].get())))
            except (TypeError, ValueError):
                st[key] = self.plot_style.get(key, ST.DEFAULT_STYLE[key])
        st["lw"] = float(self.plot_style.get("lw") or 0)
        st["box_ok"] = True
        return st

    # ---------------------------------------------------------------- v2.83.0：🌙 深色模式（介面和圖區一起；存圖照樣白底）
    DARK_BASE = "夜藍"

    def toggle_dark(self, on=None):
        """深色 ↔ 原本的配色（記住原本選的）；會重建畫面（資料和選取都保留）。回傳新的 App。"""
        on = (not T.DARK) if on is None else bool(on)
        if on == bool(T.DARK):
            return self
        g = self.gui_settings
        if on:
            g["theme_base_light"] = g.get("theme_base") or ""
            from .colors import LOOK_DARK
            g["theme_base"] = LOOK_DARK if "GOLD" in T.theme_palette(g) else self.DARK_BASE     # v2.142.0：「液氦」有自己的深色版
        else:
            prev = g.pop("theme_base_light", "")
            if prev:
                g["theme_base"] = prev
            else:
                g.pop("theme_base", None)
        try:
            ST.save_settings(g)
        except Exception:
            _swallowed()
        new = self.rebuild()
        new.status("🌙 深色模式：介面和圖區都是深色；存圖、複製圖照樣白底（再按一次回到原本的配色）" if on
                   else "回到原本的淺色配色", "ok")
        return new

    # ---------------------------------------------------------------- v2.83.0：一鍵換整組圖樣式、色盲友善配色
    def apply_style_preset(self, name):
        """螢幕 / 論文 / 簡報：字的大小、資料線寬、存圖大小一起換（Ctrl+Z 以外：再選「螢幕用」回來）。回傳有沒有套。"""
        pre = ST.STYLE_PRESETS.get(name)
        if not pre:
            return False
        sty = pre["style"]
        self.plot_style["lw"] = float(sty.get("lw") or 0)
        self.plot_style["clean"] = bool(sty.get("clean"))        # v2.116.0「簡潔」：少框線、淡格線
        for key, _ in ST.FIELDS:
            if key in sty and key in self.style_vars:
                self.style_vars[key].set(f"{float(sty[key]):g}")
        ex = dict(self.gui_settings.get("export") or {})
        ex.update(pre.get("export") or {})
        self.gui_settings["export"] = ex
        self.gui_settings["style_preset"] = name
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._restyle()
        try:
            self._refresh_export_choice()
        except Exception:
            _swallowed()
        self.status(f"🎨 圖樣式：{name}（字、線寬、存圖大小 {ST.export_label(ST.export_cfg(self.gui_settings))}）", "ok")
        return True

    def set_color_cycle(self, name):
        """曲線的顏色順序：「色盲也分得出來」或預設；記住，重畫。"""
        from matplotlib import rcParams
        from cycler import cycler
        cyc = ST.CYCLES.get(name)
        if name not in ST.CYCLES:
            return False
        if cyc:
            self.gui_settings["cycle"] = list(cyc)
            T.PLOT_CYCLE = list(cyc)
        else:
            self.gui_settings.pop("cycle", None)
            T.PLOT_CYCLE = list(getattr(T, "PLOT_CYCLE_DEFAULT", T.PLOT_CYCLE))
        rcParams["axes.prop_cycle"] = cycler(color=T.PLOT_CYCLE)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        if hasattr(self, "_schedule_plot"):
            self._schedule_plot(30)
        self.status(f"🎨 曲線顏色：{name}", "ok")
        return True

    def _schedule_restyle(self):
        if self._restyle_job is not None:
            self.root.after_cancel(self._restyle_job)
        self._restyle_job = self.root.after(150, self._restyle)

    def _restyle(self):
        self._restyle_job = None
        if self._dead:
            return
        old = self.plot_style
        self.plot_style = self._read_style()
        self.gui_settings["style"] = self.plot_style
        ST.save_settings(self.gui_settings)
        if self.result is not None:
            if old.get("layout") != self.plot_style["layout"]:
                a_ = self.current.get(self.category)       # 在選單重選 = 這個功能也照選單的（它自己用 ⇅ 切過的清掉）
                by_ = dict(self.gui_settings.get("layout_by") or {})
                if a_ is not None and by_.pop(a_.store_key, None) is not None:
                    self.gui_settings["layout_by"] = by_
                    ST.save_settings(self.gui_settings)
                self._schedule_plot(delay=10)          # 排列方式改了要重新排版
                return
            if any(old.get(k) != self.plot_style.get(k) for k in ("size_mode", "fig_w", "fig_h")):
                self._plot_need = self._panel_need()
                self._layout_plot()
                self.root.after(220, self._after_resize_redraw)
                self._apply_rows_side()                       # 圖變大、變小：小視窗換到不擋圖的地方（v2.225.0）
                self._refresh_export_choice()
                ex = ST.export_cfg(self.gui_settings)
                if not self._fixed_size():                    # 圖跟著視窗變形，複製出去的不跟著（v2.224.0）
                    self.status("畫面上的圖填滿視窗；複製、存圖用「" + ST.export_label(ex) + "」" + ("，貼到投影片不會跟著視窗變扁" if ex["mode"] != "screen" else "，形狀會跟著視窗變"), "ok")
                return
            ST.apply_style(self.fig, self.plot_style)
            self._plot_need = self._panel_need()
            self._layout_plot()
            self._relayout_next()
            self.canvas.draw_idle()

    def _reset_style(self):
        for key, var in self.style_vars.items():
            var.set(ST.DEFAULT_STYLE[key] if key == "grid" else str(ST.DEFAULT_STYLE[key]))

    def _build_status(self):
        bar = tk.Frame(self.root, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        bar._lta_region = "status"
        bar.pack(fill="x", side="bottom")
        self.status_dot = tk.Label(bar, text="●", bg=T.CARD, fg=T.FAINT, font=T.font(10))
        self.status_dot.pack(side="left", padx=(10, 4), pady=3)
        self.status_var = tk.StringVar(value="")
        self._status_log = []
        sl = tk.Label(bar, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w",
                      cursor="hand2", width=1)
        sl.pack(side="left", fill="x", expand=True)
        for w in (sl, self.status_dot):
            w.bind("<Button-1>", lambda e: self._cheats().show_messages(self))
        Tooltip(sl, lambda: (self.status_var.get() + "\n\n" if self.status_var.get() else "")
                + "點一下看最近的訊息（不會漏看被蓋掉的提示）")
        one_line(sl)                                      # v2.216.0：放不下寫「…」（以前最後一個字被右邊的「快捷鍵」切掉一半）
        self.status_var.trace_add("write", lambda *a: one_line(sl, self.status_var.get()) if not self._dead else None)
        self._status_lab = sl
        from .. import __version__
        self._ver_lab = tk.Label(bar, text=f"v{__version__}", bg=T.CARD, fg=T.NOTE, font=T.font(8, "bold"))
        self._ver_lab.pack(side="right", padx=(4, 10))
        self._ver_lab.bind("<Button-1>", lambda e: self.open_perf_report())
        self.net_lab = tk.Label(bar, text="🌐 網路", bg=T.CARD, fg=T.NOTE, cursor="hand2", font=T.font(9))
        self.net_lab.pack(side="right", padx=(6, 6))                 # 常駐：已連線 / 離線 / 離線模式、幾筆待同步
        self.net_lab.bind("<Button-1>", lambda e: self.net_menu(e))
        Tooltip(self.net_lab, lambda: self._net_tip())
        self.ai_lab = tk.Label(bar, text="🤖 AI 連線：關", bg=T.CARD, fg=T.NOTE, cursor="hand2", font=T.font(9))
        self.ai_lab.pack(side="right", padx=(6, 6))
        self.ai_lab.bind("<Button-1>", lambda e: self.open_ai())
        Tooltip(self.ai_lab, lambda: "AI 連線（MCP）：讓 Claude 等 AI 看到軟體畫面、在你允許時幫你操作。點一下設定" +
                ("" if self._ai is None else f"\n目前：{self._ai_perm_label()}，AI 呼叫了 {self._ai.calls} 次"))
        self.log_btn = tk.Label(bar, text="🕘 最近改的設定", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], cursor="hand2",
                                font=T.font(9, "underline"))
        self.log_btn.pack(side="right", padx=(6, 6))
        self.sb_redo = tk.Label(bar, text="↷ 重做", bg=T.CARD, fg=T.FAINT, cursor="hand2", font=T.font(9))
        self.sb_redo.pack(side="right", padx=(2, 2))
        self.sb_redo.bind("<Button-1>", lambda e: self.redo())
        self.sb_undo = tk.Label(bar, text="↶ 復原", bg=T.CARD, fg=T.FAINT, cursor="hand2", font=T.font(9))
        self.sb_undo.pack(side="right", padx=(6, 2))
        self.sb_undo.bind("<Button-1>", lambda e: self.undo())
        self.sb_undo.bind("<Button-3>", lambda e: self.show_setting_log())     # v2.80.0：右鍵 = 復原清單
        Tooltip(self.sb_undo, lambda: (("Ctrl+Z 復原：" + self._describe(self._history[-1])) if self._history
                else "沒有可以復原的動作") + "\n右鍵：列出最近改過的設定，可以直接跳回某一步")
        Tooltip(self.sb_redo, lambda: ("Ctrl+Y 重做：" + self._describe(self._redo[-1])) if self._redo
                else "沒有可以重做的動作")
        self.log_btn.bind("<Button-1>", lambda e: self.show_setting_log())
        Tooltip(self.log_btn, "列出最近改過的設定，點「改回」或「回到這之前」就能跳回去")
        self.progress_lab = tk.Label(bar, text="", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], font=T.font(9))
        self.progress_bar = ttk.Progressbar(bar, length=160, mode="determinate")
        self.cancel_btn = tk.Label(bar, text="✕ 取消", bg=T.CARD, fg=T.ERROR,
                                   font=T.font(9, "bold"), cursor="hand2")
        self.cancel_btn.bind("<Button-1>", lambda e: self._cancel_busy())
        keys = tk.Label(bar, text="⌨ 快捷鍵（?）", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], cursor="hand2",
                        font=T.font(9, "underline"))
        keys.pack(side="right", padx=6)
        keys.bind("<Button-1>", lambda e: self._cheats().show_shortcuts(self))
        Tooltip(keys, "所有快捷鍵與滑鼠操作（Ctrl+K 找功能、S/X 標記、Shift + 拖曳選範圍、Ctrl + 拖曳量斜率…）")

    # ================================================================== 外觀效果（v2.115.0）
    def apply_fx(self, on=None):
        """⚙ 設定 →「外觀效果」開 / 關：馬上生效（按鈕回饋、漸層、動態島），不用重新開啟。"""
        from . import fx as _FX
        if on is not None:
            self.gui_settings["fx"] = bool(on)
        _FX.set_on(self.gui_settings.get("fx", True))
        from . import monoicons as _MI
        _MI.DRAWN["on"] = bool(_FX.ON and _MI.ON["on"])
        self._apply_accent()
        feats = getattr(self, "features", None)
        if feats is not None and getattr(feats, "selected", None):
            feats.select(feats.selected, notify=False)
        self._fill_rail()
        self.fit_header()
        for bar in (getattr(self, "kind_bar", None), getattr(self, "probe_bar", None)):
            if bar is not None:
                bar.paint()
        line = getattr(self, "_header_line", None)
        if isinstance(line, _FX.GradLine):
            line.paint(line.winfo_width())
        btn = getattr(self, "plot_btn", None)
        if btn is not None:
            btn.paint()
        isl = getattr(self, "island", None)
        if isl is not None:
            isl.place()
        from .widgets import repaint_shadows, repaint_corners, repaint_round
        repaint_shadows()
        repaint_corners()
        repaint_round(self.root)
        return _FX.ON

    def open_value_table(self):
        """⊞ 數值表（v2.123.0）：這張圖算出來的數字（和「⇩ CSV」同一份）列成表，可以排序、複製，點一列標出那一筆。"""
        from . import table_ui
        return table_ui.open_window(self)

    def open_channels(self):
        """🔌 指定通道（v2.130.0）：欄位名稱、單位和軟體習慣的不一樣時，自己說每一欄是什麼。"""
        return channels_ui.open_dialog(self)

    def open_fit_plot(self):
        """📈 擬合參數對溫度、閘極（v2.126.0）：選好幾筆一起擬合之後，把 ΔB、R_N、n… 對溫度 / 閘極畫成一張圖，帶 ± 誤差棒。"""
        from . import fitplot_ui
        return fitplot_ui.open_window(self)

    def _island_click(self):
        """點動態島：打開最近的訊息（狀態列的紀錄）。"""
        self._cheats().show_messages(self)

    # ================================================================== 主色
    def _apply_accent(self):
        a = T.setup_ttk(self.style, self.category)
        self.cond_bar.set_accent(self.category)
        for it in self.probe_bar.items.values():
            it["accent"] = self.category
        self.probe_bar.paint()
        self.logo_mark.configure(fg=a["main"])
        self.prm_icon.configure(fg=a["main"])
        self.plot_icon.configure(fg=a["main"])
        cur = (getattr(self, "current", None) or {}).get(self.category)
        if cur is not None:
            self._set_plot_icon(cur)
            IC.put(self.prm_icon, IC.feature(self.category, cur.name), cur.icon, size=20, color=a["main"])
        if getattr(self, "plot_btn", None) is not None:
            self.plot_btn.set_accent(self.category)
        self.text.tag_configure("head", foreground=a["text"])
        self.text.tag_configure("dend", foreground=a["text"])
        hb = getattr(self, "_holder_bar", None)
        if hb is not None and str(hb.cget("bg")) != a["soft"]:
            old = str(hb.cget("bg"))
            stack = [hb]
            while stack:                                       # 整塊換成現在分類的淡色
                w = stack.pop()
                stack += w.winfo_children()
                if w.winfo_class() in ("Frame", "Label") and str(w.cget("bg")) == old:
                    w.configure(bg=a["soft"])
            self._holder_q.configure(fg=a["text"])
            round_box(hb)
        if hasattr(self, "_icon_btns"):
            self._apply_overflow()                        # v2.76.0：色階 / 切線只在 2D、橡皮擦只在 1D

    # ================================================================== 記住每個資料庫上次的畫面
    def _schedule_view_save(self):
        if getattr(self, "_loading_view", False) or not self.db:
            return
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(1200, self._save_per_run)

    def _restore_selection(self, cat):
        saved = [str(r) for r in (self._view.get("sel") or {}).get(cat, [])]
        ids = [i for i in saved if self.tree.exists(i)]
        bucket = {str(r.run_id) for r in self._bucket_runs()} if self.db else set()
        self._held_sel = {i for i in saved if i not in ids and i in bucket}      # 上次被篩選藏起來的也記著
        self._update_count()
        if ids:
            self.tree.selection_set(ids)
            self.tree.see(ids[0])
            self._on_select()

    def _restore_view(self):
        """開啟資料庫後回到上次的分類、功能、篩選與選取的 run。"""
        v = self._view
        if not v:
            return
        self._loading_view = True
        try:
            for c, name in (v.get("current") or {}).items():
                a = next((x for x in self.analyses.get(c, []) if x.name == name), None)
                if a:
                    self.current[c] = a
            for c, text in (v.get("filters") or {}).items():
                self._filters[c] = text
            for c, k in (v.get("cond") or {}).items():
                if c in self.cond and k in ("all", *CONDITIONS):
                    self.cond[c] = k
            if v.get("probe") in ("4", "2") and any(r.probe == v["probe"] for r in self.all_runs):
                self.probe = v["probe"]
            self.cond["1D"] = "all"
            if self.cond.get("2D", "all") == "all":
                self.cond["2D"] = self._default_2d_cond()
            cat = v.get("category", self.category)
            if cat != self.category and cat in self.analyses:
                self.segment.select(0 if cat == "1D" else 1, notify=False)
                self._suspend = True
                self.category = cat
                self._apply_accent()
                self._suspend = False
            self.cond_bar.select(self.cond.get(self.category, "all"), notify=False)
            self._load_feature_list()
            if self.filter_var.get() != self._filters.get(self.category, ""):
                self.filter_var.set(self._filters.get(self.category, ""))
            else:
                self._fill_tree()
        finally:
            self._loading_view = False
        self._restore_selection(self.category)
        n = len((v.get("sel") or {}).get(self.category, []))
        if n:
            self.status(f"已回到上次的畫面：{self.current[self.category].name}，{n} 筆", "ok")

    # ================================================================== 功能與參數
    def _load_feature_list(self):
        lst = self._feature_items()
        if self.current[self.category] not in lst:
            self.current[self.category] = lst[0]
        self.features.set_items(lst, self.category, self.current[self.category].name, probe=self.probe,
                                pins=self._feat_list("feat_pins"), recent=self._feat_list("feat_recent"),
                                frequent=self.feat_frequent(lst), on_pin=self.toggle_feature_pin,
                                merge_last=(self.gui_settings.get("merge_last") or {}).get(self.category),
                                on_merge=self._remember_merge)
        self._feature_scroll.to_top()
        self._fill_rail()
        self._build_params()
        self._update_feature_compat()

    def _remember_merge(self, title, name):
        """v2.68.0：合起來的卡片（例如「IV 曲線」）記住上次選哪一種，下次打開、換頁回來點卡片就是那一種。"""
        d = dict(self.gui_settings.get("merge_last") or {})
        cur = dict(d.get(self.category) or {})
        if cur.get(title) == name:
            return
        cur[title] = name
        d[self.category] = cur
        self.gui_settings["merge_last"] = d
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    # ---------------------------------------------------------------- 功能清單：⭐ 釘選、最近用過（v2.67.0）
    FREQ_MIN = 5                  # v2.80.0：用過這麼多次才算「★ 常用」

    def feat_frequent(self, lst=None):
        """左欄最上面「★ 常用」：這台電腦用得最多的 3 個功能（用過 ≥ FREQ_MIN 次；⭐ 釘選的不重複）。"""
        if not self.gui_settings.get("feat_frequent", True):
            return []
        if os.environ.get("LTA_SELFTEST") and not getattr(self, "_freq_test", False):
            return []
        u = getattr(self, "usage", None)
        if u is None:
            return []
        lst = lst if lst is not None else self._feature_items()
        cnt = [(u.count(f"feature:{a.name}"), k, a.name) for k, a in enumerate(lst)]
        cnt = [c for c in cnt if c[0] >= self.FREQ_MIN]
        cnt.sort(key=lambda c: (-c[0], c[1]))
        return [c[2] for c in cnt[:3]]

    def _feat_list(self, key, cat=None):
        return list(((self.gui_settings.get(key) or {}).get(cat or self.category)) or [])

    def _set_feat_list(self, key, lst, cat=None):
        d = dict(self.gui_settings.get(key) or {})
        d[cat or self.category] = list(lst)
        self.gui_settings[key] = d
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    def toggle_feature_pin(self, name):
        """功能卡片右鍵「⭐ 釘選到最上面」/「取消釘選」（1D、2D 分開記）。"""
        pins = self._feat_list("feat_pins")
        if name in pins:
            pins.remove(name)
            self.status(f"取消釘選「{name}」", "info")
        else:
            pins.append(name)
            self.status(f"⭐ 已釘選「{name}」：放在功能清單最上面（右鍵可以取消）", "ok")
        self._set_feat_list("feat_pins", pins)
        self.features.refresh_quick(pins, self._feat_list("feat_recent"))

    def _remember_recent(self, name):
        rec = [n for n in self._feat_list("feat_recent") if n != name]
        rec.insert(0, name)
        rec = rec[:8]
        self._set_feat_list("feat_recent", rec)
        try:
            self.features.refresh_quick(self._feat_list("feat_pins"), rec)
        except (tk.TclError, AttributeError):
            pass

    def _next_steps(self, a, existing=()):
        """圖上方一鍵列的「下一步 → …」（lta/core/flow.py）；結果自己已經有同一個跳轉按鈕就不重複。"""
        from ..core import flow as FL
        from . import guide as G
        have = {x.name for x in self._feature_items()} | {x.name for lst in self.analyses.values() for x in lst}
        out = []
        for n in FL.next_steps(a.name, have):
            sh = FL.short(n)
            if any(sh in str(t) for t in existing):
                continue
            out.append((f"下一步 → {sh}", (lambda n=n: G.goto_feature(self, n))))
        return out

    def _on_feature(self, name):
        self.use(f"feature:{name}")
        self._close_save_win()
        self.current[self.category] = next(a for a in self.analyses[self.category] if a.name == name)
        self._view.setdefault("current", {})[self.category] = name
        self._schedule_view_save()
        self._remember_recent(name)
        self._fill_rail()
        self._build_params()
        self._schedule_plot(20)                         # 點功能是一次動作：馬上畫（以前等 0.3 秒）
        self._auto_pick_soon()

    PARAM_FILTER_MIN = 9                                  # 參數這麼多才出現「篩選參數」

    # ---------------------------------------------------------------- v2.68.0：步驟列（干涉圖案：① 描邊 → ② 檢查 → ③ 週期 → ④ 多筆比較）
    def _steps_of(self, a=None):
        a = a or self.current.get(self.category)
        return getattr(getattr(a, "func", None), "steps", None) if a is not None else None

    def _build_step_bar(self, a):
        steps = self._steps_of(a)
        try:
            self._step_bar.clear()
        except tk.TclError:
            return
        self._step_btns = []
        if not steps:
            if self._step_shown:
                self._step_bar.pack_forget()
                self._step_shown = False
            return
        g = self._step_bar.group()
        tk.Label(g, text="步驟：", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        cur = self._step_i.get(a.name)
        done = self._steps_done.setdefault(getattr(a.func, "steps_home", a.name), set())
        for i, st in enumerate(steps):
            g = self._step_bar.group()
            here = st[4] is None and cur == i
            b = ttk.Button(g, text=("✓ " if st[0] in done else "") + st[0],
                           style="Accent.TButton" if here else "Small.TButton", command=lambda i_=i: self.set_step(i_))
            b.pack(side="left")
            prog = self.step_progress(a).get(st[0], (False, ""))
            Tooltip(b, ("跳到「" + st[4].split("（")[0] + "」的這一步" if st[4] else "只留這一步的參數和一鍵按鈕")
                    + "（「全部」回到原本的樣子）\n✓ = 真的做完：" + STEP_DONE_TIP.get(st[0][:1], "做完這一步")
                    + (f"\n{prog[1]}" if prog[1] else ""))
            self._step_btns.append(b)
        g = self._step_bar.group()
        b_all = ttk.Button(g, text="全部", style="Accent.TButton" if cur is None else "Small.TButton",
                           command=lambda: self.set_step(None))
        b_all.pack(side="left")
        Tooltip(b_all, "顯示這個功能全部的參數和按鈕（原本的樣子）")
        self._step_btns.append(b_all)
        if not self._step_shown:
            self._step_bar.pack(fill="x", pady=(0, 4), before=self.param_scroll)
            self._step_shown = True

    def _mark_steps(self, a, items, marks):
        """v2.68.0：步驟列「真的做完」才打 ✓（以前點過就打）。marks 是圖回傳的：
        "① 描邊" = 這一步做完了；("② 檢查", run) = 在這一步看過這一筆，選的每一筆（只選一筆時：描過邊的每一筆）都看過才算完。"""
        if not marks or a is None:
            return
        home = getattr(a.func, "steps_home", a.name)
        done = self._steps_done.setdefault(home, set())
        seen = self._steps_seen.setdefault(home, {})
        before = set(done)
        cur = self._step_i.get(a.name)
        steps = self._steps_of(a) or []
        for m in marks:
            if isinstance(m, (tuple, list)) and len(m) == 2:
                step, rid = m
                drawn = seen.setdefault("_drawn", set())
                drawn.add(int(rid))
                idx = next((k for k, st in enumerate(steps) if st[0] == step), None)
                if idx is not None and cur == idx:              # 在「檢查」這一步看過這一筆
                    seen.setdefault(step, set()).add(int(rid))
                try:
                    sel = {int(i) for i in self.tree.selection()}
                except Exception:
                    sel = set()
                target = sel if len(sel) > 1 else drawn
                if target and target <= seen.get(step, set()):
                    done.add(step)
            elif m:
                done.add(str(m))
        if done != before:
            self._build_step_bar(a)

    def step_progress(self, a=None):
        """步驟列每一步的狀態（給 ✓ 的說明、測試用）：{步驟: (做完了嗎, 說明)}。"""
        a = a or self.current.get(self.category)
        steps = self._steps_of(a) or []
        home = getattr(a.func, "steps_home", a.name) if a is not None else ""
        done = self._steps_done.get(home, set())
        seen = self._steps_seen.get(home, {})
        out = {}
        for st in steps:
            n = st[0]
            if n in seen:
                left = sorted(seen.get("_drawn", set()) - seen[n])
                out[n] = (n in done, f"看過 {len(seen[n])} 筆" + (f"，還沒看：run {', '.join(map(str, left[:6]))}" if left else ""))
            else:
                out[n] = (n in done, "")
        return out

    def set_step(self, i):
        """切到第 i 步（None = 全部）：只留那一步的參數和一鍵按鈕、改那一步要的參數；是另一頁的步驟就跳過去。回傳現在在哪一頁。"""
        a = self.current.get(self.category)
        steps = self._steps_of(a)
        if not steps:
            return None
        if i is None:
            self._step_i[a.name] = None
            self._apply_step_filter(a, None)
            self._build_step_bar(a)
            return a.name
        name, keys, _acts, setp, jump = steps[i]
        home = getattr(a.func, "steps_home", a.name)
        if jump:
            self._pending_step = (jump, i)
            self._guide().goto_feature(self, jump)
            return jump
        self._step_i[a.name] = i
        if setp:
            cur = {k: self.current_param(k) for k in setp}
            if any(str(cur[k]) != str(v) for k, v in setp.items()):
                self.set_params(setp, f"{name}：{'、'.join(f'{k} → {v}' for k, v in setp.items())}")
        self._apply_step_filter(a, None if keys == "*" else keys)
        self._build_step_bar(a)
        if getattr(self, "_fix_list", None):
            self._show_fixes(list(self._fix_list), keep=0)
        return a.name

    def _apply_step_filter(self, a, keys):
        """步驟的參數：只留 keys（None = 全部，回到原本的樣子；和「篩選參數」一樣的做法）。"""
        if keys is None:
            self._step_keys = None
            if self.param_filter_var.get():
                self.param_filter_var.set("")
            else:
                self._pf_active = True                 # 讓 _apply_param_filter 走「清空 → 全部放回」
                self._apply_param_filter()
            return
        self._step_keys = set(keys)
        self._filtered_stores = getattr(self, "_filtered_stores", set()) | {a.store_key}
        widgets = getattr(self, "_param_widgets", None) or {}
        both = self._range_pairs()
        self._step_keys |= {q for hi, lo in both.items() if {hi, lo} & self._step_keys for q in (hi, lo)}
        for key, (lab, w) in widgets.items():
            ok = key in self._step_keys
            for x in (lab, w):
                try:
                    if x is not None:
                        x.grid() if ok else x.grid_remove()
                except tk.TclError:
                    pass
        heads = [h.get("frame") for h in (getattr(self, "_section_all", None) or [])]
        adv = getattr(self, "_adv", None) or {}
        if adv.get("hdr") is not None:
            heads.append(adv["hdr"])
        for h in heads:
            try:
                if h is not None:
                    h.grid_remove()
            except tk.TclError:
                pass
        self._pf_active = True                          # 清掉步驟時一起放回

    FIRST_HINT_N = 3                                       # 第一次打開功能時提示最常調的幾個參數

    def most_tuned(self, a=None, n=None):
        """這個功能最常調的參數 [key…]：這台電腦改過的次數多的在前；還沒改過 → 參數區上面那幾個（數字或選單，不含單位前綴）。"""
        a = a or self.current.get(self.category)
        n = n or self.FIRST_HINT_N
        if a is None:
            return []
        defs = {q.key: q for q in a.global_params}
        order = [k for k in (getattr(self, "_param_order", None) or []) if k in defs]   # 畫面上的順序（可能是舊的）
        order += [k for k in defs if k not in order]
        u = getattr(self, "usage", None)
        cnt = [(u.count(f"param:{defs[k].label}") if u is not None else 0, i, k) for i, k in enumerate(order) if k in defs]
        used = [k for c, _i, k in sorted(cnt, key=lambda t: (-t[0], t[1])) if c > 0]
        off = getattr(self, "_unused_keys", None) or ()
        used = [k for k in used if k not in off]            # 現在用不到的不推薦
        rest = [k for k in order if k in defs and k not in used and k not in off and defs[k].kind != "bool"
                and not k.endswith("pre") and k not in ("cmap", "offset", "curve_offsets", "stack_auto")]
        return (used + rest)[:n]

    def _maybe_first_hint(self, a):
        """v2.68.0：看過小導覽之後，第一次打開每個功能時，參數區上面提示一次「最常調的是哪幾個參數」（點名字帶過去；✕ 關掉）。"""
        if self._first_hint_shown is not None and (a is None or self._first_hint_shown != a.name):
            self._hide_first_hint()
        if a is None or not self.gui_settings.get("intro_seen"):
            return None
        if os.environ.get("LTA_SELFTEST") and not getattr(self, "_first_hint_test", False):
            return None
        seen = list(self.gui_settings.get("feat_hinted") or [])
        if a.name in seen:
            return None
        keys = self.most_tuned(a)
        if not keys or self._params_tight(T.px(30)):         # 視窗矮：位置留給參數（v2.187.0）；沒看到就不算提示過，視窗夠高時再提示
            return None
        self.gui_settings["feat_hinted"] = (seen + [a.name])[-300:]
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        fr = self._first_hint
        for w in fr.winfo_children():
            w.destroy()
        defs = {q.key: q for q in a.global_params}
        x = tk.Label(fr, text="✕", bg=T.SUBTLE, fg=T.MUTED, font=T.font(9), cursor="hand2")
        x.pack(side="right")                                 # 先放 ✕：參數名稱很長時也不會被擠掉
        head = tk.Label(fr, text="💡 第一次用？最常調：", bg=T.SUBTLE, fg=T.TEXT, font=T.font(9))
        head.pack(side="left")
        room = max(int(self.param_scroll.winfo_width() or 0), T.px(380)) - head.winfo_reqwidth() - x.winfo_reqwidth() - T.px(16)
        for k in keys:
            lab = tk.Label(fr, text=f"「{defs[k].label.split('（')[0][:14]}」", bg=T.SUBTLE, fg=T.ACCENTS[self.category]["text"],
                           font=T.font(9, "underline"), cursor="hand2")
            room -= lab.winfo_reqwidth()
            if room < 0 and k != keys[0]:                    # 放不下的就不列（以前最後一個被切掉一半）
                lab.destroy()
                break
            lab.pack(side="left")
            lab.bind("<Button-1>", lambda e, k_=k: self.reveal_param(k_))
        x.bind("<Button-1>", lambda e: self._hide_first_hint())
        Tooltip(x, "關掉（每個功能只提示一次）")
        try:
            fr.pack(fill="x", pady=(0, 4), before=self.param_scroll)
        except tk.TclError:
            return None
        self._first_hint_shown = a.name
        return keys

    HINT_ROOM = 150          # 參數區剩不到這麼高（100% 縮放的像素）就不放「第一次用？」

    def _params_tight(self, extra=0):
        """參數區再放一列 extra 高的，是不是就太擠了（v2.187.0；使用者 2026-12-28 同意：1366×768 時參數只剩一列高）。"""
        prm = self._mid_panes[1]
        h = int(prm.winfo_height() or 0)
        if h <= 1:                                           # 還沒排好：不擋
            return False
        used = sum(int(w.winfo_reqheight()) + T.px(4) for w in prm.winfo_children() if w.winfo_manager() and w is not self.param_scroll)
        return h - used - extra < T.px(self.HINT_ROOM)

    def _drop_first_hint(self):
        """「溫度」「看哪張」那兩列出現、位置不夠了：「第一次用？」讓開（這個功能下次位置夠時再提示一次）。"""
        name = self._first_hint_shown
        if name is None or not self._params_tight():
            return
        self._hide_first_hint()
        self.gui_settings["feat_hinted"] = [n for n in self.gui_settings.get("feat_hinted") or [] if n != name]

    def _hide_first_hint(self):
        try:
            self._first_hint.pack_forget()
        except tk.TclError:
            pass
        self._first_hint_shown = None

    def _after_params_built(self):
        """換功能：篩選清掉；參數多才顯示篩選框。"""
        self._refresh_changed()
        a_ = self.current.get(self.category)
        try:
            pairbar.refresh(self)                              # 先放「溫度」那兩列，再看還放不放得下「第一次用？」
            self._maybe_first_hint(a_)
        except Exception:
            _swallowed()
        dirty = getattr(self, "_filtered_stores", set())
        if a_ is not None and a_.store_key in dirty and self._step_i.get(a_.name) is None:
            dirty.discard(a_.store_key)                 # 上次離開時還在篩選 / 步驟（參數區是留著重用的）：先全部放回
            self._pf_active = True
            if not self.param_filter_var.get():
                self._apply_param_filter()
        try:
            self._build_step_bar(a_)
            pend = getattr(self, "_pending_step", None)
            if pend and a_ is not None and pend[0] == a_.name:
                self._pending_step = None
                self.set_step(pend[1])
            elif a_ is not None and self._step_i.get(a_.name) is not None:
                self.set_step(self._step_i[a_.name])
        except Exception:
            _swallowed()
        try:
            if self.param_filter_var.get():
                self.param_filter_var.set("")
            n = len(getattr(self, "_param_widgets", None) or {})
            self._pf_want = n >= self.PARAM_FILTER_MIN
            self._pf_open = False
            self._place_filter_row()
        except (tk.TclError, AttributeError):
            pass

    MID_TIGHT = 400                                      # 參數那一欄比這個矮（100% 大小的像素）就把不常用的收起來

    def _mid_tight(self, height):
        """v2.146.0：筆電（1536×864、125%）參數區只看得到一兩個參數，上下的固定列就佔了一半 →
        矮的時候「存圖大小」收進「⚙ 存圖設定」、「篩選參數」收成標題旁邊的 ⌕；夠高就照舊。"""
        try:
            tight = 1 < int(height) < T.px(self.MID_TIGHT)
        except (TypeError, ValueError):
            return
        if tight == self._mid_is_tight:
            return
        self._mid_is_tight = tight
        if tight:
            self._export_lab.pack_forget()
            self.export_cb.pack_forget()
        else:
            self._export_lab.pack(side="left", padx=(0, 4), before=self._export_btn)
            self.export_cb.pack(side="left", before=self._export_btn)
        self._place_filter_row()
        self._place_disp()

    def _toggle_disp(self):
        self._disp_open = not self._disp_open
        self._place_disp()

    def _place_disp(self):
        """圖例、顏色、排序（完整模式還有自動重畫、存圖設定）那一兩列：矮的時候收在標題旁邊的「圖例、顏色 ▾」（v2.213.0；參數區以前只剩一條縫）。"""
        try:
            tight = self._mid_is_tight
            show = not tight or self._disp_open
            for lab, cb in self._disp_parts:
                if show and not cb.winfo_manager():
                    lab.pack(side="left", padx=(0, 4))
                    cb.pack(side="left")
                elif not show and cb.winfo_manager():
                    lab.pack_forget()
                    cb.pack_forget()
            self._show_export_row(not self.ui_simple())
            if tight:
                self._disp_btn.configure(text=("圖例、顏色 " if self.ui_simple() else "圖例、顏色、存圖 ") + ("▴" if self._disp_open else "▾"))
                if not self._disp_btn.winfo_manager():
                    self._disp_btn.pack(side="left", padx=(T.px(6), 0))
            elif self._disp_btn.winfo_manager():
                self._disp_btn.pack_forget()
            self._title_row.master.after_idle(self._title_row.master.reflow)
        except (tk.TclError, AttributeError):
            pass

    def _toggle_filter_row(self):
        self._pf_open = not self._pf_open
        if not self._pf_open and self.param_filter_var.get():
            self.param_filter_var.set("")
        self._place_filter_row()
        if self._pf_open:
            self._pf_entry.focus_set()

    def _place_filter_row(self):
        """「篩選參數」那一列：參數多才有；矮的時候按 ⌕ 才展開（正在篩選就一直開著）。"""
        try:
            want = bool(getattr(self, "_pf_want", False))
            show = want and (not self._mid_is_tight or self._pf_open or bool(self.param_filter_var.get()))
            if show and not self._pf_frame.winfo_manager():
                self._pf_frame.pack(fill="x", pady=T.px(4), before=self.param_scroll)
            elif not show and self._pf_frame.winfo_manager():
                self._pf_frame.pack_forget()
            btn = want and self._mid_is_tight
            if btn and not self._pf_btn.winfo_manager():
                self._pf_btn.pack(side="right", padx=(0, 4), after=self.preset_btn)
            elif not btn and self._pf_btn.winfo_manager():
                self._pf_btn.pack_forget()
            self._pf_shown = show
        except (tk.TclError, AttributeError):
            pass

    def _apply_param_filter(self):
        """只留下名稱 / 說明 / 小標題對得到的參數（收在進階設定、收起來的那一區也找得到）；清空 → 回到原本的樣子。"""
        q = self.param_filter_var.get().strip()
        oc = bool(getattr(self, "_only_changed", False))
        widgets = getattr(self, "_param_widgets", None) or {}
        heads = [h.get("frame") for h in (getattr(self, "_section_all", None) or [])]
        adv = getattr(self, "_adv", None) or {}
        if adv.get("hdr") is not None:
            heads.append(adv["hdr"])
        if not q and not oc:
            if self._pf_active:
                self._pf_active = False
                for lab, w in widgets.values():
                    for x in (lab, w):
                        try:
                            if x is not None:
                                x.grid()
                        except tk.TclError:
                            pass
                for h in heads:
                    try:
                        if h is not None:
                            h.grid()
                    except tk.TclError:
                        pass
                self._apply_adv()
                self._pf_n = None
            return None
        changed = set(self.changed_keys()) if oc else None
        from .. import helptext as H
        from ..core import findhelp as FH
        a = self.current.get(self.category)
        defs = {p.key: p for p in (a.params if a else [])}
        self._pf_active = True
        if a is not None:
            self._filtered_stores = getattr(self, "_filtered_stores", set()) | {a.store_key}
        hit = set()
        for key in widgets:
            p = defs.get(key)
            label = p.label if p is not None else key
            tip = (p.tip or H.tip(a.name, key)) if p is not None else ""
            sec = getattr(p, "section", "") or ""
            ok = (FH.score(q, (label, sec, tip), synonyms=self._guide().synonyms(self), fuzzy=True) > 0) if q else True
            if ok and (changed is None or key in changed):
                hit.add(key)
        n = len(hit)
        for hi, lo in self._range_pairs().items():      # 上限、下限在同一列：找到一個就兩格一起
            if hit & {hi, lo}:
                hit |= {hi, lo}
        for key, (lab, w) in widgets.items():
            ok = key in hit
            for x in (lab, w):
                try:
                    if x is not None:
                        x.grid() if ok else x.grid_remove()
                except tk.TclError:
                    pass
        for h in heads:
            try:
                if h is not None:
                    h.grid_remove()
            except tk.TclError:
                pass
        self._pf_n = n
        self._refresh_dots()
        if q:
            self.status(f"⌕ 篩選參數「{q}」：{n} 個" + ("（換個說法試試，或清掉篩選）" if not n else ""), "info" if n else "warn")
        return n

    def _build_params(self):
        if getattr(self, "_params_hold", False):              # 正在換 1D ↔ 2D：等選好資料再一次建好（_on_category）
            return None
        t = time.perf_counter()
        a = self.current[self.category]
        self.perf.action = f"換功能：{a.name}"
        try:
            r = self._build_params_inner(a)
            self._after_params_built()
            return r
        finally:
            try:
                hit = bool(getattr(self, "_panel_hit", False))
                seen = self.__dict__.setdefault("_panel_seen", set())
                extra = {}
                if not hit:                                  # v2.104.0：這次開軟體後第一次建（看慢是不是只有第一次）
                    if not seen:
                        extra["first_any"] = True
                    if a.name not in seen:
                        extra["first"] = True
                    seen.add(a.name)
                self.perf.record("panel", analysis=a.name, s=time.perf_counter() - t, cached=hit, **extra)
            except Exception:
                _swallowed()

    def _build_params_inner(self, a):
        self._panel_hit = False
        IC.put(self.prm_icon, IC.feature(self.category, a.name), a.icon, size=20, color=T.ACCENTS[self.category]["main"])
        one_line(self.prm_title, a.title(self.probe))   # v2.85.0：一行（放不下變「…」，滑鼠移上去看完整的）
        self._range_dirty.clear() if hasattr(self, "_range_dirty") else None
        self._range_ax_idx = 0
        self._refresh_range_row(a, live=False)
        self._bind_general(a)
        self._apply_style_rows_for(a)
        extra = [] if a.multi else ["一次分析一筆（多選時用第一筆）"]
        if a.modes is not None:
            extra.append(f"支援：{a.modes_text}")
        hidden = a.name in (self.gui_settings.get("help_hidden") or [])
        from .. import helptext as _H0
        card = not hidden and bool(_H0.feature(a.name))      # v2.134.0：下面有說明卡時不再多一行同樣意思的（左邊功能清單也有寫）
        self._prm_extra = "；".join(extra)
        one_line(self.help_lab, a.help + ("　" + self._prm_extra if extra else ""))
        if hidden or card:
            self.help_lab.pack_forget()
        elif not self.help_lab.winfo_ismapped():
            self.help_lab.pack(fill="x", pady=(2, 4), before=self.param_scroll)
        store = a.store_key
        from .. import helptext as H
        inline_tips = bool(self.gui_settings.get("tips_inline", False))
        conds = self._active_conditions()
        general = self._general_hidden(a)
        # 建過的參數區留著：切回同一個功能（而且顯示條件一樣）時直接顯示，不用重建（Windows 上建下拉選單很慢）
        from ..core import registry as _RG
        key = (store, self.probe, tuple(sorted(conds or ())), inline_tips, hidden,
               bool(self.gui_settings.get("help_open", not self._small_screen())), bool(self.gui_settings.get("physics_open")), tuple(sorted(general)),
               tuple(self._pin_list("pinned_params", store)), tuple(self._pin_list("demoted_params", store)),
               tuple(self._pin_list("no_auto_params", store)), tuple(sorted(_RG.HIDDEN_PARAMS)))
        cache = self.__dict__.setdefault("_panel_cache", {})
        root = self._param_root
        for ent in cache.values():
            ent["box"].pack_forget()
        ent = cache.pop(store, None)
        if ent is not None and ent["key"] == key and ent["box"].winfo_exists() not in (0, False):
            cache[store] = ent                                   # 放到最後（最近用過）
            self._panel_hit = True
            self.param_frame = ent["box"]
            self._param_widgets, self._text_boxes = ent["widgets"], ent["text_boxes"]
            self._wrap_labels, self.item_tree, self._param_conds = ent["wrap"], ent["item_tree"], conds
            self.item_hint = ent.get("item_hint")
            self._item_cols = list(ent.get("item_cols") or [])         # v2.149.0：逐筆設定表的欄位、復原／重做按鈕也換回這一份的
            if ent.get("undo"):
                self.undo_btn, self.redo_btn = ent["undo"]
                self._update_undo_buttons()
            self._fill_entry, self._fill_key = ent.get("fill") or (None, None)
            self._adv = ent.get("adv")
            (self._section_heads, self._section_all, self._section_widgets, self._section_keys,
             self._section_store) = ent.get("sections") or ({}, [], {}, {}, store)
            self._section_help = ent.get("section_help") or {}
            self._hidden_row = ent.get("hidden_row")
            if self._adv and self._adv.get("keys"):
                self._apply_adv(a)
            self._hl_run, self._hl_orig = None, {}
            ent["box"].pack(fill="x", anchor="n")
            for (st, k), box in self._text_boxes.items():    # 藏起來時值可能被復原改過 → 對齊
                var = self.param_vars.get(st, {}).get(k)
                try:
                    if var is not None and box.get("1.0", "end-1c") != var.get():
                        box.delete("1.0", "end")
                        box.insert("1.0", var.get())
                except tk.TclError:
                    pass
            if self.item_tree is not None:
                self._refresh_item_table()
            self.param_scroll.to_top()
            self._refresh_active(a)
            return
        if ent is not None:
            try:
                ent["box"].destroy()
            except tk.TclError:
                pass
        self.param_frame = tk.Frame(root, bg=T.CARD)
        self.param_frame.pack(fill="x", anchor="n")
        self._param_widgets = {}
        row = self._help_card(a, 0)
        self._text_boxes = {}
        self._wrap_labels = []
        self._param_conds = conds
        applies = [q for q in a.global_params
                   if not (q.conditions and conds and not (set(q.conditions) & conds)) and q.key not in general]
        hidden_here = [q for q in applies if q.hideable and _RG.is_hidden(q)]   # 使用者右鍵隱藏的（例如「扣背景」）
        visible = [q for q in applies if not _RG.is_hidden(q)]
        # 自訂：📌 釘到常用的永遠在最上面；收進進階的永遠在進階設定裡
        pins = [k for k in self._pin_list("pinned_params", store) if any(q.key == k for q in visible)]
        dems = set(self._pin_list("demoted_params", store)) - set(pins)
        self._auto_pins = self._auto_basic(visible, pins, dems)      # v2.68.0：照用了幾次，常用的自動放上面
        pins = pins + self._auto_pins
        pinned = [q for k in pins for q in visible if q.key == k]
        normal = _RG.by_section([q for q in visible if q.key not in pins and q.key not in dems])   # 同一類放一起
        demoted = _RG.by_section([q for q in visible if q.key in dems])
        visible = pinned + normal + demoted
        sec_count = {}
        for q in visible:
            if q.section and q.key not in pins:
                sec_count[q.section] = sec_count.get(q.section, 0) + 1
        prev_sec = None
        self._section_heads, self._section_all, self._section_widgets, self._section_keys = {}, [], {}, {}
        self._section_help = {}
        self._section_store = store
        self._param_order = [q.key for q in visible]           # 測試用：畫面上的順序
        if len(visible) > self.ADV_BASIC + 2 or demoted:
            n_basic = min(len(pinned) + max(0, self.ADV_BASIC - len(pinned)), len(pinned) + len(normal))
            try:                                             # 用不到的不算在「常用」的名額裡（v2.136.0）
                now = self._params(per_item=False)
                while n_basic < len(pinned) + len(normal) and sum(q.is_active(now) for q in visible[:n_basic]) < self.ADV_BASIC:
                    n_basic += 1
            except Exception:
                _swallowed()
        else:
            n_basic = len(visible)
        while (0 < n_basic < len(visible) and visible[n_basic].section and visible[n_basic].key not in dems
               and visible[n_basic].section == visible[n_basic - 1].section and visible[n_basic - 1].key not in pins):
            n_basic += 1                                     # 同一類不要被「進階設定」切成兩半
        from . import paramrow as PR
        from . import textdress as TXD
        two = PR.pairs(visible)                              # v2.180.0：上限、下限排在同一列
        upper = {q.key for q in two.values()}
        if 0 < n_basic < len(visible) and visible[n_basic].key in upper:
            n_basic += 1
        self.param_frame._lta_pairs = {q.key: k for k, q in two.items()}      # 上限 → 下限（篩選、步驟、「●」兩格一起）
        if n_basic >= len(visible) - 1 and not demoted:
            n_basic = len(visible)
        adv_keys = [q.key for q in visible[n_basic:]]
        adv_widgets = []
        for k_vis, prm in enumerate(visible):
            if k_vis == n_basic and adv_keys:                # 參數多的功能：常用的放上面，其他收進「進階設定」
                hdr = tk.Label(self.param_frame, text="", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                               cursor="hand2", font=T.font(9, "bold"), anchor="w")
                hdr.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 2))
                hdr.bind("<Button-1>", lambda e, st=store: self._toggle_adv(st))
                Tooltip(hdr, "比較少用的參數；點一下展開 / 收起（依功能記住）。改過的參數會在這裡顯示數量。"
                             "在任何參數上按右鍵：📌 釘到常用（永遠在最上面）、收進進階設定，"
                             "或 🙈 隱藏用不到的選項（扣背景、二極體 ΔIc、Fraunhofer 擬合…）")
                row += 1
                before = None
                prev_sec = None                              # 進階設定裡同一類接著的：小標題再寫一次（續）
            if k_vis >= n_basic and adv_keys:
                try:
                    before = set(self.param_frame.winfo_children())
                except Exception:
                    before = None
            sec = prm.section if (prm.key not in pins and sec_count.get(prm.section, 0) >= 2) else ""
            if sec and sec != prev_sec:                      # 同一類的參數上面一行小標題（只有一個的不用）；點整列收起 / 展開
                again = sec in self._section_heads
                sh = tk.Frame(self.param_frame, bg=T.CARD, cursor="hand2")
                sh.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 0))
                t_lab = tk.Label(sh, text="", bg=T.CARD, fg=T.MUTED, font=T.font(8, "bold"), anchor="w", cursor="hand2")
                t_lab.pack(side="left")
                s_lab = tk.Label(sh, text="", bg=T.CARD, fg=T.NOTE, font=T.font(8), anchor="w", cursor="hand2")
                s_lab.pack(side="left", padx=(8, 0), fill="x", expand=True)
                for w_ in (sh, t_lab, s_lab):
                    w_.bind("<Button-1>", lambda e, st=store, sc=sec: self._toggle_section(st, sc))
                Tooltip(t_lab, "點一下收起 / 展開這一區（依功能記住）")
                hw = H.SECTION_HELP.get(sec)
                if hw:                                     # ❔ 這一區怎麼用（使用者 2026-12-16：多一點說明）
                    q_lab = tk.Label(sh, text="❔", bg=T.CARD, fg=T.ACCENTS[self.category]["text"], font=T.font(9),
                                     cursor="hand2")
                    q_lab.pack(side="right", padx=(4, 2))
                    q_lab.bind("<Button-1>", lambda e, n=hw: (self.show_howto(n), "break")[1])
                    Tooltip(q_lab, f"怎麼做：{hw}（一步一步的說明）")
                    self._section_help[sec] = q_lab
                self._section_heads.setdefault(sec, sh)
                self._section_all.append(dict(sec=sec, frame=sh, title=t_lab, status=s_lab, again=again))
                row += 1
            prev_sec = sec
            if sec:
                try:
                    kids0 = set(self.param_frame.winfo_children())
                except Exception:
                    kids0 = None
            if prm.key in upper:                             # 和下限那一列一起排好了
                if sec:
                    self._section_keys.setdefault(sec, []).append(prm.key)
                continue
            var = self._param_var(store, prm)
            tip_text = (prm.tip or H.tip(a.name, prm.key) or "") + physics_of(prm.key)
            name, empty = PR.blank(prm.label) if prm.kind == "text" and prm.lines <= 1 else (prm.label, "")      # v2.213.0：「空白 = 自動」寫在輸入框裡
            if prm.hideable and "隱藏這個選項" not in (tip_text or ""):
                tip_text = (tip_text + "\n" if tip_text else "") + "（用不到：右鍵 →「隱藏這個選項」，所有分析頁一起隱藏）"
            mark = "" if (inline_tips or not tip_text) else "  ⓘ"
            if prm.key in self._auto_pins:              # v2.68.0：自動放上面的標「★」（不是自己釘的 📌）
                mark = "  ★" + mark
                tip_text = ("★ 你常用（改過 " + str(self.usage.count(f"param:{prm.label}")) + " 次），所以放上面；"
                            "右鍵 →「不要自動放上面」\n" + (tip_text or ""))
            elif prm.key in pins:
                mark = "  📌" + mark
            if empty:
                tip_text = (tip_text + "\n" if tip_text else "") + f"空白 = {empty}"

            def hint(w_, v_, text=empty):
                """輸入框空著的時候，裡面淡淡寫「自動」「不扣」…。"""
                if text:
                    b_ = TXD.Blank(w_, v_, text)
                    if tip_text and not inline_tips:
                        Tooltip(b_.lab, tip_text)
            if prm.kind == "bool":
                w = WrapCheck(self.param_frame, text=prm.label + mark, variable=var, wraplength=T.px(420))
                w.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)
                self._wrap_labels.append(w)                  # 欄位變寬變窄時重新分行（rewrap_params）
                self._param_widgets[prm.key] = (None, w)
                if tip_text and not inline_tips:
                    Tooltip(w, tip_text)
            elif prm.kind == "text" and prm.lines > 1:
                lab = tk.Label(self.param_frame, text=prm.label + mark, bg=T.CARD, fg=T.MUTED, font=T.font(9),
                               anchor="w")
                lab.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 1))
                self._param_widgets[prm.key] = (lab, None)
                if tip_text and not inline_tips:
                    Tooltip(lab, tip_text)
                row += 1
                box = tk.Text(self.param_frame, height=prm.lines, width=48, wrap="none", undo=True,
                              font=("Consolas", 9), relief="flat", bd=0, highlightthickness=1, highlightbackground=T.BORDER)
                box.insert("1.0", var.get())
                box.bind("<KeyRelease>", lambda e, b=box, v=var: self._text_to_var(b, v))
                box.bind("<FocusOut>", lambda e, b=box, v=var: self._text_to_var(b, v))
                box.grid(row=row, column=0, columnspan=2, sticky="ew", padx=(0, 4), pady=(0, 3))
                self._text_boxes[(store, prm.key)] = box
            elif prm.key in two or PR.short(prm):            # v2.180.0：名稱在左、只填數字的短輸入框靠右；上下限一列兩格
                top_ = two.get(prm.key)
                vs = [var] + ([self._param_var(store, top_)] if top_ else [])
                ws = [ttk.Entry(self.param_frame, textvariable=v_, width=7 if top_ else PR.room(empty)) for v_ in vs]
                for w_, v_ in zip(ws, vs):
                    hint(w_, v_, "不限" if top_ and empty == "全部" else empty)
                right = T.px(4)
                if top_:
                    til = tk.Label(self.param_frame, text="～", bg=T.CARD, fg=T.MUTED, font=T.font(9), padx=0, bd=0)
                    til._lta_plain = True
                    ws[1].grid(row=row, column=1, sticky="e", padx=(0, right), pady=3)
                    right += ws[1].winfo_reqwidth() + T.px(3)
                    til.grid(row=row, column=1, sticky="e", padx=(0, right), pady=3)
                    right += til.winfo_reqwidth() + T.px(3)
                ws[0].grid(row=row, column=1, sticky="e", padx=(0, right), pady=3)
                right += ws[0].winfo_reqwidth()
                lab = tk.Label(self.param_frame, text=T.cjk_wrap((PR.title(name) if top_ else name) + mark), bg=T.CARD, fg=T.MUTED, font=T.font(9),
                               anchor="w", justify="left")
                lab._lta_less = right
                lab.configure(wraplength=max(self._param_root.winfo_width() - T.px(12) - right, T.px(120)) if self._param_root.winfo_width() > 50 else T.px(270))
                lab.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)
                self._wrap_labels.append(lab)
                self._param_widgets[prm.key] = (lab, ws[0])
                for q_, v_, w_ in zip((prm, top_), (var, self._param_var(store, top_) if top_ else None), ws):
                    if q_.kind in ("int", "float"):
                        w_.bind("<KeyRelease>", lambda e, q=q_, v=v_: self._num_hint(q, v), add="+")
                if top_:
                    self._param_widgets[top_.key] = (til, ws[1])
                if tip_text and not inline_tips:
                    for w_ in (lab, *ws):
                        Tooltip(w_, tip_text)
            else:
                # 名稱長的參數：名稱一行、輸入框在下一行整排（窄的時候不會擠成三四行的直條）
                stacked = len(name) > 16
                lab = tk.Label(self.param_frame, text=T.cjk_wrap(name + mark), bg=T.CARD, fg=T.MUTED,
                               font=T.font(9), anchor="w", justify="left",
                               wraplength=T.px(400) if stacked else T.px(190))
                lab.grid(row=row, column=0, columnspan=2 if stacked else 1, sticky="w", pady=(5, 0) if stacked else 3)
                self._wrap_labels.append(lab) if stacked else None
                if stacked:
                    row += 1
                if prm.kind == "choice":
                    w = ttk.Combobox(self.param_frame, textvariable=var, values=prm.choices,
                                     state="readonly", width=22)
                else:
                    w = ttk.Entry(self.param_frame, textvariable=var, width=24)
                    hint(w, var)
                    if prm.kind in ("int", "float"):             # v2.80.0：1n、1 nA 打完在狀態列說換算後的值
                        w.bind("<KeyRelease>", lambda e, q=prm, v=var: self._num_hint(q, v), add="+")
                w.grid(row=row, column=0 if stacked else 1, columnspan=2 if stacked else 1, sticky="ew",
                       padx=(0 if stacked else 8, 4), pady=(1, 4) if stacked else 3)
                self._param_widgets[prm.key] = (lab, w)
                if tip_text and not inline_tips:
                    Tooltip(lab, tip_text)
                    Tooltip(w, tip_text)
            row += 1
            if tip_text and inline_tips:
                tk.Label(self.param_frame, text="↳ " + tip_text, bg=T.CARD, fg=T.NOTE, font=T.font(8),
                         wraplength=T.px(400), justify="left", anchor="w").grid(row=row, column=0, columnspan=2,
                                                                          sticky="w", pady=(0, 3))
                row += 1
            if k_vis >= n_basic and adv_keys and before is not None:
                try:
                    adv_widgets += [w for w in self.param_frame.winfo_children() if w not in before]
                except Exception:
                    _swallowed()
            if sec and kids0 is not None:                    # 這一區的參數（小標題收起時藏起來）
                try:
                    self._section_widgets.setdefault(sec, []).extend(
                        w for w in self.param_frame.winfo_children() if w not in kids0)
                except Exception:
                    _swallowed()
                self._section_keys.setdefault(sec, []).append(prm.key)
        for k_, (lab_, w_) in self._param_widgets.items():   # 右鍵：📌 釘到常用 / 收進進階設定
            for wid in (lab_, w_):
                if wid is not None:
                    try:
                        wid.bind("<Button-3>", lambda e, key_=k_, st=store: self._param_menu(e, st, key_), add="+")
                    except (tk.TclError, AttributeError):
                        pass
        self._adv = dict(store=store, keys=adv_keys, widgets=adv_widgets, hdr=hdr if adv_keys else None)
        if adv_keys:
            self._apply_adv(a)
        else:
            self._apply_sections()
        self._hidden_row = None
        if hidden_here:                                          # 最下面一行：隱藏了哪些選項、點一下恢復
            names = "、".join(self._hide_name(q.key, q.label) for q in hidden_here)
            hl = tk.Label(self.param_frame, text=f"🙈 已隱藏：{names} · 點這裡恢復", bg=T.CARD, fg=T.NOTE,
                          font=T.font(8), cursor="hand2", anchor="w", justify="left", wraplength=T.px(380))
            hl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 2))
            hl.bind("<Button-1>", lambda e, ks=[q.key for q in hidden_here]: self.hide_params(ks, False))
            Tooltip(hl, "這些選項是在右鍵選單「隱藏這個選項」藏起來的：所有分析頁一起隱藏、計算時當作沒勾。"
                        "點一下恢復顯示（勾選狀態回到隱藏前）")
            self._hidden_row = hl
            row += 1
        if not a.params:
            tk.Label(self.param_frame, text="這個功能沒有參數", bg=T.CARD, fg=T.NOTE,
                     font=T.font(9)).grid(row=0, column=0, sticky="w")
        self.item_tree = None
        self._fill_entry = self._fill_key = None
        self._hl_run = None
        self._hl_orig = {}
        if a.per_item_params:
            self._build_item_table(a, row)
        self.param_frame.columnconfigure(1, weight=1)
        cache[store] = dict(key=key, box=self.param_frame, widgets=self._param_widgets, text_boxes=self._text_boxes,
                            adv=self._adv, hidden_row=self._hidden_row, sections=(self._section_heads, self._section_all,
                                                                               self._section_widgets, self._section_keys,
                                                                               self._section_store),
                            section_help=self._section_help,
                            wrap=self._wrap_labels, item_tree=self.item_tree,
                            item_hint=getattr(self, "item_hint", None) if self.item_tree is not None else None,
                            item_cols=list(getattr(self, "_item_cols", None) or []) if self.item_tree is not None else [],
                            undo=(getattr(self, "undo_btn", None), getattr(self, "redo_btn", None)) if self.item_tree is not None else None,
                            fill=(self._fill_entry, self._fill_key))
        while len(cache) > 14:                                   # 最多留 14 個功能的參數區
            old = next(iter(cache))
            try:
                cache.pop(old)["box"].destroy()
            except tk.TclError:
                pass
        self.param_scroll.to_top()
        self._refresh_active(a)

    ADV_BASIC = 6        # 參數多的功能：上面先顯示幾個常用的

    AUTO_BASIC_MIN = 3              # 一個參數改過這麼多次才算常用
    AUTO_BASIC_N = 4                # 最多自動放上面幾個（加上自己 📌 釘的）

    def _auto_basic(self, visible, pins, dems):
        """參數區：這台電腦用得多的參數（改過 ≥ AUTO_BASIC_MIN 次）自動排到最上面（和 📌 釘選一樣，不分小標題）；
        自己 📌 釘的、收進進階的照舊。參數多（會有「進階設定」）的功能才做；設定裡可以關掉（auto_basic）。"""
        if not self.gui_settings.get("auto_basic", True) or len(visible) <= self.ADV_BASIC + 2:
            return []
        if os.environ.get("LTA_SELFTEST") and not getattr(self, "_auto_basic_test", False):
            return []                                   # 自我測試：參數順序要固定（測試自己打開時才做）
        u = getattr(self, "usage", None)
        if u is None:
            return []
        room = max(0, self.AUTO_BASIC_N - len(pins))
        never = set(self._pin_list("no_auto_params", self._section_store_for(visible)))
        cand = [(u.count(f"param:{q.label}"), k, q.key) for k, q in enumerate(visible)
                if q.key not in pins and q.key not in dems and q.key not in never]
        cand = [c for c in cand if c[0] >= self.AUTO_BASIC_MIN]
        cand.sort(key=lambda c: (-c[0], c[1]))
        return [c[2] for c in cand[:room]]

    def _section_store_for(self, visible):
        a = self.current.get(self.category)
        return a.store_key if a is not None else ""

    def set_no_auto(self, store, key, on=True):
        """右鍵「不要自動放上面」（v2.68.0）：這個參數不照使用次數排到最上面（on=False 取消）。"""
        d = {k: list(v) for k, v in (self.gui_settings.get("no_auto_params") or {}).items()}
        lst = d.setdefault(store, [])
        if on and key not in lst:
            lst.append(key)
        elif not on and key in lst:
            lst.remove(key)
        self.gui_settings["no_auto_params"] = {k: v for k, v in d.items() if v}
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._build_params()

    def changed_params(self, a=None):
        """目前功能和預設不一樣的參數 [(名稱, 現在的值)]（參數區標題旁「● 改過 N 項」）。"""
        a = a or self.current.get(self.category)
        if a is None:
            return []
        saved = self.saved_params.get(a.store_key, {})
        out = []
        for q in a.global_params:
            if q.key in saved:
                d = q.default if q.kind == "bool" else str(q.default)
                if str(saved[q.key]) != str(d):
                    out.append((q.label, saved[q.key]))
        return out

    def changed_keys(self, a=None):
        """目前功能和預設不一樣的參數 key（v2.80.0：參數旁邊的 ●、只看改過的、小標題的「改過 N」）。"""
        a = a or self.current.get(self.category)
        if a is None:
            return []
        saved = self.saved_params.get(a.store_key, {})
        out = []
        for q in a.global_params:
            if q.key in saved:
                d = q.default if q.kind == "bool" else str(q.default)
                if str(saved[q.key]) != str(d):
                    out.append(q.key)
        return out

    def _refresh_changed(self):
        lab = getattr(self, "prm_changed", None)
        if lab is None:
            return
        n = len(self.changed_params())
        oc = bool(getattr(self, "_only_changed", False))
        try:
            lab.configure(text=(f"● 改過 {n} 項" if n else "") + ("（只看改過的 ✓）" if oc else ""))
        except tk.TclError:
            pass
        self._refresh_dots()
        if oc:
            self._apply_param_filter()

    def _range_pairs(self):
        """這個功能排在同一列的 {上限: 下限}（建參數區時記在那個框上）。"""
        return getattr(getattr(self, "param_frame", None), "_lta_pairs", None) or {}

    def _refresh_dots(self):
        """v2.80.0：改過的參數最右邊一個「●」，點一下這一個回到預設（Ctrl+Z 復原）。"""
        frame = getattr(self, "param_frame", None)
        widgets = getattr(self, "_param_widgets", None) or {}
        if frame is None:
            return
        dots = frame.__dict__.setdefault("_lta_dots", {})
        changed, both = set(self.changed_keys()), self._range_pairs()
        changed = {both.get(k, k) for k in changed if both.get(k, k) in widgets} if both else changed      # 上下限同一列：一個「●」管兩格
        for key, (lab, w) in widgets.items():
            d = dots.get(key)
            tgt = w if w is not None else lab
            row = None
            if key in changed and tgt is not None:
                try:
                    info = tgt.grid_info()
                    row = info.get("row") if info else None
                except (tk.TclError, AttributeError):
                    row = None
            if row is None:
                if d is not None:
                    try:
                        d.grid_remove()
                    except tk.TclError:
                        pass
                continue
            if d is None:
                try:
                    d = tk.Label(frame, text="●", bg=T.CARD, fg=T.WARNING, font=T.font(8), cursor="hand2")
                except tk.TclError:
                    continue
                d.bind("<Button-1>", lambda e, k=key: self.reset_param(k))
                Tooltip(d, "這一項改過了（和預設不一樣）；點一下只把這一項改回預設（Ctrl+Z 復原）")
                dots[key] = d
            try:
                d.grid(row=row, column=2, sticky="e", padx=(0, 2))
            except tk.TclError:
                pass

    def _num_hint(self, prm, var):
        """v2.80.0：數字欄打 1n、1 nA、2.5k 時，狀態列說換算後的值（看不懂也說）。"""
        from ..core import numparse as NP
        try:
            txt = NP.explain(var.get(), prm.label)
        except Exception:
            return
        if txt and txt != getattr(self, "_last_num_hint", None):
            self.status(f"「{self._re_short.sub('', prm.label).strip()}」{txt}", "warn" if txt.startswith("⚠") else "info")
        self._last_num_hint = txt

    def reset_param(self, key, a=None):
        """只把一個參數改回預設（v2.80.0：參數旁邊的 ●）。回傳有沒有改。"""
        a = a or self.current.get(self.category)
        q = next((q for q in (a.global_params if a else []) if q.key == key), None)
        if q is None or q.per_item:
            return False
        v = bool(q.default) if q.kind == "bool" else ("" if q.default is None else str(q.default))
        more = {hi: "" if p_.default is None else str(p_.default) for hi, lo in self._range_pairs().items() if lo == key for p_ in a.global_params if p_.key == hi}
        self.set_params({key: v, **more}, f"「{self._re_short.sub('', q.label).strip()}」改回預設（Ctrl+Z 復原）")
        return True

    def set_only_changed(self, on=None):
        """v2.80.0：參數區只顯示改過的參數（再點一下回到全部）。"""
        on = (not getattr(self, "_only_changed", False)) if on is None else bool(on)
        self._only_changed = on
        self._apply_param_filter()
        self._refresh_changed()
        return on

    def _show_changed(self):
        ch = self.changed_params()
        if not ch and not getattr(self, "_only_changed", False):
            self.status("這個功能的參數都是預設值", "info")
            return
        on = self.set_only_changed()
        if on:
            self.status("只看改過的參數：" + "、".join(f"{k} = {v}" for k, v in ch[:8]) + ("…" if len(ch) > 8 else "")
                        + "（再點一下回到全部；● 點一下那一項改回預設）", "info")
        else:
            self.status("顯示全部參數", "info")

    # ---------------------------------------------------------------- v2.68.0：設定組合（命名的一組參數）
    def presets(self, a=None):
        a = a or self.current.get(self.category)
        return dict(((self.gui_settings.get("presets") or {}).get(a.store_key) or {})) if a else {}

    def save_preset(self, name, a=None):
        """目前和預設不一樣的參數存成一個組合（同名蓋掉）。回傳存了幾個參數。"""
        a = a or self.current.get(self.category)
        name = str(name or "").strip()
        if a is None or not name:
            return 0
        saved = self.saved_params.get(a.store_key, {})
        vals = {q.key: saved[q.key] for q in a.global_params if q.key in saved}
        allp = dict(self.gui_settings.get("presets") or {})
        mine = dict(allp.get(a.store_key) or {})
        mine[name] = vals
        allp[a.store_key] = mine
        self.gui_settings["presets"] = allp
        self._preset_used[a.store_key] = name
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self.status(f"☰ 存成組合「{name}」（{len(vals)} 個和預設不一樣的參數）", "ok")
        return len(vals)

    def apply_preset(self, name, a=None):
        """套用組合：組合裡的參數照組合，其他回到預設（一次算一步，Ctrl+Z 復原）。"""
        a = a or self.current.get(self.category)
        vals = self.presets(a).get(name)
        if a is None or vals is None:
            return False
        out = {}
        for q in a.global_params:
            if q.per_item:
                continue
            v = vals.get(q.key, q.default)
            out[q.key] = bool(v) if q.kind == "bool" else ("" if v is None else str(v))
        self.set_params(out, f"☰ 套用組合「{name}」（Ctrl+Z 復原）")
        self._preset_used[a.store_key] = name
        return True

    PRESET_FORMAT = "lta-presets"

    def preset_info(self, a=None):
        """結果檔用（v2.68.0）：這個功能最後套用的組合、套用之後又改過哪些參數；沒用組合 → None。"""
        a = a or self.current.get(self.category)
        name = self._preset_used.get(a.store_key) if a else None
        vals = self.presets(a).get(name) if name else None
        if vals is None:
            return None
        saved = self.saved_params.get(a.store_key, {})
        changed = []
        for q in a.global_params:                       # 和存組合的方法一樣比：存著的值（沒存 = 預設）
            d = q.default if q.kind == "bool" else str(q.default)
            now = saved.get(q.key, d)
            want = vals.get(q.key, d)
            if str(now) != str(want):
                changed.append(q.key)
        return {"name": name, "changed": changed}

    def export_presets(self, path=None, a=None):
        """「☰ 組合」→ 匯出成小檔（.json），給別台電腦、同學用。回傳路徑。"""
        a = a or self.current.get(self.category)
        ps = self.presets(a)
        if a is None or not ps:
            self.status("這個功能還沒有組合（「☰ 組合」→「＋ 把目前的設定存成組合」）", "info")
            return None
        if path is None:
            from ..core.common import safe_name
            path = filedialog.asksaveasfilename(title="匯出設定組合", initialdir=self._out_dir(),
                                                initialfile=f"組合_{safe_name(a.name)[:40]}.json",
                                                defaultextension=".json", filetypes=[("設定組合", "*.json")])
            if not path:
                return None
        from .. import __version__
        data = {"format": self.PRESET_FORMAT, "version": 1, "app_version": __version__,
                "feature": a.name, "store": a.store_key, "presets": ps}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        self.status(f"已匯出 {len(ps)} 個組合 → {os.path.basename(path)}", "ok")
        return path

    def import_presets(self, path=None, a=None):
        """讀回 export_presets 的檔：只收這個功能認得的參數；同名而且內容不一樣 → 名字後面加「（匯入）」。回傳收了幾個組合。"""
        a = a or self.current.get(self.category)
        if a is None:
            return 0
        if path is None:
            path = filedialog.askopenfilename(title="匯入設定組合", initialdir=self._out_dir(),
                                              filetypes=[("設定組合", "*.json"), ("全部", "*.*")])
            if not path:
                return 0
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            self.status(f"讀不到組合檔：{e}", "error")
            return 0
        if not isinstance(data, dict) or data.get("format") != self.PRESET_FORMAT or not isinstance(data.get("presets"), dict):
            self.status("這不是設定組合的檔（「☰ 組合」→「⇩ 匯出」存的才讀得到）", "error")
            return 0
        if data.get("store") not in (a.store_key, a.name) and data.get("feature") != a.name:
            self.status(f"這個檔是「{data.get('feature')}」的組合，先切到那個功能再匯入", "error")
            return 0
        from ..core.registry import migrate_params
        keys = {q.key for q in a.global_params}
        allp = dict(self.gui_settings.get("presets") or {})
        mine = dict(allp.get(a.store_key) or {})
        n = 0
        for name, vals in data["presets"].items():
            if not isinstance(vals, dict):
                continue
            vals = {k: v for k, v in migrate_params(dict(vals), [a]).items() if k in keys}
            nm = str(name).strip() or "匯入的組合"
            if nm in mine and mine[nm] != vals:
                nm += "（匯入）"
            mine[nm] = vals
            n += 1
        allp[a.store_key] = mine
        self.gui_settings["presets"] = allp
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self.status(f"匯入 {n} 個組合（「☰ 組合」裡選一個套用）", "ok" if n else "info")
        return n

    def delete_preset(self, name, a=None):
        a = a or self.current.get(self.category)
        allp = dict(self.gui_settings.get("presets") or {})
        mine = dict(allp.get(a.store_key) or {}) if a else {}
        if name not in mine:
            return False
        mine.pop(name)
        allp[a.store_key] = mine
        self.gui_settings["presets"] = allp
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self.status(f"刪掉組合「{name}」", "info")
        return True

    def _ask_preset_name(self):
        ex = list(self.presets())
        return self.ask_fields("存成設定組合", [("name", "組合的名字", "", None, "例如：小訊號 Ic、論文 Fig. 2")],
                               lambda v: self.save_preset(v.get("name", "")),
                               note="把這個功能目前和預設不一樣的參數存成一個組合，之後在「☰ 組合」一鍵套用。"
                                    + (f"已經有：{'、'.join(ex)}（同名會蓋掉）" if ex else ""))

    def _preset_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        ps = self.presets()
        for name in ps:
            m.add_command(label=f"☰ {name}（{len(ps[name])} 個參數）", command=lambda n=name: self.apply_preset(n))
        if ps:
            m.add_separator()
        m.add_command(label="＋ 把目前的設定存成組合…", command=self._ask_preset_name)
        if ps:
            sub = tk.Menu(m, tearoff=0)
            for name in ps:
                sub.add_command(label=name, command=lambda n=name: self.delete_preset(n))
            m.add_cascade(label="✕ 刪掉組合", menu=sub)
        m.add_separator()
        m.add_command(label="⇩ 匯出組合成小檔（給別台電腦 / 同學）…", command=self.export_presets,
                      state="normal" if ps else "disabled")
        m.add_command(label="⇧ 從檔案匯入組合…", command=self.import_presets)
        return m

    def _preset_popup(self, widget):
        m = self._preset_menu()
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def _pin_list(self, kind, store):
        return list((self.gui_settings.get(kind) or {}).get(store) or [])

    def _set_pin(self, store, key, where):
        """where："pin" 釘到常用、"demote" 收進進階、None 回到原本的位置。"""
        pins = {k: list(v) for k, v in (self.gui_settings.get("pinned_params") or {}).items()}
        dems = {k: list(v) for k, v in (self.gui_settings.get("demoted_params") or {}).items()}
        for d in (pins, dems):
            if key in d.get(store, []):
                d[store].remove(key)
        if where == "pin":
            pins.setdefault(store, []).append(key)
        elif where == "demote":
            dems.setdefault(store, []).append(key)
        self.gui_settings["pinned_params"] = {k: v for k, v in pins.items() if v}
        self.gui_settings["demoted_params"] = {k: v for k, v in dems.items() if v}
        ST.save_settings(self.gui_settings)
        self._build_params()

    def _reset_pins(self, store):
        for kind in ("pinned_params", "demoted_params"):
            d = dict(self.gui_settings.get(kind) or {})
            d.pop(store, None)
            self.gui_settings[kind] = d
        ST.save_settings(self.gui_settings)
        self._build_params()

    def _param_menu(self, event, store, key):
        a = self.current.get(self.category)
        q = next((x for x in (a.params if a else []) if x.key == key), None)
        name = (q.label if q else key)[:24]
        pinned = key in self._pin_list("pinned_params", store)
        demoted = key in self._pin_list("demoted_params", store)
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=f"「{name}」", state="disabled")
        m.add_separator()
        if pinned:
            m.add_command(label="取消 📌（回到原本的位置）", command=lambda: self._set_pin(store, key, None))
        else:
            m.add_command(label="📌 釘到常用（永遠放在最上面）", command=lambda: self._set_pin(store, key, "pin"))
        if key in (getattr(self, "_auto_pins", None) or []):
            m.add_command(label="★ 不要自動放上面（照原本的位置）", command=lambda: self.set_no_auto(store, key, True))
        elif key in self._pin_list("no_auto_params", store):
            m.add_command(label="★ 可以自動放上面（常用就排到最上面）", command=lambda: self.set_no_auto(store, key, False))
        if demoted:
            m.add_command(label="移回原本的位置", command=lambda: self._set_pin(store, key, None))
        else:
            m.add_command(label="收進「進階設定」（不常用）", command=lambda: self._set_pin(store, key, "demote"))
        if self._pin_list("pinned_params", store) or self._pin_list("demoted_params", store):
            m.add_separator()
            m.add_command(label="恢復這個功能原本的參數順序", command=lambda: self._reset_pins(store))
        if q is not None:
            m.add_separator()
            m.add_command(label="恢復這個參數的預設值", command=lambda: self.set_params({key: q.default},
                                                                                f"「{name}」恢復預設值"))
        if q is not None and getattr(q, "hideable", False):
            m.add_separator()
            m.add_command(label="🙈 隱藏這個選項（所有分析頁一起；" + ("當作沒勾）" if q.kind == "bool" else "用預設值）"),
                          command=lambda: self.hide_params([key]))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()
        return "break"

    HIDE_NAMES = {"bg_sub": "扣背景 V − R·I", "bg_compare": "有扣 / 沒扣比較", "bg_R": "背景電阻 R(B)",
                  "diode": "二極體 ΔIc", "fraun": "Fraunhofer 擬合", "check": "門檻檢查", "average": "Ic 平均線"}

    def _hide_name(self, key, label=""):
        return self.HIDE_NAMES.get(key) or (label.split("（")[0][:14] if label else key)

    def hide_params(self, keys, hide=True):
        """右鍵「隱藏這個選項」（P(hideable=True)）：所有分析頁同一個 key 一起隱藏，計算時當作預設值（例如不扣背景）；
        hide=False 恢復顯示（勾選狀態回到隱藏前）。存在設定裡，重開也記得。"""
        from ..core import registry as _RG
        keys = [keys] if isinstance(keys, str) else list(keys)
        cur = set(self.gui_settings.get("hidden_params") or [])
        cur = (cur | set(keys)) if hide else (cur - set(keys))
        self.gui_settings["hidden_params"] = sorted(cur)
        _RG.HIDDEN_PARAMS.clear()
        _RG.HIDDEN_PARAMS.update(cur)
        ST.save_settings(self.gui_settings)
        self._build_params()
        self._schedule_plot(50)
        names = "、".join(self._hide_name(k) for k in keys)
        if hide:
            self.status(f"已隱藏「{names}」：所有分析頁都不顯示、計算時當作沒勾 · 要恢復：參數區最下面「🙈 已隱藏…」"
                        "或 Ctrl+K 搜尋「隱藏」", "ok")
        else:
            self.status(f"已恢復顯示「{names}」（勾選狀態回到隱藏前）", "ok")

    def restore_hidden(self):
        hid = list(self.gui_settings.get("hidden_params") or [])
        if not hid:
            self.status("沒有隱藏的選項（在參數上按右鍵 →「隱藏這個選項」可以把不用的選項藏起來，例如「扣背景」）", "info")
            return
        self.hide_params(hid, False)

    def reveal_param(self, key):
        """v2.67.0（F1 功能地圖、Ctrl+K 搜尋參數）：目前功能的某個參數 → 打開收起來的進階設定 / 小標題那一區、捲過去、閃一下。
        回傳找不找得到（被隱藏、不適用於目前資料的找不到）。"""
        try:
            if self.param_filter_var.get():
                self.param_filter_var.set("")              # 篩選中：先清掉（不然要找的那一格可能被藏起來）
        except (tk.TclError, AttributeError):
            pass
        self.use(f"param:{next((p.label for p in self.current[self.category].params if p.key == key), key)}")
        adv = getattr(self, "_adv", None) or {}
        if key in (adv.get("keys") or ()) and not self._adv_open(adv.get("store")):
            self._toggle_adv(adv.get("store"))
        store = getattr(self, "_section_store", None)
        for sec, keys in (getattr(self, "_section_keys", None) or {}).items():
            if key in keys and self._section_closed(store, sec):
                self._toggle_section(store, sec)
        if key in self._unused_now():                       # 現在用不到、收起來的：顯示出來（灰字寫什麼時候才有作用）
            self.toggle_unused(True)
        lab, w = (getattr(self, "_param_widgets", None) or {}).get(key, (None, None))
        target = w if w is not None else lab
        if target is None:
            self.status("這個參數現在沒有顯示（被隱藏了、或不適用於目前選的資料）", "warn")
            return False
        self._scroll_param_into_view(target)
        from . import guide as _G
        for x in (lab, w):
            if x is not None:
                _G.flash(x)
        self._revealed_param = key                          # 測試用
        return True

    def _adv_open(self, store):
        if self.ui_simple() and store not in getattr(self, "_adv_session", set()):
            return False                                 # 簡單模式：進階設定先收起來（點一下這次才打開）
        return bool((self.gui_settings.get("adv_open") or {}).get(store, False))

    def _toggle_adv(self, store):
        if self.ui_simple():
            ses = getattr(self, "_adv_session", None)
            if ses is None:
                ses = self._adv_session = set()
            if store not in ses:
                ses.add(store)
                d = dict(self.gui_settings.get("adv_open") or {})
                d[store] = True
                self.gui_settings["adv_open"] = d
                self._apply_adv()
                return
            ses.discard(store)
        d = dict(self.gui_settings.get("adv_open") or {})
        d[store] = not d.get(store, False)
        self.gui_settings["adv_open"] = d
        ST.save_settings(self.gui_settings)
        self._apply_adv()

    # ---------------------------------------------------------------- 參數區的小標題（同一類放一起）
    SEC_FOLD_MIN = 12          # v2.80.0：進階設定超過這麼多項 → 裡面的小標題那幾區一開始收起來

    def _section_closed(self, store, sec):
        d = self.gui_settings.get("sec_closed") or {}
        if store in d:
            return sec in (d.get(store) or [])
        return sec in self._sec_default_closed(store)

    def _sec_default_closed(self, store):
        """還沒自己收起 / 展開過的功能：進階設定很長（≥ SEC_FOLD_MIN 項）時，只在進階設定裡的那幾區先收起來，
        展開進階設定時看到的是一排小標題（每個寫幾項、改過幾項），要哪一區再點開（使用者 2026-12-18：參數太多）。"""
        if os.environ.get("LTA_SELFTEST") and not getattr(self, "_sec_fold_test", False):
            return set()
        addon = self._addon_closed()
        adv = getattr(self, "_adv", None) or {}
        if adv.get("store") != store or len(adv.get("keys") or ()) < self.SEC_FOLD_MIN:
            return addon
        advk = set(adv.get("keys") or ())
        return addon | {sec for sec, ks in (getattr(self, "_section_keys", None) or {}).items()
                        if ks and all(k in advk for k in ks)}

    SEC_ADDON = ("對準磁場中心 B₀",)                      # v2.114.0：附加功能的區（預設沒作用）→ 小標題寫「附加」、先收起來

    def _addon_closed(self):
        """附加功能的那幾區：裡面的參數都沒改過（= 沒在用）就先收起來；改過任何一項（例如勾了找 B₀）就照常展開。"""
        try:
            changed = set(self.changed_keys())
        except Exception:
            changed = set()
        keys = getattr(self, "_section_keys", None) or {}
        return {sec for sec in self.SEC_ADDON if keys.get(sec) and not any(k in changed for k in keys[sec])}

    def _toggle_section(self, store, sec):
        """點小標題那一整列：收起 / 展開那一區（依功能記住，存在使用者設定）。"""
        d = dict(self.gui_settings.get("sec_closed") or {})
        lst = list(d.get(store) or []) if store in d else sorted(self._sec_default_closed(store))
        if sec in lst:
            lst.remove(sec)
        else:
            lst.append(sec)
        d[store] = lst
        self.gui_settings["sec_closed"] = d
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._apply_adv() if (getattr(self, "_adv", None) or {}).get("keys") else self._apply_sections()
        self.status(f"「{sec}」{'收起來了（點小標題再展開）' if sec in lst else '展開'}", "info")

    def set_section_status(self, status):
        """畫完圖：小標題右邊寫目前狀態（例如「對準磁場中心 B₀」→「自動：B₀ = 0.012 mT」）；{區名: 文字}。"""
        self._sec_status = dict(status or {})
        for h in getattr(self, "_section_all", None) or []:
            try:
                h["status"].configure(text=self._sec_status.get(h["sec"], ""))
            except (tk.TclError, AttributeError):
                pass

    def _apply_sections(self):
        """收起的區：參數藏起來，小標題寫「▸ 名稱（N 項）」；展開的寫「▾ 名稱」。在進階設定收起時不動（交給進階設定）。"""
        store = getattr(self, "_section_store", None)
        adv = getattr(self, "_adv", None) or {}
        adv_hidden = set(adv.get("widgets") or []) if adv.get("keys") and not self._adv_open(adv.get("store")) else set()
        self._sec_hidden_keys = set()
        for sec, ws in (getattr(self, "_section_widgets", None) or {}).items():
            closed = self._section_closed(store, sec)
            if closed:
                self._sec_hidden_keys |= set(self._section_keys.get(sec, []))
            for w in ws:
                if w in adv_hidden:
                    continue
                try:
                    w.grid_remove() if closed else w.grid()
                except (tk.TclError, AttributeError):
                    pass
        st = getattr(self, "_sec_status", None) or {}
        changed = set(self.changed_keys())
        for h in getattr(self, "_section_all", None) or []:
            closed = self._section_closed(store, h["sec"])
            ks = self._section_keys.get(h["sec"], [])
            n, nc = len(ks), sum(1 for k in ks if k in changed)
            more = "，".join(x for x in ((f"{n} 項" if closed else ""), (f"改過 {nc}" if nc else "")) if x)
            txt = (f"{'▸' if closed else '▾'} " + ("附加 · " if h["sec"] in self.SEC_ADDON else "") + h["sec"]
                   + ("（續）" if h["again"] else "") + (f"（{more}）" if more else ""))
            try:
                h["title"].configure(text=txt)
                h["status"].configure(text=st.get(h["sec"], ""))
            except (tk.TclError, AttributeError):
                pass
        self._apply_unused()
        self._refresh_dots()

    # ---------------------------------------------------------------- v2.136.0：目前的設定用不到的參數先不佔地方
    def _unused_now(self):
        """現在要收起來的參數（目前的設定用不到、又沒有按「顯示」）。篩選、步驟、參數說明寫在下面時不收。"""
        if self.gui_settings.get("tips_inline") or getattr(self, "_pf_active", False) or getattr(self, "_step_keys", None):
            return set()
        if getattr(self, "_section_store", None) in getattr(self, "_unused_show", set()):
            return set()
        return set(getattr(self, "_unused_keys", None) or ())

    def _apply_unused(self):
        """用不到的參數（例如判斷方式選電壓門檻時，斜率法、描邊的那些）原地收起來，選了會用到的方式就自己出現；
        最下面一行寫收了幾個，點一下可以全部顯示（灰字，寫什麼時候才有作用）。以前「切換電流 Ic vs B」前 8 個參數有 5 個不能用。"""
        fr = self.param_frame
        widgets = getattr(self, "_param_widgets", None) or {}
        hide = self._unused_now() & set(widgets)
        was = getattr(fr, "_lta_unused", None) or set()
        adv = getattr(self, "_adv", None) or {}
        closed = set(getattr(self, "_sec_hidden_keys", None) or ())
        if adv.get("keys") and not self._adv_open(adv.get("store")):
            closed |= set(adv["keys"])
        try:
            for k in was - hide - closed:
                for x in widgets.get(k, ()):
                    if x is not None:
                        x.grid()
            for k in hide:
                for x in widgets[k]:
                    if x is not None:
                        x.grid_remove()
            fr._lta_unused = hide
            for h in getattr(self, "_section_all", None) or []:      # 那一區全部都用不到 → 小標題也收
                ks = set(self._section_keys.get(h["sec"], []))
                in_adv = h["frame"] in (adv.get("widgets") or ()) and not self._adv_open(adv.get("store"))
                if not in_adv and not getattr(self, "_pf_active", False):
                    h["frame"].grid_remove() if ks and ks <= hide else h["frame"].grid()
            every = set(getattr(self, "_unused_keys", None) or ()) & set(widgets)
            lab = getattr(fr, "_lta_unused_lab", None)
            if every and not self.gui_settings.get("tips_inline") and not getattr(self, "_pf_active", False) and not getattr(self, "_step_keys", None):
                if lab is None:
                    lab = fr._lta_unused_lab = tk.Label(fr, text="", bg=T.CARD, fg=T.NOTE, font=T.font(8), cursor="hand2", anchor="w")
                    lab.bind("<Button-1>", lambda e: self.toggle_unused())
                    Tooltip(lab, "這些參數要配合別的選項才有作用（例如選「描邊」才有描邊的設定）；選了會用到的方式，它們會自己出現")
                lab.configure(text=f"▸ 還有 {len(every)} 個現在用不到的參數（點一下顯示）" if hide else f"▾ 收起 {len(every)} 個現在用不到的參數")
                lab.grid(row=900, column=0, columnspan=2, sticky="ew", pady=(6, 2))
            elif lab is not None:
                lab.grid_remove()
        except (tk.TclError, AttributeError, KeyError):
            _swallowed()

    def toggle_unused(self, on=None):
        """顯示 / 收起「現在用不到的參數」（這次開軟體期間、每個功能各自記）。"""
        show = self.__dict__.setdefault("_unused_show", set())
        store = getattr(self, "_section_store", None)
        on = (store not in show) if on is None else bool(on)
        show.add(store) if on else show.discard(store)
        self._apply_adv()
        return on

    def _apply_adv(self, a=None):
        """進階設定展開 / 收起；標題寫幾項、其中幾項改過（不用展開也知道有沒有動過）。"""
        adv = getattr(self, "_adv", None)
        if not adv or not adv.get("keys"):
            self._apply_sections()
            return
        a = a or self.current.get(self.category)
        store = adv["store"]
        is_open = self._adv_open(store)
        for w in adv["widgets"]:
            try:
                w.grid() if is_open else w.grid_remove()
            except (tk.TclError, AttributeError):
                pass
        changed = 0
        saved = self.saved_params.get(store, {})
        defs = {q.key: q for q in (a.params if a else [])}
        for k in adv["keys"]:
            q = defs.get(k)
            if q is not None and k in saved and str(saved[k]) != str(q.default if q.kind != "bool" else q.default):
                changed += 1
        n_adv = len(set(adv["keys"]) - self._unused_now())
        txt = f"{'▾' if is_open else '▸'} 進階設定（{n_adv} 項" + (f"，{changed} 項改過" if changed else "") + "）"
        try:
            adv["hdr"].configure(text=txt)
        except (tk.TclError, AttributeError):
            pass
        self._apply_sections()                   # 收起的小標題那一區：進階設定展開時也維持收起
        self._refresh_changed()

    def _refresh_active(self, a=None):
        """目前設定下沒有作用的參數變灰（例如沒勾「顯示切線面板」時，切線相關的選項），按了才不會像沒反應。"""
        a = a or self.current.get(self.category)
        if a is None or not any(q.active for q in a.params):
            self._unused_keys = set()
            return
        try:
            p = self._params(per_item=False)
        except Exception:
            return
        from .textdress import refit
        mark = getattr(self, "_inactive_marks", {})
        unused = {q.key for q in a.global_params if q.active is not None and not q.is_active(p)}
        if unused != getattr(self, "_unused_keys", None) or getattr(self.param_frame, "_lta_unused", None) is None:
            self._unused_keys = unused
            self.root.after_idle(self._apply_adv)            # 用得到了 → 出現；用不到了 → 收起來
        for prm in a.global_params:
            if prm.active is None or prm.key not in getattr(self, "_param_widgets", {}):
                continue
            lab, w = self._param_widgets[prm.key]
            on = prm.is_active(p)
            hint = f"（{prm.needs}才有作用）" if prm.needs else "（目前的設定用不到）"
            try:
                if w is not None:
                    w.state(["!disabled"] if on else ["disabled"])
                    if getattr(w, "_lta_blank", None) is not None:
                        w._lta_blank.refresh()
                    refit(w)
                tgt = lab if lab is not None else w
                if tgt is not None:
                    text = tgt.cget("text")
                    text = text if isinstance(text, str) and text else prm.label
                    base = mark.get((a.store_key, prm.key), text.replace(hint, ""))
                    mark[(a.store_key, prm.key)] = base
                    tgt.configure(text=base if on or getattr(tgt, "_lta_plain", False) else base + hint)
                    if lab is not None:
                        lab.configure(fg=T.MUTED if on else T.FAINT)
            except (tk.TclError, AttributeError):
                pass
        self._inactive_marks = mark

    # ---------------------------------------------------------------- 「怎麼用」說明卡
    def _help_card(self, a, row):
        """參數區最上面的說明卡：什麼時候用（一直顯示）＋ 可展開的「怎麼用」。回傳下一個 grid 列。"""
        from .. import helptext as H
        f = H.feature(a.name)
        if not f:
            return row
        acc = T.ACCENTS[self.category]
        bg = acc["soft"]
        if a.name in (self.gui_settings.get("help_hidden") or []):      # 「我會用了」→ 只留一行小字
            line = tk.Frame(self.param_frame, bg=T.CARD)
            line.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 4))
            w = tk.Label(line, text="ⓘ 顯示這個功能的說明", bg=T.CARD, fg=acc["text"], cursor="hand2",
                         font=T.font(8, "underline"))
            w.pack(side="left")
            w.bind("<Button-1>", lambda e, n=a.name: self._hide_help(n, False))
            self._physics_link(line, a.name, T.CARD, acc)
            return self._physics_card(a, row + 1, acc)
        is_open = bool(self.gui_settings.get("help_open", False))          # v2.76.0：預設收起來（點一下展開）
        box = tk.Frame(self.param_frame, bg=bg, padx=10, pady=7 if is_open else 4)
        box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        round_box(box)
        labels = []

        def lab(text, **kw):
            w = tk.Label(box, text=text, bg=bg, fg=kw.pop("fg", T.TEXT), font=kw.pop("font", T.font(9)),
                         justify="left", anchor="w", wraplength=T.px(400), **kw)
            w.pack(anchor="w", fill="x", pady=kw.pop("pady", 0))
            labels.append(w)
            return w
        top = tk.Frame(box, bg=bg, cursor="hand2")            # v2.134.0：收著時只佔一列（以前三、四列，筆電上看不到幾個參數）；整列都可以點
        top.pack(anchor="w", fill="x")
        w = tk.Label(top, text="✓ 我會用了" if not is_open else "✓ 我會用了，收起來", bg=bg, fg=legible(T.MUTED, bg), cursor="hand2", font=T.font(8, "underline"))
        w.pack(side="right")
        w.bind("<Button-1>", lambda e, n=a.name: self._hide_help(n, True))
        Tooltip(w, "每個功能各自記住；要再看時點參數上方的「ⓘ 顯示這個功能的說明」，或按 F1")
        self._physics_link(top, a.name, bg, acc)
        t = tk.Label(top, text=("▾ " if is_open else "▸ ") + "怎麼用", bg=bg, fg=acc["text"], font=T.font(9, "bold"), cursor="hand2", anchor="w")
        t.pack(side="left")
        Tooltip(t, "要選的資料、3 個步驟、怎麼看結果、常見問題")
        if not is_open:
            s = tk.Label(top, text="", bg=bg, fg=T.TEXT, font=T.font(9), cursor="hand2", anchor="w", width=1)
            s.pack(side="left", fill="x", expand=True, padx=(T.px(8), T.px(8)))
            one_line(s, f["when"])
            s.bind("<Button-1>", lambda e: self._toggle_help())
        for w_ in (top, t):
            w_.bind("<Button-1>", lambda e: self._toggle_help())
        if is_open:
            lab("什麼時候用：" + f["when"])
            lab("要選的資料：" + f["data"] + (f"（{self._prm_extra}）" if getattr(self, "_prm_extra", "") else ""), fg=T.MUTED)
            for k, step in enumerate(f["steps"]):
                lab(f"{'①②③④⑤'[k]} {step}")
            lab("怎麼看結果：" + f["read"], fg=T.MUTED)
            self._example_slot(box, a.name, bg)
            for q, ans in f.get("faq", []):
                lab(f"Q：{q}　→ {ans}", fg=T.MUTED, font=T.font(8))
            links = tk.Frame(box, bg=bg)
            links.pack(anchor="w", fill="x", pady=(4, 0))
            w = tk.Label(links, text="📖 完整說明：每個參數的意思、所有功能（F1 說明中心）", bg=bg, fg=acc["text"],
                         cursor="hand2", font=T.font(9, "underline"))
            w.pack(anchor="w")
            w.bind("<Button-1>", lambda e, n=a.name: self._guide().HelpCenter(self, ("feature", n)))
            for name in H.related_howtos(a, 2):            # 跟這個功能最有關的「怎麼做」（使用者 2026-12-16）
                w = tk.Label(links, text=f"❔ 怎麼做：{name}", bg=bg, fg=acc["text"], cursor="hand2",
                             font=T.font(9, "underline"))
                w.pack(anchor="w")
                w.bind("<Button-1>", lambda e, n=name: self.show_howto(n))
            flows = [n for n, steps in H.FLOWS.items() if any(st[2] == ("feature", a.name) for st in steps)]
            for name in flows[:2]:
                w = tk.Label(links, text=f"→ 一步一步帶我做：{name}", bg=bg, fg=acc["text"], cursor="hand2",
                             font=T.font(9, "underline"))
                w.pack(anchor="w")
                w.bind("<Button-1>", lambda e, n=name: self.start_flow(n))
            self._tips_inline_var = tk.BooleanVar(value=bool(self.gui_settings.get("tips_inline", False)))
            tic = WrapCheck(links, text="參數說明直接寫在每個參數下面（不勾 = 滑鼠移到 ⓘ 上才顯示）", wraplength=T.px(400),
                            variable=self._tips_inline_var, command=self._toggle_tips_inline)
            tic.pack(anchor="w", pady=(2, 0))
            labels.append(tic)

        def rewrap(e):
            for w in labels:
                try:
                    w.configure(wraplength=max(e.width - T.px(24), T.px(160)))
                except tk.TclError:
                    pass
        box.bind("<Configure>", rewrap)
        return self._physics_card(a, row + 1, acc)

    # ---------------------------------------------------------------- ⚛ 可能看到的物理（v2.164.0；平常收著，點一下打開、再點一下收起來）
    def _physics_link(self, parent, name, bg, acc):
        """「怎麼用」那一列右邊的「⚛ 物理 ▸」：不另外佔一列。"""
        from .. import physics as PHY
        if PHY.note(name) is None:                         # 外掛：沒有寫
            return None
        on = bool(self.gui_settings.get("physics_open"))
        w = tk.Label(parent, text="⚛ 物理 " + ("▾" if on else "▸"), bg=bg, fg=acc["text"], cursor="hand2", font=T.font(9, "bold"))
        w.pack(side="right", padx=(T.px(6), T.px(10)))
        w.bind("<Button-1>", lambda e: self.toggle_physics())
        Tooltip(w, "怎麼量、圖上看到什麼 → 可能是什麼物理、最常見的誤認。平常收著，點一下打開")
        self.param_frame._phy_lab = w                      # 參數區照設定留著好幾份：記在那一份上
        return w

    def toggle_physics(self, on=None):
        """打開／收起「可能看到的物理」（記住；換功能時內容跟著換）。"""
        self.gui_settings["physics_open"] = (not self.gui_settings.get("physics_open")) if on is None else bool(on)
        ST.save_settings(self.gui_settings)
        self._build_params()
        return self.gui_settings["physics_open"]

    def _physics_card(self, a, row, acc):
        self.param_frame._phy_box = None
        if not self.gui_settings.get("physics_open"):
            return row
        from .. import physics as PHY
        n = PHY.note(a.name)
        if n is None:
            return row
        bg = T.CHIP
        box = self.param_frame._phy_box = tk.Frame(self.param_frame, bg=bg, padx=10, pady=7)
        box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        round_box(box)
        labels = []

        def lab(text, **kw):
            w = tk.Label(box, text=text, bg=bg, fg=kw.pop("fg", T.TEXT), font=kw.pop("font", T.font(9)), justify="left", anchor="w",
                         wraplength=T.px(kw.pop("wrap", 380)))
            w.pack(anchor="w", fill="x", **kw)
            labels.append(w)
            return w
        head = tk.Frame(box, bg=bg, cursor="hand2")
        head.pack(fill="x")
        for w, side in ((tk.Label(head, text="▾ ⚛ 可能看到的物理", bg=bg, fg=acc["text"], font=T.font(9, "bold"), cursor="hand2"), "left"),
                        (tk.Label(head, text="收起來", bg=bg, fg=legible(T.MUTED, bg), font=T.font(8, "underline"), cursor="hand2"), "right")):
            w.pack(side=side)
            w.bind("<Button-1>", lambda e: self.toggle_physics(False))
        head.bind("<Button-1>", lambda e: self.toggle_physics(False))
        lab("怎麼量：" + n["how"], pady=(T.px(3), 0))
        for seen, means in n["see"]:
            lab("• " + seen, font=T.font(9, "bold"), pady=(T.px(4), 0))
            lab("→\u00a0" + means, padx=(T.px(12), 0))          # 不斷行的空白：箭頭不會自己一行
        lab("⚠ 小心：" + n["care"], fg=T.WARNING, pady=(T.px(6), 0))
        lab("這些是「可能」，不是結論：要靠重複量、換溫度、換磁場來分辨。", fg=T.MUTED, font=T.font(8), pady=(T.px(3), 0))

        def rewrap(e):
            for w in labels:
                try:
                    w.configure(wraplength=max(e.width - T.px(24), T.px(160)))
                except tk.TclError:
                    pass
        box.bind("<Configure>", rewrap)
        return row + 1

    def _example_slot(self, box, name, bg):
        """說明卡裡的示意圖（範例資料畫出來的）；還沒畫過就先在背景畫，畫好自動補上。"""
        from . import examples as EX
        holder = tk.Frame(box, bg=bg)
        holder.pack(anchor="w", pady=(4, 4))
        self._example_holder = (name, holder)
        hit = EX.cached(name)
        if hit:
            self._fill_example(holder, name, hit, bg)
            return
        tk.Label(holder, text="（正在用範例資料畫示意圖…）", bg=bg, fg=T.MUTED, font=T.font(8)).pack(anchor="w")
        busy = self.__dict__.setdefault("_example_busy", set())
        if name in busy:
            return
        busy.add(name)

        def work():
            try:
                res = EX.render(name)
            except Exception:
                res = None
            busy.discard(name)
            self._queue.put(("example", (name, res)))
        BG.start(work, "example")

    def _fill_example(self, holder, name, hit, bg):
        for w in holder.winfo_children():
            w.destroy()
        if not hit:
            tk.Label(holder, text="（這個功能沒辦法用範例資料畫示意圖）", bg=bg, fg=T.MUTED, font=T.font(8)).pack(anchor="w")
            return
        try:
            img = tk.PhotoImage(master=self.root, file=hit[0])
        except Exception:
            return
        lab = tk.Label(holder, image=img, bg=bg, cursor="hand2", bd=0, highlightthickness=1, highlightbackground=T.BORDER)
        lab.image = img
        lab.pack(anchor="w")
        lab.bind("<Button-1>", lambda e: self._show_example_large(name, hit[1]))
        tk.Label(holder, text="↑ 範例資料（合成）正確跑出來的樣子；點圖看大圖", bg=bg, fg=T.MUTED,
                 font=T.font(8)).pack(anchor="w")

    def _on_example(self, name, hit):
        cur = getattr(self, "_example_holder", None)
        if cur and cur[0] == name:
            try:
                if cur[1].winfo_exists():
                    self._fill_example(cur[1], name, hit, cur[1].cget("bg"))
            except tk.TclError:
                pass

    def _show_example_large(self, name, path):
        win = tk.Toplevel(self.root)
        win.title(f"示意圖：{name}")
        win.configure(bg="white")
        _sf = scroll_dialog(win, bg="white")        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        try:
            img = tk.PhotoImage(master=win, file=path)
        except Exception:
            win.destroy()
            return
        lab = tk.Label(dlg, image=img, bg="white")
        lab.image = img
        lab.pack(padx=8, pady=8)
        tk.Label(dlg, text="範例資料（合成的假資料）用這個功能、預設參數跑出來的結果", bg="white", fg=T.PLOT_LIGHT["label"],
                 font=T.font(9)).pack(pady=(0, 8))
        win.bind("<Escape>", lambda e: win.destroy())
        _sf.fit()

    def _hide_help(self, name, hide):
        hidden = [n for n in (self.gui_settings.get("help_hidden") or []) if n != name]
        if hide:
            hidden.append(name)
        self.gui_settings["help_hidden"] = hidden
        ST.save_settings(self.gui_settings)
        self._build_params()
        if hide:
            self.status("說明卡已收起（這個功能記住了）；要再看點「ⓘ 顯示這個功能的說明」或按 F1", "ok")

    def _toggle_help(self):
        self.gui_settings["help_open"] = not bool(self.gui_settings.get("help_open", not self._small_screen()))
        ST.save_settings(self.gui_settings)
        self._build_params()

    def _toggle_tips_inline(self):
        self.gui_settings["tips_inline"] = bool(self._tips_inline_var.get())
        ST.save_settings(self.gui_settings)
        self._build_params()

    def _next_hint(self, a, items):
        """下一步提示：選的筆數不適合這個功能時告訴使用者怎麼做。"""
        from .. import helptext as H
        f = H.feature(a.name) or {}
        n = len(items)
        need = f.get("min_items", 1)
        if n < need:
            return (f"這個功能要比較好幾個溫度：建議選 ≥ {need} 筆（目前 {n} 筆）。"
                    "在篩選框打 T_ 只顯示有溫度的資料，再按「全選」")
        sel = len(self.tree.selection())
        if not a.multi and sel > 1:
            return f"這個功能一次分析一筆（目前用第一筆 run {'&'.join(str(it.run_id) for it in items)}）；在清單按 ↑ / ↓ 換下一筆"
        return None

    # ---------------------------------------------------------------- 參數值（每個資料庫各自記住）
    def _param_var(self, store, prm):
        """取得（或建立）參數的 tk 變數；初始值 = 這個資料庫記住的值，沒有就用預設。"""
        vars_ = self.param_vars.setdefault(store, {})
        self._param_defs[(store, prm.key)] = prm
        var = vars_.get(prm.key)
        if var is None:
            saved = prm.restore(self.saved_params.get(store, {}).get(prm.key))
            if prm.kind == "bool":
                var = tk.BooleanVar(value=self._aux_default(prm) if saved is None else bool(saved))
            else:
                var = tk.StringVar(value=str(prm.default) if saved is None else str(saved))
            var.trace_add("write", lambda *x, st=store, q=prm, v=var: self._on_param_change(st, q, v))
            vars_[prm.key] = var
            self._param_last[(store, prm.key)] = var.get()
        return var

    @staticmethod
    def _text_to_var(box, var):
        text = box.get("1.0", "end-1c")
        if text != var.get():
            var.set(text)

    def _on_param_change(self, store, prm, var):
        try:
            val = var.get()
        except tk.TclError:
            return
        box = self._text_boxes.get((store, prm.key))
        if box is not None:
            try:
                if box.get("1.0", "end-1c") != val:
                    box.delete("1.0", "end")
                    box.insert("1.0", val)
            except tk.TclError:
                pass
        a_cur = self.current.get(self.category)
        if (a_cur is not None and store == a_cur.store_key and not getattr(self, "_gen_loading", False)
                and hasattr(self, "gen_vars") and prm.key in (self._general_hidden(a_cur) | {"_ylog"})):
            self._bind_general(a_cur)            # 例如復原（Ctrl+Z）時，通用設定那一列跟著更新
        if self._loading_params:
            self._param_last[(store, prm.key)] = val
            return
        old_val = self._param_last.get((store, prm.key))
        self._log_setting(store, prm, old_val, val)
        if not self._undoing:
            self._push_param_history(store, prm, old_val, val)
        self._param_last[(store, prm.key)] = val
        if a_cur is not None and store == a_cur.store_key and (prm.kind in ("bool", "choice") or any(q.active for q in a_cur.params)):
            self._refresh_active(a_cur)              # v2.149.0：打字的欄位也會決定別的選項用不用得到（半高寬「要比的峰」一框，「對面也量」要出現）
        saved = self.saved_params.setdefault(store, {})
        default = prm.default if prm.kind == "bool" else str(prm.default)
        if val == default:
            saved.pop(prm.key, None)
        else:
            saved[prm.key] = val
        if getattr(prm, "shared", False):            # 所有功能共用的參數（例如「跨過 0 太少就提醒」）：其他功能跟著改
            self._sync_shared(store, prm, val, default)
        if getattr(prm, "aux", False) and not self._loading_params:   # v2.74.0：「＋ 輔助」記住常開的（換功能、換資料庫都帶上）
            fav = self.gui_settings.setdefault("aux_on", {})
            if fav.get(prm.key) != bool(val):
                fav[prm.key] = bool(val)
                try:
                    ST.save_settings(self.gui_settings)
                except Exception:
                    _swallowed()
        self._refresh_changed()
        if prm.key == "range" and str(val).startswith("手動"):     # 切到手動：預填的上下限（整張圖）也存起來
            vs_ = self.param_vars.get(store, {})
            for k_ in ("vmin", "vmax"):
                try:
                    if k_ in vs_:
                        saved[k_] = vs_[k_].get()
                except tk.TclError:
                    pass
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(1000, self._save_per_run)
        adv = getattr(self, "_adv", None)
        if adv and prm.key in (adv.get("keys") or ()) and a_cur is not None and store == a_cur.store_key:
            self._apply_adv(a_cur)                   # 「進階設定（… 項改過）」跟著更新
        if prm.kind in ("bool", "choice"):          # 勾選框、下拉選單：馬上重畫（之前等 0.7 秒，快速點兩下會像沒反應）
            if self.autoplot_var.get():
                self.status(f"「{self._re_short.sub('', prm.label).strip() or prm.label}」"
                            f"{'打勾' if val is True else ('取消' if val is False else '→ ' + str(val))}，重畫中…", "info")
            else:
                self.status("已改設定；「自動重畫」關著，按下面的「繪圖」才會更新", "warn")
            self._schedule_plot(delay=30)
        else:                                       # 打字的欄位：停手 0.7 秒才重畫（不會每打一個字就重畫）
            self._schedule_plot(delay=700)

    def _sync_shared(self, store, prm, val, default):
        """共用參數改了：其他功能（設定群組）的同一個參數也改成這個值（不另外記進 Ctrl+Z，復原時一起回來）。"""
        from ..core import registry as _RG
        stores = {}
        for lst in _RG.ANALYSES.values():
            for a in lst:
                for q in a.params:
                    if q.key == prm.key and getattr(q, "shared", False) == prm.shared:      # 色盤分兩組：單向的、有正有負的（v2.205.0）
                        stores.setdefault(a.store_key, q)
        was = self._loading_params
        self._loading_params = True
        try:
            for st, q_st in stores.items():
                if st == store:
                    continue
                if q_st.kind == "choice" and str(val) not in [str(c) for c in q_st.choices]:
                    continue                     # 這一頁沒有這個選項（例如「描邊」）：不跟
                d_st = q_st.default if q_st.kind == "bool" else str(q_st.default)   # 各頁的預設可以不一樣
                sv = self.saved_params.setdefault(st, {})
                if val == d_st:
                    sv.pop(prm.key, None)
                else:
                    sv[prm.key] = val
                var = self.param_vars.get(st, {}).get(prm.key)
                if var is not None:
                    try:
                        if var.get() != val:
                            var.set(val)
                    except tk.TclError:
                        pass
        finally:
            self._loading_params = was

    def current_param(self, key):
        """目前功能某個參數的值（文字）。"""
        a = self.current.get(self.category)
        if a is None:
            return None
        var = self.param_vars.get(a.store_key, {}).get(key)
        if var is not None:
            try:
                return var.get()
            except tk.TclError:
                return None
        return self.saved_params.get(a.store_key, {}).get(key)

    def set_params(self, values, message=""):
        """圖上的互動（拖曳選範圍、點一下排除點）改參數：一次改好幾個算 Ctrl+Z 的一步，馬上重畫。"""
        a = self.current.get(self.category)
        if a is None:
            return
        vars_ = self.param_vars.get(a.store_key, {})
        from ..core.registry import migrate_params as _mig
        values = _mig(values, [a])                        # 舊的參數名字（MCP、批次、舊版說明）也可以
        self._begin_group()
        try:
            for key, val in values.items():
                var = vars_.get(key)
                if var is not None:
                    var.set(val)
                else:
                    self.saved_params.setdefault(a.store_key, {})[key] = val
        finally:
            self._end_group()
        self._schedule_plot(delay=20)
        if message:
            self.status(message, "ok")

    def _apply_saved_params(self):
        """換資料庫後，把已建立的參數變數換成新資料庫記住的值。"""
        self._loading_params = True
        try:
            for store, vars_ in self.param_vars.items():
                saved = self.saved_params.get(store, {})
                for key, var in vars_.items():
                    prm = self._param_defs.get((store, key))
                    if prm is None:
                        continue
                    v = saved.get(key, self._aux_default(prm) if prm.kind == "bool" else str(prm.default))
                    var.set(bool(v) if prm.kind == "bool" else str(v))
        finally:
            self._loading_params = False

    # ---------------------------------------------------------------- 逐筆設定
    def _per_run_path(self):
        return os.path.join(self.db.folder, "01 Figure", "gui", "per_run_settings.json") if self.db else None

    def _load_per_run(self):
        self.per_run = {}
        self.run_colors = {}
        self.run_marks = {}
        self.run_tags = {}
        self.saved_params = {}
        self.labels = {}
        self._view = {}
        self._axes = {}
        self._gatecal = {}
        self._lockin_amp = {}
        from ..core import spikes as _SPK
        _SPK.clear()                                     # v2.72.0：移除的跳點（每個資料庫自己的）
        from ..core import repair as _RP
        _RP.clear()                                      # v2.139.0：手動修過的
        from ..core import sides as _SDF
        _SDF.load_store(None)                            # v2.162.0：「✎ 判斷錯了…」改過的
        self._symbols = {}
        self._param_units, self._param_kinds = {}, {}
        self.run_labels = {}
        self._pipeline = PL.normalize(None)
        self._notes = []
        hist = {}
        path = self._per_run_path()
        self._per_run_flush()                            # 背景還在寫的先寫完（同一個資料夾的資料庫共用一個檔案）
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f).get(self.db.name, {})
            hist = data.pop("__history__", {}) or {}
            self.run_colors = {int(r): v for r, v in data.pop("__colors__", {}).items()}
            self.run_marks = {int(r): v for r, v in (data.pop("__marks__", {}) or {}).items() if v in ("star", "x")}
            self.run_tags = {int(r): [str(t) for t in v if str(t).strip()]
                             for r, v in (data.pop("__tags__", {}) or {}).items() if isinstance(v, list) and v}
            from ..core.registry import migrate_store as _mig     # v2.67.0：參數改過名字，舊的換成新的
            self.saved_params = {st: _mig(st, dict(v)) for st, v in data.pop("__params__", {}).items()}
            self.labels = data.pop("__labels__", {})
            self._view = data.pop("__view__", {})
            self._axes = dict(data.pop("__axes__", {}) or {})
            self._gatecal = dict(data.pop("__gatecal__", {}) or {})
            self._lockin_amp = {int(r): float(v) for r, v in (data.pop("__lockin_amp__", {}) or {}).items() if v}
            _SPK.SPIKES.update(_SPK.from_store(data.pop("__spikes__", None)))
            _RP.load_store(data.pop("__fix__", None))
            _SDF.load_store(data.pop("__side__", None))
            self._symbols = dict(data.pop("__symbols__", {}) or {})
            self._param_units = dict(data.pop("__units__", {}) or {})
            self._param_kinds = dict(data.pop("__kinds__", {}) or {})
            self.run_labels = {int(r): v for r, v in (data.pop("__runlabels__", {}) or {}).items() if v}
            self._pipeline = PL.fresh(data.pop("__pipeline__", None))
            self._notes = [n for n in (data.pop("__notes__", None) or []) if isinstance(n, dict) and n.get("id")]
            self.per_run = {an: {k: {int(r): v for r, v in vals.items()} for k, vals in keys.items()}
                            for an, keys in data.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        try:
            from ..core import registry as _RG
            ch = str(self._view.get("channel") or "")
            _RG.PREFERRED_MEASURED[:] = [ch] if ch else []
        except Exception:
            _swallowed()
        try:                                               # 「只看 ⭐ / 藏 ✗」依資料庫記住（沒有 ⭐ 時不要一開就是空清單）
            ms, hx = (self._view.get("marks_filter") or [False, False])[:2]
            self.only_star_var.set(bool(ms) and "star" in self.run_marks.values())
            self.hide_x_var.set(bool(hx))
        except (AttributeError, ValueError, TypeError, tk.TclError):
            pass
        self._load_history(hist)
        self._apply_gate_roles()
        self._update_proc_chip()
        dlg = getattr(self, "_pipe_dlg", None)
        if dlg is not None:
            dlg.refresh()
        self._refresh_notes_ui()

    # ---------------------------------------------------------------- Ctrl+Z 紀錄：每個資料庫各一條，存在樣品資料夾
    HISTORY_KEEP = 200          # 最多記幾步
    LOG_KEEP = 80               # 🕘 清單最多幾筆

    def _load_history(self, hist):
        """換資料庫 / 開啟軟體：換成這個資料庫自己的 Ctrl+Z 紀錄和 🕘 清單（上次關掉時存下來的）。"""
        def groups(raw):
            out = []
            for g in raw or []:
                try:
                    out.append([tuple(c) for c in g if len(c) == 5])
                except TypeError:
                    continue
            return [g for g in out if g]
        self._history = groups(hist.get("undo"))[-self.HISTORY_KEEP:]
        self._redo = groups(hist.get("redo"))[-self.HISTORY_KEEP:]
        self._setting_log = [dict(e) for e in (hist.get("log") or []) if isinstance(e, dict) and "key" in e][-self.LOG_KEEP:]
        self._last_param_push = None
        self._update_undo_buttons()
        try:
            n = len(self._setting_log)
            self.log_btn.configure(text=f"🕘 最近改的設定（{n}）" if n else "🕘 最近改的設定")
        except (tk.TclError, AttributeError):
            pass
        win = getattr(self, "_log_win", None)
        try:
            if win is not None and win.winfo_exists():
                self._fill_setting_log()
        except tk.TclError:
            pass

    def _history_json(self):
        def clean(v):
            return v if isinstance(v, (bool, int, float, str)) or v is None else str(v)
        return {"undo": [[[clean(x) for x in c] for c in g] for g in self._history[-self.HISTORY_KEEP:]],
                "redo": [[[clean(x) for x in c] for c in g] for g in self._redo[-self.HISTORY_KEEP:]],
                "log": [{k: clean(v) for k, v in e.items()} for e in self._setting_log[-self.LOG_KEEP:]]}

    def _per_run_mine(self):
        """這個資料庫要存的設定（逐筆設定、⭐、標籤、參數、標題、修過的點、Ctrl+Z 紀錄…）。"""
        clean = {an: {k: {str(r): v for r, v in vals.items()} for k, vals in keys.items() if vals}
                 for an, keys in self.per_run.items()}
        mine = {an: keys for an, keys in clean.items() if keys}
        if self.run_colors:
            mine["__colors__"] = {str(r): c for r, c in self.run_colors.items()}
        if self.run_marks:
            mine["__marks__"] = {str(r): m for r, m in self.run_marks.items()}
        if getattr(self, "run_tags", None):
            mine["__tags__"] = {str(r): v for r, v in self.run_tags.items() if v}
        params = {st: v for st, v in self.saved_params.items() if v}
        if params:
            mine["__params__"] = params
        labels = {an: v for an, v in self.labels.items()
                  if v.get("suptitle") or v.get("axes") or v.get("legend") or any((v.get("hidden") or {}).values())
                  or any((v.get("legend_names") or {}).values())}
        if labels:
            mine["__labels__"] = labels
        self._view["filters"] = dict(self._filters, **{self.category: self.filter_var.get()})
        mine["__view__"] = self._view
        if self._axes:
            mine["__axes__"] = self._axes
        if self._gatecal:
            mine["__gatecal__"] = self._gatecal
        if self._lockin_amp:
            mine["__lockin_amp__"] = {str(r): v for r, v in self._lockin_amp.items()}
        from ..core import spikes as _SPK
        if _SPK.SPIKES:
            mine["__spikes__"] = _SPK.to_store()
        from ..core import repair as _RP
        from ..core import sides as _SDF
        if _SDF.to_store():
            mine["__side__"] = _SDF.to_store()
        fx_ = _RP.to_store()
        if fx_:
            mine["__fix__"] = fx_
        if self._symbols:
            mine["__symbols__"] = self._symbols
        if self._param_units:
            mine["__units__"] = self._param_units
        if self._param_kinds:
            mine["__kinds__"] = self._param_kinds
        if self.run_labels:
            mine["__runlabels__"] = {str(r): v for r, v in self.run_labels.items() if v}
        if self._notes:
            mine["__notes__"] = self._notes
        if self._pipeline.get("steps") or self._pipeline.get("on"):
            mine["__pipeline__"] = self._pipeline
        if self._history or self._redo or self._setting_log:
            mine["__history__"] = self._history_json()
        return mine

    def _save_per_run(self, wait=None):
        """存這個資料庫的設定（樣品資料夾的 01 Figure/gui/per_run_settings.json，同一個資料夾的資料庫共用）。

        v2.165.0（使用者 2026-12-26：資料多了會卡）：以前每點一筆，1.2 秒後在主執行緒把整個檔案讀出來、改、寫回去，
        同一個資料夾的資料庫越多越久（16 個約 0.1 秒，放在網路磁碟更久）→ 內容沒變就不寫，寫檔在背景做。
        wait = True：寫完才回來（關軟體、換資料庫）；None = 平常在背景（自我測試照舊等寫完，很多測試接著就讀檔）。"""
        self._save_job = None
        path = self._per_run_path()
        if not path:
            return
        text = json.dumps(self._per_run_mine(), ensure_ascii=False)      # 先轉好再寫：有東西存不了的話，原本的檔案不會被寫壞一半
        key = (path, self.db.name)
        if wait is None:
            wait = bool(os.environ.get("LTA_SELFTEST"))
        if not wait and self._per_run_saved.get(key) == text:
            return
        self._per_run_saved[key] = text
        if wait:
            self._per_run_flush()
            err = self._per_run_write(key)
            if err:
                self._per_run_saved.pop(key, None)           # 沒存成：下次內容一樣也要再試
                self.status(f"無法儲存逐筆設定：{err}", "warn")
            return
        with self._per_run_lock:
            self._per_run_todo.add(key)
            if self._per_run_saver is not None:              # 正在寫的那一條會接著寫這一個
                return
            self._per_run_saver = threading.Thread(target=self._per_run_work, name="lta-save", daemon=True)
        self._per_run_saver.start()

    def _per_run_work(self):
        while True:
            with self._per_run_lock:
                key = self._per_run_todo.pop() if self._per_run_todo else None
                if key is None:
                    self._per_run_saver = None
                    return
            err = self._per_run_write(key)
            if err:
                self._per_run_saved.pop(key, None)
                self._queue.put(("status", (f"無法儲存逐筆設定：{err}", "warn")))

    def _per_run_flush(self, timeout=5.0):
        """等背景寫完（關軟體、換資料庫、要讀同一個檔案之前）。"""
        th = getattr(self, "_per_run_saver", None)
        if th is not None and th is not threading.current_thread():
            th.join(timeout)

    def _per_run_write(self, key):
        """讀出整個檔案、換掉這個資料庫那一段、寫回去（先寫到暫存檔再換過去：寫到一半當掉，原本的檔案還在）。回傳錯誤（None = 好了）。"""
        path, name = key
        try:
            ensure_dir(os.path.dirname(path))
            try:
                with open(path, encoding="utf-8") as f:
                    allc = json.load(f)
                if not isinstance(allc, dict):
                    raise ValueError("不是設定檔的格式")
            except OSError:
                allc = {}
            except ValueError:                               # 檔案壞了（以前寫到一半當掉、同步到一半）：留一份，不要直接蓋掉別的資料庫的設定
                allc = {}
                try:
                    os.replace(path, path + ".壞掉的")
                except OSError:
                    _swallowed()
            allc[name] = json.loads(self._per_run_saved[key])
            text, tmp = json.dumps(allc, ensure_ascii=False), path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            for k in range(6):
                try:
                    os.replace(tmp, path)
                    return None
                except PermissionError:                      # Windows：同步軟體、防毒正在讀那個檔案，等一下就好
                    time.sleep(0.05 * (k + 1))
            with open(path, "w", encoding="utf-8") as f:     # 換不過去就照舊直接寫
                f.write(text)
            os.remove(tmp)
            return None
        except OSError as e:
            return e

    def set_item_value(self, key, run_id, value, record=True):
        """逐筆設定：寫入一個值（空字串 = 恢復預設）。圖上拖曳也會呼叫這裡。可以 Ctrl+Z 復原。"""
        a = self.current[self.category]
        self._set_raw(a.store_key, key, run_id, value, record)
        self._save_per_run()
        self._refresh_item_table()

    def _set_raw(self, store_key, key, run_id, value, record=True):
        store = self.per_run.setdefault(store_key, {}).setdefault(key, {})
        old = store.get(int(run_id), "")
        text = "" if value is None else str(value).strip()
        if text == old:
            return
        if text == "":
            store.pop(int(run_id), None)
        else:
            store[int(run_id)] = text
        if record and not self._undoing:
            change = (store_key, key, int(run_id), old, text)
            if getattr(self, "_history_group", None) is not None:
                self._history_group.append(change)
            else:
                self._push_history([change])

    # ---------------------------------------------------------------- 復原 / 重做（逐筆設定）
    def _schedule_save(self, ms=1000):
        if not self.db:
            return
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(ms, self._save_per_run)

    def _push_history(self, changes):
        if not changes:
            return
        self._history.append(changes)
        del self._history[:-self.HISTORY_KEEP]
        self._redo.clear()
        self._update_undo_buttons()
        self._schedule_save()

    def _begin_group(self):
        """接下來的修改算 Ctrl+Z 的一步；可以一層包一層（最外面那層結束才算完）。"""
        self._group_depth = getattr(self, "_group_depth", 0) + 1
        if self._group_depth == 1 or self._history_group is None:
            self._history_group = []

    def _end_group(self):
        self._group_depth = max(getattr(self, "_group_depth", 1) - 1, 0)
        if self._group_depth:
            return
        group, self._history_group = self._history_group, None
        self._push_history(group)

    def _push_param_history(self, store, prm, old, new):
        """一般設定（勾選框、下拉選單、輸入框）也放進 Ctrl+Z 的復原紀錄。連續打字合併成一步。"""
        if old is None or old == new:
            return
        change = ("__param__", store, prm.key, old, new)
        if getattr(self, "_history_group", None) is not None:
            self._history_group.append(change)
            return
        now = time.time()
        last = self._history[-1] if self._history else None
        lp = getattr(self, "_last_param_push", None)
        if (last and len(last) == 1 and last[0][0] == "__param__" and last[0][1:3] == (store, prm.key)
                and prm.kind not in ("bool", "choice") and lp and lp[0] == (store, prm.key) and now - lp[1] < 3):
            merged = ("__param__", store, prm.key, last[0][3], new)
            if merged[3] == merged[4]:
                self._history.pop()
            else:
                self._history[-1] = [merged]
            self._redo.clear()
            self._update_undo_buttons()
        else:
            self._push_history([change])
        self._last_param_push = ((store, prm.key), now)

    def _describe(self, changes):
        c = changes[0]
        more = f"（共 {len(changes)} 項）" if len(changes) > 1 else ""
        if c[0] == "__note__":
            try:
                n = json.loads(c[4] or c[3])
            except (ValueError, TypeError):
                n = {}
            head = (n.get("title") or n.get("text", ""))[:30]
            return f"{'新增' if c[4] else '刪除'}筆記：{head}{more}"
        if c[0] == "__mark__":
            t = {"star": "⭐", "x": "✗"}
            return f"run {c[2]}：{t.get(c[3], '無標記')} → {t.get(c[4], '無標記')}{more}"
        if c[0] == "__gatecal__":
            return f"⚡ 閘極換算{more}"
        if c[0] == "__lockinamp__":
            return f"lock-in 激發振幅{more}"
        if c[0] == "__relabel__":
            from .label_ui import describe
            return describe(c) + more
        if c[0] == "__side__":
            return f"✎ 哪一邊有變化、對不對稱{more}"
        if c[0] == "__spikes__":
            return f"⌫ 移除的跳點{more}"
        if c[0] == "__pipe__":
            def d(js):
                try:
                    st = PL.active_steps(json.loads(js))
                except (ValueError, TypeError):
                    st = []
                return PL.describe(st) or "不處理"
            return f"資料處理：{d(c[3])} → {d(c[4])}{more}"
        if c[0] == "__param__":
            _, store, key, old, new = c
            a = self._analysis_by_store(store)
            prm = next((q for q in (a.params if a else []) if q.key == key), None)
            label = self._re_short.sub("", prm.label).strip() if prm else key
            return f"{label}：{self._fmt_val(old)} → {self._fmt_val(new)}{more}"
        st, key, rid, old, new = c
        return f"run {rid} {key}：{old or '（預設）'} → {new or '（預設）'}{more}"

    def _focus_is_text(self):
        w = self.root.focus_get()
        return isinstance(w, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox, ttk.Spinbox))

    def undo(self, event=None):
        if event is not None and self._focus_is_text():
            return None
        if not self._history:
            self.status("沒有可以復原的動作", "warn")
            return "break"
        changes = self._history.pop()
        self._apply_changes(changes, undo=True)
        self._redo.append(changes)
        self.status("已復原：" + self._describe(changes) + "　（Ctrl+Y 重做）", "ok")
        return "break"

    def redo(self, event=None):
        if event is not None and self._focus_is_text():
            return None
        if not self._redo:
            self.status("沒有可以重做的動作", "warn")
            return "break"
        changes = self._redo.pop()
        self._apply_changes(changes, undo=False)
        self._history.append(changes)
        self.status("已重做：" + self._describe(changes), "ok")
        return "break"

    def _apply_changes(self, changes, undo):
        params = [c for c in changes if c[0] == "__param__"]
        if params:                                         # 一般設定：先切到那個功能（看得到改了什麼）
            cur, a = self.current[self.category], self._analysis_by_store(params[0][1], params[0][2])
            if a is not None and not (cur.store_key == params[0][1] and any(q.key == params[0][2] for q in cur.params)):
                # v2.142.0：線性化、轉折點、Ic 擬合共用設定，現在這一頁就有那個參數 → 留在這一頁（以前會跳到「線性化」）
                from .guide import goto_feature
                goto_feature(self, a.name)
        self._undoing = True
        try:
            tags = {c[2]: c[3] if undo else c[4] for c in changes if c[0] == "__relabel__"}
            if tags:                                         # v2.180.0：✎ 改標籤（好幾筆一起換回去，只存一次檔）
                from .label_ui import change
                change(self, tags, record=False)
            for c in (reversed(changes) if undo else changes):
                if c[0] == "__relabel__":
                    continue
                if c[0] == "__param__":
                    _, store, key, old, new = c
                    var = self.param_vars.get(store, {}).get(key)
                    if var is not None:
                        var.set(old if undo else new)
                elif c[0] == "__note__":
                    old_js, new_js = (c[4], c[3]) if undo else (c[3], c[4])
                    self._apply_note_change(c[2], old_js, new_js)
                elif c[0] == "__mark__":
                    self.set_run_marks({c[2]: c[3] if undo else c[4]}, record=False)
                elif c[0] == "__stags__":
                    try:
                        from ..core import sampletags as STG
                        STG.set_tags(c[2], json.loads(c[3] if undo else c[4]) or [], by="LowTempAnalysis")
                        self._fill_tree()
                    except (ValueError, TypeError, OSError):
                        pass
                elif c[0] == "__tags__":
                    try:
                        self.set_run_tags({c[2]: json.loads(c[3] if undo else c[4]) or []}, record=False)
                    except (ValueError, TypeError):
                        pass
                elif c[0] == "__pipe__":
                    try:
                        self.set_pipeline(json.loads(c[3] if undo else c[4]), record=False)
                    except (ValueError, TypeError):
                        pass
                elif c[0] == "__lockinamp__":
                    try:
                        self._lockin_amp = {int(k): float(v) for k, v in (json.loads(c[3] if undo else c[4]) or {}).items()}
                    except (ValueError, TypeError):
                        pass
                    self._apply_gate_roles()
                elif c[0] == "__spikes__":
                    try:
                        self.set_spikes_store(json.loads(c[3] if undo else c[4]), record=False)
                    except (ValueError, TypeError):
                        pass
                elif c[0] == "__side__":
                    from . import side_ui
                    side_ui.restore(self, c[3] if undo else c[4])
                elif c[0] == "__gatecal__":
                    try:
                        self._gatecal = json.loads(c[3] if undo else c[4]) or {}
                    except (ValueError, TypeError):
                        pass
                    self._apply_gate_roles()
                else:
                    st, key, rid, old, new = c
                    self._set_raw(st, key, rid, old if undo else new, record=False)
        finally:
            self._undoing = False
        if params:
            self._refresh_active()
        self._save_per_run()
        self._refresh_item_table()
        self._update_undo_buttons()
        self._schedule_plot(delay=30)

    def _update_undo_buttons(self):
        for name, stack in (("sb_undo", self._history), ("sb_redo", self._redo)):
            lab = getattr(self, name, None)
            if lab is not None:
                try:
                    lab.configure(fg=T.ACCENTS[self.category]["text"] if stack else T.FAINT)
                except (tk.TclError, KeyError):
                    pass
        for name, stack in (("undo_btn", self._history), ("redo_btn", self._redo)):
            b = getattr(self, name, None)
            if b is None:
                continue
            try:
                b.configure(state="normal" if stack else "disabled")
            except tk.TclError:
                pass

    def _build_item_table(self, a, row):
        acc = T.ACCENTS[self.category]
        head = tk.Frame(self.param_frame, bg=T.CARD)
        head.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 2))
        tk.Label(head, text="▤ 逐筆設定", bg=T.CARD, fg=acc["text"], font=T.font(10, "bold")).pack(side="left")
        ttk.Button(head, text="清除選取 run 的設定", style="Small.TButton",
                   command=self._clear_item_values).pack(side="right")
        self.redo_btn = ttk.Button(head, text="↷ 重做", style="Small.TButton", command=self.redo)
        self.redo_btn.pack(side="right", padx=(0, 4))
        self.undo_btn = ttk.Button(head, text="↶ 復原", style="Small.TButton", command=self.undo)
        self.undo_btn.pack(side="right", padx=(0, 4))
        self._update_undo_buttons()
        tk.Label(self.param_frame, text="雙擊格子修改，按 Enter 確定；清空 = 用預設（括號內）。"
                 "有個別設定的列會變色，也可以在圖上直接拖曳標記。",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8), wraplength=T.px(410), justify="left",
                 anchor="w").grid(row=row + 1, column=0, columnspan=2, sticky="w")
        cols = ["run", "T"] + [q.key for q in a.per_item_params]
        tr = ttk.Treeview(self.param_frame, columns=cols, show="headings", height=6, selectmode="browse")
        tr.heading("run", text="run")
        tr.heading("T", text="T (K)")
        tr.column("run", width=T.px(46), anchor="e", stretch=False)
        tr.column("T", width=T.px(46), anchor="e", stretch=False)
        for q in a.per_item_params:
            tr.heading(q.key, text=q.label)
            tr.column(q.key, width=T.px(96 if q.kind != "text" else 130), anchor="e" if q.kind != "text" else "w")
        tr.tag_configure("manual", foreground=acc["text"], background=acc["soft"])
        self.item_hint = tk.Label(self.param_frame, text="", bg=acc["main"], fg=acc.get("on", "white"),
                                  font=T.font(9, "bold"), anchor="w", padx=8, pady=3)
        tr.grid(row=row + 2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        if len(a.per_item_params) > 3:                 # 欄位多時可以左右捲動
            xsb = ttk.Scrollbar(self.param_frame, orient="horizontal", command=tr.xview)
            tr.configure(xscrollcommand=xsb.set)
            xsb.grid(row=row + 3, column=0, columnspan=2, sticky="ew")
            for q in a.per_item_params:
                tr.column(q.key, stretch=False)
        fillable = [q for q in a.per_item_params if q.fillable]
        if fillable:                                     # 一次填：−20:10:20 → 由上往下填進每一筆
            fb = tk.Frame(self.param_frame, bg=T.CARD)
            fb.grid(row=row + 4, column=0, columnspan=2, sticky="ew", pady=(4, 0))
            tk.Label(fb, text="⇶ 一次填", bg=T.CARD, fg=acc["text"], font=T.font(9, "bold")).pack(side="left")
            self._fill_key = tk.StringVar(value=fillable[0].key)
            if len(fillable) > 1:
                labels = {q.label: q.key for q in fillable}
                cb = ttk.Combobox(fb, values=list(labels), state="readonly", width=12)
                cb.set(fillable[0].label)
                cb.bind("<<ComboboxSelected>>", lambda e, c=cb, m=labels: self._fill_key.set(m[c.get()]))
                cb.pack(side="left", padx=(4, 0))
            self._fill_entry = ttk.Entry(fb, width=14)
            self._fill_entry.pack(side="left", padx=4, fill="x", expand=True)
            self._fill_entry.bind("<Return>", lambda e: self._fill_from_entry())
            self._fill_entry.bind("<KP_Enter>", lambda e: self._fill_from_entry())
            ttk.Button(fb, text="填入", style="Small.TButton", command=self._fill_from_entry).pack(side="left")
            if a.item_defaults is not None:                # 括號裡的預設值（例如名稱讀到的 BG=-20V）一次帶進來，再改
                bt = ttk.Button(fb, text="⇩ 從名稱帶入", style="Small.TButton",
                                command=lambda: self.fill_from_defaults(self._fill_key.get()))
                bt.pack(side="left", padx=(4, 0))
                Tooltip(bt, "表格裡灰色括號的值（例如從名稱讀到的另一閘極電壓）一次填進去，之後可以再逐格修改；Ctrl+Z 復原")
            tip = ("由上往下依序填進表格的每一筆：−20:10:20 = 起點:間距:終點；−20:10 = 起點:間距（自動補滿）；"
                   "−20, 0, 20 = 逐一；只填一個數字 = 全部一樣。可以 Ctrl+Z 復原")
            Tooltip(self._fill_entry, tip)
            tk.Label(self.param_frame, text="例：−20:10:20（起點:間距:終點）、−20:10（補滿）、−20, 0, 20", bg=T.CARD,
                     fg=T.NOTE, font=T.font(8), anchor="w").grid(row=row + 5, column=0, columnspan=2, sticky="w")
        self._item_hint_row = row + 6
        tr.bind("<Double-1>", self._edit_item_cell)
        tr.bind("<<TreeviewSelect>>", lambda e: self._on_item_row_select())
        tips = [f"{q.label}：{q.tip}" for q in a.per_item_params if q.tip]
        if tips:
            tk.Label(self.param_frame, text="↳ " + "　".join(tips), bg=T.CARD, fg=T.NOTE, font=T.font(8),
                     wraplength=T.px(410), justify="left", anchor="w").grid(row=row + 7, column=0, columnspan=2, sticky="w")
        self.item_tree = tr
        self._item_cols = cols
        self._refresh_item_table()

    def _refresh_item_table(self):
        tr = getattr(self, "item_tree", None)
        if tr is None or getattr(self, "_params_hold", False):          # 換種類途中：這張表還是上一種的，等參數區建好會重填
            return
        a = self.current[self.category]
        tr.delete(*tr.get_children())
        store = self.per_run.get(a.store_key, {})
        infos = self._selected_infos()
        if self.cache is not None and any(i.run_id not in self.cache for i in infos):
            # 資料還在背景讀（例如剛選了 60 筆）：先列 run 與溫度，不在這裡同步讀檔（以前會卡住畫面）；
            # 讀完畫圖時會再更新一次，括號裡的預設值那時才出現
            infos.sort(key=self._run_sort_key())
            for info in (infos if a.multi else infos[:1]):
                vals = [info.run_id, f"{info.T_K:g}" if info.T_K is not None else ""]
                vals += [store.get(q.key, {}).get(info.run_id, "") for q in a.per_item_params]
                tr.insert("", "end", iid=str(info.run_id), values=vals)
            tr.configure(height=max(1, min(len(infos), 8)))
            return
        try:
            items = self._items()
        except Exception:
            items = []
        items = a.use(items)
        defaults = {}
        if a.item_defaults and items:
            try:
                defaults = a.item_defaults(items, self._params(per_item=False))
            except Exception:
                defaults = {}
        for it in items:
            vals, manual = [it.run_id, f"{it.T:g}" if it.T is not None else ""], False
            for q in a.per_item_params:
                v = store.get(q.key, {}).get(it.run_id)
                if v is not None:
                    vals.append(v)
                    manual = True
                else:
                    dv = defaults.get(it.run_id, {}).get(q.key, "")
                    vals.append(f"({dv:g})" if isinstance(dv, (int, float)) else (f"({dv})" if dv else ""))
            tr.insert("", "end", iid=str(it.run_id), values=vals, tags=("manual",) if manual else ())
        tr.configure(height=max(1, min(len(items), 8)))
        hl = getattr(self, "_hl_run", None)
        if hl is not None and tr.exists(str(hl)):
            tr.selection_set(str(hl))
            tr.see(str(hl))

    # ---------------------------------------------------------------- 正在設定哪一筆
    def _on_item_row_select(self):
        tr = getattr(self, "item_tree", None)
        sel = tr.selection() if tr is not None else ()
        if not sel:
            self._hl_run = None
            try:
                self.item_hint.grid_remove()
            except (tk.TclError, AttributeError):
                pass
            self._clear_item_highlight()
            return
        rid = int(sel[0])
        it = next((x for x in self.last_items if x.run_id == rid), None)
        Tt = f" · {fmt_T(it.T)}" if it is not None and it.T is not None else ""
        self._hl_run = rid
        self.item_hint.configure(text=f"✎ 正在設定：run {rid}{Tt}　（圖上用粗線標出，其他資料變淡；Esc 取消）")
        self.item_hint.grid(row=self._item_hint_row, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        tr.bind("<Escape>", lambda e: tr.selection_remove(tr.selection()))
        self._highlight_item(rid)
        self.status(f"正在設定 run {rid}{Tt}：雙擊表格修改，或在圖上拖曳這筆的標記", "info")

    def _clear_item_highlight(self, redraw=True):
        orig = getattr(self, "_hl_orig", None) or {}
        for art, (lw, alpha, z, ms) in orig.items():
            try:
                art.set_linewidth(lw)
                art.set_alpha(alpha)
                art.set_zorder(z)
                if ms is not None:
                    art.set_markersize(ms)
            except Exception:
                _swallowed()
        self._hl_orig = {}
        try:
            self.text.tag_remove("hl", "1.0", "end")
        except (tk.TclError, AttributeError):
            pass
        if redraw and orig:
            self.canvas.draw_idle()

    def _highlight_item(self, rid):
        self._clear_item_highlight(redraw=False)
        by_label = {it.label: it.run_id for it in self.last_items}
        orig = {}
        for ax in self.fig.axes:
            for ln in ax.lines:
                spec = getattr(ln, "lta_drag", None)
                owner = by_label.get(getattr(ln, "lta_owner_label", None) or ln.get_label())
                if owner is None and spec is not None:
                    owner = self._drag_spec(ln).run_id
                if owner is None:
                    continue
                orig[ln] = (ln.get_linewidth(), ln.get_alpha(), ln.get_zorder(),
                            ln.get_markersize() if spec is not None else None)
                if owner == rid:
                    ln.set_linewidth(ln.get_linewidth() * 2.2)
                    ln.set_zorder(ln.get_zorder() + 20)
                    ln.set_alpha(1.0)
                    if spec is not None:
                        ln.set_markersize(ln.get_markersize() * 1.5)
                else:
                    ln.set_alpha(0.22)
        self._hl_orig = orig
        try:
            acc = T.ACCENTS[self.category]
            self.text.tag_configure("hl", background=acc["soft"], foreground=acc["text"])
            pat = re.compile(rf"(^|\s|run\s+){rid}(\s|$|\))")
            for k, line in enumerate(self.text.get("1.0", "end").splitlines(), 1):
                if pat.search(line[:40]):
                    self.text.tag_add("hl", f"{k}.0", f"{k}.end")
        except (tk.TclError, AttributeError):
            pass
        self.canvas.draw_idle()

    def _edit_item_cell(self, event):
        tr = self.item_tree
        row, col = tr.identify_row(event.y), tr.identify_column(event.x)
        if not row or not col:
            return
        idx = int(col.replace("#", "")) - 1
        if idx < 2:
            return
        # v2.149.0：欄位照「這張表自己」的，不用 self._item_cols——切到別的功能再切回來時參數區是拿留著的那一份（_panel_cache），
        # _item_cols 還是最後建的那張表的（別的功能）：格子改完按 Enter 沒反應、背後丟 StopIteration（使用者 2026-12-25 的錯誤記錄）。
        cols = [str(c) for c in tr["columns"]]
        if idx >= len(cols):
            return
        key = cols[idx]
        bbox = tr.bbox(row, col)
        if not bbox:
            return
        x, y, w, h = bbox
        a = self.current[self.category]
        if not any(q.key == key for q in a.per_item_params):
            self.status("這一欄現在不能改（表格和目前的功能對不上）：按 F5 重新整理再試", "warn")
            return
        cur = self.per_run.get(a.store_key, {}).get(key, {}).get(int(row), "")
        ent = ttk.Entry(tr)
        ent.insert(0, cur)
        ent.select_range(0, "end")
        ent.place(x=x, y=y, width=max(w, 80), height=h)
        ent.focus_set()
        done = {"v": False}

        def commit(_=None):
            if done["v"]:
                return
            done["v"] = True
            val = ent.get()
            ent.destroy()
            prm = next((q for q in a.per_item_params if q.key == key), None)
            if prm is None:
                return
            if val.strip():
                try:
                    prm.parse(val)
                except ValueError as e:
                    self.status(str(e), "error")
                    return
            self.set_item_value(key, int(row), val)
            self._schedule_plot(delay=100)

        def cancel(_=None):
            done["v"] = True
            ent.destroy()
        ent.bind("<Return>", commit)
        ent.bind("<KP_Enter>", commit)
        ent.bind("<FocusOut>", commit)
        ent.bind("<Escape>", cancel)

    def focus_fill_series(self):
        ent = getattr(self, "_fill_entry", None)
        try:
            if ent is not None and getattr(self, "item_tree", None) is not None and ent.winfo_exists():
                ent.focus_set()
                self.status("一次填：例如 −20:10:20（起點:間距:終點），按 Enter 由上往下填進每一筆", "info")
                return
        except tk.TclError:
            pass
        self.status("這個功能沒有逐筆設定表（例如 R vs Vg 多筆、曲線平移、TLM 間距才有）", "warn")

    def _fill_from_entry(self):
        ent = getattr(self, "_fill_entry", None)
        if ent is None or self._fill_key is None:
            return
        self.fill_item_series(self._fill_key.get(), ent.get())

    def fill_from_defaults(self, key):
        """逐筆設定表：括號裡的預設值（item_defaults，例如從名稱讀到的電壓）全部填成正式的值，方便在這個基礎上修改。"""
        a = self.current[self.category]
        prm = next((q for q in a.per_item_params if q.key == key), None)
        if prm is None or a.item_defaults is None:
            return None
        try:
            items = self._items()
        except Exception:
            items = []
        items = a.use(items)
        try:
            defaults = a.item_defaults(items, self._params(per_item=False)) if items else {}
        except Exception:
            defaults = {}
        tr = getattr(self, "item_tree", None)
        order = [int(i) for i in tr.get_children()] if tr is not None else [it.run_id for it in items]
        got = {}
        for rid in order:
            dv = (defaults.get(rid) or {}).get(key, "")
            if dv not in ("", None):
                got[rid] = f"{dv:g}" if isinstance(dv, (int, float)) else str(dv)
        if not got:
            self.status(f"「{prm.label}」：名稱裡讀不到可以帶入的值（用上面的「⇶ 一次填」或逐格填）", "warn")
            return None
        self._begin_group()
        for rid, v in got.items():
            self._set_raw(a.store_key, key, rid, v)
        self._end_group()
        self._save_per_run()
        self._refresh_item_table()
        self._schedule_plot(delay=100)
        miss = len(order) - len(got)
        self.status(f"「{prm.label}」從名稱帶入 {len(got)} 筆" + (f"（{miss} 筆名稱裡沒有，還是空的）" if miss else "")
                    + "；可以再逐格修改，Ctrl+Z 復原", "ok")
        return got

    def fill_item_series(self, key, text):
        """逐筆設定表一次填（由上往下）：'−20:10:20'、'−20:10'、'−20, 0, 20'、'5'。回傳填進去的 {run_id: 值}；格式錯 → None。"""
        from ..core.registry import series_values
        a = self.current[self.category]
        prm = next((q for q in a.per_item_params if q.key == key), None)
        if prm is None:
            return None
        tr = getattr(self, "item_tree", None)
        rids = [int(i) for i in tr.get_children()] if tr is not None else []
        if not rids:
            rids = [it.run_id for it in a.use(self._items())]
        try:
            vals = series_values(text, len(rids))
            for v in vals:
                prm.parse(v)
        except ValueError as e:
            self.status(f"一次填：{e}", "error")
            return None
        self._begin_group()
        for rid, v in zip(rids, vals):
            self._set_raw(a.store_key, key, rid, v)
        self._end_group()
        self._save_per_run()
        self._refresh_item_table()
        self._schedule_plot(delay=100)
        shown = "、".join(f"{r}→{v}" for r, v in list(zip(rids, vals))[:6]) + ("…" if len(rids) > 6 else "")
        self.status(f"「{prm.label}」填了 {len(rids)} 筆：{shown}（Ctrl+Z 復原）", "ok")
        return dict(zip(rids, vals))

    def _clear_item_values(self):
        a = self.current[self.category]
        ids = {int(i) for i in self.tree.selection()}
        own = {q.key for q in a.per_item_params}
        self._begin_group()
        for key, vals in list(self.per_run.get(a.store_key, {}).items()):
            if key not in own:
                continue
            for rid in list(vals):
                if rid in ids:
                    self._set_raw(a.store_key, key, rid, "")
        self._end_group()
        self._save_per_run()
        self._refresh_item_table()
        self._schedule_plot(delay=100)

    # ---------------------------------------------------------------- 圖上拖曳
    def _collect_draggables(self):
        self._draggables = [ln for ax in self.fig.axes for ln in ax.lines if hasattr(ln, "lta_drag")]
        if getattr(self, "_nudge", None):                    # 換成新的圖了：選起來的圈照新的位置放
            self.root.after_idle(lambda: nudge.ring(self))

    def _near_draggable(self, event):
        if event.inaxes is None or not self._draggables:
            return None
        best = None
        for ln in self._draggables:
            if ln.axes is not event.inaxes:
                continue
            xd, yd = ln.get_xdata(), ln.get_ydata()
            if ln.get_transform() is ln.axes.transData:          # 標記點
                px, py = ln.axes.transData.transform((float(xd[0]), float(yd[0])))
                d = ((px - event.x) ** 2 + (py - event.y) ** 2) ** 0.5
            else:                                                # axvline
                px = ln.axes.transData.transform((float(xd[0]), 0))[0]
                d = abs(px - event.x)
            if d <= 9 and (best is None or d < best[0]):
                best = (d, ln)
        return best[1] if best else None

    @staticmethod
    def _drag_spec(ln):
        """把舊寫法 (key, run_id) 統一成 Drag。"""
        tag = ln.lta_drag
        if isinstance(tag, Drag):
            return tag
        key, rid = tag
        return Drag(key, rid)

    # ---------------------------------------------------------------- 點兩下標籤直接改名（X / Y / Z 軸、色條、標題）
    LABEL_NAMES = {"title": "標題", "xlabel": "X 軸標籤", "ylabel": "Y 軸標籤", "zlabel": "Z 軸標籤", "suptitle": "整張圖的標題"}

    def _label_at(self, event, near_axis=True):
        """滑鼠底下的標籤：回傳 (軸序號或 None, 鍵, Text)；鍵 = title / xlabel / ylabel / zlabel / suptitle。
        near_axis：標籤是空的（或被藏起來）時，點軸旁邊（刻度數字那一帶）也算那一軸的標籤。"""
        if event.x is None or event.y is None:
            return None
        try:
            r = self.canvas.get_renderer()
        except Exception:
            return None
        pad = 4
        cands = []
        sup = getattr(self.fig, "_suptitle", None)
        if sup is not None and sup.get_visible() and sup.get_text():
            cands.append((None, "suptitle", sup))
        cbars = ST.colorbar_axes(self.fig)
        axes = self._label_axes()
        for k, ax in enumerate(axes):
            if not ax.get_visible():                         # 摺起來的子圖：點不到它的標籤
                continue
            parts = [("title", ax.title), ("xlabel", ax.xaxis.label), ("ylabel", ax.yaxis.label)]
            if getattr(ax, "name", "") == "3d":
                parts.append(("zlabel", ax.zaxis.label))
            for key, t in parts:
                cands.append((k, key, t))
        for k, key, t in cands:
            try:
                if not t.get_visible() or not t.get_text():
                    continue
                bb = t.get_window_extent(r)
            except Exception:
                continue
            if bb.x0 - pad <= event.x <= bb.x1 + pad and bb.y0 - pad <= event.y <= bb.y1 + pad:
                return k, key, t
        if not near_axis or event.inaxes is not None:
            return None
        gap = 55
        for k, ax in enumerate(axes):                          # 標籤是空的：點軸旁邊的空白
            if getattr(ax, "name", "") == "3d" or not ax.get_visible():
                continue
            b = ax.bbox
            if ax in cbars:
                if b.x1 < event.x <= b.x1 + gap and b.y0 <= event.y <= b.y1:
                    return k, "ylabel", ax.yaxis.label
                continue
            if b.x0 - gap <= event.x < b.x0 and b.y0 <= event.y <= b.y1:
                return k, "ylabel", ax.yaxis.label
            if b.y0 - gap <= event.y < b.y0 and b.x0 <= event.x <= b.x1:
                return k, "xlabel", ax.xaxis.label
        return None

    def _legend_text_at(self, event):
        """滑鼠底下的圖例項目 → (legend, ax, 序號, Text, 原本的名字) 或 None。"""
        hit = self._legend_at(event)
        if hit is None:
            return None
        leg, ax = hit
        axes = self._label_axes()
        for t, h in zip(leg.get_texts(), self._legend_handles(leg)):
            try:
                if t.get_window_extent().contains(event.x, event.y) or h.get_window_extent().contains(event.x, event.y):
                    return leg, ax, (axes.index(ax) if ax in axes else None), t, getattr(t, "lta_orig", t.get_text())
            except Exception:
                continue
        return None

    def _legend_title_at(self, event):
        """滑鼠底下的圖例標題 → (legend, ax, 軸序號) 或 None。"""
        hit = self._legend_at(event)
        if hit is None:
            return None
        leg, ax = hit
        t = leg.get_title()
        try:
            if t.get_text() and t.get_visible() and t.get_window_extent().contains(event.x, event.y):
                axes = self._label_axes()
                return leg, ax, (axes.index(ax) if ax in axes else None)
        except Exception:
            _swallowed()
        return None

    def set_legend_title(self, k, value):
        """第 k 張圖的圖例標題改成 value（空白 = 恢復自動）；記在這個功能。圖例重畫（例如切線圖加一條線）也照這個名字。"""
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        d = dict(ov.get("legend_title") or {})
        if value:
            d[str(k)] = value
        else:
            d.pop(str(k), None)
        if d:
            ov["legend_title"] = d
        else:
            ov.pop("legend_title", None)
        self._save_per_run()
        if value:
            self._apply_legend_titles(ov)
            self._relayout_next()
            self.canvas.draw_idle()
        else:
            self.plot()

    def _apply_legend_titles(self, ov):
        axes = self._label_axes()
        for idx, title in (ov.get("legend_title") or {}).items():
            k = int(idx)
            if k >= len(axes) or not title:
                continue
            axes[k]._lta_leg_title = self._label_value(title)      # 功能之後重畫圖例（切線加一條）時用這個
            leg = axes[k].get_legend()
            if leg is not None:
                leg.set_title(axes[k]._lta_leg_title, prop=leg.get_title().get_fontproperties())

    def _rename_legend_title(self, lt):
        """小視窗改圖例的標題（空白 = 恢復自動）。"""
        leg, ax, k = lt
        if k is None:
            return None
        a = self.current[self.category]
        saved = ((self.labels.get(a.name) or {}).get("legend_title") or {}).get(str(k), "")
        win = tk.Toplevel(self.root)
        win.title("改圖例的標題")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        tk.Label(win, text=f"✎ 圖例的標題（第 {k + 1} 張圖）", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        var = tk.StringVar(value=saved or leg.get_title().get_text())
        ent = ttk.Entry(win, textvariable=var, width=44, font=T.font(11))
        ent.pack(fill="x", padx=12)
        tk.Label(win, text="這個功能的這張圖都用這個名字；可以用 $...$ 寫數學式，例如 $dV/dI$ @ $B_\\perp$ (mT)", bg=T.CARD, fg=T.NOTE,
                 font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(4, 0))
        err = tk.Label(win, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), justify="left", anchor="w")
        err.pack(fill="x", padx=12)

        def ok(e=None, value=None):
            from ..core import mathsafe as MS
            v = var.get().strip() if value is None else value
            if not MS.ok(v):
                err.configure(text=f"⚠ 這個數學式看不懂。{MS.HINT}")
                return "break"
            win.destroy()
            self.set_legend_title(k, v)
            self.status(f"圖例的標題已改成「{v}」" if v else "圖例的標題已恢復自動", "ok")
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="恢復自動", style="Ghost.TButton", command=lambda: ok(value="")).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        ent.bind("<Return>", ok)
        win.bind("<Escape>", lambda e: win.destroy())
        ent.focus_set()
        ent.icursor("end")
        win._ok, win._var = ok, var
        self._rename_win = win
        return win

    def _rename_legend(self, lh):
        """點兩下圖例的一項：改這一筆資料的名字（所有圖都用）或只改這張圖的圖例。"""
        leg, ax, k, t, orig = lh
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        last = getattr(self, "_last_leg_toggle", None)        # 點兩下比較慢、第一下的隱藏已經做了 → 還原
        if last and time.time() - last[0] < 0.6 and last[2] == orig:
            hidden = ov.setdefault("hidden", {}).setdefault(last[1], [])
            from . import legendhide as LH
            LH.toggle(hidden, orig)
            self._apply_hidden(last[3], hidden)
            self._save_per_run()
            self._last_leg_toggle = None
        rid = None
        try:
            for it in self._items():
                if it.label == orig:
                    rid = it.run_id
                    break
        except Exception:
            rid = None
        win = tk.Toplevel(self.root)
        win.title("改圖例名稱")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        tk.Label(win, text=f"✎ 圖例：{orig}", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        var = tk.StringVar(value=t.get_text())
        ent = ttk.Entry(win, textvariable=var, width=44, font=T.font(11))
        ent.pack(fill="x", padx=12)
        scope = tk.StringVar(value="run" if rid is not None else "plot")
        if rid is not None:
            ttk.Radiobutton(win, text=f"這筆資料（run {rid}）在所有圖都用這個名字（曲線、微分、疊圖、曲線旁標字…）",
                            value="run", variable=scope).pack(anchor="w", padx=12, pady=(6, 0))
        ttk.Radiobutton(win, text="只改這張圖的圖例", value="plot", variable=scope).pack(anchor="w", padx=12)
        tk.Label(win, text="可以用 $...$ 寫數學式，例如 $V_g$ = 10 V；空白 + 確定 = 恢復自動",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(anchor="w", padx=12, pady=(4, 0))

        lerr = tk.Label(win, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), justify="left", anchor="w")
        lerr.pack(fill="x", padx=12)

        def ok(e=None, value=None):
            from ..core import mathsafe as MS
            v = var.get().strip() if value is None else value
            if not MS.ok(v):                     # 數學式寫錯：不存，說怎麼改
                lerr.configure(text=f"⚠ 這個數學式看不懂。{MS.HINT}")
                return "break"
            if scope.get() == "run" and rid is not None:
                if v:
                    self.run_labels[rid] = v
                else:
                    self.run_labels.pop(rid, None)
            else:
                names = ov.setdefault("legend_names", {}).setdefault(str(k), {})
                if v:
                    names[orig] = v
                else:
                    names.pop(orig, None)
            self._save_per_run()
            win.destroy()
            self.plot()
            self.status(f"圖例「{orig}」→「{v}」" + ("（這筆資料在所有圖都用）" if scope.get() == "run" and rid is not None else "")
                        if v else f"圖例「{orig}」已恢復自動", "ok")

        def auto():
            if rid is not None:
                self.run_labels.pop(rid, None)
            ((ov.get("legend_names") or {}).get(str(k)) or {}).pop(orig, None)
            ok(value="")
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="恢復自動", style="Ghost.TButton", command=auto).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        ent.bind("<Return>", ok)
        win.bind("<Escape>", lambda e: win.destroy())
        try:
            win.update_idletasks()
            x = self.root.winfo_pointerx() - win.winfo_reqwidth() // 2
            y = self.root.winfo_pointery() - win.winfo_reqheight() - 10
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            win.geometry(f"+{min(max(x, 0), sw - win.winfo_reqwidth())}+{min(max(y, 0), sh - win.winfo_reqheight())}")
        except Exception:
            _swallowed()
        ent.focus_set()
        ent.select_range(0, "end")
        win._ok, win._var, win._scope, win._auto = ok, var, scope, auto
        self._rename_win = win
        return win

    def _label_tip(self, event):
        """滑鼠停在軸名稱、標題上：旁邊浮一個小字「✎ 點兩下改名」（v2.152.0；狀態列的提示太不顯眼，使用者不知道可以改）。
        event = None → 收起來。只是一個放在圖上的 Label，不重畫圖。"""
        lab = getattr(self, "_lab_tip", None)
        if event is None:
            if lab is not None and getattr(self, "_lab_tip_on", False):
                self._lab_tip_on = False
                try:
                    lab.place_forget()
                except tk.TclError:
                    pass
            return
        try:
            w = self.canvas.get_tk_widget()
            if lab is None:
                lab = self._lab_tip = tk.Label(w, text="✎ 點兩下改名", bg=T.TEXT, fg=T.CARD, font=T.font(8), padx=T.px(5), pady=T.px(1))
            h, ww = w.winfo_height(), w.winfo_width()
            x = min(max(int(event.x) + T.px(14), 0), max(ww - T.px(96), 0))
            y = min(max(h - int(event.y) + T.px(24), 0), max(h - T.px(22), 0))      # 放低一點：以前剛好蓋住圖例的字（v2.185.0）
            lab.place(x=x, y=y)
            lab.lift()
            self._lab_tip_on = True
        except (tk.TclError, TypeError, ValueError):
            pass

    def _rename_label(self, hit, event=None):
        """小視窗改一個標籤（只改這張圖，依資料庫、功能記住；空白 = 恢復自動、「-」= 不顯示）。"""
        k, key, text = hit
        a = self.current[self.category]
        ov = self.labels.setdefault(a.name, {})
        own = self._plot_labels(a)
        own_v = own.get("suptitle", "") if key == "suptitle" else (((own.get("axes") or {}).get(str(k)) or {}).get(key, ""))
        saved = own_v or (ov.get("suptitle", "") if key == "suptitle" else
                          ((ov.get("axes") or {}).get(str(k), {}) or {}).get(key, ""))
        win = tk.Toplevel(self.root)
        win.title("改標籤名稱")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        what = self.LABEL_NAMES.get(key, key) + ("" if k is None else f"（第 {k + 1} 張圖）")
        tk.Label(win, text=f"✎ {what}", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        from ..core.mathsafe import original
        var = tk.StringVar(value=saved or (self.title_without_tags(original(text)) if key == "suptitle" else original(text)))      # 舊 matplotlib 換成 $^{+}$ 的：寫原本的 I⁺
        ent = ttk.Entry(win, textvariable=var, width=44, font=T.font(11))
        ent.pack(fill="x", padx=12)
        scope = tk.StringVar(value="plot" if own_v else self.label_scope())
        t_plot, t_ana = self._scope_text(a)
        for val, txt in (("plot", t_plot), ("analysis", t_ana)):
            ttk.Radiobutton(win, text=txt, value=val, variable=scope).pack(anchor="w", padx=12, pady=(4 if val == "plot" else 0, 0))
        tk.Label(win, text="可以用 $...$ 寫數學式，例如 $dI_{ds}/dV_g$ (nS)、$V_{ds}$ (V)；「-」= 不顯示\n"
                 "所有圖裡同一個參數一起改名（例如 appl_TG 都叫 V_BG）：用「✎ 軸名稱（所有圖）」",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(4, 0))

        def store(value):
            sc_ = scope.get()
            self._set_label_scope(sc_)
            if key == "suptitle":
                value = "" if value == self.auto_title() else value    # 和資料名稱一樣 = 沒改
            if sc_ == "plot":                         # 只有這張圖
                if value:
                    pl = self._plot_labels(a, create=True)
                    if key == "suptitle":
                        pl["suptitle"] = value
                    else:
                        pl.setdefault("axes", {}).setdefault(str(k), {})[key] = value
                else:
                    self._drop_plot_labels(a, keys=[key], k=k)
            else:                                     # 這個分析的所有圖（這張圖自己改過的這一個也改回跟著）
                if key == "suptitle":
                    ov["suptitle"] = value
                else:
                    d = ov.setdefault("axes", {}).setdefault(str(k), {})
                    if value:
                        d[key] = value
                    else:
                        d.pop(key, None)
                self._drop_plot_labels(a, keys=[key], k=k)
            self._save_per_run()

        err = tk.Label(win, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), justify="left", anchor="w")
        err.pack(fill="x", padx=12)

        def ok(e=None):
            from ..core import mathsafe as MS
            v = var.get().strip()
            if not MS.ok(v):                     # 數學式寫錯：不存（存了這個分析每一筆都畫不出來），說怎麼改
                err.configure(text=f"⚠ 這個數學式看不懂。{MS.HINT}")
                return "break"
            store(v)
            win.destroy()
            if v:
                try:
                    if key == "suptitle":
                        self.fig.suptitle(self._label_value(v))
                    else:
                        text.set_text(self._label_value(v))
                    self._relayout_next()
                    self.canvas.draw_idle()
                except Exception:
                    self.plot()
            else:
                self.plot()
            self.status(f"{what} 已改成「{v}」" if v else f"{what} 已恢復自動", "ok")

        def auto():
            var.set("")
            ok()
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="恢復自動", style="Ghost.TButton", command=auto).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        ttk.Button(bf, text="✎ 軸名稱（所有圖）", style="Ghost.TButton",
                   command=lambda: (win.destroy(), self.edit_gate_roles())).pack(side="left", padx=6)
        ent.bind("<Return>", ok)
        win.bind("<Escape>", lambda e: win.destroy())
        try:
            win.update_idletasks()
            x = self.root.winfo_pointerx() - win.winfo_reqwidth() // 2
            y = self.root.winfo_pointery() - win.winfo_reqheight() - 10
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            win.geometry(f"+{min(max(x, 0), sw - win.winfo_reqwidth())}+{min(max(y, 0), sh - win.winfo_reqheight())}")
        except Exception:
            _swallowed()
        ent.focus_set()
        ent.select_range(0, "end")
        win._ok, win._var, win._auto, win._err, win._scope = ok, var, auto, err, scope
        self._rename_win = win
        return win

    def _drag_press(self, event):
        if str(getattr(self.toolbar, "mode", "")):
            return
        if getattr(event, "dblclick", False) or event.button == 3:       # v2.153.0：圖例的標題（切線圖的「dV/dI @ B⊥ (mT)」那一行）點兩下／右鍵 → 改名
            lt = self._legend_title_at(event)
            if lt is not None and (event.button == 3 or event.button == 1):
                self._rename_legend_title(lt)
                return
        if event.button == 1 and getattr(event, "dblclick", False):      # 點兩下圖例的一項 → 改名
            lh = self._legend_text_at(event)
            if lh is not None:
                self._cancel_leg_toggle()                # 第一下的隱藏還沒做：取消（線不會消失）
                self._rename_legend(lh)
                return
        if event.button == 3:                            # 圖例的一項按右鍵 → 改名 / 隱藏選單
            lh = self._legend_text_at(event)
            if lh is not None:
                self._legend_menu(event, lh)
                return
            if event.inaxes is None:                     # v2.152.0：軸名稱、標題按右鍵 → 改名（以前只有點兩下，不容易發現）
                hit = self._label_at(event, near_axis=False)
                if hit is not None:
                    self._label_tip(None)
                    self._rename_label(hit, event)
                    return
        if event.button == 1 and getattr(event, "dblclick", False):      # 點兩下標籤 → 直接改名
            hit = self._label_at(event)
            if hit is not None:
                self._rename_label(hit, event)
                return
            if event.inaxes is not None and getattr(event.inaxes, "_colorbar", None) is not None:
                self.open_clim()                         # 在色條上點兩下 → 🎚 色階視窗
                return
            if event.inaxes is None:                     # 在圖的空白處（座標軸外）點兩下 → 專注模式
                self.toggle_focus()
                return
        if event.button == 1 and self._legend_press(event):
            return
        if event.button == 3:
            ln = self._near_draggable(event)
            if ln is not None and self._drag_spec(ln).menu:
                self._drag_menu(ln, event)
            return
        if event.button != 1:
            return
        if kinkmark.armed(self) and kinkmark.place(self, event):          # v2.156.0：「◆ 點一下指定轉折點」
            return
        if any(type(t).__name__ == "SpanTool" and event.inaxes in t.axes and (t._shift(event) or t._armed())
               for t in (getattr(self, "_tools", None) or [])):
            return                                       # v2.150.0：Shift + 拖曳（或按了「＋ 框…」）是在框範圍：不要順便抓到旁邊可以拖的點、框的邊
        ln = self._near_draggable(event)
        if ln is None:
            if getattr(self, "_nudge", None):
                nudge.clear(self)
            return
        spec = self._drag_spec(ln)
        lines = [l for l in self._draggables if l.axes is ln.axes and self._drag_spec(l).gid == spec.gid]
        self._drag = {"spec": spec, "v": None, "lines": lines, "bg": None}
        # blitting：先畫一張沒有被拖曳物件的背景，拖曳時只重畫被拖的點
        self.hover.paused = True
        self.hover._hide_all()
        try:
            for l in lines:
                l.set_animated(True)
            self.canvas.draw()
            self._drag["bg"] = self.canvas.copy_from_bbox(self.fig.bbox)
            self._drag_blit()
        except Exception:
            self._drag["bg"] = None

    def _drag_blit(self):
        d = self._drag
        if d is None or d["bg"] is None:
            self.canvas.draw_idle()
            return
        try:
            self.canvas.restore_region(d["bg"])
            for l in d["lines"]:
                l.axes.draw_artist(l)
            self.canvas.blit(self.fig.bbox)
        except Exception:
            d["bg"] = None
            self.canvas.draw_idle()

    def _end_drag_visuals(self, drag):
        for l in drag["lines"]:
            try:
                l.set_animated(False)
            except Exception:
                _swallowed()
        self.hover.paused = False

    def _drag_motion(self, event):
        if self._legdrag is not None:
            self._legend_motion(event)
            return
        if self._drag is None:
            near = self._near_draggable(event) if event.inaxes is not None else None
            cursor = ""
            now = time.time()
            over_label = False
            if near is None and event.inaxes is None and now - getattr(self, "_lab_probe_t", 0) > 0.08:
                self._lab_probe_t = now                      # 舊電腦：滑鼠移動時最多每 0.08 秒檢查一次
                over_label = self._label_at(event, near_axis=False) is not None
                self._over_label = over_label
            elif near is None and event.inaxes is None:
                over_label = getattr(self, "_over_label", False)
            if over_label:
                cursor = "xterm"                             # 滑鼠在標籤上：點兩下可以改名
                self.status("點兩下（或按右鍵）可以改這個標籤的名字（只改這張圖；所有圖一起改用「✎ 軸名稱」）", "info")
            self._label_tip(event if over_label else None)
            if near is not None:
                spec = self._drag_spec(near)
                cursor = "sb_v_double_arrow" if spec.axis == "y" else "sb_h_double_arrow"
                if spec.tip:
                    self.status(spec.tip, "info")
            try:
                self.canvas.get_tk_widget().configure(cursor=cursor)
            except Exception:
                _swallowed()
            return
        spec = self._drag["spec"]
        v = event.ydata if spec.axis == "y" else event.xdata
        if event.inaxes is None or v is None:
            return
        v = float(v)
        self._drag["v"] = v
        for ln in self._drag["lines"]:
            if spec.axis == "y":
                ln.set_ydata([v] * len(ln.get_ydata()))
            else:
                ln.set_xdata([v] * len(ln.get_xdata()))
        self._drag_blit()

    def _current_item_text(self, key, rid):
        a = self.current[self.category]
        return self.per_run.get(a.store_key, {}).get(key, {}).get(int(rid), "")

    def _drag_release(self, event):
        if self._legdrag is not None:
            self._legend_release(event)
            return
        if self._drag is None:
            return
        drag, self._drag = self._drag, None
        self._end_drag_visuals(drag)
        if drag["v"] is None:                            # 點一下沒有拖 → 選起來，用方向鍵微調
            self.canvas.draw_idle()
            nudge.select(self, drag["lines"][0])
            return
        nudge.clear(self)
        self.apply_drag(drag["spec"], drag["v"])

    def apply_drag(self, spec, v, delay=50):
        """圖上的點移到 v（拖曳、方向鍵共用）：寫進逐筆設定、重畫。回傳有沒有成功。"""
        try:
            new = spec.value(v, self._current_item_text(spec.key, spec.run_id)) if spec.value else f"{v:.4g}"
        except Exception as e:
            self.status(f"無法設定：{e}", "error")
            self._schedule_plot(delay=50)
            return False
        self._drag_write(spec, new)
        if isinstance(new, dict):
            self.status(f"{spec.tip.split('：')[0] or f'run {spec.run_id}'}：改好了（Ctrl+Z 復原）", "ok")
            self._schedule_plot(delay=delay)
            return True
        self.status(f"run {spec.run_id}：{new if spec.value else f'{spec.key} = {new}'}"
                    + ("　（自動找到的線已經固定下來，名稱、條數不會再變）" if spec.also else ""), "ok")
        self._schedule_plot(delay=delay)
        return True

    def _drag_write(self, spec, new):
        """寫逐筆設定；這一點要一起改的參數（Drag.also）算同一步 Ctrl+Z。"""
        self._begin_group()
        try:
            if spec.also:
                self.set_params(spec.also)
            if isinstance(new, dict):                    # 改一般的參數（描邊移過的點…）：照現在的文字改，不蓋掉別的點
                self.set_params({k: (f(self.current_param(k) or "") if callable(f) else f) for k, f in new.items()})
                return
            self.set_item_value(spec.key, spec.run_id, new)
        finally:
            self._end_group()

    def _drag_menu(self, ln, event):
        spec = self._drag_spec(ln)
        menu = tk.Menu(self.root, tearoff=0)

        def run(fn):
            try:
                new = fn(self._current_item_text(spec.key, spec.run_id))
            except Exception as e:
                self.status(f"無法設定：{e}", "error")
                return
            self._drag_write(spec, new)
            self._schedule_plot(delay=50)
        for label, fn in spec.menu:
            menu.add_command(label=label, command=lambda f=fn: run(f))
        ge = getattr(event, "guiEvent", None)
        try:
            x, y = (ge.x_root, ge.y_root) if ge is not None and hasattr(ge, "x_root") else self.root.winfo_pointerxy()
        except Exception:
            x, y = self.root.winfo_rootx() + 200, self.root.winfo_rooty() + 200
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    # ---------------------------------------------------------------- 同溫度留一筆
    DEDUP_RULES = [("保留 run 號最小的（最早量的）", "first"), ("保留 run 號最大的（最新的）", "last"),
                   ("保留點數最多的", "most")]

    def _dedup_menu(self, widget):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="選取的資料裡，同一個溫度、同一組接點只保留一筆：", state="disabled")
        last = self.gui_settings.get("dedup_rule", "first")
        for label, rule in self.DEDUP_RULES:
            m.add_command(label=("✓ " if rule == last else "　") + label, command=lambda r=rule: self.dedup_selection(r))
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def dedup_selection(self, rule="first"):
        """同一溫度（且同接點、同量測種類、同掃描方向）選到多筆時，只留一筆。"""
        infos = self._selected_infos()
        groups = {}
        for r in infos:
            if r.T_K is None:
                continue
            key = (round(r.T_K, 4), r.contacts, r.kind, r.mode, r.sweep, r.is_2d)
            groups.setdefault(key, []).append(r)
        drop = []
        for key, rs in groups.items():
            if len(rs) < 2:
                continue
            if rule == "last":
                keep = max(rs, key=lambda r: r.run_id)
            elif rule == "most":
                keep = max(rs, key=lambda r: (r.n_points, -r.run_id))
            else:
                keep = min(rs, key=lambda r: r.run_id)
            drop += [r for r in rs if r is not keep]
        self.gui_settings["dedup_rule"] = rule
        ST.save_settings(self.gui_settings)
        if not drop:
            self.status("選取的資料裡沒有同溫度重複的", "info")
            return []
        self.tree.selection_remove([str(r.run_id) for r in drop])
        self._on_select()
        msg = "已取消選取：" + "、".join(f"run {r.run_id}（{fmt_T(r.T_K)}）" for r in sorted(drop, key=lambda r: r.run_id))
        self.status(msg, "ok")
        return [r.run_id for r in drop]

    def _tree_double(self, event):
        """雙擊「閘極」「磁場」欄：把那一筆名稱裡的電壓、磁場填進搜尋框（BG=-24），同一個代號的舊條件換掉、其他條件留著。
        雙擊「T (K)」「實驗描述」：✎ 改標籤（v2.180.0）。"""
        try:
            if self.tree.identify_region(event.x, event.y) != "cell":
                return None
            col, row = self.tree.identify_column(event.x), self.tree.identify_row(event.y)
            shown = list(getattr(self, "_tree_shown", None) or self.tree["columns"])
            name = shown[int(str(col).lstrip("#")) - 1]
        except (tk.TclError, ValueError, IndexError):
            return None
        if name == "B" and row:
            return self.filter_by_field(int(row))
        if name in ("T", "name") and row:
            self.edit_run_labels([int(row)], "T" if name == "T" else "desc")
            return "break"
        if name != "gv" or not row:
            return None
        return self.filter_by_gate(int(row))

    def edit_run_labels(self, ids=None, focus="T"):
        """✎ 改標籤：描述打錯、軟體讀錯溫度／磁場／閘極／接點時改（資料庫不動）。清單雙擊 T (K)、F2、右鍵。"""
        from . import label_ui
        return label_ui.dialog(self, ids, focus)

    def filter_by_field(self, run_id):
        """雙擊「磁場」欄：只列同一個磁場的（沒寫磁場的 = 0）；別的條件留著（v2.164.0）。"""
        from ..core.runfilter import field_settings, value_condition, _FIELD_KEY
        r = self.db.info(run_id) if self.db else None
        fs = field_settings(r.exp_name) if r is not None else ()
        cond = lambda t: value_condition(t)      # noqa: E731
        keep = [t for t in self.filter_var.get().split() if not (cond(t) is not None and _FIELD_KEY.fullmatch(cond(t).key))]
        new = " ".join(keep + ([f"B{ax}={v:g}{u}" for ax, _t, v, u in fs] or ["B=0"]))
        self.filter_var.set(new)
        self._remember_search()
        self.status(f"搜尋：{new}（清掉搜尋框回到全部；選取的會記著）", "ok")
        return "break"

    def filter_by_gate(self, run_id):
        from ..core.runfilter import voltage_settings, value_condition
        r = self.db.info(run_id) if self.db else None
        vs = voltage_settings(r.exp_name) if r is not None else []
        if not vs:
            self.status(f"run {run_id} 的名稱裡沒有固定的電壓", "warn")
            return "break"
        keys = {k.lower() for k, _v in vs}
        keep = [t for t in self.filter_var.get().split()
                if not (value_condition(t) is not None and value_condition(t).key.lower() in keys)]
        new = " ".join(keep + [f"{k}={v:g}" for k, v in vs])
        self.filter_var.set(new)
        self._remember_search()
        self.status(f"搜尋：{new}（清掉搜尋框回到全部；選取的會記著）", "ok")
        return "break"

    def _show_desc(self, iid=None):
        """清單下面那一行：滑鼠指的那筆（iid）或選的第一筆的完整實驗描述。回傳顯示的文字。"""
        lab = getattr(self, "desc_line", None)
        if lab is None:
            return ""
        if iid is None:
            sel = self.tree.selection()
            iid = sel[0] if sel else None
        text = ""
        if iid and self.db:
            try:
                r = self.db.info(int(iid))
                text = f"run {r.run_id}：{r.exp_name}" + (f"　｜　{self.desc_shown(r)}" if str(r.run_id) in self._desc_fixes() else "")
                if r.raw_name:
                    text += f"　｜　✎ 標籤改過，資料庫寫的是：{r.raw_name}"
                self._desc_line_desc = r.exp_name
                tags = (getattr(self, "run_tags", None) or {}).get(r.run_id)
                if tags:
                    text += "　｜　🏷 " + "、".join(tags)                 # v2.77.0：標籤
                stags = self.sample_tags()
                if stags:
                    text += f"　｜　🏷 樣品 {self.current_sample()}：" + "、".join(stags)     # v2.78.0：和 Magic Tool 共用
                cdn = self.cooldown_of(r)                           # v2.82.0：第幾次降溫
                if cdn:
                    text += f"　｜　❄ 第 {cdn} 次降溫"
                fab = self.fab_summary()                            # v2.82.0：Magic Tool 的製程紀錄
                if fab:
                    text += "　｜　🧪 " + fab
                fr = self.fridge_text(r)                             # v2.77.0：🌡 冷凍機 log（有設定資料夾才有）
                if fr:
                    text += "　｜　" + fr
            except Exception:
                text = ""
        try:
            if lab.cget("text") != text:
                lab.configure(text=text)
        except tk.TclError:
            pass
        return text

    def _copy_desc_line(self):
        t = self.desc_line.cget("text")
        if t:
            self.copy_text(getattr(self, "_desc_line_desc", None) or t.split("：", 1)[-1], "已複製實驗描述")

    # ---------------------------------------------------------------- 🌡 冷凍機 log（v2.77.0）
    def fridge_cfg(self):
        c = self.gui_settings.get("fridge_log")
        return dict(c) if isinstance(c, dict) else {}

    def warm_log(self):
        """分析用的冷凍機 log（v2.183.0）：🌡 視窗選的資料夾；沒選過 → 量測那邊本來就會找的位置（SynologyDrive\\02 Data\\Fridge log）。都沒有 → None。"""
        from ..core import fridgelog as FL
        cfg = self.fridge_cfg()
        root = cfg.get("folder")
        if not root:
            if "_fridge_auto" not in self.__dict__:
                from ..measure import fridgelog as MF
                self._fridge_auto = MF.find_dir()
            root = self._fridge_auto
        if not root:
            return None
        old = self.__dict__.get("_warm_log")
        if old is None or old[0] != (root, cfg.get("main")):
            old = self._warm_log = ((root, cfg.get("main")), FL.WarmLog(root, cfg.get("main")))
        return old[1]

    # ---------------------------------------------------------------- v2.82.0：第幾次降溫（冷凍機 log 的 4K 板）
    def _cooldowns(self):
        """冷凍機 log 判斷的每一次降溫 [(第幾次, 開始日, 結束日)]；沒設定 log 資料夾 → []。背景算，算好才有。"""
        root = self.fridge_cfg().get("folder")
        if not root:
            return []
        memo = self.__dict__.setdefault("_cd_memo", {})
        if root in memo:
            return memo[root] or []
        memo[root] = None

        def work():
            from ..core import fridgelog as FL
            try:
                memo[root] = FL.cooldowns(root, str(self.fridge_cfg().get("stage4k") or "2"))
            except Exception:
                memo[root] = []
            if memo[root]:
                self._queue.put(("call", (lambda _a: (self._apply_range_columns(), self._fill_tree()), None)))
        threading.Thread(target=work, daemon=True).start()
        return []

    def cooldown_of(self, r):
        cds = self._cooldowns()
        if not cds:
            return None
        from ..core import fridgelog as FL
        return FL.cooldown_of(getattr(r, "start", ""), cds)

    def cooldown_text(self, r):
        n = self.cooldown_of(r)
        return f"第 {n} 次" if n else ""

    def fridge_text(self, info):
        """清單下面那一行：量這筆時的冷凍機溫度（平均 ± 標準差、漂多少）；沒設定 log 資料夾 → ""。"""
        cfg = self.fridge_cfg()
        root = cfg.get("folder")
        if not root:
            return ""
        from ..core import fridgelog as FL
        ch = str(cfg.get("main") or FL.DEFAULT_MAIN)
        names = dict(FL.DEFAULT_NAMES, **(cfg.get("names") or {}))
        try:
            return FL.describe(root, info, ch, names.get(ch))
        except Exception:
            return ""

    def open_fridge(self, ids=None):
        """🌡 冷凍機 log 視窗：選的幾筆量測時的溫度隨時間、每筆的平均 ± 標準差。"""
        from . import fridge_ui
        ids = ids if ids is not None else [int(i) for i in self.tree.selection()]
        return fridge_ui.FridgeWindow(self, ids)

    def _tree_motion(self, event):
        """滑鼠移到「色」欄的圓點：說明這筆有自訂顏色、怎麼清除。"""
        try:
            col, row = self.tree.identify_column(event.x), self.tree.identify_row(event.y)
        except Exception:
            return
        if row:
            self._show_desc(row)
        key = (col, row)
        if key == getattr(self, "_tree_tip", None):
            return
        self._tree_tip = key
        shown = list(getattr(self, "_tree_shown", None) or ())
        try:
            cname = shown[int(str(col).lstrip("#")) - 1] if col else ""
        except (ValueError, IndexError):
            cname = ""
        if cname == "T" and row:
            self.status(f"雙擊：改 run {row} 的溫度標籤（描述打錯時；資料庫不動）", "info")
        elif cname == "gv" and row and self.tree.set(row, "gv"):
            self.status(f"雙擊「{self.tree.set(row, 'gv')}」：只看同樣電壓的 run（填進搜尋框）", "info")
        elif col == "#1" and row:
            self.status(f"run {row}：點一下這格標 ⭐ / ✗ / 清除（或選好後按 S、X）", "info")
        elif col == "#2" and row and int(row) in self.run_colors:
            self.status(f"run {row} 有自訂顏色 {self.run_colors[int(row)]}（右鍵 → 清除顏色 可恢復自動）", "info")

    # ---------------------------------------------------------------- 數據顏色
    def _tree_menu(self, event):
        try:
            if self.tree.identify_region(event.x, event.y) == "heading":   # v2.80.0：欄位標題按右鍵 → 選要顯示哪些欄
                return self.tree_cols_menu(event.x_root, event.y_root)
        except (tk.TclError, AttributeError):
            pass
        row = self.tree.identify_row(event.y)
        if row and row not in self.tree.selection():
            self.tree.selection_set([row])
            self._on_select()
        self._color_menu(event.x_root, event.y_root)

    def _color_menu_at(self, widget):
        """清單下面的「● 顏色」：只有顏色那幾項（v2.180.0；以前打開的是整個右鍵選單）。"""
        m = self._color_items(tk.Menu(self.root, tearoff=0), [int(i) for i in self.tree.selection()])
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        except tk.TclError:
            pass
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    def _color_menu(self, x, y):
        m = self._run_menu_build()
        try:
            m.tk_popup(x, y)
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def _run_menu_build(self):
        """run 清單的右鍵選單（v2.67.0 拆出來：自我測試檢查功能地圖記的選單項目真的在裡面）。
        v2.180.0：以前二十幾項排成一長條 → 最上面是最常用的，其他照「要做什麼」收成幾組，最多十一項。"""
        ids = [int(i) for i in self.tree.selection()]
        m = tk.Menu(self.root, tearoff=0)
        n = len(ids)
        st = "normal" if ids else "disabled"
        this = "這筆" if n == 1 else f"這 {n} 筆"

        def group(label, state="normal"):
            sub = tk.Menu(m, tearoff=0)
            m.add_cascade(label=label, menu=sub, state=state)
            return sub
        for key, word, k in (("star", "⭐ 標星號", "S"), ("x", "✗ 打叉", "X")):
            on = bool(ids) and all(self.run_marks.get(r) == key for r in ids)
            m.add_command(label=(word if not on else word[:2] + "拿掉" + word[-2:]) + f"（{k}）", command=lambda q=key: self.toggle_run_mark(q, ids), state=st)
        m.add_separator()
        m.add_command(label="✎ 改溫度、磁場、閘極、接點…（描述打錯時；F2）", command=lambda: self.edit_run_labels(ids), state=st)
        m.add_command(label="🏷 標籤…（降溫第幾次、好／壞接點、論文用…）", command=lambda: self.tag_dialog(ids), state=st)
        self._color_items(group("🎨 顏色", st), ids)
        m.add_separator()
        sub = group("📋 複製", st)
        sub.add_command(label=f"📋 {this}的資訊（資料庫、run、GUID、實驗描述…）", command=lambda: self.copy_run_info(ids))
        sub.add_command(label=f"⧉ {this}的圖（目前的分析功能）", command=lambda: self.copy_run_figure(ids))
        cur_ref = self.ref_run_now()                                         # v2.121.0：資料處理的「參考 run」
        sub = group("⊖ 當參考（別筆減去、除以它）", st)
        who = f"run {ids[0]}" if n == 1 else "這一筆（先只選一筆）"
        if n == 1 and cur_ref == ids[0]:
            sub.add_command(label=f"⊖ 不再用 run {ids[0]} 當參考", command=lambda: self.set_ref_run(None))
        else:
            sub.add_command(label=f"⊖ 其他筆減去 {who}", state="normal" if n == 1 else "disabled", command=lambda: self.set_ref_run(ids[0], False))
            sub.add_command(label=f"÷ 其他筆除以 {who}", state="normal" if n == 1 else "disabled", command=lambda: self.set_ref_run(ids[0], True))
        if cur_ref is not None and not (n == 1 and cur_ref == ids[0]):
            sub.add_command(label=f"⊖ 取消參考（現在是 run {cur_ref}）", command=lambda: self.set_ref_run(None))
        grp = self.same_group_runs(ids[0]) if ids and self.db else []
        sub = group("🌡 選同一組（名稱除了溫度以外一樣）", "normal" if len(grp) >= 2 else "disabled")
        sub.add_command(label=f"🌡 所有溫度（{len(grp)} 筆）", command=lambda: self.select_same_group(ids[0]))
        sub.add_command(label="🌡 只選某個溫度範圍…", command=lambda: self.ask_same_group_range(ids[0]))
        sub = group("ⓘ 量測時的紀錄、總表", st)
        sub.add_command(label="ⓘ 量測時的儀器設定…" if n != 2 else "ⓘ 比較這兩筆的儀器設定…", command=lambda: self.show_snapshot(ids),
                        state="normal" if 1 <= n <= 2 else "disabled")
        sub.add_command(label="🌡 冷凍機 log：量這幾筆時的溫度…", command=lambda: self.open_fridge(ids))
        sub.add_command(label="📊 用分析範本算這幾筆（總表、報告）…", command=lambda: self.open_summary(ids))
        self._field_items(m, ids)
        self._todo_items(m, ids)
        return m

    def _color_items(self, m, ids):
        """「顏色」那一組（右鍵選單、清單下面的「● 顏色」都用它）。"""
        st = "normal" if ids else "disabled"
        m.add_command(label="🎨 用色盤選擇…", command=lambda: self._pick_color(ids), state=st)
        m.add_command(label="輸入 HEX 或 RGB…", command=lambda: self._type_color(ids), state=st)
        m.add_command(label="依溫度套用漸層（兩個顏色）…", command=lambda: self._gradient_colors(ids), state="normal" if len(ids) >= 2 else "disabled")
        m.add_separator()
        m.add_command(label="清除顏色（恢復自動）", command=lambda: self.set_run_colors({r: None for r in ids}), state=st)
        return m

    def _field_items(self, m, ids):
        """右鍵選單「磁場方向、holder」：有 x／y／z 磁場的資料庫才有。"""
        fixed = [r for r in ids if str(r) in self._desc_fixes()]
        xyz = bool(ids) and self._has_xyz_field()
        warn = [r for r in ids if self.run_dir_warning(self.db.info(r))] if self.db else []
        if not (fixed or xyz or warn):
            return
        sub = tk.Menu(m, tearoff=0)
        m.add_cascade(label="🧲 磁場方向、holder" + (" ⚠" if warn else ""), menu=sub)
        if warn:
            sub.add_command(label=f"✎ 改描述的顯示：照實際的磁鐵方向（{len(warn)} 筆，資料庫不動）", command=lambda: self.fix_desc_dir(warn))
        if xyz and self.db:
            seg, name = self.seg_warn_ids(ids[0])
            if seg and set(seg) != set(warn):
                sub.add_command(label=f"✎ {name}描述寫錯方向的全部改（{len(seg)} 筆，資料庫不動）", command=lambda: self.fix_desc_dir(seg))
        if fixed:
            sub.add_command(label=f"↺ 還原成原本的描述（{len(fixed)} 筆）", command=lambda: self.fix_desc_dir(fixed, False))
        if xyz:
            first = min(ids)
            if warn or fixed:
                sub.add_separator()
            sub.add_command(label=f"從 run {first} 開始換 holder（目前：{self.holder_for(first)}）", state="disabled")
            for h in M.HOLDERS:
                sub.add_command(label=("● " if self.holder_for(first) == h else "　 ") + f"{h}：{M.HOLDER_HELP[h]}", command=lambda h_=h: self.set_holder_from(first, h_))
            if any(s_[0] == first for s_ in self.holder_segments()):
                sub.add_command(label=f"拿掉從 run {first} 開始的分段", command=lambda: self.set_holder_from(first, None))

    def _todo_items(self, m, ids):
        """右鍵選單最下面：這幾筆改過、缺東西的才出現（跳點、lock-in 激發、改過的判斷）。"""
        from . import side_ui as _SIDE
        from ..core import spikes as _SPK
        n_sp = sum(_SPK.count(r_) for r_ in ids)
        no_iac = [r_ for r_ in ids if self.run_no_iac(self.db.info(r_))] if self.db else []
        if n_sp or no_iac or _SIDE.fixed_runs():
            m.add_separator()
        if n_sp:
            m.add_command(label=f"↺ 放回這幾筆移除的 {n_sp} 個跳點（✂）", command=lambda: self.clear_spikes(ids))
        if no_iac:
            m.add_command(label=f"〰? 填 lock-in 交流激發 I_ac（{len(no_iac)} 筆找不到）…", command=self.edit_lockin_amps)
        _SIDE.add_run_menu(self, m, ids)                       # v2.163.0：改過判斷的是哪幾筆、一次回到自動

    MARK_TEXT = {"star": "⭐", "x": "✗"}

    def set_run_marks(self, mapping, record=True):
        """mapping: {run_id: "star" / "x" / None}。可以 Ctrl+Z 復原。"""
        old = {int(r): self.run_marks.get(int(r)) for r in mapping}
        for rid, mk in mapping.items():
            if mk in ("star", "x"):
                self.run_marks[int(rid)] = mk
            else:
                self.run_marks.pop(int(rid), None)
        if record and any(old[int(r)] != (m if m in ("star", "x") else None) for r, m in mapping.items()):
            self._push_history([("__mark__", "", int(r), old[int(r)], mapping[r] if mapping[r] in ("star", "x") else None)
                                for r in mapping])
        self._save_per_run()
        self._refresh_mark_cells()
        n_s = sum(1 for m in mapping.values() if m == "star")
        n_x = sum(1 for m in mapping.values() if m == "x")
        self.status(f"⭐ {n_s} 筆" if n_s else (f"✗ {n_x} 筆" if n_x else f"已清除 {len(mapping)} 筆的 ⭐ / ✗"), "ok")

    # ---------------------------------------------------------------- 🏷 標籤（v2.77.0，學 Labber 的 Log Browser）
    TAG_SUGGEST = ("論文", "好的接點", "壞的接點", "降溫 1", "降溫 2", "再量一次", "不要用")

    @staticmethod
    def parse_tags(text):
        """「論文, 降溫 2；#好的接點」→ ["論文", "降溫 2", "好的接點"]（逗號、頓號、分號、# 分開；去掉重複）。"""
        out = []
        for t in re.split(r"[,，、;；#\n]+", str(text or "")):
            t = t.strip()[:30]
            if t and t not in out:
                out.append(t)
        return out

    def all_tags(self):
        """這個資料庫用過的標籤（用最多的在前面），再加上所有樣品用過的（和 Magic Tool 共用的）。"""
        cnt = {}
        for v in (getattr(self, "run_tags", None) or {}).values():
            for t in v:
                cnt[t] = cnt.get(t, 0) + 1
        out = [t for t, _n in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
        try:
            from ..core import sampletags as STG
            out += [t for t in STG.all_tags() if t not in out]
        except Exception:
            _swallowed()
        return out

    def set_run_tags(self, mapping, record=True):
        """mapping：{run_id: [標籤, …]}（整串換掉；空的 = 清掉）。可以 Ctrl+Z 復原。"""
        old = {int(r): list(self.run_tags.get(int(r), [])) for r in mapping}
        for rid, tags in mapping.items():
            tags = [str(t) for t in (tags or []) if str(t).strip()]
            if tags:
                self.run_tags[int(rid)] = tags
            else:
                self.run_tags.pop(int(rid), None)
        changed = [r for r in mapping if old[int(r)] != list(self.run_tags.get(int(r), []))]
        if record and changed:
            self._push_history([("__tags__", "", int(r), json.dumps(old[int(r)], ensure_ascii=False),
                                 json.dumps(self.run_tags.get(int(r), []), ensure_ascii=False)) for r in changed])
        self._save_per_run()
        self._fill_tree()
        return len(changed)

    def add_tags(self, ids, add=(), remove=()):
        """選的幾筆都加上 add、拿掉 remove（其他標籤不動）。"""
        mp = {}
        for r in ids:
            cur = [t for t in self.run_tags.get(int(r), []) if t not in remove]
            mp[int(r)] = cur + [t for t in add if t not in cur]
        n = self.set_run_tags(mp)
        self.status(f"🏷 {len(ids)} 筆：" + ("加上 " + "、".join(add) if add else "") +
                    ("　拿掉 " + "、".join(remove) if remove else "") + "（Ctrl+Z 復原；搜尋框打 #標籤 只看這些）", "ok")
        return n

    def sample_tags(self):
        """這個資料庫的樣品（檔名開頭的編號，例如 X001）的標籤：和 Magic Tool 共用（yeep-core sampletags，v2.78.0）。"""
        sample = self.current_sample()
        if not sample:
            return []
        try:
            from ..core import sampletags as STG
            return STG.get(sample)
        except Exception:
            return []

    def set_sample_tags(self, tags, record=True):
        """整串換掉這個樣品的標籤（Magic Tool 也看得到）；Ctrl+Z 復原。回傳有沒有改。"""
        sample = self.current_sample()
        if not sample:
            return False
        from ..core import sampletags as STG
        new = self.parse_tags(", ".join(tags)) if not isinstance(tags, str) else self.parse_tags(tags)
        old = STG.set_tags(sample, new, by="LowTempAnalysis")
        if old == new:
            return False
        if record:
            self._push_history([("__stags__", "", sample, json.dumps(old, ensure_ascii=False),
                                 json.dumps(new, ensure_ascii=False))])
        self._fill_tree()
        return True

    def tag_prefix(self, rid):
        tags = (getattr(self, "run_tags", None) or {}).get(int(rid))
        return ("🏷" + "、".join(tags) + "　") if tags else ""

    def tag_dialog(self, ids):
        """🏷 標籤：選的幾筆一起加 / 拿掉。上面是這幾筆現在共同的標籤，下面點一下加上常用的。"""
        ids = [int(i) for i in ids]
        if not ids:
            self.status("先在清單選 run，再按右鍵 →「🏷 標籤…」", "warn")
            return None
        common = None
        for r in ids:
            cur = set(self.run_tags.get(r, []))
            common = cur if common is None else common & cur
        common = [t for t in self.all_tags() if t in (common or set())]
        win = tk.Toplevel(self.root)
        win.title(f"🏷 標籤（{len(ids)} 筆）")
        win.configure(bg=T.CARD, padx=T.px(12), pady=T.px(10))
        try:
            win.transient(self.root)
        except tk.TclError:
            pass
        tk.Label(win, text="標籤（逗號分開，例如：論文, 降溫 2, 好的接點）：", bg=T.CARD, fg=T.TEXT,
                 font=T.font(9)).pack(anchor="w")
        var = tk.StringVar(value=", ".join(common))
        e = ttk.Entry(win, textvariable=var, width=46)
        e.pack(fill="x", pady=(4, 6))
        sugg = tk.Frame(win, bg=T.CARD)
        sugg.pack(fill="x")
        tk.Label(sugg, text="點一下加上：", bg=T.CARD, fg=T.MUTED, font=T.font(8)).pack(side="left")
        for t in (self.all_tags() + [x for x in self.TAG_SUGGEST if x not in self.all_tags()])[:10]:
            b = tk.Label(sugg, text=t, bg=T.CHIP, fg=T.TEXT, font=T.font(8), padx=6, cursor="hand2")
            b.pack(side="left", padx=2)
            b.bind("<Button-1>", lambda ev, t_=t: var.set(", ".join(self.parse_tags(var.get()) + [t_])))
        sample = self.current_sample()
        svar = tk.StringVar(value=", ".join(self.sample_tags()))
        if sample:                                          # v2.78.0：樣品的標籤（Magic Tool 看得到一樣的）
            tk.Label(win, text=f"樣品 {sample} 的標籤（和 Magic Tool 共用；這個樣品的每一筆都算）：", bg=T.CARD, fg=T.TEXT,
                     font=T.font(9)).pack(anchor="w", pady=(10, 0))
            se = ttk.Entry(win, textvariable=svar, width=46)
            se.pack(fill="x", pady=(4, 0))
            self._tag_sample_entry = se
        else:
            tk.Label(win, text="（檔名開頭看不出樣品編號，例如 X001_…：沒有樣品的標籤）", bg=T.CARD, fg=T.MUTED,
                     font=T.font(8)).pack(anchor="w", pady=(8, 0))
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", pady=(10, 0))

        def ok():
            new = self.parse_tags(var.get())
            removed = [t for t in common if t not in new]
            self.add_tags(ids, add=new, remove=removed)
            if sample and self.parse_tags(svar.get()) != self.sample_tags():
                self.set_sample_tags(self.parse_tags(svar.get()))
            win.destroy()
        ttk.Button(bar, text="套用", style="SmallAccent.TButton", command=ok).pack(side="right")
        ttk.Button(bar, text="取消", style="Small.TButton", command=win.destroy).pack(side="right", padx=(0, 6))
        e.bind("<Return>", lambda ev: ok())
        win.bind("<Escape>", lambda ev: win.destroy())
        e.focus_set()
        self._tag_win = win
        return win

    def _refresh_mark_cells(self):
        """只改 ★ 那一格（不重建清單、不影響選取）；有「只看 ⭐ / 藏 ✗」時才重建。"""
        if self.only_star_var.get() or self.hide_x_var.get():
            self._fill_tree()
            return
        self._refresh_rows([int(i) for i, (v, _t) in (getattr(self, "_rows_was", None) or {}).items()
                            if v[0] != self.MARK_TEXT.get(self.run_marks.get(int(i)), "")], tidy=False)

    def toggle_run_mark(self, mark, ids=None):
        """S / X：選取的 run 全部標上（已經全部是這個標記 → 清除）。"""
        ids = ids if ids is not None else [int(i) for i in self.tree.selection()]
        if not ids:
            self.status("先選 run，再按 S 標 ⭐、按 X 打 ✗", "warn")
            return
        clear = all(self.run_marks.get(r) == mark for r in ids)
        self.set_run_marks({r: None if clear else mark for r in ids})

    def _tree_click_mark(self, event):
        """點清單最左邊那格：空白 → ⭐ → ✗ → 空白。"""
        try:
            if self.tree.identify_region(event.x, event.y) != "cell" or self.tree.identify_column(event.x) != "#1":
                return None
            row = self.tree.identify_row(event.y)
        except Exception:
            return None
        if not row:
            return None
        rid = int(row)
        nxt = {None: "star", "star": "x", "x": None}[self.run_marks.get(rid)]
        self.set_run_marks({rid: nxt})
        return "break"                                     # 點這格不改變選取

    def _on_mark_filter(self):
        self._view["marks_filter"] = [bool(self.only_star_var.get()), bool(self.hide_x_var.get())]
        self._schedule_view_save()
        before = len(getattr(self, "_held_sel", ()))
        self._fill_tree()
        held = len(self._held_sel)
        if self.only_star_var.get() and not self.tree.get_children():
            self.status("沒有標 ⭐ 的 run：點清單最左邊那格，或選好後按 S", "warn")
        elif held:
            self.status(f"選取的 {held} 筆暫時被篩選藏起來；取消篩選會自動選回來", "info")
        elif before:
            self.status(f"取消篩選：藏起來的 {before} 筆已經選回來", "ok")

    def set_run_colors(self, mapping):
        """mapping: {run_id: '#rrggbb' 或 None（清除）}"""
        for rid, col in mapping.items():
            if col:
                self.run_colors[int(rid)] = parse_color(col)
            else:
                self.run_colors.pop(int(rid), None)
        self._save_per_run()
        self._fill_tree()
        self._schedule_plot(delay=50)
        self.status(f"已更新 {len(mapping)} 筆的顏色", "ok")

    def _current_color(self, ids):
        return self.run_colors.get(ids[0]) if ids else None

    def _pick_color(self, ids):
        from tkinter import colorchooser
        res = colorchooser.askcolor(color=self._current_color(ids) or T.PLOT_CYCLE[0],
                                    title="選擇數據顏色", parent=self.root)
        if res and res[1]:
            self.set_run_colors({r: res[1] for r in ids})

    def _type_color(self, ids):
        from tkinter import simpledialog
        cur = self._current_color(ids)
        txt = simpledialog.askstring("數據顏色", "輸入 HEX（例如 #e4572e）或 RGB（例如 228, 87, 46）：",
                                     initialvalue=f"{cur}   ({rgb_text(cur)})" if cur else "",
                                     parent=self.root)
        if not txt:
            return
        try:
            col = parse_color(txt.split("(")[0])
        except ValueError as e:
            messagebox.showerror("數據顏色", str(e), parent=self.root)
            return
        self.set_run_colors({r: col for r in ids})

    def _gradient_colors(self, ids):
        from tkinter import simpledialog
        txt = simpledialog.askstring("漸層顏色", "輸入兩個顏色（最低溫 → 最高溫），用 ; 分開\n"
                                     "例如：#2563eb ; #e4572e　或　37,99,235 ; 228,87,46",
                                     initialvalue="#2563eb ; #e4572e", parent=self.root)
        if not txt:
            return
        try:
            c1, c2 = (parse_color(x) for x in txt.split(";")[:2])
        except ValueError as e:
            messagebox.showerror("漸層顏色", str(e), parent=self.root)
            return
        infos = sorted((self.db.info(r) for r in ids), key=lambda i: (i.T_K is None, i.T_K or 0, i.run_id))
        n = len(infos)
        self.set_run_colors({inf.run_id: mix(c1, c2, k / max(n - 1, 1)) for k, inf in enumerate(infos)})

    # ---------------------------------------------------------------- 工具選單（批次分析等）
    def _tools_menu(self, widget):
        m = self._tools_menu_build()
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def _tools_menu_build(self):
        """「▾ 工具」選單（v2.67.0 拆出來：自我測試檢查功能地圖記的選單項目真的在裡面）。"""
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="✎ 軸名稱與閘極（所有圖的軸標籤，例如 V → V_ds、閘極 V_g）", command=self.edit_gate_roles)
        m.add_command(label="🔌 指定通道（檔案讀不對時：哪一欄是電流、電壓、磁場、閘極）…", command=self.open_channels)
        m.add_command(label=f"🧲 樣品的 holder（目前：{self.holder()}；決定 B⊥、B∥ 是哪個方向）…", command=self.holder_menu)
        m.add_command(label="⚡ 閘極換算（介電層、Dirac 點 → 載子濃度 n、化學勢 μ、位移場 D）…", command=self.edit_gate_cal)
        m.add_command(label="〰 每筆的 lock-in 交流激發振幅…", command=self.edit_lockin_amps)
        m.add_command(label="🤖 AI 連線（讓 Claude 等 AI 看畫面、幫忙操作）…", command=self.open_ai)
        m.add_command(label="📝 分析筆記（自己的想法、AI 的建議）…", command=self.open_notes)
        m.add_command(label="📄 開啟結果檔或軟體存的 PNG（重現當時的圖）…", command=self.open_result_file)
        m.add_command(label="📨 Telegram 通知（量完 run、批次做完）…", command=self.open_telegram)
        self._measure_menu(m)                                          # v2.88.0：🔬 量測（每台都有；上方按鈕只有量測電腦）
        m.add_separator()
        # v2.137.0：很少用的收進下一層（以前 22 項排一整排，第一次用的人找不到要的）
        sub = tk.Menu(m, tearoff=0)
        sub.add_command(label="執行批次分析設定檔…", command=self._tool_run_job)
        sub.add_command(label="執行全部批次分析", command=lambda: self.spawn_console("run-all", "--pause"))
        sub.add_command(label="更新資料總表（catalog.xlsx）",
                        command=lambda: self.spawn_console("catalog", "--open", "--pause"))
        sub.add_command(label="為目前的資料庫建立批次設定檔",
                        command=lambda: self.spawn_console("new", self.db.path) if self.db else None,
                        state="normal" if self.db else "disabled")
        sub.add_command(label="開啟 jobs 資料夾", command=lambda: self._open_path(os.path.join(TOOL_ROOT, "jobs")))
        sub.add_command(label="從舊的工具資料夾匯入 jobs 設定檔…", command=self.import_jobs)
        m.add_cascade(label="📊 批次分析（一次跑很多筆、資料總表）", menu=sub)
        sub2 = tk.Menu(m, tearoff=0)
        n_tmp = getattr(self, "_temp_count", None)                  # 先顯示目前有幾個可以清（背景算好的）
        sub2.add_command(label="🧹 清理暫存（沒有在用的）" + ("" if n_tmp is None else
                                                       f"　目前 {n_tmp} 個可以清" if n_tmp else "　目前沒有要清的"),
                         command=self.clean_temp)
        sub2.add_command(label="🧹 看大小再清（暫存、超過 90 天的錯誤紀錄和舊備份）…", command=self.open_cleanup)
        self._refresh_temp_count()                                   # 下次打開選單時是最新的
        sub2.add_command(label="文字選單（tools.bat）", command=lambda: self.spawn_console("menu"))
        sub2.add_command(label="環境檢查（diag）", command=lambda: self.spawn_console("diag", pause=True))
        m.add_cascade(label="🧹 清理與檢查", menu=sub2)
        return m

    def import_jobs(self, folder=None):
        """把另一個（舊的）工具資料夾裡自己寫的批次設定檔複製過來；同名的不覆蓋。"""
        import shutil
        if folder is None:
            folder = filedialog.askdirectory(title="選擇舊的工具資料夾（裡面有 jobs 資料夾的那個）",
                                             initialdir=os.path.dirname(TOOL_ROOT))
        if not folder:
            return 0
        src = os.path.join(folder, "jobs") if os.path.isdir(os.path.join(folder, "jobs")) else folder
        dst = os.path.join(TOOL_ROOT, "jobs")
        if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
            messagebox.showinfo("匯入 jobs", "選到的就是目前的工具資料夾，不用匯入。", parent=self.root)
            return 0
        copied, skipped = [], []
        for name in sorted(os.listdir(src)):
            if not name.lower().endswith(".toml") or name.startswith("_"):
                continue
            target = os.path.join(dst, name)
            if os.path.exists(target):
                skipped.append(name)
                continue
            shutil.copy2(os.path.join(src, name), target)
            copied.append(name)
        msg = (f"已匯入 {len(copied)} 個：{', '.join(copied)}" if copied else "沒有新的設定檔可以匯入") + \
            (f"\n已經存在、沒有覆蓋：{', '.join(skipped)}" if skipped else "")
        messagebox.showinfo("匯入 jobs", msg, parent=self.root)
        self.status(msg.splitlines()[0], "ok" if copied else "info")
        return len(copied)

    def _tool_run_job(self):
        path = filedialog.askopenfilename(title="選擇批次分析設定檔", initialdir=os.path.join(TOOL_ROOT, "jobs"),
                                          filetypes=[("設定檔", "*.toml")], parent=self.root)
        if path:
            self.spawn_console("run", path, "--open", "--pause")

    def spawn_console(self, *args, pause=False):
        """在新的命令列視窗執行 python -m lta ...（看得到進度；不影響這個軟體）。"""
        py = os.path.join(os.path.dirname(sys.executable), "python.exe")
        if not os.path.exists(py):
            py = sys.executable
        cmd = [py, "-m", "lta", *args]
        try:
            if os.name == "nt":
                if pause:
                    cmd = ["cmd", "/c"] + [f'"{c}"' if " " in c else c for c in cmd] + ["&", "pause"]
                    subprocess.Popen(" ".join(cmd), cwd=TOOL_ROOT, creationflags=0x00000010)
                else:
                    subprocess.Popen(cmd, cwd=TOOL_ROOT, creationflags=0x00000010)
            else:
                subprocess.Popen(cmd, cwd=TOOL_ROOT)
            self.status("已在新視窗執行：" + " ".join(args[:1]), "ok")
        except Exception as e:
            messagebox.showerror("工具", f"無法執行：{e}", parent=self.root)

    @staticmethod
    def _guide():
        from . import guide                      # 第一次用到才載入
        return guide

    def start_flow(self, name):
        return self._guide().FlowGuide(self, name)

    def _open_readme(self):
        self._open_path(os.path.join(TOOL_ROOT, "README.md"))

    def _open_path(self, path):
        """用這台電腦的程式打開；打不開（沒有適合的程式）→ 狀態列寫位置、回傳 False。"""
        try:
            os.startfile(path)
        except Exception:
            self.status(path)
            return False
        return True

    # ---------------------------------------------------------------- 自動更新
    def _periodic_update_check(self):
        if self._dead:
            return
        if self.gui_settings.get("auto_update_check", True):
            self.check_update()
        self._update_job = self.root.after(self.UPDATE_INTERVAL_MS, self._periodic_update_check)

    def bug_report(self, parent=None):
        """📦 打包錯誤記錄（error.log、crash.log、app.log、環境資訊），存成 zip 傳給維護者。"""
        from .. import bugreport
        parent = parent or self.root
        win = tk.Toplevel(parent)
        win.title("打包錯誤記錄")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(parent)
        tk.Label(dlg, text="會把錯誤記錄、閃退記錄、一般輸出與軟體 / Python 版本壓成一個 zip。\n"
                 "不含任何 .db 量測資料；會包含資料夾路徑與介面設定。", bg=T.CARD, fg=T.MUTED,
                 font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(dlg, text="發生了什麼事？（可留空，例如「開 X001 時整個關掉」）", bg=T.CARD, fg=T.TEXT,
                 font=T.font(10)).pack(anchor="w", padx=12)
        note = tk.Text(dlg, height=4, width=60, wrap="word", relief="flat", bd=0, highlightthickness=1, highlightbackground=T.BORDER,
                       bg=T.TEXT_BG, fg=T.TEXT, font=T.font(10))
        note.pack(fill="both", expand=True, padx=12, pady=4)
        with_fig = tk.BooleanVar(value=self.result is not None)
        if self.result is not None:
            ttk.Checkbutton(dlg, text="附上目前畫面上的圖（看得出是哪張圖出問題）", variable=with_fig).pack(anchor="w", padx=12)

        def go():
            path = filedialog.asksaveasfilename(parent=win, title="存放錯誤記錄", initialdir=bugreport.default_dir(),
                                                initialfile=bugreport.default_name(), defaultextension=".zip",
                                                filetypes=[("ZIP", "*.zip")])
            if not path:
                return
            a = self.current.get(self.category) if isinstance(getattr(self, "current", None), dict) else None
            extra = {"資料庫": getattr(self.db, "path", "") if self.db else "（未開啟）",
                     "頁面": getattr(self, "category", ""),
                     "功能": getattr(a, "name", ""),
                     "選取的 run": ", ".join(self.tree.selection()) if getattr(self, "tree", None) else "",
                     "狀態列": self.status_var.get() if getattr(self, "status_var", None) else "",
                     "被忽略的錯誤": __import__("lta.core.quiet", fromlist=["x"]).summary_text()}    # v2.117.0
            try:
                png = None
                if with_fig.get() and self.result is not None:
                    try:
                        import io
                        buf = io.BytesIO()
                        self.fig.savefig(buf, format="png", dpi=80)
                        png = buf.getvalue()
                    except Exception:
                        png = None
                path, files = bugreport.make_report(path, extra=extra, note=note.get("1.0", "end"), figure_png=png)
            except Exception as e:
                messagebox.showerror("打包錯誤記錄", f"打包失敗：{e}", parent=win)
                return
            win.destroy()
            self.status(f"已打包錯誤記錄：{path}", "ok")
            bugreport.reveal(path)
            messagebox.showinfo("打包錯誤記錄", f"已存到：\n{path}\n\n內容：{'、'.join(files)}\n\n"
                                "請把這個 zip 用 Email / Teams / LINE 傳給維護者。", parent=parent)
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="打包並存檔…", style="Accent.TButton", command=go).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._go = go
        win._note = note
        _sf.fit()
        return win

    def check_update(self, manual=False):
        """背景檢查 GitHub 上有沒有新版本。自我測試時不檢查（不能跳出要人回答的視窗）。"""
        if self._dead or (os.environ.get("LTA_SELFTEST") and not manual):
            return
        if not manual and self.offline_mode():                # 離線模式：不自動連網（你按「立即檢查更新」才查）
            return

        def work():
            try:
                from .. import updater
                info = updater.check()
                self._queue.put(("update", (info, manual, None)))
            except Exception as e:
                from ..core import netstate as NS
                self._queue.put(("update", (None, manual, str(e), NS.is_offline_error(e))))
            try:
                from .. import updater
                if updater.is_dev_folder():          # 開發資料夾：看 Claude 有沒有推「待發佈」的更新
                    self._queue.put(("pending", (updater.pending_info(), manual)))
            except Exception:
                _swallowed()
        threading.Thread(target=work, daemon=True).start()

    def _on_pending(self, info, manual=False):
        """開發資料夾：GitHub 的 pending 分支有新的更新 → 問要不要收更新（測試 → 簽章 → 發佈）。"""
        self._pending_info = info
        if self._dead or not info or not info.get("ahead") or os.environ.get("LTA_SELFTEST"):
            return
        ver = info.get("version") or "?"
        self.status(f"有新版本待發佈 v{ver}：⚙ 設定 → 更新 →「📥 收更新」，或雙擊 收更新.bat", "warn")
        key = info.get("sha")
        if not manual and key == getattr(self, "_prompted_pending", None):
            return
        self._prompted_pending = key
        ci = {"success": "✓ GitHub 測試通過（Windows、Mac）",
              "failure": "✗ GitHub 測試沒有通過：收更新會停下來，不會發佈",
              "pending": "GitHub 測試還在跑：收更新會等它跑完，全部通過才發佈"}.get(info.get("checks"),
                                                                       "收更新會先確認 GitHub 上 Windows、Mac 測試全部通過")
        blocks = self._pending_blocks(info)
        ans = notes_dialog(self.root, "有新版本待發佈", f"Claude 推了一個待發佈的更新：v{ver}", blocks,
                           [("收下並發佈", True, "Accent.TButton"), ("先不要", False, "Ghost.TButton")],
                           sub=f"{ci}\n收下會開一個視窗：等 GitHub 測試 → 自我測試 → 用你的私鑰簽章 → 上傳",
                           accent=T.ACCENTS[self.category],
                           collapse_from=1 if len(blocks) > 1 else None)   # v2.119.0：一次好幾版時只展開最新的（見 worklog：這個視窗畫出來要 3 秒）
        if ans is True:
            self.spawn_console("receive", pause=True)

    @staticmethod
    def _pending_blocks(info):
        """待發佈的說明：一次推了好幾版時，每一版分開列（比目前發佈的版本新的）。"""
        try:
            from .. import updater
            cur = updater.read_release().get("version", "0")
            since = [(f"v{v}" + (f"　{d}" if d else ""), n) for v, d, n in updater.notes_since(info.get("release") or {}, cur)]
            if since:
                return since
        except Exception:
            _swallowed()
        return [("", list(info.get("notes") or info.get("messages") or []))]

    def _on_update_info(self, info, manual, error, offline=False):
        if self._dead:
            return
        if error or info is None:
            if offline:                                  # 沒有網路：不是壞掉，連上網路後自動再檢查
                self._set_offline("檢查軟體更新", retry_update=True)
                if manual:
                    from ..core import netstate as NS
                    messagebox.showinfo("檢查更新", f"目前沒有網路（連不到 GitHub）。\n\n{NS.OFFLINE_MSG}："
                                        "網路回來後軟體會自己再檢查一次，不用再按。", parent=self.root)
            elif manual:
                messagebox.showwarning("檢查更新", f"無法連線到 GitHub：{error}", parent=self.root)
            return
        self._net_online = True
        if getattr(self, "_offline", False):
            self._back_online(check=False)
        self._refresh_net()
        if info.get("error"):
            if manual:
                messagebox.showinfo("檢查更新", info["error"], parent=self.root)
            return
        if not info["newer"]:
            self._set_version_badge(None)
            if manual:
                if self._restart_pending():
                    if messagebox.askyesno("檢查更新", f"資料夾裡已經是最新的 v{info['current']}，"
                                           f"但目前執行的還是 v{self._running_version}。\n\n現在重新開啟套用嗎？",
                                           parent=self.root):
                        self.restart()
                else:
                    messagebox.showinfo("檢查更新", f"目前已是最新版本（v{info['current']}）", parent=self.root)
            return
        self._update_info = info
        self._set_version_badge(info["latest"])
        self.update_btn.configure(text=f"⬆ 更新到 v{info['latest']}")
        self.update_btn.pack(side="left", padx=(10, 0))
        self.status(f"有新版本 v{info['latest']}（目前 v{info['current']}），點右上角按鈕更新", "warn")
        key = info.get("commit") if info.get("by_commit") else info["latest"]
        if manual or (key != self._prompted_version and key != self.gui_settings.get("skip_version")):
            self._prompted_version = key
            self._prompt_update(info)

    def _badge_click(self):
        disk = self._restart_pending()
        if disk and messagebox.askyesno("重新開啟", f"資料夾裡已經是 v{disk}，目前執行的是 v{self._running_version}。\n"
                                        "現在重新開啟以套用新版嗎？", parent=self.root):
            self.restart()
            return
        self.open_settings(tab="更新")

    def _restart_pending(self):
        """資料夾裡的檔案已經是新版（例如手動覆蓋），但執行中的還是舊程式。"""
        try:
            from .. import updater
            disk = updater.disk_version()
            return updater.parse_version(disk) != updater.parse_version(self._running_version) and disk
        except Exception:
            return None

    def _set_version_badge(self, latest):
        from .. import __version__
        try:
            disk = self._restart_pending()
            if disk:
                a = T.ACCENTS[self.category]
                self.version_badge.configure(text=f"v{self._running_version} → 重新開啟以套用 v{disk}",
                                             bg=T.WARNING, fg="white")
                return
            if latest:
                a = T.ACCENTS[self.category]
                label = "有新的修改可更新" if (self._update_info or {}).get("by_commit") else f"v{latest} 可更新"
                self.version_badge.configure(text=f"● v{__version__} → {label}", bg=a["main"],
                                             fg=a.get("on", "white"))
            else:
                self.version_badge.configure(text=f"v{__version__}", bg=T.HEADER_2, fg=T.HEADER_MUTED)
        except tk.TclError:
            pass

    def _prompt_update(self, info):
        if not info:
            return
        if info.get("by_commit"):
            head = f"GitHub 上有新的修改（版本號仍是 v{info['current']}）"
            blocks = [("", list(info.get("notes", [])) or ["（沒有說明）"])]
            sub = None
        else:
            head = f"有新版本 v{info['latest']}（目前 v{info['current']}）"
            since = info.get("since") or [(info["latest"], "", info.get("notes", []))]
            blocks = [(f"v{v}" + (f"　{d}" if d else ""), list(ns) or ["（沒有說明）"]) for v, d, ns in since]
            sub = f"這次會一次更新 {len(since)} 個版本，以下是每一版新增的功能" if len(since) > 1 else None
        ans = notes_dialog(self.root, "有新版本", head, blocks,
                           [("立即更新並重新開啟", "now", "Accent.TButton"), ("稍後再說", "later", "Ghost.TButton"),
                            ("略過這個版本", "skip", "Ghost.TButton")],
                           sub=sub, accent=T.ACCENTS[self.category],
                           collapse_from=1 if len(blocks) > 1 else None)   # v2.100.0：只展開最新的一版
        if ans == "now":
            self.do_update(info)
        elif ans == "skip":
            self.gui_settings["skip_version"] = info.get("commit") if info.get("by_commit") else info["latest"]
            ST.save_settings(self.gui_settings)
            self.update_btn.pack_forget()

    def do_update(self, info=None):
        self.status("正在下載更新…", "busy")
        self.gui_settings["updated_from"] = self._running_version     # 重開後顯示「這版新增了什麼」
        ST.save_settings(self.gui_settings)

        def work():
            try:
                from .. import updater
                ver = updater.apply_update(info, log=lambda m: self._queue.put(("status", (m, "busy"))))
                self._queue.put(("updated", ver))
            except Exception as e:
                self._queue.put(("update_error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- 設定、重新開啟
    def open_settings(self, tab=None):
        from .settings_dialog import SettingsDialog
        return SettingsDialog(self, tab)

    RESTART_DELAY_S = 10

    def _restart_blocker(self):
        """現在不適合自動重開的原因（正在畫圖、正在量測）；沒有 → ""。"""
        if getattr(self, "_compute_job", None):
            return "正在計算"
        try:
            con = self._measure_alive()
            st = (getattr(con, "status", None) or {}).get("state") if con is not None else None
            if st in ("measuring", "ramping", "stopping"):
                return "正在量測"
        except Exception:
            _swallowed()
        return ""

    def _auto_restart(self, pending, delay=None, force=False):
        """v2.89.1（使用者 2026-12-21）：收了新版（收更新.bat、Yeep Hub、別的視窗更新）→ 自動關掉舊的、開新的。
        倒數幾秒（可以「這次先不要」）；正在計算或量測時先等，做完再重開。每個新版本只做一次；自我測試不做（force 除外）。
        回傳倒數的小視窗（測試用）或 None。"""
        if not force and (os.environ.get("LTA_SELFTEST") or getattr(self, "_asked_restart", None) == pending):
            return None
        why = self._restart_blocker()
        if why:
            self.status(f"已經收了 v{pending}：{why}，做完會自動重新開啟", "warn")
            try:
                self.root.after(15000, lambda: self._auto_restart(pending, delay))   # 不帶 force：自我測試不會真的重開
            except tk.TclError:
                pass
            return None
        self._asked_restart = pending
        if delay is None and (getattr(self, "gui_settings", None) or {}).get("restart_no_countdown"):
            self.status(f"已經收了 v{pending}：直接重新開啟（⚙ 設定 →「更新」可以改回倒數）", "ok")    # v2.92.0
            self.restart()
            return None
        left = [self.RESTART_DELAY_S if delay is None else delay]
        w = tk.Toplevel(self.root)
        w.title("已經收了新版")
        w.transient(self.root)
        w.configure(bg=T.CARD)
        w.resizable(False, False)
        lab = tk.Label(w, text="", bg=T.CARD, fg=T.TEXT, font=T.font(10), justify="left", wraplength=T.px(420),
                       padx=16, pady=12)
        lab.pack(fill="x")
        bar = tk.Frame(w, bg=T.CARD)
        bar.pack(fill="x", padx=12, pady=(0, 12))
        state = {"job": None, "done": False}

        def finish(go):
            if state["done"]:
                return
            state["done"] = True
            if state["job"] is not None:
                try:
                    w.after_cancel(state["job"])
                except tk.TclError:
                    pass
            try:
                w.destroy()
            except tk.TclError:
                pass
            if go:
                self.restart()
            else:
                self.status(f"先不重開：之後點左上角的版本標籤就會套用 v{pending}", "info")

        def tick():
            state["job"] = None
            if left[0] <= 0:
                go_now()
                return
            lab.configure(text=f"軟體資料夾已經更新到 v{pending}（這個視窗還是 v{self._running_version}）。\n"
                               f"{int(math.ceil(left[0]))} 秒後自動關掉這個視窗、開新版（會回到同一個資料庫）。")
            step = min(1.0, left[0])
            left[0] -= step
            try:
                state["job"] = w.after(int(step * 1000), tick)
            except tk.TclError:
                pass
        always = tk.BooleanVar(value=False)
        ttk.Checkbutton(w, text="以後都直接重開，不用倒數", variable=always).pack(anchor="w", padx=14, pady=(0, 6))

        def go_now():
            if always.get():
                self.gui_settings["restart_no_countdown"] = True
                ST.save_settings(self.gui_settings)
            finish(True)
        ttk.Button(bar, text="現在重開", style="Accent.TButton", command=go_now).pack(side="left")
        ttk.Button(bar, style="Ghost.TButton", text="這次先不要", command=lambda: finish(False)).pack(side="right")
        w.always = always
        w.go_now = go_now
        w.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        w.finish = finish
        tick()
        return w

    def _ask_restart(self, pending):
        """v2.69.0：開著的時候收了新版（例如從 Yeep Hub 收）：問一次要不要重新開啟（使用者 2026-12-17：收完新版，
        開著的舊視窗裡找不到新功能、以為打不開）。每個新版本只問一次；自我測試不問。"""
        if os.environ.get("LTA_SELFTEST") or getattr(self, "_asked_restart", None) == pending:
            return False
        self._asked_restart = pending
        try:
            ok = messagebox.askyesno(
                "已經收了新版",
                f"軟體資料夾已經更新到 v{pending}，但這個視窗還是 v{self._running_version}：新功能、新的選單要重新開啟才看得到。\n\n"
                "現在重新開啟嗎？（會回到同一個資料庫；不重開也可以，之後點左上角的版本標籤）", parent=self.root)
        except Exception:
            return False
        if ok:
            self.restart()
        return bool(ok)

    def restart(self):
        """重新開啟軟體（套用介面配色等需要重建畫面的設定）。"""
        exe = sys.executable
        if os.name == "nt" and os.path.basename(exe).lower() == "python.exe":       # 不要跳出黑色視窗
            w_ = os.path.join(os.path.dirname(exe), "pythonw.exe")
            if os.path.exists(w_):
                exe = w_
        args = [exe, "-m", "lta", "app"]
        if self.db:
            args.append(self.db.path)
        try:
            subprocess.Popen(args, cwd=TOOL_ROOT, close_fds=True)
        except Exception as e:
            messagebox.showerror("重新開啟", f"無法重新開啟：{e}", parent=self.root)
            return
        self._close()

    def _reset_params(self):
        a = self.current[self.category]
        for prm in a.global_params:
            var = self.param_vars.get(a.store_key, {}).get(prm.key)
            if var is not None:
                var.set(prm.default if prm.kind == "bool" else str(prm.default))

    def _params(self, per_item=True):
        a = self.current[self.category]
        glob, per = group_params(a)
        vars_ = self.param_vars.get(a.store_key, {})
        saved = self.saved_params.get(a.store_key, {})
        p = {}
        from ..core.registry import is_hidden, hidden_value
        for prm in glob:
            if is_hidden(prm):                       # 使用者隱藏的選項（例如「扣背景」「二極體 ΔIc」）：當作沒勾
                p[prm.key] = hidden_value(prm)
            elif prm.key in vars_:
                p[prm.key] = prm.parse(vars_[prm.key].get())
            elif prm.key in saved:
                p[prm.key] = prm.parse(saved[prm.key])
            else:
                p[prm.key] = prm.default
        store = self.per_run.get(a.store_key, {})
        for prm in per:
            p[prm.key] = ({rid: prm.parse(v) for rid, v in store.get(prm.key, {}).items() if str(v).strip()}
                          if per_item else {})
        if self.raw_mode:                                # v2.115.0「◇ 原始」：會動到資料的參數先當成不處理（設定本身不改）
            from ..core.registry import raw_params
            p = raw_params(a, p)
        return p

    def _plot_params(self):
        """拿去畫圖的參數（v2.160.0）：log₁₀ 永遠最後取 → 功能自己會微分的，交給它微分完再取。"""
        return LOGO.params_for(self.current[self.category], self.steps_now(), self._params())

    # ================================================================== 繪圖
    def _schedule_plot(self, delay=300):
        if not self.autoplot_var.get():
            return
        if self._plot_job is not None:
            self.root.after_cancel(self._plot_job)
        self._cancel_quiet()                             # 自動更新在等的那一次：這次就會畫到了
        self._plot_job = self.root.after(delay, self.plot)

    def _get_ds(self, rid):
        ds = self.cache.get(rid)
        if ds is None:
            ds = self.db.load(rid)
            self.cache[rid] = ds
        return ds

    def _run_sort_key(self):
        """「排序」選的順序：溫度、磁場（名稱裡寫的，沒寫 = 0）、run。"""
        how = self.sort_var.get()
        if how == "溫度":                                       # 同一個溫度（三位有效數字）：再照磁場、run（v2.174.0：圖例一個磁場一個磁場排好）
            from ..core.runfilter import field_settings
            return lambda r: (r.T_K is None, float(f"{r.T_K or 0:.3g}"), next((f[1] for f in field_settings(r.exp_name)), 0.0), r.run_id)
        if how == "磁場":
            from ..core.runfilter import field_settings
            return lambda r: (next((f[1] for f in field_settings(r.exp_name)), 0.0), r.run_id)
        return lambda r: r.run_id

    def _items(self):
        infos = self._selected_infos()
        if not infos:
            return []
        infos.sort(key=self._run_sort_key())
        from ..core.runfilter import labels
        n = len(infos)
        cm = self.cmap_var.get()
        if cm == "自動":
            cm = "tab10" if n <= 10 else "turbo"
        cmap = colormaps[cm]
        qualitative = cm in ("tab10", "tab20")
        # v2.115.0：原始資料模式 = 不做資料處理；v2.160.0：log₁₀ 看功能決定先不做（微分完再取、或不能取）
        steps = LOGO.split(self.current[self.category], self.steps_now(), self._params(per_item=False))[0]
        items = []
        book = Book(self.all_runs, self._get_ds, self.warm_log())         # v2.173.0：分析要看沒有選的那幾筆時用
        self._skipped_empty = skipped = []                # v2.150.0：一次選很多筆，裡面還沒有資料點的（正在量、被中斷）略過，其他的照畫
        for info in infos if n > 1 else ():
            ds = self._get_ds(info.run_id)
            if is_empty(ds):
                skipped.append(info.run_id)
                self.empty_runs().add(info.run_id)
            elif info.ranges is None:                     # 背景還沒看到這一筆：圖例要分「I > 0」「I < 0」（資料已經讀進來了，只看最大最小，不到 1 ms）
                info.ranges = compute_ranges(ds)
        named = labels([i for i in infos if i.run_id not in skipped])
        for k, info in enumerate(infos):
            if cm == "tab10" and self.cmap_var.get() == "自動":
                color = T.PLOT_CYCLE[k % len(T.PLOT_CYCLE)]
            elif qualitative:
                color = cmap(k % cmap.N)
            else:
                color = cmap(0.05 + 0.9 * k / max(n - 1, 1)) if n > 1 else cmap(0.25)
            color = self.run_colors.get(info.run_id, color)
            if info.run_id in skipped:
                continue
            items.append(Item(self._get_ds(info.run_id), self._label(info, named), color, steps=steps))
            items[-1].book = book
        if self.gui_settings.get("stack_dir") == STACK_DIRS[1]:
            items.reverse()                  # 由高溫往上：最高溫在最下面（顏色仍跟著原本的順序）
        return items

    def skipped_text(self):
        """略過的 run 編號：連著的寫成 427–430。"""
        ids = sorted(getattr(self, "_skipped_empty", None) or [])
        out, k = [], 0
        while k < len(ids):
            j = k
            while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
                j += 1
            out.append(str(ids[k]) if j == k else f"{ids[k]}–{ids[j]}")
            k = j + 1
        return "、".join(out)

    def _label(self, info, named=None):
        """圖例的名字。named：選的這幾筆一起看的名字（runfilter.labels）：只寫和別筆不同的條件＋ run 編號；
        都一樣的（溫度、接點…）寫在標題（v2.174.0，使用者 2026-12-27）。"""
        custom = self.run_labels.get(info.run_id)          # 點兩下圖例改過名字：所有圖都用它
        if custom:
            return custom
        mode = self.legend_var.get()
        Tt = fmt_T(info.T_K) if info.T_K is not None else None
        if mode == LEGENDS[0]:
            from ..core.runfilter import labels
            return (named or {}).get(info.run_id) or labels([info])[info.run_id]
        if mode == "溫度" and Tt:
            return Tt
        if mode == "磁場 (run)":
            from ..core.runfilter import field_text
            return f"{field_text(info.exp_name) or 'B = 0'} ({info.run_id})"
        if mode == "日期 (run)" and len(str(info.start or "")) >= 10:      # 不同天量的疊在一起（v2.216.0）
            return f"{int(info.start[5:7])}/{int(info.start[8:10])} ({info.run_id})"
        if mode == "run":
            return f"run {info.run_id}"
        if mode == "實驗描述":
            return f"{info.run_id}: {info.exp_name}"
        return f"{Tt} ({info.run_id})" if Tt else f"run {info.run_id}"

    def _render(self, fig, analysis, items, params):
        fig.clear()
        fig._lta_page = fig._lta_passes = None             # 上一個功能留下的（v2.230.0）
        from . import noise_ui as NZ
        from ..core import spikes as SP, takenout as TO
        SP.USED.clear()
        with M.holder_as(self.holder_for_items(items)), NZ.Ctx(analysis.name, items) as nz:     # 這幾筆量的時候樣品在哪一種 holder（中途換過時照那一段）
            res = analysis.func(fig, items, params)
        try:                                                 # v2.139.0：⌫ 修 noise「只有這張圖」；文字結果寫修過幾處
            fig._lta_taken = TO.count([it.run_id for it in items], res)      # v2.217.0：自己拿掉幾點（線接起來了，圖上看不出來）
            for t_ in TO.lines(fig._lta_taken):
                res.text = (res.text + "\n" if res.text else "") + t_
            fig._lta_nfix = NZ.fix_view(fig, analysis.name, items, res)
            fig._lta_nfix_n = sum(n_ for _k, n_ in fig._lta_nfix) + nz.fixed
            t_ = NZ.note(analysis.name, items, fig._lta_nfix, nz.fixed)
            if t_:
                res.text = (res.text + "\n" if res.text else "") + t_
            from ..core.relabel import note
            t_ = note([it.info for it in items])             # v2.180.0：✎ 改過標籤的：結果文字、存出去的檔都寫得出來原本是多少
            if t_:
                res.text = (res.text + "\n" if res.text else "") + t_
            if fig is self.fig:                              # v2.140.0：電壓頂到上限、減平均的假位移
                self._curve_notes = workbar.checks(self, items)
                self._smooth_part = workbar.smooth_change(self, items)      # v2.203.0：平滑看不看得出差別
                t_ = shift_ui.report(self, items)
                if t_:
                    res.text = (res.text + "\n\n" if res.text else "") + t_
                if self._curve_notes:
                    res.text = "\n".join([n_[0] for n_ in self._curve_notes] + ([res.text] if res.text else []))
                t_ = LOGO.note(LOGO.skipped(analysis, self.steps_now(), params), analysis)
                if t_:
                    res.text = t_ + "\n" + (res.text or "")
                t_ = LOGO.volt_note(items)
                if t_:
                    res.text = t_ + "\n" + (res.text or "")
                if getattr(self, "_skipped_empty", None):       # v2.150.0
                    res.text = (f"略過 {len(self._skipped_empty)} 筆還沒有資料點的 run：{self.skipped_text()}"
                                "（可能還在量測中；有點了重新整理就會加進來）\n" + (res.text or ""))
        except Exception:
            _swallowed()
        if res.title:
            fig.suptitle(res.title, fontsize=10)
        try:
            self._draw_proc_tags(fig, analysis, items, params)   # v2.115.0：角落標「原始」或有作用的處理
        except Exception:
            _swallowed()
        FT.speak(fig, self.fig_lang(), own=self._own_words(analysis))      # v2.191.0：圖上的字用英文（畫面、存圖、複製都一樣）
        return res

    def fig_lang(self):
        """圖上的字用哪一種："zh"（照原本）、"en"。"""
        return "en" if self.gui_settings.get("fig_lang") == "en" else "zh"

    def _own_words(self, a):
        """自己改過的標題、軸名稱、圖例名字：英文時也照你打的。"""
        out, todo = set(self.run_labels.values()), [self.labels.get(a.name)]
        while todo:
            x = todo.pop()
            if isinstance(x, dict):
                todo += list(x.values())
            elif isinstance(x, (list, tuple)):
                todo += list(x)
            elif isinstance(x, str) and x:
                out.add(x)
        return out

    def toggle_fig_lang(self, lang=None):
        """「輸出」→ 圖上的字：中文 ↔ English。介面照舊是中文，只換圖上的字。"""
        lang = lang if lang in FT.LANGS else "zh" if self.fig_lang() == "en" else "en"
        self.gui_settings["fig_lang"] = lang
        ST.save_settings(self.gui_settings)
        if self.result is not None:
            self.plot()
        self.status("圖上的字用英文：畫面、存圖、複製都一樣；你自己改過的名字不動" if lang == "en" else "圖上的字用中文", "ok")
        return lang

    def plot(self):
        try:
            self.fig._lta_legend = self.gui_settings.get("legend_place", "auto")   # v2.100.0：圖例放哪（畫之前就要知道）
        except AttributeError:
            pass
        job, self._plot_job = self._plot_job, None
        if job is not None:                            # v2.142.0：排好「等一下重畫」的也取消，不然同一張圖畫兩次
            try:
                self.root.after_cancel(job)
            except (tk.TclError, ValueError):
                _swallowed()
        if self._dead or not self.db:
            return
        a = self.current[self.category]
        sel_ids = [r.run_id for r in self._selected_infos()]
        self.perf.action = f"畫圖：{a.name}（{len(sel_ids)} 筆）"
        self.cache.pin(sel_ids)                        # 選取中的 run 不會被快取丟掉
        missing = [rid for rid in sel_ids if rid not in self.cache]
        if missing:
            self._load_then_plot(missing)
            return
        job = getattr(self, "_fitlist_job", None)
        if job is not None:                            # v2.170.0：清單的高度先排好再畫圖，不要圖畫完清單才跳一下
            self.root.after_cancel(job)
            self._fit_list()
        try:
            items = self._items()
        except MemoryError:
            self._memory_error("讀取資料")
            return
        except Exception as e:
            self.status(f"讀取資料失敗：{e}", "error")
            return
        if not items and getattr(self, "_skipped_empty", None):
            self._compute_gen += 1
            self._set_busy(None)
            self._message(f"選的 {len(self._skipped_empty)} 筆 run 都還沒有資料點",
                          "可能還在量測中（還沒寫進第一個點），或是量測被中斷的空 run。\n有點了按 F5 重新整理；勾著「量測中自動更新」會自己重畫。")
            self.status(f"選的 run 都還沒有資料點：{self.skipped_text()}", "warn")
            return
        if not items:
            self._compute_gen += 1
            self._set_busy(None)
            self._welcome()
            return
        items = a.use(items)
        if not all(a.supports_condition(it.info.condition) for it in items):
            twin = self._twin(a, items)
            conds = "、".join(sorted({CONDITIONS[it.info.condition]["short"] for it in items}))
            if twin is not None:                  # 例如選了閘極資料、功能是 Ic vs B → 自動換成 Ic vs Vg
                self.current[self.category] = twin
                self._view.setdefault("current", {})[self.category] = twin.name
                if twin.name not in self.features.cards:
                    self._load_feature_list()
                self.features.select(twin.name, notify=False)
                self._build_params()
                self.status(f"選取的是{conds}資料 → 自動改用「{twin.name}」", "ok")
                a = twin
                items = a.use(items)
            else:
                self._set_plot_header(a, items)
                self._compute_gen += 1
                self._set_busy(None)
                self._message(f"「{a.name}」不適用{conds}的資料",
                              f"這個功能適用：{a.conditions_text}\n請在左邊「外加條件」選對應的分類，或換一個功能")
                self.status(f"{a.name}：外加條件不符（選取的是{conds}資料）", "warn")
                return
        bad = sorted({MODES.get(it.mode, {"short": it.mode})["short"] for it in items if not a.supports(it.mode)})
        self._set_plot_header(a, items)
        if bad:
            self._compute_gen += 1
            self._set_busy(None)
            self._message(f"「{a.name}」不支援 {'、'.join(bad)} 的資料",
                          f"這個功能支援：{a.modes_text}\n請換一個功能，或改選其他 run")
            self.status(f"{a.name}：資料模式不符", "warn")
            return
        try:
            params = self._plot_params()
        except Exception as e:
            self._show_error(a, e)
            return
        if a.compute is not None:
            self._start_compute(a, items, params)
        else:
            self._compute_gen += 1
            self._compute_job = None                     # 前面在背景算的被這張取代了（它會自己停，不會再回報）
            self._set_busy(None)
            self._show(a, items, params)

    def _cancel_load(self, event=None):
        """Esc：取消背景讀檔（一次選很多筆、讀到一半不想等）。正在讀的那一筆讀完就停，已經讀好的留在快取。"""
        if getattr(self, "_loading", None) is None or self._loading != self._compute_gen:
            return None
        self._compute_gen += 1
        self._loading = None
        self._set_busy(None)
        self.status("取消讀取了（已經讀好的留著；再選一次就會繼續）", "info")
        return "break"

    def find_setting(self, q):
        """打開 ⚙ 設定並跳到含這個字的那一項（Ctrl+K 的「在設定裡找」用）。"""
        dlg = self.open_settings()
        dlg.find_var.set(q)
        dlg.find(q)
        return dlg

    def _load_then_plot(self, ids):
        """選到還沒讀進來的 run：先在背景讀（畫面不會卡住），讀完再畫。"""
        self._compute_gen += 1
        self._compute_job = None                         # 前面在背景算的被取代了
        gen, db = self._compute_gen, self.db
        self._loading = gen                              # 背景讀檔中（量效能、等畫完時用）
        self._set_busy((0, len(ids), "讀取資料"), soon=True)
        self._poll_soon()

        def work():
            for k, rid in enumerate(ids):
                if gen != self._compute_gen or self._dead:
                    return
                if rid not in self.cache:
                    try:
                        self.cache[rid] = db.load(rid)
                    except MemoryError:
                        self._queue.put(("memory_error", "讀取資料"))
                        return
                    except Exception as e:
                        self._queue.put(("status", (f"run {rid} 讀取失敗：{e}", "error")))
                        if self._loading == gen:             # 這次不讀了（不然會一直當作「讀取中」）
                            self._loading = None
                        return
                self._queue.put(("progress_load", (gen, k + 1, len(ids))))
            self._queue.put(("ready_for_plot", gen))
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- 背景計算
    def _start_compute(self, a, items, params):
        """慢的計算放到背景：介面不會卡住，狀態列顯示進度；可以先畫已完成的那幾筆。"""
        self._compute_gen += 1
        gen = self._compute_gen
        job = dict(gen=gen, a=a, items=items, params=params, t0=time.time(), partial_k=0, partial_t=0.0)
        self._compute_job = job
        self._set_busy((0, len(items), "準備中…"), soon=True)
        self._poll_soon()

        def progress(k, n, text=""):
            if gen != self._compute_gen or self._dead:
                raise _Cancelled()
            self._queue.put(("progress", (gen, k, n, text)))

        def work():
            try:
                data = a.compute(items, dict(params), progress)
                self._queue.put(("computed", (gen, data)))
            except _Cancelled:
                pass
            except MemoryError:
                self._queue.put(("memory_error", "計算"))
            except Exception as e:
                self._queue.put(("compute_error", (gen, e, traceback.format_exc())))
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, gen, k, n, text):
        job = self._compute_job
        if job is None or gen != job["gen"]:
            return
        self._set_busy((k, n, text))
        # 每筆獨立的分析：先畫已經算好的那幾筆（至少間隔 0.6 秒，避免一直重畫）
        a = job["a"]
        # 只有「還要等很久」時才先畫一部分：每畫一次部分結果要花一次完整繪圖的時間，算得快時反而拖慢
        now = time.time()
        elapsed = now - job.get("t0", now)
        remain = elapsed / max(k, 1) * (n - k)
        cost = job.get("partial_cost", self._draw_est.get(a.name, 0.3))
        if a.progressive and n == len(job["items"]) and k >= 2 and k > job["partial_k"] \
                and now - job["partial_t"] > max(0.8, 3 * cost) and remain > max(1.5, 2 * cost):
            job["partial_k"] = k
            t = time.time()
            self._show(a, job["items"][:k], job["params"], partial=(k, n))
            job["partial_cost"] = time.time() - t
            job["partial_t"] = time.time()

    def _on_computed(self, gen, data):
        job = self._compute_job
        if job is None or gen != job["gen"]:
            return
        self._compute_job = None
        params = dict(job["params"])
        params["_data"] = data
        self._set_busy(None)
        self._show(job["a"], job["items"], params, t0=job["t0"])

    def _hub_status(self, a, items):
        self._bump_today("plots")
        return self._hub_status_write(a, items)

    def _hub_status_write(self, a, items):
        """Yeep Hub 卡片的即時數據（yeep-core 的 hubstatus）：最近分析的檔、哪種分析、哪幾個 run。
        context 的 db（檔名不含副檔名）、folder（.db 所在資料夾的名稱，只有名稱、不是完整路徑）、run
        給 Yeep Hub 外掛的按鈕用（例如 D:\\Data\\{folder}）。自我測試沒指定位置時不寫；任何錯誤都不影響畫圖。"""
        if os.environ.get("LTA_SELFTEST") and not os.environ.get("YEEPHUB_STATUS_DIR"):
            return None
        try:
            from ..core import hubstatus
            name = os.path.basename(getattr(self.db, "path", "") or "")
            ids = ", ".join(str(it.run_id) for it in items[:6]) + ("…" if len(items) > 6 else "")
            title = a.title(self.probe)
            ctx = {"run": items[0].run_id} if items else {}
            stem = os.path.splitext(name)[0]
            safe = re.compile(r"^[A-Za-z0-9_. -]{1,80}$")                 # Yeep Hub 只接受這些字元（不能有 / \ ..）
            if stem and safe.match(stem):
                ctx["db"] = stem
            folder = os.path.basename(os.path.dirname(getattr(self.db, "path", "") or ""))
            if folder and safe.match(folder) and ".." not in folder:      # .db 所在的資料夾名稱（不是完整路徑）
                ctx["folder"] = folder
            m = self.SAMPLE_IN_NAME.match(stem or "")                     # 檔名開頭像樣品編號（X001_RT → X001）
            if m:                                                         # Yeep Hub 可以帶到 Magic Tool（v2.54.0）
                ctx["sample"] = m.group(1)
            rows = [("最近分析", name or "—"), ("分析", f"{self.category} {title}"), ("run", ids or "—")]
            live = {r: e for r, e in (getattr(self, "_live_eta", None) or {}).items()
                    if r in (getattr(self, "_live_ids", None) or [])}
            if live:                                                      # 量測中：Yeep Hub 卡片也看得到還要多久
                rows.append(("量測中", "；".join(f"run {r}：{e.get('text') or '…'}" for r, e in live.items())))
            today = self.today_text()                                     # v2.82.0：今天量了幾筆、分析幾次、存幾張圖
            if today:
                rows.append(("今天", today))
            return hubstatus.write(
                "lowtempanalysis", rows,
                line=f"最近一次分析：{name}（{self.category} {title}，run {ids}）{time.strftime('%m/%d %H:%M')}",
                context=ctx)
        except Exception:
            return None

    # ---------------------------------------------------------------- 軟體之間（v2.54.0，yeep-core yeepmsg）
    INBOX_EVERY_S = 2.0
    SAMPLE_IN_NAME = re.compile(r"^([A-Za-z]{1,3}\d{2,4})(?=[_\- .]|$)")

    def _check_inbox(self, now=None):
        """拿走收件匣裡給 LowTempAnalysis 的訊息：
        open（Yeep Hub「用 LowTempAnalysis 打開」：db／folder／sample／run）→ 在知道的資料庫裡找、打開、選那個 run；
        updated（收更新發佈了新版）→ 狀態列說「關掉再打開就是新版」；note → 狀態列。
        只做這幾件事：訊息不能叫它開任意的路徑或執行什麼（只比對已經知道的資料庫名字）。任何錯誤都不影響軟體。"""
        now = time.time() if now is None else now
        if getattr(self, "_dead", False):                   # 換配色重建過：舊的這個不再收（新的 App 會收）
            return []
        if os.environ.get("LTA_SELFTEST") and not os.environ.get("YEEPHUB_STATUS_DIR"):
            return []
        if now - getattr(self, "_inbox_t", 0) < self.INBOX_EVERY_S:
            return []
        self._inbox_t = now
        self._check_shared_look()
        try:
            from ..core import yeepmsg
            if not getattr(self, "_announced", False):          # 說一次「我認得第幾版的訊息格式」（Yeep Hub 體檢比對）
                from .. import __version__ as _ver
                self._announced = bool(yeepmsg.announce("lowtempanalysis", _ver))
            msgs = yeepmsg.take("lowtempanalysis")
        except Exception:
            return []
        for m in msgs:
            try:
                self._handle_message(m)
            except Exception:
                _swallowed()
        return msgs

    def _check_shared_look(self):
        """Yeep Hub 的共用外觀改了（開、關、換深淺色、換字大小）→ 重建畫面一次（資料和選取都保留）。回傳有沒有重建。"""
        prefs = shared_prefs()
        if prefs.get("t") == _LOOK["t"]:
            return False
        if self._shared_look_job is not None:
            return False
        def go():
            self._shared_look_job = None
            if getattr(self, "_dead", False):
                return
            new = self.rebuild()
            if prefs:
                look = "深色" if prefs.get("theme") == "dark" else "淺色"
                new.status(f"跟著 Yeep Hub 的外觀：{look}、字 {float(prefs.get('font_scale') or 1):.0%}"
                           "（Yeep Hub「外觀」可以關）", "ok")
            else:
                new.status("回到自己的外觀設定（Yeep Hub 不再共用外觀）", "ok")
        self._shared_look_job = self.root.after_idle(go)
        return True

    def send_sample_to_magictool(self):
        """把現在這個資料庫的樣品編號傳給 Magic Tool（v2.55.0）：Magic Tool 打開或回到前面時就跳到那個樣品。
        只傳樣品編號（檔名開頭像 X001 才有），不傳路徑或檔案。回傳訊息 id；沒有樣品編號回傳 None。"""
        sample = self.current_sample()
        if not sample:
            self.status("這個資料庫的檔名看不出樣品編號（要像 X001_RT 這樣開頭）", "warn")
            return None
        try:
            from ..core import yeepmsg
            mid = yeepmsg.send("magictool", "open", "lowtempanalysis", {"sample": sample},
                               f"從 LowTempAnalysis：sample {sample}")
        except Exception:
            mid = None
        if mid:
            self.status(f"已傳給 Magic Tool：打開 Magic Tool（或切到它）就會跳到樣品 {sample}", "ok")
        else:
            self.status("傳不出去（寫不了這台電腦的收件匣）", "warn")
        return mid

    # ---------------------------------------------------------------- v2.82.0：🧺 簡報籃、🧪 樣品總覽
    def add_to_basket(self, note=""):
        from . import basket_ui
        e = basket_ui.add(self, note)
        if e is not None:
            self._bump_today("saves")
            basket_ui.show_new(self)
        return e

    def _each_ready(self):
        """有沒有兩個以上的溫度可以各放一頁。"""
        from . import basket_ui
        try:
            return bool(basket_ui.each_groups(self))
        except Exception:
            _swallowed()
            return False

    def add_each_temp(self):
        """每個溫度各一頁放進簡報籃（v2.213.0）。"""
        from . import basket_ui
        return basket_ui.add_each(self)

    def open_basket(self):
        from . import basket_ui
        return basket_ui.open_window(self)

    def open_sample_overview(self):
        from . import sample_ui
        return sample_ui.open_window(self)

    def open_db_picker(self):
        from . import dbpicker
        if not getattr(self, "_db_paths", None) and not self.recent_info():
            return None                                   # 還沒掃到任何資料庫：照原本的下拉（空的）
        dbpicker.open_picker(self)
        return "break"

    def open_file(self):
        """「▤ 開啟舊檔」（Ctrl+O）：最近開過、常用、全部、量過的 notebook 都在這個視窗；什麼都還沒有 → 直接選檔案（v2.135.0）。"""
        if self.open_db_picker() is None:
            self.open_notebooks() if self.recent_nbs() else self._browse_db()
        return "break"

    def open_notebooks(self):
        """「開啟舊檔」視窗的「量過的 notebook」那一頁（量測頁的按鈕也開這個）。"""
        from . import dbpicker
        return dbpicker.open_picker(self, mode="nb")

    def open_sheets(self):
        """上方「◫ 拼圖」（v2.197.0，使用者 2026-12-29「我是指這個要單獨做」）。"""
        from . import sheet_ui
        return sheet_ui.home(self)

    def open_library(self, tab=None):
        from . import library_ui
        return library_ui.open_window(self, tab=tab)

    def add_to_paper(self, name=None):
        from . import library_ui
        return library_ui.add_to_paper(self, name)

    def export_settings_pack(self, path=None):
        """📦 設定包（v2.84.0）：介面設定打包成 zip（不含 token、密碼、這台電腦的路徑）。"""
        from ..core import settingspack as SP
        from .. import __version__
        if path is None:
            path = filedialog.asksaveasfilename(parent=self.root, title="匯出設定包", defaultextension=".zip",
                                                initialfile=f"LowTempAnalysis設定_{time.strftime('%Y%m%d')}.zip",
                                                filetypes=[("ZIP", "*.zip")])
        if not path:
            return None
        p, n = SP.export(self.gui_settings, path, __version__)
        self.status(f"📦 設定包存好了（{n} 項）：{os.path.basename(p)}", "ok")
        return p

    def import_settings_pack(self, path=None):
        """📥 匯入設定包：有的蓋過去、沒有的留著；匯入前的設定先備份成 gui_settings_匯入前_<時間>.json。"""
        from ..core import settingspack as SP
        if path is None:
            path = filedialog.askopenfilename(parent=self.root, title="匯入設定包", filetypes=[("ZIP", "*.zip")])
        if not path:
            return None
        try:
            inc = SP.read(path)
        except ValueError as e:
            messagebox.showerror("匯入設定包", str(e), parent=self.root)
            return None
        bak = os.path.join(os.path.dirname(ST.settings_path()), f"gui_settings_匯入前_{time.strftime('%Y%m%d_%H%M%S')}.json")
        try:
            with open(bak, "w", encoding="utf-8") as f:
                json.dump(self.gui_settings, f, ensure_ascii=False, indent=1)
        except OSError:
            bak = None
        changed = SP.merge(self.gui_settings, inc)
        ST.save_settings(self.gui_settings)
        self.status(f"📥 匯入了 {len(changed)} 項設定（重新開啟後全部生效）" + ("，原本的設定有備份" if bak else ""), "ok")
        return changed

    def open_perf_report(self):
        from . import perf_ui
        return perf_ui.open_window(self)

    def startup_done(self, seconds, steps=None):
        """launcher 開好視窗後呼叫（v2.84.0）：記下開啟花了幾秒，版本號旁邊顯示、滑鼠移上去看最近幾次；點一下開效能報告。
        steps（v2.104.0）：{步驟名稱: 秒}，載入數值、載入繪圖、載入分析功能、建立視窗、載入畫面最少停留各花多久。"""
        self._startup_s = float(seconds)
        self._startup_steps = dict(steps or {})
        try:
            self.perf.record("startup", what="開啟軟體", s=round(self._startup_s, 2))
            if self._startup_steps:
                self.perf.record("startup_steps", **{k: round(float(v), 3) for k, v in self._startup_steps.items()})
        except Exception:
            _swallowed()
        hist = [float(x) for x in (self.gui_settings.get("startup_hist") or []) if isinstance(x, (int, float))][-4:]
        hist.append(round(self._startup_s, 2))
        self.gui_settings["startup_hist"] = hist
        self._save_gui()
        lab = getattr(self, "_ver_lab", None)
        if lab is not None:
            from .. import __version__
            try:
                lab.config(text=f"v{__version__} · {self._startup_s:.1f} s")
                Tooltip(lab, "這次開啟花了幾秒（最近幾次：" + "、".join(f"{x:.1f}" for x in hist) + " 秒）。點一下：⏱ 效能報告")
            except tk.TclError:
                pass

    def _bump_today(self, key):
        """今天做了幾次（量了、分析、存圖）：給 Yeep Hub 卡片的「今天」那一列（v2.82.0）。"""
        day = time.strftime("%Y-%m-%d")
        t = dict(self.gui_settings.get("today") or {})
        if t.get("date") != day:
            t = {"date": day}
        t[key] = int(t.get(key, 0)) + 1
        self.gui_settings["today"] = t
        return t

    def today_text(self):
        """「今天：量 5 筆・分析 12 次・存圖 3 張」；這個資料庫今天開始量的 run 也算。"""
        day = time.strftime("%Y-%m-%d")
        t = self.gui_settings.get("today") or {}
        t = t if t.get("date") == day else {}
        runs = [r for r in (self.all_runs or []) if str(getattr(r, "start", ""))[:10] == day]
        parts = []
        if runs:
            ids = [r.run_id for r in runs]
            parts.append(f"量 {len(runs)} 筆（{min(ids)}–{max(ids)}）" if len(ids) > 1 else f"量 run {ids[0]}")
        if t.get("plots"):
            parts.append(f"分析 {t['plots']} 次")
        if t.get("saves"):
            parts.append(f"存圖 {t['saves']} 張")
        return "・".join(parts)

    # ---------------------------------------------------------------- v2.82.0：Magic Tool 的製程紀錄（core/fabinfo）
    def fab_record(self):
        """這個資料庫的樣品在 Magic Tool 的製程紀錄（樣品資料夾的 <資料夾>.json）；沒有 → None。依資料庫記住（不重複讀）。"""
        path = getattr(self.db, "path", None) if self.db else None
        if not path:
            return None
        memo = self.__dict__.setdefault("_fab_memo", {})
        if path not in memo:
            from ..core import fabinfo as FI
            try:
                memo[path] = FI.find_record(path)[1]
            except Exception:
                memo[path] = None
        return memo[path]

    def fab_summary(self):
        rec = self.fab_record()
        if not rec:
            return ""
        from ..core import fabinfo as FI
        return FI.summary(rec)

    def fab_gate_suggestion(self):
        rec = self.fab_record()
        if not rec:
            return None
        from ..core import fabinfo as FI
        return FI.gate_suggestion(rec)

    def current_sample(self):
        stem = os.path.splitext(os.path.basename(getattr(self.db, "path", "") or ""))[0]
        m = self.SAMPLE_IN_NAME.match(stem or "")
        return m.group(1) if m else None

    def _find_db(self, ctx):
        """在知道的資料庫（下拉清單）裡找訊息說的那一個：db 名字一樣 → 同資料夾名的優先；不然名字裡有 sample 的、最新的那個。"""
        paths = dict(getattr(self, "_db_paths", None) or {})
        stem = lambda p: os.path.splitext(os.path.basename(p))[0]                      # noqa: E731
        folder = lambda p: os.path.basename(os.path.dirname(p))                         # noqa: E731
        if ctx.get("db"):
            hits = [p for p in paths.values() if stem(p) == ctx["db"]]
            if ctx.get("folder"):
                hits = [p for p in hits if folder(p) == ctx["folder"]] or hits
            if hits:
                return hits[0]
        if ctx.get("sample"):
            want = ctx["sample"].lower()
            hits = [p for p in paths.values() if want in stem(p).lower()]
            if hits:
                return max(hits, key=lambda p: db_mtime(p) or 0)
        return None

    def _handle_message(self, m):
        ctx, frm = m.get("context") or {}, m.get("from") or ""
        who = {"yeephub": "Yeep Hub", "magictool": "Magic Tool"}.get(frm, frm)
        if m["kind"] == "updated":
            ver = ctx.get("version") or ""
            self.status(f"新版{(' v' + ver) if ver else ''} 已發佈：關掉 LowTempAnalysis 再打開就是新版", "ok")
            return "updated"
        if m["kind"] == "note":
            self.status(f"{who}：{m.get('text') or ''}", "info")
            return "note"
        if m["kind"] != "open":
            return None
        path = self._find_db(ctx)
        what = "、".join(f"{k} {v}" for k, v in ctx.items())
        if not path:
            self.status(f"{who} 要我打開 {what}，但下拉清單裡的資料庫找不到：請自己開一下（之後就記得了）", "warn")
            return "missing"
        run = ctx.get("run")
        self._pending_run = int(run) if run and str(run).isdigit() else None
        if self.db is not None and os.path.normcase(getattr(self.db, "path", "")) == os.path.normcase(path):
            self._select_pending_run()
        else:
            self.open_db(path)
        self.status(f"{who} 叫我打開 {os.path.basename(path)}" + (f"、run {run}" if run else ""), "ok")
        try:
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass
        return "open"

    def _select_pending_run(self):
        run, self._pending_run = getattr(self, "_pending_run", None), None
        if run is None or self.db is None:
            return False
        if run not in {r.run_id for r in self.all_runs}:
            self.status(f"這個資料庫裡沒有 run {run}", "warn")
            return False
        try:
            from ..ai.tools import _switch_to_runs
            _switch_to_runs(self, [run])
            return True
        except Exception as e:
            self.status(f"選不到 run {run}：{e}", "warn")
            return False

    def _on_compute_error(self, gen, err, tb):
        job = self._compute_job
        if job is None or gen != job["gen"]:
            return
        self._compute_job = None
        self._set_busy(None)
        print(tb, file=sys.stderr)
        self._show_error(job["a"], err, tb)

    # ---------------------------------------------------------------- 圖上方的細進度條
    def _draw_progress(self, frac, text="", background=False):
        """frac = 0–1（None = 不知道多久，來回跑）。background = 背景計算（介面沒卡住，可以有動畫）。"""
        try:
            self._draw_on = True
            self._draw_frac = frac
            acc = T.ACCENTS[self.category]
            self.draw_lab.configure(text="⏳ " + text if text else "", fg=acc["text"])
            self._paint_draw_bar()
            if frac is None and background and self._draw_anim is None:
                self._draw_tick(0)
            if not background:
                self.draw_bar.update_idletasks()        # 主執行緒馬上要開始畫圖：先把進度條畫出來
        except (tk.TclError, AttributeError):
            pass

    def _paint_draw_bar(self, phase=None):
        c = self.draw_bar
        c.delete("all")
        w = max(c.winfo_width(), 1)
        h = max(c.winfo_height(), 1)
        acc = T.ACCENTS[self.category]
        c.create_rectangle(0, 0, w, h, fill=acc["soft"], width=0)
        frac = getattr(self, "_draw_frac", None)
        if frac is None:                                  # 不知道要多久：一小段來回跑
            ph = phase if phase is not None else 0
            x = (ph % 100) / 100 * (w + w * 0.25) - w * 0.25
            c.create_rectangle(x, 0, x + w * 0.25, h, fill=acc["main"], width=0)
        else:
            c.create_rectangle(0, 0, w * max(0.0, min(frac, 1.0)), h, fill=acc["main"], width=0)

    def _draw_tick(self, phase):
        if not self._draw_on or getattr(self, "_draw_frac", 0) is not None:
            self._draw_anim = None
            return
        try:
            self._paint_draw_bar(phase)
            self._draw_anim = self.root.after(40, lambda: self._draw_tick(phase + 3))
        except tk.TclError:
            self._draw_anim = None

    # ---------------------------------------------------------------- 背景預先算下一筆
    def _schedule_prefetch(self, a, items, params):
        """只看一筆時：畫完 0.4 秒後在背景先算好清單裡的下一筆（微分、B₀、資料處理），按 ↓ 時幾乎不用等。
        只算不畫（畫圖一定要在主執行緒）；結果放在資料本身和計算快取裡。"""
        if not self.gui_settings.get("prefetch", True) or os.environ.get("LTA_SELFTEST") or self.lite:
            return
        if a.compute is None and len(items) == 1:
            fn = lambda: self._prefetch(a, items[0], dict(params))
        elif a.prefetch is not None:                    # 重的分析（轉折點、二次微分）：先算鄰近溫度的逐筆部分
            fn = lambda: self._prefetch_heavy(a, items, {k: v for k, v in params.items() if k != "_data"})
        else:
            return
        job = getattr(self, "_prefetch_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()
        self._prefetch_job = self.root.after(400, fn)

    def _neighbor_runs(self, k_each=2):
        """清單裡緊鄰目前選取範圍的 run（上下各 k_each 筆，沒選到的）。"""
        rows = list(self.tree.get_children())
        sel = [rows.index(i) for i in self.tree.selection() if i in rows]
        if not sel:
            return []
        lo, hi = min(sel), max(sel)
        picked = set(sel)
        out = []
        for j in list(range(hi + 1, hi + 1 + k_each)) + list(range(lo - 1, lo - 1 - k_each, -1)):
            if 0 <= j < len(rows) and j not in picked:
                out.append(int(rows[j]))
        return out

    def _prefetch_heavy(self, a, items, params):
        """停在某幾筆時：背景先把清單上下相鄰的 run 的逐筆計算（每筆的二次微分、線性化 dV/dI）放進快取，
        多選一筆、按 ↓ 換一組時，重的分析只要算追蹤那一步。"""
        self._prefetch_job = None
        if self._dead or self._compute_job is not None or self._plot_job is not None or getattr(self, "_prefetching", False):
            return
        db, steps = self.db, items[0].all_steps if items else []
        targets = []
        for rid in self._neighbor_runs():
            try:
                info = db.info(rid)
            except Exception:
                continue
            if a.accepts(info):
                targets.append(rid)
        if not targets:
            return
        self._prefetching = True
        cache = self.cache

        def work():
            t = time.perf_counter()
            done = 0
            try:
                its = []
                for rid in targets:
                    if self._dead or self._plot_job is not None or self._compute_job is not None:
                        return
                    ds = cache.get(rid)
                    if ds is None:
                        ds = db.load(rid)
                        cache[rid] = ds
                    its.append(Item(ds, str(rid), "C0", steps=steps))
                try:
                    a.prefetch(its, dict(params))
                    done = len(its)
                except Exception:
                    _swallowed()
            except Exception:
                _swallowed()
            finally:
                self._prefetching = False
                try:
                    self.perf.record("prefetch", analysis=a.name, s=time.perf_counter() - t, n=done, heavy=True)
                except Exception:
                    _swallowed()
        BG.start(work, "prefetch-heavy")

    def _prefetch(self, a, item, params):
        self._prefetch_job = None
        if self._dead or self._compute_job is not None or self._plot_job is not None or getattr(self, "_prefetching", False):
            return
        rows = list(self.tree.get_children())
        sel = [i for i in self.tree.selection() if i in rows]
        if len(sel) != 1:
            return
        k = rows.index(sel[0])
        targets = [int(rows[j]) for j in (k + 1, k - 1) if 0 <= j < len(rows)]
        if not targets:
            return
        db, steps = self.db, item.all_steps
        infos = {}
        for rid in targets:
            try:
                info = db.info(rid)
            except Exception:
                continue
            if a.accepts(info):
                infos[rid] = info
        if not infos:
            return
        self._prefetching = True
        cache = self.cache

        def work():
            from matplotlib.figure import Figure
            t = time.perf_counter()
            done = 0
            try:
                for rid in infos:
                    if self._dead or self._plot_job is not None or self._compute_job is not None:
                        break
                    ds = cache.get(rid)
                    if ds is None:
                        ds = db.load(rid)
                        cache[rid] = ds
                    it = Item(ds, str(rid), "C0", steps=steps)
                    try:
                        a.func(Figure(figsize=(6, 4)), [it], dict(params))
                        done += 1
                    except Exception:
                        _swallowed()
            except Exception:
                _swallowed()
            finally:
                self._prefetching = False
                try:
                    self.perf.record("prefetch", analysis=a.name, s=time.perf_counter() - t, n=done)
                except Exception:
                    _swallowed()
        BG.start(work, "prefetch")

    def _draw_done(self):
        self._draw_on = False
        try:
            if self._draw_anim is not None:
                self.root.after_cancel(self._draw_anim)
            self._draw_anim = None
            self.draw_bar.delete("all")
            self.draw_lab.configure(text="")
        except (tk.TclError, AttributeError):
            pass

    # ---------------------------------------------------------------- 🕘 最近改的設定
    @staticmethod
    def _fmt_val(v):
        if v is True:
            return "打勾"
        if v is False:
            return "取消"
        t = str(v)
        if not t.strip():
            return "（空白）"
        return t if len(t) <= 24 else t[:23] + "…"

    def _analysis_by_store(self, store, key=None):
        """這組設定的功能；給 key → 有那個參數的優先（好幾個功能共用一組設定時）。"""
        found = [x for lst in self.analyses.values() for x in lst if x.store_key == store]
        return next((x for x in found if key and any(q.key == key for q in x.params)), found[0] if found else None)

    def _log_setting(self, store, prm, old, new):
        if old is None or old == new:
            return
        if not getattr(self, "_undoing", False):
            self.use(f"param:{prm.label}")
        now = time.time()
        log = self._setting_log
        last = log[-1] if log else None
        if (last and last["store"] == store and last["key"] == prm.key and prm.kind not in ("bool", "choice")
                and now - last["t"] < 3 and not self._restoring and not self._undoing and not last.get("restore")):
            last["new"], last["t"] = new, now          # 連續打字：合併成一筆
            if last["new"] == last["old"]:
                log.pop()
        else:
            a = self._analysis_by_store(store)
            log.append(dict(t=now, store=store, name=a.name if a else store,
                            title=a.title(self.probe) if a else store,
                            key=prm.key, label=self._re_short.sub("", prm.label).strip() or prm.label,
                            old=old, new=new, kind=prm.kind,
                            restore=("Ctrl+Z" if self._undoing else self._restoring)))
            del log[:-self.LOG_KEEP]
        try:
            n = len(log)
            self.log_btn.configure(text=f"🕘 最近改的設定（{n}）" if n else "🕘 最近改的設定")
        except (tk.TclError, AttributeError):
            pass
        win = getattr(self, "_log_win", None)
        if win is not None and not self._restoring:
            try:
                if win.winfo_exists():
                    self._fill_setting_log()
            except tk.TclError:
                pass

    def _current_value(self, e):
        var = self.param_vars.get(e["store"], {}).get(e["key"])
        return None if var is None else var.get()

    def _apply_setting_values(self, values, name, note):
        """values = {(store, key): 值}；先切到那個功能，再一次改好、重畫。"""
        from .guide import goto_feature
        a = self._analysis_by_store(next(iter(values))[0]) if values else None
        if a is not None and a.name != self.current[self.category].name:
            goto_feature(self, a.name)
        self._restoring = True
        self._begin_group()                                # 一次改回好幾個 = Ctrl+Z 一步
        try:
            for (store, key), v in values.items():
                var = self.param_vars.get(store, {}).get(key)
                if var is not None and var.get() != v:
                    var.set(v)
        finally:
            self._restoring = False
            self._end_group()
        self._refresh_active()
        if self._plot_job is not None:                     # 改值時排的重畫取消，直接畫一次
            try:
                self.root.after_cancel(self._plot_job)
            except Exception:
                _swallowed()
            self._plot_job = None
        self.plot()
        self.status(note, "ok")
        if getattr(self, "_log_win", None) is not None:
            try:
                self._fill_setting_log()
            except tk.TclError:
                pass

    def revert_setting(self, idx):
        """改回：只把這一個設定改回改之前的值。"""
        e = self._setting_log[idx]
        self._apply_setting_values({(e["store"], e["key"]): e["old"]}, e["name"],
                                   f"已改回：{e['label']} = {self._fmt_val(e['old'])}（可以在 🕘 再改回來）")

    def revert_to_before(self, idx):
        """回到這之前：這一筆和之後改的設定全部回到這一筆改之前的樣子。"""
        vals = {}
        for e in reversed(self._setting_log[idx:]):         # 從最新往回：最早的那一筆的「改之前」會留下
            vals[(e["store"], e["key"])] = e["old"]
        n = len(self._setting_log) - idx
        e0 = self._setting_log[idx]
        self._apply_setting_values(vals, e0["name"],
                                   f"已回到「{e0['label']}」改之前（共 {len(vals)} 個設定、{n} 次修改）")

    def show_setting_log(self):
        old = getattr(self, "_log_win", None)
        try:
            if old is not None and old.winfo_exists():
                old.lift()
                self._fill_setting_log()
                return old
        except tk.TclError:
            pass
        win = tk.Toplevel(self.root)
        win.title("🕘 最近改的設定")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        self._log_win = win
        head = tk.Frame(win, bg=T.CARD)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text="🕘 最近改的設定（新的在上面）", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                 font=T.font(11, "bold")).pack(side="left")
        ttk.Button(head, text="清空紀錄", style="Ghost.TButton",
                   command=lambda: (self._setting_log.clear(), self._fill_setting_log(),
                                    self.log_btn.configure(text="🕘 最近改的設定"),
                                    self._schedule_save(10))).pack(side="right")
        tk.Label(win, text="「改回」= 只把那一個設定改回去；「回到這之前」= 那一次和之後改的全部回到那之前。"
                 "改回去之後也會記在這裡，可以再改回來。", bg=T.CARD, fg=T.MUTED, font=T.font(9),
                 justify="left", wraplength=T.px(560)).pack(anchor="w", padx=12)
        from .widgets import ScrollFrame
        self._log_sf = ScrollFrame(win, bg=T.CARD)
        self._log_sf.pack(fill="both", expand=True, padx=8, pady=8)
        win.bind("<Escape>", lambda e: win.destroy())
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(T.px(700), int(sw * 0.9)), min(T.px(460), int(sh * 0.7))
        try:
            x = self.root.winfo_rootx() + self.root.winfo_width() - w - 20
            y = self.root.winfo_rooty() + self.root.winfo_height() - h - 60
            win.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        except Exception:
            win.geometry(f"{w}x{h}")
        self._fill_setting_log()
        return win

    def _fill_setting_log(self):
        body = self._log_sf.body
        for w in body.winfo_children():
            w.destroy()
        log = self._setting_log
        if not log:
            tk.Label(body, text="還沒有改過任何設定。改了參數、勾選框、下拉選單之後會列在這裡。", bg=T.CARD, fg=T.NOTE,
                     font=T.font(9)).pack(anchor="w", padx=6, pady=10)
            return
        cur_name = self.current[self.category].name
        for idx in range(len(log) - 1, -1, -1):
            e = log[idx]
            row = tk.Frame(body, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
            row.pack(fill="x", padx=4, pady=2)
            left = tk.Frame(row, bg=T.CARD)
            left.pack(side="left", fill="x", expand=True, padx=8, pady=4)
            when = time.strftime("%H:%M:%S", time.localtime(e["t"]))
            feat = e["title"] + ("" if e["name"] == cur_name else "　（另一個功能）")
            tag = {"Ctrl+Z": "　↶ 復原 / 重做"}.get(e.get("restore"), "　↶ 改回" if e.get("restore") else "")
            tk.Label(left, text=f"{when}　{feat}{tag}", bg=T.CARD, fg=T.NOTE,
                     font=T.font(8), anchor="w").pack(fill="x")
            tk.Label(left, text=f"{e['label']}：{self._fmt_val(e['old'])} → {self._fmt_val(e['new'])}", bg=T.CARD,
                     fg=T.TEXT, font=T.font(10), anchor="w", justify="left", wraplength=T.px(420)).pack(fill="x")
            same = self._current_value(e) == e["old"]
            b1 = ttk.Button(row, text="目前就是改之前的值" if same else "改回", style="Small.TButton",
                            command=lambda i=idx: self.revert_setting(i))
            b1.pack(side="right", padx=(2, 8), pady=4)
            if same:
                b1.state(["disabled"])
            if idx < len(log) - 1:
                ttk.Button(row, text="回到這之前", style="Small.TButton",
                           command=lambda i=idx: self.revert_to_before(i)).pack(side="right", padx=2, pady=4)

    PROGRESS_S = 0.7                    # 畫得比這個久才顯示「繪圖中…」：舊的圖會留到新的畫好，很快的就不用，不然每點一下字和進度條都閃一次（v2.168.0）
    BUSY_AFTER_MS = 150                 # 背景在這段時間內做完就不顯示進度：不然點一下、進度條和膠囊就閃一下（v2.168.0）

    def _set_busy(self, state, soon=False):
        """state = (k, n, 說明) 顯示進度；None = 結束。soon：剛交給背景，很快就好的不用顯示。"""
        if state is not None and (soon or getattr(self, "_busy_wait", None) is not None):
            self._busy_next = state
            if soon:
                self._busy_stop()
                self._busy_wait = self.root.after(self.BUSY_AFTER_MS, self._busy_show)
            return
        self._busy_stop()
        try:
            isl = getattr(self, "island", None)
            if state is None:
                if isl is not None:
                    isl.busy(None)
                self.progress_bar.pack_forget()
                self.progress_lab.pack_forget()
                self.cancel_btn.pack_forget()
                self._busy_since = None
                self._draw_done()
                SKEL.idle(self)
                return
            k, n, text = state
            if isl is not None:
                isl.busy(k, n, text)
            told = isl is not None and isl.shown and bool(isl.text)      # 動態島已經寫了：標題右邊就不再寫一次（v2.216.0）
            self._draw_progress(k / n if n else None, "" if told else f"{text}　{k}/{n}" if n else text, background=True)
            self.progress_bar.configure(maximum=max(n, 1), value=k)
            self.progress_lab.configure(text=f"{text}　{k}/{n}" if n else text)
            if not self.progress_bar.winfo_ismapped():
                self.cancel_btn.pack(side="right", padx=(0, 8))
                self.progress_lab.pack(side="right", padx=(4, 8))
                self.progress_bar.pack(side="right", pady=3)
                self._busy_since = time.time()
            if SKEL.busy(self):                               # v2.216.0：還沒有圖 → 灰色的圖框；是別的功能的圖 → 變淡
                SKEL.arm(self)
        except tk.TclError:
            pass

    def _busy_stop(self):
        job, self._busy_wait = getattr(self, "_busy_wait", None), None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                _swallowed()

    def _busy_show(self):
        self._busy_wait = None
        if not self._dead:
            self._set_busy(self._busy_next)

    def _show_error(self, a, e, tb=None):
        if tb is None:
            traceback.print_exc()
        tb = tb or traceback.format_exc()
        self.result = None
        self._draggables = []
        self._show_cards([])
        from .. import helptext as H
        err_text = f"{type(e).__name__}: {e}\n{tb}"
        fix = H.suggest_fix(a.name, err_text)
        _fx = self._fix_actions(a, fix[2] if fix else None, err_text)
        self._show_fixes(_fx, keep=len(_fx))                # 解法：全部直接顯示
        self.set_section_status({})
        body = why = self._plain_error(a, e, err_text)
        if fix:
            body += f"\n\n可能的解法：{fix[0]}\n{fix[1]}"
        else:
            body += "\n\n參數區上方的「怎麼用 → 常見問題」可能有答案；還是不行就用 ▾ 工具 →「打包錯誤記錄」傳給維護者。"
        # v2.137.0：資料不合、設定不對（ValueError）是平常會遇到的，不要用紅色的「發生錯誤」嚇人；真的程式錯誤才用紅色
        plain = isinstance(e, ValueError) and "\n" not in str(e)
        self._message("這筆資料還畫不出這張圖" if plain else "發生錯誤", body, error=not plain)
        head = why.rstrip() + "\n" + (f"可能的解法：{fix[0]}。{fix[1]}\n" if fix else "") + "\n── 下面是給維護者看的細節 ──\n"
        self._set_text(f"{a.name}：{'還畫不出來' if plain else '發生錯誤'}", head + tb, error=True)
        self.status(("畫不出來：" if plain else "發生錯誤：") + " ".join(why.split())[:120] + (f"　→ {fix[0]}" if fix else ""), "error")

    # ---------------------------------------------------------------- 一鍵套用解法
    import re as _re_mod
    _re_short = _re_mod.compile(r"（[^）]*）|\([^)]*\)")
    FIX_VISIBLE = 3                                       # 圖上方一鍵按鈕：最多直接顯示幾個（其他收進「⋯ 更多」）
    FIX_GROUPS = (("存檔、讀回", ("⇩", "⇧", "存", "讀回", "匯出", "CSV")), ("跳轉", ("→", "下一步", "跳")),
                  ("復原", ("↺", "放回", "用回", "復原", "清掉")))

    @staticmethod
    def _fix_key(text):
        return "fix:" + re.sub(r"\d+", "#", str(text)).strip()

    def _fix_group(self, text):
        for name, words in self.FIX_GROUPS:
            if any(w in str(text) for w in words):
                return name
        return "其他"

    def _fix_split(self, actions, keep=0):
        """(直接顯示的, 收進「⋯ 更多」的)：解法（keep 個）一定顯示；其他照用了幾次排，最多顯示到 FIX_VISIBLE 個。"""
        a_ = self.current.get(self.category)
        steps = self._steps_of(a_)
        i_ = self._step_i.get(a_.name) if (steps and a_ is not None) else None
        if i_ is not None and steps[i_][2] is not None:   # 步驟列：只直接顯示這一步的按鈕，其他收進「⋯ 更多」
            pre = tuple(steps[i_][2])
            head = list(actions[:keep])
            mine = [x for x in actions[keep:] if pre and str(x[0]).startswith(pre)]
            other = [x for x in actions[keep:] if x not in mine]
            return head + mine, other
        if len(actions) <= self.FIX_VISIBLE + 1:
            return list(actions), []
        head, rest = list(actions[:keep]), list(actions[keep:])
        u = getattr(self, "usage", None)
        order = sorted(range(len(rest)), key=lambda i: (-(u.count(self._fix_key(rest[i][0])) if u else 0), i))
        n_show = max(2, self.FIX_VISIBLE - len(head))
        show = [rest[i] for i in sorted(order[:n_show])]
        more = [rest[i] for i in order[n_show:]]
        return head + show, more

    def _fix_more_menu(self, more):
        """「⋯ 更多」的選單：分成存檔讀回、跳轉、復原、其他，每組照用了幾次排（_fix_split 已經排好）。"""
        m = tk.Menu(self.root, tearoff=0)
        groups = {}
        for text, fn in more:
            groups.setdefault(self._fix_group(text), []).append((text, fn))
        first = True
        for name in [g for g, _w in self.FIX_GROUPS] + ["其他"]:
            if name not in groups:
                continue
            if not first:
                m.add_separator()
            first = False
            m.add_command(label=f"— {name} —", state="disabled")
            for text, fn in groups[name]:
                m.add_command(label=text, command=lambda f=fn, t=text: self._run_fix(f, t))
        secs = self.text_sections()
        if sum(1 for _h, t_ in secs if t_.strip()) >= 2:   # v2.68.0：文字結果的某一段直接複製（不用整段選）
            if not first:
                m.add_separator()
            sub = tk.Menu(m, tearoff=0)
            for k, (title, txt) in enumerate(secs):
                if txt.strip():
                    sub.add_command(label=title or f"第 {k + 1} 段", command=lambda k_=k: self.copy_text_section(k_))
            sub.add_separator()
            sub.add_command(label="全部文字", command=lambda: self.copy_text_section(None))
            m.add_cascade(label="⧉ 複製文字結果的一段", menu=sub)
        return m

    def text_sections(self):
        """文字結果分成段（空行分開）：[(小標題, 那一段的文字)]；第一段是「摘要」。"""
        last = getattr(self, "_text_last", None)
        body = str(last[1]) if last else str(getattr(getattr(self, "result", None), "text", "") or "")
        out = []
        if not body.strip():
            return out
        for k, blk in enumerate(body.split("\n\n")):          # 和 _insert_folded 同樣的分法（第 k 段 = 小標題 k）
            first_line = (blk.strip().split("\n") or [""])[0].strip()
            title = "摘要" if k == 0 else (first_line[:30] + ("…" if len(first_line) > 30 else ""))
            out.append((title, blk.strip("\n")))
        return out

    def copy_text_section(self, k):
        """複製文字結果的第 k 段（None = 全部）。回傳複製的文字。"""
        secs = self.text_sections()
        if k is None:
            text = "\n\n".join(t for _h, t in secs if t.strip())
            label = "全部文字"
        elif 0 <= k < len(secs):
            label, text = secs[k]
        else:
            return ""
        self.copy_text(text, f"已複製文字結果「{label}」（{text.count(chr(10)) + 1} 行）")
        return text

    def _show_fixes(self, actions, keep=0):
        """在圖上方顯示解法按鈕；actions = [(按鈕文字, 動作)]，空的就收起來。
        v2.68.0：按鈕多時只顯示解法 ＋ 最常用的幾個，其他收進「⋯ 更多（N）」（分組、照用了幾次排）。"""
        self._fix_actions_shown = [t for t, _ in actions]
        self._fix_list = list(actions)
        show, more = self._fix_split(list(actions), keep)
        self._fix_visible, self._fix_more = [t for t, _f in show], [t for t, _f in more]
        self._fix_t = 0.0                                    # 新的一排：可以按了
        try:
            tail = bool(more) or len(self.text_sections()) >= 3
            shape = (len(show), tail)
            flow = getattr(self, "_fix_flow", None)
            if actions and shape == getattr(self, "_fix_shape", None) and flow is not None and flow.winfo_exists() \
                    and all(b.winfo_exists() for b, _t in self._fix_btns) and (self._fix_tail is None or self._fix_tail.winfo_exists()):
                self._fix_n = len(actions)                   # 同樣幾顆：只換字和動作（整排重建會空白一下、按到一半的按鈕也會不見；v2.168.0）
                for (b, _was), (text, fn) in zip(self._fix_btns, show):
                    b._lta_full = text
                    b.configure(text=self._fix_short(text), command=lambda f=fn, t=text: self._click_fix(f, t))
                self._fix_btns = [(b, text) for (b, _was), (text, _fn) in zip(self._fix_btns, show)]
                if self._fix_tail is not None:
                    self._fix_tail.configure(text=f"⋯ 更多（{len(more)}）" if more else "⋯ 更多",
                                             command=lambda b=self._fix_tail, mm=more: self._popup_fix_more(b, mm))
                self._merge_aux_into_fix()
                self._relayout_head()
                return
            self._fix_shape, self._fix_tail, self._aux_sig = shape if actions else None, None, None
            for w in self.fix_bar.winfo_children():
                w.destroy()
            self._fix_n = len(actions)
            self._fix_btns = []
            if actions:
                flow = Flow(self.fix_bar, bg=T.CARD, gap=T.px(6), pady=T.px(2))     # 按鈕多、字長時換行（窄螢幕不被切掉）
                flow.pack(fill="x")
                tk.Label(flow.group(), text="一鍵：", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack()
                for k, (text, fn) in enumerate(show):      # v2.76.0：只有第一個（最該按的）是主色，其他是淡的
                    shown = self._fix_short(text)              # v2.85.0：太長的字縮短（完整的在滑鼠提示），一列放得下
                    fb = ttk.Button(flow.group(), text=shown, style="SmallAccent.TButton" if k == 0 else "Small.TButton",
                                    command=lambda f=fn, t=text: self._click_fix(f, t))
                    fb._lta_full = text
                    fb.pack()
                    self._fix_btns.append((fb, text))
                    Tooltip(fb, lambda b=fb: b._lta_full if str(b.cget("text")).strip() != b._lta_full.strip() else "")
                if tail:                                         # 文字結果分好幾段：「⋯ 更多」可以複製某一段
                    mb = self._fix_tail = ttk.Button(flow.group(), text=f"⋯ 更多（{len(more)}）" if more else "⋯ 更多",
                                    style="Small.TButton")
                    mb.configure(command=lambda b=mb, mm=more: self._popup_fix_more(b, mm))
                    mb.pack()
                    Tooltip(mb, "其他一鍵動作：分成存檔讀回、跳轉、復原、其他，常用的排前面"
                                "（常用的會自己跑到外面來）")
            self._fix_flow = flow if actions else None
            self._merge_aux_into_fix()
            self._relayout_head()
        except tk.TclError:
            pass

    FIX_MAX = 16

    def _fix_short(self, text, cap=None):
        """一鍵按鈕上的字：超過 cap（平常 FIX_MAX）個字就把「下一步 → 」換成「→ 」、再不夠就從後面切掉加「…」。"""
        t, cap = str(text), cap or self.FIX_MAX
        if len(t) <= cap:
            return t
        t = t.replace("下一步 → ", "→ ")
        if len(t) <= cap:
            return t
        for hit in reversed(list(re.finditer(r"[（(，、；：]|\s?[・·]\s?", t[:cap + 1]))):      # 在標點的地方斷（「→ 微分 dV/dI」），不要切在字的中間（v2.166.0）
            head = t[:hit.start()].rstrip()
            if len(head.lstrip("→ ")) >= 4 and all(head.count(p) == head.count(q) for p, q in ("「」", "（）", "()")):
                return head
        return t[:cap - 1].rstrip() + "…"

    def _fit_fix_row(self):
        """「一鍵＋輔助」那一列只多出一點就會折成兩行（圖少一列的高度）：把長的字再縮短一點，留在同一行（完整的在滑鼠提示；v2.166.0）。
        都縮了還放不下就照舊折行、字也照舊。"""
        self._fit_fix_job = None
        flow = getattr(self, "_fix_flow", None)
        try:
            if self._dead or flow is None or not flow.winfo_exists() or not self._fix_btns:
                return
            # 群組的寬度要等 Tk 排過才知道，這裡直接加裡面每一顆要的寬度（剛放進去的也算得到）
            need = flow.gap + sum(sum(int(w.winfo_reqwidth()) for w in g.pack_slaves()) + flow.gap for g, _r in flow.groups if g.winfo_exists())
            over = need - int(self._plot_head.winfo_width())
            if over <= 0:
                return
            was = [(b, str(b.cget("text")), int(b.winfo_reqwidth())) for b, _t in self._fix_btns]
            for cap, group in ((13, self._fix_btns[1:]), (10, self._fix_btns[1:]), (8, self._fix_btns[1:]), (10, self._fix_btns[:1])):      # 主色那一顆最後才縮
                for b, text in group:
                    short = self._fix_short(text, cap)
                    if len(short) < len(str(b.cget("text")).strip()):
                        w0 = int(b.winfo_reqwidth())
                        b.configure(text=short)
                        over -= w0 - int(b.winfo_reqwidth())
                    if over <= 0:
                        return
            for b, text, _w in was:
                b.configure(text=text)
        except (tk.TclError, AttributeError):
            _swallowed()

    def _popup_fix_more(self, widget, more):
        m = self._fix_more_menu(more)
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def _click_fix(self, fn, text=""):
        """按了圖上方的一鍵按鈕。那一排留著、等新的圖畫好再換字（v2.168.0；以前先整排收掉、圖跟著跳上來，畫完再推下去）；
        還沒畫好之前（最多 1 秒）又按一次不算，那顆的動作已經過時了。"""
        if time.monotonic() - getattr(self, "_fix_t", 0.0) < 1.0:
            return
        self._fix_t = time.monotonic()
        self._run_fix(fn, text)

    def _run_fix(self, fn, text=""):
        if text:
            self.use(self._fix_key(text))
        hist = getattr(self, "_history", None) or []
        last = hist[-1] if hist else None                  # 紀錄滿了長度不變：用最後一筆是不是換了判斷
        try:
            fn()
        except Exception as e:
            self._fix_t = 0.0
            self.status(f"沒辦法自動解決：{e}", "warn")
            return
        hist = getattr(self, "_history", None) or []
        if text and hist and hist[-1] is not last:       # 真的改了設定（可以復原）才顯示「已完成」
            self._done_hist = hist[-1]
            self._flash_done(f"✓ 已完成：{self._re_short.sub('', text).strip() or text}（Ctrl+Z 或右邊的「↶ 復原」）",
                             ms=8000)
        if self.tree.selection():
            self._schedule_plot(60)            # 和選取、參數改變觸發的重畫合併成一次
        else:
            self._show_fixes([])               # 沒有圖要畫：收掉，不然會留著按了沒用的

    def _flash_done(self, msg, ms=4500):
        """一鍵動作做完：標題列下面短暫顯示一行綠色的「✓ 已完成：…」（重畫圖之後還看得到，幾秒後自己消失）。"""
        self._done_msg = msg
        self._done_until = time.time() + ms / 1000
        self.status(msg, "ok")
        self._relayout_head()
        job = getattr(self, "_done_job", None)
        try:
            if job is not None:
                self.root.after_cancel(job)
            self._done_job = self.root.after(ms + 50, self._clear_done)
        except tk.TclError:
            pass

    def undo_done(self):
        """「✓ 已完成」旁邊的「↶ 復原」：只復原剛剛那個一鍵動作；之後又改了別的就提醒用 Ctrl+Z 一步步來。"""
        target = getattr(self, "_done_hist", None)
        hist = getattr(self, "_history", None) or []
        self._done_msg = ""
        self._relayout_head()
        if target is None or not hist or hist[-1] is not target:
            self.status("之後又改了別的設定：請用 Ctrl+Z 一步一步復原（才不會復原錯）", "warn")
            return False
        self._done_hist = None
        self.undo()
        return True

    def _clear_done(self):
        self._done_job = None
        if time.time() >= getattr(self, "_done_until", 0):
            self._done_msg = ""
            self._relayout_head()

    def _fix_actions(self, a, action, err_text=""):
        """依解法的種類產生可以直接按的動作。"""
        out = []
        if action == "bad_param":
            bad = self._find_bad_params(a, err_text)
            if bad:
                self._mark_bad_params(bad)
                short = lambda t: self._re_short.sub("", t).strip() or t               # 去掉括號裡的補充說明
                names = "、".join(f"「{short(p.label)}」" for p in bad[:3]) + ("等" if len(bad) > 3 else "")
                out.append((f"把{names}恢復預設值", lambda: self._reset_keys(a, [p.key for p in bad])))
            else:
                out.append(("恢復這個功能的預設參數", self._reset_params))
        elif action == "select_T":
            n_T = self._rows_with_T()
            if len(n_T) > len(self.tree.selection()):
                out.append((f"選取所有有溫度的資料（{len(n_T)} 筆）", self._select_all_T))
            if any(k in err_text for k in ("Optimal parameters", "maxfev", "converge")):
                out.append(("恢復這個功能的預設參數", self._reset_params))
        elif action == "next_run":
            rows = self.tree.get_children()
            sel = self.tree.selection()
            if rows and (not sel or sel[-1] != rows[-1]):
                out.append(("換下一筆資料", lambda: self._nav_runs(1)))
        elif action == "reset_edges":
            keys = [p.key for p in a.global_params if "edge" in p.key]
            if keys:
                out.append(("把 edge 恢復預設值", lambda: self._reset_keys(a, keys)))
        elif action == "reset_params":
            out.append(("恢復這個功能的預設參數", self._reset_params))
        elif action == "sweep_both":
            var = self.param_vars.get(a.store_key, {}).get("sweep")
            prm = next((q for q in a.params if q.key == "sweep"), None)
            if var is not None and prm is not None:
                out.append(("「去程 / 回程」改成兩者", lambda: (var.set(prm.choices[0]), self.plot())))
        return out

    def _find_bad_params(self, a, err_text):
        """找出格式不對的參數：數字欄填了不是數字的東西，或錯誤訊息裡引號中的那個值。"""
        import re as _re
        vars_ = self.param_vars.get(a.store_key, {})
        quoted = {q.strip() for q in _re.findall(r"'([^']*)'", err_text or "") if q.strip()}
        bad = []
        for prm in a.global_params:
            var = vars_.get(prm.key)
            if var is None or prm.kind in ("bool", "choice"):
                continue
            val = str(var.get()).strip()
            wrong = False
            if prm.kind in ("float", "int") and val:
                try:
                    prm.parse(val)
                except Exception:
                    wrong = True
            if val and val in quoted:
                wrong = True
            if wrong:
                bad.append(prm)
        return bad

    def _plain_error(self, a, e, err_text):
        """錯誤的原因用中文說（v2.166.0）：哪一格填了什麼、要填什麼；看不出來的照原本的訊息。"""
        text = str(e) or type(e).__name__
        if "could not convert" not in text and "invalid literal" not in text:
            return text
        vars_ = self.param_vars.get(a.store_key, {})
        got = [f"「{p.label.split('（')[0]}」填的是「{str(vars_[p.key].get()).strip()[:24]}」" for p in self._find_bad_params(a, err_text) if p.key in vars_]
        return "、".join(got[:3]) + "，這一格只能填數字。" if got else text

    def _mark_bad_params(self, prms):
        for prm in prms:
            lab, w = getattr(self, "_param_widgets", {}).get(prm.key, (None, None))
            try:
                if lab is not None:
                    lab.configure(fg=T.ERROR)
                if isinstance(w, ttk.Entry):
                    w.configure(style="Bad.TEntry")
                    if prm is prms[0]:
                        w.focus_set()
                        w.select_range(0, "end")
                        self._scroll_param_into_view(w)
            except tk.TclError:
                pass

    def _scroll_param_into_view(self, w):
        """參數區捲到那一格（說明卡很長、螢幕很小時，標紅的格子可能在下面看不到）。"""
        try:
            self.root.update_idletasks()
            body = self.param_scroll.body
            total = max(body.winfo_height(), 1)
            y = w.winfo_rooty() - body.winfo_rooty()
            view = self.param_scroll.canvas.winfo_height()
            self.param_scroll.canvas.yview_moveto(max(0.0, (y - view / 3) / total))
        except Exception:
            _swallowed()

    def _clear_bad_marks(self):
        for lab, w in getattr(self, "_param_widgets", {}).values():
            try:
                if lab is not None and str(lab.cget("fg")) == str(T.ERROR):
                    lab.configure(fg=T.MUTED)
                if isinstance(w, ttk.Entry) and str(w.cget("style")) == "Bad.TEntry":
                    w.configure(style="TEntry")
            except tk.TclError:
                pass

    def _reset_keys(self, a, keys):
        vars_ = self.param_vars.get(a.store_key, {})
        for prm in a.global_params:
            if prm.key in keys and prm.key in vars_:
                vars_[prm.key].set(prm.default if prm.kind == "bool" else str(prm.default))
        self._clear_bad_marks()
        self.status("已恢復預設值：" + "、".join(p.label for p in a.global_params if p.key in keys), "ok")

    def _rows_with_T(self):
        out = []
        for iid in self.tree.get_children():
            try:
                if self.db.info(int(iid)).T_K is not None:
                    out.append(iid)
            except (KeyError, ValueError):
                pass
        return out

    def _select_all_T(self):
        rows = self._rows_with_T()
        if rows:
            self.tree.selection_set(rows)
            self.tree.see(rows[0])
            self._on_select()
            self.status(f"已選取所有有溫度的資料：{len(rows)} 筆", "ok")

    def _refresh_channel_box(self, items):
        """選取的 run 有 2 個以上的量測通道時，圖的標題列右邊出現「量測通道」下拉選單。"""
        chans = []
        for it in items or []:
            data = getattr(it.ds, "data", None) or {}
            for n in getattr(it.ds, "dependents", None) or []:
                if n in chans or n.startswith("meas_temp"):
                    continue
                try:                                     # 整欄空白的通道（沒接的儀器）不列
                    if n in data and not np.isfinite(np.asarray(data[n], float)).any():
                        continue
                except (TypeError, ValueError):
                    pass
                chans.append(n)
        self._chan_values = chans
        try:
            if len(chans) < 2:
                self.chan_row.pack_forget()
                return
            cur = next((it.measured for it in items if it.measured), None) or chans[0]
            self.chan_cb.configure(values=chans, width=max(12, min(28, max(len(c) for c in chans) + 1)))
            self.chan_var.set(cur)
            if not self.chan_row.winfo_ismapped():
                self.chan_row.pack(fill="x", anchor="w", pady=(T.px(3), 0), after=self._plot_head)
        except tk.TclError:
            pass

    def set_channel(self, name):
        """選量測通道（記在這個資料庫）；之後所有分析都用這個通道（沒有這個通道的 run 用第一個）。"""
        from ..core import registry as RG
        name = str(name or "").strip()
        RG.PREFERRED_MEASURED[:] = [name] if name else []
        self._view["channel"] = name
        self._save_per_run()
        self.status(f"量測通道：{name}" + ("（lock-in：可以在資料處理加「lock-in → dV/dI」）" if PL.is_lockin(name) else ""),
                    "ok")
        if self.tree.selection():
            self.plot()

    def set_lockin_amp(self, run_id, amp, replot=True):
        """這一筆的 lock-in 交流激發振幅（None / 空白 = 自動：名稱裡的 Iac=… → 資料處理的預設值）。可以 Ctrl+Z。"""
        old = json.dumps({str(k): v for k, v in self._lockin_amp.items()}, sort_keys=True)
        try:
            v = float(amp) if amp not in (None, "") else None
        except (TypeError, ValueError):
            raise ValueError("激發振幅要是數字（例如 5e-10）")
        if v:
            self._lockin_amp[int(run_id)] = v
        else:
            self._lockin_amp.pop(int(run_id), None)
        self._apply_gate_roles()
        self._save_per_run()
        if not getattr(self, "_undoing", False):
            self._push_history([("__lockinamp__", "", "", old,
                                 json.dumps({str(k): v for k, v in self._lockin_amp.items()}, sort_keys=True))])
        if replot and self.tree.selection():
            self._schedule_plot(60)

    def edit_lockin_amps(self):
        """〰 每筆的 lock-in 交流激發振幅：列出有 lock-in 通道的 run，名稱裡讀到的值、這一筆要用的值（空白 = 自動）。"""
        if not self.db:
            messagebox.showinfo("lock-in 激發振幅", "先開一個資料庫")
            return
        st = next((x for x in PL.normalize(self._pipeline)["steps"] if x["key"] == "lockin"), PL.new_step("lockin"))
        runs = [r for r in self.all_runs if any(PL.is_lockin(n) for n in (r.measured or []))]
        sel = {i.run_id for i in self._selected_infos()}
        runs.sort(key=lambda r: (r.run_id not in sel, r.run_id))
        win = tk.Toplevel(self.root)
        win.title("〰 每筆的 lock-in 交流激發振幅")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        tk.Label(dlg, text="dV/dI = lock-in 量到的 δV ÷ 交流激發 δI。每一筆依序找：這裡填的值 → 量測時的儀器設定（appl_current_AC）"
                 "→ 名稱裡的 Iac=… 或 lockin_1e-9 → 資料庫檔名的 lockin_1e-9 → 資料處理的預設值 → 1 nA。\n空白 = 自動；選取中的 run 排在最上面。存在這個資料庫，可以 Ctrl+Z。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(720)).pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("run", "名稱", "自動找到", "這一筆用（A；空白 = 自動）", "目前用")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.NOTE, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 8))
        vars_ = {}
        if not runs:
            tk.Label(body, text="這個資料庫沒有 lock-in 通道（名稱有 Lockin 的量測值）", bg=T.CARD, fg=T.MUTED).grid(
                row=1, column=0, columnspan=5, sticky="w")
        for k, r in enumerate(runs[:300], start=1):
            name = r.exp_name or ""
            auto = PL.auto_ac(r)
            ac = PL.ac_from_name(name) or PL.ac_from_tag(name) or (auto[0] if auto else None)
            amp, src = PL.lockin_amp(st, name, self._lockin_amp.get(r.run_id), auto)
            fg = T.TEXT if r.run_id in sel else T.MUTED
            tk.Label(body, text=str(r.run_id), bg=T.CARD, fg=fg, font=T.font(9, "bold" if r.run_id in sel else "normal")
                     ).grid(row=k, column=0, sticky="w", padx=(0, 8))
            tk.Label(body, text=name[:46] + ("…" if len(name) > 46 else ""), bg=T.CARD, fg=fg, font=T.font(8)).grid(
                row=k, column=1, sticky="w", padx=(0, 8))
            tk.Label(body, text=M.si_text(ac, "A") if ac else "—", bg=T.CARD, fg=fg, font=T.font(9)).grid(row=k, column=2, sticky="w")
            v = tk.StringVar(value=f"{self._lockin_amp[r.run_id]:g}" if r.run_id in self._lockin_amp else "")
            ttk.Entry(body, textvariable=v, width=10).grid(row=k, column=3, sticky="w", padx=(0, 8), pady=1)
            tk.Label(body, text="1 nA（哪裡都沒寫，先用這個）" if src == PL.LOCKIN_SRC_NONE else f"{M.si_text(amp, 'A')}（{src}）", bg=T.CARD, fg=T.NOTE if src != PL.LOCKIN_SRC_NONE else T.ERROR,
                     font=T.font(8)).grid(row=k, column=4, sticky="w")
            vars_[r.run_id] = v
        allf = tk.Frame(dlg, bg=T.CARD)
        allf.pack(fill="x", padx=12, pady=(8, 0))
        all_var = tk.StringVar(value="")
        tk.Label(allf, text="選取中的 run 全部填", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        ttk.Entry(allf, textvariable=all_var, width=10).pack(side="left", padx=6)

        def fill_sel():
            for rid in sel:
                if rid in vars_:
                    vars_[rid].set(all_var.get().strip())
        ttk.Button(allf, text="套到選取的", style="Small.TButton", command=fill_sel).pack(side="left")

        def ok():
            old = json.dumps({str(k): v for k, v in self._lockin_amp.items()}, sort_keys=True)
            new = dict(self._lockin_amp)
            try:
                for rid, v in vars_.items():
                    t = v.get().strip()
                    if t:
                        x = float(t)
                        if not x:
                            raise ValueError
                        new[rid] = x
                    else:
                        new.pop(rid, None)
            except ValueError:
                self.status("激發振幅要是不是 0 的數字（例如 5e-10）", "error")
                return
            self._lockin_amp = new
            self._apply_gate_roles()
            self._save_per_run()
            self._push_history([("__lockinamp__", "", "", old,
                                 json.dumps({str(k): v for k, v in new.items()}, sort_keys=True))])
            win.destroy()
            try:
                self._fill_tree()                          # 清單的「〰?」跟著更新
            except Exception:
                _swallowed()
            self.status(f"lock-in 激發振幅：{len(new)} 筆手動填的（其他自動）", "ok")
            if self.tree.selection():
                self._schedule_plot(60)
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._ok, win._vars, win._all = ok, vars_, all_var
        self._lockin_dlg = win
        _sf.fit()
        return win

    def _lockin_fix(self):
        """lock-in 訊號：資料處理加上「lock-in → dV/dI」（放在最前面）並打開設定填激發振幅。"""
        pipe = PL.normalize(self._pipeline)
        if not any(st["key"] == "lockin" for st in pipe["steps"]):
            pipe["steps"].insert(0, PL.new_step("lockin"))
        for st in pipe["steps"]:
            if st["key"] == "lockin":
                st["on"] = True
        pipe["on"] = True
        self.set_pipeline(pipe)
        infos = self._selected_infos()
        miss = [i.run_id for i in infos if not PL.ac_from_name(i.exp_name) and not PL.ac_from_tag(i.exp_name)
                and not PL.auto_ac(i) and i.run_id not in self._lockin_amp]
        if miss:
            self.status(f"已加上「lock-in → dV/dI」：run {miss[0]} 的名稱裡沒有 Iac=…，請填這一筆的交流激發振幅", "warn")
            try:
                self.edit_lockin_amps()
            except Exception:
                _swallowed()
        else:
            self.status("已加上「lock-in → dV/dI」：每一筆的激發振幅從名稱的 Iac=… 讀（「〰 每筆的激發振幅」可以改）", "ok")

    def set_iac(self, value):
        """lock-in 量、電流只從 0 往正掃的資料：True = 施加的是交流振幅（電流軸標成 I_ac、不建議當 dV/dI）；
        False = 直流偏壓 + 小交流（照舊建議「lock-in → dV/dI」）；None = 下次再問。存在這個資料庫。"""
        from ..core import registry as _RG
        if value is None:
            self._view.pop("iac", None)
        else:
            self._view["iac"] = bool(value)
        _RG.IAC_LABEL["on"] = bool(value)
        self._save_per_run()
        self.status({True: "lock-in 的電流當作交流振幅：電流軸標成 I_ac（V_ac–I_ac）；Ctrl+K 搜尋「I_ac」可以改",
                     False: "lock-in 的電流當作直流偏壓：量到的 V_ac = (dV/dI)·I_ac，可以用「lock-in → dV/dI」換成微分電阻",
                     None: "下次畫 lock-in 資料時會再問一次電流是不是交流振幅"}[value], "ok")
        if self.tree.selection():
            self._schedule_plot(60)

    def _iac_no(self):
        self.set_iac(False)
        self._lockin_fix()

    def _hint_fixes(self, a, items):
        """下一步提示（筆數不夠）也附上一鍵按鈕；lock-in 訊號提示當作 dV/dI。"""
        from .. import helptext as H
        fixes = []
        try:
            lock = any(PL.is_lockin(it.measured or (list(getattr(it.ds, "dependents", None) or [""]) or [""])[0])
                       for it in items)
        except Exception:
            lock = False
        act = self.steps_now()
        iac = self._view.get("iac")
        try:
            cand = lock and any(it.iac_candidate() for it in items)
        except Exception:
            cand = False
        if cand and iac is None and not any(st["key"] == "lockin" for st in act):
            # 問一次：電流只從 0 往正掃 → 多半是交流振幅（V_ac–I_ac，和直流 V–I、dV/dI 物理意義都不同）
            fixes.append(("〰 電流只從 0 往正掃：是交流振幅 → 標成 I_ac", lambda: self.set_iac(True)))
            fixes.append(("不是：直流偏壓 + 交流 → 當作 dV/dI", self._iac_no))
        elif lock and cand and iac:
            pass                                             # 使用者說過是交流振幅：不建議當 dV/dI
        elif lock and not any(st["key"] == "lockin" for st in act):
            fixes.append(("〰 這是 lock-in 訊號：當作 dV/dI（÷ 交流激發）", self._lockin_fix))
        elif lock:
            st = next(st for st in act if st["key"] == "lockin")
            found = [(it.run_id, *PL.lockin_amp(st, getattr(it.info, "exp_name", ""), self._lockin_amp.get(it.run_id),
                                                PL.auto_ac(getattr(it, "info", None))))
                     for it in items]
            miss = [r for r, _a, src in found if src == PL.LOCKIN_SRC_NONE]
            if miss:
                fixes.append((f"〰 run {miss[0]} 找不到激發振幅（先用 1 nA）：每筆填…", self.edit_lockin_amps))
            elif found:
                r, amp, src = found[0]
                more = f" 等 {len(found)} 筆" if len(found) > 1 else ""
                fixes.append((f"〰 激發振幅 run {r}{more}：{amp:g}（{src}）· 每筆可以改…", self.edit_lockin_amps))
        fixes += [(t_, fn_) for _n, t_, fn_ in getattr(self, "_curve_notes", None) or []]
        need = (H.feature(a.name) or {}).get("min_items", 1)
        if len(items) < need:
            rows = self._rows_with_T()
            if len(rows) > len(items):
                return fixes + [(f"選取所有有溫度的資料（{len(rows)} 筆）", self._select_all_T)]
        return fixes

    def _show(self, a, items, params, partial=None, t0=None):
        """在主執行緒畫圖（背景計算的結果在 params["_data"]）。"""
        t0 = t0 or time.time()
        t_draw = time.time()
        est = self._draw_est.get(a.name, 0.0)
        self.root.config(cursor="watch")
        try:
            if est > self.PROGRESS_S and not partial:       # 上次畫得久：先把進度條秀出來
                self._draw_progress(0.12, f"繪圖中…（上次約 {est:.1f} 秒）")
            self.hover.reset()
            if self._click_cid is not None:
                for cid in (self._click_cid if isinstance(self._click_cid, list) else [self._click_cid]):
                    self.canvas.mpl_disconnect(cid)
                self._click_cid = None
            self._hide_open_card()
            res = self._render(self.fig, a, items, params)
            self._update_proc_chip()                         # 「手動修 N 處」要畫完才知道
            if self._draw_on or time.time() - t_draw > self.PROGRESS_S:
                self._draw_progress(0.55, "繪圖中… 排版")
            self._restore_cuts(res, a, items)
            self._apply_panel_hide(a, items)
            try:
                postproc.apply(self, a, items, res)          # v2.156.0：再處理（再微分 / log / |Y| / 平滑；只改畫面上的線）
                kinkmark.apply(self, a, items, res)          # v2.155.0：◆ 轉折點（任何曲線圖都能加；只讀畫出來的線）
            except Exception:
                _swallowed()
            self._relayout_panels()
            self._apply_labels(a, items)
            self._panel_ticks()
            ST.apply_style(self.fig, self.plot_style)
            self._apply_clims()
            self._apply_fallback_log(a)
            self._apply_ranges(a)
            self._prefill_clim_params(a)
            self._apply_end_labels(a, items)
            self._decimate_lines(self.fig)
            self._decimate_maps(self.fig)
            self._range_dirty.clear()
            self._refresh_range_row(a, live=True)
            self._home_lims = self._view_lims()             # 剛畫好的範圍（之後用工具列縮放過就會不一樣）
            self._bind_general(a)
            self._collect_draggables()
            self._plot_need = self._panel_need()
            self._layout_plot()
            self._cancel_idle_draw()                     # 前面排隊的重畫（畫到一半的圖）不要在下一行被畫出來
            self.root.update_idletasks()
            self._head_hold, self._head_late = True, False             # v2.171.0：下面四樣各自都會重排標題列那幾列，換好再排一次就好
            self._show_cards([] if partial else (getattr(res, "cards", None) or []), getattr(res, "doubt", None))
            self._refresh_panel_strip()
            workbar.refresh(self)
            if not partial:
                pickbar.note_plotted(self, [it.run_id for it in items])
            self._refresh_channel_box(items)
            self._set_hint(f"計算中，先顯示已完成的 {partial[0]} / {partial[1]} 筆…" if partial
                           else (self._folded_hint(res) or res.hint or self._next_hint(a, items)))
            if not partial:
                self._clear_bad_marks()
                acts = []
                for t, f in (getattr(res, "actions", None) or []):
                    t = f.offer(self, t) if hasattr(f, "offer") else t      # v2.167.0：要看清單才知道有沒有用的（例如有沒有別的溫度）→ None = 不給這個按鈕
                    if t:                                                       # first(app)：現在最常按的是這個 → 放第一顆（一直按「看下一個」，v2.168.0）
                        acts.insert(0 if hasattr(f, "first") and f.first(self) else len(acts), (t, (lambda f=f: f(self))))
                acts += self._next_steps(a, [t for t, _f in acts])
                if len(acts) > 1 and acts[0][0].startswith("✎ 判斷錯了"):      # 更正判斷的不佔第一顆（主色、收成一行時露出來的那顆）
                    acts[0], acts[1] = acts[1], acts[0]
                hints = self._hint_fixes(a, items)
                self._show_fixes(hints + acts, keep=len(hints))
                self._hide_aux = tuple(getattr(res, "hide_aux", ()) or ())
                self._show_aux(res)                                         # v2.73.0「＋ 輔助」（這時候 self.result 還是上一張的）
                self.set_section_status(getattr(res, "section_status", None))   # 小標題右邊的狀態（例如 B₀ 怎麼對準的）
                self._mark_steps(a, items, getattr(res, "step_marks", None))  # 步驟列：真的做完才打 ✓
                self._update_live_badge()                                   # 正在量的那筆：左下角「● 量測中…」
                self._warn_dirs()                                           # 描述寫 By、其實是 z 方向的磁鐵
                if getattr(self, "_copy_after_plot", None):                  # run 清單右鍵「複製這筆的圖」：畫好就複製
                    self._copy_after_plot = None
                    self.root.after(1, self.copy_figure)
                if getattr(self, "_after_plot_once", None):                 # v2.84.0：論文圖板「全部重新匯出」一張畫好存一張
                    cb, self._after_plot_once = self._after_plot_once, None
                    self.root.after(1, cb)
                if getattr(self, "_paper_win", None) is not None:           # v2.194.0：論文圖視窗開著 → 跟著換
                    from . import paper_ui
                    self.root.after(60, lambda: paper_ui.changed(self))
            if self._draw_on or time.time() - t_draw > self.PROGRESS_S:
                self._draw_progress(0.8, "繪圖中… 畫到畫面上")
            self._release_head()
            self._paint_head()
            self._size_plot(before=True)
            self._draw_now()                              # 只畫一次（以前畫好又因為大小同步再畫一次）
            if SKEL.drop(self, partial=bool(partial)):
                paint_now(self.canvas.get_tk_widget())
            self._home_limits = self._remember_view()
            try:
                self.toolbar.update()
            except Exception:
                _swallowed()
            if partial:
                return
            self.result, self.last_items = res, items
            self._shown_with = (a, items, params.get("_data"))       # 論文圖另外畫一張時直接用，不重算（v2.194.1）
            SKEL.remember(self, a.name)
            if any(getattr(it.info, "_sc", "") == "" for it in items[:2]):      # 畫好之後再看是不是超導的樣子（左邊的功能清單用；v2.176.0）
                self.root.after(120, lambda its=list(items[:2]): self._look_kind(its))
            self._sync_title(a, items)
            self._attach_tools(res)
            if res.on_click:
                h = self._wrap_click(res.on_click, self.toolbar)
                self._click_cid = [self.canvas.mpl_connect(ev, h) for ev in self._click_events(res.on_click)]
            elif any(getattr(t, "_b0_align", None) is not None for ax_ in self.fig.axes for t in ax_.texts):
                h = self._wrap_click(lambda e: None, self.toolbar)       # 沒有切線面板也能點「建議 B₀」
                self._click_cid = [self.canvas.mpl_connect("button_press_event", h)]
            from ..core.runfilter import run_span
            self._set_text(f"{a.icon} {a.title(self.probe)}  ·  {run_span([it.run_id for it in items])}", self._with_advice(res, items))
            self._hl_orig = {}
            self._refresh_item_table()
            if getattr(self, "_hl_run", None) is not None and getattr(self, "item_tree", None) is not None \
                    and self.item_tree.exists(str(self._hl_run)):
                self._highlight_item(self._hl_run)
            tip = self._take_hint_pending()
            self.status(f"完成：{a.title(self.probe)}，{len(items)} 筆，{time.time() - t0:.2f} s"
                        + (f"　{tip}" if tip else ""), "ok")
            self._hub_status(a, items)
            tw_ = getattr(self, "_table_win", None)            # v2.123.0：⊞ 數值表開著就跟著更新
            if tw_ is not None:
                tw_.refresh()
            fw_ = getattr(self, "_fitplot_win", None)          # v2.126.0：📈 擬合參數圖也是
            if fw_ is not None:
                fw_.refresh()
            from . import history_ui as _HU                   # v2.77.0：🗂 歷史圖（每次畫好自動記一筆）
            _HU.record(self, a, items, params, res)
        except MemoryError:
            self._axcopy_hide()
            self.fig.clear()
            self._memory_error("畫圖")
        except Exception as e:
            if partial:
                return                      # 部分結果畫不出來沒關係，等完整結果
            self._release_head()
            self._show_error(a, e)
        finally:
            self._release_head()
            self.root.config(cursor="")
            if not partial:
                dt = time.time() - t_draw
                self._draw_est[a.name] = dt if est == 0 else 0.5 * est + 0.5 * dt
                try:
                    math = self._remember_math()
                    first = not self.__dict__.get("_plotted_once")
                    self._plotted_once = True
                    self.perf.record("plot", analysis=a.name, category=self.category, n=len(items),
                                     s=time.time() - t0, show_s=dt, draw_s=self._last_draw[0],
                                     preview=bool(self._last_draw[1]), math=math, first=first,
                                     warmed=bool(self.__dict__.get("_warm_done")))
                except Exception:
                    _swallowed()
                if self._compute_job is None:
                    self._draw_done()
                self._refresh_clim_dlg()
                self._schedule_prefetch(a, items, params)
                self._refresh_pins_soon()

    def _set_plot_icon(self, a):
        """圖的標題左邊：這個分析的圖示（放在圓角底上）。"""
        acc = T.ACCENTS[self.category]
        drawn = IC.put(self.plot_icon, IC.feature(self.category, a.name), a.icon, box=36, size=25, color=acc["on"], fill=acc["main"], back=T.CARD)
        self.plot_icon.configure(bg=T.CARD if drawn else acc["soft"], width=0 if drawn else 2)

    def _set_plot_header(self, a, items):
        a_col = T.ACCENTS[self.category]
        self._update_proc_chip()
        self._set_plot_icon(a)
        one_line(self.plot_title, a.title(self.probe))
        ids = [it.run_id for it in items]
        from ..core.runfilter import run_span
        sub = run_span(ids)
        used = []                                          # 用的量測通道（meas_voltage_K2、meas_voltage_Lockin1…）
        for it in items:
            deps = list(getattr(getattr(it, "ds", None), "dependents", None) or [])
            ch = it.measured or (deps[0] if deps else "")
            if ch and ch not in used:
                used.append(ch)
        chan = ("  ·  量測值 " + "、".join(used[:2]) + ("…" if len(used) > 2 else "")) if used else ""
        if used and any(PL.is_lockin(c) for c in used):          # lock-in：交流振幅（和直流 V–I、dV/dI 物理意義不同）
            li = any(st.get("key") == "lockin" for st in self.steps_now())
            chan += "（lock-in → 已換成 dV/dI）" if li else "（lock-in 交流振幅 V_ac）"
        self._sub_parts = (ids if self.category == "2D" else [], sub, chan)
        crumb.refresh(self)
        try:
            pairbar.refresh(self)                          # 選取換了、子圖收起來了
        except Exception:
            _swallowed()
        self._put_sub()
        if self._sub_parts[0]:
            from . import offset_ui as SH
            SH.queue(self)                                 # 選的這張先算
        self.n_chip.set(f"{len(items)} 筆", fg=a_col["text"], bg=a_col["soft"])
        self.gui_settings.setdefault("intro_seen", True)       # 畫出第一張圖之後，才開始提示「最常調的參數」
        modes = sorted({it.info.mode_short for it in items})
        mcol = T.MODE_COLORS["2D"] if self.category == "2D" else T.MODE_COLORS.get(items[0].mode, T.MUTED)
        from .colors import readable_on
        self.mode_chip.set(" · ".join(modes), fg=readable_on(mcol), bg=mcol)

    def _put_sub(self):
        """圖上方的說明列：run、這張磁場圖偏移多少（v2.185.0，背景算好會自己補上）、量測值、資料庫。"""
        ids, sub, chan = getattr(self, "_sub_parts", None) or ((), "", "")
        if not sub or not self.db:
            return
        from . import offset_ui as SH
        off = SH.sub(self, ids) if ids else ""
        one_line(self.plot_sub, f"{sub}{'  ·  ↔ ' + off if off else ''}{chan}  ·  {self.db.name}")

    def _show_cards(self, cards, doubt=None):
        """圖上方的結果卡：[(名稱, 數值文字), …]；點一下複製數值，右鍵複製「名稱 = 數值」。
        doubt（v2.163.0）：{名稱: 原因} = 這個數字不可信 → 灰色、細字、前面加 ⚠，原因寫在卡片下面那一行和提示。"""
        row = self.cards_row
        bad = {str(k): str(v) for k, v in (doubt or {}).items()}
        sig = tuple((str(c[0]), ("⚠ " if str(c[0]) in bad else "") + str(c[1])) for c in cards[:6])
        if sig == getattr(self, "_cards_sig", None) and bad == getattr(self, "_cards_bad", {}):
            return
        self._cards_sig, self._cards_bad = sig, bad
        from . import fx as _FX
        look = (self.category, _FX.ON, tuple(n for n, _v in sig))
        if sig and not bad and look == getattr(self, "_cards_look", None) and all(c.winfo_exists() for c, _l in self._card_labs):
            for (card, lab), (_n, val) in zip(self._card_labs, sig):      # 同樣幾張卡、數字不一樣：只換數字（整排重建會空白一下；v2.168.0）
                card._lta_val = val
                lab.configure(text=val)
            self._relayout_head()
            return
        self._cards_look, self._card_labs = None if bad else look, []
        for w in row.winfo_children():
            w.destroy()
        self._cards_n = len(sig)
        if not sig:
            self._relayout_head()
            return
        acc = T.ACCENTS[self.category]
        flow = Flow(row, bg=T.CARD, gap=T.px(6), pady=T.px(2))   # 放不下時換行（窄螢幕不會被切掉）
        flow.pack(fill="x")
        from .. import plain as _PL
        for name, val in sig:
            fancy = _FX.ON                                   # v2.141.0：像儀表的讀數 —— 名稱小小的在上面，數字大
            why_not = bad.get(name, "")
            soft = T.CHIP if why_not else acc["soft"]
            card = tk.Frame(flow.group(), bg=soft, padx=T.px(12 if fancy else 7), pady=T.px(5 if fancy else 2), cursor="hand2")
            card.pack()
            l1 = tk.Label(card, text=name + ("（不可信）" if why_not else ""), bg=soft, fg=T.WARNING if why_not else T.MUTED, font=T.font(8), cursor="hand2", pady=0, bd=0)
            l1.pack(**(dict(anchor="w") if fancy else dict(side="left")))
            l2 = tk.Label(card, text=val, bg=soft, fg=T.MUTED if why_not else acc["text"],
                          font=(T.num(11) if fancy else T.font(10)) if why_not else (T.num(14, "bold") if fancy else T.font(10, "bold")), cursor="hand2", pady=0, bd=0)
            l2.pack(**(dict(anchor="w") if fancy else dict(side="left", padx=(T.px(4), 0))))
            round_box(card)
            card._lta_val = val
            self._card_labs.append((card, l2))
            for w in (card, l1, l2):
                w.bind("<Button-1>", lambda e, c=card, n=name: self._copy_card(n, c._lta_val, False))
                w.bind("<Button-3>", lambda e, c=card, n=name: self._copy_card(n, c._lta_val, True))
            why = _PL.term(name)                             # v2.137.0：符號的白話解釋
            head_ = (f"⚠ 不可信：{why_not}\n" if why_not else "") + (why + "\n" if why else "")
            Tooltip(card, lambda c=card, n=name, h=head_: f"{h}點一下複製「{c._lta_val}」· 右鍵複製「{n} = {c._lta_val}」")
        tb = tk.Label(flow.group(), text="⧉ 表格", bg=T.CARD, fg=acc["text"], font=T.font(8), cursor="hand2")
        tb.pack()
        tb.bind("<Button-1>", lambda e: self.cards_menu(e.x_root, e.y_root))
        Tooltip(tb, "全部的結果卡一次複製成表格：Excel（數值、誤差、單位分開三欄）、LaTeX、Markdown")
        fold = tk.Label(flow.group(), text="▴ 收成一行", bg=T.CARD, fg=T.NOTE, font=T.font(8), cursor="hand2")
        fold.pack()
        fold.bind("<Button-1>", lambda e: self.set_cards_open(False))
        Tooltip(fold, "提示、結果卡、一鍵按鈕收成一行，圖區多一點高度（矮螢幕預設收起；這個選擇會記住）")
        self._fold_lab = fold
        shown = [bad[n] for n, _v in sig if n in bad]
        if shown:                                            # 原因直接寫出來，不用滑過去才看得到
            lab = tk.Label(row, text="⚠ " + shown[0], bg=T.CARD, fg=T.WARNING, font=T.font(9), anchor="w", justify="left")
            lab.pack(fill="x")
            lab.bind("<Configure>", lambda e, w=lab: w.configure(wraplength=max(e.width - 4, 80)) if w.winfo_exists() else None)
        self._show_how(row, [n for n, _v in sig])
        self._relayout_head()

    def _show_how(self, row, names):
        """結果卡下面一列「怎麼算」（v2.230.0，使用者 2027-01-02）：圖上直接讀不到的數字都寫公式；放不下寫「…」，停著看全部，點一下複製。"""
        from .. import formulas as FM
        a = self.current.get(self.category)
        said = FM.of(a.name if a is not None else "", names)
        more = FM.more(a.name if a is not None else "")
        self._how_lines = said + more
        if not self._how_lines:
            return
        bar = tk.Frame(row, bg=T.CARD, cursor="hand2")
        bar.pack(fill="x")
        head = tk.Label(bar, text="ƒ 怎麼算", bg=T.CARD, fg=T.ACCENTS[self.category]["text"], font=T.font(9, "bold"), cursor="hand2")
        head.pack(side="left", padx=(0, T.px(6)))
        lab = self._how_lab = tk.Label(bar, text="　·　".join(said or more), bg=T.CARD, fg=T.NOTE, font=T.font(9), anchor="w", width=1, cursor="hand2")
        lab.pack(side="left", fill="x", expand=True)
        one_line(lab)
        for w in (bar, head, lab):
            w.bind("<Button-1>", lambda e: self.copy_text("\n".join(self._how_lines), "「怎麼算」複製好了"))
            Tooltip(w, lambda: "\n".join("・" + t for t in self._how_lines) + "\n點一下全部複製")

    def copy_cards(self, fmt="excel"):
        """v2.80.0：全部的結果卡複製成表格（excel / latex / markdown）。回傳複製的文字。"""
        from ..core import cardtable as CT
        bad = getattr(self.result, "doubt", None) or {}
        cards = [(str(c[0]) + ("（⚠ 不可信）" if c[0] in bad else ""), str(c[1]))
                 for c in (getattr(self.result, "cards", None) or [])] if self.result else []
        if not cards:
            self.status("目前沒有結果卡可以複製", "warn")
            return ""
        title = ""
        try:
            ids = [it.run_id for it in self.last_items]
            from ..core.runfilter import run_span
            title = f"{self.current[self.category].name}　{run_span(ids)}"
        except Exception:
            _swallowed()
        txt = {"latex": CT.to_latex, "markdown": CT.to_markdown}.get(fmt, CT.to_tsv)(cards, title)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
        except tk.TclError:
            pass
        self.status(f"⧉ {len(cards)} 張結果卡複製成 {dict(excel='Excel 表格', latex='LaTeX 表格', markdown='Markdown 表格').get(fmt, fmt)}"
                    "（貼上就是表格）", "ok")
        return txt

    def cards_menu(self, x=0, y=0):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="⧉ 複製成 Excel 表格（數值、誤差、單位分開）", command=lambda: self.copy_cards("excel"))
        m.add_command(label="⧉ 複製成 LaTeX 表格", command=lambda: self.copy_cards("latex"))
        m.add_command(label="⧉ 複製成 Markdown 表格", command=lambda: self.copy_cards("markdown"))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def ask_fields(self, title, fields, on_ok, note="", preview=None):
        """小視窗：幾個欄位（[(key, 名稱, 目前的值, 選項 list 或 None, 提示)]），按「好」→ on_ok({key: 文字})。
        preview(fig, {key: 文字}) → 視窗裡多一張圖和「👁 預覽」（v2.65.0：先看新設定的結果，滿意再按「好」）。
        不擋住主視窗（回傳視窗；測試用 win._vars、win._ok()、win._preview()、win._fig）。"""
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        if note:
            tk.Label(win, text=note, bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left",
                     wraplength=T.px(460)).pack(anchor="w", padx=12, pady=(10, 4))
        body = tk.Frame(win, bg=T.CARD)
        body.pack(fill="x", padx=12, pady=4)
        win._vars = {}
        for r, f in enumerate(fields):
            key, lab, val, choices = f[0], f[1], f[2], (f[3] if len(f) > 3 else None)
            tk.Label(body, text=lab, bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=2)
            var = tk.StringVar(value="" if val is None else str(val))
            if choices:
                w = ttk.Combobox(body, textvariable=var, values=list(choices), state="readonly", width=30)
            else:
                w = ttk.Entry(body, textvariable=var, width=14)
            w.grid(row=r, column=1, sticky="w", pady=2)
            if len(f) > 4 and f[4]:
                Tooltip(w, f[4])
            win._vars[key] = var

        def ok():
            vals = {k: v.get() for k, v in win._vars.items()}
            try:
                win.destroy()
            except tk.TclError:
                pass
            on_ok(vals)
        win._ok = ok
        bar = tk.Frame(win, bg=T.CARD)
        win._fig = None
        if preview is not None:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            fig = Figure(figsize=(6.2, 3.6), dpi=80)
            cv = FigureCanvasTkAgg(fig, master=win)
            win._fig, win._canvas = fig, cv

            def show():
                fig.clear()
                try:
                    preview(fig, {k: v.get() for k, v in win._vars.items()})
                except Exception as e:                      # 填錯的數字：圖上說，不跳錯誤
                    fig.clear()
                    fig.text(0.5, 0.5, f"預覽不了：{e}", ha="center", va="center", fontsize=9, wrap=True)
                try:
                    cv.draw_idle()
                except Exception:
                    _swallowed()
                return fig
            win._preview = show
            bar.pack(fill="x", padx=12, pady=(6, 4))
            cv.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=(0, 10))
            b_ = ttk.Button(bar, text="👁 預覽", style="Ghost.TButton", command=show)
            b_.pack(side="left")
            Tooltip(b_, "用上面的設定先描一次給你看（實線 = 新設定，虛線 = 現在的），還沒有存")
            show()
        else:
            bar.pack(fill="x", padx=12, pady=(6, 10))
        ttk.Button(bar, text="好", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bar, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=6)
        return win

    def export_edge_settings(self, path=None):
        """干涉圖案：排除的點、每一筆另外設 → 一個小檔（.json，每一筆記 GUID），換電腦或重新分析時讀回來，不用重點。"""
        from ..analysis2d import ic_edges as E
        if not self.db:
            return None
        exc, per = self.current_param("edge_exclude") or "", self.current_param("edge_per_run") or ""
        fix = self.current_param("edge_fix") or ""
        if not str(exc).strip() and not str(per).strip() and not str(fix).strip():
            self.status("還沒有排除、移過的點，也沒有哪一筆另外設，不用存", "info")
            return None
        if path is None:
            stem = os.path.splitext(os.path.basename(self.db.path))[0]
            path = filedialog.asksaveasfilename(title="存排除的點和每一筆另外設", initialdir=self._out_dir(),
                                                initialfile=f"{stem}_描邊設定.json", defaultextension=".json",
                                                filetypes=[("描邊設定", "*.json")])
            if not path:
                return None
        data = E.edges_to_json(exc, per, {r.run_id: r.guid for r in self.db.runs()}, self.db.path, fix)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        n = sum(len(r["exclude"]) for r in data["runs"].values())
        self.status(f"已存：{len(data['runs'])} 筆、排除 {n} 個點 → {os.path.basename(path)}", "ok")
        return path

    def import_edge_settings(self, path=None, replace=False, confirm=True):
        """讀回 export_edge_settings 存的檔：照 GUID 對到這個資料庫的 run（對不上再照 run 編號），和現在的合在一起
        （replace=True：整個換掉）。confirm：先列出會套到哪幾筆，按「確定」才套（v2.66.0）。"""
        from ..analysis2d import ic_edges as E
        if not self.db:
            return None
        if path is None:
            path = filedialog.askopenfilename(title="讀回排除的點和每一筆另外設", initialdir=self._out_dir(),
                                              filetypes=[("描邊設定", "*.json"), ("全部", "*.*")])
            if not path:
                return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            runs = self.db.runs()
            g2r, have = {r.guid: r.run_id for r in runs if r.guid}, {r.run_id for r in runs}
            plan = E.edges_plan(data, g2r, have)
            exc, per, notes = E.edges_from_json(data, g2r, have)
            fix = E.fix_from_json(data, plan)
        except (OSError, ValueError) as e:
            self.status(f"讀不了 {os.path.basename(path)}：{e}", "warn")
            return None
        self._edge_plan = plan
        if confirm and not messagebox.askokcancel("讀回排除的點", E.plan_text(plan, os.path.basename(self.db.path)),
                                                  parent=self.root):
            self.status("沒有讀回（取消）", "info")
            return None
        if not replace:
            exc = E.merge_exclude(self.current_param("edge_exclude") or "", exc)
            fix = E.merge_fix(self.current_param("edge_fix") or "", fix)
            d = E.parse_per_run(self.current_param("edge_per_run") or "")
            d.update(E.parse_per_run(per))
            per = E.format_per_run(d)
        self.set_params({"edge_exclude": exc, "edge_per_run": per, "edge_fix": fix},
                        f"讀回 {os.path.basename(path)}" + ("；" + "；".join(notes[:3]) if notes else "") + "（Ctrl+Z 復原）")
        return exc, per, notes

    def show_howto(self, name=None):
        """❔ 怎麼做：打開說明中心的那一則（name = None → 跟目前的功能最有關的那一則，沒有就第一則）。"""
        from .. import helptext as H
        if name not in H.HOWTO:
            rel = H.related_howtos(self.current.get(self.category))
            name = rel[0] if rel else next(iter(H.HOWTO))
        return self._guide().HelpCenter(self, ("howto", name))

    def copy_text(self, text, message="已複製"):
        """把文字放到剪貼簿（一鍵按鈕用，例如每個方向的 B_c、B₀ 表）。"""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status(message, "ok")
        except tk.TclError:
            pass
        return text

    def _copy_card(self, name, val, full):
        text = f"{name} = {val}" if full else val
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status(f"已複製：{text}", "ok")
        except tk.TclError:
            pass

    def _hide_open_card(self):
        w = getattr(self, "_open_card", None)
        self._open_card = None
        if hasattr(w, "_lta_at"):                        # 這幾天的小圖捲到哪裡：看完一張回來、正在量多了一筆，停在同一個地方（v2.218.0）
            self._day_at = (w._lta_flt, *w._lta_at())
        if getattr(self, "_mid_cover", None) is not None:
            from . import plainbar as PLB
            PLB.cover(self, False)
        if w is not None:
            try:
                w.destroy()
            except tk.TclError:
                pass

    def _show_open_card(self):
        """還沒開資料庫：圖的正中間放「開啟資料庫…」和最近開過的（v2.111.0）。開了資料庫、畫了圖就拿掉。"""
        self._hide_open_card()
        from . import plainbar as PLB, startpage as SP
        f, btns = SP.build_open(self, self.canvas.get_tk_widget())
        PLB.cover(self, True)                            # 中間欄還沒東西：寫三步，不要露出一排不能用的參數
        return self._place_card(f, btns)

    def _show_db_card(self):
        """開了資料庫、還沒選資料（v2.134.0）：這個檔案裡有哪幾種、一鍵看最新的一筆。點了日期：那幾天每一筆的小圖（v2.218.0）。"""
        from . import dayview as DAY, startpage as SP
        if DAY.wanted(self):
            return DAY.show(self)
        self._hide_open_card()
        self._no_result_rows()
        f, btns = SP.build_db(self, self.canvas.get_tk_widget())
        return self._place_card(f, btns) if f is not None else None

    def _no_result_rows(self):
        """結果卡、輔助、白話都收起來之後，Tk 會留著那幾列原本的高度：標題下面空一大塊（v2.218.0）。"""
        self._plain_bar.pack_forget()                    # 還沒有圖：不用說「這張圖」
        if not self._head_extra.pack_slaves():
            self._head_extra.configure(height=1)

    def _place_card(self, f, btns):
        if getattr(f, "_lta_fill", False):
            f.place(x=0, y=0, relwidth=1, relheight=1)
        else:
            f.place(relx=0.5, rely=0.5, anchor="center")
        self._open_card, self._open_card_btns = f, btns
        self._no_result_rows()
        cw = self.canvas.get_tk_widget()
        self._open_card_size = (cw.winfo_width(), cw.winfo_height())
        if not getattr(self, "_open_card_bound", False):
            self._open_card_bound = True
            cw.bind("<Configure>", self._card_resized, add="+")
        return f

    def _card_resized(self, e):
        """圖區變大變小（展開左欄、拉視窗）：起始頁的卡片重新排一次，不要被切掉。"""
        w0, h0 = getattr(self, "_open_card_size", (0, 0))
        if getattr(self, "_open_card", None) is None or (abs(e.width - w0) < 30 and abs(e.height - h0) < 30):
            return
        same = getattr(self._open_card, "_lta_same", None)      # 放滿圖區、會捲的（這幾天的小圖）：一列放得下幾張沒變就不用重做
        if same is not None and same(e.width, e.height):
            return
        self._open_card_size = (e.width, e.height)
        job = getattr(self, "_open_card_job", None)
        try:
            if job is not None:
                self.root.after_cancel(job)
            self._open_card_job = self.root.after(160, self._card_rebuild)
        except tk.TclError:
            _swallowed()

    def _card_rebuild(self):
        self._open_card_job = None
        if self._dead or getattr(self, "_open_card", None) is None:
            return
        self._show_open_card() if self.db is None else self._show_db_card()

    def open_demo(self):
        """打開範例資料（合成的），第一次用的人不用先找檔案。"""
        from . import guide
        return guide.open_demo(self)

    def _reset_plot_area(self):
        self._hide_open_card()
        SKEL.drop(self)
        self._plot_need = (0, 0)
        self._show_cards([])
        self._set_hint("")
        self._clear_item_highlight(redraw=False)
        try:
            self._layout_plot()
        except Exception:
            _swallowed()

    def title_text(self):
        """圖的完整標題（畫面上可能因為太長變成「…」）。"""
        return getattr(self.plot_title, "_lta_full", None) or self.plot_title.cget("text")

    def hint_lines(self):
        """提示的滑鼠提示：一件事一行（v2.152.0；以前是一整段用「·」接起來，長的很難讀）。"""
        parts = [x.strip() for x in str(getattr(self, "_hint_full", "") or "").replace("\n", " · ").split(" · ") if x.strip()]
        return "\n".join(("• " + x) for x in parts) if len(parts) > 1 else (parts[0] if parts else "")

    def _set_hint(self, text):
        """圖上方的提示：只佔一行（v2.85.0，放不下變「…」，不把圖擠小），完整內容在滑鼠提示。"""
        self._hint_full = text or ""
        if not getattr(self, "_hint_tip", None):
            self._hint_tip = Tooltip(self.plot_hint, lambda: self.hint_lines())
        try:
            if text:
                self.plot_hint.configure(fg=T.ACCENTS[self.category]["text"])
                one_line(self.plot_hint, "💡 " + text.replace("\n", " "))
            self._hint_on = bool(text)
            self._relayout_head()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 標題列下面：一般 / 收成一行
    def _cards_compact_auto(self):
        """矮螢幕（例如 1366×768 加 125% 縮放）或視窗拉得很矮時，預設收成一行。"""
        if self._small_screen():
            return True
        try:
            h = self.root.winfo_height()
            return isinstance(h, int) and h > 200 and h / max(T.PX, 0.5) < (960 if self.big_plot() else 780)
        except (tk.TclError, TypeError, ValueError):
            return False

    def cards_compact(self):
        """現在要不要收成一行：有結果卡時才收；使用者按過展開 / 收起就照他的（記住），否則看螢幕高度。"""
        if not self._cards_n:
            return False
        v = self.gui_settings.get("cards_open")
        return (not v) if v is not None else self._cards_compact_auto()

    def set_cards_open(self, opened):
        self.gui_settings["cards_open"] = bool(opened)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._relayout_head()
        tip = self._take_hint_pending()
        if tip:
            self.status(tip, "info")
        try:
            self._layout_plot()
        except Exception:
            _swallowed()

    def _remind_hint_once(self):
        """收成一行時操作提示只剩滑鼠提示：每個功能第一次在狀態列提醒一次（例如「可以拖曳綠色星號」）。"""
        if not self._hint_on or not getattr(self, "_hint_full", ""):
            return
        try:
            name = self.current[self.category].name
        except (KeyError, AttributeError):
            return
        told = list(self.gui_settings.get("hint_told") or [])
        if name in told:
            return
        told.append(name)
        self.gui_settings["hint_told"] = told[-200:]
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        text = self._hint_full.split("\n")[0]
        if len(text) > 90:
            text = text[:88] + "…"
        msg = f"💡 {text}（提示收在圖上方那一行，滑鼠移上去看完整；按「▾ 展開」全部打開）"
        self._hint_told_msg = msg
        self._hint_pending = msg                           # 畫完時接在「完成：…」後面（不另外蓋掉狀態列）

    def _take_hint_pending(self):
        msg, self._hint_pending = getattr(self, "_hint_pending", None), None
        return msg

    def _compact_tip(self):
        parts = []
        if self._hint_on and getattr(self, "_hint_full", ""):
            parts.append("💡 " + self._hint_full)
        sig = getattr(self, "_cards_sig", None) or ()
        if sig:
            parts.append("　".join(f"{n} = {v}" for n, v in sig))
            from .. import formulas as FM
            a = self.current.get(self.category)
            parts += ["ƒ 怎麼算："] + ["・" + t for t in got] if (got := FM.of(a.name if a is not None else "", [n for n, _v in sig])) else []
        if self._fix_n:
            parts.append("一鍵：" + "、".join(getattr(self, "_fix_actions_shown", [])))
        return "\n".join(parts + ["點一下展開"])

    def _head_taken(self):
        """標題下面那一塊正被「⌫ 修 noise」或「處理」「輸出」佔著（提示、結果卡、一鍵都先收起來）。"""
        return getattr(self, "_noise_bar", None) is not None or getattr(self, "_work_bar", None) is not None

    def _release_head(self):
        """_show 裡先記著的重排：現在排（出錯跳出來時也要叫，不然標題列就一直不動了）。"""
        late, self._head_hold, self._head_late = getattr(self, "_head_late", False), False, False
        if late:
            self._relayout_head()

    def _relayout_head(self):
        """標題列下面依序放：提示 → 結果卡 → 一鍵按鈕；收成一行時只放一行摘要（點一下展開）。"""
        if getattr(self, "_head_hold", False):                # 正在換一張圖（_show）：卡片、提示、一鍵、輔助都換好再排一次
            self._head_late = True
            return
        try:
            self._fill_head()
        finally:                                             # 裡面真的全部收走了才把高度縮掉：先縮再放，Mac 上會真的縮一下又長回來（v2.164.0 卡死的原因之一）
            try:
                if not self._head_extra.pack_slaves():
                    self._head_extra.configure(height=1)
            except tk.TclError:
                _swallowed()

    def _paint_head(self):
        """圖上面那幾列換好了：現在就畫出來，不要等圖也畫好（v2.169.0）。新建的、換過位置的元件要等回到主迴圈收到 Expose／WM_PAINT 才會畫，
        可是接下來主執行緒要跑 matplotlib 0.1～0.5 秒，那一列就空白那麼久。這裡只叫它們自己重畫一次（event generate 給那一個元件），
        不處理別的事件：不會在畫圖畫到一半時收到滑鼠、鍵盤。"""
        try:
            if getattr(self, "island", None) is not None:
                self.island.settle()                              # 接下來要畫圖、動畫會停在半路（一塊沒有字的黑色）：直接到位（v2.172.0）
            self.root.update_idletasks()                          # 先排好位置（放上去）
            was, now = self.__dict__.get("_head_at", {}), {}         # 上次畫好時每一個在哪裡、多大：沒有動過的不用再叫（v2.172.0，以前每次六十幾個）
            todo = [(w, False) for w in (self._head_extra, self.fix_bar, self.panel_strip, self.compact_row, self._icon_row)]
            while todo:
                w, moved = todo.pop()
                if w is None or str(w) in now or not w.winfo_exists() or not w.winfo_ismapped():
                    continue
                at = now[str(w)] = w.winfo_geometry()
                moved = moved or was.get(str(w)) != at
                todo += [(c, moved) for c in w.winfo_children()]
                if moved:
                    w.event_generate("<Expose>")
            self._head_at = now
            self.root.update_idletasks()                          # 畫
        except (tk.TclError, AttributeError):
            pass

    def _head_rows(self, want):
        """標題列下面由上往下就這幾列：[(元件, pack 的選項)]。順序、選項和現在一樣就完全不動（v2.168.0）：
        拿掉再放回去，元件要等回到主迴圈才會重新畫出來，中間在畫圖的那半秒整列是空白的 → 每點一下就閃一次。"""
        host, rows = self._head_extra, [w for w, _o in want]
        for w in (self._plain_bar, self.plot_hint, self.cards_row, self.aux_bar, self.compact_row, self._done_row):
            if w not in rows and w.winfo_manager() == "pack" and not (w is self.compact_row and self._compact_inline and self.cards_compact()):
                w.pack_forget()                              # 收成一行、放在標題右邊的那一條不在這裡管（_put_compact）
        key = tuple((str(w), tuple(sorted((k, str(v)) for k, v in o.items()))) for w, o in want)
        if host.pack_slaves() == rows and key == getattr(self, "_head_key", None):
            return
        self._head_key = key
        for w, o in want:                                    # 已經在裡面的只是換順序，不會先不見；沒寫的選項 Tk 會沿用上一次的，所以都寫出來
            w.pack(in_=host, **{**dict(side="top", padx=0, pady=0, expand=False), **o})
            if w.master is not host:
                w.lift()

    def _fill_head(self):
        try:
            from . import plainbar as _PLB
            plain = _PLB.refresh(self)
            self._place_bars_later()
            bar_ = getattr(self, "_noise_bar", None) or getattr(self, "_work_bar", None)
            if bar_ is not None:                             # ⌫ 修 noise 開著（或 v2.140.0「處理」「輸出」）：這裡放修法，提示和結果卡先收起來（圖不會變矮）
                self._drop_fix_bar()
                if self.compact_row.winfo_manager():         # 放在標題右邊的那一條也收起來（和以前一樣）
                    self.compact_row.pack_forget()
                self._head_rows([(bar_, dict(fill="x", pady=(T.px(2), T.px(2))))])
                return
            want = [(self._plain_bar, dict(fill="x", pady=(T.px(3), T.px(2))))] if plain else []
            if getattr(self, "_done_msg", "") and time.time() < getattr(self, "_done_until", 0):
                self._done_lab.configure(text=self._done_msg)
                want.append((self._done_row, dict(fill="x", pady=(T.px(2), 0))))
            if self.cards_compact():
                sig = getattr(self, "_cards_sig", None) or ()
                bad = getattr(self, "_cards_bad", None) or {}
                why_not = next((bad[n] for n, _v in sig if n in bad), "")
                self._compact_lab.show(sig, f"不可信：{why_not}" if why_not else "", bool(why_not))
                acts = getattr(self, "_fix_list", None) or []
                if not acts:
                    self._compact_fix.pack_forget()
                else:                                      # 第一個一鍵動作直接放在這一行，不用先展開
                    t0, fn0 = acts[0]
                    short = self._fix_short(self._re_short.sub("", t0).strip() or t0, 12)
                    self._compact_fix_full = f"{t0}（一鍵）"
                    self._compact_fix.configure(text="⚡ " + short, command=lambda f=fn0, t=t0: self._click_fix(f, t))
                    if not self._compact_fix.winfo_manager():
                        self._compact_fix.pack(side="right", after=self._compact_btn, padx=(T.px(4), 0))
                more = len(acts) - 1
                self._compact_btn.configure(text="▾ 展開" + (f"（+{more}）" if more > 0 else ""))
                self._drop_fix_bar()
                few = bool(self._aux_n) and self._head_tight()
                if few != bool(self._aux_menu_btn.winfo_manager()):
                    self._aux_menu_btn.pack(side="right", padx=(T.px(4), 0), before=self._compact_lab) if few else self._aux_menu_btn.pack_forget()
                self._put_compact()
                if not self._compact_inline:
                    want.append((self.compact_row, dict(fill="x", pady=T.px(2))))
                if self._aux_n and not few:
                    want.append((self.aux_bar, dict(fill="x")))
                self._head_rows(want)
                self._remind_hint_once()
                return
            if self._hint_on:
                want.append((self.plot_hint, dict(fill="x")))
            if self._cards_n:
                want.append((self.cards_row, dict(fill="x")))
            beside = False
            if self._fix_n and not self._bar_inline["fix"]:
                beside = self._fix_beside_cards()
                if not beside:
                    want.append((self.fix_bar, dict(fill="x")))
            if not beside and self.fix_bar not in [w for w, _o in want]:
                self._drop_fix_bar()
            if self._aux_n and not (self._fix_n and getattr(self, "_aux_merged", False)):
                want.append((self.aux_bar, dict(fill="x")))      # 有一鍵按鈕時已經併在同一列
            self._head_rows(want)
            if beside:
                self._pack_bar("beside")
        except tk.TclError:
            pass

    def _drop_fix_bar(self):
        """「一鍵」那一列不放在標題下面了（和「⋯ 更多」併成一列的時候不歸這裡管）。"""
        if not self._bar_inline["fix"] and self.fix_bar.winfo_manager():
            self.fix_bar.pack_forget()

    HEAD_TIGHT = 620                                     # 右邊那一塊比這個矮（100 % 大小的像素）：「輔助」收成一顆選單

    def _head_tight(self):
        try:
            return 1 < int(self._head_extra.master.winfo_height()) < T.px(self.HEAD_TIGHT)
        except (tk.TclError, AttributeError, ValueError):
            return False

    def _aux_menu_build(self):
        """「＋ 加畫 ▾」裡面（v2.213.0）：和「輔助：」那一列一樣的幾顆，按一下加上、再按一下拿掉。"""
        m = tk.Menu(self.root, tearoff=0)
        for text, _tip, on, cmd in getattr(self, "_aux_items", None) or []:
            m.add_command(label=("✓ " if on else "＋ ") + text, command=cmd)
        return m

    def show_aux_menu(self):
        m, b = self._aux_menu_build(), self._aux_menu_btn
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                _swallowed()

    # ---------------------------------------------------------------- v2.135.0：「一鍵」「多張圖」和「⋯ 更多」併成一列
    def _pack_bar(self, key):
        """beside = 「一鍵」放在結果卡右邊；strip = 「多張圖」放在圖的正上方。"""
        try:
            if key == "beside":                              # v2.164.0：結果卡右邊
                need = self._flow_need(self._fix_flow)
                if int(self._fix_flow.cget("width") or 0) != need:
                    self._fix_flow.configure(width=need)
                first = self.cards_row.pack_slaves()[0]
                if first is not self.fix_bar:                # 已經在那裡就不動（v2.168.0）
                    self.fix_bar.pack(in_=self.cards_row, side="right", before=first, fill="none")
                bar = self.fix_bar
            else:
                self.panel_strip.pack(in_=self._panel_host.master, side="top", fill="x", before=self._panel_host)
                bar = self.panel_strip
            bar.lift()
        except tk.TclError:
            _swallowed()

    # ---------------------------------------------------------------- v2.164.0：圖上面再少一列
    @staticmethod
    def _rows_of(widths, W, gap):
        """這些寬度排成 Flow 會有幾行（和 Flow.reflow 同一個算法）。"""
        n, x = 1, gap // 2
        for w in widths:
            if x > gap // 2 and x + w > W - gap // 2:
                n, x = n + 1, gap // 2
            x += w + gap
        return n

    @staticmethod
    def _flow_need(flow):
        """一列裡的東西排成一行要多寬。"""
        return flow.gap + sum(req_size(g)[0] + flow.gap for g, _r in flow.groups if g.winfo_exists() and g.pack_slaves())

    def _fix_beside_cards(self):
        """結果卡和「一鍵」排成同一列放得下嗎（只看寬度；放不下照舊各一列）。"""
        try:
            f = getattr(self, "_fix_flow", None)
            cards = next((w for w in self.cards_row.pack_slaves() if isinstance(w, Flow)), None)
            W = int(self._plot_head.winfo_width())
            return bool(f is not None and cards is not None and f.winfo_exists() and self._cards_n
                        and self._flow_need(cards) + self._flow_need(f) + T.px(16) <= W)
        except (tk.TclError, AttributeError):
            return False

    def _put_compact(self):
        """收成一行的結果：標題右邊的空位放得下（標題不會因此被切）就放那裡，不然自己一列。"""
        row, lab, head = self.compact_row, self._compact_lab, self._plot_head
        measure = lambda w, t: text_width(str(w.cget("font")), t)      # noqa: E731（v2.171.0：量過的記著；以前每次都新建三個字型，畫一張圖要排七次）
        full = lambda w: str(getattr(w, "_lta_full", None) or w.cget("text")).replace("\n", " ")      # noqa: E731
        side = sum(int(w.winfo_reqwidth()) + T.px(10) for w in head.pack_slaves() if w not in (row, self.plot_title.master))
        title = max(measure(self.plot_title, full(self.plot_title)), min(measure(self.plot_sub, full(self.plot_sub)), T.px(360)))
        need = lab.need() + sum(int(w.winfo_reqwidth()) + T.px(8) for w in row.pack_slaves() if w is not lab)
        ok = side + title + need + T.px(40) <= int(head.winfo_width())
        self._compact_inline = ok
        host = head if ok else self._head_extra
        if row.winfo_manager() == "pack" and str(row.pack_info().get("in")) == str(host) and int(lab.cget("width")) == (0 if ok else 1):
            return                                           # 位置沒變就完全不動：拿掉再放回去會觸發重排，重排又叫到這裡（卡死）
        row.pack_forget()
        lab.configure(width=0 if ok else 1)
        if ok:
            row.pack(in_=head, side="right", padx=(T.px(12), T.px(4)))
        else:
            row.pack(in_=self._head_extra, fill="x", pady=T.px(2), **(dict(before=self.aux_bar) if self.aux_bar.winfo_manager() == "pack" else {}))
        row.lift()

    BARS_PER_TURN = 6

    def _place_bars_later(self):
        """等一下排位置。保險（v2.164.0）：互相觸發時最多連排 BARS_PER_TURN 次，之後改用計時器。計時器只有回到主迴圈才會跑，
        所以不會困在 update_idletasks 裡出不來，和電腦快慢無關（以前是數「半秒 20 次」，慢的 Mac 每秒只排 16 次，數不到就整個卡死）。"""
        if getattr(self, "_bars_job", None) is None:
            try:
                self._bars_turn = n = getattr(self, "_bars_turn", 0) + 1
                if n == 1:
                    self.root.after(300, self._bars_new_turn)
                self._bars_job = self.root.after_idle(self._place_bars) if n <= self.BARS_PER_TURN \
                    else self.root.after(320, self._place_bars)
            except tk.TclError:
                pass

    def _bars_new_turn(self):
        self._bars_turn = 0

    def _place_bars(self):
        """「一鍵：」和「多張圖：」在「⋯ 更多」那一列放得下就放那裡（圖多一兩列的高度），放不下照舊各自一列。回傳 {哪一個: 有沒有併}。"""
        self._bars_job = None
        row = getattr(self, "_icon_row", None)
        if self._dead or row is None or not hasattr(self, "_panel_host"):
            return self._bar_inline
        try:
            W = int(row.winfo_width())
            hold = self.__dict__.setdefault("_bar_groups", {})
            for key in ("fix", "strip"):
                if key not in hold:                          # 排在「⋯ 更多」後面、右邊的工具列前面
                    g = tk.Frame(row, bg=T.CARD)
                    g._lta_inline = True
                    g.bind("<Configure>", lambda e: row.after_idle(row.reflow), add="+")       # 裡面的高度變了（兩行 → 一行）要重新對齊
                    hold[key] = g
            base = [g for g, _r in row.groups if not getattr(g, "_lta_inline", False)]
            used = row.gap + sum(req_size(g)[0] + row.gap for g in base)
            want = {"fix": bool(self._fix_n) and not self.cards_compact(), "strip": getattr(self, "_strip_flow", None) is not None}
            flows = {"fix": getattr(self, "_fix_flow", None), "strip": getattr(self, "_strip_flow", None)}
            bars = {"fix": self.fix_bar, "strip": self.panel_strip}
            groups = [(g, r) for g, r in row.groups if not getattr(g, "_lta_inline", False)]
            at = next((k for k, (_g, r) in enumerate(groups) if r), len(groups))
            for key in ("fix", "strip"):
                f = flows[key]
                need = 0
                if want[key] and f is not None and f.winfo_exists():
                    need = f.gap + sum(req_size(g)[0] + f.gap for g, _r in f.groups if g.winfo_exists())     # 剛重建過：舊的群組可能還在名單裡
                ok = need > 0 and W > 50 and used + need + row.gap <= W
                if not ok and need > 0 and W > 50 and key == "strip" and not self._bar_inline["fix"]:
                    # v2.164.0：這一列本來就會折成兩行（窄視窗，最右邊兩顆掉到第二行）→ 併進來不會多一行，就少掉自己那一行
                    ws = [int(g.winfo_reqwidth()) for g, _r in groups]
                    ok = self._rows_of(ws[:at] + [need] + ws[at:], W, row.gap) <= self._rows_of(ws, W, row.gap)
                was, self._bar_inline[key] = self._bar_inline[key], ok
                here = bars[key].winfo_manager() == "pack" and str(bars[key].pack_info().get("in")) == str(hold[key])
                if ok:
                    used += need + row.gap
                    if int(f.cget("width") or 0) != need:
                        f.configure(width=need)
                    if not here:                             # 已經在這裡就不動：拿掉再放回去會觸發重排，重排又叫到這裡
                        bars[key].pack_forget()
                        bars[key].pack(in_=hold[key], side="left")
                        bars[key].lift()
                    groups.insert(at, (hold[key], False))
                    at += 1
                else:
                    hold[key].place_forget()
                    if was or here or not want[key]:
                        bars[key].pack_forget()
                    if want[key] and (was or not bars[key].winfo_manager()):
                        if key == "strip":
                            self._pack_bar(key)
                        elif not self._head_taken():         # 那一塊正開著「修 noise」「處理」「輸出」：關掉時會自己重排，這裡一直要求重排就停不下來
                            self._relayout_head_once()
            if [str(g) for g, _r in groups] != [str(g) for g, _r in row.groups]:
                row.groups = groups
                row._last = None
            row.after_idle(row.reflow)
            if self.compact_row.winfo_manager():             # 視窗寬度、標題變了：重新決定放哪裡
                was_ = self._compact_inline
                self._put_compact()
                if self._compact_inline != was_ and self._compact_inline and not self._head_extra.pack_slaves():
                    self._head_extra.configure(height=1)
            elif self._fix_n and not self._bar_inline["fix"] and self.cards_row.winfo_manager() and self.fix_bar.winfo_manager() == "pack" \
                    and self._fix_beside_cards() != (str(self.fix_bar.pack_info().get("in")) == str(self.cards_row)):
                self._relayout_head_once()
        except (tk.TclError, AttributeError):
            _swallowed()
        return self._bar_inline

    def _relayout_head_once(self):
        """「一鍵」從同一列搬回自己那一列：照順序重排（提示 → 結果卡 → 一鍵 → 輔助），不再排一次 _place_bars。"""
        self._bars_job = "busy"
        try:
            self._relayout_head()
        finally:
            self._bars_job = None

    def _aux_default(self, prm):
        """輔助參數的預設：上次在任何功能、任何資料庫開 / 關過就照那次（記住常開的組合），沒有就用參數的預設（關）。"""
        if getattr(prm, "aux", False):
            v = (self.gui_settings.get("aux_on") or {}).get(prm.key)
            if v is not None:
                return bool(v)
        return prm.default

    def aux_params(self, a=None):
        """這個功能的「輔助」選項（P.aux）：[(參數, 現在開著沒)]；目前設定下沒作用的不列。"""
        a = a or self.current.get(self.category)
        if a is None:
            return []
        try:
            params = self._params()
        except Exception:
            params = {}
        out = []
        for q in a.params:
            if not getattr(q, "aux", False) or not q.is_active(params):
                continue
            out.append((q, bool(params.get(q.key, q.default))))
        return out

    def toggle_aux(self, key, on=None):
        """開 / 關一個輔助（可以 Ctrl+Z）。"""
        q = next((q_ for q_, _v in self.aux_params() if q_.key == key), None)
        if q is None:
            return None
        cur = bool(self._params().get(key, q.default))
        new = (not cur) if on is None else bool(on)
        if new != cur:
            self.set_params({key: new}, f"輔助：{self._aux_label(q)} {'開' if new else '關'}（Ctrl+Z 復原）")
        return new

    @staticmethod
    def _aux_label(q):
        t = q.label.split("（")[0].strip()
        return t or q.label

    def post_menu(self):
        """「再處理 ▾」的選單（v2.156.0：再微分 / 取 log / 絕對值 / 平滑）。"""
        return postproc.menu(self)

    def toggle_kink(self, on=None):
        """◆ 轉折點標記開 / 關（v2.155.0；這個功能的圖，各自記）。"""
        return kinkmark.toggle(self, on)

    def _aux_buttons(self):
        """「輔助：」那一列的每一顆：[(文字, 說明, 開著沒, 指令)]。這個功能自己的（P.aux）在前面，每張曲線圖都能加的（轉折點）在後面。"""
        out = [(self._aux_label(q), (q.tip or q.label) + physics_of(q.key), on, (lambda k=q.key: self.toggle_aux(k))) for q, on in self.aux_params()
               if q.key not in getattr(self, "_hide_aux", ())]
        if not self.ui_simple():                             # 簡單模式只留這個功能自己的（v2.169.0：以前整列都沒有，「負電流的磁場也反過來」在簡單模式找不到）
            out += [(text, tip, on, cmd) for _k, text, tip, on, cmd in postproc.aux_items(self) + kinkmark.aux_items(self)]
        return out

    def _show_aux(self, res=None):
        """圖上方「＋ 輔助：」那一列：這個功能可以另外加在圖上的標記、比對線（預設都不畫，只看原始的圖；使用者 2026-12-17）。"""
        try:
            items = self._aux_buttons() if (res or self.result) is not None else []      # 還沒有圖（起始頁）：沒有東西可以加畫（v2.169.0：以前取消選取之後這一列還在）
            sig = (self.category, tuple((t, tip, on) for t, tip, on, _c in items))
            if sig == getattr(self, "_aux_bar_sig", None) and (not items or self.aux_bar.winfo_children()):
                self._aux_items = items                      # 一樣的幾顆（指令也是同一件事）：不用重建（v2.168.0）
                self._merge_aux_into_fix()
                self._relayout_head()
                return
            self._aux_bar_sig = sig
            for w in self.aux_bar.winfo_children():
                w.destroy()
            self._aux_n = len(items)
            if items:
                flow = Flow(self.aux_bar, bg=T.CARD, gap=T.px(6), pady=T.px(2))
                flow.pack(fill="x")
                lab = tk.Label(flow.group(), text="輔助：", bg=T.CARD, fg=T.MUTED, font=T.font(9))
                lab.pack()
                Tooltip(lab, "圖上另外加的標記、比對線、找峰 / 谷：預設都不畫（只看原始的圖），需要時按一下加上，再按一下拿掉")
                for text, tip, on, cmd in items:
                    b = ttk.Button(flow.group(), text=("✓ " if on else "＋ ") + text,
                                   style="SmallAccent.TButton" if on else "Small.TButton", command=cmd)
                    b.pack()
                    Tooltip(b, tip + ("（開著：按一下拿掉）" if on else "（按一下加上）"))
            self._aux_items = items
            self._merge_aux_into_fix()
            self._relayout_head()
        except tk.TclError:
            pass

    def _merge_aux_into_fix(self):
        """v2.85.0（第二份清單「圖上方併成 1–2 列」）：「一鍵：」和「輔助：」放在同一列（同一個 Flow，放不下才換行），
        不再各佔一列。收成一行（矮螢幕）時照舊用 aux_bar 那一列。"""
        flow = getattr(self, "_fix_flow", None)
        items = getattr(self, "_aux_items", None) or []
        try:
            if flow is None or not flow.winfo_exists():
                self._aux_merged, self._aux_sig = False, None
                return
            sig = (str(flow), self.ui_simple(), tuple((t, tip, on) for t, tip, on, _c in items))
            if sig == getattr(self, "_aux_sig", None):       # 已經在這一列、一樣的幾顆（v2.168.0）
                if getattr(self, "_fix_btns", None) and getattr(self, "_fit_fix_job", None) is None:
                    self._fit_fix_job = self.root.after_idle(self._fit_fix_row)
                return
            self._aux_sig = sig
            for g in getattr(self, "_merged_aux_groups", None) or []:
                try:
                    g.destroy()
                except tk.TclError:
                    pass
            self._merged_aux_groups = []
            if items:
                for i, (text, tip, on, cmd) in enumerate(items):
                    g = flow.group()
                    if i == 0:                               # 「輔助：」和第一顆放在同一組：不會單獨掉在行尾
                        tk.Label(g, text="│ 輔助：", bg=T.CARD, fg=T.NOTE, font=T.font(9)).pack(side="left")
                    b = ttk.Button(g, text=("✓ " if on else "＋ ") + text,
                                   style="SmallAccent.TButton" if on else "Small.TButton", command=cmd)
                    b.pack(side="left")
                    Tooltip(b, tip + ("（開著：按一下拿掉）" if on else "（按一下加上）"))
                    self._merged_aux_groups.append(g)
                flow.reflow() if hasattr(flow, "reflow") else None
            self._aux_merged = bool(items)
            if getattr(self, "_fix_btns", None) and getattr(self, "_fit_fix_job", None) is None:
                self._fit_fix_job = self.root.after_idle(self._fit_fix_row)
        except tk.TclError:
            self._aux_merged = False

    def _attach_tools(self, res):
        """span（Shift + 拖曳選範圍）、pick（點一下排除點）：換圖時先拆掉舊的。"""
        from .interact import PickTool, SpanTool
        for t in getattr(self, "_tools", []) or []:
            t.disconnect()
        self._tools = []
        oc = getattr(res, "on_click", None)
        if oc is not None and hasattr(oc, "request_params"):
            oc.request_params = self.set_params          # 圖上的互動（例如拖曳門檻線）改參數
        if oc is not None and hasattr(oc, "app"):
            oc.app = self                                # 圖上的互動要改軟體設定（例如拖曳 D = 0 點更新閘極換算）
        try:
            if getattr(res, "span", None):
                self._tools.append(SpanTool(self, res.span))
            if getattr(res, "pick", None):
                self._tools.append(PickTool(self, res.pick))
            from .interact import EraserTool
            self._tools.append(EraserTool(self))        # v2.72.0：⌫ 修 noise（沒開時不做事）
            from .interact import SplitTool
            self._tools.append(SplitTool(self))         # v2.74.0：疊圖中間的分界可以拖
            self._tools.append(shift_ui.ShiftTool(self))    # v2.140.0：手動平移（沒開時不做事）
        except Exception:
            _swallowed()

    def _wrap_click(self, handler, toolbar, hover=None):
        def on_click(event):
            hv = hover or self.hover
            if str(getattr(toolbar, "mode", "")):
                return
            if shift_ui.grabbing(self) and event.name != "motion_notify_event" \
                    and getattr(event, "button", None) == 1 and toolbar is getattr(self, "toolbar", None):
                return                                   # ⌫ 修 noise 開著：左鍵給橡皮擦（EraserTool）
            if event.name == "button_press_event":
                if self._legend_at(event) is not None:
                    return
                if self._suggest_click(event):          # 點「建議 B₀」虛線 / 小字 = 按「對準 B₀」
                    return
                if getattr(event, "dblclick", False) and self._label_at(event) is not None:
                    return
                hv.paused = event.button == 1 and getattr(handler, "full_events", False)
            elif event.name == "button_release_event":
                hv.paused = False
            if event.name != "motion_notify_event" and hv is self.hover:
                self._relayout_next()                # 點擊可能加了切線、圖例：這次重畫要排版（拖曳中不用）
            handler(event)
        return on_click

    def _suggest_hit(self, event):
        """左鍵點在色圖的「建議 B₀」虛線（左右 4 像素內）或小字上：回傳那個位置（慢軸顯示單位）；沒點到 → None。"""
        if getattr(event, "button", None) != 1:
            return None
        for ax in list(getattr(self.fig, "axes", []) or []):
            for art in list(ax.texts) + list(ax.lines):
                x = getattr(art, "_b0_align", None)
                if x is None:
                    continue
                try:
                    if art in ax.texts and art.contains(event)[0]:
                        return x
                    if event.inaxes is ax and abs(event.x - ax.transData.transform((x, 0))[0]) <= T.px(4):
                        return x
                except Exception:
                    continue
        return None

    def _suggest_click(self, event):
        x = self._suggest_hit(event)
        if x is None:
            return False
        a = self.current.get(self.category)
        unit = ""
        try:
            lab = self.fig.axes[0].get_xlabel()
            unit = lab.rsplit("(", 1)[-1].rstrip(")") if "(" in lab else ""
        except Exception:
            _swallowed()
        self.set_params({"x0": f"{x:.6g}"}, f"對準 B₀：X 軸平移填 {x:.4g} {M.plain(unit)}（點了建議 B₀ 的虛線；"
                                             "按「↺ 回到不平移」或 Ctrl+Z 復原）")
        return a is not None

    @staticmethod
    def _click_events(handler):
        return ("button_press_event", "motion_notify_event", "button_release_event") \
            if getattr(handler, "full_events", False) else ("button_press_event",)

    def _delete_cut(self, event=None):
        """Delete / Backspace：刪掉 2D 色圖上選取的那一條切線（游標在輸入框、清單裡時不搶按鍵）。"""
        if self._dead:
            return None
        try:
            if event is not None and event.widget.winfo_class() in (
                    "Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text", "Listbox", "Treeview"):
                return None
        except Exception:
            _swallowed()
        oc = getattr(getattr(self, "result", None), "on_click", None)
        rm = getattr(oc, "remove_selected", None)
        if rm is None:
            return None
        if rm(self.canvas):
            self.status("已刪除選取的切線", "ok")
        return "break"

    def _step_cut(self, event=None, d=1):
        """← / →（Shift = 5 格）：2D 色圖上選取的那一條切線移到隔壁的掃描位置；游標在輸入框、清單、下拉選單裡時不搶按鍵。"""
        if self._dead:
            return None
        try:
            if event is not None and (event.widget.winfo_toplevel() is not self.root or event.widget.winfo_class() in (
                    "Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text", "Listbox", "Treeview", "TScale", "Scale",
                    "TNotebook")):
                return None
        except Exception:
            _swallowed()
        st = getattr(getattr(getattr(self, "result", None), "on_click", None), "step_selected", None)
        if st is None:
            return None
        x = st(self.canvas, d)
        if x is not None:
            self.status(f"切線移到 {x:+.4g}（← → 一格，Shift 五格）", "info")
        return "break"

    # ------------------------------------------------------------------ 記住 2D 切線位置
    @staticmethod
    def _cuts_key(a, items):
        return f"{a.name}|" + ",".join(str(it.run_id) for it in items)

    def _restore_cuts(self, res, a, items):
        """2D 色圖：換回這個功能、這筆資料上次的切線位置，並在切線改變時記下來。"""
        oc = getattr(res, "on_click", None)
        if oc is None or not hasattr(oc, "set_cuts"):
            return
        key = self._cuts_key(a, items)
        saved = (self._view.get("cuts") or {}).get(key)
        if saved is not None:
            try:
                oc.set_cuts(saved)
            except Exception:
                _swallowed()
        oc.changed = lambda xs, key=key: self._cuts_changed(key, xs)
        if hasattr(oc, "set_slopes"):
            sl = (self._view.get("slopes") or {}).get(key)
            if sl:
                try:
                    oc.set_slopes(sl)
                except Exception:
                    _swallowed()
            oc.slopes_changed = lambda lst, key=key: self._slopes_changed(key, lst)

    def _slopes_changed(self, key, lst):
        allc = self._view.setdefault("slopes", {})
        allc.pop(key, None)
        if lst:
            allc[key] = [{k: v for k, v in d.items() if k in ("x0", "y0", "x1", "y1", "note")} for d in lst]
            last = lst[-1]
            self.status(f"斜線 #{len(lst)}：m = {last['m']:.5g} {last.get('unit', '')}，t = {last['t']:.5g}"
                        f"（y = m·x + t；「✂ 切線 → 斜率清單」看全部、寫註解、存 CSV）", "ok")
        while len(allc) > 200:
            allc.pop(next(iter(allc)))
        self._schedule_view_save()
        dlg = getattr(self, "_slope_dlg", None)
        if dlg is not None:
            try:
                dlg.refresh()
            except tk.TclError:
                self._slope_dlg = None

    def _cuts_changed(self, key, xs):
        cuts = self._view.setdefault("cuts", {})
        cuts.pop(key, None)
        cuts[key] = [round(float(x), 9) for x in xs]
        while len(cuts) > 300:                 # 只留最近的
            cuts.pop(next(iter(cuts)))
        self._schedule_view_save()
        try:
            kinkmark.refresh_cuts(self)                      # v2.156.0：切線圖上的 ◆ 轉折點跟著切線重標
        except Exception:
            _swallowed()

    WELCOME_AFTER_MS = 240

    def _welcome_soon(self):
        """換了種類（1D ↔ 2D、磁場 ↔ 閘極、4 點 ↔ 2 點）：通常馬上就會接著選好那一種上次看的那一筆 → 舊的圖先留在畫面上，
        過一下還是沒有選才換成起始頁（v2.168.0；以前起始頁先閃一下，才換成新的圖）。舊的圖已經不能用了：內容、結果先清掉，只是不重畫。"""
        if self.db is None:
            self._welcome()
            return
        self._draggables = []
        self.fig.clear()
        self.hover.reset()
        self.result = None
        job = getattr(self, "_welcome_job", None)
        if job is not None:
            self.root.after_cancel(job)
        self._welcome_job = self.root.after(self.WELCOME_AFTER_MS, self._welcome_show)

    def _welcome_show(self):
        self._welcome_job = None
        if not self._dead and self.result is None and not self.tree.selection() and getattr(self, "_open_card", None) is None:
            self._welcome()

    def _welcome(self):
        """還沒選資料時的引導畫面。"""
        self._draggables = []
        self._reset_plot_area()
        self._axcopy_hide()
        self.fig.clear()
        self.hover.reset()
        self.canvas.draw_idle()
        self.result = None
        try:                                             # v2.134.0：上一張圖的一鍵按鈕、「多張圖」、文字結果也要清掉（以前還留著）
            self._show_fixes([])
            self._show_aux()
            self._refresh_panel_strip()
            self._set_text("", "")
        except Exception:
            _swallowed()
        one_line(self.plot_title, "尚未繪圖")
        acc_ = T.ACCENTS[self.category]
        if IC.put(self.plot_icon, "curve", "◢", box=36, size=25, color=acc_["main"], fill=acc_["soft"], back=T.CARD):
            self.plot_icon.configure(bg=T.CARD, width=0)
        self._sub_parts = None
        crumb.refresh(self, False)
        one_line(self.plot_sub, self.db.name if self.db else "請先選擇資料庫")
        self.n_chip.set("")
        self.mode_chip.set("", bg=T.CARD)
        if self.db is None:                           # v2.111.0：等一下再放（開軟體時資料庫正在背景開，不要閃一下又消失）
            self.root.after(1200, self._empty_state)
        else:
            try:
                self._show_db_card()
            except Exception:
                _swallowed()

    def _empty_state(self):
        """真的沒有資料庫（不是正在開）：中間放「開啟資料庫」卡片，文字結果先收起來（不改記住的設定），高度還給圖。"""
        if self._dead or self.db is not None or getattr(self, "_open_card", None) is not None:
            return
        if time.time() - float(getattr(self, "_open_t", 0) or 0) < 8:      # 正在開資料庫：晚點再看
            self.root.after(1500, self._empty_state)
            return
        self._show_open_card()
        if getattr(self, "_text_open", False) and not getattr(self, "_text_auto_closed", False):
            self._text_auto_closed = True
            self._set_text_open(False, save=False)

    def _message(self, title, body, error=False):
        """圖區的一段話（畫不出來、不適用…）。v2.166.0：中文照圖的寬度分行、行距拉開（以前 matplotlib 只在空白換行，兩行會疊在一起），整塊上下置中。"""
        self._reset_plot_area()
        self._axcopy_hide()
        self.fig.clear()
        self.hover.reset()
        from ..core.textfit import is_wide, wrap_lines
        W, H = (float(v) * 72.0 for v in self.fig.get_size_inches())      # 圖有多大（pt）
        cut = lambda t, size, frac: "\n".join(wrap_lines(t, W * frac, lambda s: sum(size * (1.0 if is_wide(c) else 0.56) for c in s)))      # noqa: E731
        head, text = cut(("✕  " if error else "!  ") + title, 15, 0.86), cut(str(body).strip(), 10, min(0.8, 520.0 / max(W, 1.0)))
        h_head, h_text = (head.count("\n") + 1) * 15 * 1.5, (text.count("\n") + 1) * 10 * 1.75
        up = min((h_head + 10 + h_text) / 2.0, 0.47 * H)
        from matplotlib.transforms import ScaledTranslation
        at = lambda dy: self.fig.transFigure + ScaledTranslation(0, dy / 72.0, self.fig.dpi_scale_trans)      # noqa: E731  （從正中間往上幾 pt：圖的大小之後才定下來也不會疊在一起）
        self.fig.text(0.5, 0.5, head, transform=at(up), ha="center", va="top", fontsize=15, fontweight="bold", color=T.ERROR if error else T.WARNING, linespacing=1.5)
        self.fig.text(0.5, 0.5, text, transform=at(up - h_head - 10), ha="center", va="top", fontsize=10,
                      color=T.PLOT_DARK["label"] if T.DARK and "label" in T.PLOT_DARK else "#4b5563", linespacing=1.75)
        if getattr(self, "_strip_flow", None) is not None:
            self._refresh_panel_strip()                       # 沒有圖了：上面「多張圖」的開關也收起來
        self.canvas.draw_idle()

    def _island_free(self):
        """動態島展開時可以放的地方 → ([(左, 右, 上), …], 右上角小標籤那一塊)（以右欄卡片為準）：標題那幾個字的右邊、下面小字那一列的右邊，都到小標籤為止。"""
        out, cover = [], None
        try:
            card = self.island.parent
            x0, y0 = card.winfo_rootx(), card.winfo_rooty()
            chips = [w for w in self._plot_head.pack_slaves() if w.pack_info().get("side") == "right" and w.winfo_ismapped() and w.winfo_width() > 4]
            right = min([w.winfo_rootx() for w in chips], default=x0 + card.winfo_width())
            if chips:
                c, t = chips[0], self.plot_title
                edge = t.winfo_rootx() + min(max(text_width(t.cget("font"), x) for x in str(t.cget("text")).split("\n")), t.winfo_width())
                cover = right - x0 - T.px(3), max(w.winfo_rootx() + w.winfo_width() for w in chips) - x0 + T.px(3), \
                    max(c.winfo_rooty() + (c.winfo_height() - T.px(26)) // 2 - y0, T.px(2)), edge - x0 + T.px(8)
            for lab, two in ((self.plot_title, False), (self.plot_sub, True)):
                now = str(lab.cget("text"))
                if not lab.winfo_ismapped() or (not two and "\n" in now):          # 標題自己就兩行：只剩小字那一列
                    continue
                left = lab.winfo_rootx() + min(text_width(lab.cget("font"), now), lab.winfo_width())
                top = lab.winfo_rooty() + (lab.winfo_height() - T.px(26)) // 2 - y0 if two else T.px(2)
                out.append((left - x0 + T.px(12), right - x0 - T.px(10), max(top, T.px(2))))
        except (tk.TclError, AttributeError):
            _swallowed()
        return out, cover

    FOLD_OPEN_WORDS = ("⚠", "注意", "警告", "提醒", "不準")

    def _text_auto_reopen(self):
        """沒有結果時自動收起來的文字結果：有結果了就照原本的設定打開。"""
        if getattr(self, "_text_auto_closed", False):
            self._text_auto_closed = False
            if self.gui_settings.get("text_open", True) and not self._text_open and not getattr(self, "_focus", None):
                self._set_text_open(True, save=False)

    def _with_advice(self, res, items):
        """文字結果 + 「量測建議」那一段（v2.172.0）：放在摘要下面、自己一段，不想看就點一下收起來（會記住）。只是顯示：結果檔、匯出的文字不含這一段。"""
        from ..analysis2d import next_scan as NS
        try:
            infos, runs = BESIDE.listed([it.info for it in items]), BESIDE.listed(self.all_runs)      # 分成好幾筆量的當成一張（v2.219.0）
            lines = NS.moved_on(infos, runs, str(res.text or "")) + list(getattr(res, "advice", ()) or ()) + NS.missing(infos, runs)      # 中心還能不能用 → 磁場要設多少的表 → 還缺哪幾張（這一塊平常只看得到七行）
        except Exception:
            _swallowed()
            lines = []
        from .. import formulas as FM                                         # 最後一段「怎麼算」（v2.230.0）：圖上直接讀不到的數字都寫公式
        a = self.current.get(self.category)
        how = (FM.of(a.name, [c[0] for c in (res.cards or [])]) + FM.more(a.name)) if a is not None else []
        end = "\n\n" + "\n".join([FM.TITLE, *("・" + t for t in how)]) if how and str(res.text or "").strip() else ""
        if not lines:
            return str(res.text or "") + end
        first, _sep, rest = str(res.text or "").partition("\n\n")
        return first + "\n\n" + "\n".join([NS.TITLE, *lines]) + ("\n\n" + rest if rest.strip() else "") + end

    def _set_text(self, head, body, error=False):
        if (body or "").strip():
            self._text_auto_reopen()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self._text_wait.place_forget() if head or body else self._text_wait.place(x=0, y=0)
        self.text.insert("end", head + "\n", ("head",))
        self._folds = []
        raw = body                                       # 記得的、複製整段用的照舊是空格的
        body, stops = self._tabbed(body, error)          # v2.180.0：表的每一欄對齊（中文不是剛好兩格寬，補空格會歪）
        blocks = str(body).split("\n\n")
        advice = any(b.startswith("量測建議\n") for b in blocks[1:])
        if error or (not advice and (len(blocks) < 3 or str(body).count("\n") < 8)):
            self.text.insert("end", body, ("err",) if error else ())
        else:                                            # v2.68.0：第一段是摘要；其他每一段可以收起（⚠ 注意事項預設打開）
            self._insert_folded(blocks)
        self._put_tabs(self.text, stops)
        if not error:
            from . import textdress as TXD
            TXD.dress(self.text)
            self._fold_warnings(self.text)
        self.text.configure(state="disabled")
        self._text_err = bool(error)
        self._text_last = (head, raw, bool(error))
        if hasattr(self, "_text_summary"):
            self._update_text_summary()
            if advice and not error:
                if not self._advice_btn.winfo_manager():
                    self._advice_btn.pack(side="left", padx=(0, T.px(6)), after=self._text_title)
            elif self._advice_btn.winfo_manager():
                self._advice_btn.pack_forget()
        self._refresh_text_window()
        self._whole_lines()

    def _text_measure(self):
        """文字結果的字型量字寬（同樣的字只量一次）。"""
        import tkinter.font as tkfont
        got = self.__dict__.get("_text_font")
        name = str(self.text.cget("font"))
        if got is None or got[0] != name or got[2] != T.PX:
            got = self._text_font = (name, tkfont.Font(root=self.root, font=self.text.cget("font")), T.PX, {})
        font, box = got[1], got[3]

        def measure(t):
            if t not in box:
                if len(box) > 4000:
                    box.clear()
                box[t] = font.measure(t)
            return box[t]
        return measure

    def _tabbed(self, body, error=False):
        """文字結果 → (欄和欄之間換成定位點的字, {第幾行: 位置})；錯誤訊息、量不到字寬 → 原樣。"""
        from . import texttabs as TT
        try:
            measure = self._text_measure()
            return (body, {}) if error else TT.convert(body, measure, max(measure("  "), T.px(18)))
        except Exception:
            _swallowed()
            return body, {}

    def _put_tabs(self, text, stops=None):
        """有定位點的那幾行：照順序（放進去之後小標題會多幾個字，行數不變）設定自己那張表的位置。stops = None：和文字結果那一塊同一組（小面板）。"""
        if text is self.text:
            self._text_stops = dict(stops or {})
        stops = self.__dict__.get("_text_stops") or {} if stops is None else stops
        want = [stops[k] for k in sorted(stops)]
        kinds = sorted(set(want))
        lines = [k for k, ln in enumerate(text.get("1.0", "end-1c").split("\n"), 1) if "\t" in ln]
        for n, at in enumerate(kinds):
            text.tag_configure(f"tabs{n}", tabs=at)
        for line, at in zip(lines, want):
            text.tag_add(f"tabs{kinds.index(at)}", f"{line}.0", f"{line}.end")

    def _fold_warnings(self, t):
        """⚠ 的長說明先寫一行短的（v2.207.0，建議 6：三個問題就佔滿文字結果的一半，數字反而看不到）；點那一列（空白的地方也算）打開整句，再點收起。
        放得進一行的不收。短句在 core/brief；文字結果本身（匯出、複製整段、AI 連線）照舊是整句。"""
        from ..core import brief as BR
        import tkinter.font as tkfont
        try:
            room = t.winfo_width() - T.px(40)
            room = room if room > T.px(200) else T.px(800)              # 還沒有畫出來的時候不知道多寬
            measure = tkfont.Font(root=self.root, font=t.cget("font")).measure
            rows = t.get("1.0", "end-1c").split("\n")
        except (tk.TclError, AttributeError, ValueError):
            return
        for old in getattr(t, "_lta_warn", {}):
            t.tag_delete(f"wf{old}", f"ws{old}")
        t._lta_warn = {}
        for k, line in enumerate(rows, 1):
            short = BR.short_of(line)
            if not short or measure(line) <= room:
                continue
            opened = short in self._warn_open
            mark, base = ("▾ " if opened else "▸ "), t.tag_names(f"{k}.0")
            t.insert(f"{k}.0", mark + short, (*base, "warnextra", f"ws{k}"))
            t.tag_add(f"wf{k}", f"{k}.{len(mark + short)}", f"{k}.end")
            t.tag_add("warnline", f"{k}.0", f"{k + 1}.0")                 # 含換行：那一列右邊空白的地方也點得到
            t._lta_warn[k] = dict(short=short, full=line, open=opened)
            self._show_warning(t, k)
        t.tag_configure("warnextra", foreground=T.WARNING)
        t.tag_configure("warnline", wrap="char", lmargin2=measure("▸ "))      # 打開的整句自己換行（文字結果那一塊的表是不換行、左右捲的）
        if t._lta_warn and not getattr(t, "_lta_warn_bound", False):
            t._lta_warn_bound = True
            row = lambda e: int(t.index(f"@{e.x},{e.y}").split(".")[0])      # noqa: E731

            def up(e):
                a = getattr(t, "_lta_press", None)
                if a is None or abs(e.x - a[0]) + abs(e.y - a[1]) > T.px(5):      # 拖曳選字的不算點
                    return
                self.toggle_warning(t, row(e))
                t.after_idle(lambda: t.tag_remove("sel", "1.0", "end"))          # 很快點兩下會選到一個字
            t.tag_bind("warnline", "<Button-1>", lambda e: setattr(t, "_lta_press", (e.x, e.y)))
            t.tag_bind("warnline", "<ButtonRelease-1>", up)
            t.tag_bind("warnline", "<Button-3>", lambda e: self._warn_menu(e, t, row(e)))
            t.tag_bind("warnline", "<Enter>", lambda e: t.configure(cursor="hand2"))
            t.tag_bind("warnline", "<Leave>", lambda e: t.configure(cursor=""))

    @staticmethod
    def _show_warning(t, k):
        """第 k 行照現在開著／收著顯示：收 = 短句、開 = 整句（▸ ▾ 都留著）。"""
        w = t._lta_warn[k]
        t.tag_configure(f"wf{k}", elide="" if w["open"] else True)      # 空白 = 不管：那一段本身收起來的時候照那一段的
        t.tag_remove(f"ws{k}", f"{k}.0", f"{k}.2")
        t.tag_configure(f"ws{k}", elide=True if w["open"] else "")

    def toggle_warning(self, t, k, opened=None):
        """⚠ 那一列打開／收起（這次開軟體記得：同一個問題下次照這樣）。回傳現在有沒有打開。"""
        w = getattr(t, "_lta_warn", {}).get(k)
        if w is None:
            return None
        w["open"] = (not w["open"]) if opened is None else bool(opened)
        (self._warn_open.add if w["open"] else self._warn_open.discard)(w["short"])
        try:
            was = str(t.cget("state"))
            t.configure(state="normal")
            tags = t.tag_names(f"{k}.0")
            t.delete(f"{k}.0", f"{k}.1")
            t.insert(f"{k}.0", "▾" if w["open"] else "▸", tags)
            self._show_warning(t, k)
            t.configure(state=was)
        except tk.TclError:
            _swallowed()
        return w["open"]

    def _warn_menu(self, event, t, k):
        """⚠ 那一列按右鍵：複製整句、全部打開／收起。"""
        m = tk.Menu(self.root, tearoff=0)
        w = getattr(t, "_lta_warn", {}).get(k)
        if w is None:
            return None
        some = any(not q["open"] for q in t._lta_warn.values())
        m.add_command(label="⧉ 複製這一句（整句）", command=lambda: self.copy_text(w["full"].strip(), "已複製這一句"))
        m.add_command(label="▾ ⚠ 全部打開" if some else "▸ ⚠ 全部收起", command=lambda: [self.toggle_warning(t, k_, some) for k_ in list(t._lta_warn)])
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()
        return "break"

    @staticmethod
    def _text_plain(t):
        """文字框裡的字，不含收起來用的短句（整句只算一次）。"""
        ends = [str(x) for x in t.tag_ranges("warnextra")]
        out, at = [], "1.0"
        for a, b in zip(ends[::2], ends[1::2]):
            out.append(t.get(at, a))
            at = b
        return "".join(out) + t.get(at, "end")

    def show_advice(self):
        """「量測建議」：文字結果捲到那一段（收著就打開）；已經在那裡 → 回到最上面。回傳現在是不是停在那一段。"""
        f = next((x for x in getattr(self, "_folds", []) if x["title"] == "量測建議"), None)
        if f is None:
            return False
        if not self._text_open:
            if self._text_space_small():                       # 圖的空間不夠：用浮在圖下方的小面板
                self.show_text_peek()
                t = self._text_peek._text
                at = t.search("量測建議", "1.0", "end")
                if at:
                    t.yview(at)
                return bool(at)
            self._set_text_open(True)
        if not f["open"]:
            self.toggle_text_fold(f["k"], True)
        rng = self.text.tag_ranges(f"fh{f['k']}")
        if not rng:
            return False
        self.text.update_idletasks()
        was = self.text.index("@0,0")
        self.text.yview(rng[0])
        if self.text.index("@0,0") == was:
            self.text.yview_moveto(0.0)
            return False
        return True

    def _fold_open(self, key, default):
        v = (self.gui_settings.get("text_folds") or {}).get(key)
        return default if v is None else bool(v)

    def _insert_folded(self, blocks):
        """文字結果分段：第一段（摘要）照常；其他段的第一行當小標題（▸ / ▾，點一下收起 / 展開，依小標題記住）。"""
        t = self.text
        acc = T.ACCENTS[self.category]["text"]
        t.tag_configure("foldhdr", foreground=acc)
        t.insert("end", blocks[0] + "\n\n")
        last = len(blocks) - 1
        for k, blk in enumerate(blocks[1:], 1):
            lines = blk.split("\n")
            hdr, rest = lines[0], "\n".join(lines[1:])
            sep = "" if k == last else "\n\n"
            if not rest.strip() or not hdr.strip():
                t.insert("end", blk + sep)
                continue
            key = hdr.strip()[:24]
            opened = self._fold_open(key, key in ("量測建議", "怎麼算") or any(w in blk for w in self.FOLD_OPEN_WORDS))
            th, tb = f"fh{k}", f"fb{k}"
            t.insert("end", ("▾ " if opened else "▸ "), (th, "foldhdr"))
            t.insert("end", hdr + f"（{len(lines) - 1} 行）\n", (th, "foldhdr"))
            t.insert("end", rest, (tb,))
            t.insert("end", sep)
            t.tag_configure(tb, elide=not opened)
            t.tag_bind(th, "<Button-1>", lambda e, k_=k: self.toggle_text_fold(k_))
            t.tag_bind(th, "<Button-3>", lambda e, k_=k: self._fold_menu(e, k_))
            t.tag_bind(th, "<Enter>", lambda e: t.configure(cursor="hand2"))
            t.tag_bind(th, "<Leave>", lambda e: t.configure(cursor=""))
            self._folds.append(dict(k=k, key=key, open=opened, title=hdr.strip()))

    def _fold_menu(self, event, k):
        """文字結果小標題按右鍵：複製這一段。"""
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="⧉ 複製這一段", command=lambda: self.copy_text_section(k))
        m.add_command(label="▸ / ▾ 收起 / 展開", command=lambda: self.toggle_text_fold(k))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()
        return "break"

    def toggle_text_fold(self, k, opened=None):
        """文字結果的第 k 段收起 / 展開（記住：下次同一個小標題照這樣）。回傳現在有沒有打開。"""
        f = next((x for x in getattr(self, "_folds", []) if x["k"] == k), None)
        if f is None:
            return None
        f["open"] = (not f["open"]) if opened is None else bool(opened)
        t = self.text
        try:
            t.tag_configure(f"fb{k}", elide=not f["open"])
            rng = t.tag_ranges(f"fh{k}")
            if rng:
                t.configure(state="normal")
                t.delete(rng[0], f"{rng[0]}+1c")
                t.insert(rng[0], "▾" if f["open"] else "▸", (f"fh{k}", "foldhdr"))
                t.configure(state="disabled")
        except (tk.TclError, TypeError):
            pass
        d = dict(self.gui_settings.get("text_folds") or {})
        d[f["key"]] = f["open"]
        self.gui_settings["text_folds"] = dict(list(d.items())[-200:])
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        return f["open"]

    def show_text_window(self):
        """文字結果開在獨立視窗：不佔圖的空間（矮螢幕好用），換圖時跟著更新；再按一次叫到最前面。"""
        win = getattr(self, "_text_win", None)
        try:
            if win is not None and win.winfo_exists() not in (0, False):
                win.deiconify()
                win.lift()
                return win
        except tk.TclError:
            pass
        win = tk.Toplevel(self.root)
        win.title("文字結果 — 低溫量測分析")
        win.configure(bg=T.CARD)
        try:
            win.geometry(f"{T.px(720)}x{T.px(420)}")
        except tk.TclError:
            pass
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(bar, text="≡ 文字結果（換圖時自動更新）", bg=T.CARD, fg=T.MUTED, font=T.font(9, "bold")).pack(side="left")

        def copy_all():
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(self._text_plain(box).rstrip("\n"))
                self.status("已複製文字結果", "ok")
            except tk.TclError:
                pass
        ttk.Button(bar, text="複製全部", style="Small.TButton", command=copy_all).pack(side="right")
        frm = tk.Frame(win, bg=T.CARD)
        frm.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        box = tk.Text(frm, wrap="word", bg=T.TEXT_BG, fg=T.TEXT, bd=0, highlightthickness=1,
                      highlightbackground=T.BORDER, padx=T.px(10), pady=T.px(8))
        from . import textdress as TXD
        TXD.setup(box, T.ACCENTS[self.category]["text"])
        ys = ttk.Scrollbar(frm, orient="vertical", command=box.yview)
        from . import edges as EDG
        EDG.attach(box, ys.set, sticky=True)
        box.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        box.tag_configure("head", foreground=T.ACCENTS[self.category]["text"], font=(T.FONT_FAMILY, 10, "bold"))
        box.tag_configure("err", foreground=T.ERROR)
        self._text_win, self._text_win_box = win, box
        win.protocol("WM_DELETE_WINDOW", lambda: (win.destroy(), setattr(self, "_text_win", None)))
        win.bind("<Escape>", lambda e: (win.destroy(), setattr(self, "_text_win", None)))
        self._refresh_text_window()
        return win

    def _refresh_text_window(self):
        win = getattr(self, "_text_win", None)
        if win is None:
            return
        try:
            if win.winfo_exists() in (0, False):
                self._text_win = None
                return
            head, body, err = getattr(self, "_text_last", ("", "", False))
            box = self._text_win_box
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("end", head + "\n", ("head",))
            body, stops = self._tabbed(body, err)
            box.insert("end", body, ("err",) if err else ())
            self._put_tabs(box, stops)
            if not err:
                from . import textdress as TXD
                TXD.dress(box)
                self._fold_warnings(box)
            box.configure(state="disabled")
        except tk.TclError:
            self._text_win = None

    @staticmethod
    def _cheats():
        from . import cheatsheet
        return cheatsheet

    def _key_cheatsheet(self, event=None):
        if self._focus_is_text():
            return None
        self._cheats().show_shortcuts(self)
        return "break"

    def open_plugin_dir(self):
        """開啟外部擴充資料夾（沒有就建立）：自己加的分析放這裡，自動更新不會蓋掉。"""
        from ..core.registry import plugin_dir
        d = plugin_dir()
        os.makedirs(d, exist_ok=True)
        self._open_path(d)
        self.status(f"外部擴充資料夾：{d}（放好 .py 後重新開軟體）", "info")

    def _plugin_notice(self):
        """外部擴充資料夾（plugin_dir()）裡有載入失敗的 .py：狀態列說哪一個、什麼錯（詳細寫進記錄檔）。"""
        from ..core import registry as RG
        if not RG.PLUGIN_ERRORS:
            return
        for name, err in RG.PLUGIN_ERRORS:
            print(f"外部擴充 {name} 載入失敗：{err}", file=sys.stderr)
        name, err = RG.PLUGIN_ERRORS[0]
        more = f"（還有 {len(RG.PLUGIN_ERRORS) - 1} 個）" if len(RG.PLUGIN_ERRORS) > 1 else ""
        try:
            self.status(f"外部擴充 {name} 載入失敗{more}：{err[:120]}　其他功能照常（擴充資料夾：{RG.plugin_dir()}）", "warn")
        except Exception:
            _swallowed()

    def status(self, msg, kind="info"):
        self.status_var.set(msg)
        log = getattr(self, "_status_log", None)
        if log is not None and msg and (not log or log[-1][1] != msg):
            log.append((time.time(), str(msg), kind))
            del log[:-80]
        try:
            self.status_dot.configure(fg={"ok": T.SUCCESS, "error": T.ERROR, "warn": T.WARNING,
                                          "busy": T.WARNING}.get(kind, T.FAINT))
        except tk.TclError:                               # v2.119.0：狀態列正在重建 / 已經關掉：字照記，燈不換（不能讓呼叫的人出錯）
            _swallowed()
            return
        isl = getattr(self, "island", None)               # v2.115.0：動態島（每次重畫的「完成：…」不顯示，太吵）
        if isl is not None and msg and kind in ("ok", "warn", "error") and island_worthy(msg):
            isl.show(island_text(msg, kind), kind)

ISLAND_SKIP = ("完成：",)          # 每次重畫都會出現的：不放上動態島


def island_worthy(msg):
    """這句狀態列的話要不要放上動態島。"""
    return not str(msg).startswith(ISLAND_SKIP)


def island_text(msg, kind="ok"):
    """動態島上的字：只留第一句（「（」「；」「。」「　」之前），前面補 ✓ / ⚠ / ✗。完整的在狀態列。"""
    import re as _re
    s = _re.split(r"[（；。\n　]", str(msg).strip(), maxsplit=1)[0].strip() or str(msg).strip()
    mark = {"ok": "✓", "warn": "⚠", "error": "✗"}.get(kind, "")
    if mark and not s.startswith(("✓", "⚠", "✗", "✔", "✘")):
        s = f"{mark} {s}"
    return s


# ---- Yeep Hub 共用的外觀（v2.55.0，yeep-core yeepmsg prefs.json）----
SHARED_DARK_BASE = "#151a24"     # 跟著 Yeep Hub 的深色：很深的基準色 → derive_theme 自動切成深色版面
SHARED_LIGHT_BASE = "#e9eef0"    # 跟著淺色、而自己選的是深色時：用預設的「液氦」
_LOOK = {"t": None, "theme": None, "font_scale": None}


def shared_prefs():
    """Yeep Hub「其他軟體跟著 Yeep Hub 的外觀」開著時的共用設定 {theme, font_scale, t}；沒開 → {}。
    自我測試（沒設 YEEPHUB_STATUS_DIR）不讀，免得讀到這台電腦真的設定。"""
    if os.environ.get("LTA_SELFTEST") and not os.environ.get("YEEPHUB_STATUS_DIR"):
        return {}
    try:
        from ..core import yeepmsg
        return yeepmsg.read_prefs()
    except Exception:
        return {}


def look_settings(cfg, prefs):
    """自己的設定 → 這次要套用的設定（不改存檔的設定）：共用的深淺色和自己選的不一樣才換基準色；字大小乘上去。"""
    out = dict(cfg or {})
    theme = prefs.get("theme")
    if theme in ("dark", "light"):
        dark_now = bool(T.theme_palette(cfg)["dark"])
        if theme == "dark" and not dark_now:
            from .colors import LOOK_DARK
            out["theme_base"] = LOOK_DARK if "GOLD" in T.theme_palette(cfg) else SHARED_DARK_BASE
        elif theme == "light" and dark_now:
            out["theme_base"] = SHARED_LIGHT_BASE
    return out


def apply_look(root, cfg):
    """介面大小＋配色：自己的設定，Yeep Hub 開了共用外觀就照它（深淺色、字大小）。回傳套用的共用設定（沒有 = {}）。"""
    prefs = shared_prefs()
    T.apply_scaling(root, cfg.get("ui_scale", "auto"))
    fs = prefs.get("font_scale")
    if fs and abs(float(fs) - 1.0) > 1e-6:
        T.apply_scaling(root, round(T.UI_FACTOR * float(fs), 3))
    T.apply_theme(look_settings(cfg, prefs))
    _LOOK.update(t=prefs.get("t"), theme=prefs.get("theme"), font_scale=prefs.get("font_scale"))
    return prefs


SWITCH_S = 0.0005            # 執行緒換手的間隔（Python 預設 0.005 秒）


def prepare(root):
    """字型、ttk 與 matplotlib 樣式（建立 App 之前呼叫一次）。"""
    # v2.165.0（使用者 2026-12-26：資料多了會卡）：背景在算東西時，介面每叫 Tk 一次都要排隊等背景讓出來，最久等一個換手間隔。
    # 重填 280 列的清單要叫一千多次：背景在做純 Python 運算時從 0.06 秒變成 3.5 秒；間隔改短後 0.3 秒左右，背景讀檔的速度量不出差別。
    sys.setswitchinterval(SWITCH_S)
    try:
        from tkinter import font as tkfont
        T.pick_fonts(tkfont)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=T.FONT_FAMILY, size=10)
    except Exception:
        _swallowed()
    cfg = ST.load_settings()
    apply_look(root, cfg)                   # 介面大小、配色（使用者選的＋Yeep Hub 共用的外觀）
    T.apply_mpl_style()
    try:                                    # v2.83.0：彩色 emoji → 單色字形（⚙ 設定 →「外觀」可以換回 emoji；自我測試照原本的文字）
        from . import monoicons as _MI
        mono_ = _MI.install(bool(cfg.get("mono_icons", not os.environ.get("LTA_SELFTEST"))))
        _MI.DRAWN["on"] = bool(mono_ and cfg.get("fx", True))      # v2.141.0：自己畫的一整套圖示
    except Exception:
        _swallowed()
    try:                                    # v2.166.0：中文照排版的規矩換行（英文字、數字不切開，句號不跑到下一行）；視窗的標題列跟著配色
        from . import winlook as _WL, wrapfix as _WF
        _WF.install(True)
        _WL.install(root)
    except Exception:
        _swallowed()
    from .widgets import install_cursor_end, install_heads, install_no_wheel_change, install_unique_callbacks, install_wide_combo
    from ..core import keyclick, tkgc
    tkgc.install()                          # Tk 的變數、圖在背景執行緒被回收時不停下來等（會互等卡死）
    keyclick.install(root, color=lambda: T.ACCENTS["1D"]["main"])      # 拼出來的「可以點的方塊」也能用 Tab 走到、Enter 點（v2.215.0）
    install_unique_callbacks()              # 關掉的元件留下的計時器不會叫到別的函式
    install_heads(root)                     # 表格的標題跟著那一欄靠左、靠右
    install_wide_combo(root)                # 下拉選單的選項太長時，清單自己加寬
    from .textdress import install_chosen
    install_chosen(root)                    # 選好的那一項比格子長：寫重點加「…」（v2.218.0）
    install_cursor_end(root)                # 每個文字輸入框：點進去游標放在文字最後
    from .widgets import install_number_nudge
    install_number_nudge(root)              # v2.105.0：數字輸入框 ↑ ↓ 調最後一位數（Shift 十格）
    install_no_wheel_change(root)           # 下拉選單、數字框：滾輪不換選項，照樣捲動參數區（使用者 2026-12-16）


def run_gui(db_path=None):
    """舊的進入點：改由軟體啟動器開啟（含載入畫面）。"""
    from .launcher import main
    return main(db_path)
