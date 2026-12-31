"""3D 瀑布圖：把 2D 資料的每一條掃描畫成 3D 空間裡的一條線（notebook 的 dI/dV_g、d²I/dV_g² 3D 圖）。

例如 V_ds × V_g 的資料：每條線 = 一個 V_ds，沿 V_g 畫，高度 = I、dI/dV_g 或 d²I/dV_g²。
  · 線的方向：沿快軸或沿慢軸（每條線 = 另一軸的一個位置）
  · 高度：量測值、一次 / 二次微分（對線的方向、對閘極軸、快軸或慢軸）
  · 線太多時自動挑等距的 ≤ 上限條、每條最多 600 點（舊電腦也不會卡）
  · 滑鼠在圖上拖曳可以旋轉；Ctrl + 滾輪放大（縮小範圍，立方體和軸名稱留在原地：Zoom3D）；「仰角」「方位角」可以固定視角（存圖用）
"""
from ..core.quiet import swallowed as _swallowed
import numpy as np
from matplotlib import colormaps

from ..core.measurement import plain, si_scale
from ..core.registry import P, Result, analysis
from ._common import (derivative_si, deriv_name, gate_axis, smooth_rows, to_float, add_map, color_limits, RANGES,
                      gate_x_params, gate_axis_fn)
from ..core.measurement import is_field, is_gate

ALONG = ["沿快軸畫線（每條 = 一個慢軸位置）", "沿慢軸畫線（每條 = 一個快軸位置）"]
QUANT = ["量測值", "一次微分", "二次微分"]
D_WRT = ["對線的方向", "對閘極電壓（自動找閘極那一軸）", "對快軸", "對慢軸"]
COLORS = ["每條不同（tab10）", "viridis", "plasma", "coolwarm", "turbo"]
MAX_PTS = 600


def _pick(n, limit, every):
    """要畫哪幾條：每隔 every 條；every = 0 → 自動挑等距、最多 limit 條。"""
    every = int(every or 0)
    if every > 0:
        return list(range(0, n, every))
    limit = max(int(limit or 25), 1)
    if n <= limit:
        return list(range(n))
    return sorted({int(round(k)) for k in np.linspace(0, n - 1, limit)})


def _thin(x, y):
    if len(x) <= MAX_PTS:
        return x, y
    k = int(np.ceil(len(x) / MAX_PTS))
    return x[::k], y[::k]


@analysis("2D", "3D 瀑布圖（每條掃描一條線）", group="看圖", icon="⛰", order=28, multi=False, params=[
    P("along", "線的方向", ALONG[0], ALONG,
      tip="沿快軸 = 每條掃描原本的方向（例如 V_ds × V_g 的資料、快軸是 V_g → 每條線是一個 V_ds）；沿慢軸 = 轉 90°"),
    P("quantity", "高度（Z 軸）", QUANT[0], QUANT,
      tip="量測值 = I 或 V；一次微分 = dI/dV_g、dI/dV、dV/dI；二次微分 = d²I/dV_g²…"),
    P("d_wrt", "微分對哪一軸", D_WRT[0], D_WRT, active=lambda p: p.get("quantity") != QUANT[0],
      needs="高度選一次或二次微分",
      tip="對線的方向 = 沿著每條線微分（notebook 的 dI/dV_g 圖）；對閘極電壓 = 自動找名稱像 TG、BG、gate 的那一軸"),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", shared="微分前平滑", tip="沿微分的方向平滑幾個點（notebook 用 15）；往上跳的那一步、窄的峰不會變寬"),
    P("max_lines", "最多畫幾條", 25, tip="線太多時自動挑等距的幾條（線越多越慢，舊電腦建議 ≤ 30）"),
    P("every", "每隔幾條畫一條（0 = 自動）", 0),
    P("lo", "只畫這個位置以上的線（另一軸的顯示單位，空白 = 全部）", ""),
    P("hi", "只畫這個位置以下的線（空白 = 全部）", ""),
    P("colors", "顏色", COLORS[0], COLORS),
    P("elev", "仰角（度）", 20.0, tip="從多高往下看；0 = 水平看過去、90 = 正上方"),
    P("azim", "方位角（度）", -150.0, tip="繞著 Z 軸轉；notebook 的圖大約 −150 或 30。也可以直接用滑鼠在圖上拖曳旋轉"),
    P("flip_x", "沿線那一軸反過來（大的在左邊）", True, tip="notebook 的 3D 圖 V_g 是大的在左邊"),
    P("side_map", "左邊加畫色圖（滑鼠指到線，色圖上標出它的位置）", True,
      tip="3D 圖不好讀數值：滑鼠移到 3D 的某條線上，左邊色圖會標出那條線在哪；滑鼠在色圖上移動也會標亮 3D 裡最近的那條"),
    *gate_x_params(),
], help="把 2D 資料的每一條掃描畫成 3D 的一條線，高度可以是量測值或一次 / 二次微分（例如 dI/dV_g、d²I/dV_g²）。"
        "滑鼠拖曳旋轉、Ctrl + 滾輪縮放。",
   titles={"2": "3D 瀑布圖（I、dI/dV_g、d²I/dV_g²）", "4": "3D 瀑布圖（V、dV/dI、d²V/dI²）"})
