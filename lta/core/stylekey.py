"""圖上畫得不一樣的點、線（淡色、空心、細線）：圖例寫清楚是什麼（v2.216.0，使用者 2026-12-31：「為何數據點部分是淺色的」）。

畫的時候 `note(線, "淡色：…")`，做圖例之前 `add(ax)`：這張圖真的有才寫、一種寫一次、排在最後面；沒有用到的圖一個字都不會多。
圖例點「1.2 K」時跟著一起藏；點「淡色：…」就只藏這一種。以前只寫在下面的文字裡，圖單獨貼到簡報就看不出來。
"""
from __future__ import annotations

AVERAGED, FILLED, ASIDE = "細線：平均之前的每一張", "空心：用原始的 V 補的", "空心：跳開的點，沒有算進去"


def note(art, text, owner=None):
    """owner：跟著圖例的哪一項一起藏（None = 照顏色自己找）。"""
    if owner is not None:
        art.lta_owner_label = owner
    art.lta_groups = (*(getattr(art, "lta_groups", None) or ()), text)
    art._lta_note = text
    return art


def add(ax):
    """圖例最後面補上每一種樣子是什麼（畫完、做圖例之前叫）→ 多了幾項。"""
    have, n = {str(ln.get_label()) for ln in ax.lines}, 0
    for text in dict.fromkeys(q._lta_note for q in ax.lines if getattr(q, "_lta_note", None)):
        if text in have:
            continue
        ln = next(q for q in ax.lines if getattr(q, "_lta_note", None) == text)
        ax.plot([], [], ls=ln.get_linestyle(), lw=ln.get_linewidth(), marker=ln.get_marker(), ms=ln.get_markersize(), mfc=ln.get_markerfacecolor(), mec=ln.get_markeredgecolor(), mew=ln.get_markeredgewidth(),
                color=ln.get_color(), alpha=ln.get_alpha(), label=text, gid="nohover")
        n += 1
    return n
