"""2D（磁場 x 電流）分析：
  field_map        V(B, I) 色圖，可自動找 B0（正向切換電流最大處）並平移
  field_dvdi_map   dV/dI(B, I) 色圖
  field_cuts       指定磁場切 IV，找 transition point 與 bulk transition，畫 I vs B
"""
from __future__ import annotations
from ...core.quiet import swallowed as _swallowed

import os

import numpy as np
import matplotlib.pyplot as plt
from matplotlib import colormaps

from . import register
from ...core.common import coord, cmap_n
from ...core.pipeline import is_lockin
from ...analysis2d._common import switching_current, find_B0, one_sided, small_cross, cross_frac  # noqa: F401
from ...analysis2d.cuts import (find_transition_point, bulk_transition, bulk_in_window,  # noqa: F401
                               detect_cut_transitions, _CUT_DEFAULTS, select_nearest)

def _gui_view(ctx):
    """介面存在這個資料庫的畫面設定（per_run_settings.json 的 __view__）；讀不到 → {}。"""
    try:
        import json
        import os
        path = os.path.abspath(ctx.db.path)
        cfg = os.path.join(os.path.dirname(path), "01 Figure", "gui", "per_run_settings.json")
        with open(cfg, encoding="utf-8") as f:
            return (json.load(f).get(os.path.basename(path)) or {}).get("__view__") or {}
    except Exception:
        return {}


def _holder(ctx, job):
    """樣品的 holder：設定檔的 holder（平行板 / 垂直板 / 不分方向）> 介面在這個資料庫選的 > 平行板。"""
    from ...core import measurement as M
    h = job.get("holder") or _gui_view(ctx).get("holder")
    return h if h in M.HOLDERS else "平行板"


def _dir_tag(ds, job, ctx=None):
    """檔名裡的磁場方向：_Bperp（垂直樣品）、_Bpar_z（平行樣品、z 方向）；不分方向 _Bz；不是 x/y/z 磁場 → ""。
    設定檔 dir_in_name = false 就不加（照以前的檔名）。"""
    from ...core import measurement as M
    if job.get("dir_in_name", True) is False:
        return ""
    ax = M.field_axis(ds.field_name())
    if not ax:
        return ""
    perp = M.HOLDER_PERP.get(_holder(ctx, job) if ctx is not None else "平行板")
    if perp is None:
        return f"_B{ax}"
    return "_Bperp" if ax == perp else f"_Bpar_{ax}"


def _field_label(ds, job, ctx=None):
    """磁場軸的名稱：垂直樣品 B⊥、平行樣品 B∥x / B∥y / B∥z（依樣品的 holder）；field_label 可以自己寫。"""
    if job.get("field_label"):
        return job["field_label"]
    from ...core import measurement as M
    ax = M.field_axis(ds.field_name())
    if not ax:
        return "B"
    return "$" + M.math_sym(M.field_symbol(ax, _holder(ctx, job) if ctx is not None else None)) + "$"


# ---- B0：正向切換電流最大的磁場 ----
def _search_mT(job):
    s = job.get("B0_search_mT")
    if not s:
        return None
    return [None if (x is None or str(x).lower() == "none") else float(x) for x in s]


def _cross_pct(ctx, job):
    """「跨過 0 太少就提醒」的門檻（%）：設定檔的 small_cross_pct > 這個資料庫在介面設的（所有功能共用的 cross_pct）> 預設 10。
    回傳 (值或 None, 來源)。"""
    if job.get("small_cross_pct") not in (None, ""):
        return job.get("small_cross_pct"), "設定檔"
    try:
        import json
        import os
        path = os.path.abspath(ctx.db.path)
        cfg = os.path.join(os.path.dirname(path), "01 Figure", "gui", "per_run_settings.json")
        with open(cfg, encoding="utf-8") as f:
            per = (json.load(f).get(os.path.basename(path)) or {}).get("__params__") or {}
        for d in per.values():
            if isinstance(d, dict) and str(d.get("cross_pct", "")).strip():
                return d["cross_pct"], "介面的設定"
    except Exception:
        _swallowed()
    return None, "預設"


def _b0(ctx, B, I, V, job, default=False):
    """每一筆有沒有平移、平移多少（寫法和介面的文字結果一樣）：回傳 (B0 [T], 說明, 有沒有平移)。
    只掃一邊（沒跨過 0）→ 照原始數據；跨過 0 但很少（< small_cross_pct %，預設 10）→ 平移但提醒可能不準。"""
    Bl = np.asarray(B)[:, 0]
    if not job.get("shift_B0", default):
        B0, how = 0.0, "沒有平移（shift_B0 = false）"
    elif one_sided(Bl):
        B0, how = 0.0, "只掃一邊（沒有跨過 0），沒有平移"
    else:
        B0, Ic_peak, _ = find_B0(B, I, V, float(job.get("B0_threshold_mV", 0.5)), _search_mT(job))
        how = f"平移 {B0 / 1e-3:+.4g} mT（B0 = {B0 / 1e-3:.4f} mT，Ic+ max {Ic_peak / 1e-6:.1f} uA）"
        pct, src = _cross_pct(ctx, job)
        frac = cross_frac(pct)
        if small_cross(Bl, frac) is not None:
            how += f"　⚠ 跨過 0 的範圍很小（短的那邊 < {frac * 100:g}%，{src}），可能不準"
    ctx.log(f"  平移：{how}")
    return B0, how, bool(job.get("shift_B0", default)) and not one_sided(Bl)


def _log_shifts(ctx, shifts):
    """好幾筆時最後再列一次：每一筆有沒有平移、平移多少（和介面「多筆 Ic(B)」的文字結果一致）。"""
    if len(shifts) > 1:
        ctx.log("每一筆有沒有平移：")
        for rid, how in shifts:
            ctx.log(f"  run {rid:>4}：{how}")


