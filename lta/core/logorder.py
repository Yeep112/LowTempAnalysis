"""log₁₀ 什麼時候取（v2.160.0）。

使用者 2026-12-26：「我要的是先微分再取 log 的圖」「或是對沒有微分的取 log，不是 dlogV/dI」。
以前「log₁₀」是資料處理的一步，做完才交給功能：功能自己會微分的，就變成 dlog₁₀|V|/dI；會算 Ic、電阻的，拿 log 過的 V 去算（數字是錯的）。
現在 log 永遠是最後一步，看功能分三種：
  KEEP   畫的就是量測值 → log₁₀|V|（和以前一樣）
  AFTER  功能自己會微分 → 微分完再取：log₁₀(dV/dI)。用這個功能自己的 log 選項；沒有的看 p["_log"]
  DROP   要用原本的 V 才算得對（Ic、電阻、轉折點…）→ 不取 log，圖下面寫一句
資料處理裡排成「log → 微分」的也一樣換成「微分 → log」。

v2.165.0（使用者 2026-12-26「同時檢查所有功能的座標軸都正確」）：微分、正規化、絕對值、÷ 參考也會把 V 換成別的量。
只是把圖畫出來的功能照做（軸寫 dV/dI、V (norm.)…，再微分就是 d²V/dI²）；要用原本的 V 才算得對的功能（`NEED`）先不做，寫一句。
以前照做：Ic 拿 dV/dI 去和電壓門檻比、電阻是 dV/dI 對 I 的斜率、「對 V」的橫軸其實是 dV/dI，圖上還是寫 Ω、V。
"""
from __future__ import annotations

KEEP, AFTER, DROP = "keep", "after", "drop"
KEEP_MODULES = ("curve", "background", "spectrum", "spectrum2d", "sweep_compare")
OWN = {                                    # 模組 → 取 log 時一起打開的參數
    "derivative": {"ylog": True}, "curve_and_derivative": {"ylog": True}, "linearized": {"ylog": True},
    "lockin_d2": {"d2_y": "log₁₀|d²V/dI²|"}, "tc_rrr": {"logy": True}, "overlay": {"ylog": True},
    "field_dirs": {}, "ic_edges": {},
    "dualgate": {"z": "log₁₀|量測值|"}, "cnp_line": {"z": "log₁₀|量測值|"}, "landau_fan": {"logz": True},
}
BY_PARAM = {"compare": ("show", "量測值"), "waterfall3d": ("quantity", "量測值"), "overlay": ("show", "原始曲線（IV / VI）")}


_ALL = frozenset(("deriv", "norm", "abs", "ref÷"))
NEED = {                                   # 模組 → 這些步驟先不做
    **{m: _ALL for m in ("lockin3", "lockin_d2", "linearized", "step_transitions", "transitions", "ic_vs_T", "repeat", "resistance", "excess", "tlm", "hall",
                         "cuts", "switching", "mirror2d", "ic_trace", "bulk_lines", "diode", "ic_edges", "ic_overlay", "dynes_fulton", "field_dirs", "gate", "dualgate",
                         "cnp_line", "landau_fan")},
    "fet": _ALL - {"abs"}, "tc_rrr": _ALL - {"abs"},       # 接線反過來量到負的：取絕對值是對的
    "peak_width": frozenset(("deriv",)),                    # 自己會微分一次再找峰
}
for _m in ("resistance", "tlm", "excess", "hall", "tc_rrr"):                 # 這幾個量的就是斜率：減掉直線背景，電阻就變成 0
    NEED[_m] = NEED[_m] | {"bg"}
NEED_NAMES = {"微分 dV/dI 對 V": _ALL, "dV/dI 對 V + I–V 上下對照": _ALL, "dV/dI 對 V + I–V 疊圖": _ALL}      # 橫軸要用原本的 V
OWN_MAP = {"switching": {"map_d": True}}                   # 不拿去算，但色圖可以照著畫微分的
VOLT = ("linearized", "step_transitions", "transitions", "ic_vs_T", "resistance", "excess", "tlm", "cuts")      # 要用 V 算；選到 lock-in 通道（dV/dI）時換成 V
VOLT_NAMES = ("R vs Vg（電阻）",)
WORDS = {"bg": "扣背景", "deriv": "微分", "norm": "正規化", "abs": "絕對值", "ref÷": "÷ 參考", "log": "log₁₀"}


def wants_volt(analysis):
    """這個功能拿到的一定要是 V（或施加電壓時的 I），不能是 lock-in 的 dV/dI。"""
    return analysis is not None and (analysis.func.__module__.rsplit(".", 1)[-1] in VOLT or analysis.name.startswith(VOLT_NAMES))


