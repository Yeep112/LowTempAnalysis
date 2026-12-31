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


SUM, MEAN = "I⁺ + |I⁻|", "(I⁺ + |I⁻|) ÷ 2"


def meaning(sided, half, names=None):
    """這一頁的 Ic 是什麼（v2.206.0，使用者 2026-12-30「1-13」第 13 項：真的 Ic 是 40 μA，兩邊相加寫 79，要看得出來）→ "I⁺ + |I⁻|"、"(I⁺ + |I⁻|) ÷ 2"、"I > 0"、"I < 0"；好幾種混在一起 → ""。"""
    sided = sided or {}
    got = {{1: "I > 0", -1: "I < 0"}.get(sided.get(n), MEAN if half else SUM) for n in (names or [None])}
    return next(iter(got)) if len(got) == 1 else ""


def label_lines(items, runs, pos):
    """每一條線在每一筆的位置（pos：{線名稱: 每一筆的位置 mA，沒有 = NaN}，照 runs 的順序）→ 溫度可能標錯的提醒（core/order_t.py，v2.206.0）。
    每一邊用最外面、至少三個溫度都有的那條線。標錯的常常離那條線太遠、追不到：那一筆自己有明顯跳起來、又不屬於任何一條線的地方就拿來比；沒有的不比。"""
    from ..analysis2d._common import fmt_current
    from ..core import order_t as OT
    from ..core.ivkind import marks
    by, rows = {it.run_id: it for it in items}, []
    P_ = np.array([np.asarray(v, float) for v in pos.values()], float).reshape(len(pos), -1)
    if P_.shape[1] != len(runs):
        return []
    for sgn in (1, -1):
        Q = np.where(sgn * P_ > 0, sgn * P_, np.nan) * 1e-3                  # A
        have = np.isfinite(Q)
        own = [(float(q[h].mean()), k) for k, (q, h) in enumerate(zip(Q, have)) if h.sum() >= 3]
        for j, r in enumerate(runs):
            it = by.get(r)
            if it is None or it.T is None or not own:
                continue
            at = Q[have[:, j], j]                                            # 接近 Tc 時兩條線可能接反：用那個溫度最外面的
            if not have[max(own)[1], j]:
                at = [sgn * a for a in marks(it) if a * sgn > 0 and not np.any(np.abs(sgn * a - at) <= 0.05 * abs(a))]
            if len(at):
                I = np.unique(np.asarray(it.iv()[0], float))
                rows.append((it, float(np.max(at)), float(np.median(np.diff(I))) if len(I) > 2 else 0.0, sgn))
    return OT.of_items(rows, fmt_current)


def not_swept(ax, p, k, both):
    """電流掃到底都還沒有電壓的那幾個溫度（v2.206.0）：畫空心的往上箭頭，真正的 Ic 在它上面。k：mA → 圖上的單位；both：這一頁的 Ic 是兩邊相加。"""
    over = list(p.get("_over") or ())
    if over:
        ax.plot([T for T, _I in over], [top * 1e3 * k * (2 if both else 1) for _T, top in over], "^", ms=8, mfc="none", mec="#b91c1c", mew=1.4, ls="none", gid="nohover", label="Ic > this (not reached)")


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
    need = {}
    if fill and gaps is not None and curves is not None:
        dark = unsure(Ts, positions, curve_defs, curves, need)
    got = icfit.ic_table(Ts, positions, curve_defs, fill, zero,
                         parse_floats(p.get("exclude_T", ""), "沒有轉折的溫度"), extra_zero_T, gaps, dark)
    if dark:
        gaps[DARK] = {n: v for n, v in dark.items() if len(v)}
        gaps[TIMES] = {n: {t: need[n][t] for t in v if t in need.get(n, {})} for n, v in gaps[DARK].items()}
    return got


