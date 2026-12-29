"""單色圖示（v2.83.0，改進清單第 11 項）：介面上的彩色 emoji 換成單色的字形（Windows、Mac 一樣大小、一樣基線，
舊的 Windows 不會變方框，和 Magic Tool 一致）。

做法：一個地方換 —— tkinter 建元件、configure、選單加項目都會經過 `Misc._options`，在那裡把 text / label 的 emoji 換掉。
程式裡的文字不用改（Ctrl+K 找功能、說明都照舊）；找功能「閃一下在哪裡」比對時也用同一個 mono()。
設定：⚙ 設定 → 外觀分頁的「圖示用單色字形」勾選（mono_icons，預設單色）。自我測試照原本的 emoji 文字找按鈕，所以測試時預設不換。
"""
from __future__ import annotations

import re

from ..core.quiet import swallowed as _swallowed

# 常用的 emoji → 單色字形（基本多語平面、一般字型都有）；沒列到的 emoji 直接拿掉
MAP = {
    "🎨": "◐", "📌": "⊙", "📝": "✎", "🔍": "⌕", "🔎": "⌕", "📘": "?", "🧪": "⚗", "⚛": "◎", "🧺": "⊞", "🗂": "☰", "📊": "▤",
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
_KEEP = set("◫✂✗✘✔☑☐☒✈⚠⚙☆★✓✕✎✥✦✱✉☾☰⌂⌕⧉⊙⊞◐◑▤▦▭▣▶■‖⟳◷⇪⇩⌫∞∠∩θϟ✣↗↘♪⊘◉◍◌◎")
_KEEP |= {ch for v in MAP.values() for ch in v}      # v2.134.0：換過去的字形自己不能又被當成 emoji 拿掉（🧪 → ⚗ 以前變成空白的按鈕）
ON = {"on": False}
DRAWN = {"on": False}     # v2.141.0：按鈕、選單開頭的符號換成自己畫的圖示（gui/icons.py）
BUTTONS = ("ttk::button", "button", "ttk::menubutton", "menubutton")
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


def _icon_color(w, style):
    from . import theme as T
    if "Accent" in style:
        return next(iter(T.ACCENTS.values())).get("on", "#ffffff")
    return T.HEADER_TEXT if "Header" in style or "Find" in style else T.mix_color(T.TEXT, T.MUTED, 0.25)


def _on_soft(w, d):
    """放在淡主色底上的按鈕、輸入框：換成角落接那個底色的樣式（"On.…"）。"""
    kind = getattr(w, "widgetName", "")
    if kind not in ("ttk::button", "ttk::entry", "ttk::combobox") or not isinstance(d, dict) or getattr(w, "_lta_soft", None) is False:
        return d
    if "style" not in d and hasattr(w, "_lta_soft"):
        return d
    from . import skin, theme as T
    if not hasattr(w, "_lta_soft"):
        try:
            w._lta_soft = str(w.master.cget("bg")) in [a["soft"] for a in T.ACCENTS.values()]
        except Exception:                                     # 上一層是 ttk 的（沒有 bg）
            w._lta_soft = False
    st = str(d.get("style") or {"ttk::entry": "TEntry", "ttk::combobox": "TCombobox"}.get(kind, ""))
    return dict(d, style="On." + st) if w._lta_soft and st in skin.ON_SOFT else d


def _draw(w, d):
    """按鈕、選單項目：開頭是認得的符號 → 圖示＋文字；不是 → 照舊。文字換了，圖示跟著換或拿掉。"""
    kind = getattr(w, "widgetName", "")
    if kind in ("checkbutton", "radiobutton") and isinstance(d, dict) and "variable" in d and "indicatoron" not in d and not getattr(w, "_lta_ck", None):
        from . import skin, theme as T                    # tk 的勾選框（不是 ttk 的）：換成同一套外皮
        back = str(d.get("bg") or d.get("background") or T.CARD)
        off, sel = skin.tick(w, "check" if kind == "checkbutton" else "radio", back)
        w._lta_ck = (off, sel)
        d = dict(d, image=str(off), selectimage=str(sel), indicatoron=False, compound="left", bd=0, relief="flat", overrelief="flat", offrelief="flat",
                 selectcolor=back, highlightthickness=0, padx=2, pady=1)
        if isinstance(d.get("text"), str):
            d["text"] = " " + d["text"]
        return d
    if kind in ("checkbutton", "radiobutton") and isinstance(d, dict) and getattr(w, "_lta_ck", None) and isinstance(d.get("text"), str):
        return dict(d, text=" " + d["text"].strip())
    key = "text" if kind in BUTTONS else "label" if kind == "menu" else None
    if key is None or not isinstance(d, dict):
        return d
    if key not in d:
        if "style" in d and getattr(w, "_lta_icon", None):          # 換成主色 / 一般：圖示的顏色也要換
            from . import icons as IC
            img = IC.image(w, w._lta_icon[0], w._lta_icon[1], _icon_color(w, str(d["style"])))
            if img is not None:
                d = dict(d, image=str(img))
        return d
    raw = d[key]
    if not isinstance(raw, str) or not raw or "image" in d:
        return d
    from . import icons as IC
    lead = next((m for m in ("✓ ", "　 ") if raw.startswith(m)), "")
    body = raw[len(lead):]
    glyph = next((g for g in IC.GLYPH if body.startswith(g)), None)
    if glyph is None:
        if getattr(w, "_lta_icon", None) and kind != "menu":
            w._lta_icon = None
            d = dict(d, image="")
        return d
    from . import theme as T
    style = str(d.get("style") or "")
    if not style and kind.startswith("ttk"):
        try:
            style = str(w.cget("style"))
        except Exception:
            style = ""
    size = 17 if "Header" in style else 16
    color = T.TEXT if kind == "menu" else _icon_color(w, style)
    img = IC.image(w, IC.GLYPH[glyph], size, color)
    if img is None:
        return d
    rest = body[len(glyph):].replace(chr(0xfe0f), "").strip()
    if kind != "menu":
        w._lta_icon = (IC.GLYPH[glyph], size)
    return dict(d, **{key: lead + (" " + rest if rest else ""), "image": str(img), "compound": "left" if rest else "image"})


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
                if DRAWN["on"]:
                    try:
                        if kw:
                            kw = _draw(self, _on_soft(self, kw))
                        else:
                            cnf = _draw(self, _on_soft(self, cnf))
                    except Exception:
                        _swallowed()
                cnf = _fix(cnf)
                kw = _fix(kw) if kw else kw
            return _ORIG["_options"](self, cnf, kw)
        tkinter.Misc._options = _options
    ON["on"] = bool(on)
    return ON["on"]