def waterfall3d(fig, items, p):
    it = items[0]
    m = it.map2d()
    along_fast = p["along"] == ALONG[0]
    order = {QUANT[1]: 1, QUANT[2]: 2}.get(p["quantity"], 0)
    if order:
        wrt = p["d_wrt"]
        if wrt == D_WRT[1]:
            ax_name = gate_axis(m)
            if ax_name is None:
                raise ValueError("這筆資料看不出哪一軸是閘極（名稱像 appl_TG、appl_BG、gate）；"
                                 "「微分對哪一軸」改選快軸或慢軸")
        elif wrt == D_WRT[2]:
            ax_name = "fast"
        elif wrt == D_WRT[3]:
            ax_name = "slow"
        else:
            ax_name = "fast" if along_fast else "slow"
        S, F, Z, wrt_axis, zunit = derivative_si(m, p["smooth"], ax_name, order)
        zname = deriv_name(m, wrt_axis, order, ax_name)
        if p.get("_log"):                                # v2.160.0：微分完才取 log（單位寫進名稱，不再換 μ、m）
            with np.errstate(divide="ignore", invalid="ignore"):
                Z = np.log10(np.where(np.abs(Z) > 0, np.abs(Z), np.nan))
            zname, zunit = f"log₁₀|{zname}| [{zunit}]", ""
    else:
        S, F = m.slow.values, m.fast.values
        Z = smooth_rows(m.z.values, p["smooth"]) if along_fast else smooth_rows(m.z.values.T, p["smooth"]).T
        zunit, zname = m.z.unit, m.z.sym
    if not along_fast:                       # 沿慢軸：轉置，之後一律「列 = 一條線」
        S, F, Z = F.T, S.T, Z.T
        line_ax, pos_ax = m.slow, m.fast
    else:
        line_ax, pos_ax = m.fast, m.slow
    # S = 每條線的位置（另一軸）、F = 沿線的座標
    pos = np.nanmean(S, axis=1)
    keep = np.isfinite(pos)
    pp, pu = si_scale(pos[keep] if keep.any() else [1.0], pos_ax.unit)
    lo, hi = to_float(p["lo"]), to_float(p["hi"])
    if lo is not None:
        keep &= pos >= lo * pp
    if hi is not None:
        keep &= pos <= hi * pp
    rows = np.flatnonzero(keep)
    if not len(rows):
        raise ValueError("範圍內沒有任何一條線（檢查「只畫這個位置以上 / 以下」）")
    rows = rows[_pick(len(rows), p["max_lines"], p["every"])]
    lp, lu = si_scale(F[rows][np.isfinite(F[rows])], line_ax.unit)
    # 閘極軸換成 n / μ / D：位置（另一軸）與沿線的座標各自換算（微分還是對 V_g）
    n_g = sum(1 for a_ in (m.slow, m.fast) if is_gate(a_.name, a_.unit) and not is_field(a_.name, a_.unit))
    gnotes = []

    def conv(axis, scale, unit_txt):
        got = None
        if is_gate(axis.name, axis.unit) and not is_field(axis.name, axis.unit):
            got = gate_axis_fn(m, axis, p.get("gate_x"), bool(p.get("gate_other")),
                               getattr(it.info, "exp_name", ""), n_g)
        if got is None:
            return (lambda v: np.asarray(v, float) / scale), (f"{axis.sym} ({unit_txt})" if unit_txt else axis.sym)
        fn, lab, nts = got
        gnotes.extend(t for t in nts if t not in gnotes)
        return fn, lab
    fpos, pos_label = conv(pos_ax, pp, pu)
    fline, line_label = conv(line_ax, lp, lu)
    zp, zu = si_scale(Z[rows][np.isfinite(Z[rows])] if np.isfinite(Z[rows]).any() else [1.0], zunit, per=lp)
    side = bool(p.get("side_map", True))
    if side:
        # v2.103.0：圖區窄（長寬比 < 1.5，例如筆電 125% 縮放、或左右兩欄都開著）→ 色圖在上、3D 在下；
        # 以前左右並排時 3D 被擠成一小塊、X 軸標籤超出畫布
        try:
            fw, fh = fig.get_size_inches()
            narrow = fw / max(fh, 1e-6) < 1.5
        except Exception:
            narrow = False
        if narrow:
            gs = fig.add_gridspec(2, 1, height_ratios=[1, 1.6], hspace=0.12, left=0.2, right=0.84, top=0.96, bottom=0.04)
        else:
            gs = fig.add_gridspec(1, 2, width_ratios=[1, 1.7], wspace=0.09)      # 高度的名稱不要壓到色條的名稱（v2.169.0）
        ax_m = fig.add_subplot(gs[0])
        ax = fig.add_subplot(gs[1], projection="3d")
        Zd = Z / zp
        add_map(fig, ax_m, fpos(S), fline(F), Zd, "viridis", color_limits(Zd, RANGES[0]),
                f"{zname} ({zu})" if zu else zname)
        ax_m.set_xlabel(pos_label)
        ax_m.set_ylabel(line_label)
        if narrow:
            ax._lta_rows = 2                             # 上下兩張各給一個畫面高、往下捲（以前擠在同一個畫面，3D 只剩一小塊；v2.130.0）
        ax_m._lta_panel_name, ax._lta_panel_name = "色圖", "3D 瀑布"
    else:
        ax_m = None
        ax = fig.add_subplot(111, projection="3d")
    cmap = None if p["colors"] == COLORS[0] else colormaps[p["colors"]]
    out = []
    drawn, full = [], []
    for n, k in enumerate(rows):
        x, z = F[k], Z[k]
        ok = np.isfinite(x) & np.isfinite(z)
        if ok.sum() < 2:
            continue
        o = np.argsort(x[ok])
        xs_, zz = _thin(x[ok][o], z[ok][o] / zp)
        xx = fline(xs_)
        col = f"C{n % 10}" if cmap is None else cmap(n / max(len(rows) - 1, 1))
        pk = float(fpos(pos[k]))
        ln, = ax.plot(xx, np.full_like(xx, pk), zz, color=col, lw=1.3)
        drawn.append((ln, pk, col))
        fx, fz = np.asarray(fline(x[ok][o]), float), z[ok][o] / zp
        o = np.argsort(fx, kind="stable")                 # 換成 n、D 之後方向可能反過來
        full.append((ln, pk, fx[o], fz[o]))
        out += [[pos[k], a, b * zp] for a, b in zip(xs_, zz)]
    ax.set_xlabel(line_label, labelpad=8)
    ax.set_ylabel(pos_label, labelpad=8)
    ax.set_zlabel(f"{zname} ({zu})" if zu else zname, labelpad=10)
    try:
        ax.set_box_aspect(None, zoom=0.86)               # 立方體縮小一點，留邊給軸標籤（不會被畫布邊切掉）
    except Exception:
        _swallowed()
    if p.get("flip_x"):
        ax.invert_xaxis()
    ax.view_init(elev=float(p["elev"]), azim=float(p["azim"]))
    ax._lta_zoom3d = Zoom3D(ax, full)
    title = f"{zname}" + (f", smooth={int(p['smooth'])}" if int(p["smooth"] or 0) >= 3 else "")
    ax.set_title(f"{title},  run {it.run_id}", fontsize=10)
    lines = [f"run {it.run_id}：畫了 {len(rows)} 條（共 {int(keep.sum())} 條在範圍內）；"
             f"高度 = {plain(zname)}（{zu}）",
             "滑鼠在圖上按住拖曳 = 旋轉；Ctrl + 滾輪 = 往滑鼠指的地方放大（刻度跟著變細），🏠 回到全部；存圖前可以在「仰角」「方位角」固定視角"] + gnotes
    on_click = _link(ax, ax_m, drawn) if ax_m is not None and drawn else None
    hint = "3D 圖：按住滑鼠拖曳旋轉 · Ctrl + 滾輪往滑鼠指的地方放大（🏠 回到全部）" + \
        (" · 滑鼠指到 3D 的線 → 左邊色圖標出位置（在色圖上移動也會標亮 3D 的線）" if on_click else "")
    return Result(text="\n".join(lines), hint=hint, hint_folded=hint.split(" · 滑鼠指到")[0] if on_click else "", on_click=on_click,
                  export={"waterfall3d": ([f"{plain(pos_ax.sym)} ({pos_ax.unit})", f"{plain(line_ax.sym)} ({line_ax.unit})",
                                           f"{plain(zname)} ({zunit})"], out)})


