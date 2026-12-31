"""電流零點：找出偏多少、說它造成什麼、按一下扣掉（v2.206.0，使用者 2026-12-30「1-13」第 2 項；算法在 core/izero.py）。

量到的 I⁺ 少 δ、|I⁻| 多 δ → I⁺ + I⁻ 每個磁場都多 −2δ，看起來像零磁場也有的二極體效應。不會自己扣：參數「電流零點」空白 = 沒有扣，
按「扣掉電流零點」就把那個數字填進去（看得到、改得掉）。找的時候一律用沒有扣的資料。"""
from __future__ import annotations

import re

import numpy as np

from ..core import izero as IZ
from ..core import oneway as OW
from ..core.brief import brief as short_line
from ..core.registry import P
from . import _average as AV
from ._common import _cached, _fingerprint, to_float

KEY = "tr_i0"
LEAST = 0.05             # 2δ 不到最大的 I⁺ + I⁻ 的百分之五：不影響結論，結果卡不標 ⚠


def param(section):
    return P(KEY, "電流零點：樣品真的電流比設定的多多少（空白 = 不扣）", "", section=section, shared="電流零點",
             tip="電流源設 0 的時候樣品裡不一定是 0：量到的 I⁺ 會少這麼多、|I⁻| 多這麼多，I⁺ + I⁻ 每個磁場都差兩倍，看起來像零磁場也有的二極體效應。"
                 "文字結果會寫從正常態那一段看出來偏多少；圖上方「扣掉電流零點」按一下就填好。自己填：圖上的電流單位，或寫單位（3uA）；只扣某幾筆前面寫 run 編號（11/12: 3uA），好幾組用「;」隔開")


_SOME = re.compile(r"^((?:run)?[\d\s/／、,，+＋&run]*\d)\s*[:：]\s*(.+)$", re.I)


def _amps(text, fs):
    from ..core.numparse import parse
    t = str(text).strip().replace("−", "-").replace("μ", "u")
    if not t:
        return None
    try:
        v = float(parse(t)) if t[-1] in "Aa" else to_float(t) * fs
    except (ValueError, TypeError):
        return None
    return v if np.isfinite(v) else None


def read(p, fs):
    """參數「電流零點」→ (每一筆都扣的 A, {run 編號: A})。「15uA」= 每一筆；「11/12: 15uA」= 只有那幾筆；「;」隔開好幾組，寫了編號的照自己的。看不懂的那一組不算。"""
    every, some = 0.0, {}
    for t in re.split(r"[;；\n]", str(p.get(KEY) or "")):
        m = _SOME.match(t.strip())
        v = _amps(m[2] if m else t, fs)
        if v is not None and m:
            some.update({int(r): v for r in re.findall(r"\d+", m[1])})
        elif v is not None:
            every = v
    return every, some


def value(p, fs, run=None):
    """這一筆 run 要扣多少（A；沒填、看不懂 = 0）。沒有給 run = 每一筆都扣的那個。"""
    if not p.get(KEY):
        return 0.0
    every, some = read(p, fs)
    return some.get(int(run), every) if run is not None else every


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
        y = np.fmax.reduce([np.asarray(q[k], float) + half * ("v" in k) for k in ("v", "d", "other_v", "other_d")]) - q.get("i0", 0.0)
    return np.where(q["dead"], np.nan, y) if "dead" in q else y             # 沒有超導的磁場不比


def one(a, b):
    """一對 I⁺、I⁻ → izero.estimate 的結果（沒有扣零點的資料）；看不出來 → None。"""
    a, b = AV.members(a.get("coarse", a))[0], AV.members(b.get("coarse", b))[0]
    if a["lock"] or b["lock"] or OW.of_two(a, b, main_line, float(np.median(np.diff(a["g"])))):      # 一邊切換、一邊退回：比的是 Ic 一樣大的磁場，遲滯會看成零點（v2.207.0）
        return None
    g, gb, Ia, Ib = a["g"] - a.get("i0", 0.0), b["g"] - b.get("i0", 0.0), main_line(a), main_line(b)

    def make():
        Vb = b["V"]
        if len(gb) != len(g) or np.max(np.abs(gb - g)) > 1e-3 * (g[1] - g[0]):
            Vb = np.array([np.interp(g, gb, y, left=np.nan, right=np.nan) for y in Vb])
        avoid = [(x - q.get("i0", 0.0), y - q.get("i0", 0.0), s) for q, s in ((a, 1), (b, -1)) for x, y in q["bands"]]
        return (IZ.estimate(g, a["V"], Vb, Ia, Ib, avoid, 0.5 * (a["Rs"] + b["Rs"]), *(q["B"] + q.get("zero", 0.0) for q in (a, b))),)
    from .ic_trace import _FOUND
    return _cached(("i0", _fingerprint(g, a["B"], a["V"]), _fingerprint(gb, b["B"], b["V"]), _fingerprint(np.nan_to_num(Ia), np.nan_to_num(Ib))), make, _FOUND, 300)[0]


