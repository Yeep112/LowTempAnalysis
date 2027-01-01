"""±I 輪流切換（方波、整流）要灌多少電流：從同一個磁場量的正、負 IV 算（v2.221.0，使用者 2027-01-01「讓我的軟體可以分析這種圖」：
正負 IV 疊在一起、黃色是可以用的範圍、虛線是正中間）。磁場掃描的 2D 在 analysis2d/diode.switch_plan；寫成 notebook 的參數兩邊都用這裡的 code()。

可以用的範圍 = 小的那一邊「跳得最多的地方」～ 大的那一邊「最早開始跳的地方」，每一次都要成立（拿最極端的那一次）。
  · 先跳一小步、再整個跳上去的：小的那一邊要過了整個跳上去的那一跳；但是只看大的那一邊還沒跳之前的（再上面那一跳多半是 bulk、引線，方波碰不到）。
  · 每次會跳多少要重複量才知道：只量一次的照樣給數字，說先重複量。
"""
from __future__ import annotations

import numpy as np

from . import hues as HU
from . import measurement as M

YELLOW, EDGE = HU.BAND, "0.25"
CALM = 8.0                                                                   # 範圍要比每次的跳動寬幾倍（正中間離兩邊各四倍）


def memory(seq, step=0.0):
    """量的順序 [(run 編號, 哪一邊 1／−1, Ic)…] → ({哪一邊: (前一次同方向的平均, 反方向的平均)}, 同樣條件的跳動)；只回傳差得比跳動多四倍以上的（v2.222.0）。
    卡住的磁通會記得前一次掃的方向：使用者同一個磁場量到的 I⁺ 因為前一次掃的不一樣差了一成。前一筆沒有選（編號不連）的不算。"""
    side = {int(r): s for r, s, _v in seq}
    part = {}
    for r, s, v in seq:
        if v and np.isfinite(v) and int(r) - 1 in side:
            part.setdefault((s, side[int(r) - 1] == s), []).append(float(v))
    spread = [float(np.std(v, ddof=1)) for v in part.values() if len(v) > 1]
    sd = max(spread, default=np.nan)
    out = {}
    for s in (1, -1):
        a, b = part.get((s, True)), part.get((s, False))
        if a and b and np.isfinite(sd) and abs(np.mean(a) - np.mean(b)) > 4 * max(sd, step):
            out[s] = (float(np.mean(a)), float(np.mean(b)))
    return out, sd


def _step(x):
    return float(np.median(np.diff(np.unique(x)))) if len(np.unique(x)) > 1 else 0.0


def window(plus, minus, order=0, sd=None):
    """plus、minus = 每一次掃描 [(|I| 由小到大, 翻成正的 y, 剛開始跳的電流)…]；order = y 已經微分過幾次（0 = V）。
    sd = 每次差多少（前一次掃的方向會影響的時候，要分開算：memory()；None = 這裡自己算）。
    → dict(on = 哪一邊會有電阻（1／−1）, lo, hi, I（正中間；疊在一起 → None）, sd = 每次差多少（只有一次 → NaN）, n = 每邊最少幾次, tight = 範圍太窄,
    V = 那時候的電壓（微分過的 → NaN）, hop = 最先跳的那一步多少電壓（看不清楚 → 0）, above = 再上面還有一跳在哪（沒有 → None）)；有一邊沒有跳 → None。"""
    side = {s: [(np.asarray(x, float), np.asarray(y, float), float(a)) for x, y, a in got if a and np.isfinite(a)] for s, got in ((1, plus), (-1, minus))}
    if not side[1] or not side[-1]:
        return None
    first = {s: np.array([a for _x, _y, a in side[s]]) for s in side}
    on = 1 if first[1].mean() < first[-1].mean() else -1
    small, big = side[on], side[-on]
    step = max(_step(x) for x, _y, _a in small + big)
    hi, lo, above = float(first[-on].min()), float(first[on].max()), []
    for x, y, a in small:
        m = np.flatnonzero((x >= a - 2 * step) & (x < hi))
        if len(m) < 2:
            continue
        d = y[m] if order else np.diff(y[m])
        lo = max(lo, float(x[m[int(np.argmax(d))] + (0 if order else 1)]))
    spread = [float(np.std(first[s], ddof=1)) for s in first if len(first[s]) > 1]
    sd, n = max(spread, default=np.nan) if sd is None or not np.isfinite(sd) else sd, min(len(first[1]), len(first[-1]))
    out = dict(on=on, lo=lo, hi=hi, I=None, sd=sd, n=n, tight=True, V=np.nan, hop=0.0, above=None, first=float(first[-on].max()))
    if hi - lo <= step:
        return out
    I = 0.5 * (lo + hi)
    out.update(I=I, tight=hi - lo < CALM * max(sd if np.isfinite(sd) else 0.0, 0.5 * step))
    if order:
        return out
    zero = [float(np.median(y[x < 0.5 * a])) if (x < 0.5 * a).sum() >= 3 else 0.0 for x, y, a in small]
    out["V"] = V = float(np.median([np.interp(I, x, y) - z for (x, y, _a), z in zip(small, zero)]))
    for x, y, _a in small:                                                   # 再上面還有一跳：比方波那時候的電壓再多一半以上
        m = np.flatnonzero(x > hi)
        if len(m) > 2 and V > 0:
            d = np.diff(y[m])
            k = int(np.argmax(d))
            if d[k] > max(0.5 * V, 8 * float(np.median(np.abs(d)))):
                above.append(float(x[m[k + 1]]))
    out["above"] = float(np.median(above)) if len(above) > 0.5 * len(small) else None
    hops = []
    for x, y, a in small + big:
        after, before = y[(x > a) & (x < a + 6 * step)], y[x < a - 3 * step]
        if len(after) and len(before) >= 4:
            h = float(np.median(after) - np.median(before))
            hops.append(h if h > 10 * float(np.std(before)) else 0.0)        # 一半還要比雜訊大五倍，掃的時候才不會誤判
    out["hop"] = min(hops) if len(hops) == len(small) + len(big) else 0.0
    return out


