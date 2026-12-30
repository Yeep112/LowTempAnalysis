"""降溫曲線 R(T)：T_c（10 / 50 / 90 %）、轉變寬度、RRR，升溫和降溫分開看遲滯（v2.81.0，使用者 18:40 的清單）。

溫度可以是掃描軸（單位 K），也可以是一起記錄的量測值（隨時間記錄 R 和 T 的那種，取單位是 K 的那一欄當 X）。
"""
from __future__ import annotations

import numpy as np

from ..core import evidence as EV
from ..core import fitreport as FR
from ..core import physics as PH
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis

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


@analysis("1D", NAME, group="超導 × 溫度", icon="↧", order=110, fits=True, params=[
    P("dirs", "升溫 / 降溫", DIRS[0], DIRS, tip="分開：各算一次 T_c，相差多少 = 溫度計和樣品的遲滯（降溫太快時很大）"),
    P("rn_T", "R_N 取在 T =（K；0 = 自動：轉變剛結束的地方）", 0.0, tip="正常態電阻的位置；有填就用那個溫度的 R"),
    P("logy", "R 取 log", False, tip="R 跨好幾個數量級（例如轉變到很小的電阻）時比較看得出來"),
], help="R 對溫度：T_c（R 到 R_N 的 10 / 50 / 90 %）、轉變寬度 ΔT = T₉₀ − T₁₀、RRR = R(最高溫) / R_N；"
        "升溫、降溫分開算看遲滯。溫度可以是掃描軸，也可以是一起記錄的溫度那一欄。")
def tc_rrr(fig, items, p):
    ax = fig.add_subplot(111)
    lines, cards, rows, fits, doubt = [], [], [], [], {}
    data, yunit = [], None
    for it in items:
        got = rt_of(it)
        if got is None:
            lines.append(f"run {it.run_id}：找不到溫度（要有單位是 K 的掃描軸或量測值）")
            continue
        R, u, note = as_R(it, *got[1:])
        yunit = u if yunit is None else yunit
        if u != yunit:
            lines.append(f"run {it.run_id}：量測值的單位是 {u or '（沒有）'}，和前面的 {yunit or '（沒有）'} 不一樣，沒有畫在一起")
            continue
        data.append((it, got[0], R))
        if note:
            lines.append(f"run {it.run_id}：{note}")
    q_ = "V" if yunit == "V" else "R"                       # 不知道電流：畫的是電壓
    sy, u_ = si_scale(np.concatenate([R for _i, _T, R in data]) if data else [1.0], yunit or "")
    for it, T, R in data:
        groups = split_dir(T) if p["dirs"] == DIRS[0] else {"全部": np.isfinite(T)}
        tc50, e50 = {}, {}
        for k, (name, m) in enumerate(groups.items()):
            ls = "-" if name != "降溫" else "--"
            ax.plot(T[m], R[m] / sy, ls, color=it.color, lw=1.1, label=f"{it.label} {name}" if len(groups) > 1 else it.label)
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
            rname = "RRR" if tmax > 250 else f"{q_}({tmax:.3g} K)/{q_}_N"
            notes = [f"轉變裡只有 {det['n_in']} 個點：T_c 是內插出來的，要準就在轉變附近量密一點"] \
                if 0.1 in lv and 0.9 in lv and det["n_in"] < 4 else []
            if det.get("left", 0) > 0.05:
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
        ax.legend(fontsize=7)
    return Result(text="\n".join(lines), cards=cards[:4], doubt=doubt, fits=fits, export={"tc": (
        ["run_id", "dir", "T10 (K)", "T50 (K)", "T90 (K)", "R_N", "RRR", "T_max (K)", "dT10", "dT50", "dT90", "dR_N", "dRRR"], rows)},
        hint=f"空心點 = 10 / 50 / 90 % 的位置；虛點線 = {q_}_N；實線升溫、虛線降溫")
