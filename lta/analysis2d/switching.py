"""切換電流 vs 磁場：每個磁場從 I=0 往外走，|V − V(0)| 超過門檻前的電流；
或不用門檻：dV/dI 跳最多的地方（斜率變化最大，μV / nA 等級的小訊號比較穩）。
（閘極電壓的版本在 gate.py：「Ic vs Vg（切換電流）」，兩者 family="switching"。）"""
import numpy as np

from ..core import evenout as EO
from ..core import hues as HU
from ..core import gapless as GL
from ..core import limits as LM
from ..core import oneway as OW
from ..core.common import word_ink
from ..core.registry import P, Result, analysis, sections, sharp
from . import _izero as I0
from ._common import (IC_SECTION, see_both, auto_slope, current_step, X0_PARAM_LABEL, cmap_param, RANGES, IC_METHODS, IC_METHOD_TIP, IC_WIN_TIP, load_view, add_map, color_limits,
                      diode_axis, fraunhofer_fit, fraunhofer_report, fraunhofer_width, to_float, ic_of, ic_rows, is_slope_method,
                      current_unit, fmt_current, is_slope, threshold_unusable, threshold_check, hollow_points, slope_change_current,
                      subtract_background, background_fit, bg_sub_param, bg_on, bg_compare_param, bg_R_param,
                      background_rows, background_jumps, compare_lines, shift_actions, before_label, B0_SECTION, cross_param, b0_status,
                      SLOPE_SECTION, FRAUN_SECTION, IC_EDGE_M, IC_TRACE_M, ic_find_params, uses_threshold, resolve_threshold, auto_threshold_text, IC_THERMAL, ROUND_MIN, is_rounded, thermal_rows, thermal_text, bg_known, ic_doubt, too_high_reason)
from ..core.measurement import at as at_label, is_field

FIT_ON = ["Ic+", "|Ic−|", "(Ic+ + |Ic−|) / 2"]


def _edge_params():
    from .ic_edges import edge_params
    return edge_params(active=lambda p: p.get("ic_method") == IC_EDGE_M, needs="切換電流選「描邊」")


def _trace_params():
    from .ic_trace import trace_params
    return trace_params(lambda p: p.get("ic_method") == IC_TRACE_M, needs="切換電流選「描出隨磁場變的那條」")


def stays(I, y, share=0.6):
    """六成以上的磁場找到的都是同一個電流（差不到三個電流點）：那條線不隨磁場變。"""
    y = np.asarray(y, float)
    ok = np.isfinite(y)
    if ok.sum() < 12 or ok.mean() < share:
        return False
    row = np.asarray(I, float)[0]
    step = float(np.median(np.abs(np.diff(row[np.isfinite(row)])))) if np.isfinite(row).sum() > 2 else 0.0
    return bool(np.mean(np.abs(y[ok] - np.median(y[ok])) <= 3 * step) >= share)


def moves(I, y, share=0.3, steps=6):
    """三成以上的磁場描得到、而且上下差超過六個電流點：真的有一條跟著磁場走的線。"""
    y = np.asarray(y, float)
    ok = np.isfinite(y)
    row = np.asarray(I, float)[0]
    row = row[np.isfinite(row)]
    return bool(len(y) and len(row) > 2 and ok.mean() >= share and np.ptp(y[ok]) > steps * float(np.median(np.abs(np.diff(row)))))


def _warm(items, p, progress):
    """描線先在背景算好（一張約 0.2 秒；選好幾張時畫面不會停住）。"""
    if p.get("ic_method") == IC_TRACE_M:
        from .ic_trace import _warm as warm
        warm(items, dict(p, tr_iv=False), progress)
        I0.of_items(items, p)


@analysis("2D", "切換電流 Ic vs B（磁場）", store="切換電流 Ic vs 慢軸", group="找 Ic（圖 → 一條線）", icon="↯", order=100, multi=True, compute=_warm,
          needs_sc="Ic", modes=("current_bias",), conditions=("field",), family="switching", params=sections({
              "fraun": FRAUN_SECTION, "fit_on": FRAUN_SECTION,
              "W_um": FRAUN_SECTION, "L_um": FRAUN_SECTION, "lo": FRAUN_SECTION, "hi": FRAUN_SECTION}, [
    *ic_find_params(IC_TRACE_M, tip_bg="右下的門檻檢查會畫扣掉背景後的曲線；找 B₀ 也用同一個判斷。"),      # v2.174.0：預設描線（使用者 2026-12-27）
    *_edge_params(),
    *_trace_params(),
    I0.param(IC_SECTION),
    P("shift", "以切換電流最大處為慢軸原點（B₀）", False, raw=False, tag="B − B₀", section=B0_SECTION, tip="磁場只掃一邊（例如 0 → 1 mT，沒有跨過 0）時找不出對稱中心，會自動不平移，0 在最左邊"),
    P("x0", X0_PARAM_LABEL, "", raw="", tag="X − {v}", section=B0_SECTION),
    cross_param(conditions=None),
    P("negative", "也算負向 Ic−", True),
    P("check", "右下加畫「門檻檢查」（點色圖選位置，拖曳門檻線重算）", True, hideable=True,
      active=lambda p: p.get("ic_method") not in (IC_EDGE_M, IC_TRACE_M), needs="「切換電流怎麼判斷」選門檻或斜率",
      tip="選一張時才畫。某一個慢軸位置的 V–I：虛線 = V(0) ± 門檻，點 = 判斷出來的切換電流；拖曳虛線直接改門檻。"
          "斜率法時改畫 dV/dI（右軸）和找到的切換點"),
    P("fraun", "Fraunhofer sinc 擬合（ΔB、有效面積、磁通聚集因子）", True, hideable=True,
      tip="Ic(B) = Ic₀·|sin(π(B − B₀)/ΔB) / (π(B − B₀)/ΔB)|；B₀、Ic₀、ΔB 都是自由參數。"
          "Shift + 拖曳右上的 Ic 圖可以只擬合一段（例如中央幾個 lobe）"),
    P("diode", "右軸畫 ΔIc = Ic+ − |Ic−|（二極體效應）", True, hideable=True, active=lambda p: p.get("negative"),
      needs="勾「也算負向 Ic−」", tip="非互易的超導（超導二極體）：正、負方向的切換電流不一樣大"),
    bg_compare_param(),
    bg_R_param(),
    P("fit_on", "擬合用", FIT_ON[0], FIT_ON, active=lambda p: p.get("fraun"), hide_with="fraun",
      needs="勾「Fraunhofer sinc 擬合」",
      tip="用 Ic+、|Ic−| 或兩者平均擬合（有二極體效應時兩邊的 Ic 不一樣大，可以分開看）"),
    P("W_um", "接面寬度 W (μm)（0 = 不比較幾何面積）", 0.0, active=lambda p: p.get("fraun"),
      hide_with="fraun",
      needs="勾「Fraunhofer sinc 擬合」", tip="垂直於電流、沿著接面的寬度；填了會算窄接面的預期週期 1.84Φ₀/W²"),
    P("L_um", "接面長度 L (μm)（電極間距，0 = 不比較）", 0.0, active=lambda p: p.get("fraun"),
      hide_with="fraun",
      needs="勾「Fraunhofer sinc 擬合」", tip="和 W 一起算幾何面積 W·L，磁通聚集因子 F = A_eff / (W·L)"),
    P("lo", "擬合範圍下限（慢軸單位，空白 = 全部）", "", active=lambda p: p.get("fraun"),
      hide_with="fraun",
      needs="勾「Fraunhofer sinc 擬合」"),
    P("hi", "擬合範圍上限（慢軸單位，空白 = 全部）", "", active=lambda p: p.get("fraun"),
      hide_with="fraun",
      needs="勾「Fraunhofer sinc 擬合」"),
    cmap_param("magma"),
    P("map_d", "左邊色圖畫微分 dV/dI", False, tip="邊界是一條亮線，比較看得出 Ic 的點有沒有貼著它；找 Ic 還是用原本的 V"),
    P("swap", "⇄ 交換左邊色圖的 X / Y 軸（電流放 X、磁場放 Y）", False,
      tip="只換左邊的色圖（切換點跟著換）；右邊的 Ic 圖、門檻檢查不變。依資料庫記住"),
]), help="選一張：左邊色圖與切換點，右邊 Ic 對磁場（Fraunhofer sinc 擬合、右軸 ΔIc 看二極體效應）。"
        "選兩張以上：每張各自找、各自擬合，疊在一起比 ΔB、B₀、Ic₀ 差多少。")
