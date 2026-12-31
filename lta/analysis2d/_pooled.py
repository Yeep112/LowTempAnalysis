"""重掃的幾張：電壓先平均，再找第一個 Ic（很小的先跳那一步）（v2.213.0，使用者 2026-12-31「1-10」）。

那一步只有雜訊兩三倍的時候，單獨一張看不到，把描好的線平均也沒有用（每一張都描到主要那一跳）；先把電壓平均，雜訊變小才看得到。
主要那一跳照舊每一張各自找再平均：每次跳的電流本來就差一點，先平均電壓會抹成好幾階。
不能多畫出來：
  · 只有比對過、走同一個狀態的才放在一起；
  · 每一張自己的電壓在那個地方也要有一樣高的一步（四倍誤差以內），不是某一張跳了一大步、被平均成小的。
"""
from __future__ import annotations

import numpy as np

from . import _merge as MG
from . import _small as SM
from ..core import smallstep as SS


def main_line(q, key="v"):
    """主要那一跳的整條線（不分兩種的磁場就是描到的那一條）。"""
    y = np.asarray(q[key], float)
    return SM.other(q, y, key) if q.get("use") == 1 else y


def only_hidden(a, b, alike):
    """a、b 描出來的不一樣，只是因為先跳的那一小步一張看得到、另一張看不到嗎：只比兩張是同一種的磁場，要是一樣的（或剩太少、看不出來）。
    兩張都看得到、但是跳的地方不同 = 真的是兩個狀態，不能放在一起平均。"""
    k, j = np.abs(a["B"][:, None] - b["B"][None, :]).argmin(axis=1), np.abs(b["B"][:, None] - a["B"][None, :]).argmin(axis=1)
    ta, tb = (np.asarray(q.get("two", np.zeros(len(q["B"]), bool)), bool) for q in (a, b))
    pair = [dict(q, **{key: np.where(on, q[key], np.nan) for key in ("v", "d")}) for q, on in ((a, ta == tb[k]), (b, tb == ta[j]))]
    return alike(*pair) in ("", "描不到")


def _volts(q, a, step, cell):
    """q 的電壓（扣掉串聯的斜率）放到 a 的格子上；磁場差超過半格多的那幾條空著。"""
    near = np.abs(a["B"][:, None] - q["B"][None, :]).argmin(axis=1)
    V = (q["V"] - q["Rs"] * q["g"])[near]
    if len(q["g"]) != len(a["g"]) or np.max(np.abs(q["g"] - a["g"])) > 0.05 * step:
        V = np.array([np.interp(a["g"], q["g"], y, left=np.nan, right=np.nan) for y in V])
    V[np.abs(q["B"][near] - a["B"]) > 0.6 * cell] = np.nan
    return V


def lift(qs, trace):
    """同一個狀態重掃的幾張 → 每一張補上平均之後才看得到的第一個 Ic（pooled = 哪幾個磁場是補的）；沒有 → 原本的。trace(s) = 描一邊、分兩種 Ic。"""
    a = qs[0]
    if a["lock"] or a.get("use") != 1 or not all(q.get("noise", 0) > 0 for q in qs):
        return qs
    g, B = a["g"], a["B"]
    step, cell = float(np.median(np.diff(g))), MG.grid(B)
    V = np.array([_volts(q, a, step, cell) for q in qs])
    n = np.isfinite(V).sum(axis=0)
    mean = np.where(n > 0, np.nansum(V, axis=0) / np.maximum(n, 1), np.nan)
    t = trace(dict(B=B, row=a["row"], g=g, V=mean, out=a["out"]))
    on = np.asarray(t["two"], bool) & np.isfinite(t["v"])
    if on.sum() < SS.FEW:
        return qs
    j = np.flatnonzero(on)
    i = np.clip(np.searchsorted(g, t["v"][j] + 0.01 * step, side="right") - 1, 0, len(g) - 2)
    h = np.array([SS.rises(v)[j, i] for v in V])
    fair = (np.abs(h - h.mean(axis=0)) <= 4.0 * SS.PLAIN[SS.SIDE] * np.array([[q["noise"]] for q in qs])).all(axis=0)
    if fair.mean() < 0.7:                                                    # 大部分的磁場，每一張跳的不一樣高：不是同一步
        return qs
    on[j[~fair]] = False
    out = []
    for q in qs:
        k = np.abs(q["B"][:, None] - B[None, :]).argmin(axis=1)
        low = np.asarray(t["v"], float)[k] + (np.nan_to_num(t["mid"][k]) if q["mid_on"] else 0.0)
        hand = np.isin(np.arange(len(k)), [*q["moved_v"], *q["off_v"], *q["moved_d"], *q["off_d"]])
        with np.errstate(invalid="ignore"):
            need = on[k] & (np.abs(B[k] - q["B"]) <= 0.6 * cell) & ~hand & ~(q["v"] <= low + 3 * step)      # 自己本來就描到那一步的不動
        w = dict(q, pooled=need)
        if need.any():
            for key, y in (("v", low), ("d", low + 0.5 * step)):
                w["other_" + key] = np.where(need & ~np.asarray(q["two"], bool), q[key], q["other_" + key])
                w[key], w["raw_" + key] = (np.where(need, y, q[name]) for name in (key, "raw_" + key))
            for key in ("mid", "err"):
                w[key] = np.where(need, np.asarray(t[key], float)[k], q[key])
            w["early"] = np.where(need, np.nan, q["early"])
            w["two"], w["swap"] = np.asarray(q["two"], bool) | need, np.asarray(q["swap"], bool) | need
            if not q["small"]:
                w["small"] = [{name: (np.asarray(x)[k] if np.ndim(x) == 1 and len(x) == len(B) else x) for name, x in s.items()} for s in t["small"]]
        out.append(w)
    return out
