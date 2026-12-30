"""電流零點：找出偏多少、說它造成什麼、按一下扣掉（v2.206.0，使用者 2026-12-30「1-13」第 2 項；算法在 core/izero.py）。

量到的 I⁺ 少 δ、|I⁻| 多 δ → I⁺ + I⁻ 每個磁場都多 −2δ，看起來像零磁場也有的二極體效應。不會自己扣：參數「電流零點」空白 = 沒有扣，
按「扣掉電流零點」就把那個數字填進去（看得到、改得掉）。找的時候一律用沒有扣的資料。"""
from __future__ import annotations

import numpy as np

from ..core import izero as IZ
from ..core.registry import P
from . import _average as AV
from ._common import _cached, _fingerprint, to_float

KEY = "tr_i0"
LEAST = 0.05             # 2δ 不到最大的 I⁺ + I⁻ 的百分之五：不影響結論，結果卡不標 ⚠


def param(section):
    return P(KEY, "電流零點：樣品真的電流比設定的多多少（空白 = 不扣）", "", section=section, shared="電流零點",
             tip="電流源設 0 的時候樣品裡不一定是 0：量到的 I⁺ 會少這麼多、|I⁻| 多這麼多，I⁺ + I⁻ 每個磁場都差兩倍，看起來像零磁場也有的二極體效應。"
                 "文字結果會寫從正常態那一段看出來偏多少；圖上方「扣掉電流零點」按一下就填好。自己填：圖上的電流單位，或寫單位（3uA）")


def value(p, fs):
    """參數 → A（沒填、看不懂 = 0）。"""
    from ..core.numparse import parse
    t = str(p.get(KEY) or "").strip().replace("−", "-").replace("μ", "u")
    if not t:
        return 0.0
    try:
        v = float(parse(t)) if t[-1] in "Aa" else to_float(t) * fs
    except (ValueError, TypeError):
        return 0.0
    return v if np.isfinite(v) else 0.0


def without(p):
    """這一頁自己移（或還沒要移）的時候，交給描線的參數：不要再移一次。"""
    return dict(p, **{KEY: ""}) if p.get(KEY) else p


def shift(t, side, off):
    """描好的一邊整條移到真的電流（正電流 + δ、負電流的大小 − δ）；原本的電流 = 現在的 − t["i0"]。"""
    if not off:
        return dict(i0=0.0)
    by = side * off
    out = {k: np.asarray(t[k], float) + by for k in ("v", "d", "raw_v", "raw_d", "other_v", "other_d", "early", "huge", "gm")}
    out.update(i0=by, bands=[(a + by, b + by) for a, b in t["bands"]], small=[dict(q, v=q["v"] + by, d=q["d"] + by) for q in t["small"]])
    return out


def main_line(q):
    """主要跳上去的地方（兩種 Ic 的時候是第二個），沒有扣零點的；原始的 V 標在跳的前一點，加半格。"""
    half = 0.0 if q["mid_on"] else 0.5 * float(np.median(np.diff(q["g"])))
    with np.errstate(all="ignore"):
        return np.fmax.reduce([np.asarray(q[k], float) + half * ("v" in k) for k in ("v", "d", "other_v", "other_d")]) - q.get("i0", 0.0)


