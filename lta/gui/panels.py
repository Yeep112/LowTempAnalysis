"""一張圖裡的「子圖」：摺疊（隱藏）某幾張、剩下的放大填滿；存圖時只存選的那幾張。

子圖 = 一個有 gridspec 位置的主座標軸 ＋ 它的右軸（twinx）＋ 它的色條。
隱藏的子圖不刪掉（索引不變：軸標籤、色階、圖例這些依編號記住的設定照舊），只是看不見、不佔排版；
剩下的子圖換到新的 gridspec：沒有子圖的列、欄拿掉，空出來的格子讓相鄰的子圖延伸過去。
"""
from __future__ import annotations

import numpy as np


def spec_of(ax):
    """ax 的 subplotspec；沒有就 None。舊的 matplotlib（3.5 以前，量測電腦的 Anaconda）只有子圖有 get_subplotspec，
    色條、add_axes 加的軸沒有這個方法（2026-12-15 量測電腦 2D 色圖：'Axes' object has no attribute 'get_subplotspec'）。"""
    f = getattr(ax, "get_subplotspec", None)
    if f is None:
        return None
    try:
        return f()
    except Exception:
        return None


def _twins(ax):
    try:
        return [a for a in ax._twinned_axes.get_siblings(ax) if a is not ax]
    except Exception:
        return []


def groups(fig):
    """[dict(main=主軸, axes=[主軸、右軸、色條…], label=名稱)]，照圖裡的順序。"""
    out, seen = [], set()
    axes = list(fig.axes)
    for ax in axes:
        if id(ax) in seen or spec_of(ax) is None:
            continue
        if getattr(ax, "_colorbar_info", None) is not None:
            continue
        sib = [a for a in axes if a is ax or a in _twins(ax)]
        main = sib[0]
        members = [a for a in sib]
        for a in members:
            seen.add(id(a))
        out.append(dict(main=main, axes=members))
    mains = {id(a): g for g in out for a in g["axes"]}
    for ax in axes:                                     # 色條跟著它的主圖
        info = getattr(ax, "_colorbar_info", None)
        if info is None:
            continue
        for par in info.get("parents") or []:
            g = mains.get(id(par))
            if g is not None:
                g["axes"].append(ax)
                seen.add(id(ax))
                break
    for k, g in enumerate(out):
        g["label"] = label_of(g["main"], k)
        g["short"] = short_label(g["main"], k, g["label"])
    return out


def short_label(ax, k, full=""):
    """v2.102.0：多張圖開關上的短名字（「3. 門檻」）；完整的放滑鼠提示。切線面板 → 「✂ 切線圖」。"""
    if getattr(ax, "_lta_cutpanel", False):
        return f"{k + 1}. ✂ 切線圖"
    t = (full or label_of(ax, k)).split(". ", 1)[-1]
    for sep in (" @", "@", "（", " (", "(", "：", ":", "，", ","):
        head = t.split(sep)[0].strip()
        if head:
            t = head
    t = t.rstrip("…").strip()
    return f"{k + 1}. {t[:10]}" + ("…" if len(t) > 10 else "")


def label_of(ax, k):
    """子圖的名稱：小標題 → Y 軸 → X 軸 → 「圖 k」。"""
    from ..core.measurement import plain
    for t in (ax.get_title(), ax.get_title("left"), ax.get_ylabel(), getattr(ax, "get_zlabel", lambda: "")(),
              ax.get_xlabel()):
        t = plain(str(t or "")).replace("$", "").strip()
        if t:
            t = t.split("\n")[0]
            return f"{k + 1}. {t[:22]}" + ("…" if len(t) > 22 else "")
    return f"{k + 1}. 圖 {k + 1}"


def visible_groups(fig):
    return [g for g in groups(fig) if g["main"].get_visible()]


def _cells(spec):
    return range(spec.rowspan.start, spec.rowspan.stop), range(spec.colspan.start, spec.colspan.stop)


