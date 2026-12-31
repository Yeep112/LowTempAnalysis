"""介面配色與字型。想換顏色改這裡就好。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import matplotlib
from cycler import cycler

# ---- 配色 ----
BG = "#f4f6fb"           # 視窗底色（v2.76.0 起更淡）
CARD = "#ffffff"         # 卡片
BORDER = "#e1e6ee"
HEADER = "#ffffff"       # 頂部（v2.76.0 起白色；「藍紫（深色標題）」是以前的深藍）
HEADER_2 = "#f0f2f6"     # 頂部按鈕
HEADER_TEXT = "#1f2937"
HEADER_MUTED = "#6b7280"
TEXT = "#1f2937"
MUTED = "#6b7280"
FAINT = "#9ca3af"          # 刻意變淡的：不能用、停用、找不到檔案（字看不清楚沒關係）
NOTE = "#6b7280"           # 說明用的小字：比 MUTED 淡一點，在卡片、輸入框上都有 4.5：1（v2.217.0；以前用 FAINT，只有 2.6：1，投影時看不清楚）
HOVER = "#f3f6fc"
STRIPE = "#f8fafd"
SUBTLE = "#f8fafc"       # 樣式列等淡底
FIELD = "white"          # 輸入框
CHIP = "#f1f4f9"         # 小標籤底色
TEXT_BG = "#f8fafc"      # 文字結果底色
DARK = False             # 深色版面
PLOT_FONT_SAME = True    # v2.83.0：圖上的英文數字也用中文字型（一致）
GOLD = "#c9a04e"         # v2.141.0：鍍金 —— 只用在「繪圖」和標題列下面那條線（一個畫面一個主角）
GOLD_DARK = "#9a7328"
GOLD_INK = "#2b2008"
SUCCESS = "#16a34a"
WARNING = "#d97706"
ERROR = "#dc2626"
_STATUS = dict(SUCCESS=SUCCESS, WARNING=WARNING, ERROR=ERROR)      # 換配色時從這裡重新調（apply_theme）

# 1D / 2D 各一個主色，切換分頁時整個介面跟著換色
ACCENTS = {
    "1D": dict(main="#2563eb", dark="#1d4ed8", soft="#e6eeff", text="#1e40af", on="#ffffff"),
    "2D": dict(main="#7c3aed", dark="#6d28d9", soft="#efe7ff", text="#5b21b6", on="#ffffff"),
}

# 清單上量測模式的顏色
MODE_COLORS = {"current_bias": "#1d4ed8", "voltage_bias": "#047857", "transfer": "#b45309", "generic": "#6b7280",
               "2D": "#6d28d9"}

# 圖的顏色循環
PLOT_CYCLE = ["#2563eb", "#e4572e", "#17a398", "#f2a541", "#7c3aed", "#ef476f",
              "#118ab2", "#8d6a9f", "#06d6a0", "#5c6b73"]
PLOT_CYCLE_DEFAULT = list(PLOT_CYCLE)
# v2.83.0：深色模式的圖區（介面是深色時；存圖、複製圖換回 PLOT_LIGHT 的白底）
PLOT_DARK = dict(bg="#1b2130", edge="#5b6577", label="#cbd2dc", title="#e5e7eb", grid="#2b3444", tick="#aab2bf")
PLOT_LIGHT = dict(bg="#ffffff", edge="#a3acb9", label="#374151", title="#1f2937", grid="#e8ecf2", tick="#4b5563")

FONT_FAMILY = "TkDefaultFont"
MONO_FAMILY = "Consolas"
NUM_FAMILY = ""          # v2.141.0：數字、單位用的字型（儀表的 DIN 體）；沒有 → 介面字型


def pick_fonts(tkfont):
    """依系統可用字型挑中文介面字型與等寬字型。"""
    global FONT_FAMILY, MONO_FAMILY, NUM_FAMILY
    fams = set(tkfont.families())
    for f in ("Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC",
              "Noto Sans TC", "Segoe UI"):
        if f in fams:
            FONT_FAMILY = f
            break
    for f in ("Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono"):
        if f in fams:
            MONO_FAMILY = f
            break
    NUM_FAMILY = next((f for f in ("Bahnschrift", "DIN Alternate", "Barlow", "D-DIN") if f in fams), "")


def mix_color(c1, c2, t):
    from .colors import mix
    return mix(c1, c2, t)


def font(size=10, weight="normal"):
    return (FONT_FAMILY, size, weight)


def num(size=10, weight="normal"):
    """數字（結果卡、run 編號、版本）：儀表上的 DIN 體。中文字系統會自動換回中文字型。"""
    return (NUM_FAMILY or FONT_FAMILY, size, weight)


def desc_size():
    """說明小字的大小（v2.116.0 字級層次）：螢幕夠高（可用高度 ≥ 1000）用 9，不然 8（矮螢幕要省高度）。"""
    try:
        return 9 if int((SCREEN.get("logical") or (0, 0))[1]) >= 1000 else 8
    except (TypeError, ValueError, IndexError):
        return 8


# ---------------------------------------------------------------------------
# 介面大小（依螢幕自動判斷，或在設定裡選 80%–175%）
# ---------------------------------------------------------------------------
UI_FACTOR = 1.0       # 使用者選的（或自動判斷的）倍率
PX = 1.0              # 像素倍率 = Windows 縮放 × UI_FACTOR（欄寬、分隔線、對話框大小用）
SCREEN = {}           # 偵測到的螢幕資訊
_BASE_DPI = None      # 第一次偵測到的 DPI（之後改 tk scaling 不會影響它）
SCALE_CHOICES = [("自動（依螢幕判斷）", "auto"), ("80%", 0.8), ("90%", 0.9), ("100%", 1.0), ("110%", 1.1),
                 ("125%", 1.25), ("150%", 1.5), ("175%", 1.75)]


def px(n):
    """設計時的像素數 → 這台螢幕上實際要用的像素數。"""
    return int(round(n * PX))


def detect_screen(root):
    """螢幕解析度、Windows 縮放 → 建議的介面大小。"""
    global _BASE_DPI
    if _BASE_DPI is None:
        try:
            _BASE_DPI = float(root.winfo_fpixels("1i"))
        except Exception:
            _BASE_DPI = 96.0
        if not (48 <= _BASE_DPI <= 480):
            _BASE_DPI = 96.0
    try:
        sw, sh = int(root.winfo_screenwidth()), int(root.winfo_screenheight())
    except Exception:
        sw, sh = 1920, 1080
    win_scale = _BASE_DPI / 96.0
    lw, lh = sw / win_scale, sh / win_scale          # Windows 縮放後實際可用的「邏輯」大小
    # Windows 的縮放已經考慮了文字大小；這裡只補兩種情況：
    #   高解析度卻沒放大（例如 4K 用 100%）→ 字太小，放大；可用畫面太小（筆電）→ 縮小一點才放得下
    if lh >= 2000:
        auto, why = 1.5, "高解析度但 Windows 沒有放大（例如 4K 用 100%），放大文字才看得清楚"
    elif lh >= 1600:
        auto, why = 1.25, "高解析度、Windows 縮放偏低，放大一點文字才不會太小"
    elif lw < 1400 or lh < 820:
        auto, why = 0.9, "可用畫面較小（例如筆電），縮小一點放得下"
    else:
        auto, why = 1.0, "一般螢幕，Windows 縮放已經合適"
    return dict(width=sw, height=sh, dpi=_BASE_DPI, win_scale=win_scale, logical=(round(lw), round(lh)),
                auto=auto, why=why)


def apply_scaling(root, setting="auto"):
    """設定介面大小：字型（tk scaling）與像素尺寸（px）一起放大縮小；圖也會跟著。"""
    global UI_FACTOR, PX, SCREEN
    SCREEN = detect_screen(root)
    try:
        f = SCREEN["auto"] if setting in (None, "", "auto") else float(setting)
    except (TypeError, ValueError):
        f = SCREEN["auto"]
    f = min(max(f, 0.6), 2.5)
    UI_FACTOR = f
    PX = SCREEN["win_scale"] * f
    try:
        root.tk.call("tk", "scaling", SCREEN["dpi"] / 72.0 * f)
    except Exception:
        _swallowed()
    return SCREEN


def scale_label(setting):
    for label, v in SCALE_CHOICES:
        if v == setting or (v != "auto" and setting not in (None, "", "auto") and abs(float(v) - float(setting)) < 1e-6):
            return label
    return SCALE_CHOICES[0][0]


def header_is_light():
    """標題列是亮的（v2.76.0 預設的白色）→ 標題列下面畫一條細線分開、按鈕用深色字。"""
    try:
        from .colors import is_light
        return is_light(HEADER)
    except Exception:
        return False


def fx_on():
    """外觀效果（回饋性按鈕、漸層、動態島）有沒有開：⚙ 設定 →「外觀效果」（fx.ON）。"""
    try:
        from . import fx
        return bool(fx.ON)
    except Exception:
        return False


_LOOK: dict = {}          # tkapp → (主色以外的樣子, 主色)：只換主色時不用整個重排


def _only_accent(style, accent):
    """只有主色變（切換 1D ↔ 2D）時，叫 ttk「重畫」看得到的元件就好（v2.171.0，使用者 2026-12-27 收更新時量到切換要 1.5 秒才有反應）。
    樣式只要改一個顏色，Tk 本來會對視窗裡每一個元件（一千多個，看不到的也算）送 <<ThemeChanged>>，每一個都重新算大小、整個視窗再排一次。
    字、間距、大小一樣，只有顏色不同，不用重排。第一次、換配色、換縮放、開關外觀效果：照 Tk 原本的做。"""
    tk_ = style.tk
    rest = (PX, CARD, BG, BORDER, TEXT, MUTED, FAINT, NOTE, HEADER, HEADER_2, HEADER_TEXT, FIELD, SUBTLE, ERROR, fx_on(), font(10))
    was = _LOOK.get(tk_)
    _LOOK[tk_] = (rest, accent)
    try:
        tk_.eval(_QUIET)
        tk_.eval(f"set ::lta_only_accent {int(was is not None and was[0] == rest)}")
    except Exception:
        _swallowed()


_QUIET = """
if {[info procs ::ttk::ltaThemeChanged] eq ""} {
    ::ttk::style theme names
    catch {auto_load ::ttk::ThemeChanged}
    rename ::ttk::ThemeChanged ::ttk::ltaThemeChanged
    proc ::ttk::ThemeChanged {} {
        if {!$::lta_only_accent} { return [::ttk::ltaThemeChanged] }
        set ::lta_only_accent 0
        set q [list .]
        while {[llength $q]} {
            set next {}
            foreach w $q {
                if {![winfo exists $w] || ![winfo ismapped $w]} continue
                if {[string match {T[A-Z]*} [winfo class $w]] || [winfo class $w] eq "Treeview"} { event generate $w <Expose> }
                foreach c [winfo children $w] { lappend next $c }
            }
            set q $next
        }
    }
}
"""


def setup_ttk(style, accent):
    """ttk 元件樣式（clam 主題可以自由上色）。切換 1D/2D 時重新呼叫以更新主色。"""
    a = ACCENTS[accent]
    _only_accent(style, accent)
    if "clam" in style.theme_names() and style.theme_use() != "clam":       # 已經是就不要再換一次：Tk 會叫每一個元件重新排版
        style.theme_use("clam")
    style.configure(".", background=CARD, foreground=TEXT, font=font(10), bordercolor=BORDER,
                    focuscolor=a["main"])
    style.configure("TFrame", background=CARD)
    style.configure("TLabel", background=CARD, foreground=TEXT)
    style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=font(9))
    style.configure("TCheckbutton", background=CARD, foreground=TEXT)
    style.map("TCheckbutton", background=[("active", CARD)],
              indicatorcolor=[("selected", a["main"]), ("!selected", FIELD)])
    style.configure("TRadiobutton", background=CARD, foreground=TEXT)
    style.map("TRadiobutton", background=[("active", CARD)],
              indicatorcolor=[("selected", a["main"]), ("!selected", FIELD)])
    style.configure("TEntry", fieldbackground=FIELD, foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER, lightcolor=BORDER,
                    darkcolor=BORDER, padding=(6, 4))
    style.map("TEntry", bordercolor=[("focus", a["main"])], lightcolor=[("focus", a["main"])])
    style.configure("Bad.TEntry", fieldbackground="#fde8e8", foreground=TEXT, bordercolor=ERROR, lightcolor=ERROR,
                    darkcolor=ERROR, padding=(6, 4))         # 參數格式不對時標紅
    style.configure("Auto.TEntry", fieldbackground=FIELD, foreground=NOTE, insertcolor=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, padding=(6, 4))   # 自動算出來的值（灰字，可以直接改）
    style.map("Auto.TEntry", bordercolor=[("focus", a["main"])], lightcolor=[("focus", a["main"])])
    style.configure("Find.TEntry", fieldbackground=FIELD, foreground=MUTED, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, padding=(8, 4))    # 標題列的「🔍 找功能」（v2.76.0）
    style.map("Find.TEntry", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", MUTED)],
              bordercolor=[("hover", a["main"]), ("focus", a["main"])], lightcolor=[("hover", a["main"])])
    style.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=TEXT, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, arrowcolor=MUTED, padding=(6, 3))
    style.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              bordercolor=[("focus", a["main"])], selectbackground=[("readonly", FIELD)],
              selectforeground=[("readonly", TEXT)])

    # 按鈕
    # v2.115.0「回饋性按鈕」（使用者 2026-12-23）：滑過變亮、按下變深（以前兩個是同一個顏色，看不出按下去了）；
    # 放開後多亮 0.1 秒在 fx.install_feedback。外觀效果關掉 → 和以前一樣。
    fb = fx_on()
    hot = mix_color(a["main"], "#ffffff", 0.14) if fb else a["dark"]         # 主要按鈕滑過
    soft_down = mix_color(a["soft"], a["main"], 0.22) if fb else a["soft"]   # 淡色按鈕按下
    style.configure("Accent.TButton", background=a["main"], foreground=a.get("on", "white"), borderwidth=0,
                    focusthickness=0, padding=(16, 8), font=font(10, "bold"))
    style.map("Accent.TButton", background=[("pressed", a["dark"]), ("active", hot)])
    style.configure("SmallAccent.TButton", background=a["main"], foreground=a.get("on", "white"), borderwidth=0,
                    focusthickness=0, padding=(8, 3), font=font(9, "bold"))
    off = mix_color(a["main"], CARD, 0.72)                   # 不能按的時候要看得出來
    style.map("SmallAccent.TButton", background=[("disabled", off), ("pressed", a["dark"]), ("active", hot)],
              foreground=[("disabled", a.get("on", "white"))])
    style.configure("Ghost.TButton", background=CARD, foreground=a["text"], borderwidth=1,
                    bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD, padding=(10, 7))
    style.map("Ghost.TButton", background=[("pressed", soft_down), ("active", a["soft"])],
              bordercolor=[("active", a["main"])])
    style.configure("Small.TButton", background=CARD, foreground=MUTED, borderwidth=1,
                    bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD, padding=(8, 3), font=font(9))
    style.map("Small.TButton", background=[("pressed", soft_down), ("active", a["soft"])],
              foreground=[("active", a["text"])], bordercolor=[("pressed", a["main"])] if fb else [])
    style.configure("Header.TButton", background=HEADER_2, foreground=HEADER_TEXT, borderwidth=0,
                    padding=(12, 6))
    if header_is_light():                          # 白色標題列：滑過去是淡主色底、主色字（不是整塊深藍）
        style.map("Header.TButton", background=[("pressed", soft_down), ("active", a["soft"])],
                  foreground=[("active", a["text"])])
    else:
        style.map("Header.TButton", background=[("pressed", a["dark"]), ("active", a["main"])])

    style.configure("TMenubutton", background=CARD, foreground=a["text"], bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
                    arrowcolor=MUTED, padding=(10, 6), relief="flat")      # v2.135.0：量測頁的「⋯ 更多」和旁邊的按鈕一樣
    style.map("TMenubutton", background=[("active", a["soft"]), ("pressed", soft_down)])
    # 清單
    # v2.115.0：列高一點、選取列顏色深一點（一眼看得到選了哪幾筆）、表頭字深一點；按表頭有按下去的顏色
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
                    rowheight=px(28 if fb else 26), borderwidth=0, font=font(10))
    style.map("Treeview", background=[("selected", mix_color(a["soft"], a["main"], 0.12) if fb else a["soft"])],
              foreground=[("selected", a["text"])])
    style.configure("Treeview.Heading", background=SUBTLE, foreground=mix_color(MUTED, TEXT, 0.45) if fb else MUTED,
                    relief="flat", borderwidth=0, font=font(9, "bold"), padding=(4, 6 if fb else 5))
    style.map("Treeview.Heading", background=[("pressed", soft_down), ("active", a["soft"])])
    # v2.213.0：run 清單的格子左右多留一點（Tk 固定 4 個像素，200 % 的螢幕上「30401」和「B⊥×I→V」黏在一起）；表頭跟著對齊
    style.configure("Runs.Treeview.Cell", padding=(px(3), 0))
    style.configure("Runs.Treeview.Heading", padding=(4 + px(3), 6 if fb else 5))
    for orient in ("Vertical", "Horizontal"):
        # v2.134.0：平的捲軸，沒有凸起的亮邊（深色版面上以前是一圈白線）；滑過去深一點
        style.configure(f"{orient}.TScrollbar", background=BORDER, troughcolor=CARD, borderwidth=0,
                        arrowcolor=MUTED, gripcount=0, bordercolor=CARD, lightcolor=BORDER, darkcolor=BORDER)
        style.map(f"{orient}.TScrollbar", background=[("disabled", CARD), ("active", mix_color(BORDER, MUTED, 0.45))],
                  lightcolor=[("disabled", CARD)], darkcolor=[("disabled", CARD)])
    style.configure("TNotebook", background=BG, borderwidth=0, bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD)      # 深色版面以前外框是一圈白線（v2.166.0）
    style.configure("TNotebook.Tab", background=SUBTLE, foreground=MUTED, padding=(12, 5))
    style.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", a["text"])])
    style.configure("TSpinbox", fieldbackground=FIELD, foreground=TEXT, arrowcolor=MUTED, bordercolor=BORDER)
    style.configure("TPanedwindow", background=BG)
    style.configure("Sash", sashthickness=8, background=BG)
    try:                                              # v2.141.0：自己畫的圓角外皮（外觀效果關掉 → 上面設的 clam 樣子）
        from . import skin
        if fb:
            skin.apply(style, accent)
        else:
            skin.restore(style)
    except Exception:
        _swallowed()
    return a


_CJK_ADDED = None


def _windows_cjk_fonts():
    """直接把 Windows 的中文字型檔加進 matplotlib（舊版 matplotlib 不會自動讀 .ttc）。只做一次（讀字型檔很慢）。"""
    global _CJK_ADDED
    if _CJK_ADDED is not None:
        return list(_CJK_ADDED)
    import os
    from matplotlib import font_manager
    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    names = []
    for fn in ("msjh.ttc", "msjhbd.ttc", "msjh.ttf", "msyh.ttc", "msyhbd.ttc", "mingliu.ttc",
               "kaiu.ttf", "simhei.ttf"):
        path = os.path.join(fonts_dir, fn)
        if os.path.exists(path):
            try:
                font_manager.fontManager.addfont(path)
                name = font_manager.FontProperties(fname=path).get_name()
                if name not in names:
                    names.append(name)
            except Exception:
                _swallowed()
    _CJK_ADDED = list(names)
    return names


PLOT_CJK_FONT = ""        # 使用者在設定裡選的圖中中文字型（空白 = 自動）
_CJK_HINTS = ("JhengHei", "YaHei", "MingLiU", "PMingLiU", "DFKai", "KaiTi", "SimHei", "SimSun", "Ming",
              "CJK", "PingFang", "Heiti", "Hiragino", "Noto Sans TC", "Noto Sans SC", "Source Han",
              "Arial Unicode", "Microsoft JhengHei", "Yu Gothic", "Meiryo", "Malgun")


def cjk_font_candidates():
    """matplotlib 找得到、看起來有中文字的字型名稱。"""
    from matplotlib import font_manager
    _windows_cjk_fonts()
    names = sorted({f.name for f in font_manager.fontManager.ttflist
                    if any(h.lower() in f.name.lower() for h in _CJK_HINTS)})
    pref = ["Microsoft JhengHei", "Microsoft JhengHei UI", "Microsoft YaHei", "PMingLiU", "MingLiU",
            "Noto Sans CJK TC", "PingFang TC"]
    return [n for n in pref if n in names] + [n for n in names if n not in pref]


def current_cjk_font():
    """目前畫中文實際會用到的字型。"""
    cands = set(cjk_font_candidates())
    for name in matplotlib.rcParams.get("font.sans-serif", []):
        if name in cands:
            return name
    return ""


def apply_mpl_style():
    rc = matplotlib.rcParams
    from matplotlib import font_manager
    cjk = _windows_cjk_fonts()
    have = {f.name for f in font_manager.fontManager.ttflist}
    cjk += [f for f in ("Microsoft JhengHei", "Microsoft YaHei", "PMingLiU", "PingFang TC", "Noto Sans CJK TC",
                        "Noto Sans CJK JP", "Arial Unicode MS") if f in have and f not in cjk]
    if PLOT_CJK_FONT and PLOT_CJK_FONT in have and PLOT_CJK_FONT not in cjk:
        cjk.append(PLOT_CJK_FONT)
    try:
        major, minor = (int(x) for x in matplotlib.__version__.split(".")[:2])
    except ValueError:
        major, minor = 3, 6
    if (major, minor) >= (3, 6):
        # 字型要「逐一列出名稱」matplotlib 才會逐字備援（寫 "sans-serif" 只會用到一個字型 → 中文變方框）。
        # 英文、符號（⊥ ₀ μ Ω）用 DejaVu Sans，中文自動改用中文字型；使用者指定的字型放最前面。
        # 只放「DejaVu Sans ＋ 一個中文字型」：每多一個備援字型，每段文字都要多找一次字型、多載入一個字型檔，
        # 圖上的字一多（刻度、圖例）畫一次會慢上好幾倍（Windows 上最明顯）
        main_cjk = PLOT_CJK_FONT if PLOT_CJK_FONT in cjk else (cjk[0] if cjk else None)
        if PLOT_FONT_SAME and main_cjk:
            # v2.83.0（改進清單第 39 項）：中文字型放第一個，英文數字也用它 →「Ic（μA）」不會一半中文字型、一半英文字型；
            # 中文字型沒有的符號（⊥ ₀ ∂）才用 DejaVu Sans。數學式（$…$）用 STIX 無襯線，和中文字型比較搭。
            order = [main_cjk, "DejaVu Sans"]
            rc["mathtext.fontset"] = "stixsans"
        else:
            order = ([main_cjk] if PLOT_CJK_FONT and main_cjk == PLOT_CJK_FONT else []) + ["DejaVu Sans"] + \
                    ([main_cjk] if main_cjk and main_cjk != PLOT_CJK_FONT else [])
            rc["mathtext.fontset"] = "dejavusans"
    else:
        # 舊版只會用第一個找得到的字型 → 中文字型放第一個
        order = cjk + ["DejaVu Sans"]
    rc["font.sans-serif"] = order
    rc["font.family"] = order
    rc["axes.unicode_minus"] = False
    rc.update({
        "figure.facecolor": "white", "axes.facecolor": "white",
        "axes.edgecolor": "#a3acb9", "axes.linewidth": 0.9,
        "axes.labelcolor": "#374151", "axes.labelsize": 11, "axes.titlesize": 11,
        "axes.titleweight": "bold", "axes.titlecolor": "#1f2937",
        "axes.grid": True, "grid.color": "#e8ecf2", "grid.linewidth": 0.8,
        "axes.prop_cycle": cycler(color=PLOT_CYCLE),
        "xtick.color": "#4b5563", "ytick.color": "#4b5563",
        "xtick.direction": "in", "ytick.direction": "in",
        "lines.linewidth": 1.4, "legend.frameon": False, "legend.fontsize": 8,
        "font.size": 10, "figure.dpi": 100, "savefig.facecolor": "white",
        # v2.165.0：刻度直接寫真的數字，不要把共同的部分拿到角落寫成「+2.5e1」（容易漏看）。
        # 不開 use_mathtext：每個刻度都會變成數學式，畫圖變慢（單位都有挑過，角落的 1e5 很少出現）
        "axes.formatter.useoffset": False,
        "text.color": "black",
    })
    if "legend.labelcolor" in rc:            # 這兩個以前只有深色會設、切回淺色沒有還原：標題、圖例變成白底上的淺灰字，要重開軟體才會好（v2.218.0）
        rc["legend.labelcolor"] = matplotlib.rcParamsDefault["legend.labelcolor"]
    if DARK:                                 # v2.83.0：深色介面 → 圖區也是深色（存圖、複製圖照樣白底：darkfig.light_export）
        _upd = {
            "figure.facecolor": PLOT_DARK["bg"], "axes.facecolor": PLOT_DARK["bg"],
            "axes.edgecolor": PLOT_DARK["edge"], "axes.labelcolor": PLOT_DARK["label"],
            "axes.titlecolor": PLOT_DARK["title"], "grid.color": PLOT_DARK["grid"],
            "xtick.color": PLOT_DARK["tick"], "ytick.color": PLOT_DARK["tick"], "text.color": PLOT_DARK["title"],
            "legend.labelcolor": PLOT_DARK["title"],
        }
        rc.update({k: v for k, v in _upd.items() if k in rc})          # 舊 matplotlib 沒有 legend.labelcolor


def theme_palette(cfg):
    """設定 → 一整套顏色（dict）。新版：theme_base（一個顏色）；舊版：theme_preset / theme_custom。"""
    from .colors import THEME_PRESETS, SWATCHES, DEFAULT_PRESET, PRESET_ALIASES, derive_theme, legacy_theme, look_theme, look_dark, LOOK_BASE, LOOK_DARK, parse_color
    cfg = cfg or {}
    a1, a2 = cfg.get("theme_accent_1d") or None, cfg.get("theme_accent_2d") or None
    try:
        a1 = parse_color(a1) if a1 else None
        a2 = parse_color(a2) if a2 else None
    except ValueError:
        a1 = a2 = None
    base = cfg.get("theme_base")
    if base:
        try:
            base = parse_color(SWATCHES.get(base, base))
            if base == LOOK_BASE:
                return look_theme(a1, a2)
            if base == LOOK_DARK:
                return look_dark(a1, a2)
            if base == SWATCHES["預設藍"]:
                th = THEME_PRESETS[DEFAULT_PRESET]
                return legacy_theme(th["header"], th["bg"], a1 or th["accent_1d"], a2 or th["accent_2d"])
            return derive_theme(base, a1, a2)
        except ValueError:
            pass
    if not cfg.get("theme_preset") and not cfg.get("theme_custom"):       # 沒選過 → v2.141.0 的預設
        return look_theme(a1, a2)
    th = dict(THEME_PRESETS[DEFAULT_PRESET])
    preset = PRESET_ALIASES.get(cfg.get("theme_preset"), cfg.get("theme_preset"))
    if preset in THEME_PRESETS:
        th.update(THEME_PRESETS[preset])
    if preset == "自訂":
        th.update({k: v for k, v in (cfg.get("theme_custom") or {}).items() if v})
    try:
        return legacy_theme(th["header"], th["bg"], a1 or th["accent_1d"], a2 or th["accent_2d"])
    except ValueError:
        th = THEME_PRESETS[DEFAULT_PRESET]
        return legacy_theme(th["header"], th["bg"], th["accent_1d"], th["accent_2d"])


def apply_theme(cfg):
    """依設定（gui_settings.json）改變上面的配色。要在建立介面之前呼叫（換配色時介面會重建）。"""
    global PLOT_CYCLE, DARK, PLOT_CJK_FONT, PLOT_FONT_SAME
    from .colors import parse_color
    cfg = cfg or {}
    PLOT_CJK_FONT = cfg.get("plot_cjk_font") or ""
    PLOT_FONT_SAME = bool(cfg.get("plot_font_same", True))
    g = globals()
    t = theme_palette(cfg)
    for k in ("BG", "CARD", "BORDER", "HEADER", "HEADER_2", "HEADER_TEXT", "HEADER_MUTED", "TEXT", "MUTED",
              "FAINT", "HOVER", "STRIPE", "SUBTLE", "FIELD", "CHIP", "TEXT_BG"):
        g[k] = t[k]
    a_ = t["ACCENTS"]["1D"]
    for k, alt in (("GOLD", a_["main"]), ("GOLD_DARK", a_["dark"]), ("GOLD_INK", a_["on"])):      # 其他配色沒有金色：用主色
        g[k] = t.get(k, alt)
    if cfg.get("bg_three", True):
        # v2.85.0（第二份清單「底色三種」）：底色只用三種 —— 視窗底色、白色卡片、強調色的淡底；
        # 以前的樣式列淡底、小標籤底、文字結果底、清單斑馬紋、滑鼠移上去各是一種很接近的灰，看起來雜。
        for k in ("STRIPE", "SUBTLE", "CHIP", "TEXT_BG", "HOVER"):
            g[k] = g["BG"]
    from .colors import legible
    g.update(_STATUS)
    for s in ("CARD", "BG", "SUBTLE", "CHIP", "TEXT_BG", "FIELD"):       # 灰色、狀態的字在哪一種底上都要 4.5：1（v2.217.0；綠色的「✓ 已載入」以前只有 2.8）
        for k in ("MUTED", *_STATUS):
            g[k] = legible(g[k], g[s])
    g["NOTE"] = legible(legible(g["FAINT"], g["CARD"]), g["FIELD"])
    g["HEADER_MUTED"] = legible(legible(g["HEADER_MUTED"], g["HEADER"]), g["HEADER_2"])
    DARK = t["dark"]
    ACCENTS["1D"] = t["ACCENTS"]["1D"]
    ACCENTS["2D"] = t["ACCENTS"]["2D"]
    for a in (ACCENTS["1D"], ACCENTS["2D"]):
        a["text"] = legible(legible(a["text"], a["soft"]), g["CARD"])
    k = "text" if DARK else "dark"                      # v2.134.0：深色版面的清單字用亮的（以前暗紫字在深藍底上看不清楚）
    MODE_COLORS["2D"], MODE_COLORS["current_bias"] = ACCENTS["2D"][k], ACCENTS["1D"][k]
    MODE_COLORS.update(dict(voltage_bias="#34d399", transfer="#fbbf24", generic="#b6bfcd") if DARK else
                       dict(voltage_bias="#047857", transfer="#b45309", generic="#6b7280"))
    PLOT_DARK["bg"] = CARD if DARK else "#1b2130"       # 圖的底色和卡片一樣（以前是固定的灰，看起來像貼上去的一塊）
    cyc = cfg.get("cycle")
    if cyc:
        try:
            PLOT_CYCLE = [parse_color(c) for c in cyc]
        except ValueError:
            pass


def cjk_wrap(text):
    """中文為主的文字換行。v2.166.0 起由 gui/wrapfix.py 照排版的規矩分行（英文字、數字不切開），這裡原樣回傳；
    沒有裝那一段的（測試用的假 Tk）照以前：把空白換成不換行空白，Tk 就會一個字一個字換行填滿整行。"""
    t = str(text or "")
    from . import wrapfix
    if wrapfix.ON["on"]:
        return t
    if any("\u3000" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef" for ch in t):
        return t.replace(" ", "\u00a0")
    return t
