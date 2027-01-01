"""色圖：量測值與微分的 2D 色圖，左鍵點色圖在右邊加切線。適用任何 2D 資料（磁場、閘極電壓、溫度…）。

B₀ 平移相關的參數只對磁場資料顯示（P(..., conditions=("field",))）。"""
import numpy as np

from ..core import bothsides as BH
from ..core.measurement import plain
from ..core.registry import P, Result, analysis
from ._common import (cmap_param, RANGES, CUT_HINT, X0_PARAM_LABEL, D_AXES, D_AXES_OLD, D_ORDERS, load_view, derivative_view,
                      color_limits, map_with_cut, gate_x_params, gate_arrays, convert_view, gate_cards,
                      bg_sub_param, bg_on, shift_actions, shift_tag, B0_SECTION, cross_param, b0_status, log_after, noise_floor,
                      side_param, side_of, side_mask, side_lim)

COMMON = [
    P("shift", "以切換電流最大處為慢軸原點（B₀）", False, raw=False, tag="B − B₀", conditions=("field",), section=B0_SECTION, tip="磁場只掃一邊（例如 0 → 1 mT，沒有跨過 0）時找不出對稱中心，會自動不平移，0 在最左邊"),
    P("b0_thr", "B₀ 判斷門檻（mV，0 = 自動）", 0.0, conditions=("field",), section=B0_SECTION,
      active=lambda p: p.get("shift") and not str(p.get("x0", "")).strip(), needs="上面勾了自動找 B₀、X 軸平移空白"),
    P("x0", X0_PARAM_LABEL, "", raw="", tag="X − {v}", section=B0_SECTION, tip="例如填 7.8 → X 軸變成 B − 7.8 mT；閘極資料也可以用"),
    cross_param(),
    *gate_x_params(),
    P("range", "色階範圍", RANGES[0], RANGES, section="色階"),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    P("cut", "顯示切線面板", True, section="右邊的切線"),
    P("aux_b0line", "在 B₀ 畫虛線（平移後在 0；只掃一邊時畫建議的 B₀）", False, conditions=("field",), section=B0_SECTION, aux=True, shared=True,
      active=lambda p: p.get("shift") or str(p.get("x0", "")).strip(), needs="有平移（勾 B₀ 或填 X 軸平移）"),
    P("aux_ic", "加畫：Ic 的線、每一個 peak", False, conditions=("field",), section="右邊的切線", aux=True, shared=True,
      tip="把軟體判讀到的 Ic 畫在色圖上，選取的那條切線也標出是幾 μA。青色 = 第一個（最先跳的，很小的峰也算）；藍色 = 第二個（主要跳上去的），前面先有小峰的磁場才有。"
          "上面還有別的 peak（第二個、第三個…）也各畫一條，文字結果寫一共幾個、各在多少電流、隨不隨磁場動；只認一下子跳上去的，慢慢隆起的寬峰不算。"
          "很小的峰：前後三個磁場、一半以上在差不多的電流也有才算，只有自己有的是跳點"),
    P("cut_marks", "色圖上標出切線位置", True, active=lambda p: p.get("cut"), needs="勾「顯示切線面板」",
      section="右邊的切線"),
    P("first_cut", "一開始先畫一條切線（磁場在 B = 0；勾了 B₀ 在 B₀；其他在中間）", True, active=lambda p: p.get("cut"),
      needs="勾「顯示切線面板」", section="右邊的切線"),
    P("fast_sym", "Y 軸以 0 為中心對稱", False, tip="電流掃描 ±範圍不對稱時，讓色圖上下對稱"),
    P("swap", "⇄ 交換 X / Y 軸（掃描軸放 X、慢軸放 Y）", False,
      tip="例如磁場 × 電流的色圖變成電流在 X 軸、磁場在 Y 軸；點色圖加的切線變成「固定電流、沿磁場」的曲線。"
          "依資料庫記住（像 plottr 的 Dimension assignment）"),
    P("offset", "右邊切線每條之間的間距（Y 軸單位）", 0.0,
      tip="右邊切線圖有好幾條時，每條往上移多少；0 + 自動等距 = 自動算出剛好不重疊的間距",
      active=lambda p: p.get("cut"), needs="勾「顯示切線面板」", section="右邊的切線"),
    P("stack_auto", "右邊切線自動等距（剛好不重疊）", True,
      active=lambda p: p.get("cut") and not float(p.get("offset") or 0), needs="勾「顯示切線面板」且間距是 0",
      section="右邊的切線"),
    P("curve_offsets", "右邊切線逐條平移（逗號分開，依加入順序；空白 = 等距）", "",
      active=lambda p: p.get("cut"), needs="勾「顯示切線面板」", section="右邊的切線"),
    bg_sub_param(b0=True),               # 放最後（進階設定）；不準可以右鍵隱藏
]


