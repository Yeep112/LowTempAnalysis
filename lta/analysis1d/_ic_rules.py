"""轉折位置 → Ic 的後處理規則（Ic_T_analysis.ipynb Cell 3）。

「IV 轉折點（二次微分）」與「Ic vs T 擬合」共用同一組參數：在任一頁改，另一頁跟著變。
  1. 找不到的轉折位置視為 0（自動找的：看得夠清楚、確定沒有轉折的才補；雜訊太大看不出來的留空，v2.179.0）
  2. 指定曲線從某溫度起強制為 0（例：inner: 2.6 → 2.6 K 以上 neg/pos inner = 0）
  3. 沒有轉折的溫度整列不使用（例：3.8）
"""
import numpy as np

from ..core.registry import P
from ..core import icfit

MISSING_ZERO = P("missing_zero", "找不到的轉折位置視為 0（看不清楚的留空）", True)
ZERO_FROM = P("zero_from", "強制 Ic = 0（曲線: 從幾 K 起）", "",
              tip="例：inner: 2.6　→ 2.6 K 以上 neg inner、pos inner 都當作 0（notebook 的 INNER_ZERO_ABOVE_K）")
EXCLUDE_T = P("exclude_T", "沒有轉折的溫度（不畫、不算）", "",
              tip="例：3.8　或 3.8, 4.2（notebook 的 NO_TRANSITION_TEMPERATURES）")
RULES = [MISSING_ZERO, ZERO_FROM, EXCLUDE_T]


def _split(text):
    return [s.strip() for s in str(text or "").replace("；", ";").replace("\n", ";").split(";") if s.strip()]


def parse_floats(text, name):
    try:
        return [float(x) for x in str(text or "").replace("，", ",").replace(" ", ",").split(",") if x.strip()]
    except ValueError:
        raise ValueError(f"「{name}」需要用逗號分開的數字")


def parse_zero_from(text):
    out = {}
    for part in _split(text):
        part = part.replace("：", ":").replace(">=", ":").replace("≥", ":")
        if ":" not in part:
            raise ValueError(f"強制 Ic = 0 的格式是「曲線: 溫度」，例如 inner: 2.6，收到：{part}")
        n, T = (s.strip() for s in part.split(":", 1))
        try:
            out[n] = float(T)
        except ValueError:
            raise ValueError(f"強制 Ic = 0：「{T}」不是溫度")
    return out


AUTO = ("outer", "inner", "center")                      # 自動找的線用的名字


def apply(Ts, positions, curve_defs, p, extra_zero_T=(), gaps=None, curves=None):
    """套用規則 → (Ts, positions, Ic)。positions 單位 mA。gaps：見 icfit.ic_table（只看到一邊的溫度不補 0）。
    curves：每個溫度的 (I A, V)（和 Ts 同樣的順序）→ 更高溫找不到的，看得出真的沒有了才補 0（v2.179.0，gaps 也要給）。"""
    zero, have = parse_zero_from(p.get("zero_from", "")), {c[0] for c in curve_defs}
    if gaps is not None:                                 # 自動找的線條數不一定：規則寫到這次沒有的那條（例如 inner: 2.6）不用理
        zero = {n: T for n, T in zero.items() if n in have or n not in AUTO}
    fill, dark = bool(p.get("missing_zero", True)), None
    if fill and gaps is not None and curves is not None:
        dark = unsure(Ts, positions, curve_defs, curves)
    got = icfit.ic_table(Ts, positions, curve_defs, fill, zero,
                         parse_floats(p.get("exclude_T", ""), "沒有轉折的溫度"), extra_zero_T, gaps, dark)
    if dark:
        gaps[DARK] = {n: v for n, v in dark.items() if len(v)}
    return got


def swept_side(curves):
    """只掃了一邊電流？→ 1（只有正）、−1（只有負）、0（兩邊都有）。curves [(I, V)]。"""
    far = [max((float(np.nanmax(sg * np.asarray(I, float))) for I, _V in curves if np.isfinite(np.asarray(I, float)).any()), default=0.0) for sg in (1.0, -1.0)]
    return 0 if min(far) >= 0.05 * max(far) or max(far) <= 0 else 1 if far[0] > far[1] else -1


def one_side(curve_defs, positions, side=0):
    """只掃了一邊（side）、或只有一邊的線（CSV）→ (曲線定義：沒有的那一邊寫 None, {曲線: 1／−1})。兩邊都有的不變；兩邊都沒有的照舊（後面會說哪一條線不存在）。"""
    out, sided = [], {}
    for n, plus, minus in curve_defs:
        a, b = plus in positions and side >= 0, minus in positions and side <= 0
        if a != b:
            sided[n] = 1 if a else -1
        out.append((n, plus if a or not b else None, minus if b or not a else None))
    return out, sided


DARK = "?"                                               # gaps 裡「雜訊太大、看不出還有沒有」的那幾個溫度放在這個名字下面


def unsure(Ts, positions, curve_defs, curves):
    """每條曲線、每個溫度：找不到轉折、但是雜訊太大（或曲線太圓）說不準是不是真的沒有了 → {曲線: bool array}。"""
    from ..core import icgone
    track = {n: {sg: np.abs(np.asarray(positions[ln], float)) * 1e-3 for sg, ln in ((1, plus), (-1, minus)) if ln is not None and ln in positions}
             for n, plus, minus in curve_defs}
    out = {}
    for n, tr in track.items():
        miss = np.all([~np.isfinite(v) for v in tr.values()], axis=0) if tr else np.zeros(len(Ts), bool)
        out[n] = miss & ~icgone.really_gone(curves, Ts, tr, [o for m, o in track.items() if m != n]) if miss.any() else np.zeros(len(Ts), bool)
    return out


def gap_note(gaps):
    """哪幾個溫度只看到一邊、沒有拿來算；哪幾個溫度雜訊太大、看不出還有沒有（沒有當作 0）。"""
    def say(d):
        return "；".join(f"{n} {'、'.join(f'{t:g}' for t in sorted(set(v)))} K" for n, v in d.items() if len(v))
    gaps = dict(gaps or {})
    dark, txt = say(gaps.pop(DARK, {})), say(gaps)
    out = [f"只看到一邊、或中間漏掉的溫度沒有算 Ic（補 0 的話會只剩一半）：{txt}。在圖上把空心點拖到正確的位置就會算進去"] if txt else []
    if dark:
        out.append(f"雜訊太大、看不出還有沒有轉折的溫度沒有當作 Ic = 0：{dark}。確定已經不超導的話，在「強制 Ic = 0」填（例如 inner: 3）；看得到轉折就把空心點拖過去")
    return "\n".join(out)


def duplicate_note(items):
    """同一個溫度選了好幾筆時提醒（例如 2.8 K 的 run 103 與 104）。"""
    by_T = {}
    for it in items:
        if it.T is not None:
            by_T.setdefault(round(it.T, 6), []).append(it.run_id)
    dup = {T: r for T, r in by_T.items() if len(r) > 1}
    if not dup:
        return ""
    return "⚠ 同一溫度選了多筆：" + "；".join(f"{T:g} K → run {', '.join(map(str, r))}" for T, r in sorted(dup.items())) + \
        "（圖上會有重複的點；按清單下方「⧉ 同溫度留一筆」即可）"
