"""接面和 bulk 的轉變分開描，看接面有沒有超出 bulk（v2.181.0，使用者 2026-12-28）。

「實際量測的樣品有幾個 bulk 電流……高溫時 Fraunhofer 都會在整個 bulk 裡，低溫時他會超出 bulk……將描繪出來的點提取作圖」

圓點 = 接面：電壓剛離開 0 的那一點（和「描出隨磁場變的 Ic」同一套，手動移過、排除的也共用）。方塊 = bulk：不隨磁場動的亮線（core/bulkline.py），可以有好幾條。
接面比 bulk 高的那幾個磁場看不到 bulk 的線：電流過了那條線還是零電壓，等接面一有電阻，兩個一起轉變。所以那條線不一定是 bulk 自己的臨界電流，
這一頁把判斷要用的數字一起寫出來（過了 bulk 那條線還有沒有電阻、那時候接面發熱多少）。

兩個入口：2D（磁場 × 電流的色圖，可以選好幾個溫度）；1D（很多筆固定磁場的 IV，顏色 = 磁場）。算的、畫的是同一套。
"""
from __future__ import annotations

import numpy as np

from ..core import bulkline as BL
from ..core.common import fmt_T
from ..core import hues as HU
from ..core import leftout as LO
from ..core import measurement as M
from ..core import ridge as RD
from ..core.registry import P, Result, analysis, sharp
from ..analysis1d._common import crossed
from ._common import cmap_param, _cached, _fingerprint, add_map, fmt_current, load_view, near_T
from . import _izero as I0
from . import _merge as MG
from . import _small as SM
from . import ic_trace as T

NAME = "接面和 bulk 的轉變（接面有沒有超出 bulk）"
NAME_1D = "接面和 bulk 的轉變對磁場（很多筆 IV）"
COLOR = ["自動（一個溫度：照磁場；好幾個：照溫度）", "照磁場", "照溫度"]
MAPS = 4                 # 最多放幾張色圖對照
FIELD_CMAP = "turbo"


# ---------------------------------------------------------------- 算
def _settings(p):
    return dict(p, tr_static=True, tr_by=T.BY[0], tr_on=T.ONSET[0], tr_at=T.AT[0], tr_keep=2.0, tr_fill=False, tr_use=T.USE[0])      # 接面 = 最先跳的那一條（很小的一步也算；v2.205.0：編的資料對的從 86 % 變 97 %）


def _finish(q):
    """一邊的描線 → 多幾個欄位：jc（接面；照原始的 V，描不到才用 dV/dI 的峰）、kind、bulk [[…]…]、base（最低那條 bulk）、over（接面比它高的磁場）。"""
    n = len(q["B"])
    use_v = np.isfinite(q["v"])
    bulk = T.bulk_lines(q)
    step = float(np.median(np.diff(q["g"])))
    base = float(np.nanmedian(bulk[0])) if bulk else np.nan
    if bulk:                                                                # 電壓從 bulk 那條線才開始離開 0：不知道是不是接面的
        with np.errstate(invalid="ignore"):
            on = use_v & (np.abs(q["v"] - base) <= 2.0 * step + 0.01 * base)
            later = on & (q["d"] > base + 4.0 * step)                       # bulk 先轉變，接面後來才轉變（亮線在上面）：用亮線
        for a, b in BL.groups(on):
            if b - a >= 3:                                                  # 連著好幾個磁場都停在 bulk 那條線：不是剛好穿過去
                later[a:b + 1] = True
        later[q["moved_v"]] = False                                         # 自己拖過的照自己的
        use_v &= ~later
    else:
        later = np.zeros(n, bool)
    jc = np.where(use_v, q["v"], q["d"])
    if later.any():                                                         # bulk 先轉變的那幾個磁場：接面在它上面，亮線接著找
        with np.errstate(invalid="ignore"):
            fill = later & ~(q["d"] > base + 4.0 * step)
        jc = np.where(fill, _above(q, later, max(float(np.nanmedian(b)) for b in bulk) + 3.0 * step), jc)
        jc[q["off_d"]] = np.nan
    with np.errstate(invalid="ignore"):
        over = np.isfinite(jc) & (jc > base + step) if bulk else np.zeros(n, bool)
    q.update(jc=jc, kind=np.where(use_v, "v", "d"), bulk=bulk, base=base, over=over, step=step, first=later, lost=later & ~np.isfinite(jc))
    q["unsure"] = bool(q["lost"].sum() >= 3 and q["lost"].sum() > 0.5 * later.sum())
    q.update(_heat(q))
    return q


def _above(q, rows, lo):
    """bulk 已經轉變、接面還沒的那幾個磁場（rows）：在 lo 以上找一條連續的亮線 → 每個磁場的電流（找不到 = NaN）。"""
    out, i = np.full(len(q["B"]), np.nan), np.flatnonzero(rows)
    A, ga, _f = T._coarse(q["g"], q["V"], q["D"], q["gm"], q["lock"])
    if len(i) < 4:
        return out
    score = np.where(ga >= lo, RD.peaks_score(A[i]), 0.0)
    path = RD.tidy(RD.best_path(score), score, keep=2.0)
    out[i] = np.where(path >= 0, ga[np.maximum(path, 0)], np.nan)
    return out


