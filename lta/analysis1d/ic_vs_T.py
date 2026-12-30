"""Ic vs T 擬合（Ic_T_analysis.ipynb 的四個階段）。

資料來源：
  · 預設：選取的 run → 「轉折點追蹤 + I vs T」的轉折位置（同一組設定，包含你拖曳修改過的紅點；和「IV 轉折點 + Ic vs T」一樣）
  · 或從 CSV 讀（轉折點分析匯出的 transitions.csv / transitions_long.csv）
Ic = 正側轉折 − 負側轉折（mA），例如 Ic outer = (outer +) − (outer −)。
計算核心在 lta/core/icfit.py。
"""
from ..core.quiet import swallowed as _swallowed
import csv
import os

import numpy as np

from ..core.registry import P, Result, analysis
from ..core import fitreport as FR
from ..core import icfit
from ..core.order_t import DOUBT
from ..core.physics import residual_inset
from . import linearized as LIN
from . import step_transitions as ST
from . import transitions as D2
from ._ic_rules import RULES, SUM, apply as apply_rules, label_lines, meaning, not_swept, one_way, parse_floats, parse_zero_from, dark_advice, duplicate_note, gap_note, one_side, swept_side

VIEWS = ["最終圖（總覽）", "轉折位置 + Ic vs T", "Stage 1：power law（自由 Tc, p, q）",
         "Stage 2：power law（固定 bulk Tc）", "Stage 3：共用 Tc", "Stage 4：接面 / 薄膜模型",
         "Stage 4：SNS 鄰近效應", "全部階段（格狀）"]
CURVE_COLORS = ["tab:blue", "tab:orange", "tab:green", "tab:red", "tab:purple", "tab:brown"]
EXP_COLORS = ["#1f4e79", "#d35400", "#1e7b34", "#9b1c1c", "#5b2c83", "#6d4c2f"]
FIT_STYLES = ["-", "--", "-.", ":"]

SOURCES = ["轉折點追蹤（和「IV 轉折點 + Ic vs T」同一組）", "IV 二次微分", "直接從 I–V（斜率變化最大，不用設定）"]

IC_DEFS = ["兩邊相減（正側 − 負側）", "單邊（再除以 2）"]

PARAMS = [
    P("ic_view", "顯示", VIEWS[0], choices=VIEWS),
    P("ic_source", "轉折點來源", SOURCES[0], choices=SOURCES, renamed={"log dV/dI 台階（轉折點追蹤）": SOURCES[0]},
      tip="轉折點追蹤：和「轉折點追蹤 + I vs T」「IV 轉折點 + Ic vs T」同一組位置（含手動修改的紅點）。"
          "IV 二次微分：以前的找法（「IV 轉折點 + Ic vs T」的「找法」也選得到），要先填 mA 的初始猜測。"
          "「直接從 I–V」每個溫度找電阻突然變大的地方，一條曲線（outer），適合只有一個轉變的樣品；"
          "前兩種一個點都找不到時會自動改用它（文字結果會寫）"),
    P("ic_curves", "Ic 的定義（台階來源）　名稱: 正側線, 負側線", "outer: outer +, outer -; inner: inner +, inner -",
      tip="線名稱和「轉折點追蹤」的轉折線設定相同。要多一條：…; center: center +, center -。二次微分來源固定為 outer、inner"),
    P("ic_def", "Ic 要用", IC_DEFS[0], choices=IC_DEFS,
      tip="兩邊相減 = 正側 − 負側（notebook 的定義，大約是單邊的 2 倍）；單邊 = 再除以 2，和「Ic vs B」等頁的 Ic 可以直接比。"
          "Tc、T0 不受影響，只有 Ic0、A 差一半"),
] + RULES + [
    P("extra_zero_T", "額外 Ic = 0 的溫度 (K)", "",
      tip="沒有選到、但已知 Ic = 0 的溫度，例如 3.1；用來決定 Tc 的上限"),
    P("T_bulk", "bulk Tc (K)", 7.2),
    P("tc_bracket", "Tc 限制在「最後一個非零點 ~ 第一個 Ic=0」之間", True),
    P("shared_tc", "Stage 4 的共用 Tc", "Stage 3 (p=2)", tip="Stage 3 (p=1)、Stage 3 (p=2)，或直接填數字（K）"),
    P("sns_curves", "Stage 4 用 SNS 模型的曲線", "inner", tip="其他曲線用 AB / KO / GL / KL；多條用逗號分開"),
    P("t0_max", "T0 擬合上限 (K)", 100.0),
    P("final", "最終圖要畫的擬合", "outer: AB (free Tc); inner: Diffusive SNS (free Tc), Diffusive SNS (shared Tc)",
      lines=2, tip="曲線: 模型, 模型; 曲線: 模型。可用的模型名稱列在結果文字的總表裡"),
    P("csv", "改從 CSV 讀轉折點（空白 = 用選取的 run）", "",
      tip="轉折點分析匯出的 transitions.csv 或 transitions_long.csv 的完整路徑"),
    P("exclude_pts", "排除的點（在圖上點一下資料點就會加進來；曲線@溫度）", "",
      tip="例如 outer@2.4, inner@3.0：這些點不參加擬合（圖上畫成空心）；在圖上再點一次放回，Ctrl+Z 也可以"),
]


# ---------------------------------------------------------------------------
# 參數解析
# ---------------------------------------------------------------------------
def _split(text):
    return [s.strip() for s in str(text or "").replace("；", ";").replace("\n", ";").split(";") if s.strip()]


def parse_curves(text):
    out = []
    for part in _split(text):
        if ":" not in part:
            raise ValueError(f"Ic 定義格式是「名稱: 正側線, 負側線」，收到：{part}")
        name, rest = (s.strip() for s in part.replace("：", ":").split(":", 1))
        lines = [s.strip() for s in rest.replace("，", ",").split(",") if s.strip()]
        if len(lines) != 2:
            raise ValueError(f"Ic「{name}」需要兩條線（正側, 負側），收到：{rest}")
        out.append((name, lines[0], lines[1]))
    if not out:
        raise ValueError("Ic 的定義是空的")
    return out