def look(pairs):
    """好幾對一起看 → dict(each = [dict(i 第幾對, runs, off, err)…], off、err、sure = 一樣的那一大群合起來的, most、odd = 那一大群、和它們不一樣的)；都看不出來 → None。
    不能全部平均：儀器中間重新歸零過、隔天再量，可能只有一對偏掉，平均起來就看不到了。"""
    each = []
    for i, (a, b) in enumerate(pairs):
        A, Bm = (AV.members(q.get("coarse", q)) for q in (a, b))
        for k in range(max(len(A), len(Bm))):                                # 重掃的平均成一條：一張一張看
            x, y = A[min(k, len(A) - 1)], Bm[min(k, len(Bm) - 1)]
            q = one(x, y)
            if q:
                each.append(dict(i=i, runs=sorted({int(w.get("run", 0)) for w in (x, y)}), off=q["off"], err=q["err"], sure=q["sure"]))
    if not each:
        return None
    o, e = (np.array([w[k] for w in each]) for k in ("off", "err"))
    near = np.abs(o[:, None] - o[None, :]) <= IZ.SURE * np.hypot(e[:, None], e[None, :])
    most = near[max(range(len(o)), key=lambda j: (near[j].sum(), -abs(o[j])))]
    w = 1 / e[most] ** 2
    off = float((o[most] * w).sum() / w.sum())
    chi = float(((o[most] - off) ** 2 * w).sum()) / max(int(most.sum()) - 1, 1)
    err = max(float(np.sqrt(max(1.0, chi) / w.sum())), 0.5 * float(e[most].min()))      # 內插、格子的誤差每一對都一樣，平均不會變小
    return dict(off=off, err=err, sure=abs(off) > IZ.SURE * err, each=each, most=[q for q, m in zip(each, most) if m], odd=[q for q, m in zip(each, most) if not m])


def _pm(x, e, fs, unit, sign=True):
    from .ic_trace import pm
    a, b, _d = pm(x / fs, e / fs)
    return (("+" if sign and not a.startswith("-") else "") + f"{a} ± {b} {unit}").replace("-", "−")


BLIND = "照參數「電流零點」填的扣，這幾張自己看不出對不對（要兩邊都掃到回到正常態，而且 Ic 要隨磁場變）：換了別的樣品、別天量的要改掉"


def _num(x, fs, unit):
    return f"{x / fs:+.3g} {unit}".replace("-", "−")


def _who(ws, most=3):
    """那幾對 → 「run 22／23、run 24／25」。"""
    said = ["run " + "／".join(map(str, w["runs"])) for w in ws]
    return "、".join(said[:most]) + (f" 等 {len(said)} 對" if len(said) > most else "")


def filled(p, fs, runs):
    """選到的 run 裡有扣的 → {run: A}（沒有扣的不列）。"""
    return {int(r): v for r in runs for v in [value(p, fs, r)] if v}


def found(z):
    """看得出偏了的 → [dict(off, err, who = 那幾對)…]：一樣的那一大群一份（在前面），和它們不一樣的一對一份。"""
    if z is None:
        return []
    return ([dict(off=z["off"], err=z["err"], who=z["most"])] if z["sure"] else []) + [dict(off=w["off"], err=w["err"], who=[w]) for w in z["odd"] if w["sure"]]


def _far(z, p, fs):
    """扣的和從正常態看出來的對不上的那幾對（沒有扣、也沒有偏的不算）。"""
    out = []
    for w in z["each"] if z else []:
        now = value(p, fs, w["runs"][0])
        if now and abs(w["off"] - now) > max(IZ.SURE * w["err"], 0.02 * abs(now)):
            out.append(w)
    return out


def _each(worst):
    return (lambda i: worst[i]) if isinstance(worst, (list, tuple)) else (lambda i: worst)


