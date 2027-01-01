"""±I 輪流切換（整流、超導二極體的開關）（v2.199.0，使用者 2026-12-29 貼論文的圖問「我要怎麼在我的量測系統上呈現」）。

固定溫度、磁場，用一樣大的 +I、−I 輪流灌：一邊是超導（電阻 0）、一邊是正常態 = 半波整流。橫軸 = 第幾次讀數。
資料：掃描軸是次數（count）或時間，同一次讀數記了電流（appl_current）和電壓（meas_voltage…）；沒有另外記電流的畫不出來。
  · 一段 = 電流一樣、連續的幾次讀數。讀數是超導還是正常：看電阻分成兩堆的中間；兩堆分得不夠開 → 說沒有在切換，不硬分。
  · 哪一邊該導通不用填：每一邊看多數。成功 = 那一段每一次讀數都在該在的狀態；全部成功的話，失敗率只能說「小於 3 ÷ 段數」（95 %）。
  · 中心兩邊的磁場各量一筆一起選：導通的那一邊要對調，才是跟著磁場的二極體效應，不是線路或發熱。
"""
from __future__ import annotations

import numpy as np
from matplotlib.ticker import MaxNLocator

from ..analysis2d._common import to_float
from ..core import hues as HU
from ..core import measurement as M
from ..core.registry import P, Result, analysis
from ._common import empty_page
from .lockin3 import _col, amp_of

NAME = "±I 輪流切換（整流、超導二極體開關）"
DOWN = ["自動", "V ÷ I（直流）", "lock-in 的 dV/dI", "電壓 V"]
LOOK = ["同一張（左邊電流、右邊電壓）", "上下兩張（電流、電阻）"]       # v2.222.0，使用者 2027-01-01 貼論文的圖「我希望畫成右下角這樣」「需要兩個 Y 軸」
ALONG = ["自動", "時間", "第幾次讀數"]
LEFT = 0.01                                                   # 小的那一邊超過大的百分之一，才說「不是 0」（lock-in 的雜訊、零點的小偏差不算）
MANY = 40                                                     # 超過這麼多段：上面只放前面 SHOW 段，另外一張看每一段（v2.220.0；100 輪全部放進去是一排柵欄，什麼都看不出來）
SHOW = 20
MOST = 6                                                      # 一次最多比幾筆


def source(info):
    """同一次讀數記的電流叫什麼；掃描軸本身就是電流、電壓、磁場…（一般的 IV）→ None。"""
    if getattr(info, "is_2d", False) or len(getattr(info, "setpoints", None) or []) != 1:
        return None
    x = str(info.setpoints[0])
    if not M.is_counter(x) and "time" not in x.lower():
        return None
    return next((m for m in (getattr(info, "measured", None) or []) if str(m).startswith("appl_current") and not str(m).endswith("_AC")), None)


def _requires(info):
    return source(info) is not None and any("volt" in str(m).lower() for m in info.measured)


def segments(I):
    """電流一樣、連續的讀數 → [(第一個, 最後一個 + 1)…]；電流 0（回 0 的時候也記了）、還在變的不算。"""
    top = float(np.nanmax(np.abs(I))) if np.isfinite(I).any() else 0.0
    if not top > 0:
        return []
    same = np.abs(np.diff(I)) <= 0.02 * top
    cut = np.flatnonzero(~same) + 1
    edges = [0, *cut.tolist(), len(I)]
    return [(a, b) for a, b in zip(edges[:-1], edges[1:]) if b > a and np.isfinite(I[a:b]).all() and abs(float(np.mean(I[a:b]))) > 0.05 * top]