def switching(fig, items, p):
    from .switch_compare import compare, scanned, traced
    if len(items) > 1:                                      # v2.174.0（使用者 2026-12-27「若我有選兩張圖也要能比較分析」）
        return compare(fig, items, p)
    it = items[0]
    method, swapped = p.get("ic_method", IC_METHODS[0]), ""
    if method == IC_TRACE_M:
        got, swapped = traced(it, I0.without(p))            # 照設定的電流；零點畫圖、寫數字的時候再扣（v2.207.0）
        method = method if got is not None else IC_METHODS[0]
    sides = scanned(it.map2d().fast.values)
    neg = bool(p["negative"]) and -1 in sides               # 只掃正電流：不畫、不寫 |Ic−|（圖例以前還是有；v2.174.0）
    edge = method == IC_EDGE_M                              # v2.67.0：和「描出 Ic 邊界」同一套描邊
    line = method == IC_TRACE_M                             # v2.167.0：和「描出隨磁場變的 Ic」同一套描線
    slope = is_slope_method(method) or edge or line         # 描邊、描線也不用門檻（門檻檢查、扣背景比較不適用）
    sm = int(p.get("ic_smooth") or 0)
    win = int(p.get("ic_win") or 5)
    bg = bg_on(p) and not slope
    edge_ex = None
    if edge:
        from .ic_edges import extract
        edge_ex = extract(it, p, shift=bool(p["shift"]) and not str(p.get("x0", "") or "").strip())
        v = edge_ex["v"]
        if str(p.get("x0", "") or "").strip():
            v = load_view(it, False, p["thr"], p.get("x0"), cross=p.get("cross_pct"))
    elif line:
        from .ic_trace import view_centered
        v = view_centered(it, got[0] if 1 in sides else got[1], bool(p["shift"]), p.get("x0"), p.get("cross_pct"))
    else:
        v = load_view(it, p["shift"], p["thr"], p.get("x0"), method=method, smooth=sm, window=win, bg=bg,
                      cross=p.get("cross_pct"))
    m = v.m
    I, V = m.fast.values, m.z.values                       # SI
    raw = sharp(it)
    if raw is not it and not line and not edge:             # 開了平滑：找 Ic 用沒平滑的（平滑會把跳變抹寬，Ic 少半個窗；v2.175.0），色圖照平滑的畫
        q = raw.map2d()
        I, V = (q.fast.values, q.z.values) if q.z.values.shape == V.shape else (I, V)
    zo = 1 if is_slope(m) else 0                            # lock-in 的 dV/dI：直接找峰
    thr, auto_thr, V_raw = float(p["thr"] or 0) * 1e-3 or 5e-4, None, V
    if not slope and not zo:                                # v2.163.0：門檻 0 = 自動（同時畫有扣／沒扣的比較：不先扣共同的背景）
        thr, V, auto_thr = resolve_threshold(p["thr"], I, V, bg=bg or bool(p.get("bg_compare")))
    thr_text = auto_threshold_text(auto_thr) if auto_thr else f"{thr * 1e3:g} mV"
    if edge:
        Icp = np.asarray(edge_ex["p"], float)
        Icn = np.abs(np.asarray(edge_ex["n"], float)) if neg else np.full(len(Icp), np.nan)
    elif line:
        Icp, Icn = got[0], got[1] if neg else np.full(len(got[0]), np.nan)
    else:
        Icp, Icn = ic_rows(I, V, method, thr, sm, neg, win, zo, bg and not zo)
    fit = thermal_rows(method, I, V_raw, Icp, neg) if not zo else None      # v2.164.0：扣掉熱擾動
    onset = Icp
    fit_ok = bool(fit and fit["ok"])
    if fit_ok:
        Icp, Icn, V, bg = fit["p"], fit["n"], V_raw, False
    auto = ""
    if not slope and not zo and not np.isfinite(Icp).any() and not np.isfinite(Icn).any():
        found = auto_slope(I, V, neg, sm, win)      # v2.134.0：門檻比整張圖的電壓都大 → 這次自動改用斜率
        if found is not None:
            (Icp, Icn), slope, bg, method = found, True, False, IC_METHODS[1]
            top = float(np.nanmax(np.abs(np.asarray(V, float))))
            auto = (f"⚠ 門檻 {thr_text} 用不了（整張圖的電壓最大只有 {top * 1e3:.3g} mV）→ 這次自動改用「斜率變化最大」，參數沒有改；"
                    "前後看不出轉變的磁場沒有畫點")
    fs0 = v.f_scale or 1.0
    off, (Ip, In) = I0.value(p, fs0, it.run_id), I0.real(p, fs0, it.run_id, Icp, Icn)      # Ip、In：樣品真的電流；Icp、Icn：設定的電流（色圖、門檻檢查）
    cs, cu = current_unit(np.concatenate([Ip, In]))         # Ic 的顯示單位（μA / nA …）
    S = v.s_axis
    check = bool(p.get("check", True)) and not edge and not line      # 描邊、描線：檢查描得對不對到那一頁（點一下排除）
    from ..core.registry import HIDDEN_PARAMS
    compare = bool(p.get("bg_compare")) and not slope and not zo and not fit_ok and not {"bg_sub", "bg_compare"} & HIDDEN_PARAMS
    show_R = bool(p.get("bg_R")) and not zo and not edge and "bg_R" not in HIDDEN_PARAMS
    axR = None
    if check:
        if show_R:                                          # 右邊三格：Ic、背景 R(B)、門檻檢查
            gs = fig.add_gridspec(3, 2, width_ratios=[1.3, 1], height_ratios=[1.3, 0.75, 1])
            ax = fig.add_subplot(gs[:, 0])
            ax2 = fig.add_subplot(gs[0, 1])
            axR = fig.add_subplot(gs[1, 1], sharex=ax2)
            axR._lta_rpanel = True
            ax3 = fig.add_subplot(gs[2, 1])
        else:
            gs = fig.add_gridspec(2, 2, width_ratios=[1.3, 1], height_ratios=[1.4, 1])
            ax = fig.add_subplot(gs[:, 0])
            ax2 = fig.add_subplot(gs[0, 1])
            ax3 = fig.add_subplot(gs[1, 1])
    elif show_R:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.3, 1], height_ratios=[1.5, 0.8])
        ax = fig.add_subplot(gs[:, 0])
        ax2 = fig.add_subplot(gs[0, 1])
        axR = fig.add_subplot(gs[1, 1], sharex=ax2)
        axR._lta_rpanel = True
        ax3 = None
    else:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1])
        ax = fig.add_subplot(gs[0])
        ax2 = fig.add_subplot(gs[1])
        ax3 = None
    sw = bool(p.get("swap"))                               # ⇄ 左邊色圖：電流放 X、磁場放 Y
    bare = EO.shown(v)                                     # 每個磁場的電流點不一樣多的（v2.218.0）：色圖畫沒有加雜訊的
    mS, mF, mZ, mlab = v.S, v.F, bare.Z, v.z_label
    if p.get("map_d") and not zo:                          # v2.165.0：色圖畫 dV/dI（處理列開著「微分」時也是）
        from ._common import derivative_view
        mS, mF, mZ, mlab, _sc = derivative_view(bare)
    if sw:
        add_map(fig, ax, np.asarray(mF).T, np.asarray(mS).T, np.asarray(mZ).T, p["cmap"], color_limits(mZ, RANGES[0]), mlab)
    else:
        add_map(fig, ax, mS, mF, mZ, p["cmap"], color_limits(mZ, RANGES[0]), mlab)

    def _pts(y, **kw):
        return ax.plot(*((y, S) if sw else (S, y)), ".", ms=3, **kw)[0]
    pts_p = _pts(Icp / v.f_scale, color="cyan", label="Ic+" if 1 in sides else "_nolegend_")
    pts_p._lta_swap = sw
    pts_n = None
    if neg:
        pts_n = _pts(-Icn / v.f_scale, color="lime", label="Ic−")
        pts_n._lta_swap = sw
    ax.legend(fontsize=8, loc="lower right")
    ax.set_xlabel(v.f_label if sw else v.s_label)
    ax.set_ylabel(v.s_label if sw else v.f_label)
    if np.size(S) and np.isfinite(S[-1]):
        ax._lta_last_scan = ("h" if sw else "v", float(S[-1]))     # 量測中：最新量到的那一條（介面畫細線）
    o = np.argsort(S)
    far = {s_: LM.past(it, p, s_, S[o] * v.s_scale + v.origin) for s_ in (1, -1)}
    ln_p, = ax2.plot(*GL.join(S[o], Ip[o] / cs, stop=far[1]), "o-", ms=3, color=HU.PLUS, label="Ic+" if 1 in sides else "_nolegend_")      # 少幾個磁場：線接到下一點（v2.216.0）
    ln_n = None
    if neg:
        ln_n, = ax2.plot(*GL.join(S[o], In[o] / cs, stop=far[-1]), "s-", ms=3, color=HU.MINUS, label="|Ic−|")
        see_both(ln_p, ln_n)
    ax2.set_xlabel("" if axR is not None else v.s_label)
    ax2.set_ylabel(f"Ic ({cu})")
    cmp_text, alt_lines = [], None
    if compare:                                            # 虛線 = 另一種（有扣 ↔ 沒扣背景）
        Icp2, Icn2 = I0.real(p, fs0, it.run_id, *ic_rows(I, V, method, thr, sm, neg, win, 0, not bg))
        alt, now = ("沒扣背景", "有扣背景") if bg else ("有扣背景", "沒扣背景")
        ln_p.set_label(f"Ic+（{now}）")
        ys, cols = [(Ip[o], Icp2[o])], [ln_p.get_color()]
        if ln_n is not None:
            ln_n.set_label(f"|Ic−|（{now}）")
            ys.append((In[o], Icn2[o]))
            cols.append(ln_n.get_color())
        mean_d, max_d, at, hs = compare_lines(ax2, S[o], ys, cols, f"虛線 = {alt}", cs)
        alt_lines = dict(p=hs[0], n=hs[1] if len(hs) > 1 else None, bg=not bg)
        ref = float(np.nanmax(Ip)) if np.isfinite(Ip).any() else np.nan
        if np.isfinite(mean_d) and np.isfinite(ref) and abs(max_d) <= 1e-6 * ref:
            cmp_text.append(f"比較：有扣、沒扣背景的 Ic 完全一樣（背景電阻可以忽略，扣不扣都可以）")
        elif np.isfinite(mean_d):
            rel = f"（約 Ic 最大的 {mean_d / ref * 100:.0f}%）" if np.isfinite(ref) and ref > 0 else ""
            cmp_text.append(f"比較（實線 = {now}，虛線 = {alt}）：Ic 平均差 {fmt_current(mean_d)}{rel}，"
                            f"差最多 {max_d / cs:+.3g} {cu} @ {at_label(v.s_label, at)}")
        else:
            cmp_text.append(f"比較：{alt}的 Ic 都找不到（虛線沒有點）")
    LM.arrows(ax2, it, p, v.s_scale, cs, {1: ln_p.get_color(), -1: ln_n.get_color() if ln_n is not None else HU.MINUS}, origin=v.origin)      # 電流沒掃到 Ic 的磁場（v2.206.0）
    ax2.legend(fontsize=8)
    r_text, r_cards, r_export = [], [], {}
    if axR is not None:
        r_text, r_cards = _background_R(axR, ax2, S, o, I, V_raw, Ip, In, thr, sm, win, neg, bg, cs,
                                        ln_p, ln_n, v, r_export)
    extra = []
    if neg and p.get("diode", True):
        extra = diode_axis(ax2, S, Ip, In, cs, cu, current_step(I), v.s_label)
    slow = OW.of_rows(I, Ip, In) if neg else None           # 一邊是切換、一邊是退回（v2.207.0）
    if slow:
        extra = [t.replace("二極體效應：", "正負差（裡面混了遲滯，不能當成二極體效應）：") for t in extra]
    on_click = None
    if ax3 is not None:
        on_click = _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, (pts_p, pts_n, ln_p, ln_n, o, cs, off),
                                    method, sm, win, bg and not zo, alt_lines, bool(auto_thr and auto_thr["R"]), fit if fit_ok else None)
    lines = [t for t in (v.note, "⚠ " + swapped if swapped else "") if t]
    side_act, actions = [], []
    if neg:                                       # v2.162.0：有一邊是平的／兩邊對不對稱，提示一句（線照畫）
        from ..core.sides import flat_side
        side_text, side_act = flat_side(it, m)
        lines += [side_text] if side_text and not slow else []
    if zo:
        lines.append("量測值是 lock-in 的 dV/dI：切換電流 = 每一列 I > 0（I < 0）裡 dV/dI 峰的位置（不用門檻、不用數值微分）")
    if edge:
        from .ic_edges import flags_text
        lines.append("判斷方式：描邊（和「描出 Ic 邊界」同一套設定）；I>0：" + flags_text(edge_ex["fp"])
                     + ("；I<0：" + flags_text(edge_ex["fn"]) if neg else ""))
    elif line:
        lines.append("判斷方式：描出隨磁場變的那條（和「描出隨磁場變的 Ic」同一套設定，一直不動的橫線不理）；" + "、".join(
            f"{who} 描到 {int(np.isfinite(y).sum())} / {len(y)} 個磁場" for who, y, sg in (("I>0", Icp, 1), ("I<0", Icn, -1))
            if (sg > 0 or neg) and np.nanmax(sg * I) > 0.05 * np.nanmax(np.abs(I))))
        actions.append(("看描得對不對", lambda app: app.features.select("描出隨磁場變的 Ic（正負疊在一起）")))
    elif method == IC_THERMAL and not zo and not auto:
        lines.append(f"判斷方式：{method}" + ("" if fit_ok else f"，門檻 {thr_text}"))
        lines.append(thermal_text(fit, getattr(it, "T", None)))
        if fit_ok and np.isfinite(onset).any():
            lines.append(f"剛離開零電壓的位置（門檻 {thr_text}）最大 {fmt_current(np.nanmax(onset))}；下面的 Ic 是沒有熱擾動時的，會比較大")
        actions.append(("回到電壓門檻", lambda app: app.set_params({"ic_method": IC_METHODS[0]}, "切換電流的判斷方式改回「電壓門檻」（Ctrl+Z 復原）")))
    else:
        lines.append(f"判斷方式：{method}" + (f"（前後各 {win} 點" + (f"、平滑 {sm} 點" if sm >= 3 else "") + "）"
                                          if slope else "")
                 + ("" if slope else f"，門檻 {thr_text}" + ("，先扣掉每一列低電流的背景 V = R·I" if bg else "")))
    if auto:
        lines.append(auto)
    if np.isfinite(Ip).any():
        k = int(np.nanargmax(Ip))
        lines.append(f"Ic+ 最大 {fmt_current(Ip[k])} @ {at_label(v.s_label, S[k])}")
    if neg and np.isfinite(In).any():
        k = int(np.nanargmax(In))
        lines.append(f"|Ic−| 最大 {fmt_current(In[k])} @ {at_label(v.s_label, S[k])}")
    doubt = ic_doubt(I, Icp, Icn if neg else None)          # 上面的大數字能不能信（v2.163.0）
    zero = I0.of_items([it], p) if sides == {1, -1} else None      # 電流零點（v2.207.0）
    fu0, rid = v.f_label.partition(" (")[2].rstrip(")"), [it.run_id]
    said0, why0 = I0.brief(zero, p, fs0, fu0, rid, float(np.nanmax(np.nan_to_num(np.concatenate([Ip, In])))))
    lines = said0 + ([OW.alone(slow) + "。電流反過來再掃一張，才看得到這一邊的切換電流"] if slow else []) + lines
    actions += I0.buttons(zero, p, fs0, fu0, rid)
    if auto:
        actions.append(("固定用斜率變化最大", lambda app: app.set_params({"ic_method": IC_METHODS[1]},
                                                                 "切換電流的判斷方式固定用「斜率變化最大」（Ctrl+Z 復原）")))
    if method == IC_METHODS[0] and not zo and not auto and is_rounded(I, V, Icp) >= ROUND_MIN:      # v2.164.0
        lines.append("轉折是圓的：上面的 Ic 是剛離開零電壓的位置；想要沒有熱擾動時的 Ic，按「扣掉熱擾動」（溫度造成的才算得出來，對不上會告訴你）")
        rounded_act = [("扣掉熱擾動", lambda app: app.set_params({"ic_method": IC_THERMAL}, "切換電流：扣掉熱擾動（RSJ＋溫度擬合；Ctrl+Z 復原）"))]
    else:
        rounded_act = []
    stuck = [who for who, y in (("I>0", Icp), ("I<0", Icn)) if is_slope_method(method) and stays(I, y)]
    if stuck:                                              # v2.167.0：斜率最大的常常是一直不動的那條橫線；真的另外有一條會動的才提醒（Ic 本來就不太變的不吵）
        from .ic_trace import map_ic
        moving = map_ic(m, dict(tr_use=""), None)
        stuck = [who for who in stuck if moves(I, moving[0 if who == "I>0" else 1])]
    if stuck:
        lines.append(f"⚠ {'、'.join(stuck)}：六成以上的磁場都找到同一個電流，可能是一直不動的橫線（引線、接點自己的轉變），不是隨磁場變的 Ic → 改用「描出隨磁場變的那條」")
        actions.append(("改描隨磁場變的那條", lambda app: app.set_params({"ic_method": IC_TRACE_M}, "切換電流改用「描出隨磁場變的那條」（Ctrl+Z 復原）")))
    told = len(lines)
    if not slope and not zo and not fit_ok:
        why = threshold_unusable(I, V, Icp, thr, bg or bg_known(auto_thr))
        high = too_high_reason(I, V, thr) if why and not auto_thr and not bg else ""
        doubt = ic_doubt(I, Icp, Icn if neg else None, why=high or why)
        if why and not auto_thr:
            actions.append(("門檻改成自動", lambda app: app.set_params({"thr": "0"}, "切換門檻改成自動（照雜訊和電壓定；Ctrl+Z 復原）")))
        if why:                                            # 門檻法不適合這筆（μV 訊號、超導段有背景電阻）→ 一鍵改法
            from ..core.registry import HIDDEN_PARAMS
            if high:
                lines.append(f"⚠ {high}：按「門檻改成自動」")
            elif "背景電阻" in why and not bg and "bg_sub" not in HIDDEN_PARAMS:      # 使用者隱藏了扣背景就不推薦
                lines.append(f"⚠ {why}：可以「扣掉背景 V = R·I 再用門檻」，或改用「斜率變化最大」（不用門檻）")
                actions.append(("扣掉背景再用門檻", lambda app: app.set_params({"bg_sub": True},
                                                                         "切換電流：先扣掉低電流的背景 V = R·I 再用門檻（Ctrl+Z 復原）")))
            else:
                lines.append(f"⚠ {why}：建議「判斷方式」改用「斜率變化最大」（不用門檻）")
            actions.append(("改用斜率變化最大", lambda app: app.set_params({"ic_method": IC_METHODS[1]},
                                                                      "切換電流的判斷方式改成「斜率變化最大」（Ctrl+Z 復原）")))
        elif not auto:                                     # v2.150.0：門檻設太高（Ic 小的地方量到的是 V = R·I 碰到門檻的電流）→ 提醒＋一鍵改
            note, act, hrows = threshold_check(I, V, Icp, Icn, thr * 1e3, sm, neg, win, bg)
            if auto_thr and act:                           # 自動的門檻已經照雜訊、電壓定好了：不再建議更低的
                note, act, hrows = "", None, []
            doubt = ic_doubt(I, Icp, Icn if neg else None, note=note, rows=hrows)
            if note:
                lines.append(note + ("（右上圖空心的點）；不想管門檻可以改用「斜率變化最大」" if act else "（右上圖空心的點）"))
                if act:
                    actions += [("門檻改成自動", lambda app: app.set_params({"thr": "0"}, "切換門檻改成自動（照雜訊和電壓定；Ctrl+Z 復原）")), act]
                hollow_points(ax2, S, [Ip / cs, (In / cs) if ln_n is not None else None], hrows,
                              [ln_p.get_color(), ln_n.get_color() if ln_n is not None else HU.MINUS])
                if ax2.get_legend() is not None:
                    ax2.legend(fontsize=8)
    if line:
        from ._small import note as two_kinds
        from .ic_trace import dead_of
        lines += two_kinds(sharp(it).map2d(), p, it.run_id)                      # v2.205.0：先跳一小步的樣品有兩種 Ic，說這裡是哪一種
        lines += dead_of([it], p, v.s_scale or 1.0, v.s_label.partition(" (")[2].rstrip(")"))      # 沒有超導的磁場（v2.207.0）
    if uses_threshold(method) and not zo and len(lines) == told:               # v2.204.0：小的 Ic 還沒到門檻：量到的是「門檻 ÷ 電阻」，不是 Ic
        from .switch_compare import strays
        t_ = strays(sharp(it).map2d(), (Icp, Icn))
        if t_:
            lines.append(t_)
            actions.append(("改描隨磁場變的那條", lambda app: app.set_params({"ic_method": IC_TRACE_M}, "切換電流改用「描出隨磁場變的那條」（Ctrl+Z 復原）")))
    actions += rounded_act
    if not np.isfinite(Icp).any() and not np.isfinite(Icn).any():
        lines.append("找不到切換點：" + ("描邊沒有描到（到「描出 Ic 邊界」看哪裡描不到、調「描邊」的設定）" if edge else
                                         "看不到隨磁場變的線（到「描出隨磁場變的 Ic」看是哪裡描不到）" if line else
                                         "每一列正電流的點太少" if slope else
                                         f"門檻 {thr_text} 可能太大（門檻填 0 = 自動，或改用「斜率變化最大」）"))
    lines += cmp_text + r_text + extra
    cards = []
    if np.isfinite(Ip).any():
        cards.append(("Ic+ 最大", fmt_current(np.nanmax(Ip))))
    if neg and np.isfinite(In).any():
        cards.append(("|Ic−| 最大", fmt_current(np.nanmax(In))))
    if why0:
        doubt = {**{name: why0 for name, _v in cards}, **doubt}
    if slow:
        doubt = {**{name: OW.alone(slow)[2:] for name, _v in cards if ("−" in name) == (slow["side"] < 0)}, **doubt}
    ue = cu.replace("μ", "u")
    export = {"Ic": ([v.s_label, f"Ic+ ({ue})", f"|Ic-| ({ue})"], [[s, a / cs, b / cs] for s, a, b in zip(S, Ip, In)])}
    if v.origin:                                          # v2.131.0：平移過 → 最後多一欄平移之前的磁場
        o_ = v.origin / v.s_scale
        export["Ic"] = (export["Ic"][0] + [before_label(v)], [r + [r[0] + o_] for r in export["Ic"][1]])
    export.update(r_export)
    if on_click is None:
        hint = ""
    elif slope:
        hint = "右下：點色圖換位置，看 dV/dI 和斜率法找到的切換點"
    elif fit_ok:
        hint = "右下：點色圖換位置，看擬合的曲線（紅）和量到的合不合"
    else:
        hint = "右下門檻檢查：點色圖換位置 · 拖曳虛線（門檻）重算全部的 Ic，放開後存成參數"
    span, fits = None, []
    if p.get("fraun"):
        fl, fc, span = _fraunhofer(ax2, v, S, Ip, In, p, export, cs, cu, fits)
        shaky, r2 = (fits[0].pop("why", ""), fits[0].pop("r2_all")) if fits else ("", np.nan)
        lines += [""] + fl
        cards = cards[:1] + fc
        used = {FIT_ON[1]: ("|Ic−| 最大",), FIT_ON[2]: ("Ic+ 最大", "|Ic−| 最大")}.get(p.get("fit_on", FIT_ON[0]), ("Ic+ 最大",)) if np.isfinite(Ip).any() else ("|Ic−| 最大",)
        base = next((doubt[k_] for k_ in used if k_ in doubt), "")      # 只看擬合用到的那一邊（v2.207.0）
        for name, _v in fc:
            if base:
                doubt[name] = "用的 Ic 不可信：" + base
            elif np.isfinite(r2) and r2 < 0.5:
                doubt[name] = f"Fraunhofer 擬合不起來（R² = {r2:.2g}）"
            elif shaky:                                      # v2.178.0（使用者 2026-12-28）：只描到一部分磁場時 ΔB 會差很多，以前沒有提醒
                doubt[name] = shaky
        hint = ("Shift + 拖曳右上的 Ic 圖：只擬合那一段（Shift + 右鍵清除）· " + hint) if span else hint
    cards += r_cards                                         # 背景 R 的卡片放最後（Fraunhofer 會換掉前面的卡片）
    return Result(text="\n".join(lines), on_click=on_click, hint=hint, export=export, cards=cards, doubt=doubt, span=span, fits=fits,
                  actions=actions + side_act + shift_actions(v), section_status=b0_status(v))


