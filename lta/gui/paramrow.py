"""參數區一列怎麼排（v2.180.0，使用者 2026-12-28：介面優化）。

以前名稱比較長的參數一律「名稱一行、輸入框下一行整排」，填一個數字也佔兩行、輸入框拉到四百多像素；上限、下限各佔兩行。
125 % 縮放的筆電上，參數區一次只看得到兩個半。現在：
  · 上限、下限（從、到）併成一列：「擬合範圍（…）　[　] ～ [　]」
  · 只填一個數字的，輸入框縮短、靠右對齊，名稱放左邊（放不下自己換行）
選單、要打很多字的（逐條平移、排除的點…）照舊整排。"""
from __future__ import annotations

import re

_BLANK = re.compile(r"空白\s*=\s*([^；;）)]+)")

RANGES = {"lo": "hi", "tr_lo": "tr_hi", "fft_lo": "fft_hi", "vmin": "vmax"}
# 寫成文字、其實只填一個數字的（空白 = 自動、全部）
ONE_NUMBER = {"x0", "df_x0", "df_period", "df_W", "vds", "tol", "env_w", "tr_rn", "tr_gap", "d0_vb", "delta", "other_v", "current", "iac_all", "vg_at", "pos", "cut_at",
              "tr_i0", "tr_cutB", "jde_zero", "jj_area", "bj_gap", "d2_ylim"}


def blank(label):
    """「真正的零磁場（空白 = 自動找中心）」→（「真正的零磁場」, 「自動找中心」）：空白代表什麼，寫在輸入框裡面，名稱就短了（v2.213.0）。沒有寫的 → (原樣, "")。"""
    m = _BLANK.search(label)
    if m is None:
        return label, ""
    out = label[:m.start()] + label[m.end():]
    out = re.sub(r"([，；、,;])\s*[，；、,;]\s*", r"\1", out)                      # 拿掉以後多出來的標點、空括號
    out = re.sub(r"\s*[，；、,;]\s*(?=[）)])", "", out)
    out = re.sub(r"([（(])\s*[，；、,;]\s*", r"\1", out)
    return re.sub(r"\s*(?:（\s*）|\(\s*\))", "", out).rstrip(), m.group(1).strip()


def title(lo):
    """下限那一個的名稱 → 兩格一起的名稱：「擬合範圍下限（X 軸…）」→「擬合範圍（X 軸…）」。"""
    t = re.sub(r"[：:]?\s*(?:下限|從)(?=（|\(|$)", "", lo)
    t = t.replace("這個位置以上的線", "這一段位置的線")
    t = re.sub(r"^只用 (\S+) ≥", r"只用這一段 \1", t)
    return t if t != "手動" else "手動範圍"


def pairs(visible):
    """畫面上緊接著的上下限 → {下限的 key: 上限那個參數}。中間隔著別的（自己釘過、收進進階的）就各自一列。"""
    return {a.key: b for a, b in zip(visible, visible[1:]) if RANGES.get(a.key) == b.key and a.kind != "bool" and a.section == b.section}


def room(text, least=10, most=16):
    """輸入框要多寬（字）：裡面那一句「自動找中心」寫得下。"""
    return min(max(least, 2 * len(text) + 2), most)


def short(prm):
    """只填一個數字：輸入框縮短、靠右對齊，不用拉滿整排。"""
    return prm.lines <= 1 and (prm.kind in ("int", "float") or (prm.kind == "text" and prm.key in ONE_NUMBER))