def wrong(z, p, fs, worst):
    """正負差裡混著電流零點的那幾對（偏了還沒扣而且不小、或扣的對不上）→ {第幾對}：表格那一列標 ⚠。"""
    of = _each(worst)
    if z and z["sure"] and not z["odd"] and isinstance(worst, (list, tuple)):      # 看得出來的都偏一樣多：自己看不出來的那幾對也一樣（同一台儀器）
        own = {w["i"]: w["runs"][0] for w in z["each"]}
        return {i for i, x in enumerate(worst) if x and 2 * abs(z["off"]) >= LEAST * x and not value(p, fs, own.get(i, z["each"][0]["runs"][0]))} | {w["i"] for w in _far(z, p, fs)}
    return {w["i"] for q in found(z) for w in q["who"] if not value(p, fs, w["runs"][0]) and 2 * abs(q["off"]) >= LEAST * of(w["i"])} | {w["i"] for w in _far(z, p, fs)}


def _taken(now, runs, fs, unit):
    """「已扣掉電流零點 …」：每一筆都扣一樣的只寫一個數字；只扣某幾筆的寫是哪幾筆。"""
    if len({now.get(int(r), 0.0) for r in runs}) == 1:
        v = next(iter(now.values()))
        return f"已扣掉電流零點 {_num(v, fs, unit)}（I⁺ 加、|I⁻| 減這麼多；I⁺ + I⁻ 變了 {_num(2 * v, fs, unit)}）"
    each = [f"run {'／'.join(str(r) for r in sorted(now) if now[r] == v)} {_num(v, fs, unit)}" for v in dict.fromkeys(now[r] for r in sorted(now))]
    return f"已扣掉電流零點：{'、'.join(each[:4])}{' …' if len(each) > 4 else ''}（I⁺ 加、|I⁻| 減這麼多），其他的沒有扣"


def words(z, p, fs, unit, worst, even=None, runs=()):
    """→ (幾行字, 結果卡要不要標 ⚠ 的理由或 "")。worst = 現在圖上最大的 |I⁺ + I⁻|（A；一對一個就給 list）；even = 不變號的部分的平均（A；沒有 = None）；runs = 選到的每一筆。"""
    num, pm_ = (lambda x: _num(x, fs, unit)), (lambda q: _pm(q["off"], q["err"], fs, unit))      # noqa: E731
    of, top = _each(worst), max(worst, default=0.0) if isinstance(worst, (list, tuple)) else worst
    runs = sorted({int(r) for r in runs} | {r for w in (z["each"] if z else []) for r in w["runs"]})
    now = filled(p, fs, runs)
    if now:
        far, mine = _far(z, p, fs), [w for w in (z["each"] if z else []) if w["runs"][0] in now]
        if not mine:
            tail = f"；{BLIND}"
        elif not far:
            tail = f"；從正常態那一段看是 {pm_(z) if not z['odd'] else '、'.join(_who([w]) + ' ' + pm_(w) for w in mine[:3])}"
        elif len(far) == len(z["each"]) and not z["odd"]:
            tail = f"；從正常態那一段看是 {pm_(z)}，和填的對不上"
        else:
            tail = f"；{'、'.join(_who([w]) + ' 從正常態那一段看是 ' + pm_(w) for w in far[:3])}，和填的對不上"
        return [("⚠ " if far or not mine else "") + _taken(now, runs, fs, unit) + tail + "。不要扣：圖上方「不扣電流零點」"], (
            f"扣掉的電流零點和從正常態那一段看的對不上（{'、'.join(num(w['off']) for w in far[:2])}）" if far else "")
    if z is None:
        if even is not None and abs(even) >= 2 * LEAST * top:                # 正負差裡有一塊不變號的，又看不出零點：老實說分不出來
            return [f"不變號的部分平均 {num(even)}：電流零點偏 {num(-even / 2)} 也會這樣，這幾張看不出來（要兩邊都掃到回到正常態，大約 Ic 的 1.5 倍，而且 Ic 要隨磁場變）"], ""
        return [], ""
    got = found(z)
    if not got:
        most = max(2 * (abs(w["off"]) + 2 * w["err"]) for w in z["each"])
        if most < 0.25 * top:                                                # 夠準、又比正負差的小很多才值得說
            how = "可能偏" if abs(z["off"]) > 1.5 * z["err"] else "從正常態那一段看是"
            tail = "，不到誤差的三倍、還不能確定" if how == "可能偏" else "，和 0 分不開"
            return [f"電流零點：{how} {pm_(z)}{tail}；就算有，I⁺ + I⁻ 也只差 {most / fs:.2g} {unit} 以內，正負差多少不是它造成的"], ""
        return [], ""
    big = [(q, w) for q in got for w in q["who"] if 2 * abs(q["off"]) >= LEAST * of(w["i"])]
    q, w = max(big, key=lambda g: of(g[1]["i"])) if big else (got[0], None)
    why = f"{'' if len(got) == 1 and not z['odd'] else _who([w]) + ' 的'}電流零點大約偏 {num(q['off'])}，正負的差裡有 {num(-2 * q['off'])} 是它造成的：按「扣掉電流零點」" if big and of(w["i"]) + 2 * abs(q["off"]) >= top else ""
    if len(got) == 1 and not z["odd"]:                                       # 每一對都一樣
        out = [("⚠ " if big else "") + f"電流零點大約偏 {pm_(q)}（樣品真的電流比設定的多這麼多；從正常態那一段看的）：I⁺ + I⁻ 裡每個磁場都有 {num(-2 * q['off'])} 是它造成的"
               + ("，看起來會像零磁場也有的二極體效應。按圖上方「扣掉電流零點」" if big else "，和最大的比很小")]
        if big and even is not None and abs(even + 2 * q["off"]) < 0.35 * abs(2 * q["off"]) + 2 * q["err"]:
            out.append(f"  不變號的部分平均 {num(even)}，和它差不多：多半就是電流零點，扣掉再看還剩多少")
        return out, why
    rest = [w for w in z["each"] if not any(w is x for g in got for x in g["who"])]
    return [short_line(("⚠ " if big else "") + "電流零點不是每一對都一樣（中間歸零過、或不同天量的）：" + "、".join(f"{_who(g['who'])} 大約偏 {pm_(g)}" for g in got[:4])
            + (f"，{_who(rest) + ' ' if len(rest) == 1 else f'其他 {len(rest)} 對'}沒有看到偏" if rest else "") + "。樣品真的電流比設定的多這麼多，偏掉的 I⁺ + I⁻ 每個磁場都差兩倍"
            + (f"（{'、'.join(num(-2 * g['off']) for g in got[:3])}），看起來會像零磁場也有的二極體效應。按圖上方「扣掉電流零點」：每一對扣自己的" if big else "，和最大的比很小"),
                  "、".join(f"{_who(g['who'])} 的電流零點偏 {num(g['off'])}" for g in got[:2]) + ("…" if len(got) > 2 else ""))], why