def _fraunhofer(ax2, v, S, Icp, Icn, p, export, cs=1e-6, cu="μA", fits=None):
    """右上 Ic 圖：sinc 擬合（虛線）＋ 文字結果、結果卡。回傳 (文字, 卡片, span)。"""
    unit = v.s_label[v.s_label.rfind("(") + 1:-1] if v.s_label.endswith(")") else ""
    if not is_field(v.m.slow.name, v.m.slow.unit):
        return ["Fraunhofer 擬合：慢軸不是磁場，略過"], [], None
    which = p.get("fit_on", FIT_ON[0])
    if which == FIT_ON[1]:
        y = Icn
    elif which == FIT_ON[2]:
        y = np.where(np.isfinite(Icn), (Icp + Icn) / 2, Icp)
    else:
        y = Icp
    if not np.isfinite(y).any():                            # 只掃一邊、選到沒有的那一邊：用有的（v2.174.0；以前只掃負電流的一定擬合失敗）
        which, y = (FIT_ON[1], Icn) if np.isfinite(Icn).any() else (FIT_ON[0], Icp)
    lo, hi = to_float(p.get("lo")), to_float(p.get("hi"))
    from .ic_trace import own_center
    b0, e0, at = own_center(S, Icp, Icn, unit)                     # v2.205.0：中心每一頁同一套
    f = fraunhofer_width(fraunhofer_fit(S, y, lo, hi), unit)      # v2.180.0：電流不均勻時 ΔB、面積照整個圖案算
    span = dict(ax=ax2, lo="lo", hi="hi", label="Fraunhofer 擬合範圍")
    if f is None:
        return [at, "Fraunhofer 擬合失敗：點太少或看不出中央的 lobe（可以用 Shift + 拖曳選範圍）"], [], span
    if f["lone"]:                                                 # v2.205.0：只有一個中央峰 → 不畫擬合、不給 ΔB 和面積（以前三角形、高斯形的也給）
        said = [at, f"Fraunhofer 擬合（用 {which}）：{f['why']}"]
        W, L = float(p.get("W_um") or 0), float(p.get("L_um") or 0)
        if W > 0 and L > 0:
            said.append(f"　照填的 W·L = {W * L:.4g} μm²，ΔB 至少要 {2.067833848e-15 / (W * L * 1e-12) / v.s_scale:.4g} {unit} 才看得到第一個谷")
        return said, [("干涉", "沒有看到")] + ([("中心 B₀", f"{b0:.3g} {unit}")] if b0 is not None else []), span
    xx = np.linspace(np.nanmin(S) if lo is None else lo, np.nanmax(S) if hi is None else hi, 600)
    ax2.plot(xx, f["func"](xx) / cs, "--", color="0.15", lw=1.3, gid="nohover",
             label=f"sinc 擬合（ΔB = {f['sinc_dB']:.3g} {unit}{'，電流不均勻，只當參考' if f['odd'] else '，不可信' if f['why'] else ''}）")
    hs, ls = [], []
    for a in [ax2] + [x for x in ax2.get_shared_x_axes().get_siblings(ax2)       # 右軸 ΔIc 也放進圖例
                      if x is not ax2 and not getattr(x, "_lta_rpanel", False)]:  # 下面的背景 R 小圖不算
        h, l = a.get_legend_handles_labels()
        hs, ls = hs + h, ls + l
    from ..core import physics as PH
    ok = np.isfinite(S) & np.isfinite(y)
    pts = (S[ok], y[ok] / cs)
    if PH.RESID_ON:                                        # 圖例和殘差小圖各放一個角落，不會疊在一起
        at = PH.quiet_corner(ax2, *pts, skip=("左下", "右下"))
        ax2.legend(hs, ls, fontsize=7, loc="upper left" if at == "左上" else "upper right")
        if PH.residual_inset(ax2, f["x"], f["resid"], 1.0, cs, data=pts, skip=(at,), min_w=3.4) is None:
            y0, y1 = ax2.get_ylim()                        # 太小、放不下小圖：上面留空間放圖例（兩欄），不壓到中央峰
            ax2.set_ylim(y0, y1 + 0.42 * (y1 - y0))
            ax2.legend(hs, ls, fontsize=5.5, loc="upper center", ncol=2, columnspacing=0.8, handlelength=1.4, borderpad=0.3)
    else:
        ax2.legend(hs, ls, fontsize=7)
    if lo is not None or hi is not None:
        a = lo if lo is not None else np.nanmin(S)
        b = hi if hi is not None else np.nanmax(S)
        ax2.axvspan(a, b, color="#3b82f6", alpha=0.08, lw=0, gid="nohover", zorder=0)
    lines, cards = fraunhofer_report(f, v.s_scale, unit, float(p.get("W_um") or 0), float(p.get("L_um") or 0))
    lines[0] = f"{lines[0]}（用 {which}）"
    lines.insert(0, at)
    if b0 is not None and abs(f["B0"] - b0) > max(3 * np.hypot(e0, f["d_B0"] if np.isfinite(f["d_B0"]) else 0.0), 0.05 * f["dB"]):
        lines.insert(1, f"　擬合的 B₀（{f['B0']:.3g} {unit}）和它差 {f['B0'] - b0:+.2g} {unit}：圖案左右不對稱（二極體效應、自場），擬合的中心被拉偏，磁場的 0 用上面那一個")
    if fits is not None:
        fits.append(dict(f["rep"], why=f["why"], r2_all=f["r2_all"]))
    export["fraunhofer_fit"] = (["dB", "d_dB", "B0", "Ic0_uA", "A_eff_um2", "R2", "dB_uniform_sinc"],
                                [[f["dB"], f["d_dB"], f["B0"], f["Ic0"] / 1e-6,
                                  2.067833848e-15 / (f["dB"] * v.s_scale) * 1e12, f["r2"], f["sinc_dB"]]])
    return lines, cards, span


