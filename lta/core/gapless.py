"""中間少了幾點，線照樣接起來（v2.216.0，使用者 2026-12-31：「移除跳點後 還是要把整個數據連起來」）。

以前一個地方沒有數字，線就斷一截：自己移除的跳點、描不到的那幾個磁場都是。現在直接連到下一個有的點。
畫的時候把沒有數字的列拿掉，不是補一個數字進去：圖上的點、滑鼠讀數、匯出、擬合都和以前一樣，不會多出沒量到的點。

照舊斷開的（連過去會讓人看錯）：
- 中間一大段都沒有，又不是自己移除的（超過整個範圍的 5 %，而且超過三格）；
- 電流沒掃到 Ic 的磁場（stop）：真的 Ic 更大，連過去看起來會變小。
只用 numpy。
"""
from __future__ import annotations

import numpy as np

SHARE = 0.05             # 洞的寬度在整個範圍的幾成以內就接
STEPS = 3                # 掃得很粗的：三格以內（中間少兩點）也接


def keep(x, y, gone=None, stop=None, small=True):
    """→ 每一列留不留（bool）。照順序只畫留下來的列，線就接起來了；不能接的洞留一列 NaN，線照舊斷在那裡。
    gone：自己移除的列（中間全部是移除的 → 再寬也接）；stop：不能接過去的列；small=False：只接自己移除的。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    out = np.isfinite(x) & np.isfinite(y)
    k = np.flatnonzero(out)
    if len(k) < 2 or len(k) == k[-1] - k[0] + 1:
        return np.ones(len(out), bool)
    out[:k[0]] = out[k[-1]:] = True                     # 頭尾沒有數字的照舊留著：畫不出東西，橫軸量到哪裡看得出來
    at = x[np.isfinite(x)]
    near = max(SHARE * float(np.ptp(at)), (STEPS + 0.5) * float(np.median(np.abs(np.diff(at))))) if small else -1.0
    for a, b in zip(k[:-1], k[1:]):
        if b - a == 1:
            continue
        mid = slice(a + 1, b)
        mine = gone is not None and bool(np.all(np.asarray(gone, bool)[mid]))
        shut = stop is not None and bool(np.any(np.asarray(stop, bool)[mid]))
        if shut or not (mine or abs(x[b] - x[a]) <= near):
            out[a + 1] = True
    return out


def join(x, y, gone=None, stop=None, small=True, with_=()):
    """→ (x, y, *with_)，只剩要畫的列。with_：跟著一起拿掉的（每一列的顏色、要不要畫淡…）。"""
    on = keep(x, y, gone, stop, small)
    return tuple(np.asarray(v)[on] for v in (x, y, *with_))


def curve(run_id, x, y):
    """1D 曲線：這一筆有自己移除的點才接（儀器超出量程那種沒有數字的地方照舊斷開）。"""
    from . import spikes as SP
    x, y = np.asarray(x, float), np.asarray(y, float)
    if run_id is None or not SP.count(run_id) or SP.PAUSED[0]:
        return x, y
    return join(x, y, gone=np.isfinite(x) != np.isfinite(y), small=False)      # 去程、回程中間、電壓跳過去的地方，那一列兩個都沒有數字：照舊斷開
