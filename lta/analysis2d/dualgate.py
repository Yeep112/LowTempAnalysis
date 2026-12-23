"""雙閘極（V_b × V_t）→ 載子濃度 n 與位移場 D 的色圖。

  n = [C_b (V_b − V_b0) + C_t (V_t − V_t0)] / e
  D = [C_b (V_b − V_b0) − C_t (V_t − V_t0)] / (2 ε₀)        （Zhang et al., Nature 459, 820 (2009) 的定義）

C = ε₀ε_r/d、V₀ 在「工具 → ⚡ 閘極換算」（每個閘極一組）。左邊是原始的 V_b × V_t 色圖（畫出 n = 0、D = 0 的線），
右邊是換到 (n, D) 的色圖：同一個 n 下 D 改變時的變化（例如能隙打開）一眼就看得出來。
"""
from ..core.quiet import swallowed as _swallowed
import numpy as np

from ..core import gatecal as G
from ..core.measurement import is_field, is_gate, plain, si_scale
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits

ZS = ["量測值", "量測值 ÷ 名稱裡的電流 I（→ 電阻）", "log₁₀|量測值|"]
COORDS = ["n_b – n_t（每個閘極各自的載子濃度，例如 n_SiO2 – n_hBN）", "n – D（總載子濃度、位移場）",
          "V_b – V_t（原始閘極電壓）"]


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


MERGE_MAX = 1500          # 合併後每一軸最多幾格（某一筆步階很細時不會變成超大的格子）


def _oriented(it, mode):
    """一筆雙閘極資料 → (Vb 軸, Vt 軸, VB, VT, Z, zname, zunit, 說明)，陣列都是 (N_b, N_t)：V_b 沿第 0 軸。
    mode = ZS[1] 時用名稱裡的 I=… 除成電阻（lock-in 的 dV/dI、已經是 Ω 的不再除）。"""
    m = it.map2d()
    slow_b = G._side(m.slow.name) == "bottom" or G._side(m.slow.name) == G._side(m.fast.name)
    Vb_ax, Vt_ax = (m.slow, m.fast) if slow_b else (m.fast, m.slow)
    VB = np.asarray(Vb_ax.values, float)
    VT = np.asarray(Vt_ax.values, float)
    Z = np.asarray(m.z.values, float)
    if not slow_b:
        VB, VT, Z = VB.T, VT.T, Z.T
    zname, zunit = m.z.sym, m.z.unit
    notes = []
    if mode == ZS[1] and (getattr(m.z, "d_order", 0) or m.z.unit in ("Ω", "S")):
        notes.append(f"run {it.run_id}：量測值已經是 lock-in 的 dV/dI（資料處理除過交流激發），不再除以電流")
    elif mode == ZS[1]:
        I = _bias_current(getattr(it.info, "exp_name", ""))
        if I:
            Z = Z / I
            zname, zunit = "R", "Ω"
            notes.append(f"run {it.run_id}：顏色 = 量測值 ÷ I（I = {I:g} A，從名稱讀的）")
        else:
            notes.append(f"run {it.run_id}：名稱裡找不到電流（例如 I=4e-8），顏色照原本的量測值")
    return Vb_ax, Vt_ax, VB, VT, Z, zname, zunit, notes


def _step(v):
    d = np.abs(np.diff(np.unique(np.round(np.asarray(v, float)[np.isfinite(v)], 9))))
    d = d[d > 0]
    return float(np.median(d)) if len(d) else np.nan


