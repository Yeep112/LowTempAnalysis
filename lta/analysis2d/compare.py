"""跨 run 比較切線：從好幾筆 2D 資料，在同一個位置各切一條曲線疊在一起比較。

例如 notebook 的「5 T、7 T、8 T 三個 run 在同一個閘極電壓的切線」，或兩個冷卻循環的同一個磁場。
  · 固定慢軸（例如 V_g = 10 V）→ 畫 Z 對快軸（I–V、I–V_ds）
  · 固定快軸（例如 V_ds = 1 V）→ 畫 Z 對慢軸（例如從 V_ds × V_g map 取出轉移曲線）
每筆可以在逐筆設定表填自己的位置。
"""
import numpy as np
from ..core.lazy import savgol_filter

from ..core import stacking
from ..core.measurement import derivative_unit, deriv_symbol, plain, si_scale
from ..core.registry import P, Result, analysis, item_value
from ._common import to_float, gate_x_params, gate_axis_fn, pre_order

DIRS = ["固定慢軸位置 → 畫 Z 對快軸", "固定快軸位置 → 畫 Z 對慢軸"]
SHOWS = ["量測值", "一次微分（對畫的那個軸）", "log₁₀|量測值|", "二次微分（對畫的那個軸）"]
_OLD_SHOWS = {"微分（對畫的那個軸）": SHOWS[1]}


def _cut(m, slow_fixed, pos_si):
    """回傳 (x SI, z SI, 實際位置 SI, x 軸 Axis, 固定的 Axis)。"""
    S, F, Z = m.slow.values, m.fast.values, m.z.values
    if slow_fixed:
        s = np.nanmean(S, axis=1) if S.ndim == 2 else S
        d = np.abs(s - pos_si)
        d[~np.isfinite(d)] = np.inf
        k = int(np.argmin(d))
        return F[k], Z[k], float(s[k]), m.fast, m.slow
    f = np.nanmean(F, axis=0) if F.ndim == 2 else F
    d = np.abs(f - pos_si)
    d[~np.isfinite(d)] = np.inf
    k = int(np.argmin(d))
    return S[:, k], Z[:, k], float(f[k]), m.slow, m.fast


