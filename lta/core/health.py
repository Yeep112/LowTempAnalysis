"""資料體檢（v2.81.0）：每一筆 run 自動找可能有問題的地方，清單上標「△」、滑鼠移上去說原因。

- 點數太少、量到一半中斷（沒有結束時間、最後一列不完整、很多空的點）
- 跳點比例高（core/spikes.find）
- lock-in 相位偏掉（有 phase / theta 通道時）
- 掃太快：每點的時間 < 3 × lock-in 時間常數 τ（snapshot 裡的 time_constant；曲線會被拖歪、上下掃不重疊）
- 量測範圍不夠（v2.206.0，core/limits）：電壓平掉、儀器寫「超出量程」、有些磁場電流沒掃到 Ic

只用標準函式庫 + numpy；不碰 Tk。
"""
from __future__ import annotations
from .quiet import swallowed as _swallowed

import math
import re

import numpy as np

MIN_POINTS = 10
SPIKE_FRAC = 0.02          # 跳點超過 2 % 算多
NAN_FRAC = 0.10
PHASE_DEG = 15.0           # lock-in 相位偏超過這麼多度
TAU_FACTOR = 3.0           # 每點至少 3τ

_TAU_KEYS = re.compile(r"(^|[._ ])(time_?constant|tc|tau)$", re.I)
_PHASE = re.compile(r"phase|theta|θ", re.I)


def tau_from_snapshot(snap):
    """snapshot 裡 lock-in 的時間常數（秒）；好幾台取最大的；沒有 → None。"""
    if not isinstance(snap, dict):
        return None
    from . import snapshot as SNP
    best = None
    for path, val in SNP.flatten(snap):
        if not path or not _TAU_KEYS.search(str(path[-1])):
            continue
        parts = str(val).split()
        try:
            v = float(parts[0])
        except (ValueError, IndexError):
            continue
        unit = parts[1] if len(parts) > 1 else "s"
        v *= {"s": 1.0, "ms": 1e-3, "us": 1e-6, "μs": 1e-6}.get(unit, 1.0)
        if 0 < v < 1e4 and (best is None or v > best):
            best = v
    return best


def meta_checks(info, tau=None, live=False):
    """只看 run 資訊（不用讀資料）：點數、有沒有結束時間、掃描速度。"""
    out = []
    n = int(getattr(info, "n_points", 0) or 0)
    if 0 < n < MIN_POINTS:
        out.append(f"點數太少（{n} 點）")
    dur = getattr(info, "duration_s", float("nan"))
    if not live and (dur is None or (isinstance(dur, float) and math.isnan(dur))):
        out.append("沒有結束時間：可能量到一半中斷（Ctrl+C、當機）")
    meas = [str(x).lower() for x in (getattr(info, "measured", None) or [])]
    from .measurement import is_lockin_name
    lockin = any(is_lockin_name(m) for m in meas)
    if tau and lockin and n > 1 and dur and dur == dur and dur > 0:
        dt = dur / n
        if dt < TAU_FACTOR * tau:
            out.append(f"掃太快：每點約 {dt:.3g} s，lock-in τ = {tau:.3g} s（建議每點 ≥ {TAU_FACTOR:g}τ = "
                       f"{TAU_FACTOR * tau:.3g} s，不然曲線會被拖歪、上下掃不重疊）")
    return out


def _phase_deg(name, arr, unit):
    a = np.asarray(arr, float)
    a = a[np.isfinite(a)]
    if not a.size:
        return None
    if str(unit).lower() in ("rad", "radian") or (np.nanmax(np.abs(a)) <= 3.3 and str(unit).lower() not in ("deg", "°")):
        a = np.degrees(a)
    return float(np.median(a))


def data_checks(ds):
    """讀進來的資料：空的點、最後一列不完整、跳點、lock-in 相位。"""
    out = []
    data = getattr(ds, "data", None) or {}
    units = getattr(ds, "units", None) or {}
    deps = list(getattr(ds, "dependents", None) or [])
    sps = list(getattr(ds, "setpoints", None) or [])
    main = [d for d in deps if not _PHASE.search(d)]
    for name in main[:2]:
        y = np.asarray(data.get(name, []), float).ravel()
        if y.size < 3:
            continue
        bad = 1.0 - np.isfinite(y).mean()
        if bad > NAN_FRAC:
            out.append(f"{name}：{bad:.0%} 的點是空的（量到一半中斷？）")
        try:
            from .spikes import find
            yy = y[np.isfinite(y)]
            if yy.size >= 20 and len(sps) <= 1:            # 2D 一列一列接起來會在換列處跳，不算
                k = len(find(yy))
                if k / yy.size > SPIKE_FRAC:
                    out.append(f"{name}：跳點多（{k} 點，{k / yy.size:.1%}；⌫ 修 noise 或「找跳點」可以清）")
        except Exception:
            _swallowed()
        break
    if len(sps) >= 2:                                   # 2D：最後一列不完整
        try:
            slow = np.asarray(data[sps[0]], float).ravel()
            vals, counts = np.unique(slow[np.isfinite(slow)], return_counts=True)
            if len(counts) >= 3 and counts[-1] < 0.9 * np.median(counts) and slow[-1] == vals[-1] and len(set(counts[:-1])) == 1:      # 本來每一條就不一樣多的（只細量 Ic 附近；v2.218.0）不算
                out.append(f"2D 最後一列只量了 {counts[-1]}／{int(np.median(counts))} 點：量到一半停了")
        except (KeyError, ValueError, IndexError):
            pass
    for name in deps:
        if _PHASE.search(name):
            ph = _phase_deg(name, data.get(name, []), units.get(name, ""))
            if ph is not None and abs(ph) > PHASE_DEG and abs(abs(ph) - 180) > PHASE_DEG:
                out.append(f"lock-in 相位偏 {ph:.0f}°（應該接近 0°：可能電容耦合、頻率太高或接錯）")
            break
    try:
        from . import limits as LM
        out += LM.health(ds)
    except Exception:
        _swallowed()
    return out
