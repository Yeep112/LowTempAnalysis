"""真實模式解鎖精靈的資料部分（v2.89.0；純函式，畫面在 unlock_ui.py）。

照「📋 還缺什麼」一項一項來：① 前置（授權、儀器）→ ② 輸出接法 → ③ 每個輸出的上限和速率 → ④ compliance、收尾 → ⑤ 最後確認。
**程式不填任何安全數值**：上限、速率、compliance 一律空白，只把 notebook 用過的值寫在旁邊給你參考。
最後一步打勾、按「確認並儲存」才會寫進設定檔（C.confirm_limits）；之後改任何上限都要重新確認。
"""
from __future__ import annotations

import copy
import math

from . import config as C

STEPS = ("前置", "輸出接法", "安全數值", "compliance 與收尾", "最後確認")
UNITS = {"current": "A", "gate": "V", "field": "T", "other": "V"}
# 輸出接法的範本：只有名稱和種類，參數（哪台儀器的哪個參數）一定要你填
TEMPLATE_ROWS = [("I", "current"), ("BG", "gate"), ("TG", "gate"), ("Bx", "field"), ("By", "field"), ("Bz", "field")]
SOURCE_HINTS = ("2400", "2440", "2450", "2401", "2410", "GS200", "Keithley_24")


class UnlockError(ValueError):
    pass


def _pos(v, what):
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise UnlockError(f"{what} 要是數字")
    if not (f > 0) or math.isinf(f):
        raise UnlockError(f"{what} 要大於 0")
    return f


def pre_items(cfg, authorized):
    """① 前置：[(說明, 好了?)]。"""
    return [("這台電腦有量測授權", bool(authorized)),
            ("有儀器設定（從 init_BF1.py 匯入）", bool(cfg.get("instruments")))]


def output_rows(cfg):
    """② 現在的輸出接法；還沒有就給範本列（參數空白）。"""
    outs = cfg.get("outputs") or {}
    if outs:
        return [{"name": n, "kind": o.get("kind", "other"), "param": o.get("param", ""), "unit": o.get("unit", ""),
                 "scale": o.get("scale", 1.0) if not o.get("scale_from") else o["scale_from"]} for n, o in outs.items()]
    return [{"name": n, "kind": k, "param": "", "unit": UNITS[k], "scale": 1.0} for n, k in TEMPLATE_ROWS]


def apply_outputs(cfg, rows):
    """② 存輸出接法：參數空白的列略過（不用的輸出）；改了參數或換算 → 上限要重新確認（指紋會變）。"""
    cfg = copy.deepcopy(cfg)
    old = cfg.get("outputs") or {}
    new = {}
    for r in rows:
        name = str(r.get("name") or "").strip()
        par = str(r.get("param") or "").strip()
        if not name or not par:
            continue
        if name in new:
            raise UnlockError(f"輸出名稱重複：{name}")
        kind = r.get("kind")
        if kind not in C.KINDS:
            raise UnlockError(f"{name}：種類要是 {'、'.join(C.KINDS)}")
        o = dict(old.get(name) or {})
        o.update(param=par, kind=kind, unit=str(r.get("unit") or UNITS.get(kind, "")))
        sc = r.get("scale", 1.0)
        if isinstance(sc, dict):
            o["scale_from"] = sc
            o.pop("scale", None)
        else:
            o["scale"] = _pos(sc, f"{name} 的換算倍率")
            o.pop("scale_from", None)
        o.setdefault("max_abs", None)
        o.setdefault("rate", None)
        o.setdefault("zero_on_stop", kind != "field")
        new[name] = o
    if not new:
        raise UnlockError("至少要有一個輸出（填「參數」，例如 ivvi.dac1）")
    cfg["outputs"] = new
    probs = [p for p in C.validate(cfg) if p.startswith("輸出")]
    if probs:
        raise UnlockError("；".join(probs))
    return cfg


