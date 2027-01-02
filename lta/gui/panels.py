"""一張圖裡的「子圖」：摺疊（隱藏）某幾張、剩下的放大填滿；存圖時只存選的那幾張。

子圖 = 一個有 gridspec 位置的主座標軸 ＋ 它的右軸（twinx）＋ 它的色條。
隱藏的子圖不刪掉（索引不變：軸標籤、色階、圖例這些依編號記住的設定照舊），只是看不見、不佔排版；
剩下的子圖換到新的 gridspec：沒有子圖的列、欄拿掉，空出來的格子讓相鄰的子圖延伸過去。

v2.130.0（使用者 2026-12-24「隱藏功能要做好」）：摺疊之後也要收乾淨——
  · 別張圖上「指著它」的記號（切線位置、3D 線的位置、門檻檢查的位置…）一起藏：分析程式用 `_common.follow(記號, 那張圖的主軸)` 標記
  · 原本只畫在它身上、大家共用的東西（X 刻度數字和名稱、圖例、色條）搬到還看得到的圖上（`extras`）
  · 一筆一張的格子重新排整齊，不留洞、不會有一張特別大
"""
from __future__ import annotations

import re

import numpy as np

from ..core.quiet import swallowed as _swallowed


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
        if getattr(ax, "_colorbar_info", None) is not None or is_blank(ax):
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
        g["run"] = run_of(g["main"])
    if len({g["run"] for g in out if g["run"] is not None}) < 2:     # 一筆一張的圖才照 run 記（其他的照第幾張記）
        for g in out:
            g["run"] = None
    names = [g["short"].split(". ", 1)[-1] for g in out]
    for g, nm in zip(out, names):                       # 開關上兩顆同名的分得出來：補 run 編號或「log」
        if names.count(nm) > 1:
            more = f"run {g['run']}" if g["run"] is not None else "log" if g["main"].get_yscale() == "log" else ""
            if more:
                g["short"] = f"{g['short'].split('. ', 1)[0]}. {nm[:5]} {more}"
                g["label"] += f"（{more}）"
    return out


def is_blank(ax):
    """格子裡沒有用到、關掉座標軸的空格（7 筆排 2 欄剩的那一格）。"""
    return not ax.axison and not (ax.lines or ax.images or ax.collections or ax.texts or ax.patches)


def run_of(ax):
    """小標題寫的是哪一筆 run（「run 12」）；沒寫 → None。"""
    if getattr(ax, "_lta_run", None) is not None:
        return ax._lta_run
    m = re.search(r"\brun (\d+)|\((\d+)\)", str(ax.get_title() or "") + "\n" + str(ax.get_title("left") or ""))      # 「1.6 K (3)」也算（v2.174.0）
    return int(m[1] or m[2]) if m else None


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
    return f"{k + 1}. {_cut(t)}"


def _cut(t, room=20):
    """最多二十個英文字（十個中文字）寬（v2.213.0：以前一律十個字，「ΔI = I⁺ − I⁻」被切成「ΔI = I⁺ − …」）。"""
    n = 0
    for i, c in enumerate(t):
        n += 2 if ord(c) > 0x2E80 else 1
        if n > room:
            return t[:i].rstrip() + "…"
    return t


def label_of(ax, k):
    """子圖的名稱：小標題 → Y 軸 → X 軸 → 「圖 k」。"""
    from ..core.measurement import plain
    own = getattr(ax, "_lta_panel_name", "")
    if not own and not (ax.get_title() or ax.get_title("left")):
        if getattr(ax, "name", "") == "3d":
            own = "3D 圖"
        elif any(getattr(c, "lta_grid", None) is not None for c in list(ax.images) + list(ax.collections)):
            own = "色圖"                                # 以前寫成 Y 軸的名稱（「1. I」），看不出是哪一張
    if own:
        return f"{k + 1}. {own}"
    for t in (ax.get_title(), ax.get_title("left"), ax.get_ylabel(), getattr(ax, "get_zlabel", lambda: "")(),
              ax.get_xlabel()):
        t = plain(str(t or "")).replace("$", "").strip()
        if t:
            t = t.split("\n")[0]
            return f"{k + 1}. {t[:22]}" + ("…" if len(t) > 22 else "")
    return f"{k + 1}. 圖 {k + 1}"