def hide(fig, hidden):
    """把 hidden（子圖編號）藏起來，剩下的重新排滿。回傳實際藏了幾張（全部都藏 → 一張都不藏）。"""
    gs_all = groups(fig)
    hidden = {int(k) for k in hidden if 0 <= int(k) < len(gs_all)}
    if not hidden or len(hidden) >= len(gs_all):
        return 0
    for a in fig.axes:                                  # 原本的位置（存圖時要把藏起來的那張拿出來用）
        if not hasattr(a, "_lta_spec0"):
            a._lta_spec0 = spec_of(a)
    for k in hidden:
        for a in gs_all[k]["axes"]:
            a.set_visible(False)
            a.set_in_layout(False)
            a._lta_folded = True
    vis = [g for k, g in enumerate(gs_all) if k not in hidden]
    specs = [spec_of(g["main"]) for g in vis]
    gs = specs[0].get_gridspec()
    if any(sp.get_gridspec() is not gs for sp in specs):
        return len(hidden)                              # 巢狀的排版：只藏起來，不重排
    rows = sorted({r for sp in specs for r in _cells(sp)[0]})
    cols = sorted({c for sp in specs for c in _cells(sp)[1]})
    ri = {r: i for i, r in enumerate(rows)}
    ci = {c: i for i, c in enumerate(cols)}
    spans = []
    for sp in specs:
        rr = [ri[r] for r in _cells(sp)[0] if r in ri]
        cc = [ci[c] for c in _cells(sp)[1] if c in ci]
        spans.append([min(rr), max(rr) + 1, min(cc), max(cc) + 1])
    nr, nc = len(rows), len(cols)
    occ = -np.ones((nr, nc), int)
    for k, (r0, r1, c0, c1) in enumerate(spans):
        occ[r0:r1, c0:c1] = k
    changed = True
    while changed:                                      # 空出來的格子：讓相鄰的子圖延伸過去
        changed = False
        for k, s in enumerate(spans):
            r0, r1, c0, c1 = s
            if r1 < nr and (occ[r1, c0:c1] == -1).all():
                occ[r1, c0:c1] = k
                s[1] += 1
                changed = True
            elif r0 > 0 and (occ[r0 - 1, c0:c1] == -1).all():
                occ[r0 - 1, c0:c1] = k
                s[0] -= 1
                changed = True
            elif c1 < nc and (occ[r0:r1, c1] == -1).all():
                occ[r0:r1, c1] = k
                s[3] += 1
                changed = True
            elif c0 > 0 and (occ[r0:r1, c0 - 1] == -1).all():
                occ[r0:r1, c0 - 1] = k
                s[2] -= 1
                changed = True
    hr = gs.get_height_ratios() or [1] * gs.nrows
    wr = gs.get_width_ratios() or [1] * gs.ncols
    new = fig.add_gridspec(nr, nc, height_ratios=[hr[r] for r in rows], width_ratios=[wr[c] for c in cols])
    for g, (r0, r1, c0, c1) in zip(vis, spans):
        for a in g["axes"]:
            if spec_of(a) is not None:
                a.set_subplotspec(new[r0:r1, c0:c1])
    return len(hidden)


class Keep:
    """存圖時暫時只留 keep 這幾張子圖（標題可以藏起來、或換成自己的大標題），with 結束後原樣還原。"""

    def __init__(self, fig, keep=None, titles=True, suptitle=None):
        self.fig, self.keep, self.titles, self.suptitle = fig, keep, titles, suptitle
        self._saved = []

    def __enter__(self):
        fig = self.fig
        for a in fig.axes:
            self._saved.append((a, spec_of(a), a.get_visible(), a.get_in_layout()))
        st = getattr(fig, "_suptitle", None)
        self._sup = (st, st.get_text() if st is not None else None, st.get_visible() if st is not None else None,
                     st.get_in_layout() if st is not None else None)
        self._titles = []
        gs_all = groups(fig)
        if self.keep is not None:
            keep = {int(k) for k in self.keep if 0 <= int(k) < len(gs_all)}
            if any(getattr(gs_all[k]["main"], "_lta_folded", False) for k in keep):
                for a in fig.axes:                      # 要存的子圖現在是摺疊的：先回到原本的排版
                    sp0 = getattr(a, "_lta_spec0", None)
                    if sp0 is not None:
                        a.set_subplotspec(sp0)
                    if getattr(a, "_lta_folded", False):
                        a.set_visible(True)
                        a.set_in_layout(True)
                hide(fig, [k for k in range(len(gs_all)) if k not in keep])
            else:
                hide(fig, [k for k in range(len(gs_all)) if k not in keep and gs_all[k]["main"].get_visible()])
        if not self.titles:
            for g in gs_all:
                for a in g["axes"]:
                    for loc in ("center", "left", "right"):
                        t = a.get_title(loc)
                        if t:
                            self._titles.append((a, loc, t))
                            a.set_title("", loc=loc)
            if st is not None:
                st.set_visible(False)
                st.set_in_layout(False)
        if self.suptitle:
            self._new_sup = None
            if st is not None:
                st.set_text(self.suptitle)
                st.set_visible(True)
                st.set_in_layout(True)
            else:
                self._new_sup = fig.suptitle(self.suptitle)
        return self

    def __exit__(self, *exc):
        fig = self.fig
        for a, sp, vis, inl in self._saved:
            if sp is not None and spec_of(a) is not sp:
                a.set_subplotspec(sp)
            a.set_visible(vis)
            a.set_in_layout(inl)
        for a, loc, t in self._titles:
            a.set_title(t, loc=loc)
        st, text, vis, inl = self._sup
        if st is not None:
            st.set_text(text)
            st.set_visible(vis)
            st.set_in_layout(inl)
        new = getattr(self, "_new_sup", None)
        if new is not None:
            try:
                new.remove()
            except Exception:
                new.set_visible(False)
            fig._suptitle = None
        return False
