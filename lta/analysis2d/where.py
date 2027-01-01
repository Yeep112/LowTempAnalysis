"""掃場 2D → 方波、IV 去哪個磁場、多少電流量（v2.224.0，使用者 2027-01-01「前置動作是不是要先判斷當下溫度的掃場2D圖」「要在量測軟體那邊增加一個判斷功能」）。

同一個溫度的正、負電流兩張：描線、找中心、正負差多少都用「二極體效應 JDE」那一頁的（diode.measure、verdict），這裡只多做一件事：
挑出中心兩邊差得最多、而且反過來的兩個磁場（core/jdeplan.pick；方波 notebook 的 DO = 0 用同一套做法），寫成看得懂的幾行，每一個數字都寫它的物理意義。
看不出來就說看不出來、缺什麼，不給數字。
+I、−I 分開掃的兩張 2D 只能參考（同一個狀態下不一定真的有那個差）：給範圍，不給 notebook 直接用的磁場；每個磁場正、負輪流量的（notebook 的 DO = 8，`jdeplan.is_scan`）才拿來決定。
"""
from __future__ import annotations

from collections import namedtuple

import numpy as np

from ..core import jdeplan as JP, onescan as OS, wave as WV
from ..core.common import fmt_T
from ..core.runfilter import run_span
from . import _average as AV
from . import _small as SM
from . import diode as D
from . import ic_trace as T
from ._common import load_view

MEANS = {
    "field": "意思：同樣大的電流，一個方向把超導打斷、另一個方向還是 0 電阻，磁場換到中心另一邊就對調 = 超導二極體效應的樣子（跟著磁場的那一種）。2D 每個磁場只掃一次，要用方波、IV 確認",
    "both": "意思：大部分跟著磁場對調，另外有一部分不對調。不對調的那一部分才可能是零磁場的二極體效應，也可能是卡住的磁通；方波照樣可以量，兩邊的電流範圍會不一樣寬",
    "loose": "意思：這兩個磁場都有單向導通、方向相反；但是正、負兩張翻過來疊不起來，只能說不對稱跟著磁場和磁通變，還不能說是時間反轉那一種對稱的二極體。要確認：每個磁場正、負輪流量一次",
    "slow": "意思：正、負兩張一張是往外掃、一張是往回掃，切換和退回本來就不一樣大，分不出是不是二極體。兩張都從 0 往外掃再判斷",
}
PAIR = ("⚠ +I、−I 是分開掃的兩張：每掃一次磁場，磁通卡的位置會變，看到的差可能是磁通狀態不同，不是正、負電流不同。只能參考；"
        f"每個磁場正、負輪流量（notebook 的 DO = {JP.STEPS['scan']}）才分得出來")
WHY = {
    "none": "✗ 正、負的 Ic 差不多大，和跳動分不開：這個溫度方波切不起來，先不用量。溫度越高 Ic 和正負差都會變小，換冷一點的溫度；或 2D 的電流一格掃細一點",
    "same": "✗ 正、負的 Ic 有差，可是磁場換到中心另一邊沒有對調：不像跟著磁場的二極體（磁場反過來，正、負應該對調）。先檢查電流零點、接線、兩張之間有沒有重新降溫，再重掃",
    "range": "✗ 中心偏太多，這張 2D 裡沒有「一個正的磁場、一個負的磁場」可以對照：掃寬一點，或先把磁鐵的殘留磁場消掉",
}


def _above(pair, over, near):
    """更上面還有沒有一跳（bulk、引線）→ 電流；看不到 → None。near = 看哪幾個磁場附近。"""
    got = []
    for q in pair:
        g, V, B = np.asarray(q["g"], float), np.asarray(q["V"], float), np.asarray(q["B"], float)
        m = np.flatnonzero(g > 1.08 * over)
        if q.get("lock") or len(m) < 6:
            continue
        for k in {int(np.argmin(np.abs(B - b))) for b in near}:
            d = np.diff(V[k][m])
            i = int(np.nanargmax(d)) if np.isfinite(d).any() else 0
            got.append(float(g[m[i + 1]]) if np.isfinite(d[i]) and d[i] > max(8 * np.nanmedian(np.abs(d)), 0.1 * np.nanmax(V[k])) else np.nan)
    return float(np.nanmedian(got)) if len(got) and np.isfinite(got).mean() > 0.5 else None


