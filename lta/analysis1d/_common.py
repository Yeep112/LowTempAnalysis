"""1D 分析共用工具：排版、微分、文字參數解析。"""
from __future__ import annotations

import numpy as np
from ..core.lazy import savgol_filter

from ..core.common import clean_sort, derivative
from ..core.measurement import si_scale, derivative_unit, deriv_symbol, PREFIX_CHOICES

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


def plot_sweep(ax, fx, fy, bx, by, color, label, lw=1.3, **kw):
    """畫去程（實線）和回程（虛線）；圖例只出現一次，滑鼠讀值、標亮都算同一筆。"""
    out = []
    first = True
    for xs, ys, back in ((fx, fy, False), (bx, by, True)):
        if not len(xs):
            continue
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
# 取資料
# ---------------------------------------------------------------------------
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
    p, u = si_scale(vals, axes[0].unit, choice)
    sym = axes[0].sym
    return p, (f"{sym} ({u})" if u else sym)


# ---------------------------------------------------------------------------
# 微分
# ---------------------------------------------------------------------------
def compute_derivative(x, y, method=METHODS[0], window=11, order=3, merge=True):
    """dy/dx。回傳 (x 中點或格點, dy/dx)，單位與輸入相同（SI）。"""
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
    return grid, savgol_filter(yg, w, int(order), deriv=1, delta=step)


D_ORDERS = ["一次微分", "二次微分"]
D_ORDER_TIP = ("一次 = dV/dI（4 點：給 I 量 V）或 dI/dV（2 點：給 V 量 I）、轉移曲線是 dI/dV_g；"
               "二次 = d²V/dI²、d²I/dV²、d²I/dV_g²：台階、轉折變成尖峰，比較好找，但雜訊會放大（建議用 Savitzky-Golay）")


def deriv_unit(num_unit, den_unit, order=1):
    u = derivative_unit(num_unit, den_unit)
    return derivative_unit(u, den_unit) if order == 2 else u


def pre_order(axis):
    """量測值已經是幾次微分（lock-in 量到的 dV/dI = 1；pipeline 的 lock-in 步驟）。"""
    return int(getattr(axis, "d_order", 0) or 0)


def base_of(axis):
    """(符號, 單位)：lock-in 的 dV/dI → 原本的 V（算微分的名稱、單位用）。"""
    if pre_order(axis):
        return (axis.d_base_sym or axis.sym), (axis.d_base_unit or axis.unit)
    return axis.sym, axis.unit


def derivative_label(c, inverse=False, log=False, unit_text=None, order=1):
    """例如 '$dV/dI$ (Ω)'、'$dI/dV$ (μS)'、'$d^{2}I/dV_{g}^{2}$ (nS/V)'、'log₁₀($dV/dI$ [Ω])'
    lock-in 的 dV/dI（已經微分過一次）：order 一樣是對原本的量 V 的次數。"""
    num, den = (c.x, c.y) if inverse else (c.y, c.x)
    nsym, nunit = base_of(num) if not inverse else (num.sym, num.unit)
    name = deriv_symbol(nsym, den.sym, order)
    base = deriv_unit(nunit, den.unit, order)
    unit = unit_text or base
    if log:
        return f"log$_{{10}}$(|{name}| [{base}])" if order == 2 else f"log$_{{10}}$({name} [{base}])"
    return f"{name} ({unit})" if unit else name


# ---------------------------------------------------------------------------
# 排版
# ---------------------------------------------------------------------------
TWIN_MULTI = ["每筆一張小圖", "全部疊在同一張"]


def _twin_params():
    from ..core.registry import P
    return [
        P("tw_multi", "好幾筆時", TWIN_MULTI[0], TWIN_MULTI,
          tip="每筆一張小圖（左右軸各自，溫度多時不會擠在一起）或全部疊在同一張"),
        P("tw_zero", "左右兩個 Y 軸的 0 對齊", True, tip="左邊（微分）和右邊（曲線）的 0 放在同一條水平線，比較好對照"),
        P("tw_robust", "微分的 Y 範圍不被跳點撐大", True,
          tip="左邊（微分）的 Y 範圍照 0.5 %–99.5 % 的資料定（零星的跳點超出去），曲線才不會被壓扁"),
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
    ax.set_ylim(lo - pad * span, hi + pad * span)
    return True


def style_twin(axl, axr, cl, cr):
    """左右兩個 Y 軸的字和刻度用各自那條線的顏色（一眼看出哪條線看哪一邊）。"""
    for ax, c, side in ((axl, cl, "left"), (axr, cr, "right")):
        try:
            ax.yaxis.label.set_color(c)
            ax.tick_params(axis="y", colors=c)
            ax.spines[side].set_color(c)
        except Exception:
            pass


def align_zero(axl, axr):
    """左右兩個 Y 軸的 0 放在同一條水平線（兩邊的資料都還看得到）。"""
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


def finish(axs, xlabel, ylabel, overlay, n):
    for ax in axs:
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
    keyed = add_sweep_key(axs[0]) if axs else False
    if overlay and n > 1:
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
    res = yg - savgol_filter(yg, w, int(order))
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
