"""標籤、標題、圖例的數學式（$...$）寫錯時，不要讓整張圖畫不出來。（使用者 2026-12-15：
X 標籤打到一半變成 `V$_\\mathrm BG}$`，matplotlib 看不懂，之後這個分析每一筆都「發生錯誤」。）

  ok(文字)        數學式看得懂嗎（沒有 $ 的一律 True；結果有快取）
  plain(文字)     看不懂的 → 當一般文字顯示（$ 前面加 \\，原樣印出來）
  sanitize(fig)   整張圖所有文字（標題、軸標籤、圖例、色條、註解…）看不懂的換成一般文字；回傳換掉的原文
  HINT            給使用者看的一句話：怎麼改
"""
from __future__ import annotations

_cache = {}
HINT = "數學式要寫在一對 $…$ 裡，{ } 要成對，例如 V$_\\mathrm{BG}$ (V)；不要數學式就把 $ 拿掉"


def ok(text):
    s = str(text or "")
    if "$" not in s:
        return True
    if s in _cache:
        return _cache[s]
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
