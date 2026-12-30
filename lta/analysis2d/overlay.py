"""指定位置的 IV / dV/dI 疊圖：在幾個慢軸位置（磁場、閘極電壓…）切出曲線疊在一起。

和 notebook「依磁場由 0 mT 排列至 −10 mT，找出特定磁場下的 dV/dI 對 I」一樣：
  · 位置可以混合寫：0, -0.2, -0.4, -0.6, -0.8, -1:-10:1（照輸入順序排列、畫圖例）
  · 每條往上平移：第一條平移 + 第 n 條再加 n × 每條平移（例如 50、100、150 … Ω）
  · 最遠距離（例如 0.5 mT）：最近的資料離目標太遠就略過；兩個目標選到同一列只畫一次
  · 圖例文字可自訂（{x} = 實際位置），顏色可以每條都不同，圖例可以放在圖外右側
"""
import numpy as np
from matplotlib import colormaps

from ..core.measurement import plain
from ..core.registry import P, Result, analysis, sections
from ..core import stacking
from ._common import (CMAPS, X0_PARAM_LABEL, derivative_view, load_view, to_float, gate_x_params, convert_view,
                      bg_sub_param, bg_on, shift_actions, B0_SECTION, cross_param, b0_status,
                      STACK_SECTION, STYLE_SECTION, side_param, side_of, side_lim)
from .cuts import parse_positions

COLOR_SETS = ["每條不同", "turbo", "viridis", "plasma", "coolwarm", "magma"]
SHOWS = ["微分（4 點 dV/dI、2 點 dI/dV）", "原始曲線（IV / VI）", "原始曲線 + 微分"]
_OLD_SHOWS = {"dV/dI": SHOWS[0], "IV": SHOWS[1], "IV + dV/dI": SHOWS[2]}     # 舊版記住的值
ORDERS = ["照輸入順序", "由小到大", "由大到小"]


def pick_rows(S, targets, tol=None):
    """每個目標挑最近的一列。回傳 [(目標, 列, 實際位置)] 與說明文字。
    tol：離目標超過就略過；兩個目標選到同一列只留第一個。"""
    S = np.asarray(S, float)
    out, notes, used = [], [], {}
    for t in targets:
        d = np.abs(S - t)
        d[~np.isfinite(d)] = np.inf
        k = int(np.argmin(d))
        if not np.isfinite(d[k]):
            continue
        if tol is not None and d[k] > tol:
            notes.append(f"略過目標 {t:+.4g}：最近的資料是 {S[k]:+.4g}（超過 {tol:g}）")
            continue
        if k in used:
            notes.append(f"略過目標 {t:+.4g}：和目標 {used[k]:+.4g} 選到同一列資料")
            continue
        used[k] = t
        out.append((t, k, round(float(S[k]), 9) + 0.0))
    return out, notes


# 每條不同：前 10 色是 matplotlib 預設（tab10），再接 5 個深色（和 notebook 一樣），之後用 tab20b
_DISTINCT = [colormaps["tab10"](i) for i in range(10)] + ["#393b79", "#637939", "#8c6d31", "#843c39", "#7b4173"] \
    + [colormaps["tab20b"](i) for i in range(20)]


def _color(name, n, total):
    if name.startswith("每條不同"):
        return _DISTINCT[n % len(_DISTINCT)]
    return colormaps[name](n / max(total - 1, 1))