def parse_final(text):
    out = []
    for part in _split(text):
        if ":" not in part:
            raise ValueError(f"最終圖的格式是「曲線: 模型, 模型」，收到：{part}")
        c, rest = (s.strip() for s in part.replace("：", ":").split(":", 1))
        # 模型名稱裡有逗號（free Tc, p, q），所以只在「), 」處分開
        models, depth, cur = [], 0, ""
        for ch in rest:
            depth += ch == "("
            depth -= ch == ")"
            if ch in ",，" and depth == 0:
                models.append(cur.strip())
                cur = ""
            else:
                cur += ch
        if cur.strip():
            models.append(cur.strip())
        out += [(c, m) for m in models if m]
    return out


# ---------------------------------------------------------------------------
# 資料
# ---------------------------------------------------------------------------
def read_csv_positions(path):
    """→ (Ts, {線名稱: 位置 mA})"""
    path = os.path.expanduser(str(path).strip().strip('"'))
    if not os.path.isfile(path):
        raise ValueError(f"找不到 CSV：{path}")
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    head = [h.strip() for h in rows[0]]
    body = [r for r in rows[1:] if any(c.strip() for c in r)]
    low = [h.lower() for h in head]
    if "line" in low and "i_ua" in low:                       # 長格式
        il, iT, iI = low.index("line"), low.index("t_k"), low.index("i_ua")
        Ts = sorted({float(r[iT]) for r in body})
        names = list(dict.fromkeys(r[il] for r in body))
        pos = {n: np.full(len(Ts), np.nan) for n in names}
        for r in body:
            pos[r[il]][Ts.index(float(r[iT]))] = float(r[iI]) * 1e-3
        return np.array(Ts), pos
    if "t_k" in low:                                          # 寬格式
        iT = low.index("t_k")
        cols = [(k, h) for k, h in enumerate(head) if k != iT and h.lower() != "run_id"]
        Ts = np.array([float(r[iT]) for r in body])
        pos = {}
        for k, h in cols:
            scale = 1.0 if "(ma)" in h.lower() else 1e-3
            name = h.split("(")[0].strip()
            pos[name] = np.array([float(r[k]) * scale if r[k].strip() else np.nan for r in body])
        return Ts, pos
    raise ValueError("CSV 需要有 T_K 欄（寬格式）或 line / T_K / I_uA 欄（長格式）")


def direct_positions(items):
    """v2.137.0：每個溫度直接從 I–V 找切換電流（斜率變化最大、而且前後電阻真的差一倍以上）。→ (Ts, pos (mA), defs, 找到幾筆)"""
    from ..analysis2d import _common as C2
    items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    Ts, plus, minus = [], [], []
    for it in items:
        I, V = ST.LIN.clean_sort(*it.iv())
        I, V = np.asarray(I, float)[None], np.asarray(V, float)[None]
        a, b = C2.ic_rows(I, V, C2.IC_METHODS[1], 0.0, 0, True, None)
        a = float(a[0]) if C2._is_switch(I[0], V[0], a[0]) else np.nan
        b = float(b[0]) if C2._is_switch(-I[0], -V[0], b[0]) else np.nan
        Ts.append(np.nan if it.T is None else it.T)
        plus.append(a * 1e3)
        minus.append(-b * 1e3)
    pos = {"Ic +": np.array(plus), "Ic -": np.array(minus)}
    side, (a, b) = swept_side([it.iv() for it in items]), (np.isfinite(pos["Ic +"]), np.isfinite(pos["Ic -"]))
    n = int((a if side > 0 else b if side < 0 else a & b).sum())
    return np.array(Ts, float), pos, [("outer", "Ic +", "Ic -")], n


def _nothing(Ic):
    return not any(np.isfinite(v).any() and np.nanmax(np.asarray(v, float)) > 0 for v in Ic.values())