def _swap(p, S, F, Z, s_label, f_label):
    """「⇄ 交換 X / Y 軸」：資料轉置、軸名稱對調（點色圖的切線就變成沿原本的慢軸）。回傳 (S, F, Z, s_label, f_label, 有沒有換)。"""
    if not p.get("swap"):
        return S, F, Z, s_label, f_label, False
    return (np.asarray(F).T.copy(), np.asarray(S).T.copy(), np.asarray(Z).T.copy(), f_label, s_label, True)


def _mark_last(fig, S, swapped=False):
    """記下最後一條掃描（量測中最新量到的）在色圖上的位置；介面在正在量的那筆畫一條細線（app._update_live_badge）。"""
    try:
        last = float(np.asarray(S, float)[-1, 0])
        if fig.axes and np.isfinite(last):
            fig.axes[0]._lta_last_scan = ("h" if swapped else "v", last)
    except (IndexError, TypeError, ValueError):
        pass


def _ic(it, v, p, swapped):
    """「＋ 加畫：Ic 的線」→ (線, 每條掃描的標籤, 幾行字)；沒有勾 → 都是空的。"""
    if not p.get("aux_ic"):
        return [], None, []
    from ._small import on_map
    lines, tags, say = on_map(it, v)
    return lines, None if swapped else tags, say


MORE = ("#4ade80", "#e879f9", "#a3e635", "#fb923c")                  # 第三條以後


def _ic_draw(fig, lines, swapped):
    from ._small import BLUE, tell
    for x, y, k in lines if fig.axes else ():                              # 第一個 Ic（只有一種的時候就是它）、第二個 Ic、別的 peak（v2.224.0）
        o = np.argsort(x, kind="stable") if k > 2 else slice(None)
        fig.axes[0].plot(*((y[o], x[o]) if swapped else (x[o], y[o])), "-", color=MORE[k % len(MORE)] if k > 2 else BLUE if k == 2 else "#22d3ee", lw=1.7 if k == 2 else 1.4, gid="nohover", label="_nolegend_")
    if lines and fig.axes:
        tell(fig.axes[0], [w for w in lines if w[2] < 3], swapped)


def _suggest(v):
    """只掃一邊、沒有平移：色圖上用虛線標出建議的 B₀（切換電流最大的位置）。"""
    return v.b0_suggest if getattr(v, "shift_state", "") == "one_sided" else None


def _stack(p):
    return dict(step=float(p.get("offset") or 0.0), auto=bool(p.get("stack_auto")), manual=p.get("curve_offsets", ""))


GROUP = "看圖"


def _trace_action(v):
    """磁場的 I→V 色圖：一鍵把隨磁場變的 Ic 描出來（只掃一邊的會自動找另一邊那一張；v2.165.0）。"""
    from ..core.measurement import is_field
    m = v.m
    if m.mode != "current_bias" or m.fast.unit != "A" or not is_field(m.slow.name, m.slow.unit):
        return []
    from .ic_trace import TURNS, open_pair, open_turns
    return [(TURNS, open_turns), ("描出 Ic，正負疊在一起", open_pair)]


def _sym_ylim(fig, p, swapped=False):
    if p.get("fast_sym") and fig.axes:          # 交換 X / Y 之後掃描軸（快軸）在 X 軸
        ax = fig.axes[0]
        lo, hi = ax.get_xlim() if swapped else ax.get_ylim()
        m = max(abs(lo), abs(hi))
        ax.set_xlim(-m, m) if swapped else ax.set_ylim(-m, m)


def _zero_cut(v, swapped):
    """沒勾 B₀ 的磁場資料：第一條切線畫在 B = 0（使用者 2026-12-23；範圍沒有包含 0 就照舊畫在中間）。"""
    from ..core.measurement import is_field
    try:
        return (not swapped) and is_field(v.m.slow.name, v.m.slow.unit)
    except AttributeError:
        return False


@analysis("2D", "色圖（量測值）+ 點擊切線", group=GROUP, icon="▦", order=10, multi=False, halves=True,
          params=[cmap_param("magma"), *COMMON, side_param()],
          help="左鍵點色圖 → 右邊加一條該位置的切線；在切線上按右鍵刪除那一條，空白處按右鍵全部清除。0→+I、0→−I 兩筆一起選會拼成一張。")