def volt_note(items):
    """選的通道是 lock-in、這個功能要用 V：寫清楚 V 是哪裡來的（registry.Item.volt_how）。"""
    how = {}
    for it in items or []:
        h = getattr(it, "volt_how", "")
        if h:
            how.setdefault(h, it)
    out = []
    if "dc" in how:
        out.append(f"選的量測通道是 lock-in（量到的是 dV/dI），這個功能要用 V 算：改讀同一筆的直流通道 {how['dc'].measured}")
    if "int" in how:
        out.append("選的量測通道是 lock-in、同一筆沒有直流電壓：把 dV/dI 對 I 積分成 V 再算（I = 0 的地方當作 V = 0）")
    if "ac" in how:
        out.append("⚠ 選的量測通道是 lock-in 的交流訊號，不是直流的 V，算出來的數字不能用：資料處理加「lock-in → dV/dI」，或換成直流電壓的通道")
    return "\n".join(out)


def _what(st):
    """這一步是哪一種（÷ 參考和減參考分開：減掉的還是 V）。"""
    k = st.get("key")
    return "ref÷" if k == "ref" and str(st.get("op", "")).startswith("相除") else k


def needs(analysis):
    """這個功能不能吃哪些步驟（log 另外看 rule）。"""
    if analysis is None:
        return frozenset()
    return NEED_NAMES.get(analysis.name) or NEED.get(analysis.func.__module__.rsplit(".", 1)[-1], frozenset())


def skipped(analysis, steps, params=None):
    """這次沒有做的步驟（{"deriv", "log"…}）：標題後面不寫、文字結果寫一句。"""
    out = {_what(st) for st in steps or []} & needs(analysis)
    if has_log(steps) and rule(analysis, params)[0] == DROP:
        out.add("log")
    return out


def note(gone, analysis=None):
    """「沒有套用」的那一句；沒有 → ""。"""
    if not gone:
        return ""
    names = "、".join(WORDS[k] for k in ("bg", "deriv", "norm", "abs", "ref÷", "log") if k in gone)
    mod = analysis.func.__module__.rsplit(".", 1)[-1] if analysis is not None else ""
    if gone == {"deriv"} and mod in OWN_MAP:
        return "微分只用在色圖：找 Ic 還是用沒微分的 V（門檻、斜率都要用 V 才算得對）"
    if gone == {"deriv"} and mod in ("peak_width", "ic_edges", "gate", "field_dirs", "linearized", "ic_trace", "derivative"):
        return "資料處理的「微分」沒有套用：這個功能自己會從 V 微分（再微分一次就變成 d²V/dI² 了）"
    return f"資料處理的「{names}」沒有套用：這個功能要用原本的 V 才算得對"


def keep(steps, gone):
    """拿掉沒有做的步驟之後剩下的。"""
    return [st for st in steps or [] if _what(st) not in gone]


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
    if kind == AFTER:
        return dict(params, **own, _log=True)
    return dict(params, **own) if own else params


def apply(analysis, items, params):
    """已經做好的 items（步驟裡有不該先做的）：拿掉，回傳 (畫圖用的參數, 哪一種)。介面以外的地方用（程式碼、摘要表）。"""
    kind, out = None, params
    for it in items:
        full = list(getattr(it, "steps", None) or [])
        if has_log(full) or skipped(analysis, full, params) or wants_volt(analysis):
            now, kind, _own = split(analysis, full, params)
            it.set_steps(now)
            out = params_for(analysis, full, params)
    return out, kind


def has_log(steps):
    return any(st.get("key") == "log" for st in steps or [])


def split(analysis, steps, params=None):
    """→ (真的要先做的步驟, log 是哪一種或 None（沒有 log）, 要一起改的參數)。
    這個功能要用 V 的 → 步驟最後加一個 {"key": "volt"}（registry.Item 會看，不是真的處理步驟）。"""
    if wants_volt(analysis):
        now, kind, own = _split(analysis, steps, params)
        return now + [{"key": "volt"}], kind, own
    return _split(analysis, steps, params)


def _split(analysis, steps, params=None):
    steps = list(steps or [])
    gone = skipped(analysis, steps, params) - {"log"}
    extra = {}
    if gone:
        mod = analysis.func.__module__.rsplit(".", 1)[-1]
        extra = dict(OWN_MAP.get(mod, {})) if "deriv" in gone else {}
        steps = keep(steps, gone)
    if not has_log(steps):
        return steps, None, extra
    kind, own = rule(analysis, params)
    if kind != KEEP:
        return [st for st in steps if st.get("key") != "log"], kind, dict(own, **extra)
    logs = [st for st in steps if st.get("key") == "log"]
    last = max((i for i, st in enumerate(steps) if st.get("key") == "deriv"), default=-1)
    if last > steps.index(logs[0]):                          # 自己排成 log → 微分：換成微分 → log
        head = [st for st in steps[:last + 1] if st.get("key") != "log"]
        steps = head + logs[:1] + [st for st in steps[last + 1:] if st.get("key") != "log"]
    return steps, KEEP, extra