def judge(I, R):
    """→ dict(seg, normal（每一次讀數是不是正常態）, lo, hi, on = 哪一邊是正常態（1／−1／0 = 沒有整流）, good = 每一段對不對, early = 該超導卻跳了幾段, stuck = 該跳卻沒跳幾段, why)。"""
    seg = segments(I)
    use = np.zeros(len(I), bool)
    for a, b in seg:
        use[a:b] = True
    out = dict(seg=seg, normal=np.zeros(len(I), bool), lo=np.nan, hi=np.nan, on=0, good=[], early=0, stuck=0, why="")
    r = R[use & np.isfinite(R)]
    if len(r) < 4 or len(seg) < 2:
        return dict(out, why="讀數太少")
    mid = 0.5 * float(np.percentile(r, 2) + np.percentile(r, 98))
    a_, b_ = r[r < mid], r[r >= mid]
    if not len(a_) or not len(b_):
        return dict(out, lo=float(np.median(r)), why="電阻一直一樣")
    lo, hi = float(np.median(a_)), float(np.median(b_))
    rough = 1.4826 * max(float(np.median(np.abs(a_ - lo))), float(np.median(np.abs(b_ - hi))))
    out.update(lo=lo, hi=hi)
    if hi - lo < 6 * rough or lo > 0.5 * hi:
        return dict(out, why="電阻沒有分成「0」和「正常態」兩堆")
    out["normal"] = normal = np.where(np.isfinite(R), R > 0.5 * (lo + hi), False)
    side = np.array([np.sign(np.mean(I[a:b])) for a, b in seg])
    part = np.array([np.mean(normal[a:b]) for a, b in seg])
    most = {s: float(np.median(part[side == s])) if (side == s).any() else np.nan for s in (1, -1)}
    if np.isnan(list(most.values())).any():
        return dict(out, why="只有一種電流方向")
    if (most[1] >= 0.5) == (most[-1] >= 0.5):
        return dict(out, why="正、負電流大部分的時候狀態一樣")
    on = 1 if most[1] >= 0.5 else -1
    good = [bool(p_ == (1.0 if s == on else 0.0)) for p_, s in zip(part, side)]
    out.update(on=on, good=good, early=int(sum(not g and s != on for g, s in zip(good, side))), stuck=int(sum(not g and s == on for g, s in zip(good, side))))
    return out


def read(it, p):
    """一筆 → dict(n, I, V, y = 下面那張畫的, name, unit, R = 判斷用的電阻, …)。"""
    ds, src = it.ds, source(it.info)
    n, I = _col(ds, src)
    names = [m for m in it.info.measured if m != src]
    dc = next((m for m in names if ds.units.get(m) == "V" and not M.is_lockin_name(m)), None)
    li = next((m for m in names if M.is_lockin_name(m) and ds.units.get(m) in ("V", "")), None)
    want = p.get("sw_down", DOWN[0])
    V = _col(ds, dc)[1] if dc else None
    amp, told = (amp_of(it) if li else (None, ""))
    dvdi = _col(ds, li)[1] / amp if li and amp else None
    if V is not None and len(V) != len(I) or dvdi is not None and len(dvdi) != len(I):
        raise ValueError(f"run {it.run_id}：電流和電壓的讀數數目不一樣，還在量的話等量完再看")
    with np.errstate(divide="ignore", invalid="ignore"):
        dcR = None if V is None else np.where(np.abs(I) > 0.05 * np.nanmax(np.abs(I)), V / I, np.nan)
    if want == DOWN[2] and dvdi is None:
        raise ValueError(f"run {it.run_id} 沒有 lock-in 的通道：「下面那張畫什麼」選 V ÷ I")
    if dcR is None and dvdi is None:
        raise ValueError(f"run {it.run_id} 沒有電壓")
    use = dvdi if want == DOWN[2] or dcR is None else dcR
    y, name, unit = (V, "V", "V") if want == DOWN[3] and V is not None else (use, "dV/dI" if use is dvdi else "V/I", "Ω")
    return dict(it=it, run=it.run_id, n=n, I=I, V=V, R=use, y=y, name=name, unit=unit, x=it.info.setpoints[0], xu=ds.units.get(it.info.setpoints[0], ""), amp=told if use is dvdi else "", **judge(I, use))