def _soft(pair, top):
    """這個溫度的電壓是一下子跳還是慢慢變（靠近 T_c）：只看到 top（更上面的另一跳不算）→ (轉變寬多少 A, 兩張各自的 (磁場, Ic))；一下子跳的 → (0, None)。
    慢慢變的，「剛離開零電壓」會把慢慢長出來的那一點電壓當成 Ic：改用電阻升到一半的地方，正、負用同一個電壓標準。"""
    got, rows, B = [], [], []
    for q in pair:
        g, V = np.asarray(q["g"], float), np.asarray(q["V"], float)
        m = (g <= top) & (g > 0)
        if q.get("lock") or m.sum() < 20:
            continue
        x, wide, kept, at = g[m], [], [], []
        for k in range(len(V)):
            v = V[k][m]
            if not np.isfinite(v).all():
                continue
            low = x < 0.15 * x[-1]
            low = low if low.sum() >= 5 else np.arange(len(x)) < 5
            v = v - np.median(v[low][:3])
            v = v - float(np.median(v[low][1:] / x[low][1:])) * x
            wide.append(JP.onset(x, v, 1.5 * float(np.median(np.abs(np.diff(v[low]))))))
            kept.append(v)
            at.append(float(q["B"][k]))
        if wide:
            got.append(np.median(np.array(wide), axis=0))
            rows.append((x, kept))
            B.append(np.array(at))
    wide = max((float(w[1]) for w in got), default=0.0)
    if not wide or len(got) < 2:
        return 0.0, None
    th = max(float(w[0]) for w in got)
    first = lambda x, v: next((float(x[k]) for k in range(len(v) - 1) if v[k] > th < v[k + 1]), np.nan)      # noqa: E731
    return wide, [(b, np.array([first(x, v) for v in kept])) for b, (x, kept) in zip(B, rows)]


Who = namedtuple("Who", "run_id T")                                          # 寫在說明、複製的參數裡的「哪一筆」


def mT(b):
    """T → 「+0.70」「−1.30」「0.00」（不寫 −0.00）。"""
    x = round(1e3 * b, 2)
    return f"{x:+.2f}".replace("-", "−") if x else "0.00"


def read_scan(it):
    """正、負輪流量的 Ic(B)（`jdeplan.is_scan`）→ (B, Ic⁺, |Ic⁻|)，磁場由小到大；同一個磁場量好幾次的平均。"""
    a, b = (it.ds.curve(n) for n in JP.IC)
    B = np.unique(np.r_[a.x.values, b.x.values])

    def mean(c):
        k, y = np.searchsorted(B, c.x.values), np.abs(c.y.values)
        ok = np.isfinite(y)
        n = np.bincount(k[ok], minlength=len(B))
        return np.where(n > 0, np.bincount(k[ok], y[ok], minlength=len(B)) / np.maximum(n, 1), np.nan)
    return B, mean(a), mean(b)


def near(q, b):
    """磁場 b 附近，正、負差多少（旁邊的一起平均，越近算越多）。"""
    w = np.maximum(3 - np.abs(q["B"] - b) / np.median(np.diff(q["B"])), 0) * np.isfinite(q["P"] - q["N"])
    return float(np.nansum(w * (q["P"] - q["N"])) / w.sum())


