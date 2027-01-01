"""峰的半高寬（FWHM）對溫度：每個溫度的 dV/dI（或 dI/dV）挑同一個峰，量半高的寬度，畫成 FWHM 對 T（v2.143.0，使用者 2026-12-24）。
計算在 core/peakwidth.py。"""
from __future__ import annotations

import re

import numpy as np

from ..core import hues as HU
from ..core import numparse
from ..core import peakwidth as PW
from ..core.measurement import si_scale
from ..core.registry import P, Drag, Result, analysis, item_value
from ._common import (METHODS, PREFIXES, SWEEP_MODES, SWEEP_TIP, axis_scale, base_of, curves_of, derivative_label, deriv_unit, fit_range, plain_derivative, pre_order)
from .derivative import DIRECTIONS, D_ORDERS, derivative_legs

NAME = "峰的半高寬 FWHM 對 T"
VIEWS = ["曲線標出半高寬 + 關係圖", "只看關係圖", "只看曲線（標出半高寬）", "兩種關係圖（半高寬對 T、T 對半高寬）"]
AXES = ["橫軸溫度、縱軸半高寬", "橫軸半高寬、縱軸溫度"]
SIDES = ["正的那一邊", "負的那一邊", "兩邊都量"]
JOIN = ["畫在一起（兩條線）", "分開兩張圖"]
SIDE_COLORS = HU.SIGN                                 # 兩邊一起比較時：正、負的顏色（全部的頁面同一套）
PEAK_COLORS = ["#c2410c", "#1d4ed8", "#15803d", "#7e22ce", "#b45309", "#0e7490"]     # 框了好幾個峰：一個峰一個顏色（對面那一邊同色、方塊、虛線）
MAX_PEAKS = 6
RULES = ["最靠近 0 的明顯峰（跟著溫度追）", "範圍裡最高的峰"]
BASES = ["自動（峰左右兩側）", "從 0 算"]
SEC = "微分"
AT = P("pk_at", "峰的位置", "", per_item=True,
       tip="空白 = 自動。在圖上左右拖峰頂的 ▼（或點一下再按 ← →）會自動填；可以自己打 12.3 μA；none = 這一筆不要")
HALF = P("pk_half", "半高的左右兩點", "", per_item=True,
         tip="空白 = 自動。在圖上左右拖半高線兩端的 ◆ 會自動填，例如 11.8 μA ~ 12.6 μA")

def _framed(p):
    return bool(str(p.get("peaks") or "").strip())


_AUTO = "沒有框峰的時候才用（現在照框的範圍找）"
PARAMS = [
    P("view", "顯示", VIEWS[0], VIEWS),
    P("axes", "關係圖的軸", AXES[0], AXES, active=lambda p: p.get("view") in VIEWS[:2], needs="「顯示」選有關係圖的",
      tip="同一份結果的兩種畫法；要兩種一起看 →「顯示」選最後一項"),
    P("peaks", "要比的峰（框起來的範圍）", "",
      tip="空白 = 自動挑（照下面「量哪一邊」「挑哪一個峰」）。要自己指定：按圖上方「＋ 框要比的峰」（或按住 Shift），在左邊的曲線上左右拖過那個峰，"
          "把每個溫度的那個峰都框進去；可以框好幾個（最多 6 個），各自一條線一起比。Shift + 右鍵點色帶 = 拿掉那一個。"
          "也可以自己打：A: 10 μA ~ 40 μA; B: 190 ~ 210（沒寫單位 = X 軸顯示的單位；冒號前面是名字）。"
          "框裡用附近的雜訊判斷有沒有峰：旁邊有高很多的峰、外面雜訊很大也找得到小的"),
    P("mirror", "框的峰：對面對稱的位置也量", True, active=_framed, needs="先框一個要比的峰",
      tip="框了 +5 ~ +25 μA，−25 ~ −5 μA 也一起量（同一個顏色、方塊、虛線）；對面自己另外框了就用你框的。正負兩邊位置差很多時取消勾選、兩邊各框一個"),
    P("side", "量哪一邊的峰", SIDES[2], SIDES, active=lambda p: not _framed(p), needs=_AUTO,
      tip="橫軸（電流或電壓）是正的那邊（I > 0）、負的那邊（I < 0），或兩邊都量、各自一條線"),
    P("join", "兩邊的關係圖", JOIN[0], JOIN, active=lambda p: p.get("side") == SIDES[2] and p.get("view") != VIEWS[2] and not _framed(p),
      needs="「量哪一邊」選兩邊都量（框了峰就都畫在一起）",
      tip="畫在一起：I > 0 是紅色圓點、I < 0 是藍色方塊，直接比；分開：各自一張，看得清楚各自的變化"),
    P("rule", "挑哪一個峰", RULES[0], RULES, active=lambda p: not _framed(p), needs=_AUTO,
      tip="一筆裡常有好幾個峰。「最靠近 0」：最低溫挑最靠近 0 的，其他溫度挑離上一個溫度最近的；"
          "「最高的」：每一筆都挑範圍裡最高的。要量別的峰（例如靠近 0、很矮的那幾個）→ 用上面的「要比的峰」框起來"),
    P("lo", "只在這個範圍找：下限（X 軸顯示單位，空白=全部）", "", active=lambda p: not _framed(p), needs=_AUTO),
    P("hi", "只在這個範圍找：上限（X 軸顯示單位，空白=全部）", "", active=lambda p: not _framed(p), needs=_AUTO,
      tip="自動挑的時候只看這一段。要指定某一個峰，用上面的「要比的峰」比較直接（可以好幾個、正負兩邊一起）"),
    P("extra", "再加：峰的位置、高度 對 T", False, active=lambda p: p.get("view") != VIEWS[2], needs="「顯示」選有關係圖的",
      tip="多兩張小圖：峰跑到哪裡、有多高，看它們和寬度是不是一起變"),
    P("zoom", "曲線只看峰的附近", True, active=lambda p: p.get("view") in (VIEWS[0], VIEWS[2]), needs="「顯示」選有曲線的",
      tip="取消勾選 = 整段都畫（要用 Shift + 拖曳去框遠處的峰時）"),
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("need", "峰要多明顯（× 雜訊）", 8.0, tip="小於這個倍數的起伏不算峰；找不到小峰就調小，抓到雜訊就調大"),
    P("base", "底怎麼算", BASES[0], BASES, tip="自動：峰左右兩側各取一段；兩邊不一樣高（超導 → 正常態）時左右各用自己的底"),
    P("method", "微分方法", METHODS[0], METHODS, section=SEC, tip="平滑會讓峰變寬；峰只有幾點寬時用相鄰點差分"),
    P("window", "平滑點數（SG）", 11, section=SEC, active=lambda p: "Savitzky" in str(p.get("method")), needs="微分方法選 Savitzky-Golay"),
    P("order", "多項式階數（SG）", 3, section=SEC, active=lambda p: "Savitzky" in str(p.get("method")), needs="微分方法選 Savitzky-Golay"),
    P("sweep", "去程 / 回程", SWEEP_MODES[1], SWEEP_MODES[1:3], section=SEC, tip="來回掃描的資料用哪一段。" + SWEEP_TIP),
    AT, HALF,
]


