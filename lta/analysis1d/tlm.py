"""TLM（傳輸線法）：好幾對不同間距的接點，各自擬合電阻 R，再畫 R 對間距 L：

    R(L) = 2·R_c + R_sheet · L / W

截距 → 2R_c（接觸電阻），斜率 × W → R_sheet（片電阻，Ω/□），x 截距 = −2·L_T（傳輸長度）。
間距來自 .db 旁邊的接線表（接線表.csv）、參數裡打的接線表，或逐筆設定表的「間距」。
"""
import os

import numpy as np

from ..core import contacts as CT
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis, item_value
from ._common import curves_of, axis_scale


def _ohm(x, unit="Ω"):
    s, u = si_scale([x], unit)
    return f"{x / s:.4g} {u}"


def _table_for(items, p):
    """合併 CSV 接線表與參數裡打的接線表（參數優先）。回傳 (表, 說明)。"""
    table, src = {}, []
    if p.get("use_file", True):
        paths = {CT.find_table(getattr(it.info, "db_path", "")) for it in items} - {None}
        for path in sorted(paths):
            table.update(CT.read_table(path))
            src.append(os.path.basename(path))
    inline = CT.parse_inline(p.get("table", ""))
    if inline:
        table.update(inline)
        src.append("參數裡的接線表")
    return table, "、".join(src)


def _length_of(it, p, table):
    """(間距 μm, 寬度 μm 或 None, 來源)。逐筆設定 > 接線表。"""
    L = item_value(p, "L_um", it, None)
    if L not in (None, "") and float(L) > 0:
        return float(L), None, "逐筆設定"
    hit = CT.lookup(table, CT.pads_of(it.info.exp_name))
    if hit:
        return hit[0], hit[1], "接線表"
    return None, None, ""


def _item_defaults(items, p):
    try:
        table, _ = _table_for(items, p)
    except Exception:
        table = {}
    out = {}
    for it in items:
        hit = CT.lookup(table, CT.pads_of(it.info.exp_name))
        out[it.run_id] = {"L_um": hit[0] if hit else 0.0}
    return out


def fit_R(x, y, mode, lo=-np.inf, hi=np.inf):
    m = np.isfinite(x) & np.isfinite(y) & (x >= lo) & (x <= hi)
    if m.sum() < 2:
        return np.nan, m, (np.nan, np.nan)
    slope, icpt = np.polyfit(x[m], y[m], 1)
    return (1.0 / slope if mode == "voltage_bias" else slope), m, (slope, icpt)


def tlm_fit(L_um, R, W_um):
    """R·W = 2R_c·W + R_sheet·L。回傳 dict（R_c 以 W 平均值換算）。"""
    L, R, W = (np.asarray(a, float) for a in (L_um, R, W_um))
    y = R * W                                      # Ω·μm
    A = np.column_stack([np.ones_like(L), L])
    coef, res, *_ = np.linalg.lstsq(A, y, rcond=None)
    a, rsh = float(coef[0]), float(coef[1])
    pred = A @ coef
    ss = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - float(np.sum((y - pred) ** 2)) / ss if ss > 0 else np.nan
    w = float(np.mean(W))
    rc = a / 2 / w
    lt = a / 2 / rsh if rsh else np.nan            # μm
    rho_c = rc * w * lt * 1e-8 if np.isfinite(lt) else np.nan   # Ω·cm²（μm² → cm²）
    return dict(rcw=a / 2, rc=rc, rsh=rsh, lt=lt, rho_c=rho_c, r2=r2, W=w)


@analysis("1D", "TLM 接觸電阻（R 對間距 L）", group="2 點 · 接點", icon="≣", order=70,
          modes=("current_bias", "voltage_bias"), item_defaults=_item_defaults, params=[
    P("W_um", "通道寬度 W (μm)", 2.0, tip="接線表沒寫寬度時用這個；寬度不同的接點會用 R·W 一起擬合"),
    P("table", "接線表（pad-pad: 間距 μm，逗號分開；空白 = 用 .db 旁邊的接線表.csv）", "",
      tip="例如 37-38: 2, 38-13: 4, 13-11: 6；也可以寫寬度：37-38: 2 / 3（間距 2 μm、寬 3 μm）"),
    P("use_file", "讀 .db 旁邊的接線表.csv（pad_a, pad_b, length_um, width_um）", True),
    P("lo", "R 擬合範圍下限（X 軸顯示單位，空白 = 全部）", ""),
    P("hi", "R 擬合範圍上限（X 軸顯示單位，空白 = 全部）", ""),
    P("L_um", "間距 L（μm，這一筆；0 = 用接線表）", 0.0, per_item=True,
      tip="接線表找不到這一筆的 pad 時，在逐筆設定表直接填間距"),
], help="每筆擬合 R，再畫 R 對間距 L：截距 = 2R_c、斜率 × W = 片電阻、x 截距 = −2L_T。"
        "間距用接線表（.db 旁邊的接線表.csv 或參數裡打）對應實驗名稱裡的 pad（例如 VI_I_37, V_38），也可以逐筆填。")
