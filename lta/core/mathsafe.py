"""標籤、標題、圖例的數學式（$...$）寫錯時，不要讓整張圖畫不出來。（使用者 2026-12-15：
X 標籤打到一半變成 `V$_\\mathrm BG}$`，matplotlib 看不懂，之後這個分析每一筆都「發生錯誤」。）

  ok(文字)        數學式看得懂嗎（沒有 $ 的一律 True；結果有快取）
  plain(文字)     看不懂的 → 當一般文字顯示（$ 前面加 \\，原樣印出來）
  sanitize(fig)   整張圖所有文字（標題、軸標籤、圖例、色條、註解…）看不懂的換成一般文字；回傳換掉的原文
  HINT            給使用者看的一句話：怎麼改
  harden_parser() matplotlib 的數學式解析器一次只讓一個執行緒用、看不懂之後把快取清掉（v2.62.0）
"""
from __future__ import annotations

import threading

_cache = {}
_LOCK = threading.RLock()


def harden_parser():
    """matplotlib 的數學式解析器（pyparsing，packrat 快取）是共用的、不能同時兩個執行緒用；舊版（3.5，量測電腦）
    看不懂一個式子之後快取沒有清，之後看得懂的式子也可能「看不懂」（2026-12-16 雲端 Windows 3.9：
    dV/dV_{\mathrm{TG}} 突然畫不出來）。包一層：同一時間只有一個在解析；失敗時清掉快取再丟出錯誤。可以重複呼叫。"""
    try:
        from matplotlib import _mathtext
        P = _mathtext.Parser
    except Exception:
        return False
    if getattr(P.parse, "_lta_safe", False):
        return True
    orig = P.parse

    def parse(self, *a, **k):
        with _LOCK:
            try:
                return orig(self, *a, **k)
            except Exception:
                for fn in ("reset_cache", "resetCache"):
                    try:
                        getattr(self._expression, fn)()
                        break
                    except Exception:
                        continue
                raise
    parse._lta_safe = True
    parse.__doc__ = orig.__doc__
    P.parse = parse
    return True
HINT = "數學式要寫在一對 $…$ 裡，{ } 要成對，例如 V$_\\mathrm{BG}$ (V)；不要數學式就把 $ 拿掉"


def ok(text):
    s = str(text or "")
    if "$" not in s:
        return True
    if s in _cache:
        return _cache[s]
    harden_parser()
    try:
        from matplotlib import cbook
        for line in s.split("\n"):                      # 一行一行看，和 matplotlib 畫的時候一樣（v2.166.0；整段一起看會抱怨沒有「換行」這個字）
            if "$" in line and cbook.is_math_text(line):        # $ 是單數（例如「$5」）：matplotlib 本來就當一般文字
                from matplotlib.mathtext import MathTextParser
                MathTextParser("path").parse(line, dpi=72)
        good = True
    except Exception:
        good = False
    if len(_cache) > 1000:
        _cache.clear()
    _cache[s] = good
    return good


def plain(text):
    s = str(text or "")
    return s.replace("\\$", "$").replace("$", "\\$")


def texts(fig):
    """圖上的字（標題、軸名稱、刻度、圖例、註解、小圖）。v2.166.0：一個一個地方拿；整張圖 findobj 一次要十幾 ms（每條線、每個刻度都翻一遍），每次重畫都多等。"""
    from matplotlib.text import Text
    out, seen = [], set()

    def add(*ts):
        for t in ts:
            if t is not None and id(t) not in seen:
                seen.add(id(t))
                out.append(t)

    def leg(g):
        if g is not None:
            add(*g.get_texts(), g.get_title())

    def axes(ax):
        add(ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None), *ax.texts)
        for axis in (ax.xaxis, ax.yaxis, getattr(ax, "zaxis", None)):
            if axis is not None:
                add(axis.label, axis.offsetText)
                for tk in axis.majorTicks:
                    add(tk.label1, tk.label2)
        leg(ax.get_legend())
        for a in list(ax.artists) + list(ax.tables):
            add(a) if isinstance(a, Text) else [leg(a) if hasattr(a, "get_texts") else add(*a.findobj(Text))]
        for c in getattr(ax, "child_axes", ()):
            axes(c)
    try:
        add(getattr(fig, "_suptitle", None), *fig.texts)
        for g in fig.legends:
            leg(g)
        for ax in fig.axes:
            axes(ax)
        return out
    except Exception:                                    # 沒看過的圖：照以前全部翻一遍
        try:
            return fig.findobj(Text)
        except Exception:
            return []


