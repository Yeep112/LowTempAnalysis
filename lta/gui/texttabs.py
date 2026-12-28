"""文字結果裡的表對齊（v2.180.0，使用者 2026-12-28：介面優化）。

文字結果用等寬字型、欄和欄之間補空格，中文當兩格寬。可是等寬字型沒有中文字，Windows 會換別的字型補，
一個中文字不是剛好兩格，表頭（最大 Ic、在（mT）…）就和下面的數字錯開，欄越多歪越多。
這裡在放進畫面之前把表找出來，欄和欄之間換成定位點（tab），位置照實際量到的字寬算 → 每一欄都對齊；
複製出來貼到 Excel 也會自己分欄。存成檔案、給別的程式看的文字不變（照舊是空格）。
"""
from __future__ import annotations

import re
from unicodedata import east_asian_width

_TOKEN = re.compile(r"\S+(?: \S+)*")
MOST = 60                    # 比這個長的只整段試一次（不一行一行去掉前後的說明再試）


def cells(line):
    """一行 → [(第幾格開始, 字)]：中間空兩格以上算不同欄；中文算兩格。"""
    out, at, pos = [], 0, 0
    for m in _TOKEN.finditer(line):
        at += sum(2 if east_asian_width(c) in "WF" else 1 for c in line[pos:m.start()])
        out.append((at, m.group()))
        at += sum(2 if east_asian_width(c) in "WF" else 1 for c in m.group())
        pos = m.end()
    return out


def _columns(rows):
    """這幾行是不是一張表 → 每一行的 [第幾欄]；不是 → None。每一行的格數都一樣（三格以上）→ 照順序；不一樣（有空格子）→ 看從第幾格開始（_by_place）。"""
    if len(rows) < 2 or not any(ord(c) > 0x2e80 for r in rows for _a, t in r for c in t):
        return None
    if len({len(r) for r in rows}) == 1:
        return [list(range(len(r))) for r in rows] if len(rows[0]) >= 3 else None
    at = _by_place(rows)
    return [[at[a] for a, _t in r] for r in rows] if at else None


def _by_place(rows):
    """格數不一樣的表 → {第幾格開始: 第幾欄}；不是表 → None。條件：三欄以上、大部分的字都從同樣的格子開始。
    靠右對齊的數字（9 和 10）開始的格子差一點點：同一行不會兩個都有的，算同一欄。"""
    if max(len(r) for r in rows) < 3:
        return None
    starts = [{a for a, _t in r} for r in rows]
    groups = []
    for a in sorted(set().union(*starts)):
        if groups and a - groups[-1][0] <= 4 and not any(a in s and s & set(groups[-1]) for s in starts):
            groups[-1].append(a)
        else:
            groups.append([a])
    many = [sum(bool(s & set(g)) for s in starts) for g in groups]
    if sum(n for n in many if n > 1) < 0.9 * sum(many) or sum(n > 1 for n in many) < 3:
        return None
    return {a: k for k, g in enumerate(groups) for a in g}


def tables(lines):
    """[行] → [(第一行, 最後一行的下一個, 每一行的 [第幾欄])]。一張表 = 連著的幾行，每一行至少兩欄；前後黏著的說明（最多三行）不算。"""
    out, k = [], 0
    got = [cells(ln) if "  " in ln.strip() else [] for ln in lines]
    while k < len(lines):
        if len(got[k]) < 2:
            k += 1
            continue
        j = k
        while j < len(lines) and len(got[j]) >= 2:
            j += 1
        found = next(((a, b, cols) for a in range(k, min(j - 1, k + 4)) for b in range(j, max(a + 1, j - 4), -1)
                      if b - a <= MOST or a == k and b == j for cols in [_columns(got[a:b])] if cols), None)
        if found:
            out.append(found)
        k = j
    return out


def convert(body, measure, gap):
    """→ (換好的字, {第幾行: 定位點 [像素]})。measure(字) = 幾個像素；gap = 欄和欄中間至少空多少。"""
    lines, stops = str(body).split("\n"), {}
    for a, b, cols in tables(lines):
        rows = [cells(ln) for ln in lines[a:b]]
        first = min(r[0][0] for r in rows)
        wide = [0] * (max(c for q in cols for c in q) + 1)
        for r, q in zip(rows, cols):
            for (_p, t), c in zip(r, q):
                wide[c] = max(wide[c], measure(t))
        at = [measure(" " * first)]
        for w in wide[:-1]:
            at.append(at[-1] + (w + gap if w else 0))
        for k, (r, q) in enumerate(zip(rows, cols), a):
            text, now = " " * first + "\t" * q[0], q[0]
            for (_p, t), c in zip(r, q):
                text += "\t" * (c - now) + t
                now = c
            lines[k] = text
            stops[k] = tuple(at[1:])
    return "\n".join(lines), stops
