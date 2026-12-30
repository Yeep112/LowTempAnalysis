"""多條曲線疊圖的平移：自動等距（剛好不重疊）＋ 每條可以個別改。

整體平移 base、每條間距 step、逐條平移文字（例如 "0, 50, , 120"：空白的那條用等距）。
"""
from __future__ import annotations

import numpy as np


def auto_step(ys, gap=0.05):
    """曲線依序往上平移 k × d 時，剛好不重疊的 d（忽略最尖的 0.5% 點，再留 5% 高度的空隙）。"""
    segs = [np.asarray(y, float) for y in ys]
    segs = [s[np.isfinite(s)] for s in segs]
    segs = [s for s in segs if s.size >= 2]
    if len(segs) < 2:
        return 0.0
    top = [float(np.percentile(s, 99.5)) for s in segs]
    bot = [float(np.percentile(s, 0.5)) for s in segs]
    need = max(top[k] - bot[k + 1] for k in range(len(segs) - 1))
    pad = gap * float(np.median([t - b for t, b in zip(top, bot)]))
    d = max(need + pad, 0.0)
    return float(f"{d:.3g}") if d else 0.0


def parse_offsets(text):
    """「0, 50, , 120」→ [0.0, 50.0, None, 120.0]（空白或「自動」= 用等距）。"""
    out = []
    for tok in str(text or "").replace("，", ",").split(","):
        tok = tok.strip()
        if not tok or tok in ("自動", "auto", "-"):
            out.append(None)
            continue
        out.append(float(tok))
    while out and out[-1] is None:
        out.pop()
    return out


def format_offsets(values):
    return ", ".join("" if v is None else f"{v:.6g}" for v in values)


def stack(ys, base=0.0, step=0.0, manual="", auto=False, groups=None):
    """回傳 (每條的平移, 實際用的間距)。step = 0 而且 auto 時自動算出不重疊的間距；
    manual 有填的那幾條用手動的值。groups：每一條是第幾組（0、1…），同一組的放同一條基線（v2.206.0）。"""
    n = len(ys)
    used, at = float(step or 0.0), list(groups) if groups else list(range(n))
    if not used and auto:
        used = auto_step(ys if not groups else [np.concatenate([np.asarray(y, float) for y, g in zip(ys, at) if g == k]) for k in range(max(at, default=-1) + 1)])
    offs = [float(base or 0.0) + k * used for k in at]
    for k, v in enumerate(parse_offsets(manual)[:n]):
        if v is not None:
            offs[k] = v
    return offs, used