def _heat(q):
    """接面沒有超出的磁場：電流快到 bulk 那條線時，接面上的電壓 [V] 和發熱 I·V [W]（四點量到的電壓；線路的串聯電阻先扣掉）。
    超出的磁場：從 bulk 那條線到接面轉變之間，電阻是多少 [Ω]（0 = 還是超導）；still = 同樣的電流，別的磁場是多少。"""
    out = dict(volt=np.full(len(q["B"]), np.nan), heat=np.full(len(q["B"]), np.nan), rest=np.nan, other=np.nan)
    if not q["bulk"] or q["lock"]:
        return out
    g, W = q["g"], q["V"] - q["Rs"] * q["g"]
    n0 = max(3, min(int(0.03 * len(g)), 12))
    with np.errstate(all="ignore"):
        W = W - np.nanmedian(W[:, :n0], axis=1)[:, None]
    low = q["bulk"][0]
    for i in np.flatnonzero(np.isfinite(low) & ~q["over"] & np.isfinite(q["jc"])):
        if q["jc"][i] < low[i] - 4 * q["step"]:
            j = int(np.searchsorted(g, low[i] - 2.0 * q["step"]))
            out["volt"][i] = abs(float(np.nanmedian(W[i, max(j - 2, 0):j + 1])))
            out["heat"][i] = out["volt"][i] * g[j]
    past = [i for i in np.flatnonzero(q["over"]) if q["jc"][i] > q["base"] + 6 * q["step"]]
    if past:
        slope = []
        for i in past:
            k = (g >= q["base"]) & (g <= q["jc"][i] - q["step"]) & np.isfinite(W[i])
            if k.sum() >= 4:
                slope.append(float(np.polyfit(g[k], W[i][k], 1)[0]))
        out["rest"] = float(np.median(np.abs(slope))) if slope else np.nan
        hi = float(np.nanmax(q["jc"]))
        k = (g >= max([np.nanmedian(b) for b in q["bulk"]]) + 3 * q["step"]) & (g <= hi)
        rows = np.flatnonzero(~q["over"] & np.isfinite(low))
        if k.sum() >= 4 and len(rows):
            z = W[np.ix_(rows, np.flatnonzero(k))]
            z = z[np.isfinite(z).all(axis=1)]
            if len(z):
                out["other"] = float(np.median(np.polyfit(g[k], z.T, 1)[0]))
    return out


def parts_2d(items, p):
    out, pp = [], _settings(p)
    for it in items:
        m = sharp(it).map2d()
        fs = load_view(it).f_scale or 1.0
        out += [_finish(dict(q, it=it, run=it.run_id, runs=MG.origin(dict(q, run=it.run_id)), ids=q["row"], T=it.T, m=m)) for q in T.item_parts(m, pp, fs, it.run_id)]
    return out


def parts_1d(items, p, fs):
    """很多筆固定磁場的 IV → 一個溫度、一邊電流一份（和 2D 的一邊同一種格式，一列 = 一筆）。同一筆來回掃的用往外掃的那一段。電流零點在這裡就扣掉（i0 = 這一邊移了多少）。"""
    from ..analysis1d.mirror import halves, pick
    from ..core.runfilter import field_settings
    lo, hi = (None if x is None else abs(x) * fs for x in (T.to_float(p.get("tr_lo")), T.to_float(p.get("tr_hi"))))
    k = float(p.get("tr_k") or 6.0)
    fixed, gone = T.parse_marks(p.get("tr_fix")), T.parse_marks(p.get("tr_exclude"))
    sets, axes = [], set()
    for it in items:
        said = field_settings(getattr(it.info, "exp_name", ""))
        c = sharp(it).curve()
        B = said[0][1] if said else 0.0
        axes |= {said[0][0]} if said else set()
        off = I0.value(p, fs, it.run_id)
        two = halves(c.x.values + off, c.y.values)
        use, _same = pick([dict(q, run=it.run_id) for q in two], "只比往外掃（0 → 最大）")
        for h in use or two[:2]:
            home = next((s for s in sets if s["side"] == h["side"] and near_T(s["T"], it.T)), None)
            if home is None:
                home = dict(side=h["side"], T=it.T, rows=[], B=[], its=[], out=True, off=[])
                sets.append(home)
            home["off"].append(off)
            home["rows"].append((h["x"], h["y"]))
            home["B"].append(B)
            home["its"].append(it)
    out = []
    for s in sets:
        if len(s["rows"]) < 5:
            continue
        q = T.side_map(dict(B=np.array(s["B"]), rows=s["rows"], out=True), s["side"], odd=True)
        t = _cached(("bj", _fingerprint(q["g"], q["B"], q["V"]), lo, hi, k), lambda: T.trace(q, False, True, lo, hi, 2.0, k), T._FOUND, 300)
        t = dict(t)
        t.update(SM.kinds(t, float(np.median(np.diff(q["g"]))), 1))
        t["bands"] = SM.bands(t, float(np.median(np.diff(q["g"]))))
        its = [s["its"][i] for i in q["row"]]
        by = [s["side"] * s["off"][i] for i in q["row"]]
        for kind in ("d", "v"):
            y = np.array(t[kind])
            moved, off = [], []
            for i, it in enumerate(its):
                mine = (it.run_id, s["side"], kind + "s" * bool(t["swap"][i]))
                a = fixed.get(mine, {}).get(0)
                if a is not None:
                    y[i] = a + by[i]                                        # 記的是設定的電流
                    moved.append(i)
                if 0 in gone.get(mine, {}) and np.isfinite(y[i]):
                    off.append(i)
            t["raw_" + kind] = np.array(y)
            y[off] = np.nan
            t[kind], t["moved_" + kind], t["off_" + kind] = y, [i for i in moved if i not in off], off
        out.append(_finish(dict(q, **t, side=s["side"], lock=False, it=its[0], its=its, run=its[0].run_id, runs=np.array([i.run_id for i in its]),
                                ids=np.zeros(len(its), int), T=s["T"], i0=by[0], mid_on=False, one_off=len(set(by)) == 1)))
    return out, axes


