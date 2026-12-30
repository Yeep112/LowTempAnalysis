"""有沒有真的看到這個現象（v2.205.0，使用者 2026-12-30「都不錯都做」：「沒有那個現象就不給數字，免得把雜訊當結果」）。

起因：拿「沒有這個現象」的假資料去試，十個地方照樣給數字——普通金屬的降溫曲線寫 T_c = 49.6 K、閘極沒有作用時 R vs Vg 寫中性點 +21.5 V、
純雜訊的 FFT 寫週期 11.4 nA……和 v2.175.0 的 ivkind（不超導的樣品不給 Ic、Tc）是同一件事，補其他的頁面。

每個函式只回答「有沒有」，不管數字是多少：
  transition   R(T) 是不是超導轉變（突然掉下去），還是金屬慢慢變小
  bump         R(Vg) 有沒有一個真的峰（電荷中性點），不是雜訊挑出來的最大點
  tone         頻譜上最高的峰是不是真的，不是雜訊剛好最高的那一格
Ic(B) 有沒有干涉（掉下去之後有沒有再升起來）在 core/fraun.seen。門檻都用假資料校過：沒有現象時說「有」的不到 1 %（selftest 的反例檢查）。
只用 numpy。"""
from __future__ import annotations

import numpy as np

from .physics import merge_T, point_noise, tc_detail

NONE = "沒有看到"                     # 結果卡上寫的字（和 ivkind 一樣）


# ---------------------------------------------------------------- 降溫曲線
def _log_slope(T, R):
    """d ln R / d ln T（直線擬合）；點不夠 → NaN。"""
    ok = np.isfinite(T) & np.isfinite(R) & (T > 0) & (R > 0)
    if ok.sum() < 3 or np.ptp(np.log(T[ok])) < 0.02:
        return float("nan")
    return float(np.polyfit(np.log(T[ok]), np.log(R[ok]), 1)[0])


