"""1D 分析共用工具：排版、微分、文字參數解析。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import numpy as np

from ..core import gapless as GL
from ..core import stylekey as SK
from ..core.common import clean_sort, derivative, word_ink
from ..core.measurement import si_scale, derivative_unit, deriv_symbol, deriv_times, PREFIX_CHOICES

LAYOUTS = ["疊圖", "分開（子圖）"]
STYLES = ["線", "點", "線+點"]
METHODS = ["相鄰點差分", "Savitzky-Golay 平滑微分"]
PREFIXES = PREFIX_CHOICES
SWEEP_MODES = ["兩者（回程虛線）", "只看去程", "只看回程", "不分（原本的畫法）"]
SWEEP_TIP = ("來回掃描（例如 0 → +1 → −1 → 0 mA）時分開畫：去程 = 和第一段同方向（實線），"
             "回程 = 反方向（虛線，同一個顏色），遲滯一眼就看得出來。微分也是每一段分開算，"
             "不會把去程、回程平均在一起。單向掃描的資料不受影響。")


# ---------------------------------------------------------------------------
# 去程 / 回程
# ---------------------------------------------------------------------------
def sweep_legs(x):
    """把一次量測依折返點切成幾段。回傳 [(起點, 終點(不含), 是否去程)]；去程 = 和第一段同方向。
    折返點同時屬於前後兩段（畫出來線是連起來的）。"""
    x = np.asarray(x, float)
    n = len(x)
    if n < 3:
        return [(0, n, True)]
    fin = x[np.isfinite(x)]
    span = float(fin.max() - fin.min()) if fin.size else 0.0
    if span == 0:
        return [(0, n, True)]
    d = np.diff(x)
    sg = np.sign(np.where(np.isfinite(d) & (np.abs(d) > 1e-9 * span), d, 0))
    nz = np.flatnonzero(sg)
    if not nz.size:
        return [(0, n, True)]
    for i in range(len(sg)):                       # 停在同一點的步：沿用前一步的方向
        if sg[i] == 0:
            sg[i] = sg[i - 1] if i else sg[nz[0]]
    first = sg[0]
    legs, start = [], 0
    for i in range(1, len(sg)):
        if sg[i] != sg[i - 1]:
            legs.append((start, i + 1, sg[start] == first))
            start = i
    legs.append((start, n, sg[start] == first))
    return legs


def _join(parts):
    """把好幾段接成一條線，中間用 NaN 斷開（matplotlib 不會把斷點連起來）。"""
    xs, ys = [], []
    for k, (a, b) in enumerate(parts):
        if k:
            xs.append([np.nan])
            ys.append([np.nan])
        xs.append(a)
        ys.append(b)
    if not xs:
        return np.array([]), np.array([])
    return np.concatenate(xs), np.concatenate(ys)


def split_sweep(x, y, mode):
    """依「去程 / 回程」設定分開。回傳 (去程 x, 去程 y, 回程 x, 回程 y)，每段之間用 NaN 斷開。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if mode == SWEEP_MODES[3] or mode not in SWEEP_MODES:
        return x, y, np.array([]), np.array([])
    legs = sweep_legs(x)
    fwd = [(x[a:b], y[a:b]) for a, b, f in legs if f] if mode != SWEEP_MODES[2] else []
    back = [(x[a:b], y[a:b]) for a, b, f in legs if not f] if mode != SWEEP_MODES[1] else []
    return (*_join(fwd), *_join(back))


def contrast_color(color, a="#f2a541", b="#2563eb"):
    """只有一筆、兩條線疊在同一張時，第二條線的顏色：預設橘色；第一條已經是橘色系就用藍色。"""
    try:
        from matplotlib.colors import to_rgb
        r1, r2 = np.array(to_rgb(color)), np.array(to_rgb(a))
        return b if np.abs(r1 - r2).sum() < 0.6 else a
    except Exception:
        return a


def jump_gaps(x, factor=8.0, frac=0.005, win=15):
    """相鄰兩點的 x 差很多的位置 i（i 和 i+1 之間）：電流偏壓下電壓跳躍（switching / retrapping），中間沒有量到的點。
    v2.73.0：和「附近 win 點的點距中位數」比（斜率不一樣的地方不會被當成跳躍；雜訊大時 30 μV 的小跳躍也抓得到）：
    門檻 = max(factor × 附近的點距, frac × 整個範圍)。NaN（去程 / 回程的斷點）不算。"""
    x = np.asarray(x, float)
    if len(x) < 4:
        return np.array([], int)
    dx = np.abs(np.diff(x))
    ok = np.isfinite(dx)
    pos = dx[ok & (dx > 0)]
    if not len(pos):
        return np.array([], int)
    fin = x[np.isfinite(x)]
    med_all = float(np.median(pos))
    from scipy.ndimage import median_filter
    loc = median_filter(np.where(ok, dx, med_all), size=min(win, len(dx)) | 1, mode="nearest")
    thr = np.maximum(factor * loc, frac * float(fin.max() - fin.min()))
    thr = np.maximum(thr, 2.0 * med_all)              # 點距本來就很小的那一段（超導段）：不是每一點都算跳躍
    return np.flatnonzero(ok & (dx > thr))


