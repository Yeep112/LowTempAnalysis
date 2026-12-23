"""介面設定的軸名稱、閘極設定、圖例名稱 → 給批次分析（run_analysis.bat）、Jupyter 也能用。

介面存的地方：
  · 所有資料庫的預設：%LOCALAPPDATA%\\LowTempAnalysis\\gui_settings.json 的 "symbols"、"gate_roles"
  · 每個資料庫自己的：<db 資料夾>\\01 Figure\\gui\\per_run_settings.json → {db 檔名: {"__symbols__", "__axes__", "__runlabels__"}}

用法：
    names = load(db_path)          # {"symbols": {...}, "gate_roles": {...}, "run_labels": {run_id: 文字}}
    apply(names)                   # 之後 symbol()、微分符號都用自訂的名字
    relabel_figure(fig, names)     # 寫死在圖上的 I、V、dV/dI…（批次分析的圖）換成自訂的名字
"""
from __future__ import annotations
from .quiet import swallowed as _swallowed

import json
import os
import re

from . import measurement as M


def _settings_path():
    from . import paths as P                   # 和介面的 gui_settings.json 同一個（core/paths.py）
    return P.file("gui_settings.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def load(db_path):
    glob = _read(_settings_path())
    folder, name = os.path.dirname(os.path.abspath(db_path)), os.path.basename(db_path)
    per = (_read(os.path.join(folder, "01 Figure", "gui", "per_run_settings.json")).get(name) or {})
    symbols = dict(glob.get("symbols") or {})
    symbols.update(per.get("__symbols__") or {})
    roles = dict(glob.get("gate_roles") or {})
    roles.update(per.get("__axes__") or {})
    runl = {}
    for r, v in (per.get("__runlabels__") or {}).items():
        try:
            if v:
                runl[int(r)] = v
        except ValueError:
            pass
    gatecal = dict(glob.get("gatecal_default") or {})
    gatecal.update(per.get("__gatecal__") or {})
    units = dict(glob.get("param_units") or {})
    units.update(per.get("__units__") or {})
    kinds = dict(glob.get("param_kinds") or {})
    kinds.update(per.get("__kinds__") or {})
    return {"symbols": symbols, "gate_roles": roles, "run_labels": runl, "gatecal": gatecal,
            "units": {k: v for k, v in units.items() if v}, "kinds": kinds}


def apply(names):
    """設定 measurement 的自訂名稱（之後的 symbol()、軸標籤、微分符號都會用）。"""
    M.GATE_ROLES.clear()
    M.GATE_ROLES.update(names.get("gate_roles") or {})
    M.CUSTOM_SYMBOLS.clear()
    M.CUSTOM_SYMBOLS.update(names.get("symbols") or {})
    M.PARAM_UNIT.clear()
    M.PARAM_UNIT.update(names.get("units") or {})
    M.PARAM_KIND.clear()
    M.PARAM_KIND.update(names.get("kinds") or {})
    from . import gatecal as GC
    GC.apply(names.get("gatecal") or {})


def mapping(names, units=None):
    """{自動的符號（一般文字，例如 I、V、B⊥、V_g）: 自訂的寫法（mathtext）}；units = {參數: 單位}（資料庫裡的）。
    同一個自動符號對到兩個不同的自訂名稱時，用施加的量（名稱有 appl）那一個。"""
    units = units or {}
    out = {}
    for n, v in sorted((names.get("symbols") or {}).items(), key=lambda kv: ("appl" not in kv[0], kv[0])):
        if not v:
            continue
        unit = units.get(n) or _guess_unit(n)
        auto = M.plain(M.strip_unit(M.auto_symbol(n, unit)))
        if auto in out:
            continue
        sym = M.strip_unit(M.user_symbol(v))
        ms = M.math_sym(sym)
        out[auto] = f"${ms}$" if ms else sym
    return out


def _guess_unit(name):
    n = name.lower()
    if "current" in n or n.endswith("_i"):
        return "A"
    if "field" in n:
        return "T"
    if "temp" in n:
        return "K"
    return "V"


def _sub_plain(seg, mp):
    for auto, new in mp.items():
        pat = r"(?<![A-Za-z_\\])(d?)" + re.escape(auto) + r"(?![A-Za-z0-9_])"
        seg = re.sub(pat, lambda m: m.group(1) + new, seg)
    return seg


def _sub_math(seg, mp):
    """$...$ 裡面：只換單獨的 I、V（後面接 _ 的 I_c 這種是別的量，不動）。"""
    for auto, new in mp.items():
        if not re.fullmatch(r"[A-Za-z]", auto) or not new.startswith("$"):
            continue
        body = new.strip("$")
        pat = r"(?<![A-Za-z\\])(d?)" + re.escape(auto) + r"(?![A-Za-z0-9_{^])"
        seg = re.sub(pat, lambda m: m.group(1) + "{" + body + "}", seg)
    return seg


def relabel(text, mp):
    """把文字裡的 I、V、dV/dI… 換成自訂的名字（數學式裡的 I_c 這種不動）。"""
    if not text or not mp:
        return text
    parts = str(text).split("$")
    for k in range(len(parts)):
        parts[k] = _sub_plain(parts[k], mp) if k % 2 == 0 else _sub_math(parts[k], mp)
    out = "$".join(parts)
    return out.replace("$$", "")                       # 相鄰的兩段數學式接起來


def db_units(db):
    """資料庫裡每個參數的單位。"""
    out = {}
    try:
        for r in db.runs():
            for n, u in (r.units or {}).items():
                out.setdefault(n, u)
    except Exception:
        _swallowed()
    return out


def relabel_figure(fig, names, units=None):
    """批次分析的圖：軸標籤、色條、標題裡寫死的符號換成介面設定的名字。回傳改了幾個標籤。"""
    mp = mapping(names, units)
    if not mp:
        return 0
    n = 0
    texts = []
    sup = getattr(fig, "_suptitle", None)
    if sup is not None:
        texts.append(sup)
    for ax in fig.axes:
        texts += [ax.title, ax.xaxis.label, ax.yaxis.label]
        if hasattr(ax, "zaxis"):
            texts.append(ax.zaxis.label)
    for t in texts:
        old = t.get_text()
        new = relabel(old, mp)
        if new != old:
            t.set_text(new)
            n += 1
    return n
