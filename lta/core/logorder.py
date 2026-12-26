"""log₁₀ 什麼時候取（v2.160.0）。

使用者 2026-12-26：「我要的是先微分再取 log 的圖」「或是對沒有微分的取 log，不是 dlogV/dI」。
以前「log₁₀」是資料處理的一步，做完才交給功能：功能自己會微分的，就變成 dlog₁₀|V|/dI；會算 Ic、電阻的，拿 log 過的 V 去算（數字是錯的）。
現在 log 永遠是最後一步，看功能分三種：
  KEEP   畫的就是量測值 → log₁₀|V|（和以前一樣）
  AFTER  功能自己會微分 → 微分完再取：log₁₀(dV/dI)。用這個功能自己的 log 選項；沒有的看 p["_log"]
  DROP   要用原本的 V 才算得對（Ic、電阻、轉折點…）→ 不取 log，圖下面寫一句
資料處理裡排成「log → 微分」的也一樣換成「微分 → log」。
"""
from __future__ import annotations

KEEP, AFTER, DROP = "keep", "after", "drop"
NOTE = "log₁₀ 沒有套用：這個功能要用沒取 log 的 V 才算得對（Ic、電阻、轉折點、擬合…）"
KEEP_MODULES = ("curve", "background", "spectrum", "spectrum2d", "sweep_compare")
OWN = {                                    # 模組 → 取 log 時一起打開的參數
    "derivative": {"ylog": True}, "curve_and_derivative": {"ylog": True}, "linearized": {"ylog": True},
    "lockin_d2": {"d2_y": "log₁₀|d²V/dI²|"}, "tc_rrr": {"logy": True}, "overlay": {"ylog": True},
    "field_dirs": {}, "ic_edges": {},
    "dualgate": {"z": "log₁₀|量測值|"}, "cnp_line": {"z": "log₁₀|量測值|"}, "landau_fan": {"logz": True},
}
BY_PARAM = {"compare": ("show", "量測值"), "waterfall3d": ("quantity", "量測值"), "overlay": ("show", "原始曲線（IV / VI）")}


def rule(analysis, params=None):
    """(哪一種, 要一起改的參數)。"""
    if analysis is None:
        return KEEP, {}
    mod = analysis.func.__module__.rsplit(".", 1)[-1]
    keys = {q.key for q in analysis.params}
    if mod in BY_PARAM:                                      # 同一個功能可以選畫量測值或微分
        key, value = BY_PARAM[mod]
        if (params or {}).get(key, next((q.default for q in analysis.params if q.key == key), None)) == value:
            return KEEP, {}
        return AFTER, dict(OWN.get(mod, {}))
    if mod in KEEP_MODULES:
        return KEEP, {}
    if mod == "color_map":
        return (AFTER, {"log": True}) if "log" in keys else (KEEP, {})
    if mod == "gate":
        return AFTER, ({"yscale": "log"} if "yscale" in keys else {})
    if mod in OWN:
        return AFTER, dict(OWN[mod])
    return DROP, {}


def params_for(analysis, steps, params):
    """畫圖用的參數：功能自己會微分的，把 log 交給它（微分完才取）。使用者的設定本身不改。"""
    _s, kind, own = split(analysis, steps, params)
    return dict(params, **own, _log=True) if kind == AFTER else params


def apply(analysis, items, params):
    """已經做好的 items（步驟裡有 log）：拿掉不該先做的 log，回傳 (畫圖用的參數, 哪一種)。介面以外的地方用（程式碼、摘要表）。"""
    kind = None
    for it in items:
        full = list(getattr(it, "steps", None) or [])
        if has_log(full):
            it.steps, kind, _own = split(analysis, full, params)
            out = params_for(analysis, full, params)
    return (out if kind else params), kind


def has_log(steps):
    return any(st.get("key") == "log" for st in steps or [])


def split(analysis, steps, params=None):
    """→ (真的要先做的步驟, 哪一種或 None（沒有 log）, 要一起改的參數)。"""
    steps = list(steps or [])
    if not has_log(steps):
        return steps, None, {}
    kind, own = rule(analysis, params)
    if kind != KEEP:
        return [st for st in steps if st.get("key") != "log"], kind, own
    logs = [st for st in steps if st.get("key") == "log"]
    last = max((i for i, st in enumerate(steps) if st.get("key") == "deriv"), default=-1)
    if last > steps.index(logs[0]):                          # 自己排成 log → 微分：換成微分 → log
        head = [st for st in steps[:last + 1] if st.get("key") != "log"]
        steps = head + logs[:1] + [st for st in steps[last + 1:] if st.get("key") != "log"]
    return steps, KEEP, {}
