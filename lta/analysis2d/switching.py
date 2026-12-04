"""切換電流 vs 磁場：每個磁場從 I=0 往外走，|V − V(0)| 超過門檻前的電流；
或不用門檻：dV/dI 跳最多的地方（斜率變化最大，μV / nA 等級的小訊號比較穩）。
（閘極電壓的版本在 gate.py：「Ic vs Vg（切換電流）」，兩者 family="switching"。）"""
import numpy as np

from ..core.registry import P, Result, analysis
from ._common import (X0_PARAM_LABEL, CMAPS, RANGES, IC_METHODS, IC_METHOD_TIP, IC_WIN_TIP, load_view, add_map, color_limits,
                      diode_axis, fraunhofer_fit, fraunhofer_report, to_float, ic_of, ic_rows, is_slope_method,
                      current_unit, fmt_current, pre_order, threshold_unusable, slope_change_current,
                      subtract_background, background_fit)
from ..core.measurement import is_field

FIT_ON = ["Ic+", "|Ic−|", "(Ic+ + |Ic−|) / 2"]


@analysis("2D", "切換電流 Ic vs B（磁場）", store="切換電流 Ic vs 慢軸", group="進階 · 磁場", icon="↯", order=100, multi=False,
          modes=("current_bias",), conditions=("field",), family="switching", params=[
    P("ic_method", "切換電流怎麼判斷", IC_METHODS[0], IC_METHODS, tip=IC_METHOD_TIP),
    P("thr", "切換門檻 |V − V(0)| (mV)", 0.5, active=lambda p: not is_slope_method(p.get("ic_method")),
      needs="判斷方式選「電壓門檻」"),
    P("bg_sub", "扣掉背景 V = R·I 再用門檻判斷（超導段有電阻時）", False,
      active=lambda p: not is_slope_method(p.get("ic_method")), needs="判斷方式選「電壓門檻」",
      tip="每一列（每個方向）用低電流（0 ~ ¼ 個切換電流）的 V–I 斜率當背景電阻 R，扣掉 R·I 之後超導段 ≈ 平的，"
          "門檻就只會在真正切換的地方被超過。右下的門檻檢查會畫扣掉背景後的曲線"),
    P("shift", "以切換電流最大處為慢軸原點（B₀）", True),
    P("x0", X0_PARAM_LABEL, ""),
    P("negative", "也算負向 Ic−", True),
    P("check", "右下加畫「門檻檢查」（點色圖選位置，拖曳門檻線重算）", True,
      tip="某一個慢軸位置的 V–I：虛線 = V(0) ± 門檻，點 = 判斷出來的切換電流；拖曳虛線直接改門檻。"
          "斜率法時改畫 dV/dI（右軸）和找到的切換點"),
    P("fraun", "Fraunhofer sinc 擬合（ΔB、有效面積、磁通聚集因子）", True,
      tip="Ic(B) = Ic₀·|sin(π(B − B₀)/ΔB) / (π(B − B₀)/ΔB)|；B₀、Ic₀、ΔB 都是自由參數。"
          "Shift + 拖曳右上的 Ic 圖可以只擬合一段（例如中央幾個 lobe）"),
    P("diode", "右軸畫 ΔIc = Ic+ − |Ic−|（二極體效應）", True, active=lambda p: p.get("negative"),
      needs="勾「也算負向 Ic−」", tip="非互易的超導（超導二極體）：正、負方向的切換電流不一樣大"),
    P("ic_win", "斜率法：前後各比較幾點的平均斜率（1 = notebook 原本做法）", 5,
      active=lambda p: is_slope_method(p.get("ic_method")), needs="判斷方式選「斜率變化最大」", tip=IC_WIN_TIP),
    P("ic_smooth", "斜率法：先平滑 V（點數，0 = 不平滑）", 0, active=lambda p: is_slope_method(p.get("ic_method")),
      needs="判斷方式選「斜率變化最大」", tip="雜訊大、切換點亂跳時試 5–11；太大會把切換點抹平往後移"),
    P("fit_on", "擬合用", FIT_ON[0], FIT_ON, active=lambda p: p.get("fraun"), needs="勾「Fraunhofer sinc 擬合」",
      tip="用 Ic+、|Ic−| 或兩者平均擬合（有二極體效應時兩邊的 Ic 不一樣大，可以分開看）"),
    P("W_um", "接面寬度 W (μm)（0 = 不比較幾何面積）", 0.0, active=lambda p: p.get("fraun"),
      needs="勾「Fraunhofer sinc 擬合」", tip="垂直於電流、沿著接面的寬度；填了會算窄接面的預期週期 1.84Φ₀/W²"),
    P("L_um", "接面長度 L (μm)（電極間距，0 = 不比較）", 0.0, active=lambda p: p.get("fraun"),
      needs="勾「Fraunhofer sinc 擬合」", tip="和 W 一起算幾何面積 W·L，磁通聚集因子 F = A_eff / (W·L)"),
    P("lo", "擬合範圍下限（慢軸單位，空白 = 全部）", "", active=lambda p: p.get("fraun"),
      needs="勾「Fraunhofer sinc 擬合」"),
    P("hi", "擬合範圍上限（慢軸單位，空白 = 全部）", "", active=lambda p: p.get("fraun"),
      needs="勾「Fraunhofer sinc 擬合」"),
    P("cmap", "色盤", "magma", CMAPS),
], help="左：色圖與切換點；右：Ic+、|Ic−| 對慢軸（Fraunhofer sinc 擬合、右軸 ΔIc 看二極體效應）；右下：門檻檢查（拖曳門檻線重算）。")
def switching(fig, items, p):
    it = items[0]
    method = p.get("ic_method", IC_METHODS[0])
    slope = is_slope_method(method)
    sm = int(p.get("ic_smooth") or 0)
    win = int(p.get("ic_win") or 5)
    bg = bool(p.get("bg_sub")) and not slope
    v = load_view(it, p["shift"], p["thr"], p.get("x0"), method=method, smooth=sm, window=win, bg=bg)
    m = v.m
    I, V = m.fast.values, m.z.values                       # SI
    thr = p["thr"] * 1e-3
    zo = 1 if pre_order(m) == 1 else 0                      # lock-in 的 dV/dI：直接找峰
    Icp, Icn = ic_rows(I, V, method, thr, sm, bool(p["negative"]), win, zo, bg and not zo)
    cs, cu = current_unit(np.concatenate([Icp, Icn]))       # Ic 的顯示單位（μA / nA …）
    S = v.s_axis
    check = bool(p.get("check", True))
    if check:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.3, 1], height_ratios=[1.4, 1])
        ax = fig.add_subplot(gs[:, 0])
        ax2 = fig.add_subplot(gs[0, 1])
        ax3 = fig.add_subplot(gs[1, 1])
    else:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1])
        ax = fig.add_subplot(gs[0])
        ax2 = fig.add_subplot(gs[1])
        ax3 = None
    add_map(fig, ax, v.S, v.F, v.Z, p["cmap"], color_limits(v.Z, RANGES[0]), v.z_label)
    pts_p, = ax.plot(S, Icp / v.f_scale, ".", color="cyan", ms=3, label="Ic+")
    pts_n = None
    if p["negative"]:
        pts_n, = ax.plot(S, -Icn / v.f_scale, ".", color="lime", ms=3, label="Ic−")
    ax.legend(fontsize=8, loc="lower right")
    ax.set_xlabel(v.s_label)
    ax.set_ylabel(v.f_label)
    o = np.argsort(S)
    ln_p, = ax2.plot(S[o], Icp[o] / cs, "o-", ms=3, label="Ic+")
    ln_n = None
    if p["negative"]:
        ln_n, = ax2.plot(S[o], Icn[o] / cs, "s-", ms=3, label="|Ic−|")
    ax2.set_xlabel(v.s_label)
    ax2.set_ylabel(f"Ic ({cu})")
    ax2.legend(fontsize=8)
    extra = []
    if p["negative"] and p.get("diode", True):
        extra = diode_axis(ax2, S, Icp, Icn, cs, cu)
    on_click = None
    if ax3 is not None:
        on_click = _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, (pts_p, pts_n, ln_p, ln_n, o, cs),
                                    method, sm, win, bg and not zo)
    lines = [v.note] if v.note else []
    if zo:
        lines.append("量測值是 lock-in 的 dV/dI：切換電流 = 每一列 I > 0（I < 0）裡 dV/dI 峰的位置（不用門檻、不用數值微分）")
    lines.append(f"判斷方式：{method}" + (f"（前後各 {win} 點" + (f"、平滑 {sm} 點" if sm >= 3 else "") + "）"
                                          if slope else "")
                 + ("" if slope else f"，門檻 {p['thr']:g} mV" + ("，先扣掉每一列低電流的背景 V = R·I" if bg else "")))
    if np.isfinite(Icp).any():
        k = int(np.nanargmax(Icp))
        lines.append(f"Ic+ 最大 {fmt_current(Icp[k])} @ {v.s_label} = {S[k]:+.4g}")
    if p["negative"] and np.isfinite(Icn).any():
        k = int(np.nanargmax(Icn))
        lines.append(f"|Ic−| 最大 {fmt_current(Icn[k])} @ {v.s_label} = {S[k]:+.4g}")
    actions = []
    if not slope and not zo:
        why = threshold_unusable(I, V, Icp, thr, bg)
        if why:                                            # 門檻法不適合這筆（μV 訊號、超導段有背景電阻）→ 一鍵改法
            if "背景電阻" in why and not bg:
                lines.append(f"⚠ {why}：可以「扣掉背景 V = R·I 再用門檻」，或改用「斜率變化最大」（不用門檻）")
                actions.append(("扣掉背景再用門檻", lambda app: app.set_params({"bg_sub": True},
                                                                         "切換電流：先扣掉低電流的背景 V = R·I 再用門檻（Ctrl+Z 復原）")))
            else:
                lines.append(f"⚠ {why}：建議「判斷方式」改用「斜率變化最大」（不用門檻）")
            actions.append(("改用斜率變化最大", lambda app: app.set_params({"ic_method": IC_METHODS[1]},
                                                                      "切換電流的判斷方式改成「斜率變化最大」（Ctrl+Z 復原）")))
    if not np.isfinite(Icp).any():
        lines.append("找不到切換點：" + ("每一列正電流的點太少" if slope else
                                         f"門檻 {p['thr']:g} mV 可能太大（訊號是 μV 等級時改小，或改用「斜率變化最大」）"))
    lines += extra
    cards = []
    if np.isfinite(Icp).any():
        cards.append(("Ic+ 最大", fmt_current(np.nanmax(Icp))))
    if p["negative"] and np.isfinite(Icn).any():
        cards.append(("|Ic−| 最大", fmt_current(np.nanmax(Icn))))
    ue = cu.replace("μ", "u")
    export = {"Ic": ([v.s_label, f"Ic+ ({ue})", f"|Ic-| ({ue})"], [[s, a / cs, b / cs] for s, a, b in zip(S, Icp, Icn)])}
    if on_click is None:
        hint = ""
    elif slope:
        hint = "右下：點色圖換位置，看 dV/dI 和斜率法找到的切換點"
    else:
        hint = "右下門檻檢查：點色圖換位置 · 拖曳虛線（門檻）重算全部的 Ic，放開後存成參數"
    span = None
    if p.get("fraun"):
        fl, fc, span = _fraunhofer(ax2, v, S, Icp, Icn, p, export, cs, cu)
        lines += [""] + fl
        cards = cards[:1] + fc
        hint = ("Shift + 拖曳右上的 Ic 圖：只擬合那一段（Shift + 右鍵清除）· " + hint) if span else hint
    return Result(text="\n".join(lines), on_click=on_click, hint=hint, export=export, cards=cards, span=span,
                  actions=actions)


