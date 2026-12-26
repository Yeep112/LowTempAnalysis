"""描出隨磁場變的 Ic，正、負電流疊在一起（v2.165.0，使用者 2026-12-27）。

「把隨著磁場會變化的 Ic 描出來，像是 1D 那樣，都畫成正的電流疊在一起……你可以畫兩種：依照原始數據描，還有根據微分後的描」

  · 照 dV/dI 的峰：整張圖一起挑一條連續的亮線（core/ridge.py）。不隨磁場變的橫線（引線、接點自己的轉變）通常比要看的還亮，先認出來拿掉。
  · 照原始的 V：每個磁場從 I = 0 往外，V 剛離開零電壓的那一點（不微分）。跳得很小、慢慢抬起來的地方亮線看不到，這個還描得到。
兩種都不平滑、不外插；訊號弱到和雜訊分不開就停。描錯的點可以在圖上拖、排除（和「描出 Ic 邊界」同一套操作）。
"""
from __future__ import annotations

import re

import numpy as np

from ..core import measurement as M
from ..core import ridge as RD
from ..core.registry import Drag, P, Result, analysis
from ._common import CMAPS, RANGES, _cached, _fingerprint, add_map, color_limits, fmt_current, load_view, pre_order, to_float
from .ic_edges import fix_value, set_fix, without
from .mirror2d import halves

NAME = "描出隨磁場變的 Ic（正負疊在一起）"
BY = ["兩種都畫（dV/dI 的峰、原始的 V）", "只照 dV/dI 的峰（亮線）", "只照原始的 V（剛離開零電壓）"]
LIGHT = "照描到的線（暗的那一段也看得到）"
KINDS = {"d": "照 dV/dI 的峰", "v": "照原始的 V"}
COL = {1: "#2563eb", -1: "#f59e0b"}
FIND, FIX, SHADE = "描線（怎麼找）", "手動修正", "色階"
_PID = re.compile(r"(\d+)([+-])(\d+)(v?)$")


# ---------------------------------------------------------------- 手動修正：'468+120=250uA, 469-33v=81uA'（v = 照原始 V 的那條）
def point_id(run, side, row, kind):
    return f"{int(run)}{'+' if side > 0 else '-'}{int(row)}{'v' if kind == 'v' else ''}"


def parse_marks(text):
    """→ {(run, side, kind): {第幾條掃描: 值（A）或 None}}。看不懂的略過。"""
    from ..core.numparse import parse
    out = {}
    for tok in str(text or "").replace("，", ",").replace("−", "-").split(","):
        head, _, val = tok.strip().partition("=")
        m = _PID.match(head.strip())
        if not m:
            continue
        v = None
        if val.strip():
            try:
                v = float(parse(val.strip()))
            except ValueError:
                continue
        out.setdefault((int(m[1]), 1 if m[2] == "+" else -1, "v" if m[4] else "d"), {})[int(m[3])] = v
    return out


def _moved(pid, amp):
    """把 pid 移到 amp（A）要改的參數；原本排除的就放回來。"""
    return {"tr_fix": lambda old: set_fix(old, pid, amp), "tr_exclude": lambda old: without(old, pid)}


# ---------------------------------------------------------------- 描線（純數值）
def side_map(h, side, odd=True):
    """halves() 的一邊 → dict(B 由小到大, row = 第幾條掃描, g 電流格點, V[磁場, 電流]（翻成正的）)。每一條的電流點不一樣才內插。"""
    o = np.argsort(h["B"], kind="stable")
    rows = [h["rows"][k] for k in o]
    n = int(np.median([len(r[0]) for r in rows]))
    ref = next(r[0] for r in rows if len(r[0]) == n) if any(len(r[0]) == n for r in rows) else rows[0][0]
    step = float(np.median(np.diff(ref)))
    V = np.full((len(rows), len(ref)), np.nan)
    for k, (x, y) in enumerate(rows):
        if len(x) == len(ref) and np.max(np.abs(x - ref)) < 0.05 * step:
            V[k] = y
        else:
            V[k] = np.interp(ref, x, y, left=np.nan, right=np.nan)
    return dict(B=h["B"][o], row=o, g=ref, V=V * (side if odd else 1), out=h["out"])


