"""雙閘極（V_b × V_t）→ 載子濃度 n 與位移場 D 的色圖。

  n = [C_b (V_b − V_b0) + C_t (V_t − V_t0)] / e
  D = [C_b (V_b − V_b0) − C_t (V_t − V_t0)] / (2 ε₀)        （Zhang et al., Nature 459, 820 (2009) 的定義）

C = ε₀ε_r/d、V₀ 在「工具 → ⚡ 閘極換算」（每個閘極一組）。左邊是原始的 V_b × V_t 色圖（畫出 n = 0、D = 0 的線），
右邊是換到 (n, D) 的色圖：同一個 n 下 D 改變時的變化（例如能隙打開）一眼就看得出來。
"""
import numpy as np

from ..core import gatecal as G
from ..core.measurement import is_field, is_gate, plain, si_scale
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits

ZS = ["量測值", "量測值 ÷ 名稱裡的電流 I（→ 電阻）", "log₁₀|量測值|"]


def _both_gates(info):
    sp = [n for n in info.setpoints if is_gate(n, info.units.get(n, "")) and not is_field(n, info.units.get(n, ""))]
    return info.is_2d and len(sp) >= 2


def _bias_current(name):
    """實驗名稱裡的 'I=4e-8' → 4e-8（A）；沒有 → None。"""
    import re
    m = re.search(r"(?<![A-Za-z0-9])I\s*=\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(nA|uA|μA|mA|A)?", str(name or ""))
    if not m:
        return None
    val = float(m.group(1)) * {"nA": 1e-9, "uA": 1e-6, "μA": 1e-6, "mA": 1e-3}.get(m.group(2) or "A", 1.0)
    return val if val != 0 else None


@analysis("2D", "雙閘極 n–D 色圖（V_b × V_t → 載子濃度、位移場）", group="進階 · 電場", icon="⧉", order=220, multi=False,
          conditions=("gate",), requires=_both_gates, params=[
    P("z", "顏色", ZS[1], ZS, tip="定電流量電壓時（名稱裡有 I=4e-8），除以電流就是電阻；找不到電流就照原本的量測值"),
    P("show_raw", "左邊也畫原始的 V_b × V_t 色圖（含 n = 0、D = 0 的線）", True,
      tip="用來檢查 V₀：青線（n = 0）應該對準電阻最大的那條脊線"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("cmap", "色盤", "hot", CMAPS),
], help="兩個掃描軸都是閘極（例如 BG × TG）：換成載子濃度 n 與位移場 D 畫色圖。介電層與 V₀ 在「工具 → ⚡ 閘極換算」設定。")
def dual_gate_map(fig, items, p):
    it = items[0]
    m = it.map2d()
    slow_b = G._side(m.slow.name) == "bottom"
    if G._side(m.slow.name) == G._side(m.fast.name):          # 兩個都猜成同一側：慢軸當底部
        slow_b = True
    Vb_ax, Vt_ax = (m.slow, m.fast) if slow_b else (m.fast, m.slow)
    cal_b, cal_t = G.get(Vb_ax.name), G.get(Vt_ax.name)
    n, D = G.dual(Vb_ax.values, Vt_ax.values, cal_b, cal_t)
    Z = np.asarray(m.z.values, float)
    zname, zunit = m.z.sym, m.z.unit
    notes = []
    mode = p.get("z", ZS[1])
    if mode == ZS[1]:
        I = _bias_current(getattr(it.info, "exp_name", ""))
        if I:
            Z = Z / I
            zname, zunit = "R", "Ω"
            notes.append(f"顏色 = 量測值 ÷ I（I = {I:g} A，從名稱讀的）")
        else:
            notes.append("名稱裡找不到電流（例如 I=4e-8），顏色照原本的量測值")
    if mode == ZS[2]:
        with np.errstate(divide="ignore", invalid="ignore"):
            Z = np.log10(np.where(np.abs(Z) > 0, np.abs(Z), np.nan))
        zlabel = f"log₁₀|{plain(zname)}| [{zunit}]"
    else:
        pz, uz = si_scale(Z, zunit)
        Z = Z / pz
        zlabel = f"{zname} ({uz})"
    vl = color_limits(Z, p["range"], p["vmin"], p["vmax"])
    nd, Dd = n / 1e16, D / 1e9
    if p.get("show_raw", True):
        gs = fig.add_gridspec(1, 2)
        ax0 = fig.add_subplot(gs[0])
        ax = fig.add_subplot(gs[1])
        ps, us = si_scale(m.slow.values, m.slow.unit)
        pf, uf = si_scale(m.fast.values, m.fast.unit)
        add_map(fig, ax0, m.slow.values / ps, m.fast.values / pf, Z, p["cmap"], vl, zlabel)
        X0, Y0 = m.slow.values / ps, m.fast.values / pf
        try:
            ax0.contour(X0, Y0, nd, levels=[0], colors="cyan", linewidths=1.2)
            ax0.contour(X0, Y0, Dd, levels=[0], colors="white", linewidths=1.0, linestyles="--")
        except Exception:
            pass
        ax0.set_xlabel(f"{m.slow.sym} ({us})")
        ax0.set_ylabel(f"{m.fast.sym} ({uf})")
        ax0.set_title("原始：青線 n = 0、白虛線 D = 0", fontsize=9)
    else:
        ax = fig.add_subplot(111)
    add_map(fig, ax, nd, Dd, Z, p["cmap"], vl, zlabel)
    ax.axhline(0, color="white", lw=0.8, ls="--", gid="nohover")
    ax.axvline(0, color="cyan", lw=0.8, ls="--", gid="nohover")
    ax.set_xlabel("$n$ ($10^{12}$ cm$^{-2}$)")
    ax.set_ylabel("$D$ (V/nm)")
    ax.set_title(f"run {it.run_id}：n–D", fontsize=9)
    lines = [f"run {it.run_id}：底部閘極 {Vb_ax.name}、頂部閘極 {Vt_ax.name}",
             "　" + G.describe(Vb_ax.name, cal_b), "　" + G.describe(Vt_ax.name, cal_t),
             f"n = {np.nanmin(nd):+.3g} ~ {np.nanmax(nd):+.3g} ×10¹² cm⁻²，D = {np.nanmin(Dd):+.3g} ~ {np.nanmax(Dd):+.3g} V/nm",
             "D 的定義：D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)]/(2ε₀)；V_b0、V_t0 = 中性點且 D = 0 的位置"] + notes
    if cal_b.get("default") or cal_t.get("default"):
        lines.append("⚠ 有閘極用的是預設介電層：到「工具 → ⚡ 閘極換算」填實際的厚度、ε_r 與 V₀")
    cards = [("n 範圍", f"{np.nanmin(nd):+.3g} ~ {np.nanmax(nd):+.3g} ×10¹² cm⁻²"),
             ("D 範圍", f"{np.nanmin(Dd):+.3g} ~ {np.nanmax(Dd):+.3g} V/nm")]
    rows = [[a, b, c, d, z] for a, b, c, d, z in zip(Vb_ax.values.ravel(), Vt_ax.values.ravel(), nd.ravel(),
                                                      Dd.ravel(), Z.ravel())]
    return Result(text="\n".join(lines), cards=cards,
                  export={"n_D_map": ([f"{Vb_ax.name} (V)", f"{Vt_ax.name} (V)", "n (1e12 cm^-2)", "D (V/nm)",
                                       plain(zlabel)], rows)})
