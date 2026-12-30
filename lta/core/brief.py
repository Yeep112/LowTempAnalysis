"""⚠ 那幾行的短句（v2.207.0，建議 6）：一次有三個問題時，三行說明就佔滿文字結果的一半，真正的數字反而看不到。
畫面上先寫一行短的（「run 27 沒掃到 Ic」），點那一列才打開原因和怎麼處理；文字結果本身（匯出、複製整段、AI 連線、測試）照舊是整句。

    brief(整句, 短句)   寫那一句的地方登記短句，回傳原本那一句
    short_of(一行)      → 短句；本來就一行放得下、或不是 ⚠ → ""
沒有登記的照標點自己縮：拿掉括號裡的說明，留到第一個「：」「，」「。」（前面只有「run 3」的再往後一段）。
"""
from __future__ import annotations

import re

LONG = 34.0               # 幾個中文字寬以上才收（半形算半個多）
MOST = 30.0               # 短句最多多長
_SAID = {}
_IS = re.compile(r"^\s*(?:run [^：⚠]{1,40}：)?\s*⚠")
_WHO = re.compile(r"^(?:run [\d、 –~－-]+|[\d.]+ K|I[c⁺⁻+−|cꟲ]*|正電流|負電流|第 \d+ \S)?[^：]{0,3}$")


def width(s):
    """幾個中文字寬。"""
    return sum(1.0 if ord(c) > 0x2E7F or c in "⁺⁻⚠μ" else 0.55 for c in str(s))


def is_warning(line):
    return bool(_IS.match(str(line)))


def _key(line):
    return re.sub(r"\s+", " ", str(line)).strip()


def brief(line, short):
    """登記這一行的短句（⚠ 不用寫），回傳原本那一行。"""
    if len(_SAID) > 2000:
        _SAID.clear()
    if short:
        _SAID[_key(line)] = re.sub(r"、run (?=\d)", "、", str(short).strip())
    return line


def _plain(s):
    """拿掉括號裡的說明；括號裡只有幾個字的（I⁺、1.6 K）留著。"""
    was = None
    while was != s:
        was = s
        s = re.sub(r"（([^（）]*)）", lambda m: m.group(0) if width(m.group(1)) <= 6 else "", s)
    return s


def _cut(s):
    s = _plain(s)
    out = ""
    for piece in re.split(r"(?<=[：，。；])|(?= → )", s):
        if out and (width(out + piece) > MOST or width(out) >= 8 and not _WHO.match(out.rstrip("：，。； "))):
            break
        out += piece
    out = out.strip().rstrip("：，。； →")
    if width(out) > MOST:                                     # 一整段都沒有標點：硬切
        keep, w = "", 0.0
        for c in out:
            w += width(c)
            if w > MOST - 1:
                break
            keep += c
        out = keep.rstrip() + "…"
    return out


def short_of(line):
    """畫面上先寫的那一句（有 ⚠）；不是 ⚠、或本來就夠短 → ""。"""
    line = str(line)
    if not is_warning(line) or width(line.strip()) <= LONG:
        return ""
    got = _SAID.get(_key(line))
    if got is None:
        head, _sep, body = line.partition("⚠")
        got = (head.strip() + " " if head.strip() else "") + _cut(body.strip())
    got = got.strip()
    return "⚠ " + got if got and width(got) < 0.8 * width(line.strip()) else ""


def problems(text):
    """整份文字結果有幾個 ⚠ → [那幾行]。"""
    return [ln for ln in str(text or "").split("\n") if is_warning(ln)]