def _zero_1d(parts):
    """很多筆固定磁場的 IV 合起來就是一張圖：同溫度的正、負 → 電流零點偏多少（I0.look）；配不成對、每一筆扣的不一樣 → None。"""
    pairs = [(a, b) for a in parts if a["side"] > 0 for b in parts if b["side"] < 0 and near_T(a["T"], b["T"]) and a["one_off"] and b["one_off"]]
    return I0.look(pairs) if pairs else None


def _with_zero(res, zero, parts, p, fs, unit, runs):
    """結果前面加電流零點那一行、圖上方加按鈕（v2.207.0）。"""
    top = max((float(np.nanmax(v)) for q in parts for v in [q["jc"], *q["bulk"]] if np.isfinite(v).any()), default=0.0)
    said, why = I0.brief(zero, p, fs, unit, runs, top)
    res.text = "\n".join([*said, res.text])
    res.actions = [(t, T.stay(f)) for t, f in I0.buttons(zero, p, fs, unit, runs)] + list(res.actions or [])
    if why:
        res.doubt = {**{n: why for n, _v in res.cards if n in ("接面最大", "bulk")}, **(res.doubt or {})}
    return res


def summary(q):
    """一份 → dict(peak, at = 在哪個磁場, bulk = 每一條的中位數, ratio, share = 超出的磁場佔幾成, lo, hi = 從哪裡到哪裡)。描不到接面 → None。"""
    if not np.isfinite(q["jc"]).any():
        return None
    k = int(np.nanargmax(q["jc"]))
    lev = [float(np.nanmedian(b)) for b in q["bulk"]]
    o = np.flatnonzero(q["over"])
    return dict(peak=float(q["jc"][k]), at=float(q["B"][k]), bulk=lev, ratio=float(q["jc"][k]) / lev[0] if lev else np.nan,
                share=len(o) / len(q["B"]), lo=float(q["B"][o[0]]) if len(o) else np.nan, hi=float(q["B"][o[-1]]) if len(o) else np.nan)


def crossing(rows):
    """[(溫度, 接面最大, bulk 每一條)…]（同一邊、由低溫到高溫）→ [(第幾條 bulk, 低的溫度, 高的溫度, 內插的交叉溫度)…]：
    接面從比 bulk 高變成比它低的那兩個相鄰溫度之間。兩個溫度中間用直線內插，只是大約。"""
    out = []
    rows = sorted((r for r in rows if r[0] is not None and r[2]), key=lambda r: r[0])
    for a, b in zip(rows, rows[1:]):
        if len(a[2]) != len(b[2]):                                            # 看得到的條數不一樣：只比最低的那條
            pairs = [(0, a[2][0], b[2][0])]
        else:
            pairs = [(k, x, y) for k, (x, y) in enumerate(zip(a[2], b[2]))]
        for k, x, y in pairs:
            u, v = a[1] - x, b[1] - y
            if u > 0 >= v and b[0] > a[0]:
                out.append((k, a[0], b[0], a[0] + (b[0] - a[0]) * u / (u - v)))
    return out


# ---------------------------------------------------------------- 畫
def _thin(n, B, want, span):
    """線全部畫，記號隔幾個放一個：want = 使用者填的間隔（磁場，圖上的單位）；沒填就大約 45 個。"""
    if want and span > 0 and n > 1:
        return max(1, int(round(want / (span / (n - 1)))))
    return max(1, int(np.ceil(n / 45)))