def _fmt_ohm(R):
    a = abs(R)
    for s_, u in ((1e6, "MΩ"), (1e3, "kΩ")):
        if a >= s_:
            return f"{R / s_:.3g} {u}"
    return f"{R:.3g} Ω"


def _background_R(axR, ax2, S, o, I, V, Icp, Icn, thr, sm, win, negative, bg, cs, ln_p, ln_n, v, export):
    """Ic 圖下面：每一列低電流擬合的背景 R 對慢軸；跳動 / 離群的列標紅 ×（勾了扣背景時 Ic 圖那幾列畫紅圈）。"""
    Rp, Rn = background_rows(I, V, sm, win)
    if not negative:
        Rn = np.full(len(S), np.nan)
    bad_p = background_jumps(S, Rp, Icp, thr)
    bad_n = background_jumps(S, Rn, Icn, thr) if negative else np.zeros(len(S), bool)
    allR = np.concatenate([Rp, Rn])
    med = float(np.nanmedian(np.abs(allR))) if np.isfinite(allR).any() else 0.0
    rs, ru = (1e6, "MΩ") if med >= 1e6 else (1e3, "kΩ") if med >= 1e3 else (1.0, "Ω")
    axR.plot(S[o], Rp[o] / rs, ".-", ms=2.5, lw=0.8, color=ln_p.get_color(), label="R（I > 0）")
    if negative:
        axR.plot(S[o], Rn[o] / rs, ".-", ms=2.5, lw=0.8, color=ln_n.get_color() if ln_n is not None else HU.MINUS,
                 label="R（I < 0）")
    good = np.concatenate([Rp[~bad_p], Rn[~bad_n]])
    good = good[np.isfinite(good)] / rs
    if len(good):                                        # Y 範圍看正常的列；不可靠的點超出範圍時畫在邊上
        lo, hi = float(np.min(good)), float(np.max(good))
        pad = 0.3 * (hi - lo) if hi > lo else max(0.1 * abs(hi), 1e-12)
        lo, hi = lo - pad, hi + pad
        axR.set_ylim(lo, hi)
    else:
        lo, hi = -np.inf, np.inf
    first = True
    for R_, bad, ic in ((Rp, bad_p, Icp), (Rn, bad_n, Icn)):
        if not bad.any():
            continue
        y = np.clip(np.nan_to_num(R_[bad] / rs, nan=lo if np.isfinite(lo) else 0.0), lo, hi)
        axR.plot(S[bad], y, "x", color="red", ms=6, mew=1.6, gid="nohover", label="不可靠" if first else None)
        first = False
        if bg:                                           # 用了扣背景：這幾列的 Ic 不可靠 → Ic 圖畫紅圈
            ok = np.isfinite(ic[bad])
            ax2.plot(S[bad][ok], ic[bad][ok] / cs, "o", mfc="none", mec="red", ms=8, mew=1.2, gid="nohover")
    axR.axhline(0, color="0.6", lw=0.6, ls=":", gid="nohover")
    axR.set_ylabel(f"背景 R ({ru})", fontsize=8)
    axR.set_xlabel(v.s_label)
    axR.tick_params(labelsize=7)
    axR.legend(fontsize=7, loc="upper right", ncol=3)
    bad = bad_p | bad_n
    icmax = float(np.nanmax(np.concatenate([Icp, Icn]))) if np.isfinite(np.concatenate([Icp, Icn])).any() else 0.0

    def ohm(R):                                          # R·Ic 比門檻小很多：一般超導（V ≈ 0），寫「≈ 0」不要寫 −4e-06 Ω
        if not np.isfinite(R):
            return "—"
        return "≈ 0 Ω" if abs(R) * icmax < 0.01 * thr else _fmt_ohm(R)
    lines = [f"背景電阻 R(B)：中位數 {ohm(float(np.nanmedian(Rp)))}（I > 0）"
             + (f"、{ohm(float(np.nanmedian(Rn)))}（I < 0）" if negative and np.isfinite(Rn).any() else "")]
    if bad.any():
        where = ", ".join(f"{x:+.4g}" for x in np.sort(S[bad])[:8]) + (" …" if bad.sum() > 8 else "")
        lines.append(f"⚠ {int(bad.sum())} 列的背景 R 跳動、離群或擬合不出來（{v.s_label} = {where}）"
                     f"→ 那幾列扣背景不可靠" + ("（右上 Ic 圖畫紅圈）" if bg else ""))
    else:
        lines.append("背景 R 沒有明顯跳動：每一列扣的背景一致")
    export["background_R"] = ([v.s_label, "R+ (ohm)", "R- (ohm)", "unreliable+", "unreliable-"],
                              [[s_, a, b, int(c), int(d)] for s_, a, b, c, d in zip(S, Rp, Rn, bad_p, bad_n)])
    cards = [("背景 R", ohm(float(np.nanmedian(Rp))) if np.isfinite(Rp).any() else "—")]
    if bad.any():
        cards.append(("R 不可靠", f"{int(bad.sum())} 列"))
    return lines, cards