def each_segment(g):
    """每一段和理想差多少 → dict(k = 第幾段, on = 那一段是不是有電阻的那一邊, d = %, good, drift = (有電阻的那一邊從頭到尾變了幾 %, ±))；看不出在切換 → None。
    有電阻的那一邊：和整串的中位數差幾 %；超導的那一邊：剩下的電阻是它的幾 %。兩種的理想都是 0，所以放在同一張。"""
    if not g["on"]:
        return None
    side = np.array([np.sign(np.mean(g["I"][a:b])) for a, b in g["seg"]])
    r = np.array([np.nanmedian(g["R"][a:b]) if np.isfinite(g["R"][a:b]).any() else np.nan for a, b in g["seg"]])
    on, good = side == g["on"], np.array(g["good"], bool)
    d = 100.0 * np.where(on, r / g["hi"] - 1.0, r / g["hi"])
    k, use = np.arange(1, len(r) + 1), on & good & np.isfinite(d)
    drift = (np.nan, np.nan)
    if use.sum() >= 10:
        x = (k[use] - k[use].mean()) / max(k[-1] - 1, 1)
        s = float(np.sum(x * d[use]) / np.sum(x * x))
        left = d[use] - d[use].mean() - s * x
        drift = (s, float(np.sqrt(np.sum(left ** 2) / max(use.sum() - 2, 1) / np.sum(x * x))))
    return dict(k=k, on=on, d=d, good=good, drift=drift)


def drift_words(e):
    """有電阻的那一邊從頭到尾有沒有慢慢變：一行字。"""
    s, err = e["drift"]
    if not np.isfinite(s):
        return ""
    if abs(s) > 3 * err and abs(s) > 0.5:
        return f"  有電阻的那一邊從頭到尾慢慢變{'大' if s > 0 else '小'} {abs(s):.1f} %：量的時候溫度或磁場在變，或樣品被電流加熱"
    return f"  有電阻的那一邊從頭到尾沒有慢慢變（小於 {max(abs(s) + 2 * err, 0.01):.2g} %）"


def _draw_each(ax, got, name, each):
    """每一段和理想差多少。切錯的那幾段差太多，放在邊上用紅色三角形。"""
    ok = np.concatenate([e["d"][e["good"] & np.isfinite(e["d"])] for e in each if e] or [np.zeros(1)])
    lo, hi = (float(v) for v in np.percentile(ok, [1, 99])) if len(ok) else (-1.0, 1.0)
    room = max(hi - lo, 1.0)
    lo, hi = min(lo, 0.0) - 0.35 * room, max(hi, 0.0) + 0.55 * room
    many, bad = sum(e is not None for e in each) > 1, False
    for j, (g, e) in enumerate(zip(got, each)):
        if e is None:
            continue
        who = f"{name[g['run']]}：" if many else ""
        for on, word in ((True, f"有電阻的那一邊（{side_word(g['on'])}）：和中位數差"), (False, f"超導的那一邊（{side_word(-g['on'])}）：剩下的電阻")):
            w = (e["on"] == on) & e["good"]
            col = g["it"].color if many else HU.SIGN[g["on"] if on else -g["on"]]
            ax.plot(e["k"][w], e["d"][w], "o" if on else "s", ms=3.2, color=col, mfc=col if on else "none", mew=0.8, ls="none", label=who + word)
        wrong = ~e["good"]
        if wrong.any():
            ax.plot(e["k"][wrong], np.full(int(wrong.sum()), hi - 0.06 * (hi - lo)), "v", ms=6, color=HU.WRONG, ls="none", label="" if bad else "切錯的那幾段")
            bad = True
    ax.axhline(0, color="0.7", lw=0.7, zorder=0, gid="nohover")
    ax.set_ylim(lo, hi)
    ax.set_xlim(0, max(e["k"][-1] for e in each if e) + 1)
    ax.set_xlabel("第幾段")
    ax.set_ylabel("和理想差多少 (%)")
    ax.legend(fontsize=7, loc="upper right", ncol=2)


def when(g):
    """每一次讀數是第幾秒 → (秒, True = 量的時候記的)；沒有記、也不知道量了多久 → (None, False)。
    沒有記的用整筆量了多久平均分：每一段一樣長就不會差太多，文字會寫。"""
    n = len(g["I"])
    told = next((m for m in g["it"].info.measured if "elapsed" in str(m).lower() and g["it"].ds.units.get(m) == "s"), None)
    if told:
        t = _col(g["it"].ds, told)[1]
        if len(t) == n and np.isfinite(t).all():
            return np.asarray(t, float), True
    if g["xu"] == "s":
        return np.asarray(g["n"], float), True
    long = getattr(g["it"].info, "duration_s", None)
    return (np.arange(n) * float(long) / n, False) if long and np.isfinite(long) and long > 0 and n else (None, False)