def gather(items, p, progress=None):
    """→ dict(Ts, pos, Ic, curve_defs, source, sided = {只有一邊的曲線: 1／−1}…)"""
    defs = parse_curves(p["ic_curves"])
    note, gaps, sided, csv_ = "", None, {}, bool(str(p.get("csv", "")).strip())
    now = ST.current(p)                 # 以前存的結果檔（舊的找法）：補 0 的規則也照以前的，數字才對得上
    by_T = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    curves = [it.iv() for it in by_T] if now and not csv_ and all(it.T is not None for it in items) else None
    side = 0 if csv_ else swept_side([it.iv() for it in items])
    if csv_:
        Ts, pos = read_csv_positions(p["csv"])
        defs, sided = one_side(defs, pos)
        source = f"CSV：{os.path.basename(str(p['csv']).strip().strip(chr(34)))}"
    elif p.get("ic_source") == SOURCES[1]:
        data = D2.second_derivative(items, p, progress)
        Ts = data["xs"]
        pos = {n: data["raw_I"][:, k] for k, n in enumerate(D2.NAMES)}
        defs = D2.CURVE_DEFS
        source = f"選取的 {len(data['items'])} 筆 run（IV 二次微分）"
        note = duplicate_note(data["items"])
        if not data["has_T"]:
            raise ValueError("Ic 擬合需要每筆 run 的溫度")
    elif p.get("ic_source") == SOURCES[2]:
        Ts, pos, defs, n_ = direct_positions(items)
        defs, sided = one_side(defs, pos, side)
        source = f"選取的 {len(items)} 筆 run（直接從 I–V 找，{n_} 筆找得到）"
        note, gaps = duplicate_note(items), {} if now else None
    else:
        items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
        data, lone = ST.compute(items, p), []
        names = [l["name"] for l in data["lines"]]
        defs, sided = one_side(defs, names, side) if side else (defs, {})
        if data.get("auto") or data.get("mine"):             # 自動找的線可能只有 outer：沒有的曲線就不列
            lone = [(c[0], sg) for c in defs for sg, n, m in (("正", c[1], c[2]), ("負", c[2], c[1])) if n in names and m is not None and m not in names]
            defs = [c for c in defs if all(n is None or n in names for n in c[1:])]
        runs = [q["run_id"] for q in data["processed"]]
        tab = ST.steps.table(data["results"], data["lines"], runs)
        Ts = np.array([q["T"] for q in data["processed"]], float)
        pos = {n: np.array([tab[r][n] for r in runs]) * 1e-3 for n in names}
        source = f"選取的 {len(runs)} 筆 run（轉折點追蹤" + ("自動找的線與手動修改）" if data.get("auto") else "的設定與手動修改）")
        note, gaps = "\n".join(t for t in (duplicate_note(items), ST.helped_note(data), ST.small_note(data), *(f"{n} 只在{sg}電流看得到，另一邊沒有找到：不算 Ic" for n, sg in lone)) if t), {}
        if data.get("auto") and not data.get("exact") and not data["manual"] and len({ST.base_name(n) for n in names}) == 1:
            Ts_, pos_, defs_, n_ = direct_positions(items)    # 只有一個轉變：用斜率最大的位置（台階法是「開始變大」，會偏小 1–3 %）
            if n_ >= 3:
                Ts, pos, (defs, sided) = Ts_, pos_, one_side(defs_, pos_, side)
                source = f"選取的 {len(items)} 筆 run（只有一個轉變，直接從 I–V 找斜率變化最大的位置，{n_} 筆找得到）"
    zero_T = parse_floats(p["extra_zero_T"], "額外 Ic = 0 的溫度")
    wrong = [] if csv_ or len(Ts) != len(by_T) else label_lines(by_T, [it.run_id for it in by_T], pos)      # 溫度可能標錯的（v2.206.0）
    slow, why_slow = ([], "") if csv_ or len(Ts) != len(by_T) else one_way(by_T, pos)      # 一邊切換、一邊退回（v2.207.0）
    Ts, pos, Ic = apply_rules(Ts, pos, defs, p, zero_T, gaps, curves)
    if _nothing(Ic) and p.get("ic_source") != SOURCES[2] and not csv_:
        Ts2, pos2, defs2, n_ = direct_positions(items)      # 台階的設定是原本 notebook 那個樣品的；別的樣品常常一個都找不到
        if n_ >= 3:
            gaps, (defs, sided) = {} if now else None, one_side(defs2, pos2, side)
            Ts, pos, Ic = apply_rules(Ts2, pos2, defs, p, zero_T, gaps, curves)
            source = f"選取的 {len(items)} 筆 run（直接從 I–V 找：{p.get('ic_source', SOURCES[0])} 一個點都找不到，自動改用）"
    note = "\n".join(t for t in (note, gap_note(gaps)) if t)
    todo = dark_advice(gaps)
    half = p.get("ic_def", IC_DEFS[0]) == IC_DEFS[1]
    if half:                                                 # 只掃了一邊的本來就是單邊
        Ic = {n: np.asarray(v, float) / (1 if n in sided else 2) for n, v in Ic.items()}
    Ic, excluded = _exclude(Ts, Ic, p.get("exclude_pts", ""))
    k, u = show_unit(Ic)
    return dict(Ts=Ts, pos=pos, Ic=Ic, defs=defs, source=source, note=note, excluded=excluded, k=k, u=u, half=half, sided=sided, todo=todo, wrong=wrong, slow=slow, why_slow=why_slow)


def _prefetch(items, p):
    """鄰近溫度的逐筆計算先放進快取（二次微分 / 線性化 dV/dI，看 Ic 的來源）。"""
    if str(p.get("csv", "")).strip():
        return
    if p.get("ic_source") == SOURCES[1]:
        D2.prefetch_d2(items, p)
    elif p.get("ic_source") != SOURCES[2]:
        ST.warm(items, p)


def side_text(sided, n):
    """圖例上的曲線名稱：只掃了一邊的寫清楚是哪一邊。"""
    return f"{n}, I {'>' if sided[n] > 0 else '<'} 0" if n in (sided or {}) else n


def ic_label(sided, names, unit, half=False):
    """Y 軸：每條曲線都只有同一邊 → 寫出來（大約是兩邊相減的一半，v2.179.0）；兩邊相加的也寫（v2.206.0）。"""
    s, what = {(sided or {}).get(n, 0) for n in names}, meaning(sided, half, list(names))
    return f"Ic, I {'>' if s == {1} else '<'} 0 only ({unit})" if s in ({1}, {-1}) else f"Ic = {what} ({unit})" if what else f"Ic ({unit})"


def show_unit(Ic):
    """Ic（mA）要用什麼單位顯示 → (乘多少, 單位)。0.1 mA 以上照舊用 mA；小的樣品用 μA、nA
    （v2.131.0：以前固定 mA、四位小數，nA 等級的 Ic 全部顯示成 0.0000，匯出也只剩一兩位有效數字）。"""
    v = [np.nanmax(np.abs(x)) for x in Ic.values() if np.isfinite(x).any()]
    top = max(v) if v else 0.0
    return (1.0, "mA") if top >= 0.1 or top == 0 else (1e3, "μA") if top >= 1e-4 else (1e6, "nA")


def point_id(curve, T):
    return f"{curve}@{T:g}"


def _exclude(Ts, Ic, text):
    """在圖上點掉的點：不參加擬合（Ic 換成 NaN），另外記下來畫成空心。"""
    ids = {t.strip() for t in str(text or "").split(",") if t.strip()}
    if not ids:
        return Ic, []
    out, excluded = {}, []
    for n, v in Ic.items():
        v = np.array(v, float)
        for k, T in enumerate(Ts):
            if point_id(n, T) in ids and np.isfinite(v[k]):
                excluded.append((n, float(T), float(v[k])))
                v[k] = np.nan
        out[n] = v
    return out, excluded