# ---------------------------------------------------------------- 逐筆手動：文字 ↔ 數字（一筆可以同時有正、負兩邊，用 ; 分開）
def _num(t, sx):
    """「12.3 μA」→ SI；純數字 = X 軸顯示的單位。"""
    t = str(t).strip()
    try:
        return float(t.replace("−", "-")) * sx
    except ValueError:
        return numparse.parse(t)


def _parts(text):
    return [q.strip() for q in str(text or "").replace("；", ";").split(";") if q.strip()]


def _owns(side):
    """side：+1 / −1（整個正的、負的那一邊），或框的一組峰（Group）。回傳「這個位置是不是這一組的」。"""
    if hasattr(side, "owns"):
        return side.owns
    return lambda v: v * side > 0


def _is_none(q, side, sx):
    """「none」「none+」「none-」「none@12 μA」這一段是不是在說「這一組不要」。"""
    rest = q[4:].strip()
    if rest == "":
        return True
    if rest in ("+", "-"):
        return not getattr(side, "target", False) and rest == ("+" if getattr(side, "side", side) > 0 else "-")
    if rest.startswith("@"):
        try:
            return bool(_owns(side)(_num(rest[1:], sx)))
        except ValueError:
            return False
    return False


def get_at(text, side, sx):
    """這一組手動指定的位置：數字（SI）、None（不要）、"" = 自動。"""
    own = _owns(side)
    for q in _parts(text):
        if q.lower().startswith("none"):
            if _is_none(q, side, sx):
                return None
            continue
        try:
            v = _num(q, sx)
        except ValueError:
            continue
        if own(v):
            return v
    return ""


def set_at(old, side, new, sx):
    """換掉這一組的（new = 文字；"" = 回到自動），別組的留著。"""
    own, keep = _owns(side), []
    for q in _parts(old):
        if q.lower().startswith("none"):
            mine = _is_none(q, side, sx)
        else:
            try:
                mine = own(_num(q, sx)) if "~" not in q else own(sum(get_pair(q, sx)) / 2)
            except (ValueError, TypeError):
                mine = True
        if not mine:
            keep.append(q)
    return "; ".join(keep + ([new] if new else []))


def get_pair(q, sx):
    a, b = (_num(t, sx) for t in str(q).split("~"))
    return (min(a, b), max(a, b))


def get_half(text, side, sx):
    own = _owns(side)
    for q in _parts(text):
        try:
            a, b = get_pair(q, sx)
        except ValueError:
            continue
        if own((a + b) / 2):
            return a, b
    return None


# ---------------------------------------------------------------- 要比的峰：框起來的範圍（v2.149.0，使用者 2026-12-25）
class Group:
    """要比的一組峰：整個正的 / 負的那一邊（自動挑），或使用者框的一個範圍（target）。"""

    def __init__(self, side, name="", lo=-np.inf, hi=np.inf, target=False, pair=0, mirrored=False, crossing=False):
        self.side, self.name, self.lo, self.hi = side, name, lo, hi
        self.target, self.pair, self.mirrored, self.crossing = target, pair, mirrored, crossing

    def owns(self, v):
        return bool(self.lo <= v <= self.hi) if self.target else v * self.side > 0

    def sign(self, sym):
        return f"{sym} {'>' if self.side > 0 else '<'} 0"

    def label(self, sym):
        """圖例、卡片上的名字：自動 =「I > 0」；框的 =「A · I > 0」（跨過 0 的只寫名字）。"""
        if not self.target:
            return self.sign(sym)
        return self.name if self.crossing else f"{self.name} · {self.sign(sym)}"

    def short(self):
        """文字表格那一欄：＋ / −，或 A＋ / A−。"""
        sg = "" if self.crossing else ("＋" if self.side > 0 else "−")
        return (self.name if self.target else "") + sg

    def none_text(self, sx, u):
        """「這一筆不要」寫進逐筆設定的字。"""
        if not self.target:
            return "none" + ("+" if self.side > 0 else "-")
        return f"none@{0.5 * (self.lo + self.hi) / sx:.5g}" + (f" {u}" if u else "")