def value_map(fig, items, p):
    it = BH.one(items)
    v = convert_view(load_view(it, p["shift"], p["b0_thr"], p.get("x0"), bg=bg_on(p), cross=p.get("cross_pct")), p, it.info.exp_name)
    show, side_text, side_act = side_of(p, it, v)
    S, F, Z, sl, fl, sw = _swap(p, v.S, v.F, side_mask(v.F, v.Z, show), v.s_label, v.f_label)
    ics, tags, ic_say = _ic(it, v, p, sw)
    on_click = map_with_cut(fig, S, F, Z, (sl, fl, v.z_label), p["cmap"],
                            color_limits(Z, p["range"], p["vmin"], p["vmax"]), p["cut"],
                            title=f"run {it.run_id}{shift_tag(v)}" + ("（X、Y 對調）" if sw else ""),
                            origin_line=bool(v.origin) and not sw,
                            cut_title=f"{v.m.z.sym}–{(v.m.slow if sw else v.m.fast).sym}", show_origin=p.get("aux_b0line", False),
                            cut_marks=p["cut_marks"], first_cut=p["first_cut"], stack=_stack(p),
                            suggest=None if sw else _suggest(v), zero_cut=_zero_cut(v, sw), peaks=tags)
    _ic_draw(fig, ics, sw)
    _mark_last(fig, v.S, sw)
    _sym_ylim(fig, p, sw)
    if fig.axes:
        side_lim(fig.axes[0], show, sw)
    text = "\n".join([f"run {it.run_id}  {it.info.mode_short}：{grid_line(v.S, v.F, v.s_label, v.f_label)}", *ic_say, v.note])
    if side_text:
        text += "\n" + side_text
    return Result(text=text, on_click=on_click, hint=CUT_HINT if on_click else "",
                  curves=getattr(on_click, "curve_info", None), cards=gate_cards(v, p), actions=side_act + shift_actions(v) + _trace_action(v),
                  section_status=b0_status(v))


DERIV_TAIL = [
    P("log", "色階用 log10", False),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", shared="微分前平滑",
      tip="雜訊大時填 5、7、9…、15（沿微分的方向）。往上跳的那一步、窄的峰不會變寬；要和 notebook 的 smooth=15 一模一樣（整條都抹）：「處理 › 詳細…」的平滑選 Savitzky–Golay"),
    P("edge_skip", "去掉每條掃描頭尾的點數", 0,
      tip="掃描起點、終點常有很大的假微分（例如 ±150 nA 處的尖峰），填 2–3 可去掉"),
    side_param(),
]


def grid_line(S, F, s_label, f_label):
    """文字結果的一行：幾條 × 一條幾點、兩個軸各自的範圍和每步（v2.151.0；量測中看得到已經量到哪裡）。"""
    S, F = np.asarray(S, float), np.asarray(F, float)
    if S.ndim != 2 or S.size == 0:
        return ""

    def one(v, label):
        v = v[np.isfinite(v)]
        if not len(v):
            return ""
        name, _, unit = plain(label).partition(" (")
        unit = unit.rstrip(")")
        st = np.abs(np.diff(v))
        st = st[st > 0]
        step = f"，每步 {np.median(st):.3g} {unit}".rstrip() if len(st) else ""
        return f"{name} {v.min():.4g} ~ {v.max():.4g} {unit}".rstrip() + step
    with np.errstate(all="ignore"):
        slow = np.nanmedian(S, axis=1) if S.shape[1] else np.array([])
    parts = [x for x in (one(slow, s_label), one(F[0], f_label)) if x]
    return f"{S.shape[0]} 條 × {S.shape[1]} 點　" + "；".join(parts)