def _fraunhofer(ax2, v, S, Icp, Icn, p, export, cs=1e-6, cu="μA"):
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
    lo, hi = to_float(p.get("lo")), to_float(p.get("hi"))
    f = fraunhofer_fit(S, y, lo, hi)
    span = dict(ax=ax2, lo="lo", hi="hi", label="Fraunhofer 擬合範圍")
    if f is None:
        return ["Fraunhofer 擬合失敗：點太少或看不出中央的 lobe（可以用 Shift + 拖曳選範圍）"], [], span
    xx = np.linspace(np.nanmin(S) if lo is None else lo, np.nanmax(S) if hi is None else hi, 600)
    ax2.plot(xx, f["func"](xx) / cs, "--", color="0.15", lw=1.3, gid="nohover",
             label=f"sinc 擬合（ΔB = {f['dB']:.3g} {unit}）")
    hs, ls = [], []
    for a in [ax2] + [x for x in ax2.get_shared_x_axes().get_siblings(ax2) if x is not ax2]:   # 右軸 ΔIc 也放進圖例
        h, l = a.get_legend_handles_labels()
        hs, ls = hs + h, ls + l
    ax2.legend(hs, ls, fontsize=7)
    if lo is not None or hi is not None:
        a = lo if lo is not None else np.nanmin(S)
        b = hi if hi is not None else np.nanmax(S)
        ax2.axvspan(a, b, color="#3b82f6", alpha=0.08, lw=0, gid="nohover", zorder=0)
    lines, cards = fraunhofer_report(f, v.s_scale, unit, float(p.get("W_um") or 0), float(p.get("L_um") or 0))
    lines[0] = f"{lines[0]}（用 {which}）"
    export["fraunhofer_fit"] = (["dB", "d_dB", "B0", "Ic0_uA", "A_eff_um2", "R2"],
                                [[f["dB"], f["d_dB"], f["B0"], f["Ic0"] / 1e-6,
                                  2.067833848e-15 / (f["dB"] * v.s_scale) * 1e12, f["r2"]]])
    return lines, cards, span