def trace(s, lock=False, static=True, lo=None, hi=None, keep=2.0, k=6.0):
    """描一邊。lock = 量到的本身就是 dV/dI。lo、hi：只在這段電流找（A）。
    回傳 dict(D, gm = dV/dI 和它的電流格點, d、v = 兩種描法的 Ic [A]（沒有 = NaN）, bands = 不隨磁場變的橫線 [(從, 到)…], noise)。"""
    g, V = s["g"], s["V"]
    slope = lambda x, y: (y, x) if lock else (np.diff(y, axis=1) / np.diff(x), (x[1:] + x[:-1]) / 2)      # noqa: E731
    D, gm = slope(g, V)
    f = max(1, int(round(len(g) / 220)))                                 # 電流點很密：先合成約 220 格來找，再回到原本的點上
    A, ga = (np.abs(D), gm) if f == 1 else [np.abs(q) if q.ndim == 2 else q for q in slope(RD.bins(g, f), RD.bins(V, f))]
    inside = (ga >= (lo or 0.0)) & (ga <= (hi if hi is not None else np.inf))
    score = RD.peaks_score(A)
    band = RD.static_band(score) if static else np.zeros(len(ga), bool)
    score = np.where(inside & ~band, score, 0.0)
    path = RD.tidy(RD.best_path(score), score, keep=keep)
    d = np.where(path >= 0, ga[np.maximum(path, 0)], np.nan)
    if f > 1:
        wide = 0.5 * float(np.median(np.diff(ga))) * (1.0 if lock else 2.0)
        for i in np.flatnonzero(path >= 0):                              # 那一格附近真正最陡的地方
            j = np.flatnonzero(np.abs(gm - d[i]) <= wide)
            y = np.abs(D[i, j])
            if np.isfinite(y).any():
                d[i] = gm[j[int(np.nanargmax(y))]]
    noise = RD.noise_of(V)
    Rs = 0.0 if lock else RD.base_slope(g, V, noise)                      # 線路串聯的電阻：超導段也會有一點斜，不能算成離開零電壓
    q = RD.leave_plateau(V - Rs * g, noise, k=k, start=int(np.searchsorted(g, lo)) if lo is not None else 0)
    same = RD.fixed_rows(q, len(g)) if static else np.zeros(len(q), bool)
    v = np.where((q >= 0) & ~same, g[np.maximum(q, 0)], np.nan)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], band.astype(int), [0]])))
    bands = [(float(ga[a]), float(ga[b - 1])) for a, b in zip(edges[::2], edges[1::2])]
    if bands:                                                            # 一直到橫線才有電壓：碰到的是那條橫線，不是隨磁場變的 Ic
        v[v >= bands[0][0] - 1.5 * float(np.median(np.diff(ga)))] = np.nan
    if hi is not None:
        v[v > hi] = np.nan
    return dict(D=D, gm=gm, d=d, v=v, bands=bands, noise=noise, Rs=Rs)


def flipped(Ba, Bb, b, c):
    """b(Bb) 的磁場繞 c 反過來，內插到 Ba 上；缺的磁場不補。"""
    ok = np.isfinite(b)
    if ok.sum() < 2:
        return np.full(len(Ba), np.nan)
    q = 2 * c - Ba
    out = np.interp(q, Bb[ok], b[ok], left=np.nan, right=np.nan)
    hole = np.interp(q, Bb, ok.astype(float), left=0, right=0) < 0.999
    return np.where(hole, np.nan, out)