def one_way(items, pos, both=True):
    """IV 一路從 −I 掃到 +I（或反過來）：一邊是切換、一邊是退回超導的電流，而且退回的真的比較小 → ([一行提醒], 結果卡的理由)；不是 → ([], "")（v2.207.0，core/oneway.py）。
    pos：{"outer +": 每一筆的位置 mA…}，照 items 的順序；both：這一頁把兩邊的大小加起來當 Ic。"""
    from ..core import oneway as OW
    for base in dict.fromkeys(str(n).rsplit(" ", 1)[0] for n in pos):
        a, b = (np.abs(np.asarray(pos[f"{base} {sg}"], float)) if f"{base} {sg}" in pos else np.zeros(0) for sg in "+-")
        if len(a) != len(items) or len(b) != len(items):
            continue
        x = [np.asarray(it.iv()[0], float) for it in items]
        step = max((float(np.median(np.abs(np.diff(v[np.isfinite(v)])))) for v in x if np.isfinite(v).sum() > 2), default=0.0) * 1e3
        h = OW.of_curves(list(zip(x, a, b)), step)
        if h:
            less = f"；這裡的 Ic 是兩邊加起來的，會少 {50 * h['frac']:.0f} %" if both else ""
            return [OW.alone(h) + less + "。要兩邊都是切換電流：0 → +I、0 → −I 各掃一次"], OW.alone(h)[2:] + less
    return [], ""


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
TIMES = "?N"                                             # 同樣那幾個溫度總共要量幾次才分得出來 {曲線: {溫度: 次數}}（v2.180.0）


def unsure(Ts, positions, curve_defs, curves, need=None):
    """need：給一個空的 dict → {曲線: {溫度: 總共要量幾次}}。
    每條曲線、每個溫度：找不到轉折、但是雜訊太大（或曲線太圓）說不準是不是真的沒有了 → {曲線: bool array}。"""
    from ..core import icgone
    track = {n: {sg: np.abs(np.asarray(positions[ln], float)) * 1e-3 for sg, ln in ((1, plus), (-1, minus)) if ln is not None and ln in positions}
             for n, plus, minus in curve_defs}
    out = {}
    for n, tr in track.items():
        miss = np.all([~np.isfinite(v) for v in tr.values()], axis=0) if tr else np.zeros(len(Ts), bool)
        times = {}
        out[n] = miss & ~icgone.really_gone(curves, Ts, tr, [o for m, o in track.items() if m != n], times) if miss.any() else np.zeros(len(Ts), bool)
        if need is not None and times:
            need[n] = {float(Ts[k]): v for k, v in times.items()}
    return out


def _round_up(n):
    """次數寫成好記的：2、3、4、5、6、8、10、15、20、30；更多就不實際了 → None。"""
    return next((k for k in (2, 3, 4, 5, 6, 8, 10, 15, 20, 30) if n <= k * 1.05), None)


def dark_advice(gaps):
    """「量測建議」那幾行：雜訊太大、看不出還有沒有 Ic 的溫度要怎麼補量（v2.180.0，使用者 2026-12-28）。
    只說每一條曲線最低的那個：確定它是 0，更高溫的就跟著確定了。"""
    out = []
    for n, by_T in ((gaps or {}).get(TIMES) or {}).items():
        if not by_T:
            continue
        T, more = min(by_T), sorted(t for t in by_T if t > min(by_T))
        k = _round_up(by_T[T])
        how = f"同樣的設定平均 {k} 次（或每一點量久 {k} 倍）" if k else "只靠平均要幾十次以上：改用 lock-in 量 dV/dI，或把電流縮到低溫看得到轉折的那一段、量密一點"
        out.append(f"{T:g} K 看不出 {n} 還有沒有 Ic（雜訊太大）→ 補量這個溫度，{how}"
                   + (f"。確定是 0 的話，更高的 {'、'.join(f'{t:g}' for t in more)} K 不用再量" if more else ""))
    return out


def gap_note(gaps):
    """哪幾個溫度只看到一邊、沒有拿來算；哪幾個溫度雜訊太大、看不出還有沒有（沒有當作 0）。"""
    def say(d):
        return "；".join(f"{n} {'、'.join(f'{t:g}' for t in sorted(set(v)))} K" for n, v in d.items() if len(v))
    gaps = {k: v for k, v in (gaps or {}).items() if k != TIMES}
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
