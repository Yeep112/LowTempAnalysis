"""色圖：量測值與微分的 2D 色圖，左鍵點色圖在右邊加切線。適用任何 2D 資料（磁場、閘極電壓、溫度…）。

B₀ 平移相關的參數只對磁場資料顯示（P(..., conditions=("field",))）。"""
import numpy as np

from ..core.measurement import plain
from ..core.registry import P, Result, analysis
from ._common import (CMAPS, RANGES, CUT_HINT, X0_PARAM_LABEL, D_AXES, D_ORDERS, load_view, derivative_view,
                      color_limits, map_with_cut)

COMMON = [
    P("shift", "以切換電流最大處為慢軸原點（B₀）", True, conditions=("field",)),
    P("b0_thr", "B₀ 判斷門檻 (mV)", 0.5, conditions=("field",)),
    P("x0", X0_PARAM_LABEL, "", tip="例如填 7.8 → X 軸變成 B − 7.8 mT；閘極資料也可以用"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0),
    P("vmax", "手動上限", 1.0),
    P("cut", "顯示切線面板", True),
    P("origin_line", "平移後在 0 畫虛線（B₀ 位置）", True, conditions=("field",)),
    P("cut_marks", "色圖上標出切線位置", True),
    P("first_cut", "一開始先畫一條切線（磁場在 B₀，其他在中間）", True),
    P("fast_sym", "Y 軸以 0 為中心對稱", False, tip="電流掃描 ±範圍不對稱時，讓色圖上下對稱"),
    P("offset", "右邊切線每條之間的間距（Y 軸單位）", 0.0,
      tip="右邊切線圖有好幾條時，每條往上移多少；0 + 自動等距 = 自動算出剛好不重疊的間距"),
    P("stack_auto", "右邊切線自動等距（剛好不重疊）", True),
    P("curve_offsets", "右邊切線逐條平移（逗號分開，依加入順序；空白 = 等距）", ""),
]


def _stack(p):
    return dict(step=float(p.get("offset") or 0.0), auto=bool(p.get("stack_auto")), manual=p.get("curve_offsets", ""))


GROUP = "常用"


def _sym_ylim(fig, p):
    if p.get("fast_sym") and fig.axes:
        ax = fig.axes[0]
        lo, hi = ax.get_ylim()
        m = max(abs(lo), abs(hi))
        ax.set_ylim(-m, m)


@analysis("2D", "色圖（量測值）+ 點擊切線", group=GROUP, icon="▦", order=10, multi=False,
          params=[P("cmap", "色盤", "magma", CMAPS), *COMMON],
          help="左鍵點色圖 → 右邊加一條該位置的切線；在切線上按右鍵刪除那一條，空白處按右鍵全部清除。")
def value_map(fig, items, p):
    it = items[0]
    v = load_view(it, p["shift"], p["b0_thr"], p.get("x0"))
    on_click = map_with_cut(fig, v.S, v.F, v.Z, (v.s_label, v.f_label, v.z_label), p["cmap"],
                            color_limits(v.Z, p["range"], p["vmin"], p["vmax"]), p["cut"],
                            title=f"run {it.run_id}", origin_line=bool(v.origin),
                            cut_title=f"{v.m.z.sym}–{v.m.fast.sym}", show_origin=p["origin_line"],
                            cut_marks=p["cut_marks"], first_cut=p["first_cut"], stack=_stack(p))
    _sym_ylim(fig, p)
    text = (f"run {it.run_id}  {it.info.mode_short}：{v.S.shape[0]} × {v.S.shape[1]} 點，"
            f"{plain(v.s_label)} {v.s_axis.min():.4g} ~ {v.s_axis.max():.4g}\n{v.note}")
    return Result(text=text, on_click=on_click, hint=CUT_HINT if on_click else "",
                  curves=getattr(on_click, "curve_info", None))


@analysis("2D", "色圖（微分 dZ/dF）+ 點擊切線", group=GROUP, icon="∂", order=20, multi=False,
          params=[P("cmap", "色盤", "hot", CMAPS), *COMMON,
                  P("d_axis", "微分方向", D_AXES[0], D_AXES,
                    tip="沿快軸 = 每條掃描自己微分（dV/dI）；沿慢軸 = 相鄰兩條掃描相減（閘極 map 的 dI/dV_g、磁場的 dV/dB）"),
                  P("d_order", "微分次數", D_ORDERS[0], D_ORDERS,
                    tip="二次微分（例如 d²I/dV_g²）讓台階、轉折變成尖峰，比較好用肉眼找；雜訊會放大，建議搭配平滑"),
                  P("log", "色階用 log10", False),
                  P("smooth", "微分前平滑（點數，0 = 不平滑）", 0,
                    tip="雜訊大時填 5、7、9…（Savitzky–Golay，沿電流方向）"),
                  P("edge_skip", "去掉每條掃描頭尾的點數", 0,
                    tip="掃描起點、終點常有很大的假微分（例如 ±150 nA 處的尖峰），填 2–3 可去掉"),
                  P("positive_only", "只用正電流（I > 0；色階也只看正電流）", False,
                    tip="等同 notebook 的 log10 dV/dI positive I；Y 軸從 0 開始")],
          help="沿快軸（例如 dV/dI）或慢軸（例如 dI/dV_g）微分，可選二次微分。左鍵點色圖加切線。")
def derivative_map(fig, items, p):
    it = items[0]
    v = load_view(it, p["shift"], p["b0_thr"], p.get("x0"))
    S, F, D, dlabel, _ = derivative_view(v, p.get("smooth", 0), p.get("edge_skip", 0),
                                         p.get("d_axis", D_AXES[0]), p.get("d_order", D_ORDERS[0]))
    if p.get("positive_only"):
        D = np.where(F > 0, D, np.nan)
    if p["log"]:
        signed = p.get("d_order") == D_ORDERS[1] or p.get("d_axis") == D_AXES[1]   # 會有正負號 → 取絕對值
        with np.errstate(divide="ignore", invalid="ignore"):
            D = np.log10(np.where(np.abs(D) > 0, np.abs(D), np.nan) if signed else np.where(D > 0, D, np.nan))
        name, _, unit = dlabel.partition(" (")
        name = f"|{name}|" if signed else name
        dlabel = f"log$_{{10}}$({name} [{unit.rstrip(')')}])" if unit else f"log$_{{10}}$({dlabel})"
    on_click = map_with_cut(fig, S, F, D, (v.s_label, v.f_label, dlabel), p["cmap"],
                            color_limits(D, p["range"], p["vmin"], p["vmax"]), p["cut"],
                            title=f"run {it.run_id}", origin_line=bool(v.origin), cut_title=dlabel.split(" (")[0],
                            show_origin=p["origin_line"], cut_marks=p["cut_marks"], first_cut=p["first_cut"],
                            stack=_stack(p))
    _sym_ylim(fig, p)
    if p.get("positive_only") and fig.axes:
        fig.axes[0].set_ylim(bottom=0)
    return Result(text=f"run {it.run_id}  {it.info.mode_short}\n{v.note}", on_click=on_click,
                  curves=getattr(on_click, "curve_info", None),
                  hint=CUT_HINT if on_click else "")
