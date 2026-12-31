"""一行放得下的文字（v2.85.0）：放不下就從後面切掉、加「…」。不用 Tk（measure 由呼叫的人給），自我測試不開視窗也能測。"""
from __future__ import annotations


def fit_text(text, width, measure):
    """一行放得下的文字：放不下就從後面切掉、加「…」（二分搜尋，最多量 log₂(長度) 次）。measure(字串) → 像素。"""
    text = str(text or "").replace("\n", " ")
    if width <= 0 or measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid].rstrip() + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


# ---- 中文換行（v2.166.0）--------------------------------------------------------------------
# Tk 自己只會在空白的地方換行：中文句子裡有一個空白就提早斷（右邊空一大塊），沒有空白時又會把英文字、數字從中間切開，
# 句號、右括號還會自己跑到下一行。這裡先照排版的規矩分好行，再交給 Tk。
_NO_START = frozenset("，。、；：？！）」』】》〉〕…—～·・％%,.;:?!)]}’”°′″²³⁺⁻⁴ₒ₀")      # 不放在一行的開頭
_TAIL = "，。、；：！？）」』》〉〕…"                                                          # 算最後一行剩幾個字時不算標點
_NO_END = frozenset("（「『【《〈〔([{‘“#＃$±≤≥<>≈~")                                    # 不放在一行的最後
_UNIT_FIRST = frozenset("munpfkMGTVAWΩSKHBCJNFsghdμµ°℃%")                             # 數字後面接著的單位（100 μA）不拆開


def is_wide(ch):
    """中文、全形的字：每一個字前後都可以換行（標點另外看）。"""
    return ("\u2e80" <= ch <= "\ua4cf" or "\uac00" <= ch <= "\ud7a3" or "\uf900" <= ch <= "\ufaff"
            or "\ufe30" <= ch <= "\ufe4f" or "\uff00" <= ch <= "\uffef")


def has_wide(text):
    return any(is_wide(c) for c in text)


def _pieces(text):
    """拆成「不能再拆開」的小塊（英文字、數字和單位、中文字連著它的標點）；空白跟在前一塊的最後。"""
    out, cur = [], ""
    n = len(text)
    for i, ch in enumerate(text):
        if cur:
            prev = cur[-1]
            brk = False
            if prev == " ":
                if ch != " ":
                    core = cur.rstrip(" ")
                    num_unit = core and core[-1].isdigit() and ch in _UNIT_FIRST and not (i + 3 < n and text[i:i + 3].isalpha() and text[i:i + 3].isascii())
                    brk = not num_unit and ch not in _NO_START and not (core and core[-1] in _NO_END)
            elif (is_wide(ch) or is_wide(prev)) and ch != " ":
                brk = ch not in _NO_START and prev not in _NO_END
            if brk:
                out.append(cur)
                cur = ""
        cur += ch
    if cur:
        out.append(cur)
    return out


def _split_long(piece, width, measure):
    """一塊就比整行寬（很長的路徑、網址）：只好從字中間切。"""
    out, cur = [], ""
    for ch in piece:
        if cur and measure(cur + ch) > width:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    return out + [cur] if cur else out


def wrap_lines(text, width, measure):
    """照寬度分行 → [一行, …]。measure(字串) → 像素。最後一行不會只剩一兩個字（從上一行借幾個下來）。"""
    out = []
    for para in str(text or "").split("\n"):
        if width <= 0 or measure(para) <= width:
            out.append(para)
            continue
        lines, cur, cur_w = [], [], 0
        for p in _pieces(para):
            w = measure(p)
            bare = measure(p.rstrip(" ")) if p[-1] == " " else w
            if cur and cur_w + bare > width:
                lines.append(cur)
                cur, cur_w = [], 0
            if not cur and bare > width:
                parts = _split_long(p, width, measure)
                lines += [[q] for q in parts[:-1]]
                p = parts[-1]
                w = measure(p)
            cur.append(p)
            cur_w += w
        if cur:
            lines.append(cur)
        if len(lines) > 1:                                      # 孤字：最後一行太短 → 從上一行借
            a, b = lines[-2], lines[-1]
            need = 3 * measure("中") - 0.5
            while len(a) > 4 and measure("".join(b).rstrip().rstrip(_TAIL)) < need and measure("".join(a[-1:] + b).rstrip()) <= width:
                b.insert(0, a.pop())
        out += ["".join(ln).rstrip(" ") for ln in lines]
    return out


_STOP, _PAUSE = frozenset("。；！？"), frozenset("，、：）」】")


def even_lines(text, width, measure, most=4):
    """標題、滑鼠提示用（v2.216.0，Balanced text）：行數和 wrap_lines 一樣，但是每一行差不多長、盡量斷在標點後面。
    以前「檢查有沒」「有選錯（…」：上面一行塞滿、一個詞被拆成兩半。一段超過 most 行的（長的說明）照舊。"""
    out = []
    for para in str(text or "").split("\n"):
        got = wrap_lines(para, width, measure)
        out += _even(para, width, measure, len(got)) or got if 2 <= len(got) <= most else got
    return out


def _even(para, width, measure, lines):
    """分成 lines 行：每一行和平均差多少 ＋ 斷在標點以外的地方要扣分，加起來最小的那一種。排不出來 → None。"""
    ps = _pieces(para)
    n, at = len(ps), [0.0]
    for p in ps:
        at.append(at[-1] + measure(p))
    trim = [measure(p) - measure(p.rstrip(" ")) if p.endswith(" ") else 0.0 for p in ps]      # 行尾的空白不算寬
    fine = [0.0 if e in _STOP else 0.15 if e in _PAUSE else 0.45 for e in (p.rstrip(" ")[-1:] for p in ps)]
    mean = at[-1] / lines
    best = {0: (0.0, ())}                                                    # 放了幾塊 → (扣多少, 在哪裡斷)
    for k in range(1, lines + 1):
        nxt = {}
        for i, (cost, cuts) in best.items():
            for j in range(i + 1, n + 1):
                w = at[j] - at[i] - trim[j - 1]
                if w > width:
                    break
                if (j == n) != (k == lines):
                    continue
                c = cost + abs(w - mean) / width + (0.0 if j == n else fine[j - 1])
                if j not in nxt or c < nxt[j][0]:
                    nxt[j] = (c, cuts + (j,))
        best = nxt
    if n not in best:
        return None
    cuts = (0, *best[n][1])
    return ["".join(ps[i:j]).rstrip(" ") for i, j in zip(cuts, cuts[1:])]


def clamp_lines(text, width, lines, measure):
    """分行，最多 lines 行；放不下的在最後一行加「…」→ (一整段文字, 有沒有切掉)。"""
    got = wrap_lines(text, width, measure)
    if len(got) <= lines:
        return "\n".join(got), False
    full = str(text or "").replace("\n", " ")
    lo, hi = 0, len(full)
    while lo < hi:                                              # 最多放得下幾個字（二分搜尋）
        mid = (lo + hi + 1) // 2
        if len(wrap_lines(full[:mid].rstrip() + "…", width, measure)) <= lines:
            lo = mid
        else:
            hi = mid - 1
    return "\n".join(wrap_lines(full[:lo].rstrip() + "…", width, measure)), True