def _main(ax, parts, names, cols, by_field, ss, fs, p, norm):
    """主圖：圓點 = 接面、方塊 = bulk。→ 給滑鼠點的點 [(x, y, id, ax, 移過嗎)…]。"""
    import matplotlib
    cm, pts = matplotlib.colormaps[FIELD_CMAP] if hasattr(matplotlib, "colormaps") else matplotlib.cm.get_cmap(FIELD_CMAP), []
    for q, name, col in zip(parts, names, cols):
        x, y = q["B"] / ss, q["jc"] / fs
        gap = _thin(len(x), x, T.to_float(p.get("bj_gap")), float(np.ptp(x)))
        dots = np.zeros(len(x), bool)
        dots[::gap] = True
        dots |= np.isin(np.arange(len(x)), q["moved_v"] + q["moved_d"])
        hollow = q["side"] < 0
        ax.plot(x, y, color="0.68" if by_field else col, lw=1.2, ls="--" if hollow else "-", label=None if by_field else name, zorder=2)
        for k, b in enumerate(q["bulk"]):
            ok = np.isfinite(b)
            ax.plot(x, np.where(ok, b, np.nan) / fs, color="0.68" if by_field else col, lw=1.0, ls=":", gid="nohover", zorder=1)
            if q["over"].any() and ok.any():                                # 被接面蓋住的那一段：淡的虛線接起來
                ax.plot(x[ok], b[ok] / fs, color="0.8", lw=0.8, ls=(0, (4, 4)), gid="nohover", zorder=0)
            i = np.flatnonzero(ok & dots)
            c = cm(norm(x[i])) if by_field else [col] * len(i)
            ax.scatter(x[i], b[i] / fs, marker="s", s=20, c="none" if hollow else c, edgecolors=c if hollow else "black" if by_field else c, linewidths=0.8, zorder=3, gid="nohover")
        i = np.flatnonzero(np.isfinite(y) & dots)
        c = cm(norm(x[i])) if by_field else [col] * len(i)
        ax.scatter(x[i], y[i], marker="o", s=30, c="none" if hollow else c, edgecolors=c if hollow else "black" if by_field else c, linewidths=0.8, zorder=4, gid="nohover")
        for kind in ("v", "d"):
            for j in q["off_" + kind]:
                if q["kind"][j] == kind or not np.isfinite(q["jc"][j]):
                    crossed(ax, [x[j]], [q["raw_" + kind][j] / fs])
            for j in np.flatnonzero(np.isfinite(q["raw_" + kind])):
                if q["kind"][j] == kind or j in q["off_" + kind]:
                    pts.append((float(x[j]), float(q["raw_" + kind][j] / fs), T.point_id(q["runs"][j], q["side"], q["ids"][j], kind, q["swap"][j]), ax, j in q["moved_" + kind]))
    return pts