def best_flip(Ba, a, Bb, b):
    """把負電流的磁場反過來，哪個中心 B₀ 疊得最好（平均差最小；至少一半的磁場要重疊）。
    回傳 dict(B0, curve, med = 差的中位數, n, same = 不反過來時差的中位數) 或 None。"""
    ok = np.isfinite(a)
    if ok.sum() < 8 or np.isfinite(b).sum() < 8:
        return None
    need = 0.5 * min(ok.sum(), np.isfinite(b).sum())
    lo, hi = float(min(Ba.min(), Bb.min())), float(max(Ba.max(), Bb.max()))
    best = None
    for c in np.linspace((lo + hi) / 2 - 0.25 * (hi - lo), (lo + hi) / 2 + 0.25 * (hi - lo), 501):
        d = np.abs(a - flipped(Ba, Bb, b, c))
        n = int(np.isfinite(d).sum())
        if n >= max(8, need) and (best is None or np.nanmean(d) < best[0]):
            best = (float(np.nanmean(d)), float(c), n)
    if best is None:
        return None
    f = flipped(Ba, Bb, b, best[1])
    here = np.abs(a - np.interp(Ba, Bb, b, left=np.nan, right=np.nan))
    return dict(B0=best[1], curve=f, n=best[2], med=float(np.nanmedian(np.abs(a - f))),
                same=float(np.nanmedian(here)) if np.isfinite(here).any() else float("nan"))


# ---------------------------------------------------------------- 找另一邊的那一張
def _scan(info):
    """清單記得的掃描範圍 → (電流的方向 1 / −1 / 0 = 兩邊都有, 最大 |I|, 磁場下限, 上限)；不知道 → None。"""
    cur = fld = None
    for name, r in (getattr(info, "ranges", None) or {}).items():
        if M.is_field(name, ""):
            fld = r
        elif "current" in name or M.symbol(name, "A").startswith("I"):
            cur = r
    if cur is None or fld is None:
        return None
    a, b = float(cur[0]), float(cur[1])
    top = max(abs(a), abs(b))
    if not top > 0:
        return None
    return (0 if min(abs(a), abs(b)) > 0.2 * top and a < 0 < b else 1 if b > -a else -1), top, float(fld[0]), float(fld[1])


def find_partner(info, runs, far=40):
    """電流往另一邊掃、磁場範圍和最大電流一樣、溫度一樣的那一張（run 編號最近的）；沒有 → None。"""
    me = _scan(info)
    if me is None or me[0] == 0:
        return None
    best = None
    for r in runs:
        gap = abs(r.run_id - info.run_id)
        if not gap or gap > far or not r.is_2d or r.condition != info.condition or (best and gap >= best[0]):
            continue
        got = _scan(r)
        if got is None or got[0] != -me[0] or abs(got[1] - me[1]) > 0.1 * me[1]:
            continue
        span = max(me[3] - me[2], 1e-12)
        if abs(got[2] - me[2]) > 0.1 * span or abs(got[3] - me[3]) > 0.1 * span:
            continue
        if info.T_K is not None and r.T_K is not None and abs(r.T_K - info.T_K) > 0.03 * max(info.T_K, r.T_K):
            continue
        best = (gap, r.run_id)
    return best[1] if best else None


def open_pair(app):
    """色圖上方的一鍵：選好正、負兩張，切到這個功能。"""
    infos = app._selected_infos()
    if not infos:
        return
    other = find_partner(infos[0], app.all_runs)
    if other is not None:
        app.select_run_ids(sorted([infos[0].run_id, other]))
    app.features.select(NAME)
    if other is None and (_scan(infos[0]) or (0,))[0] != 0:
        app.status("附近沒有找到電流往另一邊掃的那一張：在清單按住 Ctrl 自己點，就會疊在一起", "info")