def break_jumps(x, y, gaps=None):
    """在 jump_gaps 的位置插 NaN（線不會把跳過去的兩點連起來，看起來像平的一段）。回傳 (x, y, 斷了幾處)。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    g = jump_gaps(x) if gaps is None else np.asarray(gaps, int)
    if not len(g):
        return x, y, 0
    return np.insert(x, g + 1, np.nan), np.insert(y, g + 1, np.nan), len(g)


JUMP_NOTE = ("I–V 斷開的地方 = 電壓在那個電流跳過去（switching / retrapping；原本的 V 對 I 圖是垂直的一段），"
             "中間沒有量到的點，所以不畫線；dV/dI 在那一段也沒有資料")


def plot_sweep(ax, fx, fy, bx, by, color, label, lw=1.3, rid=None, **kw):
    """畫去程（實線）和回程（虛線）；圖例只出現一次，滑鼠讀值、標亮都算同一筆。rid：哪一筆（自己移除的點，線直接接到下一點；v2.216.0）。"""
    out = []
    first = True
    for xs, ys, back in ((fx, fy, False), (bx, by, True)):
        if not len(xs):
            continue
        xs, ys = GL.curve(rid, xs, ys)
        style = dict(kw)
        if back and style.get("ls", "-") not in ("none", "None", ""):
            style["ls"] = "--"
        ln, = ax.plot(xs, ys, color=color, lw=lw, label=label if first else f"_{label}（回程）", **style)
        ln.lta_owner_label = label
        ln.lta_back = back
        out.append(ln)
        first = False
    return out


# ---------------------------------------------------------------------------
# 「⌫ 修 noise」：圖上每一個原始點的位置（v2.72.0）
# ---------------------------------------------------------------------------
SPIKE_X = dict(marker="x", color="#dc2626", ms=6.5, mew=1.4, ls="none", gid="nohover", zorder=18)
SHOW_REMOVED = {"on": False}          # 拿掉的點要不要畫紅 ×（v2.204.0，使用者 2026-12-30「移除完後不用顯示 ❌，只需要能復原」）：平常不畫；「⌫ 修 noise」按右鍵可以打開


def crossed(ax, x, y, label=None):
    """刪掉的點：平常什麼都不畫（連縱軸範圍也不受影響）；打開「顯示拿掉的點」才畫紅 ×。"""
    if SHOW_REMOVED["on"]:
        ax.plot(x, y, "x", ms=5, mew=1.4, color="#ef4444", ls="none", gid="nohover", label=label)




def mark_removed(ax, x, y):
    """移除的原始點：打開「顯示拿掉的點」才畫紅 ×；平常不畫（藏起來的 × 也會把縱軸撐大，所以是真的不畫）。"""
    if not SHOW_REMOVED["on"]:
        return None
    ln, = ax.plot(x, y, **SPIKE_X)
    ln.lta_spike_mark = True
    return ln


def add_erasable(ax, run_id, channel, xs, ys, idx):
    """這張座標軸上，這一筆這個量測值每一個原始點畫在哪裡（xs, ys 是圖上的座標；idx = 原始資料的第幾點）。
    「⌫ 修 noise」點一下 / 框選就用這份找最近的原始點；移除的點也要在這裡（畫紅 × 的位置），才點得回來。"""
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    idx = np.asarray(idx, int)
    ok = np.isfinite(xs) & np.isfinite(ys)
    if not ok.any():
        return
    lst = ax.__dict__.setdefault("_lta_erase", [])
    lst.append((int(run_id), str(channel), xs[ok], ys[ok], idx[ok]))


def erasable_of(fig):
    """[(ax, run_id, 通道, xs, ys, idx)]：這張圖上可以用橡皮擦的點。"""
    out = []
    for ax in getattr(fig, "axes", []) or []:
        for e in ax.__dict__.get("_lta_erase", []) or []:
            out.append((ax,) + tuple(e))
    return out


def _fill_index_gaps(y, gone):
    """移除的點（NaN）用前後的點內插補上（紅 × 畫在線上）。"""
    y = np.asarray(y, float).copy()
    k = np.arange(len(y))
    ok = np.isfinite(y)
    if ok.sum() >= 2 and len(gone):
        y[gone] = np.interp(gone, k[ok], y[ok])
    return y


def erasable_curve(ax, it, c, sx, sy, off=0.0, sweep=None, x_plot=None):
    """曲線類的圖：把這一筆每一個原始點交給橡皮擦、移除的點畫紅 ×（沒做資料處理 → × 畫在原本的位置；有 → 畫在線上）。
    x_plot：橫軸不是掃描的量時（例如 V），每一點在圖上的 x（SI）。資料處理改了點數 → 對不回原始的點，不做。"""
    from ..core import spikes as SP
    try:
        raw = it.ds.curve(it.measured)
    except Exception:
        return
    n = len(c.x.values)
    less = len(raw.y.values) - n                              # 處理裡的微分：每微一次少一點
    if not 0 <= less <= sum(st.get("key") == "deriv" for st in it.steps or []) or n == 0:
        return
    ch = raw.y.name
    xv = np.asarray(c.x.values if x_plot is None else x_plot, float)
    along, line = c.x.values, np.asarray(c.y.values, float)
    if less:                                                  # 微分的點在兩點中間 → 原始的第 i 點放在它前後兩點的中間（v2.204.0）；點那裡拿掉的才是跳掉的那一點
        ok = np.isfinite(line)
        if ok.sum() < 2:
            return
        at = np.arange(n + less) - 0.5 * less
        n, along = n + less, raw.x.values
        xv, line = np.interp(at, np.arange(len(xv)), xv), np.interp(at, np.flatnonzero(ok), line[ok])
    idx_f = np.arange(n, dtype=float)
    _fx, fi, _bx, bi = split_sweep(along, idx_f, sweep or SWEEP_MODES[3])
    shown = np.concatenate([fi, bi])
    shown = np.unique(shown[np.isfinite(shown)].astype(int))
    gone = np.array(sorted(i for i in SP.removed(it.run_id, ch) if 0 <= i < n), int)
    y = line.copy()
    if len(gone):
        y = np.where(np.isin(np.arange(n), gone), np.asarray(raw.y.values, float), y) if not it.steps \
            else _fill_index_gaps(y, gone)
    add_erasable(ax, it.run_id, ch, xv[shown] / sx, y[shown] / sy + off, shown)
    g = gone[np.isin(gone, shown)] if len(gone) else gone
    if len(g):
        mark_removed(ax, xv[g] / sx, y[g] / sy + off)


def erasable_on_line(ax, it, c, xs_raw, fx, fy, bx=(), by=(), sx=1.0, sweep=None):
    """微分類的圖（線的點不是原始的點）：原始的第 i 點放在 x = xs_raw[i]（SI）、y = 同一段（去程 / 回程）的線在那裡的值；
    移除的點畫紅 ×。fx, fy / bx, by：圖上的去程、回程線（已經縮放、平移過，可以有 NaN 斷開）。"""
    from ..core import spikes as SP
    try:
        raw = it.ds.curve(it.measured)
    except Exception:
        return
    n = len(c.x.values)
    if xs_raw is None:
        return
    xs_raw = np.asarray(xs_raw, float)
    if len(raw.y.values) != n or len(xs_raw) != n or n == 0:
        return
    gone = set(SP.removed(it.run_id, raw.y.name))
    _a, fi, _b, bi = split_sweep(c.x.values, np.arange(n, dtype=float), sweep or SWEEP_MODES[3])
    if not len(bx):                                   # 只有一條線（不分去程回程）：全部的點都對到這條
        fi = np.concatenate([fi, bi])
        bi = np.array([])
    for ids, lx, ly in ((fi, fx, fy), (bi, bx, by)):
        ids = np.asarray(ids, float)
        ids = np.unique(ids[np.isfinite(ids)].astype(int))
        lx, ly = np.asarray(lx, float), np.asarray(ly, float)
        ok = np.isfinite(lx) & np.isfinite(ly)
        if not len(ids) or ok.sum() < 2:
            continue
        o = np.argsort(lx[ok])
        xp = xs_raw[ids] / sx
        yp = np.interp(xp, lx[ok][o], ly[ok][o], left=np.nan, right=np.nan)
        add_erasable(ax, it.run_id, raw.y.name, xp, yp, ids)
        m = np.array([i in gone for i in ids], bool) & np.isfinite(xp) & np.isfinite(yp)
        if m.any():
            mark_removed(ax, xp[m], yp[m])


# ---------------------------------------------------------------------------
# 取資料
# ---------------------------------------------------------------------------
def set_aside(ax, x, y, sx=1.0, sy=1.0, owner=None):
    """單獨跳開的點（前後一樣高、只有這一兩點跳開）不拿來算：畫成空心灰點 → (那幾點改成 NaN 的 y, 幾點)（v2.207.0；和「電阻 R（直線擬合）」同一套 linefit.calm）。
    owner：圖例的哪一項（點那一項時一起藏）；圖例會寫空心是什麼（stylekey，v2.216.0）。"""
    from ..core import linefit as LF
    x, y = np.asarray(x, float), np.asarray(y, float)
    k = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
    out = k[~LF.calm(x[k], y[k])]
    if not len(out):
        return y, 0
    if ax is not None:
        SK.note(ax.plot(x[out] / sx, y[out] / sy, "o", ms=4, mfc="none", mec="0.6", mew=0.8, gid="nohover", label="_nolegend_")[0], SK.ASIDE, owner)
    y = y.copy()
    y[out] = np.nan
    return y, len(out)


def curves_of(items):
    """取所有 item 的 Curve，並確認量測方式一致（疊圖時單位才有意義）。"""
    curves = [it.curve() for it in items]
    kinds = {(c.x.unit, c.y.unit) for c in curves}
    if len(kinds) > 1:
        raise ValueError("選取的資料量測方式不同（例如同時有 I→V 與 V→I），請分開分析")
    return curves


def axis_scale(axes, choice="自動"):
    """多條曲線共用的縮放：回傳 (除數, 軸標籤)。axes 是 Axis 的 list。"""
    vals = np.concatenate([a.values for a in axes]) if axes else np.array([])
    p, u = si_scale(vals, axes[0].unit, choice, name=getattr(axes[0], "name", None))
    sym = axes[0].sym
    return p, (f"{sym} ({u})" if u else sym)


# ---------------------------------------------------------------------------
# 微分
# ---------------------------------------------------------------------------
def compute_derivative(x, y, method=METHODS[0], window=11, order=3, merge=True):
    """dy/dx。回傳 (每兩點的中間, dy/dx)，單位與輸入相同（SI）；平滑微分先內插到等間距。"""
    x, y = clean_sort(x, y, merge)
    if len(x) < 3:
        return np.array([]), np.array([])
    if method == METHODS[0]:
        return derivative(x, y)
    step = np.median(np.diff(x))
    grid = np.arange(x[0], x[-1] + step / 2, step)
    yg = np.interp(grid, x, y)
    w = int(window) + (int(window) % 2 == 0)
    w = max(w, order + 2 + (order % 2 == 0))
    w = min(w, len(grid) - (1 - len(grid) % 2))
    if w <= order:
        return derivative(x, y)
    from ..core.edgesmooth import slopes                    # v2.204.0（建議 6）：一格就跳上去的地方還是一格寬，折角旁邊沒有假的尖角
    return 0.5 * (grid[1:] + grid[:-1]), slopes(yg, w, int(order)) / step


def plain_derivative(x, y, p):
    """整條用同一個視窗的微分（跳變也抹）：平滑最多會把峰抹多寬（半高寬的分辨率用）。"""
    if p["method"] == METHODS[0]:
        return derivative(x, y)
    from ..core.edgesmooth import plain_slopes
    x, w, order = np.asarray(x, float), int(p["window"]), int(p["order"])
    w = max(w + (w % 2 == 0), order + 2 + (order % 2 == 0))
    return 0.5 * (x[1:] + x[:-1]), plain_slopes(y, w, order) / float(x[1] - x[0])


D_ORDERS = ["一次微分", "二次微分"]
D_ORDER_TIP = ("一次 = dV/dI（4 點：給 I 量 V）或 dI/dV（2 點：給 V 量 I）、轉移曲線是 dI/dV_g；"
               "二次 = d²V/dI²、d²I/dV²、d²I/dV_g²：台階、轉折變成尖峰，比較好找，但雜訊會放大（建議用 Savitzky-Golay）")


def deriv_unit(num_unit, den_unit, order=1):
    for _ in range(max(1, int(order))):
        num_unit = derivative_unit(num_unit, den_unit)
    return num_unit


def pre_order(axis):
    """量測值已經是幾次微分（lock-in 量到的 dV/dI = 1；pipeline 的 lock-in 步驟）。"""
    return int(getattr(axis, "d_order", 0) or 0)


def base_of(axis):
    """(符號, 單位)：lock-in 的 dV/dI → 原本的 V（算微分的名稱、單位用）。"""
    if pre_order(axis):
        return (axis.d_base_sym or axis.sym), (axis.d_base_unit or axis.unit)
    return axis.sym, axis.unit


def total_order(axis, order=1):
    """要 order 次微分時，結果是「原本的量」的幾次：lock-in 的 dV/dI 已經一次，要一次就直接用它；它又被微分過 → 至少兩次。"""
    return max(int(order), pre_order(axis))


def origin_of(axis):
    """(符號, 單位)：資料處理微分之前的那個量（V）；沒有微分過 = 自己。"""
    if int(getattr(axis, "times", 0) or 0):
        return axis.of_sym or axis.sym, axis.of_unit or axis.unit
    return axis.sym, axis.unit


def derivative_name(c, inverse=False, order=1):
    """(符號, SI 單位)：dV/dI、Ω；倒數 → dI/dV、S；已經是 dV/dI 的再微分 → d²V/dI²、Ω/A（v2.165.0）。"""
    if inverse:
        (nsym, nunit), (dsym, dunit) = (c.x.sym, c.x.unit), origin_of(c.y)
    else:
        (nsym, nunit), (dsym, dunit), order = base_of(c.y), (c.x.sym, c.x.unit), total_order(c.y, order)
    return deriv_symbol(nsym, dsym, order), deriv_unit(nunit, dunit, order)


def derivative_label(c, inverse=False, log=False, unit_text=None, order=1):
    """例如 '$dV/dI$ (Ω)'、'$dI/dV$ (μS)'、'$d^{2}I/dV_{g}^{2}$ (nS/V)'、'log₁₀($dV/dI$ [Ω])'
    lock-in 的 dV/dI（已經微分過一次）：order 一樣是對原本的量 V 的次數。"""
    name, base = derivative_name(c, inverse, order)
    unit = unit_text or base
    if log:                                         # 二次以上有正有負：取絕對值
        return f"log$_{{10}}$(|{name}| [{base}])" if deriv_times(name) >= 2 else f"log$_{{10}}$({name} [{base}])"
    return f"{name} ({unit})" if unit else name


# ---------------------------------------------------------------------------
# 排版
# ---------------------------------------------------------------------------
TWIN_MULTI = ["每筆一張小圖", "全部疊在同一張"]


TW_PLACE = ["曲線放下面、微分放上面（不重疊）", "疊在一起：0 對齊", "疊在一起：各自滿版"]   # v2.73.0（使用者 17:18「把 IV 往下移」）
TW_SMOOTH = ["不平滑（原始的微分，整條都畫）", "原始的 + 平滑的（粗線）", "只畫平滑的"]   # v2.73.0：預設不平滑（使用者 17:12）


def deriv_noisy(d):
    """微分的雜訊比數值還大（相鄰點差分、點很密時常見）→ True。"""
    d = np.asarray(d, float)
    d = d[np.isfinite(d)]
    return len(d) > 20 and float(np.std(np.diff(d))) > 1.5 * abs(float(np.median(d)))


def smooth_window(n_points):
    """平滑微分用幾點：每一段點數的 1/60（11 ~ 401，單數）。"""
    w = int(max(11, min(401, int(n_points) // 60)))
    return w + (w % 2 == 0)


def want_smooth(p, ders=None):
    """這張疊圖要不要多畫平滑的微分：使用者自己選了才畫（v2.73.0 起預設不平滑，原始的微分整條都畫，不壓縮、不縮減）。"""
    mode = p.get("tw_smooth_mode", TW_SMOOTH[0])
    return mode in TW_SMOOTH[1:] and p.get("method") != METHODS[1]


def fit_ylim(ax, lines, pad=0.1):
    """Y 範圍照這幾條線（全部看得到，不切）；回傳其他線超出去的點數（給 clip_note）。"""
    ys = [np.asarray(ln.get_ydata(), float) for ln in lines]
    ys = np.concatenate([y[np.isfinite(y)] for y in ys]) if ys else np.array([])
    if len(ys) < 3:
        return 0
    lo, hi = float(ys.min()), float(ys.max())
    span = (hi - lo) or abs(hi) or 1.0
    lo, hi = lo - pad * span, hi + pad * span
    ax.set_ylim(lo, hi)
    n = 0
    for ln in ax.get_lines():
        if ln in lines or ln.get_gid() == "nohover":
            continue
        y = np.asarray(ln.get_ydata(), float)
        n += int(np.sum(np.isfinite(y) & ((y < lo) | (y > hi))))
    return n


def smooth_ylim(ax, p):
    """有平滑的微分（lta_smooth）：Y 範圍照它（完整看得到）；原本的微分大部分超出範圍（只剩一片雜訊）而且是「自動」→ 藏起來。
    回傳 None（這張沒有平滑的線）/ True（原本的藏起來了）/ False（兩條都畫）。"""
    sm = [l_ for l_ in ax.get_lines() if getattr(l_, "lta_smooth", False)]
    if not sm:
        return None
    raw = [l_ for l_ in ax.get_lines() if getattr(l_, "lta_raw_of_smooth", False)]
    if p.get("tw_smooth_mode", TW_SMOOTH[0]) == TW_SMOOTH[2]:     # 只畫平滑的：原始的藏起來，Y 範圍照平滑的
        for l_ in raw:
            l_.set_visible(False)
            l_.set_gid("nohover")
        fit_ylim(ax, sm)
        return True
    return False                                      # 兩條都畫：Y 範圍照原始的（整條都看得到）


def plot_smooth_over(ax, raw_lines, fx, fy, bx, by, color, label, w, owner):
    """原始的微分照畫（細、半透明，還在圖例）；再畫一條平滑的（粗）。回傳平滑的那幾條線。"""
    for l_ in raw_lines:
        l_.set_alpha(0.45)
        l_.set_linewidth(0.7)
        l_.lta_owner_label = owner
        l_.lta_raw_of_smooth = True
    sm = plot_sweep(ax, fx, fy, bx, by, color, f"{label}（微分 平滑 {w} 點）", lw=1.5, zorder=4)
    for l_ in sm:
        l_.lta_owner_label = owner
        l_.lta_smooth = True
    return sm


def clip_note(ax, n, what="點"):
    """圖的左上角小字：有幾點超出 Y 範圍（不會以為整條都畫出來了）。"""
    if n > 0:
        ax.text(0.01, 0.99, f"↕ {n} 個{what}超出 Y 範圍", transform=ax.transAxes, ha="left", va="top", fontsize=7.5,
                color="0.4", gid="nohover", zorder=30)


def _twin_params():
    from ..core.registry import P
    return [
        P("tw_multi", "好幾筆時", TWIN_MULTI[0], TWIN_MULTI,
          tip="每筆一張小圖（左右軸各自，溫度多時不會擠在一起）或全部疊在同一張"),
        P("tw_place", "曲線和微分怎麼放", TW_PLACE[0], TW_PLACE,
          tip="預設：微分在上半部、曲線往下移到下半部（兩條都完整、不重疊，原始的資料都看得到）；"
              "也可以疊在一起（左右兩個 Y 軸的 0 對齊），或各自佔滿整個高度"),
        P("tw_clip", "微分的 Y 範圍切掉零星的跳點", False,
          tip="預設不切：微分整條都看得到（最高的峰也在）。勾了 = Y 範圍照 0.5 %–99.5 % 的資料定，零星的跳點超出去（左上角寫幾點）"),
        P("tw_split", "微分佔的高度（0.2–0.8；圖上拖曳中間的虛線也可以）", 0.52,
          active=lambda p: p.get("tw_place", TW_PLACE[0]) == TW_PLACE[0], needs="「曲線和微分怎麼放」選「曲線放下面、微分放上面」",
          tip="微分在上面佔多少高度，曲線佔剩下的；在圖上按住中間那條淡淡的虛線上下拖也可以改"),
        P("tw_smooth_mode", "微分要不要平滑", TW_SMOOTH[0], TW_SMOOTH, raw=TW_SMOOTH[0], tag="微分平滑",
          tip="預設不平滑：畫原始的微分，峰的高度、形狀都不變。雜訊很大想看趨勢時選「原始的 + 平滑的」（多一條 Savitzky-Golay "
              "平滑過的粗線，原始的還在）或「只畫平滑的」。和雜訊差不多高的窄峰會變矮、變寬。只影響這張圖，參數的「微分方法」不變"),
    ]


TWIN_PARAMS = _twin_params()


def twin_axes(fig, n, per_run=True):
    """疊圖（左右兩個 Y 軸）的座標軸：回傳 (每筆對應的 (左軸, 右軸) 或 None, 用到的那幾組)。
    好幾筆而且 per_run → 每筆一張小圖（3 筆以內一欄、再多兩欄，最多 12 張）；不然全部疊在同一組。"""
    if n <= 1 or not per_run:
        a = fig.add_subplot(111)
        pair = (a, a.twinx())
        return [pair] * n, [pair]
    n_show = min(n, 12)
    nc = 1 if n_show <= 3 else 2
    nr = int(np.ceil(n_show / nc))
    axes = fig.subplots(nr, nc, squeeze=False, sharex=True)
    flat = list(axes.ravel())
    for ax in flat[n_show:]:
        ax.axis("off")
    pairs = [(ax, ax.twinx()) for ax in flat[:n_show]]
    return pairs + [None] * (n - n_show), pairs


def robust_ylim(ax, lines=None, lo_q=0.5, hi_q=99.5, pad=0.08):
    """Y 範圍照資料的 lo_q–hi_q 百分位（零星的跳點不會把範圍撐大）。回傳有沒有改。"""
    ys = []
    for ln in (lines if lines is not None else ax.get_lines()):
        if getattr(ln, "get_gid", lambda: None)() == "nohover":
            continue
        y = np.asarray(ln.get_ydata(), float)
        ys.append(y[np.isfinite(y)])
    ys = np.concatenate(ys) if ys else np.array([])
    if len(ys) < 20:
        return False
    lo, hi = np.percentile(ys, [lo_q, hi_q])
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return False
    span = hi - lo
    if np.nanmax(ys) - np.nanmin(ys) < 1.3 * span:   # 沒有明顯的跳點：照原本的
        return False
    lo, hi = lo - pad * span, hi + pad * span
    ax.set_ylim(lo, hi)
    n = int(np.sum((ys < lo) | (ys > hi)))
    clip_note(ax, n)                                  # v2.72.0：超出去的點數寫在左上角
    return n or True


def style_twin(axl, axr, cl, cr):
    """左右兩個 Y 軸的字和刻度用各自那條線的顏色（一眼看出哪條線看哪一邊）；淺的顏色，字調深到看得清楚。"""
    for ax, c, side in ((axl, cl, "left"), (axr, cr, "right")):
        try:
            ink = word_ink(c, ax)
            ax.yaxis.label.set_color(ink)
            ax.tick_params(axis="y", color=c, labelcolor=ink)
            ax.spines[side].set_color(c)
        except Exception:
            _swallowed()


def _data_range(ax):
    ys = [np.asarray(ln.get_ydata(), float) for ln in ax.get_lines()
          if ln.get_gid() != "nohover" and ln.get_visible()]
    ys = np.concatenate([y[np.isfinite(y)] for y in ys]) if ys else np.array([])
    return (float(ys.min()), float(ys.max())) if len(ys) else (np.nan, np.nan)


SPLIT_RANGE = (0.2, 0.8)


def split_of(p):
    """微分佔的高度（0.2–0.8；參數 tw_split，可以在圖上拖曳分界改）。"""
    try:
        v = float(p.get("tw_split", 0.52))
    except (TypeError, ValueError):
        v = 0.52
    return float(np.clip(v if np.isfinite(v) else 0.52, *SPLIT_RANGE))


def split_y(top):
    """分界線在座標軸裡的高度（0 = 下、1 = 上）：微分的下緣和曲線的上緣中間。"""
    return 0.95 - top


def place_twin(axl, axr, p, top=None, bottom=None, gap=0.03):
    """疊圖的左軸（微分）、右軸（曲線）怎麼放（參數 tw_place）。預設：微分佔上面 top、曲線佔下面 bottom，中間留一點空，
    兩邊的資料全部看得到（不切、不壓扁）；分界畫一條淡淡的虛線，可以拖曳（v2.74.0，參數 tw_split）。回傳用了哪一種。"""
    mode = p.get("tw_place", TW_PLACE[0])
    top = split_of(p) if top is None else top
    bottom = (0.90 - top) if bottom is None else bottom
    if mode == TW_PLACE[1]:
        align_zero(axl, axr)
        return mode
    if mode == TW_PLACE[2]:
        return mode
    if p.get("tw_clip", False):
        a, b = axl.get_ylim()                         # 切掉零星跳點的範圍（robust_ylim 已經設好）
    else:
        a, b = _data_range(axl)
    c, d = _data_range(axr)
    if not all(np.isfinite(v) for v in (a, b, c, d)) or b <= a or d <= c:
        return mode
    sd = (b - a) / top                                # 左軸總高度：資料佔上面 top
    axl.set_ylim(b + gap * sd - sd, b + gap * sd)
    sc = (d - c) / bottom                             # 右軸總高度：資料佔下面 bottom
    axr.set_ylim(c - gap * sc, c - gap * sc + sc)
    yy = split_y(top)                                 # 分界：拖曳改兩邊的高度（gui/interact.SplitTool）
    ln, = axr.plot([0, 1], [yy, yy], transform=axr.transAxes, ls=(0, (4, 4)), lw=0.8, color="0.6", alpha=0.8,
                   gid="nohover", zorder=40)
    ln.lta_split = True
    t = axr.text(0.995, yy, "⇕ 拖曳", transform=axr.transAxes, ha="right", va="bottom", fontsize=7, color=word_ink("0.5", axr),
                 gid="nohover", zorder=40)
    t.lta_split_label = True
    return mode


def align_zero(axl, axr):
    """左右兩個 Y 軸的 0 放在同一條水平線（兩邊的資料都還看得到）。
    v2.73.0：有一邊的資料全部同號（例如 dV/dI 都是正的）→ 不對齊（對齊會讓那條線擠在一半的高度，使用者 17:12「壓縮到原始資料」）。"""
    for ax in (axl, axr):
        lo_, hi_ = _data_range(ax)
        tol_ = 0.02 * (hi_ - lo_) if np.isfinite(hi_ - lo_) else 0.0
        if np.isfinite(lo_) and (lo_ >= -tol_ or hi_ <= tol_):
            return False
    lims = []
    for ax in (axl, axr):
        lo, hi = ax.get_ylim()
        lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi <= lo:
            return False
        lims.append((lo, hi))
    fr = [-lo / (hi - lo) for lo, hi in lims]
    f = float(np.clip(max(fr), 0.05, 0.95))
    for ax, (lo, hi) in zip((axl, axr), lims):
        lo2 = min(lo, -f / (1 - f) * hi)
        hi2 = max(hi, -(1 - f) / f * lo)
        ax.set_ylim(lo2, hi2)
    return True


def make_axes(fig, n, layout, sharex=True):
    """疊圖 → 同一個 ax 重複 n 次；分開 → 子圖格子。回傳 (每筆對應的 ax, 用到的 ax)"""
    if layout == LAYOUTS[0] or n == 1:
        ax = fig.add_subplot(111)
        return [ax] * n, [ax]
    n_show = min(n, 25)
    nc = int(np.ceil(np.sqrt(n_show)))
    nr = int(np.ceil(n_show / nc))
    axes = fig.subplots(nr, nc, squeeze=False, sharex=sharex)
    flat = list(axes.ravel())
    for ax in flat[n_show:]:
        ax.axis("off")
    return flat[:n_show] + [None] * (n - n_show), flat[:n_show]


def empty_page(fig, text, more=""):
    """沒有東西可以畫：只寫原因和要選什麼資料，不畫空的 0–1 座標軸（v2.136.0；看起來像畫壞了）。"""
    fig.clear()
    ax = fig.add_subplot(111)
    ax._lta_message = True                                                  # 給人看的說明，不是圖：不用翻成英文（core/figtext.py 的測試）
    ax.set_axis_off()
    ax.text(0.5, 0.54, text, transform=ax.transAxes, ha="center", va="bottom", fontsize=12, color="0.35", gid="nohover")
    if more:
        ax.text(0.5, 0.48, more, transform=ax.transAxes, ha="center", va="top", fontsize=9, color=word_ink("0.5", ax), linespacing=1.6, gid="nohover")
    return ax


def style_kw(style):
    return {"線": dict(ls="-", marker=None), "點": dict(ls="none", marker=".", ms=3),
            "線+點": dict(ls="-", marker=".", ms=3)}[style]


def add_sweep_key(ax):
    """有分開畫去程 / 回程時，在圖例最後加上「實線：去程」「虛線：回程」。回傳有沒有加。"""
    kinds = {bool(getattr(ln, "lta_back", False)) for ln in ax.lines if hasattr(ln, "lta_back")}
    if True not in kinds:
        return False
    if False in kinds:
        ax.plot([], [], color="0.35", lw=1.3, ls="-", label="實線：去程")
    ax.plot([], [], color="0.35", lw=1.3, ls="--", label="虛線：回程")
    return True


LEGEND_BELOW_PX = 560          # v2.100.0：畫面上的圖比這個窄、筆數 ≥ 3 → 圖例放到圖下面（不佔寬度）


def dot(fig):
    """螢幕縮放幾倍（v2.169.0）：這裡的寬度、高度都是照 100 %（100 dpi）量的，螢幕縮放 200 % 時圖的 dpi 也是兩倍，同一個字佔兩倍的像素。
    以前直接拿像素比：4K 螢幕（200 %）上很窄的圖也當成很寬，圖例留在右邊、把圖擠扁。"""
    return max(float(fig.dpi) / 100.0, 0.1)


def legend_cost(fig, n, labels=()):
    """v2.102.0：圖例放右邊佔掉的寬度比例、放下面佔掉的高度比例（估計值）。"""
    w_px, h_px = fig.get_figwidth() * fig.dpi / dot(fig), fig.get_figheight() * fig.dpi / dot(fig)
    chars = max([len(str(t)) for t in labels] or [9])
    leg_w = chars * 6.5 + 34                                   # 一個字約 6.5 px（8 pt）＋線段
    rows = -(-n // min(n, 4))
    leg_h = rows * 15 + 6
    return leg_w / max(w_px, 1), leg_h / max(h_px, 1)


def legend_below(fig, n, labels=()):
    """只看主視窗的圖（fig._lta_gui；存圖用同一張，所以和畫面一樣）：窄的時候圖例放下面；fig._lta_legend = 設定 legend_place。
    自動時（v2.102.0）：放下面佔的高度比例比放右邊佔的寬度比例少才放下面（矮扁的圖、筆數多的照舊放右邊）。"""
    try:
        if not getattr(fig, "_lta_gui", False) or n < 3:
            return False
        if getattr(fig, "_lta_legend", "auto") == "right":
            return False
        cells = {_spec(a).get_geometry() for a in fig.axes
                 if _spec(a) is not None and getattr(a, "_colorbar_info", None) is None}
        if len(cells) > 1:                                    # 多張圖：放下面會擠到下一張的軸標籤，照舊放右邊
            return False
        if getattr(fig, "_lta_legend", "auto") == "below":
            return True
        if fig.get_figwidth() * fig.dpi >= LEGEND_BELOW_PX * dot(fig):
            return False
        right, below = legend_cost(fig, n, labels)
        return below < right
    except Exception:
        return False


def free_inner_legends(fig):
    """放在圖「裡面」的圖例不參與自動排版（v2.142.0）：圖例比圖寬時，自動排版會替它留位置，視窗窄就把圖擠成幾個像素寬。
    自己指定位置的（bbox_to_anchor：放右邊、放下面）照舊要留位置。回傳改了幾個。"""
    n = 0
    for ax in fig.axes:
        lg = ax.get_legend()
        if lg is not None and getattr(lg, "_bbox_to_anchor", None) is None and lg.get_in_layout():
            lg.set_in_layout(False)
            n += 1
    return n


_LOC = {1: (1, 1), 2: (0, 1), 3: (0, 0), 4: (1, 0), 5: (1, .5), 6: (0, .5), 7: (1, .5), 8: (.5, 0), 9: (.5, 1), 10: (.5, .5)}


def _legend_covers(ax, lg, w, h, code=None, renderer=None):
    """圖例蓋住幾成的資料點、或線（一格就跳上去的那一段沒有資料點，線照樣被蓋住；v2.225.0）；w、h = 圖例佔座標軸的比例。loc="best" 只保證「蓋得最少」，要看它實際放在哪裡（renderer）。
    蓋到標記（★、◆ 這種只有一兩點的）算 1（一定要移）。code = 換成放在這個角落來算。"""
    at = _LOC.get(getattr(lg, "_loc", getattr(lg, "_loc_real", 0)) if code is None else code)
    if at is not None:
        x0, y0 = at[0] * (1 - w), at[1] * (1 - h)
    elif renderer is not None and ax.bbox.width > 1 and ax.bbox.height > 1:
        e, b = lg.get_window_extent(renderer), ax.bbox
        x0, y0, w, h = (e.x0 - b.x0) / b.width, (e.y0 - b.y0) / b.height, e.width / b.width, e.height / b.height
    else:
        return 0.0
    tot = hit = 0
    mark, path, under = False, 0.0, 0.0                                      # 線一共多長、被蓋住多長（座標軸的寬、高各算 1）
    for ln in ax.lines:
        if not ln.get_visible() or ln.get_transform() is not ax.transData:
            continue
        q = (ax.transData - ax.transAxes).transform(np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
        q = q[np.isfinite(q).all(axis=1)]
        few = len(q) <= 2
        if not few and str(ln.get_linestyle()) not in ("None", "", " "):
            long, part = _under(q, x0, y0, w, h)
            path, under = path + long, under + part
        q = q[(q >= 0).all(axis=1) & (q <= 1).all(axis=1)]
        n = int(((q[:, 0] >= x0) & (q[:, 0] <= x0 + w) & (q[:, 1] >= y0) & (q[:, 1] <= y0 + h)).sum())
        mark = mark or bool(few and n and str(ln.get_marker()) not in ("None", "", " "))
        tot += len(q)
        hit += n
    for co in ax.collections:                                                # 用 scatter 畫的點
        if not co.get_visible() or not hasattr(co, "get_offsets") or type(co).__name__ != "PathCollection":
            continue
        q = np.asarray(np.ma.filled(np.ma.asarray(co.get_offsets(), float), np.nan), float).reshape(-1, 2)
        q = (co.get_offset_transform() - ax.transAxes).transform(q) if hasattr(co, "get_offset_transform") else (ax.transData - ax.transAxes).transform(q)
        q = q[np.isfinite(q).all(axis=1)]
        q = q[(q >= 0).all(axis=1) & (q <= 1).all(axis=1)]
        n = int(((q[:, 0] >= x0) & (q[:, 0] <= x0 + w) & (q[:, 1] >= y0) & (q[:, 1] <= y0 + h)).sum())
        mark = mark or bool(n and len(q) <= 2)
        tot += len(q)
        hit += n
    return 1.0 if mark else max(hit / tot if tot else 0.0, under / min(path, 4.0) if path > 0 else 0.0)      # 抖得很密的線很長：被穿過一次也要看得出來


def _under(q, x0, y0, w, h):
    """一條線（座標軸的比例）→ (在圖裡面多長, 被那一塊蓋住多長)。沿著線走，不是只看量到的點。"""
    d = np.hypot(*np.diff(q, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(d)])
    if not s[-1] > 0:
        return 0.0, 0.0
    n = int(np.clip(s[-1] / 0.01, 50, 6000))
    at = np.linspace(0, s[-1], n)
    x, y = (np.interp(at, s, q[:, k]) for k in (0, 1))
    on = (x >= 0) & (x <= 1) & (y >= 0) & (y <= 1)
    got = on & (x >= x0) & (x <= x0 + w) & (y >= y0) & (y <= y0 + h)
    return float(on.sum()) * s[-1] / n, float(got.sum()) * s[-1] / n


def _free_corner(ax, lg, w, h):
    """蓋到資料的圖例：四個角落、上下中間有沒有完全空的 → 位置代碼；都沒有 → None（v2.146.0）。"""
    for code in (1, 2, 4, 3, 9, 8):
        if _legend_covers(ax, lg, w, h, code) == 0:
            return code
    return None


def _spec(ax):
    """matplotlib 3.5（量測電腦）的色條座標軸沒有 get_subplotspec。"""
    f = getattr(ax, "get_subplotspec", None)
    return f() if f is not None else None


def tidy_legends(fig, renderer, skip=(), drawn=False, low=()):
    """圖例擋到東西就換到空的角落（v2.146.0），沒有空的就移到圖下面（v2.144.0；每次重新排版前）：放在圖裡面的，蓋住資料點（多於 0.75 %）、或佔座標軸 20 % 以上（色圖 10 %）；
    放在圖右邊的，比整張圖的 42 % 還寬（圖會被擠掉、字被切掉）。其他的不動；skip = 使用者自己拖過位置的座標軸。
    drawn=True：已經排好、畫過了，用座標軸真正的大小再看一次（第一次畫之前只能用估的）。low = 上一張同樣的圖最後放在圖下面的座標軸：直接放下面，
    不要先畫在裡面、半秒後又跳下去（v2.168.0）。回傳移了幾個。"""
    W, H = (float(v) for v in fig.bbox.size)
    n = 0
    for ax in list(fig.axes):
        lg = ax.get_legend()
        sp = _spec(ax)
        if lg is None or sp is None or ax in skip or not (ax.get_visible() and lg.get_visible()) or getattr(lg, "_lta_under", False) \
                or getattr(ax, "name", "") == "3d":
            continue
        cell = sp.get_position(fig)                                          # 排版前的大小：分到的那一格扣掉刻度、標籤
        if ax in low:
            n += _legend_down(ax, lg, min(cell.width / 0.8, 1.0))
            continue
        ax.get_xlim(), ax.get_ylim()                                         # matplotlib 等到要用才算自動範圍：不先問，還沒畫過的圖會用 0～1 去算
        e = lg.get_window_extent(renderer)
        k = dot(fig)
        aw, ah = max(cell.width * W / 0.8 - 75 * k, 60.0 * k), max(cell.height * H / 0.8 - 55 * k, 50.0 * k)
        if drawn and ax.bbox.width > 1 and ax.bbox.height > 1:
            aw, ah = float(ax.bbox.width), float(ax.bbox.height)
        if getattr(lg, "_bbox_to_anchor", None) is not None:
            at = lg.get_bbox_to_anchor().transformed(ax.transAxes.inverted())
            bad = at.x0 >= 0.99 and e.width > 0.42 * W
        else:
            pad = float(fig.dpi) * 5 / 72                                    # 圖例離邊框的空隙，加一點點不要貼著資料
            w, h = min((e.width + pad) / aw, 1.0), min((e.height + pad) / ah, 1.0)
            big = w * h > (0.10 if ax.images or ax.collections else 0.20)
            cov = _legend_covers(ax, lg, w, h, renderer=renderer)
            if cov > 0.0075 and not big:                                          # 先換到空的角落（不佔圖的高度），沒有空的才放到圖下面
                code = _free_corner(ax, lg, w, h)
                if code is not None:
                    lg._set_loc(code)
                    n += 1
                    continue
            bad = big or cov > 0.0075                                             # v2.205.0：以前 5 % 以內的留在原地（25 條的圖蓋住 189 點）
        if bad:
            share = min(cell.width / 0.8, 1.0)
            n += _legend_down(ax, lg, share)
    return n


def settle_legends(fig):
    """不在視窗裡的圖（匯出的程式碼、`lta.api.plot`，v2.205.0）：圖例擋到資料就移開，和視窗裡一樣。畫一次才知道座標軸真正多大。"""
    get = getattr(getattr(fig, "canvas", None), "get_renderer", None)
    if get is None or all(ax.get_legend() is None for ax in fig.axes):
        return 0
    n = tidy_legends(fig, get())
    fig.canvas.draw()
    return n + tidy_legends(fig, get(), drawn=True)


def tidy_ylabels(fig, renderer):
    """上下疊了很多張、每張的 Y 軸名稱一樣又比那張圖還高：名稱會一個疊一個 → 只留中間那張的（v2.144.0）。左、右軸分開算。回傳收起幾個。"""
    from matplotlib import rcParams
    H, groups, n = float(fig.bbox.height), {}, 0
    for ax in fig.axes:                                                      # 上次收起來的先放回去：視窗變大、換了排法，可能就放得下了（v2.218.0：以前一收就不見了）
        was = ax.yaxis.label.__dict__.pop("_lta_tidied", None)
        if was is not None:
            ax.yaxis.label.set_visible(True)
            ax.yaxis.label.set_color(was)
    for ax in fig.axes:
        sp = _spec(ax)
        t = ax.yaxis.label
        if sp is None or not ax.get_visible() or not t.get_visible() or not t.get_text() or getattr(ax, "_colorbar", None) is not None:
            continue
        pos = sp.get_position(fig)
        groups.setdefault((round(pos.x0, 3), ax.yaxis.get_label_position(), t.get_text()), []).append((-pos.y0, pos.height * H, ax))
    for rows in groups.values():
        rows.sort(key=lambda r: r[0])
        if len(rows) < 3 or max(r[2].yaxis.label.get_window_extent(renderer).height for r in rows) <= 0.95 * min(r[1] for r in rows):
            continue
        for k, (_y, _h, ax) in enumerate(rows):
            ax.yaxis.label._lta_tidied = ax.yaxis.label.get_color()
            if k == len(rows) // 2:
                ax.yaxis.label.set_color(rcParams["axes.labelcolor"])        # 代表每一張：不用某一筆的顏色（深色版面要跟著變亮，以前固定深灰，看不見）
            else:
                ax.yaxis.label.set_visible(False)
                n += 1
    return n


def _legend_down(ax, lg, share):
    """同一個圖例（項目、改過的名字、藏起來的樣子都照舊）換到 X 軸標籤下面。"""
    old = lg.get_texts()
    hs, labs = ax.get_legend_handles_labels()
    if len(hs) != len(old) or [str(t) for t in labs] != [getattr(t, "lta_orig", t.get_text()) for t in old]:
        hs = list(getattr(lg, "legend_handles", None) or getattr(lg, "legendHandles", None) or [])      # 自己組的圖例（例如去程、回程的說明）
    if len(hs) != len(old) or not old:
        return 0
    head = str(lg.get_title().get_text() or "") if lg.get_title().get_visible() else ""
    new = legend_under(ax, share, float(old[0].get_fontsize()), hs, [t.get_text() for t in old])
    if new is None:
        return 0
    if head:                                                                 # 「dV/dI @ B⊥ (mT)」：少了這句，下面的數字看不出是什麼（v2.225.0）
        new.set_title(head, prop=dict(size=float(lg.get_title().get_fontsize())))
    for a, b in zip(old, new.get_texts()):
        b.set_alpha(a.get_alpha())
        b.set_color(a.get_color())
        if hasattr(a, "lta_orig"):
            b.lta_orig = a.lta_orig
    for a, b in zip(getattr(lg, "legend_handles", None) or getattr(lg, "legendHandles", None) or [],
                    getattr(new, "legend_handles", None) or getattr(new, "legendHandles", None) or []):
        if a is not None and b is not None:
            b.set_alpha(a.get_alpha())
    return 1


def legend_ncols(lg):
    """圖例排成幾欄（matplotlib 3.6 起叫 _ncols，量測電腦的 3.5 叫 _ncol）。"""
    return int(getattr(lg, "_ncols", None) or getattr(lg, "_ncol", None) or 1)


def relegend(ax, lg, **kw):
    """同一個圖例（項目、改過的名字、藏起來的樣子、標題都照舊）換一種排法重做一次（例如 4 欄 → 1 欄）。做不了 → None。"""
    old = lg.get_texts()
    hs, labs = ax.get_legend_handles_labels()
    if len(hs) != len(old) or [str(t) for t in labs] != [getattr(t, "lta_orig", t.get_text()) for t in old]:
        hs = list(getattr(lg, "legend_handles", None) or getattr(lg, "legendHandles", None) or [])
    if len(hs) != len(old) or not old:
        return None
    title = lg.get_title().get_text()
    old_h = list(getattr(lg, "legend_handles", None) or getattr(lg, "legendHandles", None) or [])
    new = ax.legend(hs, [t.get_text() for t in old], fontsize=float(old[0].get_fontsize()), title=title or None, **kw)
    for a, b in zip(old, new.get_texts()):
        b.set_alpha(a.get_alpha())
        b.set_color(a.get_color())
        if hasattr(a, "lta_orig"):
            b.lta_orig = a.lta_orig
    for a, b in zip(old_h, getattr(new, "legend_handles", None) or getattr(new, "legendHandles", None) or []):
        if a is not None and b is not None:
            b.set_alpha(a.get_alpha())
    return new


def legend_under(ax, share=1.0, fontsize=7, handles=None, labels=None):
    """圖例放在這張圖的 X 軸標籤下面（不蓋住資料；自動排版會留位置，v2.144.0）。share = 這張圖大約佔整張圖多寬，用來算一列放幾個。"""
    from matplotlib.transforms import offset_copy
    hs, labs = (handles, labels) if handles is not None else ax.get_legend_handles_labels()
    if not hs:
        return None
    w_pt = ax.figure.get_figwidth() * 72 * share
    each = max(sum(1.0 if ord(c) > 0x2e80 else 0.55 for c in str(t)) for t in labs) * fontsize + 3.2 * fontsize
    ncol = int(min(max(w_pt // each, 1), len(hs), 4))
    down = float(ax.xaxis.label.get_fontsize()) + 10 + 12                  # 刻度數字＋X 軸標籤的高度（pt）
    lg = ax.legend(hs, labs, fontsize=fontsize, loc="upper center", bbox_to_anchor=(0.5, 0), bbox_transform=offset_copy(ax.transAxes, fig=ax.figure, y=-down, units="points"),
                     borderaxespad=0, ncol=ncol, frameon=False, columnspacing=1.0, handlelength=1.6)
    lg._lta_under = True
    room = (w_pt - 4.0 * fontsize) / fontsize                             # 一列放得下幾個字寬：一個都放不下的長名字換行
    for t in lg.get_texts():
        s = str(t.get_text())
        if ncol == 1 and "$" not in s and sum(1.0 if ord(c) > 0x2e80 else 0.55 for c in s) > room > 4:
            if not hasattr(t, "lta_orig"):
                t.lta_orig = s                                            # 改名、點圖例隱藏都認原本的名字
            t.set_text(_fold(s, room))
    return lg


def _fold(s, room):
    """長文字折成幾行：優先在空白、逗號、分號後面斷。"""
    out, line, w, cut = [], "", 0.0, 0
    for c in s:
        line, w = line + c, w + (1.0 if ord(c) > 0x2e80 else 0.55)
        if c in " ,;，；、）":
            cut = len(line)
        if w > room:
            k = cut if cut > 0.4 * len(line) else len(line)
            out.append(line[:k].rstrip())
            line, cut = line[k:].lstrip(), 0
            w = sum(1.0 if ord(x) > 0x2e80 else 0.55 for x in line)
    return "\n".join(out + ([line] if line else []))


def side_param_1d():
    from ..core import sides as SD
    from ..core.registry import P
    return P("positive_only", "畫哪一邊（掃描的正 / 負）", SD.AUTO, SD.CHOICES, renamed=SD.RENAMED,
             tip="自動：選 6 筆以上（例如溫度系列）時，有一邊每一筆都長一樣 → 只顯示有變化的那邊；看不準就兩邊都畫。"
                 "只改顯示範圍，數值、匯出不變")


def show_side(axes, items, curves, p):
    """1D 疊圖只顯示有變化的那邊（v2.162.0）：收 X 範圍、Y 範圍照看得到的那半；資料不動。→ (文字結果的一行, 一鍵按鈕)。"""
    from ..core import sides as SD
    from ..core.measurement import plain
    value = p.get("positive_only", SD.AUTO)
    show, got = SD.choose_1d(value, items, curves)
    temps = {it.T for it in items if it.T is not None}
    sym = plain(curves[0].x.sym)
    text = SD.sentence(show, got, sym, "溫度" if len(temps) >= 0.8 * len(items) else "每一筆")
    back = SD.choose_1d(SD.AUTO, items, curves)[0] if str(value) == SD.BOTH else "both"
    acts = []
    if got:
        acts = SD.buttons([it.run_id for it in items], show, got, sym)
    elif back != "both":
        acts = [(f"只畫 {sym} {'>' if back == 'pos' else '<'} 0（自動判斷）",
                 lambda app: app.set_params({"positive_only": SD.AUTO}, "回到自動判斷畫哪一邊（Ctrl+Z 復原）"))]
    if show == "both" or not any((np.asarray(c.x.values) > 0).any() if show == "pos" else (np.asarray(c.x.values) < 0).any() for c in curves):
        return text, acts
    for ax in dict.fromkeys(a for a in axes if a is not None):
        ys = []
        for ln in ax.get_lines():
            x, y = np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)
            if ln.get_gid() == "nohover" or len(x) < 3:
                continue
            y = y[(x >= 0) if show == "pos" else (x <= 0)]
            ys.append(y[np.isfinite(y) & ((y > 0) if ax.get_yscale() == "log" else True)])
        ax.set_xlim(**{"left" if show == "pos" else "right": 0})
        ys = np.concatenate(ys) if ys else np.array([])
        if len(ys) and ys.max() > ys.min():
            if ax.get_yscale() == "log":
                r = (ys.max() / ys.min()) ** 0.05
                ax.set_ylim(ys.min() / r, ys.max() * r)
            else:
                pad = 0.05 * (ys.max() - ys.min())
                ax.set_ylim(ys.min() - pad, ys.max() + pad)
    return text, acts


def finish(axs, xlabel, ylabel, overlay, n):
    for ax in axs:
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
    keyed = add_sweep_key(axs[0]) if axs else False
    labs = [ln.get_label() for ln in axs[0].get_lines() if not str(ln.get_label()).startswith("_")] if axs else []
    if overlay and n > 1 and legend_below(axs[0].figure, n, labs):
        from matplotlib.transforms import offset_copy
        ax0 = axs[-1] if len(axs) > 1 and all(a.get_subplotspec() is not None for a in axs) else axs[0]
        fs = float(ax0.xaxis.label.get_fontsize()) + 10 + 14          # 刻度數字＋X 軸標籤的高度（pt）
        tr = offset_copy(ax0.transAxes, fig=ax0.figure, y=-fs, units="points")
        ncol = min(n, 4)
        lg = axs[0].legend(fontsize=8, loc="upper center", bbox_to_anchor=(0.5, 0), bbox_transform=tr,
                           borderaxespad=0, ncol=ncol, frameon=False, columnspacing=1.0, handlelength=1.6)
        lg._lta_below = True                 # v2.154.0：因為圖窄才放下面、排成好幾欄的（圖變寬了介面會重畫成放右邊）
    elif overlay and n > 1:
        axs[0].legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1),
                      borderaxespad=0, ncol=1 if n <= 20 else 2)
    elif keyed:
        axs[0].legend(fontsize=8, loc="best")


# ---------------------------------------------------------------------------
# 文字參數
# ---------------------------------------------------------------------------
def parse_floats(text, n=None, name="數值"):
    vals = [float(x) for x in str(text).replace("，", ",").replace(" ", ",").split(",") if x.strip()]
    if n is not None and len(vals) != n:
        raise ValueError(f"「{name}」需要 {n} 個數字，用逗號分開")
    return vals


def parse_T_table(text, n_values, name="參數"):
    """'a, b' 或 '1.6: a, b; 2.8: c, d'（依溫度內插）→ 函式 f(T) -> list"""
    text = str(text).strip()
    if ":" not in text:
        vals = parse_floats(text, n_values, name)
        return lambda T: vals
    rows = []
    for part in text.replace("；", ";").split(";"):
        if part.strip():
            T, rest = part.split(":", 1)
            rows.append([float(T)] + parse_floats(rest, n_values, name))
    rows.sort()
    Ts = [r[0] for r in rows]

    def f(T):
        if T is None:
            return rows[0][1:]
        return [float(np.interp(T, Ts, [r[i] for r in rows])) for i in range(1, n_values + 1)]
    return f


# ---------------------------------------------------------------------------
# 雜訊修補
# ---------------------------------------------------------------------------
def parse_ranges(text):
    """'-505:-495, 300:310' → [(-505, -495), (300, 310)]（也接受 ~ 當分隔）"""
    out = []
    for part in str(text or "").replace("，", ",").replace("；", ",").replace(";", ",").split(","):
        part = part.strip().replace("~", ":")
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"修補區間格式是「起:終」，例如 -505:-495，收到：{part}")
        a, b = (float(x) for x in part.split(":", 1))
        out.append((min(a, b), max(a, b)))
    return out


def patch_regions(x, y, ranges):
    """把 x 在每個區間內的 y 換成區間兩端的直線內插（x 需已排序）。回傳新的 y 與被修補的點數。"""
    y = np.array(y, float)
    n = 0
    for a, b in ranges:
        inside = (x >= a) & (x <= b)
        if not inside.any():
            continue
        idx = np.flatnonzero(inside)
        lo, hi = idx[0] - 1, idx[-1] + 1
        if lo < 0 and hi >= len(x):
            continue
        if lo < 0:
            y[inside] = y[hi]
        elif hi >= len(x):
            y[inside] = y[lo]
        else:
            y[inside] = np.interp(x[inside], [x[lo], x[hi]], [y[lo], y[hi]])
        n += int(inside.sum())
    return y, n


# ---------------------------------------------------------------------------
# 雜訊估計、去程 − 回程、擬合範圍
# ---------------------------------------------------------------------------
def noise_estimate(x, y, method=METHODS[0], window=11, order=3, merge=True):
    """(σ 逐點雜訊, SG 平滑去掉的 RMS)。σ 用二次差分估計（白雜訊時 var(Δ²y) = 6σ²，訊號的緩慢變化幾乎不影響）。
    第二個值只在 Savitzky-Golay 時有意義（否則 None）：比 σ 大很多 → 平滑點數過頭，連訊號都被抹掉。"""
    x, y = clean_sort(x, y, merge)
    if len(y) < 8:
        return np.nan, None
    d2 = np.diff(y, 2)
    d2 = d2[np.isfinite(d2)]
    mad = np.median(np.abs(d2 - np.median(d2))) * 1.4826            # 用 MAD：台階、尖峰不會把雜訊估太大
    sigma = float(mad / np.sqrt(6)) if mad > 0 else float(np.std(d2) / np.sqrt(6))
    if method == METHODS[0]:
        return sigma, None
    step = np.median(np.diff(x))
    if not step > 0:
        return sigma, None
    grid = np.arange(x[0], x[-1] + step / 2, step)
    yg = np.interp(grid, x, y)
    w = int(window) + (int(window) % 2 == 0)
    w = max(w, order + 2 + (order % 2 == 0))
    w = min(w, len(grid) - (1 - len(grid) % 2))
    if w <= order:
        return sigma, None
    from ..core.edgesmooth import keep_edges
    res = yg - keep_edges(yg, w)
    return sigma, float(np.sqrt(np.nanmean(res ** 2)))


def sweep_difference(x, y):
    """去程 − 回程（遲滯）：兩段都內插到共同的掃描值上相減。回傳 (x, 差值)；沒有回程 → 空陣列。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    legs = sweep_legs(x)
    parts = {True: [], False: []}
    for a, b, f in legs:
        if b - a >= 2:
            parts[f].append((x[a:b], y[a:b]))
    if not parts[True] or not parts[False]:
        return np.array([]), np.array([])

    def merged(segs):
        xs = np.concatenate([s[0] for s in segs])
        ys = np.concatenate([s[1] for s in segs])
        return clean_sort(xs, ys, True)
    xf, yf = merged(parts[True])
    xb, yb = merged(parts[False])
    if len(xf) < 2 or len(xb) < 2:
        return np.array([]), np.array([])
    lo, hi = max(xf[0], xb[0]), min(xf[-1], xb[-1])
    grid = xf[(xf >= lo) & (xf <= hi)]
    if len(grid) < 2:
        return np.array([]), np.array([])
    return grid, np.interp(grid, xf, yf) - np.interp(grid, xb, yb)


def fit_range(p, sx):
    """參數 lo / hi（X 軸顯示單位）→ SI 的 (lo, hi)；空白 = ±inf。"""
    lo = float(p["lo"]) * sx if str(p.get("lo", "")).strip() else -np.inf
    hi = float(p["hi"]) * sx if str(p.get("hi", "")).strip() else np.inf
    return (min(lo, hi), max(lo, hi)) if np.isfinite(lo) and np.isfinite(hi) else (lo, hi)


def shade_range(ax, lo, hi, sx):
    """在圖上標出擬合範圍（淡藍色；兩邊都空白就不畫）。lo、hi 是 SI。"""
    if not (np.isfinite(lo) or np.isfinite(hi)):
        return
    x0, x1 = ax.get_xlim()
    a = lo / sx if np.isfinite(lo) else min(x0, x1)
    b = hi / sx if np.isfinite(hi) else max(x0, x1)
    ax.axvspan(a, b, color="#3b82f6", alpha=0.08, lw=0, gid="nohover", zorder=0)
    ax.set_xlim(x0, x1)


SPAN_HINT = "Shift + 拖曳（左邊的圖）：直接選擬合範圍 · Shift + 右鍵：清除範圍（用全部的點）"