def _fmt_ohm(R):
    a = abs(R)
    for s_, u in ((1e6, "MΩ"), (1e3, "kΩ")):
        if a >= s_:
            return f"{R / s_:.3g} {u}"
    return f"{R:.3g} Ω"


def _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, arts, method=None, sm=0, win=None, bg_sub=False):
    """右下：某一列的 V–I，虛線 = V(0) ± 門檻；拖曳虛線改門檻（即時重算全部的 Ic），點色圖換列。
    斜率法：沒有門檻線，右軸畫 dV/dI，點 = 斜率變化最大的位置。"""
    pts_p, pts_n, ln_p, ln_n, o, cs = arts
    slope = is_slope_method(method)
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
    sel = ax.axvline(S[state["k"]], color="white", lw=1, ls=":", gid="nohover")
    ax3.set_xlabel(v.f_label)
    ax3.set_ylabel(v.z_label)
    dvdi = None
    if slope:
        up.set_visible(False)
        dn.set_visible(False)
        tw = ax3.twinx()
        dvdi, = tw.plot([], [], "-", color="C3", lw=0.9, alpha=0.75, gid="nohover")
        tw.set_ylabel("dV/dI (Ω)", fontsize=8, color="C3")
        tw.tick_params(axis="y", labelsize=7, colors="C3")

    def background(k):
        """這一列低電流（0 ~ ¼ 個真正的切換電流）的 V–I 斜率：超導段如果有電阻，門檻會被這條線「爬」過去。"""
        return background_fit(I[k], V[k], sm, win)

    def draw_row():
        k = state["k"]
        V0 = V0_of(k)
        order = np.argsort(I[k])
        Vr = row_V(k)
        curve.set_data(I[k][order] / v.f_scale, Vr[order] / zs)
        bg = None if bg_sub else background(k)            # 已經扣掉背景：不再畫背景線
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
        ip = ic_of(I[k], V[k], method, state["thr"], sm, win, 0, bg_sub)
        mk_p.set_data([ip / v.f_scale] if np.isfinite(ip) else [], [np.interp(ip, I[k][order], Vr[order]) / zs]
                      if np.isfinite(ip) else [])
        if pts_n is not None:
            im = ic_of(-I[k], -V[k], method, state["thr"], sm, win, 0, bg_sub)
            mk_n.set_data([-im / v.f_scale] if np.isfinite(im) else [],
                          [np.interp(-im, I[k][order], Vr[order]) / zs] if np.isfinite(im) else [])
        sel.set_xdata([S[k], S[k]])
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
            ax3.set_title(f"斜率法檢查 @ {S[k]:+.4g}：Ic+ = {fmt_current(ip)}", fontsize=8)
        else:
            warn = ""
            if bg is not None and np.isfinite(bg[2]) and abs(bg[0]) * bg[2] >= 0.5 * state["thr"]:
                warn = "　⚠ 背景電阻：門檻被綠線爬過去（×），不是切換"
            ax3.set_title(f"門檻檢查 @ {S[k]:+.4g}：|V − V(0)| = {state['thr'] * 1e3:.3g} mV{warn}"
                          + ("（已扣背景 V − R·I）" if bg_sub else ""), fontsize=8)
        if bg_line.get_label() != "_nolegend_" and len(bg_line.get_xdata()):
            ax3.legend(handles=[bg_line], fontsize=7, loc="upper left")
        elif ax3.get_legend() is not None:
            ax3.get_legend().remove()

    def recompute():
        t = state["thr"]
        ip, im = ic_rows(I, V, method, t, sm, pts_n is not None, win, 0, bg_sub)
        pts_p.set_ydata(ip / v.f_scale)
        ln_p.set_ydata(ip[o] / cs)
        if pts_n is not None:
            pts_n.set_ydata(-im / v.f_scale)
            if ln_n is not None:
                ln_n.set_ydata(im[o] / cs)

    draw_row()

    def on_mouse(event):
        name = event.name
        if name == "button_press_event" and event.button == 1:
            if event.inaxes is ax and event.xdata is not None:
                state["k"] = int(np.argmin(np.abs(S - event.xdata)))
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
                req({"thr": f"{state['thr'] * 1e3:.4g}"}, f"切換門檻改成 {state['thr'] * 1e3:.4g} mV（Ctrl+Z 復原）")

    on_mouse.full_events = True
    on_mouse.request_params = None
    return on_mouse