@analysis("2D", "指定位置的 IV / dV/dI 疊圖", group="看圖", icon="≋", order=40,
          multi=False, family="cuts", titles={"4": "指定位置的 IV / dV/dI 疊圖", "2": "指定位置的 VI / dI/dV 疊圖"},
          params=sections({"offset0": STACK_SECTION, "offset": STACK_SECTION, "stack_auto": STACK_SECTION, "curve_offsets": STACK_SECTION,
               "label_fmt": STYLE_SECTION, "colors": STYLE_SECTION, "legend_out": STYLE_SECTION}, [
    P("positions", "切線位置（慢軸單位，例如 mT；交換 X / Y 時是掃描軸，例如 μA）", "0, -0.2, -0.4, -0.6, -0.8, -1:-10:1",
      tip="逗號分開；起:終:間隔 可以混在裡面（例如 -1:-10:1 = −1、−2 … −10）"),
    P("swap", "⇄ 交換 X / Y：在掃描軸（例如電流）選位置，曲線對慢軸（例如磁場）", False,
      tip="例如固定幾個電流，畫 V 或 dV/dI 對磁場；dV/dI 照樣是對電流微分。依資料庫記住"),
    P("tol", "最遠距離（空白 = 一律用最近的資料）", "0.5", tip="最近的資料離目標超過這個距離就略過"),
    P("order", "排列順序（圖例與平移）", ORDERS[0], ORDERS),
    P("show", "顯示", SHOWS[0], SHOWS, renamed=_OLD_SHOWS),
    P("offset0", "整體平移（全部曲線一起移，Y 軸單位）", 0.0,
      tip="所有曲線一起往上移（曲線之間的距離不變）；要讓曲線分開請調通用設定的「疊圖平移」或用「✎ 逐條」"),
    P("offset", "每條之間的間距（Y 軸單位）", 0.0, tip="notebook 的例子：每條 +50 Ω → 0、50、100 …；0 = 自動等距"),
    P("stack_auto", "疊圖平移是 0 時自動等距（剛好不重疊）", True),
    P("curve_offsets", "逐條平移（逗號分開；空白 = 等距；可以用通用設定的「✎ 逐條」編輯）", ""),
    P("label_fmt", "圖例文字（{x} = 實際位置；空白 = 自動）", "", tip="例如 B = {x:g} mT"),
    P("colors", "顏色", COLOR_SETS[0], COLOR_SETS),
    P("legend_out", "圖例放在圖外右側", True),
    P("ylog", "Y 軸用 log10", False),
    side_param(),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", shared="微分前平滑"),
    P("edge_skip", "去掉每條掃描頭尾的點數", 0),
    P("shift", "以切換電流最大處為慢軸原點（B₀，磁場）", False, raw=False, tag="B − B₀", conditions=("field",), section=B0_SECTION, tip="磁場只掃一邊（例如 0 → 1 mT，沒有跨過 0）時找不出對稱中心，會自動不平移，0 在最左邊"),
    P("x0", X0_PARAM_LABEL, "", raw="", tag="X − {v}", section=B0_SECTION, tip="notebook 的例子：7.8（以 7.8 mT 為中心）"),
    cross_param(),
    *gate_x_params(),
    bg_sub_param(b0=True),
]), help="在指定的慢軸位置切出 dV/dI（或 IV），疊在一起比較；磁場、閘極資料都可以用。")
def position_overlay(fig, items, p):
    it = items[0]
    v = convert_view(load_view(it, p.get("shift", False), manual=p.get("x0"), bg=bg_on(p), cross=p.get("cross_pct")),
                     p, it.info.exp_name,
                     only_slow=True)
    show = _OLD_SHOWS.get(p["show"], p["show"])
    panels = {SHOWS[0]: ("d",), SHOWS[1]: ("iv",), SHOWS[2]: ("iv", "d")}.get(show, ("d",))
    need_d = "d" in panels
    if need_d:
        S_d, F_d, D, dlabel, _ = derivative_view(v, p["smooth"], p["edge_skip"])
    sw = bool(p.get("swap"))
    if sw:                       # ⇄ 位置選在掃描軸（例如電流），曲線對慢軸（例如磁場）；微分照樣是沿掃描軸
        S = np.nanmedian(np.asarray(v.F, float), axis=0)
        pos_label, x_label = v.f_label, v.s_label
        Fd_axis = np.nanmedian(np.asarray(F_d, float), axis=0) if need_d else None

        def cut(kind, k):
            if kind == "iv":
                return np.asarray(v.S)[:, k], np.asarray(v.Z)[:, k]
            kd = int(np.nanargmin(np.abs(Fd_axis - S[k])))
            return np.asarray(S_d)[:, kd], np.asarray(D)[:, kd]
    else:
        S = v.s_axis
        pos_label, x_label = v.s_label, v.f_label

        def cut(kind, k):
            return (v.F[k], v.Z[k]) if kind == "iv" else (F_d[k], D[k])
    show_side, side_text, side_act = ("both", "", []) if sw else side_of(p, it, v)
    on_side = lambda f_: np.ones(np.shape(f_), bool) if show_side == "both" else (f_ > 0 if show_side == "pos" else f_ < 0)      # noqa: E731
    targets = parse_positions(p["positions"])
    if not targets:
        raise ValueError("請在「切線位置」填至少一個數字")
    rows, notes = pick_rows(S, targets, to_float(p["tol"]))
    if not rows:
        raise ValueError("沒有任何目標位置找得到資料（可以把「最遠距離」放寬或留空）")
    if p["order"] == ORDERS[1]:
        rows.sort(key=lambda r: r[2])
    elif p["order"] == ORDERS[2]:
        rows.sort(key=lambda r: -r[2])
    axs = [fig.add_subplot(1, len(panels), k + 1) for k in range(len(panels))]
    sym, unit = plain(pos_label), ""
    if "(" in sym:
        sym, unit = sym[:sym.rfind("(")].strip(), sym[sym.rfind("(") + 1:].rstrip(")")
    fmt = str(p["label_fmt"]).strip()
    o0, o1 = float(p["offset0"]), float(p["offset"])
    main = panels[-1]                                   # 平移量依最後一張（主要那張）算
    ys_main = []
    for t, k, x in rows:
        f, z = cut(main, k)
        ok = np.isfinite(f) & np.isfinite(z) & on_side(f)
        ys_main.append(z[ok])
    offs, step_used = stacking.stack(ys_main, o0, o1, p.get("curve_offsets", ""), p.get("stack_auto", False))
    if len(panels) == 2:                                  # IV + dV/dI：IV 那張單位不同，另外自動等距
        ys_iv = [cut("iv", k)[1][np.isfinite(cut("iv", k)[1])] for _t, k, _x in rows]
        offs_iv, _ = stacking.stack(ys_iv, 0.0, 0.0 if (p.get("stack_auto") and not o1) else o1, "",
                                    p.get("stack_auto", False))
    else:
        offs_iv = offs
    labels_out, colors_out = [], []
    export = []
    for n, (t, k, x) in enumerate(rows):
        col = _color(p["colors"], n, len(rows))
        try:
            lab = fmt.format(x=x, t=t) if fmt else f"{sym} = {x:g} {unit}".strip()
        except (KeyError, IndexError, ValueError):
            lab = f"{x:g}"
        shift = offs[n]
        labels_out.append(lab)
        colors_out.append(col)
        for ax, kind in zip(axs, panels):
            sh = shift if kind == main else offs_iv[n]
            f, z = cut(kind, k)
            ok = np.isfinite(f) & np.isfinite(z)
            ok &= on_side(f)
            o = np.argsort(f[ok])
            ax.plot(f[ok][o], z[ok][o] + sh, color=col, lw=1.4, label=lab)
            if kind == panels[-1]:
                export += [[x, ff, zz, zz + shift] for ff, zz in zip(f[ok][o], z[ok][o])]
        notes.append(f"目標 {t:+.4g} → 實際 {x:+.4g} {unit}，平移 {shift:+g}")
    for ax, kind in zip(axs, panels):
        ax.set_xlabel(x_label)
        ylab = v.z_label if kind == "iv" else dlabel
        if any(offs) or any(offs_iv):
            name, _, u = ylab.partition(" (")
            ylab = f"{name} + shift ({u}" if u else f"{ylab} + shift"
        ax.set_ylabel(ylab)
        side_lim(ax, show_side, on_x=True)
        if p.get("ylog") and kind == "d":
            ax.set_yscale("log")
    leg_ax = axs[-1]
    if p["legend_out"]:
        leg_ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.02, 1), borderaxespad=0)
    else:
        leg_ax.legend(fontsize=8, ncol=2 if len(rows) > 12 else 1)
    axs[0].set_title(f"run {it.run_id}")
    lines = [f"run {it.run_id}：畫了 {len(rows)} 條"]
    if side_text:
        lines.append(side_text)
    if v.note:
        lines.append(v.note)
    lines += notes
    ylab = plain(dlabel if need_d else v.z_label)
    hint = ""
    if p.get("stack_auto") and not o1 and step_used and len(rows) > 1:
        hint = (f"自動等距：每條 {step_used:g}（曲線不重疊）。通用設定的「疊圖平移」可以改間距，"
                "「✎ 逐條」可以每條分別調")
    return Result(text="\n".join(lines), hint=hint, actions=side_act + shift_actions(v), section_status=b0_status(v),
                  curves=dict(key="curve_offsets", labels=labels_out, colors=colors_out, offsets=offs,
                              step=step_used if not o1 else o1, base=o0, raws=ys_main),
                  export={"curves": ([plain(pos_label), plain(x_label), ylab, ylab + " + shift"], export)})