def _deriv(x, z, smooth, order=1):
    if order == 2:
        x1, d1 = _deriv(x, z, smooth)
        return _deriv(x1, d1, 0)
    o = np.argsort(x)
    x, z = x[o], z[o]
    ok = np.isfinite(x) & np.isfinite(z)
    x, z = x[ok], z[ok]
    w = int(smooth or 0)
    if w >= 3 and len(z) > w:
        w += (w % 2 == 0)
        z = savgol_filter(z, w, 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        d = np.diff(z) / np.diff(x)
    return (x[:-1] + x[1:]) / 2, d


def _item_defaults(items, p):
    return {it.run_id: {"item_pos": str(p.get("pos", ""))} for it in items}


@analysis("2D", "跨 run 比較切線（同一位置）", group="切線", icon="⇶", order=45, item_defaults=_item_defaults,
          params=[
    P("direction", "切的方向", DIRS[0], DIRS,
      tip="固定慢軸：每筆在同一個慢軸位置（例如 V_g = 10 V、B = 7 T）切出 Z 對快軸；固定快軸：例如固定 V_ds 取出轉移曲線"),
    P("pos", "位置（固定那一軸的顯示單位，例如 10 = 10 V 或 10 mT）", "0",
      tip="單位跟第一筆資料那一軸的顯示單位一樣；每筆要不同位置時在逐筆設定表改"),
    P("show", "顯示", SHOWS[0], SHOWS, renamed=_OLD_SHOWS),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", active=lambda p: "微分" in str(p.get("show")),
      needs="顯示選微分"),
    P("ylog", "Y 軸 log", False),
    P("offset", "每條之間的平移（Y 軸單位）", 0.0),
    P("stack_auto", "平移是 0 時自動等距（剛好不重疊）", True),
    P("curve_offsets", "逐條平移（逗號分開；空白 = 等距；可以用通用設定的「✎ 逐條」編輯）", ""),
    P("item_pos", "位置（這一筆）", "", per_item=True, fill=True, tip="這一筆用不同位置時填；空白 = 用上面的「位置」"),
    *gate_x_params(),
], help="選好幾筆 2D 資料，在同一個位置各切一條疊在一起比較（例如不同磁場下同一個閘極電壓的 I–V）。")
def compare_cuts(fig, items, p):
    show = _OLD_SHOWS.get(p["show"], p["show"])
    order = 2 if show == SHOWS[3] else 1
    slow_fixed = p["direction"] == DIRS[0]
    m0 = items[0].map2d()
    fixed0 = m0.slow if slow_fixed else m0.fast
    pf, uf = si_scale(fixed0.values, fixed0.unit)
    cuts, notes = [], []
    for it in items:
        m = it.map2d()
        raw = item_value(p, "item_pos", it, None)
        pos = to_float(raw) if to_float(raw) is not None else to_float(p["pos"])
        if pos is None:
            raise ValueError("「位置」需要一個數字（例如 10）")
        x, z, actual, xa, fa = _cut(m, slow_fixed, pos * pf)
        if fa.unit != fixed0.unit:
            notes.append(f"run {it.run_id} 固定的那一軸單位是 {fa.unit}，和第一筆（{fixed0.unit}）不同，位置照數字直接用")
        cuts.append((it, x, z, actual, xa, fa, pos))
    xs_unit = {c[4].unit for c in cuts}
    if len(xs_unit) > 1:
        raise ValueError(f"選取的資料畫出來的 X 軸單位不同（{'、'.join(sorted(xs_unit))}），請分開比較")
    xa0 = cuts[0][4]
    ys, xs = [], []
    zunit = m0.z.unit
    have = pre_order(m0) if slow_fixed else 0                # lock-in 量到的已經是 dV/dI：要一次就直接用，要二次只再微分一次
    more = max(order - have, 0) if show in (SHOWS[1], SHOWS[3]) else 0
    for it, x, z, actual, xa, fa, pos in cuts:
        if show in (SHOWS[1], SHOWS[3]):
            xx, yy = _deriv(x, z, p["smooth"], more) if more else (np.sort(x), z[np.argsort(x)])
            if p.get("_log"):                            # v2.160.0：微分完才取 log
                yy = np.log10(np.where(np.abs(yy) > 0, np.abs(yy), np.nan))
        else:
            o = np.argsort(x)
            xx, yy = x[o], z[o]
            if show == SHOWS[2]:
                with np.errstate(divide="ignore", invalid="ignore"):
                    yy = np.log10(np.where(np.abs(yy) > 0, np.abs(yy), np.nan))
        xs.append(xx)
        ys.append(yy)
    px, ux = si_scale(np.concatenate(xs), xa0.unit)
    if show == SHOWS[2]:
        py, ylab = 1.0, f"log₁₀|{m0.z.sym}| [{zunit}]"
    else:
        yu = zunit
        for _ in range(more):
            yu = derivative_unit(yu, xa0.unit)
        py, uy = si_scale(np.concatenate([y[np.isfinite(y)] for y in ys]) if any(np.isfinite(y).any() for y in ys)
                          else [1.0], yu, per=px)
        ysym = deriv_symbol(m0.z.sym, xa0.sym, more) if more else m0.z.sym
        ylab = f"{ysym} ({uy})"
        if p.get("_log") and show in (SHOWS[1], SHOWS[3]):
            py, ylab = 1.0, f"log₁₀|{ysym}| [{yu}]"
    ys_disp = [y / py for y in ys]
    offs, step = stacking.stack(ys_disp, 0.0, p["offset"], p.get("curve_offsets", ""),
                                p.get("stack_auto", False) and len(items) > 1 and not p.get("ylog"))
    ax = fig.add_subplot(111)
    labels, colors, rows, lines = [], [], [], []
    from ..core.measurement import is_gate, is_field
    xlab_conv, gnotes = None, []
    for (it, x, z, actual, xa, fa, pos), xx, yy, off in zip(cuts, xs, ys_disp, offs):
        lab = f"{it.label} @ {actual / pf:.4g} {uf}".strip()
        xd = xx / px
        if is_gate(xa.name, xa.unit) and not is_field(xa.name, xa.unit):     # X 軸是閘極：可以換成 n / μ / D
            m_it = it.map2d()
            n_g = sum(1 for a_ in (m_it.slow, m_it.fast) if is_gate(a_.name, a_.unit) and not is_field(a_.name, a_.unit))
            got = gate_axis_fn(m_it, xa, p.get("gate_x"), bool(p.get("gate_other")),
                               getattr(it.info, "exp_name", ""), n_g)
            if got is not None:
                fn, xlab_conv, nts = got
                xd = fn(xx)
                gnotes += [t for t in nts if t not in gnotes]
        ax.plot(xd, yy + off, color=it.color, lw=1.3, label=lab)
        labels.append(lab)
        colors.append(it.color)
        lines.append(f"run {it.run_id:>4}  {it.label:<14} 目標 {pos:g} → 實際 {actual / pf:.5g} {uf}"
                     f"（{plain(fa.sym)}），{len(xx)} 點" + (f"，平移 {off:+g}" if off else ""))
        rows += [[it.run_id, actual, a, b] for a, b in zip(xx, yy * py)]
    ax.set_xlabel(xlab_conv or (f"{xa0.sym} ({ux})" if ux else xa0.sym))
    name, _, u = ylab.partition(" (")
    ax.set_ylabel(f"{name} + shift ({u}" if any(offs) and u else (f"{ylab} + shift" if any(offs) else ylab))
    if p.get("ylog"):
        ax.set_yscale("log")
    ax.set_title(f"同一位置的切線：固定 {plain(fixed0.sym)}", fontsize=9)
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    hint = (f"自動等距：每條 {step:g}；通用設定的「疊圖平移」或「✎ 逐條」可以調"
            if p.get("stack_auto") and not p["offset"] and step and len(items) > 1 else "")
    if len(items) == 1:
        hint = "多選幾筆 2D 資料（Ctrl / Shift + 點清單）就能疊在一起比較"
    return Result(text="\n".join(notes + lines + gnotes), hint=hint,
                  curves=dict(key="curve_offsets", labels=labels, colors=colors, offsets=offs,
                              step=step if not p["offset"] else p["offset"], base=0.0, raws=ys_disp),
                  export={"compare_cuts": (["run_id", f"fixed ({fixed0.unit})", f"x ({xa0.unit})",
                                            plain(ylab).split(" (")[0]], rows)})
