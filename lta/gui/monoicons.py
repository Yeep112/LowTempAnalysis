"""單色圖示（v2.83.0，改進清單第 11 項）：介面上的彩色 emoji 換成單色的字形（Windows、Mac 一樣大小、一樣基線，
舊的 Windows 不會變方框，和 Magic Tool 一致）。

做法：一個地方換 —— tkinter 建元件、configure、選單加項目都會經過 `Misc._options`，在那裡把 text / label 的 emoji 換掉。
程式裡的文字不用改（Ctrl+K 找功能、說明都照舊）；找功能「閃一下在哪裡」比對時也用同一個 mono()。
設定：⚙ 設定 → 外觀分頁的「圖示用單色字形」勾選（mono_icons，預設單色）。自我測試照原本的 emoji 文字找按鈕，所以測試時預設不換。
"""
from __future__ import annotations

import re

# 常用的 emoji → 單色字形（基本多語平面、一般字型都有）；沒列到的 emoji 直接拿掉
MAP = {
    "🎨": "◐", "📌": "⊙", "📝": "✎", "🔍": "⌕", "🔎": "⌕", "📘": "?", "🧪": "⚗", "🧺": "⊞", "🗂": "☰", "📊": "▤",
    "📜": "❯", "🌐": "◍", "🌡": "θ", "📅": "▦", "🏷": "#", "📨": "✉", "🔰": "☆", "🧰": "☰", "🤖": "◎", "🌙": "☾",
    "❄": "✱", "⬇": "↓", "🙈": "◌", "🕘": "◷", "⭐": "★", "📤": "⇪", "📥": "⇩", "✅": "✓", "❌": "✕", "❔": "?",
    "⚡": "ϟ", "🖼": "▣", "💾": "↓", "🗑": "✕", "📋": "⧉", "🔔": "♪", "🧲": "∩", "🧹": "⌫", "📄": "▭", "📁": "▭",
    "📂": "▭", "🔗": "∞", "🔒": "▪", "🔓": "▫", "🗺": "▦", "💡": "✦", "🔧": "⚙", "🛠": "⚙", "📈": "↗", "📉": "↘",
    "📐": "∠", "🧭": "✣", "⏱": "◷", "⌛": "◷", "⏳": "◷", "🔄": "⟳", "🔁": "⟳", "▶️": "▶", "⏸": "‖", "⏹": "■",
    "🚫": "⊘", "👁": "◉", "✨": "✦", "🆕": "＋", "📍": "⊙", "🎯": "◎", "🧾": "▭", "📦": "▣", "🗃": "▣", "🖥": "▭",
    "📱": "▯", "💬": "…", "🎚": "▥", "📓": "▤", "🔌": "⇥", "❓": "?", "🏠": "⌂", "🗓": "▦", "📖": "▭", "⬆": "↑", "👉": "→", "☁": "◌",
    "🔴": "●", "🔨": "⚙", "🎉": "★", "🎛": "⚙", "⛰": "▲", "⛶": "⤢", "📣": "!", "🔬": "⚗", "🧬": "≈", "🌀": "◌", "🔥": "!", "⚠️": "⚠", "ℹ️": "i",
}
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_KEEP = set("✂✗✘✔☑☐☒✈⚠⚙☆★✓✕✎✥✦✱✉☾☰⌂⌕⧉⊙⊞◐◑▤▦▭▣▶■‖⟳◷⇪⇩⌫∞∠∩θϟ✣↗↘♪⊘◉◍◌◎")
_KEEP |= {ch for v in MAP.values() for ch in v}      # v2.134.0：換過去的字形自己不能又被當成 emoji 拿掉（🧪 → ⚗ 以前變成空白的按鈕）
ON = {"on": False}
_ORIG = {}


def mono(text):
    """把字串裡的彩色 emoji 換成單色字形（ON 關掉時原樣回傳）。"""
    if not ON["on"] or not isinstance(text, str) or not text:
        return text
    for k, v in MAP.items():
        if k in text:
            text = text.replace(k, v)
    return _EMOJI.sub(lambda m: m.group(0) if m.group(0) in _KEEP else "", text)


def mono_always(text):
    """不管開關都換（測試、比對用）。"""
    was = ON["on"]
    ON["on"] = True
    try:
        return mono(text)
    finally:
        ON["on"] = was


def _fix(d):
    if isinstance(d, dict) and any(k in d for k in ("text", "label")):
        d = dict(d)
        for k in ("text", "label"):
            if isinstance(d.get(k), str):
                d[k] = mono(d[k])
    return d


def install(on=True):
    """打開 / 關掉單色圖示（換 tkinter.Misc._options；可以重複呼叫）。回傳現在的狀態。"""
    import tkinter
    if "_options" not in _ORIG:
        if getattr(getattr(tkinter, "Misc", None), "_options", None) is None:   # 不是標準的 tkinter（測試用的假 Tk）：不換
            ON["on"] = False
            return False
        _ORIG["_options"] = tkinter.Misc._options

        def _options(self, cnf, kw=None):
            if ON["on"]:
                cnf = _fix(cnf)
                kw = _fix(kw) if kw else kw
            return _ORIG["_options"](self, cnf, kw)
        tkinter.Misc._options = _options
    ON["on"] = bool(on)
    return ON["on"]
