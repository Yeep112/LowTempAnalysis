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
SMOOTH_HOW = ("留住跳變", "Savitzky–Golay（跳變會變寬）", "移動平均", "中位數（去尖峰）")
SMOOTH_OLD = "Savitzky–Golay"           # v2.202.0 以前的預設（存過的範本、結果檔裡是這個字：照樣整條抹）
BG_METHODS = ("多項式擬合", "寬平滑（Savitzky–Golay）")
SUBMEAN = ("每條掃描減自己的平均", "每條掃描減自己的中位數", "每欄減平均（沿慢軸）", "每欄減中位數（沿慢軸）",
           "整張扣平面（z = a + b·x + c·y）")


PLATEAU = "超導平台（自動找）"
REF_OPS = ("相減（這筆 − 參考）", "相除（這筆 ÷ 參考）")
REF = {"loader": None}      # loader(run_id, 通道名稱, "curve" / "map") → 參考那一筆的原始 Curve / Map2D（主視窗啟動時設；批次、api 也可以設）


class RefError(ValueError):
    """參考的 run 用不了（找不到、不是同一種資料、列數不同）。訊息直接給使用者看。"""


def set_ref_loader(fn):
    REF["loader"] = fn
    return fn


def ref_run(st):
    """這一步填的參考 run 編號（int）；空白 / 不是數字 = None（這一步不做）。"""
    try:
        return int(float(str(st.get("run", "")).strip()))
    except (TypeError, ValueError):
        return None


def _ref_is_div(st):
    return str(st.get("op", "")).startswith("相除")


def _ref_load(st, channel, kind):
    rid = ref_run(st)
    if rid is None:
        return None
    fn = REF.get("loader")
    if fn is None:
        raise RefError(f"參考 run {rid}：這裡拿不到別筆的資料（沒有設定讀取的方法）")
    try:
        obj = fn(rid, channel, kind)
    except RefError:
        raise
    except Exception as e:
        raise RefError(f"參考 run {rid} 讀不到：{e}")
    if obj is None:
        raise RefError(f"參考 run {rid} 讀不到（這個資料庫沒有這一筆，或它不是{'曲線' if kind == 'curve' else '色圖'}）")
    return obj


def _interp_on(x, xr, yr):
    """參考的 (xr, yr) 內插到 x 上；超出參考範圍、x 不是數字的點 = NaN。參考的 x 不用排好、可以有重複（取平均）。"""
    x = np.asarray(x, float)
    xr, yr = np.asarray(xr, float), np.asarray(yr, float)
    ok = np.isfinite(xr) & np.isfinite(yr)
    out = np.full(x.shape, np.nan)
    if ok.sum() < 2:
        return out
    xr, yr = xr[ok], yr[ok]
    ux, inv = np.unique(xr, return_inverse=True)
    uy = np.bincount(inv, weights=yr) / np.bincount(inv)
    good = np.isfinite(x) & (x >= ux[0]) & (x <= ux[-1])
    out[good] = np.interp(x[good], ux, uy)
    return out


def _ref_apply(y, r, div):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(r == 0, np.nan, y / r) if div else y - r


def _is_ref(st):
    return st.get("key") == "ref"


def _is_col(st):
    """「每欄」減平均：要整張 2D 一起算（不是一條一條）。"""
    return st.get("key") == "submean" and str(st.get("how", "")).startswith(("每欄", "整張"))


def _is_keep(st):
    return st.get("key") == "smooth" and str(st.get("method", "")).startswith("留住")


def sub_plane(F, Z, S):
    """v2.81.0：整張色圖扣掉最適合的平面 z = a + b·快軸 + c·慢軸（樣品傾斜、溫度漂移造成的斜的背景）。"""
    Z = np.asarray(Z, float)
    Fg = np.asarray(F, float)
    Sg = np.asarray(S, float)
    if Fg.shape != Z.shape:
        Fg = np.broadcast_to(Fg.reshape(1, -1) if Fg.ndim == 1 else Fg, Z.shape)
    if Sg.shape != Z.shape:
        Sg = np.broadcast_to(Sg.reshape(-1, 1) if Sg.ndim == 1 else Sg, Z.shape)
    ok = np.isfinite(Z) & np.isfinite(Fg) & np.isfinite(Sg)
    if ok.sum() < 3:
        return Z
    A = np.c_[np.ones(ok.sum()), Fg[ok], Sg[ok]]
    coef, *_ = np.linalg.lstsq(A, Z[ok], rcond=None)
    return Z - (coef[0] + coef[1] * Fg + coef[2] * Sg)


def _center(v, how, axis=None):
    """減平均 / 中位數（忽略 NaN；整條都是 NaN 就不動）。"""
    v = np.asarray(v, float)
    if not np.isfinite(v).any():
        return v
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        c = (np.nanmedian if "中位數" in str(how) else np.nanmean)(v, axis=axis, keepdims=axis is not None)
    return v - np.where(np.isfinite(c), c, 0.0)


@dataclass
class ProcAxis(M.Axis):
    """處理過的軸：自己帶圖上的符號（例如 dV/dI、log|V|）。
    times / of_sym / of_unit（v2.165.0）：資料處理總共微分過幾次、原本是哪個量（取倒數 dI/dV、分辨是不是「再微分一次」用）。
    d_order / d_base_sym / d_base_unit：這個量已經是「原本的量」對掃描軸的幾次微分（lock-in 量到的 dV/dI 是 1 次），
    之後的分析要 dV/dI 時直接用它、要 d²V/dI² 時只再微分一次。"""
    sym_text: str = ""
    d_order: int = 0
    times: int = 0
    of_sym: str = ""
    of_unit: str = ""
    d_base_sym: str = ""
    d_base_unit: str = ""

    @property
    def sym(self):
        return self.sym_text or M.symbol(self.name, self.unit)


