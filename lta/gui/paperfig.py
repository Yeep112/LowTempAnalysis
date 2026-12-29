"""論文用的圖（v2.194.0，使用者 2026-12-29「所有的分析在繪圖端都可以經過美化處理，之後這些圖都會放在論文中」
「有些是方形的圖，有些則是長條型…坐標軸以及標記都要明確，字型等等所有東西都可以讓我修改」）。

做法：拿背景另外畫的那一張（workbar.offscreen），照一份設定（spec，存得成 JSON）重新打扮；畫面上的圖完全不動。
  · 大小用公分，字用 pt：存出來就是印出來的大小，不要再縮放。
  · 排版自己算（不用 matplotlib 的自動排版）：先量每張圖的字佔多寬，再決定框的位置 → 框的形狀可以指定（方形…）、上下可以貼在一起、
    不同版本的 matplotlib 結果一樣（量測電腦是 3.5）。
  · 每改一個設定都是「先還原、再照設定從頭套一次」（Paper.apply），所以順序不影響結果，也不用重算分析。
這個檔不碰 Tk；視窗在 paper_ui.py。
"""
from __future__ import annotations

import re
from contextlib import contextmanager

import numpy as np

from ..core import figtext as FT, mathsafe as MS
from ..core.measurement import plain
from ..core.quiet import swallowed as _swallowed
from . import legendhide as LH, panels as PN

CM = 1 / 2.54
PT = 1 / 72

# ---------------------------------------------------------------- 設定
STYLE = dict(                                                  # 每張圖共用（可以存成自己的樣式）
    w=8.6, h=0.0, aspect=1.0,                                  # 整張寬、高（cm；高 0 = 照形狀自動）、框的 高 ÷ 寬（0 = 填滿）
    arrange="auto", join=True, gap=0.25, ratios="",            # 幾張圖怎麼排、上下相連共用 X 軸、間隔（cm）、高度比例「2:1:1」
    letters="(a)", letter_at="in", letter_start="a", letter_bold=True,
    font="Arial", label=9.0, tick=8.0, legend=7.5, letter=10.0, bold=False, italic=True, lang="en",
    frame="box", frame_lw=0.8, tick_dir="in", tick_len=3.5, tick_w=0.7, mirror=True, minor=2, grid=False, tight=False,
    lw=1.2, ms=0.0, marker="", palette="auto",
    show_legend=True, legend_at="auto", legend_col=0, legend_frame=False, legend_each=False, runs=False,
    titles=False, notes=False, refs=True, marks="auto", insets=False,
    cmap="auto", cbar_w=0.28, cbar_at="right",
    dpi=600, transparent=False,
)
FIGURE = dict(keep=None, axes={}, curves={}, clim={}, view={})  # 只屬於這一張：放哪幾張子圖、每張的軸、每條線、色階範圍、畫面上放大看的範圍（view：存檔時才記）

SHAPES = [                                                     # (名字, 要換的設定)：寬度照期刊的欄寬
    ("方形", dict(w=8.6, h=0.0, aspect=1.0)),
    ("一般（4：3）", dict(w=8.6, h=0.0, aspect=0.75)),
    ("長條（橫的）", dict(w=17.8, h=0.0, aspect=0.28)),
    ("扁的（單欄）", dict(w=8.6, h=0.0, aspect=0.45)),
    ("直的", dict(w=6.0, h=0.0, aspect=1.7)),
    ("填滿指定大小", dict(aspect=0.0, h=6.5)),
]
WIDTHS = [("8.6 cm（單欄：PRB、PRL、AJP）", 8.6), ("8.9 cm（單欄：Nature 系列）", 8.9), ("8.25 cm（單欄：ACS）", 8.25),
          ("12 cm（一欄半）", 12.0), ("17.8 cm（雙欄：APS、ACS）", 17.8), ("18.3 cm（雙欄：Nature 系列）", 18.3)]
FONTS = ["Arial", "Helvetica", "Times New Roman", "Calibri", "Cambria", "Liberation Sans", "STIXGeneral", "DejaVu Sans"]
ARRANGE = [("自動", "auto"), ("上下排", "v"), ("左右排", "h"), ("2 欄", "2"), ("3 欄", "3")]
LETTERS = ["不要", "(a)", "a", "A", "a)", "(A)"]
PLACES = [("自動找空的地方", "auto"), ("右上", "upper right"), ("左上", "upper left"), ("右下", "lower right"), ("左下", "lower left"),
          ("上面中間", "upper center"), ("下面中間", "lower center"), ("圖的右邊外面", "outside right"), ("圖的上面外面", "outside top")]
MARKERS = [("照原本", ""), ("不要點", "none"), ("實心圓 ●", "o"), ("空心圓 ○", "o-open"), ("方 ■", "s"), ("空心方 □", "s-open"), ("三角 ▲", "^"), ("菱形 ◆", "D"),
           ("每條不一樣", "mix")]
BARS = [("圖的右邊", "right"), ("圖的上面", "top")]
DASHES = [("照原本", ""), ("實線", "-"), ("虛線", "--"), ("點線", ":"), ("點虛線", "-."), ("不要線", "none")]
_MIX = ["o", "s", "^", "D", "v", "<", ">", "p"]

