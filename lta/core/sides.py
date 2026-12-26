"""掃描有正有負時，哪一邊有東西看（v2.161.0）。

使用者 2026-12-26：「會只取正電流主要原因是負電流沒有變化，要能判斷實驗的目的」。
實驗在看的是「掃描軸的結構隨慢軸（磁場、閘極）怎麼變」：某一邊每一條掃描都長一樣，那一邊就沒有這次實驗要看的東西。
做法（只看原始資料的 dZ/dF，不受 log、平滑、微分影響）：每個電流取沿慢軸的中位數當「不變的樣子」，
離它超過雜訊 5σ、也超過正常態微分 10 % 的格子算有變；一個電流有 10 % 以上的列在變 = 這個電流會變。比兩邊會變的電流各有多寬。
分不清楚就兩邊都畫：只有一邊明顯在變、另一邊幾乎完全沒有，才只畫一邊。
"""
from __future__ import annotations

import numpy as np

AUTO, BOTH, POS, NEG = "自動（只畫有變化的那邊）", "兩邊都畫", "只畫正的（> 0）", "只畫負的（< 0）"
CHOICES = [AUTO, BOTH, POS, NEG]
RENAMED = {"True": POS, "False": AUTO, "1": POS, "0": AUTO, "true": POS, "false": AUTO}      # 以前是打勾的
MAX_ROWS, MAX_COLS = 240, 160                     # 判斷用不到每一格：大的色圖先抽稀，不會拖慢


def _changing(D, scale, sigma):
    """這一邊有幾個電流會隨慢軸變。"""
    dev = np.abs(D - np.nanmedian(D, axis=0))
    with np.errstate(invalid="ignore"):
        hit = dev > max(5 * sigma, 0.1 * scale)
    return int((hit.mean(axis=0) >= 0.1).sum())


def judge(F, Z, is_deriv=False):
    """F、Z = (慢軸, 快軸)；is_deriv：Z 本來就是 dZ/dF（lock-in）。→ dict(show="pos"／"neg"／"both", pos=正的有幾成在變, neg=…) 或 None（沒有兩邊、點太少）。"""
    F, Z = np.asarray(F, float), np.asarray(Z, float)
    if F.ndim != 2 or F.shape != Z.shape or F.shape[0] < 8 or F.shape[1] < 24:
        return None
    r = np.arange(0, F.shape[0], max(1, F.shape[0] // MAX_ROWS))
    c = np.arange(0, F.shape[1], max(1, F.shape[1] // MAX_COLS))
    F, Z = F[np.ix_(r, c)], Z[np.ix_(r, c)]
    f = np.nanmedian(F, axis=0)
    df = np.diff(f)
    if not (np.all(df > 0) or np.all(df < 0)):
        return None                               # 來回掃、不等距亂跳：不判斷
    ok = np.isfinite(Z).all(axis=1)               # 還沒量完的列不算
    if ok.sum() < 8:
        return None
    out = None
    for k in (1, 2, 4):                           # 雜訊大：隔 2、4 點算一次斜率（雜訊小一半、四分之一），還看不出來就算了
        if k > 1 and len(f) // k < 48:
            break
        if is_deriv:
            n = len(f) // k
            mid, D = (a[..., :n * k].reshape(a.shape[:-1] + (n, k)).mean(axis=-1) for a in (f, Z[ok]))
        else:
            f_, Z_ = f[::k], Z[ok][:, ::k]
            mid, D = 0.5 * (f_[1:] + f_[:-1]), np.diff(Z_, axis=1) / np.diff(f_)
        out, clear = _sides(mid, D)
        if out is None or clear:
            return out
    return dict(out, show="both", noisy=True)     # 雜訊蓋過變化：不能說「沒有變化」，兩邊都畫


def _sides(mid, D):
    """→ (判斷結果, 雜訊夠不夠小)。"""
    hi, lo = mid.max(), -mid.min()
    P, N = mid > 0, mid < 0
    if min(P.sum(), N.sum()) < 8 or min(hi, lo) < 0.2 * max(hi, lo):
        return None, True
    sig = max(1.4826 * float(np.median(np.abs(np.diff(D[:, s], axis=0)))) / np.sqrt(2) for s in (P, N))
    scale = max(float(np.median(np.abs(D[:, s]))) for s in (mid > 0.8 * hi, mid < -0.8 * lo) if s.any())
    if not np.isfinite(scale) or scale <= 0:
        return None, True
    D3 = np.median(np.stack([D[:-2], D[1:-1], D[2:]]), axis=0)      # 單獨一條掃描的跳動（Ic 每次不太一樣）不算變化
    p, n = _changing(D3[:, P], scale, sig), _changing(D3[:, N], scale, sig)
    out = dict(pos=p / P.sum(), neg=n / N.sum(), show="both")
    big, small, name = (p, n, "pos") if out["pos"] >= out["neg"] else (n, p, "neg")
    if big >= max(5, 0.08 * (P if name == "pos" else N).sum()) and small <= max(1, 0.1 * big):
        out["show"] = name
    return out, 5 * sig < 0.5 * scale


def choose(value, it, m):
    """參數的值（新的選單，或以前的 True／False）＋資料 → ("both"／"pos"／"neg", 判斷結果或 None)。"""
    if isinstance(value, (bool, np.bool_)):
        return ("pos" if value else "both"), None
    value = RENAMED.get(str(value), value)
    if value != AUTO:
        return {POS: "pos", NEG: "neg"}.get(value, "both"), None
    from .measurement import is_field, is_gate, is_lockin_name
    from .registry import Item
    if getattr(it, "steps", None) and getattr(it, "ds", None) is not None:
        try:
            m = Item(it.ds, "", "", steps=[]).map2d()              # 用沒處理過的資料判斷：開了 log、微分也不會變
        except (ValueError, KeyError):
            return "both", None
    fast, z = m.fast, m.z
    if is_gate(fast.name, fast.unit) or is_field(fast.name, fast.unit):
        return "both", None                       # 快軸是閘極、磁場：正負不是「兩個方向的電流」
    try:
        with np.errstate(all="ignore"):
            got = judge(fast.values, z.values, bool(getattr(z, "d_order", 0)) or is_lockin_name(z.name))
    except (ValueError, IndexError, FloatingPointError):
        got = None
    return (got["show"] if got else "both"), got


def sentence(show, got, fast_sym, slow_sym):
    """文字結果的一行（自動判斷時才有）。"""
    if not got:
        return ""
    if show == "both":
        if got.get("noisy"):
            return "自動判斷：雜訊太大，看不出哪一邊有變化 → 兩邊都畫"
        if got["pos"] < 0.05 and got["neg"] < 0.05:
            return f"自動判斷：兩邊沿 {slow_sym} 都沒有明顯變化 → 兩邊都畫"
        return f"自動判斷：{fast_sym} > 0 和 {fast_sym} < 0 沿 {slow_sym} 都有變化 → 兩邊都畫"
    on, off, a, b = (">", "<", got["pos"], got["neg"]) if show == "pos" else ("<", ">", got["neg"], got["pos"])
    return (f"自動判斷：只有 {fast_sym} {on} 0 會隨 {slow_sym} 變（{a:.0%} 的點會變；{fast_sym} {off} 0 是 {b:.0%}）"
            f"→ 只畫 {fast_sym} {on} 0")