def cum_integral(x, y):
    """∫y dx，照量測的順序往下加（來回掃也對）；x = 0 的地方 = 0（沒掃過 0 → 第一點 = 0）。沒有數字的點用前後內插去加，那一點還是 NaN。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    out = np.full(y.shape, np.nan)
    if ok.sum() < 2:
        return out
    xs, ys = x[ok], y[ok]
    v = np.concatenate([[0.0], np.cumsum(0.5 * (ys[1:] + ys[:-1]) * np.diff(xs))])
    if xs.min() <= 0 <= xs.max():
        k = int(np.argmin(np.abs(xs)))                       # 最靠近 0 的那一點，再用那裡的斜率補到剛好 0
        v = v - (v[k] - ys[k] * xs[k])
    out[ok] = v
    return out


def _volt_axis(ax, values):
    return ProcAxis(ax.name, ax.d_base_unit or ax.unit, values, sym_text=ax.d_base_sym or ax.sym)


def back_to_volt_curve(c):
    """lock-in 的 dV/dI → V（對掃描軸積分）；給要用 V 算、又沒有直流通道的功能（v2.165.0，registry.Item.volt_how）。"""
    if not int(getattr(c.y, "d_order", 0) or 0):
        return c
    from dataclasses import replace
    return replace(c, y=_volt_axis(c.y, cum_integral(c.x.values, c.y.values)))


def back_to_volt_map(m):
    """2D 的同一件事：每一條掃描各自積分。"""
    if not int(getattr(m.z, "d_order", 0) or 0):
        return m
    from dataclasses import replace
    F, Z = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)
    return replace(m, z=_volt_axis(m.z, np.array([cum_integral(f, z) for f, z in zip(F, Z)]).reshape(Z.shape)))


# ---------------------------------------------------------------- 每一步
# key: (名稱, [(參數 key, 標籤, 預設, 選項或 None, 說明)], 說明)
LOCKIN_RE = __import__("re").compile(r"lock.?in|lockin|sr8[36]0|sr7265|_li\d*($|_)", __import__("re").I)


def is_lockin(name):
    """量測參數名稱看起來是 lock-in 通道（例如 meas_voltage_Lockin1）。"""
    return bool(LOCKIN_RE.search(str(name or "")))


_AC_RE = __import__("re").compile(
    r"(?<![A-Za-z0-9])([IV])[_ ]?ac\s*[=:_]?\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(pA|nA|uA|μA|mA|A|nV|uV|μV|mV|V)?(?![A-Za-z0-9])",
    __import__("re").I)
_PREF = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "μ": 1e-6, "m": 1e-3}


def ac_from_name(name):
    """實驗名稱裡的交流激發：'..., Iac=5e-10, ...' → 5e-10；'I_ac=0.5nA' → 5e-10；沒有 → None。"""
    m = _AC_RE.search(str(name or ""))
    if not m:
        return None
    v = float(m.group(2))
    unit = m.group(3) or ""
    if len(unit) == 2:
        v *= _PREF.get(unit[0].lower() if unit[0] != "μ" else "μ", 1.0)
    return v if v else None


LOCKIN_SRC_NONE = "沒找到（先用 1 nA）"


_TAG_RE = __import__("re").compile(
    r"lock-?in[_\s=:]+([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(pA|nA|uA|μA|mA|A|nV|uV|μV|mV|V)?(?![A-Za-z0-9]|\.\d)",
    __import__("re").I)
_SNAP_AC_RE = __import__("re").compile(r"(^|_)(current|curr|i)_?ac$|^iac$|ac_current|ac_amp", __import__("re").I)


def _with_unit(v, unit):
    unit = unit or ""
    if len(unit) == 2:
        v *= _PREF.get(unit[0].lower() if unit[0] != "μ" else "μ", 1.0)
    return v


def ac_from_tag(text):
    """檔名、實驗名稱裡的「lockin_1e-9」「lockin=0.5nA」→ 1e-9、5e-10（v2.70.0，使用者 2026-12-17）；沒有 → None。"""
    m = _TAG_RE.search(str(text or ""))
    if not m:
        return None
    try:
        v = _with_unit(float(m.group(1)), m.group(2))
    except ValueError:
        return None
    return v if 0 < v < 0.1 else None                   # 交流激發不會到 0.1 A / V（「lockin_1」這種是通道編號）


def ac_from_snapshot(snap):
    """量測時存的儀器設定裡的交流激發（例如參數 appl_current_AC = 1e-9 A）；沒有 → None。"""
    if not isinstance(snap, dict):
        return None
    from .snapshot import flatten
    for path, text in flatten(snap):
        if not path or not _SNAP_AC_RE.search(str(path[-1])):
            continue
        parts = str(text).split()
        try:
            v = float(parts[0])
        except (ValueError, IndexError):
            continue
        u = parts[1] if len(parts) > 1 else ""
        v = _with_unit(v, u)
        if v > 0 and (not u or u.endswith("A") or u.endswith("V")):
            return v
    return None


_PHASE_RE = __import__("re").compile(r"(_p|_phase|_theta|θ|_deg)$", __import__("re").I)


def lockin_channels(names, units):
    """(直流電壓, lock-in 振幅, 相位) 的量測值名稱；沒有的是 None（例如 meas_voltage_K2、meas_voltage_Lockin1、…_P）。"""
    names = list(names or [])
    units = units or {}

    def unit(n):
        return str(units.get(n, "") or "").strip().lower()
    phase = [n for n in names if is_lockin(n) and (unit(n) in ("deg", "degree", "degrees", "°", "rad")
                                                   or _PHASE_RE.search(n))]
    amp = [n for n in names if is_lockin(n) and n not in phase and unit(n) == "v"]
    dc = [n for n in names if not is_lockin(n) and unit(n) == "v"]
    return (dc[0] if dc else None), (amp[0] if amp else None), (phase[0] if phase else None)


def missing_ac(info, manual=None):
    """這筆有 lock-in 振幅通道，但交流激發哪裡都找不到（沒手動填、儀器設定沒有、名稱 / 檔名沒寫）→ True（清單標「〰?」）。"""
    if info is None or lockin_channels(getattr(info, "measured", []), getattr(info, "units", {}))[1] is None:
        return False
    if manual and getattr(info, "run_id", None) in manual:
        return False
    name = getattr(info, "exp_name", "") or ""
    return not (ac_from_name(name) or ac_from_tag(name) or auto_ac(info))


_AUTO_CACHE = {}


def auto_ac(info):
    """不用使用者填的激發振幅：① 量測時的儀器設定（appl_current_AC…）→ ② 資料庫檔名的 lockin_1e-9。
    回傳 (振幅, 來源, "snap" / "file")；都沒有 → None。結果記住（同一個資料庫、同一筆不重讀）。"""
    if info is None:
        return None
    db_path = str(getattr(info, "db_path", "") or "")
    key = (db_path, getattr(info, "run_id", None))
    if key in _AUTO_CACHE:
        return _AUTO_CACHE[key]
    out = None
    if db_path:
        try:
            from .db import QDB
            v = ac_from_snapshot(QDB(db_path).snapshot(int(info.run_id)))
            if v:
                out = (v, "量測時的儀器設定（appl_current_AC）", "snap")
        except Exception:
            out = None
        if out is None:
            import os
            v = ac_from_tag(os.path.basename(db_path))
            if v:
                out = (v, "檔名的 lockin_…", "file")
    if len(_AUTO_CACHE) > 5000:
        _AUTO_CACHE.clear()
    _AUTO_CACHE[key] = out
    return out


def lockin_amp(st, run_name="", override=None, auto=None):
    """這一筆實際用的激發振幅與來源：這一筆手動填的 → 量測時的儀器設定（appl_current_AC）→ 實驗名稱裡的 Iac=… 或
    lockin_1e-9 → 資料庫檔名的 lockin_1e-9 → 步驟的預設值 → 1 nA。auto = auto_ac(info) 的結果。回傳 (振幅, 來源文字)。"""
    o = _f(override, None) if override not in (None, "") else None
    if o:
        return o, "這一筆手動填的"
    if auto and auto[2] == "snap":
        return auto[0], auto[1]
    v = ac_from_name(run_name)
    if v:
        return v, "名稱裡的 Iac"
    v = ac_from_tag(run_name)
    if v:
        return v, "名稱裡的 lockin_…"
    if auto:
        return auto[0], auto[1]
    raw = str(st.get("amp", "") or "").strip()
    if raw and _f(raw, None):
        return _f(raw, 1e-9), "資料處理的預設值"
    return 1e-9, LOCKIN_SRC_NONE


STEPS = {
    "lockin": ("lock-in → dV/dI（÷ 交流激發）", [
        ("amp", "預設交流激發振幅（A；2 點填 V；名稱裡沒有 Iac=… 時用）", "", None,
         "每一筆依序找：①「〰 每筆的激發振幅」裡這一筆填的值 → ② 量測時存的儀器設定（appl_current_AC）→ "
         "③ 實驗名稱裡的 Iac=5e-10、I_ac=0.5nA、Vac=100uV、lockin_1e-9 → ④ 資料庫檔名的 lockin_1e-9 → "
         "⑤ 這裡填的預設值 → ⑥ 都沒有就用 1 nA 並在圖上方提醒。notebook 的 V/5e-10 就是 5e-10"
         "（rms 或峰值跟 lock-in 的讀數一致）"),
        ("only", "只套用在 lock-in 通道", "是", ("是", "否"), "是 = 量測參數名稱有 Lockin（例如 meas_voltage_Lockin1）才處理")],
        "lock-in 量到的 δV ÷ 激發電流 δI = dV/dI（2 點：δI ÷ δV = dI/dV）。之後的分析把它當成已經微分過一次："
        "要 dV/dI 時直接用（不用數值微分、雜訊小很多），要 d²V/dI² 時只再微分一次"),
    "ref": ("和另一筆 run 相減 / 相除（參考）", [
        ("run", "參考的 run 編號", "", None, "例如正常態、零磁場、高溫那一筆的 run 編號。空白 = 這一步不做"),
        ("op", "做法", REF_OPS[0], REF_OPS, "相減：看差多少（例如扣掉正常態的 IV）；相除：看比例（例如 R(T) / R(正常態)）")],
        "這一筆 − 參考（或 ÷ 參考）：參考那一筆先做過排在這一步前面的處理，再照 x 軸內插到這一筆的點上（超出參考範圍的點變成空的）。"
        "色圖要列數一樣（同樣的慢軸點數），每一條掃描各自內插。結果照樣可以用所有分析功能看"),
    "crop": ("裁切 x 範圍", [("lo", "x 下限", "", None, "x 軸（掃描軸）顯示單位，空白 = 不限"),
                         ("hi", "x 上限", "", None, "空白 = 不限")],
             "只保留 x 在範圍內的點（2D 是快軸）。單位跟圖上的 x 軸一樣（例如 μA、mV）"),
    "unclip": ("拿掉頂到上限的平台", [], "I→V 量測時電流大到電源的電壓上限（compliance）或電表量程，電壓就停住不動：那一段不是樣品。"
               "每一條各自找從哪裡開始停住、把後面的點拿掉；往上跳的地方留著。沒有頂到的不動"),
    "smooth": ("平滑", [("window", "視窗（點）", "11", None, "奇數；越大越平滑。「留住跳變」時，跳變、窄的峰不會變寬"),
                      ("method", "方法", SMOOTH_HOW[0], SMOOTH_HOW,
                       "留住跳變 = 雜訊抹掉，往上跳的那一步照樣一格寬；Savitzky–Golay = 整條都抹（notebook 的做法，微分後的亮線會變寬、變淡）")],
               "留住跳變：先找出往上跳的地方，兩邊各自平滑，不跨過去；窄的峰自己用小的視窗；量電壓的資料，單點的尖刺（跳出去下一點就回來）順便拿掉。移動平均最簡單；中位數可以去掉單點尖峰"),
    "bg": ("背景相減", [("method", "背景", BG_METHODS[0], BG_METHODS, "多項式擬合；或很寬的平滑當背景（看振盪、小台階）"),
                     ("order", "多項式次數", "1", ("0", "1", "2", "3", "5", "7", "10"),
                      "0 = 減平均、1 = 減直線…；閘極掃描看振盪常用 10（太高會把想看的結構也扣掉）"),
                     ("window", "寬平滑（點）", "0", None, "背景選「寬平滑」時用；0 = 自動（約 1/5 的點）"),
                     ("region", "用哪些點擬合", "全部", ("全部", "兩端各 20%", "中間 40%"), "例如超導 IV 的正常態背景用兩端"),
                     ("lo", "擬合 x 下限", "", None, "x 軸顯示單位，空白 = 不限（範圍外用同一條背景外插）"),
                     ("hi", "擬合 x 上限", "", None, "空白 = 不限")],
           "擬合多項式（或寬平滑）背景後減掉：減掉線性背景、接觸電阻造成的斜率，或閘極掃描扣掉大背景看振盪。"
           "v2.68.0 起取代左邊的「背景相減」卡片，可以疊在任何功能前面"),
    "linearize": ("線性化（兩側直線取代雜訊）", [
        ("edges", "edges (μA)", "-870, 950", None, "負側, 正側：|I| 超過這裡的部分用 Huber 直線取代（再接「微分」就是線性化 dV/dI）"),
        ("width", "擬合寬度 (μA)", "500", None, "edge 外面拿多寬的一段擬合直線")],
        "超導 IV 的正常態兩側用直線取代雜訊（notebook 第 13–16 格）；後面接「微分」= 線性化 dV/dI。"
        "每筆要不同的 edge、拖曳 ▼ 調整：用「↗ 詳細」打開完整的線性化功能"),
    "deriv": ("微分", [("smooth", "微分時平滑（點）", "0", None, "0 = 直接差分；奇數 = 用 Savitzky–Golay 微分")],
              "dy/dx：例如 V(I) → dV/dI、I(V) → dI/dV；再加一次就是二次微分"),
    "abs": ("絕對值", [], "|y|，例如 log 前先取絕對值"),
    "log": ("log₁₀", [("floor", "下限", "1e-15", None, "比這個小的值當作這個值（避免 log 0）")],
            "log₁₀|y|（自動先取絕對值）"),
    "norm": ("正規化", [("how", "除以", "最大 |y|", ("最大 |y|", "x = 0 的值", "最後一點", "第一點"), "")],
             "y 除以某個值（無單位），例如除以正常態電阻 R_N"),
    "offset": ("平移 y", [("how", "減去", "平均", ("平均", PLATEAU, "x = 0 的值", "最小值", "第一點", "固定值"), ""),
                        ("value", "固定值", "0", None, "「減去」選固定值時用（y 的 SI 單位）")],
               "y 減去一個值。超導平台 = 每一條各自找中間平掉的超導區間、把它移到 0（量測時 DC drift 造成的整條平移就對齊了）"),
    "submean": ("減平均（每條 / 每欄 / 扣平面）", [("how", "減哪個平均", SUBMEAN[0], SUBMEAN,
                                         "每條 = 一條掃描（快軸，例如一條 IV）減自己的平均，去掉每條的偏移；"
                                         "每欄 = 每個快軸位置減掉沿慢軸（例如磁場）的平均，去掉不隨慢軸變的背景；"
                                         "整張扣平面 = 色圖扣掉最適合的斜面（樣品傾斜、漂移）")],
                "像 plottr 的 Subtract average：色圖每一條掃描減掉自己的平均（或中位數），細小的變化比較看得出來；1D 就是整條減平均"),
    "symx": ("對稱化", [("how", "方式", "反對稱（奇函數）", ("反對稱（奇函數）", "對稱（偶函數）"), "")],
             "y(x) 和 y(−x) 平均：反對稱 = [y(x) − y(−x)]/2，對稱 = [y(x) + y(−x)]/2（例如霍爾、去掉熱電壓）"),
}
ORDER = ("lockin", "ref", "crop", "unclip", "smooth", "bg", "linearize", "deriv", "abs", "log", "norm", "offset", "submean", "symx")
PRESETS = {
    "平滑 → 背景相減 → 微分 → log": ["smooth", "bg", "deriv", "log"],
    "平滑 → 微分": ["smooth", "deriv"],
    "減直線背景": ["bg"],
    "線性化 dV/dI（兩側直線 → 微分）": ["linearize", "deriv"],
    "二次微分（平滑後微分兩次）": ["smooth", "deriv", "deriv"],
    "對稱化（反對稱）": ["symx"],
    "lock-in 訊號當作 dV/dI": ["lockin"],
    "lock-in → 二次微分 d²V/dI²": ["lockin", "smooth", "deriv"],
    "每條掃描減平均（看細小的變化）": ["submean"],
}


# v2.68.0：這兩個功能改成資料處理的步驟（左邊清單不再單獨列卡片）；「↗ 詳細」打開完整的功能（上下對照、逐筆設定）
DETAIL = {"bg": "背景相減（多項式 / 平滑）", "linearize": "線性化 dV/dI（兩側直線取代雜訊）"}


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


# ---------------------------------------------------------------- 一鍵開關（v2.140.0：圖上方「🧪 處理・輸出」那一列）
QUICK_RANK = ("lockin", "ref", "crop", "unclip", "smooth", "bg", "linearize", "symx", "submean", "offset", "deriv", "abs", "norm", "log")
QUICK = (("smooth", "平滑", "雜訊抹掉，往上跳的那一步、窄的峰不會變寬；右邊選用幾個點"), ("bg", "減直線", "減掉一條直線背景（要更高次、只用兩端擬合：按「詳細…」）"),
         ("submean", "減平均", "每條減自己的平均。往上跳的位置、掃的範圍不一樣時，平均也不一樣 → 平台會被推開；IV 要對齊請用「對齊平台」"),
         ("offset", "對齊平台", "每條各自找中間平掉的地方（超導區間）移到 0：量測時 DC drift 造成的整條平移就對齊了。沒有平台的 → 用電流 0 附近的值"),
         ("deriv", "微分", "dy/dx：V 對 I → dV/dI。雜訊大就一起開「平滑」"), ("deriv2", "二次微分", "再微分一次：找轉折、小台階"),
         ("norm", "正規化", "每條除以自己的最大值：形狀放在一起比"),
         ("log", "log₁₀", "永遠最後才取：有微分的圖 = log₁₀(dV/dI)，沒有微分的 = log₁₀|V|。只想讓縱軸用 log 刻度 → 勾「Y 軸 log」"))


def quick_state(pipe, category=None):
    """那一列每個開關現在開著沒：{key: bool}。"""
    keys = [st["key"] for st in active_steps(pipe, category)]
    n = keys.count("deriv")
    out = {k: k in keys for k, _t, _tip in QUICK}
    out["deriv"], out["deriv2"] = n == 1, n >= 2
    return out


def quick_toggle(pipe, what, category=None, window=None):
    """按一下那一列的開關 → 新的設定。新的步驟自己排到該在的位置（先平滑、減背景，再微分，最後才 log），
    已經排好的順序不動；總開關本來關著 → 只開這一個（以前留下的步驟不會一起跑出來）。what = "none"：全部關。"""
    pipe = normalize(pipe)
    if what == "none":
        pipe["on"] = False
        return pipe
    live = bool(active_steps(pipe, category))
    now = quick_state(pipe, category)
    if not live:
        for st in pipe["steps"]:
            st["on"] = False
    pipe["on"] = True
    if category and category not in pipe["scope"] and pipe["scope"] != SCOPES[0]:
        pipe["scope"] = SCOPES[0]
    key = "deriv" if what == "deriv2" else what
    want = 0 if now.get(what) else (2 if what == "deriv2" else 1)
    have = [st for st in pipe["steps"] if st["key"] == key]
    for k, st in enumerate(have):
        st["on"] = k < want
    while len(have) < want:
        st = new_step(key)
        if key == "offset":
            st["how"] = PLATEAU
        rank = QUICK_RANK.index(key)
        at = next((i for i, q in enumerate(pipe["steps"]) if QUICK_RANK.index(q["key"]) > rank), len(pipe["steps"]))
        pipe["steps"].insert(at, st)
        have.append(st)
    if key == "smooth":
        pipe = fresh(pipe)
        for st in pipe["steps"]:
            if window is not None and st["key"] == key:
                st["window"] = str(window)
    if not active_steps(pipe, category):
        pipe["on"] = False
    return pipe


def key_of(steps):
    """快取用的字串：步驟一樣才算同一份資料。"""
    return json.dumps(steps, ensure_ascii=False, sort_keys=True) if steps else ""


def describe(steps):
    return " → ".join(STEPS[st["key"]][0] for st in steps)


SHORT = {"lockin": "÷ I_ac", "ref": "參考 run {run}", "crop": "裁切", "unclip": "去上限", "smooth": "平滑 {window}", "bg": "扣背景", "linearize": "線性化", "deriv": "微分",
         "abs": "|y|", "log": "log", "norm": "正規化", "offset": "平移 y", "submean": "減平均", "symx": "對稱化"}


def short_tags(steps):
    """資料處理的步驟 → 圖上的小標籤（v2.115.0）：["平滑 11", "扣背景", "微分"]。"""
    out = []
    for st in steps or []:
        if _is_ref(st):                               # 參考 run：沒填的不算；寫出相減還是相除
            if ref_run(st) is None:
                continue
            out.append(("÷ run " if _ref_is_div(st) else "− run ") + str(ref_run(st)))
            continue
        if st.get("key") == "offset" and str(st.get("how", "")).startswith("超導平台"):
            out.append("對齊平台")
            continue
        t = SHORT.get(st.get("key"), STEPS.get(st.get("key"), (st.get("key"),))[0])
        try:
            t = t.format(**{k: v for k, v in st.items() if isinstance(k, str)})
        except (KeyError, IndexError, ValueError):
            pass
        if t == "微分" and out and out[-1] in ("微分", "二次微分"):      # 連微兩次：寫「二次微分」（以前重複的被合併，只剩「微分」）
            out[-1] = "二次微分" if out[-1] == "微分" else "三次微分"
            continue
        out.append(t)
    return out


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


def meter_reading(y_axis):
    """電表直接量到的電壓、電流（不是 lock-in、也還沒有微分過）。"""
    return y_axis.unit in ("V", "A") and not getattr(y_axis, "d_order", 0) and not is_lockin(y_axis.name)


def with_spikes(steps, y_axis):
    """「平滑（留住跳變）」要不要順便拿掉單點的尖刺（v2.204.0，建議 7）：量到的是電壓、電流，而且還沒有微分的才拿；
    lock-in 的 dV/dI 一格寬的峰可能就是 Ic，不碰。"""
    if not meter_reading(y_axis):
        return steps
    out, raw = [], True
    for st in steps:
        out.append(dict(st, _spikes=True) if raw and _is_keep(st) else st)
        raw = raw and st["key"] not in ("deriv", "abs", "log", "norm", "ref")
    return out


def smooth_note(steps, what, drawn):
    """找 Ic、轉折用的是沒有平滑的資料（registry.Item.sharp）：文字結果要寫的那一行；沒開平滑 → ""。整條抹的那幾種會讓 Ic 變小，寫少多少。"""
    on = [st for st in steps or [] if st.get("key") == "smooth"]
    if not on:
        return ""
    w = max([0, *(_odd(st.get("window"), 11) for st in on if not _is_keep(st))])
    return f"{what}用沒有平滑的資料" + (f"：平滑 {w} 點會把跳變抹寬，{drawn[0]}少約 {(w - 1) // 2} 個電流點" + drawn[2] if w else "") + f"。{drawn[1]}照你開的平滑畫"


def fresh(pipe):
    """正在用的設定（開資料庫時記得的、按「平滑」時）：以前預設的 Savitzky–Golay → 現在的預設「留住跳變」（v2.203.0）。
    存過的範本、結果檔不走這裡：照當時的做法，畫出來才會一樣。要用 Savitzky–Golay 的，「詳細…」裡選過就會留著。"""
    pipe = normalize(pipe)
    for st in pipe["steps"]:
        if st["key"] == "smooth" and st["method"] == SMOOTH_OLD:
            st["method"] = SMOOTH_HOW[0]
    return pipe


def _smooth(y, w, method, spikes=False):
    n = y.size
    if w < 3 or n < 5:
        return y
    if method.startswith("留住"):
        from .edgesmooth import keep_edges
        return keep_edges(y, w, spikes)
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


def _slopes(x, y, w=0):
    """微分 → (x, dy/dx)。v2.204.0（建議 5）：沒有平滑 = 相鄰兩點的斜率，放在兩點中間（少一點），和「色圖（微分）」「微分 dV/dI」一樣：
    一格就跳上去的地方還是一格寬。以前用前後兩點（np.gradient）：亮線變成兩格寬、只剩一半高。中間有拿掉的點 → 用兩邊留著的點算，空的地方照樣空。"""
    ok = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
    if w >= 3 and ok.size > w:
        out = np.full_like(y, np.nan)
        out[ok] = _deriv(x[ok], y[ok], w)
        return x, out
    if x.size < 2 or ok.size < 3:
        return x, np.full_like(y, np.nan)
    xm, out = 0.5 * (x[:-1] + x[1:]), np.full(x.size - 1, np.nan)
    a, b = ok[:-1], ok[1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        d = (y[b] - y[a]) / (x[b] - x[a])
    xm[a], out[a] = 0.5 * (x[a] + x[b]), np.where(np.isfinite(d), d, np.nan)
    return xm, out


def _value_at(x, y, how):
    ok = np.isfinite(y)
    if not ok.any():
        return np.nan
    if how.startswith("超導平台"):
        from .plateau import level
        return level(x, y)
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


def _bg(x, y, order, region, method="", window=0, xlo=None, xhi=None):
    """減背景：多項式（先把 x 標準化，10 次也不會數值不穩）或很寬的 Savitzky–Golay 平滑。
    xlo / xhi：只用這段 x 擬合（SI 單位），範圍外用同一條多項式外插。"""
    ok = np.isfinite(x) & np.isfinite(y)
    if str(method).startswith("寬平滑"):
        n = int(ok.sum())
        if n < 7:
            return y
        o = np.flatnonzero(ok)[np.argsort(x[ok])]
        w = int(window) if int(window or 0) > 3 else max(n // 5, 5)
        w = w if w % 2 else w + 1
        w = min(w, n if n % 2 else n - 1)
        from scipy.signal import savgol_filter
        out = y.copy()
        out[o] = y[o] - savgol_filter(y[o], w, 2)
        return out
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
    if xlo is not None:
        use &= x >= xlo
    if xhi is not None:
        use &= x <= xhi
    if use.sum() <= order + 1:
        use = ok
    xm, xsd = float(np.mean(x[use])), float(np.std(x[use]) or 1.0)
    c = np.polyfit((x[use] - xm) / xsd, y[use], int(order))
    return y - np.polyval(c, (x - xm) / xsd)


def parse_edges(text):
    """「-870, 950」→ (-870.0, 950.0)（μA）；看不懂 → ValueError。"""
    parts = [t for t in str(text).replace("，", ",").replace(";", ",").split(",") if t.strip()]
    if len(parts) != 2:
        raise ValueError(f"edges 要兩個數字（負側, 正側），收到「{text}」")
    a, b = float(parts[0]), float(parts[1])
    return (min(a, b), max(a, b))


def _linearize(x, y, edges, width):
    """|I| 超過 edge 的部分用 Huber 直線取代（x、y 都是 SI；edges、width 是 μA）。點不夠 → 原樣。"""
    try:
        neg, pos = parse_edges(edges)
    except ValueError:
        return y
    w = abs(_f(width, 500.0)) or 500.0
    ok = np.isfinite(x) & np.isfinite(y)
    xu = x / 1e-6
    from .common import robust_linear_fit
    out = y.copy()
    for side, edge in (("neg", neg), ("pos", pos)):
        fit = ok & ((xu < edge) & (xu >= edge - w) if side == "neg" else (xu > edge) & (xu <= edge + w))
        if np.count_nonzero(fit) < 3:
            continue
        b0, b1 = robust_linear_fit(xu[fit], y[fit] / 1e-3)          # 和線性化功能一樣用 μA、mV 擬合（Huber 尺度一樣）
        m = (xu < edge) if side == "neg" else (xu > edge)
        out[m] = (b0 + b1 * xu[m]) * 1e-3
    return out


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
    unit_ = 1.0
    for st in steps:
        k = st["key"]
        if k == "lockin":
            amp = _f(st.get("amp"), 1e-9) or 1e-9
            y = y / amp
            unit_ = unit_ * amp
        elif k == "_shift":                          # v2.140.0：這一筆手動平移（量到的單位；registry 放進來，不在使用者的步驟裡）
            y = y + st["dy"] / unit_
        elif k == "ref":                             # apply_curve 已經把參考的資料放進 st["_ref"]（做過前面的步驟）
            got = st.get("_ref")
            if got is not None:
                y = _ref_apply(y, _interp_on(x, got[0], got[1]), _ref_is_div(st))
        elif k == "crop":
            lo, hi = _f(st.get("lo"), None), _f(st.get("hi"), None)
            keep = np.ones(x.size, bool)
            if lo is not None:
                keep &= x >= lo * x_scale
            if hi is not None:
                keep &= x <= hi * x_scale
            x, y = x[keep], y[keep]
        elif k == "unclip":
            from .curvecheck import flat_ends
            got = flat_ends(x, y)
            if got:
                keep = np.ones(x.size, bool)
                if got[0] is not None:
                    keep &= ~(x < got[0])
                if got[1] is not None:
                    keep &= ~(x > got[1])
                x, y = x[keep], y[keep]
        elif k == "smooth":
            ok = np.isfinite(y)
            if ok.sum() >= 5:
                y = y.copy()
                y[ok] = _smooth(y[ok], _odd(st.get("window"), 11), str(st.get("method", "")), bool(st.get("_spikes")))
        elif k == "bg":
            lo, hi = _f(st.get("lo"), None), _f(st.get("hi"), None)
            y = _bg(x, y, int(_f(st.get("order"), 1)), str(st.get("region", "全部")), str(st.get("method", "")),
                    int(_f(st.get("window"), 0)), None if lo is None else lo * x_scale, None if hi is None else hi * x_scale)
        elif k == "linearize":
            y = _linearize(x, y, st.get("edges", ""), st.get("width", "500"))
        elif k == "deriv":
            x, y = _slopes(x, y, _odd(st.get("smooth"), 0))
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
        elif k == "submean":                       # 1D、2D 的每一條：整條減自己的平均（「每欄」在 apply_map 整張一起算）
            if str(st.get("how", "")).startswith("整張"):     # 1D 的「扣平面」= 減直線
                ok = np.isfinite(x) & np.isfinite(y)
                if ok.sum() >= 2:
                    y = y - np.polyval(np.polyfit(x[ok], y[ok], 1), x)
            else:
                y = _center(y, st.get("how", ""))
        elif k == "symx":
            y = _symx(x, y, str(st.get("how", "")).startswith("反"))
    return x, y


_unit_div = M.derivative_unit          # y 的單位 ÷ x 的單位（v2.165.0：和圖上的微分用同一個）


def lockin_steps(steps, y_name, run_name="", override=None, auto=None):
    """這條資料要做的步驟：lock-in 那一步只對 lock-in 通道做（設定「只套用在 lock-in 通道」時）；
    激發振幅換成這一筆實際用的（這一筆手動填的 → 名稱裡的 Iac=… → 預設值）。"""
    out = []
    for st in steps:
        if st["key"] == "lockin":
            if str(st.get("only", "是")) == "是" and not is_lockin(y_name):
                continue
            st = dict(st, amp=f"{lockin_amp(st, run_name, override, auto)[0]:.12g}")
        out.append(st)
    return out


def axis_after(y_axis, x_axis, steps, values):
    """處理後 y 軸的名稱、單位、符號。"""
    name, unit, sym = y_axis.name, y_axis.unit, y_axis.sym
    order, base_sym, base_unit = 0, sym, unit
    d_order = 0
    for st in steps:
        k = st["key"]
        if k == "lockin" and order and base_sym.endswith("$_\\mathrm{ac}$"):      # 先微分 V_ac 再 ÷ I_ac：一樣是 dV/dI 再微分
            sym = M.deriv_symbol(M.deriv_symbol(base_sym[0], x_axis.sym if x_axis.unit in ("A", "V") else ("I" if base_unit == "V" else "V")), x_axis.sym, order)
            unit = _unit_div(unit, "A" if base_unit == "V" else "V")
            continue
        if k == "lockin" and order == 0:
            if base_sym in ("V$_\\mathrm{ac}$", "I$_\\mathrm{ac}$"):     # V_ac ÷ I_ac 就是 dV/dI：用一般的 V、I
                base_sym = base_sym[0]
            if (base_unit, x_axis.unit) in (("V", "A"), ("A", "V")):
                # 掃描軸就是直流偏壓（I 或 V）：lock-in 量到的是對它的微分 → 之後要二次微分時只再微分一次
                order, d_order = 1, 1
                unit = _unit_div(base_unit, x_axis.unit)
                sym = M.deriv_symbol(base_sym, x_axis.sym, 1)
            else:
                # 掃描軸不是偏壓（例如閘極 × 閘極、定電流）：就是那個偏壓點的微分電阻（電導），當成一般的量
                exc = "I" if base_unit == "V" else "V"
                unit = "Ω" if base_unit == "V" else ("S" if base_unit == "A" else _unit_div(base_unit, ""))
                sym = M.deriv_symbol(base_sym, exc, 1)
                base_sym, base_unit = sym, unit
            continue
        if k == "deriv":
            order += 1
            unit = _unit_div(unit, x_axis.unit)
            sym = M.deriv_symbol(sym, x_axis.sym)           # v2.165.0：已經是微分的再微分 → 次數加上去（d²V/dI²、d³V/dI³）
            name = f"d{order}_{y_axis.name}"
        elif k == "ref" and ref_run(st) is not None:
            if _ref_is_div(st):
                sym, unit, order = f"{M.plain(sym)} / {M.plain(sym)}(run {ref_run(st)})", "", 99
            # v2.153.0（使用者 2026-12-25）：減參考、扣背景、減平均都不改軸的名稱（V 還是 V、微分後是 dV/dI）；
            # 做了哪些處理寫在整張圖的標題後面（app_raw.tags_into_title）
        elif k == "log":
            sym, unit, name, order = f"log₁₀|{M.plain(sym)}" + (f" [{unit}]" if unit else "") + "|", "", f"log_{name}", 99
        elif k == "abs" and unit:
            sym = f"|{M.plain(sym)}|"
        elif k == "norm":
            sym, unit, order = f"{M.plain(sym)} (norm.)", "", 99
        elif k == "symx":
            pass
        if order == 99:
            base_sym, base_unit, order = sym, unit, 0
    more = dict(times=order, of_sym=base_sym, of_unit=base_unit) if order else {}
    if d_order and 0 < order <= 2:                  # 微分的次數（給之後要 dV/dI、d²V/dI² 的分析用）
        more.update(d_order=order, d_base_sym=base_sym, d_base_unit=base_unit)
    return ProcAxis(name, unit, values, sym_text=sym, **more)


def with_shift(steps, dy):
    """把這一筆的手動平移放進步驟裡：排在最後一個「會把高度歸零」的步驟（減背景、減平均、平移）後面、微分和 log 前面；
    沒有那種步驟 → 最前面。這樣先自動對齊、再手動微調，兩個不會互相蓋掉。"""
    at = 0
    for i, st in enumerate(steps):
        if st["key"] in ("deriv", "abs", "norm", "log", "linearize"):
            break
        if st["key"] in ("bg", "submean", "offset"):
            at = i + 1
    return list(steps[:at]) + [{"key": "_shift", "dy": float(dy)}] + list(steps[at:])


def on_axis(steps, x_name):
    """橫軸是第幾次讀數、時間的（方波）沒有「超導平台」「電流 0 附近」：那一步不做（v2.224.0；以前拿第一個讀數當 0，曲線頁的方波整條被移掉）。"""
    if not (M.is_counter(x_name) or "time" in str(x_name).lower()):
        return steps
    return [s for s in steps if not (s["key"] == "offset" and str(s.get("how", "")).startswith("超導平台"))]


def apply_curve(curve, steps, run_name="", amp=None, auto=None):
    """registry.Item.curve() 用：回傳處理過的 Curve（沒有步驟就原樣回傳）。
    run_name：實驗名稱（lock-in 的 Iac=…）；amp：這一筆手動填的激發振幅。"""
    if not steps:
        return curve
    steps = on_axis(lockin_steps(steps, curve.y.name, run_name, amp, auto), curve.x.name)
    if not steps:
        return curve
    xs, ux = M.si_scale(curve.x.values, curve.x.unit)
    steps = _resolve_refs_1d(with_spikes(steps, curve.y), curve.y.name, xs)
    x, y = run_1d(curve.x.values, curve.y.values, steps, x_scale=xs)
    ya = axis_after(curve.y, curve.x, steps, y)
    return replace(curve, x=replace(curve.x, values=x), y=ya)


def _resolve_refs_1d(steps, channel, xs):
    """「參考 run」那一步：把參考的曲線讀進來、做過排在它前面的步驟，放進 st["_ref"] = (x, y)。沒填 run 的那一步拿掉。"""
    if not any(_is_ref(st) for st in steps):
        return steps
    out = []
    for st in steps:
        if _is_ref(st):
            c = _ref_load(st, channel, "curve")
            if c is None:
                continue
            xr, yr = run_1d(c.x.values, c.y.values, [s_ for s_ in out if not _is_ref(s_)], x_scale=xs)   # （參考自己不再套別的參考）
            st = dict(st, _ref=(xr, yr))
        out.append(st)
    return out


def _ref_map(Fo, Zo, So, st, channel, before, xs):
    """色圖的「參考 run」：列數要一樣；參考先做過前面的步驟，每一條掃描各自照快軸內插。"""
    m = _ref_load(st, channel, "map")
    if m is None:
        return Zo
    Fr, Zr, Sr = (np.asarray(a, float) for a in (m.fast.values, m.z.values, m.slow.values))
    if Zr.ndim != 2 or Zr.shape[0] != Zo.shape[0]:
        raise RefError(f"參考 run {ref_run(st)} 的掃描條數不一樣（{Zr.shape[0] if Zr.ndim == 2 else '不是色圖'} ≠ {Zo.shape[0]}）：不能逐條相減 / 相除")
    if before:
        Fr, Zr, Sr = _rows_all(Fr, Zr, Sr, before, xs)
    R = np.vstack([_interp_on(Fo[i], Fr[i], Zr[i]) for i in range(Zo.shape[0])])
    return _ref_apply(Zo, R, _ref_is_div(st))


def _rows(F, Z, S, steps, xs):
    """2D 的每一條掃描（快軸）各自做 steps；裁切時長度不同的列補 NaN。回傳 (F, Z, S)。"""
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
    return Fo, Zo, So


def _rows_all(F, Z, S, steps, xs, channel=None):
    """整張色圖做 steps：一般的步驟一條一條做；「每欄減平均 / 扣平面」「參考 run」要整張一起算。回傳 (F, Z, S)。"""
    Fo, Zo, So = F, Z, S
    seg, done = [], []
    for st in list(steps) + [None]:
        if st is not None and not (_is_col(st) or _is_ref(st) or _is_keep(st)):
            seg.append(st)
            continue
        if seg:
            Fo, Zo, So = _rows(Fo, Zo, So, seg, xs)
            done += seg
            seg = []
        if st is not None:
            if _is_keep(st):                        # 「留住跳變」：整張一起算比一條一條快（v2.203.0）
                from .edgesmooth import keep_edges
                Zo = keep_edges(Zo, _odd(st.get("window"), 11), bool(st.get("_spikes")))
            elif _is_ref(st):
                if channel is not None:              # （參考那一張自己做前面的步驟時 channel=None：裡面的「參考」不再往下找）
                    Zo = _ref_map(Fo, Zo, So, st, channel, list(done), xs)
            elif str(st.get("how", "")).startswith("整張"):
                Zo = sub_plane(Fo, Zo, So)
            else:
                Zo = _center(Zo, st.get("how", ""), axis=0)
            done.append(st)
    return Fo, Zo, So


def apply_map(m, steps, run_name="", amp=None, auto=None):
    """registry.Item.map2d() 用：每一條掃描（快軸）各自處理；裁切時長度不同的列補 NaN。"""
    steps = lockin_steps(steps, m.z.name, run_name, amp, auto)
    if not steps:
        return m
    F = np.asarray(m.fast.values, float)
    Z = np.asarray(m.z.values, float)
    S = np.asarray(m.slow.values, float)
    xs, _u = M.si_scale(F, m.fast.unit)
    steps = [st for st in steps if not (_is_ref(st) and ref_run(st) is None)]       # 沒填 run 的「參考」不做
    Fo, Zo, So = _rows_all(F, Z, S, with_spikes(steps, m.z), xs, channel=m.z.name)
    za = axis_after(m.z, m.fast, steps, Zo)
    return replace(m, slow=replace(m.slow, values=So), fast=replace(m.fast, values=Fo), z=za)