def one(a, b):
    """一對 I⁺、I⁻ → izero.estimate 的結果（沒有扣零點的資料）；看不出來 → None。"""
    a, b = AV.members(a.get("coarse", a))[0], AV.members(b.get("coarse", b))[0]
    if a["lock"] or b["lock"]:
        return None
    g, gb, Ia, Ib = a["g"] - a.get("i0", 0.0), b["g"] - b.get("i0", 0.0), main_line(a), main_line(b)

    def make():
        cell = float(np.median(np.abs(np.diff(a["B"])))) if len(a["B"]) > 1 else 0.0
        k = np.abs(a["B"][:, None] + a.get("zero", 0.0) - b["B"][None, :] - b.get("zero", 0.0)).argmin(axis=1)
        ok = np.flatnonzero(np.abs(a["B"] + a.get("zero", 0.0) - b["B"][k] - b.get("zero", 0.0)) <= 0.6 * cell)
        if len(ok) < 6:
            return (None,)
        Vb = b["V"][k[ok]]
        if len(gb) != len(g) or np.max(np.abs(gb - g)) > 1e-3 * (g[1] - g[0]):
            Vb = np.array([np.interp(g, gb, y, left=np.nan, right=np.nan) for y in Vb])
        avoid = [(x - q.get("i0", 0.0), y - q.get("i0", 0.0)) for q in (a, b) for x, y in q["bands"]]
        return (IZ.estimate(g, a["V"][ok], Vb, Ia[ok], Ib[k[ok]], avoid, 0.5 * (a["Rs"] + b["Rs"])),)
    from .ic_trace import _FOUND
    return _cached(("i0", _fingerprint(g, a["B"], a["V"]), _fingerprint(gb, b["B"], b["V"]), _fingerprint(np.nan_to_num(Ia), np.nan_to_num(Ib))), make, _FOUND, 300)[0]


def look(pairs):
    """好幾對合起來 → dict(off, err, sure, each = [每一對的 (第幾對, off, err)], same = 每一對都一樣嗎)；都看不出來 → None。"""
    got = [(i, q["off"], q["err"]) for i, (a, b) in enumerate(pairs) for q in [one(a, b)] if q]
    if not got:
        return None
    o, e = np.array([w[1] for w in got]), np.array([w[2] for w in got])
    w = 1 / e ** 2
    off, err = float((o * w).sum() / w.sum()), float(1 / np.sqrt(w.sum()))
    chi = float(((o - off) ** 2 * w).sum()) / max(len(o) - 1, 1)
    same = len(o) < 2 or chi < 6
    err *= max(1.0, np.sqrt(chi)) if len(o) > 1 else 1.0
    return dict(off=off, err=err, sure=abs(off) > IZ.SURE * err and same, each=got, same=same or abs(off) <= IZ.SURE * err)


def _pm(x, e, fs, unit, sign=True):
    from .ic_trace import pm
    a, b, _d = pm(x / fs, e / fs)
    return (("+" if sign and not a.startswith("-") else "") + f"{a} ± {b} {unit}").replace("-", "−")


BLIND = "照參數「電流零點」填的扣，這幾張自己看不出對不對（要掃到兩邊都回到正常態）：換了別的樣品、別天量的要改掉"


def words(z, p, fs, unit, worst, even=None):
    """→ (幾行字, 結果卡要不要標 ⚠ 的理由或 "")。worst = 現在圖上最大的 |I⁺ + I⁻|（A）；even = 不變號的部分的平均（A；沒有 = None）。"""
    now = value(p, fs)
    num = lambda x: f"{x / fs:+.3g} {unit}".replace("-", "−")      # noqa: E731
    if now:
        far = z is not None and abs(z["off"] - now) > max(IZ.SURE * z["err"], 0.02 * abs(now))
        return [("⚠ " if far or z is None else "") + f"已扣掉電流零點 {num(now)}（I⁺ 加、|I⁻| 減這麼多；I⁺ + I⁻ 變了 {num(2 * now)}）"
                + (f"；從正常態那一段看是 {_pm(z['off'], z['err'], fs, unit)}" + ("，和填的對不上" if far else "") if z else f"；{BLIND}") + "。不要扣：圖上方「不扣電流零點」"], (
                    f"扣掉的電流零點 {num(now)} 和從正常態那一段看的（{num(z['off'])}）對不上" if far else "")
    if z is None:
        if even is not None and abs(even) >= 2 * LEAST * worst:              # 正負差裡有一塊不變號的，又看不出零點：老實說分不出來
            return [f"不變號的部分平均 {num(even)}：電流零點偏 {num(-even / 2)} 也會這樣，這幾張看不出來（要掃到兩邊都回到正常態，大約 Ic 的 1.5 倍）"], ""
        return [], ""
    if not z["same"]:
        lo, hi = min(w[1] for w in z["each"]), max(w[1] for w in z["each"])
        return [f"電流零點每一對算出來的不一樣（{num(lo)} ~ {num(hi)}）：不像儀器的零點，沒有給扣掉的按鈕"], ""
    if not z["sure"]:
        most = 2 * (abs(z["off"]) + 2 * z["err"])
        if most < 0.25 * worst:                                              # 夠準、又比正負差的小很多才值得說
            how = "可能偏" if abs(z["off"]) > 1.5 * z["err"] else "從正常態那一段看是"
            tail = "，不到誤差的三倍、還不能確定" if how == "可能偏" else "，和 0 分不開"
            return [f"電流零點：{how} {_pm(z['off'], z['err'], fs, unit)}{tail}；就算有，I⁺ + I⁻ 也只差 {most / fs:.2g} {unit} 以內，正負差多少不是它造成的"], ""
        return [], ""
    big = 2 * abs(z["off"]) >= LEAST * worst
    out = [("⚠ " if big else "") + f"電流零點大約偏 {_pm(z['off'], z['err'], fs, unit)}（樣品真的電流比設定的多這麼多；從正常態那一段看的）：I⁺ + I⁻ 裡每個磁場都有 {num(-2 * z['off'])} 是它造成的"
           + ("，看起來會像零磁場也有的二極體效應。按圖上方「扣掉電流零點」" if big else "，和最大的比很小")]
    if big and even is not None and abs(even + 2 * z["off"]) < 0.35 * abs(2 * z["off"]) + 2 * z["err"]:
        out.append(f"  不變號的部分平均 {num(even)}，和它差不多：多半就是電流零點，扣掉再看還剩多少")
    return out, f"電流零點大約偏 {num(z['off'])}，正負的差裡有 {num(-2 * z['off'])} 是它造成的：按「扣掉電流零點」" if big else ""