def unit_of(m):
    """參數「電流零點」沒有寫單位的數字用的單位（和圖上的電流軸一樣）。"""
    from ..core.measurement import si_scale
    return si_scale(m.fast.values, m.fast.unit, name=m.fast.name)[0] or 1.0


def _sides(it, p):
    """一張 2D 描線、沒有扣零點 → 每一邊一份。"""
    from ..core.registry import sharp
    from .ic_trace import item_parts
    m = sharp(it).map2d()
    return [dict(q, it=it, run=it.run_id, m=m) for q in item_parts(m, without(p), unit_of(m), it.run_id)]


def of_maps(ip, in_, p):
    """一張 I > 0、一張 I < 0 的 2D（同一張也可以）→ look 的結果。"""
    got = [next((q for q in _sides(it, p) if q["side"] == s), None) for it, s in ((ip, 1), (in_, -1))]
    return look([tuple(got)]) if all(got) else None


def of_items(items, p):
    """選到的 2D 自己配成對（一張掃正負的，或同溫度、一正一負的兩張）→ look 的結果；配不成對 → None（v2.207.0：只看 Ic 多大的頁也扣零點）。"""
    from .ic_trace import match_pairs
    got = [q for it in items for q in _sides(it, p)]
    pairs = match_pairs(*([q for q in got if q["side"] == s] for s in (1, -1)))
    return look(pairs) if pairs else None


def real(p, fs, run, ip, in_):
    """照設定的電流找到的 (I⁺, |I⁻|) → 樣品真的電流（v2.207.0）。"""
    off = value(p, fs, run)
    return (np.asarray(ip, float) + off, np.asarray(in_, float) - off) if off else (ip, in_)


ENOUGH = 0.02            # 只看 Ic 多大的頁：零點不到最大的 Ic 的百分之二就不提


