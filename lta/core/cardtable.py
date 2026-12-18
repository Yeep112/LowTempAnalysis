"""結果卡 → 表格文字（v2.80.0）：貼到 Excel（Tab 分隔）、LaTeX、Markdown。

卡片的值像「12.3 ± 0.4 μA」：拆成 數值、誤差、單位 三欄（Excel 好算）；LaTeX 用 \\pm、μ → \\mu。
"""
from __future__ import annotations

import re

_PM = re.compile(r"^\s*([+\-−]?[\d.]+(?:[eE][+\-−]?\d+)?)\s*(?:±|\+/-|\+-)\s*([\d.]+(?:[eE][+\-−]?\d+)?)\s*(.*?)\s*$")
_NUM = re.compile(r"^\s*([+\-−]?[\d.]+(?:[eE][+\-−]?\d+)?)\s*(.*?)\s*$")


def split(val):
    """「12.3 ± 0.4 μA」→ ("12.3", "0.4", "μA")；「0.82」→ ("0.82", "", "")；不是數字 → (原文, "", "")。"""
    s = str(val).strip()
    m = _PM.match(s)
    if m:
        return m.group(1).replace("−", "-"), m.group(2), m.group(3)
    m = _NUM.match(s)
    if m and m.group(1) not in (".", "-"):
        return m.group(1).replace("−", "-"), "", m.group(2)
    return s, "", ""


def to_tsv(cards, title=""):
    rows = [("名稱", "數值", "誤差", "單位")] + [(str(n),) + split(v) for n, v in cards]
    head = [title] if title else []
    return "\n".join(head + ["\t".join(r) for r in rows])


_TEX = {"μ": r"\mu ", "µ": r"\mu ", "Ω": r"\Omega", "Δ": r"\Delta ", "°": r"^\circ", "×": r"\times ",
        "−": "-", "₀": "_0", "₁": "_1", "₂": "_2", "ᶜ": "_c", "%": r"\%", "_": r"\_", "&": r"\&", "#": r"\#"}


def _tex(s):
    return "".join(_TEX.get(ch, ch) for ch in str(s))


def to_latex(cards, title=""):
    out = [r"\begin{table}[h]", r"\centering"]
    if title:
        out.append(r"\caption{" + _tex(title) + "}")
    out += [r"\begin{tabular}{lr}", r"\hline", r"名稱 & 數值 \\", r"\hline"]
    for n, v in cards:
        num, err, unit = split(v)
        if err:
            cell = f"${num} \\pm {err}$" + (f" $\\mathrm{{{_tex(unit)}}}$" if unit else "")
        elif unit or num != str(v).strip():
            cell = f"${num}$" + (f" $\\mathrm{{{_tex(unit)}}}$" if unit else "")
        else:
            cell = _tex(v)
        out.append(f"{_tex(n)} & {cell} \\\\")
    out += [r"\hline", r"\end{tabular}", r"\end{table}"]
    return "\n".join(out)


def to_markdown(cards, title=""):
    out = ([f"**{title}**", ""] if title else []) + ["| 名稱 | 數值 |", "|---|---|"]
    out += [f"| {n} | {v} |" for n, v in cards]
    return "\n".join(out)
