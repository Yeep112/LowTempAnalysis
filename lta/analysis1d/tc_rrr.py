"""降溫曲線 R(T)：T_c（10 / 50 / 90 %）、轉變寬度、RRR，升溫和降溫分開看遲滯（v2.81.0，使用者 18:40 的清單）。

溫度可以是掃描軸（單位 K），也可以是一起記錄的量測值（隨時間記錄 R 和 T 的那種，取單位是 K 的那一欄當 X）。
"""
from __future__ import annotations

import numpy as np

from ..core import evidence as EV
from ..core import fitreport as FR
from ..core import gapless as GL
from ..core import stylekey as SK
from ..core import limits as LM
from ..core import physics as PH
from ..core.linefit import said
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis
from ._common import set_aside

NAME = "降溫曲線 R(T)：T_c、RRR、升溫／降溫"
DIRS = ["升溫、降溫分開", "全部一起"]


def rt_of(it):
    """(T [K], R 或量測值, y 的單位)；找不到溫度 → None。"""
    try:
        c = it.curve()
        if c.x.unit == "K":
            return np.asarray(c.x.values, float), np.asarray(c.y.values, float), c.y.unit
    except Exception:
        c = None
    ds = it.ds
    units = getattr(ds, "units", {}) or {}
    data = getattr(ds, "data", {}) or {}
    tname = next((n for n in list(getattr(ds, "dependents", []) or []) + list(getattr(ds, "setpoints", []) or [])
                  if units.get(n) == "K" and n in data), None)
    if tname is None:
        return None
    yname = next((n for n in getattr(ds, "dependents", []) or [] if n != tname and units.get(n) in ("Ω", "V", "Ohm")), None)
    if yname is None:
        return None
    T, y = np.asarray(data[tname], float).ravel(), np.asarray(data[yname], float).ravel()
    n = min(T.size, y.size)
    return T[:n], y[:n], units.get(yname, "")


def rest(T, R, det):
    """轉變完、超導之後的電阻應該是 0：剩下多少（可以是負的）→ (R0, ±)；看不出來（沒有量到轉變下面、還在變）→ (0, nan)（v2.207.0）。"""
    lv, RN = det["T"], det["RN"]
    t5, t9 = lv.get(0.5), lv.get(0.9)
    if not t5 or not t9 or not t9 > t5:
        return 0.0, np.nan
    m = np.isfinite(T) & np.isfinite(R) & (T < min(lv.get(0.1, np.inf) - (t9 - t5), t5 - 2 * (t9 - t5)))
    if m.sum() < 4:
        return 0.0, np.nan
    t, r = T[m], R[m]
    err = 1.2533 * max(float(det["sigma"] or 0.0), float(PH.point_noise(r[np.argsort(t)])) if m.sum() >= 8 else 0.0) / np.sqrt(m.sum())
    half = t <= np.median(t)
    if abs(float(np.median(r[half])) - float(np.median(r[~half]) if (~half).any() else np.median(r))) > 0.02 * abs(RN) + 4 * err:      # 還在往下掉：不是停在一個值
        return 0.0, np.nan
    return float(np.median(r)), err


def dropped(T, R):
    """沒有看到轉變，但是最低溫的一兩點電阻忽然掉下去（點太少）→ 一句話或 ""。"""
    if T.size < 5:
        return ""
    for i in (0, 1):
        a, b, c = float(R[i]), float(R[i + 1]), float(R[i + 2])
        if b > 0 and a < 0.4 * b and b > 0.75 * c:
            return f"最低溫的 {i + 1} 點電阻忽然變小（{T[i + 1]:.3g} K 還有 {b:.3g}，{T[i]:.3g} K 剩 {a:.2g}）：可能就是超導轉變，這兩個溫度之間量密一點才看得出來"
    return ""


def as_R(it, y, unit):
    """(數值, 單位, 說明)：量的是電壓、名稱裡寫了電流（I=1e-7）→ 換成電阻；不知道電流 → 還是 V，軸也寫 V（v2.165.0：以前寫成「R (V)」）。"""
    if unit == "V":
        from ..analysis2d.dualgate import _bias_current
        I = _bias_current(getattr(getattr(it, "info", None), "exp_name", ""))
        if I:
            return y / abs(I), "Ω", f"量的是電壓：除以實驗名稱裡的電流 I = {abs(I):g} A 換成電阻"
    return y, ("Ω" if unit in ("Ohm", "ohm") else unit), ""


