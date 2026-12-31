"""顏色工具：解析 HEX / RGB、產生主色的深淺變化、介面配色預設組。"""
from __future__ import annotations

import re
from functools import lru_cache


def parse_color(text):
    """接受 '#e4572e'、'e4572e'、'#e52'、'rgb(228, 87, 46)'、'228,87,46'、'228 87 46'、
    '0.89, 0.34, 0.18'（0–1 小數）→ 回傳 '#rrggbb'。看不懂就丟出 ValueError。"""
    s = str(text).strip().lower()
    if not s:
        raise ValueError("沒有輸入顏色")
    m = re.fullmatch(r"#?([0-9a-f]{6})", s)
    if m:
        return "#" + m.group(1)
    m = re.fullmatch(r"#?([0-9a-f]{3})", s)
    if m:
        return "#" + "".join(c * 2 for c in m.group(1))
    nums = re.findall(r"[-+]?\d*\.?\d+", s)
    if len(nums) == 3:
        vals = [float(n) for n in nums]
        if all(0 <= v <= 1 for v in vals) and any("." in n for n in nums):
            vals = [v * 255 for v in vals]
        if all(0 <= v <= 255 for v in vals):
            return "#" + "".join(f"{int(round(v)):02x}" for v in vals)
    raise ValueError(f"看不懂的顏色：{text}（請用 #RRGGBB 或 R, G, B）")


def to_rgb(hex_color):
    h = parse_color(hex_color)[1:]
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def to_hex(rgb):
    return "#" + "".join(f"{max(0, min(255, int(round(v)))):02x}" for v in rgb)


def mix(c1, c2, t):
    """c1 與 c2 混合，t=0 → c1、t=1 → c2"""
    a, b = to_rgb(c1), to_rgb(c2)
    return to_hex([x + (y - x) * t for x, y in zip(a, b)])


def shades(main):
    """由一個主色產生 main / dark / soft / text 四種變化（介面用）。"""
    main = parse_color(main)
    return dict(main=main, dark=mix(main, "#000000", 0.18), soft=mix(main, "#ffffff", 0.88),
                text=mix(main, "#000000", 0.35))


def rgb_text(hex_color):
    r, g, b = to_rgb(hex_color)
    return f"{r}, {g}, {b}"


# 介面配色預設組：標題列、背景、1D 主色、2D 主色
# v2.76.0（使用者 2026-12-18「介面輕一點、乾淨一些、配色好看一點」）：預設改成白色標題列、更淡的底色和框線
THEME_PRESETS = {
    "清爽（預設）": dict(header="#ffffff", bg="#f4f6fb", accent_1d="#2563eb", accent_2d="#7c3aed"),
    "藍紫（深色標題）": dict(header="#18223d", bg="#eef2f8", accent_1d="#2563eb", accent_2d="#7c3aed"),
    "青綠": dict(header="#0f2f2e", bg="#edf5f4", accent_1d="#0d9488", accent_2d="#0284c7"),
    "暖橘": dict(header="#2c1c14", bg="#f7f2ec", accent_1d="#ea580c", accent_2d="#db2777"),
    "石墨": dict(header="#111827", bg="#f1f2f4", accent_1d="#475569", accent_2d="#6366f1"),
    "森林": dict(header="#14261b", bg="#eff4ef", accent_1d="#15803d", accent_2d="#a16207"),
    # v2.115.0：多兩套 —— 低彩度（長時間看不累）、高對比（投影、會議室的螢幕）
    "灰藍（低彩度）": dict(header="#27303d", bg="#eef0f3", accent_1d="#4f6d8f", accent_2d="#6f6a94"),
    "高對比（投影用）": dict(header="#000000", bg="#ffffff", accent_1d="#0033cc", accent_2d="#b00060"),
}

DEFAULT_PRESET = "清爽（預設）"
PRESET_ALIASES = {"藍紫（預設）": DEFAULT_PRESET}      # v2.75 以前的預設名稱 → 現在的預設


def is_light(c):
    """亮的顏色（白色標題列）→ 上面的按鈕、文字用深色。"""
    return luminance(parse_color(c)) > 0.5


DEFAULT_CYCLE = ["#2563eb", "#e4572e", "#17a398", "#f2a541", "#7c3aed", "#ef476f",
                 "#118ab2", "#8d6a9f", "#06d6a0", "#5c6b73"]


# ---------------------------------------------------------------------------
# 一個顏色 → 整套介面配色（設定 → 外觀）
# ---------------------------------------------------------------------------
import colorsys

