"""干涉圖案：描出 Ic 的邊界（I > 0、I < 0 分開），擷取出來和平滑的包絡一起畫、存檔，給「多筆 Ic(B) 疊圖」比較不同 Vg。

使用者 2026-12-16：磁場的 2D 圖要能描出 I>0、I<0 的干涉圖案（實線）、單獨擷取出來，照不同 Vg 疊圖；
以前自己描的方法在 Ic 很小的尾巴會亂跳、一格一格的鋸齒。這裡的描法：
  · 每一列（每個磁場）算 dV/dI，超導段的電阻 R_s（I ≈ 0 附近）、正常態的電阻 R_n（最外面那段）
  · R_n − R_s 太小（那個磁場已經不超導了）→ 不畫（不硬找一個點）
  · 邊界的定義（可以選）：dV/dI 的峰（亮線，拋物線找峰頂、不受格點限制）/ R 升到 R_s、R_n 中間 / 電壓門檻；
    亮線不夠明顯時自動改用「升到中間」
  · 從超導最強的那一列（通常是 B₀）開始，往兩邊一格一格追：只在上一格附近找，不會跳到雜訊
  · 單獨突出的點（和旁邊的中位數差很多）拿掉
  · 包絡：沿磁場的高斯平滑（寬度用磁場單位），振盪 = Ic − 包絡
"""
from __future__ import annotations

import numpy as np

from ..core import measurement as M
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits, current_unit, derivative_view, fmt_current, load_view, \
    to_float, B0_SECTION

GROUP = "干涉圖案（Ic 邊界）"
NAME = "描出 Ic 邊界（I>0 / I<0 干涉圖案）"
OVERLAY_NAME = "多筆 Ic(B) 疊圖（干涉圖案比較）"
EDGE_SECTION = "描邊（Ic 邊界怎麼找）"
SIDES = ["兩邊都要（I>0、I<0）", "只要 I>0", "只要 I<0"]
METHODS = ["dV/dI 的峰（亮線）", "R 升到超導和正常態中間", "電壓門檻 |V − V(0)|"]
RIGHTS = ["擷取出來的 Ic(B)（虛線 = 包絡）", "振盪：Ic − 包絡", "不要"]
FLAG_TEXT = {0: "", 1: "不超導（R_n − R_s 太小）", 2: "找不到邊界", 3: "突出的點（拿掉）"}
COL_P, COL_N = "#f59e0b", "#9ca3af"

METHOD_TIP = ("dV/dI 的峰：超導 → 正常的那條亮線，用峰頂附近三點的拋物線找真正的峰頂（線比較平順）；亮線不夠明顯時自動改用「升到中間」。\n"
              "R 升到中間：R 從超導（R_s）升到正常態（R_n）一半的地方，雜訊大、亮線糊掉時比較穩。\n"
              "電壓門檻：|V − V(0)| 第一次超過門檻（和「切換電流 Ic vs B」的門檻一樣）。")


def edge_params(active=None, needs=""):
    """描邊的參數（「描出 Ic 邊界」和「多筆 Ic(B) 疊圖」共用同一個值：shared=True）。"""
    kw = dict(section=EDGE_SECTION, shared=True)
    if active is not None:
        kw.update(active=active, needs=needs)
    return [
        P("edge_method", "邊界怎麼定", METHODS[0], METHODS, tip=METHOD_TIP, **kw),
        P("edge_thr", "電壓門檻 (mV)", 0.05, tip="「邊界怎麼定」選電壓門檻時用；訊號是 μV 等級時改小", **kw),
        P("edge_min_step", "超導才描：(R_n − R_s) / R_n 至少", 0.15,
          tip="那個磁場的超導段電阻 R_s 和正常態 R_n 差不到這個比例 → 已經不超導，不描（尾巴不會亂跳）；"
              "尾巴還是亂跳就調大（0.2–0.3），描得太短就調小", **kw),
        P("edge_track", "往兩邊追：只在上一格附近幾個點裡找（0 = 不追）", 8,
          tip="從超導最強的那一列往兩邊一格一格追，每一列只在上一列的邊界 ± 這麼多個電流點裡找；"
              "Ic 變化很快（lobe 很尖）時調大，雜訊跳來跳去時調小", **kw),
        P("edge_despike", "拿掉突出的點：和旁邊幾列比（0 = 不拿）", 3,
          tip="每個點和前後這麼多列的中位數比，差超過 3 倍的離散度就拿掉（單獨一點的尖刺）", **kw),
        P("edge_smooth", "先沿電流平滑 V（點數，0 = 不平滑）", 0, tip="雜訊很大時試 3–5；太大會把邊界抹寬", **kw),
        P("env_w", "包絡的平滑寬度（磁場單位，空白 = 自動：掃描範圍的 1/8）", "",
          tip="虛線的包絡 = 沿磁場的高斯平滑；寬一點 → 包絡比較平、振盪比較明顯", **kw),
    ]


