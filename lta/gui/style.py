"""圖表樣式：格線、各種字體大小。畫完圖之後套用，改設定時不必重新計算。"""
from __future__ import annotations

import json
import os

DEFAULT_STYLE = dict(grid=True, xlabel=12, ylabel=12, cbar=12, ticks=10, legend=8, title=11, lw=0, clean=False,
                     layout="左右並排（可捲動）", panel_w=520, panel_h=380,
                     size_mode="填滿視窗", fig_w=800, fig_h=500)
SIZE_MODES = ["填滿視窗", "固定大小"]
LAYOUTS = ["左右並排（可捲動）", "上下排列（可捲動）", "縮放填滿視窗"]

# 存圖大小（跟畫面上看到的大小分開）：(選單文字, (寬 cm, 高 cm)) ；None = 跟畫面一樣。最前面還有一個「每張一樣大」（box，預設；v2.224.0）：
# 畫面選「填滿視窗」時圖是視窗的形狀，照畫面複製，貼到投影片每張都不一樣扁、字也不一樣大（使用者 2027-01-01「如果選填滿視窗格式會跑掉」）
EXPORT_PRESETS = [("同畫面大小", None),
                  ("8.5 × 6 cm（論文單欄）", (8.5, 6.0)),
                  ("17 × 12 cm（論文雙欄）", (17.0, 12.0)),
                  ("12 × 9 cm", (12.0, 9.0)),
                  ("25.4 × 14.3 cm（簡報 16:9）", (25.4, 14.3))]
EXPORT_FONTS = ["同畫面", "6 pt", "7 pt", "8 pt", "9 pt", "10 pt", "12 pt"]
DEFAULT_EXPORT = dict(mode="box", w_cm=8.5, h_cm=6.0, font="8 pt")
OLD_BOX = (1400, 800)                    # v2.224.0 以前「寬 × 高」的預設；沒有用過固定大小的換成現在的預設（1400 × 800 比一張投影片還大）


def load_style(gui_settings):
    """開軟體時讀圖表樣式：存過的＋預設。以前的預設大小只換一次（之後自己填 1400 × 800 就照填的）。"""
    own = dict((gui_settings or {}).get("style") or {})
    if own and not own.get("box_ok"):
        if own.get("size_mode") != SIZE_MODES[1] and (own.get("fig_w"), own.get("fig_h")) == OLD_BOX:
            own["fig_w"], own["fig_h"] = DEFAULT_STYLE["fig_w"], DEFAULT_STYLE["fig_h"]
        own["box_ok"] = True
        gui_settings["style"] = own
    return {**DEFAULT_STYLE, "box_ok": True, **own}


def box_px(gui_settings):
    """「每張一樣大」的寬、高（px，和「圖的大小」那一列的寬、高同一組數字）。"""
    st = {**DEFAULT_STYLE, **((gui_settings or {}).get("style") or {})}
    try:
        return min(max(int(float(st["fig_w"])), 300), 6000), min(max(int(float(st["fig_h"])), 300), 6000)
    except (TypeError, ValueError):
        return DEFAULT_STYLE["fig_w"], DEFAULT_STYLE["fig_h"]


def box_cells(fig):
    """一次存好幾張子圖：整張是一張的幾倍寬、幾倍高（(1, 1) = 只有一張）。上下不一樣高的（曲線＋殘差）照高的比例算。"""
    from . import panels as PN
    rows, cols, gs = set(), set(), None
    for g in PN.visible_groups(fig):
        sp = PN.spec_of(g["main"])
        sp = sp.get_topmost_subplotspec() if sp is not None else None
        if sp is None:
            continue
        gs = gs or sp.get_gridspec()
        if sp.get_gridspec() is gs:
            rows |= set(sp.rowspan)
            cols |= set(sp.colspan)
    if gs is None:
        return 1.0, 1.0

    def times(used, ratios, n):
        r = [float(v) for v in (ratios if ratios is not None else [1] * n)]
        r = [r[k] for k in used if k < len(r)] or [1.0]
        return sum(r) / max(r)
    return times(cols, gs.get_width_ratios(), gs.ncols), times(rows, gs.get_height_ratios(), gs.nrows)


