"""每個視窗的標題列和底色（v2.166.0，使用者 2026-12-26：所有介面都可以繼續美化）。

· Windows 11：標題列換成軟體標題區的顏色（Windows 自己的設定：DwmSetWindowAttribute），主視窗的標題列和下面那一塊連成一片，
  六十幾個小視窗也一眼看得出是這個軟體的。Windows 10 只能選深色或淺色的標題列：照標題區的深淺選。Mac、Linux 不動。
· 沒有指定底色的視窗：用卡片的底色（以前是 Tk 預設的灰，量測的幾個視窗左右各露出一條灰邊）；焦點框用主色（以前是黑的）。
只改外觀，換不成就照系統原本的樣子。
"""
from __future__ import annotations

import sys

from ..core.quiet import swallowed as _swallowed
from . import theme as T

CAPTION, TEXT, BORDER, CORNER = 35, 36, 34, 33          # Windows 11（22000 起）
DARK_BAR = (20, 19)                         # Windows 10：深色標題列（舊的版本編號是 19）


def _ref(color):
    """#rrggbb → Windows 的 COLORREF（藍綠紅倒過來）。"""
    c = str(color).lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    return r | g << 8 | b << 16


def wanted():
    """標題列要的顏色：(底, 字, 是不是深色)。"""
    from .colors import is_light
    back, ink = str(T.HEADER), str(T.HEADER_TEXT)
    return back, ink, not is_light(back)


def paint(win):
    """換這個視窗的標題列。回傳 "11"（顏色換好了）、"10"（只換深淺）、""（沒換）。"""
    if sys.platform != "win32":
        return ""
    try:
        tip = str(win.wm_overrideredirect() or "0") not in ("0", "False")      # 滑鼠提示：沒有標題列，只換圓角和邊線
        if tip and not getattr(win, "_lta_tip", False):
            return ""
        import ctypes
        from ctypes import wintypes
        user, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
        user.GetParent.argtypes, user.GetParent.restype = [wintypes.HWND], wintypes.HWND
        inner = int(win.winfo_id())
        hwnd = user.GetParent(inner) or inner

        def put(what, value):
            v = ctypes.c_int(int(value))
            return dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), wintypes.DWORD(what), ctypes.byref(v), ctypes.sizeof(v)) == 0
        if tip:
            put(CORNER, 3)                                   # 3 = 小圓角
            put(BORDER, _ref(T.mix_color(T.BORDER, T.TEXT, 0.22)))
            return "tip"
        back, ink, dark = wanted()
        if put(CAPTION, _ref(back)):
            put(TEXT, _ref(ink))
            put(BORDER, _ref(T.mix_color(back, T.BORDER, 0.35)))
            return "11"
        return "10" if any(put(k, dark) for k in DARK_BAR) else ""
    except Exception:
        _swallowed()
        return ""


def install(root):
    """之後開的每個視窗都換；現在開著的也換（換配色時再叫一次）。"""
    try:
        root.option_add("*Toplevel.background", T.CARD, "startupFile")
        for cls in ("Toplevel", "Frame", "Label", "Canvas", "Listbox", "Text", "Entry"):      # 有鍵盤焦點時的外框：主色（Tk 預設是黑的，Ctrl+K 的視窗一圈黑框）
            root.option_add(f"*{cls}.highlightColor", T.ACCENTS["1D"]["main"], "startupFile")
        if not getattr(root, "_lta_winlook", False):
            root._lta_winlook = True
            root.bind_class("Toplevel", "<Map>", lambda e: paint(e.widget), add="+")
            root.bind_class(root.winfo_class(), "<Map>", lambda e: paint(e.widget), add="+")      # 綁在類別上：綁在主視窗上的話，裡面每個元件出現都會叫一次
        for w in [root] + [w for w in root.winfo_children() if w.winfo_class() == "Toplevel"]:
            if w.winfo_ismapped():
                paint(w)
    except Exception:
        _swallowed()