# ---------------------------------------------------------------------------
# 繪圖
# ---------------------------------------------------------------------------
def _colors(fitter):
    return {n: (CURVE_COLORS[k % len(CURVE_COLORS)], EXP_COLORS[k % len(EXP_COLORS)])
            for k, n in enumerate(fitter.curves)}


def _T_fine(fitter, Ts):
    lo = np.nanmin(Ts) - 0.05
    hi = max(c["T"].max() for c in fitter.curves.values()) + 0.05
    return np.linspace(lo, hi, 400)


def _excluded_marks(ax, excluded, col, ms, iu=1.0):
    for k, (n, T, v) in enumerate(excluded or []):
        ax.plot(T, v * iu, "o", mfc="white", mec=col.get(n, ("0.5", "0.5"))[0], mew=1.4, ms=ms,
                label="排除的點（點一下放回）" if k == 0 else "_excl", zorder=5)


def pick_points(d, fitter, ax):
    """可以點的點（id = 曲線@溫度）：有參加擬合的、和已經排除的。"""
    pts, iu = [], d["k"]
    for n, c in fitter.curves.items():
        pts += [(T, v * iu, point_id(n, T), ax) for T, v in zip(c["T"], c["Ic"])]
    pts += [(T, v * iu, point_id(n, T), ax) for n, T, v in d.get("excluded", [])]
    return pts


def plot_stage(ax, fitter, Ts, results, title, small=False, excluded=(), iu=(1.0, "mA")):
    col = _colors(fitter)
    for n, c in fitter.curves.items():
        ax.plot(c["T"], c["Ic"] * iu[0], "o", color=col[n][0], ms=4 if small else 6, label=f"Ic {side_text(fitter.sided, n)} (exp.)")
    _excluded_marks(ax, excluded, col, 4 if small else 6, iu[0])
    T_fine = _T_fine(fitter, Ts)
    count = {}
    for res in results:
        k = count.get(res["curve"], 0)
        count[res["curve"]] = k + 1
        ax.plot(T_fine, res["func"](T_fine, **res["params"]) * iu[0], FIT_STYLES[k % len(FIT_STYLES)],
                color=col[res["curve"]][0], lw=1.6, gid="nohover",
                label=f"{res['curve']}: {res['label']} (R²={res['R2']:.3f})" + (" ⚠" if res["at_bound"] else ""))
    ax.set_xlabel("Temperature (K)")
    ax.set_ylabel(ic_label(fitter.sided, fitter.curves, iu[1], fitter.half))
    ax.set_title(title, fontsize=9 if small else 11)
    ax.grid(True, ls=":", alpha=0.5)
    if small:
        ax.legend(fontsize=6, loc="best")
    else:
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.02, 1), borderaxespad=0)


def plot_data(ax_pos, ax_ic, d, fitter):
    for k, (n, v) in enumerate(d["pos"].items()):
        side_neg = n.strip()[-1:] in "-−"
        base = ST.base_name(n)
        bases = list(dict.fromkeys(ST.base_name(x) for x in d["pos"]))
        c = ST.PAIR_COLORS[bases.index(base) % len(ST.PAIR_COLORS)]
        ax_pos.plot(d["Ts"], v * d["k"], "o-", color=c, mfc="white" if side_neg else c, ms=5, lw=1.3, label=n)
    ax_pos.axhline(0, color="gray", lw=0.8, gid="nohover")
    ax_pos.set_xlabel("Temperature (K)")
    ax_pos.set_ylabel(f"Transition current ({d['u']})")
    ax_pos.legend(fontsize=7)
    col = _colors(fitter)
    for n, ic in d["Ic"].items():
        ok = np.isfinite(ic)
        ax_ic.plot(d["Ts"][ok], ic[ok] * d["k"], "o-", lw=1.5, ms=6, label=f"Ic {side_text(d.get('sided'), n)}",
                   color=col.get(n, ("gray",))[0])
    ax_ic.set_xlabel("Temperature (K)")
    ax_ic.set_ylabel(ic_label(d.get("sided"), d["Ic"], d["u"], d.get("half")))
    ax_ic.legend(fontsize=8)


_PREV = {"final": None, "cur": None, "prev": None}     # 換模型時，上一個模型的曲線用虛線對照