def apply_limits(cfg, vals):
    """③ vals = {輸出: (上限, 速率)}；每個輸出都要填（大於 0），沒有預設值。"""
    cfg = copy.deepcopy(cfg)
    for name, o in (cfg.get("outputs") or {}).items():
        lim, rate = (vals.get(name) or (None, None))
        if lim in (None, "") or rate in (None, ""):
            raise UnlockError(f"{name} 的上限和速率都要填（程式不給預設值）")
        o["max_abs"] = _pos(lim, f"{name} 的上限")
        o["rate"] = _pos(rate, f"{name} 的速率")
    return cfg


def apply_safety(cfg, compliance, zero_field, gate_jump):
    """④ compliance（儀器 → A，空白 = 不設）、量完／停止時磁場要不要歸零、閘極一次改多少要先確認。"""
    cfg = copy.deepcopy(cfg)
    comp = {}
    for inst, v in (compliance or {}).items():
        if v not in (None, ""):
            comp[inst] = _pos(v, f"{inst} 的 compliance")
    cfg["compliance"] = comp
    s = cfg.setdefault("safety", {})
    s["zero_field_on_stop"] = bool(zero_field)
    s["big_change"] = dict(s.get("big_change") or {}, gate=_pos(gate_jump, "閘極「一次改多少要先確認」"))
    return cfg


def sources(cfg):
    """可能要設 compliance 的儀器（電壓源／電流源：2400、2440…）。"""
    out = []
    for name, d in (cfg.get("instruments") or {}).items():
        drv = str((d or {}).get("driver") or "")
        if any(h in drv or h in name for h in SOURCE_HINTS):
            out.append(name)
    return out


def summary(cfg):
    lines = []
    for n, o in (cfg.get("outputs") or {}).items():
        u = o.get("unit", "")
        lines.append(f"{n}（{o.get('kind')}，{o.get('param')}）：上限 ±{o.get('max_abs')} {u}、速率 {o.get('rate')} {u}/s")
    for inst, v in (cfg.get("compliance") or {}).items():
        lines.append(f"{inst} 的 compliance：{v:g} A")
    s = cfg.get("safety") or {}
    lines.append(f"閘極一次改超過 {((s.get('big_change') or {}).get('gate'))} V 要先確認")
    lines.append("安全停止時磁場" + ("也歸零" if s.get("zero_field_on_stop") else "不動（只歸零電流、閘極）"))
    return lines


def hints(rep, cfg):
    """notebook 用過的值 → {輸出名稱: "notebook 用過：…"}（只給參考，不會自動填）。"""
    nbs = (rep or {}).get("notebooks") or []
    ref = (nbs[0].get("reference") if nbs else None) or {}
    out = {}
    for n, o in (cfg.get("outputs") or {}).items():
        bits = []
        kind = o.get("kind")
        if kind == "gate":
            for p, v in (ref.get("gate_max") or {}).items():
                if p.lower().endswith(n.lower()):
                    bits.append(f"用到 ±{v:g} V")
            for p, v in (ref.get("gate_loop_rate") or {}).items():
                if p.lower().endswith(n.lower()):
                    bits.append(f"手動升降約 {v:g} V/s")
            jumps = [j for j in ref.get("gate_jumps") or [] if j["param"].lower().endswith(n.lower())]
            if jumps:
                vals = ", ".join(format(j["value"], "g") for j in jumps[:3])
                bits.append(f"有 {len(jumps)} 格一次直接設到 {vals} V")
        elif kind == "field":
            ax = n.lower().lstrip("b")[:1]
            for m, v in (ref.get("field_max") or {}).items():
                if m.lower().endswith(ax):
                    bits.append(f"掃到 {v:g} T")
            for m, v in (ref.get("ramp_rate") or {}).items():
                if m.lower().endswith(ax):
                    bits.append(f"ramp_rate {', '.join(f'{x:g}' for x in v)}（單位看控制器設定）")
        if bits:
            out[n] = "notebook " + "、".join(bits)
    comp = ref.get("compliance") or {}
    if comp:
        out["_compliance"] = "notebook 用過 compliance：" + "、".join(f"{k} {', '.join(f'{x:g}' for x in v)} A"
                                                                for k, v in comp.items())
    return out