@register("field_map", "V(B, I) 色圖；shift_B0 = true 時以 B0 為原點（small_cross_pct：跨過 0 太少就提醒，不寫 = 用介面設的）")
def field_map(ctx, job):
    shifts = []
    for r in ctx.resolve_runs(job):
        rid = r["run_id"]
        ds = ctx.db.load(rid)
        B, I, V = ds.grid(y=job.get("voltage"))
        ctx.log(f"run {rid}: {B.shape[0]} fields x {B.shape[1]} currents, "
                f"B = {B.min() / 1e-3:.2f} ~ {B.max() / 1e-3:.2f} mT")
        label = _field_label(ds, job, ctx)
        B0, how, shifted = _b0(ctx, B, I, V, job)
        shifts.append((rid, how))
        a, b = job.get("field_index_range", [0, B.shape[0]])
        Bp, Ip, Vp = (B[a:b] - B0) / 1e-3, I[a:b] / 1e-6, V[a:b] / 1e-3
        fig, ax = plt.subplots(figsize=(9, 7), constrained_layout=True)
        mesh = ax.pcolormesh(Bp, Ip, Vp, shading="auto", cmap=job.get("cmap", "magma"),
                             vmin=job.get("vmin"), vmax=job.get("vmax"))
        cbar = fig.colorbar(mesh, ax=ax)
        cbar.set_label("V (mV)", fontsize=18)
        cbar.ax.tick_params(labelsize=16)
        if shifted:                     # 只掃一邊沒有平移：軸名稱照原始數據寫（不寫 −B0）
            if job.get("mark_B0", True):
                ax.axvline(0, color="cyan", ls="--", lw=1, alpha=0.6)
            ax.set_xlabel(label + r"$-B_0$ (mT)", fontsize=18)
        else:
            ax.set_xlabel(label + " (mT)", fontsize=18)
        ax.set_ylabel(r"I ($\mu$A)", fontsize=18)
        ax.tick_params(labelsize=16)
        if job.get("ylim"):
            ax.set_ylim(*job["ylim"])
        if job.get("xlim"):
            ax.set_xlim(*job["xlim"])
        ax.set_title(f"run {rid}  {r['info'].exp_name}", fontsize=10)
        Baxis, Iaxis = Bp[:, 0], Ip[0, :]

        def fmt(x, y, Baxis=Baxis, Iaxis=Iaxis, Vp=Vp):
            i = int(np.argmin(np.abs(Baxis - x)))
            j = int(np.argmin(np.abs(Iaxis - y)))
            return f"B = {x:+.4f} mT, I = {y:+.3f} uA, V = {Vp[i, j]:+.4f} mV"
        ax.format_coord = fmt
        suffix = "_shifted" if shifted else ""
        ctx.save(fig, f"field_map_run{rid}{_dir_tag(ds, job, ctx)}{suffix}")
    _log_shifts(ctx, shifts)


@register("field_dvdi_map", "dV/dI(B, I) 色圖（shift_B0、small_cross_pct 同 field_map）")
def field_dvdi_map(ctx, job):
    shifts = []
    for r in ctx.resolve_runs(job):
        rid = r["run_id"]
        ds = ctx.db.load(rid)
        B, I, V = ds.grid(y=job.get("voltage"))
        with np.errstate(divide="ignore", invalid="ignore"):
            d = np.diff(V, axis=1) / np.diff(I, axis=1)
        ctx.log(f"run {rid}:")
        B0, how, shifted = _b0(ctx, B, I, V, job)
        shifts.append((rid, how))
        a, b = job.get("field_index_range", [0, B.shape[0]])
        X = (B[a:b, :-1] - B0) / 1e-3
        Y = I[a:b, :-1] / 1e-6
        Z = d[a:b]
        fig, ax = plt.subplots(figsize=(10, 8))
        im = ax.pcolormesh(X, Y, Z, cmap=job.get("cmap", "hot"), shading="auto",
                           vmin=job.get("vmin", 0), vmax=job.get("vmax", 1))
        cbar = fig.colorbar(im, ax=ax)
        cbar.set_label(r"dV/dI ($\Omega$)", fontsize=22)
        cbar.ax.tick_params(labelsize=20)
        label = _field_label(ds, job, ctx) + (r"$-B_0$" if shifted else "")
        ax.set_xlabel(label + " (mT)", fontsize=22)
        ax.set_ylabel(r"I ($\mu$A)", fontsize=22)
        ax.tick_params(labelsize=20)
        if job.get("ylim"):
            ax.set_ylim(*job["ylim"])
        ax.format_coord = coord("B = {x:+.4f} mT, I = {y:+.3f} uA")
        fig.tight_layout()
        ctx.save(fig, f"field_dVdI_map_run{rid}{_dir_tag(ds, job, ctx)}")
    _log_shifts(ctx, shifts)