def plot_final(ax, fitter, Ts, final, small=False, excluded=(), final_text=None, iu=(1.0, "mA")):
    col = _colors(fitter)
    for n, c in fitter.curves.items():
        ax.plot(c["T"], c["Ic"] * iu[0], "o", color=col[n][1], ms=5 if small else 7, label=f"Ic {side_text(fitter.sided, n)} (exp.)")
    _excluded_marks(ax, excluded, {n: (v[1],) for n, v in col.items()}, 5 if small else 7, iu[0])
    T_fine = _T_fine(fitter, Ts)
    drawn = []
    styles = {"0": [("-", "tab:blue")], "1": [("-", "tab:orange"), ("--", "tab:red"), (":", "tab:brown")]}
    used, missing = {}, []
    for curve, label in final:
        res = fitter.find(curve, label)
        if res is None:
            missing.append(f"{curve}: {label}")
            continue
        k = used.get(curve, 0)
        used[curve] = k + 1
        idx = list(fitter.curves).index(curve)
        pal = styles.get(str(idx))
        ls, c = pal[k % len(pal)] if pal else (FIT_STYLES[k % 4], col[curve][0])
        prm = res["params"]
        extra = f", T0 = {prm['T0']:.3g} K" if "T0" in prm else ""
        warn = " (bound)" if res["at_bound"] else ""
        yv = res["func"](T_fine, **prm) * iu[0]
        ax.plot(T_fine, yv, ls, color=c, lw=2, gid="nohover",
                label=f"{res['label'].split(' (')[0]} (Ic {curve}): Tc = {prm['Tc']:.2f} K{extra}{warn}, "
                      f"R² = {res['R2']:.3f}")
        drawn.append((T_fine, yv, f"{res['label']}（Ic {curve}）"))
    if final_text is not None and not small:
        if _PREV.get("unit") != iu[1]:                    # 換到別的單位的樣品：上一次的曲線不能拿來對照
            _PREV.update(final=None, cur=None, prev=None, unit=iu[1])
        if _PREV["final"] is not None and _PREV["final"] != final_text:
            _PREV["prev"] = _PREV["cur"]
        _PREV["final"], _PREV["cur"] = final_text, drawn
        for k, (tx, ty, lab) in enumerate(_PREV["prev"] or []):
            if lab in {d[2] for d in drawn}:
                continue                                  # 這個模型現在也有畫：不用再對照
            ax.plot(tx, ty, ls=(0, (4, 3)), color="0.55", lw=1.3, gid="nohover",
                    label=f"上一次：{lab}" if k < 3 else "_prev")
    ax.set_xlabel("Temperature (K)")
    ax.set_ylabel(ic_label(fitter.sided, fitter.curves, iu[1], fitter.half))
    ax.grid(True, ls=":", alpha=0.5)
    if small:
        ax.set_title("Final fits", fontsize=9)
        ax.legend(fontsize=6, loc="best")
    else:
        ax.legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.02, 1), borderaxespad=0)
    return missing


# ---------------------------------------------------------------------------
# 文字
# ---------------------------------------------------------------------------
def _what(d):
    """Ic 是怎麼算的：一邊、兩邊的平均、兩邊相減。"""
    sided = d.get("sided") or {}
    one = {sg: [n for n in d["Ic"] if sided.get(n) == sg] for sg in (1, -1)}
    said = "；".join(f"{'' if len(v) == len(d['Ic']) else '、'.join(v) + ' '}只有{'正' if sg > 0 else '負'}電流這一邊" for sg, v in one.items() if v)
    if len(sided) and all(n in sided for n in d["Ic"]):
        return f"（{said}：單邊的大小，兩邊相減大約是兩倍。Tc、T0 不受影響）"
    main = "單邊：正側和負側的平均" if d.get("half") else "正側 − 負側，兩邊加起來；單邊的 Ic 大約是一半。Tc、T0 不受影響；參數「Ic 要用」可以改"
    return f"（{main}{'；' + said if said else ''}）"


def report(d, fitter, missing):
    out = list(d.get("slow") or []) + list(d.get("wrong") or []) + [f"資料來源：{d['source']}"] + ([d["note"]] if d.get("note") else []) + \
        ["", f"Ic ({d['u']})　" + _what(d), "  T(K) " + "".join(f"{n:>11s}" for n in d["Ic"])]
    for k, T in enumerate(d["Ts"]):
        out.append(f"  {T:5.2f}" + "".join(f"{v[k] * d['k']:+11.4f}" if np.isfinite(v[k]) else f"{'--':>11s}"
                                         for v in d["Ic"].values()))
    out.append("")
    for n, c in fitter.curves.items():
        lo, hi = fitter.tc_bounds(n)
        out.append(f"Ic {n}：{c['T_fit'].size} 個非零點（{c['T_fit'].min():.2f}–{c['T_fit'].max():.2f} K），"
                   f"Tc 擬合範圍 [{lo:.2f}, {hi:.2f}] K")
    if getattr(fitter, "shared", (None,))[0] is not None:
        out.append(f"Stage 4 共用 Tc = {fitter.shared[0]:.3f} K（{fitter.shared[1]}）")
    out += ["", "擬合總表（各曲線依 R² 排序）",
            f"  {'stage':<8} {'curve':<7} {'model':<32} {'R²':>8} {'RMSE':>8}  參數（Ic0、A 的單位是 {d['u']}）"]
    rows = fitter.summary()
    for r in rows:
        res = fitter.results.get((r["stage"], r["curve"], r["model"]))
        out.append(f"  {r['stage']:<8} {r['curve']:<7} {r['model']:<32} {r['R2']:>8.4f} {r['RMSE'] * d['k']:>8.4f}  "
                   f"{icfit.fmt_params(res, d['k']) if res else r['params']}")
    out.append("")
    for n in fitter.curves:
        best = next((r for r in rows if r["curve"] == n), None)
        if best:
            flag = f"（注意：{best['at_bound']} 貼邊界）" if best["at_bound"] else ""
            out.append(f"Ic {n}：R² 最高 = {best['model']} [{best['stage']}]，R² = {best['R2']:.4f}{flag}")
            res = fitter.find(n, best["model"])
            if res is not None:
                rep = fit_rep(res, fitter.curves[n], (d["k"], d["u"]))
                out += ["　" + FR.par_text(q) for q in rep["params"]] + [f"　⚠ {w}" for w in FR.warnings(rep)]
                out.append("　" + _ci_line(res, fitter.curves[n], (d["k"], d["u"])))
            use = _best_Tc(fitter, n, rows)
            if use is not None and use is not res:
                out.append(f"　結果卡的 Tc = {use['params']['Tc']:.4g} K 用的是 {use['label']}：不高過量到 Ic = 0 的溫度、又差不多一樣合的模型裡，Tc 的 ± 最小的那個")
            if use is not None:
                out.append("　" + _tc_line(fitter, n, use))
    if d.get("excluded"):
        out.append("排除的點（圖上空心，不參加擬合）：" + "、".join(f"{n} @ {T:g} K" for n, T, _ in d["excluded"]))
    if missing:
        out.append(f"\n⚠ 最終圖找不到這些擬合：{'; '.join(missing)}（名稱請照上面總表的 model 欄）")
    if fitter.notes:
        out += [""] + fitter.notes
    export = {
        "Ic_vs_T": (["T_K"] + [f"Ic_{n}_mA" for n in d["Ic"]],
                    [[T] + [float(f"{v[k]:.7g}") if np.isfinite(v[k]) else "" for v in d["Ic"].values()]
                     for k, T in enumerate(d["Ts"])]),
        "Ic_fit_summary": (["stage", "curve", "model", "R2", "RMSE_mA", "params", "at_bound"],
                           [[r["stage"], r["curve"], r["model"], round(r["R2"], 5), float(f"{r['RMSE']:.5g}"),
                             r["params"], r["at_bound"]] for r in rows]),
    }
    return "\n".join(out), export


