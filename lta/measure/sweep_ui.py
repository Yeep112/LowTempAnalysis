"""量測控制台的「1D 量測」「2D 量測」分頁（v2.89.0 1D、v2.92.0 2D＋配方＋排隊）。

- 表單在左邊（可以捲動，小視窗也放得下），即時曲線（1D）或即時色圖（2D）在右邊。
- 改了任何欄位 0.5 秒後在背景問引擎「這樣要量多久、寫到哪」（plan），不會卡畫面；有問題直接寫在下面。
- 開始量測前：大幅改變（例如閘極一次超過 5 V）要確認；真實儀器另外提醒「notebook 不要同時連儀器」。
- **配方**（v2.92.0）：常用的設定（範本、範圍、點數、讀值…，不含說明和資料夾）存成名字，下拉選一下就套用；存在量測的使用者資料夾 recipes.json。
- **排隊**（v2.92.0）：「＋ 加到排隊」一次排好幾個；「固定」填好幾個值（例如閘極 0, 5, 10）就一個值排一個。
  「▶ 開始排隊」後一個做完自動接下一個；按「停止這次」或出錯就暫停（排的東西留著）。排隊在引擎裡，1D、2D 分頁看到的是同一串。
- 表單內容記在 sweep_form.json（1D、2D、模擬、真實各記各的），下次打開還在。
"""
from __future__ import annotations

import json
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

from ..core.quiet import swallowed as _swallowed
from . import look as LK
from . import paths as P
from . import sweep as SW
from .plotaxis import eng_axis, min_span

FORM_FILE = "sweep_form.json"
RECIPE_FILE = "recipes.json"
AFTER = {"zero": "歸零", "start": "回起點", "stay": "留著"}
REDRAW_S = 0.3
REDRAW_MAX = 3.0          # v2.148.0：大的色圖畫一次要零點幾秒 → 重畫的間隔跟著拉長（最多隔這麼久；量完那一次一定畫）
REDRAW_SHARE = 4.0        # 兩次重畫至少隔「上一次花的時間 × 這個數」：畫圖最多佔介面四分之一的時間
NO_FIX = "（不設）"
RECIPE_KEYS = ("template", "start", "stop", "points", "delay", "twoway", "read", "after", "sweep", "fixed_out", "fixed_value",
               "slow", "slow_start", "slow_stop", "slow_points", "settle", "settle_temp", "settle_tol")
EXPORT_FORMAT = "lta-measure-recipes"


def _num(s):
    """1u、2e-6、5m、1 nA、−2 都可以（同分析頁的數字欄，lta/core/numparse.py）。"""
    from ..core import numparse as N
    v = N.parse(str(s))
    if v is None:
        raise ValueError(s)
    return float(v)


def _nums(text):
    """「0, 5, 10」→ [0, 5, 10]（固定值可以一次填好幾個 → 排隊）。空白 → []。"""
    parts = [p for p in str(text or "").replace("，", ",").replace("、", ",").split(",") if p.strip()]
    return [_num(p) for p in parts]