def _bars(ax, x, y, seg, color, z, label=""):
    """論文那種畫法：量到的那一段粗、換方向的地方細（中間回到 0 的那一下沒有畫）。"""
    for k, (a, b) in enumerate(seg):
        half = 0.5 * (x[b - 1] - x[a]) / max(b - a - 1, 1)
        ax.plot([x[a] - half, *x[a:b], x[b - 1] + half], [y[a], *y[a:b], y[b - 1]], color=color, lw=2.6, solid_capstyle="butt", zorder=z + 1, label="" if k else label)
        if k:
            last = seg[k - 1][1] - 1
            mid = 0.5 * (x[last] + x[a])
            ax.plot([mid, mid], [y[last], y[a]], color=color, lw=0.7, zorder=z, gid="nohover")


def _draw_one(ax, g, x, is_, vs, units, word, room=1.35):
    """電流（左軸）、電壓（右軸）同一張，兩邊的 0 對齊。"""
    right = ax.twinx()
    _bars(ax, x, g["I"] / is_, g["seg"], HU.AMPS, 2, word)
    _bars(right, x, g["V"] / vs, g["seg"], HU.VOLTS, 3)
    for a, y, room, name, col in ((ax, g["I"] / is_, room, f"I ({units[0]})", HU.AMPS), (right, g["V"] / vs, 1.45 * room, f"V ({units[1]})", HU.VOLTS)):      # 電壓畫小一點，兩條才不會疊在一起
        top = float(np.nanmax(np.abs(y))) or 1.0
        a.set_ylim(-room * top, room * top)
        a.set_ylabel(name, color=col)
        a.yaxis.set_major_locator(MaxNLocator(4, symmetric=True))
    return right


def _wrong(ax, g):
    """切錯的那幾段：底色變紅。"""
    x = g["at"]
    half = 0.5 * float(np.median(np.diff(x))) if len(x) > 1 else 0.5
    for (a, b), ok in zip(g["seg"], g["good"]):
        if not ok:
            ax.axvspan(x[a] - half, x[b - 1] + half, color=HU.WRONG, alpha=0.18, lw=0, gid="nohover")


def one_page(app, one=True):
    """「電流、電壓畫在同一張」／「分成上下兩張」。"""
    app.set_params({"sw_look": LOOK[0 if one else 1]}, "±I 輪流切換：" + ("電流（左軸）、電壓（右軸）畫在同一張" if one else "上面電流、下面電阻"))


def side_word(on):
    return "I > 0" if on > 0 else "I < 0"