def style_of(G, groups):
    """(顏色, 點的形狀, 線型)。只有正負兩邊 → 正的圓點、負的方塊（顏色在 core/hues.py）；框了好幾個峰 → 一個峰一個顏色，負的那一邊方塊、虛線。"""
    many = len({g.pair for g in groups if g.target}) > 1
    mk = "o" if G.side > 0 else "s"
    if many:
        return PEAK_COLORS[G.pair % len(PEAK_COLORS)], mk, "-" if G.side > 0 else "--"
    return SIDE_COLORS[1 if G.side > 0 else -1], mk, "-"


def parse_peaks(text, sx):
    """「A: 10 μA ~ 40 μA; 190 ~ 210」→ [(名字, lo, hi)]（SI）。看不懂的那一段跳過；沒寫名字的照順序給 A、B、C…。"""
    out = []
    for q in _parts(text):
        name = ""
        m = re.match(r"^\s*([^:：~]{1,12})[:：](.*)$", q)
        if m:
            name, q = m.group(1).strip(), m.group(2)
        try:
            a, b = get_pair(q, sx)
        except (ValueError, TypeError):
            continue
        if b > a and np.isfinite(a) and np.isfinite(b):
            out.append([name, float(a), float(b)])
    used = {o[0] for o in out if o[0]}
    free = iter(c for c in "ABCDEFGHJKLMNPQRSTUVWXYZ" if c not in used)
    for o in out:
        if not o[0]:
            o[0] = next(free, "?")
    return [tuple(o) for o in out]


def fmt_peaks(peaks, sx, u):
    def n(v):
        return f"{v / sx:.4g}" + (f" {u}" if u else "")
    return "; ".join(f"{name}: {n(a)} ~ {n(b)}" for name, a, b in peaks)


def _overlap(a, b, c, d):
    """兩段重疊的部分佔比較短那一段的幾成。"""
    w = min(b, d) - max(a, c)
    return w / max(min(b - a, d - c), 1e-300) if w > 0 else 0.0


def add_peak(text, a, b, sx, u):
    """多框一個（a、b 是 SI）。和已經框的重疊一半以上 = 改那一個的範圍（名字留著）。回傳 (新的文字, 名字)；已經 6 個了 → (原文, None)。"""
    a, b = min(a, b), max(a, b)
    peaks = list(parse_peaks(text, sx))
    for k, (name, lo, hi) in enumerate(peaks):
        if _overlap(a, b, lo, hi) > 0.5:
            peaks[k] = (name, a, b)
            return fmt_peaks(peaks, sx, u), name
    if len(peaks) >= MAX_PEAKS:
        return str(text or ""), None
    used = {q[0] for q in peaks}
    name = next((c for c in "ABCDEFGHJKLMNPQRSTUVWXYZ" if c not in used), "?")
    peaks.append((name, a, b))
    return fmt_peaks(peaks, sx, u), name


def remove_peak(text, x, sx, u, mirror=True):
    """拿掉包含 x（SI）的那一個；mirror：點在對面那一邊的色帶也算。回傳 (新的文字, 名字) 或 None（那裡沒有框）。"""
    peaks = list(parse_peaks(text, sx))
    for k, (name, lo, hi) in enumerate(peaks):
        if lo <= x <= hi or (mirror and -hi <= x <= -lo):
            del peaks[k]
            return fmt_peaks(peaks, sx, u), name
    return None


def move_edge(text, name, which, x, sx, u, mirrored=False):
    """拖框的邊（v2.150.0）：名字是 name 的那個框，which = "lo" / "hi" 那一邊移到 x（SI）。
    mirrored：拖的是對面自動加的那一個 → 換回原本那一邊（−x，左右也對調）。拖過另一邊 = 兩邊對調；拖到一樣的位置 → 不改。"""
    if mirrored:
        x, which = -x, ("hi" if which == "lo" else "lo")
    peaks = list(parse_peaks(text, sx))
    for k, (nm, lo, hi) in enumerate(peaks):
        if nm == name:
            a, b = (x, hi) if which == "lo" else (lo, x)
            if abs(a - b) <= 1e-9 * max(abs(a), abs(b)):
                return text
            peaks[k] = (nm, min(a, b), max(a, b))
            return fmt_peaks(peaks, sx, u)
    return text


def remove_named(text, name, sx, u):
    return fmt_peaks([q for q in parse_peaks(text, sx) if q[0] != name], sx, u)


def groups_of(p, sx):
    """這次要比哪幾組峰。有框 → 每個框一組（勾了對稱 → 對面再一組）；沒有 → 照「量哪一邊的峰」。"""
    framed = parse_peaks(p.get("peaks", ""), sx)[:MAX_PEAKS]
    if not framed:
        return [Group(sd) for sd in {SIDES[0]: (1,), SIDES[1]: (-1,)}.get(p.get("side"), (1, -1))]
    out = []
    for k, (name, a, b) in enumerate(framed):
        cross = a < 0 < b
        out.append(Group(1 if (cross or a >= 0) else -1, name, a, b, True, k, crossing=cross))
    if p.get("mirror", True):
        for g in list(out):
            if g.crossing or any(_overlap(-g.hi, -g.lo, h.lo, h.hi) > 0.5 for h in out):
                continue                                              # 跨過 0 的沒有對面；對面自己框了就用框的
            out.append(Group(-g.side, g.name, -g.hi, -g.lo, True, g.pair, mirrored=True))
    return sorted(out, key=lambda g: (g.pair, g.mirrored))


