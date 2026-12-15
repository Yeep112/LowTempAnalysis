"""量測時的儀器設定（qcodes 的 snapshot）：讀、攤平成「路徑 → 值」、比較兩筆 run 差在哪。

qcodes 每個 run 在 runs 表的 snapshot 欄存一份 JSON（有 Station 時才有）：
    {"station": {"instruments": {"lockin": {"parameters": {"frequency": {"value": 17.7, "unit": "Hz", "ts": ...}}}}}}
介面（工具列「ⓘ」、run 清單右鍵）用 gui/snapshot_ui.py 顯示成可以搜尋的樹狀清單（像 plottr 的 Show Info）。
"""
from __future__ import annotations

import json
import math

# 這些層只是容器，畫面上不用多一層（lockin › frequency 就好，不用 station › instruments › lockin › parameters › frequency）
SKIP_LEVELS = ("station", "instruments", "parameters", "submodules", "channels")
# 參數裡沒有用的欄位（時間戳記、內部設定），不顯示也不比較
NOISE = {"__class__", "ts", "raw_value", "full_name", "instrument", "instrument_name", "inter_delay", "post_delay",
         "vals", "name", "label", "docstring", "validators", "functions", "unit", "value", "source_parameters",
         "scale", "offset"}


def read(db, run_id):
    """這一筆的 snapshot（dict）；沒有存 → None。db：QDB 或 .db 路徑。"""
    from .db import QDB
    q = db if hasattr(db, "snapshot") else QDB(str(db))
    return q.snapshot(run_id)


def _fmt(v):
    if isinstance(v, bool) or v is None:
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "nan"
        return f"{v:.6g}"
    if isinstance(v, (list, tuple)):
        if len(v) <= 8 and all(not isinstance(x, (dict, list, tuple)) for x in v):
            return "[" + ", ".join(_fmt(x) for x in v) + "]"
        return f"[{len(v)} 個]"
    s = str(v)
    return s if len(s) <= 200 else s[:200] + "…"


def _is_param(d):
    """qcodes 參數的 snapshot：有 value（還有 unit / __class__ / ts 之一）。"""
    return isinstance(d, dict) and "value" in d and any(k in d for k in ("unit", "__class__", "ts", "raw_value"))


def flatten(snap):
    """snapshot → [(路徑 tuple, 值文字)]，照原本的順序。參數寫成「值 單位」。"""
    out = []

    def walk(node, path, names=False):
        """names：node 是「參數名稱 → 參數」（parameters 底下），名稱不過濾（儀器常有叫 offset、name 的參數）。"""
        if _is_param(node):
            unit = str(node.get("unit") or "").strip()
            out.append((path, _fmt(node.get("value")) + (f" {unit}" if unit else "")))
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k in NOISE and path and not names:
                    continue
                walk(v, path if k in SKIP_LEVELS else path + (str(k),), names=k in ("parameters", "instruments",
                                                                                   "submodules", "channels"))
            return
        if isinstance(node, (list, tuple)) and node and any(isinstance(x, (dict, list, tuple)) for x in node):
            for i, v in enumerate(node):
                walk(v, path + (f"[{i}]",))
            return
        if path and node is not None:
            out.append((path, _fmt(node)))

    if isinstance(snap, dict):
        walk(snap, ())
    return out


def diff(a, b):
    """兩份攤平的設定比較：[(路徑, A 的值, B 的值)]，只列不一樣的（一邊沒有就是 "—"）。照 A 的順序，B 多的接在後面。"""
    da, db_ = dict(a), dict(b)
    keys = [p for p, _v in a] + [p for p, _v in b if p not in da]
    return [(p, da.get(p, "—"), db_.get(p, "—")) for p in keys if da.get(p, "—") != db_.get(p, "—")]


def text_of(rows, two=False, names=("A", "B")):
    """複製用的文字：一行一個「路徑：值」（比較時「路徑：A → B」）。"""
    lines = []
    for r in rows:
        path = " › ".join(r[0])
        lines.append(f"{path}：{r[1]} → {r[2]}" if two else f"{path}：{r[1]}")
    if two and lines:
        lines.insert(0, f"（{names[0]} → {names[1]}）")
    return "\n".join(lines)


def short_name(path, others=()):
    """畫面上用的短名字：參數名稱（例如 frequency）；別的儀器也有同名參數時加上儀器（lockin.frequency）。"""
    path = tuple(path)
    if not path:
        return ""
    clash = any(tuple(o) != path and tuple(o)[-1:] == path[-1:] for o in others)
    return ".".join(path[-2:]) if clash and len(path) >= 2 else path[-1]


def number(text):
    """「17.77 Hz」→ 17.77、「True」→ 1、看不懂 → None（排序、篩選用）。"""
    t = str(text or "").strip()
    if t in ("True", "False"):
        return 1.0 if t == "True" else 0.0
    try:
        return float(t.split()[0]) if t else None
    except (ValueError, IndexError):
        return None


def fig_line(values, others=()):
    """圖的標題下面那一行：values = [(路徑, [每一筆的值文字…])] → 「frequency = 17.77 Hz、volt = −20 … −17 V」。
    每一筆都一樣寫一個值；不一樣寫最小 … 最大（數字）或「各筆不同」。"""
    parts = []
    for path, vals in values:
        vals = [v for v in vals if v not in (None, "", "—")]
        if not vals:
            continue
        name = short_name(path, others)
        uniq = list(dict.fromkeys(vals))
        if len(uniq) == 1:
            txt = uniq[0]
        else:
            nums = [(number(v), v) for v in uniq]
            if all(n is not None for n, _v in nums):
                lo, hi = min(nums)[1], max(nums)[1]
                unit = " ".join(str(hi).split()[1:])
                txt = f"{str(lo).split()[0]} … {str(hi).split()[0]}" + (f" {unit}" if unit else "")
            else:
                txt = "各筆不同"
        parts.append(f"{name} = {txt.replace('-', '−') if number(txt) is not None or '…' in txt else txt}")
    return "、".join(parts)


def fake(run_id):
    """自我測試、示範用的假 snapshot（不是真的儀器）：頻率固定、閘極電壓和溫度依 run 改變。"""
    return {"station": {
        "instruments": {
            "lockin": {"__class__": "demo.Lockin", "name": "lockin", "functions": {},
                       "parameters": {"frequency": {"value": 17.77, "unit": "Hz", "ts": "2026-12-15 10:00:00"},
                                      "time_constant": {"value": 0.3, "unit": "s", "ts": "2026-12-15 10:00:00"},
                                      "amplitude": {"value": 0.1 if run_id % 2 else 0.05, "unit": "V"}}},
            "gate": {"__class__": "demo.Source", "parameters": {"volt": {"value": -20.0 + run_id, "unit": "V"},
                                                                 "output": {"value": True, "unit": ""}}},
            "fridge": {"parameters": {"T_mc": {"value": 0.03 + 0.001 * run_id, "unit": "K"}},
                       "submodules": {"ch1": {"parameters": {"heater": {"value": 0.0, "unit": "W"}}}}}},
        "parameters": {"note": {"value": f"demo run {run_id}", "unit": ""}},
        "components": {}, "config": None}}


def dumps(snap):
    return json.dumps(snap, ensure_ascii=False)