def _faint(out, at, it, cur, mag):
    """差很小、旁邊幾個磁場一起平均才看得到的：給磁場，不給固定的電流（每洗一次磁通 I_c 就整個移一點，要在當下的狀態定）。"""
    if out["c"] is not None or out["fits"]:
        out.update(c=None, fits=False)
        out["lines"].pop()
    mean = float(np.nanmedian(np.r_[out["P"], out["N"]]))
    d = {s: near(out, b) for s, b in at.items()}
    out.update(kind="faint", weak=True, at={})
    out["lines"].append(f"⚠ 差很小：單獨一個磁場分不出來，旁邊幾個磁場一起平均才看得到（約 I_c 的 {100 * min(abs(x) for x in d.values()) / mean:.1f} %）")
    for s, b in at.items():
        p, n = (float(np.interp(b, out["B"][np.isfinite(y)], y[np.isfinite(y)])) for y in (out["P"], out["N"]))
        mid, half = 0.5 * (p + n), 0.5 * abs(d[s])
        out["at"][s] = dict(B=b, on=-1 if d[s] > 0 else 1, lo=mid - half, hi=mid + half, I=mid)
        out["lines"].append(f"{mag(b)} 附近：{'I_c⁺' if d[s] > 0 else '|I_c⁻|'} 比較大，平均差 {cur(abs(d[s]))} → 只有 {'−I' if d[s] > 0 else '+I'} 會有電阻的電流範圍就這麼寬（大約在 {cur(mid)}）")
    out["lines"].append("　意思：磁場換邊，大的那一邊也換 = 超導二極體效應的樣子，可是很弱（溫度越高，I_c 和正負差都越小）。方波可以量，會有幾段切錯；同一個磁場重複掃很多次才能確認不是碰巧")
    out["code"] = WV.auto(f"run {it.run_id}", it.T, out["at"]["+"]["B"], out["at"]["-"]["B"])
    return out


def judge_scan(it):
    """正、負輪流量的那一筆 → 和 judge 一樣的 dict，多 B、P、N（Ic⁺、|Ic⁻|）、least（差多少才分得出來）。"""
    B, P, N = read_scan(it)
    return _decide(B, P, N, None, it.T, [it.run_id], f"run {it.run_id}（每個磁場 +I、−I 輪流量，同一個狀態）")


def steady(rows):
    """同一個磁場量好幾次的（rows：一列一次）→ 每個磁場一個數字：五次以上去掉最大、最小的再平均（電流一格很粗的時候，中位數會卡在格子上），少的取中位數。"""
    some = np.isfinite(rows).sum(axis=0)
    y = np.sort(rows, axis=0)                                                # NaN 排在最後
    with np.errstate(all="ignore"):
        cut = np.arange(len(rows))[:, None]
        mean = np.nansum(np.where((cut > 0) & (cut < some - 1), y, 0.0), axis=0) / np.maximum(some - 2, 1)
        return np.where(some >= 5, mean, np.nanmedian(rows, axis=0))


def whole_side(B, D_, c):
    """差很小、單獨看都分不出來的：中心兩邊整段各自平均 → ((負的磁場平均差, ±), (正的, ±))；點太少 → None。± = 平均的誤差（照每一點自己跳多少算）。"""
    got = []
    for on in (B < c, B > c):
        y = D_[on & np.isfinite(D_)]
        if len(y) < 8:
            return None
        got.append((float(np.mean(y)), float(np.std(y, ddof=1) / np.sqrt(len(y)))))
    return got


def judge_turns(items, lines):
    """每個磁場 +I、−I 輪流各掃好幾條、存成好幾張 2D 的（core/onescan）：每一張各自描 Ic，同一個磁場取中位數，再用和 judge_scan 一樣的做法判斷。lines = 每一張的描線（_parts 的結果）。"""
    parts, by, _fs = lines
    up, down = ([q for q in parts if q["side"] == s] for s in (1, -1))
    B = np.unique(np.round(np.concatenate([q["B"] for q in parts]), 9))

    def mid(many):
        rows = []
        for q in many:
            y = np.fmin(D.side_line(q, by), D.other_line(q, by)) + D.reading(q, by)[0]      # 先跳的那一個；標的是跳之前的一點，校正到中間
            k = np.abs(B[:, None] - np.asarray(q["B"])[None, :])
            j = k.argmin(axis=1)
            rows.append(np.where(k[np.arange(len(B)), j] < 1e-3 * (np.ptp(B) or 1.0), y[j], np.nan))
        rows = np.array(rows)
        ok = np.isfinite(rows).sum(axis=0)
        return np.where(2 * ok > len(many), steady(np.where(ok > 0, rows, 0.0)), np.nan)
    runs = sorted({q["run"] for q in parts})
    step = float(np.median([np.median(np.diff(q["g"])) for q in parts])) / np.sqrt(max(min(len(up), len(down)), 1))
    each = f"各掃 {len(up)} 條" if len(up) == len(down) else f"各掃 {len(up)}、{len(down)} 條"
    out = _decide(B, mid(up), mid(down), step, items[0].T, runs, f"{run_span(runs)}（同一次掃：每個磁場 +I、−I 輪流{each}，同一個狀態；每個磁場的 Ic {'去掉最大、最小的再平均' if min(len(up), len(down)) >= 5 else '取中位數'}）")
    return out