def tlm(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    lo = float(p["lo"]) * sx if str(p["lo"]).strip() else -np.inf
    hi = float(p["hi"]) * sx if str(p["hi"]).strip() else np.inf
    table, src = _table_for(items, p)
    W0 = float(p["W_um"])
    if W0 <= 0:
        raise ValueError("通道寬度 W 要大於 0")
    gs = fig.add_gridspec(1, 2, width_ratios=[1, 1.2])
    ax_c, ax_t = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    pts, lines, missing, rows = [], [], [], []
    for it, c in zip(items, curves):
        x, y = c.x.values, c.y.values
        R, m, (slope, icpt) = fit_R(x, y, c.mode, lo, hi)
        ax_c.plot(x[m] / sx, y[m] / sy, ".", ms=3, color=it.color, label=it.label)
        if np.isfinite(R):
            xx = np.array([x[m].min(), x[m].max()])
            ax_c.plot(xx / sx, (slope * xx + icpt) / sy, "-", color=it.color, lw=1, gid="nohover")
        L, W, how = _length_of(it, p, table)
        pads = CT.pads_of(it.info.exp_name)
        ptxt = "-".join(pads) if pads else "?"
        if L is None or not np.isfinite(R):
            missing.append(f"run {it.run_id}（pad {ptxt}）" + ("" if np.isfinite(R) else "：範圍內點數不足"))
            continue
        W = W or W0
        pts.append((L, R, W, it))
        rows.append([it.run_id, ptxt, L, W, R])
        lines.append(f"run {it.run_id:>4}  pad {ptxt:<7} L = {L:g} μm  W = {W:g} μm  R = {_ohm(R)}（{how}）")
    ax_c.set_xlabel(xl)
    ax_c.set_ylabel(yl)
    ax_c.set_title("每筆的直線擬合", fontsize=9)
    head = [f"接線表：{src or '（沒有）'}"]
    if missing:
        head.append("找不到間距、沒算進去：" + "、".join(missing))
    if len({round(L, 9) for L, *_ in pts}) < 2:
        ax_t.text(0.5, 0.5, "至少要 2 個不同間距才能做 TLM\n（接線表或逐筆設定表填間距）",
                  ha="center", va="center", transform=ax_t.transAxes, color="0.4")
        ax_t.set_axis_off()
        return Result(text="\n".join(head + lines),
                      hint="TLM 需要間距：在 .db 旁放 接線表.csv，或在參數「接線表」打 37-38: 2, 38-13: 4",
                      export={"tlm_runs": (["run_id", "pads", "L_um", "W_um", "R_ohm"], rows)})
    L, R, W = (np.array([q[k] for q in pts], float) for k in range(3))
    f = tlm_fit(L, R, W)
    same_w = np.allclose(W, W[0])
    yv = R if same_w else R * W
    ylab = "R (Ω)" if same_w else "R·W (Ω·μm)"
    for (Lk, Rk, Wk, it), yk in zip(pts, yv):
        ax_t.plot(Lk, yk, "o", color=it.color, ms=7, mec="k", mew=0.5)
    xmin = min(-2 * f["lt"], 0) if np.isfinite(f["lt"]) and f["lt"] > 0 else 0
    xx = np.linspace(xmin, L.max() * 1.05, 50)
    fit_y = (2 * f["rcw"] + f["rsh"] * xx) / (W[0] if same_w else 1)
    ax_t.plot(xx, fit_y, "-", color="C3", lw=1.2, gid="nohover",
              label=f"擬合（R² = {f['r2']:.4f}）")
    ax_t.axvline(0, color="0.6", lw=0.8, gid="nohover")
    ax_t.axhline(0, color="0.6", lw=0.8, gid="nohover")
    ax_t.plot(0, 2 * f["rcw"] / (W[0] if same_w else 1), "s", color="C3", ms=6, label="截距 = 2R_c" + ("" if same_w else "·W"))
    if np.isfinite(f["lt"]) and f["lt"] > 0:
        ax_t.plot(-2 * f["lt"], 0, "v", color="C3", ms=7, label="−2L_T")
    ax_t.set_xlabel("間距 L (μm)")
    ax_t.set_ylabel(ylab)
    ax_t.set_title("TLM：R 對間距", fontsize=9)
    ax_t.legend(fontsize=8, loc="upper left")
    res = [f"R_c = {_ohm(f['rc'])}（W = {f['W']:g} μm；R_c·W = {f['rcw'] / 1000:.4g} Ω·mm）",
           f"R_sheet = {_ohm(f['rsh'], 'Ω')}/□",
           f"L_T = {f['lt']:.4g} μm" + (f"，ρ_c = {f['rho_c']:.3g} Ω·cm²" if np.isfinite(f['rho_c']) else ""),
           f"R² = {f['r2']:.4f}（{len(pts)} 個點）"]
    if f["rcw"] < 0:
        res.append("注意：截距是負的（接觸電阻 < 0），通常是間距表寫錯、接點品質差異大或點太少")
    return Result(text="\n".join(head + res + [""] + lines),
                  export={"tlm_runs": (["run_id", "pads", "L_um", "W_um", "R_ohm"], rows),
                          "tlm_fit": (["Rc_ohm", "RcW_ohm_um", "Rsheet_ohm_sq", "LT_um", "rho_c_ohm_cm2", "R2"],
                                      [[f["rc"], f["rcw"], f["rsh"], f["lt"], f["rho_c"], f["r2"]]])})