def sanitize(fig, found=None):
    bad = []
    for t in (texts(fig) if found is None else found):
        try:
            s = t.get_text()
            if "$" in s and not t.get_usetex() and not ok(s):
                t.set_text(plain(s))
                bad.append(s)
        except Exception:
            continue
    return bad


# ---------------------------------------------------------------- 舊 matplotlib 沒有「借字型」：字型裡沒有的字變方框
# matplotlib 3.6 以後，主字型（微軟正黑體…）沒有的字會自動用別的字型畫；3.5 以前（量測電腦的 Anaconda）不會，
# 「−」（數學減號）、「₀」（下標 0）就畫成 □（使用者 2026-12-15：X 軸「B⊥ − B₀ (μT)」變成「B⊥ □ B□ (μT)」）。
# 舊版就把數學式外面的這些字換成一定畫得出來的寫法：「−」→「-」、₀…₉ → $_{0}$（數學式用 matplotlib 自己的字型）。
_SUBS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
FORCE_GLYPH_FIX = None          # 測試用：True / False 蓋過版本判斷


def needs_glyph_fix():
    if FORCE_GLYPH_FIX is not None:
        return bool(FORCE_GLYPH_FIX)
    try:
        import matplotlib
        v = tuple(int("".join(ch for ch in x if ch.isdigit()) or 0) for x in matplotlib.__version__.split(".")[:2])
        return v < (3, 6)
    except Exception:
        return False


def safe_glyphs(text, lacks=None):
    """數學式（$…$）外面：「−」→「-」、下標數字 → $_{…}$、上標（I⁺、I⁻、A⁻¹）→ $^{…}$；主字型沒有的 ⊥ ∥ ≤ ≥ ∂ ≈ 用數學式寫。數學式裡面不動。
    v2.185.0（使用者 2026-12-28 的影片）：上標以前沒有換，量測電腦上 I⁺、I⁻ 都變成方框。"""
    import re
    s = str(text or "")
    lacks = lacks or _lacks
    odd = {c for c in set(s) if (c in _SIGNS or c in _PLAIN) and lacks(c)}
    if not odd and not any(c in s for c in "−₀₁₂₃₄₅₆₇₈₉⁰⁴⁵⁶⁷⁸⁹⁻⁺ⁿ"):          # ¹²³ 每個字型都有（Latin-1）
        return s
    parts = re.split(r"(?<!\\)(\$)", s)
    n_dollar = sum(1 for p in parts if p == "$")
    if n_dollar % 2:                                  # $ 不成對：整段當一般文字，上下標換成一般數字就好
        return s.replace("−", "-").translate(_SUBS).translate(_SUPS)
    out, in_math = [], False
    for p in parts:
        if p == "$":
            in_math = not in_math
            out.append(p)
        elif in_math:
            out.append(p)
        else:
            p = p.replace("−", "-")
            p = re.sub(r"[₀₁₂₃₄₅₆₇₈₉]+", lambda m: "$_{" + m.group(0).translate(_SUBS) + "}$", p)
            p = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ]+", lambda m: m.group(0) if set(m.group(0)) <= set("¹²³") else "$^{" + m.group(0).translate(_SUPS) + "}$", p)
            for c in odd:
                p = p.replace(c, f"${_SIGNS[c]}$" if c in _SIGNS else _PLAIN[c])
            out.append(p)
    return "".join(out)