def of_maps(ip, in_, p):
    """一張 I > 0、一張 I < 0 的 2D（同一張也可以）→ look 的結果。"""
    from ..core.registry import sharp
    from .ic_trace import item_parts
    got = [next((dict(q, run=it.run_id) for q in item_parts(sharp(it).map2d(), without(p), 1.0, it.run_id) if q["side"] == s), None) for it, s in ((ip, 1), (in_, -1))]
    return look([tuple(got)]) if all(got) else None


def told(p, fs, unit):
    """1D 扣掉了：一行字（放最上面：這個設定換了別的 run 還在）；沒有扣 → []。"""
    now = value(p, fs)
    return [f"⚠ 已扣掉電流零點 {now / fs:+.3g} {unit}（I⁺ 加、|I⁻| 減這麼多；I⁺ + I⁻ 變了 {2 * now / fs:+.3g} {unit}）；".replace("-", "−") + BLIND.replace("這幾張自己看不出對不對（要掃到兩邊都回到正常態）", "固定磁場的 IV 自己看不出對不對") + "。不要扣：把參數清空"] if now else []


def caveat(d, fs, unit):
    """1D：I⁺ + I⁻ 不是 0 的時候，電流零點偏掉也會這樣（一個磁場的資料分不出來）。d = I⁺ + I⁻（A）。"""
    return (f"電流零點偏掉也會這樣：這個差全部是它的話，零點要偏 {-d / 2 / fs:+.3g} {unit}（樣品真的電流比設定的多這麼多）。固定磁場的 IV 分不出來，"
            "同樣接點的磁場 × 電流 2D「描出隨磁場變的 Ic」會從正常態那一段看，看出來的填進參數「電流零點」就會扣掉").replace("-", "−")


def _set(text, say):
    def go(app):
        app.set_params({KEY: text}, say)
    return go


def buttons(z, p, fs, unit):
    if value(p, fs):
        return [("不扣電流零點", _set("", "電流零點沒有扣了（Ctrl+Z 復原）"))]
    if z is None or not z["sure"]:
        return []
    from .ic_edges import fix_value
    v = f"{z['off'] / fs:+.3g} {unit}".replace("-", "−")
    return [(f"扣掉電流零點 {v}", _set(fix_value(z["off"]), f"扣掉電流零點 {v}：I⁺ 加、|I⁻| 減這麼多（Ctrl+Z 復原；參數「電流零點」可以改）"))]