@analysis("1D", NAME, group="超導 × 溫度", icon="⎍", order=106.7, multi=True, modes=("generic", "current_bias"), requires=_requires, params=[
    P("sw_look", "怎麼畫", LOOK[0], LOOK, tip="同一張：左邊的軸是電流、右邊的軸是電壓，兩邊的 0 對齊（論文常見的那一種）。上下兩張：上面電流、下面電阻。沒有直流電壓的（只有 lock-in）照上下兩張畫"),
    P("sw_x", "橫軸", ALONG[0], ALONG, tip="自動 = 同一張用時間、上下兩張用第幾次讀數。量的時候沒有記時間的，用整筆量了多久平均分，文字會寫"),
    P("sw_down", "下面那張畫什麼（上下兩張）", DOWN[0], DOWN, tip="自動 = V ÷ I（直流電壓），沒有直流電壓才用 lock-in。論文常畫 dV/dI：要同時量 lock-in。超導還是正常態也照這裡選的判斷（選電壓 V 時照 V ÷ I）"),
    P("sw_n", "只看第幾次讀數到第幾次（空白 = 全部）", "", tip="例如 0-100：論文常只放前面一段和最後一段。成功率還是照全部算。超過 40 段的，空白 = 只放前面 20 段，最下面多一張看全部"),
    P("sw_bad", "標出切錯的那幾段", True, tip="該超導卻跳了、該跳卻沒跳的那幾段底色變紅"),
    P("sw_each", "切很多輪：最下面多一張看每一段", True, tip="切超過 40 段才有：最下面多一張，一段一個點。實心 = 有電阻的那一邊和中位數差幾 %，空心 = 超導的那一邊剩下多少電阻，紅色三角形 = 切錯的那幾段。放論文時不要就關掉"),
], help="固定溫度、磁場，用一樣大的 +I、−I 輪流灌：左邊的軸是電流，右邊的軸是電壓（也可以分成上下兩張：電流、電阻）。一邊 0、一邊正常態 = 超導二極體在整流。文字寫哪一邊導通、每一段切得對不對、電阻、功率。")
def switch_pm(fig, items, p):
    items = [it for it in items if _requires(it.info)][:MOST]
    if not items:
        empty_page(fig, "這種資料畫不出來", "要橫軸是第幾次讀數（count），同一次讀數記了 appl_current 和電壓。\n怎麼量：左邊「怎麼用」有 notebook 的寫法")
        return Result(text="要橫軸是第幾次讀數（count）、同時記錄電流和電壓的那種量測。怎麼量：左邊「怎麼用」。")
    from ..core.runfilter import labels
    got = [read(it, p) for it in items]
    name = labels([g["it"].info for g in got])
    lo = hi = None
    ends = [t.strip() for t in str(p.get("sw_n") or "").replace("~", "-").replace("–", "-").split("-")]
    if len(ends) == 2:
        lo, hi = (to_float(t) for t in ends)
    top = max(float(np.nanmax(np.abs(g["I"]))) for g in got)
    is_, iu = _scale(top, "A")
    together = p.get("sw_look", LOOK[0]) == LOOK[0] and all(g["V"] is not None and g["seg"] for g in got)
    want, clock = p.get("sw_x", ALONG[0]), [when(g) for g in got]
    timed = (want == ALONG[1] or want == ALONG[0] and together) and all(t is not None for t, _ok in clock)
    for g, (t, _ok) in zip(got, clock):
        g["at"] = t if timed else np.asarray(g["n"], float)
    one = all(len(g["I"]) == len(got[0]["I"]) and np.allclose(g["I"], got[0]["I"], rtol=0.02, atol=0.02 * top) for g in got)      # 電流都一樣：只畫一次
    rows = [("IV", g) for g in got] if together else [("I", got[0])] + [("R", g) for g in got] if one else [(k, g) for g in got for k in ("I", "R")]
    lots = max(len(g["seg"]) for g in got) > MANY
    each = [each_segment(g) if lots else None for g in got]
    tall = [0.8 if k == "I" else 1.0 for k, _g in rows]
    if any(each) and p.get("sw_each", True):                                 # 切很多輪：上面放前面幾輪，下面一張看全部
        outer = fig.add_gridspec(2, 1, height_ratios=[sum(tall), 1.0])
        gs = outer[0].subgridspec(len(rows), 1, height_ratios=tall, hspace=0.0 if len(got) == 1 else 0.08)
    else:
        gs = fig.add_gridspec(len(rows), 1, height_ratios=tall, hspace=0.0 if len(got) == 1 else 0.08)
    first, ys = None, [np.nanmax(np.abs(g["y"])) for g in got if np.isfinite(g["y"]).any()]
    rs, ru = _scale(max(ys) if ys else 1.0, got[0]["unit"])
    for i, (kind, g) in enumerate(rows):
        ax = fig.add_subplot(gs[i], sharex=first)
        first = first or ax
        if kind == "IV":
            vs, vu = _scale(max(float(np.nanmax(np.abs(q["V"]))) for q in got), "V")
            _draw_one(ax, g, g["at"], is_, vs, (iu, vu), name[g["run"]], 1.75 if len(got) > 1 else 1.35)      # 好幾筆：上面留位置放圖例
            if len(got) > 1:
                ax.legend(fontsize=7, loc="upper right")
            if p.get("sw_bad", True):
                _wrong(ax, g)
            if i < len(rows) - 1:
                ax.tick_params(labelbottom=False)
            continue
        y, s, col = (g["I"], is_, HU.AMPS) if kind == "I" else (g["y"], rs, HU.VOLTS)
        ax.plot(g["at"], y / s, drawstyle="steps-mid", color=col, lw=1.2, label=("電流 " if kind == "I" else "") + name[g["run"]])
        ax.axhline(0, color="0.7", lw=0.7, zorder=0, gid="nohover")
        ax.set_ylabel(f"I ({iu})" if kind == "I" else f"{g['name']} ({ru})")
        span = float(np.nanmax(y) - np.nanmin(y)) / s if np.isfinite(y).any() else 1.0
        ax.set_ylim(float(np.nanmin(y)) / s - 0.12 * (span or 1.0), float(np.nanmax(y)) / s + 0.16 * (span or 1.0))
        if kind == "R":
            if len(got) > 1:
                ax.legend(fontsize=7, loc="upper right")
            if p.get("sw_bad", True):
                _wrong(ax, g)
        if i < len(rows) - 1:
            ax.tick_params(labelbottom=False)
    if any(each) and p.get("sw_each", True):                                 # 最後才加：「看哪張」照由上到下排
        _draw_each(fig.add_subplot(outer[1]), got, name, each)
    ax.set_xlabel("時間 (s)" if timed else "第幾次讀數" if not got[0]["xu"] else f"{got[0]['x']} ({got[0]['xu']})")
    step = max(float(np.median(np.diff(g["at"]))) if len(g["at"]) > 1 else 1.0 for g in got) or 1.0      # 第幾次讀數就是 1
    spot = lambda g, v: float(np.interp(v, g["n"], g["at"]))      # noqa: E731    「第幾次讀數到第幾次」→ 橫軸上的位置
    if lo is not None and hi is not None and hi > lo:
        first.set_xlim((spot(got[0], lo) if timed else lo) - 0.5 * step, (spot(got[0], hi) if timed else hi) + 0.5 * step)
    elif any(each):
        first.set_xlim(min(g["at"][0] for g in got) - 0.5 * step, max(g["at"][g["seg"][min(SHOW, len(g["seg"])) - 1][1] - 1] for g in got if g["seg"]) + 0.45 * step)
        ax.set_xlabel(ax.get_xlabel() + "，只放前面")
    else:
        first.set_xlim(min(g["at"][0] for g in got) - 0.5 * step, max(g["at"][-1] for g in got) + 0.5 * step)
    lines, cards, table = [], [], []
    if timed and not all(ok for _t, ok in clock):
        lines.append("時間：量的時候沒有記，用整筆量了多久平均分的（每一段前面回 0、等的那幾秒也分進去了）。要真的時間：notebook V6 之後、🔬 量測的「方波…」都會記")
    for g in got:
        r, amp_ = f"{name[g['run']]}：", float(np.median(np.abs([np.mean(g["I"][a:b]) for a, b in g["seg"]]))) if g["seg"] else np.nan
        size = f"|I| = {_si(amp_, 'A')}"
        if not g["on"]:
            lines.append(r + f"看不出在切換（{g['why']}）。{size}" + ("：電流要在 I⁺ 和 |I⁻| 的中間；磁場在中心附近時兩邊一樣大，選不對稱最大的磁場" if g["why"] not in ("讀數太少", "只有一種電流方向") else ""))
            table.append([g["run"], amp_, "", g["lo"], g["hi"], "", "", ""])
            continue
        n, bad = len(g["good"]), g["early"] + g["stuck"]
        power = amp_ ** 2 * g["hi"]
        left = g["lo"] / g["hi"] if not _low(g).startswith("0") else 0.0     # 小的那一堆不是 0：不能寫「是超導」（v2.219.0；以前寫「是超導」、後面卻是 300 mΩ）
        lines += [r + f"{side_word(g['on'])} 有電阻、{side_word(-g['on'])} {'小得多，但不是 0' if left > LEFT else '是超導'}。{size}，電阻 {_low(g)} ↔ {_si(g['hi'], 'Ω')}，有電阻時的功率 I²R = {_si(power, 'W')}",
                  f"  {n} 段裡 {n - bad} 段每一次讀數都對" + (f"；{g['early']} 段該超導卻跳了" if g["early"] else "") + (f"；{g['stuck']} 段該跳卻沒跳（或讀的時候還沒穩定）" if g["stuck"] else "")
                  + (f"：失敗率小於 {300 / n:.2g} %（95 %），要說得更小就多切幾段" if not bad else f"：失敗率約 {100 * bad / n:.2g} %")]
        if g["early"] > g["stuck"]:
            lines.append("  該超導卻跳：電流離超導那一邊的 Ic 太近（調小一點），或回 0 停得不夠久、還沒變回超導")
        elif g["stuck"]:
            lines.append("  該跳卻沒跳：電流離要跳的那一邊的 Ic 太近（調大一點），或加電流之後等得不夠久")
        e = each[got.index(g)] if any(each) else None
        if e and drift_words(e):
            lines.append(drift_words(e))
        if left > LEFT:
            lines.append(f"  小的那一邊還有大的 {100 * left:.2g} %：可能已經過了先跳的那一小步，電流調小再量一次；電壓的零點偏掉也會這樣（看電流 0 的時候電壓是不是 0）")
        if g["amp"]:
            lines.append(f"  dV/dI = lock-in ÷ 交流激發（{g['amp']}）")
        table.append([g["run"], amp_, g["on"], g["lo"], g["hi"], n, g["early"], g["stuck"]])
    on = {g["on"] for g in got if g["on"]}
    if len(got) > 1 and on == {1, -1}:
        lines.append("導通的方向有對調：磁場在中心兩邊的話，就是跟著磁場的二極體效應，不是線路或發熱造成的")
    elif len(got) > 1 and len(on) == 1:
        lines.append("這幾筆導通的方向都一樣：對照要用中心另一邊的磁場，會對調才說得上是跟著磁場的二極體效應")
    elif len(on) == 1:
        lines.append("對照：磁場換到中心的另一邊再量一筆，一起選起來，導通的方向應該對調")
    best = next((g for g in got if g["on"]), None)
    if best:
        n, bad = len(best["good"]), best["early"] + best["stuck"]
        cards = [("切對", f"{n - bad} / {n} 段"), ("有電阻", side_word(best["on"])), ("電阻", f"{_low(best).partition('（')[0]} ↔ {_si(best['hi'], 'Ω')}"), ("功率 I²R", _si(float(np.nanmedian(np.abs(best["I"][best["normal"]]))) ** 2 * best["hi"], "W"))]
    export = {f"switch_run{g['run']}": (["count", "I (A)", "V (V)", f"{g['name'] if g['unit'] != 'V' else 'V/I'} (Ohm)", "normal"] + (["time (s)"] if timed else []),
                                        [[float(a), float(b), "" if g["V"] is None else float(c), float(d), int(e)] + ([float(t)] if timed else []) for a, b, c, d, e, t in zip(g["n"], g["I"], g["V"] if g["V"] is not None else g["I"], g["R"], g["normal"], g["at"])]) for g in got}
    export["switch_summary"] = (["run", "|I| (A)", "normal side (+1 / -1)", "R low (Ohm)", "R high (Ohm)", "segments", "switched too early", "did not switch"], table)
    if any(each):
        export["switch_segments"] = (["run", "segment", "normal side", "difference from ideal (%)", "correct"],
                                     [[g["run"], int(k_), int(o_), float(d_), int(ok_)] for g, e in zip(got, each) if e for k_, o_, d_, ok_ in zip(e["k"], e["on"], e["d"], e["good"])])
        lines.append(f"超過 {MANY} 段：上面只放前面 {SHOW} 段（要看別的地方：左邊「只看第幾次讀數到第幾次」）" + ("，最下面那張是全部" if p.get("sw_each", True) else ""))
    acts = [("分成上下兩張（電流、電阻）", lambda app: one_page(app, False))] if together else [("電流、電壓畫在同一張", one_page)] if all(g["V"] is not None and g["seg"] for g in got) else []
    from ..core.jdeplan import links
    acts += links(items, "iv")
    return Result(text="\n".join(lines), cards=cards, export=export, actions=acts)


def _scale(v, unit):
    """→ (除以多少, 帶前綴的單位)：1 ~ 999 之間的數字。"""
    k = int(np.clip(np.floor(np.log10(abs(v)) / 3 + 1e-9), -5, 2)) if np.isfinite(v) and v else 0
    return 1000.0 ** k, {-5: "f", -4: "p", -3: "n", -2: "μ", -1: "m", 0: "", 1: "k", 2: "M"}[k] + unit


def _si(v, unit):
    s, u = _scale(v, unit)
    return f"{v / s:.3g} {u}" if np.isfinite(v) else "—"


def _low(g):
    """超導那一堆的電阻：和 0 分不出來就寫 0（量得到多小寫在後面）。"""
    r = g["R"][np.isfinite(g["R"]) & ~g["normal"]]
    err = 2 * float(np.std(r)) / np.sqrt(max(len(r), 1))
    return f"0（小於 {_si(max(abs(g['lo']) + err, err), 'Ω')}）" if abs(g["lo"]) <= 1.5 * err + 1e-12 else _si(g["lo"], "Ω")
