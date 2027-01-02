"""分析功能登錄（介面與 Jupyter 共用）。

每個功能 = 一個函式 + 參數清單 + 支援的量測模式。
把檔案放進 lta/analysis1d/ 或 lta/analysis2d/ 就會自動被載入（檔名以 _ 開頭的不會）。

    from ..core.registry import P, Result, analysis

    @analysis("1D", "我的分析", group="進階", icon="★",
              modes=("current_bias",),            # None = 所有模式都可以
              params=[P("window", "平滑點數", 11),
                      P("scale", "Y 軸", "linear", choices=["linear", "log"])])
    def my_analysis(fig, items, p):
        ax = fig.add_subplot()
        for it in items:
            c = it.curve()                         # c.x / c.y：Axis（SI 單位）
            x, xl = c.x.scaled(); y, yl = c.y.scaled()
            ax.plot(x, y, color=it.color, label=it.label)
        ax.set_xlabel(xl); ax.set_ylabel(yl)
        return Result(text="...")
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import pkgutil
import sys
import numpy as np
from dataclasses import dataclass, field
from typing import Any, Callable

from .measurement import CONDITIONS, MODES

ANALYSES: dict[str, list] = {"1D": [], "2D": []}
HIDDEN_PARAMS: set = set()        # 使用者隱藏的參數 key（只對 P(hideable=True) 有效；介面啟動時從設定讀進來）


def is_hidden(prm):
    """這個參數被使用者隱藏了嗎（隱藏 = 不顯示、計算時用 hidden_value）。"""
    if getattr(prm, "hideable", False) and prm.key in HIDDEN_PARAMS:
        return True
    w = getattr(prm, "hide_with", "")
    return bool(w) and w in HIDDEN_PARAMS


def hidden_value(prm):
    """隱藏的參數計算時用的值：勾選（功能開關）→ 沒勾；其他 → 預設值。"""
    if getattr(prm, "hideable", False) and prm.key in HIDDEN_PARAMS and prm.kind == "bool":
        return False
    return prm.default
CATEGORY_PACKAGES = {"1D": "lta.analysis1d", "2D": "lta.analysis2d"}


class _NoRaw:
    """只有一個（複製、deepcopy 都還是同一個，`is NO_RAW` 才比得出來）。"""
    def __repr__(self):
        return "NO_RAW"

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        return "NO_RAW"


NO_RAW = _NoRaw()                     # P.raw 的預設：這個參數不算資料處理


@dataclass
class P:
    """一個參數。依 default 的型別自動產生輸入欄位：
    float/int → 輸入框、bool → 勾選、choices → 下拉選單、str → 文字框"""
    key: str
    label: str
    default: Any
    choices: list | None = None
    tip: str = ""
    per_item: bool = False      # True = 每筆 run 可以有自己的值（介面會出現逐筆設定表）
    lines: int = 1              # 文字參數 > 1 時顯示成多行文字框
    conditions: tuple | None = None   # 只對某些外加條件顯示，例如 ("field",)；None = 都顯示
    renamed: dict | None = None       # 下拉選單改過文字時：{舊文字: 新文字}，讀到舊版記住的值會自動換成新的
    active: Any = None                # (參數 dict) -> bool：目前設定下這個參數有沒有作用；沒作用時介面變灰
    needs: str = ""                   # 變灰時提示要先做什麼，例如「要先勾「以切換電流…」」
    fill: bool | None = None          # 逐筆設定表「一次填」（−20:10:20）可以用；None = 數字參數可以、文字參數不行
    hideable: bool = False            # True = 右鍵可以「隱藏這個選項」（所有功能頁同一個 key 一起隱藏；勾選 → 當作沒勾）
    hide_with: str = ""               # 跟著另一個選項一起隱藏（例如 Fraunhofer 擬合的範圍、W、L 跟著 "fraun"）
    section: str = ""                 # 同一類的參數放在一起、上面一行小標題（例如「對準磁場中心 B₀」；使用者 2026-12-15：比較好找）
    shared: object = False            # True = 所有功能共用同一個值（改一個地方，其他功能的同一個參數跟著改）；寫字 = 同一組的才跟（例如有正有負的色盤自己一組）
    aux: bool = False                 # v2.73.0：「輔助」（圖上另外加的標記 / 比對線）：預設關，圖上方「＋ 輔助」一顆一顆開（使用者 17:15）
    old_keys: tuple = ()              # 這個參數以前叫什麼（v2.67.0 起：舊設定、結果檔、批次、MCP 用舊名字也讀得到）
    raw: Any = NO_RAW                 # v2.115.0「原始資料模式」：這個參數會動到資料（平滑、扣背景、B₀ 平移…）時，寫「不處理」是哪個值；
    #                                   NO_RAW（預設）= 這個參數不算處理。原始資料模式開著時一律當成這個值（設定本身不改）
    tag: str = ""                     # 有作用（值 ≠ raw）時圖上的小標籤，例如 "平滑 {v}"、"B − B₀"（{v} = 現在的值）
    missing: Any = None               # v2.177.0：以前存的設定沒有這個參數時用什麼：(存的值 dict, 是不是整份的結果檔) → 值，None = 用預設。
    #                                   換了預設的找法時用：舊的結果檔、使用者自己調過的設定要照舊，數字才重現得出來

    @property
    def fillable(self):
        return self.kind in ("int", "float") if self.fill is None else bool(self.fill)

    def is_active(self, p):
        if self.active is None:
            return True
        try:
            return bool(self.active(p))
        except Exception:
            return True

    def restore(self, saved):
        """記住的值 → 現在可用的值（下拉選單的選項改過文字、或已經不存在時換成新的 / 預設值）。"""
        if self.kind == "choice" and saved is not None and str(saved) not in [str(c) for c in self.choices]:
            return (self.renamed or {}).get(str(saved), self.default)
        return saved

    @property
    def kind(self):
        if self.choices:
            return "choice"
        if isinstance(self.default, bool):
            return "bool"
        if isinstance(self.default, int):
            return "int"
        if isinstance(self.default, float):
            return "float"
        return "text"

    def parse(self, raw):
        k = self.kind
        if k == "bool":
            return bool(raw)
        if k in ("int", "float"):
            if isinstance(raw, str):
                raw = raw.strip()
                if raw == "":
                    return self.default
            try:
                return int(float(raw)) if k == "int" else float(raw)
            except (TypeError, ValueError):
                pass
            try:                                      # v2.80.0：1n、1 nA、2.5k、−3 也看得懂（numparse）
                from .numparse import parse as _np
                v = _np(raw, self.label)
                return int(round(v)) if k == "int" else v
            except (TypeError, ValueError):
                raise ValueError(f"「{self.label}」需要數字，收到：{raw!r}（可以打 1e-9、1n、1 nA）")
        return raw if raw is not None else self.default


@dataclass
class Result:
    text: str = ""
    export: dict = field(default_factory=dict)      # 名稱 -> (header list, rows)
    on_click: Callable | None = None                 # 色圖點擊切線等互動
    title: str = ""
    hint: str = ""                                   # 操作提示（顯示在圖的上方，不會畫進圖裡）
    hint_folded: str = ""           # v2.131.0：有子圖收起來時改寫這一句（不要再提看不到的那張）
    curves: object = None                            # 多條曲線疊圖：給「✎ 逐條平移」用（dict 或回傳 dict 的函式）
    span: dict | None = None     # 在圖上拖曳選範圍：{"ax": ax, "lo": "lo", "hi": "hi", "label": "擬合範圍"}
    pick: dict | None = None     # 點一下排除 / 放回點：{"ax": ax, "key": "exclude", "points": [(x, y, id), …]}
    cards: list = field(default_factory=list)   # 圖上方的結果卡：[(名稱, 數值文字), …]，點一下複製
    doubt: dict = field(default_factory=dict)    # v2.163.0 不可信的結果卡：{卡片名稱: 原因}，畫成灰的、加 ⚠；複製時一起帶著
    actions: list = field(default_factory=list)  # 圖上方的一鍵按鈕：[(按鈕文字, fn(app))]，例如把擬合結果填進設定
    section_status: dict = field(default_factory=dict)  # 參數區小標題右邊的狀態：{區名: 文字}，例如 B₀ 自動 / 手動 / 只掃一邊
    step_marks: list = field(default_factory=list)  # v2.68.0 步驟列真的做完：["① 描邊", ("② 檢查", run_id) = 看過這一筆, …]
    fits: list = field(default_factory=list)     # v2.125.0 擬合參數（core/fitreport.make 的 dict）：⊞ 數值表多一張「擬合參數」、匯出到資料夾時多一個檔
    hide_aux: tuple = ()          # v2.168.0 這張圖用不到的「輔助」（P.aux 的 key，例如溫度不夠多）：那一列先不列
    advice: list = field(default_factory=list)   # v2.172.0「量測建議」多寫的幾行（文字結果最下面那一段；還缺哪幾張由畫面自己加）
    taken: dict = field(default_factory=dict)       # v2.217.0 在這一頁的線上手動拿掉的點 {run: 幾點}：文字結果、論文圖說會寫（core/takenout.py）
    filled: dict = field(default_factory=dict)      # v2.225.0 電流沒掃到 Ic 的那一段已經用另一筆補上了：{(run, 哪一邊): (從, 到)}（core/limits.reach_words 不再提那一段）
    file_cards: list = field(default_factory=list)  # 只存進結果檔（.mtres.json 的 results.cards）、不顯示在圖上方的數值：[(名稱, 文字), …]


@dataclass
class Analysis:
    category: str
    name: str
    func: Callable
    params: list
    help: str = ""
    multi: bool = True                  # 可同時分析多筆
    modes: tuple | None = None          # 支援的量測模式；None = 全部
    group: str = "其他"
    icon: str = "•"
    order: int = 100
    item_defaults: Callable | None = None   # (items, p) -> {run_id: {key: 預設值}}，給逐筆設定表顯示
    store: str | None = None    # 設定群組：同群組的分析共用參數值與逐筆設定（預設 = 自己的名稱）
    compute: Callable | None = None   # (items, p, progress) -> data：在背景執行的計算，結果放在 p["_data"]
    progressive: bool = False   # True = 計算中可以先畫已完成的那幾筆
    conditions: tuple | None = None   # 適用的外加條件 field / gate / none；None = 全部
    family: str | None = None   # 同一種分析在不同外加條件的版本（例如 Ic vs B 與 Ic vs Vg）用同一個名字
    titles: dict | None = None  # 介面顯示的名稱依量測方式變：{"4": "微分 dV/dI", "2": "微分 dI/dV"}（name 不變，設定照舊）
    prefetch: Callable | None = None   # (items, p)：背景先把這些 run 的逐筆計算放進快取（停在某一筆時預先算鄰近的溫度）
    requires: Callable | None = None   # (RunInfo) -> bool：額外的條件（例如兩個掃描軸都是閘極）
    halves: bool = False        # 一次看一筆的色圖，可是選了 0→+I、0→−I 一對就拼成一張（core/bothsides，v2.224.0）
    needs_sc: str = ""          # 要有超導轉變才有意義：給不出來的那個量（v2.175.0）；空的 = 任何樣品都可以

    def title(self, probe=None):
        """介面上顯示的名稱：4 點 / 2 點量測各自的寫法（沒設定就用 name）。"""
        return (self.titles or {}).get(str(probe), self.name)

    def use(self, items):
        """選了好幾筆的時候，這個功能要看哪幾筆：一次只看一筆的 → 第一筆（分成好幾筆量、接得起來的一起，v2.219.0）。"""
        if self.multi:
            return items
        if self.halves and len(items) > 1:                   # +I、−I 各一張：拼成一張看（v2.224.0）
            from .bothsides import use
            return use(items)
        from .beside import first
        return first(items) if self.category == "2D" else items[:1]

    @property
    def store_key(self):
        return self.store or self.name

    @property
    def per_item_params(self):
        return [q for q in self.params if q.per_item]

    @property
    def global_params(self):
        return [q for q in self.params if not q.per_item]

    def supports(self, mode):
        return self.modes is None or mode in self.modes

    def supports_condition(self, cond):
        return self.conditions is None or cond in self.conditions

    def accepts(self, info):
        """這筆 run（RunInfo）能不能用這個功能分析：量測模式 + 外加條件。"""
        if not (self.supports(info.mode) and self.supports_condition(info.condition)):
            return False
        if self.requires is not None:
            try:
                return bool(self.requires(info))
            except Exception:
                return False
        return True

    @property
    def conditions_text(self):
        if self.conditions is None:
            return "所有外加條件"
        return "、".join(f"{CONDITIONS[c]['icon']} {CONDITIONS[c]['short']}".strip() for c in self.conditions
                        if c in CONDITIONS)

    @property
    def modes_text(self):
        if self.modes is None:
            return "所有量測模式"
        return "、".join(MODES.get(m, {"short": m})["short"] for m in self.modes)


def _fitting(func):
    """擬合類的功能：有手動修過的筆才換成「擬合用」的那一份（沒有修過 = 完全一樣）。"""
    import copy
    import functools

    @functools.wraps(func)
    def run(fig, items, p):
        from . import repair as RP
        note = RP.fit_note(items) if RP.RAW else ""
        if note:
            items = [copy.copy(it) for it in items]
            for it in items:
                it.fitting, it._proc = True, {}
        res = func(fig, items, p)
        if note and isinstance(res, Result):
            res.text = (res.text.rstrip() + "\n" + note).strip()
        return res
    return run


def analysis(category, name, params=None, help="", multi=True, modes=None,
             group="進階", icon="•", order=100, item_defaults=None, store=None, compute=None,
             progressive=False, conditions=None, family=None, titles=None, prefetch=None, requires=None, fits=False, needs_sc="", normal_zero=False, needs_T=False,
             trim=None, twins=False, halves=False):
    """登錄一個分析功能（裝飾器）。

    逐筆參數：P(..., per_item=True)。函式收到的 p[key] 是 {run_id: 使用者設定的值}
    （沒設定的 run 不在字典裡，用 item_value(p, key, it, 預設) 取值）。
    item_defaults(items, p) 回傳每筆的預設值，介面的逐筆設定表會顯示它。
    圖上可拖曳的線或點：artist.lta_drag = (key, run_id)，拖完介面會自動更新該筆的值。
    進階拖曳（上下拖、右鍵選單）：artist.lta_drag = Drag(...)，見下面的 Drag。
    store="另一個分析的名稱"：和那個分析共用參數值與逐筆設定（例如轉折點、Ic 擬合共用線性化的 edge）。
    compute=fn：慢的計算 fn(items, p, progress) 會在背景執行（介面不會卡住、顯示進度），
                結果放在 p["_data"] 給繪圖函式用；progress(k, n, 說明) 回報進度。
    progressive=True：計算中先用已完成的那幾筆畫圖（每筆獨立的分析才適合）。
    conditions=("gate",)：只適用某些外加條件（field 磁場、gate 電場、none 無外加）；介面依此分類與擋掉不適用的資料。
    family="switching"：不同外加條件的同一種分析；選到不適用的資料時介面會自動換成同 family 的版本。
    titles={"4": ..., "2": ...}：介面顯示的名稱依 4 點 / 2 點量測改變（例如 dV/dI ↔ dI/dV），內部名稱不變。
    prefetch=fn(items, p)：只算逐筆、可以快取的部分（例如每筆的二次微分），介面在背景對鄰近的 run 先算好。
    fits=True：直接對量到的點做擬合的功能 → 手動平滑過、直線補的點不拿來擬合（v2.142.0，core/repair.made_up），文字結果寫明。
    needs_sc="Ic"：要有超導轉變才有意義的功能（v2.175.0，core/ivkind）：先看這一筆是哪一種，沒有轉變的不給數字（寫為什麼、畫電阻），
                   慢慢彎的寫清楚標準；字串 = 給不出來的那個量的名字。
    needs_T=True（和 needs_sc 一起用，v2.205.0）：要對溫度畫的：沒有溫度的那幾筆拿掉並寫出來，其他的照畫。
    normal_zero=True（或 p → 要不要）：對溫度的功能（v2.179.0）：更高溫、已經回到正常態的那幾筆留著算（那個溫度沒有 Ic = Tc 的上限），其他沒有轉變的照樣拿掉。
    twins=True：磁場在同一張裡來回掃（−5 → 5 → −5 mT）的，往上、往下當成兩張交給這個功能（v2.213.0，core/legs.both）。
    halves=True（multi=False 的色圖）：選了 0→+I、0→−I 一對 → 兩筆都給這個功能，它自己用 core/bothsides.one 拼成一張（v2.224.0）。
    trim=True（needs_sc 的都是）：電壓平掉（放大器量程滿了）之後的點不給這個功能（v2.206.0，core/limits）。不管有沒有開，平掉的都會寫出來。"""
    from . import limits as LM
    trim = bool(needs_sc) if trim is None else trim
    if trim and compute is not None:
        compute = LM.gate_fn(compute)
    if trim and item_defaults is not None:
        item_defaults = LM.gate_fn(item_defaults)
    if trim and prefetch is not None:
        prefetch = LM.gate_fn(prefetch)
    if needs_sc and compute is not None:
        from .ivkind import gate_compute
        compute = gate_compute(compute, normal_zero, needs_T)
    from . import beside as BS
    if category == "2D":                                    # 分成好幾筆量的先接成一張（v2.219.0）
        own = any(getattr(q, "key", "") == "jde_avg" for q in params or ())      # 自己會平均的頁（JDE、描線、多筆 Ic(B)）：只先拿掉溫度飄掉的（core/meanof，v2.228.0）
        compute, prefetch, item_defaults = (f and BS.gate_fn(f, every=f is item_defaults, own=own) for f in (compute, prefetch, item_defaults))

    def deco(func):
        shown = LM.gate(_fitting(func) if fits else func, trim, twins)
        if needs_sc:
            from .ivkind import gate
            shown = gate(shown, name, needs_sc, normal_zero, needs_T)
        if category == "2D":
            shown = BS.gate(shown, own)
        lst = ANALYSES[category]
        lst[:] = [a for a in lst if a.name != name]        # 重新載入時不重複
        lst.append(Analysis(category, name, shown, params or [], help, multi,
                            tuple(modes) if modes else None, group, icon, order, item_defaults, store,
                            compute, progressive, tuple(conditions) if conditions else None, family,
                            dict(titles) if titles else None, prefetch, requires))
        lst[-1].needs_sc, lst[-1].halves = needs_sc, halves
        lst.sort(key=lambda a: (a.order, a.name))
        return shown                                          # 直接呼叫（批次、程式碼）也要先看有沒有超導轉變、有沒有平掉
    return deco


gui_analysis = analysis      # 舊名稱


def item_value(p, key, it, default=None):
    """逐筆參數：這筆 run 有個別設定就用它，否則用 default。"""
    values = p.get(key)
    if not isinstance(values, dict):
        return default
    return values.get(it.run_id, default)


def series_values(text, n):
    """逐筆設定表一次填：'−20:10:20'（起點:間距:終點）、'−20:10'（起點:間距，補滿 n 筆）、'−20, 0, 20'（逐一）、
    '5'（全部一樣）→ n 個字串。個數對不上 → ValueError（訊息說怎麼改）。"""
    t = str(text or "").strip()
    for a_, b_ in (("−", "-"), ("－", "-"), ("：", ":"), ("，", ","), ("、", ","), (";", ","), ("；", ",")):
        t = t.replace(a_, b_)
    if not t:
        raise ValueError("沒有填值：例如 −20:10:20（起點:間距:終點）或 −20, 0, 20")
    if n <= 0:
        raise ValueError("表格裡沒有 run")

    def num(x):
        try:
            return float(x)
        except ValueError:
            raise ValueError(f"「{x.strip()}」不是數字") from None

    def fmt(v):
        return f"{float(f'{v:.10g}'):g}"
    if ":" in t:
        parts = [num(x) for x in t.split(":")]
        if len(parts) not in (2, 3):
            raise ValueError("等差要寫成 起點:間距:終點（例如 −20:10:20）或 起點:間距（例如 −20:10，自動補滿）")
        start, step = parts[0], parts[1]
        if step == 0:
            raise ValueError("間距不能是 0")
        if len(parts) == 2:
            return [fmt(start + step * k) for k in range(n)]
        stop = parts[2]
        m = int(np.floor((stop - start) / step + 1e-9)) + 1
        if m <= 0:
            raise ValueError(f"從 {fmt(start)} 用間距 {fmt(step)} 走不到 {fmt(stop)}（間距的正負號反了？）")
        if m != n:
            end_ok = fmt(start + step * (n - 1))
            raise ValueError(f"「{text}」會產生 {m} 個值，但表格有 {n} 筆：改成 {fmt(start)}:{fmt(step)}:{end_ok}，"
                             f"或只寫 {fmt(start)}:{fmt(step)}（自動補滿 {n} 筆）")
        return [fmt(start + step * k) for k in range(n)]
    if "," in t or " " in t:
        vals = [num(x) for x in t.replace(" ", ",").split(",") if x.strip()]
        if len(vals) != n:
            raise ValueError(f"填了 {len(vals)} 個值，但表格有 {n} 筆（由上往下依序對應）")
        return [fmt(v) for v in vals]
    return [fmt(num(t))] * n


def sections(mapping, params):
    """幫一串參數標上同一類（{key: 區名}），回傳同一個 list；寫在 @analysis(params=sections({...}, [...]))。"""
    for q in params:
        if q.key in mapping:
            q.section = mapping[q.key]
    return params


def by_section(params):
    """同一類（section 一樣）的參數排在一起：放在那一類第一個出現的位置，其他順序不變。"""
    out, done = [], set()
    for q in params:
        sec = getattr(q, "section", "")
        if not sec:
            out.append(q)
        elif sec not in done:
            done.add(sec)
            out += [r for r in params if getattr(r, "section", "") == sec]
    return out


def group_params(analysis_obj):
    """同一設定群組所有分析的參數（自己的優先）：回傳 (一般參數 list, 逐筆參數 list)。"""
    seen, glob, per = set(), [], []
    members = [analysis_obj] + [a for lst in ANALYSES.values() for a in lst
                                if a is not analysis_obj and a.store_key == analysis_obj.store_key]
    for a in members:
        for q in a.params:
            if q.key in seen:
                continue
            seen.add(q.key)
            (per if q.per_item else glob).append(q)
    return glob, per


def _same_value(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a if a is not None else "").strip() == str(b if b is not None else "").strip()


def raw_params(a, p):
    """「原始資料模式」（v2.115.0）：會動到資料的參數（P.raw 有寫的）一律換成不處理的值。回傳新的 dict，p 不動。"""
    out = dict(p)
    for prm in a.params:
        if prm.raw is NO_RAW:
            continue
        out[prm.key] = {} if prm.per_item else prm.raw
    return out


def proc_tags(a, p):
    """這組參數下，哪些處理有在作用 → 圖上的小標籤（例如 ["B − B₀", "平滑 5"]）。沒有 = []。"""
    tags = []
    for prm in a.params:
        if prm.raw is NO_RAW or not prm.tag or is_hidden(prm):
            continue
        v = p.get(prm.key, prm.default)
        if prm.per_item:
            on = isinstance(v, dict) and any(str(x).strip() for x in v.values())
            v = ""
        else:
            on = not _same_value(v, prm.raw) and prm.is_active(p)
        if on:
            try:
                t = prm.tag.format(v=v)
            except (KeyError, IndexError, ValueError):
                t = prm.tag
            if t not in tags:
                tags.append(t)
    return tags


def defaults_for(analysis_obj, items=None):
    """沒有介面時（例如 Jupyter）產生完整的參數：一般參數用預設值、逐筆參數為空字典。"""
    glob, per = group_params(analysis_obj)
    p = {q.key: q.default for q in glob}
    p.update({q.key: {} for q in per})
    return p


@dataclass
class Drag:
    """圖上可拖曳的點或線（artist.lta_drag = Drag(...)）。

    key / run_id : 拖完後寫入的逐筆參數
    axis         : "x" 左右拖、"y" 上下拖
    value        : value(座標, 目前文字) -> 新文字；省略 = 直接寫入座標。回傳 {參數: fn(現在的文字) → 新文字} = 改一般的參數（不是逐筆，v2.144.0）
    group        : 同一個 group 的 artist 一起移動（省略 = (key, run_id)）
    menu         : 右鍵選單 [(標籤, fn(目前文字) -> 新文字), ...]
    tip          : 滑鼠移上去時狀態列顯示的說明
    step         : 方向鍵一格是多少（座標軸的單位）；0 = 座標軸範圍的 1/500（v2.142.0，gui/nudge.py）
    also         : 改這一點時一起改的參數 {key: 文字}（同一步 Ctrl+Z）
    """
    key: str
    run_id: int
    axis: str = "x"
    value: Callable | None = None
    group: Any = None
    menu: list = field(default_factory=list)
    tip: str = ""
    step: float = 0.0
    also: dict = field(default_factory=dict)

    @property
    def gid(self):
        return self.group if self.group is not None else (self.key, self.run_id)


def load_analyses(reload=False, plugins=True):
    """自動匯入 analysis1d/、analysis2d/ 底下所有不以 _ 開頭的模組，再載入外部擴充資料夾（plugin_dir()）的 .py。"""
    for cat, pkg_name in CATEGORY_PACKAGES.items():
        pkg = importlib.import_module(pkg_name)
        for m in pkgutil.iter_modules(pkg.__path__):
            if m.name.startswith("_"):
                continue
            mod = importlib.import_module(f"{pkg_name}.{m.name}")
            if reload:
                importlib.reload(mod)
    check_groups()
    if plugins:
        load_plugins(reload=reload)
    return ANALYSES


# ---------------------------------------------------------------- 外部擴充（自動更新不會蓋掉）
PLUGIN_ERRORS: list = []        # [(檔名, 錯誤說明)]：載入失敗的擴充（軟體照常開，狀態列提醒）
PLUGINS: list = []              # 這次載入成功的擴充檔名


def plugin_dir() -> str:
    """外部擴充資料夾：%LOCALAPPDATA%\\LowTempAnalysis\\plugins（Mac：~/Library/Application Support/LowTempAnalysis/plugins）。
    自動更新會整個換掉工具資料夾的 lta\\，自己加的分析放這裡才不會消失。"""
    from . import paths as P
    return os.path.join(P.user_dir(), "plugins")


def load_plugins(folder=None, reload=False) -> list:
    """載入外部擴充資料夾裡每個不以 _ 開頭的 .py（寫法和 analysis1d/_template.py 一樣，但 import 要寫完整的
    `from lta.core.registry import analysis, P, Result`）。某一個壞掉只略過它（記在 PLUGIN_ERRORS），
    不影響其他功能；和內建功能的參數衝突也算壞掉（還原成載入它之前的樣子）。回傳這次載入成功的檔名。"""
    import re
    folder = folder or plugin_dir()
    if folder == (getattr(load_plugins, "_last", None)) and not reload:
        return list(PLUGINS)
    load_plugins._last = folder
    del PLUGIN_ERRORS[:]
    del PLUGINS[:]
    if not os.path.isdir(folder):
        return []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".py") or name.startswith(("_", ".")):
            continue
        modname = "lta_plugins." + re.sub(r"\W", "_", name[:-3])
        before = {k: list(v) for k, v in ANALYSES.items()}
        spec = importlib.util.spec_from_file_location(modname, os.path.join(folder, name))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        try:
            spec.loader.exec_module(mod)
            check_groups()
            PLUGINS.append(name)
        except Exception as e:                                      # noqa: BLE001  擴充是使用者自己寫的，什麼錯都可能
            sys.modules.pop(modname, None)
            for k, v in before.items():
                ANALYSES[k][:] = v
            PLUGIN_ERRORS.append((name, f"{type(e).__name__}: {e}"))
    return list(PLUGINS)


def check_groups():
    """同一設定群組裡，同名參數必須是同一種設定（否則會互相覆蓋）。"""
    seen = {}
    for lst in ANALYSES.values():
        for a in lst:
            for q in a.params:
                sig = (q.per_item, q.kind, repr(q.default), tuple(q.choices or ()))
                key = (a.store_key, q.key)
                if key in seen and seen[key][0] != sig:
                    raise ValueError(f"「{a.name}」的參數 {q.key} 和同群組的「{seen[key][1]}」同名但設定不同，"
                                     "請換一個名稱")
                seen.setdefault(key, (sig, a.name))


load_gui_analyses = load_analyses


LOCKIN_AMP: dict = {}           # run_id → 這一筆手動填的 lock-in 交流激發振幅（介面「〰 每筆的激發振幅」；每個資料庫各自存）
PREFERRED_MEASURED: list = []   # 一筆 run 有好幾個量測通道（例如 meas_voltage_K2 與 meas_voltage_Lockin1）時優先用哪個（介面「量測通道」）
IAC_LABEL: dict = {"on": False}   # 使用者回答過「lock-in 量、電流只從 0 往正掃 = 交流振幅」：電流軸標成 I_ac（每個資料庫各自記）


def one_sided_current(ax):
    """電流軸只從 0 往正（允許 0 附近一點點負的雜訊）：多半是 lock-in 的交流振幅。"""
    try:
        if getattr(ax, "unit", "") != "A":
            return False
        v = np.asarray(ax.values, float)
        v = v[np.isfinite(v)]
        if v.size < 3:
            return False
        mx = float(np.max(np.abs(v)))
        return mx > 0 and float(np.min(v)) >= -1e-3 * mx and float(np.max(v)) > 0
    except Exception:
        return False


def _iac_axis(ax):
    from .pipeline import ProcAxis
    return ProcAxis(ax.name, ax.unit, ax.values, sym_text="I$_\\mathrm{ac}$")


class Book:
    """同一個資料庫的其他 run：分析要看沒有選的那幾筆時用（v2.173.0，例如磁場色圖上疊固定磁場量的 IV）。runs：清單（RunInfo）；load(run) → Dataset。
    warm：冷凍機 log（fridgelog.WarmLog，v2.183.0），只回答「哪幾筆之前升到 Tc 以上過」；沒有設定、找不到 = None。"""

    def __init__(self, runs, load, warm=None):
        self.runs, self.load, self.warm = list(runs or ()), load, warm

    def item(self, run, like):
        """那一筆做成 Item：處理步驟和 like（選的那一筆）一樣。"""
        return Item(self.load(run), f"run {run}", like.color, steps=like.all_steps)


class Item:
    """一筆被選取的資料：給分析函式用。"""
    book = None                                 # Book：同一個資料庫的其他 run；None = 沒有給（分析就當作沒有別筆）
    fitting = False                             # True：給擬合用（平滑過、直線補的點不算，見 _fitting）

    def __init__(self, ds, label, color, T=None, steps=None):
        self.ds = ds
        self.info = ds.info
        self.run_id = ds.run_id
        self.label = label
        self.color = color
        self.T = T if T is not None else ds.info.T_K
        self.set_steps(steps)

    def set_steps(self, steps):
        """可疊的資料處理（core/pipeline.py）；空 = 原始資料。裡面有 {"key": "volt"}（core/logorder 加的）= 這個功能要用 V 算，見 volt_how。"""
        self.volt = any(st.get("key") == "volt" for st in steps or [])
        self.steps = [st for st in steps or [] if st.get("key") != "volt"]
        self._proc = {}

    def sharp(self):
        """找 Ic、轉折用的那一份：不做「平滑」（v2.173.0）。平滑 11 點會把一格就跳上去的地方抹成 11 格寬：Ic 少約 5 格，
        靠近不隨磁場變的橫線時兩條黏在一起、整段描不到（使用者 12-27 20:23 的影片）。沒有開平滑就是自己。"""
        if not any(st.get("key") == "smooth" for st in self.steps):
            return self
        import copy
        it = copy.copy(self)
        it.set_steps([st for st in self.all_steps if st.get("key") != "smooth"])
        return it

    @property
    def all_steps(self):
        """拿去做同樣設定的另一筆用（背景先算下一筆）：連「要用 V 算」也一起。"""
        return list(self.steps) + ([{"key": "volt"}] if self.volt else [])

    def _shared(self, kind, make):
        """處理過的資料存在資料本身（同一筆、同樣的處理步驟：換功能、背景預先計算都共用，不重算）。"""
        try:
            store = self.ds.__dict__.setdefault("_proc_cache", {})
        except (AttributeError, TypeError):
            return make()
        from . import spikes as SP
        key = (kind, self.proc_key, self.measured, LOCKIN_AMP.get(self.run_id), SP.key_of(self.run_id, self.measured))
        if key not in store:
            if len(store) >= 4:                     # 只留最近幾種處理（記憶體）
                store.pop(next(iter(store)))
            store[key] = make()
        return store[key]

    @property
    def proc_key(self):
        """快取用：資料處理的步驟（沒有就是空字串）。"""
        from .pipeline import key_of
        from . import repair as RP, spikes as SP
        k = key_of(self.steps) + ("@volt" if self.volt_how == "int" else "")
        fix, gone = RP.key_of(self.run_id), SP.all_key(self.run_id)      # v2.139.0：拿掉、修過的點也算（以前線性化 dV/dI 不會更新）
        return f"{k}#{gone}#{fix}" + ("#fit" if self.fitting else "") if (fix or gone) else k

    @property
    def mode(self):
        return self.info.mode

    @property
    def measured(self):
        """這筆要用的量測通道（介面選的、這筆有的那個）；None = 第一個。"""
        got = self._chosen()
        return (self._dc_of(got) or got) if self.volt else got

    def _chosen(self):
        deps = list(getattr(self.ds, "dependents", None) or [])
        for name in PREFERRED_MEASURED:
            if name in deps:
                return name
        return None

    def _dc_of(self, name):
        """name 是 lock-in 通道、同一筆也有同單位的直流通道（例如 meas_voltage_K2）→ 直流那個的名字；不然 None。"""
        from .pipeline import is_lockin
        deps = list(getattr(self.ds, "dependents", None) or [])
        name = name or (deps[0] if deps else "")
        if not is_lockin(name):
            return None
        units = getattr(self.ds, "units", {}) or {}
        return next((n for n in deps if not is_lockin(n) and units.get(n) == units.get(name)), None)

    @property
    def volt_how(self):
        """要用 V 算的功能（Ic、電阻、擬合），選的通道卻是 lock-in（量到的是 dV/dI）時，V 從哪裡來（v2.165.0；以前直接把 dV/dI 當成 V 算）：
        "" 本來就是 V；"dc" 改讀同一筆的直流通道；"int" 沒有直流的，dV/dI 對 I 積分；"ac" 沒辦法（還沒除以交流激發的 V_ac）。"""
        if not self.volt:
            return ""
        from .pipeline import is_lockin
        name = self._chosen() or next(iter(getattr(self.ds, "dependents", None) or []), "")
        if not is_lockin(name):
            return ""
        return "dc" if self._dc_of(name) else "int" if any(st.get("key") == "lockin" for st in self.steps) else "ac"

    def iac_candidate(self):
        """量測值是 lock-in、施加的電流只從 0 往正掃：可能是交流振幅（要問使用者一次）。"""
        from .measurement import is_lockin_name
        deps = list(getattr(self.ds, "dependents", None) or [])
        ch = self.measured or (deps[0] if deps else "")
        if not is_lockin_name(ch):
            return False
        try:
            memo = self.ds.__dict__.setdefault("_iac_cand", {})
        except (AttributeError, TypeError):
            memo = {}
        if ch in memo:
            return memo[ch]
        ok = False
        try:                                             # 直接看原始資料的電流掃描軸（不要為了判斷整理一次格子）
            data = (getattr(self.ds, "tables", None) or {}).get(ch) or self.ds.data
            units = getattr(self.ds, "units", {}) or {}
            from .measurement import Axis
            ok = any(one_sided_current(Axis(n, "A", np.asarray(data[n], float)))
                     for n in (getattr(self.ds, "setpoints", None) or []) if units.get(n) == "A" and n in data)
        except Exception:
            ok = False
        memo[ch] = ok
        return ok

    def _iac(self, obj, is_map):
        """使用者說過是交流振幅：電流軸換成 I_ac 的符號（數值不變）。"""
        if not IAC_LABEL.get("on") or not self.iac_candidate():
            return obj
        from dataclasses import replace
        try:
            if is_map:
                if one_sided_current(obj.fast):
                    return replace(obj, fast=_iac_axis(obj.fast))
                if one_sided_current(obj.slow):
                    return replace(obj, slow=_iac_axis(obj.slow))
                return obj
            return replace(obj, x=_iac_axis(obj.x)) if one_sided_current(obj.x) else obj
        except Exception:
            return obj

    def raw_curve(self):
        from . import repair as RP
        c = self._despike(self.ds.curve(self.measured))
        if RP.RAW and RP.ops_of(self.run_id, c.y.name):               # v2.139.0：⌫ 修 noise（平滑、直線補、接回去）
            from dataclasses import replace
            c = replace(c, y=replace(c.y, values=RP.apply_curve(c.x.values, c.y.values, self.run_id, c.y.name, self.fitting)))
        return c

    def raw_map(self):
        """2D 的原始格子（手動修過的地方換成修過的；原始資料不動）。"""
        from . import repair as RP
        m = self.ds.map2d(self.measured)
        if RP.RAW and RP.ops_of(self.run_id, m.z.name):
            from dataclasses import replace
            m = replace(m, z=replace(m.z, values=RP.apply_map(m.z.values, self.run_id, m.z.name, m.fixed)))
        return m

    def _despike(self, c):
        """移除的跳點（core/spikes.py）換成 NaN：所有功能都看不到那幾點；原始資料不動。"""
        from . import spikes as SP
        y = getattr(c, "y", None)
        if y is None or not SP.removed(self.run_id, getattr(y, "name", None)):
            return c
        from dataclasses import replace
        return replace(c, y=replace(c.y, values=SP.apply(c.y.values, self.run_id, c.y.name)))

    def curve(self):
        """1D：Curve（x = 掃描軸、y = 量測值，SI 單位）；有資料處理時是處理過的。"""
        return self._iac(self._curve(), False)

    def _curve(self):
        steps = self.steps
        from . import repair as RP
        if RP.RAW:                                                      # v2.140.0：這一筆手動平移（DC drift）
            dy = RP.shift_of(self.run_id, self.measured or (list(getattr(self.ds, "dependents", None) or [""]) or [""])[0])
            if dy:
                from .pipeline import with_shift
                steps = with_shift(steps, dy)
        if not steps:
            return self.raw_curve()
        if "c" not in self._proc:
            from .pipeline import apply_curve
            from .pipeline import auto_ac, back_to_volt_curve

            def make():
                c = apply_curve(self.raw_curve(), steps, getattr(self.info, "exp_name", ""), LOCKIN_AMP.get(self.run_id), auto_ac(self.info))
                return back_to_volt_curve(c) if self.volt_how == "int" else c
            self._proc["c"] = self._shared("c", make)
        c = self._proc["c"]
        from dataclasses import replace
        return replace(c, x=replace(c.x, values=c.x.values.copy()), y=replace(c.y, values=c.y.values.copy()))

    def map2d(self):
        """2D：Map2D（slow × fast → z）；有資料處理時是處理過的（每條掃描各自處理）。"""
        return self._iac(self._map2d(), True)

    def _map2d(self):
        if not self.steps:
            return self.raw_map()
        if "m" not in self._proc:
            from .pipeline import apply_map
            from .pipeline import auto_ac, back_to_volt_map

            def make():
                m = apply_map(self.raw_map(), self.steps, getattr(self.info, "exp_name", ""), LOCKIN_AMP.get(self.run_id), auto_ac(self.info))
                return back_to_volt_map(m) if self.volt_how == "int" else m
            self._proc["m"] = self._shared("m", make)
        m = self._proc["m"]
        from dataclasses import replace
        return replace(m, slow=replace(m.slow, values=m.slow.values.copy()),
                       fast=replace(m.fast, values=m.fast.values.copy()), z=replace(m.z, values=m.z.values.copy()))

    def iv(self):
        """(I [A], V [V])；不論施加的是電流或電壓都回傳電流、電壓。"""
        c = self.curve()
        if c.mode == "voltage_bias":
            return c.y.values, c.x.values
        return c.x.values, c.y.values


def sharp(it):
    """Item.sharp()；不是 Item 的（外部擴充、測試自己做的）沒有這個 → 就是自己。"""
    f = getattr(it, "sharp", None)
    return f() if callable(f) else it


def migrate_params(params, analyses=None, whole=False):
    """舊的參數名字 → 現在的（P.old_keys）：{舊 key: 值} 換成 {新 key: 值}；新 key 已經有值就不蓋掉。
    analyses：要看哪些功能的參數（None = 全部）。whole：params 是整份的結果檔（以前還沒有的參數照 P.missing 補）。回傳新的 dict（不改原本的）。"""
    if not params:
        return dict(params or {})
    out = dict(params)
    lst = analyses if analyses is not None else [a for v in ANALYSES.values() for a in v]
    for a in lst:
        for q in getattr(a, "params", ()) or ():
            for old in getattr(q, "old_keys", ()) or ():
                if old in out and old != q.key:
                    val = out.pop(old)
                    out.setdefault(q.key, val)
            if getattr(q, "missing", None) is not None and q.key not in out:
                val = q.missing(out, whole)
                if val is not None:
                    out[q.key] = val
    return out


def migrate_store(store, params, whole=False):
    """設定群組（store_key）記住的參數：舊 key 換成新 key。whole：整份的結果檔（見 migrate_params）。"""
    lst = [a for v in ANALYSES.values() for a in v if a.store_key == store]
    return migrate_params(params, lst, whole) if lst else dict(params or {})