def _deriv_map(fig, items, p, axis, order):
    it = BH.one(items)
    v = load_view(it, p.get("shift", False), p.get("b0_thr", 0), p.get("x0"), bg=bg_on(p),
                  cross=p.get("cross_pct"))
    S, F, D, dlabel, _ = derivative_view(v, p.get("smooth", 0), p.get("edge_skip", 0), axis, order)
    S, F, s_label, f_label, gnote = gate_arrays(v, S, F, p.get("gate_x"), bool(p.get("gate_other")),
                                                it.info.exp_name)                  # 先微分（對 V_g）再換軸
    show, side_text, side_act = side_of(p, it, v)
    D = side_mask(F, D, show)
    grid = grid_line(S, F, s_label, f_label)
    S_last = np.asarray(S)
    S, F, D, s_label, f_label, sw = _swap(p, S, F, D, s_label, f_label)
    ax_r = D_AXES_OLD.get(axis, axis)
    signed = order == D_ORDERS[1] or axis == "gate" or ax_r in ("slow", D_AXES[1])   # 會有正負號的微分
    under, raw, s3 = None, D, None
    ics, tags, ic_say = _ic(it, v, p, sw) if axis != "gate" else ([], None, [])
    if p["log"]:                                         # 微分完才取 log；二次微分、沿慢軸的微分有正負號 → 取絕對值
        D, dlabel, under = log_after(D, dlabel, signed)
    vlim = color_limits(D, p["range"], p["vmin"], p["vmax"])
    if under is not None and not signed and p["range"] == RANGES[0]:
        vlim, s3 = noise_floor(raw, vlim)
    on_click = map_with_cut(fig, S, F, D, (s_label, f_label, dlabel), p["cmap"], vlim, p["cut"],
                            title=f"run {it.run_id}{shift_tag(v)}" + ("（X、Y 對調）" if sw else ""),
                            origin_line=bool(v.origin) and not sw, cut_title=dlabel.split(" (")[0],
                            show_origin=p.get("aux_b0line", False), cut_marks=p["cut_marks"],
                            first_cut=p["first_cut"], stack=_stack(p), suggest=None if sw else _suggest(v),
                            zero_cut=_zero_cut(v, sw), under=under, peaks=tags)
    _ic_draw(fig, ics, sw)
    _mark_last(fig, S_last, sw)
    _sym_ylim(fig, p, sw)
    if fig.axes:
        side_lim(fig.axes[0], show, sw)
    low = f"{int(under.sum())} 格的微分 ≤ 0（雜訊）取不了 log：色圖塗成最低的顏色、切線上空著" \
        if under is not None and under.any() else ""
    if s3:
        low += f"\n色階下限 = 雜訊的 3σ（{s3:.3g} {dlabel.rsplit('[', 1)[-1].split(']')[0]}），比這個小的都塗成最低的顏色；要看全部：色階範圍選「{RANGES[1]}」"
    note = "\n".join(x for x in (*ic_say, side_text, grid, v.note, gnote, low) if x)
    return Result(text=f"run {it.run_id}  {it.info.mode_short}：{plain(dlabel.split(' (')[0])}\n{note}",
                  on_click=on_click, curves=getattr(on_click, "curve_info", None),
                  hint=CUT_HINT if on_click else "", cards=gate_cards(v, p), actions=side_act + shift_actions(v) + _trace_action(v),
                  section_status=b0_status(v))


@analysis("2D", "色圖（微分 dZ/dF）+ 點擊切線", group=GROUP, icon="∂", order=20, multi=False, halves=True,
          titles={"4": "色圖（微分 dV/dI · d²V/dI²）+ 點擊切線", "2": "色圖（微分 dI/dV · d²I/dV²）+ 點擊切線"},
          params=[cmap_param("hot"), *COMMON,
                  P("d_axis", "微分方向", D_AXES[0], D_AXES, renamed=D_AXES_OLD,
                    tip="沿快軸 = 每條掃描自己微分（4 點 dV/dI、2 點 dI/dV）；沿慢軸 = 相鄰兩條掃描相減"
                        "（磁場的 dV/dB）；閘極的微分用「閘極微分」功能比較方便"),
                  P("d_order", "微分次數", D_ORDERS[0], D_ORDERS,
                    tip="二次微分（d²V/dI²、d²I/dV²）讓台階、轉折變成尖峰，比較好用肉眼找；雜訊會放大，建議搭配平滑"),
                  *DERIV_TAIL],
          help="沿快軸微分：4 點（給 I 量 V）是 dV/dI、2 點（給 V 量 I）是 dI/dV；可選二次微分或沿慢軸。左鍵點色圖加切線。0→+I、0→−I 兩筆一起選會拼成一張。")
def derivative_map(fig, items, p):
    return _deriv_map(fig, items, p, p.get("d_axis", D_AXES[0]), p.get("d_order", D_ORDERS[0]))


@analysis("2D", "閘極微分 dZ/dV_g（色圖 + 切線）", group=GROUP, icon="∂g", order=25, multi=False,
          conditions=("gate", "dualgate"),
          titles={"4": "閘極微分 dV/dV_g · d²V/dV_g²（色圖 + 切線）",
                  "2": "閘極微分 dI/dV_g · d²I/dV_g²（色圖 + 切線）"},
          params=[cmap_param("RdBu_r"), *[q for q in COMMON if q.conditions != ("field",)],
                  P("d_order", "微分次數", D_ORDERS[0], D_ORDERS,
                    tip="一次 = dI/dV_g（跨導，閘極調控有多強）；二次 = d²I/dV_g²（閘極曲線的轉折、台階變成尖峰）"),
                  *DERIV_TAIL],
          help="對閘極電壓微分（自動找出哪一軸是閘極，快軸、慢軸都可以）：2 點 FET 的 dI/dV_g、d²I/dV_g²。"
               "左鍵點色圖加切線。")
def gate_derivative_map(fig, items, p):
    return _deriv_map(fig, items, p, "gate", p.get("d_order", D_ORDERS[0]))