def box_inches(gui_settings, fig, whole=False):
    """「每張一樣大」存成幾吋（寬, 高）。whole：畫面就是固定大小（整張圖一共這麼大，不分幾張）。一列好幾張、整張比一張投影片大的縮一點（每張最少 65 %）。"""
    w, h = (v / 100.0 for v in box_px(gui_settings))                     # 固定 100 px = 1 吋：換螢幕、換縮放，存出來還是一樣大
    nx, ny = (1.0, 1.0) if whole else box_cells(fig)
    k = max(0.65, min(1.0, 13.0 / (w * nx), 10.0 / (h * ny))) if nx * ny > 1.01 else 1.0
    return w * nx * k, h * ny * k


def export_cfg(gui_settings):
    ex = {**DEFAULT_EXPORT, **((gui_settings or {}).get("export") or {})}
    if ex.get("mode") == "screen" and not ex.get("picked"):      # 以前的預設，不是自己選的
        ex["mode"] = "box"
    ex["box"] = box_px(gui_settings)
    try:
        ex["w_cm"] = min(max(float(ex["w_cm"]), 2.0), 100.0)
        ex["h_cm"] = min(max(float(ex["h_cm"]), 2.0), 100.0)
    except (TypeError, ValueError):
        ex["w_cm"], ex["h_cm"] = DEFAULT_EXPORT["w_cm"], DEFAULT_EXPORT["h_cm"]
    if ex.get("font") not in EXPORT_FONTS:
        ex["font"] = DEFAULT_EXPORT["font"]
    return ex


def export_label(ex):
    """選單上顯示的文字。"""
    if ex.get("mode") == "box":
        w, h = ex.get("box") or (DEFAULT_STYLE["fig_w"], DEFAULT_STYLE["fig_h"])
        return f"固定 {w} × {h}（每張一樣大）"
    if ex.get("mode") != "fixed":
        return EXPORT_PRESETS[0][0]
    for label, size in EXPORT_PRESETS[1:]:
        if size == (ex["w_cm"], ex["h_cm"]):
            return label
    return f"{ex['w_cm']:g} × {ex['h_cm']:g} cm"


def export_font_pt(ex):
    f = ex.get("font", "同畫面")
    return None if f == "同畫面" else float(f.split()[0])

# v2.83.0（改進清單第 13 項）：一鍵換整組圖樣式：字的大小、資料線寬（lw，0 = 照分析畫的）、存圖大小一起換
STYLE_PRESETS = {
    "螢幕用（預設）": dict(style=dict(xlabel=12, ylabel=12, cbar=12, ticks=10, legend=8, title=11, lw=0),
                       export=dict(mode="box")),
    "論文用（單欄 8.5 cm）": dict(style=dict(xlabel=9, ylabel=9, cbar=9, ticks=8, legend=7, title=9, lw=1.0),
                            export=dict(mode="fixed", w_cm=8.5, h_cm=6.0, font="8 pt")),
    "論文用（雙欄 17 cm）": dict(style=dict(xlabel=10, ylabel=10, cbar=10, ticks=9, legend=8, title=10, lw=1.2),
                           export=dict(mode="fixed", w_cm=17.0, h_cm=12.0, font="9 pt")),
    # v2.116.0：簡潔 —— 上面、右邊的框線拿掉，格線很淡，刻度朝外（字的大小和螢幕用一樣）
    "簡潔（少框線、淡格線）": dict(style=dict(xlabel=12, ylabel=12, cbar=12, ticks=10, legend=8, title=11, lw=1.4, clean=True),
                           export=dict(mode="box")),
    "簡報用（字大、線粗）": dict(style=dict(xlabel=16, ylabel=16, cbar=14, ticks=13, legend=12, title=16, lw=2.2),
                          export=dict(mode="fixed", w_cm=25.4, h_cm=14.3, font="12 pt")),
}
# 曲線的顏色順序：None = 設定裡自己選的（或預設）
CYCLES = {
    "預設": None,
    "色盲也分得出來（Okabe–Ito）": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#000000"],
}

# 介面上的欄位：(key, 標籤)
FIELDS = [("xlabel", "X 標籤"), ("ylabel", "Y 標籤"), ("cbar", "色條標籤"),
          ("ticks", "刻度"), ("legend", "圖例"), ("title", "標題")]


