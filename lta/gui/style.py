"""圖表樣式：格線、各種字體大小。畫完圖之後套用，改設定時不必重新計算。"""
from __future__ import annotations

import json
import os

DEFAULT_STYLE = dict(grid=True, xlabel=12, ylabel=12, cbar=12, ticks=10, legend=8, title=11,
                     layout="左右並排（可捲動）", panel_w=520, panel_h=380,
                     size_mode="填滿視窗", fig_w=1400, fig_h=800)
SIZE_MODES = ["填滿視窗", "固定大小"]
LAYOUTS = ["左右並排（可捲動）", "上下排列（可捲動）", "縮放填滿視窗"]

# 存圖大小（跟畫面上看到的大小分開）：(選單文字, (寬 cm, 高 cm)) ；None = 跟畫面一樣
EXPORT_PRESETS = [("同畫面大小", None),
                  ("8.5 × 6 cm（論文單欄）", (8.5, 6.0)),
                  ("17 × 12 cm（論文雙欄）", (17.0, 12.0)),
                  ("12 × 9 cm", (12.0, 9.0))]
EXPORT_FONTS = ["同畫面", "6 pt", "7 pt", "8 pt", "9 pt", "10 pt", "12 pt"]
DEFAULT_EXPORT = dict(mode="screen", w_cm=8.5, h_cm=6.0, font="8 pt")


def export_cfg(gui_settings):
    ex = {**DEFAULT_EXPORT, **((gui_settings or {}).get("export") or {})}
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
    if ex.get("mode") != "fixed":
        return EXPORT_PRESETS[0][0]
    for label, size in EXPORT_PRESETS[1:]:
        if size == (ex["w_cm"], ex["h_cm"]):
            return label
    return f"{ex['w_cm']:g} × {ex['h_cm']:g} cm"


def export_font_pt(ex):
    f = ex.get("font", "同畫面")
    return None if f == "同畫面" else float(f.split()[0])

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
        ax.grid(bool(st["grid"]) and not is_map)
        ax.xaxis.label.set_size(st["xlabel"])
        ax.yaxis.label.set_size(st["ylabel"])
        ax.tick_params(labelsize=st["ticks"])
        if ax.get_title():
            ax.title.set_size(st["title"])
        leg = ax.get_legend()
        if leg is not None:
            for t in leg.get_texts():
                t.set_fontsize(st["legend"])
            if leg.get_title() is not None:
                leg.get_title().set_fontsize(st["legend"] + 1)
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
