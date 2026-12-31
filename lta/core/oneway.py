"""電流一路從 −I 掃到 +I（或反過來）：有一邊是退回超導的電流，不是切換電流（v2.207.0，建議 3）。

從 0 往外掃，到 Ic 才跳到有電壓（切換，switching）；從最大往 0 掃，電流要更小才回到超導（退回，retrapping）。有遲滯的接面，退回的比較小。
一路掃過去的那一張，I > 0 是切換、I < 0 是退回：I⁺ + I⁻ 每個磁場都有一塊，看起來像零磁場也有的二極體效應。
編的樣品（沒有二極體效應、退回小兩成）：以前 JDE 頁寫 η 12 %、結果卡沒有標；往上、往下各一張一起選，照「同一筆優先」配成切換配退回，寫 −14.4 μA，一個字都沒有提。

  配對       往外掃的配往外掃的、往回掃的配往回掃的，其次才看是不是同一筆（ic_trace.match_pairs）
  只有一張   分不出來：照樣畫，結果卡標 ⚠、寫要再掃哪一張。退回的沒有比較小（沒有遲滯）就一個字都不寫
只用 numpy。"""
from __future__ import annotations

import numpy as np

MIXED = "一邊是切換電流（從 0 往外掃）、一邊是退回超導的電流（從最大往 0 掃）：有遲滯的接面本來就不一樣大，這個差不能當成二極體效應"
AGAIN = "電流反過來再掃一張（+I → −I），兩張一起選：切換配切換、退回配退回，遲滯就分得開"


def back_side(row):
    """一條掃描的電流 → 哪一邊是從最大往 0 掃的：−1（−I → +I 一路掃過去）、+1（+I → −I）；來回掃、從 0 開始、只有一邊 → 0。"""
    r = np.asarray(row, float)
    if r.ndim == 2:
        r = r[len(r) // 2]
    r = r[np.isfinite(r)]
    if r.size < 8 or not min(r) < 0 < max(r) or min(abs(r[0]), abs(r[-1])) < 0.2 * np.max(np.abs(r)):
        return 0
    d = np.diff(r)
    return -1 if (d > 0).mean() > 0.95 else 1 if (d < 0).mean() > 0.95 else 0


def outward(row, side):
    """一條掃描的這一邊是不是從 0 往外掃（切換）；點太少 → True。"""
    r = np.asarray(row, float)
    r = r[len(r) // 2] if r.ndim == 2 else r
    u = side * r[np.isfinite(r) & (side * r >= 0)]
    return bool(u.size < 3 or u[-1] >= u[0])


def smaller(out, back, step=0.0):
    """往外掃的 Ic、往回掃的（每個磁場或溫度一個，A）→ 退回的小多少 (A, 佔幾成)；差不到兩格電流或百分之二、退回的比較大（不是遲滯）→ None。
    比最高的那幾點：磁場造成的二極體效應兩邊最高的一樣大，不會被當成遲滯。"""
    a, b = (np.asarray(v, float) for v in (out, back))
    if min(np.isfinite(a).sum(), np.isfinite(b).sum()) < 1:
        return None
    p, q = (float(np.nanpercentile(v, 90)) for v in (a, b))
    return (p - q, (p - q) / p) if p - q > max(2.0 * step, 0.02 * p) else None


def of_two(a, b, line, step):
    """一對 I⁺、I⁻（dict(out, side)；line(q) = 每個磁場的 Ic）→ None（掃的方向一樣、或沒有遲滯）或 dict(side = 退回的那一邊, by = 小多少 A, frac)。"""
    if bool(a["out"]) == bool(b["out"]):
        return None
    sw, re = (a, b) if a["out"] else (b, a)
    got = smaller(line(sw), line(re), step)
    return dict(side=re["side"], by=got[0], frac=got[1]) if got else None


def word(h, who="", what="I⁺ + I⁻ "):
    """of_two 的結果 → 一行。who：哪一筆；what：哪個數字混了遲滯。"""
    side, way = ("I⁻", "−I 掃到 +I") if h["side"] < 0 else ("I⁺", "+I 掃到 −I")
    return f"⚠ {who + ' 的 ' if who else ''}{side} 是退回超導的電流，不是切換電流（電流一路從 {way}）：小 {100 * h['frac']:.0f} %，{what}裡混了遲滯，不能當成二極體效應。{AGAIN}"


def said(hs, runs, what="I⁺ + I⁻ "):
    """好幾對 → 一行：hs = [of_two 的結果…]、runs = 退回的是哪幾筆。沒有 → []。"""
    if not hs:
        return []
    who = "run " + "、".join(dict.fromkeys(str(r) for r in runs[:6])) + (f" 等 {len(runs)} 筆" if len(runs) > 6 else "")
    return [word(dict(hs[0], frac=float(np.median([h["frac"] for h in hs]))), who, what)]


def alone(h, who=""):
    """只看 Ic 多大的頁：哪一邊不是切換電流 → 一行。"""
    side, way = ("I < 0", "−I 掃到 +I") if h["side"] < 0 else ("I > 0", "+I 掃到 −I")
    return f"⚠ {who + ' 的 ' if who else ''}{side} 那邊是退回超導的電流，不是切換電流（電流一路從 {way}）：比另一邊小 {100 * h['frac']:.0f} %"


def of_rows(I, ip, in_, step=None):
    """一張正負都掃的 2D（I[磁場, 電流]）和找到的 Ic⁺、|Ic⁻| → None 或和 of_two 一樣的 dict。step：一格電流（沒給就從 I 看）。"""
    if step is None:
        r = np.asarray(I, float)
        r = r[len(r) // 2]
        step = float(np.median(np.abs(np.diff(r[np.isfinite(r)])))) if np.isfinite(r).sum() > 2 else 0.0
    side = back_side(I)
    got = smaller(*((ip, in_) if side < 0 else (in_, ip)), step) if side else None
    return dict(side=side, by=got[0], frac=got[1]) if got else None


def of_curves(rows, step=0.0):
    """很多條 IV（1D）：[(電流, Ic⁺, |Ic⁻|)…] → None 或 dict（side 是大多數的那一邊；frac 取中位數）。一條一條比，三分之二以上的小了才算。"""
    got = []
    for x, a, b in rows:
        side = back_side(x)
        if side and np.isfinite(a) and np.isfinite(b):
            sw, re = (a, b) if side < 0 else (b, a)
            got.append((side, sw - re, (sw - re) / sw if sw > 0 else 0.0))
    if not got:
        return None
    by, frac = float(np.median([g[1] for g in got])), float(np.median([g[2] for g in got]))
    good = np.mean([g[1] > max(2.0 * step, 0.02 * g[1] / g[2] if g[2] > 0 else 0.0) for g in got])
    side = -1 if sum(g[0] < 0 for g in got) >= len(got) / 2 else 1
    return dict(side=side, by=by, frac=frac) if good >= 0.66 and by > 2.0 * step and frac > 0.02 else None