def _legend(ax, parts, by_field, n):
    from matplotlib.lines import Line2D
    h = [Line2D([], [], color="0.5", marker="o", mfc="white", mec="black", ms=5.5, label="接面（剛離開零電壓）")]
    if any(q["bulk"] for q in parts):
        h.append(Line2D([], [], color="0.5", ls=":", marker="s", mfc="white", mec="black", ms=5, label="bulk（不隨磁場動）"))
    if len({q["side"] for q in parts}) > 1:
        h.append(Line2D([], [], color="0.5", ls="--", marker="o", mfc="none", ms=5.5, label="I < 0 翻成正的"))
    if not by_field:
        h += [w for w in ax.get_legend_handles_labels()[0]]
    top = ax.get_ylim()[1]
    cols = min(len(h), 3)
    ax.set_ylim(0, top * (1.04 + 0.075 * -(-len(h) // cols)))
    ax.legend(handles=h, fontsize=7.5, ncol=cols, loc="upper center", columnspacing=1.2, handlelength=1.9)


def _versus_T(ax, rows, fs, unit, cross):
    """最大的接面 Ic 和每一條 bulk 對溫度。rows：[(溫度, 接面最大, bulk…, 哪一邊)…]。"""
    for side, dash, tag in ((1, "-", ""), (-1, "--", "（I < 0）")):
        one = sorted((r for r in rows if r[3] == side), key=lambda r: r[0])
        if not one:
            continue
        t = [r[0] for r in one]
        ax.plot(t, [r[1] / fs for r in one], "o" + dash, color=HU.JUNCTION, ms=5, label="接面最大" + tag)
        for k in range(max(len(r[2]) for r in one)):
            ax.plot(t, [r[2][k] / fs if len(r[2]) > k else np.nan for r in one], "s" + (":" if side > 0 else "--"), color=HU.BULK, ms=4.5, alpha=1 - 0.25 * k,
                    label=f"bulk 第 {k + 1} 條" + tag)
    for x in sorted({round(c[3], 3) for c in cross})[:2]:
        ax.axvline(x, color="0.55", lw=0.9, ls=":", gid="nohover")
    ax.set_xlabel("T (K)")
    ax.set_ylabel(f"I ({unit})" if unit else "I")
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=7)


# ---------------------------------------------------------------- 文字
def _power(w):
    for s, u in ((1e-3, "mW"), (1e-6, "μW"), (1e-9, "nW"), (1e-12, "pW")):
        if abs(w) >= s:
            return f"{w / s:.3g} {u}"
    return f"{w / 1e-15:.3g} fW"


def _volt(v):
    return f"{v * 1e3:.3g} mV" if abs(v) >= 1e-3 else f"{v * 1e6:.3g} μV" if abs(v) >= 1e-6 else f"{v * 1e9:.3g} nV"


def _story(q, name, s, cur, bu, ss):
    """一份 → 幾行字。"""
    if s is None:
        return [f"{name}：描不到接面的轉變（電壓一直沒有離開 0，或離開的地方和 bulk 分不開）"]
    if not s["bulk"]:
        return [f"{name}：接面最大 {cur(s['peak'])}；沒有看到不隨磁場動的線（bulk 比掃的電流高、或轉變太寬）"]
    out = [f"{name}：接面最大 {cur(s['peak'])}（{s['at'] / ss:.3g} {bu}），bulk {'、'.join(cur(b) for b in s['bulk'])} → " + (
        f"接面超出 bulk，最多是它的 {s['ratio']:.2f} 倍" if q["over"].any() else
        "接面最高的地方看不出來" if q["unsure"] else f"接面都在 bulk 裡面，最多到它的 {100 * s['ratio']:.0f} %")]
    if q["unsure"]:
        b = q["B"][q["lost"]] / ss
        out.append(f"  ⚠ {b.min():.3g} ~ {b.max():.3g} {bu} 有 {int(q['lost'].sum())} 個磁場，電壓從 bulk 那條線才開始出現：bulk 先轉變，接面在它上面多少看不出來，接面最大只是「至少」")
    if q["over"].any():
        out.append(f"  超出的磁場：{s['lo'] / ss:.3g} ~ {s['hi'] / ss:.3g} {bu}（{int(q['over'].sum())} / {len(q['B'])} 個）")
    if np.isfinite(q["rest"]) and np.isfinite(q["other"]) and q["other"] > 0:
        if q["rest"] < 0.1 * q["other"]:
            out.append(f"  那些磁場裡，電流過了 bulk 那條線電阻還是 0（量到 {q['rest']:.1g} Ω；同樣電流，別的磁場 {q['other']:.3g} Ω）"
                       f"：bulk 至少撐得到 {cur(s['peak'])}，{cur(s['bulk'][0])} 不是它自己的臨界電流，要接面先有電阻才會出現")
        else:
            out.append(f"  那些磁場裡，過了 bulk 那條線就有 {q['rest']:.3g} Ω：bulk 自己先轉變，接面後來才轉變。{cur(s['bulk'][0])} 就是 bulk 自己的臨界電流，和接面有沒有電阻無關")
    ok = np.isfinite(q["heat"])
    if ok.sum() >= 3:
        w = q["heat"][ok]
        a, b = np.percentile(w, [5, 95])
        x, y = np.percentile(q["bulk"][0][ok], [5, 95])
        out.append(f"  其他磁場：電流到 bulk 那條線時，接面上已經有 {_volt(float(np.median(q['volt'][ok])))}，發熱 {_power(float(np.median(w)))}（各個磁場 {_power(float(a))} ~ {_power(float(b))}）")
        if q["over"].any() and a > 0 and q["rest"] < 0.1 * q["other"]:        # 發熱越多應該越早轉變：發熱差很多、線卻不動 → 不像單純發熱
            out.append(f"  發熱差 {b / a:.1f} 倍，bulk 那條線只差 {100 * (y - x) / np.median([x, y]):.1f} %：" + (
                "不像單純的發熱（發熱多的磁場應該明顯比較早轉變），可能是接面有電阻之後電流重新分配" if b / a > 1.6 and (y - x) < 0.04 * y else
                "每個磁場的發熱差不多，光看這一張分不出是不是發熱造成的" if b / a <= 1.6 else "線跟著發熱動，像是發熱造成的" if _follows(q["heat"][ok], q["bulk"][0][ok]) else "看不出線有沒有跟著發熱動"))
    return out


def _follows(w, y):
    """發熱多的磁場，bulk 的線比較低嗎（等級相關 < −0.5）。"""
    r = [np.argsort(np.argsort(v)).astype(float) for v in (w, y)]
    return bool(np.corrcoef(r[0], r[1])[0, 1] < -0.5) if len(w) >= 8 else False


def _report(fig_parts, names, rows, cross, cur, bu, ss):
    lines = []
    if cross:
        a, b = min(c[1] for c in cross), max(c[2] for c in cross)
        t = sorted(c[3] for c in cross)
        lines += [f"接面和 bulk 在 {a:.3g} ~ {b:.3g} K 之間交叉，直線內插大約 {t[0]:.3g}" + (f" ~ {t[-1]:.3g}" if t[-1] - t[0] > 0.01 * t[0] else "") + " K"
                  + ("（相鄰兩個溫度內插的，中間多量幾個才準）" if len({c[1] for c in cross}) == 1 else "")]
    if len(rows) > 1:
        from .ic_trace import text_table
        most = max((len(r["bulk"]) for r in rows if r), default=0)
        table = [["", "接面最大", *[f"bulk {k + 1}" for k in range(most)], "接面 ÷ bulk", "超出的磁場"]]
        for n, r in zip(names, rows):
            if r:
                table.append([n, cur(r["peak"]), *[cur(r["bulk"][k]) if len(r["bulk"]) > k else "—" for k in range(most)], f"{r['ratio']:.2f}" if r["bulk"] else "—",
                              f"{r['lo'] / ss:.3g} ~ {r['hi'] / ss:.3g} {bu}" if np.isfinite(r["lo"]) else "沒有"])
        lines += text_table(table) + [""]
    for q, n, r in zip(fig_parts, names, rows):
        lines += _story(q, n, r, cur, bu, ss)
    return lines


def _advice(parts, rows, cross):
    out, Ts = [], sorted({q["T"] for q in parts if q["T"] is not None})
    if cross:
        a, b = cross[0][1], cross[0][2]
        n = max(3, int(np.ceil((b - a) / 0.2)))
        if (b - a) / a > 0.06:
            out.append(f"在 {a:.3g} 和 {b:.3g} K 之間再量 {n - 1} 個溫度（每 {(b - a) / n:.2g} K 一張）：看接面和 bulk 是不是真的在內插的地方交叉")
    elif len(Ts) == 1 and any(r and r["bulk"] for r in rows):
        over = any(q["over"].any() for q in parts)
        out.append(f"再量一個比較{'高' if over else '低'}的溫度，一起選起來比：接面通常變得比 bulk 快，兩個會交叉")
    if any(q["over"].any() for q in parts):
        out.append("電流再往回掃一張（最大 → 0）：如果 bulk 那條線是接面發熱造成的，往回掃會到更小的電流才回到超導")
        out.append("只量同一片 bulk 上的兩個接點（中間沒有接面）：量到的才是 bulk 自己的臨界電流")
    return out


def _tables(parts, names, rows):
    most = max((len(q["bulk"]) for q in parts), default=0)
    head = ["run", "T_K", "side", "B_T", "I_junction_A", "junction_from", *[f"I_bulk{k + 1}_A" for k in range(most)], "above_bulk", "V_at_bulk_V", "P_at_bulk_W"]
    blank = lambda v: float(v) if np.isfinite(v) else ""      # noqa: E731
    body = [[int(q["runs"][j]), q["T"] if q["T"] is not None else "", "I>0" if q["side"] > 0 else "I<0", float(q["B"][j]), blank(q["jc"][j]),
             ("onset_V" if q["kind"][j] == "v" else "peak_dVdI") if np.isfinite(q["jc"][j]) else "",
             *[blank(q["bulk"][k][j]) if len(q["bulk"]) > k else "" for k in range(most)], int(q["over"][j]), blank(q["volt"][j]), blank(q["heat"][j])]
            for q in parts for j in range(len(q["B"]))]
    top = [[n, q["T"] if q["T"] is not None else "", r["peak"], r["at"], *[r["bulk"][k] if len(r["bulk"]) > k else "" for k in range(most)], blank(r["ratio"]), blank(r["lo"]), blank(r["hi"])]
           for q, n, r in zip(parts, names, rows) if r]
    return {"junction_bulk": (head, body),
            "junction_bulk_summary": (["name", "T_K", "I_junction_max_A", "B_at_max_T", *[f"I_bulk{k + 1}_A" for k in range(most)], "ratio", "above_from_T", "above_to_T"], top)}


def _draw(fig, parts, names, p, ss, fs, unit, slab, single):
    """兩個入口共用：主圖、對溫度、文字、CSV。single：給 1D／2D 各自放對照圖的地方用 → (Result, 主圖 ax, 點, gs, 用掉幾列, norm)。"""
    bu = slab.partition(" (")[2].rstrip(")")
    rows = [summary(q) for q in parts]
    Ts = {round(q["T"], 4) for q in parts if q["T"] is not None}
    way = p.get("bj_color", COLOR[0])
    by_field = way == COLOR[1] or way == COLOR[0] and (len(Ts) <= 1 or len(parts) == 1)
    get = [(q["T"], r["peak"], r["bulk"], q["side"]) for q, r in zip(parts, rows) if r and q["T"] is not None]
    cross = [c for side in (1, -1) for c in crossing([g for g in get if g[3] == side])]
    deep = len({g[0] for g in get}) >= 3 and any(g[2] for g in get)
    under = single(None)
    gs = fig.add_gridspec(1 + deep + under, 2, height_ratios=[1.45] + [1.0] * (deep + under))
    ax = fig.add_subplot(gs[0, :])
    if deep + under > 1:
        ax._lta_rows = 2
    far = max(float(np.max(np.abs(q["B"]))) for q in parts) / ss
    lo, hi = min(float(q["B"].min()) for q in parts) / ss, max(float(q["B"].max()) for q in parts) / ss
    import matplotlib.pyplot as plt
    norm = plt.Normalize(lo, hi if hi > lo else lo + (far or 1.0))
    pts = _main(ax, parts, names, [q["color"] for q in parts], by_field, ss, fs, p, norm)
    ax.set_xlabel(slab)
    ax.set_ylabel(f"轉變電流 ({unit})" if unit else "轉變電流")
    _legend(ax, parts, by_field, len(parts))
    if deep:
        _versus_T(fig.add_subplot(gs[1, :]), get, fs, unit, cross)
    single(dict(gs=gs, row=1 + deep, ax=ax, norm=norm, by_field=by_field))
    cur = lambda x: f"{x / fs:.4g} {unit}"      # noqa: E731
    many = lambda k: sum(1 for q in parts if q["T"] == parts[k]["T"]) > 1 and len({q["run"] for q in parts}) > 1      # noqa: E731
    at = lambda k: "" if len(parts) < 2 else "（" + "，".join(([fmt_T(parts[k]["T"])] if parts[k]["T"] is not None else []) + (      # noqa: E731
        [f"run {parts[k]['run']}"] if parts[k]["T"] is None or many(k) else [])) + "）"      # v2.205.0：好幾個溫度時寫出是哪一個
    cards, best = [], next((i for i, r in enumerate(rows) if r and r["bulk"]), None)
    if best is not None:
        k = max((i for i, r in enumerate(rows) if r and r["bulk"]), key=lambda i: rows[i]["ratio"])
        cards = [("接面最大", fmt_current(rows[k]["peak"]) + at(k)), ("bulk", "、".join(f"{b / fs:.4g}" for b in rows[k]["bulk"]) + f" {unit}" + at(k)), ("接面 ÷ bulk", f"{rows[k]['ratio']:.2f}" + at(k))]
        if cross:
            cards.append(("交叉溫度", f"約 {np.mean([c[3] for c in cross]):.3g} K"))
    elif any(rows):
        k = max((i for i, r in enumerate(rows) if r), key=lambda i: rows[i]["peak"])
        cards = [("接面最大", fmt_current(rows[k]["peak"]) + at(k))]
    lines = _report(parts, names, rows, cross, cur, bu, ss)
    lines += ["", "圓點：電壓剛離開 0 的那一點。方塊：不隨磁場動的亮線（dV/dI 的峰，在跳變的中間，會比剛開始跳的地方高半格左右）"]
    unsure = [n for n, q in zip(names, parts) if q["unsure"]]
    doubt = {k: "有幾個磁場 bulk 先轉變，接面在它上面多少看不出來：這是「至少」" for k in ("接面最大", "接面 ÷ bulk", "交叉溫度")} if unsure else {}
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, export=_tables(parts, names, rows), taken=T.by_hand(parts), advice=_advice(parts, rows, cross),
                  pick=dict(ax=ax, axes=[ax], key="tr_exclude", points=pts, label="點", box=True, move=lambda pid, yv: T._moved(pid, yv * fs, lambda r: I0.value(p, fs, r)), moved=lambda pid: ("fix", pid)) if pts else None,
                  hint="接面描錯的點：上下拖到對的位置、點一下 = 刪掉（Ctrl+Z 復原）、斜著拖 = 框一段。描到別條線：參數區「只在這段 |I| 找」")


def _own():
    """這一頁自己的參數（其他的和「描出隨磁場變的 Ic」共用）。"""
    keep = {"tr_lo", "tr_hi", "tr_k", "tr_exclude", "tr_fix"}
    return [P("bj_color", "點的顏色", COLOR[0], COLOR, section="畫法", tip="照磁場：和一條一條 IV 的顏色一樣，一眼看得出是哪個磁場。照溫度：好幾個溫度放在一起比"),
            P("bj_gap", "每隔多少磁場放一個記號（空白 = 自動）", "", section="畫法", tip="照圖上磁場軸的單位，例如 0.2。線是每一個磁場都畫，只有圓點、方塊隔幾個放一個"),
            *[q for q in T.trace_params() if q.key in keep], I0.param(next(q.section for q in T.trace_params() if q.key == "tr_lo"))]


def _warm(items, p, progress):
    for k, it in enumerate(items):
        progress(k, len(items), f"描線 run {it.run_id}")
        parts_2d([it], p)
    I0.of_items(items, p)


@analysis("2D", NAME, group="找 Ic（圖 → 一條線）", icon="⊓", order=100.7, multi=True, needs_sc="Ic", modes=("current_bias",), conditions=("field",), compute=_warm, params=[
    *_own(),
    cmap_param("hot", section="畫法"),
], help="把隨磁場變的切換電流（接面，圓點）和不隨磁場動的轉變（bulk，方塊，可以有好幾條）一起描出來。"
        "寫出接面有沒有超出 bulk、在哪一段磁場、最多幾倍；選好幾個溫度會找兩個在幾 K 交叉。")
def bulk_lines(fig, items, p):
    v0 = load_view(items[0])
    fs, ss = v0.f_scale or 1.0, v0.s_scale or 1.0
    parts = parts_2d(items, p)
    if not parts:
        raise ValueError("這張圖的電流點太少，描不出來")
    from ..core.runfilter import labels
    say = labels([it.info for it in items]) if len(items) > 1 else {}
    two = {q["run"] for q in parts if q["side"] < 0} & {q["run"] for q in parts if q["side"] > 0}
    names = [(say.get(q["run"]) or f"run {q['run']}") + ("　I < 0" if q["side"] < 0 and q["run"] in two else "　I > 0" if q["run"] in two else "") for q in parts]
    for q in parts:
        q["color"] = q["it"].color
    unit = v0.f_label.partition(" (")[2].rstrip(")")
    shown = parts if len(parts) <= MAPS else []

    def maps(at):
        """色圖和描出來的線（最多四張；再多就請使用者一張一張看）。"""
        deep = -(-len(shown) // 2)
        if at is None:
            return deep
        d_unit = M.derivative_unit(v0.m.z.unit, v0.m.fast.unit)
        for i, q in enumerate(shown):
            ax = fig.add_subplot(at["gs"][at["row"] + i // 2, slice(None) if i == len(shown) - 1 and i % 2 == 0 else i % 2], sharex=at["ax"])
            near = np.abs(q["D"][np.isfinite(q["D"])])
            scale, du = (load_view(q["it"]).z_scale or 1.0, "") if q["lock"] else M.si_scale(np.percentile(near, 99) if near.size else 1.0, d_unit, per=fs)
            top = float(np.percentile(near, 97)) / scale if near.size else 1.0
            x = q["B"] / ss
            add_map(fig, ax, np.tile(x[:, None], (1, len(q["gm"]))), np.tile(q["gm"] / fs, (len(x), 1)), np.abs(q.get("show", q["D"])) / scale, p.get("cmap", "hot"), (0.0, top or 1.0),
                    load_view(q["it"]).z_label if q["lock"] else f"{M.deriv_symbol(v0.m.z.sym, v0.m.fast.sym)} ({du})")
            ax.plot(x, q["jc"] / fs, color="#22d3ee", lw=1.2)
            for b in q["bulk"]:
                ax.plot(x, b / fs, color="#60a5fa", lw=1.4, ls=(0, (3, 2)))
            ax.set_title(names[i] if len(items) > 1 else ("I > 0" if q["side"] > 0 else "I < 0 翻成正的") + f"（run {q['run']}）", fontsize=9)
            ax.set_xlabel(v0.s_label)
            ax.set_ylabel(f"|I| ({unit})" if unit else "|I|")
        return deep
    res = _draw(fig, parts, names, p, ss, fs, unit, v0.s_label, maps)
    if len(items) == 1:
        res.actions = [("加上別的溫度", T.stay(T.open_all))]
    elif not shown:
        res.actions = [("一個一個對照色圖", T._look_at({parts[0]["run"]}, names[0], "T"))]
    return _with_zero(res, I0.of_items(items, p), parts, p, fs, unit, [it.run_id for it in items])


@analysis("1D", NAME_1D, group="超導 × 溫度", icon="⊓", order=106.5, multi=True, needs_sc="Ic", modes=("current_bias",), params=_own(),
          help="很多筆停在不同磁場量的 IV（描述裡要寫磁場，例如 By_-0.5mT；同一個溫度至少五筆）：每一筆的接面轉變（圓點）和 bulk 轉變（方塊）對磁場，顏色和上面的 IV 一樣。")
def bulk_lines_1d(fig, items, p):
    from ..analysis1d._common import empty_page
    curves = [it.curve() for it in items]
    x = np.concatenate([np.abs(c.x.values[np.isfinite(c.x.values)]) for c in curves])
    fs, unit = M.si_scale(float(x.max()) if x.size else 1.0, curves[0].x.unit)
    parts, axes = parts_1d(items, p, fs)
    if not parts:
        empty_page(fig, "要很多筆不同磁場的 IV", "同一個溫度至少五筆，描述裡寫磁場（例如 By_-0.5mT）；\n磁場 × 電流的 2D 請用上方「磁場」那一頁的同名功能")
        return Result(text="同一個溫度要有五筆以上、停在不同磁場的 IV（描述裡寫磁場，例如 By_-0.5mT）。")
    far = max(float(np.max(np.abs(q["B"]))) for q in parts)
    ss, bu = (1.0, "T") if far >= 0.5 else (1e-3, "mT")
    names = []
    for q in parts:
        t = f"{q['T']:.4g} K" if q["T"] is not None else "IV"
        r = sorted({int(i) for i in q["runs"]})
        names.append(f"{t}{'　I < 0' if q['side'] < 0 else ''}（{r[0]}–{r[-1]}，{len(r)} 筆）")
        q["color"] = q["it"].color

    def ivs(at):
        """上面的點對應的 IV，顏色 = 磁場（最多畫一個溫度、一邊）。"""
        if at is None:
            return 1
        ax, q = fig.add_subplot(at["gs"][at["row"], :]), parts[0]
        import matplotlib
        cm = matplotlib.colormaps[FIELD_CMAP] if hasattr(matplotlib, "colormaps") else matplotlib.cm.get_cmap(FIELD_CMAP)
        vs, vu = M.si_scale(float(np.nanpercentile(np.abs(q["V"]), 99)) or 1.0, curves[0].y.unit)
        for i, it in enumerate(q["its"]):
            ax.plot(q["g"] / fs, q["V"][i] / vs, color=cm(at["norm"](q["B"][i] / ss)), lw=1.0, label=f"{q['B'][i] / ss:g} {bu} ({it.run_id})".replace("-", "−"))
        ax.set_xlabel(f"|I| ({unit})")
        ax.set_ylabel(f"|V| ({vu})" if q["side"] < 0 else f"V ({vu})")
        if len(q["its"]) <= 24:
            ax.legend(fontsize=6.5, ncol=2 if len(q["its"]) > 8 else 1, loc="upper left")
        return 1
    slab = f"$B_{next(iter(axes))}$ ({bu})" if len(axes) == 1 else f"B ({bu})"
    res, there = _draw(fig, parts, names, p, ss, fs, unit, slab, ivs), {int(i) for q in parts for i in q["runs"]}
    _with_zero(res, _zero_1d(parts), parts, p, fs, unit, [it.run_id for it in items])
    return LO.tell(res, [(it.run_id, "同一個溫度、同一邊電流不到五筆，或點太少") for it in items if it.run_id not in there])