FIT_UNITS = {"Tc": "K", "T0": "K"}


def fit_rep(res, c, iu=(1.0, "mA")):
    """icfit 的一個結果 → 統一格式（core/fitreport）。iu = (mA 乘多少, 單位)。"""
    def cur(k):
        return iu[0] if k in ("Ic0", "A") else 1.0
    err = {k: v * cur(k) if v is not None else None for k, v in res["errors"].items()}
    ps = [FR.par(k, v * cur(k), err.get(k), iu[1] if k == "Ic0" else FIT_UNITS.get(k, ""), fixed=k in res["fixed"], bound=k in res["at_bound"])
          for k, v in res["params"].items()]
    return FR.make(f"Ic {res['curve']}：{res['label']} [{res['stage']}]", ps, r2=res["R2"], n=len(c["T_fit"]),
                   rmse=res["RMSE"], rmse_unit=iu[1], rmse_scale=1 / iu[0])


def _final_resid(ax, fitter, final, iu=(1.0, "mA")):
    """最終圖角落的殘差小圖：畫出來的每一個模型一種顏色。"""
    ins, k = None, 0
    pts = [np.concatenate([np.asarray(c[q], float) * w for c in fitter.curves.values()]) for q, w in (("T", 1.0), ("Ic", iu[0]))] \
        if fitter.curves else None
    cols = [ln.get_color() for ln in ax.get_lines() if "R² = " in str(ln.get_label())]      # 照 final 的順序畫的
    for curve, label in final:
        res = fitter.find(curve, label)
        if res is None:
            continue
        c = fitter.curves[curve]
        r = (c["y_fit"] - res["func"](c["T_fit"], **res["params"])) * iu[0]
        col = cols[k] if k < len(cols) else "0.35"
        if ins is None:
            ins = residual_inset(ax, c["T_fit"], r, color=col, data=pts)
            if ins is None:
                return None
        else:
            ins.plot(c["T_fit"], r, ".", color=col, gid="nohover")
        k += 1
    if ins is not None:
        for ln in ins.get_lines()[1:]:
            ln.set_markersize(4)                     # 只有幾個溫度點：點畫大一點
        ins.set_title(f"殘差 ({iu[1]})", fontsize=6, pad=1)
    return ins


def _ci_line(res, c, iu=(1.0, "mA")):
    """這個擬合自己的 Tc 95% 信賴區間（t 分布；假設模型是對的，結果卡的 ± 看 _tc_line），以及 χ²（殘差平方和）與 χ²/自由度。"""
    n_pts = len(c["T_fit"])
    k = len([q for q in res["params"] if q not in res["fixed"]])
    dof = max(n_pts - k, 1)
    ssr = ((res["RMSE"] * iu[0]) ** 2) * n_pts
    try:
        from scipy.stats import t as _t
        tq = float(_t.ppf(0.975, dof))
    except Exception:
        tq = 1.96
    tc, dtc = res["params"].get("Tc", np.nan), res["errors"].get("Tc", np.nan)
    ci = (f"只算這個擬合的 Tc 95% 信賴區間：{tc - tq * dtc:.3f} ~ {tc + tq * dtc:.3f} K"
          if np.isfinite(dtc) and dtc > 0 else "Tc 的誤差無法估計（固定、貼邊界或點太少）")
    return f"{ci}；χ² = {ssr:.3g} {iu[1]}²，χ²/ν = {ssr / dof:.3g} {iu[1]}²（ν = {dof}，{n_pts} 點 − {k} 參數）"


_FIT_CACHE = {}


def fit_all(d, p, progress=None):
    """所有擬合（同樣的資料與設定直接用上次的結果）。"""
    key = (d["Ts"].tobytes(), tuple((n, v.tobytes()) for n, v in d["Ic"].items()),
           bool(p["tc_bracket"]), float(p["T_bulk"]), float(p["t0_max"]), str(p["sns_curves"]), str(p["shared_tc"]))
    if key in _FIT_CACHE:
        _FIT_CACHE[key].sided, _FIT_CACHE[key].half = d.get("sided", {}), bool(d.get("half"))
        return _FIT_CACHE[key]
    fitter = _fit_all(d, p, progress)
    fitter.sided, fitter.half = d.get("sided", {}), bool(d.get("half"))      # 只掃了一邊、除以 2 的曲線：圖例、Y 軸要寫
    if len(_FIT_CACHE) > 30:
        _FIT_CACHE.clear()
    _FIT_CACHE[key] = fitter
    return fitter


def _fit_all(d, p, progress=None):
    curves = {n: icfit.prepare_curve(d["Ts"], v) for n, v in d["Ic"].items()}
    empty = [n for n, c in curves.items() if c is None]
    fitter = icfit.IcFitter(curves, p["tc_bracket"], p["T_bulk"], p["t0_max"])
    if not fitter.curves:
        raise ValueError("所有 Ic 都是 0 或沒有資料，無法擬合：每個溫度都沒有找到轉折（到「IV 轉折點 + Ic vs T」看一下曲線，或自己把點拖上去）")
    sns = [s.strip() for s in str(p["sns_curves"]).replace("，", ",").split(",") if s.strip()]
    fitter.run_all(sns, p["shared_tc"], progress=progress)
    if empty:
        fitter.notes.insert(0, f"Ic {', '.join(empty)} 沒有非零點，未擬合")
    return fitter