# ---------------------------------------------------------------- 功能
@analysis("2D", NAME, group="超導 × 磁場", icon="⌁", order=100.5, multi=True, modes=("current_bias",), conditions=("field",), params=[
    P("tr_by", "照什麼描", BY[0], BY, section=FIND,
      tip="dV/dI 的峰：整張圖一起挑一條連續的亮線，跳得明顯的地方最準。原始的 V：每個磁場從 I = 0 往外，V 剛離開零電壓的那一點，慢慢抬起來的地方也描得到"),
    P("tr_static", "不理不隨磁場變的橫線", True, section=FIND,
      tip="同一個電流、六成以上的磁場都有亮線 = 不隨磁場變（引線、接點自己的轉變），不是要描的。要描的那條本來就很平時關掉"),
    P("tr_lo", "只在這段 |I| 找：從（空白 = 不限）", "", section=FIND, tip="照圖上電流軸的單位，例如 50"),
    P("tr_hi", "只在這段 |I| 找：到（空白 = 不限）", "", section=FIND, tip="照圖上電流軸的單位，例如 360（描到別條線上去時用）"),
    P("tr_keep", "亮線要多清楚才描", 2.0, section=FIND, active=lambda p: p.get("tr_by") != BY[2], needs="「照什麼描」有 dV/dI",
      tip="前後幾個磁場的平均清楚程度。尾巴描到雜訊上就調大（2.5～3），描得太短就調小（1.5）"),
    P("tr_k", "V 離開零電壓多少才算（× 雜訊）", 6.0, section=FIND, active=lambda p: p.get("tr_by") != BY[1], needs="「照什麼描」有原始的 V",
      tip="連續三點都超過才算。雜訊大、太早就跳起來時調大（10）；想看更早抬起來的地方調小（4）"),
    P("tr_flip", "加畫：負電流的磁場也反過來（虛線）", False, aux=True, shared=True,
      tip="Ic⁺(B) 和 |Ic⁻|(−B) 疊得起來 = 正負不一樣是磁場造成的。反轉的中心 B₀（殘留磁場）由軟體找最合的"),
    P("tr_exclude", "排除的點（圖上點一下就會加進來）", "", section=FIX, tip="在色圖或右邊點一下描錯的點 = 排除（紅 ×），再點一下放回；斜著拖一個框一次排除一段"),
    P("tr_fix", "手動移過的點（圖上把點上下拖就會加進來）", "", section=FIX, tip="移過的點變成 ◆，再點一下用 ↑ ↓ 細調；右鍵恢復自動"),
    P("range", "色階範圍", LIGHT, [LIGHT, *RANGES], section=SHADE, tip="照描到的線：不隨磁場變的橫線太亮，會把要看的那條壓到看不見，所以照描到的那條決定最亮是多少"),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section=SHADE),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section=SHADE),
    P("cmap", "色盤", "hot", CMAPS, section=SHADE),
], help="選兩張 2D：一張掃 0 → +I、一張掃 0 → −I（同一段磁場）。自動描出隨磁場變的切換電流，不隨磁場變的橫線不理，"
        "負的翻成正的疊在一起。兩種描法：照 dV/dI 的峰、照原始的 V。只選一張、或一筆正負都掃的也可以。")