# 名稱 → 基準色。淺色當背景、飽和色當主色、很深的顏色自動切成深色版面
LOOK_BASE = "#e9eef0"     # v2.141.0「液氦 × 鍍金」：預設的一整套（look_theme）
LOOK_DARK = "#0f1c22"     # v2.142.0：同一套的深色版
SWATCHES = {
    "液氦": LOOK_BASE,
    "液氦・夜": LOOK_DARK,
    "預設藍": "#eef2f8",
    "薰衣草紫": "#e9e5fb",
    "晴空藍": "#dfeafb",
    "薄荷綠": "#dff3e6",
    "蜜桃粉": "#fde4e4",
    "奶油黃": "#fbf2d3",
    "霧灰": "#eceef1",
    "暖米": "#f3ebdf",
    "深紫": "#5b4bc4",
    "夜藍": "#1c2638",
    "夜空": "#15173a",
    "暗林": "#14271e",
}


def _hls(c):
    r, g, b = (v / 255 for v in to_rgb(c))
    return colorsys.rgb_to_hls(r, g, b)


def _from_hls(h, l, s):
    return to_hex([v * 255 for v in colorsys.hls_to_rgb(h % 1.0, max(0, min(1, l)), max(0, min(1, s)))])


def luminance(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = to_rgb(c)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(c1, c2):
    a, b = sorted((luminance(c1), luminance(c2)), reverse=True)
    return (a + 0.05) / (b + 0.05)


@lru_cache(maxsize=512)
def legible(fg, bg, need=4.5):
    """小字在這個底色上看不看得清楚（4.5：1）：不夠就往黑或白靠，剛好夠就停；本來就夠的原樣（v2.216.0）。"""
    if contrast(fg, bg) >= need:
        return fg
    end = "#000000" if luminance(bg) > 0.179 else "#ffffff"          # 亮度 0.179：黑字、白字一樣清楚的地方，兩邊都至少 4.58：1
    return next((c for c in (mix(fg, end, k / 10) for k in range(1, 10)) if contrast(c, bg) >= need), end)


def readable_on(bg, prefer="#ffffff", dark="#111827"):
    """bg 上看得清楚的文字顏色。"""
    return prefer if contrast(bg, prefer) >= contrast(bg, dark) else dark


def describe_base(base):
    h, l, s = _hls(parse_color(base))
    if l <= 0.25:
        return "深色版面"
    if l >= 0.80:
        return "淺色背景"
    return "主色"


def _readable_accent(h, l, s, on="#ffffff", need=3.6):
    """同色相下，調暗到白字看得清楚為止。"""
    c = _from_hls(h, l, s)
    while contrast(c, on) < need and l > 0.18:
        l -= 0.03
        c = _from_hls(h, l, s)
    return c


def _second_hue(h):
    """2D 主色：暖色往洋紅偏，其他往藍紫偏。"""
    return h - 0.10 if (h < 0.2 or h > 0.9) else h + 0.11


def derive_theme(base, accent_1d=None, accent_2d=None):
    """由一個基準色產生介面需要的所有顏色。

    淺色（亮度 ≥ 0.80）→ 直接當背景，主色取同色相的飽和色；
    中間 → 當主色，背景用同色相的淡色；
    很深（亮度 ≤ 0.25）→ 深色版面。文字顏色依對比自動選。"""
    base = parse_color(base)
    h, l, s = _hls(base)
    grey = s < 0.12
    if l <= 0.25:                                   # ---- 深色版面
        bg = base
        card = _from_hls(h, l + 0.05, s * 0.8)
        acc = accent_1d or ("#60a5fa" if grey else _from_hls(h, 0.66, max(s, 0.65)))
        acc2 = accent_2d or ("#a78bfa" if grey else _from_hls(_second_hue(h), 0.68, max(s, 0.6)))
        t = dict(dark=True, BG=bg, CARD=card, BORDER=_from_hls(h, l + 0.14, s * 0.6),
                 HEADER=_from_hls(h, max(l - 0.05, 0.04), s), TEXT="#e5e7eb", MUTED="#a3acbd",
                 FAINT="#7b8496", HOVER=_from_hls(h, l + 0.09, s * 0.8),
                 STRIPE=_from_hls(h, l + 0.07, s * 0.8), SUBTLE=_from_hls(h, l + 0.08, s * 0.7),
                 FIELD=_from_hls(h, l + 0.10, s * 0.7), CHIP=_from_hls(h, l + 0.12, s * 0.6),
                 TEXT_BG=_from_hls(h, l + 0.03, s * 0.8))
        a1, a2 = acc, acc2
        acc_soft = lambda c: mix(c, card, 0.78)                     # noqa: E731
        acc_text = lambda c: mix(c, "#ffffff", 0.25)                # noqa: E731
    else:
        if l >= 0.80:                               # ---- 淺色：當背景
            bg = base
            a1 = accent_1d or ("#475569" if grey else _readable_accent(h, 0.46, max(s, 0.7)))
            hh = h
        else:                                       # ---- 中間：當主色
            a1 = accent_1d or base
            bg = _from_hls(h, 0.95, min(max(s, 0.25), 0.45)) if not grey else "#f1f2f4"
            hh = h
        a2 = accent_2d or ("#6366f1" if grey else _readable_accent(_second_hue(hh), 0.50, max(s, 0.6)))
        card = "#ffffff"
        t = dict(dark=False, BG=bg, CARD=card, BORDER=mix(bg, "#94a3b8", 0.22),
                 HEADER=mix(bg, "#ffffff", 0.65), TEXT="#1f2937",       # v2.134.0：標題列也是同一個色系（以前是很深的底，和淺色的畫面不搭）
                 MUTED="#6b7280", FAINT="#9ca3af", HOVER=mix(bg, "#ffffff", 0.55),
                 STRIPE=mix(bg, "#ffffff", 0.75), SUBTLE=mix(bg, "#ffffff", 0.6), FIELD="#ffffff",
                 CHIP=mix(bg, "#ffffff", 0.35), TEXT_BG=mix(bg, "#ffffff", 0.82))
        acc_soft = lambda c: mix(c, "#ffffff", 0.88)                # noqa: E731
        acc_text = lambda c: mix(c, "#000000", 0.35)                # noqa: E731
    _header_shades(t)
    t["ACCENTS"] = {}
    for key, c in (("1D", a1), ("2D", a2)):
        c = parse_color(c)
        t["ACCENTS"][key] = dict(main=c, dark=mix(c, "#000000", 0.18), soft=acc_soft(c), text=acc_text(c),
                                 on=readable_on(c))
    return t


def look_theme(accent_1d=None, accent_2d=None):
    """v2.141.0 預設配色「液氦 × 鍍金」：顏色從稀釋冷凍機來 —— 液氦的深藍綠（標題列）、霜（底色）、鍍金銅盤（只給主要動作和一條細線）；
    1D = 冷藍、2D = 干涉圖的紫紅。"""
    t = derive_theme(LOOK_BASE, accent_1d or "#17708a", accent_2d or "#8c3a6e")
    t.update(BORDER="#d3dce0", HEADER="#143d4a", TEXT="#14262e", MUTED="#586c75", FAINT="#93a3aa", HOVER="#f1f5f6", STRIPE="#f6f9fa", SUBTLE="#f2f6f7",
             CHIP="#e6edef", TEXT_BG="#f4f7f8", GOLD="#c9a04e", GOLD_DARK="#9a7328", GOLD_INK="#2b2008")
    _header_shades(t)
    t["HEADER_TEXT"], t["HEADER_2"], t["HEADER_MUTED"] = "#eaf3f4", "#225463", "#9dbcc4"
    return t


def look_dark(accent_1d=None, accent_2d=None):
    """「液氦」的深色版（v2.142.0）：暗的實驗室用。同樣的角色分配：深藍綠的底、冷藍、紫紅調亮，鍍金還是只給主要動作。"""
    t = derive_theme(LOOK_DARK, accent_1d or "#5bb8d0", accent_2d or "#cf7fb0")
    t.update(CARD="#16272e", BORDER="#2b424b", HEADER="#0a161b", TEXT="#e4eef0", MUTED="#a0b6bd", FAINT="#748b93", FIELD="#1d323a",
             GOLD="#d3ad5f", GOLD_DARK="#a37c30", GOLD_INK="#221904")
    for a in t["ACCENTS"].values():
        a["soft"] = mix(a["main"], t["CARD"], 0.76)
    _header_shades(t)
    t["HEADER_TEXT"], t["HEADER_2"], t["HEADER_MUTED"] = "#eaf3f4", "#1b343d", "#8fa9b1"
    return t


# 舊版設定（標題列、背景、1D、2D 四色）也還能用
def legacy_theme(header, bg, accent_1d, accent_2d):
    t = derive_theme(bg, accent_1d, accent_2d)
    t["HEADER"] = parse_color(header)
    _header_shades(t)
    return t


def _header_shades(t):
    """標題列上的文字、按鈕底色：深色標題列 → 白字、按鈕亮一點；白色標題列 → 深色字、按鈕是淡灰。"""
    t["HEADER_TEXT"] = readable_on(t["HEADER"])
    if is_light(t["HEADER"]):
        t["HEADER_TEXT"] = t.get("TEXT", "#1f2937")
        t["HEADER_2"] = mix(t.get("BG", "#f4f6fb"), "#94a3b8", 0.10)
        t["HEADER_MUTED"] = t.get("MUTED", "#6b7280")
    else:
        t["HEADER_2"] = mix(t["HEADER"], "#ffffff", 0.12)
        t["HEADER_MUTED"] = mix(t["HEADER"], t["HEADER_TEXT"], 0.62)