# ---------------------------------------------------------------------------
# 介面
# ---------------------------------------------------------------------------
def _compute_hook(items, p, progress):
    if p.get("ic_source") not in SOURCES[1:] and not str(p.get("csv", "")).strip():
        ST.warm(items, p, progress)
    d = gather(items, p, progress)
    return dict(d=d, fitter=fit_all(d, p, progress))


@analysis("1D", "Ic vs T 擬合（power law / AB / SNS）", group="超導 × 溫度", icon="↘", order=106,
          modes=("current_bias",), needs_sc="Ic、Tc", needs_T=True, normal_zero=ST.current, store=LIN.STORE, params=PARAMS, compute=_compute_hook, prefetch=_prefetch,
          help="轉折位置來自「轉折點追蹤」（同一組設定，含手動修改的紅點）。Ic = 正側 − 負側；只掃了一邊電流的就用那一邊。")
def ic_vs_T(fig, items, p):
    if p.get("_data"):
        d, fitter = p["_data"]["d"], p["_data"]["fitter"]
    else:
        d = gather(items, p)
        fitter = fit_all(d, p)
    final = parse_final(p["final"])
    view = p["ic_view"]
    missing = []
    Ts, iu = d["Ts"], (d["k"], d["u"])
    pick = None
    if view == VIEWS[0]:
        ax = fig.add_subplot(111)
        missing = plot_final(ax, fitter, Ts, final, excluded=d.get("excluded"), final_text=str(p["final"]), iu=iu)
        if p.get("_over"):
            not_swept(ax, p, iu[0], meaning(d.get("sided"), d.get("half"), list(d["Ic"])) == SUM)
            ax.legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.02, 1), borderaxespad=0)
        _final_resid(ax, fitter, final, iu)
        pick = dict(ax=ax, key="exclude_pts", points=pick_points(d, fitter, ax), label="點")
    elif view == VIEWS[1]:
        a1, a2 = fig.subplots(1, 2)
        plot_data(a1, a2, d, fitter)
    elif view == VIEWS[7]:
        _grid(fig.subplots(2, 3, gridspec_kw=dict(hspace=0.5, wspace=0.3)).ravel(), d, fitter, Ts, final)
    else:
        stage = {VIEWS[2]: ("Stage 1", None), VIEWS[3]: ("Stage 2", None), VIEWS[4]: ("Stage 3", None),
                 VIEWS[5]: ("Stage 4", icfit.FILM_MODELS), VIEWS[6]: ("Stage 4", icfit.SNS_MODELS)}[view]
        res = fitter.stage_results(*stage)
        title = view.replace("：", ": ")
        ax = fig.add_subplot(111)
        plot_stage(ax, fitter, Ts, res, title, excluded=d.get("excluded"), iu=iu)
        pick = dict(ax=ax, key="exclude_pts", points=pick_points(d, fitter, ax), label="點")
    text, export = report(d, fitter, missing or [f"{c}: {m}" for c, m in final if fitter.find(c, m) is None])
    hint = "點一下資料點：排除 / 放回（空心 = 排除，擬合馬上更新）· 點圖例可隱藏 / 顯示曲線；拖曳圖例可移動" \
        if pick else "點圖例可隱藏 / 顯示該曲線；拖曳圖例可移動位置"
    cards = _best_cards(fitter, iu)
    return Result(text=text, export=export, hint=hint, pick=pick, cards=cards, advice=d.get("todo") or [],
                  doubt={**({c[0]: d["why_slow"] for c in cards if c[0].startswith("Ic 最大") and "|I⁻|" in c[0]} if d.get("why_slow") else {}), **({f"Tc（{n}）": DOUBT for n in fitter.curves} if d.get("wrong") else {}), **_doubt(fitter)}, fits=[fit_rep(r, fitter.curves[r["curve"]], iu) for r in fitter.results.values()])


def _free(res):
    """這個模型擬合幾個參數。"""
    return sum(k not in res["fixed"] for k in res["params"])


def _best_Tc(fitter, n, rows=None):
    """結果卡的 Tc 用哪個模型（v2.205.0）：差不多一樣合的模型裡，Tc 自己的 ± 最小的那個（沒有貼著邊界的優先）。
    210 條已知答案的 Ic(T)：最高溫只量到 0.4～0.7 Tc 的時候，R² 最高的常常是參數最多的那個，Tc 差超過三成的有 66 %，這樣挑剩 16 %；
    快量到 Tc 的時候差的中位數 3.5 % → 0.7 %。沒有這樣的模型才照以前的：
    以前（v2.179.0）：Tc 是擬合出來的（固定用 bulk Tc、共用 Tc 的不算，那是填的）、點比參數多的裡面 R² 最高的；點不夠多 → Tc 有放開的裡面 R² 最高的。
    （以前只看 R²：點少的時候參數多的一定贏，或是 bulk Tc 那個模型贏，結果卡就寫 Tc = 7.2 K。）"""
    fits = [res for r in (rows if rows is not None else fitter.summary()) if r["curve"] == n
            for res in [fitter.find(n, r["model"])] if res is not None and "Tc" in res["params"] and "Tc" not in res["fixed"]]
    top = fitter.curves[n]["Tc_hi"]                          # v2.204.0：量到 Ic = 0 的溫度。Tc 比它還高的模型和資料矛盾，R² 再高也不用；Tc 沒有貼著邊界的優先
    fits = [r for r in fits if not np.isfinite(top) or r["params"]["Tc"] <= 1.01 * top] or fits
    enough = [r for r in fits if len(fitter.curves[n]["T_fit"]) > _free(r)]
    sure = lambda r: r["errors"].get("Tc", np.nan)      # noqa: E731
    near = [r for r in fitter.close(n) if any(r is q for q in enough) and "Tc" not in r["at_bound"] and np.isfinite(sure(r)) and sure(r) > 0]
    if near:
        return min(near, key=sure)
    return next((r for r in enough if "Tc" not in r["at_bound"]), None) or (enough or fits or [None])[0]