# ---------------------------------------------------------------- 描邊（純數值，批次、測試也用）
def _smooth1(y, n):
    n = int(n or 0)
    if n < 2:
        return y
    k = np.ones(n) / n
    pad = np.pad(y, (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, k, mode="valid")


def _row(I, V, smooth):
    """一列：照電流排好、拿掉 NaN、算 dV/dI。回傳 (I, V, R) 或 None。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    if ok.sum() < 7:
        return None
    o = np.argsort(I[ok], kind="stable")
    I, V = I[ok][o], V[ok][o]
    keep = np.concatenate([[True], np.diff(I) > 0])                  # 同一個電流量了兩次：留第一個
    I, V = I[keep], _smooth1(V[keep], smooth)
    if I.size < 7:
        return None
    R = np.gradient(V, I)
    return I, V, R


def _crossings(R, target, idx, hold=0):
    """在 idx（往外走的順序）裡，R 從 < target 變成 ≥ target 的位置（線性內插的 index 小數）的 list。
    hold：之後至少還要連續幾點都 ≥ target（雜訊的單點尖刺不算）。"""
    out = []
    idx = list(idx)
    for j, (a, b) in enumerate(zip(idx[:-1], idx[1:])):
        if R[a] < target <= R[b]:
            nxt = idx[j + 2: j + 2 + hold]
            if hold and len(nxt) and not all(R[c] >= target for c in nxt):
                continue
            out.append(a + (target - R[a]) / (R[b] - R[a]) * (b - a) if R[b] != R[a] else float(b))
    return out


def _at(I, x):
    """小數 index → 電流（線性內插）。"""
    k = int(np.clip(np.floor(x), 0, I.size - 2))
    return float(I[k] + (x - k) * (I[k + 1] - I[k]))


def _one_side(I, V, R, sgn, method, thr, min_step, prev=None, window=0):
    """一列的一邊（sgn = +1：I>0，−1：I<0）。回傳 (邊界電流 SI 或 NaN, 旗標, 邊界的 index 小數)。"""
    imax = float(np.nanmax(np.abs(I)))
    zero = np.abs(I) <= 0.05 * imax
    if zero.sum() < 3:
        zero = np.argsort(np.abs(I))[:3]
    Rs = float(np.nanmedian(R[zero]))
    side = np.where(sgn * I > 0)[0]
    if side.size < 4:
        return np.nan, 2, None
    far = side[np.abs(I[side]) >= 0.8 * np.nanmax(np.abs(I[side]))]
    Rn = float(np.nanmedian(R[far])) if far.size else float(np.nanmedian(R[side]))
    if not np.isfinite(Rs) or not np.isfinite(Rn) or (Rn - Rs) < min_step * max(abs(Rn), 1e-30):
        return np.nan, 1, None
    out_idx = side if sgn > 0 else side[::-1]                         # 從 0 往外走的順序
    out_idx = out_idx[(np.abs(I[out_idx]) > 0.05 * imax * 0.5) & (np.abs(I[out_idx]) < 0.97 * imax)]   # 掃描兩端的微分不準
    lo_hi = None
    if prev is not None and window and window > 0:
        lo_hi = (prev - window, prev + window)
        out_idx = out_idx[(out_idx >= lo_hi[0] - 1) & (out_idx <= lo_hi[1] + 1)]
    if out_idx.size < 3:
        return np.nan, 2, None
    x = None
    mid = Rs + 0.5 * (Rn - Rs)
    Rsm = _smooth1(R, 3)                                              # 找轉變的位置用稍微平滑過的（單點雜訊不算）
    pick = (lambda cr: min(cr, key=lambda c: abs(c - prev)) if (prev is not None and window) else cr[0])
    if method in (METHODS[0], METHODS[1]):
        cr = _crossings(Rsm, mid, out_idx, hold=2)
        if cr:
            x = pick(cr)
    if x is not None and method == METHODS[0]:                        # dV/dI 的峰：在升到中間的地方附近找亮線的峰頂
        c = int(round(x))
        near = side[(np.abs(side - c) <= 3)]
        if near.size:
            k = int(near[np.nanargmax(R[near])])
            if (R[k] - Rn) >= 0.15 * (Rn - Rs) and 0 < k < I.size - 1:   # 亮線夠明顯：拋物線找峰頂；不明顯就用升到中間
                y0, y1, y2 = R[k - 1], R[k], R[k + 1]
                den = y0 - 2 * y1 + y2
                x = float(np.clip(k + (0.5 * (y0 - y2) / den if den < 0 else 0.0), k - 1, k + 1))
    if method == METHODS[2]:                                          # 電壓門檻
        V0 = float(np.interp(0.0, I, V))
        cr = _crossings(np.abs(V - V0), float(thr), out_idx, hold=2)
        if cr:
            x = pick(cr)
    if x is None:
        return np.nan, 2, None
    # 檢查：邊界裡面（0 到邊界）大多是超導、外面幾點是正常態；不是的話是雜訊的峰，不算
    k = int(round(x))
    inner = side[(sgn * (k - side) > 1)] if sgn > 0 else side[(side - k) > 1]
    outer = side[(sgn * (side - k) > 1) & (np.abs(side - k) <= 6)]
    if inner.size >= 2 and np.nanmedian(R[inner]) >= mid:
        return np.nan, 2, None
    if outer.size >= 2 and np.nanmedian(R[outer]) <= mid:
        return np.nan, 2, None
    return _at(I, x), 0, x


def _despike(y, k):
    """Hampel：和前後 k 點的中位數差超過 3 × 1.4826 × MAD 的點 → True（要拿掉）。"""
    k = int(k or 0)
    out = np.zeros(len(y), bool)
    if k < 1:
        return out
    for j in range(len(y)):
        if not np.isfinite(y[j]):
            continue
        w = y[max(0, j - k): j + k + 1]
        w = w[np.isfinite(w)]
        if w.size < 3:
            continue
        med = np.median(w)
        mad = 1.4826 * np.median(np.abs(w - med))
        scale = max(mad, 0.02 * abs(med), 1e-15)
        out[j] = abs(y[j] - med) > 3 * scale
    return out


def trace_edges(I, V, method=METHODS[0], thr_V=5e-5, min_step=0.15, track=6, despike=3, smooth=0):
    """2D 的 I（N_慢 × N_快，SI）、V → 每一列的邊界：dict(p=Ic+（正）, n=Ic−（負）, fp, fn=旗標, start=從哪一列開始追)。
    旗標：0 好、1 不超導、2 找不到、3 突出的點（拿掉）。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    n = I.shape[0]
    rows = [_row(I[k], V[k], smooth) for k in range(n)]
    res = {}
    for sgn, key in ((1, "p"), (-1, "n")):
        ic = np.full(n, np.nan)
        fl = np.full(n, 2, int)
        idx = [None] * n
        free = [(_one_side(*r, sgn, method, thr_V, min_step) if r is not None else (np.nan, 2, None)) for r in rows]
        strength = np.array([abs(f[0]) if f[1] == 0 else np.nan for f in free])
        if np.isfinite(strength).any() and track:
            # 從哪一列開始追：|Ic| 和前後幾列的中位數最大的那一列（單獨一列找錯的大值不會被選到）
            med = np.array([np.nanmedian(strength[max(0, j - 3): j + 4]) if np.isfinite(strength[j]) else np.nan
                            for j in range(n)])
            near = np.where(np.isfinite(med) & np.isfinite(strength))[0]
            start = int(near[np.argmax(med[near] - 0.5 * np.abs(strength[near] - med[near]))])
            ic[start], fl[start], idx[start] = free[start]
            for direction in (1, -1):
                prev, before = idx[start], None
                miss = 0
                k = start + direction
                while 0 <= k < n:
                    r = rows[k]
                    # 照前兩列的走勢往前推一點（lobe 的斜邊一列可以差好幾個點），再在附近找
                    guess = prev if before is None or miss else prev + float(np.clip(prev - before, -track, track))
                    if r is None:
                        fl[k] = 2
                        miss += 1
                    else:
                        v, f, x = _one_side(*r, sgn, method, thr_V, min_step, guess, int(track))
                        if f == 0:
                            ic[k], fl[k], idx[k], before, prev, miss = v, 0, x, prev, x, 0
                        elif f == 2 and miss >= 3 and free[k][1] == 0:     # 跟丟好幾列：用這一列自己找的重新接上
                            ic[k], fl[k], idx[k], before, prev, miss = free[k][0], 0, free[k][2], None, free[k][2], 0
                        else:
                            fl[k] = f
                            miss += 1
                    k += direction
            res["start_" + key] = start
        else:
            for k, f in enumerate(free):
                ic[k], fl[k] = f[0], f[1]
            res["start_" + key] = None
        spike = _despike(ic, despike)
        ic[spike] = np.nan
        fl[spike] = 3
        res[key], res["f" + key] = ic, fl
    return res


def envelope(x, y, width):
    """沿 x 的高斯平滑（σ = width / 2），NaN 不算、但位置保留（NaN 的地方也給包絡值，只要附近有點）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    out = np.full(x.shape, np.nan)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3 or not width or width <= 0:
        return out
    sig = width / 2.0
    xs, ys = x[ok], y[ok]
    for j, xx in enumerate(x):
        if not np.isfinite(xx):
            continue
        w = np.exp(-0.5 * ((xs - xx) / sig) ** 2)
        if w.sum() > 1e-3:
            out[j] = float((w * ys).sum() / w.sum())
    return out


def sweep_note(I_row):
    """快軸怎麼掃：從 −I 往 +I 掃時，I<0 那邊其實是回到超導（retrapping），不是切換（switching）。"""
    r = np.asarray(I_row, float)
    r = r[np.isfinite(r)]
    if r.size < 3:
        return ""
    d = np.diff(r)
    if (d > 0).all() and r[0] < 0 < r[-1]:
        return ("電流從 −I 往 +I 掃：I>0 那條是切換電流（switching），I<0 那條是回到超導的電流（retrapping，通常比較小），"
                "兩邊不對稱是正常的")
    if (d < 0).all() and r[0] > 0 > r[-1]:
        return "電流從 +I 往 −I 掃：I<0 那條是切換電流（switching），I>0 那條是回到超導的電流（retrapping）"
    if ((d > 0).any() and (d < 0).any()) and r[0] * r[-1] >= 0 and abs(r[0]) < 0.2 * np.max(np.abs(r)):
        return "電流從 0 往外掃（或來回掃）：兩邊都是切換電流"
    return ""


def env_width(p, x):
    """包絡寬度（顯示單位）：空白 = 掃描範圍的 1/8。"""
    w = to_float(p.get("env_w"))
    if w is None or w <= 0:
        xs = np.asarray(x, float)
        xs = xs[np.isfinite(xs)]
        w = (float(xs.max() - xs.min()) / 8.0) if xs.size > 1 else 0.0
    return w


def extract(it, p, shift=None):
    """一筆 → dict(v=View, S=磁場（顯示單位）, p, n（SI；n 是負的）, fp, fn, note, env_w)。
    shift：以自己的 B₀ 為原點（None = 照 p["center"]）。"""
    v = load_view(it, bool(p.get("center")) if shift is None else bool(shift))
    m = v.m
    if m.mode != "current_bias":
        raise ValueError(f"run {it.run_id} 不是「施加電流、量電壓」的 2D 資料，描不出切換電流的邊界")
    tr = trace_edges(m.fast.values, m.z.values, p.get("edge_method", METHODS[0]),
                     float(p.get("edge_thr") or 0.05) * 1e-3, float(p.get("edge_min_step") or 0.0),
                     int(p.get("edge_track") or 0), int(p.get("edge_despike") or 0), int(p.get("edge_smooth") or 0))
    S = np.asarray(v.s_axis, float)
    return dict(v=v, S=S, p=tr["p"], n=tr["n"], fp=tr["fp"], fn=tr["fn"], note=sweep_note(m.fast.values[0]),
                env_w=env_width(p, S), start=(tr.get("start_p"), tr.get("start_n")))


def flags_text(fl):
    c = {k: int((np.asarray(fl) == k).sum()) for k in (0, 1, 2, 3)}
    parts = [f"{c[0]} 列有描到"]
    parts += [f"{c[k]} 列{FLAG_TEXT[k]}" for k in (1, 2, 3) if c[k]]
    return "，".join(parts)


@analysis("2D", NAME, group=GROUP, icon="⌇", order=111, multi=False, modes=("current_bias",), conditions=("field",),
          params=[
    P("side", "擷取哪一邊", SIDES[0], SIDES, tip="I>0 實線（橘）、I<0 實線（灰）；虛線是平滑的包絡"),
    *edge_params(),
    P("right", "右邊畫", RIGHTS[0], RIGHTS,
      tip="擷取出來的 Ic(B)：I<0 畫成 |Ic−|，和 I>0 疊在一起比；振盪：減掉平滑的包絡，只看干涉的起伏"),
    P("center", "以自己的 B₀（Ic 最大處）為原點", False, section=B0_SECTION,
      tip="不同 Vg 的剩磁不一樣時對齊中央；只掃一邊的照原始數據"),
    P("range", "色階範圍", RANGES[0], RANGES, section="色階"),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    P("cmap", "色盤", "hot", CMAPS, section="色階"),
], help="一筆 IV vs 磁場的 2D 資料：描出 I>0、I<0 的 Ic 邊界（干涉圖案，實線）和平滑的包絡（虛線），"
        "右邊畫擷取出來的 Ic(B) 或振盪；⇩ CSV 存出來。好幾個 Vg 一起比用「多筆 Ic(B) 疊圖」（同樣的描邊設定）。")
def ic_edges(fig, items, p):
    it = items[0]
    ex = extract(it, p)
    v = ex["v"]
    side = p.get("side", SIDES[0])
    want_p, want_n = side != SIDES[2], side != SIDES[1]
    S, F, D, zlabel, _sc = derivative_view(v, int(p.get("edge_smooth") or 0))
    right = p.get("right", RIGHTS[0])
    has_right = right != RIGHTS[2]
    gs = fig.add_gridspec(1, 2 if has_right else 1, width_ratios=[1.35, 1] if has_right else [1])
    ax = fig.add_subplot(gs[0, 0])
    add_map(fig, ax, S, F, D, p.get("cmap", "hot"), color_limits(D, p["range"], p["vmin"], p["vmax"]), zlabel)
    x = ex["S"]
    fs = v.f_scale or 1.0
    w = ex["env_w"]
    sym = M.plain(M.symbol(v.m.slow.name, v.m.slow.unit))
    curves, cards, lines = {}, [], []
    for key, want, col, lab in (("p", want_p, COL_P, "I>0"), ("n", want_n, COL_N, "I<0")):
        if not want:
            continue
        y = ex[key]
        env = envelope(x, y, w)
        curves[key] = (y, env)
        ax.plot(x, y / fs, "-", color=col, lw=1.4, label=f"邊界（{lab}）")
        if np.isfinite(env).any():
            ax.plot(x, env / fs, "--", color=col, lw=1.4, label=f"包絡（{lab}）")
        fl = ex["f" + key]
        lines.append(f"{lab}：{flags_text(fl)}；最大 |Ic| = {fmt_current(np.nanmax(np.abs(y)) if np.isfinite(y).any() else np.nan)}")
        if np.isfinite(y).any():
            cards.append((f"|Ic{'+' if key == 'p' else '−'}| 最大", fmt_current(float(np.nanmax(np.abs(y))))))
    ax.legend(fontsize=7, loc="lower left")
    ax.set_title(f"run {it.info.run_id}：Ic 邊界", fontsize=10)
    ax.set_xlabel(v.s_label)
    ax.set_ylabel(v.f_label)
    if has_right:
        axr = fig.add_subplot(gs[0, 1])
        allv = np.concatenate([np.abs(c[0]) for c in curves.values()]) if curves else np.array([np.nan])
        cs, cu = current_unit(allv)
        for key, (y, env) in curves.items():
            col, lab = (COL_P, "Ic+") if key == "p" else (COL_N, "|Ic−|")
            ya, ea = np.abs(y), np.abs(env)
            if right == RIGHTS[0]:
                axr.plot(x, ya / cs, "o-", ms=2.5, lw=1.0, color=col, label=lab)
                if np.isfinite(ea).any():
                    axr.plot(x, ea / cs, "--", lw=1.4, color=col, label=f"{lab} 包絡")
            else:
                axr.plot(x, (ya - ea) / cs, "o-", ms=2.5, lw=1.0, color=col, label=f"{lab} − 包絡")
        if right == RIGHTS[1]:
            axr.axhline(0, color="k", lw=0.6, alpha=0.5)
        axr.set_xlabel(v.s_label)
        axr.set_ylabel((f"Ic ({cu})" if right == RIGHTS[0] else f"Ic − 包絡 ({cu})"))
        axr.set_title("擷取出來的 Ic(B)" if right == RIGHTS[0] else "振盪（Ic − 包絡）", fontsize=10)
        if curves:
            axr.legend(fontsize=7)
    head = [f"描邊：{p.get('edge_method', METHODS[0])}；超導才描 (R_n − R_s)/R_n ≥ {float(p.get('edge_min_step') or 0):g}；"
            f"往兩邊追 ±{int(p.get('edge_track') or 0)} 點；拿掉突出的點 ±{int(p.get('edge_despike') or 0)} 列",
            f"包絡：沿 {sym} 高斯平滑，寬 {w:.4g}（{v.s_label.rsplit('(', 1)[-1].rstrip(')') if '(' in v.s_label else ''}）"]
    if ex["note"]:
        head.append("ⓘ " + ex["note"])
    if v.note:
        head.append(v.note)
    rows = []
    envs = {k: c[1] for k, c in curves.items()}
    for j in range(len(x)):
        def g(a):
            return "" if a is None or not np.isfinite(a[j]) else f"{a[j]:.6g}"
        rows.append([f"{x[j]:.6g}", g(ex["p"] if want_p else None), g(envs.get("p")),
                     g(ex["p"] - envs["p"] if "p" in envs else None), FLAG_TEXT.get(int(ex["fp"][j]), "") if want_p else "",
                     g(ex["n"] if want_n else None), g(envs.get("n")),
                     g(ex["n"] - envs["n"] if "n" in envs else None), FLAG_TEXT.get(int(ex["fn"][j]), "") if want_n else ""])
    export = {"ic_edges": ([v.s_label, "Ic+ (A)", "包絡+ (A)", "振盪+ (A)", "I>0 註記",
                            "Ic- (A)", "包絡- (A)", "振盪- (A)", "I<0 註記"], rows)}
    actions = [("→ 好幾個 Vg 疊在一起（多筆 Ic(B) 疊圖，同樣的描邊）",
                lambda app: app._guide().goto_feature(app, OVERLAY_NAME))]
    file_cards = [(f"run {it.info.run_id} {k}", t) for k, t in cards]
    return Result(text="\n".join(head + lines), cards=cards, export=export, actions=actions, file_cards=file_cards,
                  hint="實線 = 描到的邊界、虛線 = 包絡；描得不好：調參數區「▪ 描邊」（❔ 有一步一步的說明）")