# ---------------------------------------------------------------- 計算
def _legs(curves, p):
    pd = dict(p, merge=True, direction=DIRECTIONS[0], d_order=D_ORDERS[0])
    out = []
    for fx, fd, bx, bd in derivative_legs(curves, pd):
        x, d = (fx, fd) if len(fx) else (bx, bd)
        ok = np.isfinite(x) & np.isfinite(d)
        o = np.argsort(np.asarray(x)[ok], kind="stable")
        out.append((np.asarray(x, float)[ok][o], np.asarray(d, float)[ok][o]))
    return out, pd


def compute(items, p, progress=None):
    items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    curves = curves_of(items)
    ders, pd = _legs(curves, p)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    lo, hi = fit_range(p, sx)
    base = "zero" if p["base"] == BASES[1] else "auto"
    rows, res_of = [], {}
    groups = groups_of(p, sx)
    for n, G in enumerate(groups):
        manual = {}
        for i, it in enumerate(items):
            v = get_at(item_value(p, "pk_at", it, ""), G, sx)
            if v != "":
                manual[i] = v
        if G.target:                                                 # 框的：只看框裡、用附近的雜訊判斷
            ks = PW.track_in(ders, G.lo, G.hi, manual=manual, need=float(p["need"]))
        else:
            ks = PW.track(ders, G.side, rule="max" if p["rule"] == RULES[1] else "inner", manual=manual, lo=lo, hi=hi, need=float(p["need"]))
        for i, (it, c, (x, d), k) in enumerate(zip(items, curves, ders, ks)):
            if progress:
                progress(n * len(items) + i, len(groups) * len(items), "量半高寬")
            row = dict(it=it, side=G.side, g=n, i=i, manual=i in manual, m=None)
            rows.append(row)
            if k is None or len(x) < 5:
                continue
            dx = float(np.median(np.diff(x)))
            key = round(dx / max(abs(dx), 1e-300) * np.log10(max(abs(dx), 1e-300)), 3), pre_order(c.y)
            if key not in res_of:
                res_of[key] = dx if pre_order(c.y) else PW.width_of_step(lambda a, b: plain_derivative(a, b, pd), dx)      # 明顯的窄峰會自己用小的視窗（v2.204.0）；說不準的照抹得最寬的算
            m = PW.measure(x, d, k, base=base, res=res_of[key])
            pair = get_half(item_value(p, "pk_half", it, ""), G, sx)
            if pair:
                m.update(x1=pair[0], x2=pair[1], fwhm=pair[1] - pair[0], err=np.nan, limited=pair[1] - pair[0] < PW.limit_of(m["res"], m["dx"]))
                row["manual"] = True
                if not np.isfinite(m["l1"]):
                    m["l1"] = m["l2"] = 0.5 * (m["top"] + 0.5 * (m["b1"] + m["b2"]))
            row["m"] = m
    return dict(items=items, curves=curves, ders=ders, rows=rows, sx=sx, xl=xl, lo=lo, hi=hi, groups=groups)


# ---------------------------------------------------------------- 畫圖
def _unit_text(xl):
    return xl[xl.rfind("(") + 1:-1] if xl.endswith(")") else ""


