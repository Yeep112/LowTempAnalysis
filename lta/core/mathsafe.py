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
        if not cbook.is_math_text(s):                   # $ 是單數（例如「$5」）：matplotlib 本來就當一般文字
            good = True
        else:
            from matplotlib.mathtext import MathTextParser
            MathTextParser("path").parse(s, dpi=72)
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


def sanitize(fig):
    bad = []
    try:
        from matplotlib.text import Text
        texts = fig.findobj(Text)
    except Exception:
        return bad
    for t in texts:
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


def safe_glyphs(text):
    """數學式（$…$）外面：「−」→「-」、下標數字 → $_{…}$；數學式裡面不動。"""
    import re
    s = str(text or "")
    if "−" not in s and not any(c in s for c in "₀₁₂₃₄₅₆₇₈₉"):
        return s
    parts = re.split(r"(?<!\\)(\$)", s)
    n_dollar = sum(1 for p in parts if p == "$")
    if n_dollar % 2:                                  # $ 不成對：整段當一般文字，下標換成一般數字就好
        return s.replace("−", "-").translate(_SUBS)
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
            out.append(p)
    return "".join(out)


GLYPH_NOTE = ("ⓘ 這台的 matplotlib 比較舊（3.6 以前），字型裡沒有的「−」「₀」這類符號改用畫得出來的寫法顯示；"
              "標籤本身沒有被改（存的還是原本的文字）")


def fix_glyphs(fig):
    """舊 matplotlib：整張圖的文字換成畫得出來的寫法；回傳改了幾個。新版不用改（回傳 0）。"""
    if not needs_glyph_fix():
        return 0
    try:
        from matplotlib.text import Text
        texts = fig.findobj(Text)
    except Exception:
        return 0
    n = 0
    for t in texts:
        try:
            s = t.get_text()
            new = safe_glyphs(s)
            if new != s and not t.get_usetex() and ok(new):   # 這台的數學式畫不了（套件版本不合）就不換
                if not hasattr(t, "lta_orig"):                # v2.79.0：記住原本的字（圖例點一下隱藏、改名用原本的名字對）
                    t.lta_orig = s
                t.set_text(new)
                n += 1
        except Exception:
            continue
    return n