def _broad(B, D_, c, cur):
    """單獨一個磁場分不出來，可是整段平均分得出來的（很弱的二極體效應）→ 一句話；也分不出來 → 寫最多可能有多大。"""
    got = whole_side(B, D_, c)
    if got is None:
        return ""
    (a, ea), (b, eb) = got
    sign = lambda x, e: f"{'+' if x > 0 else '−'}{cur(abs(x))} ± {cur(e)}"      # noqa: E731
    if a * b < 0 and abs(a) > 3 * ea and abs(b) > 3 * eb:
        return (f"。整段一起平均倒是看得到：負的磁場平均差 {sign(a, ea)}、正的 {sign(b, eb)}，磁場換邊就反過來 = 很弱的二極體效應的樣子；比每次的跳動小，方波切不起來，要確認就同一個磁場重複掃很多次 IV")
    return f"。整段平均也分不出來（負的磁場 {sign(a, ea)}、正的 {sign(b, eb)}）"


def _decide(B, P, N, step, T_, runs, who):
    """同一個狀態量的 Ic⁺(B)、|Ic⁻|(B) → 去哪兩個磁場。step = 電流一格（None = 照 notebook 的 scout：Ic 的 1/65）。"""
    it = Who(runs[0] if len(runs) == 1 else f"{runs[0]}–{runs[-1]}", T_)
    out = dict(T=T_, runs=list(runs), c=None, kind=None, at=None, above=None, code="", pair=False, B=B, P=P, N=N, least=np.nan, fits=False,
               lines=[f"{fmt_T(T_) + '：' if T_ is not None else ''}{who}"])
    ok = np.isfinite(P + N)
    if ok.sum() < 5:
        out["why"] = "short"
        out["lines"].append("✗ 正、負都有看到 Ic 的磁場不到 5 個：電流掃大一點（I_MAX，樣品能承受的話），或 SCAN 換一段、多幾個磁場")
        return out
    D_, step = P - N, step or float(np.nanmedian(np.r_[P, N])) / 65
    noise = 1.2 * float(np.nanmedian(np.abs(D_[1:-1] - 0.5 * (D_[:-2] + D_[2:])))) if ok.sum() > 6 else 0.0      # 和旁邊兩個磁場的平均差多少：慢慢變的不算
    least = out["least"] = max(3 * noise, 1.5 * step)
    c, fits, rest, usual = JP.mirror(B, P, N, step)
    cur, mag = (lambda x: f"{1e6 * x:.4g} μA"), (lambda b: mT(b) + " mT")      # noqa: E731
    out.update(fits=fits, c=c if fits else None)
    if fits:
        out["lines"].append(f"磁場中心 {mag(c)}：I⁺ 和翻過來的 |I⁻| 疊得最好的地方 = 磁鐵、樣品的殘留磁場。正、負磁場要對它取，不是對 0")
    elif usual < 1.5 * least:
        out["lines"].append("磁場中心看不出來：Ic 不太隨磁場變")
    else:
        out["lines"].append(f"⚠ 磁場中心看不出來：I⁺ 和翻過來的 |I⁻| 疊不起來（最好也還差 {cur(rest)}）。意思：磁場往上走和往下走，卡住的磁通不一樣；改成正、負磁場各自挑差得夠多、方向相反的")
    at = JP.pick(B, P, N, c, least) if fits else JP.apart(B, P, N, least)
    if at == "none":                                                         # 單獨一個磁場分不出來：旁邊的一起平均再看一次
        at = JP.weak(B, P, N, max(noise, 0.4 * step))
        if isinstance(at, dict):
            return _faint(out, at, it, cur, mag)
    if isinstance(at, str):
        out["why"] = at
        most = float(np.nanmax(np.abs(D_)))
        out["lines"].append(f"✗ 同一個狀態下，正、負的 Ic 差不多大（單獨一點差最多 {cur(most)}，要連著幾個磁場都差 {cur(least)} 以上才分得出來）：這一段磁場沒有看到二極體效應，這個溫度先不用量方波。換冷一點的溫度，或 SCAN 換一段"
                            + _broad(B, D_, c if fits else 0.0, cur)
                            if at == "none" else WHY[at].replace("這張 2D 裡", "掃的這一段").replace("、兩張之間有沒有重新降溫", ""))
        return out
    out["kind"], out["at"] = "field" if fits else "loose", {}
    for s, b in at.items():
        p, n = (float(np.interp(b, B[np.isfinite(y)], y[np.isfinite(y)])) for y in (P, N))
        lo, hi = sorted((p, n))
        e = min(max(noise, 0.5 * step), 0.2 * (hi - lo))                     # 離兩邊留一點
        q = out["at"][s] = dict(B=float(b), on=1 if p < n else -1, lo=lo + e, hi=hi - e, I=0.5 * (lo + hi))
        out["lines"].append(f"{mag(b)}：{cur(q['lo'])} ~ {cur(q['hi'])} 只有 {'+I' if q['on'] > 0 else '−I'} 會有電阻，方波先用 {cur(q['I'])}")
    out["lines"].append("　" + (MEANS["field"].replace("2D 每個磁場只掃一次", "每個磁場正、負各掃一次") if fits else
                               "意思：這兩個磁場都有單向導通、方向相反；但是正、負翻過來疊不起來，只能說不對稱跟著磁場和磁通變。要確認：SCAN 反過來從 + 掃到 − 再量一次，和這次翻過來比（磁場的經過也要反過來才算對稱）"))
    u, w = out["at"]["+"], out["at"]["-"]
    lo, hi = max(u["lo"], w["lo"]), min(u["hi"], w["hi"])
    lo, hi = (lo, hi) if hi > lo else (u["lo"], u["hi"])                      # 兩邊沒有共同的電流：用正的磁場那一段
    out["code"] = WV.code(f"run {it.run_id}", it.T, u["B"], w["B"], 0.5 * (lo + hi), lo, hi, WV.does(u["on"]) + "（正的磁場）", 0.0, hi)
    return out


