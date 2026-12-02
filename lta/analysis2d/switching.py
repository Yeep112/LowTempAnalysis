"""切換電流 vs 磁場：每個磁場從 I=0 往外走，|V − V(0)| 超過門檻前的電流。
（閘極電壓的版本在 gate.py：「Ic vs Vg（切換電流）」，兩者 family="switching"。）"""
import numpy as np

from ..core.registry import P, Result, analysis
from ._common import (X0_PARAM_LABEL, CMAPS, RANGES, load_view, add_map, color_limits, switching_current, diode_axis,
                      fraunhofer_fit, fraunhofer_report, to_float)
from ..core.measurement import is_field

FIT_ON = ["Ic+", "|Ic−|", "(Ic+ + |Ic−|) / 2"]


@analysis("2D", "切換電流 Ic vs B（磁場）", store="切換電流 Ic vs 慢軸", group="進階 · 磁場", icon="↯", order=100, multi=False,
          modes=("current_bias",), conditions=("field",), family="switching", params=[
    P("thr", "切換門檻 |V − V(0)| (mV)", 0.5),
    P("shift", "以切換電流最大處為慢軸原點（B₀）", True),
    P("x0", X0_PARAM_LABEL, ""),
    P("negative", "也算負向 Ic−", True),
    P("diode", "右軸畫 ΔIc = Ic+ − |Ic−|（二極體效應）", True, active=lambda p: p.get("negative"),
      needs="勾「也算負向 Ic−」", tip="非互易的超導（超導二極體）：正、負方向的切換電流不一樣大"),
    P("check", "右下加畫「門檻檢查」（點色圖選位置，拖曳門檻線重算）", True,
      tip="某一個慢軸位置的 V–I：虛線 = V(0) ± 門檻，點 = 判斷出來的切換電流；拖曳虛線直接改門檻"),
    P("fraun", "Fraunhofer sinc 擬合（ΔB、有效面積、磁通聚集因子）", True,
      tip="Ic(B) = Ic₀·|sin(π(B − B₀)/ΔB) / (π(B − B₀)/ΔB)|；B₀、Ic₀、ΔB 都是自由參數。"
          "Shift + 拖曳右上的 Ic 圖可以只擬合一段（例如中央幾個 lobe）"),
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
    v = load_view(it, p["shift"], p["thr"], p.get("x0"))
    m = v.m
    I, V = m.fast.values, m.z.values                       # SI
    thr = p["thr"] * 1e-3
    Icp = np.array([switching_current(I[k], V[k], thr) for k in range(len(I))])
    Icn = (np.array([switching_current(-I[k], -V[k], thr) for k in range(len(I))])
           if p["negative"] else np.full(len(I), np.nan))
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
    ln_p, = ax2.plot(S[o], Icp[o] / 1e-6, "o-", ms=3, label="Ic+")
    ln_n = None
    if p["negative"]:
        ln_n, = ax2.plot(S[o], Icn[o] / 1e-6, "s-", ms=3, label="|Ic−|")
    ax2.set_xlabel(v.s_label)
    ax2.set_ylabel("Ic (μA)")
    ax2.legend(fontsize=8)
    extra = []
    if p["negative"] and p.get("diode", True):
        extra = diode_axis(ax2, S, Icp, Icn, 1e-6, "μA")
    on_click = None
    if ax3 is not None:
        on_click = _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, (pts_p, pts_n, ln_p, ln_n, o))
    lines = [v.note] if v.note else []
    if np.isfinite(Icp).any():
        k = int(np.nanargmax(Icp))
        lines.append(f"Ic+ 最大 {Icp[k] / 1e-6:.1f} μA @ {v.s_label} = {S[k]:+.4g}")
    if p["negative"] and np.isfinite(Icn).any():
        k = int(np.nanargmax(Icn))
        lines.append(f"|Ic−| 最大 {Icn[k] / 1e-6:.1f} μA @ {v.s_label} = {S[k]:+.4g}")
    lines += extra
    cards = []
    if np.isfinite(Icp).any():
        cards.append(("Ic+ 最大", f"{np.nanmax(Icp) / 1e-6:.4g} μA"))
    if p["negative"] and np.isfinite(Icn).any():
        cards.append(("|Ic−| 最大", f"{np.nanmax(Icn) / 1e-6:.4g} μA"))
    export = {"Ic": ([v.s_label, "Ic+ (uA)", "|Ic-| (uA)"], [[s, a / 1e-6, b / 1e-6] for s, a, b in zip(S, Icp, Icn)])}
    hint = "右下門檻檢查：點色圖換位置 · 拖曳虛線（門檻）重算全部的 Ic，放開後存成參數" if on_click else ""
    span = None
    if p.get("fraun"):
        fl, fc, span = _fraunhofer(ax2, v, S, Icp, Icn, p, export)
        lines += [""] + fl
        cards = cards[:1] + fc
        hint = ("Shift + 拖曳右上的 Ic 圖：只擬合那一段（Shift + 右鍵清除）· " + hint) if span else hint
    return Result(text="\n".join(lines), on_click=on_click, hint=hint, export=export, cards=cards, span=span)


def _fraunhofer(ax2, v, S, Icp, Icn, p, export):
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
    ax2.plot(xx, f["func"](xx) / 1e-6, "--", color="0.15", lw=1.3, gid="nohover",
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


def _threshold_check(fig, ax, ax3, v, I, V, S, Icp, Icn, thr, p, arts):
    """右下：某一列的 V–I，虛線 = V(0) ± 門檻；拖曳虛線改門檻（即時重算全部的 Ic），點色圖換列。"""
    pts_p, pts_n, ln_p, ln_n, o = arts
    state = {"k": int(np.nanargmax(Icp)) if np.isfinite(Icp).any() else len(S) // 2, "thr": thr, "drag": False}
    zs = v.z_scale

    def V0_of(k):
        Ik, Vk = I[k], V[k]
        ok = np.isfinite(Ik) & np.isfinite(Vk)
        return float(Vk[ok][np.argmin(np.abs(Ik[ok]))]) if ok.any() else 0.0

    curve, = ax3.plot([], [], "-", color="0.25", lw=1.1)
    up = ax3.axhline(0, color="C1", ls="--", lw=1.4, gid="nohover")
    dn = ax3.axhline(0, color="C1", ls="--", lw=1.4, gid="nohover")
    mk_p, = ax3.plot([], [], "o", color="cyan", mec="k", ms=7, gid="nohover")
    mk_n, = ax3.plot([], [], "o", color="lime", mec="k", ms=7, gid="nohover")
    sel = ax.axvline(S[state["k"]], color="white", lw=1, ls=":", gid="nohover")
    ax3.set_xlabel(v.f_label)
    ax3.set_ylabel(v.z_label)

    def draw_row():
        k = state["k"]
        V0 = V0_of(k)
        order = np.argsort(I[k])
        curve.set_data(I[k][order] / v.f_scale, V[k][order] / zs)
        up.set_ydata([(V0 + state["thr"]) / zs] * 2)
        dn.set_ydata([(V0 - state["thr"]) / zs] * 2)
        ip = switching_current(I[k], V[k], state["thr"])
        mk_p.set_data([ip / v.f_scale] if np.isfinite(ip) else [], [np.interp(ip, I[k][order], V[k][order]) / zs]
                      if np.isfinite(ip) else [])
        if pts_n is not None:
            im = switching_current(-I[k], -V[k], state["thr"])
            mk_n.set_data([-im / v.f_scale] if np.isfinite(im) else [],
                          [np.interp(-im, I[k][order], V[k][order]) / zs] if np.isfinite(im) else [])
        sel.set_xdata([S[k], S[k]])
        ax3.relim()
        ax3.autoscale_view()
        ax3.set_title(f"門檻檢查 @ {S[k]:+.4g}：|V − V(0)| = {state['thr'] * 1e3:.3g} mV", fontsize=8)

    def recompute():
        t = state["thr"]
        ip = np.array([switching_current(I[k], V[k], t) for k in range(len(I))])
        pts_p.set_ydata(ip / v.f_scale)
        ln_p.set_ydata(ip[o] / 1e-6)
        if pts_n is not None:
            im = np.array([switching_current(-I[k], -V[k], t) for k in range(len(I))])
            pts_n.set_ydata(-im / v.f_scale)
            if ln_n is not None:
                ln_n.set_ydata(im[o] / 1e-6)

    draw_row()

    def on_mouse(event):
        name = event.name
        if name == "button_press_event" and event.button == 1:
            if event.inaxes is ax and event.xdata is not None:
                state["k"] = int(np.argmin(np.abs(S - event.xdata)))
                draw_row()
                event.canvas.draw_idle()
                return
            if event.inaxes is ax3 and event.ydata is not None:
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