def merge_dual(parts):
    """好幾筆 (VB, VT, Z) → 合併到同一個規則格子（重疊的地方平均、沒有資料的地方 NaN）。回傳 (VB, VT, Z, 說明)。"""
    vb_all = np.concatenate([P_[0].ravel() for P_ in parts])
    vt_all = np.concatenate([P_[1].ravel() for P_ in parts])
    db = np.nanmin([_step(P_[0][:, 0]) for P_ in parts])
    dt = np.nanmin([_step(P_[1][0, :]) for P_ in parts])
    b0, b1 = np.nanmin(vb_all), np.nanmax(vb_all)
    t0, t1 = np.nanmin(vt_all), np.nanmax(vt_all)
    note = ""
    if not np.isfinite(db) or db <= 0:
        db = (b1 - b0) / 200 or 1.0
    if not np.isfinite(dt) or dt <= 0:
        dt = (t1 - t0) / 200 or 1.0
    if (b1 - b0) / db + 1 > MERGE_MAX:
        db = (b1 - b0) / (MERGE_MAX - 1)
        note = f"V_b 的格子放寬到 {db:.3g} V（最細的那一筆太細）"
    if (t1 - t0) / dt + 1 > MERGE_MAX:
        dt = (t1 - t0) / (MERGE_MAX - 1)
        note += ("、" if note else "") + f"V_t 的格子放寬到 {dt:.3g} V"
    nb = int(round((b1 - b0) / db)) + 1
    nt = int(round((t1 - t0) / dt)) + 1
    tot = np.zeros((nb, nt))
    cnt = np.zeros((nb, nt))
    for VB, VT, Z in parts:
        ok = np.isfinite(VB) & np.isfinite(VT) & np.isfinite(Z)
        ib = np.clip(np.rint((VB[ok] - b0) / db).astype(int), 0, nb - 1)
        jt = np.clip(np.rint((VT[ok] - t0) / dt).astype(int), 0, nt - 1)
        np.add.at(tot, (ib, jt), Z[ok])
        np.add.at(cnt, (ib, jt), 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        Zm = np.where(cnt > 0, tot / np.maximum(cnt, 1), np.nan)
    vb = b0 + db * np.arange(nb)
    vt = t0 + dt * np.arange(nt)
    VBg, VTg = np.meshgrid(vb, vt, indexing="ij")
    filled = float(np.mean(cnt > 0)) * 100
    return VBg, VTg, Zm, (note + "；" if note else "") + f"格子 {nb} × {nt}，有資料的格子 {filled:.0f}%"


def dual_data(items, mode):
    """雙閘極頁共用：一筆或好幾筆（自動合併成一張 V_b × V_t 圖）。回傳 dict。"""
    from ..core import measurement as M
    parts, notes, names = [], [], None
    zname = zunit = None
    for it in items:
        Vb_ax, Vt_ax, VB, VT, Z, zn, zu, nts = _oriented(it, mode)
        if names is None:
            names, zname, zunit = (Vb_ax.name, Vt_ax.name), zn, zu
        elif (Vb_ax.name, Vt_ax.name) != names:
            raise ValueError(f"run {it.run_id} 的閘極是 {Vb_ax.name} × {Vt_ax.name}，和第一筆（{names[0]} × {names[1]}）"
                             "不一樣，不能合併")
        elif zu != zunit:
            raise ValueError(f"run {it.run_id} 的量測值單位是 {zu}，和第一筆（{zunit}）不一樣，不能合併"
                             "（顏色選「量測值 ÷ 電流」或檢查 lock-in 的資料處理）")
        parts.append((VB, VT, Z))
        notes += nts
    runs = [it.run_id for it in items]
    if len(parts) == 1:
        VB, VT, Z = parts[0]
        merged = ""
    else:
        VB, VT, Z, merged = merge_dual(parts)
        notes.insert(0, f"合併 {len(parts)} 筆（run {', '.join(map(str, runs))}）成一張 V_b × V_t 圖：{merged}")
    label = f"run {runs[0]}" if len(runs) == 1 else f"run {min(runs)}–{max(runs)}（{len(runs)} 筆合併）"
    return dict(Vb_ax=M.Axis(names[0], "V", VB), Vt_ax=M.Axis(names[1], "V", VT), VB=VB, VT=VT, Z=Z,
                zname=zname, zunit=zunit, notes=notes, runs=runs, label=label, merged=bool(merged))


@analysis("2D", "雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）", group="閘極", icon="▦", order=220, multi=True,
          conditions=("dualgate",), requires=_both_gates, params=[
    P("coords", "座標", COORDS[0], COORDS,
      tip="n_b – n_t：底部、頂部閘極各自感應的載子濃度（notebook 的 n_SiO2 vs n_hBN）；"
          "n – D：總載子濃度 n = n_b + n_t 與位移場 D（同一個 n 下比較不同 D）；V_b – V_t：不換算"),
    P("z", "顏色", ZS[1], ZS, tip="定電流量電壓時（名稱裡有 I=4e-8），除以電流就是電阻；找不到電流就照原本的量測值"),
    P("show_raw", "左邊也畫原始的 V_b × V_t 色圖（含 n = 0、D = 0 的線）", False,
      tip="用來檢查 V₀：青線（n = 0）應該對準電阻最大的那條脊線"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("cmap", "色盤", "hot", CMAPS),
], help="兩個掃描軸都是閘極（例如 BG × TG）：換成載子濃度 n 與位移場 D 畫色圖。介電層與 V₀ 在「工具 → ⚡ 閘極換算」設定。"
        "選好幾筆（例如 BG 分段掃的）會自動合併成一張圖。")
def dual_gate_map(fig, items, p):
    mode = p.get("z", ZS[1])
    dd = dual_data(items, mode)
    Vb_ax, Vt_ax, Z, zname, zunit, notes = dd["Vb_ax"], dd["Vt_ax"], dd["Z"], dd["zname"], dd["zunit"], dd["notes"]
    cal_b, cal_t = G.get(Vb_ax.name), G.get(Vt_ax.name)
    vb0, vt0, off_src = G.dual_offsets(Vb_ax.name, Vt_ax.name)
    n, D = G.dual(Vb_ax.values, Vt_ax.values, cal_b, cal_t, (vb0, vt0))
    tag = dd["label"]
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
        X0, Y0 = Vb_ax.values, Vt_ax.values
        add_map(fig, ax0, X0, Y0, Z, p["cmap"], vl, zlabel)
        try:
            ax0.contour(X0, Y0, nd, levels=[0], colors="cyan", linewidths=1.2)
            ax0.contour(X0, Y0, Dd, levels=[0], colors="white", linewidths=1.0, linestyles="--")
        except Exception:
            _swallowed()
        ls_, lf_ = G.gate_labels(Vb_ax, Vt_ax)
        ax0.set_xlabel(f"{ls_} (V)")
        ax0.set_ylabel(f"{lf_} (V)")
        ax0.set_title("原始：青線 n = 0、白虛線 D = 0", fontsize=9)
    else:
        ax = fig.add_subplot(111)
    coords = p.get("coords", COORDS[0])
    nb = G.density(Vb_ax.values, cal_b) / 1e16
    nt = G.density(Vt_ax.values, cal_t) / 1e16
    sb, st = G.mat_ascii(cal_b) or "b", G.mat_ascii(cal_t) or "t"
    if coords == COORDS[0]:
        X, Y = nb, nt
        xl, yl = f"$n_{{\\mathrm{{{sb}}}}}$ ($10^{{12}}$ cm$^{{-2}}$)", f"$n_{{\\mathrm{{{st}}}}}$ ($10^{{12}}$ cm$^{{-2}}$)"
        title = f"{tag}：n_{sb} – n_{st}"
    elif coords == COORDS[1]:
        X, Y = nd, Dd
        xl, yl = "$n$ ($10^{12}$ cm$^{-2}$)", "$D$ (V/nm)"
        title = f"{tag}：n – D"
    else:
        X, Y = Vb_ax.values, Vt_ax.values
        lb, lt = G.gate_labels(Vb_ax, Vt_ax)
        xl, yl = f"{lb} (V)", f"{lt} (V)"
        title = f"{tag}：V_b – V_t"
    add_map(fig, ax, X, Y, Z, p["cmap"], vl, zlabel)
    if coords == COORDS[1]:
        ax.axhline(0, color="white", lw=0.8, ls="--", gid="nohover")
        ax.axvline(0, color="cyan", lw=0.8, ls="--", gid="nohover")
    else:
        try:
            ax.contour(X, Y, nd, levels=[0], colors="cyan", linewidths=1.0)
        except Exception:
            _swallowed()
    ax.set_xlabel(xl)
    ax.set_ylabel(yl)
    ax.set_title(title + "（青線：n = 0）" if coords != COORDS[1] else title, fontsize=9)
    lines = [f"{tag}：座標 = {coords.split('（')[0]}",
             "計算方式（每個閘極的介電層在「工具 → ⚡ 閘極換算」設定，存在這個資料庫）："]
    lines += ["　" + t for t in G.formula_lines(Vb_ax.name, cal_b)]
    lines += ["　" + t for t in G.formula_lines(Vt_ax.name, cal_t)]
    lines += [f"　總載子濃度 n = [C_b(V_b − V_b0) + C_t(V_t − V_t0)]/e、位移場 D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)] / (2ε₀)，"
              f"V_b0 = {vb0:+.4g} V、V_t0 = {vt0:+.4g} V（{off_src}）",
              "　（n_b – n_t 座標是每個閘極各自用自己的 V₀：n_b = C_b(V_b − V₀,b)/e、n_t = C_t(V_t − V₀,t)/e）",
              f"n_b = {np.nanmin(nb):+.3g} ~ {np.nanmax(nb):+.3g}、n_t = {np.nanmin(nt):+.3g} ~ {np.nanmax(nt):+.3g}、"
              f"n = {np.nanmin(nd):+.3g} ~ {np.nanmax(nd):+.3g} ×10¹² cm⁻²；D = {np.nanmin(Dd):+.3g} ~ {np.nanmax(Dd):+.3g} V/nm"]
    lines += notes
    if cal_b.get("default") or cal_t.get("default"):
        lines.append("⚠ 有閘極用的是預設介電層：到「工具 → ⚡ 閘極換算」填實際的材料、厚度與 V₀（頂部 hBN 的厚度每個樣品不同）")
    cards = [("底部", G.short(Vb_ax.name, cal_b)), ("頂部", G.short(Vt_ax.name, cal_t)),
             ("n", f"{np.nanmin(nd):+.3g} ~ {np.nanmax(nd):+.3g} ×10¹²"),
             ("D", f"{np.nanmin(Dd):+.3g} ~ {np.nanmax(Dd):+.3g} V/nm")]
    rows = [list(r) for r in zip(Vb_ax.values.ravel(), Vt_ax.values.ravel(), nb.ravel(), nt.ravel(), nd.ravel(),
                                 Dd.ravel(), Z.ravel())]
    return Result(text="\n".join(lines), cards=cards,
                  export={"dual_gate_map": ([f"{Vb_ax.name} (V)", f"{Vt_ax.name} (V)", "n_b (1e12 cm^-2)",
                                             "n_t (1e12 cm^-2)", "n (1e12 cm^-2)", "D (V/nm)", plain(zlabel)], rows)})