def ic_trace(fig, items, p):
    parts, views = [], {}
    fixed, gone = parse_marks(p.get("tr_fix")), parse_marks(p.get("tr_exclude"))
    v0 = load_view(items[0])
    fs = v0.f_scale or 1.0
    lo, hi = (None if x is None else abs(x) * fs for x in (to_float(p.get("tr_lo")), to_float(p.get("tr_hi"))))
    static, keep, k = bool(p.get("tr_static", True)), float(p.get("tr_keep") or 2.0), float(p.get("tr_k") or 6.0)
    for it in items:
        m = it.map2d()
        lock = pre_order(m) == 1
        for side, h in halves(m).items():
            s = side_map(h, side, odd=not lock)
            key = ("ic_trace", _fingerprint(s["g"], s["B"], s["V"]), lock, static, lo, hi, keep, k)
            t = dict(_cached(key, lambda s=s, lock=lock: trace(s, lock, static, lo, hi, keep, k)))
            for kind in KINDS:
                y = np.array(t[kind])
                where = {int(r): j for j, r in enumerate(s["row"])}
                put = {where[r]: a for r, a in fixed.get((it.run_id, side, kind), {}).items() if r in where and a is not None}
                for j, a in put.items():
                    y[j] = a
                off = [where[r] for r in gone.get((it.run_id, side, kind), {}) if r in where and np.isfinite(y[where[r]])]
                t["raw_" + kind] = np.array(y)
                y[off] = np.nan
                t[kind], t["moved_" + kind], t["off_" + kind] = y, sorted(set(put) - set(off)), off
            parts.append(dict(s, **t, it=it, run=it.run_id, side=side, m=m, lock=lock))
    if not parts:
        raise ValueError("這張圖的電流點太少，描不出來")
    want = [q for q in KINDS if p.get("tr_by", BY[0]) in (BY[0], BY[1] if q == "d" else BY[2])]
    pos, neg = [q for q in parts if q["side"] > 0], [q for q in parts if q["side"] < 0]
    pair = min(((a, b) for a in pos for b in neg),
               key=lambda q: (q[0]["run"] != q[1]["run"], q[0]["it"].T != q[1]["it"].T, abs(q[0]["run"] - q[1]["run"])), default=None)
    shown = list(pair) if pair else parts[:1]
    many = len(parts) > 2

    gs = fig.add_gridspec(2, 2, height_ratios=[1, 1.05])                    # 上面結果（疊在一起），下面對照（色圖＋描的線）；窄的畫面會照這個順序往下排
    whole = slice(None)
    overs = {q: fig.add_subplot(gs[0, i if len(want) > 1 else whole]) for i, q in enumerate(want)}
    first = overs[want[0]]
    for ax in list(overs.values())[1:]:
        ax.sharex(first)
        ax.sharey(first)
    maps = [fig.add_subplot(gs[1, i if len(shown) > 1 else whole], sharex=first) for i in range(len(shown))]
    fname, _, unit = v0.f_label.partition(" (")
    unit = unit.rstrip(")")
    ylab = f"|{fname}|" + (f" ({unit})" if unit else "")
    d_unit = M.derivative_unit(v0.m.z.unit, v0.m.fast.unit)
    pts = []

    def dots(ax, q, kind, x, col, skip=None, **kw):
        """一條描出來的線 + 排除的（紅 ×）+ 手動移過的（◆，可以再拖）；把點記下來給滑鼠點（skip = 這幾個磁場的不記：同一個地方有另一條線）。"""
        y = q[kind] / fs
        ln, = ax.plot(x, y, color=col, **kw)
        step = float(np.median(np.diff(q["g"]))) / fs
        if q["off_" + kind]:
            ax.plot(x[q["off_" + kind]], q["raw_" + kind][q["off_" + kind]] / fs, "x", ms=5, mew=1.4, color="#ef4444", ls="none", gid="nohover")
        for j in q["moved_" + kind]:
            pid = point_id(q["run"], q["side"], q["row"][j], kind)
            mk, = ax.plot([x[j]], [y[j]], "D", ms=5, color=col, mec="white", mew=0.9, ls="none", zorder=9, gid="nohover")
            mk.lta_drag = Drag("tr_fix", q["run"], axis="y", value=lambda v, _old, pid=pid: _moved(pid, v * fs), group=("fix", pid), step=step / 5,
                               menu=[("恢復自動", lambda _old, pid=pid: {"tr_fix": lambda old: set_fix(old, pid, None)}),
                                     ("排除這一點", lambda _old, pid=pid: {"tr_fix": lambda old: set_fix(old, pid, None),
                                                                     "tr_exclude": lambda old: (old + ", " if str(old or "").strip() else "") + pid})],
                               tip=f"手動移過的點：上下拖曳修改；點一下再按 ↑ ↓ 細調；右鍵恢復自動或排除")
        for j in np.flatnonzero(np.isfinite(q["raw_" + kind]) & (True if skip is None else ~skip)):
            pts.append((float(x[j]), float(q["raw_" + kind][j] / fs), point_id(q["run"], q["side"], q["row"][j], kind), ax, j in q["moved_" + kind]))
        return ln

    ss = v0.s_scale or 1.0
    scale = None
    lines, cards = [], []
    for ax, q in zip(maps, shown):
        v = views.setdefault(q["run"], load_view(q["it"]))
        x = q["B"] / ss
        if scale is None:                                                  # 兩張用同一個色階：比得出來哪邊亮
            if q["lock"]:
                scale, zlab = v.z_scale or 1.0, v.z_label
            else:
                near = np.concatenate([w["D"][np.isfinite(w["D"])] for w in shown])
                scale, du = M.si_scale(np.percentile(np.abs(near), 99) if near.size else 1.0, d_unit, per=fs)
                zlab = f"{M.deriv_symbol(v0.m.z.sym, v0.m.fast.sym)} ({du})"
            top = np.concatenate([_along(w, scale) for w in shown])
        lim = color_limits(q["D"] / scale, p.get("range"), p.get("vmin", 0.0), p.get("vmax", 1.0)) if p.get("range", LIGHT) != LIGHT else \
            (0.0, float(np.percentile(top, 80))) if top.size and np.percentile(top, 80) > 0 else color_limits(q["D"] / scale, RANGES[0])
        add_map(fig, ax, np.tile(x[:, None], (1, len(q["gm"]))), np.tile(q["gm"] / fs, (len(x), 1)), q["D"] / scale, p.get("cmap", "hot"), lim, zlab)
        style = {"d": dict(color_="#22d3ee", lw=1.3, ls="-", marker="o", ms=2.2, label=KINDS["d"]),
                 "v": dict(color_="#4ade80", lw=1.4, ls=":", marker="", label=KINDS["v"])}
        for kind in want:
            st = dict(style[kind])
            dots(ax, q, kind, x, st.pop("color_"), skip=np.isfinite(q["raw_d"]) if kind == "v" and "d" in want else None, **st)
        ax.set_title(("I > 0" if q["side"] > 0 else "I < 0 翻成正的") + f"（run {q['run']}）", fontsize=9)
        ax.set_ylabel(ylab)
        ax.set_xlabel(v0.s_label)
    if len(want) > 1:
        maps[0].legend(fontsize=7, loc="upper right")

    flips = {}
    for kind, ax in overs.items():
        for q in parts:
            who = "I > 0" if q["side"] > 0 else "I < 0 翻成正的"
            col = q["it"].color if many else COL[q["side"]]
            dots(ax, q, kind, q["B"] / ss, col, lw=1.1, ls="-" if q["side"] > 0 or not many else "--", marker="o" if q["side"] > 0 else "s", ms=3,
                 label=f"{who}　" + (q["it"].label if many else f"run {q['run']}"))
        if pair:
            a, b = pair
            fl = flips[kind] = best_flip(a["B"], a[kind], b["B"], b[kind])
            if fl and p.get("tr_flip"):
                ax.plot(a["B"] / ss, fl["curve"] / fs, "--", lw=1.4, color="0.35", label="I < 0，磁場也反過來", gid="nohover")
                ax.axvline(fl["B0"] / ss, color="0.6", lw=0.9, ls=":", gid="nohover")
        ax.set_ylabel(f"Ic ({unit})" if unit else "Ic")
        ax.set_title(KINDS[kind], fontsize=9)
        ax.set_ylim(bottom=0)
        ax.set_xlabel(v0.s_label)
        if any(np.isfinite(q[kind]).any() for q in parts):
            ax.legend(fontsize=7)

    bn, _, bu = v0.s_label.partition(" (")
    bu = bu.rstrip(")")
    bn = M.plain(bn)
    rng = lambda y, B: f"{B[np.isfinite(y)].min() / ss:.3g} ~ {B[np.isfinite(y)].max() / ss:.3g} {bu}"      # noqa: E731
    cur = lambda x: f"{x / fs:.4g} {unit}"      # noqa: E731
    if pair:
        lines.append(f"正：run {pair[0]['run']}，負：run {pair[1]['run']}" if pair[0]["run"] != pair[1]["run"] else f"run {pair[0]['run']}：正、負各一半")
        lines += _warn(pair)
    for q in parts:
        if q["bands"]:
            lines.append(f"run {q['run']}（{'I > 0' if q['side'] > 0 else 'I < 0'}）不隨磁場變的橫線，沒有描：" + "、".join(
                cur(a) if b - a < 1e-3 * abs(b) else f"{a / fs:.4g} ~ {cur(b)}" for a, b in q["bands"]))
    for q in parts:
        if q["Rs"] and "v" in want:
            lines.append(f"run {q['run']}：超導的時候也有 {q['Rs']:.3g} Ω（線路串聯的電阻），照原始的 V 描之前先扣掉")
    for kind in want:
        lines.append("")
        lines.append(f"{KINDS[kind]}：")
        for q in parts:
            y, n = q[kind], int(np.isfinite(q[kind]).sum())
            who = f"  run {q['run']}（{'I > 0' if q['side'] > 0 else 'I < 0'}）"
            lines.append(who + (f"描到 {n} / {len(y)} 個磁場（{rng(y, q['B'])}），最大 {cur(np.nanmax(y))}" if n else "描不到（" + _why(kind) + "）")
                         + (f"；{len(q['moved_' + kind])} 點是你移的" if q["moved_" + kind] else "") + (f"；排除 {len(q['off_' + kind])} 點" if q["off_" + kind] else ""))
        if pair:
            got = _compare(pair, kind, flips.get(kind), ss, fs, bn, bu, unit)
            lines += got[0]
            cards = cards or got[1]
    if pair and len(want) == 2:
        gap = np.concatenate([np.abs(q["d"] - q["v"]) for q in pair])
        if np.isfinite(gap).any():
            lines += ["", f"兩種描法的差：中位數 {cur(np.nanmedian(gap))}（一個電流點 {cur(float(np.median(np.diff(pair[0]['g']))))}）。"
                      "dV/dI 的峰在跳變的中間，原始的 V 在剛離開零電壓的地方，差半格是正常的"]
    if not cards:
        for q in shown:
            y = q[want[0]]
            if np.isfinite(y).any():
                cards.append(("Ic⁺ 最大" if q["side"] > 0 else "|Ic⁻| 最大", fmt_current(float(np.nanmax(y)))))
    return Result(text="\n".join(lines), cards=cards[:4], export=_tables(parts, want, pair, flips, v0),
                  pick=dict(ax=maps[0], axes=[*maps, *overs.values()], key="tr_exclude", points=pts, label="點", box=True,
                            move=lambda pid, yv: _moved(pid, yv * fs), moved=lambda pid: ("fix", pid)) if pts else None,
                  hint="描錯的點：上下拖到對的位置（變 ◆）、點一下 = 排除（紅 ×）、斜著拖 = 框一段一起排除；描到別條線：參數區「只在這段 |I| 找」")


