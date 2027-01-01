"""直接讀取 qcodes 的 .db（SQLite），不需要安裝 qcodes。

用法：
    from lta.db import QDB
    db = QDB(r"...\\W000_X001_2026-01-01_01.db")
    db.runs()                 # 所有 run 的資訊（list of RunInfo）
    ds = db.load(12)          # 讀一個 run
    I, V = ds.xy()            # 自動找電流、電壓
"""
from __future__ import annotations
from .quiet import swallowed as _swallowed

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field, asdict
from datetime import datetime

import numpy as np

from . import chanmap, evenout, limits, relabel
from .runfilter import PIN_A, PIN_Z
from .measurement import (base_unit, by_bias, is_field, is_gate, plain, run_condition, Axis, Curve, Map2D, detect_mode, order_setpoints,
                          reshape_grid, symbol, turn_axes, unfold)


# ---------------------------------------------------------------------------
# 從實驗名稱解析資訊
#   例：'IV_I+_1, V+_2, V-_3, I-_4, T_1.6K_I-_I+'
#       'IV_I+_1, V+_2, V-_3, I-_4, T_1.6K, By'
# ---------------------------------------------------------------------------
_RE_T = re.compile(r"T_([0-9]*\.?[0-9]+)\s*(mK|K)", re.IGNORECASE)
_RE_CONTACTS = re.compile(r"(I\+_\d+.*?I-_\d+)")
_RE_SWEEP = re.compile(r"_(I[+-])_(I[+-])\s*$")
_RE_FIELD_TAG = re.compile(r",\s*(B[xyz])\b")


_RE_PIN = re.compile(PIN_A + r"[IV][+-]?_\d+(?!\d)" + PIN_Z)


def parse_exp_name(name: str) -> dict:
    """從 qcodes 實驗名稱抓出溫度、接點、掃描方向、磁場方向。抓不到就是 None。"""
    info = {"T_K": None, "contacts": None, "sweep": None, "field_tag": None}
    if not name:
        return info
    m = _RE_T.search(name)
    if m:
        value = float(m.group(1))
        info["T_K"] = value / 1000.0 if m.group(2).lower() == "mk" else value
    m = _RE_CONTACTS.search(name)
    if m:
        info["contacts"] = m.group(1)
    m = _RE_SWEEP.search(name)
    if m:
        info["sweep"] = f"{m.group(1)}->{m.group(2)}"
    m = _RE_FIELD_TAG.search(name)
    if m:
        info["field_tag"] = m.group(1)
    return info


@dataclass
class RunInfo:
    run_id: int
    exp_id: int
    exp_name: str             # 實驗描述（qcodes sample_name），例如 'IV_I+_1, ..., T_1.6K'
    sample_name: str
    kind: str                 # qcodes 實驗名稱，例如 IV、VI、IV vs By
    parameters: list
    n_points: int
    start: str
    duration_s: float
    T_K: float | None = None
    contacts: str | None = None
    sweep: str | None = None
    field_axis: str | None = None   # x_field / y_field / z_field
    is_2d: bool = False             # 掃描軸 ≥ 2 個
    table: str = ""
    setpoints: list = field(default_factory=list)   # 掃描軸（施加的量）
    measured: list = field(default_factory=list)    # 量測值
    units: dict = field(default_factory=dict)
    mode: str = "generic"           # current_bias / voltage_bias / generic（見 measurement.py）
    ndim: int = 1
    ranges: dict | None = None      # 掃描軸 -> (最小, 最大)；None = 還沒讀（背景讀完資料後才有，見 compute_ranges）
    db_path: str = ""               # 這筆資料所在的 .db（找旁邊的接線表用）
    guid: str = ""                  # qcodes 的 run GUID（跨資料庫唯一；結果檔的 provenance 用）
    shape_total: int | None = None  # run_description 的 shapes 算出來的總點數（doNd / dond 才有；量測中估計剩餘時間用）
    chan_sig: str = ""              # v2.130.0：🔌 指定通道的指紋（範圍快取用）；沒有指定 = ""
    chan_from: dict = field(default_factory=dict)   # {軟體用的名稱: 資料庫裡原本的名稱（單位 × 倍數）}：滑鼠移上去看得到
    raw_units: dict = field(default_factory=dict)   # v2.92.0：資料庫裡帶前綴的單位（例如 {"appl_current": "nA"}），軟體已換成 SI
    raw_name: str = ""              # v2.180.0：✎ 改過標籤的才有 = 資料庫原本寫的描述（exp_name 是改過的；見 relabel.py）

    @property
    def mode_short(self):
        """清單上顯示的量測方式，例如 I→V、B⊥×I→V"""
        if not self.measured:
            return "?"
        z = symbol(self.measured[0], self.units.get(self.measured[0], ""))
        axes = [symbol(n, self.units.get(n, "")) for n in self.setpoints]
        return plain("×".join(axes) + "→" + z)

    @property
    def probe(self):
        """量測方式："4"（4 點，例如 I+_3, V+_4, V-_5, I-_6）或 "2"（2 點，例如 I_20, V_46）。
        從實驗名稱的接點數判斷；看不出來時：給 I 量 V → 4 點、給 V 量 I → 2 點。"""
        n = len(_RE_PIN.findall(self.exp_name or ""))
        if n >= 4:
            return "4"
        if n in (2, 3):
            return "2"
        return "2" if self.mode in ("voltage_bias", "transfer") else "4"

    @property
    def condition(self):
        """外加條件：field（磁場）/ gate（電場、閘極）/ none（無外加）。見 measurement.CONDITIONS。"""
        return run_condition(self.setpoints, self.units)

    @property
    def gate_params(self):
        """這筆量測裡的閘極電壓參數（掃描軸）。"""
        return [n for n in self.setpoints if is_gate(n, self.units.get(n, "")) and not is_field(n, self.units.get(n, ""))]

    def as_row(self) -> dict:
        row = asdict(self)
        row["parameters"] = ",".join(self.parameters)
        for k in ("table", "setpoints", "measured", "units", "ranges", "raw_units", "chan_sig", "chan_from", "raw_name"):
            row.pop(k)
        return row