class Zoom3D:
    """Ctrl + 滾輪放大 3D 圖（v2.169.0）：縮小的是「範圍」，立方體留在原地 → 軸名稱、刻度都還在，刻度會變細，讀得出數字；
    滑鼠指到哪一條線的哪裡就往哪裡放大。以前是把整個立方體變大：名稱和刻度跑到圖外面，灰色的底還蓋到旁邊的色圖。"""
    MOST = 200.0                                        # 最多放大幾倍

    def __init__(self, ax, lines):
        self.ax = ax
        self.lines = lines                               # [(線, 位置, 沿線的座標, 高度)]；座標由小到大、沒有抽稀
        self.full = None                                 # 還沒放大時的範圍（第一次放大時記）

    def now(self):
        return [tuple(map(float, get())) for get in (self.ax.get_xlim3d, self.ax.get_ylim3d, self.ax.get_zlim3d)]

    def near(self, px, py):
        """畫面上這個位置（像素）最近的線上的點 → (x, y, z)；附近都沒有線 → None（從中間放大）。"""
        from mpl_toolkits.mplot3d import proj3d
        M, best = getattr(self.ax, "M", None), (float("inf"), None)
        if M is None:
            M = self.ax.get_proj()
        for ln, _pos, _x, _z in self.lines:
            xs, ys, zs = (np.asarray(v, float) for v in ln.get_data_3d())
            if not ln.get_visible() or not len(xs):
                continue
            u, v, _w = proj3d.proj_transform(xs, ys, zs, M)
            q = self.ax.transData.transform(np.column_stack([u, v]))
            d = np.hypot(q[:, 0] - px, q[:, 1] - py)
            if np.isfinite(d).any():
                k = int(np.nanargmin(d))
                if d[k] < best[0]:
                    best = (float(d[k]), (xs[k], ys[k], zs[k]))
        return best[1] if best[0] <= 0.25 * min(self.ax.bbox.width, self.ax.bbox.height) else None

    def zoom(self, f, px=None, py=None):
        """f < 1 放大、> 1 縮小；縮到比原本大就回到原本。"""
        was = self.now()
        if self.full is None:
            self.full = was
        at = self.near(px, py) if px is not None and f < 1 else None
        new = []
        for k, ((lo, hi), (a, b)) in enumerate(zip(was, self.full)):
            c = at[k] if at is not None else (lo + hi) / 2
            lo2, hi2 = c + (lo - c) * f, c + (hi - c) * f
            if abs(hi2 - lo2) < abs(b - a) / self.MOST:
                return False
            if abs(hi2 - lo2) >= abs(b - a) * (1 - 1e-9):
                lo2, hi2 = a, b
            else:                                         # 不要超出原本的範圍：靠著邊放
                s = 1 if b >= a else -1
                over = max((a - lo2) * s, 0.0) - max((hi2 - b) * s, 0.0)
                lo2, hi2 = lo2 + over * s, hi2 + over * s
            new.append((lo2, hi2))
        self.show(new)
        return True

    def reset(self):
        if self.full is not None:
            self.show(self.full)

    def show(self, lims):
        """範圍換成 lims，每一條線只留裡面的（剛好切在邊上；放大後重新挑點，看得到更細的）。"""
        for set_, (lo, hi) in zip((self.ax.set_xlim3d, self.ax.set_ylim3d, self.ax.set_zlim3d), lims):
            set_(lo, hi)
        (x0, x1), (y0, y1), (z0, z1) = (sorted(q) for q in lims)
        whole = self.full is not None and all(abs(p - q) < 1e-12 * max(abs(p), abs(q), 1e-300) for a, b in zip(lims, self.full) for p, q in zip(a, b))
        for ln, pos, x, z in self.lines:
            ln._lta_out = not whole and not (y0 <= pos <= y1)              # 這一條不在範圍裡：滑鼠指的時候也不算
            if whole:
                xs, zs = _thin(x, z)
            elif ln._lta_out:
                xs, zs = np.array([]), np.array([])
            else:
                k = (x > x0) & (x < x1)
                xs, _z = _thin(x[k], z[k])
                xs = np.concatenate([[x0] if x[0] <= x0 <= x[-1] else [], xs, [x1] if x[0] <= x1 <= x[-1] else []])
                zs = np.interp(xs, x, z)
                zs = np.where((zs >= z0) & (zs <= z1), zs, np.nan)
            ln.set_data_3d(xs, np.full(len(xs), pos), zs)