def transition(T, R, det):
    """R(T) 是不是超導轉變。det = physics.tc_detail 的結果。→ (有沒有："yes"／"no"／"unsure", 原因, 看起來像什麼)。

    看「掉得多快」：n = d ln R / d ln T。金屬 R ∝ T（高溫）到 T⁵（很低溫、很乾淨），上面和下面一樣快；
    超導轉變裡的 n 比轉變上面的大很多，不管轉變寬不寬。"""
    T, R, _cnt = merge_T(T, R)
    lv, RN = det.get("T") or {}, float(det.get("RN", np.nan))
    if T.size < 5:
        return "unsure", "點太少", ""
    m = max(3, T.size // 40)
    cold, warm = float(np.median(R[:m])), float(np.median(R[-m:]))
    sig = float(det.get("sigma") or 0.0) / np.sqrt(m)
    ratio = cold / warm if warm else np.nan
    looks = "幾乎不隨溫度變" if abs(warm - cold) < max(6 * sig, 0.01 * abs(warm)) else "越冷電阻越大（半導體、絕緣）" if cold > warm else "電阻隨溫度慢慢變小（一般金屬）"
    t9, t5, t1 = lv.get(0.9), lv.get(0.5), lv.get(0.1)
    if t9 is None or t5 is None or not RN > 0:
        low = float(np.min(np.convolve(R, np.ones(m) / m, mode="valid")))
        why = "" if cold >= warm else f"R 最低只降到 R_N 的 {100 * low / RN:.3g} %，不到一半" if RN > 0 and low < 0.97 * RN else ""
        return "no", why or looks, looks
    lo, frac = (t1, 0.1) if t1 is not None else (t5, 0.5)
    if not t9 > lo > 0:                                      # 掉得比一格溫度還快（兩個都落在同一格裡）→ 是；差很多 → 亂跳
        return ("yes", "", "") if lo > 0 and lo - t9 < 2.5 * float(np.median(np.diff(T[max(np.searchsorted(T, t9) - 4, 0):np.searchsorted(T, lo) + 4]))) \
            else ("unsure", "轉變的位置亂跳", "")
    n = np.log(0.9 / frac) / np.log(t9 / lo)
    if n < 1.2:                                              # 比 T^1.2 還慢：金屬
        return "no", f"從 {T[0]:.3g} K 到 {T[-1]:.3g} K 慢慢變小，沒有突然掉下去的地方", looks
    if n >= 10:                                              # 溫度差一成就掉光：不是金屬做得到的
        return "yes", "", ""
    up = T > t9 + 0.5 * (t9 - lo)                            # 轉變上面還有多陡
    above = _log_slope(T[up], R[up])
    if not np.isfinite(above):
        return "unsure", f"最高只量到 {T[-1]:.3g} K，轉變上面沒有量到平的地方，分不出是很寬的轉變還是金屬慢慢變小", ""
    if n < 3 * max(above, 0.3):
        return "no", f"從 {T[0]:.3g} K 到 {T[-1]:.3g} K 慢慢變小，沒有突然掉下去的地方", looks
    return "yes", "", ""


def find_transition(T, R, RN=None):
    """→ (tc_detail 的結果, "yes"／"no"／"unsure", 原因, 看起來像什麼, 只看幾 K 以下（None = 全部）)。
    量到很高溫的：金屬的電阻一路變大，比轉變那一步大很多（NbSe₂ 那種 T_c = 7 K、從 300 K 開始降溫），整條一起看時 R_N 會取到 300 K 的電阻，
    T_c 寫成 140 K（v2.205.0 以前）。所以整條看不出轉變時，從低溫往上一段一段放寬再找一次，連續兩段找到同一個才算。"""
    T, R = np.asarray(T, float), np.asarray(R, float)
    det = tc_detail(T, R, RN)
    kind, why, looks = transition(T, R, det)
    if RN is not None:
        return det, kind, why, looks, None
    Tm, Rm, _n = merge_T(T, R)
    if kind == "yes":
        t9, t5 = det["T"].get(0.9), det["T"].get(0.5)
        if t9 and t5 and Tm[-1] > 2.2 * t9 and float(np.median(Rm[-3:])) > 1.3 * det["RN"]:      # 上面的金屬電阻一路變大：只看轉變附近再算一次，R_N 才不會取得太上面
            for wide in (1.35, 1.6, 2.0):
                m = T <= wide * t9
                if (Tm <= wide * t9).sum() < 10:
                    continue
                d = tc_detail(T[m], R[m])
                if abs((d["T"].get(0.5) or 0) / t5 - 1) < 0.1 and transition(T[m], R[m], d)[0] == "yes":
                    return d, "yes", "", "", float(wide * t9)
        return det, kind, why, looks, None
    if Tm.size < 12 or not Tm[0] > 0:
        return det, kind, why, looks, None
    last = None
    for top in np.geomspace(max(1.4 * Tm[0], Tm[7]), Tm[-1] / 1.1, 32) if Tm[-1] > 1.6 * max(1.4 * Tm[0], Tm[7]) else ():
        m = T <= top
        d = tc_detail(T[m], R[m])
        t5 = d["T"].get(0.5)
        ok = t5 is not None and d["RN"] > 12 * d["sigma"] > 0 and top > 1.15 * t5 and transition(T[m], R[m], d)[0] == "yes"
        if ok and last is not None and abs(t5 / last - 1) < 0.03:
            return d, "yes", "", "", float(top)
        last = t5 if ok else None
    return det, kind, why, looks, None


# ---------------------------------------------------------------- 閘極：有沒有一個峰
def bump(x, y, least=0.02):
    """y(x) 有沒有一個真的峰（兩邊都明顯掉下去）→ (有沒有, 原因)。least：峰至少要比兩邊高出這個比例。
    純雜訊挑最大的那一點，兩邊也會「掉下去」雜訊的 5～8 倍：要超過 9 倍才算。寬的峰用寬一點的平滑看（三種寬度，有一種看得到就算）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if y.size < 5:
        return False, "點太少"
    y = y[np.argsort(x, kind="stable")]
    sig, high = point_noise(y), 0.0
    if y.size < 9 or not np.isfinite(sig):
        return True, ""                                      # 點太少，說不準：照以前的
    for w in sorted({max(3, y.size // 40) | 1, max(3, y.size // 12) | 1, max(3, y.size // 5) | 1}):
        s = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(y, w // 2, mode="edge"), w), axis=1)
        k = int(np.argmax(s))
        h = float(min(s[k] - s[:k + 1].min(), s[k] - s[k:].min()))
        high = max(high, h / max(abs(float(np.median(s))), 1e-300))
        if h > 9 * 1.25 * sig / np.sqrt(w) and h > least * abs(float(np.median(s))):
            return True, ""
    span = float(np.ptp(np.median(np.lib.stride_tricks.sliding_window_view(np.pad(y, 2, mode="edge"), 5), axis=1))) / max(abs(float(np.median(y))), 1e-300)
    if span < 0.05:
        return False, f"整段只變了 {100 * span:.2g} %：閘極幾乎沒有作用"
    return False, f"最高的地方只比兩邊高 {100 * high:.2g} %，和雜訊分不開" if high < 0.05 else "沒有看到一個峰（最高的在掃描範圍的邊上，或和雜訊分不開）"


# ---------------------------------------------------------------- 頻譜：最高的峰是不是真的
def tone(amp, k, first, periods, lines=1):
    """頻譜上第 k 格的峰 → (有沒有："yes"／"no"／"few", 原因)。first：從第幾格開始找的；periods：這段有幾個週期；lines：幾條頻譜平均的。
    白雜訊每一格的功率是指數分布，幾百格裡最高的常常是中位數的 9～12 倍（振幅 3 倍多）：超過 20 倍才算。"""
    amp = np.asarray(amp, float)
    tail = amp[first:]
    tail = tail[np.isfinite(tail)]
    if k is None or tail.size < 8:
        return "no", "點太少"
    mid = float(np.median(tail))
    ratio = float(amp[k]) / mid if mid > 0 else np.inf
    # 振幅的門檻：單獨一條 √20 ≈ 4.5 倍；好幾條平均時雜訊變平，門檻跟著低（最低 2 倍）
    need = max(2.0, 1.0 + 3.5 / np.sqrt(max(min(int(lines), 12), 1)))
    if ratio < need:
        return "no", f"最高的峰只有其他地方的 {ratio:.2g} 倍，雜訊隨機也會這麼高"
    if periods < 2:
        return "no", f"最高的峰在這一段只有 {periods:.2g} 個週期，分不出是振盪還是慢慢的起伏"
    if periods < 2.5:
        return "few", f"這一段只有 {periods:.2g} 個週期：可能只是慢慢的起伏，不是振盪"
    return "yes", ""
