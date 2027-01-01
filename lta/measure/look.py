"""量測介面的顏色（v2.148.0）：跟著主程式的主題走——深色、各種主題色都看得清楚。

量測的介面檔（gui、sweep_ui、pair_ui、verify_ui、unlock_ui、needs_ui、ranges_ui）不寫死色碼，一律從這裡拿（自我測試會擋）。
只有「■ 安全停止」的紅色是固定的：哪個主題都要一眼認得，不跟著主題變。
"""
from __future__ import annotations

STOP_RED = "#c62828"          # 安全停止（固定）
STOP_RED_DOWN = "#8e0000"
STOP_TEXT = "#ffffff"

NAMES = ("text", "muted", "faint", "ok", "error", "warn", "info", "accent", "soft", "on_accent", "card", "field", "bg",
         "border", "real_bg", "real_line", "real_ink", "plot1", "plot2")


def sign(side):
    """+I（1）、−I（−1）的顏色：和分析頁、存出來的 notebook 同一套（core/hues.py，v2.223.0）；深色版面亮一點。"""
    from ..core import hues as HU
    from ..gui import theme as T
    return T.mix_color(HU.SIGN[side], "#ffffff", 0.35) if T.DARK else HU.SIGN[side]


def c(name):
    """量測介面用的顏色。name：text 一般字、muted 說明小字、faint 做完的／不重要的、ok、error、warn、
    info 提示（主題的主色）、accent 主色、soft 主色的淡底、on_accent 主色上面的字、card／field／bg／border、
    plot1／plot2：即時圖的第一、第二條線；real_bg／real_line／real_ink：真實儀器時狀態列的底色、框和標籤上的字（琥珀色：提醒現在動的是真的儀器；
    紅色只留給安全停止）。"""
    from ..gui import theme as T
    a = T.ACCENTS["1D"]
    dark = bool(T.DARK)

    def lift(col):                       # 深色版面：狀態色調亮一點（深底上的原色太暗）
        return T.mix_color(col, "#ffffff", 0.35) if dark else col
    table = {
        "text": T.TEXT, "muted": T.MUTED, "faint": T.FAINT,
        "ok": lift(T.SUCCESS), "error": lift(T.ERROR), "warn": lift(T.WARNING),
        "info": a["text"] if dark else a["dark"], "accent": a["main"], "soft": a["soft"], "on_accent": a.get("on", "#ffffff"),
        "card": T.CARD, "field": T.FIELD, "bg": T.BG, "border": T.BORDER,
        "plot1": T.PLOT_CYCLE[0], "plot2": T.PLOT_CYCLE[1 % len(T.PLOT_CYCLE)],
        "real_bg": T.mix_color(T.WARNING, T.CARD, 0.84), "real_line": T.WARNING, "real_ink": "#1f1300",
    }
    return table[name]