def judge(items):
    """同一個溫度的掃場 2D（正、負各一張，或一張正負都有），或正、負輪流量的那一筆 → dict(T, runs, pair（分開掃的兩張）, c, kind, at = {"+"／"-": {B, on, lo, hi, I}} 或 None, above, lines, code)。電流 A、磁場 = 資料的單位。"""
    from ..core.registry import defaults_for, load_analyses, sharp
    one = next((it for it in reversed(items) if JP.is_scan(it.info)), None)
    if one is not None:
        return judge_scan(one)
    a = next(x for lst in load_analyses().values() for x in lst if x.name == D.NAME)
    p = defaults_for(a, items)
    v0 = load_view(items[0])
    fs, ss = v0.f_scale or 1.0, v0.s_scale or 1.0
    unit, bu = (s.partition(" (")[2].rstrip(")") for s in (v0.f_label, v0.s_label))
    pp = T.own_lines(items, dict(p, tr_by=T.BY[0], tr_fill=False), fs)
    parts = [dict(q, it=it, run=it.run_id, m=m) for it in items for m in [sharp(it).map2d()] for q in T.item_parts(m, pp, fs, it.run_id)]
    by = D.BY[1] if any(q["lock"] for q in parts) else D.BY[0]
    if OS.one_scan([it.info for it in items]) and bu.endswith("T") and {q["side"] for q in parts} == {1, -1}:      # 每個磁場正、負輪流量、存成好幾張的：同一個狀態（v2.224.0）
        return judge_turns(items, (parts, by, fs))
    pairs = T.match_pairs([q for q in parts if q["side"] > 0], [q for q in parts if q["side"] < 0])
    temp = next((fmt_T(it.T) for it in items if it.T is not None), "")
    out = dict(T=next((it.T for it in items if it.T is not None), None), runs=[it.run_id for it in items], c=None, kind=None, at=None, above=None, code="", lines=[], pair=False)
    if not pairs:
        out["lines"] = ["✗ 要同一個溫度的正、負電流各一張（0 → +I、0 → −I，同一段磁場）才能判斷"]
        return out
    pair = pairs[0]
    g = D.measure(*pair, by)
    cur, mag = (lambda x: f"{x / fs:.4g} {unit}"), (lambda b: f"{b / ss:+.2f}".replace("-", "−") + f" {bu}")      # noqa: E731
    who = f"run {AV.who(pair[0])}（正、負電流都有）" if pair[0]["run"] == pair[1]["run"] else "、".join(f"run {AV.who(q)}（{'+I' if q['side'] > 0 else '−I'}）" for q in pair)
    out["lines"].append(f"{temp + '：' if temp else ''}{who}")
    out["pair"] = pair[0]["run"] != pair[1]["run"]
    if out["pair"]:
        out["lines"].append(PAIR)
    (p1, p2), (n1, n2) = D.ends(g, pair, by)
    p2, n2 = (one if SM.has(q) and not SM.shown(q) else two for q, one, two in ((pair[0], p1, p2), (pair[1], n1, n2)))      # 第二個停在固定電流的是 bulk、引線：不是接面整個跳上去
    if min(np.isfinite(p1).sum(), np.isfinite(n1).sum()) < 8:
        short = any(T.not_reached(q) for q in pair)
        out["why"] = "short" if short else "still"
        out["lines"].append("✗ 電流沒有掃到 Ic（或只有幾個磁場掃到）：電流掃大一點，這個溫度重掃一次 2D" if short else
                            "✗ 描不到會隨磁場變的 Ic：這段磁場裡 Ic 幾乎不變（不受磁場影響的多半是 bulk、引線，不是接面），看不出正、負的差。磁場掃寬一點，或換冷一點的溫度；電流根本沒掃到 Ic 也會這樣，先看一下 2D")
        return out
    least = 3.0 * max(g["floor"], g["half"])
    wide, lines = _soft(pair, 1.6 * float(np.nanmax(np.r_[p1, n1])))
    if wide:                                                                 # 靠近 T_c：Ic 換成電阻升到一半的地方
        out["soft"] = wide
        on = [np.interp(g["B"], b[np.isfinite(y)], y[np.isfinite(y)], left=np.nan, right=np.nan) if np.isfinite(y).sum() >= 8 else np.full(len(g["B"]), np.nan) for b, y in lines]
        p1, n1 = p2, n2 = on
        out["lines"].append(f"⚠ 這個溫度的電壓是慢慢長出來的，沒有一下子跳（靠近 T_c，熱擾動把跳抹平了），轉變寬約 {cur(wide)}：Ic 本來就沒有一個確定的值，這裡用電阻升到一半的地方；方波的另一邊也不會完全是 0")
    _c, fits, rest, usual = JP.mirror(g["B"], p1, n1, g["step"])             # 翻過來真的疊得起來嗎：疊不起來的「最合的中心」是碰巧（v2.224.0）
    fits = fits and bool(np.isfinite(g["c"]) or wide)
    c, out["fits"] = float(_c if wide else g["c"]) if fits else 0.0, fits
    out["c"] = c if fits else None
    if fits:
        out["lines"].append(f"磁場中心 {mag(c)}：I⁺ 和翻過來的 |I⁻| 疊得最好的地方 = 磁鐵、樣品的殘留磁場。正、負磁場要對它取，不是對 0")
    elif not usual >= 1.5 * least:
        out["lines"].append("磁場中心看不出來：Ic 不太隨磁場變")
    else:
        out["lines"].append(f"⚠ 磁場中心看不出來：I⁺ 和翻過來的 |I⁻| 疊不起來（最好也還差 {cur(rest)}）。意思：掃的途中磁通進進出出、卡在樣品裡，兩張不是同一種狀態；改成正、負磁場各自挑差得夠多、方向相反的")
    kind = out["kind"] = D.verdict(g)
    if kind == "slow":
        out["lines"].append("✗ " + MEANS["slow"])
        return out
    at, small = None, False
    for lp, ln in ((p2, n2), (p1, n1)):                                      # 先挑「一邊 0、一邊整個跳上去」的；沒有才退而求其次：只先跳一小步的
        room = np.where(n1 - lp > 0, lp - n1, np.where(p1 - ln > 0, p1 - ln, 0.0))
        room = np.where(np.isfinite(p1 + n1 + lp + ln), room, np.nan)        # 正 = −I 有電阻，負 = +I 有電阻
        got = JP.pick(g["B"], room, 0.0 * room, c, least) if fits else JP.apart(g["B"], room, 0.0 * room, least)
        if isinstance(got, dict):
            at, small = got, lp is p1 and not np.allclose(p1, p2, equal_nan=True)
            out["at"] = {}
            for s, b in at.items():
                one = lambda y: float(np.interp(b, g["B"][np.isfinite(y)], y[np.isfinite(y)]))      # noqa: E731,B023
                on = -1 if one(room) > 0 else 1
                lo, hi = (one(lp), one(n1)) if on > 0 else (one(ln), one(p1))
                e = min(max(float(np.nanmedian(g["we"])) / np.sqrt(2), 0.5 * g["step"]), 0.2 * (hi - lo))      # 離兩邊留一點
                out["at"][s] = dict(B=b, on=on, lo=float(lo + e), hi=float(hi - e), I=float(0.5 * (lo + hi)))
            break
        out["why"] = out.get("why") or got
    if out["at"] is None:
        out["lines"].append(WHY[out["why"]])
        over = float(np.nanmax(np.r_[p1, n1]))
        out["above"] = _above(pair, over, [float(np.median(g["B"]))])
        return out
    gap = float(np.median([q["hi"] - q["lo"] for q in out["at"].values()]))
    if gap < 0.5 * wide:
        out.update(at=None, why="soft")
        out["lines"].append(f"✗ 正、負只差 {cur(gap)}，比轉變的寬度小：這個溫度分不出來，先不用量方波，換冷一點的溫度")
        return out
    for s in "+-":
        q = out["at"][s]
        out["lines"].append(f"{mag(q['B'])}：{cur(q['lo'])} ~ {cur(q['hi'])} 只有 {'+I' if q['on'] > 0 else '−I'} 會有電阻{'（只先跳一小步，不是整個跳上去）' if small else ''}，方波先用 {cur(q['I'])}")
    out["lines"].append("　" + MEANS["loose" if not fits else "both" if kind in ("both", "mix") else "field"])
    out["above"] = _above(pair, float(np.nanmax(np.r_[p2[np.isfinite(p2)], n2[np.isfinite(n2)]])), [q["B"] for q in out["at"].values()])
    if out["above"]:
        out["lines"].append(f"{cur(out['above'])} 還有一跳（多半是 bulk、引線）：洗磁通（I_WASH）要掃過它，卡住的磁通才會出來；要不要掃那麼大看樣品能不能承受")
    if bu.endswith("T") and unit.endswith("A"):
        u, w = out["at"]["+"], out["at"]["-"]
        lo, hi = max(u["lo"], w["lo"]), min(u["hi"], w["hi"])
        lo, hi = (lo, hi) if hi > lo else (u["lo"], u["hi"])                  # 兩邊沒有共同的電流：用正的磁場那一段（notebook 每一邊自己再試一次）
        if out["pair"]:                                                       # 只能參考：不直接給磁場，讓 notebook 沿著這一段正、負輪流量過再決定
            out["code"] = WV.auto(who, out["T"])
            return out
        out["code"] = WV.code(who, out["T"], u["B"], w["B"], 0.5 * (lo + hi), lo, hi, WV.does(u["on"]) + "（正的磁場）", 0.0, hi)
    return out
