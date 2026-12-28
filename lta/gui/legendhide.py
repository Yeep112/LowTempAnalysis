"""圖例點一下隱藏 / 顯示（v2.79.0 整理成獨立的模組，不用 Tk 也能測）。

- 名字比對：舊 matplotlib 會把「−」畫成「-」（mathsafe.fix_glyphs），存的隱藏清單兩種寫法都要對得到。
- 跟著藏：沒有名字的「同色、同一段 X」的線或點（實心 / 空心的點、誤差帶）跟著它前面那條有名字的線一起藏
  （使用者 2026-12-18：「Ic+」「|Ic−|」點了只有圖例變淡，曲線上的點還在）。
- 存圖、複製圖：藏起來的那幾項從圖例拿掉（不是變淡），存完換回原本的圖例。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

from contextlib import contextmanager

OFF_TEXT_ALPHA = 0.35
OFF_HANDLE_ALPHA = 0.25


def label_key(s):
    """比對用的名字：「−」和「-」、下標數字視為一樣；前後空白不算。"""
    from ..core import mathsafe as MS
    s = str(s or "").strip()
    try:
        return MS.safe_glyphs(s).replace("$_{", "").replace("$^{", "").replace("}$", "").strip()
    except Exception:
        return s.replace("−", "-")


def in_hidden(label, hidden):
    k = label_key(label)
    return any(label_key(h) == k for h in hidden or [])


def toggle(hidden, label):
    """切換 label；同一個名字的舊寫法（「-」）也一起拿掉。回傳現在是不是藏著。"""
    k = label_key(label)
    same = [h for h in hidden if label_key(h) == k]
    if same:
        for h in same:
            hidden.remove(h)
        return False
    hidden.append(label)
    return True


def legend_handles(leg):
    return list(getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []))


# ---------------------------------------------------------------- 沒有名字的「跟班」：同色、同一段 X
def _rgb_set(art):
    from matplotlib.colors import to_rgba
    from matplotlib.lines import Line2D
    out = set()
    cols = []
    if isinstance(art, Line2D):
        cols = [art.get_color(), art.get_markeredgecolor(), art.get_markerfacecolor()]
        if art.get_linestyle() in ("None", "none", "", " ") and art.get_marker() not in (None, "None", "none", ""):
            cols = cols[1:]                       # 只有點：線的顏色（預設的循環色）不算
    else:
        for getter in ("get_facecolor", "get_edgecolor"):
            try:
                arr = getattr(art, getter)()
                cols += [tuple(c) for c in arr][:4]
            except Exception:
                _swallowed()
    for c in cols:
        try:
            if isinstance(c, str) and c.lower() == "none":
                continue
            r = to_rgba(c)
            if r[3] <= 0:
                continue
            out.add(tuple(round(v, 3) for v in r[:3]))
        except (ValueError, TypeError):
            continue
    return out


def _xspan(art):
    import numpy as np
    from matplotlib.lines import Line2D
    try:
        if isinstance(art, Line2D):
            x = np.asarray(art.get_xdata(), float)
        elif hasattr(art, "get_offsets") and len(art.get_offsets()) and type(art).__name__ == "PathCollection":
            x = np.asarray(art.get_offsets(), float)[:, 0]
        else:
            x = np.concatenate([np.asarray(p.vertices, float)[:, 0] for p in art.get_paths()])
        x = x[np.isfinite(x)]
        return (float(x.min()), float(x.max())) if x.size else None
    except Exception:
        return None


def _in_data(art, ax):
    t = getattr(ax, "transData", None)
    try:
        if art.get_transform() is t:
            return True
        for name in ("get_offset_transform",):
            f = getattr(art, name, None)
            if f is not None and f() is t:
                return True
        return getattr(art, "_transOffset", None) is t
    except Exception:
        return False


def _ordered(ax):
    ch = getattr(ax, "_children", None)
    if ch is not None:
        return list(ch)
    return list(ax.lines) + list(ax.collections) + list(ax.patches)


def owner_label(ax, art):
    """這個東西在圖例上算哪一項：自己的名字 → 程式指定的（回程虛線）→ 推出來的（同色同一段 X 的前一條線）。"""
    lab = getattr(art, "lta_owner_label", None)
    if lab:
        return lab
    lab = art.get_label()
    if lab and not str(lab).startswith("_"):
        return lab
    cached = getattr(art, "_lta_auto_owner", None)
    if cached is not None:
        return cached or None
    found = ""
    try:
        if getattr(art, "lta_grid", None) is None and _in_data(art, ax) and type(art).__name__ in (
                "Line2D", "PathCollection", "PolyCollection", "FillBetweenPolyCollection"):
            mine = _rgb_set(art)
            span = _xspan(art)
            seq = _ordered(ax)
            k = seq.index(art) if art in seq else len(seq)
            from matplotlib.lines import Line2D
            for prev in reversed(seq[:k]):
                if not isinstance(prev, Line2D):
                    continue
                pl = prev.get_label()
                if not pl or str(pl).startswith("_") or not _in_data(prev, ax):
                    continue
                if not (mine & _rgb_set(prev)):
                    continue
                ps = _xspan(prev)
                if span and ps:
                    tol = 1e-9 * max(1.0, abs(ps[1] - ps[0]))
                    if span[0] < ps[0] - tol or span[1] > ps[1] + tol:
                        continue
                found = getattr(prev, "lta_owner_label", None) or pl
                break
    except Exception:
        found = ""
    try:
        art._lta_auto_owner = found
    except Exception:
        _swallowed()
    return found or None


def apply(ax, hidden):
    """把圖例名稱在 hidden 裡的曲線（和它的跟班）藏起來，圖例那一項變淡。回傳有沒有改到。"""
    keys = {label_key(h) for h in hidden or []}
    changed = False
    for art in list(ax.lines) + list(ax.collections) + list(ax.patches):
        labs = [t for t in (owner_label(ax, art), *(getattr(art, "lta_groups", None) or ())) if t]      # lta_groups：還屬於圖例的哪幾項（正負對折的「I > 0」，v2.173.0）
        if not labs:
            continue
        vis = not any(label_key(t) in keys for t in labs)
        if art.get_visible() != vis:
            art.set_visible(vis)
            changed = True
    leg = ax.get_legend()
    if leg is not None:
        for t, h in zip(leg.get_texts(), legend_handles(leg)):
            off = label_key(getattr(t, "lta_orig", t.get_text())) in keys
            t._lta_off = off
            t.set_alpha(OFF_TEXT_ALPHA if off else 1.0)
            try:
                h.set_alpha(OFF_HANDLE_ALPHA if off else 1.0)
            except Exception:
                _swallowed()
    return changed


# ---------------------------------------------------------------- 存圖：藏起來的不放進圖例
def _legend_kwargs(leg):
    kw = {}
    try:
        kw["loc"] = leg._loc
    except Exception:
        _swallowed()
    try:
        if getattr(leg, "_bbox_to_anchor", None) is not None:
            kw["bbox_to_anchor"] = leg.get_bbox_to_anchor()
    except Exception:
        _swallowed()
    texts = leg.get_texts()
    if texts:
        kw["fontsize"] = texts[0].get_fontsize()
    nc = getattr(leg, "_ncols", None) or getattr(leg, "_ncol", None)
    if nc:
        kw["ncol"] = int(nc)
    try:
        kw["frameon"] = bool(leg.get_frame_on())
        fa = leg.get_frame().get_alpha()
        if fa is not None:
            kw["framealpha"] = fa
    except Exception:
        _swallowed()
    try:
        tt = leg.get_title().get_text()
        if tt:
            kw["title"] = tt
            kw["title_fontsize"] = leg.get_title().get_fontsize()
    except Exception:
        _swallowed()
    for name, attr in (("markerscale", "markerscale"), ("handlelength", "handlelength"),
                       ("labelspacing", "labelspacing"), ("columnspacing", "columnspacing")):
        v = getattr(leg, attr, None)
        if isinstance(v, (int, float)):
            kw[name] = v
    return kw


@contextmanager
def clean_legends(fig):
    """暫時換成「只有看得到的那幾項」的圖例（藏起來的拿掉），離開時換回原本的。"""
    swaps = []
    marks = [m for m in (getattr(fig, "_lta_table_marks", None) or []) if m.get_visible()]      # 數值表圈起來的點不存進圖檔
    marks += [t for ax in fig.axes for t in ax.texts if t.get_gid() == "lta_screen" and t.get_visible()]      # 只在螢幕上的提示也不存（v2.165.0）
    for m in marks:
        m.set_visible(False)
    try:
        for ax in list(fig.axes):
            leg = ax.get_legend()
            if leg is None:
                continue
            texts = leg.get_texts()
            off = [bool(getattr(t, "_lta_off", False)) for t in texts]
            if not any(off):
                continue
            keep = [(h, t.get_text()) for t, h, o in zip(texts, legend_handles(leg), off) if not o]
            try:
                if keep:
                    new = ax.legend([h for h, _l in keep], [l_ for _h, l_ in keep], **_legend_kwargs(leg))
                    new.set_visible(leg.get_visible())
                    try:
                        new.set_zorder(leg.get_zorder())
                    except Exception:
                        _swallowed()
                else:
                    ax.legend_ = None
            except Exception:
                ax.legend_ = leg
                continue
            swaps.append((ax, leg))
        yield len(swaps)
    finally:
        for m in marks:
            m.set_visible(True)
        for ax, leg in swaps:
            ax.legend_ = leg