def _draw_curves(ax, data, p, sy, yl):
    sx, u = data["sx"], _unit_text(data["xl"])
    good = [r for r in data["rows"] if r["m"]]
    groups = data["groups"]
    framed = [G for G in groups if G.target]
    for it, (x, d) in zip(data["items"], data["ders"]):
        ax.plot(x / sx, d / sy, "-", lw=1.1, color=it.color, label=it.label)
    for G in framed:                                              # 框的範圍：淡淡的色帶＋名字（對面那一邊淡一點、名字加 ′）
        col = style_of(G, groups)[0] if len({g.pair for g in framed}) > 1 else "#2563eb"
        ax.axvspan(G.lo / sx, G.hi / sx, color=col, alpha=0.06 if G.mirrored else 0.11, lw=0, zorder=0, gid="nohover")
        ax.annotate(G.name + ("′" if G.mirrored else ""), (0.5 * (G.lo + G.hi) / sx, 1.0), xycoords=ax.get_xaxis_transform(),
                    xytext=(0, -3), textcoords="offset points", ha="center", va="top", fontsize=8, fontweight="bold", color=col, gid="nohover")
        if data["items"]:                                         # v2.150.0：框的兩邊可以直接拖（以前要重框，或改那一格的數字）
            nm = G.name + ("′" if G.mirrored else "")
            for which, xe in (("lo", G.lo), ("hi", G.hi)):
                ed = ax.axvline(xe / sx, color=col, lw=1.0, alpha=0.45 if G.mirrored else 0.7, zorder=1, gid="nohover")

                def edge(v, old, G=G, which=which):
                    return {"peaks": lambda cur: move_edge(cur, G.name, which, v * sx, sx, u, G.mirrored)}
                ed.lta_drag = Drag("pk_at", data["items"][0].run_id, value=edge, group=("frame", G.name, G.mirrored, which),
                                   menu=[(f"✕ 拿掉框 {G.name}", lambda old, G=G: {"peaks": lambda cur: remove_named(cur, G.name, sx, u)})],
                                   tip=f"框 {nm} 的邊：左右拖改範圍，放開後重新找峰；點一下再按 ← → 細調；右鍵拿掉這個框"
                                       + ("（這是自動加的對面那一邊，會跟著改原本的框）" if G.mirrored else ""))
    for r in good:
        m, it, sd = r["m"], r["it"], groups[r["g"]]
        step = m["dx"] / sx
        name = f"run {it.run_id}（{it.label}）"
        if np.isfinite(m["fwhm"]):
            y = 0.5 * (m["l1"] + m["l2"]) / sy                     # 橫線畫在兩點的中間高度；兩側的底不一樣高時，◆ 在曲線上、用細點線連到橫線
            ax.plot([m["x1"] / sx, m["x2"] / sx], [y, y], "-", color="black", lw=1.5, zorder=10, gid="nohover")
            for xk, lk in (("x1", "l1"), ("x2", "l2")):
                ax.plot([m[xk] / sx] * 2, [m[lk] / sy, y], ":", color="black", lw=0.8, zorder=10, gid="nohover")
        for end, xk, lk in (("左", "x1", "l1"), ("右", "x2", "l2")):
            if not np.isfinite(m[xk]):
                continue
            mk, = ax.plot([m[xk] / sx], [m[lk] / sy], "D", ms=4, color=it.color, mec="black", mew=0.8, zorder=11, gid="nohover")

            def to(v, old, e=xk, m=m, sd=sd):
                a, b = (v, m["x2"] / sx) if e == "x1" else (m["x1"] / sx, v)
                return set_at(old, sd, f"{min(a, b):.5g} {u} ~ {max(a, b):.5g} {u}", sx)
            mk.lta_drag = Drag("pk_half", it.run_id, value=to, group=("fw", it.run_id, r["g"], xk), step=step / 5,
                               menu=[("恢復自動", lambda old, sd=sd: set_at(old, sd, "", sx))],
                               tip=f"{name}：半高的{end}邊，左右拖曳修改；點一下再按 ← → 細調；右鍵恢復自動")
        mk, = ax.plot([m["x0"] / sx], [m["top"] / sy], "v", ms=6, color=it.color, mec="black", mew=0.8, zorder=12, gid="nohover")

        def at(v, old, sd=sd):
            if sd.target:                                         # 框的峰：拖出框外就停在框的邊上（不然這個設定會變成別組的）
                v = min(max(v, sd.lo / sx), sd.hi / sx)
            return set_at(old, sd, f"{v:.5g} {u}", sx)
        mk.lta_drag = Drag("pk_at", it.run_id, value=at,
                           group=("pk", it.run_id, r["g"]), step=4 * step,
                           menu=[("這一筆不要", lambda old, sd=sd: set_at(old, sd, sd.none_text(sx, u), sx)),
                                 ("恢復自動", lambda old, sd=sd: set_at(old, sd, "", sx))],
                           tip=f"{name}：峰頂，左右拖到別的峰（會自動吸到附近最高的點）；右鍵可以不要這一筆")
    if p["zoom"] and (good or framed):
        ends = [(m["m"]["x1"] if np.isfinite(m["m"]["x1"]) else m["m"]["x0"], m["m"]["x2"] if np.isfinite(m["m"]["x2"]) else m["m"]["x0"]) for m in good]
        ends += [(G.lo, G.hi) for G in framed]                    # 框的範圍一定看得到（裡面沒找到峰也要看得出框在哪）
        a, b = min(e[0] for e in ends), max(e[1] for e in ends)
        dx0 = good[0]["m"]["dx"] if good else 0.0
        w = max([m["m"]["fwhm"] for m in good if np.isfinite(m["m"]["fwhm"])] + [8 * dx0])
        pad = max(0.25 * (b - a), 3 * w)
        ax.set_xlim((a - pad) / sx, (b + pad) / sx)
        lows, highs = [], []
        for x, d in data["ders"]:
            q = d[(x >= a - pad) & (x <= b + pad)]
            if len(q):
                lows.append(np.percentile(q, 1))
                highs.append(float(np.max(q)))
        tops = [m["m"]["top"] for m in good] or highs
        if tops:
            y0, y1 = min(lows + [0.0]), max(tops)
            ax.set_ylim((y0 - 0.06 * (y1 - y0)) / sy, (y1 + 0.12 * (y1 - y0)) / sy)
    ax.set_xlabel(data["xl"])
    ax.set_ylabel(yl)
    if len(data["items"]) > 1:
        ax.legend(fontsize=7, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0, ncol=1 if len(data["items"]) <= 24 else 2)


