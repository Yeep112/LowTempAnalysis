"""磁場方向並排：同一個樣品的 B⊥、B∥x、B∥z（或 B∥y）幾筆色圖並排、同一個色階，直接比較不同方向的磁場。

哪個方向是 B⊥、哪兩個是 B∥ 由樣品的 holder 決定（平行板：y ⊥；垂直板：z ⊥；介面「樣品 holder」）。
排列：B⊥ 在最左邊，再來 B∥ 照 x、y、z；同一個方向好幾筆照 run 排。
右邊（v2.62.0）：點任一張色圖 → 同一個電流位置的切線一起畫（每個方向一條）；或同一個磁場的 V–I（dV/dI–I）、
每個方向的 Ic(B) 疊在一起。切線的位置可以直接打數字、按 ◀ ▶ 一格一格移（換參數重畫後還在）。
磁場軸（v2.62.0）：原本的磁場 / 每張同一個範圍 / (B − B₀) / B_c（各方向自己的臨界場，比形狀）。
每個方向的 B_c、B₀：文字結果、CSV（「方向的臨界場」）、結果檔、一鍵複製成表格。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import numpy as np

from ..core import evidence as EV
from ..core import gapless as GL
from ..core import measurement as M
from ..core.physics import point_noise
from ..core.registry import P, Result, analysis
from ._common import cmap_param, IC_METHODS, RANGES, add_map, color_limits, derivative_view, follow, log_after, ic_rows, load_view, origin_note

SHOWS = ["微分 dV/dI", "量測值 V"]
SCALES = ["同一個色階（直接比大小）", "每張自己的色階"]
AXES = ["原本的磁場", "每張同一個範圍", "(B − B₀) / B_c（各方向自己的臨界場）"]
RIGHTS = ["同一個電流的切線（點色圖換位置）", "Ic(B)（每個方向疊在一起）", "不要",
          "同一個磁場的切線（每個方向的 V–I 疊在一起）"]
CUT_I, CUT_B = RIGHTS[0], RIGHTS[3]
_LAST_CUT = {}          # 點色圖、◀ ▶ 移過的切線位置：換參數重畫後還在（key：選的 run、切法、磁場軸）
COLORS = ["C0", "C3", "C2", "C1", "C4", "C5"]


def _order_key(item_view):
    it, v = item_view
    ax = M.field_axis(v.m.slow.name)
    role = M.field_role(v.m.slow.name)
    return (0 if role == "perp" else 1 if role == "inplane" else 2, ax or "~", it.info.run_id)


def zero_bias_R(I, V, frac=0.1):
    """每一列（每個磁場）零偏壓附近（|I| < frac × 最大電流）的電阻 dV/dI（直線擬合的斜率）。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    out = np.full(I.shape[0], np.nan)
    for k in range(I.shape[0]):
        ok = np.isfinite(I[k]) & np.isfinite(V[k])
        if ok.sum() < 3:
            continue
        lim = frac * np.nanmax(np.abs(I[k][ok]))
        sel = ok & (np.abs(I[k]) <= lim)
        if sel.sum() < 3:
            sel = ok & (np.abs(I[k]) <= np.sort(np.abs(I[k][ok]))[min(4, ok.sum() - 1)])
        if sel.sum() >= 2 and np.ptp(I[k][sel]) > 0:
            out[k] = np.polyfit(I[k][sel], V[k][sel], 1)[0]
    return out


def _steps_up(R, I, V):
    """零偏壓電阻有沒有真的從超導（小）升到正常態（大）→ (低, 高)；沒有 → None（v2.205.0）。
    以前只要「高 > 低 × 1.5」就算：整段都超導時 R₀ 只有雜訊（有正有負），每次都成立，B_c 寫成 0.06～0.5 mT，正常的 Ic 也會被當成正常態拿掉。
    現在升的幅度要超過雜訊的 6 倍，而且至少是大電流電阻的兩成。R 照磁場排好。"""
    f = R[np.isfinite(R)]
    if f.size < 3:
        return None
    lo, hi = np.percentile(f, 5), np.percentile(f, 95)
    if not hi > lo * 1.5 + 1e-15:
        return None
    noise = point_noise(f) if f.size >= 5 else 0.0
    if f.size >= 9 and hi - lo < 6 * noise:
        return None
    out = np.abs(zero_bias_R(*_outer(I, V), frac=1.1))
    big = float(np.nanmedian(out)) if np.isfinite(out).any() else 0.0
    return None if hi - lo < 0.2 * big else (float(lo), float(hi))