def does(on, V=np.nan, part=False):
    """「I < 0 那一邊會有電阻，約 6.1 mV」。"""
    return f"I {'>' if on > 0 else '<'} 0 那一邊{'只會先跳一步' if part else '會有電阻'}" + (f"，約 {M.si_text(V, 'V', 3)}" if np.isfinite(V) and V > 0 else "")


def words(w, cur, where=""):
    """window() 的結果寫成幾行字；cur = 電流 → 「613 μA」。"""
    head = "方波（±I 輪流切換）" + (f"　{where}" if where else "") + "："
    if w["I"] is None:
        return [head + "兩邊的 Ic 疊在一起，這個磁場切不起來"]
    out = [head + f"|I| = {cur(w['I'])}，{cur(w['lo'])} ~ {cur(w['hi'])} 的正中間。{does(w['on'], w['V'])}，另一邊是 0"]
    if w["n"] < 2:
        out.append("  每一邊只量了一次，不知道每次會跳多少：同一個磁場正、負各重複 3 次以上再定")
    elif w["tight"]:
        out.append(f"⚠ 方波容易切錯：中間只剩 {cur(w['hi'] - w['lo'])}，每次的跳動是 ± {cur(w['sd'])}。換一個正負差得比較多的磁場")
    if w["above"]:
        out.append(f"  {cur(w['above'])} 還有一跳（多半是 bulk 或引線），方波碰不到")
    return out


def code(who, T_K, B, mirror, I, lo, hi, say, hop, first):
    """寫成方波 notebook 最上面「換溫度才改」那幾行（v2.224.0 起，一格版）：貼過去取代同名的就好；手抄容易弄錯正負號、μA。
    磁場是量的時候磁鐵設的值（沒有扣中心；T），mirror = 對照那一邊。I_MAX 是安全的上限，不替使用者填，只寫至少要多大。"""
    ua = lambda x, k=4: f"{float(f'{1e6 * x:.{k}g}'):g}"      # noqa: E731    後面會接 e-6：不能自己又寫成 4.2e+02
    at = {}
    for b, tail in ((B, "建議的"), (mirror, "對照那一筆：有電阻的那一邊要對調")):
        if b is not None and np.isfinite(b):
            at.setdefault("MINUS" if b < 0 else "PLUS", (f"{1e3 * b:.4g}", tail))
    rows = [("T_K", f"{T_K:.4g}" if T_K is not None else "0.0", "溫度 (K)" + ("" if T_K is not None else "：記得填"))]
    rows += [(k, *at.get(k, ("None", "記得填 (mT)" if not at else "要對照就填 (mT)"))) for k in ("PLUS", "MINUS")]
    rows.append(("I_b", ua(I) + "e-6", f"{ua(lo)} ~ {ua(hi)} uA 都可以；{say}"))
    if hop > 0:
        rows.append(("V_TH", ua(hop / 2, 2) + "e-6", f"最先跳的那一步大約 {M.si_text(hop, 'V', 2)} 的一半"))
    out = [f"# 從 {who if who.endswith('）') else who + ' '}算的（LowTempAnalysis）。貼到方波 notebook 的「以下不用改」那一行上面，會蓋掉上面同名的"]
    out += [f"{k:<5} = {v:<10} # {tail}" for k, v, tail in rows]
    return "\n".join(out + [f"# I_MAX 自己決定（樣品能承受的上限）：至少要比 {ua(first)} uA 大一點，才掃得到兩邊"]) + "\n"


def auto(who, T_K, B=None, mirror=None):
    """不寫死電流的（v2.224.0）。沒給磁場（+I、−I 分開掃的 2D 只能參考）：叫 notebook 沿著磁場、每個磁場正負輪流量過再決定；
    給了（差很小的）：寫磁場，電流讓它在當下的磁通狀態自己定。"""
    at = {k: (f"{1e3 * b:.4g}", "差最多的那附近；電流它自己用細的找法定") if b is not None else ('"auto"', "看 DO = 8 掃出來的決定") for k, b in (("PLUS", B), ("MINUS", mirror))}
    rows = [("T_K", f"{T_K:.4g}" if T_K is not None else "0.0", "溫度 (K)" + ("" if T_K is not None else "：記得填")), *((k, *v) for k, v in at.items()),
            ("I_b", "None", "自己找")]
    return "\n".join([f"# 從 {who if who.endswith('）') else who + ' '}看的（LowTempAnalysis）。貼到方波 notebook 的「以下不用改」那一行上面，會蓋掉上面同名的"] + [f"{k:<5} = {v:<10} # {tail}" for k, v, tail in rows]
                     + ["# " + ("先跑 DO = 8：沿著 SCAN 那一段磁場，每個磁場 +I、-I 輪流量。" if B is None else "差很小：N_PLUS、N_MINUS 用 15、HOLD 用 0（停越久，該是 0 的那一邊越容易自己跳）。") + "I_MAX 自己決定（樣品能承受的上限）"]) + "\n"


COPIED = "已複製：貼到方波 notebook 的「以下不用改」那一行上面；或到 🔬 量測 → 1D →「方波…」按「貼上分析頁複製的參數」。I_MAX 沒有填，要自己決定"
