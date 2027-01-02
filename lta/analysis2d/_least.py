"""電流沒掃到 Ic 的磁場，ΔI、I⁺ + I⁻ 至少（最多）多少（v2.225.0，使用者 2027-01-01「為何中間沒有數據點了」）。

有一邊掃到最大電流還沒跳：真正的 Ic 比掃到的大，差多少算不出來，線在那裡空著——可是不是什麼都不知道：
  ΔI = I⁺ − I⁻ 一定比「掃到的最大電流＋另一邊的 |Ic|」大；
  I⁺ + I⁻：I⁺ 沒掃到 → 一定比「掃到的最大電流 − |I⁻|」大；I⁻ 沒掃到 → 一定比較小；兩邊都沒掃到 → 說不出來。
畫成空心三角形（朝真正的那一邊），不接進線裡、不拿去算最大值。
"""
import numpy as np

from ..core import limits as LM
from . import _merge as MG


def bounds(up, down, p, by):
    """正、負各一條描線 → (ΔI 的 (磁場, 至少多少), I⁺ + I⁻ 的 [(磁場, 多少, 1 = 真正的在上面、−1 = 在下面)…])；都掃到了 → (空的, [])。磁場、電流都是 SI。"""
    from .diode import side_line
    none = (np.zeros((0, 2)), [])
    got = {}
    for side, q in ((1, up), (-1, down)):
        if q is None or q.get("it") is None:
            return none
        B, y = np.asarray(q["B"], float), np.abs(side_line(q, by))
        miss, top = np.zeros(len(B), bool), np.full(len(B), np.nan)
        for it, part in MG.scans(q):                                   # 補掃接上去的：那一段看補掃的
            high = max((w["top"] for w in LM.missed(it, p) if w["side"] == side and not w.get("low")), default=np.nan)
            on = LM.past(it, p, side, B, part) & ~np.isfinite(y)
            miss, top = miss | on, np.where(on, high, top)
        got[side] = B, y, miss, top
    if not got[1][2].any() and not got[-1][2].any():
        return none
    step = np.diff(np.unique(got[1][0]))
    near = 0.3 * float(np.median(step)) if len(step) else 0.0
    wide, odd = [], []
    for j, b in enumerate(got[1][0]):
        k = int(np.argmin(np.abs(got[-1][0] - b)))
        if abs(got[-1][0][k] - b) > near:
            continue
        (_b, y1, m1, t1), (_c, y2, m2, t2) = got[1], got[-1]
        if not (m1[j] or m2[k]):
            continue
        a, c = t1[j] if m1[j] else y1[j], t2[k] if m2[k] else y2[k]
        if not np.isfinite(a + c):                                     # 另一邊那個磁場沒有描到
            continue
        wide.append((b, a + c))
        if m1[j] != m2[k]:
            odd.append((b, a - c, 1 if m1[j] else -1))
    return (np.array(wide) if wide else none[0]), odd


def draw(axw, axd, up, down, p, by, ss, fs, cw, cd, label=True):
    """畫上去（cw、cd：ΔI、I⁺ + I⁻ 的顏色）→ 畫到多高（畫面上的單位；沒有 = 0）。"""
    wide, odd = bounds(up, down, p, by)
    kw = dict(ms=3.8, mfc="none", mew=0.8, ls="none", gid="nohover")
    if len(wide):
        axw.plot(wide[:, 0] / ss, wide[:, 1] / fs, "^", mec=cw, label="電流沒掃到 Ic：至少這麼大" if label else "_nolegend_", **kw)
    for way, mark, text in ((1, "^", "沒掃到 I⁺：真正的更大"), (-1, "v", "沒掃到 I⁻：真正的更小")):
        at = np.array([(b, y) for b, y, w in odd if w == way])
        if len(at):
            axd.plot(at[:, 0] / ss, at[:, 1] / fs, mark, mec=cd, label=text if label else "_nolegend_", **kw)
    return (float(wide[:, 1].max()) / fs if len(wide) else 0.0), max((abs(y) for _b, y, _w in odd), default=0.0) / fs
