"""可疊的資料處理：平滑 → 背景相減 → 微分 → log …，每一步可以開關、調順序。

套用在每一筆資料讀出來之後（registry.Item.curve() / map2d() / iv()），所以所有分析功能都會用到處理後的資料。
1D：處理 y（量到的那一軸）對 x；2D：每一條掃描（快軸）各自處理 z 對快軸。

pipeline 的格式（存在每個資料庫的 per_run_settings.json 的 "__pipeline__"）：
    {"on": True, "scope": "全部", "steps": [{"key": "smooth", "on": True, "window": "11"}, ...]}
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace

import numpy as np

from . import measurement as M

SCOPES = ("全部", "只有 1D", "只有 2D")


@dataclass
class ProcAxis(M.Axis):
    """處理過的軸：自己帶圖上的符號（例如 dV/dI、log|V|）。"""
    sym_text: str = ""

    @property
    def sym(self):
        return self.sym_text or M.symbol(self.name, self.unit)


# ---------------------------------------------------------------- 每一步
# key: (名稱, [(參數 key, 標籤, 預設, 選項或 None, 說明)], 說明)
STEPS = {
    "crop": ("裁切 x 範圍", [("lo", "x 下限", "", None, "x 軸（掃描軸）顯示單位，空白 = 不限"),
                         ("hi", "x 上限", "", None, "空白 = 不限")],
             "只保留 x 在範圍內的點（2D 是快軸）。單位跟圖上的 x 軸一樣（例如 μA、mV）"),
    "smooth": ("平滑", [("window", "視窗（點）", "11", None, "奇數；越大越平滑但峰會變寬"),
                      ("method", "方法", "Savitzky–Golay", ("Savitzky–Golay", "移動平均", "中位數（去尖峰）"), "")],
               "Savitzky–Golay 保留峰形；移動平均最簡單；中位數可以去掉單點尖峰"),
    "bg": ("背景相減", [("order", "多項式次數", "1", ("0", "1", "2", "3", "5"), "0 = 減平均、1 = 減直線…"),
                     ("region", "用哪些點擬合", "全部", ("全部", "兩端各 20%", "中間 40%"), "例如超導 IV 的正常態背景用兩端")],
           "擬合多項式背景後減掉（例如減掉線性背景、接觸電阻造成的斜率）"),
    "deriv": ("微分", [("smooth", "微分時平滑（點）", "0", None, "0 = 直接差分；奇數 = 用 Savitzky–Golay 微分")],
              "dy/dx：例如 V(I) → dV/dI、I(V) → dI/dV；再加一次就是二次微分"),
    "abs": ("絕對值", [], "|y|，例如 log 前先取絕對值"),
    "log": ("log₁₀", [("floor", "下限", "1e-15", None, "比這個小的值當作這個值（避免 log 0）")],
            "log₁₀|y|（自動先取絕對值）"),
    "norm": ("正規化", [("how", "除以", "最大 |y|", ("最大 |y|", "x = 0 的值", "最後一點", "第一點"), "")],
             "y 除以某個值（無單位），例如除以正常態電阻 R_N"),
    "offset": ("平移 y", [("how", "減去", "平均", ("平均", "x = 0 的值", "最小值", "第一點", "固定值"), ""),
                        ("value", "固定值", "0", None, "「減去」選固定值時用（y 的 SI 單位）")],
               "y 減去一個值，例如把每條曲線的 x = 0 對齊到 0"),
    "symx": ("對稱化", [("how", "方式", "反對稱（奇函數）", ("反對稱（奇函數）", "對稱（偶函數）"), "")],
             "y(x) 和 y(−x) 平均：反對稱 = [y(x) − y(−x)]/2，對稱 = [y(x) + y(−x)]/2（例如霍爾、去掉熱電壓）"),
}
ORDER = ("crop", "smooth", "bg", "deriv", "abs", "log", "norm", "offset", "symx")
PRESETS = {
    "平滑 → 背景相減 → 微分 → log": ["smooth", "bg", "deriv", "log"],
    "平滑 → 微分": ["smooth", "deriv"],
    "減直線背景": ["bg"],
    "二次微分（平滑後微分兩次）": ["smooth", "deriv", "deriv"],
    "對稱化（反對稱）": ["symx"],
}


def new_step(key):
    st = {"key": key, "on": True}
    for k, _lab, default, _ch, _tip in STEPS[key][1]:
        st[k] = default
    return st


def normalize(pipe):
    """讀進來的設定 → 乾淨的 dict（未知的步驟丟掉、缺的參數補預設）。"""
    if not isinstance(pipe, dict):
        return {"on": False, "scope": SCOPES[0], "steps": []}
    steps = []
    for st in pipe.get("steps") or []:
        if isinstance(st, dict) and st.get("key") in STEPS:
            full = new_step(st["key"])
            full.update({k: (bool(v) if k == "on" else str(v)) for k, v in st.items() if k in full})
            steps.append(full)
    scope = pipe.get("scope") if pipe.get("scope") in SCOPES else SCOPES[0]
    return {"on": bool(pipe.get("on")), "scope": scope, "steps": steps}


def active_steps(pipe, category=None):
    """真的要做的步驟（總開關、套用範圍、每一步的開關）。"""
    pipe = normalize(pipe)
    if not pipe["on"]:
        return []
    if category and ((pipe["scope"] == "只有 1D" and category != "1D") or
                     (pipe["scope"] == "只有 2D" and category != "2D")):
        return []
    return [st for st in pipe["steps"] if st["on"]]


def key_of(steps):
    """快取用的字串：步驟一樣才算同一份資料。"""
    return json.dumps(steps, ensure_ascii=False, sort_keys=True) if steps else ""


def describe(steps):
    return " → ".join(STEPS[st["key"]][0] for st in steps)


# ---------------------------------------------------------------- 數值處理
def _f(v, default):
    try:
        v = float(str(v).strip())
        return v if np.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _odd(v, default=0):
    n = int(round(_f(v, default)))
    if n < 3:
        return 0
    return n if n % 2 else n + 1


def _smooth(y, w, method):
    n = y.size
    if w < 3 or n < 5:
        return y
    w = min(w, n if n % 2 else n - 1)
    if w < 3:
        return y
    if method.startswith("移動"):
        k = np.ones(w) / w
        pad = np.pad(y, (w // 2, w // 2), mode="edge")
        return np.convolve(pad, k, mode="valid")
    if method.startswith("中位"):
        pad = np.pad(y, (w // 2, w // 2), mode="edge")
        from numpy.lib.stride_tricks import sliding_window_view
        return np.median(sliding_window_view(pad, w), axis=1)
    from scipy.signal import savgol_filter
    return savgol_filter(y, w, min(2, w - 1))


def _deriv(x, y, w):
    if x.size < 3:
        return np.full_like(y, np.nan)
    if w >= 3 and x.size > w:
        # 不等間距也可以：先依 x 排序，局部用 Savitzky–Golay 的係數（等間距近似）
        from scipy.signal import savgol_filter
        dy = savgol_filter(y, w, min(2, w - 1), deriv=1)
        dx = savgol_filter(x, w, min(2, w - 1), deriv=1)
    else:
        dy, dx = np.gradient(y), np.gradient(x)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = dy / dx
    out[~np.isfinite(out)] = np.nan
    return out


def _value_at(x, y, how):
    ok = np.isfinite(y)
    if not ok.any():
        return np.nan
    if how.startswith("x = 0"):
        i = np.nanargmin(np.abs(np.where(ok, x, np.nan)))
        return y[i]
    if how.startswith("最大"):
        return np.nanmax(np.abs(y))
    if how.startswith("最小"):
        return np.nanmin(y)
    if how.startswith("最後"):
        return y[np.flatnonzero(ok)[-1]]
    if how.startswith("第一"):
        return y[np.flatnonzero(ok)[0]]
    return np.nanmean(y)


def _bg(x, y, order, region):
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() <= order + 1:
        return y
    xs = x[ok]
    lo, hi = np.min(xs), np.max(xs)
    span = hi - lo
    use = ok.copy()
    if span > 0 and region.startswith("兩端"):
        use &= (x <= lo + 0.2 * span) | (x >= hi - 0.2 * span)
    elif span > 0 and region.startswith("中間"):
        use &= np.abs(x - (lo + hi) / 2) <= 0.2 * span
    if use.sum() <= order + 1:
        use = ok
    c = np.polyfit(x[use], y[use], int(order))
    return y - np.polyval(c, x)


def _symx(x, y, odd):
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3:
        return y
    xs, ys = x[ok], y[ok]
    idx = np.argsort(xs)
    xs, ys = xs[idx], ys[idx]
    mirror = np.interp(-x, xs, ys, left=np.nan, right=np.nan)
    return (y - mirror) / 2 if odd else (y + mirror) / 2


def run_1d(x, y, steps, x_scale=1.0):
    """處理一條曲線；回傳 (x, y, 說明)。x_scale：圖上 x 軸的顯示單位（裁切的範圍用）。"""
    x = np.asarray(x, float).copy()
    y = np.asarray(y, float).copy()
    for st in steps:
        k = st["key"]
        if k == "crop":
            lo, hi = _f(st.get("lo"), None), _f(st.get("hi"), None)
            keep = np.ones(x.size, bool)
            if lo is not None:
                keep &= x >= lo * x_scale
            if hi is not None:
                keep &= x <= hi * x_scale
            x, y = x[keep], y[keep]
        elif k == "smooth":
            ok = np.isfinite(y)
            if ok.sum() >= 5:
                y = y.copy()
                y[ok] = _smooth(y[ok], _odd(st.get("window"), 11), str(st.get("method", "")))
        elif k == "bg":
            y = _bg(x, y, int(_f(st.get("order"), 1)), str(st.get("region", "全部")))
        elif k == "deriv":
            ok = np.isfinite(x) & np.isfinite(y)
            out = np.full_like(y, np.nan)
            if ok.sum() >= 3:
                out[ok] = _deriv(x[ok], y[ok], _odd(st.get("smooth"), 0))
            y = out
        elif k == "abs":
            y = np.abs(y)
        elif k == "log":
            floor = abs(_f(st.get("floor"), 1e-15)) or 1e-15
            y = np.log10(np.maximum(np.abs(y), floor))
        elif k == "norm":
            v = _value_at(x, y, str(st.get("how", "")))
            y = y / v if np.isfinite(v) and v != 0 else y
        elif k == "offset":
            how = str(st.get("how", ""))
            v = _f(st.get("value"), 0.0) if how.startswith("固定") else _value_at(x, y, how)
            y = y - (v if np.isfinite(v) else 0.0)
        elif k == "symx":
            y = _symx(x, y, str(st.get("how", "")).startswith("反"))
    return x, y


def _unit_div(yu, xu):
    if yu == "V" and xu == "A":
        return "Ω"
    if yu == "A" and xu == "V":
        return "S"
    if not xu:
        return yu
    if not yu:
        return f"1/{xu}"
    return f"{yu}/{xu}"


def axis_after(y_axis, x_axis, steps, values):
    """處理後 y 軸的名稱、單位、符號。"""
    name, unit, sym = y_axis.name, y_axis.unit, y_axis.sym
    order, base_sym, base_unit = 0, sym, unit
    for st in steps:
        k = st["key"]
        if k == "deriv":
            order += 1
            if order <= 2:
                unit = _unit_div(base_unit, x_axis.unit) if order == 1 else _unit_div(unit, x_axis.unit)
                sym = M.deriv_symbol(base_sym, x_axis.sym, order)
            else:
                unit = _unit_div(unit, x_axis.unit)
                sym = f"d{M.plain(sym)}/d{M.plain(x_axis.sym)}"
            name = f"d{order}_{y_axis.name}"
        elif k == "log":
            sym, unit, name, order = f"log₁₀|{M.plain(sym)}|", "", f"log_{name}", 99
        elif k == "abs" and unit:
            sym = f"|{M.plain(sym)}|"
        elif k == "norm":
            sym, unit, order = f"{M.plain(sym)} (norm.)", "", 99
        elif k == "bg" and order == 0:
            sym = f"Δ{M.plain(sym)}" if "$" not in sym else sym
        elif k == "symx":
            pass
        if order == 99:
            base_sym, base_unit, order = sym, unit, 0
    return ProcAxis(name, unit, values, sym_text=sym)


def apply_curve(curve, steps):
    """registry.Item.curve() 用：回傳處理過的 Curve（沒有步驟就原樣回傳）。"""
    if not steps:
        return curve
    xs, ux = M.si_scale(curve.x.values, curve.x.unit)
    x, y = run_1d(curve.x.values, curve.y.values, steps, x_scale=xs)
    ya = axis_after(curve.y, curve.x, steps, y)
    return replace(curve, x=replace(curve.x, values=x), y=ya)


def apply_map(m, steps):
    """registry.Item.map2d() 用：每一條掃描（快軸）各自處理；裁切時長度不同的列補 NaN。"""
    if not steps:
        return m
    F = np.asarray(m.fast.values, float)
    Z = np.asarray(m.z.values, float)
    S = np.asarray(m.slow.values, float)
    xs, _u = M.si_scale(F, m.fast.unit)
    rows = [run_1d(F[i], Z[i], steps, x_scale=xs) for i in range(Z.shape[0])]
    n = max((r[0].size for r in rows), default=0)
    Fo = np.full((Z.shape[0], n), np.nan)
    Zo = np.full((Z.shape[0], n), np.nan)
    So = np.repeat(S[:, :1], n, axis=1) if S.ndim == 2 and S.shape[1] else np.full((Z.shape[0], n), np.nan)
    for i, (x, y) in enumerate(rows):
        Fo[i, :x.size] = x
        Zo[i, :y.size] = y
    if n and np.isnan(Fo).any():               # 補上的格子：快軸用同一欄其他列的值，畫色圖時才不會破洞
        col = np.nanmedian(np.where(np.isfinite(Fo), Fo, np.nan), axis=0)
        Fo = np.where(np.isfinite(Fo), Fo, col[None, :])
    za = axis_after(m.z, m.fast, steps, Zo)
    return replace(m, slow=replace(m.slow, values=So), fast=replace(m.fast, values=Fo), z=za)
