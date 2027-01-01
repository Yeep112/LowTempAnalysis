"""I_c± 對磁場，每個磁場正、負輪流量（v2.224.0）：方波 notebook 的 DO = 8 存的那一筆（`jdeplan.is_scan`：磁場 → Ic_plus、Ic_minus）。

為什麼要這樣量：+I、−I 分開掃的兩張 2D，每掃一次磁場，磁通卡的位置不一樣，相減減出來的可能是磁通狀態的差；
同一個磁場洗過之後 +I、−I 輪流量，兩邊的經過剛好鏡像，剩下的差才是正、負電流的差。
  · 上面：I_c⁺、|I_c⁻|；下面：差多少（或效率 η），淡黃色 = 建議去量方波的磁場（`analysis2d/where.judge_scan`，和 notebook 同一套）。
  · 「翻過來」：時間反轉要求 I_c⁺(B) = |I_c⁻|(−B)，磁場的經過也要反過來。有一筆從 − 掃到 +、一筆從 + 掃到 − 的，就拿另一筆的來翻。
"""
from __future__ import annotations

import numpy as np

from ..analysis2d import where as WH
from ..analysis2d._common import to_float
from ..core import hues as HU, jdeplan as JP
from ..core.leftout import said
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis
from ._common import empty_page

NAME = "I_c± 對磁場（每個磁場正、負輪流量）"


def _dir(it):
    """磁場往哪邊掃：1 = 越來越大、−1 = 越來越小。"""
    x = it.ds.curve(JP.IC[0]).x.values
    return 1 if x[-1] >= x[0] else -1


def _partner(rows, r):
    """拿來翻的那一筆：同一個溫度、另一個方向掃的；沒有 → 自己。"""
    return next((q for q in rows if q is not r and q["dir"] != r["dir"] and q["key"] == r["key"]), r)