def sweep_path(v, rel_tol=1e-6):
    """掃描的路徑：起點、每個折返點、終點，例如 [0, 1e-3, -1e-3, 0]（0 → +1 → −1 → 0 mA）。"""
    v = np.asarray(v, float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return []
    keep = np.r_[True, np.diff(v) != 0]               # 重複的點（例如 2D 的慢軸）只留一個
    v = v[keep]
    if v.size < 3:
        return [float(x) for x in v]
    span = float(v.max() - v.min()) or 1.0
    d = np.diff(v)
    sg = np.sign(np.where(np.abs(d) > rel_tol * span, d, 0))
    nz = np.flatnonzero(sg)
    path = [float(v[0])]
    for a, b in zip(nz[:-1], nz[1:]):
        if sg[a] != sg[b]:
            path.append(float(v[b]))                  # 方向在這裡反轉
    path.append(float(v[-1]))
    return path


def clean_zero(a):
    """掃描軸上該是 0、卻存成 8.7e-19 的那一點（−6 → 6 mT 切 49 點的正中間就是這樣，浮點誤差）→ 真的 0（v2.169.0）：
    標籤、標題不會寫「+8.674e-16 mT」，log 軸也不會被拉到 1e-19。只動不到最大值 1e-12 倍的，真的量很小的點不受影響。"""
    a = np.asarray(a, dtype=float)
    top = np.nanmax(np.abs(a)) if a.size and np.isfinite(a).any() else 0.0
    if top > 0:
        a = np.where(np.abs(a) < 1e-12 * top, 0.0, a)
    return a


def compute_ranges(ds) -> dict:
    """每個掃描軸的 (最小, 最大, 路徑)，給資料清單的「掃描範圍」「B 範圍」「Vg 範圍」等欄位用。
    路徑見 sweep_path；2D 的快軸只看第一條（第一個慢軸數值的那一段）。"""
    out = {}
    dep = ds.dependents[0] if ds.dependents else None
    data = ds.tables.get(dep, ds.data) if dep else ds.data
    names = [n for n in ds.setpoints if n in data or n in ds.data]
    slow = None
    if len(names) >= 2:
        try:
            slow = order_setpoints({n: np.asarray(data.get(n, ds.data.get(n)), float) for n in names}, names)[0]
        except Exception:
            slow = None
    first_row = None
    if slow is not None:
        sv = np.asarray(data.get(slow, ds.data.get(slow)), float)
        ch = np.flatnonzero(np.diff(sv) != 0)
        first_row = int(ch[0]) + 1 if ch.size else sv.size
    shape = evenout.shape(sv, np.asarray(data.get(next(n for n in names if n != slow), ()), float)) if slow is not None and len(names) == 2 else None      # 每一條不一樣多（v2.218.0 起）
    for name in ds.setpoints:
        arr = data.get(name)
        if arr is None:
            arr = ds.data.get(name)
        if arr is None:
            arr = next((t[name] for t in ds.tables.values() if name in t), None)
        if arr is None:
            continue
        v = np.asarray(arr, float)
        fin = v[np.isfinite(v)]
        if not fin.size:
            continue
        seg = v[:first_row] if (first_row and name != slow) else v
        out[name] = (float(fin.min()), float(fin.max()), sweep_path(seg))
        if first_row and name != slow:                    # v2.150.0：2D 的快軸多記「一條幾點」（清單的「每步」用）
            if shape:                                     # 每一條量到不同的地方：寫全部加起來的範圍，不是第一條的
                out[name] = (*out[name][:2], [out[name][0], out[name][1]][::1 if seg[-1] >= seg[0] else -1])
            out[name] = out[name] + (shape or (int(first_row),))
    return out


def grid_shape(ranges, n_points):
    """2D：(一條幾點, 幾條)；不知道 → (None, None)。一條幾點是 compute_ranges 記在快軸那一格第 4 個的；每一條不一樣多的，第 5 個是幾條。"""
    v = next((v for v in (ranges or {}).values() if len(v) > 3 and v[3]), None)
    if not v or int(v[3]) < 1:
        return None, None
    return int(v[3]), int(v[4]) if len(v) > 4 else int(n_points) // int(v[3])


def is_empty(ds) -> bool:
    """這筆 run 一個量測值都沒有（正在量、還沒寫進第一個點；量測被中斷；或量測值全部是空的）。"""
    names = list(ds.dependents) or [n for n in ds.data if n not in ds.setpoints]
    for n in names:
        t = ds.tables.get(n)
        arr = t.get(n) if t is not None and n in t else ds.data.get(n)
        if arr is None:
            continue
        try:
            if np.isfinite(np.asarray(arr, float)).any():
                return False
        except (TypeError, ValueError):                   # 不是數字（文字欄位）：有東西就算有
            if len(arr):
                return False
    return True


@dataclass
class Dataset:
    run_id: int
    info: RunInfo
    data: dict                      # 參數名稱 -> np.ndarray
    units: dict = field(default_factory=dict)
    labels: dict = field(default_factory=dict)
    dependents: list = field(default_factory=list)
    setpoints: list = field(default_factory=list)
    tables: dict = field(default_factory=dict)   # 量測值分開存的時候：量測值名稱 -> 它自己那幾列的資料
    raw_units: dict = field(default_factory=dict)  # v2.89.1：資料庫裡原本寫的單位（例如 nA；units 是換成 SI 之後的）
    over: dict = field(default_factory=dict)       # v2.206.0：儀器寫「超出量程」（9.9e37）、已經當作沒有量到的點：量測值名稱 -> 幾點

    # ---- 常用欄位自動判斷 ----
    def current_name(self) -> str:
        for name in ("appl_current",):
            if name in self.data:
                return name
        for name in self.setpoints:
            if self.units.get(name) == "A" and not name.endswith("_field"):
                return name
        raise KeyError(f"Run {self.run_id}: 找不到電流參數，現有參數 {list(self.data)}")

    def voltage_name(self, preferred: str | None = None) -> str:
        if preferred and preferred in self.data:
            return preferred
        for name in self.dependents:
            if self.units.get(name) == "V":
                return name
        if self.dependents:
            return self.dependents[0]
        raise KeyError(f"Run {self.run_id}: 找不到量測電壓參數")

    def field_name(self) -> str | None:
        for name in self.data:
            if name.endswith("_field"):
                return name
        return None

    def xy(self, x: str | None = None, y: str | None = None):
        """回傳 (I [A], V [V]) 的 1D 陣列。"""
        x = x or self.current_name()
        y = self.voltage_name(y)
        return self.data[x].copy(), self.data[y].copy()

    # ---- 一般化的資料（不限 I→V）----
    def curve(self, measured: str | None = None) -> Curve:
        """1D：回傳 Curve（掃描軸 → 量測值），單位 SI。"""
        if len(self.setpoints) != 1:
            raise ValueError(f"Run {self.run_id} 有 {len(self.setpoints)} 個掃描軸，不是 1D 資料")
        x = self.setpoints[0]
        y = measured if measured in self.data else (self.dependents[0] if self.dependents else None)
        if y is None:
            raise KeyError(f"Run {self.run_id}: 找不到量測值")
        data = self.data if not self.dependents or y == self.dependents[0] else self.tables.get(y, self.data)      # v2.224.0：分開存的第二個量測值在它自己那幾列（以前整條是空的）
        return Curve(Axis(x, self.units.get(x, ""), clean_zero(data[x].copy())),
                     Axis(y, self.units.get(y, ""), data[y].copy()),
                     detect_mode(self.units.get(x, ""), self.units.get(y, ""), x))

    def map2d(self, measured: str | None = None) -> Map2D:
        """2D：回傳 Map2D（慢軸 × 快軸 → 量測值），陣列形狀 (N_slow, N_fast)。"""
        if len(self.setpoints) < 2:
            raise ValueError(f"Run {self.run_id} 只有一個掃描軸，不是 2D 資料")
        if len(self.setpoints) > 2:
            raise NotImplementedError(f"Run {self.run_id} 有 {len(self.setpoints)} 個掃描軸，"
                                      "3 維以上的資料還沒有分析功能（見 擴充指南.md）")
        z = measured if measured in self.data else self.dependents[0]
        cache = self.__dict__.setdefault("_map_cache", {})   # 整理成格子只做一次（換功能、換參數都直接用）
        hit = cache.get(z)
        if hit is None:
            data = self.tables.get(z, self.data)
            slow, fast = order_setpoints(data, self.setpoints)
            got = evenout.even(data[slow], data[fast], data[z])  # 每個磁場的電流點不一樣多 → 換到同一組電流（v2.218.0）；一般的圖 = None
            S, F, Z = got[:3] if got else reshape_grid(data[slow], data[fast], data[z])
            F, Z, turned = unfold(F, Z)                          # 蛇形掃的：每一條翻成一樣的順序（v2.208.0）
            S, F = clean_zero(S), clean_zero(F)
            u = self.units
            fixed = by_bias(slow, fast, z, u) and getattr(self.info, "mode", "") in ("current_bias", "voltage_bias")
            if fixed:                                            # 固定電流掃磁場 → 每個磁場一條 I–V（v2.213.0）
                S, F, Z = turn_axes(S, F, Z)
                slow, fast, turned = fast, slow, None
            hit = cache[z] = Map2D(Axis(slow, u.get(slow, ""), S), Axis(fast, u.get(fast, ""), F),
                                   Axis(z, u.get(z, ""), Z), detect_mode(u.get(fast, ""), u.get(z, ""), fast), turned, fixed, got[3] if got else None)
        from dataclasses import replace
        return replace(hit, slow=replace(hit.slow, values=hit.slow.values.copy()),
                       fast=replace(hit.fast, values=hit.fast.values.copy()),
                       z=replace(hit.z, values=hit.z.values.copy()))

    def grid(self, y: str | None = None):
        """2D 量測（磁場 x 電流）整理成 (B, I, V) 三個 (NB, NI) 陣列，單位 T, A, V。

        和 notebook 一樣：以「第一次磁場改變的位置」決定每個磁場有幾個電流點。
        """
        b_name = self.field_name()
        if b_name is None:
            raise ValueError(f"Run {self.run_id} 不是磁場掃描（沒有 *_field 參數）")
        B = self.data[b_name]
        I = self.data[self.current_name()]
        V = self.data[self.voltage_name(y)]
        total = min(len(B), len(I), len(V))
        B, I, V = B[:total], I[:total], V[:total]
        got = evenout.even(B, I, V)                              # 每個磁場的電流點不一樣多（v2.218.0）
        if got:
            return got[:3]
        changes = np.flatnonzero(B != B[0])
        NI = int(changes[0]) if len(changes) else total
        if NI <= 0:
            raise ValueError("無法判斷每個磁場的電流點數")
        NB = total // NI
        used = NB * NI
        return (B[:used].reshape(NB, NI), I[:used].reshape(NB, NI),
                V[:used].reshape(NB, NI))


_XY_RE = re.compile(r"^(.*?)([ _]?)([XxYy])$")


def xy_pairs(names, units=None):
    """lock-in 的 X、Y 兩個通道（例如 lockin_X / lockin_Y、SR830_x / SR830_y）：回傳 [(X 名稱, Y 名稱, R 名稱, θ 名稱)]。
    單位要一樣（都是 V 或都是 A）。"""
    units = units or {}
    found = {}
    for n in names:
        m = _XY_RE.match(str(n))
        if m and m.group(1):
            found.setdefault((m.group(1), m.group(2)), {})[m.group(3).upper()] = n
    out = []
    for (base, sep), d in found.items():
        if "X" in d and "Y" in d and units.get(d["X"], "") == units.get(d["Y"], ""):
            out.append((d["X"], d["Y"], f"{base}{sep}R", f"{base}{sep}θ"))
    return out


def polar(x, y):
    """(R, θ [deg])：R = √(X² + Y²)、θ = atan2(Y, X)（像 plottr 的 Mag / Phase）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    return np.hypot(x, y), np.degrees(np.arctan2(y, x))


def add_polar(ds):
    """有 X、Y 兩個通道時多兩個算出來的量測值 R、θ（介面「量測通道」選得到；已經有量 R 的就不另外算 R）。"""
    for xn, yn, rn, tn in xy_pairs(ds.dependents, ds.units):
        if xn not in ds.data or yn not in ds.data or len(ds.data[xn]) != len(ds.data[yn]):
            continue
        R, TH = polar(ds.data[xn], ds.data[yn])
        for name, vals, unit in ((rn, R, ds.units.get(xn, "")), (tn, TH, "deg")):
            if name in ds.data:
                continue
            ds.data[name] = vals
            ds.units[name] = unit
            ds.labels[name] = name
            ds.dependents.append(name)
            tx, ty = ds.tables.get(xn), ds.tables.get(yn)
            if tx is not None and ty is not None and len(tx[xn]) == len(ty[yn]):
                t = dict(tx)
                t[name] = polar(tx[xn], ty[yn])[0 if name == rn else 1]
                ds.tables[name] = t
    return ds


LOCK_RETRY_S = (0.2, 0.4, 0.8, 1.6)      # 「database is locked」：量測程式正在寫入時，短暫等一下再讀


def is_locked_error(e):
    """量測進行中常見的暫時錯誤（寫入中被鎖住），等一下就好。"""
    msg = str(e).lower()
    return isinstance(e, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


def with_lock_retry(fn, waits=LOCK_RETRY_S, sleep=None):
    """執行 fn()；遇到 database is locked 就等 0.2、0.4、0.8、1.6 秒重試（共約 3 秒），其他錯誤直接丟出。"""
    import time as _t
    sleep = sleep or _t.sleep
    for w in (*waits, None):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if w is None or not is_locked_error(e):
                raise
            sleep(w)


def shape_points(text):
    from .eta import shape_points as _sp
    return _sp(text)


FEW_BIAS = 8             # 固定電流掃磁場、電流不到這麼多個：看的是 V 對磁場，不換成每個磁場一條 I–V


def _slow_points(text, name):
    """run_description 寫的格子：慢軸幾個點；沒有寫 → 0。"""
    try:
        s = (json.loads(text).get("shapes") or {}).get(name) or ()
        return int(s[0]) if len(s) == 2 else 0
    except (ValueError, KeyError, TypeError, AttributeError):
        return 0


def _raw_units(text):
    """run_description 裡每一欄原本的單位（沒有換成 SI）。"""
    try:
        return {s["name"]: str(s.get("unit") or "") for s in json.loads(text)["interdependencies"]["paramspecs"]}
    except (ValueError, KeyError, TypeError):
        return {}


def _parse_description(text):
    """run_description（JSON）→ (units, depends_on)"""
    units, deps = {}, {}
    try:
        desc = json.loads(text)
        for spec in desc["interdependencies"]["paramspecs"]:
            units[spec["name"]] = base_unit(spec.get("unit", ""))[0]      # v2.89.1：nA → A（數值在讀資料時換）
            deps[spec["name"]] = spec.get("depends_on", [])
    except Exception:
        _swallowed()
    return units, deps


def prefixed_units(text):
    """run_description 裡帶前綴的單位：{參數: 原本的單位}（例如 appl_current: nA）；都是 SI → {}。"""
    out = {}
    try:
        for spec in json.loads(text)["interdependencies"]["paramspecs"]:
            u = spec.get("unit", "")
            if base_unit(u)[1] != 1.0:
                out[spec["name"]] = u
    except Exception:
        _swallowed()
    return out


def table_rows(con, table) -> int:
    """結果表的資料點數。qcodes 的結果表只會往後加（id INTEGER PRIMARY KEY 從 1 連號），所以最大的 rowid 就是筆數：
    只讀 B-tree 最後一頁，不用像 count(*) 把整張表讀一遍（.db 放在 SynologyDrive / 網路磁碟時差很多）。
    沒有 rowid 的表（WITHOUT ROWID）才退回 count(*)。"""
    try:
        n = con.execute(f'select max(rowid) from "{table}"').fetchone()[0]
    except sqlite3.OperationalError as e:
        if is_locked_error(e) or "rowid" not in str(e).lower():
            raise
        n = con.execute(f'select count(*) from "{table}"').fetchone()[0]
    return int(n or 0)


class QDB:
    """一個 qcodes .db 檔。只讀，不會修改檔案。"""

    def __init__(self, path: str, channels: dict | None = None):
        """channels：🔌 指定通道的設定（core/chanmap）；None = 讀這個資料庫存的，{} = 照資料庫原本的名稱。"""
        path = os.path.abspath(os.path.expanduser(str(path)))
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        self.path = path
        self._chan_arg = channels
        self.channels = {} if channels is None else chanmap.clean(channels)
        self._fixes: dict = {}                      # ✎ 改過的標籤（relabel.py）：讀 run 清單時套用，.db 不動
        self._runs: list[RunInfo] | None = None
        self._by_id: dict = {}                      # run 編號 → RunInfo（v2.165.0：以前每次都從頭找）
        self._seen: dict = {}                       # run 編號 → (結果表, 開始, 結束, GUID)：下次重新整理時看得出哪幾筆沒有變
        self._tail: dict = {}                       # 正在量的那一筆已經讀進來的列：{(run, 表, 欄位): (最後一列的 id, 陣列)}

    # 以唯讀模式開啟；SynologyDrive 等同步資料夾上 -wal/-shm 檔正常存在
    def _connect(self):
        uri = "file:" + self.path.replace("\\", "/").replace("?", "%3f").replace("#", "%23") + "?mode=ro"
        try:
            con = sqlite3.connect(uri, uri=True)
            con.execute("select 1 from runs limit 1")
            return con
        except sqlite3.Error as e:
            if is_locked_error(e):                  # 寫入中：交給 with_lock_retry 等一下再試
                raise
            return sqlite3.connect(self.path)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)

    def runs(self, refresh: bool = False) -> list[RunInfo]:
        if self._runs is not None and not refresh:
            return self._runs
        return self.update_runs(full=True)[0]

    def update_runs(self, full: bool = False):
        """重新讀 run 清單，回傳 (全部, 新的編號, 有變的編號)。

        v2.165.0（使用者 2026-12-26：400 多筆就卡）：qcodes 的 run 量完（有結束時間）就不會再變，所以沿用上次讀到的那一筆
        （連算好的範圍一起），只讀新的和還沒量完的。以前正在量的時候每 10 秒 400 筆全部重讀、重新解析一次。
        full = 全部重讀（F5）；內容沒變的，算好的範圍還是留著。可以在背景執行緒叫。"""
        old = {} if self._runs is None else self._by_id
        if self._chan_arg is None:
            chan = chanmap.load(self.path)
            if chan != self.channels:
                full = True                         # 🔌 指定通道改過：每一筆的名稱、單位都要重算
            self.channels = chan
        fixes = relabel.load(self.path)
        if fixes != self._fixes:
            full = True                             # ✎ 標籤改過（別的視窗、別台電腦）：每一筆的溫度、磁場都要重看
        self._fixes = fixes
        keep = {} if full or not old else self._seen
        rows, counts, seen = with_lock_retry(lambda: self._read_runs(keep))
        fresh = {int(row[0]): self._info_from(row, counts) for row in rows}
        out, new, changed = [], set(), set()
        for rid in seen:                             # 照編號排好的
            was, r = old.get(rid), fresh.get(rid)
            if r is None:
                r = was
            elif was is None:
                new.add(rid)
            elif was.n_points == r.n_points and was.guid == r.guid and was.chan_sig == r.chan_sig:
                r.ranges = was.ranges
                if (was.duration_s == was.duration_s) != (r.duration_s == r.duration_s) or was.exp_name != r.exp_name or was.start != r.start:
                    changed.add(rid)                 # 剛量完（點數一樣）、名稱改了、剛開始（登記的時候還沒有開始時間；v2.224.0）
                elif not full:
                    r = was                          # 還沒量完、但是沒有新的點：沿用同一個物件
            else:
                changed.add(rid)
            out.append(r)
        ids = {r.run_id: r for r in out}
        self._seen, self._by_id, self._runs = seen, ids, out
        return out, (new if old else set(ids)), changed

    def _info_from(self, row, counts) -> RunInfo:
        """runs 表的一列 → RunInfo。"""
        (run_id, exp_id, exp_name, sample, table, counter, t0, t1, params, desc_text, guid) = row
        params_list = [p for p in (params or "").split(",") if p]
        # qcodes: load_or_create_experiment(name, sample_name)
        #   name        → 'IV'、'IV vs By'（量測種類）
        #   sample_name → 'IV_I+_1, V+_2, V-_3, I-_4, T_1.6K'（描述，溫度在這裡）
        kind = (exp_name or "").strip()
        raw = description = (sample or exp_name or "").strip()
        fix = self._fixes.get(relabel.key_of(run_id, guid))
        if fix and fix["raw"] == raw:               # v2.180.0：✎ 改過標籤的
            description = fix["desc"]
        parsed = self._parse_names(description, raw, exp_name)
        units, deps = _parse_description(desc_text)
        sig = chanmap.signature(self.channels, params_list)
        raw_u, came = prefixed_units(desc_text), {}
        if sig:                                     # v2.130.0：使用者指定過通道 → 換成軟體認得的名稱和單位
            came = chanmap.origins(self.channels, params_list, _raw_units(desc_text))
            _t0 = chanmap.targets(self.channels, params_list)
            raw_u = {n: u for n, u in raw_u.items() if n not in _t0}
            params_list, units, deps, _tg = chanmap.describe(self.channels, params_list, units, deps)
        field_axis = next((p for p in params_list if p.endswith("_field")), None)
        measured = [n for n in params_list if deps.get(n)] or params_list[-1:]
        # 掃描軸最多的量測值排前面（例如 meas_voltage_K2 依 Vg、I；每個 Vg 記一次的溫度排後面）
        measured.sort(key=lambda n: -len(deps.get(n, [])))
        setpoints = []
        for m in measured:
            for d in deps.get(m, []):
                if d not in setpoints:
                    setpoints.append(d)
        if not setpoints:
            setpoints = [n for n in params_list if n not in measured]
        if len(setpoints) == 2 and measured and by_bias(*setpoints, measured[0], units) and not 0 < _slow_points(desc_text, measured[0]) < FEW_BIAS:
            setpoints = setpoints[::-1]             # 固定電流掃磁場：當成每個磁場一條 I–V（v2.213.0，map2d 也這樣換）
        mode = detect_mode(units.get(setpoints[-1], "") if setpoints else "",
                           units.get(measured[0], "") if measured else "",
                           setpoints[-1] if setpoints else "")
        start = (datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S")
                 if t0 else "")
        duration = float(t1 - t0) if (t0 and t1) else float("nan")
        return RunInfo(
            run_id=int(run_id), exp_id=int(exp_id or 0),
            exp_name=description, sample_name=sample or "",
            kind=kind, parameters=params_list,
            n_points=int(counts.get(table, 0)), start=start,
            duration_s=round(duration, 1),
            T_K=parsed["T_K"], contacts=parsed["contacts"],
            sweep=parsed["sweep"], field_axis=field_axis,
            is_2d=len(setpoints) >= 2, table=table or "",
            setpoints=setpoints, measured=measured, units=units, mode=mode,
            ndim=max(len(setpoints), 1), db_path=self.path, guid=str(guid or ""),
            shape_total=shape_points(desc_text), raw_units=raw_u, chan_sig=sig, chan_from=came,
            raw_name=raw if description != raw else "",
        )

    @staticmethod
    def _parse_names(description, raw, exp_name):
        """描述（改過標籤的用改過的）→ 溫度、接點、方向；描述沒寫溫度時看實驗名稱（使用者自己把溫度拿掉的不看）。"""
        parsed = parse_exp_name(description)
        gone = description != raw and parse_exp_name(raw)["T_K"] is not None
        if parsed["T_K"] is None and exp_name and not gone:
            parsed = {**parsed, **{k: v for k, v in parse_exp_name(exp_name).items() if v}}
        return parsed

    def relabel(self, mapping):
        """✎ 改標籤：{run 編號: 新的描述（None、和資料庫寫的一樣 = 回到原本的）}。先存檔再改（存不了 → OSError，什麼都沒改）。
        改在同一個 RunInfo 上：已經讀進來的資料、清單、圖都跟著變，不用重讀。回傳 {run 編號: (以前的描述, 現在的描述)}，只有真的變了的。"""
        self.runs()
        fixes, todo = dict(relabel.load(self.path)), {}
        for rid, new in mapping.items():
            r = self.info(int(rid))
            raw = r.raw_name or r.exp_name
            new = raw if new is None else str(new).strip()
            if new == r.exp_name:
                continue
            key = relabel.key_of(r.run_id, r.guid)
            if new == raw:
                fixes.pop(key, None)
            else:
                fixes[key] = {"desc": new, "raw": raw}
            todo[r.run_id] = (r, raw, new)
        if not todo:
            return {}
        relabel.save(self.path, fixes)
        self._fixes = relabel.load(self.path)
        out = {}
        for rid, (r, raw, new) in todo.items():
            got = self._parse_names(new, raw, r.kind)
            out[rid] = (r.exp_name, new)
            r.exp_name, r.raw_name = new, raw if new != raw else ""
            r.T_K, r.contacts, r.sweep = got["T_K"], got["contacts"], got["sweep"]
        return out

    ASK_EACH = 200              # 要重讀的少於這麼多筆就一筆一筆問；再多就整張 runs 表讀一次

    def _read_runs(self, keep=None):
        """回傳 (要重讀的列, 點數, 現在有哪些 run：{編號: (結果表, 開始, 結束, GUID)})。
        keep = 上次看到的：量完了、四樣都一樣的就不用重讀。"""
        keep = keep or {}
        con = self._connect()
        try:
            cols = {c[1] for c in con.execute("pragma table_info(runs)")}
            guid = "r.guid" if "guid" in cols else "''"           # 很舊的 qcodes 沒有 guid 欄
            seen, need = {}, []
            for rid, table, t0, t1, g in con.execute(
                    f"select r.run_id, r.result_table_name, r.run_timestamp, r.completed_timestamp, {guid} from runs r order by r.run_id"):
                rid = int(rid)
                sig = seen[rid] = (table, t0, t1, g)
                if not t1 or keep.get(rid) != sig:
                    need.append(rid)
            need = sorted(set(need) | set(list(seen)[-3:]))       # 最後三筆一定重看一次點數（別的程式可能先寫結束時間才寫完點）
            sql = f"""select r.run_id, r.exp_id, e.name, e.sample_name,
                          r.result_table_name, r.result_counter,
                          r.run_timestamp, r.completed_timestamp, r.parameters,
                          r.run_description, {guid}
                   from runs r left join experiments e on r.exp_id = e.exp_id"""
            if len(need) > self.ASK_EACH:
                want = set(need)
                rows = [row for row in con.execute(sql + " order by r.run_id") if int(row[0]) in want]
            else:
                rows = [row for rid in need for row in con.execute(sql + " where r.run_id = ?", (rid,))]
            counts = {}
            for row in rows:          # 每個 run 的資料點數（result_counter 不是點數）
                table = row[4]
                try:
                    counts[table] = table_rows(con, table)
                except sqlite3.OperationalError as e:
                    if is_locked_error(e):
                        raise                        # 寫入中：整個重讀，不要把點數記成 0
                    counts[table] = 0
                except sqlite3.Error:
                    counts[table] = 0
            have = {int(row[0]) for row in rows}
            for rid in need:                         # 列清單和讀內容之間被刪掉的（幾乎不會發生）
                if rid not in have:
                    seen.pop(rid, None)
            return rows, counts, seen
        finally:
            con.close()

    def run_by_guid(self, guid: str):
        """用 qcodes GUID 找 run；找不到回傳 None。"""
        g = str(guid or "").strip().lower()
        return next((r for r in self.runs() if g and r.guid.lower() == g), None)

    def measure_spec(self, run_id: int):
        """這筆 run 當時的量測設定（LowTempAnalysis 的 🔬 量測寫的 spec：掃什麼、範圍、點數…）；不是它量的 → None。
        模擬的寫在 snapshot 的 lta_measure，qcodes 寫的在 runs 表的 lta_measure 欄（add_metadata）。只讀。"""
        snap = self.snapshot(run_id) or {}
        meta = snap.get("lta_measure")
        if not isinstance(meta, dict):
            def read():
                con = self._connect()
                try:
                    cols = {c[1] for c in con.execute("pragma table_info(runs)")}
                    if "lta_measure" not in cols:
                        return None
                    row = con.execute("select lta_measure from runs where run_id=?", (int(run_id),)).fetchone()
                    return row[0] if row else None
                finally:
                    con.close()
            try:
                meta = json.loads(with_lock_retry(read) or "null")
            except (TypeError, ValueError):
                meta = None
        spec = meta.get("spec") if isinstance(meta, dict) else None
        return dict(spec) if isinstance(spec, dict) and spec.get("sweep") else None

    def snapshot(self, run_id: int):
        """量測時的儀器設定（qcodes runs 表的 snapshot 欄，JSON）；沒有存、看不懂 → None。"""
        def read():
            con = self._connect()
            try:
                cols = {c[1] for c in con.execute("pragma table_info(runs)")}
                if "snapshot" not in cols:
                    return None
                row = con.execute("select snapshot from runs where run_id=?", (int(run_id),)).fetchone()
                return row[0] if row else None
            finally:
                con.close()
        text = with_lock_retry(read)
        if not text:
            return None
        try:
            snap = json.loads(text)
        except (TypeError, ValueError):
            return None
        return snap if isinstance(snap, dict) and snap else None

    def info(self, run_id: int) -> RunInfo:
        self.runs()
        r = self._by_id.get(int(run_id))
        if r is None:
            raise KeyError(f"{self.name} 裡沒有 run {run_id}")
        return r

    CHUNK = 4000                # 一次搬幾列：整張表一次轉成數字時別的執行緒完全不能動（16 萬點約 0.1 秒），畫面會頓一下

    def _read_table(self, con, info, cols):
        """結果表的這幾欄 → 二維陣列。還沒量完的那一筆：記得上次讀到哪一列，下次只讀新的（結果表只會往後加）。"""
        live = info.duration_s != info.duration_s
        key = (info.run_id, info.table, info.guid, tuple(cols))
        last, parts = 0, []
        if key in self._tail:
            last, got = self._tail[key]
            parts.append(got)
        try:
            cur = con.execute(f'select id, {", ".join(chr(34) + c + chr(34) for c in cols)} from "{info.table}"'
                              + (f" where id > {int(last)}" if last else "") + " order by id")
        except sqlite3.OperationalError as e:
            if is_locked_error(e) or "id" not in str(e).lower():
                raise
            cur, live, last, parts = None, False, 0, []          # 沒有 id 欄的表（不是 qcodes 寫的）：照原本的順序整張讀
            con_rows = con.execute(f'select {", ".join(chr(34) + c + chr(34) for c in cols)} from "{info.table}"').fetchall()
            return np.array(con_rows, dtype=float) if con_rows else np.empty((0, len(cols)))
        while True:
            rows = cur.fetchmany(self.CHUNK)
            if not rows:
                break
            last = max(last, int(rows[-1][0] or 0))
            parts.append(np.array(rows, dtype=float)[:, 1:])
        arr = np.concatenate(parts) if len(parts) > 1 else (parts[0] if parts else np.empty((0, len(cols))))
        self._tail = {key: (last, arr)} if live and len(arr) else {k: v for k, v in self._tail.items() if k != key}
        return arr

    def load(self, run_id: int) -> Dataset:
        info = self.info(run_id)
        got = {}

        def read():
            con = self._connect()
            try:
                desc_text = con.execute(
                    "select run_description from runs where run_id=?", (int(run_id),)
                ).fetchone()[0]
                cols = [c[1] for c in con.execute(f'pragma table_info("{info.table}")')]
                cols = [c for c in cols if c != "id"]
                units, labels, deps = {}, {}, {}
                try:
                    desc = json.loads(desc_text)
                    for spec in desc["interdependencies"]["paramspecs"]:
                        units[spec["name"]] = spec.get("unit", "")
                        labels[spec["name"]] = spec.get("label", spec["name"])
                        deps[spec["name"]] = spec.get("depends_on", [])
                except Exception:
                    _swallowed()
                cfg = self.channels if info.chan_sig else {}
                scale, use = {}, cols
                if cfg:                                 # v2.130.0：🔌 指定通道（名稱、單位、倍數一起換；忽略的欄不讀）
                    scale = {n: chanmap.factor(cfg, n, units.get(n, "")) for n in cols}
                    _p, si_units, deps, tg = chanmap.describe(cfg, cols, {n: base_unit(units.get(n, ""))[0] for n in cols}, deps)
                    use = [n for n in cols if tg.get(n, n) is not None]
                arr = self._read_table(con, info, use)
                if cfg:
                    labels = {tg.get(n, n): labels.get(n, n) for n in use}
                    units = {tg.get(n, n): si_units.get(tg.get(n, n), "") for n in use}
                    scale = {tg.get(n, n): scale[n] for n in use}
                    use = [tg.get(n, n) for n in use]
                got.update(units=units, labels=labels, deps=deps, cfg=cfg, scale=scale, cols=use)
                return arr
            finally:
                con.close()
        arr = with_lock_retry(read)
        units, labels, deps, cfg, scale, cols = (got[k] for k in ("units", "labels", "deps", "cfg", "scale", "cols"))
        dependents = [n for n in cols if deps.get(n)]
        setpoints = [n for n in info.setpoints if n in cols] or [n for n in cols if n not in dependents]

        tables = {}
        # 和 qcodes get_parameter_data 一樣：丟掉量測值是空的列
        if dependents and len(arr):
            fin = {d: np.isfinite(arr[:, cols.index(d)]) for d in dependents}
            keep = np.all(np.vstack(list(fin.values())), axis=0)
            counts = {d: int(m.sum()) for d, m in fin.items()}
            if keep.sum() >= 0.5 * max(counts.values()):
                arr = arr[keep]                     # 所有量測值存在同一列（一般情況）
            else:
                # 量測值分開存（例如每個閘極電壓另外記一次溫度）：每個量測值用它自己的那幾列，
                # 主要的量測值 = 掃描軸最完整、點數最多的那個（例如 meas_voltage_K2）
                dependents = sorted(dependents, key=lambda d: (-len(set(deps.get(d, [])) & set(setpoints)),
                                                               -counts[d], units.get(d) != "V"))
                tables = {d: {c: arr[fin[d], i].copy() for i, c in enumerate(cols)} for d in dependents}
                arr = arr[fin[dependents[0]]]
        data = {c: arr[:, i].copy() for i, c in enumerate(cols)}
        raw_units, over = dict(units), {}
        for t in (data, *tables.values()):              # v2.206.0：儀器的「超出量程」代號不是電壓，整張圖的刻度會變成 10²⁶
            for d in dependents:
                if d in t:
                    t[d], n = limits.unover(t[d])
                    if n:
                        over[d] = max(n, over.get(d, 0))
        for c in cols:                                  # v2.89.1：帶前綴的單位（nA、μV…）→ SI，數值一起換
            base, f = base_unit(units.get(c, "")) if not cfg else (units.get(c, ""), scale.get(c, 1.0))
            if f != 1.0:
                data[c] = data[c] * f
                for t in tables.values():
                    if c in t:
                        t[c] = t[c] * f
                units[c] = base
        return add_polar(Dataset(run_id=int(run_id), info=info, data=data, units=units,
                                 labels=labels, dependents=dependents, setpoints=setpoints, tables=tables,
                                 raw_units=raw_units, over=over))

    # ---- 依條件挑 run ----
    def select(self, kind=None, name_contains=None, contacts=None, T_range=None,
               sweep=None, field_axis=None, run_range=None, exclude=None,
               duplicates="all", min_points=0) -> list[RunInfo]:
        """依條件挑選 run。duplicates = 'all' | 'latest' | 'first'（同溫度只留一筆）。"""
        exclude = set(int(x) for x in (exclude or []))
        sel = []
        for r in self.runs():
            if r.run_id in exclude:
                continue
            if kind is not None and r.kind != kind:
                continue
            if name_contains:
                needles = [name_contains] if isinstance(name_contains, str) else name_contains
                if not all(n in r.exp_name for n in needles):
                    continue
            if contacts and (r.contacts or "").replace(" ", "") != contacts.replace(" ", ""):
                continue
            if T_range is not None:
                if r.T_K is None or not (T_range[0] - 1e-9 <= r.T_K <= T_range[1] + 1e-9):
                    continue
            if sweep is not None:
                if str(sweep).lower() == "none":
                    if r.sweep is not None:      # 只要名稱沒有標掃描方向的
                        continue
                elif r.sweep != sweep:
                    continue
            if field_axis is not None and r.field_axis != field_axis:
                continue
            if run_range is not None and not (run_range[0] <= r.run_id <= run_range[1]):
                continue
            if r.n_points < min_points:
                continue
            sel.append(r)
        if duplicates in ("latest", "first"):
            by_T = {}
            for r in sel:
                key = r.T_K if r.T_K is not None else ("run", r.run_id)
                if key not in by_T or duplicates == "latest":
                    by_T[key] = r
            sel = sorted(by_T.values(), key=lambda r: r.run_id)
        return sel

    def table(self, runs=None) -> str:
        """類似 qc.experiments() 的文字總表。"""
        runs = runs if runs is not None else self.runs()
        lines = [f"{'run':>4}  {'量測':<10} {'T(K)':>6}  {'pts':>6}  {'start':<19}  name"]
        for r in runs:
            T = f"{r.T_K:6.3g}" if r.T_K is not None else "     -"
            lines.append(f"{r.run_id:>4}  {r.mode_short[:10]:<10} {T}  {r.n_points:>6}  "
                         f"{r.start:<19}  {r.exp_name}")
        return "\n".join(lines)