def as_signs(text):
    """safe_glyphs 換過的上下標換回一個字的寫法：「I$^{+}$」→「I⁺」（一行純文字用，$ 拿掉會剩下 ^{+}）。"""
    import re
    s = re.sub(r"\$\^\{([-+0-9n]+)\}\$", lambda m: m.group(1).translate(str.maketrans("0123456789-+n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ")), str(text or ""))
    return re.sub(r"\$_\{([0-9]+)\}\$", lambda m: m.group(1).translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")), s)


def original(artist):
    """圖上的字原本怎麼寫（為了畫得出來換過的 → 換之前的）；改名視窗、名字比對用。"""
    now, was = artist.get_text(), getattr(artist, "lta_orig", None)
    return was if was is not None and now in (safe_glyphs(was), beside_math(was)) else now


def drawable(text):
    """一段要放到圖上的字（滑鼠停著的小框這種畫好之後才加的）→ 這台電腦畫得出來的寫法；換過之後的數學式畫不了就照舊。"""
    s = str(text or "")
    new = safe_glyphs(s) if needs_glyph_fix() else beside_math(s)
    return new if new == s or ok(new) else s


GLYPH_NOTE = ("ⓘ 這台的 matplotlib 比較舊（3.6 以前），字型裡沒有的「−」「₀」「⁺」這類符號改用畫得出來的寫法顯示；"
              "標籤本身沒有被改（存的還是原本的文字）")


_ODD = "−⊥∥₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺"
_SUPS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ", "0123456789-+n")
_SIGNS = {"⊥": "\\perp", "∥": "\\parallel", "≤": "\\leq", "≥": "\\geq", "≈": "\\approx", "∂": "\\partial", "∝": "\\propto", "ℏ": "\\hbar", "↕": "\\updownarrow", "⇕": "\\Updownarrow"}      # 主字型沒有才換
_PLAIN = {"⚠": "!"}              # 數學式也沒有的：換成一般的字
_HAS = {}


def _lacks(ch):
    """主字型沒有這個字。"""
    try:
        from matplotlib import font_manager as FM
        path = FM.findfont(FM.FontProperties())
        if (path, ch) not in _HAS:
            _HAS[(path, ch)] = FM.get_font(path).get_char_index(ord(ch)) != 0
        return not _HAS[(path, ch)]
    except Exception:
        return False


def beside_math(text, lacks=_lacks):
    """有數學式的字（「$d^{3}V/dI^{3}$ (kΩ·A⁻¹)」）：式子外面的字 matplotlib 用主字型畫，**不會**借別的字型（新版也一樣），
    主字型沒有的「⁻」「₀」「−」「⊥」變成 ¤（v2.166.0 發現）→ 改用數學式寫。主字型都有的不動。"""
    import re
    s = str(text or "")
    if "$" not in s or not any(c in _ODD and lacks(c) for c in set(s)):
        return s
    parts = re.split(r"(?<!\\)\$", s)
    if len(parts) % 2 == 0:                               # $ 不成對：當一般文字，會借字型
        return s
    for k in range(0, len(parts), 2):                    # 偶數段 = 式子外面
        p = re.sub(r"[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "$^{" + m.group(0).translate(_SUPS) + "}$", parts[k])
        p = re.sub(r"[₀₁₂₃₄₅₆₇₈₉]+", lambda m: "$_{" + m.group(0).translate(_SUBS) + "}$", p)
        parts[k] = p.replace("−", "$-$").replace("⊥", "$\\perp$").replace("∥", "$\\parallel$")
    return "".join(p if k % 2 == 0 else f"${p}$" for k, p in enumerate(parts))


def fix_glyphs(fig, found=None):
    """整張圖的文字換成畫得出來的寫法；回傳改了幾個。舊 matplotlib：safe_glyphs；新版會借字型，只有和數學式寫在一起的字要換（beside_math）。"""
    fix = safe_glyphs if needs_glyph_fix() else beside_math
    n = 0
    for t in (texts(fig) if found is None else found):
        try:
            s = t.get_text()
            new = fix(s)
            if new != s and not t.get_usetex() and ok(new):   # 這台的數學式畫不了（套件版本不合）就不換
                if not hasattr(t, "lta_orig"):                # v2.79.0：記住原本的字（圖例點一下隱藏、改名用原本的名字對）
                    t.lta_orig = s
                t.set_text(new)
                n += 1
        except Exception:
            continue
    return n