# ---- field_cuts ----
@register("field_cuts", "指定磁場切 IV：transition point + bulk transition，畫 I vs B")
def field_cuts(ctx, job):
    p = {k: type(v)(job.get(k, v)) for k, v in _CUT_DEFAULTS.items()}
    t_label = job.get("transition_label", "transition point")
    b_label = job.get("bulk_label", "bulk transition")
    use_bulk = job.get("bulk", True)
    shifts = []
    for r in ctx.resolve_runs(job):
        rid = r["run_id"]
        ds = ctx.db.load(rid)
        B, I, V = ds.grid(y=job.get("voltage"))
        B_list = B[:, 0]
        ctx.log(f"run {rid}: {B.shape[0]} fields x {B.shape[1]} currents, "
                f"B = {B_list.min() / 1e-3:.2f} ~ {B_list.max() / 1e-3:.2f} mT")
        B0, how, _shifted = _b0(ctx, B, I, V, job, default=True)
        shifts.append((rid, how))
        B_shift_mT = np.round((B_list - B0) / 1e-3, 6) + 0.0

        targets = job.get("fields_mT")
        if not targets:
            raise ValueError("field_cuts 需要 fields_mT = [...]")
        if isinstance(targets, dict):   # {start, stop, step}
            targets = list(np.arange(targets["start"], targets["stop"] + targets["step"] / 2,
                                     targets["step"]))
        tol = job.get("field_tolerance_mT", "auto")
        tol = None if str(tol).lower() in ("auto", "none", "") else float(tol)
        sel, notes, skipped, spacing = select_nearest(B_shift_mT, targets, tol)
        for n in notes:
            ctx.log("  " + n)
        for t in skipped:
            ctx.log(f"  target {t:+.2f} mT: {tol:.2f} mT 內沒有資料點，略過")
        if not sel:
            raise ValueError("沒有找到任何指定磁場")
        ctx.log(f"  選到 {len(sel)} 個磁場（資料間距 {spacing:.4g} mT）")
        flabel = _field_label(ds, job, ctx)

        trans, same = detect_cut_transitions(I, V, sel, B_shift_mT, p, use_bulk)

        ctx.log(f"  Transitions (I > 0): [{t_label} | {b_label}]")
        for row, k in enumerate(sel):
            _, It, _, Ib, _ = trans[row]
            tt = f"{It / 1e-6:8.2f} uA" if np.isfinite(It) else "   not found"
            bt = f"{Ib / 1e-6:8.2f} uA" if np.isfinite(Ib) else "   not found"
            note = "  (bulk searched near peak)" if same[row] else ""
            ctx.log(f"    B - B0 = {B_shift_mT[k]:+.4f} mT : {tt} | {bt}{note}")

        tag = f"_run{rid}{_dir_tag(ds, job, ctx)}"
        ctx.save_csv(f"transition_current_vs_field{tag}",
                     ["B-B0 (mT)", f"I {t_label} (uA)", f"V {t_label} (mV)",
                      f"I {b_label} (uA)", f"V {b_label} (mV)"],
                     [[f"{a:.6g}", f"{b_ / 1e-6:.4f}", f"{c / 1e-3:.5f}",
                       f"{d / 1e-6:.4f}", f"{e / 1e-3:.5f}"] for a, b_, c, d, e in trans])

        colors = cmap_n("turbo", len(sel))
        fcol = {k: colors(i) for i, k in enumerate(sel)}

        # 檢查圖
        fig, ax = plt.subplots(figsize=(7, 5))
        mesh = ax.pcolormesh(B / 1e-3, I / 1e-6, V / 1e-3, cmap="magma", shading="auto")
        for k in sel:
            ax.axvline(B_list[k] / 1e-3, color="cyan", lw=0.6)
        ax.axvline(B0 / 1e-3, color="red", lw=1.5, label=f"B0 = {B0 / 1e-3:.3f} mT")
        B_raw = trans[:, 0] + B0 / 1e-3
        ax.plot(B_raw, trans[:, 1] / 1e-6, "o", ms=4, mfc="none", mec="white", mew=1, label=t_label)
        if use_bulk:
            ax.plot(B_raw, trans[:, 3] / 1e-6, "s", ms=4, mfc="none", mec="cyan", mew=1, label=b_label)
        ax.set_xlabel("B (mT)", fontsize=12)
        ax.set_ylabel(r"I ($\mu$A)", fontsize=12)
        ax.set_title(f"run {rid}", fontsize=12)
        ax.legend(loc="lower right", fontsize=9)
        fig.colorbar(mesh, ax=ax, label="V (mV)")
        fig.tight_layout()
        ctx.save(fig, f"check_map{tag}")

        # 個別 IV
        n = len(sel)
        nc = min(3, n)
        nr = int(np.ceil(n / nc))
        fig, axes = plt.subplots(nr, nc, figsize=(5 * nc, 3.8 * nr), squeeze=False)
        for i, k in enumerate(sel):
            ax = axes[i // nc, i % nc]
            _, It, Vt, Ib, Vb = trans[i]
            ax.plot(I[k] / 1e-6, V[k] / 1e-3, lw=1.5, color=fcol[k])
            if np.isfinite(It):
                ax.plot(It / 1e-6, Vt / 1e-3, "o", ms=8, mfc="none", mec="red", mew=1.8, zorder=5)
                ax.annotate(f"{It / 1e-6:.0f} μA", (It / 1e-6, Vt / 1e-3), xytext=(-8, 8),
                            textcoords="offset points", ha="right", fontsize=9, color="red")
            if np.isfinite(Ib):
                ax.plot(Ib / 1e-6, Vb / 1e-3, "s", ms=8, mfc="none", mec="blue", mew=1.8, zorder=5)
                ax.annotate(f"{Ib / 1e-6:.0f} μA", (Ib / 1e-6, Vb / 1e-3), xytext=(8, -14),
                            textcoords="offset points", ha="left", fontsize=9, color="blue")
            ax.set_title(f"B - B0 = {B_shift_mT[k]:+.4f} mT", fontsize=12)
            ax.set_xlabel(r"I ($\mu$A)", fontsize=12)
            ax.set_ylabel("V (mV)", fontsize=12)
            ax.tick_params(labelsize=10)
        for i in range(n, nr * nc):
            axes[i // nc, i % nc].axis("off")
        fig.tight_layout()
        ctx.save(fig, f"IV_selected_fields{tag}")

        # 疊圖
        fig, ax = plt.subplots(figsize=(7, 5))
        for i, k in enumerate(sel):
            _, It, Vt, Ib, Vb = trans[i]
            ax.plot(I[k] / 1e-6, V[k] / 1e-3, lw=1.2, color=fcol[k], label=f"{B_shift_mT[k]:+.2f} mT")
            if np.isfinite(It):
                ax.plot(It / 1e-6, Vt / 1e-3, "o", ms=6, mfc="none", mec=fcol[k], mew=1.5, zorder=5)
            if np.isfinite(Ib):
                ax.plot(Ib / 1e-6, Vb / 1e-3, "s", ms=6, mfc="none", mec=fcol[k], mew=1.5, zorder=5)
        ax.set_xlabel(r"I ($\mu$A)", fontsize=14)
        ax.set_ylabel("V (mV)", fontsize=14)
        ax.tick_params(labelsize=12)
        ax.legend(title=flabel + r"$-B_0$", fontsize=7, title_fontsize=9, ncol=3)
        fig.tight_layout()
        ctx.save(fig, f"IV_field_dependence_overlay{tag}")

        # I vs B
        fig, ax = plt.subplots(figsize=(7.5, 5))
        cols = [(1, "-")] + ([(3, "--")] if use_bulk else [])
        for c, ls in cols:
            ok = np.isfinite(trans[:, c])
            ax.plot(trans[ok, 0], trans[ok, c] / 1e-6, ls, color="0.7", lw=1, zorder=1)
        handles = []
        for i, k in enumerate(sel):
            Bm, It, _, Ib, _ = trans[i]
            if np.isfinite(It):
                ax.scatter(Bm, It / 1e-6, s=60, marker="o", color=fcol[k], edgecolors="black",
                           linewidths=0.6, zorder=4)
            if np.isfinite(Ib):
                ax.scatter(Bm, Ib / 1e-6, s=55, marker="s", color=fcol[k], edgecolors="black",
                           linewidths=0.6, zorder=3)
            if np.isfinite(It) or np.isfinite(Ib):
                handles.append(plt.Line2D([], [], marker="o", ls="", ms=7, markerfacecolor=fcol[k],
                                          markeredgecolor="black", markeredgewidth=0.6,
                                          label=f"{Bm:+.2f} mT"))
        types = [plt.Line2D([], [], marker="o", ls="-", color="0.6", ms=7, markerfacecolor="white",
                            markeredgecolor="black", label=t_label)]
        if use_bulk:
            types.append(plt.Line2D([], [], marker="s", ls="--", color="0.6", ms=7,
                                    markerfacecolor="white", markeredgecolor="black", label=b_label))
        leg = ax.legend(handles=types, fontsize=9, loc="best")
        ax.add_artist(leg)
        ax.legend(handles=handles, title=flabel, fontsize=8, title_fontsize=9,
                  ncol=max(1, int(np.ceil(len(handles) / 15))), bbox_to_anchor=(1.02, 1),
                  loc="upper left")
        ax.set_xlabel(flabel + r"$-B_0$ (mT)", fontsize=14)
        ax.set_ylabel(r"Transition current $I$ (μA)", fontsize=14)
        ax.tick_params(labelsize=12)
        fig.tight_layout()
        ctx.save(fig, f"transition_current_vs_field{tag}")
    _log_shifts(ctx, shifts)


@register("field_dirs", "每個方向各一張的總表：B⊥、B∥x、B∥z（或 B∥y）的 Ic(B) 疊在同一張（normalize = true：(B − B₀)/B_c 比形狀）；"
                        "不同溫度各一組；另存每個方向 B_c 的長條圖和 CSV")
def field_dirs(ctx, job):
    """選的 run（runs = [...]，或不寫 = 全部有 x/y/z 磁場的 2D run）每一筆找 Ic+(B)，照方向分顏色疊在同一張，存成一個檔。
    B⊥ 實線、B∥ 虛線；normalize = true 時橫軸是 (B − B₀) / B_c（各方向自己的臨界場）。
    不同溫度（v2.62.0）：每個溫度一張子圖（同一個溫度的 B⊥ / B∥ 疊在一起）；另存 B_c 長條圖（橫軸溫度、每個方向一根）
    和 field_dirs_Bc.csv（run、溫度、方向、B₀、B_c）。"""
    from ...core.common import fmt_T
    from ...core import measurement as M
    from ...analysis2d._common import ic_rows, IC_METHODS
    from ...analysis2d.field_dirs import critical_field
    if job.get("runs") in (None, "", []) and "select" not in job:      # 不寫：全部有 x / y / z 磁場的 2D run
        ids = [i.run_id for i in ctx.db.runs() if i.is_2d and any(M.field_axis(n) for n in i.setpoints)]
        job = dict(job, runs=ids)
    runs = ctx.resolve_runs(job)
    rows = []
    for r in runs:
        rid = r["run_id"]
        ds = ctx.db.load(rid)
        ax_name = M.field_axis(ds.field_name() or "")
        if not ax_name:
            ctx.log(f"run {rid}: 不是 x / y / z 方向的磁場，略過")
            continue
        try:
            B, I, V = ds.grid(y=job.get("voltage"))
        except Exception as e:
            ctx.log(f"run {rid}: 讀不到 2D 資料（{e}），略過")
            continue
        Icp, _ = ic_rows(I, V, IC_METHODS[1], 5e-4, 0, False, int(job.get("ic_window", 5)))
        from ...analysis2d.field_dirs import always_super, normal_rows
        Icp = np.where(normal_rows(I, V), np.nan, Icp)                 # 正常態沒有超電流（斜率法的假峰不要畫）
        Bl = B[:, 0]
        Bc, B0, found = critical_field(Bl, I, V)
        h = _holder(ctx, job)
        sym = M.field_symbol(ax_name, h)
        T = r.get("T")
        rows.append(dict(rid=rid, ax=ax_name, sym=sym, role=M.field_role(ds.field_name(), h), B=Bl, Ic=Icp,
                         Bc=Bc, B0=B0, found=found, T=T, Tl=fmt_T(T) if T is not None else "沒有溫度"))
        on = np.isfinite(Icp)
        ctx.log(f"run {rid}: {ax_name} 方向 = {sym}" + (f"；Ic+ 最大 {np.nanmax(Icp) / 1e-6:.3g} uA @ {Bl[int(np.nanargmax(Icp))] / 1e-3:+.4g} mT" if on.any() else "；找不到 Ic+")
                + (f"；B_c ≈ {Bc / 1e-3:.3g} mT，B₀ = {B0 / 1e-3:+.4g} mT" if found else f"；這個範圍裡一直是超導，B_c > {Bc / 1e-3:.3g} mT" if Bc and always_super(I, V) else
                   "；零偏壓電阻沒有轉變，看不出 B_c"))
    if not rows:
        raise ValueError("沒有 x / y / z 方向磁場的 2D run（runs 寫要比較的那幾筆）")
    rows.sort(key=lambda d: (0 if d["role"] == "perp" else 1, d["ax"], d["rid"]))
    norm = bool(job.get("normalize", False))
    groups = {}                                                         # 溫度 → 那個溫度的幾筆（低溫在前）
    for d in sorted(rows, key=lambda d: (d["T"] is None, d["T"] or 0)):
        groups.setdefault(d["Tl"], []).append(d)
    ng = len(groups)
    ncol = min(ng, 3)
    nrow = -(-ng // ncol)
    fig, axs = plt.subplots(nrow, ncol, figsize=(9 if ng == 1 else 5.2 * ncol, 6.5 if ng == 1 else 4.4 * nrow),
                            constrained_layout=True, squeeze=False, sharey=True)
    colors = {"x": "C3", "y": "C2", "z": "C0"}
    for k, (Tl, ds_) in enumerate(groups.items()):
        ax = axs[k // ncol][k % ncol]
        for d in ds_:
            if norm and d["Bc"]:
                x = (d["B"] - d["B0"]) / d["Bc"]
            else:
                x = d["B"] / 1e-3
            o = np.argsort(x)
            ax.plot(x[o], d["Ic"][o] / 1e-6, "-" if d["role"] == "perp" else "--", marker="o", ms=3, lw=1.5,
                    color=colors.get(d["ax"], "C4"), label=f"{d['sym'].replace('∥', '||')} (run {d['rid']})")
        ax.set_xlabel(r"$(B - B_0)/B_c$" if norm else "B (mT)", fontsize=16 if ng == 1 else 12)
        if k % ncol == 0:
            ax.set_ylabel(r"$I_c^+$ ($\mu$A)", fontsize=16 if ng == 1 else 12)
        if ng > 1:
            ax.set_title(Tl, fontsize=12)
        ax.legend(fontsize=11 if ng == 1 else 8)
    for k in range(ng, nrow * ncol):
        axs[k // ncol][k % ncol].set_visible(False)
    fig.suptitle(f"Ic(B) by field direction  ({_holder(ctx, job)})", fontsize=14)
    tag = "_norm" if norm else ""
    ctx.save(fig, f"field_dirs_Ic_summary{tag}")
    # B_c 長條圖：橫軸溫度，每個方向一根（同一個溫度同一個方向好幾筆 → 取平均）
    syms = []
    for d in rows:
        if d["sym"] not in syms:
            syms.append(d["sym"])
    with_bc = [d for d in rows if d["Bc"] and d["found"]]              # v2.205.0：沒有看到轉變的不畫（以前拿掃描範圍的一半當 B_c）
    if with_bc:
        fig2, ax2 = plt.subplots(figsize=(max(5.0, 1.6 * ng * max(len(syms), 1) * 0.6 + 2.5), 4.8), constrained_layout=True)
        w = 0.8 / max(len(syms), 1)
        for j, sym in enumerate(syms):
            hs = []
            for Tl, ds_ in groups.items():
                v = [d["Bc"] for d in ds_ if d["sym"] == sym and d["Bc"] and d["found"]]
                hs.append(np.mean(v) / 1e-3 if v else np.nan)
            ax_ = next(d["ax"] for d in rows if d["sym"] == sym)
            role = next(d["role"] for d in rows if d["sym"] == sym)
            xs = np.arange(ng) + (j - (len(syms) - 1) / 2) * w
            bars = ax2.bar(xs, hs, w * 0.92, color=colors.get(ax_, "C4"), hatch="" if role == "perp" else "//",
                           edgecolor="k", lw=0.6, label=sym.replace("∥", "||"))
            for x_, h_ in zip(xs, hs):
                if np.isfinite(h_):
                    ax2.text(x_, h_, f"{h_:.3g}", ha="center", va="bottom", fontsize=8)
        ax2.set_xticks(np.arange(ng))
        ax2.set_xticklabels(list(groups), fontsize=11)
        ax2.set_ylabel(r"$B_c$ (mT)", fontsize=14)
        ax2.set_title(f"B_c by field direction  ({_holder(ctx, job)})", fontsize=13)
        ax2.legend(fontsize=10)
        ctx.save(fig2, "field_dirs_Bc_bar")
    ctx.save_csv("field_dirs_Bc", ["run_id", "T_K", "magnet", "direction", "B0_mT", "Bc_mT", "found"],
                 [[d["rid"], "" if d["T"] is None else f"{d['T']:.6g}", d["ax"], d["sym"], f"{d['B0'] / 1e-3:.6g}" if d["found"] else "",
                   f"{d['Bc'] / 1e-3:.6g}" if d["Bc"] and d["found"] else "", "yes" if d["found"] else "no"] for d in rows])
    ctx.log("每個方向：" + "、".join(f"{d['sym']} = run {d['rid']}" for d in rows))


_EDGE_METHODS = {"peak": 0, "峰": 0, "half": 1, "中間": 1, "threshold": 2, "門檻": 2}


@register("ic_edges", "干涉圖案：每一筆描出 I>0 / I<0 的 Ic 邊界（往兩邊追、不超導的不畫），存 CSV，"
                      "好幾筆（不同 Vg）疊成一張；what = \"osc\" 畫振盪（Ic − 包絡）、\"ratio\" 畫 Ic ÷ 包絡")
def ic_edges(ctx, job):
    """和介面的「描出 Ic 邊界」「多筆 Ic(B) 疊圖」同一套描邊（analysis2d/ic_edges.py）。
    設定：method（"peak" 亮線 / "half" 升到中間 / "threshold" 電壓門檻）、threshold_mV、min_step（0.15）、track（8）、
    despike（3）、smooth（0）、env_mT（包絡寬度，不寫 = 掃描範圍的 1/8）、env（"gauss" 高斯平滑 / "minima" 通過 lobe 谷底的連線）、
    exclude（["58+120", "58-3"]：排除的點，和介面「排除的點」同樣的寫法）、per_run（某幾筆另外設：
    "61: smooth=5, min_step=0.25" 或 {61 = {smooth = 5}}）、env 也可以 "fraunhofer"（|sinc| 擬合當包絡）、order（"list" / "gate" 照 V_BG 再 V_TG / "tg" / "ic"）、
    fft（true：振盪做 FFT，存 ic_edges_fft.csv 和 ΔB 對閘極的圖）、fft_lo_mT / fft_hi_mT（FFT 只用這段磁場）、
    segments（"lobe"：中央 lobe、左邊、右邊 / "thirds"：等分 3 段 → ic_edges_fft_segments.csv、總表的「各段 ΔB」）、
    html（true，預設：多存 ic_edges_summary.html，一頁裡有疊圖、ΔB、每一筆的表和描邊圖）、side（"pos" / "neg" / "both"）、
    what（"ic" / "osc" / "ratio"）、offset_nA（每筆間距，0 = 自動）、label（"{vg}" / "{gate}" / "#{run}"）、maps（true：每筆存描邊圖）。"""
    from ...core import measurement as M
    from ...analysis2d import ic_edges as E
    from ...analysis2d.ic_overlay import gate_text, vg_text
    if job.get("runs") in (None, "", []) and "select" not in job:      # 不寫：全部有磁場的 2D、施加電流的 run
        ids = [i.run_id for i in ctx.db.runs() if i.is_2d and i.mode == "current_bias"
               and any(M.is_field(n, i.units.get(n, "")) for n in i.setpoints)]
        job = dict(job, runs=ids)
    runs = ctx.resolve_runs(job)
    mk = str(job.get("method", "peak")).strip().lower()
    method = E.METHODS[_EDGE_METHODS.get(mk, 0)]
    side = str(job.get("side", "both")).lower()
    what = str(job.get("what", "ic")).lower()
    fmt = str(job.get("label", "{vg}"))
    pr = job.get("per_run") or ""
    if isinstance(pr, dict):                                            # TOML：per_run = {61 = {smooth = 5}}
        pr = "; ".join(f"{k}: " + ", ".join(f"{a}={b}" for a, b in (v or {}).items()) for k, v in pr.items())
    own = E.parse_per_run(pr)
    out = []
    for r in runs:
        rid = r["run_id"]
        ds = ctx.db.load(rid)
        try:
            B, I, V = ds.grid(y=job.get("voltage"))
        except Exception as e:
            ctx.log(f"run {rid}: 讀不到 2D 資料（{e}），略過")
            continue
        q = dict(edge_method=method, edge_thr=float(job.get("threshold_mV", 0.05)), edge_min_step=float(job.get("min_step", 0.15)),
                 edge_track=int(job.get("track", 8)), edge_despike=int(job.get("despike", 3)), edge_smooth=int(job.get("smooth", 0)))
        q.update(own.get(rid, {}))                                       # 每一筆另外設
        tr = E.trace_edges(I, V, q["edge_method"], float(q["edge_thr"]) * 1e-3, float(q["edge_min_step"]),
                           int(q["edge_track"]), int(q["edge_despike"]), int(q["edge_smooth"]),
                           order=1 if is_lockin(job.get("voltage") or next(iter(getattr(ds, "dependents", None) or []), "")) else 0)
        E.apply_exclude(tr, rid, ", ".join(map(str, job.get("exclude") or [])) if isinstance(job.get("exclude"), list)
                        else str(job.get("exclude") or ""),
                        ", ".join(map(str, job.get("fix") or [])) if isinstance(job.get("fix"), list) else str(job.get("fix") or ""))
        Bm = B[:, 0] / 1e-3
        w = float(job["env_mT"]) if job.get("env_mT") else (float(np.nanmax(Bm) - np.nanmin(Bm)) / 8.0)
        envk = str(job.get("env", "gauss")).lower()
        pe = {"env_method": E.ENV_METHODS[1] if envk.startswith("min") else E.ENV_METHODS[2] if envk.startswith("fraun")
              else E.ENV_METHODS[0]}
        ep = E.make_env(Bm, np.abs(tr["p"]), pe, w)[0]
        en = -E.make_env(Bm, np.abs(tr["n"]), pe, w)[0]
        name = r["info"].exp_name or ""
        try:
            lab = fmt.format(vg=vg_text(name), gate=gate_text(name), run=rid, label=r["label"]) or f"run {rid}"
        except (KeyError, IndexError, ValueError):
            lab = f"run {rid}"
        def note(fl, wk):
            return E.FLAG_TEXT.get(int(fl), "") or ("weak" if wk else "")
        ctx.save_csv(f"ic_edges_run{rid}", ["B_mT", "Ic+_nA", "env+_nA", "osc+_nA", "flag+", "Ic-_nA", "env-_nA", "osc-_nA",
                                            "flag-"],
                     [[f"{b:.6g}"] + [("" if not np.isfinite(v) else f"{v / 1e-9:.6g}") for v in (a, e, a - e)]
                      + [note(fa, wa)] + [("" if not np.isfinite(v) else f"{v / 1e-9:.6g}") for v in (c, f, c - f)]
                      + [note(fc, wc)]
                      for b, a, e, fa, wa, c, f, fc, wc in zip(Bm, tr["p"], ep, tr["fp"], tr["wp"], tr["n"], en, tr["fn"],
                                                               tr["wn"])])
        want_html = job.get("html", True)
        png = ""
        if job.get("maps") or want_html:
            fig, ax = plt.subplots(figsize=(7, 5.5), constrained_layout=True)
            Rm = np.gradient(V, axis=1) / np.gradient(I, axis=1)
            ax.pcolormesh(Bm, I[0] / 1e-9, Rm.T, cmap=job.get("cmap", "hot"), shading="auto", rasterized=True)
            for y, e, col in ((tr["p"], ep, E.COL_P), (tr["n"], en, E.COL_N)):
                ax.plot(Bm, y / 1e-9, "-", color=col, lw=1.4)
                ax.plot(Bm, e / 1e-9, "--", color=col, lw=1.4)
            ax.set_xlabel("B (mT)", fontsize=14)
            ax.set_ylabel("I (nA)", fontsize=14)
            ax.set_title(f"run {rid}  {lab}", fontsize=12)
            png = _png64(fig) if want_html else ""
            if job.get("maps"):
                ctx.save(fig, f"ic_edges_run{rid}", subdir="individual")
            else:
                plt.close(fig)
        ctx.log(f"run {rid}（{lab}）：I>0 {E.flags_text(tr['fp'])}；I<0 {E.flags_text(tr['fn'])}；{E.grid_text(tr)}")
        bg, tg = E.gate_values(name)
        out.append(dict(rid=rid, lab=lab, B=Bm, p=tr["p"], n=tr["n"], ep=ep, en=en, bg=bg, tg=tg, png=png,
                        n_exc=int((tr["fp"] == 4).sum() + (tr["fn"] == 4).sum()),
                        n_weak=int(tr["wp"].sum() + tr["wn"].sum()), own=own.get(rid, {}), name=name))
    if not out:
        raise ValueError("沒有磁場的 2D 量測（runs 寫要比較的那幾筆）")
    od = str(job.get("order", "list")).lower()
    if od in ("gate", "bg", "tg", "ic"):
        big = 1e30
        out.sort(key=lambda d: ((d["bg"] if d["bg"] is not None else big, d["tg"] if d["tg"] is not None else big)
                                if od in ("gate", "bg") else
                                (d["tg"] if d["tg"] is not None else big, d["bg"] if d["bg"] is not None else big)
                                if od == "tg" else (float(np.nanmax(np.abs(d["p"]))) if np.isfinite(d["p"]).any() else big, 0)))
    segm = {"lobe": E.SEGMENTS[1], "thirds": E.SEGMENTS[2]}.get(str(job.get("segments", "")).lower())
    seg_rows = []
    for d in out:                                                       # 振盪的週期（總表、FFT 都用）
        d["q"] = E.osc_period(d["B"], np.abs(d["p"]) - np.abs(d["ep"]),
                              float(job["fft_lo_mT"]) if job.get("fft_lo_mT") not in (None, "") else None,
                              float(job["fft_hi_mT"]) if job.get("fft_hi_mT") not in (None, "") else None,
                              E.ic_for_period(d["p"], pe))
        d["segs"] = (E.segment_periods(d["B"], np.abs(d["p"]) - np.abs(d["ep"]), np.abs(d["p"]), segm, E.ic_for_period(d["p"], pe)) if segm else [])
        for nm, a_, b_, qs in d["segs"]:
            seg_rows.append([d["rid"], d["lab"], nm, f"{a_:.6g}", f"{b_:.6g}", f"{qs['dB']:.6g}" if qs else "",
                             f"{qs['d_dB']:.3g}" if qs else ""])
        d["spec_png"] = ""
        if job.get("html", True) and d["q"]:                            # HTML 總表：每一筆的頻譜小圖
            fs_, axs_ = plt.subplots(figsize=(3.4, 2.2), constrained_layout=True)
            q_ = d["q"]
            axs_.plot(q_["spec_f"], q_["spec_a"] / (np.nanmax(q_["spec_a"][q_["spec_f"] >= 0.5 * q_["f"]]) or 1.0), lw=1)
            axs_.axvline(q_["f"], color="C3", ls=":", lw=1)
            axs_.set_xlim(0, 3 * q_["f"])
            axs_.set_ylim(0, 1.15)
            axs_.set_xlabel("1/ΔB (1/mT)", fontsize=8)
            axs_.tick_params(labelsize=7)
            d["spec_png"] = _png64(fs_, dpi=80)
            plt.close(fs_)
    if seg_rows:
        ctx.save_csv("ic_edges_fft_segments", ["run_id", "label", "segment", "lo_mT", "hi_mT", "dB_mT", "d_dB_mT"], seg_rows)
    fft_png = ""
    if job.get("fft"):                                                  # 振盪的週期 → ΔB 對閘極
        rows_f = []
        for d in out:
            q = d["q"]
            if q:
                rows_f.append([d["rid"], d["lab"], "" if d["bg"] is None else d["bg"], "" if d["tg"] is None else d["tg"],
                               f"{q['dB']:.6g}", f"{q['d_dB']:.3g}", f"{E.PHI0 / (q['dB'] * 1e-3) * 1e12:.6g}"])
        ctx.save_csv("ic_edges_fft", ["run_id", "label", "V_BG", "V_TG", "dB_mT", "d_dB_mT", "A_eff_um2"], rows_f)
        okq = [d for d in out if d.get("q")]
        if okq:
            figq, axq = plt.subplots(figsize=(6, 4.5), constrained_layout=True)
            if all(d["bg"] is not None and d["tg"] is not None for d in okq):
                for k, bg in enumerate(sorted({d["bg"] for d in okq})):
                    g = sorted([d for d in okq if d["bg"] == bg], key=lambda d: d["tg"])
                    axq.errorbar([d["tg"] for d in g], [d["q"]["dB"] for d in g], yerr=[d["q"]["d_dB"] for d in g],
                                 fmt="o-", capsize=3, label=f"V_BG = {bg:g} V")
                axq.set_xlabel("V_TG (V)", fontsize=14)
                axq.legend(fontsize=10)
            else:
                axq.errorbar(range(len(okq)), [d["q"]["dB"] for d in okq], yerr=[d["q"]["d_dB"] for d in okq], fmt="o",
                             capsize=3)
                axq.set_xticks(range(len(okq)))
                axq.set_xticklabels([d["lab"] for d in okq], rotation=45, ha="right")
            axq.set_ylabel("ΔB (mT)", fontsize=14)
            fft_png = _png64(figq) if job.get("html", True) else ""
            ctx.save(figq, "ic_edges_fft_dB")
    curves = []
    for d in out:
        ys = []
        if side != "neg":
            ys.append(("p", d["p"], d["ep"]))
        if side != "pos":
            ys.append(("n", np.abs(d["n"]), np.abs(d["en"])))
        for key, y, e in ys:
            yy = y - e if what == "osc" else (y / e if what == "ratio" else y)
            curves.append((d, key, yy if what == "ratio" else yy / 1e-9))
    span = max((np.nanmax(c[2]) - np.nanmin(c[2]) for c in curves if np.isfinite(c[2]).any()), default=1.0)
    step = float(job.get("offset_nA", 0) or 0) or 1.1 * span
    fig, ax = plt.subplots(figsize=(6.5, 2.0 + 1.1 * len(out)), constrained_layout=True)
    for k, d in enumerate(out):
        col = f"C{k % 10}"
        for dd, key, yy in curves:
            if dd is not d:
                continue
            ax.plot(d["B"], yy + k * step, "o-" if key == "p" else "o:", ms=2.5, lw=1.0, color=col,
                    mfc=col if key == "p" else "none")
        y0 = next((yy for dd, _k, yy in curves if dd is d), None)
        if y0 is not None and np.isfinite(y0).any():
            j = np.where(np.isfinite(y0))[0][-1 if k % 2 == 0 else 0]
            ax.annotate(d["lab"], (d["B"][j], y0[j] + k * step), xytext=(4 if k % 2 == 0 else -4, 4),
                        textcoords="offset points", ha="left" if k % 2 == 0 else "right", fontsize=11, color=col,
                        fontweight="bold")
    ax.margins(x=0.15)
    ax.set_xlabel("B (mT)", fontsize=14)
    ax.set_ylabel({"osc": "Ic − envelope + shift (nA)", "ratio": "Ic / envelope + shift"}.get(what, "Ic + shift (nA)"),
                  fontsize=14)
    ov_png = _png64(fig) if job.get("html", True) else ""
    ctx.save(fig, "ic_edges_overlay" + {"osc": "_osc", "ratio": "_ratio"}.get(what, ""))
    if job.get("html", True):                                           # 一頁的總表（給老師、同學看）
        path = os.path.join(ctx.out, "ic_edges_summary.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(_edges_html(ctx, job, out, ov_png, fft_png, method))
        ctx.files.append(path)
        ctx.log(f"總表：{os.path.basename(path)}（用瀏覽器打開；圖都在檔案裡，可以直接寄）")


def _png64(fig, dpi=90):
    """圖 → base64 的 PNG（HTML 總表直接放在檔案裡，不用另外帶圖檔）。"""
    import base64
    import io
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _edges_html(ctx, job, out, ov_png, fft_png, method):
    """ic_edges 的 HTML 總表：設定、疊圖、ΔB 對閘極、每一筆的表（ΔB、A_eff、Ic 最大值、排除幾個點、另外設），每一筆的描邊圖。"""
    import html as H
    import time as _t
    from ...analysis2d import ic_edges as E
    esc = H.escape

    def img(b64, w="100%"):
        return f'<img src="data:image/png;base64,{b64}" style="max-width:{w}">' if b64 else ""
    rows = []
    dbs = np.array([d["q"]["dB"] for d in out if d.get("q")], float)
    mean = float(np.mean(dbs)) if dbs.size else np.nan
    devs = {d["rid"]: (d["q"]["dB"] - mean) / mean * 100 for d in out if d.get("q") and mean}
    worst = sorted(devs, key=lambda r: -abs(devs[r]))[:max(1, len(devs) // 4)] if len(devs) >= 3 else []
    for d in out:
        q = d.get("q")
        ipm = np.nanmax(np.abs(d["p"])) if np.isfinite(d["p"]).any() else np.nan
        inm = np.nanmax(np.abs(d["n"])) if np.isfinite(d["n"]).any() else np.nan
        own = E.format_per_run({d["rid"]: d["own"]}).split(": ", 1)[-1] if d["own"] else ""
        cells = [d["rid"], d["lab"], "" if d["bg"] is None else f"{d['bg']:g}", "" if d["tg"] is None else f"{d['tg']:g}",
                 f"{q['dB'] * 1e3:.4g} ± {q['d_dB'] * 1e3:.2g}" if q else "—",
                 f"{E.PHI0 / (q['dB'] * 1e-3) * 1e12:.4g}" if q else "—",
                 f"{ipm / 1e-9:.4g}" if np.isfinite(ipm) else "—", f"{inm / 1e-9:.4g}" if np.isfinite(inm) else "—",
                 f"{devs[d['rid']]:+.1f} %" if d["rid"] in devs else "—",
                 "；".join(f"{nm} {qs['dB'] * 1e3:.4g}" if qs else f"{nm} —" for nm, _a, _b, qs in d.get("segs") or []),
                 d["n_exc"], d["n_weak"], own]
        cls = (' class="hot"' if abs(devs[d["rid"]]) >= 10 else ' class="warm"') if d["rid"] in worst else ""
        rows.append(f"<tr{cls}>" + "".join(f"<td>{esc(str(c))}</td>" for c in cells) + "</tr>")
    head = ["run", "設定", "V_BG (V)", "V_TG (V)", "ΔB (μT)", "A_eff (μm²)", "Ic+ 最大 (nA)", "|Ic−| 最大 (nA)",
            "ΔB 偏離平均", "各段 ΔB (μT)", "排除的點", "邊界不明顯的點", "另外設"]
    cards = "".join(f'<div class="card"><h3>run {d["rid"]}　{esc(d["lab"])}</h3><p class="muted">{esc(d["name"])}</p>'
                    f'{img(d.get("png"))}{img(d.get("spec_png"), "260px")}<p>排除 {d["n_exc"]} 個點、邊界不明顯 {d["n_weak"]} 個'
                    + (f"、另外設：{esc(E.format_per_run({d['rid']: d['own']}).split(': ', 1)[-1])}" if d["own"] else "")
                    + "</p></div>" for d in out)
    sets = (f"描邊：{esc(method)}；超導才描 {job.get('min_step', 0.15)}；往兩邊追 {job.get('track', 8)}；"
            f"去尖刺 {job.get('despike', 3)}；平滑 {job.get('smooth', 0)}；包絡 {esc(str(job.get('env', 'gauss')))}")
    db = os.path.basename(getattr(ctx.db, "path", "") or "")
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8"><title>干涉圖案總表 {esc(db)}</title>
<style>
body{{font-family:"Microsoft JhengHei","Noto Sans TC",sans-serif;margin:24px;color:#1f2937;background:#f8fafc}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:28px 0 8px}} h3{{font-size:14px;margin:0 0 4px}}
.muted{{color:#6b7280;font-size:12px;margin:2px 0 8px}}
table{{border-collapse:collapse;background:#fff;font-size:13px}} td,th{{border:1px solid #e5e7eb;padding:4px 8px;text-align:right}}
th{{background:#f1f5f9}} td:nth-child(2){{text-align:left}}
tr.hot td{{background:#fee2e2}} tr.warm td{{background:#ffedd5}}
.grid{{display:flex;flex-wrap:wrap;gap:16px}} .card{{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:12px;width:460px}}
.figs{{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start}} .figs img{{background:#fff;border:1px solid #e5e7eb}}
</style></head><body>
<h1>干涉圖案總表</h1>
<p class="muted">資料庫 {esc(db)}　·　{len(out)} 筆　·　{_t.strftime('%Y-%m-%d %H:%M')}　·　LowTempAnalysis 批次 ic_edges</p>
<p class="muted">{sets}</p>
<h2>疊圖、週期</h2><div class="figs">{img(ov_png, "560px")}{img(fft_png, "460px")}</div>
<h2>每一筆</h2>
<table><tr>{"".join(f"<th>{esc(h)}</th>" for h in head)}</tr>{"".join(rows)}</table>
<p class="muted">ΔB：振盪（|Ic| − 包絡）的 FFT 週期，A_eff = Φ₀/ΔB；排除的點、另外設照設定檔的 exclude、per_run。
平均 ΔB = {f"{mean * 1e3:.4g} μT" if np.isfinite(mean) else "—"}；偏離平均最多的幾筆標色（紅：偏 10 % 以上、橘：其他），可以先檢查。</p>
<h2>每一筆的描邊</h2><div class="grid">{cards}</div>
</body></html>
"""