def split_dir(T, min_pts=20):
    """依溫度變化的方向分成升溫、降溫（先平滑，量測雜訊不會一直換方向）。回傳 {"升溫": mask, "降溫": mask}。"""
    T = np.asarray(T, float)
    if T.size < 2 * min_pts:
        return {"全部": np.isfinite(T)}
    w = max(5, T.size // 40) | 1
    Ts = np.convolve(np.r_[np.full(w // 2, T[0]), T, np.full(w // 2, T[-1])], np.ones(w) / w, mode="valid")
    d = np.gradient(Ts)
    out = {"升溫": d > 0, "降溫": d < 0}
    return {k: v for k, v in out.items() if v.sum() >= min_pts} or {"全部": np.isfinite(T)}


def _rrr_metal(T, R, sig, q="R"):
    """沒有超導轉變的樣品：R(最高溫) / R(最低溫) → (名稱, 文字)；點太少 → None。"""
    m = max(3, T.size // 40)
    if T.size < 2 * m:
        return None
    a, b = float(np.median(R[-m:])), float(np.median(R[:m]))
    if not a > 0 or not b > 0:
        return None
    t1, t0 = float(np.median(T[-m:])), float(np.median(T[:m]))
    e = 1.2533 * float(sig or 0.0) / np.sqrt(m)
    v = a / b
    name = f"{q}({t1:.3g} K)/{q}({t0:.3g} K)"
    return (f"RRR = {name}" if t1 > 250 and t0 < 12 and v > 1 else name), PH.fmt_pm(v, v * float(np.hypot(e / a, e / b)))


@analysis("1D", NAME, group="超導 × 溫度", icon="↧", order=110, fits=True, trim=True, params=[
    P("dirs", "升溫 / 降溫", DIRS[0], DIRS, tip="分開：各算一次 T_c，相差多少 = 溫度計和樣品的遲滯（降溫太快時很大）"),
    P("rn_T", "R_N 取在 T =（K；0 = 自動：轉變剛結束的地方）", 0.0, tip="正常態電阻的位置；有填就用那個溫度的 R"),
    P("logy", "R 取 log", False, tip="R 跨好幾個數量級（例如轉變到很小的電阻）時比較看得出來"),
], help="R 對溫度：T_c（R 到 R_N 的 10 / 50 / 90 %）、轉變寬度 ΔT = T₉₀ − T₁₀、RRR = R(最高溫) / R_N；"
        "升溫、降溫分開算看遲滯。溫度可以是掃描軸，也可以是一起記錄的溫度那一欄。")
def tc_rrr(fig, items, p):
    ax = fig.add_subplot(111)
    lines, cards, rows, fits, doubt = [], [], [], [], {}
    data, yunit, stops = [], None, {}
    for it in items:
        got = rt_of(it)
        if got is None:
            lines.append(f"run {it.run_id}：找不到溫度（要有單位是 K 的掃描軸或量測值）")
            continue
        T_, y_, u_raw = got
        hold = getattr(it, "hold", None)
        if hold is None:                                     # 溫度是一起記錄的（橫軸是時間）：停住不動的在這裡看（v2.207.0）
            hold = LM.stuck(T_, y_) if u_raw in LM.WHAT else None
            if hold is not None:
                y_ = hold["y"]
                lines.append(f"⚠ run {it.run_id}：{LM.held(dict(hold, what=LM.WHAT[u_raw], unit=u_raw, axis='K'))}。換大一點的量程再量")
        R, u, note = as_R(it, y_, u_raw)
        yunit = u if yunit is None else yunit
        if u != yunit:
            lines.append(f"run {it.run_id}：量測值的單位是 {u or '（沒有）'}，和前面的 {yunit or '（沒有）'} 不一樣，沒有畫在一起")
            continue
        good = R[np.isfinite(R)]
        if good.size and np.median(good) < 0 and -good.min() > 3 * max(good.max(), 0):      # v2.207.0：以前寫「越冷電阻越大（半導體）」、沒有 T_c
            R = -R
            lines.append(f"⚠ run {it.run_id} 量到的{'電壓' if u == 'V' else '電阻'}是負的：V+、V−（或 I+、I−）接反了，這裡翻成正的算")
        data.append((it, T_, R))
        stops[it.run_id] = hold is not None
        if note:
            lines.append(f"run {it.run_id}：{note}")
    q_, q_word = ("V", "電壓") if yunit == "V" else ("R", "電阻")      # 不知道電流：畫的是電壓
    sy, u_ = si_scale(np.concatenate([R for _i, _T, R in data]) if data else [1.0], yunit or "")
    for it, T, R in data:
        R, n_hop = set_aside(ax, T, R, 1.0, sy, it.label)
        if n_hop:
            lines.append(f"run {it.run_id}：{said(n_hop)}")
        groups = split_dir(T) if p["dirs"] == DIRS[0] else {"全部": np.isfinite(T)}
        tc50, e50 = {}, {}
        for k, (name, m) in enumerate(groups.items()):
            ls = "-" if name != "降溫" else "--"
            ax.plot(*GL.join(T[m], R[m] / sy, gone=np.isfinite(T[m]) & ~np.isfinite(R[m]), small=False), ls, color=it.color, lw=1.1, label=f"{it.label} {name}" if len(groups) > 1 else it.label)
            RN = None
            if float(p["rn_T"]) > 0:
                o = np.argsort(T[m])
                RN = float(np.interp(float(p["rn_T"]), T[m][o], R[m][o]))
            det, seen, why, looks, _top = EV.find_transition(T[m], R[m], RN)
            lv, RN, er = det["T"], det["RN"], det["err"]
            Tq, Rq, nq = PH.merge_T(T[m], R[m])
            if seen == "no" or not lv:                           # v2.205.0：一般金屬以前也寫 T_c（49.6 K）、RRR 寫成 1.00
                lines.append(f"run {it.run_id} {name}：沒有看到超導轉變，不給 T_c（{why or '找不到轉變'}）".replace("  ", " "))
                got = _rrr_metal(Tq, Rq, det["sigma"], q_)
                if got is not None:
                    lines.append(f"　{got[0]} = {got[1]}")
                hint = dropped(Tq, Rq)
                if hint:
                    lines.append(f"　{hint}")
                if not cards:
                    cards = [("T_c", EV.NONE)] + ([("看到的樣子", looks)] if looks else []) + ([got] if got is not None else [])
                continue
            tmax, Rmax = float(Tq[-1]), float(Rq[-1])            # 最高溫那一小段的平均，不是單一個點
            rrr = Rmax / RN if RN else float("nan")
            drrr = abs(rrr) * float(np.hypot(det["dRN"] / RN, det["sigma"] / np.sqrt(nq[-1]) / Rmax)) if RN and Rmax else np.nan
            width = lv.get(0.9, np.nan) - lv.get(0.1, np.nan)
            dwidth = float(np.hypot(er.get(0.9, np.nan), er.get(0.1, np.nan)))
            tc50[name], e50[name] = lv.get(0.5), er.get(0.5, np.nan)
            for lvl, tt in lv.items():
                ax.plot([tt], [lvl * RN / sy], "o", ms=4, mfc="white", color=it.color, gid="nohover")
            ax.axhline(RN / sy, color=it.color, lw=0.5, ls=":", gid="nohover")
            rname = "RRR" if tmax > 250 and not stops[it.run_id] else f"{q_}({tmax:.3g} K)/{q_}_N"
            notes = [f"轉變裡只有 {det['n_in']} 個點：T_c 是內插出來的，要準就在轉變附近量密一點"] \
                if 0.1 in lv and 0.9 in lv and det["n_in"] < 4 else []
            R0, dR0 = rest(T[m], R[m], det)
            odd = ""
            if np.isfinite(dR0) and abs(R0) > max(0.02 * RN, 4 * dR0) and (R0 < 0 or R0 > 0.05 * RN):      # v2.207.0：電壓零點差 5 %，RRR 從 11 變成 7.5 或 24，以前沒有提
                d2 = PH.tc_detail(T[m], R[m] - R0, RN - R0)["T"].get(0.5)
                fixed = f"扣掉的話 T_c = {d2:.4g} K、{rname} = {(Rmax - R0) / (RN - R0):.3g}" if d2 else f"扣掉的話 {rname} = {(Rmax - R0) / (RN - R0):.3g}"
                odd = (f"超導之後的{q_word}是負的（{LM.amount(R0, yunit or '')}）：電壓零點沒有扣。{fixed}" if R0 < 0 else
                       f"轉變完還剩 {100 * R0 / RN:.0f} % 的{q_word}（{LM.amount(R0, yunit or '')}）：電壓零點沒有扣、接點電阻，或只有一部分超導；{rname} 也含在裡面。{fixed}")
                notes.append(odd)
            elif det.get("left", 0) > 0.05:
                notes.append(f"轉變完還剩 {100 * det['left']:.0f} % 的電阻：可能是接點電阻，或只有一部分超導")
            if seen == "unsure" and why:
                notes.append(f"不一定是超導轉變：{why}")
            rep = FR.make(f"T_c（{name}）" if len(groups) > 1 else "T_c", [
                FR.par("T_c 50 %", lv.get(0.5), er.get(0.5), "K"), FR.par("T 10 %", lv.get(0.1), er.get(0.1), "K"),
                FR.par("T 90 %", lv.get(0.9), er.get(0.9), "K"), FR.par("ΔT", width, dwidth, "K"),
                FR.par(f"{q_}_N", RN, det["dRN"], yunit or ""), FR.par(rname, rrr, drrr)], k=0, run=it.run_id,
                label=name if len(groups) > 1 else "", notes=notes)
            fits.append(rep)
            lines.append(FR.line(rep))
            rows.append([it.run_id, name, lv.get(0.1), lv.get(0.5), lv.get(0.9), RN, rrr, tmax,
                         er.get(0.1), er.get(0.5), er.get(0.9), det["dRN"], drrr])
            if not cards:
                cards = [("T_c（50 %）", PH.fmt_pm(lv.get(0.5, np.nan), er.get(0.5, np.nan), "K")),
                         ("ΔT（10–90 %）", PH.fmt_pm(width, dwidth, "K")), (rname, PH.fmt_pm(rrr, drrr))]
                if seen == "unsure" and why:
                    doubt = {k_: f"run {it.run_id}：{why}" for k_, _v in cards[:2]}
                if odd:
                    doubt.update({k_: f"run {it.run_id}：{odd}" for k_, _v in (cards if R0 < 0 else cards[2:3])})
        if "升溫" in tc50 and "降溫" in tc50 and tc50["升溫"] and tc50["降溫"]:
            h = tc50["升溫"] - tc50["降溫"]
            dh = float(np.hypot(e50["升溫"], e50["降溫"]))
            txt = PH.fmt_pm(h * 1e3, dh * 1e3, "mK")
            lines.append(f"run {it.run_id}：升溫和降溫的 T_c 差 {txt}"
                         + ("（在誤差裡，看不出遲滯）" if np.isfinite(dh) and abs(h) < 2 * dh else "（溫度計和樣品的遲滯）"))
            cards.append(("升降溫差", txt))
    if fits:
        lines.append("± 看轉變裡實際的散佈（R 的雜訊、溫度的雜訊都算在裡面）；不含溫度計校正，也不含升降溫太快的遲滯（看上面的升降溫差）")
    ax.set_xlabel("T (K)")
    ax.set_ylabel(f"{q_} ({u_})" if u_ else q_)
    if p["logy"]:
        ax.set_yscale("log")
    if data:
        SK.add(ax)
        ax.legend(fontsize=7)
    return Result(text="\n".join(lines), cards=cards[:4], doubt=doubt, fits=fits, export={"tc": (
        ["run_id", "dir", "T10 (K)", "T50 (K)", "T90 (K)", "R_N", "RRR", "T_max (K)", "dT10", "dT50", "dT90", "dR_N", "dRRR"], rows)},
        hint=f"空心點 = 10 / 50 / 90 % 的位置；虛點線 = {q_}_N；實線升溫、虛線降溫")