def _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, arts, method=None, sm=0, win=None, bg_sub=False,
                     alt_lines=None, common_bg=False, fit=None):
    """common_bg：自動門檻扣掉了共同的背景 → 拖曳改成自己的門檻時一起勾「扣背景」，不然結果會跳。
    右下：某一列的 V–I，虛線 = V(0) ± 門檻；拖曳虛線改門檻（即時重算全部的 Ic），點色圖換列。
    斜率法：沒有門檻線，右軸畫 dV/dI，點 = 斜率變化最大的位置。"""
    pts_p, pts_n, ln_p, ln_n, o, cs, off = arts              # off：電流零點（右上的 Ic 圖是樣品真的電流，這裡的 V–I 是設定的電流）
    slope = is_slope_method(method) or fit is not None      # 扣掉熱擾動：不畫門檻線，改畫擬合的曲線
    fit_line = ax3.plot([], [], "-", color="C3", lw=1.3, gid="nohover")[0] if fit is not None else None
    state = {"k": int(np.nanargmax(Icp)) if np.isfinite(Icp).any() else len(S) // 2, "thr": thr, "drag": False}
    zs = v.z_scale

    def row_V(k):
        """畫、判斷用的 V：扣背景時是 V − R·I（正、負方向各自用自己低電流的背景）。"""
        if not bg_sub:
            return V[k]
        Ik, Vk = I[k], V[k]
        pos = subtract_background(Ik, Vk, sm, win)
        neg = -subtract_background(-Ik, -Vk, sm, win)
        return np.where(Ik >= 0, pos, neg)

    def V0_of(k):
        Ik, Vk = I[k], row_V(k)
        ok = np.isfinite(Ik) & np.isfinite(Vk)
        return float(Vk[ok][np.argmin(np.abs(Ik[ok]))]) if ok.any() else 0.0

    curve, = ax3.plot([], [], "-", color="0.25", lw=1.1)
    bg_line, = ax3.plot([], [], ":", color="C2", lw=1.6, gid="nohover")     # 低電流的背景斜率（超導段的電阻）
    bg_cross, = ax3.plot([], [], "x", color="C2", ms=8, mew=2, gid="nohover")
    up = ax3.axhline(0, color="C1", ls="--", lw=1.4, gid="nohover")
    dn = ax3.axhline(0, color="C1", ls="--", lw=1.4, gid="nohover")
    mk_p, = ax3.plot([], [], "o", color="cyan", mec="k", ms=7, gid="nohover")
    mk_n, = ax3.plot([], [], "o", color="lime", mec="k", ms=7, gid="nohover")
    sw = bool(p.get("swap"))                             # 左邊色圖交換了 X / Y：磁場在 Y 軸
    from ._common import follow
    sel = follow((ax.axhline if sw else ax.axvline)(S[state["k"]], color="white", lw=1, ls=":", gid="nohover"), ax3)
    ax3.set_xlabel(v.f_label)
    ax3.set_ylabel(v.z_label)
    dvdi = None
    if slope:
        up.set_visible(False)
        dn.set_visible(False)
    if slope and fit is None:
        tw = ax3.twinx()
        dvdi, = tw.plot([], [], "-", color="C3", lw=0.9, alpha=0.75, gid="nohover")
        ink = word_ink("C3", tw)
        tw.set_ylabel("dV/dI (Ω)", fontsize=8, color=ink)
        tw.tick_params(axis="y", labelsize=7, color="C3", labelcolor=ink)

    def background(k):
        """這一列低電流（0 ~ ¼ 個真正的切換電流）的 V–I 斜率：超導段如果有電阻，門檻會被這條線「爬」過去。"""
        return background_fit(I[k], V[k], sm, win)

    def draw_row():
        k = state["k"]
        V0 = V0_of(k)
        order = np.argsort(I[k])
        Vr = row_V(k)
        curve.set_data(I[k][order] / v.f_scale, Vr[order] / zs)
        bg = None if bg_sub or fit is not None else background(k)            # 已經扣掉背景：不再畫背景線
        if bg is not None:                              # 背景電阻小到可以忽略（一般超導：V ≈ 0）就不畫
            ref = bg[2] if np.isfinite(bg[2]) and bg[2] > 0 else float(np.nanmax(np.abs(I[k])))
            if abs(bg[0]) * ref < 0.05 * max(state["thr"], 1e-12):
                bg = None
        state["bg"] = bg
        if bg is not None and abs(bg[0]) > 0:
            R, c, ic_true = bg
            xs = np.array([np.nanmin(I[k]), np.nanmax(I[k])])
            bg_line.set_data(xs / v.f_scale, (c + R * xs) / zs)
            bg_line.set_label(f"背景 R = {_fmt_ohm(R)}（低電流的斜率）")
            ix = (V0 + state["thr"] - c) / R if R > 0 else np.nan          # 背景線碰到門檻的電流
            if not slope and np.isfinite(ix) and np.nanmin(I[k]) <= ix <= np.nanmax(I[k]):
                bg_cross.set_data([ix / v.f_scale], [(c + R * ix) / zs])
            else:
                bg_cross.set_data([], [])
        else:
            bg_line.set_data([], [])
            bg_line.set_label("_nolegend_")
            bg_cross.set_data([], [])
        up.set_ydata([(V0 + state["thr"]) / zs] * 2)
        dn.set_ydata([(V0 - state["thr"]) / zs] * 2)
        ip = fit["p"][k] if fit is not None else ic_of(I[k], V[k], method, state["thr"], sm, win, 0, bg_sub)
        if fit is not None:
            from .rounded import curve as fitted
            fit_line.set_data(I[k][order] / v.f_scale, fitted(fit, k, I[k][order]) / zs)
        mk_p.set_data([ip / v.f_scale] if np.isfinite(ip) else [], [np.interp(ip, I[k][order], Vr[order]) / zs]
                      if np.isfinite(ip) else [])
        if pts_n is not None:
            im = fit["n"][k] if fit is not None else ic_of(-I[k], -V[k], method, state["thr"], sm, win, 0, bg_sub)
            mk_n.set_data([-im / v.f_scale] if np.isfinite(im) else [],
                          [np.interp(-im, I[k][order], Vr[order]) / zs] if np.isfinite(im) else [])
        (sel.set_ydata if sw else sel.set_xdata)([S[k], S[k]])
        ax3.relim(visible_only=True)            # 斜率法時門檻線是隱藏的，不要把 Y 範圍撐大
        ax3.autoscale_view()
        if dvdi is not None:
            Iu, inv = np.unique(I[k][np.isfinite(I[k]) & np.isfinite(V[k])], return_inverse=True)
            okk = np.isfinite(I[k]) & np.isfinite(V[k])
            if len(Iu) >= 3:
                Vu = np.bincount(inv, weights=V[k][okk]) / np.bincount(inv)
                with np.errstate(divide="ignore", invalid="ignore"):
                    r = np.diff(Vu) / np.diff(Iu)
                dvdi.set_data((Iu[:-1] + Iu[1:]) / 2 / v.f_scale, r)
                dvdi.axes.relim()
                dvdi.axes.autoscale_view()
            ax3.set_title(f"斜率法檢查 @ {at_label(v.s_label, S[k])}：Ic+ = {fmt_current(ip)}", fontsize=8)
        elif fit is not None:
            ax3.set_title(f"擬合檢查（紅 = 模型）@ {at_label(v.s_label, S[k])}：Ic+ = {fmt_current(ip)}", fontsize=8)
        else:
            warn = ""
            if bg is not None and np.isfinite(bg[2]) and abs(bg[0]) * bg[2] >= 0.5 * state["thr"]:
                warn = "　⚠ 背景電阻：門檻被綠線爬過去（×），不是切換"
            ax3.set_title(f"門檻檢查 @ {at_label(v.s_label, S[k])}：|V − V(0)| = {state['thr'] * 1e3:.3g} mV{warn}"
                          + ("（已扣背景 V − R·I）" if bg_sub else ""), fontsize=8)
        if bg_line.get_label() != "_nolegend_" and len(bg_line.get_xdata()):
            ax3.legend(handles=[bg_line], fontsize=7, loc="upper left")
        elif ax3.get_legend() is not None:
            ax3.get_legend().remove()

    def recompute():
        t = state["thr"]
        ip, im = ic_rows(I, V, method, t, sm, pts_n is not None, win, 0, bg_sub)
        (pts_p.set_xdata if sw else pts_p.set_ydata)(ip / v.f_scale)
        ln_p.set_data(*GL.join(S[o], (ip[o] + off) / cs))
        if pts_n is not None:
            (pts_n.set_xdata if sw else pts_n.set_ydata)(-im / v.f_scale)
            if ln_n is not None:
                ln_n.set_data(*GL.join(S[o], (im[o] - off) / cs))
        if alt_lines:                                    # 比較的虛線（另一種扣 / 不扣）也跟著門檻重算
            ap, an = ic_rows(I, V, method, t, sm, alt_lines.get("n") is not None, win, 0, alt_lines["bg"])
            alt_lines["p"].set_ydata((ap[o] + off) / cs)
            if alt_lines.get("n") is not None:
                alt_lines["n"].set_ydata((an[o] - off) / cs)

    draw_row()

    def on_mouse(event):
        name = event.name
        if name == "button_press_event" and event.button == 1:
            if event.inaxes is ax and (event.ydata if sw else event.xdata) is not None:
                state["k"] = int(np.argmin(np.abs(S - (event.ydata if sw else event.xdata))))
                draw_row()
                event.canvas.draw_idle()
                return
            if event.inaxes is ax3 and event.ydata is not None and not slope:
                for ln in (up, dn):
                    py = ax3.transData.transform((0, ln.get_ydata()[0]))[1]
                    if abs(py - event.y) <= 7:
                        state["drag"] = True
                        return
            return
        if name == "motion_notify_event" and state["drag"] and event.inaxes is ax3 and event.ydata is not None:
            state["thr"] = max(abs(event.ydata * zs - V0_of(state["k"])), 1e-12)
            draw_row()
            recompute()
            event.canvas.draw_idle()
            return
        if name == "button_release_event" and state["drag"]:
            state["drag"] = False
            req = getattr(on_mouse, "request_params", None)
            if req is not None:
                req(dict({"thr": f"{state['thr'] * 1e3:.4g}"}, **({"bg_sub": True} if common_bg else {})), f"切換門檻改成 {state['thr'] * 1e3:.4g} mV（Ctrl+Z 復原）")

    on_mouse.full_events = True
    on_mouse.request_params = None
    return on_mouse