def _outer(I, V, frac=0.7):
    """只留大電流那一段（|I| ≥ frac × 最大；其餘 NaN）：用來估正常態的電阻。正負兩邊分開會差一個截距，取有掃比較遠的那一邊。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    side = 1.0 if np.nanmax(I) >= -np.nanmin(I) else -1.0
    keep = side * I >= frac * np.nanmax(side * I)
    return np.where(keep, I, np.nan), np.where(keep, V, np.nan)


def always_super(I, V):
    """沒有看到轉變時：整段都是超導（零偏壓電阻不到大電流的兩成）→ True，臨界場比掃描範圍大。"""
    r, big = zero_bias_R(I, V), np.abs(zero_bias_R(*_outer(I, V), frac=1.1))
    return bool(np.isfinite(r).any() and np.isfinite(big).any() and abs(np.nanmedian(r)) < 0.2 * np.nanmedian(big))


def normal_rows(I, V, level=0.5):
    """哪些列（磁場）已經是正常態：零偏壓電阻 ≥ 最小 + level ×（正常態 − 最小）。沒有轉變 → 全部 False。
    正常態的列找到的「Ic」是斜率法在掃描端點的假峰，畫 Ic(B) 時不要畫。"""
    R = zero_bias_R(I, V)
    got = _steps_up(R, I, V)
    if got is None:
        return np.zeros(len(R), bool)
    lo, hi = got
    return np.isfinite(R) & (R >= lo + level * (hi - lo))


def critical_field(B, I, V, level=0.5):
    """臨界場 B_c：零偏壓電阻 R₀(B) 從超導（最小）往兩邊升到「最小 + level ×（正常態 − 最小）」的地方。
    B₀ = 兩邊交點的中間，B_c = 兩邊離 B₀ 的距離平均。回傳 (B_c, B₀, 有沒有找到)；
    一直是超導（或一直是正常態）→ 用掃描範圍，找到 = False。B 是每一列的磁場（和 I、V 同樣的列數）。"""
    B = np.asarray(B, float)
    R = zero_bias_R(I, V)
    ok = np.isfinite(B) & np.isfinite(R)
    if ok.sum() < 3:
        return None, 0.0, False
    o = np.argsort(B[ok])
    Bs, Rs = B[ok][o], R[ok][o]
    got = _steps_up(Rs, np.asarray(I, float)[ok][o], np.asarray(V, float)[ok][o])
    k = int(np.argmin(Rs))
    far = float(max(abs(Bs[0] - Bs[k]), abs(Bs[-1] - Bs[k])))
    if got is None:                                 # 沒有轉變（一直超導或一直正常）：中心照掃描範圍的中間，不挑雜訊最低的那一點
        return (0.5 * float(Bs[-1] - Bs[0]) or None), 0.5 * float(Bs[0] + Bs[-1]), False
    lo, hi = got
    thr = lo + level * (hi - lo)
    right = next((Bs[j] for j in range(k, len(Bs)) if Rs[j] >= thr), None)
    left = next((Bs[j] for j in range(k, -1, -1) if Rs[j] >= thr), None)
    if right is not None and left is not None:
        b0 = 0.5 * (left + right)
        return float(0.5 * (right - left)), float(b0), True
    one = right if right is not None else left
    if one is None:
        return (far if far > 0 else None), float(Bs[k]), False
    return float(abs(one - Bs[k])), float(Bs[k]), True


@analysis("2D", "磁場方向並排（B⊥、B∥ 同一個色階）", group="比較（正負、溫度）", icon="⊥∥", order=123, multi=True, trim=True,
          modes=("current_bias",), conditions=("field",), params=[
    P("show", "畫什麼", SHOWS[0], SHOWS),
    P("scale", "色階", SCALES[0], SCALES, tip="同一個色階：顏色一樣 = 數值一樣，B⊥、B∥ 直接比；每張自己的：各自看清楚細節"),
    P("axis", "磁場軸", AXES[0], AXES,
      tip="每張同一個範圍：寬度一樣，比大小；(B − B₀) / B_c：各方向除以自己的臨界場（零偏壓電阻升到一半的地方），比形狀"),
    P("right", "右邊畫", RIGHTS[0], RIGHTS, section="右邊的切線",
      tip="同一個電流的切線：點任一張色圖，每個方向在同一個電流的 dV/dI（或 V）對磁場畫在一起；"
          "同一個磁場的切線：固定一個磁場，每個方向的 dV/dI（或 V）對電流疊在一起，比同一個 B 下的轉變；"
          "Ic(B)：每個方向的切換電流疊在一起"),
    P("cut_at", "切線位置（空白 = 中間）", "", section="右邊的切線",
      active=lambda p: p.get("right") in (CUT_I, CUT_B), needs="「右邊畫」選切線",
      tip="直接打數字：同一個電流的切線打電流（色圖電流軸的單位，例如 2.5 = 2.5 μA）；同一個磁場的切線打磁場"
          "（磁場軸的單位；磁場軸選 (B − B₀) / B_c 時打 0.5 這種比例）。點色圖、按圖上方的 ◀ ▶ 也會換位置"),
    P("hide_line", "藏色圖時線也藏", False, section="右邊的切線",
      active=lambda p: p.get("right") != RIGHTS[2], needs="右邊畫不是「不畫」",
      tip="勾：在「顯示哪幾張圖」把某個方向的色圖藏起來時，右邊那個方向的線和圖例也一起藏；沒勾（預設）：線留著"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", shared="微分前平滑", active=lambda p: p.get("show") == SHOWS[0],
      needs="畫什麼選「微分」"),
    P("shift", "每筆以自己的 B₀（切換電流最大處）為原點", False, raw=False, tag="B − B₀",
      tip="不同方向的剩磁不一樣時，對齊中心比較好比；只掃一邊的照原始數據"),
    cmap_param("magma"),
], help="同一個樣品的 B⊥、B∥x、B∥z（或 B∥y）幾筆色圖並排、同一個色階：在清單選好幾筆不同方向的磁場量測。"
        "右邊可以畫同一個電流的切線（點色圖換位置）或每個方向的 Ic(B)；磁場軸可以換成 (B − B₀) / B_c 比形狀。"
        "哪個方向是 B⊥ 由「樣品 holder」決定。")
def field_dirs(fig, items, p):
    if not items:
        raise ValueError("在清單選幾筆不同方向的磁場量測（例如 B⊥、B∥x、B∥z 各一筆）")
    views = [(it, load_view(it, bool(p.get("shift")))) for it in items[:6]]
    views.sort(key=_order_key)
    deriv = p.get("show", SHOWS[0]) == SHOWS[0]
    axis_mode = p.get("axis", AXES[0])
    right = p.get("right", RIGHTS[0])
    panels = []
    lines, cards = [], []
    ref_scale = views[0][1].s_scale if views else 1.0           # 不同筆的磁場單位可能不一樣：都換成第一筆的單位
    ref_unit = views[0][1].s_label.rsplit("(", 1)[-1].rstrip(")") if views and "(" in views[0][1].s_label else ""
    for j, (it, v) in enumerate(views):
        if deriv:
            S, F, Z, zlabel, _sc = derivative_view(v, int(p.get("smooth") or 0))
        else:
            S, F, Z, zlabel = v.S, v.F, v.Z, v.z_label
        under = None
        if p.get("_log"):                                # v2.160.0：處理列的 log₁₀：微分完（或量測值）才取
            Z, zlabel, under = log_after(Z, zlabel, signed=not deriv)
        sym = M.plain(M.symbol(v.m.slow.name, v.m.slow.unit))
        role = M.field_role(v.m.slow.name)
        tag = {"perp": "垂直樣品", "inplane": "平行樣品"}.get(role, "")
        Icp, _ = ic_rows(v.m.fast.values, v.m.z.values, IC_METHODS[1], 5e-4, 0, False, 5)
        Icp = np.where(normal_rows(v.m.fast.values, v.m.z.values), np.nan, Icp)    # 正常態沒有超電流
        Bc, B0, found = critical_field(v.s_axis, v.m.fast.values, v.m.z.values)
        S = np.asarray(S, float)
        unit = v.s_label.rsplit("(", 1)[-1].rstrip(")") if "(" in v.s_label else ""
        if axis_mode == AXES[2] and Bc:                  # (B − B₀) / B_c
            S = (S - B0) / Bc
            xlab = f"({sym} − B₀) / B_c"
        else:
            S = S * (v.s_scale / ref_scale) if ref_scale else S
            xlab = f"{sym} ({ref_unit})" if ref_unit else v.s_label
        beyond = "" if found or not Bc else f"> {Bc:.3g} {unit}" if always_super(v.m.fast.values, v.m.z.values) else EV.NONE      # v2.205.0：沒有轉變時不寫掃描範圍當 B_c
        if Bc:
            cards.append((f"B_c {sym}", beyond or f"{Bc:.3g} {unit}"))
        panels.append(dict(it=it, v=v, S=S, F=np.asarray(F, float), Z=np.asarray(Z, float), zlabel=zlabel, sym=sym,
                           tag=tag, Icp=Icp, Bc=Bc, B0=B0, found=found, xlab=xlab, unit=unit, color=COLORS[j % 6]))
        warn = M.dir_mismatch(it.info.exp_name, M.field_axis(v.m.slow.name))
        bc_txt = "" if not Bc else f"，B_c ≈ {Bc:.3g} {unit}" if found else \
            f"，這個範圍裡一直是超導：B_c {beyond}" if beyond.startswith(">") else "，零偏壓電阻沒有轉變：看不出 B_c"
        lines.append(f"run {it.info.run_id}：{M.field_axis(v.m.slow.name) or '?'} 方向的磁鐵 = {sym}"
                     + (f"（{tag}）" if tag else "") + (f"，B₀ = {B0:+.3g} {unit}" if found else "") + bc_txt + (f"　⚠ {warn}" if warn else ""))
        total = (v.origin + (B0 * v.s_scale if axis_mode == AXES[2] and Bc else 0.0)) / (v.s_scale or 1.0)
        org = origin_note(sym, total, unit, f" run {it.info.run_id}")
        if org:
            lines.append(org if axis_mode != AXES[2] or not Bc else org.split("；")[0]
                         + f"；原本的 {sym} = 0 現在在 (B − B₀) / B_c = {-total / Bc:+.4g}")
    n = len(panels)
    bc_rows = [[q["it"].info.run_id, M.field_axis(q["v"].m.slow.name) or "", q["sym"], q["tag"],
                f"{q['B0']:.6g}" if q["found"] else "", f"{q['Bc']:.6g}" if q["Bc"] and q["found"] else "", q["unit"], "是" if q["found"] else "否"]
               for q in panels]
    bc_head = ["run", "磁鐵", "方向", "垂直 / 平行", "B₀", "B_c", "單位", "找到轉變"]
    file_cards = [(f"B₀ {q['sym']}（run {q['it'].info.run_id}）", f"{q['B0']:.4g} {q['unit']}") for q in panels if q["found"]] + \
                 [(f"B_c {q['sym']}（run {q['it'].info.run_id}）", f"{q['Bc']:.4g} {q['unit']}") for q in panels if q["Bc"] and q["found"]]
    same = p.get("scale", SCALES[0]) == SCALES[0]
    allz = np.concatenate([q["Z"][np.isfinite(q["Z"])].ravel() for q in panels]) if panels else np.array([])
    shared = color_limits(allz, p["range"], p["vmin"], p["vmax"]) if same and allz.size else None
    has_right = right != RIGHTS[2]
    gs = fig.add_gridspec(1, n + (1 if has_right else 0), width_ratios=[1] * n + ([1.25] if has_right else []))
    axs = [fig.add_subplot(gs[0, k]) for k in range(n)]
    for k, (ax, q) in enumerate(zip(axs, panels)):
        lim = shared if shared is not None else color_limits(q["Z"], p["range"], p["vmin"], p["vmax"])
        mesh = add_map(fig, ax, q["S"], q["F"], q["Z"], p["cmap"], lim, q["zlabel"])
        if same and k < n - 1:                     # 同一個色階：只留最右邊那一條色條
            try:
                mesh.colorbar.remove()
            except (AttributeError, ValueError, KeyError):
                pass
        ax.set_title(f"{q['sym']}" + (f"（{q['tag']}）" if q["tag"] else "") + f"\nrun {q['it'].info.run_id}", fontsize=10)
        ax.set_xlabel(q["xlab"])
        ax.set_ylabel(q["v"].f_label if k == 0 else "")
        q["ax"] = ax
    if axis_mode == AXES[1] and n:                 # 每張同一個範圍：取全部的聯集
        lo = min(np.nanmin(q["S"]) for q in panels)
        hi = max(np.nanmax(q["S"]) for q in panels)
        for q in panels:
            q["ax"].set_xlim(lo, hi)
        lines.append(f"每張同一個範圍：{lo:.4g} ~ {hi:.4g}")
    if axis_mode == AXES[2]:
        miss = [q["sym"] for q in panels if not q["Bc"]]
        whole = [q["sym"] for q in panels if q["Bc"] and not q["found"]]
        lines.append("(B − B₀) / B_c：每個方向除以自己的臨界場（零偏壓電阻升到超導和正常態中間的地方，B₀ = 兩邊的中間）"
                     + (f"；{'、'.join(miss)} 找不到 Ic，照原本的磁場" if miss else "")
                     + (f"；{'、'.join(whole)} 這個範圍裡沒有轉變，除以掃描範圍的一半（不是真的 B_c）" if whole else ""))
    on_click = None
    if has_right:
        axr = fig.add_subplot(gs[0, n])
        axr._lta_dirs_right = True
        if right == RIGHTS[1]:                      # Ic(B) 疊在一起
            ics = [q["Icp"][np.isfinite(q["Icp"])] for q in panels]
            top = max((float(np.nanmax(x)) for x in ics if x.size), default=1e-6)
            cs, cu = M.si_scale(np.array([top]), "A")
            for q in panels:
                x = np.asarray(q["S"], float)[:, 0]
                o = np.argsort(x)
                ln, = axr.plot(*GL.join(x[o], q["Icp"][o] / cs), "o-", ms=2.5, lw=1.2, color=q["color"],
                               label=f"{q['sym']}（run {q['it'].info.run_id}）")
                if p.get("hide_line"):
                    follow(ln, q["ax"])
            axr.set_ylabel(f"Ic ({cu})")
            axr.set_title("Ic(B)：每個方向", fontsize=10)
        else:                                       # 切線：同一個電流（對磁場）或同一個磁場（對電流）
            on_click, xlab_r = _cut_panel(fig, axr, panels, items, p, axis_mode, ref_unit)
        if right == RIGHTS[1]:
            xlab_r = "(B − B₀) / B_c" if axis_mode == AXES[2] else (f"B ({ref_unit})" if ref_unit else "B")
        axr.set_xlabel(xlab_r)
        axr.legend(fontsize=7)
    if len(items) > 6:
        lines.append(f"一次最多並排 6 筆（選了 {len(items)} 筆，只畫前 6 筆）")
    roles = {M.field_role(v.m.slow.name) for _it, v in views}
    if roles <= {"perp"} or roles <= {"inplane"}:
        lines.append("提示：選的都是同一類（都是 B⊥ 或都是 B∥）；要比較垂直和平行，請一起選不同方向的量測")
    if shared is not None and shared[0] is not None:
        lines.append(f"同一個色階：{shared[0]:.4g} ~ {shared[1]:.4g}（{M.plain(panels[0]['zlabel'])}）")
    lines.append(f"樣品的 holder：{M.current_holder()}（{M.HOLDER_HELP.get(M.current_holder(), '')}）")
    actions = []
    if on_click is not None:
        hint = ("點任一張色圖：右邊換成那個" + ("電流" if p.get("right") == CUT_I else "磁場")
                + "的切線（每個方向一條）；◀ ▶ 一格一格移，或在「切線位置」打數字")
        actions += [("◀ 上一格", lambda app, f=on_click: _step(app, f, -1)),
                    ("▶ 下一格", lambda app, f=on_click: _step(app, f, +1)),
                    ("📌 把位置填進「切線位置」", lambda app, f=on_click: app.set_params(
                        {"cut_at": f"{f.position():.6g}"}, f"切線位置填 {f.position():.4g}（Ctrl+Z 復原）"))]
    else:
        hint = ""
    tsv = "\n".join("\t".join(map(str, r)) for r in [bc_head] + bc_rows)
    actions.append(("📋 複製 B_c、B₀ 表（貼到 Excel）", lambda app, t=tsv: app.copy_text(t, "已複製每個方向的 B_c、B₀（Tab 分隔，貼到 Excel）")))
    return Result(text="\n".join(lines), cards=cards[:4], on_click=on_click, hint=hint, actions=actions,
                  export={"方向的臨界場": (bc_head, bc_rows)}, file_cards=file_cards)


def _step(app, f, d):
    f.step(d)
    try:
        app.canvas.draw_idle()
    except Exception:
        _swallowed()
    app.status(f"切線移到 {f.label()}", "info")


def _cut_panel(fig, axr, panels, items, p, axis_mode, ref_unit):
    """右邊的切線：CUT_I = 同一個電流（每個方向的 Z 對磁場），CUT_B = 同一個磁場（每個方向的 Z 對電流）。
    回傳 (on_click, 右邊的 X 軸名稱)。on_click 帶 draw(值)、step(±1)、position()、label() 給 ◀ ▶ 和測試用。"""
    by_B = p.get("right") == CUT_B
    f0 = panels[0]["v"].f_scale or 1.0                              # 電流都換成第一筆的單位
    f_unit = panels[0]["v"].f_label.rsplit("(", 1)[-1].rstrip(")") if "(" in panels[0]["v"].f_label else ""
    for q in panels:
        q["fcol"] = np.nanmedian(q["F"], axis=0) * (q["v"].f_scale / f0)   # 每一欄的電流（第一筆的單位）
        q["srow"] = np.nanmedian(q["S"], axis=1)                          # 每一列的磁場（顯示的磁場軸）
    grid = panels[0]["srow"] if by_B else panels[0]["fcol"]             # ◀ ▶ 照第一筆的格子走
    grid = np.unique(grid[np.isfinite(grid)])
    key = (tuple((it.info.run_id, getattr(it.info, "exp_name", "")) for it in items[:6]), p.get("right"), axis_mode)
    typed = str(p.get("cut_at") or "").strip()
    try:
        want = float(typed) if typed else None
    except ValueError:
        want = None
    last = _LAST_CUT.get(key)
    if last is not None and last[1] == typed:
        want = last[0]
    if want is None:
        want = float(np.median(grid)) if by_B else 0.5 * float(np.nanmax(grid)) if grid.size else 0.0
    state = {"val": want}
    cut_lines, marks = [], []
    for q in panels:
        ln, = axr.plot([], [], lw=1.4, color=q["color"], label=f"{q['sym']}（run {q['it'].info.run_id}）")
        if p.get("hide_line"):
            follow(ln, q["ax"])                          # 這個方向的色圖藏起來 → 線也藏
        cut_lines.append(ln)
        mk = q["ax"].axvline(0.0, color=q["color"], lw=1, ls="--", gid="nohover") if by_B else \
            q["ax"].axhline(0.0, color=q["color"], lw=1, ls="--", gid="nohover")
        marks.append(follow(mk, axr))                    # 右邊的切線圖摺疊 → 色圖上的虛線也藏
    b_name = "(B − B₀) / B_c" if axis_mode == AXES[2] else "B"
    b_unit = "" if axis_mode == AXES[2] else ref_unit

    def label():
        v = state["val"]
        return (f"{b_name} = {v:.4g}" + (f" {b_unit}" if b_unit else "")) if by_B else (f"I = {v:.4g} {f_unit}")

    def draw(val):
        state["val"] = float(val)
        _LAST_CUT[key] = (state["val"], typed)
        for q, ln, mk in zip(panels, cut_lines, marks):
            if by_B:
                if not np.isfinite(q["srow"]).any():
                    continue
                k = int(np.nanargmin(np.abs(q["srow"] - val)))
                x, z = q["F"][k] * (q["v"].f_scale / f0), q["Z"][k]
                mk.set_xdata([q["srow"][k]] * 2)
            else:
                if not np.isfinite(q["fcol"]).any():
                    continue
                k = int(np.nanargmin(np.abs(q["fcol"] - val)))
                x, z = q["S"][:, k], q["Z"][:, k]
                mk.set_ydata([q["fcol"][k] * f0 / q["v"].f_scale] * 2)
            o = np.argsort(x)
            ln.set_data(x[o], z[o])
        axr.relim()
        axr.autoscale_view()
        axr.set_title(("同一個磁場 " if by_B else "同一個電流 ") + label() + " 的切線", fontsize=9)

    def step(d):
        if not grid.size:
            return
        k = int(np.argmin(np.abs(grid - state["val"])))
        draw(float(grid[min(max(k + int(d), 0), grid.size - 1)]))

    def on_click(event):
        for q in panels:
            if event.inaxes is q["ax"] and getattr(event, "button", 1) == 1:
                v = event.xdata if by_B else (None if event.ydata is None else event.ydata * q["v"].f_scale / f0)
                if v is None:
                    return
                draw(float(v))
                event.canvas.draw_idle()
                return
    draw(state["val"])
    axr.set_ylabel(panels[0]["zlabel"] if panels else "")
    on_click.curve_state = state
    on_click.draw_cut = draw
    on_click.step = step
    on_click.position = lambda: state["val"]
    on_click.label = label
    return on_click, (f"I ({f_unit})" if f_unit else "I") if by_B else \
        ("(B − B₀) / B_c" if axis_mode == AXES[2] else (f"B ({ref_unit})" if ref_unit else "B"))