def brief(z, p, fs, unit, runs, top):
    """只看 Ic 多大的頁（切換電流、多筆 Ic(B)、接面和 bulk、J(x)）→ (幾行字, 結果卡要不要標 ⚠ 的理由或 "")。top = 圖上最大的 Ic（A）。"""
    if filled(p, fs, runs):
        return words(z, p, fs, unit, 0.0, runs=runs)
    got = [q for q in found(z) if abs(q["off"]) >= ENOUGH * top]
    if not got:
        return [], ""
    big = max(got, key=lambda q: abs(q["off"]))
    less, more = ("I⁺", "|I⁻|") if big["off"] > 0 else ("|I⁻|", "I⁺")
    who = "" if len(got) == 1 and not z["odd"] else "：" + "、".join(f"{_who(g['who'])} {_pm(g['off'], g['err'], fs, unit)}" for g in got[:4])
    say = _pm(big["off"], big["err"], fs, unit)
    return ([f"⚠ 電流零點大約偏 {say}{who}：{less} 量起來小、{more} 量起來大這麼多（最大的 Ic 的 {100 * abs(big['off']) / top:.2g} %；從正常態那一段看的）。按圖上方「扣掉電流零點」"],
            f"電流零點大約偏 {_num(big['off'], fs, unit)}，還沒有扣：{less} 量起來小、{more} 量起來大這麼多")


def told(p, fs, unit, runs):
    """1D 扣掉了：一行字（放最上面：這個設定換了別的 run 還在）；沒有扣 → []。"""
    now = filled(p, fs, runs)
    blind = BLIND.replace("這幾張自己看不出對不對（要兩邊都掃到回到正常態，而且 Ic 要隨磁場變）", "固定磁場的 IV 自己看不出對不對")
    return [f"⚠ {_taken(now, runs, fs, unit)}；{blind}。不要扣：把參數清空"] if now else []


def caveat(d, fs, unit):
    """1D：I⁺ + I⁻ 不是 0 的時候，電流零點偏掉也會這樣（一個磁場的資料分不出來）。d = I⁺ + I⁻（A）。"""
    return (f"電流零點偏掉也會這樣：這個差全部是它的話，零點要偏 {-d / 2 / fs:+.3g} {unit}（樣品真的電流比設定的多這麼多）。固定磁場的 IV 分不出來，"
            "同樣接點的磁場 × 電流 2D「描出隨磁場變的 Ic」會從正常態那一段看，看出來的填進參數「電流零點」就會扣掉").replace("-", "−")


def _set(text, say):
    def go(app):
        app.set_params({KEY: text}, say)
    return go


def _text(every, some):
    """→ 參數的寫法：「15uA; 22/23: 3uA」。"""
    from .ic_edges import fix_value
    same = {}
    for r in sorted(some):
        same.setdefault(some[r], []).append(str(r))
    return "; ".join([fix_value(every)] * bool(every) + [f"{'/'.join(rs)}: {fix_value(v)}" for v, rs in same.items()])


def take(z, p, fs):
    """看得出偏了的扣掉 → 參數「電流零點」要填的字。每一對都一樣 = 一個數字；不一樣就各扣各的。別的 run 自己填的留著。"""
    every, some = read(p, fs)
    if not z["odd"]:
        return _text(z["off"], some)
    return _text(z["off"] if z["sure"] else every, {**some, **{r: w["off"] if w["sure"] else 0.0 for w in z["odd"] if w["sure"] or z["sure"] for r in w["runs"]}})


def drop(p, fs, runs):
    """選到的這幾筆不扣 → 參數要填的字（別的 run 自己填的留著）。"""
    gone = {int(r) for r in runs}
    return _text(0.0, {r: v for r, v in read(p, fs)[1].items() if r not in gone})


def buttons(z, p, fs, unit, runs):
    """圖上方的按鈕：看得出偏了 → 扣掉；已經扣了 → 不扣。"""
    if filled(p, fs, runs):
        return [("不扣電流零點", _set(drop(p, fs, runs), "電流零點沒有扣了（Ctrl+Z 復原）"))]
    got = found(z)
    if not got:
        return []
    v = _num(got[0]["off"], fs, unit)
    how = v if not z["odd"] else f"（{_who(got[0]['who'])} {v}）" if len(got) == 1 else "（每一對扣自己的）"
    return [("扣掉電流零點" + (" " if how is v else "") + how, _set(take(z, p, fs), f"扣掉電流零點{'' if len(got) > 1 else ' ' + v}：I⁺ 加、|I⁻| 減這麼多（Ctrl+Z 復原；參數「電流零點」可以改）"))]