def _relation(ax, data, get, label, swap=False, err=None, hollow=None, res=None, only=None):
    """一張關係圖：get(row) → 值；沒有溫度的用 run 編號。swap = 橫軸是值、縱軸是溫度；only = 只畫這一邊（+1 / −1）。
    好幾組（正負兩邊、或框了好幾個峰）時用顏色、形狀分（同一組的點連成一條線）；只有一組時點的顏色和左邊的曲線一樣。"""
    has_T = all(it.T is not None for it in data["items"])
    tl = "Temperature (K)" if has_T else "run"
    groups = data["groups"]
    both, sym = len(groups) > 1, data["xl"].split(" (")[0]
    for g, G in enumerate(groups):
        if only is not None and G.side != only:
            continue
        gc, mk, ls = style_of(G, groups)
        line = gc if both else "0.7"
        rs = [r for r in data["rows"] if r["g"] == g and r["m"] and np.isfinite(get(r))]
        T = np.array([r["it"].T if has_T else r["it"].run_id for r in rs], float)
        v = np.array([get(r) for r in rs], float)
        ax.plot(*((v, T) if swap else (T, v)), ls, color=line, lw=1.4 if both else 1.0, zorder=2, gid="nohover",
                marker=mk if both else None, ms=5, label=G.label(sym) if both else "_")
        for r, t, y in zip(rs, T, v):
            e = err(r) if err else np.nan
            hol = bool(hollow and hollow(r))
            kw = {("xerr" if swap else "yerr"): e if np.isfinite(e) and not hol else None}
            if hol:                                                # 只知道「不超過」：往 0 的方向畫箭頭
                kw = {"xerr": 0.18 * y, "xuplims": True} if swap else {"yerr": 0.18 * y, "uplims": True}
            a, b = (y, t) if swap else (t, y)
            col = gc if both else r["it"].color
            ax.errorbar(a, b, fmt=mk, ms=6, color=col, mfc="white" if hol else col, mew=1.4, capsize=2,
                        elinewidth=1.0, zorder=5, **kw)
    if res is not None and np.isfinite(res):
        (ax.axvline if swap else ax.axhline)(res, color="0.55", ls=":", lw=1.0, gid="nohover")
        tr = ax.get_xaxis_transform() if swap else ax.get_yaxis_transform()
        ax.annotate("量測間隔", (res, 0.02) if swap else (0.02, res), xycoords=tr, xytext=(9, 0) if swap else (0, 9), textcoords="offset points",
                    fontsize=7, color="0.4", ha="left", va="bottom", gid="nohover")
    ax.set_xlabel(label if swap else tl)
    ax.set_ylabel(tl if swap else label)
    ax.margins(0.08)
    if both:
        ax.legend(fontsize=8, loc="best")
    lo, hi = ax.get_xlim() if swap else ax.get_ylim()
    if lo > 0 and (res is not None or lo < 0.5 * hi):                      # 寬度從 0 開始看，才不會把小變化放大
        (ax.set_xlim if swap else ax.set_ylim)(0, hi * (1.12 if res is not None else 1))


def _rescan_text(data, lim, sx, u, both):
    """太窄、量不準的峰 → 每個溫度「從哪裡掃到哪裡、間隔多少、幾點」。回傳 (幾行字, 表格)。"""
    out, table, by = [], [], {}
    for r in lim:
        x = data["ders"][r["i"]][0]
        q = PW.rescan(r["m"], float(x[0]), float(x[-1]))
        if q is None:
            continue
        it = r["it"]
        by.setdefault(r["g"], []).append((it, q))
        table.append([it.run_id, it.T, "+" if r["side"] > 0 else "-", q["a"], q["b"], q["step"], q["n"]])
    if not table:
        return out, table

    def one(q):
        return f"{q['a'] / sx:.6g} → {q['b'] / sx:.6g} {u}，間隔 {q['step'] / sx:.3g} {u}，{q['n']} 點"
    out.append("建議重掃（只掃峰的附近；方向和這次一樣，來回掃描的兩個方向峰的位置會不同）：")
    for sd in sorted(by):
        if both:
            out.append(f"　{data['groups'][sd].label(data['xl'].split(' (')[0])}：")
        for it, q in by[sd]:
            out.append("　" + (f"{it.T:g} K（run {it.run_id}）" if it.T is not None else f"run {it.run_id}") + "：" + one(q))
        if len(by[sd]) > 1:
            out.append("　全部溫度用同一段：" + one(PW.rescan_all(by[sd])))
    small = min(q[5] for q in table)
    out.append(f"　這樣最窄可以量到 {2.5 * small / sx:.2g} {u}；重掃後還是「≤」→ 間隔再小 5 倍。")
    if any(pre_order(data["curves"][r["i"]].y) for r in lim):
        out.append("　lock-in 量的 dV/dI：交流激發也會把峰變寬，激發的大小（峰到峰）也要比這個寬度小。")
    return out, table


def arm_frame(app):
    """「＋ 框要比的峰」：接下來在曲線上直接拖一次（不用按 Shift）就是框。"""
    import time
    app._span_arm = time.time()
    app.status("在左邊的曲線上按住左鍵，左右拖過要比的那個峰（把每個溫度的那個峰都框進去）。框好以後可以再框下一個", "info")


def _hook(items, p, progress):
    return compute(items, p, progress)


@analysis("1D", NAME, group="超導 × 溫度", icon="∩", order=105, trim=True, params=PARAMS, compute=_hook,
          help="選好幾個溫度：每一筆的 dV/dI 挑同一個峰，量半高的寬度，畫成半高寬對溫度。圖上的 ▼（峰頂）和 ◆（半高的兩點）可以拖曳或用方向鍵細調。",
          titles={"4": NAME + "（dV/dI 的峰）", "2": NAME + "（dI/dV 的峰）"})