def colorbar_axes(fig):
    out = set()
    for ax in fig.axes:
        for coll in list(ax.collections) + list(ax.images):
            cb = getattr(coll, "colorbar", None)
            if cb is not None:
                out.add(cb.ax)
    return out


def _is_twin(fig, ax):
    """和別的座標軸疊在同一個位置（twinx 的右邊 Y 軸…）：框線不能拿掉。"""
    try:
        b = ax.get_position().bounds
        return any(o is not ax and all(abs(u - v) < 1e-6 for u, v in zip(o.get_position().bounds, b)) for o in fig.axes)
    except Exception:
        return True


def _clean_axes(fig, ax, clean, skip, grid):
    """「簡潔」樣式：上、右框線拿掉，格線很淡，刻度朝外。色圖、3D、疊在一起的雙 Y 軸不動。換回別的樣式時還原。"""
    if skip or _is_twin(fig, ax):
        return False
    was = getattr(ax, "_lta_clean", False)
    if not clean and not was:
        return False
    for side in ("top", "right"):
        if side in ax.spines:
            ax.spines[side].set_visible(not clean)
    import matplotlib as mpl
    rc = mpl.rcParams
    ax.tick_params(direction="out" if clean else rc["xtick.direction"])
    if grid and not getattr(ax, "_lta_no_grid", False):
        ax.grid(True, alpha=0.22 if clean else float(rc["grid.alpha"]),
                linewidth=0.5 if clean else float(rc["grid.linewidth"]))
    ax._lta_clean = bool(clean)
    return True


def apply_style(fig, st):
    """把樣式套到圖上所有座標軸。"""
    st = {**DEFAULT_STYLE, **(st or {})}
    cbars = colorbar_axes(fig)
    for ax in fig.axes:
        if ax in cbars:
            ax.yaxis.label.set_size(st["cbar"])
            ax.xaxis.label.set_size(st["cbar"])
            ax.tick_params(labelsize=st["ticks"])
            continue
        is3d = getattr(ax, "name", "") == "3d"             # 3D 圖的 axison 是 False，但軸標籤一樣要套樣式
        if not ax.axison and not is3d:
            continue
        if is3d:
            ax.zaxis.label.set_size(st["ylabel"])
        is_map = any(getattr(c, "lta_grid", None) is not None for c in list(ax.collections) + list(ax.images))
        ax.grid(bool(st["grid"]) and not is_map and not getattr(ax, "_lta_no_grid", False))
        _clean_axes(fig, ax, bool(st.get("clean")), is_map or is3d, bool(st["grid"]))
        ax.xaxis.label.set_size(st["xlabel"])
        ax.yaxis.label.set_size(st["ylabel"])
        ax.tick_params(labelsize=st["ticks"])
        _line_widths(ax, float(st.get("lw") or 0))
        if ax.get_title():
            ax.title.set_size(st["title"])
        leg = ax.get_legend()
        if leg is not None:
            for t in leg.get_texts():
                t.set_fontsize(st["legend"])
            if leg.get_title() is not None:
                leg.get_title().set_fontsize(st["legend"] + 1)
            if is_map:                                     # v2.134.0：色圖上的圖例要有白底（以前黑字直接疊在深色上，看不到）
                leg.set_frame_on(True)
                leg.get_frame().set(facecolor="white", alpha=0.85, edgecolor="none")
                for t in leg.get_texts():
                    t.set_color("#111827")
    for leg in getattr(fig, "legends", []):
        for t in leg.get_texts():
            t.set_fontsize(st["legend"])


def settings_path():
    from .launcher import log_dir
    return os.path.join(log_dir(), "gui_settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        with open(settings_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _line_widths(ax, lw):
    """資料線的粗細（v2.83.0 樣式組）：lw = 0 → 回到分析畫的；> 0 → 有名字、有畫線的資料線都改成這個粗細
    （參考線、只有點的、輔助標記不動）。原本的粗細記在 line._lta_lw0。"""
    for ln in ax.lines:
        if ln.get_gid() == "nohover" or ln.get_linestyle() in ("None", "none", "", " "):
            continue
        lab = ln.get_label()
        if not lab or str(lab).startswith("_"):
            continue
        if not hasattr(ln, "_lta_lw0"):
            ln._lta_lw0 = ln.get_linewidth()
        ln.set_linewidth(lw if lw > 0 else ln._lta_lw0)