def _along(q, scale):
    """描到的那條線上的 dV/dI（決定色圖要多亮）；還沒描到 → 空的。"""
    ok = np.isfinite(q["d"])
    if not ok.any():
        return np.array([])
    j = np.clip(np.searchsorted(q["gm"], q["d"][ok]), 0, len(q["gm"]) - 1)
    r = np.flatnonzero(ok)
    v = np.nanmax([np.abs(q["D"][r, np.clip(j + s, 0, len(q["gm"]) - 1)]) for s in (-1, 0, 1)], axis=0) / scale
    return v[np.isfinite(v)]


def _why(kind):
    return "看不到連續的亮線：試試「亮線要多清楚」調小，或「不理橫線」關掉" if kind == "d" else "V 一直沒有離開零電壓，或整段都被不隨磁場變的橫線擋住"


def _warn(pair):
    a, b = pair
    out = []
    if a["out"] != b["out"]:
        out.append("⚠ 一邊往外掃、一邊往回掃：切換電流和回復電流本來就不一樣大，差距不全是不對稱")
    ta, tb = a["it"].T, b["it"].T
    if a["run"] != b["run"] and ta is not None and tb is not None and abs(ta - tb) > 0.02 * max(ta, tb):
        out.append(f"⚠ 兩張的溫度不一樣（{ta:g} K、{tb:g} K）")
    return out