def _link(ax3, ax_m, drawn):
    """滑鼠指到 3D 的某條線 ↔ 左邊色圖上那條線的位置（白色實線）；其他畫出來的線在色圖上是淡淡的虛線。"""
    from ._common import follow
    for _, x, col in drawn:                              # 3D 摺疊起來 → 這些記號也藏（v2.130.0）
        follow(ax_m.axvline(x, color="white", lw=0.6, ls=":", alpha=0.5, gid="nohover"), ax3)
    hl = follow(ax_m.axvline(drawn[0][1], color="white", lw=2.2, gid="nohover", visible=False), ax3)
    state = {"k": None}

    def show(k, canvas):
        if k == state["k"]:
            return
        old = state["k"]
        if old is not None:
            drawn[old][0].set_linewidth(1.3)
        state["k"] = k
        if k is None:
            hl.set_visible(False)
        else:
            drawn[k][0].set_linewidth(3.2)
            hl.set_xdata([drawn[k][1]] * 2)
            hl.set_color(drawn[k][2])
            hl.set_visible(True)
        canvas.draw_idle()

    def on_mouse(event):
        if event.name != "motion_notify_event" or event.button is not None:
            return
        if not (ax3.get_visible() and ax_m.get_visible()):
            return                                       # 有一張摺疊了：沒有東西可以對照
        if event.inaxes is ax3:
            for k, (ln, _, _) in enumerate(drawn):
                ln.set_pickradius(5)
                try:
                    if ln.contains(event)[0]:
                        show(k, event.canvas)
                        return
                except Exception:
                    return
            show(None, event.canvas)
        elif event.inaxes is ax_m and event.xdata is not None:
            xs = np.array([x for _, x, _ in drawn])
            show(int(np.argmin(np.abs(xs - event.xdata))), event.canvas)

    on_mouse.full_events = True
    return on_mouse