def thumb(crop, h, w):
    """畫面上的一塊（高 × 寬 × 3）→ 剛好 h × w 的縮圖。以前隔幾點取一點，細線斷成一點一點；每張寬度又差幾個像素，換一筆的時候開關跟著左右晃（v2.213.0）。
    現在分成一格一格：線圖（大部分是底色）取最深（深色版面取最亮）的那一點，線才連得起來；色圖取平均。"""
    import numpy as np
    H, W = crop.shape[:2]
    if H < 2 * h or W < 2 * w:                               # 本來就很小：照位置取
        return np.ascontiguousarray(crop[np.linspace(0, H - 1, h).astype(int)][:, np.linspace(0, W - 1, w).astype(int)])
    few = crop[::7, ::7].reshape(-1, 3).astype(np.int16)
    base = np.median(few, axis=0)
    flat = np.mean(np.abs(few - base).max(axis=1) < 12) > 0.6
    n = 20 if flat else 8                                    # 大螢幕的圖很大：先抽一次。線圖一格還有二十點，一個像素的線也不會漏
    crop = crop[::max(1, H // (n * h)), ::max(1, W // (n * w))]
    r, c = (np.linspace(0, k, m + 1).astype(int) for k, m in ((crop.shape[0], h), (crop.shape[1], w)))
    if flat:
        pick = np.minimum if base.mean() > 127 else np.maximum
        return np.ascontiguousarray(pick.reduceat(pick.reduceat(crop, r[:-1], axis=0), c[:-1], axis=1))
    total = np.add.reduceat(np.add.reduceat(crop.astype(np.uint32), r[:-1], axis=0), c[:-1], axis=1)
    return np.ascontiguousarray((total / (np.diff(r)[:, None, None] * np.diff(c)[None, :, None])).astype("uint8"))


def visible_groups(fig):
    return [g for g in groups(fig) if g["main"].get_visible()]


def on_top(fig):
    """幾張圖疊在別張上面（v2.227.1）：格子沒有重疊、畫出來的位置卻蓋住一半以上。左右 Y 軸、小插圖本來就在同一格，不算。"""
    have = []
    for ax in fig.axes:
        sp = spec_of(ax)
        if sp is not None and ax.get_visible() and ax.get_in_layout() and getattr(ax, "_colorbar_info", None) is None and not is_blank(ax):
            have.append((sp.get_position(fig), ax.get_position(original=True)))

    def over(a, b):
        w, h = min(a.x1, b.x1) - max(a.x0, b.x0), min(a.y1, b.y1) - max(a.y0, b.y0)
        return w * h / max(min(a.width * a.height, b.width * b.height), 1e-12) if w > 0 and h > 0 else 0.0
    return sum(any(over(p, q) > 0.5 and over(s, t) < 0.01 for t, q in have[:k]) for k, (s, p) in enumerate(have))


def seat(fig, px=1.0):
    """照格子把每張圖放好，留固定的邊（標題、刻度、軸名稱放得下）；自動排版排壞的時候用。"""
    W, H = (float(v) for v in fig.bbox.size)
    mains = [a for a in fig.axes if spec_of(a) is not None and a.get_visible()]
    rows = max((spec_of(a).get_topmost_subplotspec().get_gridspec().nrows for a in mains), default=1)
    top, low, gap = 62 * px / H, 52 * px / H, 78 * px / H
    left, right = min(74 * px / W, 0.2), min(16 * px / W, 0.05)
    each = max((1 - top - low - gap * (rows - 1)) / rows, 0.3 / rows)
    was = {k: getattr(fig.subplotpars, k) for k in ("left", "right", "top", "bottom", "wspace", "hspace")}
    fig.subplotpars.update(left=left, right=1 - right, top=1 - top, bottom=low, hspace=min(gap / each, 2.0), wspace=0.28)
    try:
        for ax in mains:
            ax._set_position(spec_of(ax).get_position(fig))
    finally:
        fig.subplotpars.update(**was)


def guard_layout():
    """自動排版（constrained）每次排完都看一次有沒有疊在一起，疊了就照格子自己放（seat）。畫面、存圖、PPT、HTML 都走這裡。重複叫沒關係。"""
    try:
        from matplotlib.layout_engine import ConstrainedLayoutEngine as Eng
    except ImportError:                                 # matplotlib 3.5：沒有這一個，畫面上由 app._unstack 看
        return
    real = Eng.execute
    if getattr(real, "_lta_guard", False):
        return

    def execute(self, fig):
        out = real(self, fig)
        try:
            n = on_top(fig)
            if n:
                seat(fig, float(fig.dpi) / 100)
                fig._lta_seated = n
        except Exception:
            _swallowed()
        return out
    execute._lta_guard = True
    Eng.execute = execute


def _cells(spec):
    return range(spec.rowspan.start, spec.rowspan.stop), range(spec.colspan.start, spec.colspan.stop)


def hide(fig, hidden, marks=True):
    """把 hidden（子圖編號）藏起來，剩下的重新排滿。回傳實際藏了幾張（全部都藏 → 一張都不藏）。
    marks：別張圖上指著它的記號也藏（只存某一張圖時不藏：論文裡色圖常要標出切線在哪）。"""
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
            if marks:
                a._lta_marks_off = True
    vis = [g for k, g in enumerate(gs_all) if k not in hidden]
    _rearrange(fig, gs_all, vis)
    extras(fig)
    return len(hidden)


def _regrid(fig, gs_all, vis, gs):
    """一筆一張的格子（每張剛好一格、大小一樣、兩列兩欄以上）→ 剩下的重新排整齊。不是這種 → False。"""
    if gs.nrows < 2 or gs.ncols < 2 or len(gs_all) < 4:
        return False
    for g in gs_all:
        r, c = _cells(spec_of(g["main"]))
        if spec_of(g["main"]).get_gridspec() is not gs or len(r) != 1 or len(c) != 1:
            return False
    if any(len(set(x)) > 1 for x in (gs.get_height_ratios() or [1], gs.get_width_ratios() or [1])):
        return False
    n = len(vis)
    nc = min(gs.ncols, int(np.ceil(np.sqrt(n))))
    new = fig.add_gridspec(int(np.ceil(n / nc)), nc)
    for k, g in enumerate(vis):
        for a in g["axes"]:
            if spec_of(a) is not None:
                a.set_subplotspec(new[k // nc, k % nc])
    for a in fig.axes:                                  # 沒用到的空格子留在舊的排版會佔位置
        if is_blank(a) and a.get_visible():
            a.set_visible(False)
            a.set_in_layout(False)
            a._lta_folded = True
    return True


def _rearrange(fig, gs_all, vis):
    specs = [spec_of(g["main"]) for g in vis]
    gs = specs[0].get_gridspec()
    if any(sp.get_gridspec() is not gs for sp in specs):
        return                                          # 巢狀的排版：只藏起來，不重排
    if _regrid(fig, gs_all, vis, gs):
        return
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


# ---------------------------------------------------------------- 摺疊之後的收尾（可以整個還原）
def undo_extras(fig):
    for f in reversed(getattr(fig, "_lta_undo", None) or []):
        try:
            f()
        except (ValueError, AttributeError, KeyError, NotImplementedError):
            _swallowed()
    fig._lta_undo = []


def extras(fig):
    """依現在哪幾張看得到：藏跟著它的記號、把共用的刻度／圖例／色條搬到看得到的圖上。先還原上一次的再做，重複叫沒關係。"""
    undo_extras(fig)
    gs_all = groups(fig)
    gone = [g for g in gs_all if not g["main"].get_visible()]
    vis = [g for g in gs_all if g["main"].get_visible()]
    if gone:
        _hide_marks(fig, vis, gone)
        _move_colorbar(fig, vis, gone)
        _move_legend(fig, vis, gone)
    fix_ticks(fig)


def _hide_marks(fig, vis, gone):
    off = {id(g["main"]) for g in gone if getattr(g["main"], "_lta_marks_off", False)}
    for g in vis:
        for ax in g["axes"]:
            names = set()
            for art in ax.get_children():
                main = getattr(art, "_lta_follow", None)
                if main is not None and id(main) in off and art.get_visible():
                    art.set_visible(False)
                    names.add(str(art.get_label()))
                    fig._lta_undo.append(lambda a=art: a.set_visible(True))
            _trim_legend(fig, ax, names)


def _trim_legend(fig, ax, names):
    """圖例裡拿掉藏起來的那幾項（names）；還原時換回原本的圖例。"""
    from .legendhide import _legend_kwargs, legend_handles
    leg = ax.get_legend()
    if leg is None or not names:
        return
    pairs = [(h, t.get_text()) for h, t in zip(legend_handles(leg), leg.get_texts())]
    keep = [(h, n) for h, n in pairs if n not in names]
    if len(keep) == len(pairs):
        return
    if keep:
        shown = {ln.get_label(): ln for ln in ax.lines if ln.get_visible()}      # 用真的線：點圖例一下還能藏那條
        ax.legend([shown.get(n, h) for h, n in keep], [n for _h, n in keep], **_legend_kwargs(leg))
    else:
        ax.legend_ = None

    def back(ax=ax, leg=leg):
        ax.legend_ = leg
    fig._lta_undo.append(back)


def _map_art(ax):
    return next((c for c in list(ax.images) + list(ax.collections) if getattr(c, "lta_grid", None) is not None), None)


def _cax(g):
    return next((a for a in g["axes"] if getattr(a, "_colorbar_info", None) is not None), None)


def _move_colorbar(fig, vis, gone):
    """同一個色階共用一條色條、色條剛好在被摺疊的那張 → 在最後一張看得到的色圖旁邊補一條。"""
    maps = [g for g in vis if _map_art(g["main"]) is not None]
    if not maps or any(_cax(g) is not None for g in maps):
        return
    art = _map_art(maps[-1]["main"])
    for g in gone:
        old, src = _cax(g), _map_art(g["main"])
        if old is None or src is None or src.get_clim() != art.get_clim() or src.get_cmap().name != art.get_cmap().name:
            continue
        cb = fig.colorbar(art, ax=maps[-1]["main"], pad=0.02)
        cb.set_label(old.get_ylabel())
        fig._lta_undo.append(cb.remove)
        return


def _move_legend(fig, vis, gone):
    """看得到的圖都沒有圖例、圖例在被摺疊的那張，而且兩張是同一組顏色的線 → 圖例搬過來。"""
    from matplotlib.colors import to_hex
    from .legendhide import legend_handles
    if any(a.get_legend() is not None for g in vis for a in g["axes"]):
        return
    for g in gone:
        for src in g["axes"]:
            leg = src.get_legend()
            if leg is None:
                continue
            want = []
            for h, t in zip(legend_handles(leg), leg.get_texts()):
                try:
                    want.append((to_hex(h.get_color()), t.get_text()))
                except (AttributeError, ValueError):
                    want.append((None, t.get_text()))
            for v in vis:
                ax, got, used = v["main"], [], set()
                lines = [ln for ln in ax.lines if ln.get_gid() != "nohover" and ln.get_visible() and len(ln.get_xdata()) > 1]
                for col, name in want:
                    ln = next((q for q in lines if id(q) not in used and col is not None and to_hex(q.get_color()) == col), None)
                    if ln is not None:
                        used.add(id(ln))
                        got.append((ln, name))
                if not got or len(got) < 0.6 * len(want):
                    continue
                old = [(ln, ln.get_label()) for ln, _n in got]
                for ln, name in got:                     # 名字也給線：點圖例一下要能藏對的那條
                    ln.set_label(name)
                kw = dict(loc=getattr(leg, "_loc_real", getattr(leg, "_loc", "best")), title=leg.get_title().get_text() or None)
                box = getattr(getattr(leg, "_bbox_to_anchor", None), "_bbox", None)
                if box is not None:
                    kw["bbox_to_anchor"] = tuple(box.bounds) if box.width or box.height else (box.x0, box.y0)
                size = leg.get_texts()[0].get_fontsize()
                new = ax.legend(handles=[ln for ln, _n in got], labels=[n for _l, n in got], fontsize=size, title_fontsize=size,
                                borderaxespad=leg.borderaxespad, **kw)

                def back(ax=ax, new=new, old=old):
                    if ax.get_legend() is new:
                        new.remove()
                    for ln, lab in old:
                        ln.set_label(lab)
                fig._lta_undo.append(back)
                return


def fix_ticks(fig):
    """共用 X 軸時只有最下面那張有數字和名稱：它被摺疊（或最後一列的那一格是空的）→ 換成現在最下面的那張寫。
    色圖並排只有最左邊寫 Y 名稱的也一樣。改過軸名稱之後可以再叫一次（補上去的名稱會跟著換）。"""
    if not hasattr(fig, "_lta_undo"):
        fig._lta_undo = []
    mains = [g["main"] for g in groups(fig) if getattr(g["main"], "name", "") != "3d"]
    pos = {id(a): spec_of(a).get_position(fig) for a in mains}
    vis = [a for a in mains if a.get_visible()]
    eps = 1e-6
    for ax in vis:
        p = pos[id(ax)]
        sib = [a for a in mains if a is not ax and ax.get_shared_x_axes().joined(ax, a)]
        auto = getattr(ax, "_lta_xl_auto", False)
        shown = getattr(ax.xaxis, "_major_tick_kw", {}).get("label1On", True)
        if sib and (auto or not shown or not ax.get_xlabel()):
            below = [a for a in vis if a in sib and pos[id(a)].y1 <= p.y0 + eps
                     and min(pos[id(a)].x1, p.x1) - max(pos[id(a)].x0, p.x0) > eps]
            if not below:
                src = sorted((a for a in sib if a.get_xlabel() and not getattr(a, "_lta_xl_auto", False)), key=lambda a: pos[id(a)].y0)
                if not auto:
                    ax.tick_params(axis="x", which="major", labelbottom=True)
                    ax._lta_xl_auto = True
                    fig._lta_undo.append(
                        lambda a=ax, t=ax.get_xlabel(), on=shown: (a.tick_params(axis="x", which="major", labelbottom=on),
                                         a.set_xlabel(t), setattr(a, "_lta_xl_auto", False)))
                if src:
                    ax.set_xlabel(src[0].get_xlabel())
            elif auto:                                   # 排法換了，下面又有別張：收回來
                ax.tick_params(axis="x", which="major", labelbottom=False)
                ax.set_xlabel("")
                ax._lta_xl_auto = False
        yauto = getattr(ax, "_lta_yl_auto", False)
        if _map_art(ax) is not None and (yauto or not ax.get_ylabel()):
            left = [a for a in vis if a is not ax and _map_art(a) is not None and pos[id(a)].x1 <= p.x0 + eps
                    and min(pos[id(a)].y1, p.y1) - max(pos[id(a)].y0, p.y0) > eps]
            src = [a for a in mains if a is not ax and _map_art(a) is not None and a.get_ylabel()
                   and not getattr(a, "_lta_yl_auto", False) and np.allclose(a.get_ylim(), ax.get_ylim())]
            if not left and src:
                if not yauto:
                    ax._lta_yl_auto = True
                    fig._lta_undo.append(lambda a=ax: (a.set_ylabel(""), setattr(a, "_lta_yl_auto", False)))
                ax.set_ylabel(src[0].get_ylabel())
    dedupe_cbar_labels(fig, vis, pos)


def stacked(fig):
    """上下排、X 軸連在一起（縮放一起動）、名稱也一樣的圖 → [[最上面…最下面], …]（兩張以上才算；v2.182.0）。"""
    mains = []
    for ax in fig.axes:
        if spec_of(ax) is None or not ax.get_visible() or not ax.axison or getattr(ax, "name", "") == "3d" or getattr(ax, "_colorbar_info", None) is not None:
            continue
        p = spec_of(ax).get_position(fig)
        if not any(abs(p.x0 - q.x0) + abs(p.y0 - q.y0) + abs(p.x1 - q.x1) < 1e-6 for _a, q in mains):      # 右軸和主圖同一個位置：只算主圖
            mains.append((ax, p))
    out, used = [], set()
    for ax, p in sorted(mains, key=lambda m: -m[1].y1):
        if id(ax) in used or not ax.get_xlabel():
            continue
        line = [(ax, p)]
        for b, q in sorted(mains, key=lambda m: -m[1].y1):
            if b is not ax and id(b) not in used and abs(q.x0 - p.x0) + abs(q.x1 - p.x1) < 1e-6 and q.y1 <= line[-1][1].y0 + 1e-6 \
                    and ax.get_shared_x_axes().joined(ax, b) and b.get_xlabel() == ax.get_xlabel():
                line.append((b, q))
        if len(line) > 1:
            used |= {id(a) for a, _q in line}
            out.append([a for a, _q in line])
    return out


def share_x(fig, on):
    """上下排的圖共用一條 X 軸：只有最下面那張寫刻度和名稱（v2.182.0，使用者 2026-12-28）。on=False：每張自己寫（要往下捲才看得到最下面的時候）。
    名稱只是不顯示，文字還在（改名、浮標、同類範圍都照舊）。"""
    for ax in fig.axes:
        if getattr(ax, "_lta_sx", False):
            ax.tick_params(axis="x", which="major", labelbottom=True)
            ax.xaxis.label.set_visible(True)
            ax._lta_sx = False
    if not on:
        return 0
    n = 0
    for line in stacked(fig):
        for ax in line[:-1]:
            if getattr(ax.xaxis, "_major_tick_kw", {}).get("label1On", True):
                ax.tick_params(axis="x", which="major", labelbottom=False)
                ax.xaxis.label.set_visible(False)
                ax._lta_sx = True
                n += 1
    return n


def dedupe_cbar_labels(fig, vis=None, pos=None):
    """色條的名稱和緊鄰右邊那張圖的 Y 軸名稱一模一樣（色圖 + 切線圖左右並排：兩個「dV/dI (Ω)」擠在一起）→ 色條的那個先不顯示，
    色條的刻度旁邊就是右邊那張的名稱，讀得出來（v2.152.0，使用者 2026-12-25 的截圖）。每次排版都重看一次：改成上下排、右邊那張收起來、
    其中一個改了名字 → 色條的名稱回來。只動「看不看得到」，不改文字（改名、存檔都照原本的）。
    v2.165.0（使用者 2026-12-26「注意座標軸表示的正確度」）：不顯示的時候在色條上面用小字寫一次（名稱一行、單位一行），才不會看不出顏色是什麼。"""
    if vis is None:
        mains = [g["main"] for g in groups(fig) if getattr(g["main"], "name", "") != "3d"]
        pos = {id(a): spec_of(a).get_position(fig) for a in mains}
        vis = [a for a in mains if a.get_visible()]
    eps = 1e-6
    for ax in vis:
        art = _map_art(ax)
        cb = getattr(art, "colorbar", None) if art is not None else None
        if cb is None or cb.ax is None:
            continue
        lab = cb.ax.yaxis.label
        text = lab.get_text()
        hide = False
        if text and getattr(cb, "orientation", "vertical") == "vertical":
            p = pos[id(ax)]
            right = [a for a in vis if a is not ax and pos[id(a)].x0 >= p.x1 - eps
                     and min(pos[id(a)].y1, p.y1) - max(pos[id(a)].y0, p.y0) > eps]
            if right:
                nb = min(right, key=lambda a: pos[id(a)].x0)
                hide = nb.get_ylabel() == text and nb.yaxis.label.get_visible() and nb.yaxis.get_label_position() == "left"
        if hide and lab.get_visible():
            lab.set_visible(False)
            lab._lta_dedup = True
        elif not hide and getattr(lab, "_lta_dedup", False):
            lab.set_visible(True)
            lab._lta_dedup = False
        top_name(cb.ax, text if getattr(lab, "_lta_dedup", False) else "", lab)


def _tick_size(cax):
    try:
        t = cax.yaxis.get_major_ticks(1)[0]
        return float((t.label2 if t.label2.get_visible() else t.label1).get_fontsize())
    except (AttributeError, IndexError, TypeError, ValueError):
        return 9.0


def top_name(cax, text, lab):
    """色條上面的小字（text 空的 = 拿掉）：「dV/dI (Ω)」→ 兩行，和色條左邊對齊。"""
    old = next((t for t in cax.texts if t.get_gid() == "lta_cb_name"), None)
    if not text:
        if old is not None:
            old.remove()
        return
    head, sep, unit = text.rpartition(" (")
    text = f"{head}\n({unit}" if sep and text.endswith(")") else text
    size = min(lab.get_fontsize(), _tick_size(cax))                # 和色條的刻度一樣大（v2.166.0；以前固定 9，在大螢幕上小得看不清楚）
    if old is None:
        cax.text(0.0, 1.012, text, transform=cax.transAxes, ha="left", va="bottom", fontsize=size, color=lab.get_color(), linespacing=1.05, gid="lta_cb_name")
    elif old.get_text() != text or old.get_fontsize() != size:
        old.set_text(text)
        old.set_fontsize(size)


class Keep:
    """存圖時暫時只留 keep 這幾張子圖（標題可以藏起來、或換成自己的大標題），with 結束後原樣還原。"""

    def __init__(self, fig, keep=None, titles=True, suptitle=None):
        self.fig, self.keep, self.titles, self.suptitle = fig, keep, titles, suptitle
        self._saved = []

    def __enter__(self):
        fig = self.fig
        self._folded = [a for a in fig.axes if getattr(a, "_lta_folded", False)]
        self._had = bool(getattr(fig, "_lta_undo", None))
        undo_extras(fig)                                # 搬過來的圖例、色條、藏起來的記號先還原，下面照要存的那幾張重做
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
                hide(fig, [k for k in range(len(gs_all)) if k not in keep], marks=False)
            else:
                hide(fig, [k for k in range(len(gs_all)) if k not in keep], marks=False)
        if not getattr(fig, "_lta_undo", None):
            extras(fig)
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
        undo_extras(fig)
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
        for a in fig.axes:
            a._lta_folded = a in self._folded
        if self._had:
            extras(fig)                                 # 畫面上原本摺疊著的：照畫面的樣子收回去
        return False