def _compare(pair, kind, fl, ss, fs, bn, bu, unit):
    """同一個磁場差多少、反過來差多少 → (文字, 結果卡)。"""
    a, b = pair
    here = np.interp(a["B"], b["B"], b[kind], left=np.nan, right=np.nan)
    d, s = a[kind] - here, a[kind] + here
    step = float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))
    if not np.isfinite(d).any():
        return ["  正、負沒有同一個磁場都描到的，沒辦法比"], []
    j = int(np.nanargmax(np.abs(d)))
    eta = 100 * d[j] / s[j] if s[j] > 0 else float("nan")
    lines = [f"  同一個磁場：差最多 {d[j] / fs:+.4g} {unit}（{bn} = {a['B'][j] / ss:.3g} {bu}，Ic⁺ {a[kind][j] / fs:.4g}、|Ic⁻| {here[j] / fs:.4g}），η = {eta:+.0f} %"]
    cards = [("差最多", f"{d[j] / fs:+.4g} {unit}"), ("η", f"{eta:+.0f} %")]
    if fl:
        b0 = f"{fl['B0'] / ss:.3g} {bu}"
        med = f"{fl['med'] / fs:.3g} {unit}" if fl["med"] >= 0.5 * step else f"不到半個電流點（{0.5 * step / fs:.3g} {unit}）"
        lines.append(f"  把負電流的磁場反過來（中心 B₀ = {b0}）：差的中位數 {fl['same'] / fs:.3g} {unit} → {med}（{fl['n']} 個磁場）")
        if np.isfinite(fl["same"]) and fl["same"] <= 1.5 * step:
            lines.append("  = 不反過來就差不到兩個電流點：看不出正負不對稱")
        elif fl["med"] <= max(0.35 * fl["same"], 2.0 * step) and fl["med"] < fl["same"]:
            lines.append("  = 反過來就疊得起來：正負不一樣是跟著磁場走的（Ic⁺(B) ≈ |Ic⁻|(−B)），中心就是真正的零磁場")
        else:
            lines.append("  = 反過來還是疊不起來：不全是磁場造成的（兩張之間溫度或磁通飄了、發熱，或樣品本身不對稱）")
        cards += [("磁場反過來差", f"{fl['med'] / fs:.3g} {unit}" if fl["med"] >= 0.5 * step else f"< {0.5 * step / fs:.3g} {unit}"), ("中心 B₀", b0)]
    return lines, cards


