"""低溫量測分析介面（Tkinter）。

    python -m lta gui [db 路徑]

版面：
  頂部       資料庫選擇、重新整理、自動更新
  左欄       1D / 2D 切換 → 功能卡片清單（依分組）
  中欄       run 清單（篩選、多選、排序）→ 參數 → 繪圖 / 存圖 / 匯出
  右欄       圖（工具列、滑鼠讀值、點擊切線）→ 文字結果
"""
from __future__ import annotations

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

from ..core.db import QDB, compute_ranges
from ..core.cache import RunCache
from ..core import sysinfo
from ..core.common import fmt_T, safe_name, ensure_dir
from ..core import measurement as M
from ..core import pipeline as PL
from ..core import snapshot as SNP
from ..core.measurement import MODES, CONDITIONS
from ..core.registry import load_analyses, Item, Drag, P, group_params
from ..batch.runner import load_settings, TOOL_ROOT
from ..catalog import find_dbs, db_mtime
from .hover import Hover
from . import theme as T
from . import style as ST
from .colors import parse_color, mix, rgb_text
import json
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
            w.configure(image="", text=g, font=T.font(12), fg=T.MUTED, bg=T.CARD, activebackground=T.HOVER,
                        activeforeground=T.TEXT, width=2, padx=0, pady=0)
            if w.winfo_class() == "Checkbutton":
                w.configure(selectcolor=T.ACCENTS["1D"]["soft"], indicatoron=False)
            w._lta_glyph = g
            if hasattr(w, "_image_file"):                # 換 DPI 時 matplotlib 不會再把圖示換回來
                try:
                    del w._image_file
                except AttributeError:
                    pass
            n += 1
        except (tk.TclError, AttributeError):
            continue
    return n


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

    def home(self, *args):
        self._on_home()
from .widgets import card, section_title, Chip, ChipBar, ChoiceBar, ScrollFrame, Segmented, FeatureList, Paned, Tooltip, Flow, notes_dialog, RowTip, scroll_dialog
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
    if getattr(target, "name", "") == "3d":                    # 3D 圖：整個立方體放大 / 縮小
        z = getattr(target, "_lta_zoom", 1.0) / f
        z = min(max(z, 0.3), 5.0)
        target._lta_zoom = z
        try:
            target.set_box_aspect(None, zoom=z)
        except Exception:
            pass
        canvas.draw_idle()
        return "break"
    try:
        if toolbar is not None:
            toolbar.push_current()
    except Exception:
        pass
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
        pass


class SmoothCanvas(FigureCanvasTkAgg):
    """拉動視窗、分隔線時，等停下來 0.15 秒才重畫圖（不會每移動一點就整張重畫而卡頓）。"""
    _resize_job = None

    def resize(self, event):
        w = self.get_tk_widget()
        if self._resize_job is not None:
            try:
                w.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = w.after(150, lambda e=event: self._do_resize(e))

    def _do_resize(self, event):
        self._resize_job = None
        try:
            FigureCanvasTkAgg.resize(self, event)
        except Exception:
            pass

LEGENDS = ["溫度 (run)", "溫度", "run", "實驗描述"]
CMAP_CHOICES = ["自動", "turbo", "viridis", "plasma", "coolwarm", "tab10", "tab20", "jet"]
SORTS = ["溫度", "run"]
STACK_DIRS = ["由低溫往上", "由高溫往上"]
CATS = ["1D", "2D"]
ASSETS = os.path.join(TOOL_ROOT, "assets")


class _Cancelled(Exception):
    """背景計算已經過時（參數又改了），停止。"""



# v2.68.0：步驟列什麼時候打 ✓（干涉圖案：① 有描到邊、② 看過每一筆、③ 算出 ΔB、④ 疊過圖）
STEP_DONE_TIP = {"①": "描到邊界（至少一邊有 Ic）", "②": "在這一步看過每一筆（選好幾筆時是選的每一筆）",
                 "③": "算出週期 ΔB", "④": "兩筆以上疊在一起"}

class App:
    UPDATE_INTERVAL_MS = 30 * 60 * 1000      # 執行中每 30 分鐘檢查一次新版本

    def __init__(self, root, db_path=None, restore=None, open_run=None, open_problem="", open_request=None):
        self.root = root
        self._dead = False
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
        self._layout_memo = {}                # 圖的結構 → 上次完整排版的子圖位置（快速預覽用）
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
        self._eraser_on = False         # v2.72.0「⌫ 橡皮擦」：開著時點圖 = 拿掉最近的原始點（core/spikes.py）
        self._symbols = {}              # 這個資料庫自訂的軸名稱：參數名稱 -> 符號（例如 appl_voltage -> V_ds）
        self.run_labels = {}            # 這個資料庫自訂的圖例名稱：run_id -> 文字（所有圖都用）
        self._snap_col_vals = {}        # run 清單「ⓘ 儀器設定」那一欄的值（背景讀）
        self._param_conds = None
        self.gui_settings = ST.load_settings()
        self._default_ui_mode()                           # v2.78.0：🔰 簡單 / 🧰 完整（一開始就要知道，按鈕照它排）
        self._migrate_clean_ui()
        from ..core import registry as _RG
        _RG.HIDDEN_PARAMS.clear()                # 右鍵隱藏的選項（例如「扣背景」）：所有分析頁都不顯示、當作預設值
        _RG.HIDDEN_PARAMS.update(self.gui_settings.get("hidden_params") or [])
        self.cache = RunCache(self._cache_budget())
        self._thumb_png = {}            # (run_id, 點數) -> 縮圖 PNG（背景算好的）
        self._thumb_busy = set()
        self._apply_lite_rc()
        self.plot_style = {**ST.DEFAULT_STYLE, **self.gui_settings.get("style", {})}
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
        if restore:
            self._load_feature_list()
        else:
            # 左欄的功能卡、參數區（含說明卡）在視窗出現之後才補上：先讓使用者看到畫面（啟動快約 0.5 秒）
            root.after(1, self._load_feature_list)
        self._welcome()
        root.after(200, self._poll_queue)
        root.after(4000, self._setup_yeep_links)
        root.after(6000, self._sweep_temp)                 # 清掉以前當掉 / 測試中斷留下的暫存（超過兩天的 lta_*）
        root.after(5000, self._net_start)                  # 狀態列的網路狀態：開軟體時看一次（離線模式不連網）
        root.after(10000, self._auto_update)
        root.after(self.live_s() * 1000, self._live_loop)        # 量測中自動更新：每幾秒看一次資料庫（⚙ 設定可以改）
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._init_usage()
        if restore:
            self._restore(restore)
        else:
            if self.gui_settings.get("auto_update_check", True):
                root.after(3000, self.check_update)
            if db_path:
                self.open_db(db_path)
            self._scan_dbs(open_newest=not db_path)
        root.after(self.UPDATE_INTERVAL_MS, self._periodic_update_check)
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
            for cls in ("TButton", "Button", "TCheckbutton", "Label"):
                self.root.bind_class(cls, "<ButtonRelease-1>", self._count_click, add="+")
        except Exception:
            pass
        self.root.after(60000, self._save_usage_loop)
        if not self.gui_settings.get("intro_seen") and not os.environ.get("LTA_SELFTEST"):
            self.root.after(2500, self.show_intro_tour)          # 第一次開：30 秒的小導覽（看過就不再跳）

    INTRO_TOUR = [
        ("🗺 功能地圖（F1）", "按 F1，說明中心最上面的「🗺 功能地圖」照主視窗由上往下、由左往右列出每一區有什麼；"
                           "藍字點了直接帶你過去，「👁 指給我看」閃那一區。", "map"),
        ("🔍 我想要…（Ctrl+K）", "打幾個字找功能、按鈕、參數（口語、英文、打錯一個字也可以）：Enter 直接做，"
                              "Shift+Enter 只帶你過去閃一下。常用的會排到最上面。", "palette"),
        ("❓ 這是什麼？（Shift+F1）", "按 Shift+F1 再點畫面上任何地方：說那一區叫什麼、點到的是什麼、可以怎麼改。", "whatis"),
    ]

    def show_intro_tour(self, step=0):
        """第一次開軟體：三張小卡（功能地圖、Ctrl+K、這是什麼），每張有「試試看」；「知道了」就不再跳。回傳視窗。"""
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
                pass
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
            pass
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
        try:
            self.usage.save()
        except Exception:
            pass
        try:
            self.root.after(60000, self._save_usage_loop)
        except Exception:
            pass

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
        self._save_per_run()
        for job in (self._plot_job, self._restyle_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        state = dict(db=self.db.path if self.db else None, cache=self.cache, category=self.category,
                     current={c: a.name for c, a in self.current.items()},
                     selection=list(self.tree.selection()), filters=dict(self._filters),
                     filter=self.filter_var.get(), db_paths=dict(self._db_paths),
                     update_info=self._update_info, prompted=self._prompted_version,
                     history=(self._history, self._redo), cond=dict(self.cond), probe=self.probe)
        self._save_sash()
        self._dead = True
        self._gen += 1
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        apply_look(self.root, self.gui_settings)          # 自己的設定＋（有的話）Yeep Hub 共用的外觀
        T.apply_mpl_style()
        self.root.configure(bg=T.BG)
        return App(self.root, restore=state)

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
        self._build_header()
        body = tk.Frame(self.root, bg=T.BG)
        body.pack(fill="both", expand=True, padx=10, pady=(10, 6))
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
        self._left_inner = left
        left._lta_region = "left"
        self._build_left(left)
        self._build_middle(mid)
        self._build_right(right)
        self._build_status()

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
        self.root.bind("<Control-S>", lambda e: self.edit_export())     # Ctrl+Shift+S：改大小再存
        self.root.bind("<Control-k>", lambda e: (self._guide().CommandPalette(self), "break")[1])
        self.root.bind("<F1>", lambda e: (self._guide().HelpCenter(self, ("feature", self.current[self.category].name)),
                                          "break")[1])
        self.root.bind("<Shift-F1>", lambda e: (self._guide().WhatIs(self), "break")[1])     # v2.67.0：這是什麼？
        self.root.bind("<Control-K>", lambda e: (self._guide().CommandPalette(self), "break")[1])
        self.root.bind("<Delete>", self._delete_cut, add="+")
        self.root.bind("<BackSpace>", self._delete_cut, add="+")
        self.root.bind("<F11>", self.toggle_focus)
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
        for _k in ("<Return>", "<KP_Enter>", "<Escape>"):          # v2.73.0：⌫ 橡皮擦選好的點按 Enter 套用、Esc 取消
            self.root.bind(_k, self._eraser_key, add="+")
        self.root.bind("<Control-y>", self.redo)
        self.root.bind("<Control-Z>", self.redo)
        self.root.bind("<Return>", lambda e: None if isinstance(e.widget, (tk.Entry, ttk.Entry)) else self.plot())

    def _build_header(self):
        h = tk.Frame(self.root, bg=T.HEADER, height=T.px(64))
        h.pack(fill="x")
        h._lta_region = "header"                         # v2.67.0：區域（helptext.REGIONS；F1 功能地圖、盤點表）
        self._header = h
        if T.header_is_light():                          # v2.76.0：白色標題列下面一條細線（不用整塊深色分開）
            self._header_line = tk.Frame(self.root, bg=T.BORDER, height=1)
            self._header_line.pack(fill="x")
        logo = tk.Frame(h, bg=T.HEADER)
        logo.pack(side="left", padx=(16, 24), pady=8)
        self.logo_mark = tk.Label(logo, text="◢", bg=T.HEADER, fg=T.ACCENTS["1D"]["main"],
                                  font=T.font(22, "bold"))
        try:                                   # 有圖示檔就用圖示
            self._logo_img = tk.PhotoImage(file=os.path.join(ASSETS, "icon_40.png"))
            self.logo_mark.configure(image=self._logo_img, text="")
        except Exception:
            pass
        self.logo_mark.pack(side="left", padx=(0, 10))
        tf = tk.Frame(logo, bg=T.HEADER)
        tf.pack(side="left")
        tk.Label(tf, text="低溫量測分析", bg=T.HEADER, fg=T.HEADER_TEXT, font=T.font(15, "bold")).pack(anchor="w")
        sub = tk.Frame(tf, bg=T.HEADER)
        sub.pack(anchor="w")
        tk.Label(sub, text="Low-Temperature Analysis", bg=T.HEADER, fg=T.HEADER_MUTED,
                 font=T.font(9)).pack(side="left")
        from .. import __version__
        self.version_badge = tk.Label(sub, text=f"v{__version__}", bg=T.HEADER_2, fg=T.HEADER_MUTED,
                                      font=T.font(8, "bold"), padx=6, cursor="hand2")
        self.version_badge.pack(side="left", padx=(8, 0))
        self.version_badge.bind("<Button-1>", lambda e: self._badge_click())
        self._running_version = __version__

        right = tk.Frame(h, bg=T.HEADER)
        right.pack(side="left", fill="x", expand=True, pady=12, padx=(0, 16))
        tk.Label(right, text="資料庫", bg=T.HEADER, fg=T.HEADER_MUTED, font=T.font(10)).pack(side="left", padx=(0, 8))
        self.db_var = tk.StringVar()
        self.db_combo = ttk.Combobox(right, textvariable=self.db_var, state="readonly", font=T.font(10))
        self.db_combo.pack(side="left", fill="x", expand=True, ipady=2)
        self.db_combo.bind("<<ComboboxSelected>>", lambda e: self.open_db(self._db_paths.get(self.db_var.get())))
        Tooltip(self.db_combo, lambda: (self._db_paths.get(self.db_var.get()) or (self.db.path if self.db else ""))
                or "還沒開啟資料庫")
        self._build_find_box(right)                     # v2.76.0：🔍 找功能（Ctrl+K 的搜尋框直接放在上面，看得到）
        self._mode_btn = ttk.Button(right, text="🔰 簡單" if self.ui_simple() else "🧰 完整", style="Header.TButton",
                                    command=lambda: self.set_ui_mode("完整" if self.ui_simple() else "簡單"))
        self._mode_btn.pack(side="left", padx=(8, 0))
        Tooltip(self._mode_btn, "🔰 簡單：圖上方只留常用的按鈕、參數只顯示常用的（其他在「⋯ 更多」、進階設定），第一次用的人看得懂；"
                                "🧰 完整：全部的按鈕和參數。點一下切換（記住）")
        ttk.Button(right, text="▤ 開啟檔案", style="Header.TButton", command=self._browse_db).pack(side="left", padx=(8, 4))
        ttk.Button(right, text="⟳ 重新整理", style="Header.TButton", command=self.refresh).pack(side="left", padx=4)
        self.tools_btn = ttk.Button(right, text="▾ 工具", style="Header.TButton",
                                    command=lambda: self._tools_menu(self.tools_btn))
        self.tools_btn.pack(side="left", padx=4)
        self.help_btn = ttk.Button(right, text="📘 說明", style="Header.TButton",
                                   command=lambda: self._guide().help_menu(self, self.help_btn))
        self.help_btn.pack(side="left", padx=4)
        ttk.Button(right, text="⚙ 設定", style="Header.TButton", command=self.open_settings).pack(side="left", padx=4)
        self.update_btn = ttk.Button(right, text="⬆ 有新版本", style="Accent.TButton",
                                     command=lambda: self._prompt_update(self._update_info))
        self._update_info = None
        self._prompted_version = None
        self.auto_var = tk.BooleanVar(value=True)
        acb = tk.Checkbutton(right, text="量測中自動更新", variable=self.auto_var, bg=T.HEADER, fg=T.HEADER_TEXT,
                             selectcolor=T.HEADER_2, activebackground=T.HEADER, activeforeground=T.HEADER_TEXT,
                             font=T.font(10), bd=0, highlightthickness=0, command=self._update_live_badge)
        acb.pack(side="left", padx=(10, 0))
        acb.bind("<Button-3>", lambda e: self._live_menu(e.x_root, e.y_root))
        acb.bind("<Button-2>", lambda e: self._live_menu(e.x_root, e.y_root))
        Tooltip(acb, lambda: f"量測中自動更新：每 {self.live_s()} 秒看一次資料庫有沒有新的點，有就重新讀、重畫；"
                             "正在量的那筆在圖的左上角標「● 量測中…」。按右鍵（或 ⚙ 設定 →「資料與輸出」）改成幾秒看一次")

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
            pass
        return True

    # ---------------------------------------------------------------- 🔰 簡單 / 🧰 完整（v2.78.0）
    def ui_simple(self):
        """簡單模式：一般人、第一次用的人（使用者 2026-12-18：一般人也要一目瞭然）。
        圖上方只留圖的設定以外的 ⧉ 複製圖 ＋ ⋯ 更多、不顯示「＋ 輔助」、參數只顯示常用的（進階設定收起來）。
        完整模式 = 原本的全部。"""
        return (getattr(self, "gui_settings", None) or {}).get("ui_mode") == "簡單"

    def set_ui_mode(self, mode):
        mode = "簡單" if mode == "簡單" else "完整"
        self.gui_settings["ui_mode"] = mode
        ST.save_settings(self.gui_settings)
        self._adv_session = set()
        self._apply_ui_mode()
        self.status("🔰 簡單模式：只留常用的按鈕和參數（其他在「⋯ 更多」、進階設定）" if mode == "簡單"
                    else "🧰 完整模式：全部的按鈕和參數", "info")
        return mode

    def _apply_ui_mode(self):
        simple = self.ui_simple()
        try:
            self._mode_btn.configure(text="🔰 簡單" if simple else "🧰 完整")
        except (tk.TclError, AttributeError):
            pass
        if hasattr(self, "_icon_btns"):
            self._apply_overflow()
        try:
            self._relayout_head()
            self._apply_adv()
        except (tk.TclError, AttributeError):
            pass

    def _default_ui_mode(self):
        """第一次打開（設定是空的）→ 簡單；已經在用的人 → 完整（照舊）；自我測試 → 完整。"""
        g = self.gui_settings
        if g.get("ui_mode") in ("簡單", "完整"):
            return g["ui_mode"]
        fresh = len([k for k in g if not str(k).startswith("ui_")]) <= 2 and not os.environ.get("LTA_SELFTEST")
        g["ui_mode"] = "簡單" if fresh else "完整"
        return g["ui_mode"]

    FIND_HINT = "🔍 找功能、設定…（Ctrl+K）"

    def _build_find_box(self, parent):
        """標題列的「🔍 找功能」搜尋框（使用者 2026-12-18：功能放在哪，使用者也要能用關鍵字找到）。
        點進去或打字 → 打開 Ctrl+K「我想要…」，打的字帶過去；結果每一項都寫「在：哪一區 › 哪個按鈕」，Shift+Enter 閃一下在哪裡。"""
        var = tk.StringVar(value=self.FIND_HINT)
        # readonly：只是看起來像搜尋框，點了 / 打字都是打開 Ctrl+K（字不會打在這裡；也就沒有游標位置的問題）
        e = ttk.Entry(parent, textvariable=var, width=22, style="Find.TEntry", font=T.font(10), state="readonly",
                      cursor="xterm")
        e.pack(side="left", padx=(10, 0), ipady=1)
        self.find_entry, self._find_var = e, var

        def open_with(text=""):
            var.set(self.FIND_HINT)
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
            tk.Label(parent, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"),
                     anchor="w").pack(fill="x", pady=(top, 2))
        hr = tk.Frame(parent, bg=T.CARD)
        hr.pack(fill="x", pady=(0, 2))
        tk.Label(hr, text="① 量測方式", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w").pack(side="left")
        b = ttk.Button(hr, text="◂ 縮成圖示", style="Small.TButton", command=self.toggle_left_rail)
        b.pack(side="right")
        Tooltip(b, "熟悉之後可以把左欄縮成一排圖示（滑鼠停在圖示上看名稱），中間和右邊就有更多空間")
        self._rail = tk.Frame(parent, bg=T.CARD)          # 縮成圖示時顯示的那一排（平常不顯示）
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
        tk.Label(parent, text="③ 分析功能", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"),
                 anchor="w").pack(fill="x", pady=(12, 0))
        tk.Label(parent, text="常用在上面；變淡的功能不支援目前選取的資料", bg=T.CARD, fg=T.FAINT,
                 font=T.font(8), anchor="w").pack(fill="x")
        sf = ScrollFrame(parent)
        sf.pack(fill="both", expand=True, pady=(2, 0))
        self.features = FeatureList(sf.body, self._on_feature)
        self.features.pack(fill="both", expand=True)
        self._feature_scroll = sf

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
        want = int(W * self.PLOT_MIN_FRAC)
        done = ""
        if W - b < want and not self._left_rail and not self.gui_settings.get("left_rail"):
            self._set_left_rail(True)                     # 1) 左欄縮成圖示
            self._auto_rail = True
            done = "rail"
            try:
                self.root.update_idletasks()
                a, b = self._main_paned.get_sash(0), self._main_paned.get_sash(1)
            except (tk.TclError, TypeError):
                return done
        elif (getattr(self, "_auto_rail", False) and self._left_rail
              and W - b - (getattr(self, "_left_width", None) or T.px(300)) + T.px(66) >= want):
            self._auto_rail = False                       # 視窗夠寬了：展開回來
            self._set_left_rail(False)
            return "unrail"
        if a and b and W - b < want:                      # 2) 中欄變窄（至少留 380）
            nb = max(a + T.px(380), W - want)
            if nb < b:
                self._main_paned.set_sash(1, nb)
                done = (done + "+mid") if done else "mid"
        if done:
            self.status("視窗比較窄：左欄先縮成圖示、中欄變窄，圖至少佔一半寬度（⚙ 設定 →「外觀」可以關掉；視窗變寬會展開回來）", "info")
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
            width = T.px(66)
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

    def _fill_rail(self):
        if not getattr(self, "_left_rail", False) or not hasattr(self, "features"):
            return
        r = self._rail
        for w in r.winfo_children():
            w.destroy()
        acc = T.ACCENTS.get(self.category, T.ACCENTS["1D"])

        def icon(master, text, tip, cmd, on=False, dim=False, size=14):
            w = tk.Label(master, text=text, bg=acc["soft"] if on else T.CARD,
                         fg=T.BORDER if dim else (acc["text"] if on else acc["main"]),
                         font=T.font(size, "bold"), width=3, pady=3, cursor="hand2")
            w.pack(fill="x", pady=1)
            w.bind("<Button-1>", lambda e: cmd())
            Tooltip(w, tip)
            return w
        icon(r, "»", "展開左欄（量測方式、圖的種類、功能清單）", self.toggle_left_rail, size=12)
        pr = getattr(self, "probe", "4")
        icon(r, "4P" if pr == "4" else "2P",
             f"量測方式：{'4 點（給 I 量 V）' if pr == '4' else '2 點（給 V 量 I）'}，點一下切換",
             lambda: self.probe_bar.select("2" if self.probe == "4" else "4"), size=10)
        cur = self._current_kind()
        for key, title, _a in self.KINDS:
            item = getattr(self.kind_bar, "items", {}).get(key) or {}
            if not item.get("visible", True):
                continue
            icon(r, {"1D": "∿", "2D:field": "⊗", "2D:gate": "⚡", "2D:dualgate": "⚡²", "2D:none": "○"}[key], f"圖的種類：{title}",
                 lambda k=key: self.kind_bar.select(k), on=key == cur, dim=bool(item.get("dim")), size=12)
        tk.Frame(r, bg=T.BORDER, height=1).pack(fill="x", pady=4)
        sf = ScrollFrame(r)
        sf.pack(fill="both", expand=True)
        cards = getattr(self.features, "cards", {}) or {}
        for a in self._feature_items():
            c = cards.get(a.name) or {}
            icon(sf.body, a.icon, f"{a.title(self.probe)}\n{(a.help or '').split('。')[0]}",
                 lambda n=a.name: self.features.select(n), on=a.name == self.features.selected,
                 dim=not c.get("enabled", True))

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
        self._mid_btns = {}

        def big_btn(parent, key):                    # v2.80.0：⇱ 放大（清單或參數用整個中欄）
            lb = tk.Label(parent, text="⇱ 放大", bg=T.CARD, fg=T.FAINT, font=T.font(8), cursor="hand2")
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
        Tooltip(self.count_chip, lambda: "點一下回到全部的 run" if getattr(self, "_only_sel", None) is not None else
                "點一下「只看選取」：清單只列選取的 run，檢查有沒有選錯（取消選取的還留著，可以再選回來）")
        self._list_head = row
        fr = tk.Frame(data, bg=T.CARD)
        fr.pack(fill="x", pady=(8, 2))
        tk.Label(fr, text="⌕", bg=T.CARD, fg=T.MUTED, font=T.font(10)).pack(side="left")
        self.filter_var = tk.StringVar()
        self._filter_entry = ttk.Entry(fr, textvariable=self.filter_var)
        self._filter_entry.pack(side="left", fill="x", expand=True, padx=(4, 0))
        search_tip = ("搜尋的寫法：\n"
                      "・文字：名稱裡有這段字，例如 T_1.6K、I+_38、By\n"
                      "・104-116：run 範圍\n"
                      "・BG=20、BG=-20..20、BG=-20~0、TG=..0、TG=500mV：名稱裡的閘極電壓（單位自動換算）\n"
                      "・T=1..2、T=40..60mK：溫度範圍\n"
                      "・好幾個條件用空白分開 = 全部都要符合\n"
                      "・按 ↓ 叫出最近用過的搜尋（按 Enter 或離開搜尋框時記住）")
        Tooltip(self._filter_entry, search_tip)
        self.filter_var.trace_add("write", lambda *a: (self._fill_tree(), self._check_search()))
        self._filter_entry.bind("<Down>", lambda e: (self.show_search_history(), "break")[1])
        self._filter_entry.bind("<Return>", lambda e: self._remember_search())
        self._filter_entry.bind("<KP_Enter>", lambda e: self._remember_search())
        self._filter_entry.bind("<FocusOut>", lambda e: self._remember_search(), add="+")
        # ⭐ / ✗：挑資料用（點清單最左邊那格、或選好後按 S / X）；只看 ⭐、藏起 ✗
        self.only_star_var = tk.BooleanVar(value=False)
        self.hide_x_var = tk.BooleanVar(value=False)
        b = ttk.Checkbutton(fr, text="只看 ⭐", variable=self.only_star_var, command=self._on_mark_filter)
        b.pack(side="left", padx=(6, 0))
        Tooltip(b, "只列出標了 ⭐ 的 run（點清單最左邊那格，或選好後按 S 標星號）")
        b = ttk.Checkbutton(fr, text="藏 ✗", variable=self.hide_x_var, command=self._on_mark_filter)
        b.pack(side="left", padx=(4, 0))
        self._date_filter = None                         # v2.77.0：📅 只看某幾天（大的資料庫一開只列最近 7 天）
        self._date_btn = ttk.Button(fr, text="📅", style="Small.TButton", width=0, command=self.date_menu)
        self._date_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._date_btn, lambda: "📅 只看某幾天量的：今天、最近 3 / 7 天、某一天（每天有幾筆）。"
                                        f"超過 {self.BIG_DB} 筆的大資料庫一開只列最近 7 天，背景也只先讀那幾天的資料。目前："
                                        + self.date_filter_text())
        self.dir_var = tk.StringVar(value=self.DIR_FILTERS[0])     # 只看 B⊥ / 只看 B∥（有 x/y/z 磁場的資料庫才出現）
        self._dir_cb = ttk.Combobox(fr, textvariable=self.dir_var, values=list(self.DIR_FILTERS), state="readonly",
                                    width=8, font=T.font(9))
        self._dir_cb.bind("<<ComboboxSelected>>", lambda e: self._fill_tree())
        Tooltip(self._dir_cb, lambda: "磁場方向：只看垂直樣品（B⊥，out-of-plane）或只看平行樣品（B∥，in-plane）的量測；"
                                      f"依樣品的 holder（目前 {self.holder()}，有分段時照每一段）。沒有 x / y / z 磁場的 run 會藏起來")
        Tooltip(b, "藏起打 ✗ 的 run（壞掉、中斷、不要的量測；選好後按 X 打叉）")
        # 只放最常用的兩個例子（1366 寬也放得下）；其他寫法在滑鼠提示，太窄時換行而不是被切掉
        self._search_ex_text = "例：T_1.6K　BG=-20..20　#論文（標籤）　（其他寫法：滑鼠移到搜尋框；↓ 最近的搜尋）"
        ex = tk.Label(data, text=self._search_ex_text, bg=T.CARD, fg=T.FAINT,
                      font=T.font(8), anchor="w", justify="left")
        self._search_ex = ex
        ex.pack(fill="x")
        ex.bind("<Configure>", lambda e: ex.configure(wraplength=max(e.width - T.px(4), 120)), add="+")
        Tooltip(ex, search_tip)
        self._build_holder_bar(data)                    # 🧲 樣品放在哪一種 holder（有磁場資料、還沒回答時才出現）
        tf = tk.Frame(data, bg=T.CARD)
        tf.pack(fill="both", expand=True, pady=(4, 0))
        self._tree_frame = tf
        # run 在最左邊、緊接著點數（判斷量測有沒有中斷）；自訂顏色的 run 整列文字用那個顏色
        cols = ("mk", "run", "pts", "mode", "T", "gv", "rng", "rng2", "snap", "time", "name", "dur", "tags", "cd")
        heads = ("★", "run", "點數", "量測", "T (K)", "閘極 (V)", "掃描範圍", "I 範圍", "儀器設定", "時間", "實驗描述",
                 "量了多久", "標籤", "降溫")
        widths = tuple(T.px(w) for w in (26, 46, 56, 74, 50, 80, 112, 96, 96, 88, 250, 64, 110, 56))
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", selectmode="extended")
        for c, hd, w in zip(cols, heads, widths):
            self.tree.heading(c, text=hd, command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width=w if c != "name" else T.px(420), minwidth=T.px(40), stretch=False,
                             anchor="w" if c in ("name", "mode", "time") else ("center" if c == "mk" else "e"))
        self.tree.column("mk", minwidth=T.px(22))
        self._tree_heads = dict(zip(cols, heads))
        for c, w in (self.gui_settings.get("tree_widths") or {}).items():   # v2.80.0：自己拉過的欄寬
            if c in cols and c != "name":
                try:
                    self.tree.column(c, width=int(w))
                except (tk.TclError, TypeError, ValueError):
                    pass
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
        self.tree.configure(yscrollcommand=lambda *a_: (sb.set(*a_), self._place_seg_marks()),
                            xscrollcommand=hsb.set)
        self.tree.bind("<Configure>", lambda e: self._place_seg_marks(), add="+")
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")          # 描述太長時可以左右捲動
        tf.rowconfigure(0, weight=1)
        tf.columnconfigure(0, weight=1)
        self.tree.tag_configure("odd", background=T.STRIPE)
        self.tree.tag_configure("crossed", foreground=T.FAINT)
        for m, col in T.MODE_COLORS.items():
            self.tree.tag_configure(f"m_{m}", foreground=col)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Control-a>", lambda e: (self._select_all(), "break")[1])
        for key, step in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -10), ("<Next>", 10)):
            self.tree.bind(key, lambda e, d=step: self._nav_runs(d))
        for key in ("<Shift-Up>", "<Shift-Down>", "<Shift-Prior>", "<Shift-Next>"):
            self.tree.bind(key, lambda e: None)          # Shift+↑/↓ 維持原本的「延伸選取」
        for key, step in (("<Up>", -1), ("<Down>", 1)):
            self.root.bind(key, lambda e, d=step: self._nav_from_anywhere(e, d), add="+")
        self.tree.bind("<Home>", lambda e: self._nav_runs(-10 ** 6))
        self.tree.bind("<End>", lambda e: self._nav_runs(10 ** 6))
        self.tree.bind("<Button-1>", self._tree_click_mark, add="+")
        for key, mark in (("s", "star"), ("x", "x"), ("S", "star"), ("X", "x")):
            self.tree.bind(f"<KeyPress-{key}>", lambda e, m=mark: (self.toggle_run_mark(m), "break")[1])
        self.tree.bind("<Double-1>", self._tree_double, add="+")
        self.tree.bind("<Button-3>", self._tree_menu)
        self.tree.bind("<Button-2>", self._tree_menu)
        self.tree.bind("<Motion>", self._tree_motion, add="+")
        self.tree.bind("<Configure>", self._schedule_fit_tree, add="+")
        self._row_tip = RowTip(self.tree, self._row_tip_text)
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
        ttk.Button(bf, text="全選", style="Small.TButton", command=self._select_all).pack(side="left")
        ttk.Button(bf, text="清除", style="Small.TButton", command=self._clear_sel).pack(side="left", padx=4)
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
                                  anchor="w", justify="left", wraplength=T.px(360))
        self.prm_title.pack(side="left", fill="x", expand=True)
        ttk.Button(head, text="恢復預設", style="Small.TButton", command=self._reset_params).pack(side="right")
        big_btn(head, "params").pack(side="right", padx=(0, 6))
        self.prm_title.bind("<Double-Button-1>", lambda e: self.mid_focus("params"))
        self.preset_btn = ttk.Button(head, text="☰ 組合", style="Small.TButton",
                                     command=lambda: self._preset_popup(self.preset_btn))
        self.preset_btn.pack(side="right", padx=(0, 4))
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
        # v2.67.0：參數多的功能上面一個「篩選參數」小搜尋框（打幾個字只留相關的；同義字、打錯一個字也找得到）
        pf = self._pf_frame = tk.Frame(prm, bg=T.CARD)
        tk.Label(pf, text="⌕ 篩選參數", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.param_filter_var = tk.StringVar()
        self._pf_entry = ttk.Entry(pf, textvariable=self.param_filter_var, width=16)
        self._pf_entry.pack(side="left", fill="x", expand=True, padx=(4, 4))
        self._pf_clear = ttk.Button(pf, text="✕", width=3, style="Small.TButton",
                                    command=lambda: self.param_filter_var.set(""))
        self._pf_clear.pack(side="left")
        Tooltip(self._pf_entry, "打幾個字（例如「門檻」「平滑」「Fraunhofer」）只留下名稱或說明有這些字的參數；"
                                "收在「進階設定」、收起來那一區的也找得到。清空就回到原本的樣子")
        Tooltip(self._pf_clear, "清掉篩選，回到原本的參數區")
        self._pf_active = False
        self._pf_n = None
        self.param_filter_var.trace_add("write", lambda *a: self._apply_param_filter())
        self._first_hint = tk.Frame(prm, bg=T.SUBTLE, padx=T.px(6), pady=T.px(3))   # v2.68.0：第一次打開某個功能的提示
        self._first_hint_shown = None
        self._step_bar = Flow(prm, bg=T.CARD, gap=T.px(4), pady=T.px(2))   # v2.68.0：有步驟的功能（干涉圖案）的步驟列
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
                    lab.configure(wraplength=max(e.width - T.px(12), T.px(160)))
                except tk.TclError:
                    pass
        self._param_root.bind("<Configure>", rewrap_params, add="+")
        prm.bind("<Configure>", lambda e: (self.help_lab.configure(wraplength=max(e.width - T.px(16), 120)),
                                          self.prm_title.configure(wraplength=max(e.width - T.px(140), 100))),
                 add="+")

        disp = Flow(prm, bg=T.CARD, gap=T.px(8), pady=T.px(2))     # 放不下時自動換行（125% 也不會被切掉）
        disp.pack(side="bottom", fill="x", pady=(6, 0), before=self.param_scroll)
        self.legend_var = tk.StringVar(value=LEGENDS[0])
        self.cmap_var = tk.StringVar(value="自動")
        self.sort_var = tk.StringVar(value=SORTS[0])
        for lab, var, ch, w in (("圖例", self.legend_var, LEGENDS, 10), ("顏色", self.cmap_var, CMAP_CHOICES, 8),
                                ("排序", self.sort_var, SORTS, 6)):
            g = disp.group()
            tk.Label(g, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
            cb = ttk.Combobox(g, textvariable=var, values=ch, state="readonly", width=w)
            cb.pack(side="left")
            cb.bind("<<ComboboxSelected>>", lambda e: self._schedule_plot(20))
        self.autoplot_var = tk.BooleanVar(value=True)
        g = disp.group()
        ttk.Checkbutton(g, text="自動重畫", variable=self.autoplot_var).pack(side="left")
        exr = disp.group()
        tk.Label(exr, text="存圖大小", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
        self.export_var = tk.StringVar()
        self.export_cb = ttk.Combobox(exr, textvariable=self.export_var, state="readonly", width=18)
        self.export_cb.pack(side="left")
        self.export_cb.bind("<<ComboboxSelected>>", self._on_export_choice)
        ttk.Button(exr, text="⚙ 存圖設定", style="Small.TButton", command=self.edit_export).pack(side="left", padx=(6, 0))
        self._refresh_export_choice()

        btn = tk.Frame(prm, bg=T.CARD)
        btn.pack(side="bottom", fill="x", pady=(8, 0), before=disp)
        btn._lta_region = disp._lta_region = "plotbar"
        ttk.Button(btn, text="▶  繪圖", style="Accent.TButton", command=self.plot).pack(side="left", fill="x", expand=True)
        ttk.Button(btn, text="⬇ 存圖", style="Ghost.TButton", command=self.save_figure).pack(side="left", padx=(6, 0))
        ttk.Button(btn, text="⇩ CSV", style="Ghost.TButton", command=self.export_csv).pack(side="left", padx=(6, 0))
        ttk.Button(btn, text="⧉ 新視窗", style="Ghost.TButton", command=self.pop_out).pack(side="left", padx=(6, 0))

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
        self.plot_sub = tk.Label(tt, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self.plot_sub.pack(fill="x")
        # 提示、結果卡、一鍵按鈕放在標題列下面、整個寬度（不擠在標題那一欄：窄螢幕時才不會一個一行把圖擠掉）
        self._head_extra = tk.Frame(parent, bg=T.CARD)
        self._head_extra.pack(fill="x")
        self._head_extra._lta_region = "cards"
        self.plot_hint = tk.Label(self._head_extra, text="", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], font=T.font(9),
                                  anchor="w", justify="left", width=1)
        self.plot_title.configure(justify="left")

        def _wrap_head(e):                                 # 長標題換成兩行（不會被切掉）
            wl = max(e.width - T.px(6), 120)
            self.plot_title.configure(wraplength=wl)
        tt.bind("<Configure>", _wrap_head, add="+")
        self._head_extra.bind("<Configure>", lambda e: self.plot_hint.configure(wraplength=max(e.width - T.px(6), 120)),
                              add="+")
        Tooltip(self.plot_title, lambda: self.plot_title.cget("text"))
        self.cards_row = tk.Frame(self._head_extra, bg=T.CARD)   # 結果卡：最重要的幾個數字（點一下複製）
        self.fix_bar = tk.Frame(self._head_extra, bg=T.CARD)     # 一鍵按鈕（出錯、筆數不夠、把結果填進設定…）
        self.aux_bar = tk.Frame(self._head_extra, bg=T.CARD)     # v2.73.0「＋ 輔助」：圖上另外加的標記，預設關、一顆一顆開
        self._aux_n = 0
        # 矮螢幕：提示、結果卡、一鍵按鈕收成一行（點一下展開），圖區多一點高度
        self.compact_row = tk.Frame(self._head_extra, bg=T.CARD)
        self._compact_btn = ttk.Button(self.compact_row, text="▾ 展開", style="Small.TButton",
                                       command=lambda: self.set_cards_open(True))
        self._compact_btn.pack(side="right", padx=(T.px(4), 0))
        self._compact_fix = ttk.Button(self.compact_row, text="", style="SmallAccent.TButton")   # 第一個一鍵動作
        self._compact_fix_tip = Tooltip(self._compact_fix, lambda: getattr(self, "_compact_fix_full", ""))
        self._compact_lab = tk.Label(self.compact_row, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w",
                                     width=1, cursor="hand2")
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
        self.chan_row = tk.Frame(tt, bg=T.CARD)          # 放在標題下面自己一行（不擠標題的寬度）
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
        self.proc_chip.bind("<Button-1>", lambda e: self.open_pipeline())
        Tooltip(self.proc_chip, lambda: "這張圖用的是處理過的資料：" +
                (PL.describe(PL.active_steps(self._pipeline, self.category)) or "—") + "。點一下修改或關掉")

        self._build_style_bar(parent)
        # 文字結果的標題列放在最下面（不在可拖曳區裡）：收起來時只剩這一行，還看得到第一行結果
        tbar = tk.Frame(parent, bg=T.CARD)
        tbar.pack(side="bottom", fill="x", pady=(4, 0))
        self._text_toggle = ttk.Button(tbar, text="", style="Small.TButton", width=3, command=self.toggle_text)
        self._text_toggle.pack(side="left")
        self._text_title = tk.Label(tbar, text="≡ 文字結果", bg=T.CARD, fg=T.MUTED, font=T.font(9, "bold"), cursor="hand2")
        self._text_title.pack(side="left", padx=(6, 6))
        pop = ttk.Button(tbar, text="↗ 視窗", style="Small.TButton", command=self.show_text_window)
        pop.pack(side="right")
        Tooltip(pop, "在獨立視窗看文字結果（不佔圖的空間；換圖時跟著更新，可以放到另一個螢幕）")
        self._text_summary = tk.Label(tbar, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self._text_summary.pack(side="left", fill="x", expand=True)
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
        self.root.after(400, self._init_sash)
        self.root.after(900, self._warm_matplotlib)      # 視窗出來之後再在背景準備（不拖慢啟動）
        self.fig = Figure(figsize=(4, 3), layout="constrained")
        # 圖放在可捲動的區域裡：多張圖時每張保持最小尺寸，不夠放就出現捲軸，不會被壓扁
        host = tk.Frame(figf, bg=T.CARD)
        self.plot_host = tk.Canvas(host, bg=T.PLOT_DARK["bg"] if T.DARK else "white", highlightthickness=0, bd=0)
        self._vscroll = ttk.Scrollbar(host, orient="vertical", command=self.plot_host.yview)
        self._hscroll = ttk.Scrollbar(host, orient="horizontal", command=self.plot_host.xview)
        self.plot_host.configure(xscrollcommand=self._hscroll.set, yscrollcommand=self._vscroll.set)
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
            pass
        self.toolbar.update()
        try:                                                # 座標文字不用（滑鼠移到線上會顯示數值）；留著會把這排撐寬
            self.toolbar._message_label.pack_forget()
            for w in self.toolbar.pack_slaves():            # 兩行高的空白標籤也拿掉（只為了放座標文字）
                if isinstance(w, tk.Label):
                    w.pack_forget()
            # matplotlib 預設把工具列固定成「圖的寬度」（pack_propagate(False)）→ 只有 5 個按鈕也佔滿一整行；改成照按鈕寬度
            self.toolbar.pack_propagate(True)
        except Exception:
            pass
        self.toolbar.pack(side="left")
        try:
            self.root.after_idle(self._icon_row.reflow)
        except Exception:
            pass
        Tooltip(self.toolbar, "🏠 回到原本的範圍　← → 上一個 / 下一個範圍　✥ 拖曳平移　🔍 框選放大（存圖用下面的「⬇ 存圖」或 Ctrl+S）")
        # 畫圖進度：圖上方一條細的進度條（平常是空白，不會讓圖跳動）＋工具列右邊的文字
        self.draw_bar = tk.Canvas(figf, height=T.px(4), bg=T.CARD, highlightthickness=0, bd=0)
        self.draw_bar.pack(side="top", fill="x")
        self.draw_lab = tk.Label(self._plot_head, text="", bg=T.CARD, fg=T.ACCENTS["1D"]["text"],
                                 font=T.font(9, "bold"))
        self.draw_lab.pack(side="right", padx=(6, 0))
        try:                                               # 標題欄最後才排：右邊的「1 筆」「I→V」等小標籤先拿到位置，不會被擠出去
            tt.pack_forget()
            tt.pack(side="left", fill="x", expand=True)
            self._plot_tt = tt
        except tk.TclError:
            pass
        self._draw_anim = None
        self._draw_on = False
        self.panel_strip = tk.Frame(figf, bg=T.CARD)       # 多張圖：每張可以摺疊（隱藏）、其他的放大填滿
        host.pack(side="top", fill="both", expand=True)
        self._panel_host = host
        self.hover = Hover(self.canvas)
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

        tbox = tk.Frame(txtf, bg=T.CARD)
        txtf._lta_region = "text"
        tbox.pack(fill="both", expand=True, pady=(6, 0))
        self.text = tk.Text(tbox, height=7, font=(T.MONO_FAMILY, 10), wrap="none", bg=T.TEXT_BG,
                            fg=T.TEXT, bd=0, highlightthickness=1, highlightbackground=T.BORDER,
                            padx=10, pady=8)
        tys = ttk.Scrollbar(tbox, orient="vertical", command=self.text.yview)
        txs = ttk.Scrollbar(tbox, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=tys.set, xscrollcommand=txs.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        tys.grid(row=0, column=1, sticky="ns")
        txs.grid(row=1, column=0, sticky="ew")
        tbox.rowconfigure(0, weight=1)
        tbox.columnconfigure(0, weight=1)
        self.text.tag_configure("head", foreground=T.ACCENTS["1D"]["text"], font=(T.FONT_FAMILY, 10, "bold"))
        self.text.tag_configure("err", foreground=T.ERROR)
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
        if getattr(self, "_focus", None):
            self.toggle_focus()
            if self._text_open:
                return
        self._set_text_open(not self._text_open)

    def _update_text_summary(self):
        """收起時在標題列顯示結果的第一行（點一下展開）。"""
        if self._text_open:
            self._text_summary.configure(text="▾ 點這一列收起（拖曳上方分隔線可以放大）", fg=T.FAINT, cursor="hand2")
            return
        try:
            lines = [ln.strip() for ln in self.text.get("1.0", "end").splitlines() if ln.strip()]
        except (tk.TclError, AttributeError):
            lines = []
        first = lines[1] if len(lines) > 1 else (lines[0] if lines else "")
        if len(first) > 110:
            first = first[:108] + "…"
        err = bool(getattr(self, "_text_err", False))
        self._text_summary.configure(text=(first + "　▸ 點一下展開") if first else "▸ 點一下展開",
                                     fg=T.ERROR if err else T.MUTED, cursor="hand2")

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

    def _init_sash(self):
        """分隔線位置：用上次關閉時的位置，沒有就用預設比例。"""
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
            h = int(self._right_paned.winfo_height() or 0)
            if saved.get("right"):
                self._right_paned.set_sash(0, min(int(saved["right"]), max(h - T.px(130), T.px(200)) if h > 300
                                                  else int(saved["right"])))
            elif h > 200:
                self._right_paned.set_sash(0, int(h * 0.80))
        except Exception:
            pass
        if self.gui_settings.get("left_rail") and not self._left_rail:
            self._set_left_rail(True)
        self.root.after(2600, self._guard_plot_space)   # 視窗排好之後檢查一次：圖太矮就先收起樣式列
        self._schedule_auto_width()                      # v2.80.0：視窗窄時圖至少佔一半
        if not os.environ.get("LTA_SELFTEST"):
            self.root.after(3000, self.perf.start_watchdog)  # 啟動完才開始偵測「畫面卡住」
        if (self.gui_settings.get("ai_enabled") and self.gui_settings.get("ai_consent")
                and not os.environ.get("LTA_SELFTEST") and self._ai is None):
            self.start_ai()                            # 上次關掉軟體時 AI 連線是開的 → 照樣開（狀態列看得到）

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
            panes = dict(old, main=main, mid=mid)
            if self._text_open and not getattr(self, "_focus", None):
                panes["right"] = self._right_paned.get_sash(0)
            if all(v is not None for v in panes["main"]) and panes["mid"]:
                self.gui_settings["panes"] = panes
                ST.save_settings(self.gui_settings)
        except Exception:
            pass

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

    def _guard_mathtext(self, fig):
        """數學式（$...$）寫錯的標籤、標題、圖例：先當一般文字顯示，狀態列說哪裡要改（不再整張圖畫不出來）。"""
        from ..core import mathsafe as MS
        MS.harden_parser()                       # 解析器一次一個執行緒、看不懂之後清快取（舊 matplotlib 會連帶壞掉）
        n_fix = MS.fix_glyphs(fig)               # 舊 matplotlib（量測電腦）：−、₀ 這些字型裡沒有的字換成畫得出來的寫法
        bad = MS.sanitize(fig)
        msg = kind = None
        if bad:                                  # 等「完成：…」那一行之後再說（不然馬上被蓋掉）
            msg = f"⚠ 這個數學式看不懂，先照原樣顯示：{bad[0][:40]}　→ 到「✎ 標題、軸標籤與範圍」改（{MS.HINT}）"
            kind = "warn"
            self._mathtext_warn = msg
        elif n_fix and not getattr(self, "_glyph_told", False):   # 每次開軟體只說一次，免得以為標籤被改掉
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

    def _effective_lims(self, a, k, ax):
        """一張子圖實際要用的範圍：這個功能自己設定的 > 同類（依軸名稱）> 自動。回傳 {"xlim": (值, 來源), …}。"""
        own = ((self.labels.get(a.name) or {}).get("axes") or {}).get(str(k), {})
        shared = self._shared_ranges()
        out = {}
        for key, getlab in (("xlim", ax.get_xlabel), ("ylim", ax.get_ylabel)):
            if own.get(key) and self._parse_lim(own.get(key)) != [None, None]:
                out[key] = (own[key], "own")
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
            self._range_ax_box.configure(values=names)
            cur = next((n for k, n in self._range_ax_map if k == self._range_ax_idx), "")
            self._range_ax_var.set(cur)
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
            fixed = self._parse_lim((eff.get(axis + "lim") or (d.get(axis + "lim"), ""))[0])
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
                pass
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
        for axis in ("x", "y"):
            old = self._parse_lim(d.get(axis + "lim"))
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
                d.pop(axis + "lim", None)
            else:
                d[axis + "lim"] = lim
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
        elif "d2_window" in keys:
            sm = "d2_window"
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
        except (tk.TclError, AttributeError):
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
                w = self.gen_widgets[name]
                if key is None:
                    w.state(["disabled"])
                    self.gen_vars[name].set(False if name == "ylog" else "")
                    continue
                w.state(["!disabled"])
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
            pass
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
            pass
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
            pass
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
        """沒改過標題時用的「資料名稱」：選的資料都是同一個名稱（實驗描述）→ 那個名稱；名稱不一樣（圖例分得出來）或沒有名稱 → 空白。
        ⚙ 標題視窗的「沒填時用資料名稱當標題」取消勾選 → 一律空白（使用者 2026-12-15）。"""
        if not self.gui_settings.get("auto_title", True):
            return ""
        items = self.last_items if items is None else items
        names = []
        for it in items or ():
            n = str(getattr(getattr(it, "info", None), "exp_name", "") or "").strip()
            if n and n not in names:
                names.append(n)
        return names[0] if len(names) == 1 else ""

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
        if saved and saved != auto and saved in {str(getattr(r, "exp_name", "") or "").strip() for r in self.all_runs}:
            saved = ""
        return (saved or auto), auto, bool(saved)

    def _apply_labels(self, a, items=None):
        ov = self.labels.get(a.name) or {}
        shown, auto, custom = self._suptitle_for(a, items)
        if custom:
            self.fig.suptitle(self._label_value(shown))
        elif auto and not getattr(self.fig, "_suptitle", None):          # 功能自己沒有標題：用資料名稱
            self.fig.suptitle(auto, fontsize=11)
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
                self._place_legend(axes[k].get_legend(), axes[k], *pos)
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
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=680, justify="left").pack(anchor="w", padx=12, pady=(10, 4))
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
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), justify="left").pack(anchor="w", padx=12)
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="both", expand=True, padx=12)
        entries = {}
        sup_shown, sup_auto, _sup_custom = self._suptitle_for(a)
        sup_var = tk.StringVar(value=sup_shown)             # 先填好資料名稱（或改過的標題），直接改就好
        tk.Label(body, text="整張圖的標題", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).grid(row=0, column=0, sticky="w")
        sup_ent = ttk.Entry(body, textvariable=sup_var, width=50)
        sup_ent.grid(row=0, column=1, columnspan=2, sticky="ew", pady=3)
        auto_var = tk.BooleanVar(value=bool(self.gui_settings.get("auto_title", True)))
        tr = tk.Frame(body, bg=T.CARD)
        tr.grid(row=1, column=1, columnspan=2, sticky="w")
        tk.Label(tr, text=f"資料名稱：{sup_auto[:60]}" if sup_auto else "資料名稱：（選的資料名稱不一樣或沒有名稱，不自動加標題）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(9)).pack(side="left")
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
                for key, lab, cur in (("xlim", "X 範圍", ax.get_xlim()), ("ylim", "Y 範圍", ax.get_ylim())):
                    lo, hi = self._parse_lim(saved_axes.get(str(k), {}).get(key))
                    fr = tk.Frame(body, bg=T.CARD)
                    tk.Label(body, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=row, column=0, sticky="w", padx=(12, 0))
                    fr.grid(row=row, column=1, sticky="w", pady=2)
                    vlo = tk.StringVar(value="" if lo is None else f"{lo:g}")
                    vhi = tk.StringVar(value="" if hi is None else f"{hi:g}")
                    ttk.Entry(fr, textvariable=vlo, width=10).pack(side="left")
                    tk.Label(fr, text=" ~ ", bg=T.CARD, fg=T.MUTED).pack(side="left")
                    ttk.Entry(fr, textvariable=vhi, width=10).pack(side="left")
                    tk.Label(body, text=f"目前 {cur[0]:.4g} ~ {cur[1]:.4g}", bg=T.CARD, fg=T.FAINT,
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
                tk.Label(body, text=auto[:40], bg=T.CARD, fg=T.FAINT, font=T.font(9)).grid(row=row, column=2, sticky="w", padx=8)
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
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        err_lab = tk.Label(dlg, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), anchor="w", justify="left")
        err_lab.pack(fill="x", padx=12, before=bf)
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
                pass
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
        return [ax for ax in fig.axes if spec_of(ax) is not None and ax.axison and ax.get_visible()]

    # ---------------------------------------------------------------- 多張圖：摺疊 / 顯示每一張
    def _hidden_panels(self, a=None):
        a = a or self.current.get(self.category)
        if a is None:
            return []
        return [int(k) for k in ((self._view.get("panels_hidden") or {}).get(a.store_key) or [])]

    def _apply_panel_hide(self, a):
        from . import panels as PN
        hid = self._hidden_panels(a)
        n = PN.hide(self.fig, hid) if hid else 0
        self._panels_hidden_now = n
        return n

    def set_panel_hidden(self, k, hidden=True, replot=True):
        """第 k 張子圖（0 起算）摺疊 / 顯示；記在這個資料庫、這個功能。"""
        a = self.current.get(self.category)
        if a is None:
            return
        from . import panels as PN
        n = len(PN.groups(self.fig))
        cur = set(self._hidden_panels(a))
        if hidden:
            cur.add(int(k))
        else:
            cur.discard(int(k))
        if n and len([i for i in cur if i < n]) >= n:
            self.status("至少要留一張圖", "warn")
            return
        allh = dict(self._view.get("panels_hidden") or {})
        if cur:
            allh[a.store_key] = sorted(cur)
        else:
            allh.pop(a.store_key, None)
        self._view["panels_hidden"] = allh
        self._save_per_run()
        if replot and self.result is not None:
            self.plot()

    def show_all_panels(self):
        a = self.current.get(self.category)
        allh = dict(self._view.get("panels_hidden") or {})
        if a is not None and allh.pop(a.store_key, None) is not None:
            self._view["panels_hidden"] = allh
            self._save_per_run()
            if self.result is not None:
                self.plot()

    def _refresh_panel_strip(self):
        """圖的正上方：每張子圖一個開關（☑ 顯示 / ☐ 摺疊）。只有 2 張以上才出現。"""
        from . import panels as PN
        strip = self.panel_strip
        try:
            for w in strip.winfo_children():
                w.destroy()
        except tk.TclError:
            return
        gs_all = PN.groups(self.fig)
        if len(gs_all) < 2:
            try:
                strip.pack_forget()
            except tk.TclError:
                pass
            self._panel_buttons = []
            return
        acc = T.ACCENTS[self.category]
        flow = Flow(strip, bg=T.CARD, gap=T.px(4), pady=T.px(1))
        flow.pack(fill="x")
        tk.Label(flow.group(), text="多張圖：", bg=T.CARD, fg=T.MUTED, font=T.font(8)).pack()
        self._panel_buttons = []
        for k, g in enumerate(gs_all):
            vis = g["main"].get_visible()
            b = tk.Label(flow.group(), text=("☑ " if vis else "☐ ") + g["label"], cursor="hand2",
                         bg=acc["soft"] if vis else T.SUBTLE, fg=acc["text"] if vis else T.FAINT,
                         font=T.font(8, "bold" if vis else "normal"), padx=T.px(6), pady=T.px(1))
            b.pack()
            b.bind("<Button-1>", lambda e, k=k, v=vis: self.set_panel_hidden(k, v))
            Tooltip(b, ("點一下摺疊這張圖（其他的放大填滿）" if vis else "點一下顯示這張圖")
                    + "；存圖時可以選要存哪幾張")
            self._panel_buttons.append(b)
        if any(not g["main"].get_visible() for g in gs_all):
            b = tk.Label(flow.group(), text="全部顯示", cursor="hand2", bg=T.CARD, fg=acc["text"],
                         font=T.font(8, "underline"))
            b.pack()
            b.bind("<Button-1>", lambda e: self.show_all_panels())
        try:
            strip.pack(side="top", fill="x", before=self._panel_host)
        except tk.TclError:
            pass

    def _relayout_panels(self):
        """「上下排列」：把一列並排的子圖改成一欄（不改分析程式）。
        「左右並排」但圖的欄位太窄（左右捲動才看得完）→ 自動暫時改成上下排，拉寬後自動回到左右並排。"""
        self._auto_stacked = False
        self._panel_orig = None
        self._stack_blocks = 0
        layout = self.plot_style.get("layout")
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
        need = ncols * int(int(self.plot_style.get("panel_w", 520)) * T.PX)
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
        if not orig or self.plot_style.get("layout") != ST.LAYOUTS[0] or self._fixed_size():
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

    def _panel_need(self):
        """這張圖需要的最小像素大小 (寬, 高)；0 = 跟視窗一樣大。固定大小時就是設定的大小。"""
        if self._fixed_size():
            return (int(self.plot_style.get("fig_w", 1400) * T.PX), int(self.plot_style.get("fig_h", 800) * T.PX))
        if self.plot_style.get("layout") == ST.LAYOUTS[2]:
            return (0, 0)
        prim = self._primary_axes()
        if len(prim) < 2:
            return (0, 0)
        rows = cols = 1
        for ax in prim:
            gs = ax.get_subplotspec().get_topmost_subplotspec().get_gridspec()
            hr = gs.get_height_ratios()
            nr = 1 if hr is not None and len(set(hr)) > 1 else gs.nrows   # 上下不等高（例如擬合 + 殘差）算一列
            rows, cols = max(rows, nr), max(cols, gs.ncols)
        if getattr(self, "_stack_blocks", 0):              # 上下排（手動或自動）：每一欄一塊
            rows, cols = self._stack_blocks, 1
        pw = int(int(self.plot_style.get("panel_w", 520)) * T.PX)       # 設定值以 100% 大小為準
        ph = int(int(self.plot_style.get("panel_h", 380)) * T.PX)
        if getattr(self, "_auto_stacked", False):        # 自動上下排：每張大約一個畫面高，往下捲一張看一張
            try:
                ah = int(self.plot_host.winfo_height())
            except (tk.TclError, TypeError, ValueError):
                ah = ph
            ph = max(T.px(240), min(ph, ah - 4))
        return (cols * pw if cols > 1 else 0, rows * ph if rows > 1 else 0)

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
                pass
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
                    pass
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
            busy = (self._compute_job is not None or self._plot_job is not None
                    or getattr(self, "_loading", None) or getattr(self, "_drag", None))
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
                pass
            self._warm_done = True
            try:
                self.perf.record("warm", s=time.perf_counter() - t, what="主執行緒預先載入字型與數學式", total_s=time.perf_counter() - t_start,
                                 n_math=len(texts))
            except Exception:
                pass

        def work():
            try:
                from ..core.lazy import preload           # scipy 也先載入（第一次微分、擬合不用等）
                preload()
            except Exception:
                pass
            try:
                self._warm_figure(texts[:4], size)        # 數學式文法是共用的，在背景建好最花時間的部分
            except Exception:
                pass
            self._queue.put(("warm_main", main_step))     # 回到主執行緒（Tk 只能在主執行緒操作）
        threading.Thread(target=work, name="lta-warm-mpl", daemon=True).start()

    def _draw_now(self):
        """畫圖到畫面上，而且只畫一次：先把圖的大小對齊畫布（不等 0.15 秒的延遲），畫完取消已經排隊的重畫。"""
        c = self.canvas
        self._guard_mathtext(c.figure)
        w = c.get_tk_widget()
        job = getattr(c, "_resize_job", None)
        if job is not None:
            try:
                w.after_cancel(job)
            except Exception:
                pass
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
            pass
        t = time.perf_counter()
        memo = self._layout_memo_get()
        if memo is not None:
            # 快速預覽：圖的結構和上一張一樣（同樣幾張子圖、色條、同樣大小）→ 先用上次算好的位置直接畫（快 5–10 倍），
            # 停下來 0.45 秒後再完整排版一次（連續按 ↓ 換下一筆時只有最後一張會完整排版）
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
                    pass
            c.draw()
            self._schedule_relayout(450)
            self._last_draw = (time.perf_counter() - t, True)
        else:
            self._relayout_next()                        # 這次要排版；畫完自動凍結（之後的互動不再重算排版）
            c.draw()
            self._last_draw = (time.perf_counter() - t, False)
        self._cancel_idle_draw()

    # ---- 排版只在需要時算：畫完就凍結，縮放、拖曳、滑鼠提示、隱藏圖例都不用重算整張圖的排版
    def _freeze_layout(self):
        from matplotlib.layout_engine import ConstrainedLayoutEngine, TightLayoutEngine
        fig = self.fig
        eng = fig.get_layout_engine()
        if isinstance(eng, (ConstrainedLayoutEngine, TightLayoutEngine)):
            fig.set_layout_engine("none")
            self._layout_saved, self._layout_hold = eng, fig.get_layout_engine()

    def _relayout_next(self):
        """下一次重畫要重新排版（換圖、改大小、改字、改標籤、點擊）；畫完會再凍結。"""
        fig = self.fig
        saved = getattr(self, "_layout_saved", None)
        if saved is not None:
            if fig.get_layout_engine() is getattr(self, "_layout_hold", None):
                try:
                    fig.set_layout_engine(saved)
                except Exception:
                    pass
            self._layout_saved = None
        self._freeze_after_draw = True

    def _on_draw_event(self, event):
        if getattr(event, "canvas", None) is self.canvas:
            try:
                self._range_follow_view()
            except Exception:
                pass
        if getattr(self, "_freeze_after_draw", False) and getattr(event, "canvas", None) is self.canvas:
            self._freeze_after_draw = False
            try:
                self._freeze_layout()
                if self._layout_saved is not None:        # 剛完整排版過 → 記住位置，下一張同樣結構的圖可以先用
                    key = self._layout_key()
                    if key is not None:
                        memo = self.__dict__.setdefault("_layout_memo", {})
                        memo[key] = [ax.get_position().frozen() for ax in self.fig.axes]
                        while len(memo) > 40:
                            memo.pop(next(iter(memo)))
            except Exception:
                self._layout_saved = None

    def _layout_key(self):
        """圖的「結構」：子圖的種類與數量、有沒有圖例、畫布大小。一樣的話排版結果幾乎一樣。"""
        from matplotlib.layout_engine import ConstrainedLayoutEngine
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
                return max((len(t.get_text()) for t in lg.get_texts()), default=0)
            sig = tuple((type(ax).__name__, leg_w(ax), bool(ax.get_title()),
                         bool(ax.get_xlabel()), bool(ax.get_ylabel()), ax.get_visible()) for ax in axes)
            return size, sig, len(fig.legends), bool(getattr(fig, "_suptitle", None))
        except Exception:
            return None

    def _layout_memo_get(self):
        if os.environ.get("LTA_NO_PREVIEW") or not self.gui_settings.get("fast_preview", True):
            return None
        memo = getattr(self, "_layout_memo", None)
        if not memo:
            return None
        from matplotlib.layout_engine import ConstrainedLayoutEngine
        eng = self.fig.get_layout_engine()
        if not isinstance(eng, ConstrainedLayoutEngine) and eng is not getattr(self, "_layout_hold", None):
            return None
        if eng is getattr(self, "_layout_hold", None) and not isinstance(getattr(self, "_layout_saved", None),
                                                                         ConstrainedLayoutEngine):
            return None
        key = self._layout_key()
        pos = memo.get(key) if key is not None else None
        return pos if pos is not None and len(pos) == len(self.fig.axes) else None

    def _schedule_relayout(self, delay=400):
        """縮放 / 平移停下來之後才重排一次（刻度字變長時不會壓到軸標籤）。"""
        job = getattr(self, "_relayout_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass

        def go():
            self._relayout_job = None
            if self._dead or getattr(self, "_drag", None):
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
                pass
            c._idle_draw_id = None

    def _after_resize_redraw(self):
        """大小改變後（等畫布調整完）重新排版重畫。"""
        try:
            self._fit_view(limits={})          # 保留目前的縮放範圍
        except Exception:
            pass

    def _schedule_layout(self):
        """拉動視窗時合併成一次排版（等停下來 0.08 秒）。"""
        job = getattr(self, "_layout_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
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
            pass
        try:
            aw, ah = int(self.plot_host.winfo_width() or 0), int(self.plot_host.winfo_height() or 0)
        except (tk.TclError, TypeError, ValueError):
            return
        if aw < 20 or ah < 20:
            return
        nw, nh = self._plot_need
        if self._fixed_size() and nw and nh:
            W, H = nw, nh                       # 固定大小：不拉伸、不壓縮，放不下就捲動
        else:
            # 填滿視窗，但不小於最小尺寸（視窗很矮時改成捲動，不把圖壓扁）
            # 最小寬度不能太大：1366×768、125% 時圖的欄只有約 465 px，舊的 525 px 下限會讓右邊（圖例）被切到要捲動才看得到
            W, H = max(aw, nw, T.px(320)), max(ah, nh, T.px(300))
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
            pass
        for ax, (xl, yl) in (limits or {}).items():
            if ax in fig.axes:
                ax.set_xlim(xl)
                ax.set_ylim(yl)
        if fig is self.fig:
            self._relayout_next()
        canvas.draw_idle()
        try:
            toolbar.update()
        except Exception:
            pass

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
            pass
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
                box.place(in_=host, relx=1.0, x=-T.px(4), y=T.px(4), anchor="ne", width=T.px(self.SIDE_W))
                box.lift()
            else:
                if box.winfo_manager() == "place":
                    box.place_forget()
                    box.configure(highlightthickness=0)
                    box.pack(fill="x", after=self._icon_row)
        except (tk.TclError, AttributeError):
            pass

    def _refresh_row_btns(self):
        badge = self._general_badge() if hasattr(self, "range_vars") else False
        for key, (b, text) in getattr(self, "_row_btns", {}).items():
            on = key in getattr(self, "_rows_open", set())
            mark = " •" if key == "general" and badge and not on else ""
            try:
                b.configure(text=f"{text}{mark} {'▴' if on else '▾'}")
            except tk.TclError:
                pass
        row = getattr(self, "_icon_row", None)
        if row is not None:
            row.after_idle(row.reflow)

    def _general_badge(self):
        """通用設定那一列收起來時，有改過的值（座標範圍、Y log、平移）就在按鈕上加一個點提醒。"""
        try:
            if any(d.get("xlim") or d.get("ylim") for d in self.range_fixed().values()):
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

    # ---------------------------------------------------------------- 疊圖方向、曲線旁標溫度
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
        """疊圖時在每條曲線右端寫溫度（字依高度錯開，不會疊在一起），並收起圖例。"""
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
            T_K = getattr(getattr(it, "info", None), "T_K", None)
            txt = fmt_T(T_K) if T_K is not None else it.label
            names[it.label] = txt
            if i < len(lines) and lines[i].get_label() not in names:
                names[lines[i].get_label()] = txt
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
        for (ln, xe, ye), d0, d1 in zip(ends, disp, placed):
            ann = ax.annotate(names.get(ln.get_label(), ln.get_label()), (xe, ye),
                              xytext=(5, (d1 - d0) * 72 / fig.dpi), textcoords="offset points",
                              color=ln.get_color(), fontsize=fs, va="center", ha="left", annotation_clip=False)
            ann.lta_endlabel = True
        leg = ax.get_legend()
        if leg is not None:
            leg.remove()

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
            pass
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
            pass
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
                params = dict(self._params())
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
                cur = float(self._param_var(a.store_key, defs[g["offset"]]).get() or 0)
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
            Tooltip(b, tip + "。點一下展開 / 收起這一列（依功能各自記住）")
            self._row_btns[key] = (b, text)
        g = icons.group()
        self._pipe_btn = ttk.Button(g, text="🧪 資料處理", style="Small.TButton", command=self.open_pipeline)
        self._pipe_btn.pack(side="left")
        self._notes_btn = ttk.Button(g, text="📝 筆記", style="Small.TButton", command=self.open_notes)
        self._notes_btn.pack(side="left", padx=(4, 0))
        self._clim_btn = ttk.Button(g, text="🎚 色階", style="Small.TButton", command=self.open_clim)
        self._clim_btn.pack(side="left", padx=(4, 0))
        self._submean_btn = ttk.Button(g, text="Δ 減平均", style="Small.TButton", command=self.toggle_submean)
        self._submean_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._submean_btn, lambda: "一鍵開關「減平均」（資料處理裡的「減平均（每條 / 每欄）」）：每條掃描減掉自己的平均，"
                "細小的變化比較看得出來；要改成每欄減、中位數，打開「🧪 資料處理」。目前：" +
                ("開" if self.submean_on() else "關") + "（Ctrl+Z 復原）")
        self._erase_btn = ttk.Button(g, text="⌫ 橡皮擦", style="Small.TButton", command=self.toggle_eraser)
        self._erase_btn.pack(side="left", padx=(4, 0))
        Tooltip(self._erase_btn, lambda: "⌫ 橡皮擦（1D）：開著時在圖上點一下或拖曳框選 = 選點（紅圈，可以選好幾次），按 Enter 或再按一次這個鈕 = 拿掉（紅 ×）"
                "並關掉、Esc 取消；選紅 × 再套用 = 放回。"
                "記在那一筆資料上：曲線、dV/dI 對 I／V、lock-in、MAR、Ic 都一起拿掉，原始 .db 不動。右鍵：自動找跳點、"
                "匯出／讀回。目前：" + ("開" if self._eraser_on else "關") + "（Ctrl+Z 復原）")
        self._erase_btn.bind("<Button-3>", lambda e: self._eraser_menu(e.x_root, e.y_root), add="+")
        self._cut_btn = ttk.Button(g, text="✂ 切線", style="Small.TButton",
                                   command=lambda: self._cuts_ui().cut_menu(self, self._cut_btn))
        self._cut_btn.pack(side="left", padx=(4, 0))
        self._more_btn = ttk.Button(g, text="⋯ 更多", style="Small.TButton", width=0, command=self._more_menu)
        self._icon_group_main = g
        Tooltip(self._more_btn, lambda: "更多：" + "、".join(lab for lab, _f in self._more_items() if lab) +
                "（比較少用的收在這裡，畫面乾淨一點；找不到某個功能 → 上面的「🔍 找功能」或 Ctrl+K）")
        Tooltip(self._cut_btn, "2D 色圖的切線：一次產生一組（起點、終點、間距，可以用色盤上色）、複製 / 貼上切線位置"
                               "（貼到別的 run、「指定位置的疊圖」也可以）、斜率清單（Ctrl + 拖曳畫斜線量斜率）")
        Tooltip(self._clim_btn, "色階：看色圖的數值分布（直方圖），拖曳上下限、調 gamma（弱訊號不用 log 也看得到）；"
                                "依功能記住。也可以在色條上點兩下打開")
        Tooltip(self._notes_btn, "分析筆記：每個資料庫一份，自己寫的想法和 AI 給的建議都記在這（附當時的功能、run、圖），"
                                 "也存成 Markdown 檔放在樣品資料夾")
        Tooltip(self._pipe_btn, "可疊的資料處理：平滑 → 背景相減 → 微分 → log …，每一步可以開關、調順序，"
                                "套用到所有分析功能；依資料庫記住")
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
                               cut=self._cut_btn, submean=self._submean_btn, erase=self._erase_btn)
        self._icon_texts = {"labels": ("✎ 標籤", "✎"), "copy": ("⧉ 複製圖", "⧉"), "focus": ("⛶ 專注", "⛶"),
                            "pipe": ("🧪 資料處理", "🧪"), "notes": ("📝 筆記", "📝"), "clim": ("🎚 色階", "🎚"), "cut": ("✂ 切線", "✂"),
                            "pin": ("📌 釘選", "📌"), "submean": ("Δ 減平均", "Δ"), "erase": ("⌫ 橡皮擦", "⌫"),
                            "more": ("⋯ 更多", "⋯ 更多")}
        self._icon_btns["more"] = self._more_btn
        self._icons_compact = False
        for key in self._icon_texts:
            self._apply_icon_text(key)
        self._apply_overflow()                            # v2.76.0：少用的收進「⋯ 更多」、只在 1D / 2D 有用的只在那邊出現
        icons.bind("<Configure>", self._on_icons_resize, add="+")
        Tooltip(self._focus_btn, "專注模式（F11，或在圖的空白處點兩下）：暫時藏起左欄、中欄、樣式列和文字結果，"
                                 "圖放到最大；再按一次 F11 或 Esc 回來")

        def bar_flow():
            fr = Flow(rows_box, bg=T.SUBTLE, highlightthickness=1, highlightbackground=T.BORDER)
            fr.pack(fill="x")
            return fr

        def lab(master, text, bold=False, fg=None):
            tk.Label(master, text=text, bg=T.SUBTLE, fg=fg or T.MUTED,
                     font=T.font(9, "bold" if bold else "normal")).pack(side="left", padx=(0, 4))

        # ---- 第一列：圖表樣式
        bar = bar_flow()
        g = bar.group()
        lab(g, "圖表樣式", True)
        self.style_preset_var = tk.StringVar(value=self.gui_settings.get("style_preset") or list(ST.STYLE_PRESETS)[0])
        cbp = ttk.Combobox(g, textvariable=self.style_preset_var, values=list(ST.STYLE_PRESETS), state="readonly",
                           width=17, font=T.font(9))
        cbp.pack(side="left", padx=(0, 6))
        cbp.bind("<<ComboboxSelected>>", lambda e: self.apply_style_preset(self.style_preset_var.get()))
        Tooltip(cbp, "一鍵換整組：字的大小、資料線寬、存圖大小一起換（論文單欄 8.5 cm、雙欄 17 cm、簡報 16:9）")
        self.cycle_var = tk.StringVar(value="色盲也分得出來（Okabe–Ito）" if self.gui_settings.get("cycle") == ST.CYCLES[
            "色盲也分得出來（Okabe–Ito）"] else "預設")
        cbc = ttk.Combobox(g, textvariable=self.cycle_var, values=list(ST.CYCLES), state="readonly", width=12,
                           font=T.font(9))
        cbc.pack(side="left", padx=(0, 6))
        cbc.bind("<<ComboboxSelected>>", lambda e: self.set_color_cycle(self.cycle_var.get()))
        Tooltip(cbc, "曲線的顏色順序：「色盲也分得出來（Okabe–Ito）」紅綠色盲、黑白列印也分得出來")
        self.style_vars = {"grid": tk.BooleanVar(value=bool(self.plot_style["grid"]))}
        tk.Checkbutton(g, text="格線", variable=self.style_vars["grid"], bg=T.SUBTLE, fg=T.TEXT,
                       activebackground=T.SUBTLE, selectcolor=T.FIELD, font=T.font(9), bd=0,
                       highlightthickness=0).pack(side="left")
        for key, label in ST.FIELDS:
            g = bar.group()
            lab(g, label)
            var = tk.StringVar(value=f"{float(self.plot_style[key]):g}")
            self.style_vars[key] = var
            ttk.Spinbox(g, from_=5, to=40, width=4, textvariable=var, command=self._schedule_restyle).pack(side="left")
        g = bar.group(right=True)
        ttk.Button(g, text="恢復預設", style="Small.TButton", command=self._reset_style).pack(side="left")

        # ---- 第二列：多張圖、圖的大小
        bar2 = bar_flow()
        g = bar2.group()
        lab(g, "多張圖", True)
        self.style_vars["layout"] = tk.StringVar(value=self.plot_style.get("layout", ST.LAYOUTS[0]))
        ttk.Combobox(g, textvariable=self.style_vars["layout"], values=ST.LAYOUTS, state="readonly",
                     width=18, font=T.font(9)).pack(side="left")
        g = bar2.group()
        lab(g, "圖的大小", True)
        self.style_vars["size_mode"] = tk.StringVar(value=self.plot_style.get("size_mode", ST.SIZE_MODES[0]))
        ttk.Combobox(g, textvariable=self.style_vars["size_mode"], values=ST.SIZE_MODES, state="readonly",
                     width=9, font=T.font(9)).pack(side="left")
        g = bar2.group()
        for key, label in (("fig_w", "寬"), ("fig_h", "高")):
            lab(g, label)
            var = tk.StringVar(value=str(int(self.plot_style.get(key, ST.DEFAULT_STYLE[key]))))
            self.style_vars[key] = var
            ttk.Spinbox(g, from_=300, to=6000, increment=50, width=5, textvariable=var,
                        command=self._schedule_restyle).pack(side="left", padx=(0, 6))
        tk.Label(g, text="px", bg=T.SUBTLE, fg=T.FAINT, font=T.font(8)).pack(side="left")
        g = bar2.group()
        ttk.Button(g, text="用目前大小", style="Small.TButton", command=self._freeze_size).pack(side="left")
        g = bar2.group(right=True)
        ttk.Button(g, text="✎ 標題、軸標籤與範圍", style="Small.TButton", command=self.edit_labels).pack(side="left")
        ttk.Button(g, text="✎ 軸名稱（所有圖）", style="Small.TButton", command=self.edit_gate_roles).pack(
            side="left", padx=(6, 0))
        for var in self.style_vars.values():
            var.trace_add("write", lambda *a: self._schedule_restyle())

        # ---- 第三列：通用設定（每個功能都在這裡）＋ 座標範圍
        bar3 = bar_flow()
        bar3._lta_region = "general"
        self.gen_vars = dict(offset=tk.StringVar(), ylog=tk.BooleanVar(), smooth=tk.StringVar(),
                             unit=tk.StringVar(value=self.gui_settings.get("current_unit", "自動")),
                             bunit=tk.StringVar(value=self.gui_settings.get("field_unit", "自動")),
                             vunit=tk.StringVar(value=self.gui_settings.get("volt_unit", "自動")))
        self.gen_widgets = {}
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
        tk.Label(g, text="/條", bg=T.SUBTLE, fg=T.FAINT, font=T.font(8)).pack(side="left", padx=(2, 0))
        w = ttk.Button(g, text="⇕ 自動", style="Small.TButton", command=self.auto_offset)
        w.pack(side="left", padx=(6, 0))
        self.gen_widgets["offset_auto"] = w
        w = ttk.Button(g, text="✎ 逐條", style="Small.TButton", command=self.edit_curve_offsets)
        w.pack(side="left", padx=(4, 0))
        Tooltip(w, "每條曲線分別設定平移量：預設等距（剛好不重疊），可以逐條改數字；"
                   "適用所有有多條曲線疊在一起的圖（1D 疊圖、指定位置疊圖、色圖右邊的切線…）")
        self.gen_widgets["offset_each"] = w
        g = bar3.group()
        self.stack_var = tk.StringVar(value=self.gui_settings.get("stack_dir", STACK_DIRS[0]))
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
        self.endlab_var = tk.BooleanVar(value=bool(self.gui_settings.get("end_labels", False)))
        w = ttk.Checkbutton(g, text="曲線旁標溫度", variable=self.endlab_var, command=self._on_end_labels)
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
        tk.Label(g, text="點", bg=T.SUBTLE, fg=T.FAINT, font=T.font(8)).pack(side="left", padx=(2, 0))
        for key in ("offset", "smooth"):
            self.gen_widgets[key].bind("<Return>", self._commit_general)
            self.gen_widgets[key].bind("<FocusOut>", self._commit_general)
        g = bar3.group()
        lab(g, "電流單位")
        w = ttk.Combobox(g, textvariable=self.gen_vars["unit"], values=list(M.UNIT_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_current_unit)
        lab(g, "電壓單位")                                   # v2.74.0
        w = ttk.Combobox(g, textvariable=self.gen_vars["vunit"], values=list(M.VOLT_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_volt_unit)
        self.gen_widgets["vunit"] = w
        Tooltip(w, "所有圖的電壓（量到的 V、偏壓、dV/dI 對 V 的橫軸）用這個單位；自動 = 照大小挑。閘極電壓（V_g、BG、TG）照自動")
        lab(g, "磁場單位")                                   # v2.56.0
        w = ttk.Combobox(g, textvariable=self.gen_vars["bunit"], values=list(M.FIELD_CHOICES), state="readonly",
                         width=5, font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", self._on_field_unit)
        self.gen_widgets["bunit"] = w
        g = bar3.group()                                     # 🧲 樣品的 holder（每個資料庫）：B⊥ / B∥ 是哪個方向
        lab(g, "樣品 holder")
        self._holder_var = tk.StringVar(value="平行板")
        w = ttk.Combobox(g, textvariable=self._holder_var, values=list(M.HOLDERS), state="readonly", width=7,
                         font=T.font(9))
        w.pack(side="left")
        w.bind("<<ComboboxSelected>>", lambda e: self.set_holder(self._holder_var.get()))
        Tooltip(w, lambda: "樣品放在哪一種量測 holder（這個資料庫）：平行板 = y 垂直樣品（B⊥）、x、z 平行（B∥x、B∥z）；"
                           "垂直板 = z 垂直樣品（B⊥）、x、y 平行（B∥x、B∥y）。清單、所有圖的軸名稱跟著改。目前：" + self.holder())
        self._holder_cb = w
        self._apply_current_unit()
        tip = ("通用設定：數值依功能各自記住（例如 IV 的平移是 mV、dV/dI 是 Ω），變灰 = 這個功能沒有。"
               "疊圖平移可以用滑鼠滾輪調整；要單獨移動某一條，在逐筆設定表改「平移（這一筆）」。"
               "座標範圍：灰字 = 現在自動的範圍（整張圖），直接改成想要的數字按 Enter；有好幾張子圖時先在左邊選哪一張；"
               "用工具列放大鏡框選後按「套用」可以固定那個範圍；「自動」= 回到整張圖。每個功能、每張子圖各自記住。")
        info = tk.Label(g, text="ⓘ", bg=T.SUBTLE, fg=T.FAINT, font=T.font(10), cursor="question_arrow")
        info.pack(side="left", padx=(8, 0))
        Tooltip(info, tip)
        self.range_vars, self.range_entries = {}, {}
        self._range_auto, self._range_dirty, self._range_ax_idx, self._range_ax_map = {}, set(), 0, []
        for axis in ("x", "y"):
            g = bar3.group()
            if axis == "x":
                lab(g, "座標範圍", True)
                # 哪一張子圖（色圖、右邊的切線…每張各自記住）；只有一張圖時不顯示
                self._range_ax_var = tk.StringVar()
                self._range_ax_box = ttk.Combobox(g, textvariable=self._range_ax_var, state="readonly", width=10,
                                                  font=T.font(9))
                self._range_ax_box.bind("<<ComboboxSelected>>", lambda e: self._on_range_axis())
                Tooltip(self._range_ax_box, "要調整哪一張圖的範圍（每張子圖各自記住）")
                self._range_ax_group = g
            tk.Label(g, text=axis.upper(), bg=T.SUBTLE, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left", padx=(4, 2))
            for end in ("lo", "hi"):
                var = tk.StringVar()
                e = ttk.Entry(g, textvariable=var, width=7, style="Auto.TEntry")
                e.pack(side="left")
                e.bind("<Return>", lambda ev: self._set_range_from_row())
                e.bind("<KP_Enter>", lambda ev: self._set_range_from_row())
                e.bind("<Key>", lambda ev, k=(axis, end): self._range_typed(ev, k), add="+")
                Tooltip(e, "灰字 = 現在自動的範圍（看得到整張圖）；直接改成想要的數字，按 Enter 或「套用」。"
                           "用工具列的放大鏡框選後按「套用」也可以把那個範圍固定下來；「自動」= 回到整張圖")
                self.range_vars[(axis, end)] = var
                self.range_entries[(axis, end)] = e
                if end == "lo":
                    tk.Label(g, text="~", bg=T.SUBTLE, fg=T.MUTED).pack(side="left")
        g = bar3.group()
        ttk.Button(g, text="套用", style="Small.TButton", command=self._set_range_from_row).pack(side="left")
        ttk.Button(g, text="自動", style="Small.TButton",
                   command=lambda: self._set_range_from_row(clear=True)).pack(side="left", padx=(4, 0))
        sb = ttk.Button(g, text="套到同類", style="Small.TButton", command=self.share_range)
        sb.pack(side="left", padx=(4, 0))
        Tooltip(sb, "把這張圖的範圍套到所有「軸名稱一樣」的圖：例如 X 軸是 B⊥ (μT) → 所有磁場色圖、切換電流、疊圖…都只看這段；"
                    "那張圖自己改過的優先；按「自動」一起取消")
        # 三列都可以收起來，讓圖有更多空間（螢幕矮時預設全部收起，只留一排小圖示）
        self._style_rows = {"style": bar, "size": bar2, "general": bar3}
        for var in list(self.range_vars.values()) + [self.gen_vars["ylog"], self.gen_vars["offset"]]:
            var.trace_add("write", lambda *a: self._refresh_row_btns())
        opened = self.gui_settings.get("style_rows_open")
        if opened is None:
            opened = []                                   # v2.76.0：預設都收起來（只留一排按鈕，圖最大）
        self._set_style_rows(self._rows_limit(self._rows_set(opened)))

    def _on_icons_resize(self, e):
        """那排小按鈕太窄（例如 1366×768、125%）→ 右邊幾個按鈕只顯示圖示，工具列就能和它們擠進同一行。"""
        row = self._icon_row
        if not self._icons_compact:                       # 完整文字時量一次整排需要多寬
            try:
                need = sum(int(g.winfo_reqwidth()) for g, _ in row.groups) + row.gap * (len(row.groups) + 1)
                if need > 50:
                    self._icons_full_need = need
            except Exception:
                pass
        need = getattr(self, "_icons_full_need", None) or T.px(640)
        compact = e.width < need
        if compact != self._icons_compact:
            self._icons_compact = compact
            for key in self._icon_texts:
                self._apply_icon_text(key)
            self._apply_overflow()
            self._icon_row.after_idle(self._icon_row.reflow)

    # v2.76.0（使用者 2026-12-18「按鈕介面太複雜，一般人也要一目瞭然」）：圖上方那排按鈕
    #   · 只在 1D / 2D 有用的只在那邊出現（色階、切線是 2D 的；橡皮擦是 1D 的）
    #   · 比較少用的（標籤、釘選、筆記）一律收進「⋯ 更多」；窄螢幕再多收幾個
    ICON_ORDER = {"main": ("pipe", "notes", "clim", "submean", "erase", "cut"),
                  "right": ("labels", "copy", "pin", "focus")}
    ICON_ONLY = {"clim": "2D", "cut": "2D", "erase": "1D"}
    ICON_MORE = ("labels", "pin", "notes")              # 一律在「⋯ 更多」裡
    SIMPLE_MORE = ("pipe", "clim", "submean", "erase", "cut", "focus")    # 簡單模式也收進「⋯ 更多」
    OVERFLOW = ("notes", "clim", "submean", "cut")      # 窄螢幕時也收進「⋯」的按鈕（比較少用的）

    def icon_shown(self, key):
        """圖上方那排按鈕現在有沒有直接顯示（沒有 → 在「⋯ 更多」裡，或這一類資料用不到）。"""
        only = self.ICON_ONLY.get(key)
        if only and only != getattr(self, "category", "1D"):
            return False
        if key in self.ICON_MORE:
            return False
        if self.ui_simple() and key in self.SIMPLE_MORE:     # v2.78.0 簡單模式：只留 ⧉ 複製圖，其他收進「⋯ 更多」
            return False
        return not (getattr(self, "_icons_compact", False) and key in self.OVERFLOW)

    def icon_where(self, key):
        """按鈕在哪裡（Ctrl+K「只帶我去」、找功能用）："bar"（直接看得到）、"more"（⋯ 更多裡）、"1D" / "2D"（要切過去才有）。"""
        only = self.ICON_ONLY.get(key)
        if only and only != getattr(self, "category", "1D"):
            return only
        return "bar" if self.icon_shown(key) else "more"

    def _icon_anchor(self, key):
        """選單要從哪個按鈕下面跳出來：按鈕收起來了就從「⋯ 更多」。"""
        b = getattr(self, "_icon_btns", {}).get(key)
        return b if b is not None and self.icon_shown(key) else self._more_btn

    def _apply_overflow(self):
        btns = getattr(self, "_icon_btns", {})
        try:
            simple = self.ui_simple()
            for _key, (b, _t) in (getattr(self, "_row_btns", None) or {}).items():     # 簡單模式：圖的設定三顆收進「⋯ 更多」
                b.pack_forget()
                if not simple:
                    b.pack(side="left", padx=(0, 4))
            for grp, keys in self.ICON_ORDER.items():
                for key in keys:
                    b = btns.get(key)
                    if b is not None:
                        b.pack_forget()
                if grp == "main":
                    self._more_btn.pack_forget()
                for key in keys:                            # 照固定的順序重新排（不會因為收起來又放回去而亂掉）
                    b = btns.get(key)
                    if b is not None and self.icon_shown(key):
                        b.pack(side="left", padx=(4, 0) if grp == "main" else (0, 4))
                if grp == "main":
                    self._more_btn.pack(side="left", padx=(4, 0))
            row = getattr(self, "_icon_row", None)
            if row is not None:
                row.after_idle(row.reflow)
        except (tk.TclError, AttributeError):
            pass

    def _more_items(self):
        """「⋯ 更多」裡有什麼：[(文字, 動作)]；("", None) = 分隔線。"""
        items = []
        hid = lambda k: not self.icon_shown(k) and self.icon_where(k) == "more"     # noqa: E731
        if self.ui_simple():                              # 簡單模式：圖的設定三列、資料處理也從這裡開
            for key, (_b, text) in (getattr(self, "_row_btns", None) or {}).items():
                items.append((text + "（圖的設定）", lambda k=key: self._toggle_row(k)))
            if hid("pipe"):
                items.append(("🧪 資料處理（平滑、扣背景、微分…）", self.open_pipeline))
            if hid("erase"):
                items.append(("⌫ 橡皮擦（拿掉跳點）", self.toggle_eraser))
            if hid("focus"):
                items.append(("⛶ 專注（只看圖）", self._icon_btns["focus"].invoke))
            items.append(("", None))
        if hid("labels"):
            items.append(("✎ 標題、軸標籤、每張子圖的範圍", self.edit_labels))
        items.append(("🗂 歷史圖（每次畫的圖都記著：勾選幾筆疊在一起比較）", self.open_history))
        if hid("pin"):
            items.append(("📌 釘選目前的圖（改參數後並排比較）", self.pin_figure))
        if hid("notes"):
            full = self._icon_texts.get("notes", ("📝 筆記", ""))[0]
            items.append((full.replace("📝 筆記", "📝 分析筆記"), self.open_notes))
        if hid("clim"):
            items.append(("🎚 色階（直方圖 · gamma）", self.open_clim))
        if hid("submean"):
            items.append((("✓ " if self.submean_on() else "") + "Δ 減平均（每條掃描減自己的平均）", self.toggle_submean))
        if hid("cut"):
            items.append(("✂ 切線（一組切線、複製貼上、斜率）…",
                          lambda: self._cuts_ui().cut_menu(self, self._more_btn)))
        items.append(("🌙 深色模式" + ("（開著：點一下回到淺色）" if T.DARK else "（存圖照樣白底）"), self.toggle_dark))
        items.append((("✓ " if self.rows_side() else "") + "▤ 設定列放在圖的右邊（不把圖往下擠）", self.set_rows_side))
        items.append((("✓ " if getattr(self, "_undocked", False) else "") + "⧉ 圖拖出成獨立視窗（第二個螢幕）", self.undock_figure))
        items.append(("🧺 加入簡報籃（Ctrl+B）", self.add_to_basket))
        items.append(("🧺 簡報籃：排順序、一次輸出 PowerPoint", self.open_basket))
        items.append(("🧪 樣品總覽（製程、標籤、這個資料庫的 run）", self.open_sample_overview))
        items.append(("📊 分析範本：套到很多筆 → 總表、報告", lambda: self.open_summary()))
        items.append(("📜 複製成 Python 程式碼（貼進 Jupyter 畫出一樣的圖）", self.copy_python))
        items.append(("🌐 存成互動 HTML（對方用瀏覽器縮放、看數值）", self.save_html_dialog))
        items.append(("🌡 冷凍機 log（量測時的溫度）", lambda: self.open_fridge()))
        items.append(("", None))
        items.append(("🔍 找功能、設定在哪裡（Ctrl+K）", lambda: self._guide().CommandPalette(self)))
        items.append(("⌨ 快捷鍵（?）", lambda: self._cheats().show_shortcuts(self)))
        items.append(("❔ 怎麼做（手動調 B₀、holder、切線…）", lambda: self.show_howto(None)))
        return items

    def save_html(self, path=None, fig=None):
        """存成可以互動的 HTML（v2.77.0，學 arbok-inspector）：瀏覽器打開可以縮放、看數值，不用網路、不用裝軟體。回傳說明。"""
        from ..core import htmlfig as HF
        fig = fig or self.fig
        if path is None:
            path = filedialog.asksaveasfilename(title="存成互動 HTML", initialdir=self._out_dir(),
                                                initialfile=self._default_name() + ".html", defaultextension=".html",
                                                filetypes=[("HTML", "*.html")])
            if not path:
                return None
        a = self.current.get(self.category)
        ids = [it.run_id for it in (getattr(self, "last_items", None) or [])]
        note = (f"{self.db.name if self.db else ''}　{a.title(self.probe) if a else ''}　run "
                + ", ".join(str(i) for i in ids[:12]) + ("…" if len(ids) > 12 else ""))
        text = HF.to_html(fig, title=(a.title(self.probe) if a else ""), note=note)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return "互動 HTML：瀏覽器打開可以縮放、看數值"

    def save_html_dialog(self):
        """⋯ 更多 →「🌐 存成互動 HTML」：和存圖一樣（全部的點、量測中的線不存），只是格式是 HTML。"""
        if self.result is None:
            self.status("先畫一張圖，再存成 HTML", "warn")
            return None
        path = filedialog.asksaveasfilename(title="存成互動 HTML", initialdir=self._out_dir(),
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

    def _more_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        for label, fn in self._more_items():
            if not label:
                m.add_separator()
            else:
                m.add_command(label=label, command=fn)
        m.add_separator()
        sample = self.current_sample()                   # v2.55.0：不用回到 Yeep Hub 再按
        m.add_command(label=f"📤 把樣品 {sample} 傳給 Magic Tool" if sample else "📤 傳給 Magic Tool（檔名看不出樣品編號）",
                      command=self.send_sample_to_magictool, state="normal" if sample else "disabled")
        self._last_more_menu = m                          # 測試用
        try:
            m.tk_popup(self._more_btn.winfo_rootx(), self._more_btn.winfo_rooty() + self._more_btn.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                pass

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
            g["theme_base"] = self.DARK_BASE
        else:
            prev = g.pop("theme_base_light", "")
            if prev:
                g["theme_base"] = prev
            else:
                g.pop("theme_base", None)
        try:
            ST.save_settings(g)
        except Exception:
            pass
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
            pass
        self._restyle()
        try:
            self._refresh_export_choice()
        except Exception:
            pass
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
            pass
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
                self._schedule_plot(delay=10)          # 排列方式改了要重新排版
                return
            if any(old.get(k) != self.plot_style.get(k) for k in ("size_mode", "fig_w", "fig_h")):
                self._plot_need = self._panel_need()
                self._layout_plot()
                self.root.after(220, self._after_resize_redraw)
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
        sl = tk.Label(bar, textvariable=self.status_var, bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w",
                      cursor="hand2", width=1)
        sl.pack(side="left", fill="x", expand=True)
        for w in (sl, self.status_dot):
            w.bind("<Button-1>", lambda e: self._cheats().show_messages(self))
        Tooltip(sl, lambda: (self.status_var.get() + "\n\n" if self.status_var.get() else "")
                + "點一下看最近的訊息（不會漏看被蓋掉的提示）")
        from .. import __version__
        tk.Label(bar, text=f"v{__version__}", bg=T.CARD, fg=T.FAINT, font=T.font(8, "bold")).pack(side="right", padx=(4, 10))
        self.net_lab = tk.Label(bar, text="🌐 網路", bg=T.CARD, fg=T.FAINT, cursor="hand2", font=T.font(9))
        self.net_lab.pack(side="right", padx=(6, 6))                 # 常駐：已連線 / 離線 / 離線模式、幾筆待同步
        self.net_lab.bind("<Button-1>", lambda e: self.net_menu(e))
        Tooltip(self.net_lab, lambda: self._net_tip())
        self.ai_lab = tk.Label(bar, text="🤖 AI 連線：關", bg=T.CARD, fg=T.FAINT, cursor="hand2", font=T.font(9))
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

    # ================================================================== 主色
    def _apply_accent(self):
        a = T.setup_ttk(self.style, self.category)
        self.cond_bar.set_accent(self.category)
        for it in self.probe_bar.items.values():
            it["accent"] = self.category
        self.probe_bar.paint()
        self.logo_mark.configure(fg=a["main"])
        self.prm_icon.configure(fg=a["main"])
        self.plot_icon.configure(bg=a["soft"], fg=a["main"])
        self.text.tag_configure("head", foreground=a["text"])
        if hasattr(self, "_icon_btns"):
            self._apply_overflow()                        # v2.76.0：色階 / 切線只在 2D、橡皮擦只在 1D

    # ================================================================== 資料庫
    def _scan_dbs(self, open_newest=False):
        root_dir = self.settings.get("data_root")
        if not root_dir or not os.path.isdir(root_dir):
            self.status(f"settings.toml 的 data_root 不存在（{root_dir}），請用「開啟檔案」", "warn")
            return
        gen = self._gen

        def work():
            try:
                dbs = sorted(find_dbs(root_dir), key=db_mtime, reverse=True)
            except Exception as e:
                dbs = []
                self._queue.put(("status", (f"掃描資料夾失敗：{e}", "error")))
            self._queue.put(("dblist", (dbs, open_newest and gen == self._gen and self.db is None)))
        threading.Thread(target=work, daemon=True).start()
        if self.db is None:
            self.status(f"正在搜尋 {root_dir} 底下的 .db …", "busy")

    def _watch_new_dbs(self):
        """追蹤資料夾：量測中新產生的 .db 自動加進資料庫清單（背景掃描，不卡畫面）。"""
        root_dir = self.settings.get("data_root")
        if not root_dir or not os.path.isdir(root_dir) or getattr(self, "_watching", False):
            return
        self._watching = True
        known = set((getattr(self, "_db_paths", None) or {}).values())

        def work():
            try:
                dbs = sorted(find_dbs(root_dir), key=db_mtime, reverse=True)
                new = [p for p in dbs if p not in known]
                if new and known:
                    self._queue.put(("dblist_new", (dbs, new)))
            except Exception:
                pass
            finally:
                self._watching = False
        threading.Thread(target=work, name="lta-watch-dbs", daemon=True).start()

    def _set_db_list(self, dbs):
        names = {}
        base = [os.path.basename(p) for p in dbs]
        for p, b in zip(dbs, base):              # 只顯示資料庫名稱；同名的才加資料夾名稱（完整路徑在滑鼠提示）
            label = b if base.count(b) == 1 else f"{b}（{os.path.basename(os.path.dirname(p))}）"
            names[label if label not in names else p] = p
        if self.db and self.db.path not in names.values():
            lab = os.path.basename(self.db.path)
            names[lab if lab not in names else self.db.path] = self.db.path
        self._db_paths = names
        self.db_combo["values"] = list(names)
        if self.db:                                  # 名稱的寫法可能變了 → 目前的資料庫跟著換成新名稱
            cur = next((k for k, v in names.items() if v == self.db.path), None)
            if cur:
                self.db_var.set(cur)

    def _browse_db(self):
        init = self.db.folder if self.db else (self.settings.get("data_root") or os.getcwd())
        path = filedialog.askopenfilename(title="選擇 qcodes 資料庫", initialdir=init,
                                          filetypes=[("qcodes database", "*.db"), ("all", "*.*")])
        if path:
            self.open_db(path)

    def open_db(self, path, cache=None, sync=False):
        """開啟資料庫：讀 run 清單在背景執行（大檔、雲端同步資料夾也不會卡住畫面）。"""
        if not path:
            return
        self._open_gen = getattr(self, "_open_gen", 0) + 1
        og = self._open_gen
        self._open_t = time.time()
        self.perf.action = "開資料庫"
        if sync or cache is not None:
            try:
                db = QDB(path)
                runs = db.runs()
            except Exception as e:
                self._open_failed(path, e)
                return
            self._finish_open(db, runs, cache)
            return
        self.status(f"正在讀取 {os.path.basename(path)}…", "busy")
        self._set_busy((0, 0, f"讀取 {os.path.basename(path)}"))
        self.root.config(cursor="watch")

        def work():
            for attempt in range(3):                 # 同步中的檔案可能暫時被鎖住 → 稍等再試
                try:
                    db = QDB(path)
                    runs = db.runs()
                    self._queue.put(("opened", (og, db, runs)))
                    return
                except sqlite3.OperationalError as e:
                    err = e
                    time.sleep(0.8)
                except Exception as e:
                    err = e
                    break
            self._queue.put(("open_failed", (og, path, err)))
        threading.Thread(target=work, daemon=True).start()

    def _open_failed(self, path, e):
        self.root.config(cursor="")
        self._set_busy(None)
        hint = ""
        if isinstance(e, sqlite3.OperationalError):
            hint = "\n\n檔案可能正在被量測程式寫入或雲端同步中，請稍後按「重新整理」再試。"
        messagebox.showerror("無法開啟", f"{path}\n\n{e}{hint}", parent=self.root)
        self.status(f"無法開啟：{e}", "error")

    def _finish_open(self, db, runs, cache=None):
        self.root.config(cursor="")
        self._set_busy(None)
        try:
            if not getattr(self, "_startup_logged", False):
                self._startup_logged = True
                self.perf.record("startup", s=time.time() - self._t_init, runs=len(runs))
            self.perf.record("open_db", s=time.time() - getattr(self, "_open_t", time.time()), runs=len(runs))
        except Exception:
            pass
        if self.db is not None:                          # 換資料庫前先把舊的存好（含 Ctrl+Z 紀錄）
            if self._save_job is not None:
                self.root.after_cancel(self._save_job)
            self._save_per_run()
        self._gen += 1
        if isinstance(cache, dict):                     # 舊版留下的 dict
            rc = RunCache(self._cache_budget())
            for k, v in cache.items():
                rc[k] = v
            cache = rc
        self.db, self.cache, self.all_runs = db, (cache if cache is not None else RunCache(self._cache_budget())), runs
        if getattr(self, "_pending_run", None) is not None:   # 別的軟體叫我開這個資料庫的某個 run（v2.54.0）
            self.root.after(300, self._select_pending_run)
        self._tg_done = {r.run_id for r in runs if r.duration_s == r.duration_s}   # 已經量完的不通知
        self._thumb_png = {}
        self.__dict__.pop("_thumbs", None)
        self._mtime = db_mtime(db.path)
        self._load_per_run()
        self._snap_col_vals = {}
        self.__dict__.pop("_snap_cache", None)
        self._load_snap_col()                          # 這個資料庫選過清單的「ⓘ 儀器設定」欄：背景讀
        try:
            self._holder_var.set(self.holder())
        except (AttributeError, tk.TclError):
            pass
        self._update_holder_bar()                      # 有 x / y / z 磁場、還沒選過 holder → 清單上面問
        self._apply_saved_params()
        keep_view = cache is None and self.gui_settings.get("restore_view", True)
        saved_cond = (self._view.get("cond") or {}) if keep_view else {}
        self.cond = {c: saved_cond.get(c, "all") if cache is None else self.cond.get(c, "all") for c in CATS}
        self.cond["1D"] = "all"
        if cache is None:
            have = {r.probe for r in self.all_runs}
            saved_probe = self._view.get("probe") if keep_view else None
            self.probe = saved_probe if saved_probe in have else ("4" if "4" in have or not have else "2")
        if self.category == "2D" and self.cond.get("2D", "all") == "all":
            self.cond["2D"] = self._default_2d_cond()
        self.cond_bar.select(self.cond.get(self.category, "all"), notify=False)
        label = next((k for k, v in self._db_paths.items() if v == db.path), None)
        if label is None:
            label = os.path.basename(db.path)
            if label in self._db_paths:
                label = f"{label}（{os.path.basename(os.path.dirname(db.path))}）"
            if label in self._db_paths:
                label = db.path
            self._db_paths[label] = db.path
            self.db_combo["values"] = list(self._db_paths)
        self.db_var.set(label)
        self.root.title(f"低溫量測分析 — {db.name}")
        if cache is None:                                  # 換資料庫：上一個資料庫藏起來的選取、只看選取不帶過來
            self._held_sel = set()
            self._only_sel = None
            big = len(runs) > self.BIG_DB                  # v2.77.0：大的資料庫一開只列最近 7 天（📅 改）
            self._date_filter = ("days", 7) if big else None
            try:
                self._date_btn.configure(text="📅 7 天" if big else "📅")
            except (tk.TclError, AttributeError):
                pass
        self._fill_tree()
        self._preload()
        n2 = sum(r.is_2d for r in runs)
        self.status(f"已開啟 {db.name}：{len(runs)} 筆（1D {len(runs) - n2}、2D {n2}），背景載入中…"
                    + ("　大的資料庫：清單先列最近 7 天（📅 改成全部）" if self._date_filter else ""), "busy")
        self._welcome()
        if cache is None and self.gui_settings.get("restore_view", True):
            self._restore_view()
        if cache is None:
            self._ensure_nonempty_kind()
        if cache is None and self._open_req:
            self.root.after(50, self._apply_open_request)

    def _sweep_temp(self):
        if os.environ.get("LTA_SELFTEST") or self._dead:
            return
        self._bg(lambda: TMP.sweep_old("lta_"), lambda n, err: self._refresh_temp_count())

    def _setup_yeep_links(self):
        """yeep:// 連結（Telegram、其他自製軟體一鍵開啟）：背景註冊到 HKCU，不需要系統管理員；只有 Windows。"""
        if os.name != "nt" or os.environ.get("LTA_NO_YEEP_REGISTER"):
            return
        from ..core import yeepurl

        def work():
            self._yeep_status = yeepurl.setup_lta(TOOL_ROOT)
        threading.Thread(target=work, daemon=True).start()

    def _apply_open_request(self):
        """命令列 --run / --guid / --result、yeep:// 連結、「開啟結果檔」：資料庫開好之後選 run、
        切到當時的分析功能、套回參數；找不到就在狀態列說明（不當掉）。"""
        req, self._open_req = self._open_req, None
        if not req or self.db is None:
            return
        if req.get("problem"):
            self.status(f"⚠ 開啟：{req['problem']}", "error")
            return
        rids = list(req.get("runs") or ([req["run"]] if req.get("run") is not None else []))
        if not rids:
            return
        ids = {r.run_id for r in self.all_runs}
        bad = [r for r in rids if r not in ids]
        if bad:
            rng = f"（這個資料庫有 run {min(ids)}–{max(ids)}）" if ids else "（這個資料庫沒有任何 run）"
            self.status(f"⚠ {self.db.name} 裡沒有 run {'、'.join(map(str, bad))}{rng}", "error")
            rids = [r for r in rids if r in ids]
            if not rids:
                return
        try:
            self.select_run_ids(rids)
        except Exception as e:
            self.status(f"⚠ 選不到 run {rids[0]}：{e}", "error")
            return
        tag = f"run {rids[0]}" if len(rids) == 1 else f"run {min(rids)}–{max(rids)}（{len(rids)} 筆）"
        name = req.get("analysis")
        if not name:
            if not bad:
                self.status(f"已開啟 {self.db.name} 的 {tag}", "ok")
            return
        cat = "1D" if not self.db.info(rids[0]).is_2d else "2D"
        a = next((x for x in self.analyses.get(cat, []) if x.name == name), None)
        if a is None:
            self.status(f"已選 {tag}；這一版沒有「{name}」這個功能（可能改名了），請自己選功能", "error")
            return
        try:
            from .guide import goto_feature
            goto_feature(self, a.name)
            n = self.restore_params(req.get("params") or {})
            self.status(f"已重現結果：{self.db.name} 的 {tag} ·「{a.name}」，套回 {n} 個參數", "ok")
        except Exception as e:
            traceback.print_exc()
            self.status(f"⚠ 重現結果時出錯：{e}", "error")

    def restore_params(self, params):
        """把結果檔裡的參數套回目前的功能（不認得的參數略過；逐筆參數依 run 套回）。回傳套用的數量。"""
        a = self.current[self.category]
        glob, per = group_params(a)
        gkeys = {q.key: q for q in glob}
        vals = {}
        from ..core.registry import migrate_params as _mig
        params = _mig(params or {}, [a])                  # 舊版結果檔的參數名字 → 現在的
        for k, v in (params or {}).items():
            q = gkeys.get(k)
            if q is None or isinstance(v, dict):
                continue
            if v is None:
                v = q.default
            vals[k] = bool(v) if q.kind == "bool" else ("" if v == "" else str(v) if not isinstance(v, str) else v)
        n = len(vals)
        pkeys = {q.key for q in per}
        per_done = False
        for k, mapping in (params or {}).items():
            if k in pkeys and isinstance(mapping, dict) and mapping:
                for rid, v in mapping.items():
                    try:
                        self._set_raw(a.store_key, k, int(rid), "" if v is None else str(v))
                        per_done = True
                    except (TypeError, ValueError):
                        continue
                n += 1
        if vals:
            self.set_params(vals)
        if per_done:
            self._save_per_run()
            self._refresh_item_table()
            self._schedule_plot(delay=50)
        return n

    def open_result_file(self, path=None):
        """▾ 工具 →「開啟結果檔」：讀 .mtres.json，回到當時的資料庫、run、分析功能和參數，重畫那張圖。"""
        from ..core import openrun as OR
        if path is None:
            path = filedialog.askopenfilename(
                parent=self.root, title="開啟結果檔（重現當時的圖）",
                initialdir=self.gui_settings.get("result_dir") or (self.db.folder if self.db else None),
                filetypes=[("結果檔", "*.mtres.json"), ("JSON", "*.json")])
        if not path:
            return None
        info = OR.resolve_full(OR.OpenRequest(result=path), self.settings.get("data_root"))
        if info["problem"]:
            messagebox.showerror("開啟結果檔", info["problem"], parent=self.root)
            self.status(f"⚠ {info['problem']}", "error")
            return info
        self._open_req = dict(runs=info["runs"], analysis=info["analysis"], params=info["params"])
        same = self.db is not None and os.path.normcase(os.path.abspath(self.db.path)) == os.path.normcase(info["db"])
        if same:
            self._apply_open_request()
        else:
            self.status(f"開啟結果檔：讀取 {os.path.basename(info['db'])}…", "busy")
            self.open_db(info["db"])
        return info

    def select_run_ids(self, ids):
        """切到這幾筆 run 的量測方式、種類並選取（篩選把它藏起來時先清掉篩選）。"""
        infos = [self.db.info(r) for r in ids]
        first = infos[0]
        self.probe_bar.select(first.probe)
        self.kind_bar.select("1D" if not first.is_2d else f"2D:{first.condition}")
        shown = set(self.tree.get_children())
        if any(str(r) not in shown for r in ids):
            self.filter_var.set("")
            shown = set(self.tree.get_children())
        missing = [str(r) for r in ids if str(r) not in shown]
        if missing:
            raise ValueError(f"清單裡找不到 run {', '.join(missing)}（可能量測方式或種類不同，請分開選）")
        self.tree.selection_set([str(r) for r in ids])
        self.tree.see(str(ids[0]))
        self._on_select()

    def _preload_order(self):
        """背景先讀哪些：清單上看得到的（新的在前）→ 其他的；大的資料庫（📅 只看幾天）只讀看得到的，其他的要畫才讀。"""
        try:
            shown = [r.run_id for r in sorted(self._visible_runs(), key=lambda r: -r.run_id)]
        except Exception:
            shown = []
        if getattr(self, "_date_filter", None) and len(self.all_runs) > self.BIG_DB:
            return shown
        seen = set(shown)
        return shown + [r.run_id for r in sorted(self.all_runs, key=lambda r: -r.run_id) if r.run_id not in seen]

    def _preload(self):
        """背景掃過每一筆 run：算範圍（掃描方向）、縮圖；記憶體快取還有空間才留在記憶體。

        舊版把所有 run 全部讀進記憶體，大的資料庫在記憶體小的電腦會閃退；現在最多用到快取上限的 60%，
        其餘的 run 讀完算好範圍就放掉，要畫的時候再讀。
        v2.77.0：算好的範圍記在電腦上（core/rangecache，照 GUID ＋ 點數），下次開同一個資料庫不用再讀一遍；
        清單上看得到的先讀。"""
        from ..core import rangecache as RC
        gen, db, ids = self._gen, self.db, self._preload_order()
        cache = self.cache
        thumbs = not self.lite
        disk = RC.load(db.path)
        for r in self.all_runs:                            # 記得的範圍先放上去（不用讀資料）
            if r.ranges is None:
                got = RC.get(disk, r)
                if got is not None:
                    r.ranges = got

        def work():
            dirty = 0
            for k, rid in enumerate(ids):
                if gen != self._gen or self._dead:
                    break
                try:
                    info = db.info(rid)
                except Exception:
                    info = None
                ds = cache.get(rid)
                need = info is not None and (info.ranges is None or
                                             (thumbs and (rid, info.n_points) not in self._thumb_png))
                if ds is None and (need or cache.total < cache.budget * 0.6):
                    try:
                        ds = db.load(rid)
                    except MemoryError:
                        cache.clear()
                        self._queue.put(("status", ("記憶體不足：已清空資料快取，停止背景預讀（要畫的資料還是會讀）", "warn")))
                        return
                    except Exception:
                        ds = None
                    if ds is not None and cache.fits(ds, 0.6):
                        cache[rid] = ds
                if info is not None:
                    try:
                        if info.ranges is None:
                            info.ranges = compute_ranges(ds) if ds is not None else {}
                            if ds is not None and info.duration_s == info.duration_s:     # 量完的才記（量測中的會變）
                                RC.put(disk, info)
                                dirty += 1
                        key = (rid, info.n_points)
                        if thumbs and ds is not None and key not in self._thumb_png:
                            self._thumb_png[key] = self._thumb_png_bytes(ds, info)
                        if ds is not None:
                            self._health_from(db, rid, ds)      # v2.81.0：資料體檢
                    except Exception:
                        pass
                ds = None                                   # 沒放進快取的就讓它被回收
                if dirty >= 200:
                    RC.save(db.path, disk)
                    dirty = 0
                if k % 10 == 0 or k == len(ids) - 1:
                    self._queue.put(("loaded", (gen, k + 1, len(ids))))
            if dirty:
                RC.save(db.path, disk)
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- 記憶體上限、舊電腦模式
    LITE_CHOICES = ["自動", "開", "關"]

    @property
    def lite(self):
        """舊電腦模式：設定「自動」時，記憶體 < 8 GB 或 CPU ≤ 4 核就開。"""
        mode = self.gui_settings.get("lite_mode", "自動")
        if mode == "開":
            return True
        if mode == "關":
            return False
        if not hasattr(App, "_old_pc"):
            App._old_pc = sysinfo.is_old_pc()
        return App._old_pc

    def _cache_budget(self):
        mb = self.gui_settings.get("cache_mb")
        try:
            if mb not in (None, "", "自動"):
                return max(int(float(mb)), 64) * 1024 ** 2
        except (TypeError, ValueError):
            pass
        return sysinfo.cache_budget(self.lite)

    def _apply_lite_rc(self):
        import matplotlib as mpl
        mpl.rcParams["agg.path.chunksize"] = 10000          # 非常多點的線分段畫，避免 Agg 溢位而出錯
        mpl.rcParams["path.simplify"] = True
        mpl.rcParams["path.simplify_threshold"] = 0.5 if self.lite else 1 / 9

    LITE_MAX_POINTS = 4000

    def _decimate_lines(self, fig):
        """舊電腦模式：螢幕上一條線超過 4000 點時先抽點（每一段保留最大、最小值，尖峰不會不見）。
        存圖時會換回全部的點（見 _full_data）。"""
        if not self.lite:
            return
        import matplotlib.lines as mlines
        n_max = self.LITE_MAX_POINTS
        for ln in fig.findobj(mlines.Line2D):
            if getattr(ln, "lta_full", None) is not None:
                continue
            x, y = ln.get_xdata(orig=True), ln.get_ydata(orig=True)
            try:
                x, y = np.asarray(x, float), np.asarray(y, float)
            except (TypeError, ValueError):
                continue
            if x.ndim != 1 or len(x) <= n_max or len(x) != len(y):
                continue
            bins = n_max // 2
            edges = np.linspace(0, len(x), bins + 1).astype(int)
            idx = []
            for a, b in zip(edges[:-1], edges[1:]):
                if b <= a:
                    continue
                seg = y[a:b]
                if not np.isfinite(seg).any():
                    idx.append(a)
                    continue
                i1, i2 = a + int(np.nanargmin(seg)), a + int(np.nanargmax(seg))
                idx.extend(sorted((i1, i2)))
            idx = np.unique(np.r_[0, idx, len(x) - 1])
            ln.lta_full = (x, y)
            ln.set_data(x[idx], y[idx])

    MAP_MAX_SIDE = 1400          # 螢幕上的色圖每邊最多幾格（再多螢幕也顯示不出來，只會變慢）

    def _decimate_maps(self, fig):
        """很大的色圖（例如 3000 × 2000）：螢幕上先用每隔幾格取一格的版本畫（快很多），
        存圖、複製圖時換回完整解析度（見 _full_data）；滑鼠讀值、色階直方圖一律用完整的資料。"""
        lim = int(self.gui_settings.get("map_max_side", self.MAP_MAX_SIDE) or 0)
        if lim <= 0:
            return
        for ax in fig.axes:
            for im in ax.images:
                if getattr(im, "lta_grid", None) is None or getattr(im, "lta_fullimg", None) is not None:
                    continue
                A = im.get_array()
                if A is None or A.ndim != 2 or max(A.shape) <= lim:
                    continue
                ky, kx = (max(1, int(np.ceil(n / lim))) for n in A.shape)
                im.lta_fullimg = A
                im.set_data(A[::ky, ::kx])

    def _full_data(self, fig):
        """存圖前：把抽點的線、降解析度的色圖換回全部的資料。回傳還原用的函式。"""
        import matplotlib.lines as mlines
        swapped, imgs = [], []
        for ln in fig.findobj(mlines.Line2D):
            full = getattr(ln, "lta_full", None)
            if full is not None:
                swapped.append((ln, ln.get_xdata(orig=True), ln.get_ydata(orig=True)))
                ln.set_data(*full)
        for ax in fig.axes:
            for im in ax.images:
                full = getattr(im, "lta_fullimg", None)
                if full is not None:
                    imgs.append((im, im.get_array()))
                    im.set_data(full)

        def undo():
            for ln, x, y in swapped:
                ln.set_data(x, y)
            for im, small in imgs:
                im.set_data(small)
        return undo

    def _cancel_busy(self):
        """✕ 取消：丟掉正在讀的資料 / 正在算的分析（畫面維持原樣）。"""
        self._compute_gen += 1
        self._compute_job = None
        self._set_busy(None)
        self.root.config(cursor="")
        self.status("已取消", "warn")

    def _memory_error(self, where=""):
        import gc
        self.cache.clear()
        self._thumb_png.clear()
        self.__dict__.pop("_thumbs", None)
        gc.collect()
        self._set_busy(None)
        self.root.config(cursor="")
        msg = ("電腦記憶體不夠了，已經清空資料快取。\n"
               "建議：少選幾筆、到 ⚙ 設定 打開「舊電腦模式」，或把快取上限調小。")
        self._message("記憶體不足" + (f"（{where}）" if where else ""), msg, error=True)
        self.status("記憶體不足：已清空資料快取", "error")

    def refresh(self):
        if not self.db:
            self._scan_dbs()
            return
        old = {r.run_id: r.n_points for r in self.all_runs}
        try:
            runs = self.db.runs(refresh=True)
        except Exception as e:
            self.status(f"重新整理失敗：{e}", "error")
            return
        for r in runs:
            if old.get(r.run_id) != r.n_points:
                self.cache.pop(r.run_id, None)
        self.all_runs = runs
        self._mtime = db_mtime(self.db.path)
        new = [r.run_id for r in runs if r.run_id not in old]
        try:
            self._notify_finished_runs(runs, getattr(self, "_tg_done", None))
        except Exception:
            traceback.print_exc()
        fresh = getattr(self, "_fresh_runs", None)
        if fresh is None:
            fresh = self._fresh_runs = {}
        elsewhere = {}
        for r in runs:                         # 新量測放在別的分類：那一格標「🆕 N」，狀態列說在哪裡（使用者 2026-12-15：以為沒更新）
            if r.run_id in new:
                kind = "1D" if not r.is_2d else f"2D:{r.condition}"
                if kind != self._current_kind() or r.probe != self.probe:
                    fresh[r.run_id] = (r.probe, kind)
                    title = dict((k, t) for k, t, _a in self.KINDS).get(kind, kind)
                    if r.probe != self.probe:
                        title = ("4 點量測" if r.probe == "4" else "2 點量測") + " · " + title
                    elsewhere.setdefault(title, []).append(r.run_id)
        self._fill_tree()
        if new and self.snap_col():                    # 新的 run：清單的「ⓘ 儀器設定」欄也讀一下
            self._load_snap_col()
        if new:
            self._update_holder_bar()
        self._preload()
        self._update_conditions()
        where = "；".join(f"run {', '.join(map(str, ids))} 在「{t}」" for t, ids in elsewhere.items())
        self.status(f"已重新整理：{len(runs)} 筆" + (f"，新增 run {', '.join(map(str, new))}" if new else "")
                    + (f"（{where}，點左邊那一格看）" if where else ""), "ok")
        if self.autoplot_var.get() and self.tree.selection():
            self._schedule_plot()

    def _auto_update(self):
        if self._dead:
            return
        try:
            pending = self._restart_pending()
            if pending != getattr(self, "_last_pending", None):
                self._last_pending = pending
                self._set_version_badge(self._update_info["latest"] if self._update_info else None)
                if pending:
                    self.status(f"資料夾裡已經是 v{pending}，重新開啟軟體就會套用（點左上角版本標籤）", "warn")
                    self._ask_restart(pending)
        except Exception:
            pass
        try:
            self._watch_tick = getattr(self, "_watch_tick", 0) + 1
            if self.auto_var.get() and self._watch_tick % 6 == 0:          # 每分鐘看一次資料夾有沒有新的 .db
                self._watch_new_dbs()
            if self._watch_tick % 30 == 1:                                 # 每 5 分鐘補傳離線時排隊的通知
                self._flush_telegram()
            elif self._watch_tick % 3 == 2:
                self._refresh_net()                                          # 排隊幾則、離線模式（別的軟體可能改了開關）
            if getattr(self, "_offline", False) and self._watch_tick % 6 == 3:   # 離線中：每分鐘看網路回來了沒
                self._probe_network()
        finally:
            self.root.after(10000, self._auto_update)

    # ------------------------------------------------------------------ ⓘ 儀器設定：加到圖上、清單的一欄
    def _snap_flat(self, rid):
        """這一筆的儀器設定（{路徑: 值文字}），讀過就記著（量測中的那筆每次重新讀）。"""
        cache = self.__dict__.setdefault("_snap_cache", {})
        key = (getattr(self.db, "path", ""), int(rid))
        if key in cache and not self._run_in_progress(rid):
            return cache[key]
        try:
            d = dict(SNP.flatten(self.db.snapshot(int(rid)) or {}))
        except Exception:
            d = {}
        cache[key] = d
        return d

    def snap_fig_paths(self):
        return [tuple(p) for p in (self._view.get("snap_fig") or []) if p]

    def set_snap_on_fig(self, path, on=True, replot=True):
        """ⓘ 儀器設定的某一項加到圖上（標題下面一行）／拿掉；依資料庫記住。"""
        path = list(path)
        cur = [list(p) for p in (self._view.get("snap_fig") or [])]
        if on and path not in cur:
            cur.append(path)
        elif not on:
            cur = [p for p in cur if p != path]
        self._view["snap_fig"] = cur
        self._save_per_run()
        self.status(("加到圖上：" if on else "從圖上拿掉：") + SNP.short_name(path) + "（標題下面那一行）", "ok")
        if replot and self.result is not None and self.tree.selection():
            self.plot()

    def snap_fig_line(self, items):
        paths = self.snap_fig_paths()
        if not paths or self.db is None:
            return ""
        ids = []
        for it in items or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None and rid not in ids:
                ids.append(rid)
        flats = [self._snap_flat(r) for r in ids]
        return SNP.fig_line([(p, [f.get(p, "") for f in flats]) for p in paths], paths)

    def snap_col(self):
        p = self._view.get("snap_col") if isinstance(getattr(self, "_view", None), dict) else None
        return tuple(p) if p else None

    def set_snap_col(self, path):
        """run 清單多一欄「ⓘ 儀器設定的某一項」（None = 拿掉）；背景讀每一筆的值，可以排序、搜尋框篩選。"""
        self._view["snap_col"] = list(path) if path else None
        self._snap_col_vals = {}
        self._save_per_run()
        self._apply_range_columns()
        self._fill_tree()
        if path:
            self._load_snap_col()
            self.status(f"清單多一欄「ⓘ {SNP.short_name(path)}」：點欄名排序；搜尋框打 {SNP.short_name(path)}=-20..-10 篩選", "ok")
        else:
            self.status("拿掉清單的儀器設定欄", "ok")

    def _load_snap_col(self):
        """背景讀每一筆的那一項（讀完一次更新清單）；資料庫很大時不會卡住畫面。"""
        path, db = self.snap_col(), self.db
        if not path or db is None:
            return
        gen = self.__dict__["_snap_gen"] = getattr(self, "_snap_gen", 0) + 1
        runs = [r.run_id for r in db.runs()]

        def work():
            out = {}
            for rid in runs:
                try:
                    out[rid] = dict(SNP.flatten(db.snapshot(rid) or {})).get(path, "—")
                except Exception:
                    out[rid] = "—"
            return out

        def done(vals):
            if gen != getattr(self, "_snap_gen", 0) or db is not self.db:
                return
            self._snap_col_vals = vals
            self._fill_tree()
        self.submit(work, done)

    def submit(self, work, done):
        """背景執行 work()，做完在主執行緒呼叫 done(結果)（Tk 只能在主執行緒碰）。"""
        def run():
            try:
                res = work()
            except Exception:
                traceback.print_exc()
                return
            self._queue.put(("call", (done, res)))
        threading.Thread(target=run, daemon=True).start()

    def _snap_key(self, rid):
        v = self._snap_col_vals.get(rid, "")
        n = SNP.number(v)
        return (n is None, n if n is not None else 0.0, str(v), rid)

    def _snap_filter(self, tok):
        """搜尋框的「名稱=值」「名稱=a..b」「名稱>a」對儀器設定那一欄（名稱 = 欄名，或打「儀器」）；不是 → None。"""
        path = self.snap_col()
        if not path:
            return None
        m = re.fullmatch(r"([^=<>]+)(=|>=|<=|>|<)(.+)", tok)
        if not m:
            return None
        key = m.group(1).strip().lower()
        if key not in (SNP.short_name(path).lower(), path[-1].lower(), "儀器"):
            return None
        op, rhs = m.group(2), m.group(3).strip()
        vals = self._snap_col_vals

        def num(x):
            try:
                return float(x)
            except ValueError:
                return None
        if op == "=" and ".." in rhs:
            a_, b_ = (num(x) for x in rhs.split("..", 1))
            return lambda rid: (SNP.number(vals.get(rid)) is not None and (a_ is None or SNP.number(vals.get(rid)) >= a_)
                                and (b_ is None or SNP.number(vals.get(rid)) <= b_))
        target = num(rhs)
        if target is None:
            return lambda rid: rhs.lower() in str(vals.get(rid, "")).lower()
        cmp = {"=": lambda v: abs(v - target) <= 1e-9 * max(1.0, abs(target)), ">": lambda v: v > target,
               "<": lambda v: v < target, ">=": lambda v: v >= target, "<=": lambda v: v <= target}[op]
        return lambda rid: SNP.number(vals.get(rid)) is not None and cmp(SNP.number(vals.get(rid)))

    # ------------------------------------------------------------------ 量測中自動更新（間隔可以改）
    LIVE_CHOICES = (2, 5, 10, 30, 60)

    def live_s(self):
        """量測中自動更新：每幾秒看一次資料庫（⚙ 設定、右鍵「量測中自動更新」可以改；預設 10）。"""
        try:
            v = int(float(self.gui_settings.get("live_s", 10)))
        except (TypeError, ValueError, AttributeError):
            v = 10
        return min(max(v, 1), 600)

    def set_live_s(self, sec):
        self.gui_settings["live_s"] = int(sec)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        self.status(f"量測中自動更新：每 {int(sec)} 秒看一次資料庫", "ok")
        self._update_live_badge()

    def _live_menu(self, x, y):
        m = tk.Menu(self.root, tearoff=0)
        cur = self.live_s()
        m.add_command(label="量測中自動更新：每幾秒看一次", state="disabled")
        for sec in self.LIVE_CHOICES:
            m.add_command(label=("● " if sec == cur else "　 ") + f"{sec} 秒" + ("（預設）" if sec == 10 else ""),
                          command=lambda s_=sec: self.set_live_s(s_))
        try:
            m.tk_popup(x, y)
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    def _live_loop(self):
        """每 live_s 秒：資料庫有變（量測程式寫了新的點）就重新讀、重畫。"""
        if self._dead:
            return
        try:
            if self.auto_var.get() and self.db and os.path.exists(self.db.path):
                m = db_mtime(self.db.path)
                if self._mtime is not None and m != self._mtime:
                    self.refresh()
        except Exception:
            pass
        finally:
            try:
                self.root.after(self.live_s() * 1000, self._live_loop)
            except tk.TclError:
                pass

    def _warn_dirs(self, quiet=False):
        """畫好的 run 裡，實驗描述寫的磁場方向（By、Bz）和實際磁鐵不一樣 → 狀態列提醒（等「完成」那行之後），
        圖上方的一鍵按鈕多一顆「改描述的顯示」。"""
        msgs, bad = [], []
        for rid in self._plotted_ids():
            try:
                w = self.run_dir_warning(self.db.info(rid))
            except Exception:
                w = ""
            if w:
                msgs.append(f"run {rid}：{w}")
                bad.append(rid)
        self._dir_warn_text = "；".join(msgs)
        acts = [a_ for a_ in (getattr(self, "_fix_list", None) or []) if not str(a_[0]).startswith("✎ 改描述的顯示")]
        if bad:
            acts.append(("✎ 改描述的顯示（照實際的磁鐵方向，資料庫不動）", lambda b_=tuple(bad): self.fix_desc_dir(b_)))
            seg_ids, seg_name = self.seg_warn_ids(bad[0])
            if len(set(seg_ids) - set(bad)) > 0:              # 同一段還有別筆也寫錯：一次改完
                acts.append((f"✎ {seg_name}全部改（{len(seg_ids)} 筆）", lambda s_=tuple(seg_ids): self.fix_desc_dir(s_)))
        if [t for t, _f in acts] != [t for t, _f in (getattr(self, "_fix_list", None) or [])]:
            self._show_fixes(acts)
        if msgs and not quiet:
            text = "⚠ " + "；".join(msgs[:2]) + ("…" if len(msgs) > 2 else "") + "（描述寫錯就不用管；磁鐵接錯要檢查）"
            try:
                self.root.after(1, lambda: self.status(text, "warn"))
            except tk.TclError:
                pass

    def _draw_live_scan(self, on):
        """量測中：色圖上用細線標出最新量到的那一條掃描（不會存進圖檔、不會被複製）。"""
        changed = False
        for ax in list(getattr(self.fig, "axes", []) or []):
            for art in list(ax.lines) + list(ax.texts):
                if art.get_gid() == "lta_live":
                    art.remove()
                    changed = True
            last = getattr(ax, "_lta_last_scan", None) if on else None
            if not last:
                continue
            how, x = last
            kw = dict(color="#f97316", lw=0.9, alpha=0.6, ls=(0, (4, 3)), gid="lta_live")   # 虛線、半透明：底下的資料看得到
            if how == "h":
                ax.axhline(x, **kw)
                ax.text(0.995, x, "最新 ", transform=ax.get_yaxis_transform(), ha="right", va="bottom",
                        color="#f97316", fontsize=7, gid="lta_live", clip_on=True)
            else:
                ax.axvline(x, **kw)
                ax.text(x, 0.01, " 最新", transform=ax.get_xaxis_transform(), ha="left", va="bottom",
                        color="#f97316", fontsize=7, gid="lta_live", clip_on=True)
            changed = True
        if changed:
            try:
                self.canvas.draw_idle()
            except Exception:
                pass

    def _run_in_progress(self, rid):
        """這筆還在量：沒有完成時間、是資料庫最後一筆、資料庫 15 分鐘內有寫入（量到一半中斷的舊資料不算）。"""
        try:
            info = self.db.info(int(rid))
            if info.duration_s == info.duration_s:                  # 有完成時間 = 量完了
                return False
            last = max(r.run_id for r in self.db.runs())
            return info.run_id == last and time.time() - db_mtime(self.db.path) < 900
        except Exception:
            return False

    def run_eta(self, rid, record=False):
        """量測中的那一筆：已量多久、還要多久（core/eta.py）。record=True：記下這次的點數（算最近的速度用）。"""
        from ..core import eta as E
        info = self.db.info(int(rid))
        hist = self.__dict__.setdefault("_eta_hist", {}).setdefault(int(rid), [])
        now = time.time()
        if record and (not hist or hist[-1][1] != info.n_points or now - hist[-1][0] > 60):
            hist.append((now, info.n_points))
            del hist[:-60]
        manual = ((getattr(self, "_view", None) or {}).get("eta_total") or {}).get(str(rid))
        if manual:
            total, how = int(manual), "你填的"
        elif info.shape_total:
            total, how = int(info.shape_total), "量測程式存的 shapes"
        else:
            total, how = E.similar_total(self.db.runs(), info)
        return E.estimate(info.n_points, E.parse_start(info.start), total, hist, now, how)

    def set_eta_total(self, rid, n):
        """量測中那一筆的總點數（自己填；None / 0 = 清掉，回到自動）。存在這個資料庫的設定裡。"""
        d = dict((self._view.get("eta_total") or {}))
        if n:
            d[str(int(rid))] = int(n)
        else:
            d.pop(str(int(rid)), None)
        self._view["eta_total"] = d
        self._save_per_run()
        self._update_live_badge()
        self.status((f"run {rid} 總共 {int(n)} 點：" + (self._live_eta.get(int(rid), {}).get("text") or "")) if n
                    else f"run {rid} 的總點數回到自動估計", "ok")

    def _eta_menu(self, e):
        ids = list(getattr(self, "_live_ids", []) or [])
        if not ids:
            return
        m = tk.Menu(self.root, tearoff=0)
        for rid in ids:
            m.add_command(label=f"⏱ run {rid} 總共幾點…（估計剩餘時間用）", command=lambda r=rid: self._ask_eta_total(r))
            if str(rid) in ((self._view.get("eta_total") or {})):
                m.add_command(label=f"↺ run {rid} 回到自動估計", command=lambda r=rid: self.set_eta_total(r, None))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _ask_eta_total(self, rid):
        from tkinter import simpledialog
        e = self.run_eta(rid)
        n = simpledialog.askinteger("這筆總共幾點", f"run {rid} 總共要量幾點？（2D = 掃描點 × 條數，例如 201 × 161 = 32361）\n"
                                    f"目前 {self.db.info(rid).n_points} 點" + (f"，現在估計總共 {e['total']} 點" if e.get("total") else ""),
                                    parent=self.root, minvalue=1)
        if n:
            self.set_eta_total(rid, n)

    def _eta_schedule(self):
        """量測中：每 30 秒更新一次「還要約…」（資料庫沒變也要倒數）。"""
        if getattr(self, "_eta_job", None) is not None:
            return

        def tick():
            self._eta_job = None
            if self._dead or not getattr(self, "_live_ids", None):
                return
            try:
                self._update_live_badge()
            except Exception:
                pass
        try:
            self._eta_job = self.root.after(30000, tick)
        except tk.TclError:
            self._eta_job = None

    def _update_live_badge(self):
        """圖的左下角：正在量的那筆標「● 量測中…」（不會存進圖檔、不會被複製）。"""
        ids = [r for r in self._plotted_ids() if self._run_in_progress(r)] if self.db is not None else []
        self._draw_live_scan(bool(ids))
        lab = getattr(self, "_live_lab", None)
        if not ids:
            if lab is not None:
                try:
                    lab.place_forget()
                except tk.TclError:
                    pass
            self._live_text = ""
            self._live_ids = []
            return
        if lab is None:
            lab = self._live_lab = tk.Label(self.canvas.get_tk_widget(), text="", bg="#fff7ed", fg="#c2410c",
                                            font=T.font(8, "bold"), padx=T.px(6), pady=T.px(1), bd=1, relief="solid")
            self._live_tip = Tooltip(lab, "")
            lab.bind("<Button-3>", lambda e: self._eta_menu(e))
        self._live_ids = list(ids)
        how = f"每 {self.live_s()} 秒更新" if self.auto_var.get() else "自動更新已關，按 F5 重新整理"
        etas = {r: self.run_eta(r, record=True) for r in ids}
        eta_txt = "；".join(e["text"] for e in etas.values() if e.get("text"))
        self._live_text = f"● 量測中… run {', '.join(map(str, ids))}" + (f"　{eta_txt}" if eta_txt else "") + f"（{how}）"
        self._live_eta = etas
        try:
            self._live_tip.text = ("這筆還在量：勾著「量測中自動更新」時，資料庫一有新的點就自動重畫（右鍵「量測中自動更新」改間隔）。\n"
                                   + "\n".join(f"run {r}：\n" + e["detail"] for r, e in etas.items())
                                   + "\n右鍵：⏱ 這筆總共幾點…（不知道總點數、或估錯時自己填）")
        except Exception:
            pass
        self._eta_schedule()
        try:
            lab.configure(text=self._live_text)
            lab.place(relx=0, rely=1, x=T.px(4), y=-T.px(4), anchor="sw")   # 左下角：不蓋住標題（使用者 12-16 截圖）
            lab.lift()
        except tk.TclError:
            pass

    def _poll_queue(self):
        if self._dead:
            return
        try:
            while True:
                kind, data = self._queue.get_nowait()
                if kind == "dblist":
                    dbs, open_newest = data
                    self._set_db_list(dbs)
                    if open_newest and dbs and self.db is None:
                        self.open_db(dbs[0])
                    elif not dbs:
                        self.status("data_root 底下沒有找到 .db，請用「開啟檔案」", "warn")
                elif kind == "call":                     # submit()：背景做完，回到主執行緒更新畫面
                    fn, arg = data
                    try:
                        fn(arg)
                    except Exception:
                        traceback.print_exc()
                elif kind == "dblist_new":
                    dbs, new = data
                    self._set_db_list(dbs)
                    names = "、".join(os.path.basename(p) for p in new[:3]) + ("…" if len(new) > 3 else "")
                    self.status(f"資料夾裡有新的資料庫：{names}（已加進上面的資料庫選單）", "ok")
                elif kind == "opened":
                    og, db, runs = data
                    if og == getattr(self, "_open_gen", 0):
                        self._finish_open(db, runs)
                elif kind == "open_failed":
                    og, path, err = data
                    if og == getattr(self, "_open_gen", 0):
                        self._open_failed(path, err)
                elif kind == "ready_for_plot":
                    if data == getattr(self, "_loading", None):
                        self._loading = None
                    if data == self._compute_gen and not self._dead:
                        self.plot()
                elif kind == "loaded":
                    gen, k, n = data
                    if gen == self._gen:
                        done = k >= n
                        self.load_chip.set(f"{'✓ ' if done else ''}已載入 {k}/{n}",
                                           fg=T.SUCCESS if done else T.WARNING)
                        self._load_tip_text = (f"{self.cache.usage_text()}；其餘的 run 要畫時再從檔案讀"
                                               + ("（舊電腦模式）" if self.lite else ""))
                        self._update_range_cells()
                        if done and self.status_var.get().endswith("背景載入中…"):
                            self.status(self.status_var.get().replace("背景載入中…", "全部載入完成"), "ok")
                elif kind == "warm_main":
                    self.root.after(300, data)
                elif kind == "ai_event":
                    self._ai_on_event(*data)
                elif kind == "status":
                    self.status(*data)
                elif kind == "memory_error":
                    self._memory_error(data)
                elif kind == "thumb":
                    self._thumb_ready(data)
                elif kind == "example":
                    self._on_example(*data)
                elif kind == "progress_load":
                    gen, k, n = data
                    if gen == self._compute_gen:
                        self._set_busy((k, n, "讀取資料"))
                elif kind == "progress":
                    self._on_progress(*data)
                elif kind == "computed":
                    self._on_computed(*data)
                elif kind == "compute_error":
                    self._on_compute_error(*data)
                elif kind == "update":
                    self._on_update_info(*data)
                elif kind == "pending":
                    self._on_pending(*data)
                elif kind == "updated":
                    messagebox.showinfo("更新完成", f"已更新到 v{data}，接下來會重新開啟軟體。", parent=self.root)
                    self.restart()
                elif kind == "update_error":
                    self.status(f"更新失敗：{data}", "error")
                    messagebox.showerror("更新失敗", f"{data}\n\n可以在 ⚙ 設定 → 更新 裡還原上一版。", parent=self.root)
        except queue.Empty:
            pass
        self.root.after(60 if self._compute_job else 200, self._poll_queue)

    # ================================================================== run 清單
    def _bucket_runs(self, probe=None, cat=None, cond=None):
        """量測方式 + 圖的種類 篩出來的 run（還沒套用文字篩選）。"""
        probe = probe or self.probe
        cat = cat or self.category
        cond = cond or self.cond.get(cat, "all")
        runs = [r for r in self.all_runs if r.is_2d == (cat == "2D") and r.probe == probe]
        if cond != "all":
            runs = [r for r in runs if r.condition == cond]
        return runs

    # ---------------------------------------------------------------- 📅 日期（v2.77.0，學 arbok-inspector：大的資料庫只讀選的那幾天）
    BIG_DB = 1000            # 超過這麼多筆：一開只列最近 7 天（有量的那幾天）

    def run_days(self):
        """[(日期 "YYYY-MM-DD", 筆數)]，新的在前面（這一類：1D / 2D）。"""
        cnt = {}
        for r in self._bucket_runs():
            d = (r.start or "")[:10]
            if d:
                cnt[d] = cnt.get(d, 0) + 1
        return sorted(cnt.items(), reverse=True)

    def date_ok(self, r, flt=None):
        flt = self._date_filter if flt is None else flt
        if not flt:
            return True
        d = (getattr(r, "start", "") or "")[:10]
        kind, val = flt
        if kind == "day":
            return d == val
        if kind == "days":
            days = [x for x, _n in self._all_days()][:int(val)]
            return d in days
        return True

    def _all_days(self):
        cnt = {}
        for r in getattr(self, "all_runs", None) or []:
            d = (r.start or "")[:10]
            if d:
                cnt[d] = cnt.get(d, 0) + 1
        return sorted(cnt.items(), reverse=True)

    def date_filter_text(self):
        f = getattr(self, "_date_filter", None)
        if not f:
            return "全部日期"
        return f"只看 {f[1]}" if f[0] == "day" else f"只看最近 {f[1]} 天（有量的）"

    def set_date_filter(self, flt):
        """None = 全部；("days", 7) = 最近 7 個有量的日子；("day", "2026-12-17") = 那一天。"""
        self._date_filter = flt
        try:
            self._date_btn.configure(text="📅" if not flt else ("📅 " + (flt[1][5:] if flt[0] == "day" else f"{flt[1]} 天")))
        except (tk.TclError, AttributeError):
            pass
        self._fill_tree()
        return flt

    def date_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=("✓ " if not self._date_filter else "") + "全部日期", command=lambda: self.set_date_filter(None))
        for n in (1, 3, 7):
            on = self._date_filter == ("days", n)
            m.add_command(label=("✓ " if on else "") + ("最近一天（有量的）" if n == 1 else f"最近 {n} 天（有量的）"),
                          command=lambda n=n: self.set_date_filter(("days", n)))
        days = self.run_days()
        if days:
            m.add_separator()
            for d, n in days[:20]:
                on = self._date_filter == ("day", d)
                m.add_command(label=("✓ " if on else "") + f"{d}（{n} 筆）", command=lambda d=d: self.set_date_filter(("day", d)))
        self._last_date_menu = m
        try:
            m.tk_popup(self._date_btn.winfo_rootx(), self._date_btn.winfo_rooty() + self._date_btn.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                pass

    def _visible_runs(self):
        runs = self._bucket_runs()
        if getattr(self, "_date_filter", None):
            runs = [r for r in runs if self.date_ok(r)]
        marks = getattr(self, "run_marks", {})
        if getattr(self, "only_star_var", None) is not None and self.only_star_var.get():
            runs = [r for r in runs if marks.get(r.run_id) == "star"]
        if getattr(self, "hide_x_var", None) is not None and self.hide_x_var.get():
            runs = [r for r in runs if marks.get(r.run_id) != "x"]
        dv = self.dir_var.get() if getattr(self, "dir_var", None) is not None else self.DIR_FILTERS[0]
        if dv != self.DIR_FILTERS[0]:                        # 只看 B⊥ / 只看 B∥
            want = "perp" if "⊥" in dv else "inplane"
            runs = [r for r in runs if self.run_field_role(r) == want]
        only = getattr(self, "_only_sel", None)
        if only is not None:                                 # 「只看選取」：只列按下時選的那幾筆（檢查有沒有選錯）
            runs = [r for r in runs if str(r.run_id) in only]
        from ..core.runfilter import value_condition
        for tok in self.filter_var.get().split():
            if tok.startswith(("#", "-#")) and len(tok.lstrip("-#")) >= 1:     # v2.77.0：#論文 = 有這個標籤；-#壞 = 沒有
                want = tok.lstrip("-#").lower()
                neg = tok.startswith("-")
                tags_ = getattr(self, "run_tags", None) or {}
                samp = any(want in t.lower() for t in self.sample_tags())      # 樣品的標籤 = 每一筆都有
                runs = [r for r in runs if neg != (samp or any(want in t.lower() for t in tags_.get(r.run_id, [])))]
                continue
            sf = self._snap_filter(tok)
            if sf is not None:                               # ⓘ 儀器設定那一欄：volt=-20..-10、frequency=17.77
                runs = [r for r in runs if sf(r.run_id)]
                continue
            m = re.fullmatch(r"(\d+)-(\d+)", tok)
            cond = None if m else value_condition(tok)
            if cond is not None:                             # BG=20、BG=-20..20、T=1..2：名稱裡的值（或溫度）
                runs = [r for r in runs if cond.match(r.exp_name, r.T_K)]
                continue
            if m:
                a, b = sorted((int(m.group(1)), int(m.group(2))))
                runs = [r for r in runs if a <= r.run_id <= b]
            elif tok.isdigit():
                runs = [r for r in runs if r.run_id == int(tok) or tok in r.exp_name]
            else:
                t = tok.lower()
                runs = [r for r in runs if t in r.exp_name.lower() or t in r.kind.lower()
                        or t in r.mode_short.lower() or t in self._mode_compact(r).lower()]
        from ..core.runfilter import voltage_settings
        col, desc = self._sort
        keyf = {"mk": lambda r: ({"star": 0, None: 1, "x": 2}.get(marks.get(r.run_id), 1), r.run_id),
                "run": lambda r: r.run_id, "T": lambda r: (r.T_K is None, r.T_K or 0, r.run_id),
                "pts": lambda r: r.n_points, "mode": lambda r: r.mode_short, "time": lambda r: r.start,
                "gv": lambda r: (not voltage_settings(r.exp_name), [v for _k, v in voltage_settings(r.exp_name)], r.run_id),
                "name": lambda r: r.exp_name,
                "rng": lambda r: self._range_key(r, 0), "rng2": lambda r: self._range_key(r, 1),
                "snap": lambda r: self._snap_key(r.run_id),
                "dur": lambda r: (r.duration_s if r.duration_s == r.duration_s else -1),
                "cd": lambda r: (self.cooldown_of(r) or 0, r.run_id),
                "tags": lambda r: ("、".join(self.run_tags.get(r.run_id) or []) or "\uffff", r.run_id)}.get(col, lambda r: r.run_id)
        return sorted(runs, key=keyf, reverse=desc)

    # ---------------------------------------------------------------- 資料清單：依圖的種類換欄位
    RANGE_HEADS = {"1D": ("掃描範圍", None), "2D:field": ("B 範圍", "I 範圍"), "2D:gate": ("Vg 範圍", "I 範圍"), "2D:dualgate": ("V_b 範圍", "V_t 範圍"),
                   "2D:none": ("慢軸範圍", "快軸範圍"), "2D:all": ("慢軸範圍", "快軸範圍")}

    @staticmethod
    def _range_axes(r):
        """(主要的軸, 第二個軸)：1D = 掃描軸；2D 磁場 = B、I；2D 電場 = Vg、I；其他 2D = 慢軸、快軸。"""
        sp = list(r.setpoints)
        if not sp:
            return None, None
        if len(sp) == 1:
            return sp[0], None
        u = r.units
        main = next((n for n in sp if M.is_field(n, u.get(n, ""))), None) if r.condition == "field" else None
        if main is None and r.condition in ("gate", "dualgate") and r.gate_params:
            main = r.gate_params[0]
        if main is None:
            main = sp[0]
        other = next((n for n in sp[::-1] if n != main), None)
        return main, other

    @staticmethod
    def _fmt_range(rng, unit):
        """(最小, 最大[, 路徑]) → 「−1 → +1 mA」（單向）、「±1 mA ⇄」（來回）、「0 → +1 → −1 mA」等。"""
        if not rng:
            return ""
        lo, hi = rng[0], rng[1]
        path = list(rng[2]) if len(rng) > 2 and rng[2] else []
        mx = max(abs(lo), abs(hi))
        if unit in M.UNIT_OVERRIDE or not unit or mx == 0:
            p, u = M.si_scale([lo, hi], unit)
        else:                                            # 讓數字落在 1–999：1 mA 而不是 1000 μA
            p, pre = next(((q, s_) for q, s_ in reversed(M._PREFIXES) if mx / q >= 0.9995), M._PREFIXES[0])
            u = pre + unit
        a, b = lo / p, hi / p
        signed = a < 0 < b

        def g(v, sign=signed):
            t = f"{v:.4g}"
            if sign and v > 0:
                t = "+" + t
            return t.replace("-", "−")
        unit_txt = f" {u}" if u else ""
        if a == b:
            return f"{g(a, False)}{unit_txt}"
        sym = abs(a + b) <= 1e-3 * max(abs(a), abs(b))
        span_txt = f"±{g(max(abs(a), abs(b)), False)}" if sym else f"{g(a, False)} ~ {g(b, False)}"
        if len(path) < 2:
            return span_txt + unit_txt
        pts = [x / p for x in path]
        tol = 0.02 * (b - a)
        if len(pts) == 2:                                # 單向
            return f"{g(pts[0])} → {g(pts[1])}{unit_txt}"
        back = abs(pts[-1] - pts[0]) <= tol              # 回到起點
        loops = len(pts) - 2                              # 折返次數
        if back and loops <= 2:                          # 0 → +1 → −1 → 0、−1 → +1 → −1：來回一次
            core = span_txt if sym else f"{g(a, False)} ⇄ {g(b, False)}"
            return f"{core}{unit_txt} ⇄" if sym else f"{core}{unit_txt}"
        if len(pts) <= 4:
            return " → ".join(g(x) for x in pts) + unit_txt
        return f"{span_txt}{unit_txt} ⇄×{loops}"

    def _range_cells(self, r):
        rg = getattr(r, "ranges", None)
        if rg is None:
            return "…" if r.setpoints else "", ""
        m, o = self._range_axes(r)
        return (self._fmt_range(rg.get(m), r.units.get(m, "")) if m else "",
                self._fmt_range(rg.get(o), r.units.get(o, "")) if o else "")

    def _range_key(self, r, k):
        ax = self._range_axes(r)[k]
        v = (getattr(r, "ranges", None) or {}).get(ax)
        return (v is None, (v[1] - v[0]) if v else 0, r.run_id)

    @staticmethod
    def _mode_compact(r):
        """清單用的短寫法：V_bottom×I→V → Vb×I→V（標題、圖上仍用完整的名字）。"""
        return r.mode_short.replace("V_bottom", "Vb").replace("V_top", "Vt")

    def _autofit_columns(self):
        """量測、範圍、T 等欄位的寬度配合內容（不會被切掉，也不會太寬）。"""
        try:
            import tkinter.font as tkfont
            body = tkfont.Font(font=T.font(10))
            head = tkfont.Font(font=T.font(9, "bold"))
        except Exception:
            return
        cols = list(self.tree["columns"] or ())
        rows = [self.tree.item(i, "values") for i in self.tree.get_children()]
        mine = self.gui_settings.get("tree_widths") or {}
        for c in ("mode", "T", "gv", "rng", "rng2", "pts", "dur", "tags"):
            if c not in cols or c in mine:              # 自己拉過的欄寬照你的
                continue
            k = cols.index(c)
            try:
                w = max([body.measure(str(v[k])) for v in rows if len(v) > k] or [0])
                w = max(w, head.measure(str(self.tree.heading(c, "text") or "")))
            except Exception:
                continue
            self.tree.column(c, width=int(min(max(w + T.px(18), T.px(44)), T.px(260))))
        self._fit_tree_columns()

    def _apply_range_columns(self):
        kind = self._current_kind()
        h1, h2 = self.RANGE_HEADS.get(kind, ("掃描範圍", None))
        self.tree.heading("rng", text=h1)
        # 名稱裡有固定的電壓（BG_26=20V、TG=-3V）時多一欄「閘極」：一眼看出每筆是哪個電壓（可以排序）
        from ..core.runfilter import voltage_settings
        gv = any(voltage_settings(r.exp_name) for r in self._bucket_runs()) if self.db else False
        sc = self.snap_col()
        cols = ["mk", "run", "pts", "mode", "T"] + (["gv"] if gv else []) + ["rng"] + (["rng2"] if h2 else []) \
            + (["snap"] if sc else []) + ["time", "dur", "tags"] + (["cd"] if self._cooldowns() else []) + ["name"]
        off = self.tree_cols_off()
        cols = [c for c in cols if c not in off]
        if h2:
            self.tree.heading("rng2", text=h2)
        if sc:
            self.tree.heading("snap", text="ⓘ " + SNP.short_name(sc))
        self._tree_base_cols = cols
        self._fit_tree_columns()

    def _fit_tree_columns(self, event=None):
        """清單太窄時（例如筆電 125% 縮放）：先收起「時間」，再收起「I 範圍」（移到滑鼠提示；點數一直顯示），
        實驗描述欄寬度 = 剩下的空間（不夠就左右捲動）。"""
        cols = list(getattr(self, "_tree_base_cols", None) or self.tree["columns"] or ())
        try:
            avail = int(self.tree.winfo_width())
        except Exception:
            avail = 0
        hidden = []
        if avail > 50:
            def width(c):
                try:
                    return int(self.tree.column(c, "width"))
                except Exception:
                    return 0
            name_min = max(T.px(150), min(self._desc_need(), int(avail * 0.55)))   # v2.75.1：描述放得下最重要
            for drop in ("time", "rng2", "pts"):
                if sum(width(c) for c in cols if c != "name") + name_min <= avail:
                    break
                if drop in cols:
                    cols.remove(drop)
                    hidden.append(drop)
            rest = avail - sum(width(c) for c in cols if c != "name") - 4
            try:
                self.tree.column("name", width=max(rest, name_min))
            except Exception:
                pass
        self._tree_hidden = hidden
        if cols != getattr(self, "_tree_shown", None):
            self._tree_shown = cols
            try:
                self.tree.configure(displaycolumns=cols)
            except tk.TclError:
                pass

    def _desc_need(self):
        """清單裡最長的實驗描述要多寬（像素）。"""
        try:
            import tkinter.font as tkfont
            f = tkfont.Font(font=ttk.Style().lookup("Treeview", "font") or "TkDefaultFont")
            names = [self.tree.set(i, "name") for i in self.tree.get_children()[:400]]
            longest = max(names, key=len) if names else ""
            return f.measure(longest) + T.px(16)
        except Exception:
            return T.px(150)

    def _schedule_fit_tree(self, event=None):
        job = getattr(self, "_fit_tree_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._fit_tree_job = self.root.after(60, self._fit_tree_columns)

    def _row_tip_text(self, iid):
        """清單的滑鼠提示：那一筆的小縮圖（1D 曲線 / 2D 微分色圖）＋ 被收起來的欄位、放不下的實驗描述。"""
        if not self.db:
            return ""
        try:
            r = self.db.info(int(iid))
        except (KeyError, ValueError):
            return ""
        with M.holder_as(self.holder_for(r.run_id)):
            lines = [f"run {r.run_id}　{r.mode_short}" + (f"　{r.T_K:g} K" if r.T_K is not None else "")]
        warn = self.run_dir_warning(r)
        if warn:
            lines.append("⚠ " + warn)
        for h_ in self.run_health(r):                       # v2.81.0：資料體檢
            lines.append("△ " + h_)
        if self.run_no_iac(r):
            lines.append("〰? 有 lock-in 通道，但找不到交流激發 I_ac（儀器設定沒有 appl_current_AC、名稱和檔名也沒寫 lockin_…）："
                         "右鍵或「▾ 工具 →〰 每筆的激發振幅」填")
        m, o = self._range_axes(r)
        rg = r.ranges or {}
        for ax_name in (m, o):
            if ax_name and rg.get(ax_name):
                lines.append(f"{M.plain(M.symbol(ax_name, r.units.get(ax_name, '')))}：{self._fmt_range(rg[ax_name], r.units.get(ax_name, ''))}")
        from ..core.runfilter import voltage_text
        if voltage_text(r.exp_name):
            lines.append(f"名稱裡的電壓：{voltage_text(r.exp_name)} V")
        lines.append(f"{r.n_points} 點　{r.start}")
        if r.exp_name:
            lines.append(self.desc_shown(r))
            if str(r.run_id) in self._desc_fixes():
                lines.append(f"（原本的描述：{r.exp_name}）")
        img = self._thumb_for(r) if self.gui_settings.get("row_thumbs", True) else None
        if img is None and r.setpoints and self.gui_settings.get("row_thumbs", True):
            lines.append("（縮圖畫好後會自動出現）")
        return "\n".join(lines), img

    def _thumb_for(self, r):
        """一筆 run 的小縮圖（tk.PhotoImage）。背景已經算好的直接用；還沒有的話在背景讀檔、畫好再補上
        （滑鼠停留時不會卡住）。"""
        import base64
        rid = int(r.run_id)
        key = (rid, r.n_points)
        imgs = self.__dict__.setdefault("_thumbs", {})
        if key in imgs:
            return imgs[key]
        png = self._thumb_png.get(key)
        if png is None:
            ds = self.cache.get(rid)
            if ds is not None:
                try:
                    png = self._thumb_png_bytes(ds, r)
                except Exception:
                    png = b""
                self._thumb_png[key] = png
            else:
                self._thumb_background(r)
                return None
        img = None
        if png:
            try:
                img = tk.PhotoImage(master=self.root, data=base64.b64encode(png).decode("ascii"))
            except Exception:
                img = None
        if len(imgs) > 200:                        # 不要無限長大
            imgs.pop(next(iter(imgs)))
        imgs[key] = img
        return img

    def _thumb_background(self, r):
        key = (int(r.run_id), r.n_points)
        if key in self._thumb_busy or not self.db:
            return
        self._thumb_busy.add(key)
        db = self.db

        def work():
            try:
                ds = db.load(key[0])
                self._thumb_png[key] = self._thumb_png_bytes(ds, r)
            except Exception:
                self._thumb_png[key] = b""
            finally:
                self._thumb_busy.discard(key)
            self._queue.put(("thumb", key[0]))
        threading.Thread(target=work, daemon=True).start()

    def _thumb_ready(self, rid):
        """背景畫好縮圖：如果滑鼠還停在那一列，就把提示重新顯示（這次有縮圖）。"""
        tip = getattr(self, "_row_tip", None)
        if tip is not None and tip.win is not None and tip.row == str(rid):
            tip.refresh()

    def _render_thumb(self, ds, r):
        import base64
        png = self._thumb_png_bytes(ds, r)
        return tk.PhotoImage(master=self.root, data=base64.b64encode(png).decode("ascii"))

    def _thumb_png_bytes(self, ds, r, size=None):
        """縮圖的 PNG（可以在背景執行緒呼叫：只用 Figure + Agg，不碰 Tk）。size = (寬, 高) 像素（v2.82.0：Telegram 用大一點的）。"""
        import base64
        import io
        import numpy as np
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        w, h = size or (T.px(230), T.px(140))
        dpi = 100
        fig = Figure(figsize=(w / dpi, h / dpi), dpi=dpi, facecolor="white" if size else T.CARD)
        FigureCanvasAgg(fig)
        ax = fig.add_axes([0.17, 0.2, 0.79, 0.68 if len(ds.setpoints) > 1 else 0.75], facecolor="white")
        fs = 6.5 if size is None else 9
        if len(ds.setpoints) == 1:
            c = ds.curve()
            x, y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
            px_, ux = M.si_scale(x, c.x.unit)
            py_, uy = M.si_scale(y, c.y.unit)
            col = self.run_colors.get(r.run_id, T.PLOT_CYCLE[0])
            from ..analysis1d._common import split_sweep, SWEEP_MODES
            fx, fy, bx, by = split_sweep(x / px_, y / py_, SWEEP_MODES[0])
            ax.plot(fx, fy, color=col, lw=1.0)
            if len(bx):
                ax.plot(bx, by, color=col, lw=1.0, ls="--")
            ax.set_xlabel(f"{M.plain(M.symbol(c.x.name, c.x.unit))} ({ux})", fontsize=fs, labelpad=1)
            ax.set_ylabel(f"{M.plain(M.symbol(c.y.name, c.y.unit))} ({uy})", fontsize=fs, labelpad=1)
        else:
            mp = ds.map2d()
            S, F, Z = (np.asarray(a.values, float) for a in (mp.slow, mp.fast, mp.z))
            with np.errstate(divide="ignore", invalid="ignore"):
                dF = np.gradient(F, axis=1)
                D = np.gradient(Z, axis=1) / np.where(dF == 0, np.nan, dF)       # 沿快軸微分（例如 dV/dI）
            with np.errstate(divide="ignore", invalid="ignore"):
                D = np.log10(np.abs(D))                          # 和 notebook 一樣看 log10|dV/dI|，弱的結構也看得到
            D[~np.isfinite(D)] = np.nan
            fin = D[np.isfinite(D)]
            lo, hi = (np.percentile(fin, [2, 98]) if fin.size else (0, 1))
            ps, us = M.si_scale(S, mp.slow.unit)
            pf, uf = M.si_scale(F, mp.fast.unit)
            s1, f1 = S[:, 0] / ps, F[0] / pf
            ext = (min(s1[0], s1[-1]), max(s1[0], s1[-1]), min(f1[0], f1[-1]), max(f1[0], f1[-1]))
            img = D.T
            if s1[0] > s1[-1]:
                img = img[:, ::-1]
            if f1[0] > f1[-1]:
                img = img[::-1, :]
            ax.imshow(img, origin="lower", aspect="auto", extent=ext, cmap="inferno",
                      vmin=lo, vmax=hi if hi > lo else lo + 1, interpolation="nearest")
            ax.set_xlabel(f"{M.plain(M.symbol(mp.slow.name, mp.slow.unit))} ({us})", fontsize=fs, labelpad=1)
            ax.set_ylabel(f"{M.plain(M.symbol(mp.fast.name, mp.fast.unit))} ({uf})", fontsize=fs, labelpad=1)
            ax.set_title("log₁₀|沿快軸微分|", fontsize=fs, pad=2)
            ax.grid(False)
        ax.tick_params(labelsize=fs - 0.5, length=2, pad=1)
        for sp in ax.spines.values():
            sp.set_linewidth(0.6)
        from ..core import mathsafe as MS
        MS.fix_glyphs(fig)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
        return buf.getvalue()

    def _update_range_cells(self):
        """背景讀完資料後補上範圍欄位（不重建清單、不影響選取）。"""
        if not self.db:
            return
        changed = False
        for iid in self.tree.get_children():
            try:
                r = self.db.info(int(iid))
            except (KeyError, ValueError):
                continue
            if r.ranges is not None and self.tree.set(iid, "rng") == "…":
                rng, rng2 = self._range_cells(r)
                self.tree.set(iid, "rng", rng)
                self.tree.set(iid, "rng2", rng2)
                changed = True
            try:                                           # v2.81.0：資料體檢讀完資料才知道 → 補上「△」
                mt = str(self.tree.set(iid, "mode"))
                if self.run_health(r) and not mt.endswith(" △"):
                    self.tree.set(iid, "mode", mt + " △")
            except (tk.TclError, TypeError):
                pass
        if changed:
            self._autofit_columns()

    # ---------------------------------------------------------------- v2.81.0：資料體檢（清單的「△」）
    def run_health(self, r):
        """這一筆可能有問題的地方（文字 list）；core/health。讀過資料的才有跳點、相位、空的點。"""
        if not self.gui_settings.get("health_marks", True) or not self.db:
            return []
        from ..core import health as HC
        key = (self.db.path, int(r.run_id))
        h = (getattr(self, "_health", None) or {}).get(key) or {}
        lr = getattr(self, "_last_rid", None)
        if lr is None or lr[0] != len(self.all_runs):
            lr = self._last_rid = (len(self.all_runs), max((int(x.run_id) for x in self.all_runs), default=-1))
        last = int(r.run_id) == lr[1]
        out = HC.meta_checks(r, tau=h.get("tau"), live=last)
        return out + list(h.get("data") or [])

    def _health_from(self, db, rid, ds):
        """背景執行緒：讀進來的資料做體檢、讀 snapshot 的 lock-in 時間常數（存在 self._health）。"""
        from ..core import health as HC
        hd = self.__dict__.setdefault("_health", {})
        key = (db.path, int(rid))
        if key in hd:
            return
        try:
            tau = HC.tau_from_snapshot(db.snapshot(rid))
        except Exception:
            tau = None
        try:
            data = HC.data_checks(ds) if ds is not None else []
        except Exception:
            data = []
        hd[key] = {"tau": tau, "data": data}

    # ---------------------------------------------------------------- 鍵盤切換 run
    def _nav_runs(self, step):
        """↑/↓：換上一筆 / 下一筆並重畫（選了好幾筆時整組一起移動）；PgUp/PgDn 一次 10 筆；Home/End 第一筆 / 最後一筆。"""
        rows = list(self.tree.get_children())
        if not rows:
            return "break"
        pos = {iid: k for k, iid in enumerate(rows)}
        idx = sorted(pos[i] for i in self.tree.selection() if i in pos)
        if not idx:
            new = [rows[0] if step > 0 else rows[-1]]
        else:
            lo, hi = idx[0], idx[-1]
            step = max(-lo, min(step, len(rows) - 1 - hi))
            if step == 0:
                self.status("已經是最後一筆" if hi == len(rows) - 1 else "已經是第一筆", "warn")
                return "break"
            new = [rows[k + step] for k in idx]
        self._nav_fast = True
        self.tree.selection_set(new)
        lead = new[-1] if step > 0 else new[0]
        self.tree.focus(lead)
        self.tree.see(lead)
        return "break"

    def _nav_from_anywhere(self, event, step):
        """焦點在圖或按鈕上時，↑/↓ 也能換 run（在輸入框、下拉選單裡不搶按鍵）。"""
        if self._dead:
            return None
        w = event.widget
        try:
            cls = w.winfo_class()
        except Exception:
            return None
        if cls in ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text", "Listbox", "Treeview",
                   "Scale", "TScale", "Menu", "TNotebook") or not self.db or w.winfo_toplevel() is not self.root:
            return None
        return self._nav_runs(step)

    def _fill_tree(self):
        from ..core.runfilter import voltage_text
        self._apply_range_columns()
        # 篩選（只看 ⭐、藏 ✗、搜尋框）藏起來的選取先記著，取消篩選時選回來
        held = getattr(self, "_held_sel", set())
        keep = set(self.tree.selection()) | held
        self._suspend = True
        self.tree.delete(*self.tree.get_children())
        for k, r in enumerate(self._visible_runs()):
            T_txt = f"{r.T_K:g}" if r.T_K is not None else ""
            mtag = "m_2D" if r.is_2d else f"m_{r.mode}"
            col = self.run_colors.get(r.run_id)
            mark = self.run_marks.get(r.run_id)
            tags = (mtag,) + (("odd",) if k % 2 else ()) + (("crossed",) if mark == "x" else ())
            if col:
                ctag = "c_" + col[1:]
                self.tree.tag_configure(ctag, foreground=col)
                tags = tags + (ctag,)
            rng, rng2 = self._range_cells(r)
            with M.holder_as(self.holder_for(r.run_id)):     # 中途換過 holder：照那一段的
                mode_txt = self._mode_compact(r) + (" ⚠" if self.run_dir_warning(r) else "") \
                    + (" 〰?" if self.run_no_iac(r) else "") + self._spike_mark(r.run_id) \
                    + (" △" if self.run_health(r) else "")
            self.tree.insert("", "end", iid=str(r.run_id), tags=tags,
                             values=(self.MARK_TEXT.get(mark, ""), r.run_id, r.n_points, mode_txt, T_txt,
                                     voltage_text(r.exp_name),
                                     rng, rng2, self._snap_col_vals.get(r.run_id, "…" if self.snap_col() else ""),
                                     r.start[5:16], self.tag_prefix(r.run_id) + self.desc_shown(r),
                                     self._dur_text(r.duration_s), "、".join(self.run_tags.get(r.run_id) or []),
                                     self.cooldown_text(r)))
        again = [i for i in keep if self.tree.exists(i)]
        bucket = {str(r.run_id) for r in self._bucket_runs()} if self.db else set()
        self._held_sel = {i for i in keep if i not in again and i in bucket}     # 同一類、只是被篩選藏起來的
        self._schedule_fit_tree()                            # v2.75.1：描述的寬度照這次的內容重算
        if again:
            self.tree.selection_set(again)
        self._last_fill_sel = set(again)
        self._autofit_columns()
        self._suspend = False
        self._update_count()
        self._update_conditions()
        try:
            self.root.after_idle(self._place_seg_marks)   # holder 換了的地方畫分隔線（等清單排好位置）
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 搜尋框：打錯提示、最近的搜尋
    def _check_search(self):
        """有看不懂的條件（例如 BG=2O）時，在搜尋框下面那行說原因；沒問題就回到範例文字。"""
        from ..core.runfilter import token_problem
        ex = getattr(self, "_search_ex", None)
        probs = [m for m in (token_problem(t) for t in self.filter_var.get().split()) if m]
        self._search_problem = probs[0] if probs else ""
        if ex is None:
            return
        try:
            if probs:
                ex.configure(text="⚠ " + probs[0] + ("（這個詞先當成一般文字找）" if len(probs[0]) < 40 else ""),
                             fg=T.WARNING)
            else:
                ex.configure(text=self._search_ex_text, fg=T.FAINT)
        except tk.TclError:
            pass

    def _remember_search(self):
        text = " ".join(self.filter_var.get().split())
        if not text or getattr(self, "_search_problem", ""):
            return
        hist = [h for h in (self.gui_settings.get("search_history") or []) if h != text]
        hist.insert(0, text)
        if hist[:15] != (self.gui_settings.get("search_history") or []):
            self.gui_settings["search_history"] = hist[:15]
            try:
                ST.save_settings(self.gui_settings)
            except Exception:
                pass

    def _save_gui(self):
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass

    def pin_search(self, text, pin=True):
        """釘選常用的搜尋：固定在 ↓ 選單最上面，不會被新的擠掉（最多 10 個）。"""
        text = " ".join(str(text or "").split())
        if not text:
            return False
        pins = [p for p in (self.gui_settings.get("search_pinned") or []) if p != text]
        if pin:
            pins.append(text)
            self.status(f"📌 已釘選「{text}」（搜尋框按 ↓ 最上面）", "ok")
        else:
            self.status(f"已取消釘選「{text}」", "ok")
        self.gui_settings["search_pinned"] = pins[-10:]
        self._save_gui()
        return True

    def show_search_history(self, post=True):
        """搜尋框按 ↓：📌 釘選的在最上面，再來是最近用過的（最新的在上面），點一下套用；下面可以釘選 / 取消釘選。
        post=False：只建立選單不彈出（彈出會等使用者點）。"""
        pins = list(self.gui_settings.get("search_pinned") or [])
        hist = [h for h in (self.gui_settings.get("search_history") or []) if h not in pins]
        cur = " ".join(self.filter_var.get().split())
        if not hist and not pins and not cur:
            self.status("還沒有搜尋紀錄：打好搜尋按 Enter（或點到別的地方）就會記住", "info")
            return None
        menu = tk.Menu(self.root, tearoff=0)
        use = (lambda t: (self.filter_var.set(t), self._remember_search(), self._filter_entry.icursor("end")))
        for h in pins:
            menu.add_command(label="📌 " + h, command=lambda t=h: use(t))
        if pins and hist:
            menu.add_separator()
        for h in hist:
            menu.add_command(label=h, command=lambda t=h: use(t))
        menu.add_separator()
        if cur and cur not in pins and not getattr(self, "_search_problem", ""):
            menu.add_command(label=f"📌 釘選目前的搜尋「{cur}」", command=lambda t=cur: self.pin_search(t))
        if hist:
            sub = tk.Menu(menu, tearoff=0)
            for h in hist:
                sub.add_command(label=h, command=lambda t=h: self.pin_search(t))
            menu.add_cascade(label="📌 釘選…", menu=sub)
        if pins:
            sub2 = tk.Menu(menu, tearoff=0)
            for h in pins:
                sub2.add_command(label=h, command=lambda t=h: self.pin_search(t, pin=False))
            menu.add_cascade(label="取消釘選…", menu=sub2)

        def clear():
            self.gui_settings["search_history"] = []
            self._save_gui()
            self.status("已清除最近的搜尋（釘選的留著）", "ok")
        if hist:
            menu.add_command(label="清除最近的搜尋（釘選的留著）", command=clear)
        if not post:
            return menu
        try:
            e = self._filter_entry
            menu.tk_popup(e.winfo_rootx(), e.winfo_rooty() + e.winfo_height())
        except (tk.TclError, TypeError):
            pass
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass
        return menu

    def _update_count(self):
        n, s = len(self.tree.get_children()), len(self.tree.selection())
        h = len(getattr(self, "_held_sel", ()))
        a = T.ACCENTS[self.category]
        if getattr(self, "_only_sel", None) is not None:
            self.count_chip.set(f"只看選取 {s} / {n} ✕", fg=a.get("on", "white"), bg=a["main"])
            return
        self.count_chip.set(f"{s} / {n} 已選" + (f" · 藏 {h}" if h else ""), fg=a["text"] if s or h else T.MUTED,
                            bg=a["soft"] if s or h else T.CHIP)

    def toggle_only_selected(self, on=None):
        """「只看選取」：清單只列目前選取的 run（看有沒有選錯：取消選取的那幾筆還留在清單裡，可以再選回來）；
        再按一次回到全部，選取照現在的。"""
        cur = getattr(self, "_only_sel", None)
        on = (cur is None) if on is None else bool(on)
        if on:
            sel = set(self.tree.selection())
            if not sel:
                self.status("先選 run，再按「只看選取」", "warn")
                return False
            self._only_sel = sel
            self._fill_tree()
            self.status(f"只看選取的 {len(sel)} 筆：取消選取不要的，再按一次清單上方的「只看選取 ✕」回到全部", "info")
        else:
            if cur is None:
                return False
            self._only_sel = None
            self._fill_tree()
            sel = self.tree.selection()
            if sel:
                self.tree.see(sel[0])
            self.status(f"回到全部的 run（選取 {len(sel)} 筆）", "ok")
        return True

    def _sort_by(self, col):
        c, desc = self._sort
        self._sort = (col, not desc if c == col else False)
        self.gui_settings["tree_sort"] = list(self._sort)      # v2.80.0：下次打開照這個排
        self._fill_tree()

    # ---------------------------------------------------------------- v2.80.0：清單的欄位自己選、欄寬記住
    TREE_COL_FIXED = ("mk", "run", "name")             # 一定要有的欄
    TREE_COL_DEFAULT_OFF = ("dur", "tags")              # 一開始不顯示（標題按右鍵打開）

    def tree_cols_off(self):
        v = self.gui_settings.get("tree_cols_off")
        return set(self.TREE_COL_DEFAULT_OFF if v is None else v) - set(self.TREE_COL_FIXED)

    def set_tree_col(self, col, on):
        off = self.tree_cols_off()
        (off.discard if on else off.add)(col)
        self.gui_settings["tree_cols_off"] = sorted(off)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        self._apply_range_columns()

    def tree_cols_menu(self, x=0, y=0):
        """清單的欄位標題按右鍵：勾要顯示哪些欄（點數、時間、量了多久、標籤…）；記住。"""
        m = tk.Menu(self.root, tearoff=0)
        off = self.tree_cols_off()
        for c, hd in self._tree_heads.items():
            if c in self.TREE_COL_FIXED or c in ("gv", "rng2", "snap"):
                continue                                 # 依資料自動出現的欄不在這裡選
            v = tk.BooleanVar(value=c not in off)
            m.add_checkbutton(label=hd, variable=v, command=lambda c=c, v=v: self.set_tree_col(c, v.get()))
        m.add_separator()
        m.add_command(label="欄寬回到自動", command=self.reset_col_widths)
        self._cols_menu = m                             # 測試用
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return "break"

    def _remember_col_widths(self, event=None):
        """拖過欄位分隔線：記住那幾欄的寬度（之後不會被自動寬度蓋掉）。"""
        try:
            if event is not None and self.tree.identify_region(event.x, event.y) not in ("separator", "heading"):
                return
            cur = {c: int(self.tree.column(c, "width")) for c in self.tree["columns"] if c != "name"}
        except (tk.TclError, TypeError, ValueError):
            return
        last = getattr(self, "_col_w_seen", None)
        self._col_w_seen = cur
        if last is None:
            return
        moved = {c: w for c, w in cur.items() if last.get(c) != w}
        if not moved:
            return
        d = dict(self.gui_settings.get("tree_widths") or {})
        d.update(moved)
        self.gui_settings["tree_widths"] = d
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass

    def reset_col_widths(self):
        self.gui_settings.pop("tree_widths", None)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        self._autofit_columns()

    @staticmethod
    def _dur_text(sec):
        try:
            s_ = float(sec)
        except (TypeError, ValueError):
            return ""
        if not np.isfinite(s_) or s_ <= 0:
            return ""
        if s_ < 90:
            return f"{s_:.0f} 秒"
        if s_ < 5400:
            return f"{s_ / 60:.0f} 分"
        return f"{s_ / 3600:.1f} 時"

    def _select_all(self):
        self.tree.selection_set(self.tree.get_children())

    def _clear_sel(self):
        self.tree.selection_remove(self.tree.selection())

    def _selected_infos(self):
        if not self.db:
            return []
        return [self.db.info(int(i)) for i in self.tree.selection()]

    def _on_select(self, event=None):
        if self._suspend:
            return
        self._show_desc(None)
        cur = set(self.tree.selection())
        held = getattr(self, "_held_sel", set())
        # 重填清單時 Tk 會連送好幾個選取事件（刪除、重新選取），都和重填後的選取一樣 → 不算使用者改的
        if held and cur != getattr(self, "_last_fill_sel", None):
            held = self._held_sel = set()                  # 篩選中自己改了選取 → 不再記著藏起來的
        self._view.setdefault("sel", {})[self.category] = [int(i) for i in self.tree.selection()] + [int(i) for i in held]
        self._schedule_view_save()
        if not cur and held:                               # 選取的全部被篩選藏起來：圖留著，取消篩選就選回來
            self._update_count()
            self.status(f"選取的 {len(held)} 筆被篩選藏起來了（圖先留著）；取消篩選就會選回來", "info")
            return
        self._update_count()
        self._update_feature_compat()
        self._refresh_item_table()
        fast, self._nav_fast = getattr(self, "_nav_fast", False), False
        self._schedule_plot(120 if fast else 150)       # 按住 ↓ 或拖曳選取時只畫最後一筆；點一下 0.15 秒內就畫

    def _update_feature_compat(self):
        infos = self._selected_infos()
        self.features.set_enabled({a.name: all(a.accepts(i) for i in infos)
                                   for a in self.analyses[self.category]})
        self._fill_rail()
        if self._active_conditions() != self._param_conds and self.current.get(self.category) is not None:
            self._build_params()            # 參數只顯示適用於選取資料的（例如閘極資料不顯示 B₀ 平移）

    # ================================================================== 外加條件：磁場 / 電場 / 無外加
    def _active_conditions(self):
        """目前要顯示哪些外加條件的參數：選取的 run 的條件；沒選時用上面的分類；都沒有 = 全部顯示。"""
        conds = {i.condition for i in self._selected_infos()}
        if not conds and self.cond.get(self.category, "all") != "all":
            conds = {self.cond[self.category]}
        return frozenset(conds)

    def _feature_items(self):
        cond = self.cond.get(self.category, "all")
        lst = self.analyses[self.category]
        if cond != "all":
            lst = [a for a in lst if a.supports_condition(cond)] or lst
        bucket = self._bucket_runs() if self.db else []
        if bucket:                                  # 例如 2 點（給 V 量 I）不列只適用給 I 量 V 的功能
            lst = [a for a in lst if any(a.accepts(r) for r in bucket)] or lst
        return lst

    def _on_condition(self, key):
        self._only_sel = None
        self.cond[self.category] = key
        self._view.setdefault("cond", {})[self.category] = key
        self._schedule_view_save()
        self._fill_tree()
        self._load_feature_list()
        self._welcome()

    def _current_kind(self):
        return "1D" if self.category == "1D" else f"2D:{self.cond.get('2D', 'all')}"

    @staticmethod
    def _axes_text(runs):
        """這群 run 最常見的 X × Y，例如 B⊥ × I → V。"""
        if not runs:
            return ""
        from collections import Counter
        ms = Counter(r.mode_short for r in runs).most_common(1)[0][0]
        return ms.replace("×", " × ").replace("→", " → ")

    def _update_conditions(self):
        """量測方式、圖的種類的筆數與 X × Y，以及閘極設定那一行。"""
        if not hasattr(self, "kind_bar"):
            return
        runs = self.all_runs if self.db else []
        for pr in ("4", "2"):
            rs = [r for r in runs if r.probe == pr]
            modes = sorted({r.mode for r in rs})
            how = "、".join({"current_bias": "給 I 量 V", "voltage_bias": "給 V 量 I", "transfer": "掃 Vg 量 I",
                            "generic": "其他"}.get(m, m) for m in modes) \
                or ("給 I 量 V" if pr == "4" else "給 V 量 I")
            n_new = sum(1 for p_, _k in (getattr(self, "_fresh_runs", None) or {}).values() if p_ == pr) if pr != self.probe else 0
            self.probe_bar.set_sub(pr, (f"{how} · {len(rs)} 筆" + (f"　🆕 {n_new}" if n_new else "")) if self.db else how,
                                   dim=bool(self.db) and not rs)
        fresh = getattr(self, "_fresh_runs", None) or {}
        here = self._current_kind()
        for rid in [rid for rid, (pr, kd) in fresh.items() if pr == self.probe and kd == here]:
            fresh.pop(rid, None)                     # 已經在看那一格了：不用再標
        for key, _t, _a in self.KINDS:
            cat, _, cond = key.partition(":")
            rs = self._bucket_runs(cat=cat, cond=cond or "all") if self.db else []
            n_new = sum(1 for pr, kd in fresh.values() if pr == self.probe and kd == key)
            self.kind_bar.set_sub(key, ((f"{self._axes_text(rs)} · {len(rs)} 筆" if rs else "0 筆")
                                        + (f"　🆕 {n_new}" if n_new else "")) if self.db else "",
                                  dim=bool(self.db) and not rs)
            self.kind_bar.set_visible(key, True)          # 每一種都一直顯示（沒有資料的變淡），切換時不會有選項消失
        self.probe_bar.select(self.probe, notify=False)
        self.kind_bar.select(self._current_kind(), notify=False)
        names = sorted({n for r in self._bucket_runs() for n in r.gate_params}) if self.db else []
        if names:
            txt = "⚡ 閘極：" + "、".join(f"{n} = {M.plain(M.symbol(n, 'V'))}" for n in names) + "　✎ 軸名稱"
            self.gate_line.configure(text=txt)
            if not self.gate_line.winfo_ismapped() and not getattr(self, "_left_rail", False):
                self.gate_line.pack(fill="x", pady=(2, 0), after=self._kind_anchor)
        else:
            self.gate_line.pack_forget()
        self._fill_rail()

    def _default_2d_cond(self):
        for c in ("field", "gate", "dualgate", "none"):
            if self._bucket_runs(cat="2D", cond=c):
                return c
        return "field"

    def _on_kind(self, key):
        """② 圖的種類：1D 曲線 / 2D 磁場 / 2D 電場 / 2D 其他。"""
        cat, _, cond = key.partition(":")
        cond = cond or "all"
        self.cond[cat] = cond
        self._view.setdefault("cond", {})[cat] = cond
        if cat != self.category:
            self.segment.select(0 if cat == "1D" else 1)
        else:
            self.cond_bar.select(cond)
        self._update_conditions()

    def _on_probe(self, key):
        """① 量測方式：4 點（給 I 量 V）/ 2 點（給 V 量 I）。"""
        self.probe = key
        self._view["probe"] = key
        self._schedule_view_save()
        self._suspend = True
        self.tree.selection_remove(self.tree.selection())
        self._suspend = False
        self._fill_tree()
        self._load_feature_list()
        self._welcome()
        self._ensure_nonempty_kind()

    def _ensure_nonempty_kind(self):
        """目前的「量測方式 + 圖的種類」沒有資料時，跳到第一個有資料的圖的種類。"""
        if not self.db or self._bucket_runs():
            return
        for key, _t, _a in self.KINDS:
            cat, _, cond = key.partition(":")
            if self._bucket_runs(cat=cat, cond=cond or "all"):
                self._on_kind(key)
                return

    def _twin(self, a, items):
        """同一種分析（family）裡適用這些資料的版本，例如「Ic vs B」→「Ic vs Vg」。"""
        if not a.family:
            return None
        for b in self.analyses[self.category]:
            if b is not a and b.family == a.family and all(b.accepts(it.info) for it in items):
                return b
        return None

    # ---------------------------------------------------------------- 閘極設定（V_bottom / V_top）
    def _apply_gate_roles(self):
        M.GATE_ROLES.clear()
        M.GATE_ROLES.update(self.gui_settings.get("gate_roles") or {})
        M.GATE_ROLES.update(self._axes or {})
        M.CUSTOM_SYMBOLS.clear()                         # 自訂軸名稱：全部資料庫的預設 → 這個資料庫自己的
        M.CUSTOM_SYMBOLS.update(self.gui_settings.get("symbols") or {})
        M.CUSTOM_SYMBOLS.update(self._symbols or {})
        M.FIELD_HOLDER = self.holder()                   # 樣品放在哪一種 holder → B⊥ / B∥x / B∥y / B∥z
        from ..core import registry as _RG
        _RG.LOCKIN_AMP.clear()
        _RG.LOCKIN_AMP.update(getattr(self, "_lockin_amp", None) or {})
        _RG.IAC_LABEL["on"] = bool((getattr(self, "_view", None) or {}).get("iac"))
        from ..core import gatecal as GC
        merged = {k: v for k, v in (self.gui_settings.get("gatecal_default") or {}).items()}   # 其他資料庫也用的預設
        for k, v in (getattr(self, "_gatecal", None) or {}).items():
            merged[k] = v
        GC.apply(merged)

    # ---------------------------------------------------------------- 樣品的 holder（磁場方向）
    def holder(self):
        """這個資料庫（樣品）的 holder：平行板（y ⊥ 樣品）/ 垂直板（z ⊥ 樣品）/ 不分方向；沒設過當平行板。"""
        h = (getattr(self, "_view", None) or {}).get("holder")
        return h if h in M.HOLDERS else "平行板"

    DIR_FILTERS = ("全部方向", "只看 B⊥", "只看 B∥")

    def holder_segments(self):
        """同一個資料庫中途換過 holder：[(從哪一個 run 開始, holder)]，照 run 排好。"""
        out = []
        for seg in (getattr(self, "_view", None) or {}).get("holder_segs") or []:
            try:
                if seg[1] in M.HOLDERS:
                    out.append((int(seg[0]), seg[1]))
            except (TypeError, ValueError, IndexError):
                continue
        return sorted(out)

    def holder_for(self, rid):
        """某一筆量的時候樣品在哪一種 holder：最後一個「從 run N 開始」（N ≤ 這筆）的分段；沒有分段 = 這個資料庫的 holder。"""
        h = self.holder()
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            return h
        for start, hh in self.holder_segments():
            if rid >= start:
                h = hh
        return h

    def holder_for_items(self, items):
        for it in items or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None:
                return self.holder_for(rid)
        return None

    def set_holder_from(self, rid, h):
        """從 run rid 開始（含）換成 holder h（例如回溫換樣品座）；h = None：拿掉從這筆開始的分段。"""
        segs = [s_ for s_ in self.holder_segments() if s_[0] != int(rid)]
        if h in M.HOLDERS:
            segs.append((int(rid), h))
        self._view["holder_segs"] = [list(s_) for s_ in sorted(segs)]
        self._view["holder_ok"] = True
        self._apply_gate_roles()
        self._save_per_run()
        self._update_holder_bar()
        self._fill_tree()
        self._update_conditions()
        self.status((f"從 run {rid} 開始換成「{h}」（{M.HOLDER_HELP[h]}）" if h in M.HOLDERS
                     else f"拿掉從 run {rid} 開始的 holder 分段") + "；" + self.holder_summary(), "ok")
        if self.tree.selection():
            self._schedule_plot()

    def holder_summary(self):
        """「平行板（run 1–57）、垂直板（run 58 起）」。"""
        segs = self.holder_segments()
        if not segs:
            return f"整個資料庫都是{self.holder()}"
        parts, prev_h, prev_s = [], self.holder(), None
        for start, h in segs:
            parts.append(f"{prev_h}（run {'1' if prev_s is None else prev_s}–{start - 1}）")
            prev_h, prev_s = h, start
        parts.append(f"{prev_h}（run {prev_s} 起）")
        return "、".join(parts)

    def _seg_boundaries(self):
        """清單裡 holder 換了的地方：[(那一列的 iid, 換成的 holder)]（照清單現在的順序，上一列和這一列 holder 不一樣）。"""
        if not self.holder_segments():
            return []
        out, prev = [], None
        for iid in self.tree.get_children():
            try:
                h = self.holder_for(int(iid))
            except ValueError:
                continue
            if prev is not None and h != prev:
                out.append((iid, h))
            prev = h
        return out

    def _place_seg_marks(self):
        """在 holder 換了的那一列上面畫一條分隔線、寫「以下是垂直板」（蓋在清單上面，捲動時跟著移）。"""
        marks = self.__dict__.setdefault("_seg_marks", [])
        for w in marks:
            try:
                w.destroy()
            except tk.TclError:
                pass
        marks.clear()
        try:
            bounds = self._seg_boundaries()
        except (tk.TclError, AttributeError):
            return
        acc = T.ACCENTS.get(getattr(self, "category", "2D"), T.ACCENTS["2D"])
        for iid, h in bounds:
            try:
                bb = self.tree.bbox(iid)
            except tk.TclError:
                bb = None
            if not bb:
                continue                                   # 捲到看不到的列
            x, y, w, _hh = bb
            ln = tk.Frame(self.tree, bg=acc["main"], height=2)
            ln.place(x=0, y=max(y - 1, 0), relwidth=1.0, height=2)
            lab = tk.Label(self.tree, text=f"▼ 以下是{h}（run {iid} 起）", bg=acc["main"], fg="white",
                           font=T.font(8, "bold"), padx=T.px(4), pady=0)
            lab.place(relx=1.0, x=-T.px(18), y=max(y - 1, 0), anchor="e")
            marks += [ln, lab]
        self._seg_mark_text = [f"以下是{h}（run {iid} 起）" for iid, h in bounds]

    def run_field_axis(self, r):
        """這一筆掃的是哪個方向的磁鐵（'x' / 'y' / 'z'）；不是 x/y/z 磁場 → None。"""
        for n in list(getattr(r, "setpoints", None) or []):
            ax = M.field_axis(n)
            if ax:
                return ax
        return None

    def run_field_role(self, r):
        """'perp'（B⊥）/ 'inplane'（B∥）/ None：照這一筆那一段的 holder。"""
        ax = self.run_field_axis(r)
        if not ax:
            return None
        perp = M.HOLDER_PERP.get(self.holder_for(r.run_id))
        if perp is None:
            return None
        return "perp" if ax == perp else "inplane"

    def run_no_iac(self, r):
        """v2.71.0：這筆有 lock-in 振幅通道，但交流激發 I_ac 哪裡都找不到（沒手動填、儀器設定沒有、名稱 / 檔名沒寫）→ True。"""
        try:
            return PL.missing_ac(r, self._lockin_amp)
        except Exception:
            return False

    def run_dir_warning(self, r):
        """實驗描述寫的 By / Bz 和實際磁鐵的方向不一樣 → 提醒文字；一樣、沒寫、或按過「改描述的顯示」→ ""。"""
        if str(getattr(r, "run_id", "")) in self._desc_fixes():
            return ""
        return M.dir_mismatch(getattr(r, "exp_name", ""), self.run_field_axis(r), self.holder_for(r.run_id))

    def seg_range(self, rid):
        """rid 所在的 holder 分段：(第一筆, 最後一筆)（None = 沒有邊界），沒有分段 = 整個資料庫。"""
        starts = [s_ for s_, _h in self.holder_segments()]
        lo = max([s_ for s_ in starts if s_ <= int(rid)], default=None)
        hi = min([s_ for s_ in starts if s_ > int(rid)], default=None)
        return lo, (hi - 1 if hi is not None else None)

    def seg_warn_ids(self, rid):
        """和 rid 同一個 holder 分段裡、描述方向和磁鐵不一致的所有 run：(run 清單, 「這一段（垂直板，run 58 起）」)。"""
        lo, hi = self.seg_range(rid)
        out = []
        try:
            runs = self.db.runs() if self.db else []
        except Exception:
            runs = []
        for r in runs:
            if (lo is None or r.run_id >= lo) and (hi is None or r.run_id <= hi):
                try:
                    if self.run_dir_warning(r):
                        out.append(r.run_id)
                except Exception:
                    continue
        h = self.holder_for(rid)
        if lo is None and hi is None:
            name = "整個資料庫（" + h + "）"
        else:
            rng = (f"run {lo if lo is not None else 1}–{hi}" if hi is not None else f"run {lo} 起")
            name = f"這一段（{h}，{rng}）"
        return out, name

    def _desc_fixes(self):
        return (getattr(self, "_view", None) or {}).get("desc_fix") or {}

    def desc_shown(self, r):
        """清單上顯示的實驗描述：按過「改描述的顯示」的，把寫錯的 By / Bz 換成實際的方向（後面加 ✎，資料庫不動）。"""
        name = getattr(r, "exp_name", "") or ""
        ax = self._desc_fixes().get(str(getattr(r, "run_id", "")))
        if not ax:
            return name
        new = re.sub(r"(?<![A-Za-z0-9])(B_?)([xyzXYZ])(?![A-Za-z0-9])", lambda m_: m_.group(1) + ax, name)
        return new + "　✎"

    def fix_desc_dir(self, ids, on=True):
        """「改描述的顯示」：描述寫的方向（By）換成實際磁鐵的方向（Bz），只在這個軟體裡（存在這個資料庫的設定，資料庫不動）；
        清單、滑鼠提示、複製資訊都用改過的，不再出現 ⚠。on=False：還原成原本的描述。"""
        fixes = dict(self._desc_fixes())
        done = []
        for rid in ids or []:
            try:
                r = self.db.info(int(rid))
            except Exception:
                continue
            if on:
                ax = self.run_field_axis(r)
                if ax and M.dir_mismatch(r.exp_name, ax):
                    fixes[str(r.run_id)] = ax
                    done.append(r.run_id)
            elif fixes.pop(str(r.run_id), None):
                done.append(r.run_id)
        self._view["desc_fix"] = fixes
        self._save_per_run()
        self._fill_tree()
        if done:
            self.status(("描述的方向改成實際的磁鐵（只在軟體裡，資料庫不動）：" if on else "還原成原本的描述：")
                        + "、".join(f"run {r}" for r in done), "ok")
        self._warn_dirs(quiet=True)
        return done

    def _has_xyz_field(self):
        try:
            return any(M.field_axis(n) for r in (self.db.runs() if self.db else []) for n in r.setpoints)
        except Exception:
            return False

    def set_holder(self, h, confirm=True):
        """設定樣品的 holder（每個資料庫記一個）：決定 x / y / z 哪個是 B⊥、哪兩個是 B∥；清單、所有圖、匯出跟著改。"""
        if h not in M.HOLDERS:
            return
        self._view["holder"] = h
        if confirm:
            self._view["holder_ok"] = True
        self._apply_gate_roles()
        self._save_per_run()
        self._update_holder_bar()
        try:
            self._holder_var.set(h)
        except (AttributeError, tk.TclError):
            pass
        self._fill_tree()
        self._update_conditions()
        self.status(f"樣品的 holder：{h}（{M.HOLDER_HELP[h]}）", "ok")
        if self.tree.selection():
            self._schedule_plot()

    def _build_holder_bar(self, parent):
        acc = T.ACCENTS[self.category]
        bar = self._holder_bar = tk.Frame(parent, bg=acc["soft"], padx=T.px(8), pady=T.px(6),
                                          highlightthickness=1, highlightbackground=acc["main"])
        self._holder_q = tk.Label(bar, text="", bg=acc["soft"], fg=acc["text"], font=T.font(9, "bold"),
                                  anchor="w", justify="left")
        self._holder_q.pack(fill="x")
        self._holder_q.bind("<Configure>", lambda e: self._holder_q.configure(wraplength=max(e.width - T.px(4), 160)),
                            add="+")
        flow = Flow(bar, bg=acc["soft"], gap=T.px(6))
        flow.pack(fill="x", pady=(T.px(4), 0))
        self._holder_btns = {}
        for h, txt in (("平行板", "平行板：y ⊥ 樣品（x、z ∥）"), ("垂直板", "垂直板：z ⊥ 樣品（x、y ∥）"),
                       ("不分方向", "不分方向（Bx、By、Bz）")):
            g = flow.group()
            b = ttk.Button(g, text=txt, style="Small.TButton", command=lambda h_=h: self.set_holder(h_))
            b.pack(side="left")
            Tooltip(b, f"{h}：{M.HOLDER_HELP[h]}。每個資料庫（樣品）記一個；之後可以在「工具 → 🧲 樣品的 holder」改")
            self._holder_btns[h] = b
        self._holder_note = tk.Label(bar, text="", bg=acc["soft"], fg=T.MUTED, font=T.font(8), anchor="w",
                                     justify="left")
        self._holder_note.pack(fill="x", pady=(T.px(3), 0))
        self._holder_note.bind("<Configure>",
                               lambda e: self._holder_note.configure(wraplength=max(e.width - T.px(4), 160)), add="+")

    def _update_holder_bar(self):
        """有 x / y / z 方向磁場的資料、這個資料庫還沒回答過 → 資料清單上面問一次。"""
        bar = getattr(self, "_holder_bar", None)
        if bar is None:
            return
        has = self.db is not None and self._has_xyz_field()
        show = has and not (self._view or {}).get("holder_ok")
        cb = getattr(self, "_dir_cb", None)
        try:
            if cb is not None:
                if has and not cb.winfo_ismapped():
                    cb.pack(side="left", padx=(6, 0))
                elif not has and cb.winfo_ismapped():
                    self.dir_var.set(self.DIR_FILTERS[0])
                    cb.pack_forget()
        except tk.TclError:
            pass
        try:
            if show:
                axes = sorted({M.field_axis(n) for r in self.db.runs() for n in r.setpoints if M.field_axis(n)})
                self._holder_q.configure(text="🧲 這個樣品放在哪一種量測 holder？（決定哪個方向的磁場垂直樣品："
                                              f"這個資料庫有 {'、'.join(a + ' 方向' for a in axes)} 的磁場）")
                self._holder_note.configure(text=f"還沒選之前先當作「{self.holder()}」：{M.HOLDER_HELP[self.holder()]}。"
                                                 "選了就不會再問（每個資料庫記一個），之後在「工具 → 🧲 樣品的 holder」可以改")
                if not bar.winfo_ismapped():
                    tf = getattr(self, "_tree_frame", None)
                    bar.pack(fill="x", pady=(6, 0), **({"before": tf} if tf is not None else {}))
            elif bar.winfo_ismapped():
                bar.pack_forget()
        except tk.TclError:
            pass

    def holder_menu(self):
        """工具 →「🧲 樣品的 holder」：三選一（目前的打勾）。"""
        m = tk.Menu(self.root, tearoff=0)
        cur = self.holder()
        segs = self.holder_segments()
        if segs:
            m.add_command(label="目前：" + self.holder_summary(), state="disabled")
            m.add_command(label="一開始（第一段）的 holder：", state="disabled")
        for h in M.HOLDERS:
            m.add_command(label=("● " if cur == h else "　 ") + f"{h}：{M.HOLDER_HELP[h]}",
                          command=lambda h_=h: self.set_holder(h_))
        sel = sorted(int(i) for i in self.tree.selection())
        m.add_separator()
        if sel:
            sub = tk.Menu(m, tearoff=0)
            for h in M.HOLDERS:
                sub.add_command(label=f"{h}：{M.HOLDER_HELP[h]}", command=lambda h_=h: self.set_holder_from(sel[0], h_))
            m.add_cascade(label=f"從 run {sel[0]} 開始換成…（例如回溫換樣品座）", menu=sub)
        else:
            m.add_command(label="從某一筆開始換 holder：先在清單選那一筆（或在那一筆按右鍵）", state="disabled")
        for start, h in segs:
            m.add_command(label=f"拿掉「從 run {start} 開始是{h}」", command=lambda s_=start: self.set_holder_from(s_, None))
        try:
            m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    def update_gatecal(self, name, replot=True, **kw):
        """改一個閘極的換算設定（例如由電荷中性線的斜率算出的 hBN 厚度、截距當 V₀）：存在這個資料庫、可以 Ctrl+Z。"""
        return self.calibrate_gates({name: kw}, replot=replot)

    def calibrate_gates(self, changes, dual=None, replot=True, msg="", src="手動"):
        """一次改好幾個閘極的換算設定（一個 Ctrl+Z 復原全部）。
        changes = {參數名稱: {d_nm / V0 / eps_r / material: 值}}；dual = (底部名稱, 頂部名稱, V_b0, V_t0, 說明) = 雙閘極 n–D 的中性點。
        src：這些值是從哪裡來的（手動、斜率反推、R vs Vg 中性點…），和時間一起記在每個值上、也記進變更紀錄。"""
        from ..core import gatecal as GC
        old = json.dumps(self._gatecal, ensure_ascii=False, sort_keys=True)
        g = GC.record_changes(dict(self._gatecal), changes or {}, src)
        if dual is not None:
            nb, nt, vb0, vt0, dsrc = dual
            g = GC.record_dual(g, nb, nt, float(vb0), float(vt0), str(dsrc or src or ""))
        self._gatecal = g
        self._apply_gate_roles()
        self._save_per_run()
        if not getattr(self, "_undoing", False):
            self._push_history([("__gatecal__", "", "", old, json.dumps(self._gatecal, ensure_ascii=False, sort_keys=True))])
        if not msg:
            parts = [f"{n} " + "、".join(f"{k} = {v:g}" if isinstance(v, (int, float)) else f"{k} = {v}" for k, v in kw.items())
                     for n, kw in (changes or {}).items()]
            if dual is not None:
                parts.append(f"雙閘極中性點 ({dual[2]:+.4g}, {dual[3]:+.4g}) V")
            msg = "⚡ 閘極換算：" + "；".join(parts)
        self.status(msg + "（Ctrl+Z 復原）", "ok")
        if replot and self.tree.selection():
            self._schedule_plot(60)

    def show_gatecal_log(self):
        """📜 閘極換算的變更紀錄：每一次改了哪個值、從多少改成多少、從哪裡來、什麼時候。"""
        from ..core import gatecal as GC
        txt = GC.log_text(self._gatecal) or "還沒有變更紀錄（之後在這個資料庫改閘極換算都會記下來）"
        win = tk.Toplevel(self.root)
        win.title("📜 閘極換算的變更紀錄")
        win.configure(bg=T.CARD)
        box = tk.Text(win, width=96, height=min(30, txt.count("\n") + 3), bg=T.CARD, fg=T.TEXT, font=T.font(9),
                      wrap="word", relief="flat")
        box.insert("1.0", txt)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=12, pady=10)
        ttk.Button(win, text="關閉", style="Ghost.TButton", command=win.destroy).pack(pady=(0, 10))
        self._gatecal_log_win = win
        return txt

    def edit_gate_cal(self):
        """⚡ 閘極換算：每個閘極的介電層（材料 / ε_r / 厚度）與 Dirac 點 V₀、石墨烯 v_F → 圖上可以換成 n、μ、D。"""
        from ..core import gatecal as GC
        if not self.db:
            messagebox.showinfo("閘極換算", "先開一個資料庫")
            return
        gates = sorted({n for r in self.all_runs for n in r.gate_params} | {k for k in self._gatecal if not k.startswith("__")})
        win = tk.Toplevel(self.root)
        win.title("⚡ 閘極換算（載子濃度 n、化學勢 μ、位移場 D）")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        try:
            win.transient(self.root)
        except Exception:
            pass
        tk.Label(dlg, text="n = C(V_g − V₀)/e，C = ε₀ε_r/d（平行板電容）；μ = sgn(n)·ħv_F·√(π|n|)（石墨烯 Dirac 能帶）。\n"
                 "每個閘極各一組，存在這個資料庫。圖的參數「閘極軸顯示成」選 n / μ / D 就會用這裡的值。\n"
                 "V₀ = 電荷中性點（Dirac 點）的閘極電壓：「R vs Vg（電阻）」會自動找 R₀ 最大的位置。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("閘極參數", "介電層", "ε_r", "厚度 d (nm)", "V₀ (V)", "")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 8))
        rows = {}
        mats = list(GC.MATERIALS)

        def info_text(r):
            try:
                cal = dict(eps_r=float(r["eps"].get()), d_nm=float(r["d"].get()), V0=float(r["V0"].get() or 0))
                C = GC.capacitance(cal)
                return f"C = {C * 1e5:.3g} nF/cm²，每 1 V = {C / GC.E / 1e16:.3g}×10¹² cm⁻²"
            except (ValueError, ZeroDivisionError):
                return "（數字不對）"
        if not gates:
            tk.Label(body, text="這個資料庫沒有閘極掃描軸", bg=T.CARD, fg=T.MUTED).grid(row=1, column=0, columnspan=5, sticky="w")
        for k, n in enumerate(gates, start=1):
            cal = GC.get(n)
            r = {"mat": tk.StringVar(value=cal.get("material") if cal.get("material") in mats else "自訂"),
                 "eps": tk.StringVar(value=f"{cal['eps_r']:g}"), "d": tk.StringVar(value=f"{cal['d_nm']:g}"),
                 "V0": tk.StringVar(value=f"{cal.get('V0') or 0:g}")}
            tk.Label(body, text=n + ("　（預設值）" if cal.get("default") else ""), bg=T.CARD, fg=T.TEXT,
                     font=T.font(9, "bold")).grid(row=2 * k - 1, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
            cb = ttk.Combobox(body, textvariable=r["mat"], values=mats, state="readonly", width=8)
            cb.grid(row=2 * k - 1, column=1, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["eps"], width=6).grid(row=2 * k - 1, column=2, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["d"], width=8).grid(row=2 * k - 1, column=3, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["V0"], width=9).grid(row=2 * k - 1, column=4, sticky="w", padx=(0, 8), pady=(4, 0))
            lab = tk.Label(body, text=info_text(r), bg=T.CARD, fg=T.FAINT, font=T.font(8))
            lab.grid(row=2 * k, column=1, columnspan=5, sticky="w")
            prov = GC.provenance_text(n)
            if prov:
                Tooltip(lab, prov)
            r["lab"] = lab

            def on_mat(*_a, r=r):
                e = GC.MATERIALS.get(r["mat"].get())
                if e:
                    r["eps"].set(f"{e:g}")
            r["mat"].trace_add("write", on_mat)
            for key in ("eps", "d", "V0"):
                r[key].trace_add("write", lambda *_a, r=r: r["lab"].configure(text=info_text(r)))
            rows[n] = r
        bots = [n for n in gates if GC._side(n) == "bottom"]
        tops = [n for n in gates if GC._side(n) == "top"]
        dual_vars = None
        if bots and tops:                                   # 雙閘極 n–D 的中性點（D = 0）
            d = self._gatecal.get("__dual__") or {}
            nb = d.get("b") if d.get("b") in bots else bots[0]
            nt = d.get("t") if d.get("t") in tops else tops[0]
            db_ = tk.Frame(dlg, bg=T.CARD)
            db_.pack(fill="x", padx=12, pady=(8, 0))
            tk.Label(db_, text=f"雙閘極 n–D 的中性點（D = 0）：{nb} =", bg=T.CARD, fg=T.TEXT,
                     font=T.font(9)).pack(side="left")
            vb_var = tk.StringVar(value="" if d.get("Vb0") is None else f"{d['Vb0']:g}")
            ttk.Entry(db_, textvariable=vb_var, width=8).pack(side="left", padx=4)
            tk.Label(db_, text=f"V、{nt} =", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
            vt_var = tk.StringVar(value="" if d.get("Vt0") is None else f"{d['Vt0']:g}")
            ttk.Entry(db_, textvariable=vt_var, width=8).pack(side="left", padx=4)
            tk.Label(db_, text="V（空白 = 用各自的 V₀；「電荷中性線」頁的 n–D 自動校正會填）", bg=T.CARD, fg=T.FAINT,
                     font=T.font(8)).pack(side="left")
            dual_vars = (nb, nt, vb_var, vt_var, d.get("src") or "手動")
        o = GC.opts()
        ob = tk.Frame(dlg, bg=T.CARD)
        ob.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(ob, text="石墨烯 v_F (m/s)", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        vf_var = tk.StringVar(value=f"{o['vF']:g}")
        ttk.Entry(ob, textvariable=vf_var, width=9).pack(side="left", padx=6)
        qc_var = tk.BooleanVar(value=bool(o["qc"]))
        ttk.Checkbutton(ob, text="n 含量子電容（e ΔV = e²n/C + μ；介電層很薄時差比較多）", variable=qc_var).pack(
            side="left", padx=(10, 0))
        glob_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="其他資料庫也預設用這些介電層（例如底部閘極一律 SiO₂ 280 nm；"
                        "每個資料庫自己填的值優先）", variable=glob_var).pack(anchor="w", padx=12, pady=(8, 0))
        tk.Label(dlg, text="計算方式：C = ε₀·ε_r / d，n = C·(V_g − V₀) / e；μ = sgn(n)·ħ·v_F·√(π|n|)；"
                 "D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)] / (2ε₀)。\n"
                 "ε_r 跟著材料（SiO₂ 3.9、hBN 3.5、Al₂O₃ 9、HfO₂ 25），選「自訂」可以填任意值；"
                 "頂部 hBN 是轉移的，厚度每個樣品不同（用 AFM 量）。",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(6, 0))

        def ok():
            new = {}
            try:
                for n, r in rows.items():
                    eps, d = float(r["eps"].get()), float(r["d"].get())
                    if eps <= 0 or d <= 0:
                        raise ValueError
                    new[n] = dict(material=r["mat"].get(), eps_r=eps, d_nm=d, V0=float(r["V0"].get() or 0))
                vf = float(vf_var.get())
            except ValueError:
                self.status("ε_r、厚度要是正數，V₀、v_F 要是數字", "error")
                return
            new["__opts__"] = dict(vF=vf, qc=bool(qc_var.get()))
            # 記來源：跟原本不一樣的值記成「手動（閘極換算視窗）」，沒改的保留原本的來源與時間
            merged = GC.record_changes(dict(self._gatecal),
                                       {n: {k: v for k, v in c.items()} for n, c in new.items() if not n.startswith("__")},
                                       "手動（閘極換算視窗）")
            merged["__opts__"] = new["__opts__"]
            merged.pop("__dual__", None)
            if dual_vars is not None:
                nb, nt, vb_var, vt_var, src = dual_vars
                try:
                    if vb_var.get().strip() and vt_var.get().strip():
                        vb_new, vt_new = float(vb_var.get()), float(vt_var.get())
                        d_old = self._gatecal.get("__dual__") or {}
                        same = (d_old.get("b"), d_old.get("t"), d_old.get("Vb0"), d_old.get("Vt0")) == (nb, nt, vb_new, vt_new)
                        merged = GC.record_dual(merged, nb, nt, vb_new, vt_new,
                                                src if same else "手動（閘極換算視窗）", keep_time=same, old=d_old)
                except ValueError:
                    self.status("雙閘極中性點要是數字", "error")
                    return
            new = merged
            self._gatecal = new
            if glob_var.get():
                self.gui_settings["gatecal_default"] = {k: v for k, v in new.items() if k not in ("__dual__", "__log__")}
                ST.save_settings(self.gui_settings)
            self._apply_gate_roles()
            self._save_per_run()
            win.destroy()
            self.status("閘極換算已更新：" + "；".join(f"{n} {c['d_nm']:g} nm ε_r {c['eps_r']:g} V₀ {c['V0']:+g} V"
                                                   for n, c in new.items() if not n.startswith("__"))[:160], "ok")
            if self.tree.selection():
                self._schedule_plot()
        prov_all = "\n".join(t for t in (GC.provenance_text(n, long=True) for n in gates) if t)
        dsrc = GC.dual_provenance_text()
        if prov_all or dsrc:
            tk.Label(dlg, text="目前的值從哪裡來：\n" + "\n".join(t for t in (prov_all, dsrc) if t), bg=T.CARD, fg=T.MUTED,
                     font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(6, 0))
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        ttk.Button(bf, text="📜 變更紀錄", style="Ghost.TButton", command=self.show_gatecal_log).pack(side="left", padx=6)
        sug = self.fab_gate_suggestion()                    # v2.82.0：Magic Tool 的製程紀錄有頂部 hBN 厚度
        tops_ = [n for n in rows if GC._side(n) == "top"]
        win._fab = None
        if sug and tops_:
            def fill_fab():
                for n_ in tops_:
                    rows[n_]["mat"].set("hBN")
                    rows[n_]["eps"].set(f"{sug['eps_r']:g}")
                    rows[n_]["d"].set(f"{sug['d_nm']:g}")
                self.status(f"頂部閘極帶入 Magic Tool 的 hBN 厚度 {sug['d_nm']:g} nm（按「確定」才存）", "ok")
            fb = ttk.Button(bf, text=f"⇩ 帶入 Magic Tool 的頂部 hBN（{sug['d_nm']:g} nm）", style="Small.TButton",
                            command=fill_fab)
            fb.pack(side="left", padx=6)
            Tooltip(fb, "這個樣品在 Magic Tool 的製程紀錄（堆疊最上面那層 hBN，或 AFM 量到的厚度）填進頂部閘極；按「確定」才存")
            win._fab = fill_fab
        win._ok, win._rows, win._vf, win._qc, win._glob = ok, rows, vf_var, qc_var, glob_var
        self._gatecal_dlg = win
        _sf.fit()
        return win

    def edit_gate_roles(self):
        """✎ 軸名稱與閘極：每個參數在圖上的名稱（例如 appl_voltage → V_ds），閘極是 V_g / V_bottom / V_top。
        所有圖的軸標籤、微分符號（dI_ds/dV_g…）、清單的「量測」欄都會跟著改。"""
        if not self.db:
            messagebox.showinfo("軸名稱", "先開一個資料庫")
            return
        units = {}
        for r in self.all_runs:
            for n in list(r.setpoints) + list(r.measured):
                units.setdefault(n, r.units.get(n, ""))
        names = sorted(units, key=lambda n: (n not in {g for r in self.all_runs for g in r.gate_params}, n))
        gates = sorted({n for r in self.all_runs for n in r.gate_params})
        win = tk.Toplevel(self.root)
        win.title("軸名稱與閘極")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(self.root)
        tk.Label(dlg, text="每個量測參數在圖上的名稱。所有圖的軸標籤、微分符號（例如 dI_ds/dV_g）、清單的「量測」欄都會跟著改。\n"
                 "寫法：V_ds → V 加下標 ds；也可以用 $...$ 寫數學式。空白 = 自動。設定存在這個資料庫。\n"
                 "這裡改的是「所有圖」。只想改這一張圖、或只改這個分析的圖：在圖上點兩下那個軸標籤，"
                 "或用圖上方的「✎ 標題、軸標籤與範圍」，可以選「只有這張圖」或「這個分析的所有圖」。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        roles = list(M.GATE_ROLES_INFO)
        labels = [M.GATE_ROLES_INFO[r]["label"] for r in roles]
        role_vars, sym_vars = {}, {}
        if gates:
            tk.Label(dlg, text="⚡ 閘極（沒有自訂名稱時用這個）", bg=T.CARD, fg=T.ACCENTS["2D"]["text"],
                     font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(4, 2))
            gb = tk.Frame(dlg, bg=T.CARD)
            gb.pack(fill="x", padx=12)
            for k, n in enumerate(gates):
                tk.Label(gb, text=n, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).grid(row=k, column=0, sticky="w", pady=2)
                var = tk.StringVar(value=labels[roles.index(M.gate_role(n))])
                ttk.Combobox(gb, textvariable=var, values=labels, state="readonly", width=40).grid(
                    row=k, column=1, sticky="w", padx=(10, 0), pady=2)
                role_vars[n] = var
        tk.Label(dlg, text="✎ 軸名稱", bg=T.CARD, fg=T.ACCENTS["1D"]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("參數", "單位", "自動的名稱", "自訂名稱（例如 V_ds、I_ds、V_g、B_z）", "用在")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 10))
        for k, n in enumerate(names, start=1):
            u = units[n]
            used = sum(1 for r in self.all_runs if n in r.setpoints or n in r.measured)
            tk.Label(body, text=n, bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=k, column=0, sticky="w", padx=(0, 10))
            tk.Label(body, text=u or "—", bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=k, column=1, sticky="w", padx=(0, 10))
            tk.Label(body, text=M.plain(M.auto_symbol(n, u)), bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(
                row=k, column=2, sticky="w", padx=(0, 10))
            var = tk.StringVar(value=str(M.CUSTOM_SYMBOLS.get(n) or ""))
            ttk.Entry(body, textvariable=var, width=16).grid(row=k, column=3, sticky="w", padx=(0, 10), pady=1)
            tk.Label(body, text=f"{used} 筆", bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=k, column=4, sticky="w")
            sym_vars[n] = var
        as_default = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="其他資料庫也預設這樣設定（閘極與軸名稱）", variable=as_default).pack(
            anchor="w", padx=12, pady=(10, 0))

        def clear_all():
            for var in sym_vars.values():
                var.set("")

        def ok():
            glob_r = dict(self.gui_settings.get("gate_roles") or {})
            glob_s = dict(self.gui_settings.get("symbols") or {})
            for n, var in role_vars.items():
                role = roles[labels.index(var.get())]
                self._axes[n] = role
                if as_default.get():
                    glob_r[n] = role
            for n, var in sym_vars.items():
                v = var.get().strip()
                if as_default.get():
                    if v:
                        glob_s[n] = v
                    else:
                        glob_s.pop(n, None)
                if v:
                    self._symbols[n] = v
                elif n in glob_s:
                    self._symbols[n] = ""              # 空白：這個資料庫用自動（蓋過其他資料庫的預設）
                else:
                    self._symbols.pop(n, None)
            if as_default.get():
                self.gui_settings["gate_roles"] = glob_r
                self.gui_settings["symbols"] = glob_s
                ST.save_settings(self.gui_settings)
            self._apply_gate_roles()
            self._save_per_run()
            win.destroy()
            self._fill_tree()
            self._update_conditions()
            changed = [f"{n} = {M.plain(M.symbol(n, units[n]))}" for n in names if M.CUSTOM_SYMBOLS.get(n)]
            self.status("軸名稱已更新" + ("：" + "、".join(changed[:4]) if changed else "（全部自動）"), "ok")
            if self.tree.selection():
                self._schedule_plot()
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="全部改回自動", style="Ghost.TButton", command=clear_all).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._ok, win._vars, win._default, win._syms = ok, role_vars, as_default, sym_vars
        _sf.fit()
        return win

    def _on_category(self, cat):
        if cat == self.category:
            return
        self._filters[self.category] = self.filter_var.get()
        self._only_sel = None
        self.category = cat
        if cat == "2D" and self.cond.get("2D", "all") == "all":
            self.cond["2D"] = self._default_2d_cond()      # 2D 一定分成 磁場 / 電場 / 其他
        if cat == "1D":
            self.cond["1D"] = "all"
        self.cond_bar.select(self.cond.get(cat, "all"), notify=False)
        self._apply_accent()
        self._suspend = True
        self.tree.selection_remove(self.tree.selection())
        self._suspend = False
        if self.filter_var.get() != self._filters[cat]:
            self.filter_var.set(self._filters[cat])
        else:
            self._fill_tree()
        self._load_feature_list()
        self._welcome()
        self._view["category"] = cat
        self._schedule_view_save()
        self._restore_selection(cat)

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
            pass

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
            pass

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
        self.current[self.category] = next(a for a in self.analyses[self.category] if a.name == name)
        self._view.setdefault("current", {})[self.category] = name
        self._schedule_view_save()
        self._remember_recent(name)
        self._fill_rail()
        self._build_params()
        self._schedule_plot(20)                         # 點功能是一次動作：馬上畫（以前等 0.3 秒）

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
        rest = [k for k in order if k in defs and k not in used and defs[k].kind != "bool"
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
        if not keys:
            return None
        self.gui_settings["feat_hinted"] = (seen + [a.name])[-300:]
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        fr = self._first_hint
        for w in fr.winfo_children():
            w.destroy()
        defs = {q.key: q for q in a.global_params}
        tk.Label(fr, text="💡 第一次用這個功能：最常調的是", bg=T.SUBTLE, fg=T.TEXT, font=T.font(9)).pack(side="left")
        for k in keys:
            lab = tk.Label(fr, text=f"「{defs[k].label.split('（')[0][:14]}」", bg=T.SUBTLE, fg=T.ACCENTS[self.category]["text"],
                           font=T.font(9, "underline"), cursor="hand2")
            lab.pack(side="left")
            lab.bind("<Button-1>", lambda e, k_=k: self.reveal_param(k_))
        x = tk.Label(fr, text="✕", bg=T.SUBTLE, fg=T.MUTED, font=T.font(9), cursor="hand2")
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self._hide_first_hint())
        Tooltip(x, "關掉（每個功能只提示一次）")
        try:
            fr.pack(fill="x", pady=(0, 4), before=self.param_scroll)
        except tk.TclError:
            return None
        self._first_hint_shown = a.name
        return keys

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
            self._maybe_first_hint(a_)
        except Exception:
            pass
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
            pass
        try:
            if self.param_filter_var.get():
                self.param_filter_var.set("")
            n = len(getattr(self, "_param_widgets", None) or {})
            want = n >= self.PARAM_FILTER_MIN
            shown = bool(getattr(self, "_pf_shown", False))
            if want and not shown:
                self._pf_frame.pack(fill="x", pady=(0, 4), before=self.param_scroll)
            elif not want and shown:
                self._pf_frame.pack_forget()
            self._pf_shown = want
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
        n = 0
        for key, (lab, w) in widgets.items():
            p = defs.get(key)
            label = p.label if p is not None else key
            tip = (p.tip or H.tip(a.name, key)) if p is not None else ""
            sec = getattr(p, "section", "") or ""
            ok = (FH.score(q, (label, sec, tip), synonyms=self._guide().synonyms(self), fuzzy=True) > 0) if q else True
            if changed is not None and key not in changed:
                ok = False
            n += ok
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
        t = time.perf_counter()
        a = self.current[self.category]
        self.perf.action = f"換功能：{a.name}"
        try:
            r = self._build_params_inner(a)
            self._after_params_built()
            return r
        finally:
            try:
                self.perf.record("panel", analysis=a.name, s=time.perf_counter() - t,
                                 cached=bool(getattr(self, "_panel_hit", False)))
            except Exception:
                pass

    def _build_params_inner(self, a):
        self._panel_hit = False
        self.prm_icon.configure(text=a.icon)
        self.prm_title.configure(text=T.cjk_wrap(a.title(self.probe)))
        self._range_dirty.clear() if hasattr(self, "_range_dirty") else None
        self._range_ax_idx = 0
        self._refresh_range_row(a, live=False)
        self._bind_general(a)
        self._apply_style_rows_for(a)
        extra = [] if a.multi else ["一次分析一筆（多選時用第一筆）"]
        if a.modes is not None:
            extra.append(f"支援：{a.modes_text}")
        hidden = a.name in (self.gui_settings.get("help_hidden") or [])
        self.help_lab.configure(text=T.cjk_wrap("；".join(extra) if hidden else
                                                a.help + ("　" + "；".join(extra) if extra else "")))
        if hidden and not extra:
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
               bool(self.gui_settings.get("help_open", not self._small_screen())), tuple(sorted(general)),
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
        else:
            n_basic = len(visible)
        while (0 < n_basic < len(visible) and visible[n_basic].section and visible[n_basic].key not in dems
               and visible[n_basic].section == visible[n_basic - 1].section and visible[n_basic - 1].key not in pins):
            n_basic += 1                                     # 同一類不要被「進階設定」切成兩半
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
                s_lab = tk.Label(sh, text="", bg=T.CARD, fg=T.FAINT, font=T.font(8), anchor="w", cursor="hand2")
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
            var = self._param_var(store, prm)
            tip_text = prm.tip or H.tip(a.name, prm.key)
            if prm.hideable and "隱藏這個選項" not in (tip_text or ""):
                tip_text = (tip_text + "\n" if tip_text else "") + "（用不到：右鍵 →「隱藏這個選項」，所有分析頁一起隱藏）"
            mark = "" if (inline_tips or not tip_text) else "  ⓘ"
            if prm.key in self._auto_pins:              # v2.68.0：自動放上面的標「★」（不是自己釘的 📌）
                mark = "  ★" + mark
                tip_text = ("★ 你常用（改過 " + str(self.usage.count(f"param:{prm.label}")) + " 次），所以放上面；"
                            "右鍵 →「不要自動放上面」\n" + (tip_text or ""))
            elif prm.key in pins:
                mark = "  📌" + mark
            if prm.kind == "bool":
                w = ttk.Checkbutton(self.param_frame, text=prm.label + mark, variable=var)
                w.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)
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
                              font=("Consolas", 9), relief="solid", bd=1, highlightthickness=0)
                box.insert("1.0", var.get())
                box.bind("<KeyRelease>", lambda e, b=box, v=var: self._text_to_var(b, v))
                box.bind("<FocusOut>", lambda e, b=box, v=var: self._text_to_var(b, v))
                box.grid(row=row, column=0, columnspan=2, sticky="ew", padx=(0, 4), pady=(0, 3))
                self._text_boxes[(store, prm.key)] = box
            else:
                # 名稱長的參數：名稱一行、輸入框在下一行整排（窄的時候不會擠成三四行的直條）
                stacked = len(prm.label) > 16
                lab = tk.Label(self.param_frame, text=T.cjk_wrap(prm.label + mark), bg=T.CARD, fg=T.MUTED,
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
                tk.Label(self.param_frame, text="↳ " + tip_text, bg=T.CARD, fg=T.FAINT, font=T.font(8),
                         wraplength=T.px(400), justify="left", anchor="w").grid(row=row, column=0, columnspan=2,
                                                                          sticky="w", pady=(0, 3))
                row += 1
            if k_vis >= n_basic and adv_keys and before is not None:
                try:
                    adv_widgets += [w for w in self.param_frame.winfo_children() if w not in before]
                except Exception:
                    pass
            if sec and kids0 is not None:                    # 這一區的參數（小標題收起時藏起來）
                try:
                    self._section_widgets.setdefault(sec, []).extend(
                        w for w in self.param_frame.winfo_children() if w not in kids0)
                except Exception:
                    pass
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
            hl = tk.Label(self.param_frame, text=f"🙈 已隱藏：{names} · 點這裡恢復", bg=T.CARD, fg=T.FAINT,
                          font=T.font(8), cursor="hand2", anchor="w", justify="left", wraplength=T.px(380))
            hl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 2))
            hl.bind("<Button-1>", lambda e, ks=[q.key for q in hidden_here]: self.hide_params(ks, False))
            Tooltip(hl, "這些選項是在右鍵選單「隱藏這個選項」藏起來的：所有分析頁一起隱藏、計算時當作沒勾。"
                        "點一下恢復顯示（勾選狀態回到隱藏前）")
            self._hidden_row = hl
            row += 1
        if not a.params:
            tk.Label(self.param_frame, text="這個功能沒有參數", bg=T.CARD, fg=T.FAINT,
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
            pass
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

    def _refresh_dots(self):
        """v2.80.0：改過的參數最右邊一個「●」，點一下這一個回到預設（Ctrl+Z 復原）。"""
        frame = getattr(self, "param_frame", None)
        widgets = getattr(self, "_param_widgets", None) or {}
        if frame is None:
            return
        dots = frame.__dict__.setdefault("_lta_dots", {})
        changed = set(self.changed_keys())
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
        self.set_params({key: v}, f"「{self._re_short.sub('', q.label).strip()}」改回預設（Ctrl+Z 復原）")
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
            pass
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
            pass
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
            pass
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
                pass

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
                pass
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
        adv = getattr(self, "_adv", None) or {}
        if adv.get("store") != store or len(adv.get("keys") or ()) < self.SEC_FOLD_MIN:
            return set()
        advk = set(adv.get("keys") or ())
        return {sec for sec, ks in (getattr(self, "_section_keys", None) or {}).items()
                if ks and all(k in advk for k in ks)}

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
            pass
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
            txt = f"{'▸' if closed else '▾'} {h['sec']}" + ("（續）" if h["again"] else "") + (f"（{more}）" if more else "")
            try:
                h["title"].configure(text=txt)
                h["status"].configure(text=st.get(h["sec"], ""))
            except (tk.TclError, AttributeError):
                pass
        self._refresh_dots()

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
        txt = f"{'▾' if is_open else '▸'} 進階設定（{len(adv['keys'])} 項" + (f"，{changed} 項改過" if changed else "") + "）"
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
            return
        try:
            p = self._params(per_item=False)
        except Exception:
            return
        mark = getattr(self, "_inactive_marks", {})
        for prm in a.global_params:
            if prm.active is None or prm.key not in getattr(self, "_param_widgets", {}):
                continue
            lab, w = self._param_widgets[prm.key]
            on = prm.is_active(p)
            hint = f"（{prm.needs}才有作用）" if prm.needs else "（目前的設定用不到）"
            try:
                if w is not None:
                    w.state(["!disabled"] if on else ["disabled"])
                tgt = lab if lab is not None else w
                if tgt is not None:
                    text = tgt.cget("text")
                    text = text if isinstance(text, str) and text else prm.label
                    base = mark.get((a.store_key, prm.key), text.replace(hint, ""))
                    mark[(a.store_key, prm.key)] = base
                    tgt.configure(text=base if on else base + hint)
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
            return row + 1
        box = tk.Frame(self.param_frame, bg=bg, padx=10, pady=7)
        box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        labels = []
        top = tk.Frame(box, bg=bg)
        top.pack(anchor="e", fill="x")
        w = tk.Label(top, text="✓ 我會用了，收起來", bg=bg, fg=T.MUTED, cursor="hand2", font=T.font(8, "underline"))
        w.pack(side="right")
        w.bind("<Button-1>", lambda e, n=a.name: self._hide_help(n, True))
        Tooltip(w, "每個功能各自記住；要再看時點參數上方的「ⓘ 顯示這個功能的說明」，或按 F1")

        def lab(text, **kw):
            w = tk.Label(box, text=text, bg=bg, fg=kw.pop("fg", T.TEXT), font=kw.pop("font", T.font(9)),
                         justify="left", anchor="w", wraplength=T.px(400), **kw)
            w.pack(anchor="w", fill="x", pady=kw.pop("pady", 0))
            labels.append(w)
            return w
        lab("什麼時候用：" + f["when"])
        is_open = bool(self.gui_settings.get("help_open", False))          # v2.76.0：預設收起來（點一下展開）
        t = lab(("▾ " if is_open else "▸ ") + "怎麼用（要選的資料 · 3 個步驟 · 怎麼看結果 · 常見問題）",
                fg=acc["text"], font=T.font(9, "bold"), cursor="hand2")
        t.bind("<Button-1>", lambda e: self._toggle_help())
        if is_open:
            lab("要選的資料：" + f["data"], fg=T.MUTED)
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
            ttk.Checkbutton(links, text="參數說明直接寫在每個參數下面（不勾 = 滑鼠移到 ⓘ 上才顯示）",
                            variable=self._tips_inline_var, command=self._toggle_tips_inline).pack(anchor="w", pady=(2, 0))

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
        tk.Label(holder, text="（正在用範例資料畫示意圖…）", bg=bg, fg=T.FAINT, font=T.font(8)).pack(anchor="w")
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
        threading.Thread(target=work, daemon=True).start()

    def _fill_example(self, holder, name, hit, bg):
        for w in holder.winfo_children():
            w.destroy()
        if not hit:
            tk.Label(holder, text="（這個功能沒辦法用範例資料畫示意圖）", bg=bg, fg=T.FAINT, font=T.font(8)).pack(anchor="w")
            return
        try:
            img = tk.PhotoImage(master=self.root, file=hit[0])
        except Exception:
            return
        lab = tk.Label(holder, image=img, bg=bg, cursor="hand2", relief="solid", borderwidth=1)
        lab.image = img
        lab.pack(anchor="w")
        lab.bind("<Button-1>", lambda e: self._show_example_large(name, hit[1]))
        tk.Label(holder, text="↑ 範例資料（合成）正確跑出來的樣子；點圖看大圖", bg=bg, fg=T.FAINT,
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
        tk.Label(dlg, text="範例資料（合成的假資料）用這個功能、預設參數跑出來的結果", bg="white", fg=T.MUTED,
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
            return f"這個功能一次分析一筆（目前用第一筆 run {items[0].run_id}）；在清單按 ↑ / ↓ 換下一筆"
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
        if a_cur is not None and store == a_cur.store_key and prm.kind in ("bool", "choice"):
            self._refresh_active(a_cur)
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
                    pass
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
                    if q.key == prm.key and getattr(q, "shared", False):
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
        self._symbols = {}
        self.run_labels = {}
        self._pipeline = PL.normalize(None)
        self._notes = []
        hist = {}
        path = self._per_run_path()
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
            self._symbols = dict(data.pop("__symbols__", {}) or {})
            self.run_labels = {int(r): v for r, v in (data.pop("__runlabels__", {}) or {}).items() if v}
            self._pipeline = PL.normalize(data.pop("__pipeline__", None))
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
            pass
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

    def _save_per_run(self):
        self._save_job = None
        path = self._per_run_path()
        if not path:
            return
        try:
            ensure_dir(os.path.dirname(path))
            try:
                with open(path, encoding="utf-8") as f:
                    allc = json.load(f)
            except (OSError, ValueError):
                allc = {}
            clean = {an: {k: {str(r): v for r, v in vals.items()} for k, vals in keys.items() if vals}
                     for an, keys in self.per_run.items()}
            allc[self.db.name] = {an: keys for an, keys in clean.items() if keys}
            if self.run_colors:
                allc[self.db.name]["__colors__"] = {str(r): c for r, c in self.run_colors.items()}
            if self.run_marks:
                allc[self.db.name]["__marks__"] = {str(r): m for r, m in self.run_marks.items()}
            if getattr(self, "run_tags", None):
                allc[self.db.name]["__tags__"] = {str(r): v for r, v in self.run_tags.items() if v}
            params = {st: v for st, v in self.saved_params.items() if v}
            if params:
                allc[self.db.name]["__params__"] = params
            labels = {an: v for an, v in self.labels.items()
                      if v.get("suptitle") or v.get("axes") or v.get("legend") or any((v.get("hidden") or {}).values())
                      or any((v.get("legend_names") or {}).values())}
            if labels:
                allc[self.db.name]["__labels__"] = labels
            self._view["filters"] = dict(self._filters, **{self.category: self.filter_var.get()})
            allc[self.db.name]["__view__"] = self._view
            if self._axes:
                allc[self.db.name]["__axes__"] = self._axes
            if self._gatecal:
                allc[self.db.name]["__gatecal__"] = self._gatecal
            if self._lockin_amp:
                allc[self.db.name]["__lockin_amp__"] = {str(r): v for r, v in self._lockin_amp.items()}
            from ..core import spikes as _SPK
            if _SPK.SPIKES:
                allc[self.db.name]["__spikes__"] = _SPK.to_store()
            if self._symbols:
                allc[self.db.name]["__symbols__"] = self._symbols
            if self.run_labels:
                allc[self.db.name]["__runlabels__"] = {str(r): v for r, v in self.run_labels.items() if v}
            if self._notes:
                allc[self.db.name]["__notes__"] = self._notes
            if self._pipeline.get("steps") or self._pipeline.get("on"):
                allc[self.db.name]["__pipeline__"] = self._pipeline
            if self._history or self._redo or self._setting_log:
                allc[self.db.name]["__history__"] = self._history_json()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(allc, f, ensure_ascii=False, indent=1)
        except OSError as e:
            self.status(f"無法儲存逐筆設定：{e}", "warn")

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
        self._history_group = []

    def _end_group(self):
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
            a = self._analysis_by_store(params[0][1])
            if a is not None and a.name != self.current[self.category].name:
                from .guide import goto_feature
                goto_feature(self, a.name)
        self._undoing = True
        try:
            for c in (reversed(changes) if undo else changes):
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
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), wraplength=410, justify="left",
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
                     fg=T.FAINT, font=T.font(8), anchor="w").grid(row=row + 5, column=0, columnspan=2, sticky="w")
        self._item_hint_row = row + 6
        tr.bind("<Double-1>", self._edit_item_cell)
        tr.bind("<<TreeviewSelect>>", lambda e: self._on_item_row_select())
        tips = [f"{q.label}：{q.tip}" for q in a.per_item_params if q.tip]
        if tips:
            tk.Label(self.param_frame, text="↳ " + "　".join(tips), bg=T.CARD, fg=T.FAINT, font=T.font(8),
                     wraplength=T.px(410), justify="left", anchor="w").grid(row=row + 7, column=0, columnspan=2, sticky="w")
        self.item_tree = tr
        self._item_cols = cols
        self._refresh_item_table()

    def _refresh_item_table(self):
        tr = getattr(self, "item_tree", None)
        if tr is None:
            return
        a = self.current[self.category]
        tr.delete(*tr.get_children())
        store = self.per_run.get(a.store_key, {})
        infos = self._selected_infos()
        if self.cache is not None and any(i.run_id not in self.cache for i in infos):
            # 資料還在背景讀（例如剛選了 60 筆）：先列 run 與溫度，不在這裡同步讀檔（以前會卡住畫面）；
            # 讀完畫圖時會再更新一次，括號裡的預設值那時才出現
            if self.sort_var.get() == "溫度":
                infos.sort(key=lambda r: (r.T_K is None, r.T_K or 0, r.run_id))
            else:
                infos.sort(key=lambda r: r.run_id)
            for info in (infos if a.multi else infos[:1]):
                vals = [info.run_id, f"{info.T_K:g}" if info.T_K is not None else ""]
                vals += [store.get(q.key, {}).get(info.run_id, "") for q in a.per_item_params]
                tr.insert("", "end", iid=str(info.run_id), values=vals)
            tr.configure(height=max(3, min(len(infos), 8)))
            return
        try:
            items = self._items()
        except Exception:
            items = []
        if not a.multi:
            items = items[:1]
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
        tr.configure(height=max(3, min(len(items), 8)))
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
                pass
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
        key = self._item_cols[idx]
        bbox = tr.bbox(row, col)
        if not bbox:
            return
        x, y, w, h = bbox
        a = self.current[self.category]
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
            prm = next(q for q in a.per_item_params if q.key == key)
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
        if not a.multi:
            items = items[:1]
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
            rids = [it.run_id for it in (self._items() if a.multi else self._items()[:1])]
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
            pass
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
                 bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(anchor="w", padx=12, pady=(4, 0))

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
            pass
        ent.focus_set()
        ent.select_range(0, "end")
        win._ok, win._var, win._scope, win._auto = ok, var, scope, auto
        self._rename_win = win
        return win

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
            pass
        what = self.LABEL_NAMES.get(key, key) + ("" if k is None else f"（第 {k + 1} 張圖）")
        tk.Label(win, text=f"✎ {what}", bg=T.CARD, fg=T.ACCENTS[self.category]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        var = tk.StringVar(value=saved or text.get_text())
        ent = ttk.Entry(win, textvariable=var, width=44, font=T.font(11))
        ent.pack(fill="x", padx=12)
        scope = tk.StringVar(value="plot" if own_v else self.label_scope())
        t_plot, t_ana = self._scope_text(a)
        for val, txt in (("plot", t_plot), ("analysis", t_ana)):
            ttk.Radiobutton(win, text=txt, value=val, variable=scope).pack(anchor="w", padx=12, pady=(4 if val == "plot" else 0, 0))
        tk.Label(win, text="可以用 $...$ 寫數學式，例如 $dI_{ds}/dV_g$ (nS)、$V_{ds}$ (V)；「-」= 不顯示\n"
                 "所有圖裡同一個參數一起改名（例如 appl_TG 都叫 V_BG）：用「✎ 軸名稱（所有圖）」",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(4, 0))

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
            pass
        ent.focus_set()
        ent.select_range(0, "end")
        win._ok, win._var, win._auto, win._err, win._scope = ok, var, auto, err, scope
        self._rename_win = win
        return win

    def _drag_press(self, event):
        if str(getattr(self.toolbar, "mode", "")):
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
        ln = self._near_draggable(event)
        if ln is None:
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
                pass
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
                self.status("點兩下可以改這個標籤的名字（只改這張圖；所有圖一起改用「✎ 軸名稱」）", "info")
            if near is not None:
                spec = self._drag_spec(near)
                cursor = "sb_v_double_arrow" if spec.axis == "y" else "sb_h_double_arrow"
                if spec.tip:
                    self.status(spec.tip, "info")
            try:
                self.canvas.get_tk_widget().configure(cursor=cursor)
            except Exception:
                pass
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
        if drag["v"] is None:
            self.canvas.draw_idle()
            return
        spec = drag["spec"]
        try:
            new = (spec.value(drag["v"], self._current_item_text(spec.key, spec.run_id))
                   if spec.value else f"{drag['v']:.4g}")
        except Exception as e:
            self.status(f"無法設定：{e}", "error")
            self._schedule_plot(delay=50)
            return
        self.set_item_value(spec.key, spec.run_id, new)
        self.status(f"run {spec.run_id}：{new if spec.value else f'{spec.key} = {new}'}", "ok")
        self._schedule_plot(delay=50)

    def _drag_menu(self, ln, event):
        spec = self._drag_spec(ln)
        menu = tk.Menu(self.root, tearoff=0)

        def run(fn):
            try:
                new = fn(self._current_item_text(spec.key, spec.run_id))
            except Exception as e:
                self.status(f"無法設定：{e}", "error")
                return
            self.set_item_value(spec.key, spec.run_id, new)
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
                pass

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
        """雙擊「閘極」欄：把那一筆名稱裡的電壓填進搜尋框（BG=-24），同一個代號的舊條件換掉、其他條件留著。"""
        try:
            if self.tree.identify_region(event.x, event.y) != "cell":
                return None
            col, row = self.tree.identify_column(event.x), self.tree.identify_row(event.y)
            shown = list(getattr(self, "_tree_shown", None) or self.tree["columns"])
            name = shown[int(str(col).lstrip("#")) - 1]
        except (tk.TclError, ValueError, IndexError):
            return None
        if name != "gv" or not row:
            return None
        return self.filter_by_gate(int(row))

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
                text = f"run {r.run_id}：{r.exp_name}" + (f"　｜　{self.desc_shown(r)}" if self.desc_shown(r) not in ("", r.exp_name) else "")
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
        if cname == "gv" and row and self.tree.set(row, "gv"):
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
        try:
            self._color_menu(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        except Exception:
            self._color_menu(0, 0)

    def _color_menu(self, x, y):
        m = self._run_menu_build()
        try:
            m.tk_popup(x, y)
        finally:
            try:
                m.grab_release()
            except Exception:
                pass

    def _run_menu_build(self):
        """run 清單的右鍵選單（v2.67.0 拆出來：自我測試檢查功能地圖記的選單項目真的在裡面）。"""
        ids = [int(i) for i in self.tree.selection()]
        m = tk.Menu(self.root, tearoff=0)
        n = len(ids)
        st = "normal" if ids else "disabled"
        m.add_command(label="⭐ 標星號（S）", command=lambda: self.set_run_marks({r: "star" for r in ids}), state=st)
        m.add_command(label="✗ 打叉（X）", command=lambda: self.set_run_marks({r: "x" for r in ids}), state=st)
        m.add_command(label="清除 ⭐ / ✗", command=lambda: self.set_run_marks({r: None for r in ids}), state=st)
        m.add_command(label="🏷 標籤…（降溫第幾次、holder、好／壞接點、論文用…）",
                      command=lambda: self.tag_dialog(ids), state=st)
        m.add_command(label="📊 用分析範本算這幾筆（總表、報告）…", command=lambda: self.open_summary(ids), state=st)
        m.add_command(label="🌡 冷凍機 log：量這幾筆時的溫度…", command=lambda: self.open_fridge(ids), state=st)
        m.add_separator()
        m.add_command(label="📋 複製這" + ("筆" if n == 1 else f" {n} 筆") + "的資訊（資料庫、run、GUID、實驗描述…）",
                      command=lambda: self.copy_run_info(ids), state=st)
        m.add_command(label="⧉ 複製這" + ("筆" if n == 1 else f" {n} 筆") + "的圖（目前的分析功能）",
                      command=lambda: self.copy_run_figure(ids), state=st)
        m.add_command(label="ⓘ 量測時的儀器設定…" if n != 2 else "ⓘ 比較這兩筆的儀器設定…",
                      command=lambda: self.show_snapshot(ids), state="normal" if 1 <= n <= 2 else "disabled")
        grp = self.same_group_runs(ids[0]) if ids and self.db else []
        m.add_separator()
        m.add_command(label=f"🌡 選同一組的所有溫度（{len(grp)} 筆：名稱除了 T_ 以外一樣）",
                      command=lambda: self.select_same_group(ids[0]), state="normal" if len(grp) >= 2 else "disabled")
        m.add_command(label="🌡 同一組、只選某個溫度範圍…", command=lambda: self.ask_same_group_range(ids[0]),
                      state="normal" if len(grp) >= 2 else "disabled")
        from ..core import spikes as _SPK
        n_sp = sum(_SPK.count(r_) for r_ in ids)
        if n_sp:
            m.add_command(label=f"↺ 放回這幾筆移除的 {n_sp} 個跳點（✂）", command=lambda: self.clear_spikes(ids))
        no_iac = [r_ for r_ in ids if self.run_no_iac(self.db.info(r_))] if self.db else []
        if no_iac:
            m.add_command(label=f"〰? 填 lock-in 交流激發 I_ac（{len(no_iac)} 筆找不到）…", command=self.edit_lockin_amps)
        warn_ids = [r_ for r_ in ids if self.run_dir_warning(self.db.info(r_))] if self.db else []
        fixed_ids = [r_ for r_ in ids if str(r_) in self._desc_fixes()]
        if warn_ids:
            m.add_command(label=f"✎ 改描述的顯示：照實際的磁鐵方向（{len(warn_ids)} 筆，資料庫不動）",
                          command=lambda: self.fix_desc_dir(warn_ids))
        if ids and self.db and self._has_xyz_field():
            seg_ids, seg_name = self.seg_warn_ids(ids[0])
            if seg_ids and set(seg_ids) != set(warn_ids):
                m.add_command(label=f"✎ {seg_name}描述寫錯方向的全部改（{len(seg_ids)} 筆，資料庫不動）",
                              command=lambda: self.fix_desc_dir(seg_ids))
        if fixed_ids:
            m.add_command(label=f"↺ 還原成原本的描述（{len(fixed_ids)} 筆）", command=lambda: self.fix_desc_dir(fixed_ids, False))
        if ids and self._has_xyz_field():
            first = min(ids)
            sub = tk.Menu(m, tearoff=0)
            for h in M.HOLDERS:
                sub.add_command(label=("● " if self.holder_for(first) == h else "　 ") + f"{h}：{M.HOLDER_HELP[h]}",
                                command=lambda h_=h: self.set_holder_from(first, h_))
            if any(s_[0] == first for s_ in self.holder_segments()):
                sub.add_separator()
                sub.add_command(label=f"拿掉從 run {first} 開始的分段", command=lambda: self.set_holder_from(first, None))
            m.add_cascade(label=f"🧲 從 run {first} 開始換 holder（目前：{self.holder_for(first)}）", menu=sub)
        m.add_separator()
        m.add_command(label=f"為選取的 {n} 筆設定顏色", state="disabled")
        m.add_separator()
        m.add_command(label="用色盤選擇…", command=lambda: self._pick_color(ids), state=st)
        m.add_command(label="輸入 HEX 或 RGB…", command=lambda: self._type_color(ids), state=st)
        m.add_command(label="依溫度套用漸層（兩個顏色）…", command=lambda: self._gradient_colors(ids),
                      state="normal" if n >= 2 else "disabled")
        m.add_separator()
        m.add_command(label="清除顏色（恢復自動）", command=lambda: self.set_run_colors({r: None for r in ids}),
                      state=st)
        return m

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
            pass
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
        """這個資料庫的樣品（檔名開頭的編號，例如 P038）的標籤：和 Magic Tool 共用（yeep-core sampletags，v2.78.0）。"""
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
            tk.Label(win, text="（檔名開頭看不出樣品編號，例如 P038_…：沒有樣品的標籤）", bg=T.CARD, fg=T.MUTED,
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
        for iid in self.tree.get_children():
            mk = self.run_marks.get(int(iid))
            self.tree.set(iid, "mk", self.MARK_TEXT.get(mk, ""))
            tags = [t for t in (self.tree.item(iid, "tags") or ()) if t != "crossed"]
            if mk == "x":
                tags.append("crossed")
            self.tree.item(iid, tags=tags)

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
                pass

    def _tools_menu_build(self):
        """「▾ 工具」選單（v2.67.0 拆出來：自我測試檢查功能地圖記的選單項目真的在裡面）。"""
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="✎ 軸名稱與閘極（所有圖的軸標籤，例如 V → V_ds、閘極 V_g）", command=self.edit_gate_roles)
        m.add_command(label=f"🧲 樣品的 holder（目前：{self.holder()}；決定 B⊥、B∥ 是哪個方向）…", command=self.holder_menu)
        m.add_command(label="⚡ 閘極換算（介電層、Dirac 點 → 載子濃度 n、化學勢 μ、位移場 D）…", command=self.edit_gate_cal)
        m.add_command(label="〰 每筆的 lock-in 交流激發振幅…", command=self.edit_lockin_amps)
        m.add_command(label="🤖 AI 連線（讓 Claude 等 AI 看畫面、幫忙操作）…", command=self.open_ai)
        m.add_command(label="📝 分析筆記（自己的想法、AI 的建議）…", command=self.open_notes)
        m.add_command(label="📄 開啟結果檔（.mtres.json，重現當時的圖）…", command=self.open_result_file)
        m.add_command(label="📨 Telegram 通知（量完 run、批次做完）…", command=self.open_telegram)
        n_tmp = getattr(self, "_temp_count", None)                  # 先顯示目前有幾個可以清（背景算好的）
        m.add_command(label="🧹 清理暫存（沒有在用的）" + ("" if n_tmp is None else
                                                      f"　目前 {n_tmp} 個可以清" if n_tmp else "　目前沒有要清的"),
                      command=self.clean_temp)
        m.add_command(label="🧹 看大小再清（暫存、超過 90 天的錯誤紀錄和舊備份）…", command=self.open_cleanup)
        self._refresh_temp_count()                                   # 下次打開選單時是最新的
        m.add_separator()
        m.add_command(label="執行批次分析設定檔…", command=self._tool_run_job)
        m.add_command(label="執行全部批次分析", command=lambda: self.spawn_console("run-all", "--pause"))
        m.add_separator()
        m.add_command(label="更新資料總表（catalog.xlsx）",
                      command=lambda: self.spawn_console("catalog", "--open", "--pause"))
        m.add_command(label="為目前的資料庫建立批次設定檔",
                      command=lambda: self.spawn_console("new", self.db.path) if self.db else None,
                      state="normal" if self.db else "disabled")
        m.add_command(label="開啟 jobs 資料夾", command=lambda: self._open_path(os.path.join(TOOL_ROOT, "jobs")))
        m.add_command(label="從舊的工具資料夾匯入 jobs 設定檔…", command=self.import_jobs)
        m.add_separator()
        m.add_command(label="文字選單（tools.bat）", command=lambda: self.spawn_console("menu"))
        m.add_command(label="環境檢查（diag）", command=lambda: self.spawn_console("diag", pause=True))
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
        try:
            os.startfile(path)
        except Exception:
            self.status(path)

    # ---------------------------------------------------------------- 自動更新
    def _periodic_update_check(self):
        if self._dead:
            return
        if self.gui_settings.get("auto_update_check", True):
            self.check_update()
        self.root.after(self.UPDATE_INTERVAL_MS, self._periodic_update_check)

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
        tk.Label(dlg, text="發生了什麼事？（可留空，例如「開 quad_002 時整個關掉」）", bg=T.CARD, fg=T.TEXT,
                 font=T.font(10)).pack(anchor="w", padx=12)
        note = tk.Text(dlg, height=4, width=60, wrap="word", relief="solid", borderwidth=1,
                       bg=T.TEXT_BG, fg=T.TEXT, font=T.font(10))
        note.pack(fill="both", expand=True, padx=12, pady=4)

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
                     "狀態列": self.status_var.get() if getattr(self, "status_var", None) else ""}
            try:
                path, files = bugreport.make_report(path, extra=extra, note=note.get("1.0", "end"))
            except Exception as e:
                messagebox.showerror("打包錯誤記錄", f"打包失敗：{e}", parent=win)
                return
            win.destroy()
            self.status(f"已打包錯誤記錄：{path}", "ok")
            bugreport.reveal(path)
            messagebox.showinfo("打包錯誤記錄", f"已存到：\n{path}\n\n內容：{'、'.join(files)}\n\n"
                                "請把這個 zip 用 Email / Teams / LINE 傳給維護者。", parent=parent)
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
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
                pass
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
                           accent=T.ACCENTS[self.category])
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
            pass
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
                self.version_badge.configure(text=f"v{__version__} → {label}", bg=a["main"],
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
                           sub=sub, accent=T.ACCENTS[self.category])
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
        args = [sys.executable, "-m", "lta", "app"]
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
        return p

    # ================================================================== 繪圖
    def _schedule_plot(self, delay=300):
        if not self.autoplot_var.get():
            return
        if self._plot_job is not None:
            self.root.after_cancel(self._plot_job)
        self._plot_job = self.root.after(delay, self.plot)

    def _get_ds(self, rid):
        ds = self.cache.get(rid)
        if ds is None:
            ds = self.db.load(rid)
            self.cache[rid] = ds
        return ds

    def _items(self):
        infos = self._selected_infos()
        if not infos:
            return []
        if self.sort_var.get() == "溫度":
            infos.sort(key=lambda r: (r.T_K is None, r.T_K or 0, r.run_id))
        else:
            infos.sort(key=lambda r: r.run_id)
        n = len(infos)
        cm = self.cmap_var.get()
        if cm == "自動":
            cm = "tab10" if n <= 10 else "turbo"
        cmap = colormaps[cm]
        qualitative = cm in ("tab10", "tab20")
        steps = PL.active_steps(getattr(self, "_pipeline", None), self.category)
        items = []
        for k, info in enumerate(infos):
            if cm == "tab10" and self.cmap_var.get() == "自動":
                color = T.PLOT_CYCLE[k % len(T.PLOT_CYCLE)]
            elif qualitative:
                color = cmap(k % cmap.N)
            else:
                color = cmap(0.05 + 0.9 * k / max(n - 1, 1)) if n > 1 else cmap(0.25)
            color = self.run_colors.get(info.run_id, color)
            items.append(Item(self._get_ds(info.run_id), self._label(info), color, steps=steps))
        if self.gui_settings.get("stack_dir") == STACK_DIRS[1]:
            items.reverse()                  # 由高溫往上：最高溫在最下面（顏色仍跟著原本的順序）
        return items

    def _label(self, info):
        custom = self.run_labels.get(info.run_id)          # 點兩下圖例改過名字：所有圖都用它
        if custom:
            return custom
        mode = self.legend_var.get()
        Tt = fmt_T(info.T_K) if info.T_K is not None else None
        if mode == "溫度" and Tt:
            return Tt
        if mode == "run":
            return f"run {info.run_id}"
        if mode == "實驗描述":
            return f"{info.run_id}: {info.exp_name}"
        return f"{Tt} ({info.run_id})" if Tt else f"run {info.run_id}"

    def _render(self, fig, analysis, items, params):
        fig.clear()
        with M.holder_as(self.holder_for_items(items)):     # 這幾筆量的時候樣品在哪一種 holder（中途換過時照那一段）
            res = analysis.func(fig, items, params)
        if res.title:
            fig.suptitle(res.title, fontsize=10)
        return res

    def plot(self):
        self._plot_job = None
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
        try:
            items = self._items()
        except MemoryError:
            self._memory_error("讀取資料")
            return
        except Exception as e:
            self.status(f"讀取資料失敗：{e}", "error")
            return
        if not items:
            self._compute_gen += 1
            self._set_busy(None)
            self._welcome()
            return
        if not a.multi:
            items = items[:1]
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
                if not a.multi:
                    items = items[:1]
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
            params = self._params()
        except Exception as e:
            self._show_error(a, e)
            return
        if a.compute is not None:
            self._start_compute(a, items, params)
        else:
            self._compute_gen += 1
            self._set_busy(None)
            self._show(a, items, params)

    def _load_then_plot(self, ids):
        """選到還沒讀進來的 run：先在背景讀（畫面不會卡住），讀完再畫。"""
        self._compute_gen += 1
        gen, db = self._compute_gen, self.db
        self._loading = gen                              # 背景讀檔中（量效能、等畫完時用）
        self._set_busy((0, len(ids), "讀取資料"))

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
        self._set_busy((0, len(items), "準備中…"))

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
            m = self.SAMPLE_IN_NAME.match(stem or "")                     # 檔名開頭像樣品編號（P038_RT → P038）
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
                pass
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
        只傳樣品編號（檔名開頭像 P038 才有），不傳路徑或檔案。回傳訊息 id；沒有樣品編號回傳 None。"""
        sample = self.current_sample()
        if not sample:
            self.status("這個資料庫的檔名看不出樣品編號（要像 P038_RT 這樣開頭）", "warn")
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
            w = getattr(self, "_basket_win", None)
            try:
                if w is not None and w.win.winfo_exists():
                    w.refresh()
            except tk.TclError:
                pass
        return e

    def open_basket(self):
        from . import basket_ui
        return basket_ui.open_window(self)

    def open_sample_overview(self):
        from . import sample_ui
        return sample_ui.open_window(self)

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
            self.draw_lab.configure(text="⏳ " + text, fg=acc["text"])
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
                pass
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
        db, steps = self.db, list(items[0].steps) if items else []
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
                    pass
            except Exception:
                pass
            finally:
                self._prefetching = False
                try:
                    self.perf.record("prefetch", analysis=a.name, s=time.perf_counter() - t, n=done, heavy=True)
                except Exception:
                    pass
        threading.Thread(target=work, name="lta-prefetch-heavy", daemon=True).start()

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
        db, steps = self.db, list(item.steps)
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
                        pass
            except Exception:
                pass
            finally:
                self._prefetching = False
                try:
                    self.perf.record("prefetch", analysis=a.name, s=time.perf_counter() - t, n=done)
                except Exception:
                    pass
        threading.Thread(target=work, name="lta-prefetch", daemon=True).start()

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

    def _analysis_by_store(self, store):
        for lst in self.analyses.values():
            for x in lst:
                if x.store_key == store:
                    return x
        return None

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
                pass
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
            pass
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
            tk.Label(body, text="還沒有改過任何設定。改了參數、勾選框、下拉選單之後會列在這裡。", bg=T.CARD, fg=T.FAINT,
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
            tk.Label(left, text=f"{when}　{feat}{tag}", bg=T.CARD, fg=T.FAINT,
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

    def _set_busy(self, state):
        """state = (k, n, 說明) 顯示進度；None = 結束。"""
        try:
            if state is None:
                self.progress_bar.pack_forget()
                self.progress_lab.pack_forget()
                self.cancel_btn.pack_forget()
                self._busy_since = None
                self._draw_done()
                return
            k, n, text = state
            self._draw_progress(k / n if n else None, f"{text}　{k}/{n}" if n else text, background=True)
            self.progress_bar.configure(maximum=max(n, 1), value=k)
            self.progress_lab.configure(text=f"{text}　{k}/{n}" if n else text)
            if not self.progress_bar.winfo_ismapped():
                self.cancel_btn.pack(side="right", padx=(0, 8))
                self.progress_lab.pack(side="right", padx=(4, 8))
                self.progress_bar.pack(side="right", pady=3)
                self._busy_since = time.time()
        except tk.TclError:
            pass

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
        body = str(e) or type(e).__name__
        if fix:
            body += f"\n\n可能的解法 — {fix[0]}：\n{fix[1]}"
        else:
            body += "\n\n參數區上方的「怎麼用 → 常見問題」可能有答案；還是不行就用 ▾ 工具 →「打包錯誤記錄」傳給維護者。"
        self._message("發生錯誤", body, error=True)
        head = (f"可能的解法 — {fix[0]}：{fix[1]}\n\n" if fix else "")
        self._set_text(f"{a.name} 發生錯誤", head + tb, error=True)
        self.status(f"錯誤：{e}" + (f"　→ {fix[0]}" if fix else ""), "error")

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
        try:
            for w in self.fix_bar.winfo_children():
                w.destroy()
            self._fix_n = len(actions)
            if actions:
                flow = Flow(self.fix_bar, bg=T.CARD, gap=T.px(6), pady=T.px(2))     # 按鈕多、字長時換行（窄螢幕不被切掉）
                flow.pack(fill="x")
                tk.Label(flow.group(), text="一鍵：", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack()
                for k, (text, fn) in enumerate(show):      # v2.76.0：只有第一個（最該按的）是主色，其他是淡的
                    ttk.Button(flow.group(), text=text, style="SmallAccent.TButton" if k == 0 else "Small.TButton",
                               command=lambda f=fn, t=text: self._run_fix(f, t)).pack()
                if more or len(self.text_sections()) >= 3:       # 文字結果分好幾段：「⋯ 更多」可以複製某一段
                    mb = ttk.Button(flow.group(), text=f"⋯ 更多（{len(more)}）" if more else "⋯ 更多",
                                    style="Small.TButton")
                    mb.configure(command=lambda b=mb, mm=more: self._popup_fix_more(b, mm))
                    mb.pack()
                    Tooltip(mb, "其他一鍵動作：分成存檔讀回、跳轉、復原、其他，常用的排前面"
                                "（常用的會自己跑到外面來）")
            self._relayout_head()
        except tk.TclError:
            pass

    def _popup_fix_more(self, widget, more):
        m = self._fix_more_menu(more)
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                pass

    def _run_fix(self, fn, text=""):
        if text:
            self.use(self._fix_key(text))
        hist = getattr(self, "_history", None) or []
        last = hist[-1] if hist else None                  # 紀錄滿了長度不變：用最後一筆是不是換了判斷
        self._show_fixes([])
        try:
            fn()
        except Exception as e:
            self.status(f"沒辦法自動解決：{e}", "warn")
            return
        hist = getattr(self, "_history", None) or []
        if text and hist and hist[-1] is not last:       # 真的改了設定（可以復原）才顯示「已完成」
            self._done_hist = hist[-1]
            self._flash_done(f"✓ 已完成：{self._re_short.sub('', text).strip() or text}（Ctrl+Z 或右邊的「↶ 復原」）",
                             ms=8000)
        if self.tree.selection():
            self._schedule_plot(60)            # 和選取、參數改變觸發的重畫合併成一次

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
            pass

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
            self.chan_cb.configure(values=chans, width=max(12, min(20, max(len(c) for c in chans) + 1)))
            self.chan_var.set(cur)
            if not self.chan_row.winfo_ismapped():
                self.chan_row.pack(fill="x", anchor="w", pady=(2, 0), after=self.plot_sub)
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
            pass
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        tk.Label(dlg, text="dV/dI = lock-in 量到的 δV ÷ 交流激發 δI。每一筆依序找：這裡填的值 → 量測時的儀器設定（appl_current_AC）"
                 "→ 名稱裡的 Iac=… 或 lockin_1e-9 → 資料庫檔名的 lockin_1e-9 → 資料處理的預設值 → 1 nA。\n空白 = 自動；選取中的 run 排在最上面。存在這個資料庫，可以 Ctrl+Z。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("run", "名稱", "自動找到", "這一筆用（A；空白 = 自動）", "目前用")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 8))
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
            tk.Label(body, text=f"{ac:g}" if ac else "—", bg=T.CARD, fg=fg, font=T.font(9)).grid(row=k, column=2, sticky="w")
            v = tk.StringVar(value=f"{self._lockin_amp[r.run_id]:g}" if r.run_id in self._lockin_amp else "")
            ttk.Entry(body, textvariable=v, width=10).grid(row=k, column=3, sticky="w", padx=(0, 8), pady=1)
            tk.Label(body, text=f"{amp:g}（{src}）", bg=T.CARD, fg=T.FAINT if src != PL.LOCKIN_SRC_NONE else T.ERROR,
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
                pass
            self.status(f"lock-in 激發振幅：{len(new)} 筆手動填的（其他自動）", "ok")
            if self.tree.selection():
                self._schedule_plot(60)
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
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
                pass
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
        act = PL.active_steps(self._pipeline, self.category)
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
            if est > 0.35 and not partial:                  # 上次畫超過 0.35 秒：先把進度條秀出來
                self._draw_progress(0.12, f"繪圖中…（上次約 {est:.1f} 秒）")
            self.hover.reset()
            if self._click_cid is not None:
                for cid in (self._click_cid if isinstance(self._click_cid, list) else [self._click_cid]):
                    self.canvas.mpl_disconnect(cid)
                self._click_cid = None
            res = self._render(self.fig, a, items, params)
            if self._draw_on or time.time() - t_draw > 0.3:
                self._draw_progress(0.55, "繪圖中… 排版")
            self._restore_cuts(res, a, items)
            self._apply_panel_hide(a)
            self._relayout_panels()
            self._apply_labels(a, items)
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
            self._show_cards([] if partial else (getattr(res, "cards", None) or []))
            self._refresh_panel_strip()
            self._refresh_channel_box(items)
            self._set_hint(f"計算中，先顯示已完成的 {partial[0]} / {partial[1]} 筆…" if partial
                           else (res.hint or self._next_hint(a, items)))
            if not partial:
                self._clear_bad_marks()
                acts = [(t, (lambda f=f: f(self))) for t, f in (getattr(res, "actions", None) or [])]
                acts += self._next_steps(a, [t for t, _f in acts])
                hints = self._hint_fixes(a, items)
                self._show_fixes(hints + acts, keep=len(hints))
                self._show_aux()                                            # v2.73.0「＋ 輔助」
                self.set_section_status(getattr(res, "section_status", None))   # 小標題右邊的狀態（例如 B₀ 怎麼對準的）
                self._mark_steps(a, items, getattr(res, "step_marks", None))  # 步驟列：真的做完才打 ✓
                self._update_live_badge()                                   # 正在量的那筆：左下角「● 量測中…」
                self._warn_dirs()                                           # 描述寫 By、其實是 z 方向的磁鐵
                if getattr(self, "_copy_after_plot", None):                  # run 清單右鍵「複製這筆的圖」：畫好就複製
                    self._copy_after_plot = None
                    self.root.after(1, self.copy_figure)
            if self._draw_on or time.time() - t_draw > 0.3:
                self._draw_progress(0.8, "繪圖中… 畫到畫面上")
            self._draw_now()                              # 只畫一次（以前畫好又因為大小同步再畫一次）
            self._home_limits = self._remember_view()
            try:
                self.toolbar.update()
            except Exception:
                pass
            if partial:
                return
            self.result, self.last_items = res, items
            self._attach_tools(res)
            if res.on_click:
                h = self._wrap_click(res.on_click, self.toolbar)
                self._click_cid = [self.canvas.mpl_connect(ev, h) for ev in self._click_events(res.on_click)]
            elif any(getattr(t, "_b0_align", None) is not None for ax_ in self.fig.axes for t in ax_.texts):
                h = self._wrap_click(lambda e: None, self.toolbar)       # 沒有切線面板也能點「建議 B₀」
                self._click_cid = [self.canvas.mpl_connect("button_press_event", h)]
            ids = ", ".join(str(it.run_id) for it in items)
            self._set_text(f"{a.icon} {a.title(self.probe)}  ·  run {ids}", res.text)
            self._hl_orig = {}
            self._refresh_item_table()
            if getattr(self, "_hl_run", None) is not None and getattr(self, "item_tree", None) is not None \
                    and self.item_tree.exists(str(self._hl_run)):
                self._highlight_item(self._hl_run)
            tip = self._take_hint_pending()
            self.status(f"完成：{a.title(self.probe)}，{len(items)} 筆，{time.time() - t0:.2f} s"
                        + (f"　{tip}" if tip else ""), "ok")
            self._hub_status(a, items)
            from . import history_ui as _HU                   # v2.77.0：🗂 歷史圖（每次畫好自動記一筆）
            _HU.record(self, a, items, params, res)
        except MemoryError:
            self._axcopy_hide()
            self.fig.clear()
            self._memory_error("畫圖")
        except Exception as e:
            if partial:
                return                      # 部分結果畫不出來沒關係，等完整結果
            self._show_error(a, e)
        finally:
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
                    pass
                if self._compute_job is None:
                    self._draw_done()
                self._refresh_clim_dlg()
                self._schedule_prefetch(a, items, params)
                self._refresh_pins_soon()

    def _set_plot_header(self, a, items):
        a_col = T.ACCENTS[self.category]
        self._update_proc_chip()
        self.plot_icon.configure(text=a.icon)
        self.plot_title.configure(text=a.title(self.probe))
        ids = [it.run_id for it in items]
        sub = f"run {ids[0]}" if len(ids) == 1 else f"run {min(ids)}–{max(ids)}（{len(ids)} 筆）"
        used = []                                          # 用的量測通道（meas_voltage_K2、meas_voltage_Lockin1…）
        for it in items:
            deps = list(getattr(getattr(it, "ds", None), "dependents", None) or [])
            ch = it.measured or (deps[0] if deps else "")
            if ch and ch not in used:
                used.append(ch)
        chan = ("  ·  量測值 " + "、".join(used[:2]) + ("…" if len(used) > 2 else "")) if used else ""
        if used and any(PL.is_lockin(c) for c in used):          # lock-in：交流振幅（和直流 V–I、dV/dI 物理意義不同）
            li = any(st.get("key") == "lockin" for st in PL.active_steps(self._pipeline, self.category))
            chan += "（lock-in → 已換成 dV/dI）" if li else "（lock-in 交流振幅 V_ac）"
        self.plot_sub.configure(text=f"{sub}{chan}  ·  {self.db.name if self.db else ''}")
        self.n_chip.set(f"{len(items)} 筆", fg=a_col["text"], bg=a_col["soft"])
        modes = sorted({it.info.mode_short for it in items})
        mcol = T.MODE_COLORS["2D"] if self.category == "2D" else T.MODE_COLORS.get(items[0].mode, T.MUTED)
        self.mode_chip.set(" · ".join(modes), fg="white", bg=mcol)

    def _show_cards(self, cards):
        """圖上方的結果卡：[(名稱, 數值文字), …]；點一下複製數值，右鍵複製「名稱 = 數值」。"""
        row = self.cards_row
        sig = tuple((str(c[0]), str(c[1])) for c in cards[:6])
        if sig == getattr(self, "_cards_sig", None):
            return
        self._cards_sig = sig
        for w in row.winfo_children():
            w.destroy()
        self._cards_n = len(sig)
        if not sig:
            self._relayout_head()
            return
        acc = T.ACCENTS[self.category]
        flow = Flow(row, bg=T.CARD, gap=T.px(6), pady=T.px(2))   # 放不下時換行（窄螢幕不會被切掉）
        flow.pack(fill="x")
        for name, val in sig:
            card = tk.Frame(flow.group(), bg=acc["soft"], padx=T.px(7), pady=T.px(2), cursor="hand2")
            card.pack()
            l1 = tk.Label(card, text=name, bg=acc["soft"], fg=T.MUTED, font=T.font(8), cursor="hand2")
            l1.pack(side="left")
            l2 = tk.Label(card, text=val, bg=acc["soft"], fg=acc["text"], font=T.font(10, "bold"), cursor="hand2")
            l2.pack(side="left", padx=(T.px(4), 0))
            for w in (card, l1, l2):
                w.bind("<Button-1>", lambda e, v=val, n=name: self._copy_card(n, v, False))
                w.bind("<Button-3>", lambda e, v=val, n=name: self._copy_card(n, v, True))
            Tooltip(card, f"點一下複製「{val}」· 右鍵複製「{name} = {val}」")
        tb = tk.Label(flow.group(), text="⧉ 表格", bg=T.CARD, fg=acc["text"], font=T.font(8), cursor="hand2")
        tb.pack()
        tb.bind("<Button-1>", lambda e: self.cards_menu(e.x_root, e.y_root))
        Tooltip(tb, "全部的結果卡一次複製成表格：Excel（數值、誤差、單位分開三欄）、LaTeX、Markdown")
        fold = tk.Label(flow.group(), text="▴ 收成一行", bg=T.CARD, fg=T.FAINT, font=T.font(8), cursor="hand2")
        fold.pack()
        fold.bind("<Button-1>", lambda e: self.set_cards_open(False))
        Tooltip(fold, "提示、結果卡、一鍵按鈕收成一行，圖區多一點高度（矮螢幕預設收起；這個選擇會記住）")
        self._fold_lab = fold
        self._relayout_head()

    def copy_cards(self, fmt="excel"):
        """v2.80.0：全部的結果卡複製成表格（excel / latex / markdown）。回傳複製的文字。"""
        from ..core import cardtable as CT
        cards = [(str(c[0]), str(c[1])) for c in (getattr(self.result, "cards", None) or [])] if self.result else []
        if not cards:
            self.status("目前沒有結果卡可以複製", "warn")
            return ""
        title = ""
        try:
            ids = [it.run_id for it in self.last_items]
            title = f"{self.current[self.category].name}　run " + ", ".join(map(str, ids[:8])) + ("…" if len(ids) > 8 else "")
        except Exception:
            pass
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
            pass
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
                    pass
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
        if not str(exc).strip() and not str(per).strip():
            self.status("還沒有排除的點、也沒有哪一筆另外設，不用存", "info")
            return None
        if path is None:
            stem = os.path.splitext(os.path.basename(self.db.path))[0]
            path = filedialog.asksaveasfilename(title="存排除的點和每一筆另外設", initialdir=self._out_dir(),
                                                initialfile=f"{stem}_描邊設定.json", defaultextension=".json",
                                                filetypes=[("描邊設定", "*.json")])
            if not path:
                return None
        data = E.edges_to_json(exc, per, {r.run_id: r.guid for r in self.db.runs()}, self.db.path)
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
            d = E.parse_per_run(self.current_param("edge_per_run") or "")
            d.update(E.parse_per_run(per))
            per = E.format_per_run(d)
        self.set_params({"edge_exclude": exc, "edge_per_run": per},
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

    def _reset_plot_area(self):
        self._plot_need = (0, 0)
        self._show_cards([])
        self._set_hint("")
        self._clear_item_highlight(redraw=False)
        try:
            self._layout_plot()
        except Exception:
            pass

    def _set_hint(self, text):
        """圖上方的提示：只顯示第一句（最多約兩行，不把圖擠小），完整內容在滑鼠提示。"""
        self._hint_full = text or ""
        if not getattr(self, "_hint_tip", None):
            self._hint_tip = Tooltip(self.plot_hint, lambda: self._hint_full or "")
        try:
            if text:
                short = text
                for sep in ("。", "；", "\n"):
                    i = short.find(sep)
                    if 0 < i < len(short) - 1:
                        short = short[:i + (1 if sep == "。" else 0)]
                        break
                if len(short) > 72:
                    short = short[:70] + "…"
                if short != text:
                    short += "（滑鼠移上來看完整說明）"
                self.plot_hint.configure(text=T.cjk_wrap("💡 " + short), fg=T.ACCENTS[self.category]["text"])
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
            return isinstance(h, int) and h > 200 and h / max(T.PX, 0.5) < 780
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
            pass
        self._relayout_head()
        tip = self._take_hint_pending()
        if tip:
            self.status(tip, "info")
        try:
            self._layout_plot()
        except Exception:
            pass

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
            pass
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
        if self._fix_n:
            parts.append("一鍵：" + "、".join(getattr(self, "_fix_actions_shown", [])))
        return "\n".join(parts + ["點一下展開"])

    def _relayout_head(self):
        """標題列下面依序放：提示 → 結果卡 → 一鍵按鈕；收成一行時只放一行摘要（點一下展開）。"""
        try:
            for w in (self.plot_hint, self.cards_row, self.fix_bar, self.aux_bar, self.compact_row, self._done_row):
                w.pack_forget()
            if getattr(self, "_done_msg", "") and time.time() < getattr(self, "_done_until", 0):
                self._done_lab.configure(text=self._done_msg)
                self._done_row.pack(fill="x", pady=(T.px(2), 0))
            if self.cards_compact():
                sig = getattr(self, "_cards_sig", None) or ()
                self._compact_lab.configure(text="▸ " + " · ".join(f"{n} {v}" for n, v in sig))
                self._compact_fix.pack_forget()
                acts = getattr(self, "_fix_list", None) or []
                if acts:                                   # 第一個一鍵動作直接放在這一行，不用先展開
                    t0, fn0 = acts[0]
                    short = self._re_short.sub("", t0).strip() or t0
                    if len(short) > 12:
                        short = short[:11] + "…"
                    self._compact_fix_full = f"{t0}（一鍵）"
                    self._compact_fix.configure(text="⚡ " + short, command=lambda f=fn0, t=t0: self._run_fix(f, t))
                    self._compact_fix.pack(side="right", after=self._compact_btn, padx=(T.px(4), 0))
                more = len(acts) - 1
                self._compact_btn.configure(text="▾ 展開" + (f"（+{more}）" if more > 0 else ""))
                self.compact_row.pack(fill="x", pady=(T.px(2), T.px(2)))
                if self._aux_n and not self.ui_simple():
                    self.aux_bar.pack(fill="x")
                self._remind_hint_once()
                return
            if self._hint_on:
                self.plot_hint.pack(fill="x")
            if self._cards_n:
                self.cards_row.pack(fill="x")
            if self._fix_n:
                self.fix_bar.pack(fill="x")
            if self._aux_n and not self.ui_simple():       # 簡單模式不顯示「＋ 輔助」
                self.aux_bar.pack(fill="x")
        except tk.TclError:
            pass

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

    def _show_aux(self):
        """圖上方「＋ 輔助：」那一列：這個功能可以另外加在圖上的標記、比對線（預設都不畫，只看原始的圖；使用者 2026-12-17）。"""
        try:
            for w in self.aux_bar.winfo_children():
                w.destroy()
            items = self.aux_params()
            self._aux_n = len(items)
            if items:
                flow = Flow(self.aux_bar, bg=T.CARD, gap=T.px(6), pady=T.px(2))
                flow.pack(fill="x")
                lab = tk.Label(flow.group(), text="輔助：", bg=T.CARD, fg=T.MUTED, font=T.font(9))
                lab.pack()
                Tooltip(lab, "圖上另外加的標記、比對線、找峰 / 谷：預設都不畫（只看原始的圖），需要時按一下加上，再按一下拿掉")
                for q, on in items:
                    b = ttk.Button(flow.group(), text=("✓ " if on else "＋ ") + self._aux_label(q),
                                   style="SmallAccent.TButton" if on else "Small.TButton",
                                   command=lambda k=q.key: self.toggle_aux(k))
                    b.pack()
                    Tooltip(b, (q.tip or q.label) + ("（開著：按一下拿掉）" if on else "（按一下加上）"))
            self._relayout_head()
        except tk.TclError:
            pass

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
            self._tools.append(EraserTool(self))        # v2.72.0：⌫ 橡皮擦（沒開時不做事）
            from .interact import SplitTool
            self._tools.append(SplitTool(self))         # v2.74.0：疊圖中間的分界可以拖
        except Exception:
            pass

    def _wrap_click(self, handler, toolbar, hover=None):
        def on_click(event):
            hv = hover or self.hover
            if str(getattr(toolbar, "mode", "")):
                return
            if getattr(self, "_eraser_on", False) and event.name != "motion_notify_event" \
                    and getattr(event, "button", None) == 1 and toolbar is getattr(self, "toolbar", None):
                return                                   # ⌫ 橡皮擦開著：左鍵給橡皮擦（EraserTool）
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
            pass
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
            pass
        oc = getattr(getattr(self, "result", None), "on_click", None)
        rm = getattr(oc, "remove_selected", None)
        if rm is None:
            return None
        if rm(self.canvas):
            self.status("已刪除選取的切線", "ok")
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
                pass
        oc.changed = lambda xs, key=key: self._cuts_changed(key, xs)
        if hasattr(oc, "set_slopes"):
            sl = (self._view.get("slopes") or {}).get(key)
            if sl:
                try:
                    oc.set_slopes(sl)
                except Exception:
                    pass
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

    def _welcome(self):
        """還沒選資料時的引導畫面。"""
        self._draggables = []
        self._reset_plot_area()
        self._axcopy_hide()
        self.fig.clear()
        self.hover.reset()
        a = T.ACCENTS[self.category]
        self.fig.text(0.5, 0.70, f"{self.category} 資料分析", ha="center", va="center",
                      fontsize=24, fontweight="bold", color=a["main"])
        steps = ["① 在中間的清單選取 run（Ctrl / Shift 可多選）",
                 "② 在左邊點選分析功能",
                 "③ 調整參數，圖會自動更新"]
        for k, s in enumerate(steps):
            self.fig.text(0.5, 0.52 - k * 0.08, s, ha="center", va="center", fontsize=12, color="#374151",
                          bbox=dict(boxstyle="round,pad=0.6", fc=a["soft"], ec="none"))
        self.fig.text(0.5, 0.20, "不知道從哪裡開始？按 Ctrl+K 搜尋「我想要…」，或右上角「說明」→ 流程範本 / 範例資料",
                      ha="center", fontsize=10, color=a["text"])
        self.fig.text(0.5, 0.13, "滑鼠移到曲線上可讀數值　·　2D 色圖左鍵加切線、在切線上按右鍵刪除　·　Ctrl+滾輪 放大縮小",
                      ha="center", fontsize=9, color="#9ca3af")
        self.canvas.draw_idle()
        self.result = None
        self.plot_title.configure(text="尚未繪圖")
        self.plot_sub.configure(text=self.db.name if self.db else "請先選擇資料庫")
        self.n_chip.set("")
        self.mode_chip.set("", bg=T.CARD)

    def _message(self, title, body, error=False):
        self._reset_plot_area()
        self._axcopy_hide()
        self.fig.clear()
        self.hover.reset()
        col = T.ERROR if error else T.WARNING
        self.fig.text(0.5, 0.58, ("✕  " if error else "!  ") + title, ha="center", va="center",
                      fontsize=15, fontweight="bold", color=col, wrap=True)
        self.fig.text(0.5, 0.45, body, ha="center", va="center", fontsize=10, color="#4b5563", wrap=True)
        self.canvas.draw_idle()

    FOLD_OPEN_WORDS = ("⚠", "注意", "警告", "提醒", "不準")

    def _set_text(self, head, body, error=False):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", head + "\n", ("head",))
        self._folds = []
        blocks = str(body).split("\n\n")
        if error or len(blocks) < 3 or str(body).count("\n") < 8:
            self.text.insert("end", body, ("err",) if error else ())
        else:                                            # v2.68.0：第一段是摘要；其他每一段可以收起（⚠ 注意事項預設打開）
            self._insert_folded(blocks)
        self.text.configure(state="disabled")
        self._text_err = bool(error)
        self._text_last = (head, body, bool(error))
        if hasattr(self, "_text_summary"):
            self._update_text_summary()
        self._refresh_text_window()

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
            opened = self._fold_open(key, any(w in blk for w in self.FOLD_OPEN_WORDS))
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
                pass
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
            pass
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
                self.root.clipboard_append(box.get("1.0", "end-1c"))
                self.status("已複製文字結果", "ok")
            except tk.TclError:
                pass
        ttk.Button(bar, text="複製全部", style="Small.TButton", command=copy_all).pack(side="right")
        frm = tk.Frame(win, bg=T.CARD)
        frm.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        box = tk.Text(frm, font=(T.MONO_FAMILY, 10), wrap="word", bg=T.TEXT_BG, fg=T.TEXT, bd=0, highlightthickness=1,
                      highlightbackground=T.BORDER, padx=10, pady=8)
        ys = ttk.Scrollbar(frm, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=ys.set)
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
            box.insert("end", body, ("err",) if err else ())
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
            pass

    def status(self, msg, kind="info"):
        self.status_var.set(msg)
        log = getattr(self, "_status_log", None)
        if log is not None and msg and (not log or log[-1][1] != msg):
            log.append((time.time(), str(msg), kind))
            del log[:-80]
        self.status_dot.configure(fg={"ok": T.SUCCESS, "error": T.ERROR, "warn": T.WARNING,
                                      "busy": T.WARNING}.get(kind, T.FAINT))

    # ================================================================== 輸出
    def _out_dir(self):
        base = self.db.folder if self.db else os.getcwd()
        return ensure_dir(os.path.join(base, "01 Figure", "gui"))

    def _default_name(self):
        a = self.current[self.category]
        ids = [it.run_id for it in self.last_items]
        tag = (f"run{ids[0]}" if len(ids) == 1 else
               f"run{min(ids)}-{max(ids)}_{len(ids)}runs" if ids else "plot")
        return safe_name(f"{a.name.split('（')[0].split(' ')[0]}_{tag}")

    def _save_opts(self):
        """存圖的標題選項（記住上次的）：titles = 保留圖上的標題、suptitle = 另外加的大標題（空白 = 不加）。"""
        return dict(titles=bool(self.gui_settings.get("save_titles", True)),
                    suptitle=str(self.gui_settings.get("save_suptitle") or ""))

    def save_figure(self, ask=True):
        """⬇ 存圖：有 2 張以上的子圖時先問要存哪幾張、標題要不要留；只有一張就直接存。"""
        if self.result is None:
            messagebox.showinfo("存圖", "目前沒有圖可以存")
            return
        from . import panels as PN
        if ask and len(PN.groups(self.fig)) >= 2:
            return self.open_save_panels()
        return self._save_with(None, **self._save_opts())

    # ---------------------------------------------------------------- 存圖時記住座標範圍（同一張圖下次存直接用）
    def _view_lims(self, fig=None):
        """每張可以調範圍的子圖現在的 (xlim, ylim)：{子圖編號: ((x0, x1), (y0, y1))}。"""
        fig = fig or self.fig
        axes = self._label_axes(fig)
        out = {}
        try:
            for k, _n in self._range_axes_list(fig):
                ax = axes[k]
                out[k] = (tuple(float(v) for v in ax.get_xlim()), tuple(float(v) for v in ax.get_ylim()))
        except Exception:
            pass
        return out

    @staticmethod
    def _lims_same(a, b):
        if set(a) != set(b):
            return False
        for k in a:
            if not np.allclose(np.ravel(a[k]), np.ravel(b[k]), rtol=1e-6, atol=0):
                return False
        return True

    def _fig_key(self):
        """「同一張圖」= 同一個功能、同樣選的 run。"""
        a = self.current.get(self.category)
        ids = sorted(int(it.run_id) for it in (getattr(self, "last_items", None) or []))
        return f"{a.name if a else ''}|{','.join(map(str, ids))}"

    def _save_ranges_store(self):
        return self._view.setdefault("save_ranges", {})

    def _ranges_for_save(self):
        """存圖前：這張圖上次存的時候用的範圍；畫面上沒有自己縮放過（還是剛畫好的範圍）才用。
        回傳 (要套的範圍 or None, 說明)。"""
        if not self.gui_settings.get("save_ranges", True):
            return None, ""
        saved = self._save_ranges_store().get(self._fig_key())
        if not saved:
            return None, ""
        try:
            want = {int(k): (tuple(v[0]), tuple(v[1])) for k, v in (saved.get("lims") or {}).items()}
        except (TypeError, ValueError, IndexError, AttributeError):
            return None, ""
        cur = self._view_lims()
        home = getattr(self, "_home_lims", None) or {}
        if not want or set(want) - set(cur) or self._lims_same(want, cur):
            return None, ""
        if home and not self._lims_same(cur, home):
            return None, ""                              # 畫面上自己縮放過：用現在看到的
        return want, f"用了上次存這張圖時的座標範圍（{saved.get('time', '')}）"

    def _remember_save_ranges(self, lims):
        if not self.gui_settings.get("save_ranges", True) or not lims:
            return
        st = self._save_ranges_store()
        key = self._fig_key()
        st.pop(key, None)
        st[key] = {"lims": {str(k): [list(v[0]), list(v[1])] for k, v in lims.items()},
                   "time": time.strftime("%m/%d %H:%M")}
        while len(st) > 200:
            st.pop(next(iter(st)))
        self._schedule_save()

    def _save_with(self, keep, titles=True, suptitle="", path=None):
        """keep：要存的子圖編號（None = 畫面上看得到的）；titles=False 把圖上的標題拿掉；suptitle：加一個大標題。"""
        from . import panels as PN
        asked = path is None                        # 使用者自己選位置存的才問要不要存結果檔（AI、程式存圖不問）
        if path is None:
            name = self._default_name()
            if keep is not None and len(keep) == 1:
                name += f"_圖{int(list(keep)[0]) + 1}"
            path = filedialog.asksaveasfilename(
                title="存圖", initialdir=self._out_dir(), initialfile=name + ".png",
                defaultextension=".png", filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("PDF", "*.pdf"),
                                                    ("SVG", "*.svg"), ("HTML（可以互動：縮放、看數值）", "*.html")])
        if not path:
            return None
        self.hover._hide_all()
        want, used_note = self._ranges_for_save()
        before = self._view_lims()
        axes = self._label_axes(self.fig)
        try:
            if want:                                     # 暫時套上次存圖的範圍（存完放回畫面原本的範圍）
                for k, (xl, yl) in want.items():
                    axes[k].set_xlim(*xl)
                    axes[k].set_ylim(*yl)
            used = self._view_lims()
            with PN.Keep(self.fig, keep, titles=titles, suptitle=suptitle or None):
                how = self._export_figure(self.fig, path)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("存圖", f"存圖失敗：{e}")
            return None
        finally:
            if want:
                for k, (xl, yl) in before.items():
                    try:
                        axes[k].set_xlim(*xl)
                        axes[k].set_ylim(*yl)
                    except Exception:
                        pass
        self._remember_save_ranges(used)
        self._relayout_next()
        self.canvas.draw_idle()
        part = "" if keep is None else f"，存了第 {'、'.join(str(int(k) + 1) for k in sorted(keep))} 張"
        self._bump_today("saves")
        self.status(f"已存圖（{how}{part}）：{path}" + (f"　{used_note}" if used_note else ""), "ok")
        if asked:
            self.offer_result_file({"figure": path})
        return path

    def open_save_panels(self):
        """存圖前的小視窗：勾要存的子圖（預設 = 畫面上看得到的）、標題留不留、要不要加大標題。"""
        from . import panels as PN
        gs_all = PN.groups(self.fig)
        win = tk.Toplevel(self.root)
        win.title("存圖：選要存的圖")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            pass
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        acc = T.ACCENTS[self.category]
        tk.Label(dlg, text="這張圖有好幾張子圖：勾要存的（只勾一張 = 只存那張分析圖，放大成整張）。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 4))
        vars_ = []
        for k, g in enumerate(gs_all):
            v = tk.BooleanVar(value=bool(g["main"].get_visible()))
            ttk.Checkbutton(dlg, text=g["label"] + ("" if g["main"].get_visible() else "（目前摺疊）"),
                            variable=v).pack(anchor="w", padx=18, pady=1)
            vars_.append(v)
        opts = self._save_opts()
        tk.Frame(dlg, bg=T.BORDER, height=1).pack(fill="x", padx=12, pady=6)
        t_var = tk.BooleanVar(value=opts["titles"])
        ttk.Checkbutton(dlg, text="保留圖上的標題（每張圖的小標題、整張圖的大標題）", variable=t_var).pack(anchor="w", padx=12)
        sf = tk.Frame(dlg, bg=T.CARD)
        sf.pack(fill="x", padx=12, pady=(4, 0))
        tk.Label(sf, text="另外加大標題（空白 = 不加）", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        s_var = tk.StringVar(value=opts["suptitle"])
        ttk.Entry(sf, textvariable=s_var, width=34).pack(side="left", padx=6, fill="x", expand=True)

        def auto_title():
            a = self.current[self.category]
            ids = [it.run_id for it in self.last_items]
            tag = f"run {ids[0]}" if len(ids) == 1 else (f"run {min(ids)}–{max(ids)}" if ids else "")
            s_var.set(f"{a.title(self.probe)} · {tag}".strip(" ·"))
        ttk.Button(sf, text="用功能名稱 + run", style="Small.TButton", command=auto_title).pack(side="left")
        tk.Label(dlg, text=f"大小：{ST.export_label(ST.export_cfg(self.gui_settings))}（Ctrl+Shift+S 可以改）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(anchor="w", padx=12, pady=(6, 0))
        pv = tk.Frame(dlg, bg=T.SUBTLE, highlightthickness=1, highlightbackground=T.BORDER, height=T.px(310))
        pv.pack(fill="x", padx=12, pady=(6, 0))
        try:
            pv.pack_propagate(False)                       # 先留好預覽的位置（視窗大小一開始就對）
        except Exception:
            pass
        pv_lab = tk.Label(pv, text="預覽產生中…", bg=T.SUBTLE, fg=T.FAINT, font=T.font(8))
        pv_lab.pack(padx=4, pady=4)
        state = {"job": None, "img": None, "tmp": None}

        def _drop_preview(e=None):                       # 關掉視窗就刪預覽暫存
            if (e is None or e.widget is win) and state.get("tmp"):
                TMP.remove(os.path.dirname(state["tmp"]))
                state["tmp"] = None
        win.bind("<Destroy>", _drop_preview, add="+")

        def render_preview():
            """存出來的樣子（低解析度）：勾選、標題改了就重畫。"""
            state["job"] = None
            keep = [k for k, v in enumerate(vars_) if v.get()]
            if not keep:
                pv_lab.configure(text="至少勾一張圖", image="")
                return
            import tempfile
            if state["tmp"] is None:
                state["tmp"] = os.path.join(TMP.mkdtemp(prefix="lta_prev_"), "preview.png")
            ex = ST.export_cfg(self.gui_settings)
            w_in = ex["w_cm"] / 2.54 if ex["mode"] == "fixed" else float(self.fig.get_size_inches()[0])
            dpi = max(20, min(150, int(T.px(430) / max(w_in, 0.5))))
            want, _note = self._ranges_for_save()          # 預覽也用「上次存這張圖的範圍」（和真的存出來一樣）
            before = self._view_lims()
            axes_ = self._label_axes(self.fig)
            try:
                self.hover._hide_all()
                if want:
                    for k_, (xl, yl) in want.items():
                        axes_[k_].set_xlim(*xl)
                        axes_[k_].set_ylim(*yl)
                try:
                    with PN.Keep(self.fig, keep if len(keep) < len(gs_all) else None, titles=bool(t_var.get()),
                                 suptitle=s_var.get().strip() or None):
                        self._export_figure(self.fig, state["tmp"], dpi=dpi)
                finally:
                    if want:
                        for k_, (xl, yl) in before.items():
                            axes_[k_].set_xlim(*xl)
                            axes_[k_].set_ylim(*yl)
                self._relayout_next()
                self.canvas.draw_idle()
                img = tk.PhotoImage(file=state["tmp"])
                k = max(1, int(np.ceil(img.height() / T.px(300))))
                if k > 1:
                    img = img.subsample(k, k)
                state["img"] = img
                pv_lab.configure(image=img, text="")
                win._preview_ok = True
            except Exception as e:
                pv_lab.configure(text=f"（沒辦法預覽：{e}）", image="")
                win._preview_ok = False

        def schedule(*_a):
            if state["job"] is not None:
                try:
                    win.after_cancel(state["job"])
                except Exception:
                    pass
            try:
                state["job"] = win.after(350, render_preview)
            except Exception:
                render_preview()
        for v in vars_:
            v.trace_add("write", schedule)
        t_var.trace_add("write", schedule)
        s_var.trace_add("write", schedule)

        def go(path=None):
            keep = [k for k, v in enumerate(vars_) if v.get()]
            if not keep:
                self.status("至少勾一張圖", "warn")
                return None
            self.gui_settings["save_titles"] = bool(t_var.get())
            self.gui_settings["save_suptitle"] = s_var.get().strip()
            ST.save_settings(self.gui_settings)
            try:
                win.destroy()
            except tk.TclError:
                pass
            return self._save_with(keep if len(keep) < len(gs_all) else None, bool(t_var.get()), s_var.get().strip(),
                                   path=path)
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="⬇ 存圖…", style="Accent.TButton", command=go).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._go, win._vars, win._titles, win._sup = go, vars_, t_var, s_var
        win._preview = render_preview
        win._preview_ok = None
        self._save_dlg = win
        _sf.fit()
        try:
            win.after(80, render_preview)
        except Exception:
            pass
        return win

    # ------------------------------------------------------------------ 🤖 AI 連線（MCP）
    @property
    def _ai_perm(self):
        """AI 的權限；不是擁有者的電腦（沒有發佈私鑰）一律「只能看」。"""
        from ..ai import PERMS, is_owner
        p = self.gui_settings.get("ai_perm", "read")
        return p if p in PERMS and is_owner() else "read"

    def _ai_perm_label(self):
        from ..ai import PERM_LABELS
        return PERM_LABELS[self._ai_perm]

    def open_ai(self):
        from .ai_ui import AIPanel
        AIPanel(self)

    def start_ai(self):
        """開啟 AI 連線（使用者在 🤖 視窗按開啟、或上次開著時自動開）。"""
        if self._ai is not None:
            return True
        from ..ai.bridge import Bridge
        try:
            br = Bridge(self, self._ai_run_on_main, self._ai_perm,
                        on_event=lambda *a: self._queue.put(("ai_event", a)))
            br.start()
        except Exception as e:
            traceback.print_exc()
            self.status(f"沒辦法開啟 AI 連線：{e}", "error")
            return False
        self._ai = br
        self._ai_allow_session = False
        self.gui_settings["ai_enabled"] = True
        ST.save_settings(self.gui_settings)
        self.root.after(50, self._ai_pump)
        self._refresh_ai_lab()
        self.status(f"🤖 AI 連線已開啟（{self._ai_perm_label()}）：在 Claude 裡就可以叫它看軟體畫面", "ok")
        self._check_ai_network()
        return True

    def _check_ai_network(self):
        """AI 連線本身在本機（離線也開得起來），但 Claude 等 AI 服務要網路：沒網路就在狀態列說明，不是壞掉。"""
        if os.environ.get("LTA_SELFTEST") or self.offline_mode():
            return
        from ..core import netstate as NS

        def done(ok, err):
            if ok is False and self._ai is not None:
                self._set_offline("AI 連線")
        self._bg(NS.probe, done)

    def stop_ai(self):
        if self._ai is not None:
            self._ai.stop()
        self._ai = None
        self.gui_settings["ai_enabled"] = False
        ST.save_settings(self.gui_settings)
        self._refresh_ai_lab()
        self.status("🤖 AI 連線已中斷", "ok")

    def set_ai_perm(self, perm):
        from ..ai import PERMS, is_owner
        if perm not in PERMS or (perm != "read" and not is_owner()):
            return
        self.gui_settings["ai_perm"] = perm
        ST.save_settings(self.gui_settings)
        if self._ai is not None:
            self._ai.perm = perm
        self._ai_allow_session = False
        self._refresh_ai_lab()
        self.status(f"🤖 AI 權限：{self._ai_perm_label()}", "ok")

    def _refresh_ai_lab(self):
        lab = getattr(self, "ai_lab", None)
        if lab is None:
            return
        try:
            if self._ai is None:
                lab.configure(text="🤖 AI 連線：關", fg=T.FAINT, font=T.font(9))
            else:
                if getattr(self, "_offline", False):
                    lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）· 🌐 離線中", fg=T.WARNING,
                                  font=T.font(9, "bold"))
                else:
                    lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）", fg=T.SUCCESS, font=T.font(9, "bold"))
        except tk.TclError:
            pass
        win = getattr(self, "_ai_win", None)
        if win is not None:
            win.refresh()

    def _ai_run_on_main(self, fn, timeout=60):
        """（連線的執行緒呼叫）把 fn 交給畫面執行緒執行，等結果回來。"""
        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {"done": threading.Event()}
        self._ai_jobs.put((fn, box))
        if not box["done"].wait(timeout):
            from ..ai.tools import ToolError
            raise ToolError("軟體忙碌中（畫面沒有回應），請稍後再試")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _ai_pump(self, reschedule=True):
        if self._dead:
            return
        try:
            while True:
                fn, box = self._ai_jobs.get_nowait()
                try:
                    box["value"] = fn()
                except BaseException as e:            # 例外交回連線的執行緒，變成給 AI 的錯誤訊息
                    box["error"] = e
                finally:
                    box["done"].set()
        except queue.Empty:
            pass
        if self._ai is not None and reschedule:
            self.root.after(50, self._ai_pump)

    def _ai_confirm(self, name, args):
        from .ai_ui import confirm
        return confirm(self, name, args)

    def _ai_on_event(self, kind, name, args, result):
        from ..ai.tools import describe_call, TOOLS
        self._ai_log.append((time.time(), "拒絕" if kind == "denied" else ("修改" if TOOLS.get(name, {}).get("perm") == "write"
                                                                         else "讀取"), describe_call(name, args), result))
        del self._ai_log[:-200]
        if kind == "denied":
            self.status(f"🤖 AI 想要「{describe_call(name, args)}」：{result}", "warn")
        try:
            self.ai_lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）· {time.strftime('%H:%M')} {name}")
        except (tk.TclError, AttributeError):
            pass
        win = getattr(self, "_ai_win", None)
        if win is not None:
            win.refresh()

    # ------------------------------------------------------------------ 📝 分析筆記（每個資料庫一份；AI 的建議也寫在這）
    # ---------------------------------------------------------------- 清理暫存
    def clean_temp(self, quiet=False):
        """▾ 工具 →「清理暫存」：在背景刪掉暫存資料夾裡沒在用的 lta_* 殘留（超過 1 小時沒動過），顯示找到幾個、刪了幾個。"""
        self.status("🧹 清理暫存中…")

        def done(res, err):
            if err or not res:
                self.status(f"清理暫存沒有完成：{err}", "warn")
                return
            self._last_clean = res
            msg = TMP.describe(res)
            self.status("🧹 " + msg, "warn" if res["failed"] else "ok")
            if not quiet:
                messagebox.showinfo("清理暫存", msg + "\n\n只會動 lta_ 開頭、超過 1 小時沒動過的暫存資料夾"
                                    "（以前測試、預覽留下的）；正在用的、別的程式的都不會動。", parent=self.root)
        self._bg(lambda: TMP.clean("lta_", TMP.MANUAL_AGE_S), lambda res, err: (done(res, err), self._refresh_temp_count()))

    def _refresh_temp_count(self):
        """背景算「目前有幾個可以清」（工具選單的「清理暫存」旁邊顯示）。"""
        if getattr(self, "_counting_temp", False) or self._dead:
            return
        self._counting_temp = True

        def done(n, err):
            self._counting_temp = False
            if not err and n is not None:
                self._temp_count = n
        self._bg(lambda: len(TMP.find_old("lta_", TMP.MANUAL_AGE_S)), done)

    def open_cleanup(self, **kw):
        """▾ 工具 →「看大小再清」：列出暫存、超過 90 天的錯誤紀錄、舊備份各有幾個、多大，勾了再清。"""
        from .cleanup_dialog import open_dialog
        return open_dialog(self, **kw)

    # ---------------------------------------------------------------- Telegram 通知
    def _bg(self, work, done):
        """work() 在背景執行（網路），做完在主執行緒呼叫 done(結果, 錯誤)。"""
        box = {}

        def run():
            try:
                box["r"] = work()
            except Exception as e:                       # noqa: BLE001  網路錯誤交給 done 顯示
                box["e"] = e
            box["done"] = True
        threading.Thread(target=run, daemon=True).start()

        def poll():
            if self._dead:
                return
            if box.get("done"):
                done(box.get("r"), box.get("e"))
            else:
                self.root.after(100, poll)
        self.root.after(100, poll)

    def open_telegram(self):
        """▾ 工具 →「Telegram 通知」：貼 bot 的 token → 找你的帳號 → 傳測試訊息；選要通知什麼。"""
        from ..core import telegram as TG
        cfg = TG.load()
        win = tk.Toplevel(self.root)
        win.title("Telegram 通知")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            pass
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        wrap = T.px(470)

        def lab(text, fg=T.MUTED, size=9, pady=(0, 0)):
            w = tk.Label(dlg, text=text, bg=T.CARD, fg=fg, font=T.font(size), justify="left", wraplength=wrap)
            w.pack(anchor="w", padx=12, pady=pady)
            return w
        lab("用你自己的 bot 傳訊息給你自己：量完一個 run、批次分析做完時通知你。只會傳給你，Telegram 和 bot 都免費。",
            pady=(10, 6))
        lab("① 貼上 @BotFather 給你的 token（像「數字:一長串英數字」）", fg=T.TEXT, size=10)
        tf = tk.Frame(dlg, bg=T.CARD)
        tf.pack(fill="x", padx=12, pady=(2, 0))
        tok_var = tk.StringVar(value=cfg.get("token", ""))
        te = ttk.Entry(tf, textvariable=tok_var, width=40, show="•")
        te.pack(side="left", fill="x", expand=True)
        Tooltip(te, "token 等於 bot 的密碼：只存在這台電腦（Windows 會加密），不會上傳、不會顯示在任何地方")
        b_conn = ttk.Button(tf, text="連線", style="Small.TButton")
        b_conn.pack(side="left", padx=(6, 0))
        Tooltip(b_conn, "確認 token 對不對，顯示 bot 的名稱")
        st1 = lab(f"✓ 已連上 @{cfg['bot']}" if cfg.get("bot") and cfg.get("token") else
                  (cfg.get("token_problem") or "還沒連線"), fg=T.FAINT, size=8)
        lab("② 在 Telegram 打開你的 bot、按 Start（或傳任何一句話），再按「找我的帳號」", fg=T.TEXT, size=10,
            pady=(10, 0))
        ff = tk.Frame(dlg, bg=T.CARD)
        ff.pack(fill="x", padx=12, pady=(2, 0))
        b_find = ttk.Button(ff, text="找我的帳號", style="Small.TButton")
        b_find.pack(side="left")
        Tooltip(b_find, "從你對 bot 傳的訊息找到你（之後只傳給這個帳號）")
        st2 = tk.Label(ff, text=f"✓ 會傳給：{cfg.get('name') or cfg.get('chat_id')}" if cfg.get("chat_id") else "還沒找到",
                       bg=T.CARD, fg=T.FAINT, font=T.font(8))
        st2.pack(side="left", padx=8)
        lab("③ 要通知什麼", fg=T.TEXT, size=10, pady=(10, 0))
        runs_var = tk.BooleanVar(value=bool(cfg.get("notify_runs", True)))
        batch_var = tk.BooleanVar(value=bool(cfg.get("notify_batch", True)))
        cb1 = ttk.Checkbutton(dlg, text="量完一個 run（開著軟體、勾「量測中自動更新」時）", variable=runs_var)
        cb1.pack(anchor="w", padx=18)
        cb2 = ttk.Checkbutton(dlg, text="批次分析（全部設定檔）做完", variable=batch_var)
        cb2.pack(anchor="w", padx=18)
        photo_var = tk.BooleanVar(value=bool(cfg.get("notify_photo", True)))
        cb3 = ttk.Checkbutton(dlg, text="量完的 run 附上那一筆的縮圖（人在外面也看得到量得怎麼樣；沒網路時只排文字）",
                              variable=photo_var)
        cb3.pack(anchor="w", padx=18)
        lab("訊息裡會附上 yeep:// 連結：Telegram 不會讓它變成可以點的連結，點一下複製 → Win+R → 貼上 → Enter 就會開。",
            fg=T.FAINT, size=8, pady=(4, 0))
        st3 = lab("", fg=T.FAINT, size=8, pady=(6, 0))
        state = dict(cfg)

        def cur_token():
            t = tok_var.get()
            return t.strip() if isinstance(t, str) else ""

        def connect():
            tok = cur_token()
            if not TG.valid_token(tok):
                st1.config(text="✗ token 格式不對：從 @BotFather 的訊息完整複製「數字:一長串英數字」", fg=T.ERROR)
                return
            st1.config(text="連線中…", fg=T.FAINT)

            def done(me, err):
                if err:
                    st1.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                    return
                state.update(token=tok, bot=me.get("username", ""))
                st1.config(text=f"✓ 已連上 @{me.get('username')}（{me.get('first_name', '')}）", fg=T.SUCCESS)
            self._bg(lambda: TG.get_me(tok), done)

        def find():
            tok = cur_token() or state.get("token", "")
            if not TG.valid_token(tok):
                st2.config(text="先完成 ①", fg=T.ERROR)
                return
            st2.config(text="尋找中…", fg=T.FAINT)

            def done(who, err):
                if err:
                    st2.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                    return
                state.update(token=tok, chat_id=who["chat_id"], name=who["name"])
                st2.config(text=f"✓ 會傳給：{who['name'] or who['chat_id']}", fg=T.SUCCESS)
            self._bg(lambda: TG.find_chat(tok), done)

        def collect():
            out = dict(state)
            tok = cur_token()
            if tok:
                out["token"] = tok
            out.update(notify_runs=bool(runs_var.get()), notify_batch=bool(batch_var.get()),
                       notify_photo=bool(photo_var.get()))
            return out

        def save(close=True):
            c = collect()
            if not TG.ready(c):
                st3.config(text="✗ 還沒完成 ① ②（要有 token、找到你的帳號）", fg=T.ERROR)
                return False
            try:
                TG.save(c)
            except Exception as e:
                st3.config(text=f"✗ 沒有存成功：{TG.redact(e)}", fg=T.ERROR)
                return False
            self.status("已儲存 Telegram 通知設定（token 只存在這台電腦）", "ok")
            if close:
                win.destroy()
            return True

        def test():
            c = collect()
            if not TG.ready(c):
                st3.config(text="✗ 還沒完成 ① ②", fg=T.ERROR)
                return
            st3.config(text="傳送中…", fg=T.FAINT)
            from ..core import yeepurl
            link = yeepurl.build("lta", "open", db=self.db.path) if self.db else None
            text = TG.format_message("LowTempAnalysis 測試訊息", ["收到這則就設定好了 🎉"], link)

            def done(_r, err):
                if err:
                    st3.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                else:
                    st3.config(text="✓ 已傳出，看一下 Telegram", fg=T.SUCCESS)
                    save(close=False)
            self._bg(lambda: TG.send(text, c), done)

        def remove():
            if messagebox.askyesno("Telegram 通知", "移除這台電腦上的 Telegram 設定（含 token）？\n"
                                   "bot 本身不會被刪掉。", parent=win):
                TG.clear()
                self.status("已移除 Telegram 通知設定", "ok")
                win.destroy()
        b_conn.config(command=connect)
        b_find.config(command=find)
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        b_save = ttk.Button(bf, text="儲存", style="Accent.TButton", command=save)
        b_save.pack(side="right")
        b_test = ttk.Button(bf, text="傳測試訊息", style="Ghost.TButton", command=test)
        b_test.pack(side="right", padx=6)
        Tooltip(b_test, "傳一則測試訊息給你；成功會順便儲存")
        b_rm = ttk.Button(bf, text="移除設定", style="Ghost.TButton", command=remove)
        b_rm.pack(side="left")
        Tooltip(b_rm, "刪掉這台電腦上的 token 與設定")
        win._tg = dict(connect=connect, find=find, save=save, test=test, tok=tok_var, state=state, st1=st1, st2=st2,
                       st3=st3, runs=runs_var, batch=batch_var)
        _sf.fit()
        self._tg_dlg = win
        return win

    def _notify_finished_runs(self, runs, before):
        """量測中自動更新：上一輪還沒量完（或剛出現）、這一輪量完的 run → Telegram 通知（有設定才傳）。"""
        done_now = {r.run_id for r in runs if r.duration_s == r.duration_s}       # 有 completed_timestamp = 量完
        new_done = sorted(done_now - before) if before is not None else []
        self._tg_done = done_now
        if not new_done or self.db is None:
            return []
        from ..core import telegram as TG, yeepurl
        cfg = TG.load()
        if not TG.ready(cfg) or not cfg.get("notify_runs", True):
            return []
        infos = {r.run_id: r for r in runs}
        msgs = []
        db = self.db
        photo = bool(cfg.get("notify_photo", True))
        for rid in new_done[-5:]:                                   # 一次最多 5 則（重新開檔不會補傳舊的）
            r = infos[rid]
            lines = [f"{self.db.name} · run {rid}", r.exp_name, f"{r.n_points} 點" + (
                f"，{r.duration_s / 60:.1f} 分鐘" if r.duration_s == r.duration_s else "")]
            hs = self.run_health(r)
            if hs:
                lines.append("△ " + "；".join(hs[:2]))
            link = yeepurl.build("lta", "open", db=self.db.path, run=rid)
            msgs.append((rid, TG.format_message(f"✅ run {rid} 量完了", lines, link)))

        def send_all():                                             # v2.82.0：附上那一筆的縮圖（沒網路就只排文字）
            out = []
            for rid, m in msgs:
                png = None
                if photo:
                    try:
                        png = self._thumb_png_bytes(db.load(rid), infos[rid], size=(720, 440))
                    except Exception:
                        png = None
                out.append(TG.deliver_photo(png, m, cfg) if png else TG.deliver(m, cfg))
            return out
        def done(res, err):
            if err:
                self.status(f"Telegram 通知沒有傳出去：{TG.redact(err)}", "warn")
            elif res and "queued" in res and self.offline_mode():
                self.status(f"✈ 離線模式：Telegram 通知先存在本機（{TG.queued()} 則），按右下角「立刻同步」才傳", "ok")
                self._refresh_net()
            elif res and "queued" in res:
                self.status(f"沒有網路：Telegram 通知先排隊（{TG.queued()} 則），連上網路會自動補傳", "warn")
                self._set_offline("Telegram 通知", quiet=True)
        self._bg(send_all, done)
        return new_done

    # ---------------------------------------------------------------- 離線
    def _set_offline(self, what, retry_update=False, quiet=False):
        """沒有網路：狀態列說明「離線中，連上網路再自動檢查」（不是壞掉）；之後每分鐘看一次網路回來了沒。"""
        from ..core import netstate as NS
        was = getattr(self, "_offline", False)
        self._offline = True
        whats = getattr(self, "_offline_what", None)
        if whats is None:
            whats = self._offline_what = []
        if what and what not in whats:
            whats.append(what)
        self._offline_retry_update = getattr(self, "_offline_retry_update", False) or retry_update
        self._net_online = False
        if quiet:                                       # 呼叫的地方已經自己說明了
            self._offline_said = tuple(whats)
        elif not was or what not in getattr(self, "_offline_said", ()):
            self._offline_said = tuple(whats)
            self.status(f"🌐 {NS.OFFLINE_MSG}（{'、'.join(whats)}）", "warn")
        self._refresh_ai_lab()
        self._refresh_ai_panel()
        self._refresh_net()

    def _probe_network(self, force=False, say=False):
        """離線中：在背景試一下網路（很小的要求），回來了就自動補做剛剛沒做成的事。
        離線模式時不自動試（force=True 是你按的「檢查網路」）。"""
        if getattr(self, "_probing_net", False) or (self.offline_mode() and not force):
            return
        self._probing_net = True
        from ..core import netstate as NS

        def done(ok, err):
            self._probing_net = False
            self._net_online = bool(ok)
            if ok and getattr(self, "_offline", False) and not self.offline_mode():
                self._back_online()
            elif say:
                self.status("🌐 已連上網路" if ok else f"🌐 {NS.OFFLINE_MSG}", "ok" if ok else "warn")
            self._refresh_net()
        self._bg(NS.probe, done)

    def _back_online(self, check=True):
        """網路回來了：清掉離線狀態；剛才沒檢查成的更新再檢查一次、排隊的 Telegram 通知補傳。"""
        whats = list(getattr(self, "_offline_what", None) or [])
        retry = getattr(self, "_offline_retry_update", False)
        self._offline = False
        self._offline_what = []
        self._offline_said = ()
        self._offline_retry_update = False
        msg = "🌐 已連上網路"
        if check and retry:
            msg += "：重新檢查軟體更新…"
            self.check_update()
        elif whats:
            msg += f"（{'、'.join(whats)}恢復正常）"
        self._net_online = True
        self.status(msg, "ok")
        self._flush_telegram()
        self._refresh_ai_lab()
        self._refresh_ai_panel()
        self._refresh_net()

    # ---------------------------------------------------------------- 離線模式、網路狀態（狀態列常駐）
    def _net_start(self):
        self._refresh_net()
        if not os.environ.get("LTA_SELFTEST") and not self._dead:
            self._probe_network()

    def offline_mode(self):
        """離線模式（同一台電腦的 Yeep 軟體共用一個開關，存在 %LOCALAPPDATA%\\Yeep\\network.json）。"""
        from ..core import netstate as NS
        return NS.offline_mode()

    def set_offline_mode(self, on):
        """打開：不自動檢查更新、Telegram 先存本機，只有你按「收更新」「立即檢查更新」「立刻同步」時才連網。"""
        from ..core import netstate as NS
        NS.set_offline_mode(bool(on))
        if on:
            self.status("✈ 離線模式：" + NS.MODE_MSG.split("：", 1)[1] + "（狀態列右下角可以關掉）", "ok")
        else:
            self.status("🌐 離線模式已關：恢復自動檢查更新、Telegram 直接傳送", "ok")
            self._net_online = None
            self._probe_network(force=True)
        self._refresh_net()

    def sync_now(self, ids=None):
        """立刻同步：補傳排隊的 Telegram 通知（離線模式也會連網，因為是你按的；送完還是離線模式）。
        ids：只傳待同步清單裡選的那幾則。和 Magic Tool 的「⇪ 現在送出」同一個規則。"""
        from ..core import sharedqueue as SQ
        from ..core import telegram as TG
        n0 = TG.queued()
        self.status("🌐 立刻同步中…")

        def done(n, err):
            left = TG.queued()
            if err:
                self._sync_last = f"沒有完成：{TG.redact(err)}"
                self.status(f"同步{self._sync_last}", "warn")
            elif n:
                self._net_online = True
                self._sync_last = f"補傳 {n} 則" + (f"，還有 {left} 則沒傳出去" if left else "")
                self.status(f"🌐 已補傳 {n} 則 Telegram 通知" + (f"，還有 {left} 則沒傳出去（還是連不上）" if left else ""), "ok")
                self._net_flash(SQ.recovered_text(n))
            elif n0:
                self._net_online = False
                self._sync_last = "連不上網路，等一下再按一次"
                self.status(f"🌐 {left} 則 Telegram 通知還是傳不出去：連不上網路，等一下再按一次", "warn")
            else:
                self._sync_last = ""
                self.status("🌐 沒有排隊等同步的東西", "ok")
            self._refresh_net()
        self._bg(lambda: TG.flush(ids=ids), done)

    def _net_state(self):
        """None = 還沒檢查；True / False = 連得上 / 連不上（離線模式時是 None）。"""
        if self.offline_mode():
            return None
        return False if getattr(self, "_offline", False) else getattr(self, "_net_online", None)

    def _net_flash(self, text, ms=8000):
        """狀態列右下角短暫顯示（例如「已連線，補送 3 筆」），約 8 秒後回到常駐的「已連線 / 離線 / N 筆待同步」。"""
        import time as _time
        self._net_flash_until = (text, _time.time() + ms / 1000.0)
        self._refresh_net()
        try:
            self.root.after(ms + 50, self._refresh_net)
        except tk.TclError:
            pass

    def open_queue(self):
        """📋 待同步清單：排隊的 Telegram 通知一則一則看、全部送出 / 送出選的 / 刪掉；也看得到 Magic Tool 排隊的。"""
        from .queue_dialog import open_dialog
        return open_dialog(self)

    def _share_queue(self):
        """寫共用的待同步摘要（core/sharedqueue.py，Magic Tool 看得到；內容變了才寫）；排超過 7 天的提醒一次。"""
        from ..core import sharedqueue as SQ
        from ..core import telegram as TG
        try:
            items = TG.summary_items()
        except Exception:
            return
        sig = tuple((x["t"], x["label"]) for x in items)
        if sig != getattr(self, "_sq_sig", None):
            self._sq_sig = sig
            try:
                SQ.write("lta", items)
            except Exception:
                pass
        n = SQ.stale(items)
        self._stale_note = SQ.stale_text(n) if n else ""
        if n:
            try:
                due = SQ.remind_due("lta", items)
            except Exception:
                due = False
            if due:
                self.status(f"⏰ Telegram 通知{self._stale_note}：點狀態列右下角 →「📋 待同步清單」", "warn")

    def _net_queued(self):
        try:
            from ..core import telegram as TG
            return TG.queued()
        except Exception:
            return 0

    def _refresh_net(self):
        lab = getattr(self, "net_lab", None)
        if lab is None:
            return
        import time as _time
        from ..core import netstate as NS
        self._share_queue()
        mode = self.offline_mode()
        online = self._net_state()
        q = self._net_queued()
        icon = "✈" if mode else "🌐"
        fl = getattr(self, "_net_flash_until", None)
        try:
            if fl is not None and _time.time() < fl[1]:
                lab.configure(text=f"🌐 {fl[0]}", fg=T.SUCCESS)
            else:
                self._net_flash_until = None
                fg = T.WARNING if (mode or online is False or q) else (T.SUCCESS if online else T.FAINT)
                lab.configure(text=f"{icon} {NS.state_text(online, mode, q)}", fg=fg)
        except tk.TclError:
            pass
        d = getattr(self, "_queue_dlg", None)
        if d is not None and d.alive():
            d.fill()

    def _net_tip(self):
        from ..core import netstate as NS
        q = self._net_queued()
        if self.offline_mode():
            s = NS.MODE_MSG
        elif getattr(self, "_offline", False) or getattr(self, "_net_online", None) is False:
            s = "目前連不上網路（" + NS.OFFLINE_MSG + "）"
        elif getattr(self, "_net_online", None):
            s = "已連上網路"
        else:
            s = "還沒檢查過網路"
        from ..core import sharedqueue as SQ
        other = SQ.others_text(exclude="lta")
        stale = getattr(self, "_stale_note", "")
        return (s + (f"\n{q} 則 Telegram 通知排隊中（還沒傳出去）" if q else "") + (f"\n⏰ {stale}" if stale else "")
                + (f"\n同一台電腦：{other}" if other else "") + "\n點一下：待同步清單、離線模式開關、立刻同步")

    def net_menu(self, event=None):
        m = tk.Menu(self.root, tearoff=0)
        mode = self.offline_mode()
        m.add_command(label="📋 待同步清單…（一則一則看、送出、刪除）", command=self.open_queue)
        m.add_command(label=("✓ " if mode else "　") + "離線模式（只在收更新、你按的時候連網）",
                      command=lambda: self.set_offline_mode(not mode))
        q = self._net_queued()
        m.add_command(label="🌐 立刻同步" + (f"（{q} 則排隊中）" if q else "（沒有排隊的）"), command=self.sync_now)
        m.add_command(label="🌐 檢查網路", command=lambda: self._probe_network(force=True, say=True))
        try:
            x = event.x_root if event is not None else self.root.winfo_pointerx()
            y = event.y_root if event is not None else self.root.winfo_pointery()
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _refresh_ai_panel(self):
        win = getattr(self, "_ai_win", None)
        if win is not None:
            try:
                win.refresh()
            except Exception:
                pass

    def _flush_telegram(self):
        """每 5 分鐘：有排隊的 Telegram 通知就在背景補傳（沒網路就下次再試）。"""
        from ..core import telegram as TG
        if not TG.queued() or self.offline_mode():           # 離線模式：等你按「立刻同步」
            self._refresh_net()
            return

        def done(n, err):
            if n:
                from ..core import sharedqueue as SQ
                self._sync_last = f"自動補傳 {n} 則"
                self.status(f"網路回來了：補傳 {n} 則 Telegram 通知", "ok")
                self._net_flash(SQ.recovered_text(n))
            self._refresh_net()
        self._bg(TG.flush, done)

    def open_notes(self):
        from .notes_ui import NotesDialog
        NotesDialog(self)

    def _notes_md_path(self):
        if not self.db:
            return None
        stem = os.path.splitext(os.path.basename(self.db.path))[0]
        return os.path.join(self._out_dir(), f"分析筆記_{safe_name(stem)}.md")

    def _note_path(self, rel):
        return os.path.join(self._out_dir(), rel)

    def add_note(self, text, author="我", title="", attach_figure=False, source="", record=True):
        """新增一則筆記：記下目前的功能、選取的 run、資料處理；可以附上目前的圖。回傳筆記。"""
        if not self.db:
            raise ValueError("還沒有開啟資料庫")
        import uuid
        a = self.current[self.category]
        steps = PL.active_steps(self._pipeline, self.category)
        n = {"id": uuid.uuid4().hex[:12], "t": time.time(), "author": author, "source": source,
             "title": str(title or "").strip()[:120], "text": str(text).strip(),
             "analysis": a.name, "runs": [i.run_id for i in self._selected_infos()][:200],
             "pipeline": PL.describe(steps)}
        if attach_figure and self.result is not None:
            rel = os.path.join("notes", f"{time.strftime('%Y%m%d_%H%M%S')}_{n['id'][:6]}.png")
            path = self._note_path(rel)
            ensure_dir(os.path.dirname(path))
            self.hover._hide_all()
            from . import legendhide as LH, darkfig as DF
            with LH.clean_legends(self.fig), DF.light_export(self.fig):   # 筆記裡的圖也一樣：藏起來的不放、白底
                self.fig.savefig(path, dpi=110)
            self.canvas.draw_idle()
            n["image"] = rel.replace(os.sep, "/")
        self._notes.append(n)
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__note__", "", n["id"], "", json.dumps(n, ensure_ascii=False))])
        self._notes_changed()
        self.status(f"📝 已寫進筆記（{'🤖 AI' if author == 'AI' else '我'}）：{(n['title'] or n['text'])[:40]}", "ok")
        return n

    def delete_note(self, nid, record=True):
        n = next((x for x in self._notes if x.get("id") == nid), None)
        if n is None:
            return
        self._notes = [x for x in self._notes if x.get("id") != nid]
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__note__", "", nid, json.dumps(n, ensure_ascii=False), "")])
        self._notes_changed()

    def _apply_note_change(self, nid, old_js, new_js):
        """Ctrl+Z / Ctrl+Y：new_js 空 = 拿掉這則；有內容 = 放回去。"""
        self._notes = [x for x in self._notes if x.get("id") != nid]
        if new_js:
            try:
                self._notes.append(json.loads(new_js))
                self._notes.sort(key=lambda x: x.get("t", 0))
            except (ValueError, TypeError):
                pass
        self._notes_changed()

    def _notes_changed(self):
        self._save_per_run()
        self._write_notes_md()
        self._refresh_notes_ui()

    def _refresh_notes_ui(self):
        btn = getattr(self, "_notes_btn", None)
        if btn is not None:
            try:
                n = len(getattr(self, "_notes", []))
                self._set_icon_text("notes", f"📝 筆記（{n}）" if n else "📝 筆記", f"📝{n}" if n else "📝")
                self._icon_row.after_idle(self._icon_row.reflow)
            except tk.TclError:
                pass
        win = getattr(self, "_notes_win", None)
        if win is not None:
            win.refresh()

    def _write_notes_md(self):
        """筆記也寫成 Markdown 檔放在資料庫旁邊（01 Figure\\gui），換電腦、給別人看都帶得走。"""
        path = self._notes_md_path()
        if not path:
            return
        if not self._notes and not os.path.exists(path):
            return
        lines = [f"# 分析筆記：{self.db.name}", "", f"資料庫：`{self.db.path}`", ""]
        if not self._notes:
            lines.append("（目前沒有筆記）")
        for n in reversed(self._notes):
            who = "🤖 AI" + (f"（{n['source']}）" if n.get("source") else "") if n.get("author") == "AI" else "✎ 我"
            lines.append(f"## {time.strftime('%Y-%m-%d %H:%M', time.localtime(n.get('t', 0)))}　{who}"
                         + (f"　{n['title']}" if n.get("title") else ""))
            meta = [f"功能：{n['analysis']}" if n.get("analysis") else "",
                    ("run：" + ", ".join(map(str, n["runs"]))) if n.get("runs") else "",
                    f"資料處理：{n['pipeline']}" if n.get("pipeline") else ""]
            meta = [m for m in meta if m]
            if meta:
                lines.append("*" + "　·　".join(meta) + "*")
            lines += ["", n.get("text", ""), ""]
            if n.get("image"):
                lines += [f"![附圖]({n['image']})", ""]
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except OSError as e:
            self.status(f"沒辦法寫入筆記檔：{e}", "warn")

    # ------------------------------------------------------------------ 🧪 可疊的資料處理
    def open_pipeline(self):
        from .pipeline_ui import PipelineDialog
        PipelineDialog(self)

    # ---------------------------------------------------------------- 🎚 色階（直方圖 · 上下限 · gamma）
    # ---------------------------------------------------------------- 📌 釘選比較
    def pin_figure(self):
        from . import pins_ui, history_ui
        lst = history_ui.entries(self)
        if lst:
            lst[-1]["star"] = True                         # v2.77.0：釘選的那張在 🗂 歷史圖裡也 ⭐ 留著
        return pins_ui.pin(self)

    def open_history(self):
        """🗂 歷史圖（v2.77.0）：每次畫好的圖都記著，勾選幾筆疊在一起比較、↺ 回到那一步。"""
        from . import history_ui
        return history_ui.HistoryWindow(self)

    def open_pins(self):
        from . import pins_ui
        pins_ui.PinsWindow(self)

    def _refresh_pins_soon(self):
        """比較視窗開著時，「目前的圖」跟著更新（連續換 run 時只更新最後一張）。"""
        if getattr(self, "_pins_win", None) is None:
            return
        job = getattr(self, "_pins_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass

        def go():
            self._pins_job = None
            w = getattr(self, "_pins_win", None)
            if w is not None:
                try:
                    w.refresh()
                except tk.TclError:
                    self._pins_win = None
        self._pins_job = self.root.after(600, go)

    @staticmethod
    def _cuts_ui():
        from . import cuts_ui
        return cuts_ui

    def open_clim(self):
        from .clim_ui import ClimDialog, color_meshes
        if not color_meshes(self.fig):
            self.status("目前的圖沒有色圖：畫 2D 色圖類的功能後再調色階（也可以在色條上點兩下）", "warn")
        ClimDialog(self)

    def _clim_store(self):
        a = self.current.get(self.category)
        return a.store_key if a is not None else None

    def clim_override(self, k):
        lst = (self._view.get("clims") or {}).get(self._clim_store()) or []
        return lst[k] if 0 <= k < len(lst) and lst[k] else None

    def set_clim_override(self, k, val):
        """記住色階視窗的調整（依功能，存在這個資料庫）；None = 清掉，回到參數區的色階設定。"""
        key = self._clim_store()
        if key is None:
            return
        allc = self._view.setdefault("clims", {})
        lst = list(allc.get(key) or [])
        while len(lst) <= k:
            lst.append(None)
        lst[k] = [float(v) for v in val] if val else None
        if any(lst):
            allc[key] = lst
        else:
            allc.pop(key, None)
        self._schedule_view_save()

    def after_clim_reset(self):
        self._schedule_plot(delay=10)
        self.status("色階：回到參數區的設定", "ok")

    def _prefill_clim_params(self, a):
        """色階範圍不是「手動」時：把現在色圖的上下限填進「手動下限 / 上限」（灰字、不會重畫）；切到手動就從整張圖開始改。"""
        keys = {q.key for q in a.global_params}
        if not {"range", "vmin", "vmax"} <= keys:
            return
        vars_ = self.param_vars.get(a.store_key, {})
        rv, lo_v, hi_v = vars_.get("range"), vars_.get("vmin"), vars_.get("vmax")
        if rv is None or lo_v is None or hi_v is None:
            return
        try:
            if str(rv.get()).startswith("手動"):
                return
            from .clim_ui import color_meshes
            ms = color_meshes(self.fig)
            if not ms:
                return
            lo, hi = ms[0].get_clim()
            if not (np.isfinite(lo) and np.isfinite(hi)):
                return
        except Exception:
            return
        old = self._loading_params
        self._loading_params = True                      # 只是顯示：不記進 Ctrl+Z、不重畫、不存
        try:
            lo_v.set(f"{lo:.4g}")
            hi_v.set(f"{hi:.4g}")
        except tk.TclError:
            pass
        finally:
            self._loading_params = old

    def _apply_clims(self, fig=None):
        """重畫後套用色階視窗記住的上下限與 gamma。"""
        lst = (self._view.get("clims") or {}).get(self._clim_store()) or []
        if not any(lst):
            return
        from .clim_ui import apply_norm, color_meshes
        for m, v in zip(color_meshes(fig or self.fig), lst):
            if v:
                try:
                    apply_norm(m, *v)
                except Exception:
                    pass

    def _refresh_clim_dlg(self):
        dlg = getattr(self, "_clim_dlg", None)
        if dlg is not None and dlg.win is not None:
            try:
                dlg.refresh()
            except tk.TclError:
                self._clim_dlg = None

    def submean_on(self):
        """資料處理的「減平均」現在有沒有在做（總開關、套用範圍、那一步都要開）。"""
        return any(st["key"] == "submean" for st in PL.active_steps(getattr(self, "_pipeline", None), self.category))

    # ---------------------------------------------------------------- ⌫ 跳點（v2.72.0，core/spikes.py）
    def _spike_mark(self, run_id):
        """清單的「✂ N」：這一筆移除了幾個點。"""
        from ..core import spikes as SP
        n = SP.count(run_id)
        return f" ✂{n}" if n else ""

    def _eraser_key(self, event):
        """Enter / Esc：⌫ 橡皮擦有選好的點時套用 / 取消（焦點在輸入框裡不搶；圖本身有焦點時 matplotlib 那邊處理）。"""
        tool = getattr(self, "_eraser_tool", None)
        if tool is None or not tool.pending:
            return None
        w = event.widget
        try:
            if w is self.canvas.get_tk_widget():
                return None
            if w.winfo_class() in ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox", "Treeview"):
                return None
        except Exception:
            pass
        if event.keysym == "Escape":
            tool.cancel()
        else:
            tool.apply()
        return "break"

    def toggle_eraser(self, on=None):
        """⌫ 橡皮擦開關：開著時左鍵點圖 / 拖曳 = 選點（紅圈），按 Enter 拿掉（或放回），Esc 取消。"""
        self._eraser_on = (not self._eraser_on) if on is None else bool(on)
        tool = getattr(self, "_eraser_tool", None)
        applied = None
        if not self._eraser_on and tool is not None and tool.pending:
            applied = tool.apply()                       # 使用者 17:02：再按一次「⌫ 橡皮擦」= 套用選好的點、再關掉
        self._sync_spike_marks()
        self._set_icon_text("erase", "⌫ 橡皮擦 ✓" if self._eraser_on else "⌫ 橡皮擦", "⌫✓" if self._eraser_on else "⌫")
        try:
            self.canvas.get_tk_widget().configure(cursor="X_cursor" if self._eraser_on else "")
        except Exception:
            pass
        if self._eraser_on:
            msg = ("⌫ 橡皮擦：開。在圖上點一下或拖曳框選 = 選點（紅圈），按 Enter 或再按一次「⌫ 橡皮擦」拿掉（紅 ×），Esc 取消；"
                   "選紅 × 再套用 = 放回")
            if self.category != "1D":
                msg = "⌫ 橡皮擦只在 1D 的圖用得到（換到 1D：曲線、微分、dV/dI 對 V、lock-in 三張）"
        else:
            msg = "⌫ 橡皮擦：關" + (f"（選的 {applied[1]} 點已經{applied[0]}；Ctrl+Z 復原）" if applied and applied[0] else "")
        self.status(msg, "ok" if (self._eraser_on or applied) else "info")
        return self._eraser_on

    def _sync_spike_marks(self):
        """紅 ×（移除的點）只在橡皮擦開著時看得到（v2.74.0，使用者 18:05「套用後可以隱藏嗎」）：重畫之後、開關橡皮擦時都對一次。"""
        from ..analysis1d import _common as C1
        C1.SHOW_SPIKE_MARKS["on"] = bool(self._eraser_on)
        n = 0
        try:
            for ax in self.fig.axes:
                for ln in ax.get_lines():
                    if getattr(ln, "lta_spike_mark", False) and ln.get_visible() != bool(self._eraser_on):
                        ln.set_visible(bool(self._eraser_on))
                        n += 1
            if n:
                self.canvas.draw_idle()
        except Exception:
            pass
        return n

    def _spikes_json(self):
        from ..core import spikes as SP
        return json.dumps(SP.to_store(), sort_keys=True)

    def set_spikes_store(self, store, record=True, msg=None, replot=True):
        """整份換掉（讀回、Ctrl+Z 用）。store = spikes.to_store() 的格式。"""
        from ..core import spikes as SP
        old = self._spikes_json()
        SP.SPIKES.clear()
        SP.SPIKES.update(SP.from_store(store))
        self._after_spikes(old, record, msg, replot)

    def toggle_spikes(self, groups, on=None, msg_prefix=""):
        """groups = {(run_id, 通道): [第幾點…]}。on=None：全部都已經移除 → 放回，不然 → 全部移除。可以 Ctrl+Z。
        回傳 (做了什麼, 幾點)。"""
        from ..core import spikes as SP
        groups = {(int(r), str(ch)): [int(i) for i in idx] for (r, ch), idx in (groups or {}).items() if idx}
        if not groups:
            return None, 0
        if on is None:
            on = not all(set(idx) <= SP.removed(r, ch) for (r, ch), idx in groups.items())
        old = self._spikes_json()
        n = 0
        for (r, ch), idx in groups.items():
            SP.toggle(r, ch, idx, on=on)
            n += len(idx)
        what = "移除" if on else "放回"
        if len(groups) == 1 and n == 1:
            (r, ch), idx = next(iter(groups.items()))
            where = self._spike_where(r, ch, idx[0])
            msg = f"{msg_prefix}{what} run {r} 的 1 個點（{ch} 第 {idx[0]} 點{where}）"
        else:
            msg = f"{msg_prefix}{what} {n} 個點（{len({r for r, _c in groups})} 筆）"
        self._after_spikes(old, True, msg + "（原始資料不動；" + ("選紅 × 再按 Enter 放回；" if on else "") + "Ctrl+Z 復原）")
        return what, n

    def _spike_where(self, rid, ch, i):
        try:
            ds = self._get_ds(rid)
            tbl = (getattr(ds, "tables", None) or {}).get(ch) or ds.data
            x = float(tbl[ds.setpoints[0]][i])
            from ..core.measurement import si_scale
            sx, u = si_scale([x], (ds.units or {}).get(ds.setpoints[0], ""))
            return f"，{ds.setpoints[0]} = {x / sx:.4g} {u}"
        except Exception:
            return ""

    def _after_spikes(self, old, record, msg=None, replot=True):
        new = self._spikes_json()
        if old == new:
            return
        self._save_per_run()
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__spikes__", "", "", old, new)])
        try:
            self._fill_tree()
        except Exception:
            pass
        if msg:
            self.status(msg, "ok")
        if replot and self.tree.selection():
            self._schedule_plot(30)

    def clear_spikes(self, run_ids):
        """放回這幾筆移除的所有點。"""
        from ..core import spikes as SP
        store = SP.to_store()
        n = sum(SP.count(r) for r in run_ids)
        for r in run_ids:
            store.pop(str(int(r)), None)
        self.set_spikes_store(store, msg=f"放回 {len(run_ids)} 筆移除的 {n} 個點（Ctrl+Z 復原）")
        return n

    def open_spike_finder(self):
        """⌫ 自動找跳點：選的每一筆一起跑，紅 × 預覽、表格寫每筆幾個點，按「套用」才拿掉；◀ ▶ 逐筆看。"""
        from .spikes_ui import SpikeFinder
        return SpikeFinder(self)

    def export_spikes(self, path=None):
        """⇩ 匯出移除的跳點（照 GUID，換電腦、別的資料庫複本也讀得回來）。"""
        from ..core import spikes as SP
        if not self.db:
            return None
        if path is None:
            from tkinter import filedialog
            path = filedialog.asksaveasfilename(parent=self.root, title="匯出移除的跳點", defaultextension=".json",
                                                initialfile=f"{os.path.splitext(self.db.name)[0]}_spikes.json",
                                                filetypes=[("跳點", "*.json")])
            if not path:
                return None
        infos = {}
        dss = {}
        for rid in SP.SPIKES:
            try:
                infos[rid] = self.db.info(rid)
                dss[rid] = self._get_ds(rid)
            except Exception:
                pass
        with open(path, "w", encoding="utf-8") as f:
            json.dump(SP.export_json(infos, dss), f, ensure_ascii=False, indent=1)
        self.status(f"移除的跳點匯出到 {path}（{sum(SP.count(r) for r in SP.SPIKES)} 點）", "ok")
        return path

    def import_spikes(self, path=None):
        """⇧ 讀回移除的跳點：照 GUID 對到這個資料庫的 run（加進目前的，不會蓋掉）。"""
        from ..core import spikes as SP
        if not self.db:
            return None
        if path is None:
            from tkinter import filedialog
            path = filedialog.askopenfilename(parent=self.root, title="讀回移除的跳點", filetypes=[("跳點", "*.json")])
            if not path:
                return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            g2r = {str(getattr(r, "guid", "") or ""): r.run_id for r in self.all_runs if getattr(r, "guid", "")}
            got, ok, skip = SP.import_json(data, g2r)
        except (OSError, ValueError) as e:
            self.status(f"讀不了：{e}", "warn")
            return None
        store = SP.to_store()
        for rid, chans in got.items():
            cur = store.setdefault(str(rid), {})
            for ch, idx in chans.items():
                cur[ch] = sorted(set(cur.get(ch, [])) | set(idx))
        self.set_spikes_store(store, msg=f"讀回跳點：對上 {ok} 筆" + (f"、{skip} 筆這個資料庫沒有（略過）" if skip else "")
                              + "（Ctrl+Z 復原）")
        return ok, skip

    def _eraser_menu(self, x, y):
        from ..core import spikes as SP
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=("✓ " if self._eraser_on else "") + "⌫ 橡皮擦（點一下 / 框選拿掉原始點）", command=self.toggle_eraser)
        m.add_command(label="⌫ 自動找跳點（選的每一筆）…", command=self.open_spike_finder)
        ids = [int(i) for i in self.tree.selection()]
        n = sum(SP.count(r) for r in ids)
        m.add_command(label=f"↺ 放回選的這幾筆移除的 {n} 個點", command=lambda: self.clear_spikes(ids),
                      state="normal" if n else "disabled")
        m.add_separator()
        m.add_command(label="⇩ 匯出移除的跳點…", command=self.export_spikes, state="normal" if SP.SPIKES else "disabled")
        m.add_command(label="⇧ 讀回移除的跳點…", command=self.import_spikes, state="normal" if self.db else "disabled")
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    # ---------------------------------------------------------------- 🌡 同一組的所有溫度（v2.72.0）
    def same_group_runs(self, run_id, t_lo=None, t_hi=None):
        """名稱除了溫度（T_1.2K、T=300mK…）以外都一樣、量測方式也一樣的 run；可以只要某個溫度範圍（K）。照溫度排好。"""
        from ..core.measurement import temp_group_key
        try:
            r0 = self.db.info(int(run_id))
        except Exception:
            return []
        key = temp_group_key(r0.exp_name)
        out = []
        for r in self.all_runs:
            if temp_group_key(r.exp_name) != key or bool(r.is_2d) != bool(r0.is_2d) or r.mode != r0.mode:
                continue
            T = r.T_K
            if (t_lo is not None or t_hi is not None) and T is None:
                continue
            if t_lo is not None and T < t_lo:
                continue
            if t_hi is not None and T > t_hi:
                continue
            out.append(r)
        return sorted(out, key=lambda r: (r.T_K if r.T_K is not None else float("inf"), r.run_id))

    def select_same_group(self, run_id, t_lo=None, t_hi=None):
        runs = self.same_group_runs(run_id, t_lo, t_hi)
        if not runs:
            self.status("同一組裡沒有這個溫度範圍的 run", "warn")
            return []
        ids = [str(r.run_id) for r in runs]
        shown = [i for i in ids if self.tree.exists(i)]
        hidden = len(ids) - len(shown)
        if shown:
            self.tree.selection_set(shown)
            self.tree.see(shown[0])
        Ts = [r.T_K for r in runs if r.T_K is not None]
        rng = f"{min(Ts):g}–{max(Ts):g} K" if Ts else ""
        self.status(f"選了同一組的 {len(shown)} 筆（{rng}）" + (f"；{hidden} 筆被篩選藏起來了" if hidden else ""), "ok")
        return shown

    def ask_same_group_range(self, run_id):
        """🌡 同一組、只選某個溫度範圍：問最低、最高溫度（K）。"""
        from tkinter import simpledialog
        runs = self.same_group_runs(run_id)
        Ts = [r.T_K for r in runs if r.T_K is not None]
        if not Ts:
            self.status("這一組的 run 都沒有溫度", "warn")
            return None
        v = simpledialog.askstring("同一組、只選某個溫度範圍",
                                   f"同一組 {len(runs)} 筆，溫度 {min(Ts):g} ~ {max(Ts):g} K。\n"
                                   "要選的範圍（K），例如「0.03-0.5」「0.1~1」「<0.5」「>1」：", parent=self.root,
                                   initialvalue=f"{min(Ts):g}-{max(Ts):g}")
        if not v:
            return None
        from ..core.measurement import parse_t_range
        lo, hi = parse_t_range(v)
        if lo is None and hi is None:
            self.status(f"看不懂「{v}」：寫成 0.03-0.5、<0.5 或 >1", "warn")
            return None
        return self.select_same_group(run_id, lo, hi)

    def toggle_submean(self):
        """🎚 色階旁邊的「Δ 減平均」：開 → 資料處理加（或打開）「減平均」；關 → 那一步關掉（其他步驟不動）。可以 Ctrl+Z。"""
        pipe = PL.normalize(getattr(self, "_pipeline", None))
        steps = [st for st in pipe["steps"] if st["key"] == "submean"]
        if self.submean_on():
            for st in steps:
                st["on"] = False
            msg = "減平均：關（資料處理裡那一步關掉，Ctrl+Z 復原）"
        else:
            if steps:
                steps[0]["on"] = True
            else:
                pipe["steps"].append(PL.new_step("submean"))
            pipe["on"] = True
            if (pipe["scope"] == "只有 1D" and self.category != "1D") or (pipe["scope"] == "只有 2D" and self.category != "2D"):
                pipe["scope"] = PL.SCOPES[0]
            how = next((st.get("how") for st in pipe["steps"] if st["key"] == "submean" and st["on"]), PL.SUBMEAN[0])
            msg = f"減平均：開（{how}；要改成每欄減、中位數，打開「🧪 資料處理」；Ctrl+Z 復原）"
        self.set_pipeline(pipe)
        self._update_proc_chip()
        self.status(msg, "ok")

    def add_pipeline_step(self, key, open_dialog=True):
        """v2.68.0：在資料處理加一步（已經有就打開那一步），總開關打開、打開「🧪 資料處理」。背景相減、線性化從左邊的卡片
        改成步驟後，Ctrl+K「背景相減」「線性化」走這裡。可以 Ctrl+Z。線性化後面沒有「微分」就順便加一個。"""
        pipe = PL.normalize(getattr(self, "_pipeline", None))
        have = [st for st in pipe["steps"] if st["key"] == key]
        if have:
            have[0]["on"] = True
        else:
            pipe["steps"].append(PL.new_step(key))
            if key == "linearize" and not any(st["key"] == "deriv" for st in pipe["steps"]):
                pipe["steps"].append(PL.new_step("deriv"))
        pipe["on"] = True
        if (pipe["scope"] == "只有 1D" and self.category != "1D") or (pipe["scope"] == "只有 2D" and self.category != "2D"):
            pipe["scope"] = PL.SCOPES[0]
        self.set_pipeline(pipe)
        if open_dialog:
            self.open_pipeline()
        self.status(f"資料處理：{PL.STEPS[key][0]} 開著（在「🧪 資料處理」調參數；「↗ 詳細」看完整的功能；Ctrl+Z 復原）", "ok")
        return pipe

    def set_pipeline(self, pipe, record=True):
        """換資料處理的設定：存到這個資料庫、放進 Ctrl+Z 紀錄、重畫。"""
        new = PL.normalize(pipe)
        old = PL.normalize(getattr(self, "_pipeline", None))
        if new == old:
            return
        self._pipeline = new
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__pipe__", "", "", json.dumps(old, ensure_ascii=False),
                                 json.dumps(new, ensure_ascii=False))])
        self._save_per_run()
        self._update_proc_chip()
        dlg = getattr(self, "_pipe_dlg", None)
        if dlg is not None:
            dlg.refresh()
        steps = PL.active_steps(new, self.category)
        self.status(("🧪 資料處理：" + PL.describe(steps)) if steps else "資料處理：不處理（原始資料）", "ok")
        self._schedule_plot(delay=30)

    def _update_proc_chip(self):
        chip = getattr(self, "proc_chip", None)
        if chip is None:
            return
        steps = PL.active_steps(getattr(self, "_pipeline", None), self.category)
        acc = T.ACCENTS.get(self.category, T.ACCENTS["1D"])
        try:
            if steps:
                text = "🧪 " + PL.describe(steps)
                chip.set(text if len(text) <= 34 else text[:32] + "…", fg=acc["text"], bg=acc["soft"])
                if not chip.winfo_ismapped():
                    tt = getattr(self, "_plot_tt", None)
                    if tt is not None:
                        chip.pack(side="right", padx=(6, 0), before=tt)
                    else:
                        chip.pack(side="right", padx=(6, 0))
            else:
                chip.pack_forget()
            btn = getattr(self, "_pipe_btn", None)
            if btn is not None:
                self._set_icon_text("pipe", "🧪 資料處理 •" if steps else "🧪 資料處理", "🧪•" if steps else "🧪")
            if getattr(self, "_submean_btn", None) is not None:
                on = self.submean_on()
                self._set_icon_text("submean", "Δ 減平均 ✓" if on else "Δ 減平均", "Δ✓" if on else "Δ")
                self._icon_row.after_idle(self._icon_row.reflow)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ Ctrl+C 複製圖
    def _ctrl_c(self, event, vector=False):
        w = getattr(event, "widget", None)
        kinds = tuple(k for k in (getattr(tk, n, None) for n in ("Entry", "Text", "Spinbox", "Listbox"))
                      if isinstance(k, type)) + tuple(k for k in (getattr(ttk, n, None) for n in
                                                                   ("Entry", "Combobox", "Spinbox")) if isinstance(k, type))
        if isinstance(w, kinds):
            return None                                    # 在輸入框裡 → 照常複製文字
        self.copy_figure(vector=vector)
        return "break"

    def copy_figure(self, vector=False, panel=None):
        """把目前的圖放到剪貼簿：PNG（依「存圖大小」與 dpi）；vector=True 時另外放向量圖（SVG / Mac 是 PDF）。
        panel：只複製第幾張子圖（和「⬇ 存圖」選幾張一樣，暫時只留那張、排滿，複製完原樣還原）；None = 整張圖。"""
        if self.result is None:
            self.status("目前沒有圖可以複製（先畫圖）", "warn")
            return False
        import sys
        from . import clipboard
        from . import panels as PN
        tmp = TMP.mkdtemp(prefix="lta_clip_")
        png = os.path.join(tmp, "figure.png")
        extra = {}
        self.hover._hide_all()
        gs_all = PN.groups(self.fig)
        keep = [panel] if (panel is not None and len(gs_all) >= 2 and 0 <= panel < len(gs_all)) else None
        what = f"「{gs_all[panel]['label']}」這張圖" if keep else "整張圖"
        try:
            with PN.Keep(self.fig, keep):
                how = self._export_figure(self.fig, png)
                if vector:
                    ext = "pdf" if sys.platform == "darwin" else "svg"
                    vec = os.path.join(tmp, f"figure.{ext}")
                    self._export_figure(self.fig, vec)
                    extra[ext] = vec
            ok, msg = clipboard.copy_image(png, **extra)
        except Exception as e:
            traceback.print_exc()
            ok, msg, how = False, f"複製失敗：{e}", ""
        if keep:
            self._relayout_next()
        self.canvas.draw_idle()
        if ok:
            kind = "向量圖＋PNG" if vector else "PNG"
            self.status(f"{msg}：{what}（{kind}，{how}）→ 到 PowerPoint / Word 按 Ctrl+V 貼上", "ok")
        else:
            self.status(msg, "error")
        self.root.after(60000, lambda: TMP.remove(tmp))   # 貼上的程式讀完就刪（沒刪到的軟體關掉時刪）
        return ok

    # ------------------------------------------------------------------ 每張子圖右上角的 ⧉ 複製
    def _axcopy_btn(self):
        """子圖右上角的小工具：「⧉ 複製」＋「ⓘ」（這張圖的 run 資訊、量測時的儀器設定）。回傳外框。"""
        f = getattr(self, "_axcopy_b", None)
        if f is not None:
            return f
        acc = T.ACCENTS[self.category]
        f = tk.Frame(self.canvas.get_tk_widget(), bg=T.CARD, bd=0, highlightthickness=0)
        b = tk.Label(f, text="⧉ 複製", cursor="hand2", bg=T.CARD, fg=acc["text"],
                     font=T.font(8, "bold"), padx=T.px(4), pady=0, bd=1, relief="solid", highlightthickness=0)
        b.pack(side="left")
        b.bind("<Button-1>", lambda e: self._axcopy_click(vector=False))
        b.bind("<Shift-Button-1>", lambda e: (self._axcopy_click(vector=True), "break")[1])
        Tooltip(b, "把這張圖複製到剪貼簿（PNG），到 PowerPoint / Word 按 Ctrl+V 貼上；Shift + 點：向量圖（放大不會糊）。"
                   "有好幾張子圖時只複製這一張；整張圖用上面的「⧉ 複製圖」或 Ctrl+C")
        i = tk.Label(f, text="ⓘ", cursor="hand2", bg=T.CARD, fg=acc["text"], font=T.font(8, "bold"),
                     padx=T.px(4), pady=0, bd=1, relief="solid", highlightthickness=0)
        i.pack(side="left", padx=(T.px(3), 0))
        i.bind("<Button-1>", lambda e: self._axinfo_menu(i))
        Tooltip(i, "這張圖的資料：複製資訊（資料庫、run、GUID、實驗描述、量測時間、點數）、看量測時的儀器設定")
        for w in (f, b, i):
            w.bind("<Enter>", lambda e: self._axcopy_cancel_hide(), add="+")
            w.bind("<Leave>", lambda e: self._axcopy_hide_later(700), add="+")
        self._axcopy_b, self._axcopy_lab, self._axinfo_lab = f, b, i
        return f

    def _plotted_ids(self):
        out = []
        for it in getattr(self, "last_items", None) or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None and int(rid) not in out:
                out.append(int(rid))
        return out

    def _axinfo_menu(self, w):
        ids = self._plotted_ids()
        n = len(ids)
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="⧉ 複製這張圖", command=lambda: self._axcopy_click(vector=False))
        m.add_command(label="📋 複製資訊（資料庫、run、GUID、實驗描述…）" + ("" if n <= 1 else f"：{n} 筆"),
                      command=lambda: self.copy_run_info(ids), state="normal" if ids else "disabled")
        m.add_separator()
        m.add_command(label=("ⓘ 比較這兩筆的儀器設定…" if n == 2 else "ⓘ 量測時的儀器設定…") +
                      (f"（第一筆 run {ids[0]}）" if n > 2 else ""),
                      command=lambda: self.show_snapshot(ids[:2] if n == 2 else ids[:1]),
                      state="normal" if ids else "disabled")
        self._axcopy_cancel_hide()
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ 複製資訊（像 plottr 的 Copy Meta）
    def run_info_text(self, ids):
        """選的 run 的資訊文字：資料庫、run、GUID、實驗描述、量測種類、時間、點數、掃描軸與範圍、檔案、開啟連結。"""
        from ..core import yeepurl
        blocks = []
        for rid in ids or []:
            try:
                info = self.db.info(int(rid))
            except Exception:
                continue
            dur = info.duration_s
            dur_t = (f"{dur / 60:.1f} 分" if dur >= 120 else f"{dur:g} 秒") if dur == dur else "—"
            ax = []
            for n_ in info.setpoints:
                u = info.units.get(n_, "")
                rng = (info.ranges or {}).get(n_)
                if rng:
                    ps, pu = M.si_scale(np.array(rng[:2], float), u)
                    ax.append(f"{n_}（{rng[0] / ps:.4g} → {rng[1] / ps:.4g} {pu}）")
                else:
                    ax.append(f"{n_} ({u})" if u else n_)
            meas = "、".join(f"{n_} ({info.units.get(n_, '')})" for n_ in info.measured) or "—"
            lines = [f"資料庫：{self.db.name}",
                     f"run {info.run_id}　GUID：{info.guid or '—'}",
                     f"實驗描述：{self.desc_shown(info) or '—'}"
                     + (f"（原本寫：{info.exp_name}）" if str(info.run_id) in self._desc_fixes() else "")]
            fax = self.run_field_axis(info)
            if fax:
                lines.append(f"磁場方向：{fax} 方向的磁鐵 = {M.field_symbol(fax, self.holder_for(info.run_id))}"
                             f"（樣品在{self.holder_for(info.run_id)}）")
                if self.run_dir_warning(info):
                    lines.append("⚠ " + self.run_dir_warning(info))
            if info.kind and info.kind != info.exp_name:
                lines.append(f"量測種類：{info.kind}")
            lines += [f"量測時間：{info.start or '—'}（{dur_t}）　點數：{info.n_points}",
                      f"掃描軸：{' × '.join(ax) or '—'}　→　量測值：{meas}"]
            if info.T_K is not None:
                lines.append(f"溫度：{fmt_T(info.T_K)}")
            lines.append(f"檔案：{self.db.path}")
            try:
                lines.append("開啟：" + yeepurl.build("lta", "open", db=self.db.path, run=info.run_id,
                                                    guid=info.guid or None))
            except Exception:
                pass
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def copy_run_info(self, ids):
        """把選的 run 的資訊複製成文字（貼到筆記、報告）。"""
        text = self.run_info_text(ids)
        if not text:
            self.status("沒有選 run", "warn")
            return ""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            pass
        n = text.count("資料庫：")
        self.status(f"已複製 {n} 筆的資訊（資料庫、run、GUID、實驗描述、量測時間、點數…）→ 可以貼到筆記或報告", "ok")
        return text

    def copy_run_figure(self, ids):
        """run 清單右鍵「複製這筆的圖」：已經畫好的就直接複製，還沒畫的先畫（目前的分析功能）再複製。"""
        ids = [int(r) for r in ids or []]
        if not ids:
            return False
        if self.result is not None and sorted(self._plotted_ids()) == sorted(ids):
            return self.copy_figure()
        cur = sorted(int(i) for i in self.tree.selection())
        if cur != sorted(ids):
            self.tree.selection_set([str(r) for r in ids])
        self._copy_after_plot = True
        self.status("畫好就複製…", "info")
        self.plot()
        return None

    def show_snapshot(self, ids):
        """ⓘ 量測時的儀器設定（一筆：看；兩筆：比較）。"""
        ids = [int(r) for r in ids or []][:2]
        if not ids or self.db is None:
            self.status("先選一筆 run", "warn")
            return None
        from .snapshot_ui import SnapshotWindow
        return SnapshotWindow(self, ids)

    def _axcopy_panel_of(self, ax):
        """滑鼠所在的軸屬於第幾張子圖（色條、右軸算在它的主圖）；不屬於任何一張 → None。"""
        from . import panels as PN
        for k, g in enumerate(PN.groups(self.fig)):
            if ax is g["main"] or ax in g["axes"]:
                return k, g
        return None

    def _axcopy_motion(self, event):
        """滑鼠移到某張子圖上：右上角出現「⧉ 複製」。拖曳、框選放大時不出現。"""
        if getattr(event, "button", None) or str(getattr(self.toolbar, "mode", "")) or self._drag is not None:
            return
        ax = event.inaxes
        if ax is None:
            self._axcopy_hide_later(500)
            return
        if ax is getattr(self, "_axcopy_ax", None) and getattr(self, "_axcopy_shown", False):
            self._axcopy_cancel_hide()
            return
        hit = self._axcopy_panel_of(ax)
        if hit is None:
            return
        k, g = hit
        self._axcopy_ax, self._axcopy_k = ax, k
        self._axcopy_place(g["main"])

    def _axcopy_place(self, main):
        try:
            w = self.canvas.get_tk_widget()
            fw, fh = self.fig.bbox.width, self.fig.bbox.height
            ww = w.winfo_width() or 0
            sc = (ww / fw) if fw and ww > 1 else 1.0
            bb = main.get_window_extent()
            f = self._axcopy_btn()
            for lab in (self._axcopy_lab, self._axinfo_lab):
                lab.configure(fg=T.ACCENTS[self.category]["text"])
            x, y, anchor = self._axcopy_spot(main, bb, fh, sc, f.winfo_reqwidth() or T.px(90), f.winfo_reqheight() or T.px(18))
            f.place(x=max(0, x), y=max(0, y), anchor=anchor)
            f.lift()
            self._axcopy_shown = True
            self._axcopy_cancel_hide()
        except (tk.TclError, AttributeError, ValueError, TypeError):
            pass

    def _axcopy_spot(self, main, bb, fh, sc, bw, bh):
        """⧉ 複製 / ⓘ 放哪裡（v2.79.0）：不要蓋住圖例（使用者 2026-12-18：右上角的圖例第一項被按鈕擋住點不到）、
        也不要蓋住小標題。依序試：圖框上緣外的右邊 → 圖框裡右上 → 圖框裡左上 → 圖框上緣外的左邊。回傳 (x, y, anchor)，畫布座標。"""
        g = T.px(2)
        top, left, right = (fh - bb.y1) * sc, bb.x0 * sc, bb.x1 * sc

        def box(ext):                                    # matplotlib 的範圍 → 畫布座標 (x0, y0, x1, y1)
            return (ext.x0 * sc, (fh - ext.y1) * sc, ext.x1 * sc, (fh - ext.y0) * sc)
        avoid = []
        try:
            leg = main.get_legend()
            if leg is not None and leg.get_visible():
                avoid.append(box(leg.get_window_extent()))
        except Exception:
            pass
        for t in (main.title, getattr(main, "_left_title", None), getattr(main, "_right_title", None)):
            try:
                if t is not None and t.get_visible() and t.get_text():
                    avoid.append(box(t.get_window_extent()))
            except Exception:
                pass
        cands = [(right - g, top - g, "se", (right - g - bw, top - g - bh, right - g, top - g)),
                 (right - g, top + g, "ne", (right - g - bw, top + g, right - g, top + g + bh)),
                 (left + g, top + g, "nw", (left + g, top + g, left + g + bw, top + g + bh)),
                 (left + g, top - g, "sw", (left + g, top - g - bh, left + g + bw, top - g))]

        def clash(r):
            if r[1] < 0:                                 # 跑出畫布上緣
                return True
            return any(not (r[2] <= a[0] or r[0] >= a[2] or r[3] <= a[1] or r[1] >= a[3]) for a in avoid)
        for x, y, anc, r in cands:
            if not clash(r):
                return x, y, anc
        x, y, anc, _r = cands[1]
        return x, y, anc

    def _axcopy_cancel_hide(self):
        j = getattr(self, "_axcopy_job", None)
        if j is not None:
            try:
                self.root.after_cancel(j)
            except (tk.TclError, ValueError):
                pass
            self._axcopy_job = None

    def _axcopy_hide_later(self, ms=500):
        if not getattr(self, "_axcopy_shown", False):
            return
        self._axcopy_cancel_hide()
        try:
            self._axcopy_job = self.root.after(ms, self._axcopy_hide)
        except tk.TclError:
            pass

    def _axcopy_hide(self):
        self._axcopy_job = None
        self._axcopy_shown = False
        self._axcopy_ax = None
        b = getattr(self, "_axcopy_b", None)
        if b is not None:
            try:
                b.place_forget()
            except tk.TclError:
                pass

    def _axcopy_click(self, vector=False):
        k = getattr(self, "_axcopy_k", None)
        ax = getattr(self, "_axcopy_ax", None)
        self._axcopy_hide()
        if ax is None or ax not in self.fig.axes:            # 圖已經換了
            return self.copy_figure(vector=vector)
        return self.copy_figure(vector=vector, panel=k)

    # ------------------------------------------------------------------ 存圖大小
    def _export_figure(self, fig, path, ex=None, dpi=None):
        """依「存圖大小」存檔；回傳說明文字。畫面上的圖不受影響。dpi：指定解析度（存圖視窗的預覽用低解析度）。"""
        undo = self._full_data(fig)                  # 舊電腦模式抽點的線：存圖用全部的點
        live = [a_ for ax_ in fig.axes for a_ in list(ax_.lines) + list(ax_.texts)
                if (a_.get_gid() == "lta_live" or getattr(a_, "lta_split", False) or getattr(a_, "lta_split_label", False)
                    or getattr(a_, "lta_spike_mark", False))
                and a_.get_visible()]                # 量測中的線、疊圖可以拖的分界：只在畫面上
        for a_ in live:                              # 量測中「最新」那條線只在畫面上，不存進圖檔
            a_.set_visible(False)
        if fig is self.fig:
            self._relayout_next()                     # 存圖的大小不一樣：要重新排版
        from . import legendhide as LH, darkfig as DF
        try:
            with LH.clean_legends(fig), DF.light_export(fig):   # v2.79.0 藏起來的不放；v2.83.0 深色模式存成白底
                return self._export_figure_inner(fig, path, ex, dpi)
        finally:
            undo()
            for a_ in live:
                a_.set_visible(True)
            if fig is self.fig:
                self._relayout_next()                 # 回到畫面大小也要重新排版
                self._freeze_after_draw = True

    def _export_figure_inner(self, fig, path, ex=None, dpi=None):
        from ..core import mathsafe as MS
        MS.fix_glyphs(fig)                           # 存圖（可能是另外開的圖）也一樣：舊 matplotlib 畫不出來的字先換掉
        MS.sanitize(fig)
        if str(path).lower().endswith((".html", ".htm")):    # v2.77.0：可以互動的 HTML（對方不用裝軟體）
            return self.save_html(path, fig)
        ex = ex or ST.export_cfg(self.gui_settings)
        dpi = int(dpi or self.settings.get("dpi", 300))
        if ex["mode"] != "fixed":
            fig.savefig(path, dpi=dpi, bbox_inches="tight")
            return f"同畫面大小，{dpi} dpi"
        import matplotlib.text as mtext
        old_size = fig.get_size_inches().copy()
        pt = ST.export_font_pt(ex)
        texts, ticks, lines, tick_lw = [], [], [], []
        if pt:
            scale = pt / float(self.plot_style.get("xlabel", 12) or 12)
            for t in fig.findobj(mtext.Text):
                texts.append((t, t.get_fontsize()))
            for ax in fig.axes:
                for axis in (ax.xaxis, ax.yaxis):
                    tl = axis.get_ticklabels()
                    if tl:
                        ticks.append((axis, tl[0].get_fontsize()))
            for t, size in texts:
                t.set_fontsize(size * scale)
            for axis, size in ticks:
                axis.set_tick_params(labelsize=size * scale)
            lw = max(scale, 0.5)                    # 線條、刻度跟著字變細，比例才像畫面上看到的
            import matplotlib.lines as mlines
            for ln in fig.findobj(mlines.Line2D):
                lines.append((ln, ln.get_linewidth(), ln.get_markersize()))
                ln.set_linewidth(ln.get_linewidth() * lw)
                ln.set_markersize(ln.get_markersize() * lw)
            for ax in fig.axes:
                for sp in ax.spines.values():
                    lines.append((sp, sp.get_linewidth(), None))
                    sp.set_linewidth(sp.get_linewidth() * lw)
                for axis in (ax.xaxis, ax.yaxis):
                    mt = axis.get_major_ticks()
                    if mt:
                        tl = mt[0].tick1line
                        tick_lw.append((axis, tl.get_markersize(), tl.get_markeredgewidth()))
                        axis.set_tick_params(length=tl.get_markersize() * lw, width=tl.get_markeredgewidth() * lw)
        try:
            fig.set_size_inches(ex["w_cm"] / 2.54, ex["h_cm"] / 2.54, forward=False)
            fig.savefig(path, dpi=dpi)             # 不用 tight：輸出就是指定的大小
        finally:
            for t, size in texts:
                t.set_fontsize(size)
            for axis, size in ticks:
                axis.set_tick_params(labelsize=size)
            for art, w, ms in lines:
                art.set_linewidth(w)
                if ms is not None:
                    art.set_markersize(ms)
            for axis, length, width in tick_lw:
                axis.set_tick_params(length=length, width=width)
            fig.set_size_inches(old_size, forward=False)
        font = f"字 {pt:g} pt，" if pt else ""
        return f"{ex['w_cm']:g} × {ex['h_cm']:g} cm，{font}{dpi} dpi"

    def _refresh_export_choice(self):
        ex = ST.export_cfg(self.gui_settings)
        cur = ST.export_label(ex)
        values = [label for label, _ in ST.EXPORT_PRESETS]
        if cur not in values:
            values.append(cur)
        values.append("自訂大小…")
        try:
            self.export_cb.configure(values=values)
            self.export_var.set(cur)
        except (tk.TclError, AttributeError):
            pass

    def _set_export(self, **kw):
        ex = ST.export_cfg(self.gui_settings)
        ex.update(kw)
        self.gui_settings["export"] = ex
        ST.save_settings(self.gui_settings)
        self._refresh_export_choice()

    def _on_export_choice(self, event=None):
        choice = self.export_var.get()
        if choice == "自訂大小…":
            self._refresh_export_choice()
            self.edit_export()
            return
        for label, size in ST.EXPORT_PRESETS:
            if label == choice:
                if size is None:
                    self._set_export(mode="screen")
                else:
                    self._set_export(mode="fixed", w_cm=size[0], h_cm=size[1])
                break
        ex = ST.export_cfg(self.gui_settings)
        self.status(f"之後存圖使用：{ST.export_label(ex)}" + ("" if ex["mode"] != "fixed" else f"（字 {ex['font']}）"), "ok")

    def edit_export(self):
        """⚙ 存圖設定：存檔的寬、高（cm）與字體大小；可以「確定並存圖」。"""
        ex = ST.export_cfg(self.gui_settings)
        win = tk.Toplevel(self.root)
        win.title("存圖設定")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(self.root)
        tk.Label(dlg, text="存檔的大小可以和畫面上看到的不同，例如畫面上看大圖、存成論文用的 8.5 × 6 cm。\n"
                 "畫面上的圖不會改變；這個設定會記住，之後按「⬇ 存圖」或 Ctrl+S 都用這個大小。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        mode = tk.StringVar(value=ex["mode"])
        ttk.Radiobutton(body, text="跟畫面上的圖一樣（自動裁掉空白）", value="screen", variable=mode).grid(
            row=0, column=0, columnspan=4, sticky="w")
        ttk.Radiobutton(body, text="指定大小", value="fixed", variable=mode).grid(row=1, column=0, columnspan=4,
                                                                             sticky="w", pady=(4, 0))
        w_var, h_var = tk.StringVar(value=f"{ex['w_cm']:g}"), tk.StringVar(value=f"{ex['h_cm']:g}")
        for col, (lab, var) in enumerate((("寬", w_var), ("高", h_var))):
            tk.Label(body, text=lab, bg=T.CARD, fg=T.TEXT).grid(row=2, column=2 * col, sticky="e", padx=(18 if col == 0 else 10, 4))
            sp = ttk.Spinbox(body, from_=2, to=100, increment=0.5, width=7, textvariable=var)
            sp.grid(row=2, column=2 * col + 1, sticky="w")
            sp.bind("<FocusIn>", lambda e: mode.set("fixed"))
        tk.Label(body, text="cm", bg=T.CARD, fg=T.MUTED).grid(row=2, column=4, sticky="w", padx=4)
        pre = tk.Frame(body, bg=T.CARD)
        pre.grid(row=3, column=0, columnspan=5, sticky="w", padx=(18, 0), pady=4)
        for label, size in ST.EXPORT_PRESETS[1:]:
            ttk.Button(pre, text=label.split("（")[0], style="Small.TButton",
                       command=lambda s=size: (w_var.set(f"{s[0]:g}"), h_var.set(f"{s[1]:g}"), mode.set("fixed"))
                       ).pack(side="left", padx=(0, 4))
        tk.Label(body, text="字體大小", bg=T.CARD, fg=T.TEXT).grid(row=4, column=0, columnspan=2, sticky="w", padx=(18, 0), pady=(6, 0))
        font_var = tk.StringVar(value=ex["font"])
        ttk.Combobox(body, textvariable=font_var, values=ST.EXPORT_FONTS, state="readonly", width=8).grid(
            row=4, column=2, columnspan=2, sticky="w", pady=(6, 0))
        tk.Label(body, text="（軸標籤的大小，其他文字等比例縮放；論文單欄常用 7–9 pt）", bg=T.CARD, fg=T.FAINT,
                 font=T.font(9)).grid(row=5, column=0, columnspan=5, sticky="w", padx=(18, 0))
        tk.Label(body, text=f"解析度：{int(self.settings.get('dpi', 300))} dpi（在 ⚙ 設定 → 資料與輸出 修改）",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=6, column=0, columnspan=5, sticky="w", pady=(8, 0))
        rem_var = tk.BooleanVar(value=bool(self.gui_settings.get("save_ranges", True)))
        ttk.Checkbutton(body, text="存圖時記住座標範圍", variable=rem_var).grid(row=7, column=0, columnspan=5, sticky="w",
                                                                         pady=(8, 0))
        tk.Label(body, text="（同一張圖 = 同一個功能、同樣的 run：用放大鏡框好一段存圖，下次再存自動用那一段；"
                            "畫面上自己縮放過就用現在看到的）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(9), wraplength=T.px(460), justify="left").grid(
            row=8, column=0, columnspan=5, sticky="w", padx=(18, 0))
        tk.Label(body, text="存圖 / CSV 時的結果檔", bg=T.CARD, fg=T.TEXT).grid(row=9, column=0, columnspan=2,
                                                                         sticky="w", pady=(8, 0))
        rf_var = tk.StringVar(value=self.RESULT_MODES[("ask", "auto", "off").index(self._result_mode())])
        rf_box = ttk.Combobox(body, textvariable=rf_var, values=self.RESULT_MODES, state="readonly", width=18)
        rf_box.grid(row=9, column=2, columnspan=3, sticky="w", pady=(8, 0))
        Tooltip(rf_box, "結果檔（.mtres.json）記下資料庫、run、GUID、分析參數和結果，Magic Tool 等軟體可以讀")
        tk.Label(body, text="（每次詢問：存好圖 / CSV 後問要不要存、存在哪；自動：直接存在圖旁邊）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(9), wraplength=T.px(460), justify="left").grid(
            row=10, column=0, columnspan=5, sticky="w", padx=(18, 0))

        def apply(save=False):
            try:
                w, h = float(w_var.get()), float(h_var.get())
                if not (2 <= w <= 100 and 2 <= h <= 100):
                    raise ValueError
            except ValueError:
                messagebox.showerror("存圖設定", "寬和高請輸入 2–100 之間的數字（cm）", parent=win)
                return
            self._set_export(mode=mode.get(), w_cm=w, h_cm=h, font=font_var.get())
            self.gui_settings["save_ranges"] = bool(rem_var.get())
            rf = rf_var.get()
            if rf in self.RESULT_MODES:
                self.gui_settings["result_file"] = ("ask", "auto", "off")[self.RESULT_MODES.index(rf)]
            try:
                ST.save_settings(self.gui_settings)
            except Exception:
                pass
            win.destroy()
            if save:
                self.save_figure()
            else:
                ex2 = ST.export_cfg(self.gui_settings)
                self.status(f"之後存圖使用：{ST.export_label(ex2)}", "ok")
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        ttk.Button(bf, text="確定並存圖…", style="Accent.TButton", command=lambda: apply(True)).pack(side="right")
        ttk.Button(bf, text="確定", style="Ghost.TButton", command=apply).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._apply = apply
        _sf.fit()
        return win

    def export_csv(self):
        if self.result is None or not self.result.export:
            messagebox.showinfo("匯出 CSV", "這個分析沒有可匯出的數據")
            return
        exports = self.result.export
        if len(exports) == 1:
            name, (header, rows) = next(iter(exports.items()))
            path = filedialog.asksaveasfilename(
                title="匯出 CSV", initialdir=self._out_dir(),
                initialfile=f"{self._default_name()}_{name}.csv", defaultextension=".csv",
                filetypes=[("CSV", "*.csv")])
            targets = [(path, header, rows)] if path else []
        else:
            folder = filedialog.askdirectory(title="選擇存放資料夾", initialdir=self._out_dir())
            targets = [(os.path.join(folder, f"{self._default_name()}_{n}.csv"), h, r)
                       for n, (h, r) in exports.items()] if folder else []
        for path, header, rows in targets:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(rows)
        if targets:
            self.status("已匯出：" + "、".join(os.path.basename(t[0]) for t in targets), "ok")
            self.offer_result_file({"csv" if len(targets) == 1 else f"csv_{k + 1}": t[0]
                                    for k, t in enumerate(targets)})

    # ---------------------------------------------------------------- 結果檔（*.mtres.json，schema 2）
    RESULT_MODES = ("每次詢問", "自動存到同一個資料夾", "不存")

    def _result_mode(self):
        m = self.gui_settings.get("result_file", "ask")
        return m if m in ("ask", "auto", "off") else "ask"

    def _result_data(self, files):
        """目前這張圖的結果檔內容：資料庫、run、GUID、完整參數、結果卡片、存的檔案。"""
        from ..core import results as RS, identity as ID
        from .. import __version__
        a = self.current[self.category]
        items = list(getattr(self, "last_items", None) or [])
        runs = []
        for it in items:
            info = getattr(it, "info", None)
            runs.append((it.run_id, getattr(info, "guid", "") or ""))
        db_path = self.db.path if self.db else ""
        try:
            params = self._params()
        except Exception:
            params = {}
        res = self.result
        cards = list(getattr(res, "cards", None) or [])
        names = {str(k) for k, _v in cards}
        cards += [c for c in (getattr(res, "file_cards", None) or []) if str(c[0]) not in names]   # 例如每個方向的 B₀、B_c
        try:
            preset = self.preset_info(a)
        except Exception:
            preset = None
        sp = {}
        try:
            from ..core import spikes as SPK
            ex = SPK.export_json({it.run_id: getattr(it, "info", None) for it in items},
                                 {it.run_id: it.ds for it in items})["runs"]
            sp = {v["run_id"]: v["points"] for v in ex.values() if v["run_id"] in {it.run_id for it in items}}
        except Exception:
            sp = {}
        return RS.build(a.name, self.category, runs, db_path, params,
                        cards=cards, text=getattr(res, "text", "") or "",
                        files=files, user=ID.name(), app_version=__version__, preset=preset, spikes=sp)

    def _result_name(self):
        from ..core import results as RS
        items = list(getattr(self, "last_items", None) or [])
        exp = getattr(getattr(items[0], "info", None), "exp_name", "") if items else ""
        return RS.default_name([(it.run_id, "") for it in items], self.current[self.category].name, exp)

    def write_result_file(self, folder, files):
        """把結果檔寫到 folder，回傳路徑（失敗丟出例外）。"""
        from ..core import results as RS
        path = RS.write(folder, self._result_data(files), self._result_name())
        self.gui_settings["result_dir"] = folder
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        return path

    def offer_result_file(self, files, mode=None):
        """存圖 / CSV 之後：問要不要順便存結果檔、存在哪（存圖設定可以改成自動存或不存）。回傳小視窗（測試用）。"""
        if self.result is None or not getattr(self, "last_items", None) or not files:
            return None
        mode = mode or self._result_mode()
        same = os.path.dirname(next(iter(files.values())))
        if mode == "off":
            return None
        if mode == "auto":
            try:
                p = self.write_result_file(same, files)
                self.status(f"已存圖並存結果檔：{os.path.basename(p)}", "ok")
            except Exception as e:
                self.status(f"結果檔沒有存成功：{e}", "error")
            return None
        return self._result_dialog(files, same)

    def _result_dialog(self, files, same):
        from ..core import identity as ID
        win = tk.Toplevel(self.root)
        win.title("也存一份結果檔？")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            pass
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        tk.Label(dlg, text="結果檔（.mtres.json）記下這個結果是怎麼來的：資料庫、run、GUID、完整的分析參數和結果，"
                           "之後 Magic Tool 等軟體可以讀進樣品紀錄。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(440)).pack(
            anchor="w", padx=12, pady=(10, 6))
        tk.Label(dlg, text=f"檔名：{self._result_name()}", bg=T.CARD, fg=T.TEXT, font=T.font(9),
                 justify="left", wraplength=T.px(440)).pack(anchor="w", padx=12)
        uf = tk.Frame(dlg, bg=T.CARD)
        uf.pack(fill="x", padx=12, pady=(6, 0))
        tk.Label(uf, text="使用者", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        user_var = tk.StringVar(value=ID.name())
        ue = ttk.Entry(uf, textvariable=user_var, width=22)
        ue.pack(side="left", padx=6)
        Tooltip(ue, "所有 Yeep 軟體共用的顯示名稱（存在 %LOCALAPPDATA%\\Yeep\\identity.json）；"
                    "結果檔的 user 欄位用這個")
        tk.Label(uf, text="" if ID.exists() else "（第一次使用：輸入你的名字，之後所有軟體共用）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(side="left")
        last = self.gui_settings.get("result_dir")
        other0 = last if last and os.path.isdir(last) else same
        state = {"done": False}

        def save_user():
            n = (user_var.get() or "").strip() if isinstance(user_var.get(), str) else ""
            if n and n != ID.name():
                try:
                    ID.save_name(n)
                except Exception as e:
                    self.status(f"使用者名稱沒有存成功：{e}", "error")

        def choose(how, folder=None):
            if state["done"]:
                return None
            if how == "skip":
                state["done"] = True
                win.destroy()
                self.status("這次沒有存結果檔（存圖設定可以改成每次自動存或不再詢問）", "info")
                return None
            if how == "other" and folder is None:
                folder = filedialog.askdirectory(parent=win, title="結果檔存在哪個資料夾", initialdir=other0)
                if not folder:
                    return None
            folder = folder or same
            save_user()
            try:
                p = self.write_result_file(folder, files)
            except Exception as e:
                messagebox.showerror("結果檔", f"結果檔沒有存成功：{e}", parent=win)
                return None
            state["done"] = True
            win.destroy()
            self.status(f"已存結果檔：{p}", "ok")
            return p
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=(10, 4))
        b1 = ttk.Button(bf, text="存到同一個資料夾", style="Accent.TButton", command=lambda: choose("same"))
        b1.pack(side="left")
        Tooltip(b1, f"存在剛剛存的圖 / CSV 旁邊：{same}")
        b2 = ttk.Button(bf, text="選其他資料夾…", style="Ghost.TButton", command=lambda: choose("other"))
        b2.pack(side="left", padx=6)
        Tooltip(b2, "例如存到樣品資料夾；會記住這次選的資料夾")
        b3 = ttk.Button(bf, text="這次不存", style="Ghost.TButton", command=lambda: choose("skip"))
        b3.pack(side="right")
        Tooltip(b3, "不存結果檔（圖 / CSV 已經存好了）")
        tk.Label(dlg, text="不想每次都問：⚙ 存圖設定 →「存圖 / CSV 時的結果檔」改成自動存或不存",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), justify="left", wraplength=T.px(440)).pack(
            anchor="w", padx=12, pady=(2, 10))
        win.protocol("WM_DELETE_WINDOW", lambda: choose("skip"))
        win._choose = choose
        _sf.fit()
        self._result_dlg = win
        return win

    def pop_out(self):
        """目前的圖在新視窗再畫一次，方便並排比較。"""
        if self.result is None or not self.last_items:
            return
        a = self.current[self.category]
        win = tk.Toplevel(self.root)
        ids = ", ".join(str(it.run_id) for it in self.last_items)
        win.title(f"{a.name} — run {ids}")
        win.geometry(f"{T.px(1000)}x{T.px(700)}")
        win.configure(bg=T.CARD)
        fig = Figure(figsize=(4, 3), layout="constrained")
        canvas = SmoothCanvas(fig, master=win)
        canvas.get_tk_widget().configure(width=320, height=240)
        state = {}
        tb = FitToolbar(canvas, win, lambda: self._fit_view(fig, canvas, tb, state.get("lim", {})),
                        pack_toolbar=False)
        tb.update()
        tb.pack(side="top", fill="x")
        canvas.get_tk_widget().pack(fill="both", expand=True)
        install_ctrl_zoom(canvas, lambda: tb)
        win._lta_hover = Hover(canvas)
        try:
            res = self._render(fig, a, self.last_items, self._params())
            self._restore_cuts(res, a, self.last_items)
            ST.apply_style(fig, self.plot_style)
            self._apply_clims(fig)
            self._apply_fallback_log(a, fig)
            self._apply_ranges(a, fig)
            self._apply_end_labels(a, self.last_items, fig)
            if res.on_click:
                h = self._wrap_click(res.on_click, tb, win._lta_hover)
                for ev in self._click_events(res.on_click):
                    canvas.mpl_connect(ev, h)
            canvas.draw()
            state["lim"] = self._remember_view(fig)
        except Exception as e:
            fig.text(0.5, 0.5, f"錯誤：{e}", ha="center", color="crimson")
            canvas.draw()

    def _close(self):
        try:
            self.perf.flush()
        except Exception:
            pass
        try:
            self.usage.save()
        except Exception:
            pass
        if self._ai is not None:
            self._ai.stop()
            self._ai = None
        self._save_sash()
        if self._save_job is not None and self.db:      # 關閉前把還沒寫入的畫面 / 設定存好
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_per_run()
        self._gen += 1
        self.root.quit()
        self.root.destroy()


# ---- Yeep Hub 共用的外觀（v2.55.0，yeep-core yeepmsg prefs.json）----
SHARED_DARK_BASE = "#151a24"     # 跟著 Yeep Hub 的深色：很深的基準色 → derive_theme 自動切成深色版面
SHARED_LIGHT_BASE = "#eef2f8"    # 跟著淺色、而自己選的是深色時：用預設藍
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
            out["theme_base"] = SHARED_DARK_BASE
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


def prepare(root):
    """字型、ttk 與 matplotlib 樣式（建立 App 之前呼叫一次）。"""
    try:
        from tkinter import font as tkfont
        T.pick_fonts(tkfont)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=T.FONT_FAMILY, size=10)
    except Exception:
        pass
    cfg = ST.load_settings()
    apply_look(root, cfg)                   # 介面大小、配色（使用者選的＋Yeep Hub 共用的外觀）
    T.apply_mpl_style()
    try:                                    # v2.83.0：彩色 emoji → 單色字形（⚙ 設定 →「外觀」可以換回 emoji；自我測試照原本的文字）
        from . import monoicons as _MI
        _MI.install(bool(cfg.get("mono_icons", not os.environ.get("LTA_SELFTEST"))))
    except Exception:
        pass
    from .widgets import install_cursor_end, install_no_wheel_change
    install_cursor_end(root)                # 每個文字輸入框：點進去游標放在文字最後
    install_no_wheel_change(root)           # 下拉選單、數字框：滾輪不換選項，照樣捲動參數區（使用者 2026-12-16）


def run_gui(db_path=None):
    """舊的進入點：改由軟體啟動器開啟（含載入畫面）。"""
    from .launcher import main
    return main(db_path)