# ---------------------------------------------------------------- 配方（v2.92.0）
def load_recipes():
    try:
        with open(P.path(RECIPE_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_recipe(name, form, dim):
    name = str(name or "").strip()
    if not name:
        raise ValueError("配方要有名字")
    allr = load_recipes()
    allr[name] = dict({k: form[k] for k in RECIPE_KEYS if k in form}, dim=int(dim))
    with open(P.path(RECIPE_FILE), "w", encoding="utf-8") as f:
        json.dump(allr, f, ensure_ascii=False, indent=1)
    return allr[name]


def delete_recipe(name):
    allr = load_recipes()
    if allr.pop(name, None) is None:
        return False
    with open(P.path(RECIPE_FILE), "w", encoding="utf-8") as f:
        json.dump(allr, f, ensure_ascii=False, indent=1)
    return True


# ---------------------------------------------------------------- 批次配方、匯出／匯入（v2.94.0）
BATCH_FILE = "batches.json"


def load_batches():
    try:
        with open(P.path(BATCH_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return {k: v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("items"), list)} \
            if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_batches(d):
    with open(P.path(BATCH_FILE), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def save_batch(name, specs):
    """一整串排隊存成批次：每一項是完整的 spec（不含資料夾：載入時用表單現在的樣品資料夾）。"""
    name = str(name or "").strip()
    if not name:
        raise ValueError("批次要有名字")
    if not specs:
        raise ValueError("排隊是空的，沒有東西可以存")
    items = [{k: v for k, v in sp.items() if k not in ("folder", "new_db")} for sp in specs]
    d = load_batches()
    d[name] = {"items": items, "saved": time.strftime("%Y-%m-%d %H:%M")}
    _write_batches(d)
    return d[name]


def delete_batch(name):
    d = load_batches()
    if d.pop(name, None) is None:
        return False
    _write_batches(d)
    return True


def export_recipes(path, names=None, batches=None):
    """配方（和批次）匯出成一個檔，實驗室其他人可以匯入。names/batches = None → 全部。回傳 (幾個配方, 幾個批次)。"""
    rec = load_recipes()
    bat = load_batches()
    rec = {k: v for k, v in rec.items() if names is None or k in names}
    bat = {k: v for k, v in bat.items() if batches is None or k in batches}
    data = {"format": EXPORT_FORMAT, "version": 1, "exported": time.strftime("%Y-%m-%d %H:%M"), "recipes": rec,
            "batches": bat}
    try:
        from ..core import identity
        data["by"] = identity.name() or ""
    except Exception:
        _swallowed()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return len(rec), len(bat)


def _free_name(name, used):
    if name not in used:
        return name
    k = 2
    while f"{name}（匯入 {k}）" in used:
        k += 1
    return f"{name}（匯入 {k}）"


def import_recipes(path):
    """匯入別人匯出的檔：同名但內容不一樣的改名「…（匯入 2）」，一樣的略過。回傳 (新增的配方名, 新增的批次名)。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("format") != EXPORT_FORMAT:
        raise ValueError("這不是量測配方的匯出檔（lta-measure-recipes）")
    rec = load_recipes()
    added = []
    for name, r in (data.get("recipes") or {}).items():
        if not isinstance(r, dict):
            continue
        r = {k: v for k, v in r.items() if k in RECIPE_KEYS or k == "dim"}
        if rec.get(name) == r:
            continue
        new = _free_name(str(name), rec)
        rec[new] = r
        added.append(new)
    with open(P.path(RECIPE_FILE), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    bat = load_batches()
    added_b = []
    for name, b in (data.get("batches") or {}).items():
        if not isinstance(b, dict) or not isinstance(b.get("items"), list):
            continue
        items = [{k: v for k, v in sp.items() if k not in ("folder", "new_db")} for sp in b["items"] if isinstance(sp, dict)]
        if (bat.get(name) or {}).get("items") == items:
            continue
        new = _free_name(str(name), bat)
        bat[new] = {"items": items, "saved": b.get("saved", "")}
        added_b.append(new)
    _write_batches(bat)
    return added, added_b


class SweepPanel:
    def __init__(self, master, console, dim=1):
        self.con = console
        self.dim = 2 if dim == 2 else 1
        self.T = SW.TEMPLATES2D if self.dim == 2 else SW.TEMPLATES
        self.frame = ttk.Frame(master)
        self.frame.columnconfigure(0, weight=0, minsize=320)
        self.frame.columnconfigure(1, weight=1)
        self.frame.rowconfigure(0, weight=1)
        self.outputs, self.readings = {}, {}
        self.limits = {}                                  # 每個輸出的上限、速率（引擎給的；「每個溫度兩張」算要多久用）
        self._edit_keep = {}                              # 正在改的那一項裡、表單上沒有的設定（等到幾 K）：改完要留著
        self.read_vars = {}
        self._plan_job = None
        self._plan_seq = 0
        self.plan = None
        self.result = None
        self.xs, self.ss, self.ys, self.meta = [], [], {}, {}
        self.ds = []
        self._last_draw = 0.0
        self._draw_job = None
        self._queue_shown = None
        self.form = self._load_form()
        self._build()

    # ---------------- 表單 ----------------
    def _build(self):
        from ..gui.widgets import ScrollFrame
        sf = ScrollFrame(self.frame)
        sf.grid(row=0, column=0, sticky="nsew", padx=(6, 4), pady=4)
        sf.canvas.configure(height=160)                  # 只是「至少要這麼高」：實際高度跟著視窗（下面固定那一塊長高時由這裡讓）
        self.scroll = sf
        f = sf.body
        f.columnconfigure(1, weight=1)
        f.columnconfigure(3, weight=1)
        row = 0

        def lab(text, r, c=0):
            ttk.Label(f, text=text).grid(row=r, column=c, sticky="w", padx=(12 if c else 0, 8), pady=2)      # v2.180.0：第二欄的名稱和前一格之間留空（以前貼在一起）

        lab("配方", row)
        rf = ttk.Frame(f)
        rf.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        rf.columnconfigure(0, weight=1)
        self.recipe = ttk.Combobox(rf, state="readonly")
        self.recipe.grid(row=0, column=0, sticky="ew")
        self.recipe.bind("<<ComboboxSelected>>", lambda e: self.apply_recipe(self.recipe.get()))
        ttk.Button(rf, style="Small.TButton", text="存", width=4, command=self.ask_save_recipe).grid(row=0, column=1, padx=(4, 0))
        ttk.Button(rf, style="Small.TButton", text="刪", width=4, command=self.remove_recipe).grid(row=0, column=2, padx=(4, 0))
        mb = ttk.Menubutton(rf, text="⇅", width=3)                 # v2.94.0：匯出／匯入（實驗室共用）
        mm = tk.Menu(mb, tearoff=False)
        mm.add_command(label="匯出全部配方和批次…", command=self.export_dialog)
        mm.add_command(label="匯入配方檔…", command=self.import_dialog)
        mb["menu"] = mm
        mb.grid(row=0, column=3, padx=(4, 0))
        self.recipe_menu = mm
        try:
            from ..gui.widgets import Tooltip
            Tooltip(mb, "配方匯出成一個檔（.json），實驗室其他人匯入就有同一組常用設定")
        except Exception:
            _swallowed()
        row += 1
        lab("範本", row)
        self.tpl = ttk.Combobox(f, state="readonly", values=[t["title"] for t in self.T.values()])
        self.tpl.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        self.ent = {}
        if self.dim == 2:
            lab("慢軸", row)
            self.slow = ttk.Combobox(f, state="readonly", width=8)
            self.slow.grid(row=row, column=1, sticky="ew", pady=2)
            lab("點數", row, 2)
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=3, sticky="ew", pady=2)
            self.ent["slow_points"] = e
            row += 1
            for k, t, c in (("slow_start", "慢軸起點", 0), ("slow_stop", "終點", 2)):
                lab(t, row, c)
                e = ttk.Entry(f, width=9)
                e.grid(row=row, column=c + 1, sticky="ew", pady=2)
                self.ent[k] = e
            row += 1
        else:
            self.slow = None
        lab("快軸" if self.dim == 2 else "掃描", row)
        self.swp = ttk.Combobox(f, state="readonly", width=8)
        self.swp.grid(row=row, column=1, sticky="ew", pady=2)
        lab("量完", row, 2)
        self.after = ttk.Combobox(f, state="readonly", width=6, values=list(AFTER.values()))
        self.after.grid(row=row, column=3, sticky="ew", pady=2)
        row += 1
        for (k1, t1), (k2, t2) in ((("start", "起點"), ("stop", "終點")), (("points", "點數"), ("delay", "每點等 s"))):
            for k, t, c in ((k1, t1, 0), (k2, t2, 2)):
                lab(t, row, c)
                e = ttk.Entry(f, width=9)
                e.grid(row=row, column=c + 1, sticky="ew", pady=2)
                self.ent[k] = e
            row += 1
        self.twoway = tk.BooleanVar(value=False)
        if self.dim == 1:
            ttk.Checkbutton(f, text="來回（起點 → 終點 → 起點）", variable=self.twoway,
                            command=self._changed).grid(row=row, column=0, columnspan=4, sticky="w", pady=2)
            row += 1
            lab("開始前先等 s", row)                       # v2.96.0：1D 也可以先等（換閘極、換溫度之後；排隊每一個都會等）
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=1, sticky="ew", pady=2)
            self.ent["settle"] = e
            row += 1
            self.settle_temp = tk.BooleanVar(value=False)
            self.chk_temp = ttk.Checkbutton(f, text="等到溫度穩定：CH9 變化 ≤", variable=self.settle_temp,
                                            command=self._changed)
            self.chk_temp.grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=3, sticky="ew", pady=2)
            self.ent["settle_tol"] = e
            row += 1
            self._hint(f, row, "ⓘ 先等：設好、走到起點後先等再掃（滑鼠停著看說明）",
                       "先等：固定值（例如閘極）設好、走到起點之後先等再掃；勾「等到溫度穩定」：最近 3 筆 Fridge log 的 CH9 "
                       "差在範圍內就開始，最多等上面的秒數（單位 K，2m = 2 mK）。排隊時每一個都會等。")
            row += 1
        else:                                              # v2.94.0：2D 來回、每條先等
            lab("每條先等 s", row)
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=1, sticky="ew", pady=2)
            self.ent["settle"] = e
            self.chk_two = ttk.Checkbutton(f, text="來回", variable=self.twoway, command=self._changed)
            self.chk_two.grid(row=row, column=2, columnspan=2, sticky="w", pady=2, padx=(4, 0))
            row += 1
            self.settle_temp = tk.BooleanVar(value=False)        # v2.95.0：等到溫度穩定（Fridge log CH9）
            self.chk_temp = ttk.Checkbutton(f, text="等到溫度穩定：CH9 變化 ≤", variable=self.settle_temp,
                                            command=self._changed)
            self.chk_temp.grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=3, sticky="ew", pady=2)
            self.ent["settle_tol"] = e
            row += 1
            self._hint(f, row, "ⓘ 每條先等、來回（滑鼠停著看說明）",
                       "每條先等：慢軸換值後等溫度、磁場穩定再掃（勾「等到溫度穩定」：最近 3 筆 Fridge log 的 CH9 "
                       "差在範圍內就開始，最多等上面的秒數；單位 K，2m = 2 mK）；來回：回程寫進另一個 run（「…, 回程」）")
            row += 1
        lab("記錄", row)
        self.reads_box = ttk.Frame(f)
        self.reads_box.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        lab("固定", row)
        self.fix_out = ttk.Combobox(f, state="readonly", width=8)
        self.fix_out.grid(row=row, column=1, sticky="ew", pady=2)
        lab("值", row, 2)
        self.fix_val = ttk.Entry(f, width=9)
        self.fix_val.grid(row=row, column=3, sticky="ew", pady=2)
        row += 1
        ttk.Label(f, text="值可以填好幾個（0, 5, 10）：一個值排一個量測", foreground=LK.c("muted")).grid(
            row=row, column=0, columnspan=4, sticky="w")
        row += 1
        lab("說明", row)
        self.ent["label"] = ttk.Entry(f)
        self.ent["label"].grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        lab("樣品資料夾", row)
        self.ent["folder"] = ttk.Entry(f)
        self.ent["folder"].grid(row=row, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Button(f, style="Small.TButton", text="選…", width=4, command=self.pick_folder).grid(row=row, column=3, sticky="e", pady=2)
        row += 1
        self.new_db = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="開新的 .db（不勾：接著用資料夾裡最新的，同 notebook）", variable=self.new_db,
                        command=self._changed).grid(row=row, column=0, columnspan=4, sticky="w", pady=2)
        row += 1
        # v2.148.0：要量什麼（範圍、幾點、多久）、開始、停止、進度固定在表單下面，不跟著表單捲——
        # 筆電螢幕（1536×864・125%）表單比畫面高，以前「▶ 開始量測」要往下捲才看得到。
        act = ttk.Frame(self.frame)
        act.grid(row=1, column=0, sticky="ew", padx=(6, 4), pady=(0, 4))
        act.columnconfigure(0, weight=1)
        self.act = act
        ttk.Separator(act, orient="horizontal").grid(row=0, column=0, sticky="ew", pady=(0, 3))
        self.plan_lab = ttk.Label(act, text="", justify="left", foreground=LK.c("muted"))
        self.plan_lab.grid(row=1, column=0, sticky="ew", pady=(0, 2))
        bf = ttk.Frame(act)
        bf.grid(row=2, column=0, sticky="ew", pady=2)
        self.btn_go = ttk.Button(bf, style="Accent.TButton", text="▶ 開始量測", command=self.start)
        self.btn_go.pack(side="left")
        self.btn_add = ttk.Button(bf, style="Ghost.TButton", text="＋ 加到排隊", command=self.add_to_queue)
        self.btn_add.pack(side="left", padx=(6, 0))
        self.btn_halt = ttk.Button(bf, style="Ghost.TButton", text="■ 停止這次", command=self.con.do_abort)
        self.btn_halt.pack(side="left", padx=(6, 0))
        self.btn_cancel_edit = ttk.Button(act, style="Ghost.TButton", text="✕ 不改了", command=self.cancel_edit)
        self.btn_cancel_edit.grid(row=3, column=0, sticky="w", pady=(2, 0))
        self.btn_cancel_edit.grid_remove()
        self.prog = ttk.Progressbar(act, mode="determinate", maximum=100)       # 進度條、說明：有東西才佔位置
        self.prog.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self.prog.grid_remove()
        self.prog_lab = ttk.Label(act, text="", justify="left")
        self.prog_lab.grid(row=5, column=0, sticky="ew")
        self.prog_lab.grid_remove()
        # v2.99.0（使用者建議 23）：排隊這一區可以收起來（點整列；記住）
        self.q_head = ttk.Label(f, text="", cursor="hand2", font=("TkDefaultFont", 9, "bold"))
        self.q_head.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        self.q_head.bind("<Button-1>", lambda e: self.toggle_queue_section())
        row += 1
        qf = ttk.Frame(f, padding=4, relief="groove")
        qf.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(2, 2))
        self.q_body = qf
        qf.columnconfigure(0, weight=1)
        self.qlist = tk.Listbox(qf, height=5, activestyle="none", exportselection=False, bg=LK.c("field"), fg=LK.c("text"),
                                highlightthickness=1, highlightbackground=LK.c("border"), highlightcolor=LK.c("border"),
                                selectbackground=LK.c("accent"), selectforeground=LK.c("on_accent"))
        self.qlist.grid(row=0, column=0, columnspan=3, sticky="ew")
        # v2.94.0：拖曳調順序、雙擊修改；上面灰色的是做完的（標 run 編號）
        self._qrows = []                                 # listbox 每一列：("done", 項目) 或 ("q", 項目)
        self._drag = None
        self.qlist.bind("<Button-1>", self._q_press)
        self.qlist.bind("<B1-Motion>", self._q_motion)
        self.qlist.bind("<ButtonRelease-1>", self._q_release)
        self.qlist.bind("<Double-Button-1>", lambda e: self.edit_queued())
        self.editing = None                              # 正在改排隊的第幾號
        self.btn_qrun = ttk.Button(qf, style="Accent.TButton", text="▶ 開始排隊", command=self.toggle_queue)
        self.btn_qrun.grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Button(qf, style="Small.TButton", text="移除", command=self.remove_queued).grid(row=1, column=1, sticky="e", pady=(4, 0), padx=(4, 0))
        ttk.Button(qf, style="Small.TButton", text="清空", command=self.clear_queue).grid(row=1, column=2, sticky="e", pady=(4, 0), padx=(4, 0))
        self.q_lab = ttk.Label(qf, text="", foreground=LK.c("muted"), wraplength=300, justify="left")
        self.q_lab.grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Label(qf, text="拖曳調順序、點兩下修改；灰色的是做完的", foreground=LK.c("muted")).grid(
            row=3, column=0, columnspan=3, sticky="w")
        bt = ttk.Frame(qf)                               # 批次：一整串排隊存起來，下次一鍵排回去
        bt.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        bt.columnconfigure(1, weight=1)
        ttk.Label(bt, text="批次").grid(row=0, column=0, sticky="w")
        self.batch = ttk.Combobox(bt, state="readonly", width=12)
        self.batch.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ttk.Button(bt, style="Accent.TButton", text="排進去", command=self.load_batch).grid(row=0, column=2, padx=(4, 0))
        ttk.Button(bt, style="Small.TButton", text="存", width=4, command=self.ask_save_batch).grid(row=0, column=3, padx=(4, 0))
        ttk.Button(bt, style="Small.TButton", text="刪", width=4, command=self.remove_batch).grid(row=0, column=4, padx=(4, 0))
        self._refresh_batches()
        self.btn_pairs = self.btn_square = None
        if self.dim == 1:                                # v2.222.0：走磁場 → 試電流 → 方波，一次排好
            self.btn_square = ttk.Button(qf, style="Small.TButton", text="方波（±I 輪流切換）…", command=self.open_square)
            self.btn_square.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))
            try:
                from ..gui.widgets import Tooltip
                Tooltip(self.btn_square, "超導二極體的開關：每個磁場把電流由小到大、直接用 ±I 試，找只有一邊有電阻的電流（寫一段磁場就連磁場一起找），再輪流灌 ±I。可以排進去，也可以存成 notebook 在真的儀器上跑")
            except Exception:
                _swallowed()
        if self.dim == 2:                                # v2.169.0：一次排好一整串
            self.btn_pairs = ttk.Button(qf, style="Small.TButton", text="每個溫度量正、負兩張…", command=self.open_pairs)
            self.btn_pairs.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))
            try:
                from ..gui.widgets import Tooltip
                Tooltip(self.btn_pairs, "填幾個溫度，每個溫度排兩個 2D：電流 0 → ＋最大、0 → −最大（磁場同一個方向掃）。輪到下一個溫度時你去設冷凍機，"
                                        "樣品（CH9）到了、穩定了就自己開始量。量完在分析頁用「描出隨磁場變的 Ic」疊起來比")
            except Exception:
                _swallowed()
        self._q_open = not bool(self._pref("queue_closed"))
        self._show_queue_section()

        def rewrap(e):                                   # 寬度差不到 8 px 不重排（拖曳視窗時少很多次重排）
            w = max(e.width - 10, 150)
            if abs(w - getattr(self, "_wrap_w", 0)) >= 8:
                self._wrap_w = w
                for lab_ in (self.plan_lab, self.prog_lab):
                    lab_.configure(wraplength=w)
        act.bind("<Configure>", rewrap, add="+")

        right = ttk.Frame(self.frame)
        right.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(4, 6), pady=4)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="即時色圖" if self.dim == 2 else "即時曲線").grid(row=0, column=0, sticky="w")
        self.ysel = ttk.Combobox(right, state="readonly", width=10)
        self.ysel.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.ysel.bind("<<ComboboxSelected>>", lambda e: self.redraw(force=True))
        # v2.148.0：「在分析頁打開」放在圖的上面（打開的就是這張圖的 run），有量完的 run 才出現；左邊固定那一塊矮一點
        self.btn_open = ttk.Button(right, style="Ghost.TButton", text=self.con.L("📈 在分析頁打開") if hasattr(self.con, "L") else "📈 在分析頁打開",
                                   command=self.open_result)
        self.btn_open.grid(row=0, column=2, sticky="e", padx=(6, 0))
        self.btn_open.state(["disabled"])
        self.btn_open.grid_remove()
        self.cut_deriv = tk.BooleanVar(value=False)
        if self.dim == 2:
            self.chk_deriv = ttk.Checkbutton(right, text="切線看 dV/dI", variable=self.cut_deriv,
                                             command=lambda: self.redraw(force=True))
            self.chk_deriv.grid(row=0, column=3, sticky="e", padx=(6, 0))
            try:
                from ..gui.widgets import Tooltip
                Tooltip(self.chk_deriv, "下面「最後一條」改畫數值微分（量的時候就看得到超導峰、MAR 的位置）；色圖不變")
            except Exception:
                _swallowed()
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(4, 4.4 if self.dim == 2 else 3), dpi=90, layout="constrained")
        if self.dim == 2:                    # v2.92.1：色圖下面一張「最後一條」的切線（量的時候看每條 IV 的形狀）
            gs = self.fig.add_gridspec(2, 1, height_ratios=[3, 1.6])
            self.ax = self.fig.add_subplot(gs[0])
            self.ax_cut = self.fig.add_subplot(gs[1])
            self.cut_prev, = self.ax_cut.plot([], [], "-", lw=1, color=LK.c("faint"), label="上一條")
            self.cut_line, = self.ax_cut.plot([], [], ".-", ms=3, lw=1, color=LK.c("plot1"), label="現在這條")
        else:
            self.ax = self.fig.add_subplot(111)
            self.ax_cut = None
        self.line, = self.ax.plot([], [], ".-", ms=3, lw=1)
        self.img = None
        self.cbar = None
        self._blank(self.BLANK)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self._draw_cost, self._draw_t0 = 0.0, None
        self.canvas.mpl_connect("draw_event", self._drawn)          # 量每次真的畫了多久（redraw_gap 用）
        cw = self.canvas.get_tk_widget()
        cw.grid(row=1, column=0, columnspan=4, sticky="nsew")
        # 拖曳視窗時圖不要每一次都重畫（一次要幾十 ms）：停下來 0.15 秒後才照新的大小畫一次
        self._resize_job = None
        self._resize_ev = None

        def later(ev):                       # v2.97.0：真的等拖曳停下來（每次都重新計時；以前拖很久時每 0.15 秒就畫一次）
            self._resize_ev = ev
            if self._resize_job is not None:
                try:
                    cw.after_cancel(self._resize_job)
                except tk.TclError:
                    pass
            self._resize_job = cw.after(200, self._resize_now)
        cw.bind("<Configure>", later)

        self.tpl.bind("<<ComboboxSelected>>", lambda e: self._template_changed())
        for w in (self.swp, self.after, self.fix_out) + ((self.slow,) if self.slow else ()):
            w.bind("<<ComboboxSelected>>", lambda e: (self._sync_choices(), self._changed()))
        for e in list(self.ent.values()) + [self.fix_val]:
            e.bind("<KeyRelease>", lambda ev: self._changed(), add="+")
            e.bind("<FocusOut>", lambda ev: self._changed(), add="+")
        self._fill_form(self.form)
        self._refresh_recipes()

    @staticmethod
    def _hint(f, row, short, full):
        """v2.99.0：灰色說明只佔一行，完整的在滑鼠提示（表單短一點，少捲動）。"""
        lab = ttk.Label(f, text=short, foreground=LK.c("muted"), cursor="question_arrow")
        lab.grid(row=row, column=0, columnspan=4, sticky="w")
        try:
            from ..gui.widgets import Tooltip
            Tooltip(lab, full)
        except Exception:
            _swallowed()
        lab._full = full
        return lab

    def _template_key(self):
        t = self.tpl.get()
        for k, d in self.T.items():
            if d["title"] == t:
                return k
        return next(iter(self.T))

    def _fill_form(self, fm):
        self.tpl.set(self.T.get(fm.get("template"), next(iter(self.T.values())))["title"])
        for k, e in self.ent.items():
            if k in fm:
                e.delete(0, "end")
                e.insert(0, str(fm.get(k, "")))
        self.twoway.set(bool(fm.get("twoway")))
        self.settle_temp.set(bool(fm.get("settle_temp")))
        self.after.set(AFTER.get(fm.get("after") or self._default_after(), "歸零"))
        self.fix_val.delete(0, "end")
        self.fix_val.insert(0, str(fm.get("fixed_value", "")))

    def _default_after(self):
        tpl = self._template_key()
        if self.dim == 1:
            return SW.TEMPLATES[tpl]["after"]
        return "zero" if "current" in SW.TEMPLATES2D[tpl]["fast"] else "stay"

    def _load_form(self):
        if self.dim == 2:
            d = {"template": "IV_B", "slow_start": "-5m", "slow_stop": "5m", "slow_points": 21, "start": "-1u", "stop": "1u",
                 "points": 101, "delay": 0.02, "settle": 0, "twoway": False, "settle_temp": False, "settle_tol": "2m",
                 "label": "", "folder": ""}
        else:
            d = {"template": "IV", "start": "-1u", "stop": "1u", "points": 101, "delay": 0.05, "twoway": False, "label": "",
                 "folder": "", "settle": 0, "settle_temp": False, "settle_tol": "2m"}
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                got = json.load(f)
            if isinstance(got, dict):
                d.update(got.get(self._form_key()) or {})
        except (OSError, ValueError):
            pass
        if not d.get("folder") and self.con.mode == "sim":
            d["folder"] = os.path.join(P.user_dir(), "模擬資料", "模擬樣品")
        return d

    def _form_key(self):
        return self.con.mode + ("_2d" if self.dim == 2 else "")

    def form_dict(self):
        fm = {k: e.get().strip() for k, e in self.ent.items()}
        fm.update(template=self._template_key(), twoway=self.twoway.get(), sweep=self.swp.get(),
                  after={v: k for k, v in AFTER.items()}.get(self.after.get(), ""), fixed_out=self.fix_out.get(),
                  fixed_value=self.fix_val.get().strip(), read=[k for k, v in self.read_vars.items() if v.get()])
        fm["settle_temp"] = self.settle_temp.get()
        if self.slow is not None:
            fm["slow"] = self.slow.get()
        return fm

    def save_form(self):
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                allf = json.load(f)
            if not isinstance(allf, dict):
                allf = {}
        except (OSError, ValueError):
            allf = {}
        allf[self._form_key()] = self.form_dict()
        try:
            with open(P.path(FORM_FILE), "w", encoding="utf-8") as f:
                json.dump(allf, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # ---------------- 配方 ----------------
    def _refresh_recipes(self):
        names = [n for n, r in sorted(load_recipes().items()) if int(r.get("dim", 1)) == self.dim]
        self.recipe["values"] = names
        if self.recipe.get() not in names:
            self.recipe.set("")
        return names

    def apply_recipe(self, name):
        r = load_recipes().get(name)
        if not r:
            return False
        fm = dict(self.form_dict(), **{k: v for k, v in r.items() if k in RECIPE_KEYS})
        self.form = fm
        self._fill_form(fm)
        self._sync_choices(force=True)
        for k, v in self.read_vars.items():
            v.set(k in (r.get("read") or []))
        if r.get("slow") and self.slow is not None and r["slow"] in self.slow["values"]:
            self.slow.set(r["slow"])
            self._sync_choices()
        if r.get("sweep") in self.swp["values"]:
            self.swp.set(r["sweep"])
        if r.get("fixed_out") in self.fix_out["values"]:
            self.fix_out.set(r["fixed_out"])
        self.recipe.set(name)
        self.con.say(f"套用配方「{name}」")
        self._changed()
        return True

    def ask_save_recipe(self, name=None):
        if name is None:
            from tkinter import simpledialog
            name = simpledialog.askstring("存成配方", "配方的名字（例如「IV ±1 μA 201 點」）：", parent=self.frame,
                                          initialvalue=self.recipe.get() or "")
        if not name:
            return None
        try:
            got = save_recipe(name, self.form_dict(), self.dim)
        except (ValueError, OSError) as e:
            self.con.say(f"✗ 存不了配方：{e}")
            return None
        self._refresh_recipes()
        self.recipe.set(name.strip())
        self.con.say(f"✓ 存成配方「{name.strip()}」（不含說明和資料夾）")
        return got

    def remove_recipe(self):
        name = self.recipe.get()
        if name and delete_recipe(name):
            self._refresh_recipes()
            self.con.say(f"已刪掉配方「{name}」")
            return True
        return False

    # ---------------- 選項 ----------------
    def _template_changed(self):
        self.after.set(AFTER[self._default_after()])
        self._sync_choices(force=True)
        self._changed()

    def _sync_choices(self, force=False):
        """引擎的輸出、讀值（從狀態來）→ 掃描（快軸）、慢軸、固定、記錄的選項。"""
        tpl = self._template_key()
        fake = {"outputs": self.outputs, "readings": self.readings}
        if self.dim == 2:
            slows = SW.axis_choices(fake, tpl, "slow")
            fasts = SW.axis_choices(fake, tpl, "fast")
            if list(self.slow["values"]) != slows or force:
                self.slow["values"] = slows
                if self.slow.get() not in slows:
                    want = self.form.get("slow")
                    self.slow.set(want if want in slows else (slows[0] if slows else ""))
            fasts = [n for n in fasts if n != self.slow.get()] or fasts
        else:
            fasts = SW.sweepable(fake, tpl)
        if list(self.swp["values"]) != fasts or force:
            self.swp["values"] = fasts
            if self.swp.get() not in fasts:
                want = self.form.get("sweep") if self.form.get("template") == tpl else None
                self.swp.set(want if want in fasts else (fasts[0] if fasts else ""))
        busy = {self.swp.get()} | ({self.slow.get()} if self.slow is not None else set())
        fix = [NO_FIX] + [n for n in self.outputs if n not in busy]
        if list(self.fix_out["values"]) != fix or force:
            self.fix_out["values"] = fix
            if self.fix_out.get() not in fix:
                want = self.form.get("fixed_out")
                self.fix_out.set(want if want in fix else NO_FIX)
        if set(self.read_vars) != set(self.readings) or force:
            for w in self.reads_box.winfo_children():
                w.destroy()
            keep = {k: v.get() for k, v in self.read_vars.items()}
            fresh = force or not keep
            if self.dim == 1:
                default = set(SW.default_reads(fake, tpl))
            else:
                want = SW.TEMPLATES2D[tpl]["read_unit"]
                default = {n for n, r in self.readings.items() if r.get("unit") == want or (want is None and r.get("unit") in ("V", "A"))}
            if not self.read_vars and self.form.get("read") and self.form.get("template") == tpl:
                default = set(self.form["read"])                    # 第一次：上次記住的
            self.read_vars = {}
            for k in self.readings:
                v = tk.BooleanVar(value=(k in default) if fresh else keep.get(k, False))
                self.read_vars[k] = v
                ttk.Checkbutton(self.reads_box, text=f"{k}（{self.readings[k].get('unit', '')}）", variable=v,
                                command=self._changed).pack(side="left", padx=(0, 6))

    def fixed_values(self):
        fo = self.fix_out.get()
        if not fo or fo == NO_FIX:
            return None, []
        try:
            vals = _nums(self.fix_val.get())
        except ValueError:
            raise ValueError(f"固定的 {fo} 值不是數字：{self.fix_val.get()}")
        if not vals:
            raise ValueError(f"固定的 {fo} 要填值（或選「{NO_FIX}」）")
        return fo, vals

    def spec(self):
        """表單 → spec（數字可以寫 1u、2e-6、5m）。固定值有好幾個時用第一個（排隊用 specs()）。格式錯誤丟 ValueError。"""
        out = {"template": self._template_key(), "sweep": self.swp.get(), "twoway": self.twoway.get(),
               "after": {v: k for k, v in AFTER.items()}.get(self.after.get(), ""),
               "read": [k for k, v in self.read_vars.items() if v.get()],
               "label": self.ent["label"].get().strip(), "folder": self.ent["folder"].get().strip(),
               "new_db": self.new_db.get()}
        nums = [("start", "起點"), ("stop", "終點"), ("delay", "每點等"), ("settle", "先等"), ("settle_tol", "溫度穩定範圍")]
        ints = [("points", "點數")]
        out["settle_temp"] = self.settle_temp.get()
        if self.dim == 2:
            out["slow"] = self.slow.get()
            nums += [("slow_start", "慢軸起點"), ("slow_stop", "慢軸終點")]
            ints += [("slow_points", "慢軸點數")]
        for k, t in nums:
            if k in ("settle", "settle_tol") and not self.ent[k].get().strip():
                out[k] = 0.0 if k == "settle" else 0.002
                continue
            try:
                out[k] = _num(self.ent[k].get())
            except ValueError:
                raise ValueError(f"「{t}」不是數字：{self.ent[k].get()}")
        for k, t in ints:
            try:
                out[k] = int(float(self.ent[k].get()))
            except ValueError:
                raise ValueError(f"「{t}」要是整數：{self.ent[k].get()}")
        fo, vals = self.fixed_values()
        if fo:
            out["fixed"] = {fo: vals[0]}
        return out

    def specs(self):
        """排隊用：固定值有幾個就幾個 spec。"""
        sp = self.spec()
        _fo, vals = self.fixed_values()
        return SW.expand_fixed(sp, vals)

    def pick_folder(self):
        d = filedialog.askdirectory(parent=self.frame, title="選樣品資料夾（.db 放這裡，同 notebook 的資料夾）",
                                    initialdir=self.ent["folder"].get() or None)
        if d:
            self.ent["folder"].delete(0, "end")
            self.ent["folder"].insert(0, os.path.normpath(d))
            self._changed()

    # ---------------- 預估（背景問引擎）----------------
    def _changed(self):
        if self._plan_job is not None:
            try:
                self.frame.after_cancel(self._plan_job)
            except tk.TclError:
                pass
        self._plan_job = self.frame.after(500, self.request_plan)

    def request_plan(self):
        self._plan_job = None
        try:
            spec = self.spec()
            n_more = max(len(self.fixed_values()[1]) - 1, 0)
        except ValueError as e:
            self.show_plan(self._plan_seq, False, str(e))
            return
        cl = self.con.client
        if not cl:
            return
        self._plan_seq += 1
        seq = self._plan_seq
        dim = self.dim

        echo = self.range_text(spec)

        def work():
            try:
                r = cl.call("plan", spec=spec, confirm=True)
                pl = dict(r.get("plan"), more=n_more, echo=echo) if r.get("ok") else r.get("error")
                self.con.q.put(("plan", (seq, bool(r.get("ok")), pl, dim)))
            except Exception as e:                        # 連不到引擎：寫出來就好
                self.con.q.put(("plan", (seq, False, f"連不到量測引擎：{e}", dim)))
        threading.Thread(target=work, daemon=True).start()

    def range_text(self, spec):
        """按開始之前，把要掃的範圍連單位寫出來（v2.148.0）：「I：−1 μA → 1 μA，每步 20 nA」。
        數字是照表單算的（1u、5m 這種寫法換成讀得懂的樣子），打錯一個字母在這裡就看得出來。"""
        from .gui import fmt_si

        def unit(name):
            return (self.outputs.get(name) or {}).get("unit", "")

        def axis(name, a, b, n, each="每步"):
            u = unit(name)
            step = abs(float(b) - float(a)) / max(int(n) - 1, 1)
            return f"{name}：{fmt_si(a, u)} → {fmt_si(b, u)}，{each} {fmt_si(step, u)}"
        try:
            parts = []
            if spec.get("slow"):
                parts.append(axis(spec["slow"], spec["slow_start"], spec["slow_stop"], spec["slow_points"], "每條差")
                             + f"（{int(spec['slow_points'])} 條）")
            parts.append(axis(spec["sweep"], spec["start"], spec["stop"], spec["points"]) + ("，來回" if spec.get("twoway") else ""))
            for n, v in (spec.get("fixed") or {}).items():
                parts.append(f"固定 {n} = {fmt_si(v, unit(n))}")
            return "；".join(parts)
        except (KeyError, TypeError, ValueError):
            return ""

    def show_plan(self, seq, ok, payload):
        if seq != self._plan_seq:                      # 舊的回答（後來又改了）不顯示
            return
        if ok:
            self.plan = payload
            more = payload.get("more") or 0
            shape = payload.get("shape")
            pts = f"{shape[0]} × {shape[1]} = {payload['points']}" if shape else str(payload["points"])
            echo = payload.get("echo") or ""
            self.plan_lab.configure(foreground=LK.c("ok"), text=(
                (echo + "\n" if echo else "")
                + f"共 {pts} 點，大約 {SW.fmt_seconds(payload['seconds'])}"
                + (f"（固定值還有 {more} 個：按「開始量測」會全部排隊依序量）" if more else "") + "\n"
                f"寫進 {os.path.basename(payload['db']) or '（還沒選資料夾）'}，run 名稱「{payload['name']}…」"))
        else:
            self.plan = None
            self.plan_lab.configure(foreground=LK.c("error"), text="✗ " + str(payload))

    # ---------------- 開始、排隊 ----------------
    def _send(self, cmd, spec, what):
        """送一個量測給引擎（大幅改變先問）。回傳引擎的回答或 None。"""
        r = self.con._call(cmd, spec=spec)
        if r and not r.get("ok") and r.get("need_confirm"):
            if self.con.ask("確認大幅改變", r["error"] + f"\n\n確定要{what}嗎？（一樣會走斜坡）"):
                r = self.con._call(cmd, spec=spec, confirm=True)
            else:
                self.con.say("已取消")
                return None
        if r and not r.get("ok"):
            self.con.say("✗ " + r.get("error", "不能開始"))
            self.show_plan(self._plan_seq, False, r.get("error", "不能開始"))
            return None
        return r

    def start(self):
        try:
            specs = self.specs()
        except ValueError as e:
            self.con.say(f"✗ {e}")
            self.show_plan(self._plan_seq, False, str(e))
            return None
        if not self.con.before_real_action("開始量測"):
            return None
        if len(specs) > 1:                              # 固定值好幾個：全部排隊、馬上開始
            if not self.add_to_queue(specs=specs):
                return None
            r = self.con._call("queue_start")
            if r and not r.get("ok"):
                self.con.say("✗ " + r.get("error", "排隊開始不了"))
                return None
            self.save_form()
            return r
        r = self._send("sweep", specs[0], "開始")
        if r is None:
            return None
        self.save_form()
        self.result = None
        self._show_open(False)
        return r

    def add_to_queue(self, specs=None):
        try:
            specs = specs or self.specs()
        except ValueError as e:
            self.con.say(f"✗ {e}")
            self.show_plan(self._plan_seq, False, str(e))
            return 0
        if self.editing is not None:                     # 正在改排隊的一項：換掉那一項（固定值好幾個時只用第一個）
            qid = self.editing
            specs = [dict(specs[0], **self._edit_keep)]
            r = self.con._call("queue_update", id=qid, spec=specs[0])
            if r and not r.get("ok") and r.get("need_confirm"):
                if not self.con.ask("確認大幅改變", r["error"] + "\n\n確定要這樣改嗎？（一樣會走斜坡）"):
                    return 0
                r = self.con._call("queue_update", id=qid, spec=specs[0], confirm=True)
            if not r or not r.get("ok"):
                self.con.say("✗ " + ((r or {}).get("error") or "改不了"))
                return 0
            self.cancel_edit()
            self._queue_shown = None
            self.con.say(f"✔ 排隊 #{qid} 改好了")
            return 1
        n = 0
        for sp in specs:
            if self._send("enqueue", sp, "排進去") is None:
                break
            n += 1
        if n:
            self.save_form()
            self.con.say(f"＋ 排了 {n} 個量測")
        return n

    # ---------------- 收起來的區塊（v2.99.0）----------------
    def _pref(self, key):
        try:
            from .gui import ui_prefs
            return ui_prefs().get(key)
        except Exception:
            return None

    def _set_pref(self, key, value):
        try:
            from .gui import save_ui_prefs
            save_ui_prefs(**{key: value})
        except Exception:
            _swallowed()

    def _show_queue_section(self):
        n = len(self._queue_items()) if hasattr(self, "_qrows") else 0
        self.q_head.configure(text=("▾ " if self._q_open else "▸ ") + "排隊（一個做完自動接下一個）"
                              + (f"　{n} 個在排" if n else "") + ("" if self._q_open else "　點一下展開"))
        if self._q_open:
            self.q_body.grid()
        else:
            self.q_body.grid_remove()

    def toggle_queue_section(self):
        self._q_open = not self._q_open
        self._set_pref("queue_closed", not self._q_open)
        self._show_queue_section()
        return self._q_open

    def show_queue(self):
        """v2.169.0：一次排好一整串之後，把排隊那一段打開、捲到看得到的地方（不改使用者「收起來」的設定）。"""
        if not self._q_open:
            self._q_open = True
            self._show_queue_section()
        body, cv = self.scroll.body, self.scroll.canvas
        body.update_idletasks()
        cv.yview_moveto(max(0.0, (self.q_head.winfo_rooty() - body.winfo_rooty() - 4) / max(1, body.winfo_height())))

    # ---------------- 排隊：拖曳、修改、批次（v2.94.0）----------------
    def open_pairs(self):
        """「每個溫度量正、負兩張」小視窗（pair_ui）。快軸要是電流。"""
        if "current" not in SW.TEMPLATES2D[self._template_key()]["fast"]:
            self.con.say("✗ 「每個溫度量正、負兩張」要快軸是電流：範本先選「IV vs 磁場」或「IV vs 閘極」")
            return None
        if not self.outputs:
            self.con.say("✗ 量測引擎還沒準備好，等一下再按")
            return None
        from .pair_ui import PairDialog
        self.pairs = PairDialog(self)
        return self.pairs

    def open_square(self, qid=None, spec=None):
        """「方波」小視窗（square_ui）；qid、spec：改排隊裡的那一項。"""
        if not self.outputs:
            self.con.say("✗ 量測引擎還沒準備好，等一下再按")
            return None
        from .square_ui import SquareDialog
        self.square = SquareDialog(self, qid, spec)
        return self.square

    def _queue_items(self):
        return [x for kind, x in self._qrows if kind == "q"]

    def _q_index(self, row):
        """listbox 的第 row 列 → 排隊裡的第幾個（做完的列 → None）。"""
        if 0 <= row < len(self._qrows) and self._qrows[row][0] == "q":
            return sum(1 for kind, _x in self._qrows[:row] if kind == "q")
        return None

    def _q_press(self, e):
        row = self.qlist.nearest(e.y)
        self._drag = (row, row) if self._q_index(row) is not None else None

    def _q_motion(self, e):
        if self._drag is None:
            return
        row = self.qlist.nearest(e.y)
        if self._q_index(row) is None or row == self._drag[1]:
            return
        a = self._drag[1]                                 # 畫面上先換位置（放開才告訴引擎）
        txt = self.qlist.get(a)
        self.qlist.delete(a)
        self.qlist.insert(row, txt)
        self._qrows.insert(row, self._qrows.pop(a))
        self.qlist.selection_clear(0, "end")
        self.qlist.selection_set(row)
        self._drag = (self._drag[0], row)

    def _q_release(self, e):
        d, self._drag = self._drag, None
        if d is None or d[0] == d[1]:
            return None
        return self.move_queued(self._qrows[d[1]][1]["id"], self._q_index(d[1]))

    def move_queued(self, qid, index):
        r = self.con._call("queue_move", id=qid, index=index)
        self._queue_shown = None                          # 照引擎的順序重畫
        return r

    def edit_queued(self, qid=None):
        """點兩下排隊的一項：內容放回表單，「＋ 加到排隊」變成「✔ 更新排隊 #N」。"""
        if qid is None:
            sel = self.qlist.curselection()
            k = self._q_index(sel[0]) if sel else None
            items = self._queue_items()
            if k is None or k >= len(items):
                return None
            qid = items[k]["id"]
        r = self.con._call("queue_get", id=qid)
        got = (r or {}).get("items") or []
        if not got:
            self.con.say(f"✗ 排隊 #{qid} 已經不在了（可能開始量了）")
            return None
        spec = got[0]["spec"]
        if int(got[0].get("dim") or 1) != self.dim:
            self.con.say(f"排隊 #{qid} 是 {got[0].get('dim')}D：到「{got[0].get('dim')}D 量測」分頁改")
            return None
        if spec.get("template") == "square":                  # 方波有自己的小視窗
            return self.open_square(qid, spec) and spec
        self.fill_spec(spec)
        self.editing = qid
        self._edit_keep = {k: spec[k] for k in ("wait_T", "wait_tol", "wait_max") if k in spec}
        self.btn_add.configure(text=f"✔ 更新排隊 #{qid}")
        self.btn_cancel_edit.grid()
        self.con.say(f"正在改排隊 #{qid}：改好按「✔ 更新排隊 #{qid}」" + (f"（照樣先等樣品到 {SW.fmt_T(spec['wait_T'])}）" if spec.get("wait_T") else ""))
        return spec

    def cancel_edit(self):
        self.editing, self._edit_keep = None, {}
        self.btn_add.configure(text="＋ 加到排隊")
        self.btn_cancel_edit.grid_remove()

    def fill_spec(self, spec):
        """spec（數字）→ 表單。"""
        fm = dict(self.form_dict())
        for k in ("start", "stop", "points", "delay", "slow_start", "slow_stop", "slow_points", "settle", "settle_tol", "label",
                  "folder"):
            if k in spec and k in self.ent:
                fm[k] = f"{spec[k]:g}" if isinstance(spec[k], float) else spec[k]
        fm.update(template=spec.get("template"), twoway=bool(spec.get("twoway")), after=spec.get("after"),
                  settle_temp=bool(spec.get("settle_temp")),
                  sweep=spec.get("sweep"), slow=spec.get("slow"), read=list(spec.get("read") or []))
        fixed = spec.get("fixed") or {}
        if fixed:
            fo, fv = next(iter(fixed.items()))
            fm.update(fixed_out=fo, fixed_value=f"{fv:g}")
        else:
            fm.update(fixed_out=NO_FIX, fixed_value="")
        self.form = fm
        self._fill_form(fm)
        self._sync_choices(force=True)
        for k, v in self.read_vars.items():
            v.set(k in fm["read"])
        if self.slow is not None and fm.get("slow") in self.slow["values"]:
            self.slow.set(fm["slow"])
            self._sync_choices()
        if fm.get("sweep") in self.swp["values"]:
            self.swp.set(fm["sweep"])
        self.fix_out.set(fm["fixed_out"] if fm["fixed_out"] in self.fix_out["values"] else NO_FIX)
        self.new_db.set(bool(spec.get("new_db")))
        self._changed()

    def clear_queue(self):
        r = self.con._call("unqueue")
        if self.editing is not None:
            self.cancel_edit()
        return r

    def _refresh_batches(self):
        names = sorted(load_batches())
        self.batch["values"] = names
        if self.batch.get() not in names:
            self.batch.set(names[0] if names else "")
        return names

    def ask_save_batch(self, name=None):
        r = self.con._call("queue_get")
        specs = [x["spec"] for x in (r or {}).get("items") or []]
        if not specs:
            self.con.say("排隊是空的：先「＋ 加到排隊」幾個，再存成批次")
            return None
        if name is None:
            from tkinter import simpledialog
            name = simpledialog.askstring("存成批次", f"這一串排隊（{len(specs)} 個）存成批次的名字：",
                                          parent=self.frame, initialvalue=self.batch.get() or "")
        if not name:
            return None
        try:
            got = save_batch(name, specs)
        except (ValueError, OSError) as e:
            self.con.say(f"✗ 存不了批次：{e}")
            return None
        self._refresh_batches()
        self.batch.set(name.strip())
        self.con.say(f"✓ 存成批次「{name.strip()}」（{len(specs)} 個；不含樣品資料夾）")
        return got

    def load_batch(self, name=None):
        """批次排進去：每一項用表單現在的樣品資料夾（一樣先檢查上限）。"""
        name = name or self.batch.get()
        b = load_batches().get(name)
        if not b:
            self.con.say("先選一個批次")
            return 0
        folder = self.ent["folder"].get().strip()
        n = 0
        for sp in b["items"]:
            if self._send("enqueue", dict(sp, folder=folder, new_db=False), "排進去") is None:
                break
            n += 1
        self.con.say(f"＋ 批次「{name}」排了 {n} / {len(b['items'])} 個" + ("" if n == len(b["items"]) else "（後面的沒排）"))
        return n

    def remove_batch(self):
        name = self.batch.get()
        if name and delete_batch(name):
            self._refresh_batches()
            self.con.say(f"已刪掉批次「{name}」")
            return True
        return False

    # ---------------- 配方匯出／匯入（v2.94.0）----------------
    def export_dialog(self, path=None):
        if path is None:
            path = filedialog.asksaveasfilename(parent=self.frame, title="匯出量測配方", defaultextension=".json",
                                                initialfile=f"量測配方_{time.strftime('%Y%m%d')}.json",
                                                filetypes=[("量測配方", "*.json")])
        if not path:
            return None
        try:
            nr, nb = export_recipes(path)
        except OSError as e:
            self.con.say(f"✗ 匯出不了：{e}")
            return None
        self.con.say(f"✓ 匯出 {nr} 個配方、{nb} 個批次 → {os.path.basename(path)}")
        return nr, nb

    def import_dialog(self, path=None):
        if path is None:
            path = filedialog.askopenfilename(parent=self.frame, title="匯入量測配方",
                                              filetypes=[("量測配方", "*.json"), ("全部", "*.*")])
        if not path:
            return None
        try:
            got = import_recipes(path)
        except (OSError, ValueError) as e:
            self.con.say(f"✗ 匯入不了：{e}")
            return None
        for p in list((getattr(self.con, "panels", None) or {}).values()) or [self]:   # 1D、2D 分頁的下拉選單都更新
            p._refresh_recipes()
            p._refresh_batches()
        self.con.say(f"✓ 匯入 {len(got[0])} 個配方、{len(got[1])} 個批次" + ("（同名的改成「…（匯入 2）」）"
                                                                         if any("（匯入" in n for n in got[0] + got[1]) else ""))
        return got

    def toggle_queue(self):
        st = self.con.status or {}
        if st.get("queue_on"):
            return self.con._call("queue_pause")
        if not self.con.before_real_action("開始排隊"):
            return None
        r = self.con._call("queue_start")
        if r and not r.get("ok"):
            self.con.say("✗ " + r.get("error", "排隊開始不了"))
        return r

    def remove_queued(self):
        sel = self.qlist.curselection()
        k = self._q_index(sel[0]) if sel else None
        items = self._queue_items()
        if k is None or k >= len(items):
            return None
        if self.editing == items[k]["id"]:
            self.cancel_edit()
        return self.con._call("unqueue", id=items[k]["id"])

    # ---------------- 狀態、資料 ----------------
    def apply_status(self, st):
        outs, rds = st.get("outputs") or {}, st.get("readings") or {}
        new_o = {n: {"kind": d.get("kind"), "unit": d.get("unit", "")} for n, d in outs.items()}
        new_r = {n: {"unit": d.get("unit", "")} for n, d in rds.items()}
        self.limits = {n: dict(d) for n, d in outs.items()}
        if new_o != self.outputs or new_r != self.readings:
            first = not self.outputs
            self.outputs, self.readings = new_o, new_r
            self._sync_choices(force=first)
            if first:
                self._changed()
        measuring = st.get("state") == "measuring"
        busy = st.get("state") in ("ramping", "measuring", "stopping")
        self.btn_go.state(["disabled"] if busy else ["!disabled"])
        self.btn_halt.state(["!disabled"] if measuring else ["disabled"])
        job = st.get("job") or {}
        mine = int(self.meta.get("dim") or 1) == self.dim
        res = st.get("result")
        running = bool(measuring and job.get("steps") and mine)
        if running:
            done, n = job.get("done", 0), max(job["steps"], 1)
            self.prog["value"] = 100.0 * done / n
            left = max(0.0, job.get("seconds", 0) - (time.time() - job.get("t0", time.time())))
            ph = self.con.phase_text(st) if hasattr(self.con, "phase_text") else ""
            if ph and not done:                           # v2.148.0：還在走到起點（以前只寫「第 0 點」，看不出在做什麼）
                txt = f"{ph}，到了就開始量（共 {n} 點，全部還要約 {SW.fmt_seconds(left)}）"
            else:
                txt = f"量測中：第 {done} / {n} 點，還要約 {SW.fmt_seconds(left)}" + (f"（{ph}）" if ph else "")
        else:
            self.prog["value"] = 100 if res and not res.get("aborted") and int(res.get("dim", 1)) == self.dim else 0
            txt = ""
        if running != bool(self.prog.winfo_manager()):
            (self.prog.grid if running else self.prog.grid_remove)()
        cb = getattr(self.con, "on_activity", None)      # v2.115.0：分析頁的動態島也看得到量到第幾點（只是顯示，不碰引擎）
        if cb is not None and mine:
            try:
                wait_T = (job.get("wait") or {}).get("T")
                cb((f"等樣品到 {SW.fmt_T(wait_T)}" if wait_T else f"量測中 {job.get('done', 0)}/{max(job['steps'], 1)}", job.get("done", 0) / max(job["steps"], 1))
                   if measuring and job.get("steps") else None)
            except Exception:
                _swallowed()
        if res and not measuring and int(res.get("dim", 1)) == self.dim:
            self.result = res
            ok = res.get("run_id") is not None
            txt = (("⚠ 停在第 %d 點" % res.get("points", 0)) if res.get("aborted") else f"✓ 量完 {res.get('points', 0)} 點") \
                + (f"：run {res['run_id']}（{os.path.basename(res.get('db') or '')}）" if ok else "") \
                + (f"\n{res['error']}" if res.get("error") else "")
            if res.get("waves") is not None and not res.get("error"):      # 方波：量了幾個磁場、哪幾筆；沒量到的說去哪裡看
                txt = ("⚠ 停在一半：" if res.get("aborted") else "✓ " if res["waves"] == res.get("fields") else "⚠ ") + f"方波 {res.get('fields')} 個磁場量了 {res['waves']} 個" \
                    + (f"：run {'、'.join(map(str, res['runs']))}" if res["waves"] else "（只有 IV）") + ("" if res["waves"] == res.get("fields") or res.get("aborted") else "。為什麼沒量：看下面紀錄的 ✗")
            self._show_open(ok)
        if self.prog_lab.cget("text") != txt:
            self.prog_lab.configure(text=txt)
        if bool(txt) != bool(self.prog_lab.winfo_manager()):
            (self.prog_lab.grid if txt else self.prog_lab.grid_remove)()
        q = st.get("queue") or []
        done = (st.get("queue_done") or [])[-5:]
        starts = self.queue_starts(st) if (st.get("queue_on") or st.get("state") == "measuring") else []
        shown = (tuple((x["id"], x["name"]) for x in q), bool(st.get("queue_on")),
                 tuple((x.get("id"), x.get("run_id")) for x in done),
                 tuple(self.fmt_clock(t) for t in starts))             # v2.108.0：每一項預計幾點開始（分鐘變了才重畫）
        if shown != self._queue_shown and self._drag is None:     # 拖曳中不要重畫
            self._queue_shown = shown
            keep = self.qlist.curselection()
            self.qlist.delete(0, "end")
            self._qrows = []
            for x in done:                                   # 做完的（灰色，標 run 編號）
                rid = x.get("run_id")
                tag = ("⚠ " if x.get("aborted") else "✓ ") + (f"run {rid}" if rid is not None else "沒有寫進 .db")
                if x.get("run_id_back") is not None:
                    tag += f"＋{x['run_id_back']}"
                self.qlist.insert("end", f"{tag} · {x.get('name') or ''}")
                self.qlist.itemconfigure("end", foreground=LK.c("error") if x.get("aborted") else LK.c("faint"))
                self._qrows.append(("done", x))
            for k, x in enumerate(q, start=1):
                self.qlist.insert("end", f"{k}. {'2D ' if x.get('dim') == 2 else ''}{x['name']}"
                                         f"（{x['points']} 點，約 {SW.fmt_seconds(x['seconds'])}）"
                                  + (f"　{'最快 ' if self.waits_temp(q[:k]) else ''}{self.fmt_clock(starts[k - 1])} 開始" if k - 1 < len(starts) else "")
                                  + ("　✎" if x["id"] == self.editing else ""))
                self._qrows.append(("q", x))
            if keep and keep[0] < len(self._qrows):
                self.qlist.selection_set(keep[0])
            if q or done:
                self.qlist.see(len(done) if q else "end")
            self.btn_qrun.configure(text="⏸ 暫停排隊" if st.get("queue_on") else "▶ 開始排隊")
            self._show_queue_section()
            if self.editing is not None and self.editing not in {x["id"] for x in q}:
                self.cancel_edit()                            # 改到一半那一項開始量了（或被移除）
                self.con.say("要改的那一項已經開始量了（或被移除），沒有改")
        qt = self.queue_text(st)                              # 預計幾點做完：每次狀態更新都重算（文字一樣就不動）
        if self.q_lab.cget("text") != qt:
            self.q_lab.configure(text=qt)

    @staticmethod
    def queue_eta(st, now=None):
        """(剩下的秒數, 預計做完的時間)：正在量的剩下多少＋排隊的全部。沒有東西 → (0, None)。"""
        now = time.time() if now is None else now
        q = st.get("queue") or []
        left = sum(float(x.get("seconds") or 0) for x in q)
        job = st.get("job") or {}
        if st.get("state") == "measuring" and job.get("seconds"):
            left += max(0.0, float(job["seconds"]) - (now - float(job.get("t0") or now)))
        if left <= 0:
            return 0.0, None
        return left, now + left

    @staticmethod
    def queue_starts(st, now=None):
        """排隊每一項預計開始的時間：現在＋正在量的剩下多少，再一項一項加上去（估計值，不含換項目之間的斜坡）。"""
        now = time.time() if now is None else now
        t = now
        job = st.get("job") or {}
        if st.get("state") == "measuring" and job.get("seconds"):
            t += max(0.0, float(job["seconds"]) - (now - float(job.get("t0") or now)))
        out = []
        for x in st.get("queue") or []:
            out.append(t)
            t += float(x.get("seconds") or 0)
        return out

    @staticmethod
    def waits_temp(items):
        """這幾項裡有沒有「先等樣品到幾 K」的（v2.169.0）：等多久算不出來，時間只能說「最快」。"""
        return any(x.get("wait_T") is not None for x in items)

    @staticmethod
    def fmt_clock(t, now=None):
        """幾點做完：今天 → 「16:45」，明天以後 → 「12/22 03:10」。"""
        now = time.time() if now is None else now
        a, b = time.localtime(t), time.localtime(now)
        return time.strftime("%H:%M", a) if a[:3] == b[:3] else time.strftime("%m/%d %H:%M", a)

    def queue_text(self, st, now=None):
        q = st.get("queue") or []
        if not q:
            return "排隊是空的" + ("　· 排隊進行中" if st.get("queue_on") else "")
        left, end = self.queue_eta(st, now)
        total = sum(float(x.get("seconds") or 0) for x in q)
        wait = self.waits_temp(q)
        return (f"{len(q)} 個，約 {SW.fmt_seconds(total)}" + ("（不含等溫度）" if wait else "")
                + (f"，{'最快' if wait else '預計'} {self.fmt_clock(end, now)} 做完" if end else "")
                + ("　· 排隊進行中" if st.get("queue_on") else ""))

    def _show_open(self, ok):
        """「📈 在分析頁打開」：有量完的 run 才出現（平常不佔位置）。"""
        self.btn_open.state(["!disabled"] if ok else ["disabled"])
        if bool(ok) != bool(self.btn_open.winfo_manager()):
            (self.btn_open.grid if ok else self.btn_open.grid_remove)()

    def add_data(self, d):
        if not d or int(d.get("dim", 1)) != self.dim:
            return
        key = (d.get("db"), d.get("name"), d.get("run_id"), d.get("template"))
        if d.get("since", 0) == 0 or key != self.meta.get("key"):
            self.xs, self.ss, self.ds, self.ys = [], [], [], {k: [] for k in d.get("ys") or {}}
            self.meta = {"key": key, "run_id": d.get("run_id"), "xname": d.get("xname"), "xunit": d.get("xunit"),
                         "yunits": d.get("yunits") or {}, "twoway": bool(d.get("twoway")),
                         "run_id_back": d.get("run_id_back"),
                         "name": d.get("name"), "dim": d.get("dim", 1), "shape": d.get("shape"),
                         "slow_values": d.get("slow_values"), "sname": d.get("sname"), "sunit": d.get("sunit")}
            self._cut_leg = False
            names = list(d.get("ys") or {})
            self.ysel["values"] = names
            if self.ysel.get() not in names:
                self.ysel.set(names[0] if names else "")
        if d.get("run_id_back") is not None:
            self.meta["run_id_back"] = d.get("run_id_back")
        nx = len(d.get("x") or [])
        self.xs += d.get("x") or []
        self.ss += d.get("s") or []
        dd = list(d.get("d") or [])
        self.ds += dd + [1] * (nx - len(dd))            # 舊的引擎沒有 d：都當去程
        for k, v in (d.get("ys") or {}).items():
            self.ys.setdefault(k, []).extend(v)
        self.redraw()

    def _dir(self, yk=None, back=False):
        """2D 來回：只取去程（或回程）的點 (xs, ys)；不是來回 → 全部。"""
        ys = self.ys.get(yk or self.ysel.get()) or []
        n = min(len(ys), len(self.xs))
        ds = getattr(self, "ds", None) or []
        if not self.meta.get("twoway") or len(ds) < n:
            return (list(self.xs[:n]), list(ys[:n])) if not back else ([], [])
        want = -1 if back else 1
        idx = [i for i in range(n) if ds[i] == want]
        return [self.xs[i] for i in idx], [ys[i] for i in idx]

    def grid(self, yk=None):
        """2D：目前收到的點排成 (慢軸點數, 快軸點數)，還沒量到的是 NaN。來回：只排去程（回程在另一個 run）。"""
        import numpy as np
        shape = self.meta.get("shape") or [1, max(len(self.xs), 1)]
        ns, nf = int(shape[0]), int(shape[1])
        z = np.full(ns * nf, np.nan)
        _xs, ys = self._dir(yk)
        n = min(len(ys), ns * nf)
        z[:n] = ys[:n]
        return z.reshape(ns, nf)

    BLANK = "還沒有資料\n設定好按「開始量測」，量的時候會即時畫在這裡"

    def _blank(self, text):
        """還沒有資料：座標軸先收起來，中間寫怎麼開始（v2.166.0；以前是 −0.04～0.04 的空格子，看不出是壞掉還是還沒量）。text 空的 = 有資料了，照常畫。"""
        on = bool(text)
        for a in (self.ax, self.ax_cut, self.cbar.ax if self.cbar is not None else None):
            if a is not None and a.get_visible() == on:
                a.set_visible(not on)
        t = self.__dict__.get("_blank_txt")
        if t is None:
            if not on:
                return
            t = self._blank_txt = self.fig.text(0.5, 0.5, "", ha="center", va="center", fontsize=10, color=LK.c("muted"), linespacing=1.6)
            t.set_in_layout(False)
        t.set_text(text or "")
        t.set_visible(on)

    @staticmethod
    def redraw_gap(cost):
        """兩次重畫至少隔多久（秒）：上一次畫了 cost 秒 → 隔 cost × REDRAW_SHARE，最少 REDRAW_S、最多 REDRAW_MAX。
        小圖（幾十 ms）照舊每 0.3 秒；大的色圖一次零點幾秒，隔久一點，量測中按按鈕、切分頁才不會一頓一頓。"""
        try:
            cost = float(cost or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        return min(max(REDRAW_S, cost * REDRAW_SHARE), REDRAW_MAX)

    def _drawn(self, _event=None):
        t0 = getattr(self, "_draw_t0", None)
        if t0 is not None:
            self._draw_cost = time.perf_counter() - t0
            self._draw_t0 = None

    def redraw(self, force=False):
        now = time.time()
        gap = self.redraw_gap(getattr(self, "_draw_cost", 0.0))
        if not force and now - self._last_draw < gap:                 # 太常重畫會卡（v2.148.0：間隔跟著上一次畫了多久）
            if self._draw_job is None:
                wait = max(gap - (now - self._last_draw), 0.05)
                self._draw_job = self.frame.after(int(wait * 1000), self._late_draw)
            return
        self._last_draw = now
        self._draw_t0 = time.perf_counter()
        yk = self.ysel.get()
        m = self.meta
        yu = (m.get("yunits") or {}).get(yk, "")
        if not self.xs:                                               # 還沒有點：不畫空的格子
            self._blank("等第一個點…" if m.get("name") or m.get("run_id") is not None else self.BLANK)
            self.canvas.draw_idle()
            return
        self._blank("")
        if self.dim == 2:
            self._draw_map(yk, yu)
        else:
            ys = self.ys.get(yk) or []
            n = min(len(self.xs), len(ys))
            self.line.set_data(self.xs[:n], ys[:n])
            self.line.set_color(self.hue(yk, self.xs[:n], m.get("xunit")))
            self.ax.relim()
            self.ax.autoscale_view()
            self.eng_axis(self.ax.yaxis, yu, yk)                 # v2.112.0：刻度寫 2 µA、4 mV（跟分析頁一樣好讀），不再是 1e-6
        self.eng_axis(self.ax.xaxis, m.get("xunit", ""), m.get("xname") or "")
        self.ax.set_title(self.title(), fontsize=9)
        self.canvas.draw_idle()

    @staticmethod
    def hue(yk, xs, unit):
        """即時那條線的顏色：只掃正的電流 = +I 的顏色、只掃負的 = −I 的（和分析頁同一套，core/hues.py）；兩邊都掃、不是電流 → 主題的。"""
        side = {"V_plus": 1, "V_minus": -1}.get(yk, 0)
        if not side and unit == "A" and xs:
            lo, hi = min(xs), max(xs)
            side = 1 if lo >= 0 < hi else -1 if hi <= 0 > lo else 0
        return LK.sign(side) if side else LK.c("plot1")

    @staticmethod
    def eng_axis(axis, unit, name=None):
        """刻度用工程記號加單位（plotaxis.eng_axis）。"""
        eng_axis(axis, unit, name)

    def title(self):
        """「run 12 · 名稱」（v2.92.1，使用者：每一筆量測的數據標題都要標第幾個 run）。"""
        m = self.meta
        name = m.get("name") or ""
        rid = m.get("run_id")
        t = (f"run {rid} · {name}" if name else f"run {rid}") if rid is not None else name
        if m.get("run_id_back") is not None:
            t += f"（回程 run {m['run_id_back']}）"
        return t

    def last_line(self, yk=None):
        """2D：正在量的那一條：(慢軸的值, 第幾條, xs, ys, 第二條 xs, 第二條 ys)；還沒有點 → None。
        第二條：一般是上一條；來回時是同一條的回程（看遲滯）。"""
        shape = self.meta.get("shape")
        fx, fy = self._dir(yk)
        if not shape or not fy:
            return None
        nf = int(shape[1])
        n = len(fy)
        j = (n - 1) // nf
        a = j * nf
        sv = (self.meta.get("slow_values") or [None] * int(shape[0]))[j] if j < int(shape[0]) else None
        if self.meta.get("twoway"):
            bx, by = self._dir(yk, back=True)
            second = (bx[a:a + nf], by[a:a + nf])
        else:
            second = (fx[a - nf:a], fy[a - nf:a]) if j else ([], [])
        return sv, j, fx[a:n], fy[a:n], list(second[0]), list(second[1])

    @staticmethod
    def deriv(x, y):
        """數值微分 dy/dx（同一條掃描；dx = 0 的點 → NaN）。點太少 → ([], [])。"""
        import numpy as np
        x, y = np.asarray(x, float), np.asarray(y, float)
        if len(x) < 3 or len(x) != len(y):
            return [], []
        dx, dy = np.gradient(x), np.gradient(y)
        with np.errstate(divide="ignore", invalid="ignore"):
            g = np.where(dx != 0, dy / np.where(dx != 0, dx, 1.0), np.nan)
        return list(x), list(g)

    @staticmethod
    def deriv_unit(yu, xu):
        from ..core.measurement import derivative_unit
        return derivative_unit(yu, xu)

    def _draw_map(self, yk, yu):
        import numpy as np
        m = self.meta
        z = self.grid(yk)
        sv = m.get("slow_values") or [0, 1]
        xs = list(self.xs[: z.shape[1]]) or [0, 1]
        x0, x1 = (xs[0], xs[-1]) if len(xs) > 1 else (xs[0] - 0.5, xs[0] + 0.5)
        s0, s1 = (sv[0], sv[-1]) if len(sv) > 1 else (sv[0] - 0.5, sv[0] + 0.5)
        fin = z[np.isfinite(z)]
        vmin, vmax = (float(fin.min()), float(fin.max())) if fin.size else (0.0, 1.0)
        if vmin == vmax:
            vmin, vmax = vmin - 1e-12, vmax + 1e-12
        if self.img is None or self.img.get_array().shape != z.shape:
            self.ax.clear()
            self.img = self.ax.imshow(z, origin="lower", aspect="auto", extent=(x0, x1, s0, s1), interpolation="nearest",
                                      cmap="viridis", vmin=vmin, vmax=vmax)
            self.ax.grid(False)                                          # 格線蓋在色圖上會看成資料的線（v2.146.0）
            if self.cbar is None:
                self.cbar = self.fig.colorbar(self.img, ax=self.ax)
            else:
                self.cbar.update_normal(self.img)
        else:
            self.img.set_data(z)
            self.img.set_extent((x0, x1, s0, s1))
            self.img.set_clim(vmin, vmax)
        if self.cbar is not None:
            self.eng_axis(self.cbar.ax.yaxis, yu if yk else "", yk or "")          # v2.114.0：色條和慢軸的刻度也用 µ、m（跟 1D 一樣）
        self.eng_axis(self.ax.yaxis, m.get("sunit") or "", m.get("sname") or "")
        last = self.last_line(yk)
        ac = self.ax_cut
        if ac is not None:
            if last is None:
                self.cut_line.set_data([], [])
                self.cut_prev.set_data([], [])
                ac.set_title("最後一條（還沒有資料）", fontsize=8)
            else:
                sv_, j, cx, cy, px, py = last
                dv = bool(self.cut_deriv.get())
                if dv:                                            # v2.94.0：切換成 dV/dI（看超導峰、MAR 的位置）
                    cx, cy = self.deriv(cx, cy)
                    px, py = self.deriv(px, py)
                self.cut_line.set_data(cx, cy)
                self.cut_prev.set_data(px, py)
                two = bool(m.get("twoway"))
                want = ("去程", "回程") if two else ("現在這條", "上一條")
                if self.cut_line.get_label() != want[0]:
                    self.cut_line.set_label(want[0])
                    self.cut_prev.set_label(want[1])
                    self.cut_prev.set_color(LK.c("plot2") if two else LK.c("faint"))
                    self._cut_leg = False
                ns = int((m.get("shape") or [0])[0])
                from .gui import fmt_si
                svt = f"{m.get('sname') or ''} = {fmt_si(sv_, m.get('sunit') or '')}" if sv_ is not None else ""      # 和旁邊的軸同一種寫法（5 mT，不是 0.005 T）
                ac.set_title(f"最後一條{'（dV/dI）' if dv else ''}：{svt}（第 {j + 1} / {ns} 條，{len(last[2])} 點）",
                             fontsize=8)
                if px and not getattr(self, "_cut_leg", False):
                    ac.legend(fontsize=7, loc="best")
                    self._cut_leg = True
            self.eng_axis(ac.xaxis, m.get("xunit", ""), m.get("xname") or "")          # 以前這張還是 1e-6、+1e3 那種寫法（v2.146.0）
            if self.cut_deriv.get() and yk:
                self.eng_axis(ac.yaxis, self.deriv_unit(yu, m.get("xunit", "")), f"d{yk}/d{m.get('xname', '')}")
            else:
                self.eng_axis(ac.yaxis, yu if yk else "", yk or "")
            ac.xaxis.label.set_size(8)
            ac.yaxis.label.set_size(8)
            ac.tick_params(labelsize=7)
            ac.relim()
            ac.set_autoscaley_on(True)
            ac.autoscale_view()
            lo, hi = ac.get_ylim()
            if min_span(lo, hi) != (lo, hi):
                ac.set_ylim(*min_span(lo, hi), auto=True)                  # auto=True：之後的資料照樣自動調範圍

    def _resize_now(self):
        self._resize_job = None
        ev = self._resize_ev
        if ev is not None:
            try:
                self.canvas.resize(ev)
            except tk.TclError:
                pass

    def _late_draw(self):
        self._draw_job = None
        self.redraw(force=True)

    def open_result(self):
        res = self.result or {}
        if not res.get("db") or res.get("run_id") is None:
            self.con.say("還沒有量完的 run")
            return False
        return self.con.open_in_analysis(res["db"], res.get("runs") or res["run_id"])      # 方波：每個磁場一筆，一起選