def _tables(parts, want, pair, flips, v0):
    """⇩ CSV：每一筆一張表（單位和圖上一樣）；正負一對的再多一張並排的。"""
    ss, fs = v0.s_scale or 1.0, v0.f_scale or 1.0
    bl, un = M.plain(v0.s_label), v0.f_label.partition("(")[2].rstrip(")").replace("μ", "u")
    names = {"d": f"dV/dI peak ({un})", "v": f"V onset ({un})"}
    out = {}
    for q in parts:
        rows = [[q["B"][j] / ss] + [q[k][j] / fs for k in want] for j in range(len(q["B"]))]
        out[f"Ic_{'plus' if q['side'] > 0 else 'minus'}_run{q['run']}"] = ([bl] + [("Ic+ " if q["side"] > 0 else "|Ic-| ") + names[k] for k in want], rows)
    if pair:
        a, b = pair
        head, cols = [bl], [a["B"] / ss]
        for k in want:
            head += [f"Ic+ {names[k]}", f"|Ic-| {names[k]}"]
            cols += [a[k] / fs, np.interp(a["B"], b["B"], b[k], left=np.nan, right=np.nan) / fs]
            if flips.get(k):
                head.append(f"|Ic-| flipped B {names[k]}")
                cols.append(flips[k]["curve"] / fs)
        out = {"Ic": (head, [list(r) for r in zip(*cols)]), **out}
    return out


__all__ = ["NAME", "trace", "side_map", "best_flip", "flipped", "parse_marks", "point_id", "fix_value"]