@analysis("1D", NAME, group="超導 × 溫度", icon="⋈", order=106.55, requires=JP.is_scan, params=[
    P("sb_fold", "加畫翻過來的 I_c⁻", False, tip="把 |I_c⁻| 對磁場中心左右翻過來（虛線）：和 I_c⁺ 疊在一起 = 合乎時間反轉。有另一個方向掃的那一筆就用它翻"),
    P("sb_eta", "下面改畫效率 η", False, tip="η = (I_c⁺ − |I_c⁻|) ÷ (I_c⁺ + |I_c⁻|)。不勾 = 直接畫差多少"),
    P("sb_least", "標分得出來的最小差", True, tip="點線：差要超過這裡、而且連著幾個磁場都是，才不是跳動和電流一格造成的"),
    P("sb_T", "上面畫哪個溫度（空白 = 最低溫）", "", tip="好幾個溫度一起選的時候，上面只畫一個溫度，下面每個溫度一條。填溫度，單位 K"),
], help="方波 notebook 的 DO = 8：沿著磁場走，每個磁場洗過磁通之後 +I、−I 輪流量 I_c。看哪個磁場正、負差最多、換到中心另一邊有沒有對調，淡黃色是建議去量方波的磁場。好幾個溫度一起選會疊在下面比。")
def scan_b(fig, items, p):
    from ..analysis1d.jde_iv import wires
    from ..core.runfilter import voltage_settings
    rows, few = [], []
    for it in items:
        if not JP.is_scan(it.info):
            few.append((it.run_id, "不是正、負輪流量的 Ic(B)（方波 notebook 的 DO = 8）"))
            continue
        q = WH.judge_scan(it)
        q.update(it=it, run=it.run_id, dir=_dir(it), key=(None if it.T is None else float(f"{it.T:.3g}"), wires(it.info)[0], tuple(voltage_settings(getattr(it.info, "exp_name", "")))))
        if np.isfinite(q["P"] + q["N"]).sum() < 2:
            few.append((it.run_id, "正、負都有看到 Ic 的磁場不到 2 個"))
            continue
        rows.append(q)
    if not rows:
        any_ = any(JP.is_scan(it.info) for it in items)
        a, b = ("沒有正、負都看到 Ic 的磁場", "電流掃大一點（I_MAX，樣品能承受的話）再量一次") if any_ else ("要正、負輪流量的 Ic(B)", "方波 notebook 的 DO = 8 存的那一筆；平常的掃場 2D 用「二極體效應 JDE」")
        empty_page(fig, a, b)
        return Result(text="\n".join(said(few) + [f"沒有可以畫的：{b}。"]))
    want = to_float(p.get("sb_T"))
    Ts = sorted({r["T"] for r in rows if r["T"] is not None})
    T0 = min(Ts, key=lambda t: abs(t - want)) if Ts and want is not None else Ts[0] if Ts else None
    r = max((q for q in rows if q["T"] == T0), key=lambda q: (q["at"] is not None, q["run"]))      # 同一個溫度好幾筆：挑看得出來的、最後量的
    ki, ui = si_scale(np.r_[tuple(np.r_[q["P"], q["N"]] for q in rows)], "A")
    kb, ub = si_scale(np.r_[tuple(q["B"] for q in rows)], "T")
    top, low = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [1.5, 1.0]})
    for y, col, mk, lab in ((r["P"], HU.PLUS, "o", r"$I_{\mathrm{c}+}$"), (r["N"], HU.MINUS, "s", r"$|I_{\mathrm{c}-}|$")):
        ok = np.isfinite(y)                                                  # 少幾個磁場的接起來（沒看到的寫在下面）
        top.plot(r["B"][ok] / kb, y[ok] / ki, mk + "-", ms=4, lw=1.2, color=col, label=lab)
    lines = []
    if p.get("sb_fold"):
        q = _partner(rows, r)
        c = [x["c"] for x in (r, q) if x["c"] is not None]
        c = float(np.mean(c)) if c else 0.0
        ok = np.isfinite(q["N"])
        top.plot((2 * c - q["B"][ok]) / kb, q["N"][ok] / ki, "--", lw=1.1, color=HU.MINUS, alpha=0.75, label="翻過來的 |Ic⁻|")
        lines.append(f"虛線 = {'run ' + str(q['run']) + ' 的 ' if q is not r else ''}|I_c⁻| 對 {WH.mT(c)} mT 翻過來" + ("（另一個方向掃的，磁場的經過也反過來了）" if q is not r else "。同一個方向掃的：有磁滯的話本來就不會完全疊，SCAN 反過來從 + 掃到 − 再量一筆一起選才公平"))
    eta = bool(p.get("sb_eta"))
    many = len(rows) > 1
    for q in rows:
        y = (q["P"] - q["N"]) * (100 / (q["P"] + q["N"]) if eta else 1 / ki)
        ok = np.isfinite(y)
        low.plot(q["B"][ok] / kb, y[ok], "o-", ms=3.5, lw=1.1, color=q["it"].color if many else HU.ODD, label=q["it"].label if many else "_nolegend_")
    low.axhline(0, color="0.6", lw=0.8, zorder=0, gid="nohover")
    if p.get("sb_least", True) and np.isfinite(r["least"]) and not eta:
        for s in (1, -1):
            low.axhline(s * r["least"] / ki, color="0.55", lw=0.9, ls=":", zorder=0, gid="nohover", label="分得出來的最小差" if s > 0 else "_nolegend_")
    step = float(np.median(np.diff(r["B"]))) if len(r["B"]) > 1 else 0.0
    for k, s in enumerate("+-") if r["at"] else ():
        b = r["at"][s]["B"]
        for a in (top, low):
            a.axvspan((b - step) / kb, (b + step) / kb, color=HU.BAND, alpha=0.28, lw=0, zorder=0, gid="nohover", label="建議的磁場" if a is top and not k else "_nolegend_")
    if r["c"] is not None:
        for a in (top, low):
            a.axvline(r["c"] / kb, color="0.6", lw=0.8, ls="--", zorder=0, gid="nohover")
    top.set_ylabel(f"$I_\\mathrm{{c}}$ ({ui})")
    low.set_ylabel("η (%)" if eta else rf"$I_{{\mathrm{{c}}+}} - |I_{{\mathrm{{c}}-}}|$ ({ui})")
    low.set_xlabel(f"B ({ub})")
    top.set_title(str(r["it"].label), fontsize=9)
    top.legend(fontsize=8)
    if low.get_legend_handles_labels()[1]:
        low.legend(fontsize=7)
    for q in sorted(rows, key=lambda q: (q["T"] is None, q["T"] or 0.0, q["run"])):
        D_ = q["P"] - q["N"]
        k = int(np.nanargmax(np.abs(D_)))
        q["eta"] = float(D_[k] / (q["P"][k] + q["N"][k]))
        lines += q["lines"] + [f"　差最多的一點：{WH.mT(q['B'][k])} mT，I_c⁺ − |I_c⁻| = {1e6 * D_[k]:+.3g} μA，η = {100 * q['eta']:+.2g} %".replace(" = -", " = −") + ("" if q["at"] else "（沒有連著好幾個磁場都差這麼多：不算）")]
        gone = int((~np.isfinite(D_)).sum())
        if gone:
            lines.append(f"　{gone} 個磁場沒有正、負都看到 Ic（掃到最大還沒有電阻）：沒有畫，兩邊接起來")
    cards = []
    if r["c"] is not None:
        cards.append(("磁場中心", f"{WH.mT(r['c'])} mT"))
    if r["at"]:
        cards += [(f"{'正' if s == '+' else '負'}的磁場", f"{WH.mT(r['at'][s]['B'])} mT，{1e6 * r['at'][s]['I']:.4g} μA") for s in "+-"]
        cards.append(("η（差最多的一點）", f"{100 * r['eta']:+.2g} %".replace("-", "−")))
    table = [[q["T"] if q["T"] is not None else "", float(b), *(float(x) if np.isfinite(x) else "" for x in (u, w, u - w, (u - w) / (u + w))), q["run"]] for q in rows for b, u, w in zip(q["B"], q["P"], q["N"])]
    actions = [JP.plan_button()]
    if r["code"]:
        from ..core import wave as WV
        actions.insert(0, ("複製方波的參數", lambda app, code=r["code"]: app.copy_text(code, WV.COPIED)))
    return Result(text="\n".join(said(few) + lines), cards=cards, actions=actions,
                  export={"Ic_B": (["T (K)", "B (T)", "Ic+ (A)", "|Ic-| (A)", "Ic+ - |Ic-| (A)", "eta = (Ic+ - |Ic-|)/(Ic+ + |Ic-|)", "run"], table)})