_HEAT = ["#1b2a6b", "#2464ad", "#1f8f9c", "#5a9a3c", "#d08a10", "#cf4a2a", "#8e1b3a"]     # 冷 → 熱：每個都夠深，白底上看得清楚
PALETTES = {
    "auto": ("自動（溫度、磁場：冷 → 熱）", None),
    "keep": ("照畫面上的顏色", None),
    "heat": ("冷 → 熱", _HEAT),
    "blue": ("同一色由深到淺", ["#08306b", "#1f6fb5", "#6aaed6"]),
    "safe": ("色盲也分得出來", ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000"]),
    "class": ("深藍、紅、綠、紫…", ["#1f3b73", "#c0392b", "#2e7d32", "#7b3fa0", "#d98200", "#00838f", "#5d4037"]),
    "mono": ("黑白（線型不同）", ["#000000", "#000000", "#000000", "#7a7a7a", "#7a7a7a", "#7a7a7a"]),
}
_MONO = ["-", "--", ":", "-", "--", ":"]
CMAPS = ["", "viridis", "inferno", "magma", "cividis", "RdBu_r", "coolwarm", "seismic", "Blues", "gray", "gray_r", "turbo"]
SIGNED = "RdBu_r"                                               # 自動：有正有負的色圖用紅藍、白色是 0（v2.197.0）
_TWO_SIDED = {"RdBu_r", "RdBu", "coolwarm", "seismic", "bwr", "PuOr", "PiYG"}


def spec_of(data=None):
    """補齊沒有寫的、丟掉看不懂的 → 一份完整的設定。壞掉的值（自己改檔、舊版本存的）用預設。"""
    out = {**STYLE, **{k: (dict(v) if isinstance(v, dict) else v) for k, v in FIGURE.items()}}
    for k, v in (data or {}).items():
        if k not in out:
            continue
        base = out[k]
        if isinstance(base, bool):
            out[k] = bool(v)
        elif isinstance(base, (int, float)):
            try:
                v = float(v)
                out[k] = v if np.isfinite(v) and v >= 0 else base
            except (TypeError, ValueError):
                pass
        elif k == "view":
            out[k] = {str(a): [float(x) for x in b] for a, b in v.items() if isinstance(b, (list, tuple)) and len(b) == 4 and all(isinstance(x, (int, float)) and np.isfinite(x) for x in b)} if isinstance(v, dict) else {}
        elif isinstance(base, dict):
            out[k] = {str(a): dict(b) for a, b in v.items() if isinstance(b, dict)} if isinstance(v, dict) else {}
        elif k == "keep":
            out[k] = [int(x) for x in v] if isinstance(v, (list, tuple)) and v else None
        elif isinstance(v, str):
            out[k] = v
    out["w"], out["h"] = float(np.clip(out["w"], 2.0, 60.0)), (float(np.clip(out["h"], 1.5, 60.0)) if out["h"] else 0.0)
    out["aspect"] = float(np.clip(out["aspect"], 0.05, 10.0)) if out["aspect"] else 0.0
    for k in ("label", "tick", "legend", "letter"):
        out[k] = float(np.clip(out[k], 3.0, 40.0))
    out["dpi"], out["minor"], out["legend_col"] = int(np.clip(out["dpi"], 72, 1200)), int(np.clip(out["minor"], 0, 10)), int(np.clip(out["legend_col"], 0, 8))
    return out


def style_only(spec):
    """只留「樣式」的那一半（存成自己的樣式、換下一張圖時沿用）。"""
    return {k: spec[k] for k in STYLE if k in spec}


def fonts():
    """這台電腦有的字型（常用的在前面）。"""
    from matplotlib import font_manager
    have = {f.name for f in font_manager.fontManager.ttflist}
    return [f for f in FONTS if f in have] or ["DejaVu Sans"]


def font_of(name):
    """設定的字型這台沒有 → 最像的一個。回傳 (字型, 是不是代替的)。"""
    have = fonts()
    if name in have:
        return name, False
    for a in (("Arial", "Helvetica", "Liberation Sans", "DejaVu Sans") if name not in ("Times New Roman", "Cambria", "STIXGeneral") else ("Times New Roman", "STIXGeneral")):
        if a in have:
            return a, True
    return have[0], True


@contextmanager
def paper_rc(spec):
    """畫、存這張圖的時候用的 matplotlib 設定（出來就換回畫面用的）。"""
    import matplotlib as mpl
    fam = font_of(spec["font"])[0]
    serif = fam in ("Times New Roman", "STIXGeneral", "Cambria")
    cjk = [f for f in mpl.rcParams["font.family"] if f not in (fam, "DejaVu Sans")]
    rc = {"font.family": [fam, "DejaVu Sans"] + cjk[:1], "axes.unicode_minus": True, "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
          "mathtext.fallback": "stix" if serif else "stixsans"}
    if fam == "DejaVu Sans":
        rc["mathtext.fontset"] = "dejavusans"
    elif fam == "STIXGeneral":
        rc["mathtext.fontset"] = "stix"
    else:
        rc.update({"mathtext.fontset": "custom", "mathtext.rm": fam, "mathtext.it": f"{fam}:italic", "mathtext.bf": f"{fam}:bold", "mathtext.sf": fam, "mathtext.cal": fam, "mathtext.tt": fam})
    with mpl.rc_context(rc):
        yield rc["font.family"]


# ---------------------------------------------------------------- 字
_SYM = re.compile(r"(Δ|∂|d[²³]?)?([IVRTBGJDnkηΦφνρσθ])(?:_?(c|r|n|s|g|sw|xx|xy|bg|tg|BG|TG|AC|DC|⊥|∥|[xyz0-9₀₁₂])|_([A-Za-z][A-Za-z0-9]{0,8}))?([²³])?([⁺⁻])?")
_GREEK = {"η": "\\eta ", "Φ": "\\Phi ", "φ": "\\varphi ", "ν": "\\nu ", "ρ": "\\rho ", "σ": "\\sigma ", "θ": "\\theta "}
_UP = {"²": "2", "³": "3", "⁺": "+", "⁻": "-"}


def symbol(text):
    """「Ic (μA)」→ 符號斜體、單位正體（I 斜體、下標 c 正體）。看不懂的（一般的字）照原樣。"""
    s = str(text or "").strip()
    head, sep, unit = s.partition(" (")
    q = plain(head).replace("$", "").strip()
    q = re.sub(r"\bd([²³])\s*([IV])/d([IV])[²³]", lambda m: f"d{m[1]}{m[2]}/d{m[3]}{m[1]}", q)
    out = []
    for tok in re.split(r"(\s*[=+−\-/·×|()]\s*|\s+)", q):
        if not tok:
            continue
        bare = tok.strip()
        if not bare or bare in "=+−-/·×|()":
            out.append("\\ " if not bare else (f" {'-' if bare == '−' else bare} " if tok != bare else "-" if bare == "−" else bare))
            continue
        m = _SYM.fullmatch(bare)
        if m is None:
            return in_words(q) + (f"{sep}{unit}" if sep else "")   # 有一個不是符號：整段當一般的字
        d, base, sub, more, pw, sign = m.groups()
        sub = sub or more
        t = {None: "", "Δ": "\\Delta ", "∂": "\\partial "}.get(d, "\\mathrm{d}" + (f"^{{{_UP[d[1]]}}}" if d and len(d) > 1 else ""))
        t += _GREEK.get(base, base)
        if sub:
            sub = sub.translate(str.maketrans("₀₁₂", "012"))
            t += "_{" + ({"⊥": "\\perp", "∥": "\\parallel"}.get(sub) or (sub if sub in ("xx", "xy", "x", "y", "z") else f"\\mathrm{{{sub}}}")) + "}"
        up = (_UP[pw] if pw else "") + (_UP[sign] if sign else "")
        out.append(t + (f"^{{{up}}}" if up else ""))
    if not out:
        return s
    new = "$" + "".join(out).strip() + "$" + (f"{sep}{unit}" if sep else "")
    return new if MS.ok(new) else s


_RUN = [re.compile(r"[\s　]*[（(]\s*\d+(?:\s*[+,、/–-]\s*\d+)*\s*[)）](?=$|[\s　(（@])"), re.compile(r"[\s　,，·]*\brun\s*\d+(?:\s*[+,、–-]\s*\d+)*$")]


_INLINE = re.compile(r"(?<![A-Za-z_$\\{])(?:([IRTBVJ])(c|n|s|r|sw|0|₀|⊥|∥|CNP|BG|TG)|([A-Z])_([A-Za-z][A-Za-z0-9]{0,8}))([⁺⁻])?(?![A-Za-z0-9_}]|\.\d)")
_DERIV = re.compile(r"\bd([²³]?)\s?([IVRZ])/d([IVB])(?:([²³])|(?=[^A-Za-z]|$))")
_MINUS = re.compile(r"(?<![\w)\]}.–-])-(?=\d)|(?<=\s)-$")


def in_words(text):
    """句子裡的「Ic」「Tc」「dV/dI」→ 斜體、下標，其他的字照舊（「Largest Ic」）；「-0.5」→ 真的負號。"""
    s = _MINUS.sub("−", str(text or ""))
    if "$" in s:
        return s

    def var(m):
        base, sub = (m[1], m[2]) if m[1] else (m[3], m[4])
        return "$" + symbol(f"{base}_{sub}{m[5] or ''}").strip("$") + "$" if _SYM.fullmatch(f"{base}_{sub}") else f"${base}_{{\\mathrm{{{sub}}}}}$"
    s = re.sub(r"^([VIR])(?= [+·] )", r"$\1$", s)                              # 「V + shift (mV)」
    new = _DERIV.sub(lambda m: "$" + (f"\\mathrm{{d}}^{{{_UP[m[1]]}}}" if m[1] else "\\mathrm{d}") + f"{m[2]}/\\mathrm{{d}}{m[3]}" + (f"^{{{_UP[m[4]]}}}" if m[4] else "") + "$", s)
    new = "".join(p if k % 2 else _INLINE.sub(var, p) for k, p in enumerate(re.split(r"(\$[^$]*\$)", new)))
    return new if new == s or MS.ok(new) else s


def _wrap(text, most):
    """太長的字換行（不會切斷數學式）；most = 一行大約幾個字。"""
    out, line = [], ""
    for w in re.findall(r"(?:\$[^$]*\$|[^\s$])+", str(text)):
        if line and len(plain(line)) + len(plain(w)) + 1 > most:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    return "\n".join(out + [line])


def no_run(names):
    """圖例裡的 run 編號拿掉（論文裡的讀者用不到）；拿掉後沒有字、或兩條變成同名的照舊。"""
    short = []
    for n in names:
        s = str(n)
        for pat in _RUN:
            s = pat.sub("", s)
        s = re.sub(r"[:：]\s*[^:：=]{1,14}=.*$", "", s)                      # 擬合出來的數字（「AB：Tc = 4.3 K, R² = …」）：論文寫在圖說裡
        short.append(s.strip() or str(n))
    short = [s if short.count(s) == 1 else str(n) for s, n in zip(short, names)]
    num = [re.fullmatch(r"([+\-−]?\d+)(?:\.(\d+))?( ?[^\d\s].*)", s) for s in short]
    most = {}
    for m in num:                                                               # 「1.8 K、2 K」→「1.8 K、2.0 K」：同一種單位的小數位數一樣（別的子圖的「outer +」不算）
        if m:
            most[m[3]] = max(most.get(m[3], 0), len(m[2] or ""))
    return [m[1] + ("." + (m[2] or "").ljust(most[m[3]], "0") if most[m[3]] else "") + m[3] if m else s for m, s in zip(num, short)]


_VALUE = re.compile(r"^\s*(?:[^\s=]{1,4}\s?=\s?)?([+\-−]?\d[\d.]*)\s*(m?K|m?T|G|m?V|°)(?![A-Za-z])")


def deep(c):
    """太淡的顏色（黃、淺綠）在白紙上看不清楚 → 加深到看得到。"""
    from matplotlib.colors import to_hex, to_rgb
    rgb = np.array(to_rgb(c))
    for _k in range(12):
        lin = np.where(rgb <= 0.03928, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        if 1.05 / (float(lin @ [0.2126, 0.7152, 0.0722]) + 0.05) >= 2.1:
            break
        rgb = rgb * 0.92
    return to_hex(rgb)


def _fade(c, f):
    from matplotlib.colors import to_hex, to_rgb
    return to_hex([v + (1 - v) * f for v in to_rgb(c)])


def _ink(ln):
    """這條線看起來是什麼顏色（只有點的看點的邊、面）。"""
    if _drawn(ln):
        return ln.get_color()
    for c in (ln.get_markeredgecolor(), ln.get_markerfacecolor()):
        if str(c).lower() not in ("none", "white", "w", "#ffffff", "black", "k", "#000000"):
            return c
    return ln.get_color()


def values(labels):
    """名字裡的溫度、磁場… → [(單位, 數值)]，看不出來的 None。"""
    out = []
    for s in labels:
        m = _VALUE.search(str(s))
        try:
            out.append((m[2], float(m[1].replace("−", "-").rstrip("."))) if m else None)
        except ValueError:
            out.append(None)
    return out


def colours(name, labels, now=(), among=()):
    """每條線的顏色；裡面的 None = 照原本。now：現在的顏色（自動的時候，太淡的加深）。
    among：拼成一張時其他格也有的 [(單位, 數值)] → 同一個溫度在每一格同一個顏色。"""
    n = len(labels)
    val = [_VALUE.search(str(s)) for s in labels]
    if name == "auto":
        if sum(map(bool, val)) < 2:
            name = "keep"
        elif not all(val):                                       # 有名字是溫度的、也有不是的（「I > 0」）：只換溫度那幾條
            some = iter(colours("heat", [s for s, v in zip(labels, val) if v], among=among))
            return [next(some) if v else None for v in val]
        else:
            name = "heat"
        if name == "keep":
            return [deep(c) for c in now] if len(now) == n else [None] * n
    cols = PALETTES.get(name, PALETTES["keep"])[1]
    if cols is None or not n:
        return [None] * n
    if name in ("heat", "blue") and n and all(val):               # 照數值排（1.2 K 最冷），不是照選的先後；同一個溫度的兩條同色、第二條淡一點
        num = [float(m[1].replace("−", "-").rstrip(".")) for m in val]
        units = {m[2] for m in val}
        each = sorted(set(num) | ({x for u, x in among if u in units} if len(units) == 1 else set()))
        if num != each:
            base, seen, out = dict(zip(each, colours(name, [str(k) for k in range(len(each))]))), {}, []
            for x in num:
                out.append(_fade(base[x], 0.42 * seen.get(x, 0)))
                seen[x] = min(seen.get(x, 0) + 1, 1)
            return out
    if name in ("heat", "blue"):
        if n == 1:
            return [cols[0]]
        if name == "heat" and n <= len(cols):
            got = [cols[int(round(x))] for x in np.linspace(0, len(cols) - 1, n)]
        else:
            from matplotlib.colors import LinearSegmentedColormap, to_hex
            cm = LinearSegmentedColormap.from_list("x", cols)
            got = [to_hex(cm(x)) for x in np.linspace(0, 1, n)]
        return got
    return [cols[k % len(cols)] for k in range(n)]


def _drawn(ln):
    return ln.get_linestyle() not in ("None", "none", "", " ")


def _face(art):
    """色塊、散點的顏色；半透明的底色（標範圍的）→ None，那不是一條數據。"""
    from matplotlib.colors import to_hex, to_rgba
    for prop in ("facecolor", "edgecolor"):
        c = getattr(art, "get_" + prop)()
        c = c[0] if not isinstance(c, (str, tuple)) and np.ndim(c) == 2 and len(c) else c
        try:
            r = to_rgba(c)
        except (ValueError, TypeError):
            continue
        if r[3] >= 0.6:
            return to_hex(r)
        if r[3] > 0:
            return None
    return None


def _named(label):
    return bool(label) and not str(label).startswith("_")


# ---------------------------------------------------------------- 打扮
class Paper:
    """一張背景另外畫的圖 ＋ 怎麼照設定重新打扮它。keep 不一樣要重新畫一張（offscreen）再建一個。"""

    def __init__(self, fig, keep=None):
        self.fig = fig
        self._was, self._mine, self._loc, self._faces, self._broken, self.tops = {}, [], [], {}, [], {}
        self.least, self.margins, self.lettered = None, None, False       # 拼成一張時：最少要留多寬的邊（和旁邊的對齊）、實際留了多寬、只有一張子圖也要編號
        self.touch = set()
        self.bare = self.capped = False                          # 拼圖裡下面（上面）緊貼著另一格、X 軸一樣：最下面那張不寫 X；接縫旁邊的刻度數字不疊到（v2.197.0）
        self.own_cmap = False                                    # 畫面上的顏色是使用者自己選的（不是那個功能的預設）
        self.mates = ()                                          # 拼成一張時別格有的溫度、磁場（同一個值同一個顏色）
        self.groups_all = PN.groups(fig)
        self.names = [g["label"].split(". ", 1)[-1] for g in self.groups_all]
        want = [k for k in (keep or range(len(self.groups_all))) if 0 <= k < len(self.groups_all)] or list(range(len(self.groups_all)))
        if len(want) < len(self.groups_all):
            PN.hide(fig, [k for k in range(len(self.groups_all)) if k not in want])
        self.keep = want
        self.groups = [self.groups_all[k] for k in want]
        self.legends = {id(ax): ax.get_legend() for ax in fig.axes if ax.get_legend() is not None}
        self.limits = {id(ax): (ax.get_xlim(), ax.get_ylim()) for ax in fig.axes}
        self.labels = self._x_names()
        try:                                                     # 自動排版關掉：位置自己算
            fig.set_layout_engine("none")
        except AttributeError:
            fig.set_constrained_layout(False)
        for a in [getattr(fig, "_suptitle", None), getattr(fig, "_supxlabel", None), getattr(fig, "_supylabel", None)] + list(fig.legends):
            if a is not None:
                a.set_visible(False)
        for ax in fig.axes:                                      # 只在畫面上用的（量測中的線、可以拖的分界、修過的記號）
            for a in list(ax.lines) + list(ax.texts):
                if a.get_gid() == "lta_live" or any(getattr(a, k, False) for k in ("lta_split", "lta_split_label", "lta_spike_mark")):
                    a.set_visible(False)

    # -------- 記住原本的、還原
    def put(self, art, prop, value):
        key = (id(art), prop)
        if key not in self._was:
            self._was[key] = (art, prop, getattr(art, "get_" + prop)())
        getattr(art, "set_" + prop)(value)

    def _back(self):
        for art, prop, value in reversed(list(self._was.values())):
            try:
                getattr(art, "set_" + prop)(value)
            except (ValueError, TypeError, AttributeError):
                _swallowed()
        self._was = {}
        for a in self._mine:
            try:
                a.remove()
            except (ValueError, NotImplementedError, AttributeError):
                a.set_visible(False)
        self._mine = []
        for ax, name, fmt, mfmt, loc, mloc in reversed(self._broken):      # 打斷的軸：換回一般的比例，刻度的寫法也換回去
            getattr(ax, f"set_{name}scale")("linear")
            axis = getattr(ax, name + "axis")
            axis.set_major_locator(loc)
            axis.set_minor_locator(mloc)
            axis.set_major_formatter(fmt)
            axis.set_minor_formatter(mfmt)
            axis._lta_break = None
        self._broken = []
        for axis, loc, mloc in reversed(self._loc):              # 共用 X 軸的兩張用同一組刻度：後記的先還原
            axis.set_major_locator(loc)
            axis.set_minor_locator(mloc)
        self._loc = []
        for ax in self.fig.axes:
            if id(ax) in self.limits and getattr(ax, "name", "") != "3d":
                ax.set_xlim(self.limits[id(ax)][0])
                ax.set_ylim(self.limits[id(ax)][1])

    def _x_names(self):
        """每張的 X 軸名稱；上下共用、自己沒寫的 → 抄共用的那張。"""
        out = {}
        for g in self.groups_all:
            ax = g["main"]
            name = ax.get_xlabel()
            if not name and getattr(ax, "name", "") != "3d":
                name = next((b.get_xlabel() for b in self.fig.axes if b is not ax and b.get_xlabel() and ax.get_shared_x_axes().joined(ax, b)), "")
            out[id(ax)] = name
        return out

    # -------- 給視窗列清單用
    def curves(self):
        """[(原本的名字, 原本的顏色)]：有名字的線（同名的只算一次），照出現的先後。"""
        out, seen = [], set()
        for g in self.groups:
            for ax in g["axes"]:
                if getattr(ax, "_colorbar_info", None) is not None:
                    continue
                for ln in ax.lines:
                    s = str(ln.get_label())
                    if _named(s) and s not in seen and self._was.get((id(ln), "visible"), (0, 0, ln.get_visible()))[2]:      # 畫面上已經藏起來的不列
                        seen.add(s)
                        out.append((s, self._was.get((id(ln), "color"), (0, 0, ln.get_color()))[2]))
                for art in list(ax.patches) + list(ax.collections):       # 直方圖的外框、散點
                    s = str(art.get_label())
                    if _named(s) and s not in seen and getattr(art, "lta_grid", None) is None and (s in self._faces or _face(art)):
                        seen.add(s)
                        out.append((s, self._faces.setdefault(s, _face(art))))
        return out

    def maps(self):
        return [m for m in (PN._map_art(g["main"]) for g in self.groups) if m is not None]

    def short_names(self, spec):
        """{原本的名字: 圖例要寫的}。"""
        names = [n for n, _c in self.curves()]
        for g in self.groups:                                    # 圖例裡不是線的（色塊…）
            for ax in g["axes"]:
                leg = self.legends.get(id(ax))
                names += [t.get_text() for t in leg.get_texts() if t.get_text() not in names] if leg is not None else []
        names = list(dict.fromkeys(names))
        out = dict(zip(names, names if spec["runs"] else no_run(names)))
        for k, v in out.items():
            own = (spec["curves"].get(k) or {}).get("label")
            s = str(own) if own else (FT.english(v) if spec["lang"] == "en" else v)
            out[k] = MS.drawable(in_words(s) if spec["italic"] else s)
        return out

    # -------- 套用
    def apply(self, data):
        spec = spec_of(data)
        self.spec = spec
        with paper_rc(spec) as fam:
            import matplotlib as mpl
            self.fam, self.math = fam, mpl.rcParams["mathtext.fontset"]
            self._back()
            self.notes, self.tops = [], {}
            for t in self.fig.texts:
                self.put(t, "visible", bool(spec["notes"]) and t.get_visible())
            self._curves(spec)
            for n, g in enumerate(self.groups):
                self._axes(g, n, spec)
            self._layout(spec)
            self._legend(spec)
            self._layout(spec)                                   # 圖例放外面、Y 軸拉高之後再排一次
            self._letters(spec)
        return self

    def _curves(self, spec):
        from matplotlib.colors import to_hex, to_rgba
        found = self.curves()
        cols = colours(spec["palette"], [n for n, _c in found], [c for _n, c in found], self.mates)
        want, near = {}, {}
        for k, (name, was) in enumerate(found):
            own = spec["curves"].get(name) or {}
            c = own.get("color") or cols[k]
            want[name] = dict(color=c, own=own, k=k)
            try:
                near.setdefault(to_hex(to_rgba(was), keep_alpha=False), c)
            except (ValueError, TypeError):
                _swallowed()
        lw, mono = spec["lw"], spec["palette"] == "mono"
        wide = [ln.get_linewidth() for g in self.groups for ax in g["axes"] for ln in ax.lines if str(ln.get_label()) in want and _drawn(ln)]
        usual = min(wide) if wide else 1.0                        # 分析故意畫粗的（右軸那條）：照比例還是比較粗

        def recolour(c):
            """沒有名字的跟著同色的那條線換。"""
            try:
                r = to_rgba(c)
            except (ValueError, TypeError):
                return None
            new = near.get(to_hex(r, keep_alpha=False))
            return None if new is None or not r[3] else new if r[3] == 1 else to_rgba(new, r[3])
        for g in self.groups:
            size = 4.0 * (spec["ms"] or 3.4) ** 2 / 3.4 ** 2
            for ax in g["axes"]:
                if getattr(ax, "_colorbar_info", None) is not None:
                    continue
                for ln in list(ax.lines):
                    s = str(ln.get_label())
                    w = want.get(s)
                    ref = ln.get_gid() == "nohover" and w is None
                    if w is None:
                        new = recolour(_ink(ln))
                        w = dict(color=new, own={}, k=None)
                        # 沒有名字的點：分析標明是「讀值的記號」才先藏（_lta_read）；其他的可能是數據，不會自己不見
                        off = spec["marks"] == "none" or (spec["marks"] == "auto" and getattr(ln, "_lta_read", False))
                        if ref and ((_drawn(ln) and new is None and not spec["refs"]) or (not _drawn(ln) and off)):
                            self.put(ln, "visible", False)
                    thick = float(np.clip(ln.get_linewidth() / usual, 1.0, 1.8)) if w["k"] is not None and _drawn(ln) and ln.get_linewidth() > 1.45 * usual else 1.0
                    self._line(ln, w, lw * thick if not ref else max(0.6 * lw, 0.5), spec, mono)
                for col in list(ax.collections):
                    if getattr(col, "lta_grid", None) is not None:
                        self.put(col, "rasterized", True)        # 色圖：PDF 裡存成影像（不會有細白線、檔案小），軸和字照樣是向量
                        continue
                    who = LH.owner_label(ax, col)
                    if ((want.get(who) or {}).get("own") or {}).get("hide") or (not spec["refs"] and not who and col.get_gid() == "nohover" and not len(np.atleast_1d(col.get_offsets())) > 1):
                        self.put(col, "visible", False)
                        continue
                    if who in want and who in self._faces:
                        self._tint(col, want[who]["color"])
                    for prop in ("facecolor", "edgecolor") if who not in self._faces else ():
                        was = getattr(col, "get_" + prop)()
                        if was is None or isinstance(was, str) or not len(was):
                            continue
                        new = [recolour(c) for c in was]
                        if any(c is not None for c in new):
                            self.put(col, prop, [to_rgba(n) if n is not None else tuple(c) for n, c in zip(new, was)])
                    if hasattr(col, "get_sizes") and len(np.atleast_1d(col.get_sizes())):
                        self.put(col, "sizes", np.atleast_1d(col.get_sizes()) * min(size / 16.0, 1.0))
                    elif len(np.atleast_1d(col.get_linewidth())):
                        self.put(col, "linewidth", [min(float(x), lw) for x in np.atleast_1d(col.get_linewidth())])
                for pt in list(ax.patches):                       # 直方圖的長條、底色的範圍
                    who = LH.owner_label(ax, pt)
                    if ((want.get(who) or {}).get("own") or {}).get("hide") or (not spec["refs"] and not who and pt.get_gid() == "nohover"):
                        self.put(pt, "visible", False)
                        continue
                    new = want[who]["color"] if who in want and who in self._faces else recolour(pt.get_facecolor())
                    self._tint(pt, new)
                    self.put(pt, "linewidth", min(float(pt.get_linewidth()), lw))
        for m in self.maps():
            lim = spec["clim"].get("all") or {}
            lo, hi = m.get_clim()
            name = self._auto_cmap(m) if spec["cmap"] == "auto" else spec["cmap"]
            if name:
                self.put(m, "cmap", name)
            if name in _TWO_SIDED and lo is not None and lo < 0 < hi and not lim:
                hi = max(-lo, hi)                                # 兩邊顏色的色圖：白色放在 0
                lo = -hi
            lo, hi = lim.get("lo", lo), lim.get("hi", hi)
            if lo is not None and hi is not None and lo < hi and (lo, hi) != m.get_clim():
                self.put(m, "clim", (lo, hi))

    def _auto_cmap(self, m):
        """顏色選「自動」：兩邊都有不少的（V 對 I、磁場）→ 紅藍，看得出哪裡是 0；只有一邊、你自己選過顏色的 → 照畫面上的（""）。"""
        from matplotlib.colors import LogNorm
        now, (lo, hi) = m.get_cmap().name, m.get_clim()
        if self.own_cmap or now in _TWO_SIDED or lo is None or hi is None or isinstance(m.norm, LogNorm) or not lo < 0 < hi:
            return ""
        return SIGNED if min(-lo, hi) >= 0.3 * max(-lo, hi) else ""

    def _tint(self, art, c):
        """色塊、散點換顏色：本來就透明的那一面不動。"""
        from matplotlib.colors import to_rgba
        for prop in ("facecolor", "edgecolor") if c is not None else ():
            was = getattr(art, "get_" + prop)()
            rows = np.atleast_2d(np.asarray(was, float)) if not isinstance(was, str) and np.size(was) else np.empty((0, 4))
            if len(rows) and rows[0][3] > 0 and tuple(np.round(rows[0][:3], 3)) != (1, 1, 1):
                self.put(art, prop, to_rgba(c, float(rows[0][3])))

    def _line(self, ln, w, lw, spec, mono):
        own, k = w["own"], w["k"]
        if own.get("hide"):
            self.put(ln, "visible", False)
            return
        open_was = str(ln.get_markerfacecolor()).lower() in ("none", "white", "w", "#ffffff")
        if w["color"] is not None:
            self.put(ln, "color", w["color"])
            if not open_was:
                self.put(ln, "markerfacecolor", w["color"])
            if str(ln.get_markeredgecolor()).lower() not in ("white", "w", "#ffffff"):
                self.put(ln, "markeredgecolor", w["color"])
        if _drawn(ln):
            self.put(ln, "linewidth", float(own.get("lw") or lw))
            dash = own.get("ls") or (_MONO[k % len(_MONO)] if mono and k is not None else "")
            if dash:
                self.put(ln, "linestyle", dash if dash != "none" else "None")
        mk = own.get("marker") if own.get("marker") else (spec["marker"] if k is not None else "")
        if mk == "mix":
            mk = _MIX[(k or 0) % len(_MIX)]
        has = ln.get_marker() not in (None, "None", "none", "", " ")
        if has and not mk and isinstance(ln.get_markevery(), (list, tuple)) and not len(ln.get_markevery()):
            mk = "none"                                          # 分析說「一個點都不畫」（三條以上只畫線）：圖例裡也不要有點
        if mk == "none" and _drawn(ln):
            self.put(ln, "marker", "None")
            has = False
        elif mk and mk != "none":
            self.put(ln, "marker", mk.split("-")[0])
            c = ln.get_color()
            self.put(ln, "markeredgecolor", c)
            self.put(ln, "markerfacecolor", "white" if mk.endswith("-open") else c)
            has = True
        if has:
            size = float(own.get("ms") or spec["ms"] or np.clip(0.75 * ln.get_markersize(), 2.4, 4.5))
            self.put(ln, "markersize", size)
            self.put(ln, "markeredgewidth", float(np.clip(0.2 * size, 0.4, 0.9)))
            if _drawn(ln) and ln.get_markevery() is None:         # 點太密會糊成一條：隔幾個畫一個
                n = np.isfinite(np.asarray(ln.get_ydata(), float)).sum() if len(ln.get_ydata()) else 0
                most = 0.72 * spec["w"] * CM * 72 / (1.5 * size)
                if n > most:
                    self.put(ln, "markevery", int(np.ceil(n / most)))

    # -------- 一張子圖：框、刻度、名稱、範圍
    def _axes(self, g, n, spec):
        main = g["main"]
        own = self._own(main, n, spec)
        twins = [a for a in g["axes"] if a is not main and getattr(a, "_colorbar_info", None) is None]
        flat = getattr(main, "name", "") != "3d"
        for ax in [main] + twins:
            for t in (ax.title, ax._left_title, ax._right_title):
                self.put(t, "visible", bool(spec["titles"]))
                self.put(t, "fontsize", spec["label"])
                self.put(t, "color", "black")
                self._words(t, spec)
            for t in ax.texts:
                hint = bool(re.search("[\u4e00-\u9fff]", MS.original(t)))
                if hint and not spec["notes"]:
                    self.put(t, "visible", False)
                self.put(t, "fontsize", min(spec["legend"], max(0.8 * t.get_fontsize(), 5.0)))
                self._words(t, spec)
            leg = self.legends.get(id(ax))
            if leg is not None:
                self.put(leg, "visible", False)
            for ins in getattr(ax, "child_axes", ()):
                self.put(ins, "visible", bool(spec["insets"]))
                if spec["insets"]:
                    self._box(ins, spec, 0.85, False, spec["mirror"])
        if flat:
            self._range(main, own, twins)
            self.notes += self._breaks(g, own, twins)
            self._box(main, spec, 1.0, bool(twins), spec["mirror"])
            self._ticks(main.xaxis, own.get("xstep"), spec)
            self._ticks(main.yaxis, own.get("ystep"), spec)
            for ax in twins:
                self._box(ax, spec, 1.0, False, False, side="right")
                self._ticks(ax.yaxis, None, spec)
        else:
            main.tick_params(labelsize=spec["tick"])
        self._name(main.xaxis.label, own.get("xlabel"), self.labels.get(id(main), ""), spec)
        self._name(main.yaxis.label, own.get("ylabel"), None, spec)
        if not flat:
            self._name(main.zaxis.label, own.get("zlabel"), None, spec)
        for ax in twins:
            self._name(ax.yaxis.label, own.get("y2label"), None, spec)
        for ax in g["axes"]:
            if getattr(ax, "_colorbar_info", None) is not None:
                self._cbar(ax, own, spec)
                if spec["cbar_at"] == "top" and flat:
                    self._top_bar(g, ax, own, spec)

    def _own(self, main, n, spec):
        """這一張自己的軸設定；和別張共用 X 軸的，那張填的 X 範圍、間隔這張也算（不然後畫的會蓋回去）。"""
        own = dict(spec["axes"].get(str(self.keep[n])) or {})
        if getattr(main, "name", "") != "3d":
            for k, g in enumerate(self.groups):
                if g["main"] is not main and getattr(g["main"], "name", "") != "3d" and main.get_shared_x_axes().joined(main, g["main"]):
                    for key, v in (spec["axes"].get(str(self.keep[k])) or {}).items():
                        if key in ("xmin", "xmax", "xstep", "xbreak0", "xbreak1"):
                            own.setdefault(key, v)
        return own

    def _words(self, t, spec):
        s = MS.original(t)
        new = _MINUS.sub("−", FT.english(s) if spec["lang"] == "en" else s)
        if new != s:
            self.put(t, "text", MS.drawable(new))
        self._font(t)

    def _font(self, t):
        """字型：一般的字和數學式都換（數學式用哪一套是建立的時候就記在字上的，不會跟著 rcParams）。"""
        self.put(t, "fontfamily", self.fam)
        if hasattr(t, "set_math_fontfamily"):
            self.put(t, "math_fontfamily", self.math)

    def _name(self, t, own, fallback, spec):
        s = MS.original(t) if fallback is None else (fallback or MS.original(t))
        if own is not None:
            s = str(own)
        else:
            s = re.sub(r"[ ]?[（(](?:粗線|細線)[）)]", "", s)
            s = FT.english(s) if spec["lang"] == "en" else s
        s = symbol(s) if spec["italic"] and "$" not in str(own or "") else s
        s = MS.drawable(s)
        self.put(t, "text", s if MS.ok(s) or "$" not in s else MS.plain(s))
        self.put(t, "visible", True)
        self.put(t, "fontsize", spec["label"])
        self._font(t)
        self.put(t, "fontweight", "bold" if spec["bold"] else "normal")
        self.put(t, "color", "black")

    def _box(self, ax, spec, k, right_used, mirror, side="left"):
        for name, sp in ax.spines.items():
            self.put(sp, "edgecolor", "black")
            self.put(sp, "linewidth", spec["frame_lw"] * k)
            self.put(sp, "visible", spec["frame"] == "box" or name in ("left", "bottom") or (side == "right" and name == "right") or (right_used and name == "right"))
        both = mirror and spec["frame"] == "box"
        ax.grid(False, which="both")
        if spec["grid"] and side == "left" and PN._map_art(ax) is None:
            ax.grid(True, which="major", color="#d9dde3", linewidth=0.5)
            ax.set_axisbelow(True)
        kw = dict(direction=spec["tick_dir"], colors="black", labelsize=spec["tick"] * k, pad=2.5)
        if side == "right":
            ax.tick_params(axis="y", which="both", left=False, right=True, labelleft=False, labelright=True, width=spec["tick_w"] * k, **kw)
            ax.tick_params(axis="x", which="both", bottom=False, top=False, labelbottom=False)
        else:
            ax.tick_params(axis="both", which="both", bottom=True, left=True, top=both, right=both and not right_used, width=spec["tick_w"] * k, **kw)
            ax.tick_params(axis="x", which="major", labelbottom=True)
        ax.tick_params(which="major", length=spec["tick_len"] * k)
        ax.tick_params(which="minor", length=spec["tick_len"] * 0.55 * k)
        self._tick_font(ax)

    def _tick_font(self, ax):
        for axis in (ax.xaxis, ax.yaxis):
            for tk in list(axis.majorTicks) + list(axis.minorTicks):
                for t in (tk.label1, tk.label2):
                    t.set_fontfamily(self.fam)
            axis.offsetText.set_fontfamily(self.fam)
            axis.offsetText.set_fontsize(self.spec["tick"])

    def _range(self, ax, own, twins):
        """範圍：自己填的優先；沒填 → 分析原本的範圍，但把為了放圖例多留的空白收回來。"""
        spots = self._points(ax)
        for name, axis in (("x", 0), ("y", 1)):
            lo, hi = self.limits[id(ax)][axis]
            flip = lo > hi
            lo, hi = min(lo, hi), max(lo, hi)
            log = getattr(ax, f"get_{name}scale")() == "log"
            cut = (own.get(name + "break1") or 0.0) - (own.get(name + "break0") or 0.0) if own.get(name + "break0") is not None and own.get(name + "break1") is not None else 0.0
            cut = cut if 0 < cut < hi - lo else 0.0               # 打斷的那一段不算：兩頭的空白照看得到的長度留
            if name == "x" and cut and len(spots) and not log:
                v = spots[np.isfinite(spots).all(axis=1), 0]
                if v.size and v.max() - v.min() > cut:
                    r = 0.05 * (v.max() - v.min() - cut)
                    lo, hi = max(lo, v.min() - r), min(hi, v.max() + r)
            if name == "x" and self.spec["tight"] and len(spots) and not log and PN._map_art(ax) is None:
                v = spots[np.isfinite(spots).all(axis=1), 0]
                if v.size and v.max() > v.min():
                    lo, hi = max(lo, v.min()), min(hi, v.max())
            if name == "y" and len(spots) and PN._map_art(ax) is None:
                v = spots[:, axis]
                x0, x1 = sorted(self.limits[id(ax)][0])
                v = v[(spots[:, 0] >= x0) & (spots[:, 0] <= x1) & np.isfinite(v)]
                v = v[v > 0] if log else v
                if v.size and v.max() > v.min():
                    if log:
                        r = (v.max() / v.min()) ** 0.05
                        lo, hi = max(lo, v.min() / r), min(hi, v.max() * r)
                    else:
                        r = 0.06 * (v.max() - v.min() - cut)
                        lo, hi = max(lo, v.min() - r), min(hi, v.max() + r)
            a, b = own.get(name + "min"), own.get(name + "max")
            lo, hi = lo if a is None else a, hi if b is None else b
            if not lo < hi or (log and lo <= 0):
                continue
            getattr(ax, f"set_{name}lim")((hi, lo) if flip and a is None and b is None else (lo, hi))

    def _points(self, ax):
        """這張圖上看得到的點（有名字或跟著它的線；參考線不算）。"""
        got = []
        for ln in ax.lines:
            if not ln.get_visible() or not len(ln.get_xdata()) or ln.get_transform() != ax.transData:
                continue
            if ln.get_gid() == "nohover" and not _named(str(ln.get_label())):
                continue
            try:
                xy = np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)])
            except (ValueError, TypeError):
                continue
            got.append(xy)
        for c in ax.collections:
            if c.get_visible() and getattr(c, "lta_grid", None) is None and hasattr(c, "get_sizes") and len(c.get_offsets()):
                got.append(np.asarray(c.get_offsets(), float))
        return np.concatenate(got) if got else np.empty((0, 2))

    def _ticks(self, axis, step, spec):
        from matplotlib import ticker as TK
        if axis.get_scale() != "linear":
            return
        loc = axis.get_major_locator()
        special = not isinstance(loc, (TK.AutoLocator, TK.MaxNLocator, TK.MultipleLocator))
        if special and not step:
            return
        self._loc.append((axis, loc, axis.get_minor_locator()))
        lo, hi = sorted(axis.get_view_interval())
        if step and 0 < step and (hi - lo) / step <= 60:
            axis.set_major_locator(TK.MultipleLocator(step))
        axis._lta_auto = not step
        axis.set_minor_locator(TK.AutoMinorLocator(spec["minor"]) if spec["minor"] > 1 else TK.NullLocator())

    def _nbins(self, axis, length_pt, spec):
        """軸有多長、數字有多寬 → 放幾個刻度數字（數字之間至少空一個字）。"""
        from matplotlib import ticker as TK
        if getattr(axis, "_lta_break", None):
            return self._broken_ticks(axis, length_pt, spec)
        if axis.get_scale() != "linear" or not getattr(axis, "_lta_auto", False):
            return
        lo, hi = sorted(axis.get_view_interval())
        fs, flat = spec["tick"], axis.axis_name == "x"
        for nb in range(7 if length_pt < 330 else 9, 1, -1):
            loc = TK.MaxNLocator(nbins=nb, steps=[1, 2, 2.5, 5, 10])
            at = [t for t in loc.tick_values(lo, hi) if lo <= t <= hi]
            wide = max([len(f"{t:.6g}") for t in at] or [1]) * 0.56 * fs + 0.9 * fs if flat else 1.9 * fs
            if len(at) * wide <= length_pt * 1.05:
                break
        axis.set_major_locator(loc)

    def _broken_ticks(self, axis, length_pt, spec):
        """打斷的軸：兩段用同樣的間隔，縫裡面不放。"""
        from matplotlib import ticker as TK
        a, b = axis._lta_break
        lo, hi = sorted(axis.get_view_interval())
        total, step = (a - lo) + (hi - b), None
        for g in self.groups:
            if axis in (g["main"].xaxis, g["main"].yaxis):
                step = self._own(g["main"], self.groups.index(g), spec).get(axis.axis_name + "step")
        if not step:
            fs, flat = spec["tick"], axis.axis_name == "x"
            for nb in range(7 if length_pt < 330 else 9, 1, -1):
                at = TK.MaxNLocator(nbins=nb, steps=[1, 2, 2.5, 5, 10]).tick_values(0, total)
                step = at[1] - at[0]
                wide = max(len(f"{t:.6g}") for t in (lo + step, hi - step)) * 0.56 * fs + 0.9 * fs if flat else 1.9 * fs
                if (total / step + 1) * wide <= length_pt * 1.05:
                    break

        def inside(d):
            v = np.arange(np.ceil(lo / d - 1e-9), np.floor(hi / d + 1e-9) + 1) * d if (hi - lo) / d < 5000 else np.array([])
            return [float(x) for x in v if x <= a - 0.02 * total or x >= b + 0.02 * total]
        axis.set_major_locator(TK.FixedLocator(inside(step)))
        axis.set_minor_locator(TK.FixedLocator(inside(step / spec["minor"])) if spec["minor"] > 1 else TK.NullLocator())

    def _cbar(self, cax, own, spec):
        """色條：黑框、刻度朝裡、名稱同樣的寫法。"""
        for sp in cax.spines.values():
            self.put(sp, "edgecolor", "black")
            self.put(sp, "linewidth", spec["frame_lw"])
        cb = next((getattr(m, "colorbar", None) for m in self.maps() if getattr(getattr(m, "colorbar", None), "ax", None) is cax), None)
        if cb is not None and getattr(cb, "outline", None) is not None:
            self.put(cb.outline, "edgecolor", "black")
            self.put(cb.outline, "linewidth", spec["frame_lw"])
        for t in cax.texts:                                       # 名稱擠在一起時寫在上面的小字
            if t.get_gid() == "lta_cb_name":
                self.put(t, "visible", False)
        cax.tick_params(axis="y", which="both", direction=spec["tick_dir"], colors="black", labelsize=spec["tick"], width=spec["tick_w"], length=spec["tick_len"] * 0.8, pad=2.5, labelright=True, right=True, labelleft=False, left=False)
        self._ticks(cax.yaxis, own.get("cstep"), {**spec, "minor": 0})
        self._name(cax.yaxis.label, own.get("clabel"), None, spec)
        self._tick_font(cax)

    def _top_bar(self, g, cax, own, spec):
        """色條放在圖的上面：另外畫一條橫的（原本那條先藏起來），刻度和名稱在上面。"""
        m = PN._map_art(g["main"])
        lo, hi = m.get_clim() if m is not None else (None, None)
        if lo is None or not lo < hi:
            return
        edge = np.asarray(m.norm.inverse(np.linspace(0, 1, 257)), float)
        if not np.isfinite(edge).all() or not (np.diff(edge) > 0).all():
            return
        self.put(cax, "visible", False)
        ax = self.fig.add_axes([0.1, 0.9, 0.5, 0.03], label=f"lta_top{len(self.tops)}")
        self._mine.append(ax)
        self.tops[id(g["main"])] = ax
        ax.pcolormesh(edge, [0, 1], (0.5 * (edge[1:] + edge[:-1]))[None, :], cmap=m.get_cmap(), norm=m.norm, rasterized=True)
        if cax.get_yscale() == "log":
            ax.set_xscale("log")
        ax.set_xlim(lo, hi)
        ax.set_ylim(0, 1)
        ax.grid(False)
        for sp in ax.spines.values():
            sp.set(edgecolor="black", linewidth=spec["frame_lw"], visible=True)
        ax.tick_params(axis="y", which="both", left=False, right=False, labelleft=False)
        ax.tick_params(axis="x", which="both", direction=spec["tick_dir"], colors="black", labelsize=spec["tick"], width=spec["tick_w"], length=spec["tick_len"] * 0.8, pad=2.0, top=True, labeltop=True, bottom=False, labelbottom=False)
        ax.xaxis.set_label_position("top")
        was = cax.yaxis.label
        ax.set_xlabel(was.get_text(), fontsize=spec["label"], fontweight=was.get_fontweight(), color="black", labelpad=2.5)
        self._font(ax.xaxis.label)
        ax.xaxis._lta_auto = not own.get("cstep")
        if own.get("cstep") and (hi - lo) / own["cstep"] <= 60:
            from matplotlib import ticker as TK
            ax.xaxis.set_major_locator(TK.MultipleLocator(own["cstep"]))
        self._tick_font(ax)

    def _breaks(self, g, own, twins):
        """軸打斷：中間那一段沒有東西，縮成一條縫。回傳要告訴使用者的話（不能打斷的時候）。"""
        from matplotlib.patches import Rectangle
        main, say = g["main"], []
        for name in ("x", "y"):
            a, b = own.get(name + "break0"), own.get(name + "break1")
            if a is None or b is None:
                continue
            axis = getattr(main, name + "axis")
            if getattr(axis, "_lta_break", None) is None:
                lo, hi = getattr(main, f"get_{name}lim")()
                if PN._map_art(main) is not None or axis.get_scale() != "linear" or (name == "y" and twins):
                    say.append(f"{name.upper()} 軸不能打斷：" + ("色圖" if PN._map_art(main) is not None else "有右軸的圖" if twins else "對數的軸"))
                    continue
                if not lo < a < b < hi:
                    say.append(f"{name.upper()} 軸打斷的範圍要在 {lo:.4g} 到 {hi:.4g} 裡面")
                    continue
                gap = 0.036 * ((a - lo) + (hi - b))
                k = gap / (b - a)

                def there(v, a=a, b=b, k=k, gap=gap):
                    v = np.asarray(v, float)
                    return np.where(v <= a, v, np.where(v < b, a + (v - a) * k, v - (b - a) + gap))

                def back(v, a=a, b=b, k=k, gap=gap):
                    v = np.asarray(v, float)
                    return np.where(v <= a, v, np.where(v < a + gap, a + (v - a) / k, v + (b - a) - gap))
                self._broken.append((main, name, axis.get_major_formatter(), axis.get_minor_formatter(), axis.get_major_locator(), axis.get_minor_locator()))
                fmt = axis.get_major_formatter()
                getattr(main, f"set_{name}scale")("function", functions=(there, back))
                getattr(main, f"set_{name}lim")(lo, hi)
                axis.set_major_formatter(fmt)
                axis._lta_break = (a, b)
                for q in self.groups:                             # 共用 X 軸的：每一張都記著（刻度是同一組）
                    if name == "x" and getattr(q["main"], "name", "") != "3d" and main.get_shared_x_axes().joined(main, q["main"]):
                        q["main"].xaxis._lta_break = (a, b)
            top = twins[-1] if twins else main                    # 右軸後畫：白條要在最上面那一層
            tr = top.get_yaxis_transform() if name == "y" else top.get_xaxis_transform()
            box = Rectangle((-0.02, a), 1.04, b - a, transform=tr) if name == "y" else Rectangle((a, -0.02), b - a, 1.04, transform=tr)
            box.set(facecolor="white", edgecolor="none", clip_on=False, zorder=8, gid="nohover")
            top.add_patch(box)
            self._mine.append(box)
            for v in (a, b):                                      # 框線斷開的兩邊各一撇
                for side in (0, 1):
                    at = ([side], [v]) if name == "y" else ([v], [side])
                    ln, = top.plot(*at, linestyle="none", marker=[(-1, -0.55), (1, 0.55)] if name == "y" else [(-0.55, -1), (0.55, 1)], markersize=6.5, color="black", markeredgecolor="black",
                                   markeredgewidth=self.spec["frame_lw"], clip_on=False, zorder=9, transform=tr, gid="nohover", label="_nolegend_")
                    self._mine.append(ln)
        return say

    # -------- 排版
    def _grid(self, spec):
        """每張放在第幾列、第幾欄。"""
        n = len(self.groups)
        how = spec["arrange"]
        if how == "auto":
            names = {self.labels.get(id(g["main"]), "") for g in self.groups}
            same = len(names) == 1 and not any(PN._cax(g) for g in self.groups)
            how = "v" if spec["w"] < 12 or (same and n <= 3) else "h" if n <= 2 else "2" if n in (3, 4) else "3"
        cols = 1 if how == "v" else n if how == "h" else min(int(how) if how in ("2", "3") else 1, n)
        return [(k // cols, k % cols) for k in range(n)]

    def joined(self, spec, cells=None):
        """上下貼在一起、只有最下面那張寫 X 軸：同一欄的 X 軸名稱、範圍都一樣才可以。回傳要藏起 X 刻度數字的是哪幾張。"""
        cells = cells or self._grid(spec)
        out = set()
        if not spec["join"]:
            return out
        for c in {c for _r, c in cells}:
            col = [k for k, (_r, cc) in enumerate(cells) if cc == c]
            for k, below in zip(col, col[1:]):
                a, b = self.groups[k]["main"], self.groups[below]["main"]
                if "3d" in (getattr(a, "name", ""), getattr(b, "name", "")) or a.get_xscale() != b.get_xscale():
                    continue
                if spec["cbar_at"] == "top" and PN._cax(self.groups[below]) is not None:      # 色條在上面：兩張中間要留地方
                    continue
                if self.labels[id(a)] == self.labels[id(b)] and np.allclose(a.get_xlim(), b.get_xlim(), rtol=1e-6, atol=1e-12):
                    out.add(k)
        return out

    def _layout(self, spec):
        fig = self.fig
        W = spec["w"] * CM
        cells = self._grid(spec)
        nr, nc = max(r for r, _c in cells) + 1, max(c for _r, c in cells) + 1
        gone = self.joined(spec, cells)
        under = {(r + 1, c) for k, (r, c) in enumerate(cells) if k in gone}
        self.touch = {id(g["main"]) for g, rc in zip(self.groups, cells) if rc in under}      # 上面緊貼著另一張的：編號放框外會疊到上面那張的刻度數字
        bare = {k for k, (r, _c) in enumerate(cells) if r == nr - 1} if self.bare else set()
        if self.capped:
            self.touch |= {id(g["main"]) for g, (r, _c) in zip(self.groups, cells) if r == 0}
        rows_joined = [all(k in gone for k, (r, _c) in enumerate(cells) if r == i) for i in range(nr)]
        ratios = self._ratios(spec["ratios"], nr)
        gap = spec["gap"] * CM
        pad = 0.035
        asp = spec["aspect"]
        for k, g in enumerate(self.groups):
            if getattr(g["main"], "name", "") != "3d":
                g["main"].tick_params(axis="x", which="major", labelbottom=k not in gone and k not in bare)
                self.put(g["main"].xaxis.label, "visible", k not in gone and k not in bare)
                for ax in g["axes"]:
                    if getattr(ax, "_colorbar_info", None) is None:
                        ax.yaxis.labelpad, ax.xaxis.labelpad = 4.0, 3.0
        H = spec["h"] * CM or 0.8 * W
        cw, cg = spec["cbar_w"] * CM, 0.12 * CM * 2
        bw, bh = [0.6 * W / nc] * nc, [0.6 * H / nr] * nr
        for turn in range(4):
            fig.set_size_inches(W, H, forward=False)
            ren = fig.canvas.get_renderer()
            deco = [self._deco(g, ren, cw, cg) for g in self.groups]
            L = [max(d[0] for d, (_r, c) in zip(deco, cells) if c == j) for j in range(nc)]
            R = [max(d[1] for d, (_r, c) in zip(deco, cells) if c == j) for j in range(nc)]
            B = [max(d[2] for d, (r, _c) in zip(deco, cells) if r == i) for i in range(nr)]
            Tp = [max(d[3] for d, (r, _c) in zip(deco, cells) if r == i) for i in range(nr)]
            if self.least:
                L[0], R[-1], B[-1], Tp[0] = (max(v, m - pad) for v, m in zip((L[0], R[-1], B[-1], Tp[0]), self.least))
            out = getattr(self, "_outside", (0.0, 0.0))
            sep = [0.0 if rows_joined[i] else B[i] + Tp[i + 1] + gap for i in range(nr - 1)]
            aw = W - 2 * pad - sum(L) - sum(R) - gap * (nc - 1) - out[0]
            col = max(aw / nc, 0.15)
            if spec["h"]:
                ah = max(H - 2 * pad - Tp[0] - B[-1] - sum(sep) - out[1], 0.15 * nr)
                bh = [ah * x / sum(ratios) for x in ratios]
                bw = [col] * nc
                if asp:                                         # 指定形狀又指定整張的高：框縮到兩邊都放得下
                    f = min(col, min(h / (asp * x) for h, x in zip(bh, ratios)))
                    bw, bh = [f] * nc, [asp * f * x for x in ratios]
            else:
                bw = [col] * nc
                bh = [(asp or 0.75) * col * x for x in ratios]
                H = 2 * pad + Tp[0] + B[-1] + sum(sep) + sum(bh) + out[1]
                if H * 2.54 > 60:
                    bh = [b * 60 / (H * 2.54) for b in bh]
                    H = 60 / 2.54
            free_x = W - 2 * pad - sum(L) - sum(R) - gap * (nc - 1) - sum(bw) - out[0]
            free_y = H - 2 * pad - Tp[0] - B[-1] - sum(sep) - sum(bh) - out[1]
            fig.set_size_inches(W, H, forward=False)
            for k, (g, (r, c)) in enumerate(zip(self.groups, cells)):
                x0 = pad + free_x / 2 + sum(L[:c + 1]) + sum(R[:c]) + gap * c + sum(bw[:c])
                y1 = H - pad - free_y / 2 - out[1] - Tp[0] - sum(bh[:r]) - sum(sep[:r])
                box = [x0 / W, (y1 - bh[r]) / H, bw[c] / W, bh[r] / H]
                for ax in g["axes"]:
                    if getattr(ax, "_colorbar_info", None) is not None:
                        cut = 0.55 * spec["tick"] * PT if gone else 0.0      # 上下貼在一起：色條之間空一點，數字才不會疊到
                        self._place(ax, [(x0 + bw[c] + cg) / W, box[1] + cut / H, cw / W, max(box[3] - 2 * cut / H, 0.01)])
                    else:
                        self._place(ax, box)
                        self._nbins(ax.yaxis, bh[r] * 72, spec)
                        self._nbins(ax.xaxis, bw[c] * 72, spec)
                        self._tick_font(ax)
                cax = PN._cax(g)
                if cax is not None:
                    self._nbins(cax.yaxis, bh[r] * 72, spec)
                top = self.tops.get(id(g["main"]))
                if top is not None:
                    self._place(top, [x0 / W, (y1 + cg) / H, bw[c] / W, cw / H])
                    self._nbins(top.xaxis, bw[c] * 72, spec)
                    self._tick_font(top)
            self.boxes = [(bw[c], bh[r]) for r, c in cells]
            self.margins = (pad + L[0], pad + R[-1], pad + B[-1], pad + Tp[0])
            if turn == 1:
                self._wrap_names()
            for k, g in enumerate(self.groups if turn < 3 else ()):
                if k not in gone and k not in bare:
                    self._corner(g["main"])
        self._line_up(cells, nc)
        self._edges(cells, gone, spec)

    def _corner(self, ax):
        """左下角：Y 最下面的數字和 X 最左邊的數字疊到（色圖、範圍剛好到邊的）→ X 的數字往下一點。"""
        if getattr(ax, "name", "") == "3d":
            return
        ren, got = self.fig.canvas.get_renderer(), []
        for axis in (ax.xaxis, ax.yaxis):
            lo, hi = sorted(axis.get_view_interval())
            axis._update_ticks()
            t = [tk.label1 for tk, v in zip(axis.get_major_ticks(), axis.get_majorticklocs()) if lo <= v <= hi and tk.label1.get_visible() and tk.label1.get_text().strip()]
            got.append([x.get_window_extent(ren) for x in t])
        px = 72.0 / self.fig.dpi
        for a in got[0]:
            for b in got[1]:
                x, y = min(a.x1, b.x1) - max(a.x0, b.x0), min(a.y1, b.y1) - max(a.y0, b.y0)
                if x * px > -1.0 and y * px > -0.4 and a.y0 < b.y0:      # 差一點點碰到也算
                    pad = ax.xaxis._major_tick_kw.get("pad", 2.5) or 2.5
                    ax.tick_params(axis="x", which="major", pad=min(pad + y * px + 0.6, 7.0))
                    return

    def _wrap_names(self):
        """軸的名稱比框還長（矮的圖）→ 單位換到下一行。"""
        ren = self.fig.canvas.get_renderer()
        for g, (w, h) in zip(self.groups, self.boxes):
            for ax in g["axes"]:
                if getattr(ax, "name", "") == "3d":
                    continue
                for t, room in ((ax.yaxis.label, h), (ax.xaxis.label, w)):
                    s = t.get_text()
                    b = t.get_window_extent(ren)
                    if t.get_visible() and "\n" not in s and " (" in s and (b.height if t is ax.yaxis.label else b.width) > 1.12 * room * self.fig.dpi:
                        head, _s, unit = s.rpartition(" (")
                        self.put(t, "text", f"{head}\n({unit}")

    @staticmethod
    def _place(ax, box):
        if getattr(ax, "name", "") != "3d":
            ax.set_aspect("auto")
            ax.set_box_aspect(None)
        ax.set_position(box)
        if getattr(ax, "get_axes_locator", lambda: None)() is not None:
            ax.set_axes_locator(None)                             # 色條自己有一套位置

    @staticmethod
    def _ratios(text, n):
        try:
            v = [float(x) for x in re.split(r"[:：,，\s]+", str(text or "").strip()) if x]
            v = [x for x in v if x > 0]
        except ValueError:
            v = []
        return (v + [1.0] * n)[:n]

    def _deco(self, g, ren, cw, cg):
        """這張圖的框外面，左、右、下、上各要留多少（吋）。"""
        dpi = self.fig.dpi
        main = g["main"]
        box = main.get_window_extent(ren)
        out = [0.0, 0.0, 0.0, 0.0]

        def add(b):
            if b is None or not (b.width > 0 or b.height > 0) or not np.isfinite(b.extents).all():
                return
            for k, v in enumerate((box.x0 - b.x0, b.x1 - box.x1, box.y0 - b.y0, b.y1 - box.y1)):
                out[k] = max(out[k], v / dpi)
        if getattr(main, "name", "") == "3d":
            return [0.05, 0.3, 0.3, 0.05]
        cax = PN._cax(g)
        for ax in g["axes"]:
            if ax is cax:
                continue
            for axis in (ax.xaxis, ax.yaxis):
                add(axis.get_tightbbox(ren))
            for t in (ax.title, ax._left_title, ax._right_title):
                if t.get_visible() and t.get_text():
                    add(t.get_window_extent(ren))
        for axis, k in ((main.yaxis, 0), (main.xaxis, 2)):
            if getattr(axis, "_lta_break", None):                 # 斷開的兩撇會凸出框外一點
                out[k], out[k + 1] = max(out[k], 0.05), max(out[k + 1], 0.05)
        top = self.tops.get(id(main))
        if top is not None:
            b, c = top.xaxis.get_tightbbox(ren), top.get_window_extent(ren)
            out[3] = max(out[3], cg + cw + (max(b.y1 - c.y1, 0) / dpi if b is not None else 0))
        elif cax is not None:
            b, c = cax.yaxis.get_tightbbox(ren), cax.get_window_extent(ren)
            out[1] = max(out[1], cg + cw + (max(b.x1 - c.x1, 0) / dpi if b is not None else 0))
            if cax.yaxis.offsetText.get_text():                   # 「1e−5」寫在色條上面
                out[3] = max(out[3], (cax.yaxis.offsetText.get_window_extent(ren).y1 - c.y1) / dpi)
        if getattr(self, "spec", STYLE)["letter_at"] == "out" and self.spec["letters"] in LETTERS[1:] and (self.lettered or len(self.groups) > 1):
            out[3] = max(out[3], self.spec["letter"] * PT * 1.05)
        return out

    def _line_up(self, cells, nc):
        """同一欄的 Y 軸名稱對齊。"""
        ren, dpi = self.fig.canvas.get_renderer(), self.fig.dpi
        for c in range(nc):
            axs = [g["main"] for g, (_r, cc) in zip(self.groups, cells) if cc == c and getattr(g["main"], "name", "") != "3d"]
            far = []
            for ax in axs:
                b = ax.yaxis.get_tightbbox(ren)
                far.append((ax.get_window_extent(ren).x0 - b.x0) / dpi if b is not None else 0.0)
            for ax, f in zip(axs, far):
                if max(far) - f > 1e-3:
                    ax.yaxis.labelpad = 4.0 + (max(far) - f) * 72

    def _edges(self, cells, gone, spec):
        """上下貼在一起的地方：兩張的刻度數字會疊到 → 太靠近接縫的那個數字不寫。"""
        last = max(r for r, _c in cells)
        for k, (r, c) in enumerate(cells):
            above = any(j in gone and cells[j] == (r - 1, c) for j in range(len(cells))) or self.capped and r == 0
            below = k in gone or self.bare and r == last
            if not below and not above:
                continue
            for ax in self.groups[k]["axes"]:
                if getattr(ax, "_colorbar_info", None) is None:
                    self._edge(ax, k, below, above, spec)

    def _edge(self, ax, k, below, above, spec):
        from matplotlib import ticker as TK
        log = ax.get_yscale() == "log"
        if not log and ax.get_yscale() != "linear":
            return
        lo, hi = ax.get_ylim()
        at = (lambda t: np.log(t / lo) / np.log(hi / lo)) if log else (lambda t: (t - lo) / (hi - lo))
        room = 0.62 * spec["tick"] * PT / max(self.boxes[k][1], 1e-6)
        ticks = [t for t in ax.yaxis.get_major_locator()() if min(lo, hi) <= t <= max(lo, hi)]
        ok = [t for t in ticks if (not below or at(t) >= room) and (not above or 1 - at(t) >= room)]
        if len(ok) >= 2 and len(ok) < len(ticks):
            if log and not any(a is ax.yaxis for a, _l, _m in self._loc):
                self._loc.append((ax.yaxis, ax.yaxis.get_major_locator(), ax.yaxis.get_minor_locator()))
            minor = ax.yaxis.get_minor_locator() if log else TK.AutoMinorLocator(spec["minor"]) if spec["minor"] > 1 else TK.NullLocator()
            ax.yaxis.set_major_locator(TK.FixedLocator(ok))
            ax.yaxis.set_minor_locator(minor)
            self._tick_font(ax)

    # -------- 圖例
    def _entries(self, g, names, shown):
        """這張圖的圖例要放哪幾條：[(線, 要寫的字)]。"""
        out, seen = [], set()
        for ax in g["axes"]:
            if getattr(ax, "_colorbar_info", None) is not None:
                continue
            real = {}
            for ln in ax.lines:
                if _named(str(ln.get_label())) and ln.get_visible():
                    real.setdefault(str(ln.get_label()), ln)
            for art in list(ax.patches) + list(ax.collections):   # 直方圖、散點：用真的那一個，圖例的顏色才會跟著換
                if art.get_visible() and str(art.get_label()) in self._faces:
                    real.setdefault(str(art.get_label()), art)
            leg = self.legends.get(id(ax))
            order = []
            if leg is not None:
                for h, t in zip(LH.legend_handles(leg), leg.get_texts()):
                    s = t.get_text()
                    hid = s not in real and any(str(q.get_label()) == s for q in list(ax.lines) + list(ax.patches) + list(ax.collections))
                    if not hid and (s in real or not hasattr(h, "get_xdata") or MS.original(t) in names):
                        order.append((real.get(s, h), s))
            order += [(ln, s) for s, ln in real.items() if s not in {x for _h, x in order}]
            for h, s in order:
                if s not in seen and s not in shown and names.get(s, s):
                    seen.add(s)
                    out.append((h, names.get(s, s), s))
        return out

    def _legend(self, spec):
        self._outside = (0.0, 0.0)
        self._letter_room(spec)
        if not spec["show_legend"]:
            return
        names, shown, ren = self.short_names(spec), set(), self.fig.canvas.get_renderer()
        todo = []
        for g in self.groups:
            got = self._entries(g, names, set() if spec["legend_each"] else shown)
            todo.append(got)
            shown |= {s for _h, _t, s in got}
        total = sum(len(x) for x in todo)
        if total < 2 and (not total or (spec["legend_at"] == "auto" and not any((v or {}).get("label") for v in spec["curves"].values()))):      # 只有一條線：不用圖例（除非自己指定）
            return
        if not spec["legend_each"]:                               # 每張都一樣的幾條：挑最空的那一張放
            sets = [frozenset(s for _h, _t, s in self._entries(g, names, set())) for g in self.groups]
            if len(self.groups) > 1 and len(set(sets)) == 1 and spec["legend_at"] == "auto":
                best = min(range(len(self.groups)), key=lambda k: self._try(self.groups[k]["main"], self._entries(self.groups[k], names, set()), spec, ren, test=True))
                todo = [self._entries(g, names, set()) if k == best else [] for k, g in enumerate(self.groups)]
        for g, got in zip(self.groups, todo):
            if not got:
                continue
            at = spec["legend_at"]
            if at.startswith("outside"):
                self._outside_legend([x for t in todo for x in t], spec, ren, at)
                return
            self._try(g["main"], got, spec, ren)

    def _make(self, ax, got, spec, loc, ncol):
        leg = ax.legend([h for h, _t, _s in got], [t for _h, t, _s in got], loc=loc, ncol=ncol, fontsize=spec["legend"], frameon=spec["legend_frame"],
                        handlelength=1.6, handletextpad=0.5, labelspacing=0.28, columnspacing=1.0, borderaxespad=0.55, borderpad=0.35, fancybox=False, markerscale=self._dot_scale(got))
        for t in leg.get_texts():
            t.set_color("black")
        leg.get_frame().set(edgecolor="black", linewidth=0.6 * spec["frame_lw"], alpha=1.0, facecolor="white")
        if PN._map_art(ax) is not None and not spec["legend_frame"]:
            leg.set_frame_on(True)
            leg.get_frame().set(alpha=0.85, edgecolor="none")
        return leg

    @staticmethod
    def _dot_scale(got):
        """只有很小的點、沒有線的（量測點）：圖例裡放大才看得到顏色。"""
        ms = [h.get_markersize() for h, _t, _s in got if hasattr(h, "get_markersize") and not _drawn(h)]
        return max(1.0, 3.6 / min(ms)) if ms and min(ms) < 3.0 else 1.0

    def _cloud(self, ax, refs=False):
        """圖上的點換到畫面座標，線段中間補點（看圖例會不會蓋到；右軸的線也算）。refs：只看參考線。"""
        got = []
        for one in next((g["axes"] for g in self.groups if g["main"] is ax), [ax]):
            if getattr(one, "_colorbar_info", None) is not None:
                continue
            for ln in one.lines:
                if not ln.get_visible() or (ln.get_gid() == "nohover" and not _named(str(ln.get_label()))) != refs or (refs and not _drawn(ln)):
                    continue
                try:
                    xy = ln.get_transform().transform(np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
                except (ValueError, TypeError):
                    continue
                if len(xy) > 3000:
                    xy = xy[::len(xy) // 3000 + 1]
                if _drawn(ln) and 1 < len(xy):
                    a, b = xy[:-1], xy[1:]
                    f = np.linspace(0, 1, 12 if len(xy) < 800 else 4)[:, None, None]
                    xy = (a[None] * (1 - f) + b[None] * f).reshape(-1, 2)
                got.append(xy)
            for c in one.collections if not refs else ():
                if c.get_visible() and getattr(c, "lta_grid", None) is None and hasattr(c, "get_sizes") and len(c.get_offsets()):
                    got.append(one.transData.transform(np.asarray(c.get_offsets(), float)))
        xy = np.concatenate(got) if got else np.empty((0, 2))
        return xy[np.isfinite(xy).all(axis=1)]

    def _try(self, ax, got, spec, ren, test=False):
        """找一個不會蓋到線的角落；都會蓋到 → 把 Y 軸上面拉高一點放進去。test：只回傳「有多不好放」。"""
        n, raw = len(got), got
        own = spec["axes"].get(str(self.keep[[g["main"] for g in self.groups].index(ax)])) or {}
        fixed = spec["legend_at"] if spec["legend_at"] != "auto" else None
        if fixed:
            leg = self._make(ax, got, spec, fixed, spec["legend_col"] or 1)
            self._mine.append(_Legend(ax, leg))
            return 0
        box, cloud, soft = ax.get_window_extent(ren), self._cloud(ax), self._cloud(ax, refs=True)
        corner = self._letter_box(ax, box, spec)
        cols = [spec["legend_col"]] if spec["legend_col"] else sorted({1, 2 if n > 3 else 1, 3 if n > 5 else 1, n if n <= 4 else 1}, key=lambda c: (c > 1, c))
        best = None
        for nc in cols:
            leg = self._make(ax, got, spec, "upper right", nc)
            b = leg.get_window_extent(ren)
            w, h = b.width, b.height
            ax.legend_ = None
            if w > 0.98 * box.width:
                if nc > 1:
                    continue
                most = max(int(max(len(plain(t)) for _h, t, _s in got) * 0.9 * box.width / w) - 3, 8)
                got = [(h_, _wrap(t, most), s_) for h_, t, s_ in got]
                b = self._make(ax, got, spec, "upper right", 1).get_window_extent(ren)
                w, h = b.width, b.height
                ax.legend_ = None
            for k, loc in enumerate(("upper right", "upper left", "upper center", "lower right", "lower left", "lower center", "center right", "center left")):
                x = box.x0 if "left" in loc else box.x1 - w if "right" in loc else (box.x0 + box.x1 - w) / 2
                y = box.y1 - h if "upper" in loc else box.y0 if "lower" in loc else (box.y0 + box.y1 - h) / 2
                m = 0.25 * spec["legend"] * PT * self.fig.dpi
                hit, near = (int(((a[:, 0] > x - m) & (a[:, 0] < x + w + m) & (a[:, 1] > y - m) & (a[:, 1] < y + h + m)).sum()) if len(a) else 0 for a in (cloud, soft))
                if corner is not None and x < corner[2] and x + w > corner[0] and y < corner[3] and y + h > corner[1]:
                    hit += 10 ** 6
                top = None
                if hit and "upper" in loc and PN._map_art(ax) is None and not self._twin(ax) and ax.get_yscale() == "linear" and own.get("ymax") is None and hit < 10 ** 6 and ax.get_ylim()[0] < ax.get_ylim()[1]:
                    span = cloud[(cloud[:, 0] > x - m) & (cloud[:, 0] < x + w + m), 1]
                    need = (span.max() - box.y0) / max(box.height - h - 2.5 * m, 1.0)
                    top = need if need < (1.9 if ax is self.groups[0]["main"] else 3.0) else None      # 第一張還可以放到圖的上面外面
                score = (0 if not hit else 1 if top else 2, (top or 0) + 0.04 * nc if hit else 0, hit if hit and not top else 0, near > 0, nc, k)
                if best is None or score < best[0]:
                    best = (score, loc, nc, top)
        if best is None:
            best = ((3,), "upper right", cols[0], None)
        if test:
            return best[0]
        if best[0][0] >= 2 and PN._map_art(ax) is None and ax is self.groups[0]["main"] and not own:      # 放哪裡都會蓋到線：放到整張圖的上面
            self._outside_legend(raw, spec, ren, "outside top")
            return best[0]
        if best[3]:
            lo, hi = ax.get_ylim()
            ax.set_ylim(lo, lo + (hi - lo) * best[3])
        self._mine.append(_Legend(ax, self._make(ax, got, spec, best[1], best[2])))
        return best[0]

    def _outside_legend(self, got, spec, ren, at):
        n = len(got)
        ax = self.groups[0]["main"]
        nc = spec["legend_col"] or (1 if at.endswith("right") else min(n, max(2, int(spec["w"] / 2.2))))
        while True:
            leg = self._make(ax, got, spec, "upper right", nc)
            b = leg.get_window_extent(ren)
            ax.legend_ = None
            if nc <= 1 or b.width <= 0.96 * spec["w"] * CM * self.fig.dpi:
                break
            nc -= 1
        w, h = b.width / self.fig.dpi, b.height / self.fig.dpi
        self._outside = (w, 0.0) if at.endswith("right") else (0.0, h)
        kw = dict(loc="center right", bbox_to_anchor=(1.0, 0.5)) if at.endswith("right") else dict(loc="upper center", bbox_to_anchor=(0.5, 1.0))
        leg = self.fig.legend([h_ for h_, _t, _s in got], [t for _h, t, _s in got], ncol=nc, fontsize=spec["legend"], frameon=spec["legend_frame"], handlelength=1.6, handletextpad=0.5,
                              labelspacing=0.28, columnspacing=1.0, borderaxespad=0.1, borderpad=0.35, fancybox=False, **kw)
        for t in leg.get_texts():
            t.set_color("black")
        self._mine.append(_FigLegend(self.fig, leg))

    # -------- (a)(b)(c)
    def _letter_text(self, k, spec):
        start = (spec["letter_start"] or "a").strip()[:1].lower()
        ch = chr((ord(start) - 97 + k) % 26 + 97) if "a" <= start <= "z" else chr(97 + k % 26)
        up = spec["letters"].strip("()").isupper()
        return spec["letters"].replace("a", ch).replace("A", ch.upper() if up else ch)

    def _inside(self, ax, spec):
        """這一張的編號放框裡面嗎（選「框外面」時，上面緊貼著另一張的還是放裡面；v2.196.1）。"""
        return spec["letter_at"] == "in" or id(ax) in self.touch

    def _want_letters(self, spec):
        return spec["letters"] in LETTERS[1:] and (self.lettered or len(self.groups) > 1 or (spec["letter_start"] or "a").strip().lower() not in ("a", ""))

    def _letter_box(self, ax, box, spec):
        """字母在框裡面時佔的地方（圖例不要疊上去）。"""
        if not self._want_letters(spec) or not self._inside(ax, spec):
            return None
        px = spec["letter"] * PT * self.fig.dpi
        return (box.x0, box.y1 - 1.7 * px, box.x0 + 2.2 * px, box.y1)

    def _twin(self, ax):
        return [a for g in self.groups if g["main"] is ax for a in g["axes"] if a is not ax and getattr(a, "_colorbar_info", None) is None]

    def _letter_room(self, spec):
        """字母會蓋到線 → Y 軸上面拉高一點點。"""
        ren = self.fig.canvas.get_renderer()
        for k, g in enumerate(self.groups):
            ax = g["main"]
            if getattr(ax, "name", "") == "3d" or PN._map_art(ax) is not None or ax.get_yscale() != "linear" or (spec["axes"].get(str(self.keep[k])) or {}).get("ymax") is not None:
                continue
            box = ax.get_window_extent(ren)
            c, xy = self._letter_box(ax, box, spec), self._cloud(ax)
            if c is None or not len(xy):
                continue
            v = xy[(xy[:, 0] >= box.x0) & (xy[:, 0] < c[2]) & (xy[:, 1] <= box.y1 + 1), 1]
            if v.size and v.max() > c[1]:
                lo, hi = ax.get_ylim()
                if lo < hi:
                    ax.set_ylim(lo, lo + (hi - lo) * min((v.max() - box.y0) / max(c[1] - box.y0, 1.0), 1.6))

    def _letters(self, spec):
        if not self._want_letters(spec):
            return
        from matplotlib.transforms import ScaledTranslation
        for k, g in enumerate(self.groups):
            ax = g["main"]
            inside = self._inside(ax, spec)
            dx, dy = (0.45, -0.35) if inside else (-0.2, 0.2)
            em = spec["letter"] * PT
            tr = ax.transAxes + ScaledTranslation(dx * em, dy * em, self.fig.dpi_scale_trans)
            ink = "white" if inside and self._dark_corner(ax) else "black"
            kw = dict(transform=tr, ha="left" if inside else "right", va="top" if inside else "bottom", fontsize=spec["letter"], fontweight="bold" if spec["letter_bold"] else "normal", color=ink, clip_on=False, zorder=20)
            text = self._letter_text(k, spec)
            t = ax.text2D(0, 1, text, **kw) if getattr(ax, "name", "") == "3d" else ax.text(0, 1, text, **kw)
            t.set_fontfamily(self.fam)
            self._mine.append(t)

    @staticmethod
    def _dark_corner(ax):
        """字母要放的左上角是不是深色的（色圖）。"""
        m = PN._map_art(ax)
        if m is None:
            return False
        try:
            v = np.ma.masked_invalid(np.ma.asarray(m.get_array(), float))
            if v.ndim == 1 and hasattr(m, "lta_grid"):
                z = np.asarray(getattr(m, "lta_grid")[2], float)
                v = np.ma.masked_invalid(z)
            r, c = max(v.shape[0] // 8, 1), max(v.shape[1] // 8, 1)
            x0, x1 = ax.get_xlim()
            y0, y1 = ax.get_ylim()
            part = v[-r:, :c] if y1 > y0 else v[:r, :c]
            part = part if x1 > x0 else part
            rgb = m.cmap(m.norm(np.ma.median(part)))[:3]
            return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] < 0.5
        except (TypeError, ValueError, IndexError, AttributeError):
            return False

    # -------- 點圖上的東西、線現在的顏色
    def colour_of(self, name):
        from matplotlib.colors import to_hex
        for g in self.groups:
            for ax in g["axes"]:
                for ln in ax.lines:
                    if str(ln.get_label()) == name:
                        try:
                            return to_hex(_ink(ln))
                        except ValueError:
                            return None
                for art in list(ax.patches) + list(ax.collections):
                    if str(art.get_label()) == name:
                        return _face(art)
        return None

    def hit(self, fx, fy):
        """點在圖的哪裡（0–1，左下角是 0）→ (種類, 第幾張, 名字)：curve、legend、xlabel、ylabel、y2label、clabel；什麼都沒有 → None。"""
        fig = self.fig
        ren = fig.canvas.get_renderer()
        x, y = fx * fig.bbox.width, fy * fig.bbox.height

        def inside(b, m=2.0):
            return b is not None and b.x0 - m <= x <= b.x1 + m and b.y0 - m <= y <= b.y1 + m
        legs = [(0, lg) for lg in fig.legends] + [(k, g["main"].get_legend()) for k, g in enumerate(self.groups) if g["main"].get_legend() is not None]
        for k, lg in legs:
            if lg.get_visible() and inside(lg.get_window_extent(ren)):
                return "legend", k, ""
        for k, g in enumerate(self.groups):
            top = self.tops.get(id(g["main"]))
            if top is not None and inside(top.get_tightbbox(ren)):
                return "clabel", k, ""
            for ax in g["axes"]:
                bar = getattr(ax, "_colorbar_info", None) is not None
                if getattr(ax, "name", "") == "3d" or not ax.get_visible():
                    continue
                if bar and inside(ax.get_window_extent(ren)):
                    return "clabel", k, ""
                for axis, kind in ((ax.xaxis, "xlabel"), (ax.yaxis, "clabel" if bar else "ylabel" if ax is g["main"] else "y2label")):
                    if (bar or ax is not g["main"]) and axis is ax.xaxis:
                        continue
                    b = axis.get_tightbbox(ren)
                    if inside(b, 5.0) and not inside(ax.get_window_extent(ren), 0.0):
                        return kind, k, ""
        best = None
        for k, g in enumerate(self.groups):
            for ax in g["axes"]:
                if getattr(ax, "_colorbar_info", None) is not None or getattr(ax, "name", "") == "3d" or not inside(ax.get_window_extent(ren), 0.0):
                    continue
                for ln in ax.lines:
                    if not ln.get_visible() or not _named(str(ln.get_label())) or not len(ln.get_xdata()):
                        continue
                    xy = ln.get_transform().transform(np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
                    xy = xy[np.isfinite(xy).all(axis=1)]
                    if len(xy) > 1 and _drawn(ln):                # 到線段的距離
                        a, d = xy[:-1], np.diff(xy, axis=0)
                        t = np.clip(((x - a[:, 0]) * d[:, 0] + (y - a[:, 1]) * d[:, 1]) / np.maximum((d ** 2).sum(axis=1), 1e-12), 0, 1)
                        xy = a + t[:, None] * d
                    r = float(np.hypot(xy[:, 0] - x, xy[:, 1] - y).min()) if len(xy) else 1e9
                    if r < 9 and (best is None or r < best[0]):
                        best = (r, k, str(ln.get_label()))
        return ("curve", best[1], best[2]) if best else None

    # -------- 檢查、存檔
    def size_cm(self):
        w, h = self.fig.get_size_inches()
        return float(w * 2.54), float(h * 2.54)

    def problems(self):
        """會被退稿的小地方（一句一條；空的 = 沒問題）。"""
        from matplotlib.transforms import Bbox
        out, fig, spec = list(self.notes), self.fig, self.spec
        with paper_rc(spec):
            fig.canvas.draw()
            ren = fig.canvas.get_renderer()
            page = Bbox([[0, 0], [fig.bbox.width, fig.bbox.height]])
            words = []
            for ax in fig.axes:
                if not ax.get_visible():
                    continue
                three = getattr(ax, "name", "") == "3d"
                for axis in (ax.xaxis, ax.yaxis):
                    lo, hi = sorted(axis.get_view_interval())
                    own = [axis.label] + [t for tk, v in zip(axis.get_major_ticks(), axis.get_majorticklocs()) if lo <= v <= hi for t in (tk.label1, tk.label2)]
                    words += [] if three else [(t, axis) for t in own if t.get_visible() and t.get_text().strip()]
                words += [(t, None) for t in ax.texts if t.get_visible() and t.get_text().strip()]
            boxes = [(t.get_text(), t.get_window_extent(ren), t, a) for t, a in words]
            cut = [s for s, b, _t, _a in boxes if b.x0 < page.x0 - 1 or b.y0 < page.y0 - 1 or b.x1 > page.x1 + 1 or b.y1 > page.y1 + 1]
            if cut:
                out.append(f"有 {len(cut)} 個字超出圖外（例如「{plain(cut[0])}」）：圖加寬一點或字小一點")
            hit = []
            for k, (s, b, _t, _a) in enumerate(boxes):
                for s2, b2, _t2, _a2 in boxes[k + 1:]:
                    x, y = min(b.x1, b2.x1) - max(b.x0, b2.x0), min(b.y1, b2.y1) - max(b.y0, b2.y0)
                    if x > 1.0 and y > 0.2 * min(b.height, b2.height):
                        hit.append((plain(s), plain(s2)))
            if hit:
                out.append(f"「{hit[0][0]}」和「{hit[0][1]}」疊在一起：刻度間隔大一點、或圖大一點")
            small = min([t.get_fontsize() for _s, _b, t, _a in boxes] + [spec["legend"] if spec["show_legend"] else 99], default=99)
            if small < 5:
                out.append(f"最小的字只有 {small:g} pt：Nature 至少要 5 pt，多數期刊要 6–8 pt")
        for g in self.groups:
            leg = g["main"].get_legend()
            if leg is None or not leg.get_visible():
                continue
            b, xy, m = leg.get_window_extent(ren), self._cloud(g["main"]), 0.5 * spec["legend"] * PT * fig.dpi
            if PN._map_art(g["main"]) is None and len(xy) and ((xy[:, 0] > b.x0 + m) & (xy[:, 0] < b.x1 - m) & (xy[:, 1] > b.y0 + m) & (xy[:, 1] < b.y1 - m)).any():
                out.append("圖例蓋到線了：位置改「自動」或放到外面")
                break
        if self.size_cm()[1] > 24:
            out.append(f"整張高 {self.size_cm()[1]:.0f} cm，超過一頁（約 24 cm）：少放幾張、框改扁一點、或排成兩欄")
        if spec["lw"] < 0.5 or spec["frame_lw"] < 0.4:
            out.append("線太細（小於 0.5 pt），印出來可能看不到")
        font, sub = font_of(spec["font"])
        if sub:
            out.append(f"這台電腦沒有 {spec['font']}，先用 {font} 代替")
        return out

    def save(self, path, dpi=None):
        """照公分大小存；回傳說明。PDF、SVG 是向量（字可以在 Illustrator 裡改）。"""
        spec = self.spec
        kw = dict(dpi=int(dpi or spec["dpi"]))
        low = str(path).lower()
        if spec["transparent"]:
            kw["transparent"] = True
        else:
            kw["facecolor"] = "white"
        if low.endswith((".tif", ".tiff")):
            kw["pil_kwargs"] = {"compression": "tiff_lzw"}
        with paper_rc(spec):
            self.fig.savefig(path, **kw)
        w, h = self.size_cm()
        return f"{w:.1f} × {h:.1f} cm" + ("，向量" if low.endswith((".pdf", ".svg", ".eps")) else f"，{kw['dpi']} dpi")


class _Legend:
    def __init__(self, ax, leg):
        self.ax, self.leg = ax, leg

    def remove(self):
        if self.ax.legend_ is self.leg:
            self.ax.legend_ = None


class _FigLegend:
    def __init__(self, fig, leg):
        self.fig, self.leg = fig, leg

    def remove(self):
        if self.leg in self.fig.legends:
            self.fig.legends.remove(self.leg)
