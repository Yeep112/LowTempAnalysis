"""磁場方向並排：同一個樣品的 B⊥、B∥x、B∥z（或 B∥y）幾筆色圖並排、同一個色階，直接比較不同方向的磁場。

哪個方向是 B⊥、哪兩個是 B∥ 由樣品的 holder 決定（平行板：y ⊥；垂直板：z ⊥；介面「樣品 holder」）。
排列：B⊥ 在最左邊，再來 B∥ 照 x、y、z；同一個方向好幾筆照 run 排。
"""
from __future__ import annotations

import numpy as np

from ..core import measurement as M
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits, derivative_view, load_view

SHOWS = ["微分 dV/dI", "量測值 V"]
SCALES = ["同一個色階（直接比大小）", "每張自己的色階"]


def _order_key(item_view):
    it, v = item_view
    ax = M.field_axis(v.m.slow.name)
    role = M.field_role(v.m.slow.name)
    return (0 if role == "perp" else 1 if role == "inplane" else 2, ax or "~", it.info.run_id)


@analysis("2D", "磁場方向並排（B⊥、B∥ 同一個色階）", group="進階 · 磁場", icon="⊥∥", order=108, multi=True,
          modes=("current_bias",), conditions=("field",), params=[
    P("show", "畫什麼", SHOWS[0], SHOWS),
    P("scale", "色階", SCALES[0], SCALES, tip="同一個色階：顏色一樣 = 數值一樣，B⊥、B∥ 直接比；每張自己的：各自看清楚細節"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, active=lambda p: p.get("show") == SHOWS[0],
      needs="畫什麼選「微分」"),
    P("shift", "每筆以自己的 B₀（切換電流最大處）為原點", False,
      tip="不同方向的剩磁不一樣時，對齊中心比較好比；只掃一邊的照原始數據"),
    P("cmap", "色盤", "magma", CMAPS),
], help="同一個樣品的 B⊥、B∥x、B∥z（或 B∥y）幾筆色圖並排、同一個色階：在清單選好幾筆不同方向的磁場量測。"
        "哪個方向是 B⊥ 由「樣品 holder」決定。")
def field_dirs(fig, items, p):
    if not items:
        raise ValueError("在清單選幾筆不同方向的磁場量測（例如 B⊥、B∥x、B∥z 各一筆）")
    views = [(it, load_view(it, bool(p.get("shift")))) for it in items[:6]]
    views.sort(key=_order_key)
    deriv = p.get("show", SHOWS[0]) == SHOWS[0]
    panels = []
    for it, v in views:
        if deriv:
            S, F, Z, zlabel, _sc = derivative_view(v, int(p.get("smooth") or 0))
        else:
            S, F, Z, zlabel = v.S, v.F, v.Z, v.z_label
        panels.append((it, v, S, F, np.asarray(Z, float), zlabel))
    same = p.get("scale", SCALES[0]) == SCALES[0]
    allz = np.concatenate([z[np.isfinite(z)].ravel() for *_r, z, _l in panels]) if panels else np.array([])
    shared = color_limits(allz, p["range"], p["vmin"], p["vmax"]) if same and allz.size else None
    n = len(panels)
    axs = [fig.add_subplot(1, n, k + 1) for k in range(n)]
    lines, cards = [], []
    for k, (ax, (it, v, S, F, Z, zlabel)) in enumerate(zip(axs, panels)):
        lim = shared if shared is not None else color_limits(Z, p["range"], p["vmin"], p["vmax"])
        mesh = add_map(fig, ax, S, F, Z, p["cmap"], lim, zlabel)
        if same and k < n - 1:                     # 同一個色階：只留最右邊那一條色條
            try:
                mesh.colorbar.remove()
            except (AttributeError, ValueError, KeyError):
                pass
        sym = M.symbol(v.m.slow.name, v.m.slow.unit)
        role = M.field_role(v.m.slow.name)
        tag = {"perp": "垂直樣品", "inplane": "平行樣品"}.get(role, "")
        ax.set_title(f"{M.plain(sym)}" + (f"（{tag}）" if tag else "") + f"\nrun {it.info.run_id}", fontsize=10)
        ax.set_xlabel(v.s_label)
        if k == 0:
            ax.set_ylabel(v.f_label)
        else:
            ax.set_ylabel("")
        ax_name = M.field_axis(v.m.slow.name)
        warn = M.dir_mismatch(it.info.exp_name, ax_name)
        lines.append(f"run {it.info.run_id}：{ax_name or '?'} 方向的磁鐵 = {M.plain(sym)}"
                     + (f"（{tag}）" if tag else "") + (f"　⚠ {warn}" if warn else ""))
        cards.append((M.plain(sym), f"run {it.info.run_id}"))
    if len(items) > 6:
        lines.append(f"一次最多並排 6 筆（選了 {len(items)} 筆，只畫前 6 筆）")
    roles = {M.field_role(v.m.slow.name) for _it, v in views}
    if roles <= {"perp"} or roles <= {"inplane"}:
        lines.append("提示：選的都是同一類（都是 B⊥ 或都是 B∥）；要比較垂直和平行，請一起選不同方向的量測")
    if shared is not None and shared[0] is not None:
        lines.append(f"同一個色階：{shared[0]:.4g} ~ {shared[1]:.4g}（{M.plain(panels[0][5])}）")
    lines.append(f"樣品的 holder：{M.current_holder()}（{M.HOLDER_HELP.get(M.current_holder(), '')}）")
    return Result(text="\n".join(lines), cards=cards[:4])