def _tc_text(tc, err):
    """「3.21 ± 0.09」：± 兩位有效數字，Tc 寫到同一位。"""
    if err is None or not err > 0:
        return f"{tc:.3f}"
    d = min(max(1 - int(np.floor(np.log10(err))), 0), 4)
    return f"{tc:.{d}f} ± {err:.{d}f}"


def _tc_line(fitter, n, res):
    """結果卡的 ± 怎麼來的（v2.180.0）。"""
    e = fitter.tc_error(n, res)
    if e is None:
        return "Tc 的 ± 估不出來（點太少）"
    parts = ([f"擬合本身 ± {e['fit']:.2g} K"] if e["fit"] > 0 else []) + \
        ([f"換成別的也說得過去的算法 Tc 在 {e['lo']:.3g} ～ {e['hi']:.3g} K"] if e["hi"] > e["lo"] else [])
    return f"Tc = {_tc_text(res['params']['Tc'], e['err'])} K：± 是" + "、".join(parts or ["溫度點太少，照夾住的範圍估"]) + \
        " 合起來（大約八成機會在這個範圍裡，兩倍 ± 約九成五）"


def _best_cards(fitter, iu=(1.0, "mA")):
    """結果卡：每條曲線 R² 最高的模型的 Tc（± 連換模型的差一起算，icfit.tc_error）和 Ic 最大。"""
    cards = []
    try:
        rows = fitter.summary()
        for n in fitter.curves:
            res = _best_Tc(fitter, n, rows)
            if res is None:
                continue
            cards.append((f"Tc（{n}）", _tc_text(res["params"]["Tc"], (fitter.tc_error(n, res) or {}).get("err")) + " K"))
        if fitter.curves:
            n0 = next(iter(fitter.curves))
            c = fitter.curves[n0]
            what = meaning(getattr(fitter, "sided", {}), getattr(fitter, "half", False), [n0])
            cards.append((f"Ic 最大（{n0}，{what}）", f"{np.nanmax(c['Ic']) * iu[0]:.4g} {iu[1]}"))
    except Exception:
        _swallowed()
    return cards[:4]


def _doubt(fitter):
    """Tc 的結果卡能不能信 → {卡片: 原因}：最好的模型 R² 都不到 0.5（v2.163.0）；± 誤差超過數值的一半；外插到量過的最高溫的三倍以上（v2.175.0）。"""
    out = {}
    try:
        rows = fitter.summary()
        for n, c in fitter.curves.items():
            r2 = [float(r["R2"]) for r in fitter.results.values() if r["curve"] == n and np.isfinite(r["R2"])]
            res = _best_Tc(fitter, n, rows)
            tc, dtc = (res["params"]["Tc"], (fitter.tc_error(n, res) or {}).get("err", np.nan)) if res else (np.nan, np.nan)
            top = float(np.nanmax(c["T"]))
            if r2 and max(r2) < 0.5:
                out[f"Tc（{n}）"] = f"擬合不起來（最好的模型 R² = {max(r2):.2g}）"
            elif np.isfinite(dtc) and dtc > 0.5 * abs(tc):
                out[f"Tc（{n}）"] = f"± 誤差比數值的一半還大（{tc:.3g} ± {dtc:.2g} K）：這組資料定不出 Tc"
            elif res and len(c["T_fit"]) <= _free(res) and c["Tc_hi"] > 1.2 * c["Tc_lo"]:
                lim = f"{c['Tc_lo']:.3g} ～ {c['Tc_hi']:.3g} K 之間" if np.isfinite(c["Tc_hi"]) else f"比 {c['Tc_lo']:.3g} K 高"
                out[f"Tc（{n}）"] = f"只有 {len(c['T_fit'])} 個溫度有 Ic，擬合剛好穿過每一點：只知道 Tc {'在 ' if '之間' in lim else ''}{lim}，多量幾個溫度"
            elif res and not np.isfinite(c["Tc_hi"]) and c["y_fit"][int(np.argmax(c["T_fit"]))] > 0.5 * np.max(c["y_fit"]):
                out[f"Tc（{n}）"] = f"量到的最高溫（{np.max(c['T_fit']):.3g} K）Ic 還有一半以上，更高溫沒有資料或看不清楚：Tc 是外插的，再往高溫量"
            elif tc > 3 * top:
                out[f"Tc（{n}）"] = f"Tc = {tc:.3g} K 是量過的最高溫（{top:.3g} K）的三倍以上：Ic 幾乎沒有隨溫度變，外插出來的不能用"
    except (KeyError, TypeError, ValueError):
        _swallowed()
    return out


def _grid(axs, d, fitter, Ts, final):
    col, iu = _colors(fitter), (d["k"], d["u"])
    ax = axs[0]
    for n, ic in d["Ic"].items():
        ok = np.isfinite(ic)
        ax.plot(Ts[ok], ic[ok] * iu[0], "o-", ms=4, lw=1.2, label=f"Ic {side_text(d.get('sided'), n)}", color=col.get(n, ("gray",))[0])
    ax.set_title("Ic vs T", fontsize=9)
    ax.set_xlabel("Temperature (K)")
    ax.set_ylabel(ic_label(fitter.sided, fitter.curves, iu[1], fitter.half))
    ax.legend(fontsize=6)
    for a, (title, stage, labels) in zip(axs[1:5], [
            ("Stage 1", "Stage 1", None), ("Stage 2", "Stage 2", None), ("Stage 3", "Stage 3", None),
            ("Stage 4", "Stage 4", None)]):
        plot_stage(a, fitter, Ts, fitter.stage_results(stage, labels), title, small=True, iu=iu)
    plot_final(axs[5], fitter, Ts, final, small=True, iu=iu)