def peak_width(fig, items, p):
    data = p.get("_data") or compute(items, p)
    c0, sx, u = data["curves"][0], data["sx"], _unit_text(data["xl"])
    rows = data["rows"]
    good = [r for r in rows if r["m"] and np.isfinite(r["m"]["fwhm"])]
    unit = deriv_unit(base_of(c0.y)[1], c0.x.unit, 1)
    tops = np.array([r["m"]["top"] for r in rows if r["m"]] or [np.nanmax(np.abs(d)) for _x, d in data["ders"] if len(d)] or [1.0], float)
    sy, uy = si_scale(tops, unit)
    yl = derivative_label(c0, False, unit_text=uy)
    view = p["view"]
    ax_c, rel = None, []
    groups = data["groups"]
    framed = any(G.target for G in groups)
    sym = data["xl"].split(" (")[0]
    split = p["side"] == SIDES[2] and p["join"] == JOIN[1] and not framed   # 正、負各一張（框了峰就都畫在一起）
    rows_w = 2 if split else 1
    n_more = 2 if p["extra"] and view != VIEWS[2] else 0
    if view == VIEWS[0]:
        gs = fig.add_gridspec(rows_w + n_more, 2, width_ratios=[1.35, 1])
        ax_c = fig.add_subplot(gs[:, 0])
        rel = [fig.add_subplot(gs[k, 1]) for k in range(rows_w + n_more)]
    elif view == VIEWS[1]:
        gs = fig.add_gridspec(rows_w + n_more, 1)
        rel = [fig.add_subplot(gs[k, 0]) for k in range(rows_w + n_more)]
    elif view == VIEWS[2]:
        ax_c = fig.add_subplot(111)
    else:
        gs = fig.add_gridspec(rows_w + n_more, 2)
        rel = [fig.add_subplot(gs[k, c]) for k in range(rows_w) for c in (0, 1)] + [fig.add_subplot(gs[rows_w + k, :]) for k in range(n_more)]
    if ax_c is not None:
        _draw_curves(ax_c, data, p, sy, yl)
    lim = [r for r in good if r["m"]["limited"]]
    if rel:
        res = max(r["m"]["res"] for r in good) / sx if lim else None
        wl = f"FWHM ({u})" if u else "FWHM"

        def width(ax, swap, only=None):
            _relation(ax, data, lambda r: r["m"]["fwhm"] / sx, wl, swap, err=lambda r: r["m"]["err"] / sx, hollow=lambda r: r["m"]["limited"], res=res, only=only)
        if view == VIEWS[3]:
            for k, sd in enumerate((1, -1) if split else (None,)):
                width(rel[2 * k], False, sd)
                width(rel[2 * k + 1], True, sd)
            more = rel[2 * rows_w:]
        else:
            for k, sd in enumerate((1, -1) if split else (None,)):
                width(rel[k], p["axes"] == AXES[1], sd)
            more = rel[rows_w:]
        if more:
            _relation(more[0], data, lambda r: abs(r["m"]["x0"]) / sx, f"|{data['xl'].split(' (')[0]}| of peak" + (f" ({u})" if u else ""))
            _relation(more[1], data, lambda r: r["m"]["height"] / sy, "Peak height" + (f" ({uy})" if uy else ""))
    # ---- 文字、匯出
    both = len(groups) > 1
    out = []
    if framed:
        out.append("要比的峰（框的範圍）：" + "；".join(
            f"{G.name + ('′' if G.mirrored else '')} = {G.lo / sx:.4g} ~ {G.hi / sx:.4g}" + (f" {u}" if u else "") for G in groups)
            + ("　（′ = 自動加的對面那一邊）" if any(G.mirrored for G in groups) else ""))
    out.append("run      T(K)" + (("   峰 " if framed else "   邊") if both or framed else "") + f"   峰的位置 ({u})   半高寬 ({u})        高度 ({uy})")
    table = []
    for r in rows:
        it, m, G = r["it"], r["m"], groups[r["g"]]
        head = f"{it.run_id:<7d}" + (f"{it.T:6.3g}" if it.T is not None else "     —") + (f"   {G.short():<3s}" if both or framed else "")
        if not m:
            out.append(head + ("   （你選了不要）" if r["manual"] else "   （框裡沒有明顯的峰）" if G.target else "   （找不到明顯的峰）"))
            table.append([it.run_id, it.T, "+" if r["side"] > 0 else "-"] + [""] * 8 + ["removed" if r["manual"] else "none", G.name])
            continue
        if not np.isfinite(m["fwhm"]):
            out.append(head + f"   {m['x0'] / sx:+10.4g}   （沒有降到半高：峰被掃描範圍切掉，或和旁邊的峰連在一起）")
            note = "no_half"
        else:
            e = f" ± {m['err'] / sx:.2g}" if np.isfinite(m["err"]) else ""
            w = ("≤ " if m["limited"] else "  ") + f"{m['fwhm'] / sx:.4g}" + ("" if m["limited"] else e)
            out.append(head + f"   {m['x0'] / sx:+10.4g}   {w:<22s}{m['height'] / sy:10.4g}" + ("　＊" if r["manual"] else ""))
            note = ("manual " if r["manual"] else "") + ("limited" if m["limited"] else "ok")
        table.append([it.run_id, it.T, "+" if r["side"] > 0 else "-", m["x0"], m["fwhm"], m["err"], m["x1"], m["x2"], m["height"], m["area"],
                      m["res"], note, G.name])
    if any(r["manual"] for r in rows):
        out.append("＊ = 手動調過（右鍵可以恢復自動）")
    if lim:
        rs = max(r["m"]["res"] for r in lim) / sx
        smooth = "Savitzky" in str(p["method"])
        out += ["", f"⚠ {len(lim)} / {len(good)} 個峰只有一、兩格寬（空心點，箭頭 = 真正的值在下面）：量到的寬度是{'平滑' if smooth else '電流間隔'}決定的（約 {rs:.3g} {u}），"
                    "真正的峰只會更窄，不能拿來看隨溫度的變化。"] + (["　先試：微分方法改「相鄰點差分」（不用重掃，平滑會把峰變寬）。"] if smooth else [])
        plan, plan_rows = _rescan_text(data, lim, sx, u, both)
        out += [""] + plan
    if not good:
        out += ["", "框的範圍裡沒有量到半高寬：把框拉大一點（每個溫度的那個峰都要在裡面），或把「峰要多明顯」調小。" if framed else
                "沒有量到半高寬：換「量哪一邊的峰」、清掉範圍，或把「峰要多明顯」調小；要量的峰很矮（旁邊有高很多的）→ 按「＋ 框要比的峰」把它框起來。"]
    if framed and good:
        gone = [G for g, G in enumerate(groups) if not any(r["g"] == g and r["m"] for r in rows)]
        if gone:
            out += ["", "這幾個框裡每個溫度都沒有明顯的峰：" + "、".join(G.name + ("′" if G.mirrored else "") for G in gone)
                    + ("（′ 是自動加的對面那一邊：不需要就取消勾選「對面對稱的位置也量」）" if any(G.mirrored for G in gone) else "")]
    cards = []
    ok = [r for r in good if not r["m"]["limited"]]

    def w_text(m):
        return ("≤ " if m["limited"] else "") + f"{m['fwhm'] / sx:.4g}" + (f" ± {m['err'] / sx:.2g}" if np.isfinite(m["err"]) and not m["limited"] else "")
    for g, G in enumerate(groups):                                                  # 每一組的最低、最高溫（超過兩組：一組一張，寫「最低溫 → 最高溫」）
        use = [r for r in ok if r["g"] == g] or [r for r in good if r["g"] == g]
        if not use:
            continue
        pre = (G.label(sym) + "　") if both or framed else ""
        if len(groups) > 2:
            a_, b_ = use[0], use[-1]
            span = f"{a_['it'].T:g} → {b_['it'].T:g} K" if a_["it"].T is not None and b_["it"].T is not None and len(use) > 1 else ""
            cards.append((pre + "FWHM" + (f"　{span}" if span else ""),
                          (w_text(a_["m"]) + (" → " + w_text(b_["m"]) if len(use) > 1 else "")) + (f" {u}" if u else "")))
            continue
        for r in (use[:1] + use[-1:] if len(use) > 1 else use):
            cards.append((pre + (f"FWHM @ {r['it'].T:g} K" if r["it"].T is not None else f"FWHM run {r['it'].run_id}"),
                          w_text(r["m"]) + (f" {u}" if u else "")))
    actions = []
    if ax_c is not None:                                                            # v2.149.0：用滑鼠框要比的峰
        actions.append(("＋ 框要比的峰", arm_frame))
        if framed:
            actions.append(("✕ 清掉框的峰", lambda app: app.set_params({"peaks": ""}, "框的峰都清掉了：回到自動挑")))
    if lim:
        cards.append(("被量測間隔限制", f"{len(lim)} / {len(good)} 個"))
        if plan_rows:
            cards.append(("重掃的間隔", f"{min(q[5] for q in plan_rows) / sx:.3g}" + (f" {u}" if u else "")))
            actions.append(("⧉ 複製重掃清單", lambda app, t="\n".join(plan): app.copy_text(t, "已複製重掃清單：每個溫度掃哪一段、間隔多少")))
    ux = c0.x.unit or ""
    export = {"peak_fwhm": (["run_id", "T_K", "side", f"peak_{ux}", f"FWHM_{ux}", f"dFWHM_{ux}", f"half_left_{ux}", f"half_right_{ux}",
                             "height_SI", "area_SI", f"resolution_{ux}", "note", "framed_peak"], table)}
    if lim and plan_rows:
        export["peak_rescan"] = (["run_id", "T_K", "side", f"from_{ux}", f"to_{ux}", f"step_{ux}", "points"], plan_rows)
    hint = ("Shift + 拖曳（或按「＋ 框要比的峰」）：把要比的那個峰框起來，可以框好幾個 · Shift + 右鍵點色帶：拿掉 · "
            "拖 ▼ 換峰、拖 ◆ 改半高的兩點 · 點一下再按 ← → 細調 · 右鍵：不要這一筆 / 恢復自動")
    txt = str(p.get("peaks") or "")

    def add(a, b):                                                # 圖上框了一段（X 軸顯示單位）→ (要改的參數, 狀態列的話)
        new, name = add_peak(txt, a * sx, b * sx, sx, u)
        if name is None:
            return {}, f"最多框 {MAX_PEAKS} 個：先拿掉一個（Shift + 右鍵點它的色帶）"
        return {"peaks": new}, f"要比的峰 {name}：{a:.4g} ~ {b:.4g}" + (f" {u}" if u else "") + "（每個溫度在這個範圍裡找；Shift + 右鍵點色帶可以拿掉）"

    def remove(x):
        got = remove_peak(txt, x * sx, sx, u, mirror=bool(p.get("mirror", True)))
        if got is None:
            return None
        return {"peaks": got[0]}, f"拿掉要比的峰 {got[1]}" + ("" if got[0] else "：回到自動挑")
    return Result(text="\n".join(out), cards=cards, export=export, actions=actions, hint=hint if ax_c is not None else "",
                  span=dict(ax=ax_c, label="要比的峰", add=add, remove=remove,
                            none="這裡沒有框：Shift + 右鍵要點在色帶裡面（全部清掉按上面的「✕ 清掉框的峰」）") if ax_c is not None else None)
