"""JDE 頁分成五頁（v2.230.0，使用者 2027-01-02「量測看到的圖都要能夠在分析軟體裡面呈現 你思考看看怎麼排版」）。

掃場 notebook 量完會畫的圖，照「要回答的問題」分：單一溫度（量得好不好）、比溫度（幾 K 開始有差）、是不是真的（最小的 Ic、正反掃）、
上面那個 peak（接面已經有電壓，不算 JDE）、每一趟（有沒有飄）。算的東西一樣，文字結果、匯出不變，只是換一組圖。
"""
from __future__ import annotations

import numpy as np

from ..core import gapless as GL
from ..core import hues as HU
from ..core.common import fmt_T
from . import _average as AV
from . import _both_map as BM
from . import _leave as LV
from . import _twoway as TW
from . import ic_trace as T

ALL = "圖排在同一頁"
ONE, TEMPS, REAL, UPPER, PASSES = "單一溫度", "比溫度", "是不是真的", "上面那個 peak", "每一趟"
PAGES = (ALL, ONE, TEMPS, REAL, UPPER, PASSES)
SHORT = {ALL: "總覽", REAL: "是不是真的"}                # 左邊那一列的短名字
ASK = {ONE: "量到的 2D、I⁺ 和 |I⁻| 疊在一起、正負差：一個溫度一列", TEMPS: "每個溫度一個顏色：I⁺／I⁻、I⁺ + I⁻、ΔI、η", REAL: "電壓第一次離開 0 的地方、固定一個電流比電壓、往上往下掃拆成兩部分",
       UPPER: "接面已經有電壓之後的那一跳：對磁場、正負差、和第一個比", PASSES: "細線 = 每一趟、粗線 = 平均：看哪一趟的溫度飄了", ALL: "I⁺／I⁻、ΔI、I⁺ + I⁻ 上下三張，加畫的接在下面"}
MEANS = {                                                                     # 每一頁可能看到的物理（滑鼠移到左邊那一列看得到）
    ALL: "I⁺、I⁻ 不一樣大 = 兩個方向撐得住的超導電流不同；ΔI 是超導範圍多寬",
    ONE: "黑的 = 沒有電壓（超導），邊界就是 Ic。正負差過中心就換邊 = 磁場造成的二極體效應；灰色裡面的是雜訊",
    TEMPS: "ΔI 隨溫度變小是 Ic 變小；η 除掉了大小，才看得出二極體效應本身到幾 K 消失",
    REAL: "卡住的磁通記得磁場從哪邊掃過來，正負差會跟著掃場方向換；二極體效應不會。電壓第一次離開 0 才是接面真正的 Ic",
    UPPER: "這時候接面已經有電阻，這一跳多半是電極或引線自己轉成正常態。跟著第一個 Ic 一起變，可能只是發熱",
    PASSES: "同一個溫度每一趟應該重疊。整條變小 = 那一趟比較熱；只有幾個磁場不一樣 = 磁通跳進去、跑出來"}
AUX = ("jde_onestep", "jde_eta", "jde_2d", "jde_leave", "jde_T", "jde_map", "jde_jT", "jde_strict", "jde_split", "jde_norm")      # 分頁看的時候用不到：那一張在別頁本來就有
MOST = 5                 # 一個溫度一列的，最多幾列


def _num(x, unit, name):
    return f"{name} ({unit})" if unit else name


def _blank(ax, text, alone=False):
    """這一格沒有東西可以畫：說為什麼（不留一張空圖）。alone：整頁只有這一句（軟體要有一張看得到的座標軸才排得出來）。"""
    ax.grid(False)
    ax.tick_params(left=False, bottom=False, labelleft=False, labelbottom=False)      # 不能用 set_xticks([])：磁場軸是共用的，別張的刻度也會不見
    ax.set_xlabel("")
    ax.set_ylabel("")
    for s in ax.spines.values():
        s.set_visible(False)
    if not alone:
        ax.set_axis_off()                                                    # 「多張圖」不列這一格
    ax._lta_no_grid = True
    ax.text(0.5, 0.5, text, transform=ax.transAxes, ha="center", va="center", fontsize=9.5, color="0.35", linespacing=1.6)
    ax._lta_panel_name = "（沒有）"


class Page:
    """畫一頁要用的東西（diode 交進來）：pairs、got、names、tagged、cols、ok、ss、fs、unit、bu、xlab、by、side、dots、shade、hole、leave、two_way、pp、roomy。"""

    def __init__(self, fig, **kw):
        self.fig, self.axes, self.first, self.high, self.n_rows = fig, [], None, {}, 0
        self.__dict__.update(kw)

    def grid(self, rows, cols, **kw):
        return self.fig.add_gridspec(rows, cols, **kw)

    def add(self, cell, field=True):
        one = self.fig.add_subplot(cell, sharex=self.first if field and self.first is not None else None)
        if field:
            self.first = self.first or one
            one.set_xlabel(self.xlab)
        self.axes.append(one)
        return one

    def color(self, i):
        return self.cols[i] if len(self.ok) > 1 else HU.ODD

    def zero(self, ax):
        ax.axhline(0, color="0.6", lw=0.9, gid="nohover")

    def name(self, i):
        return self.names[i] if len(self.ok) > 1 else ""

    def key(self, ax, n=None, **kw):
        n = len(ax.get_legend_handles_labels()[0]) if n is None else n
        if n:
            ax.legend(fontsize=7.5, ncol=min(n, 3 if self.roomy else 2), columnspacing=1.2, **kw)

    def room(self, ax, k=0.25):
        lo, hi = ax.get_ylim()
        ax.set_ylim(lo, hi + k * (hi - lo))


def chosen(p):
    return p.get("jde_page", ALL) if p.get("jde_page", ALL) in PAGES else ALL


# ---------------------------------------------------------------- 第 1 頁
def one_temp(g):
    """一個溫度一列：量到的 2D｜I⁺ 和 |I⁻|｜I⁺ + I⁻（只有一個溫度：2D 在左邊、右邊上下兩張）。"""
    show, more = g.ok[:MOST], len(g.ok) - MOST
    single = len(show) == 1
    gs = g.grid(2, 2, width_ratios=[1.15, 1.0]) if single else g.grid(len(show), 3, width_ratios=[1.2, 1.0, 1.0])
    for r, i in enumerate(show):
        (a, b), q = g.pairs[i], g.got[i]
        cells = (gs[:, 0], gs[0, 1], gs[1, 1]) if single else (gs[r, 0], gs[r, 1], gs[r, 2])
        m, both, odd = (g.add(c) for c in cells)
        bar = BM.draw(m, *([w["it"] for w in AV.members(s)] for s in (a, b)), [(a["B"], g.side(a)), (b["B"], -g.side(b))], g.ss, g.fs, g.unit) if BM.ready(a, b) else None
        if bar is None:
            _blank(m, "量的不是電壓，\n畫不出正負拼起來的色圖")
        m.set_title(f"{g.tagged[i]}　點 = 描出來的 Ic" if single else g.tagged[i], fontsize=9, loc="left")
        for s, w, mk, lab in ((a, 1, "o", "I⁺"), (b, -1, "s", "|I⁻|")):
            y, e = g.side(s), g.err(s)
            both.fill_between(s["B"] / g.ss, (y - e) / g.fs, (y + e) / g.fs, color=T.COL[w], alpha=0.14, lw=0, gid="nohover", label="_nolegend_")
            ln, = both.plot(*GL.join(s["B"] / g.ss, y / g.fs, **T.torn(s)), "-", marker=mk if single else None, ms=2.6, lw=1.1, color=T.COL[w], label=lab)
            g.dots(s, w, both, ln, f"{g.names[i]} {'I⁺' if w > 0 else 'I⁻'}", y)
        both.set_ylabel(_num(0, g.unit, "Ic"))
        g.zero(odd)
        g.shade(odd, q, "d", 1.0 / g.fs)
        odd.plot(*GL.join(q["B"] / g.ss, q["d"] / g.fs, **g.hole[i]), "-", color=HU.ODD, lw=1.2, label="I⁺ + I⁻")
        odd.set_ylabel(_num(0, g.unit, "I⁺ + I⁻"))
        if r == 0:
            both.set_title("I⁺ 和 |I⁻| 疊在一起（淡色 = ±）" if single or g.fig.get_size_inches()[0] > 10 else "I⁺、|I⁻|（淡色 = ±）", fontsize=9, loc="left")
            odd.set_title("I⁺ + I⁻（灰色裡面 = 和 0 分不出來）" if single or g.fig.get_size_inches()[0] > 10 else "I⁺ + I⁻（灰 = 分不出來）", fontsize=9, loc="left")
            g.room(both)
            g.key(both, loc="upper right")
    return [] if more <= 0 else [f"「{ONE}」一次列 {MOST} 個溫度，還有 {more} 個沒有畫：左邊「溫度」拿掉幾個就看得到"]


# ---------------------------------------------------------------- 第 2 頁
def temps(g):
    """每個溫度一個顏色，四張：I⁺／I⁻、I⁺ + I⁻、ΔI、η。"""
    from . import _least as LE
    gs = g.grid(2, 2) if g.roomy else g.grid(4, 1)
    cells = [gs[0, 0], gs[0, 1], gs[1, 0], gs[1, 1]] if g.roomy else [gs[k, 0] for k in range(4)]
    ic, odd, wide, eta = (g.add(c) for c in cells)
    many = len(g.ok) > 1
    for one in (ic, odd, eta):
        g.zero(one)
    for i in g.ok:
        (a, b), q = g.pairs[i], g.got[i]
        for s, w in ((a, 1), (b, -1)):
            y = w * g.side(s)
            ln, = ic.plot(*GL.join(s["B"] / g.ss, y / g.fs, **T.torn(s)), "-", lw=1.2, color=g.cols[i] if many else T.COL[w], label=(g.tagged[i] if w > 0 else "_nolegend_") if many else ("I⁺" if w > 0 else "I⁻"))
            g.dots(s, w, ic, ln, f"{g.names[i]} {'I⁺' if w > 0 else 'I⁻'}", y)
        for one, y, c in ((odd, q["d"] / g.fs, HU.ODD), (wide, q["w"] / g.fs, HU.DELTA), (eta, np.where(q["w"] > 0.2 * np.nanmax(q["w"]), 100 * q["eta"], np.nan), HU.ODD)):
            one.plot(*GL.join(q["B"] / g.ss, y, **g.hole[i]), "-", lw=1.2, color=g.cols[i] if many else c, label=g.tagged[i] if many else "_nolegend_")
        LE.draw(wide, odd, a, b, g.pp, g.by, g.ss, g.fs, g.cols[i] if many else HU.DELTA, g.cols[i] if many else HU.ODD, label=i == g.ok[0])
    if not many:
        g.shade(odd, g.got[g.ok[0]], "d", 1.0 / g.fs)
        g.shade(eta, g.got[g.ok[0]], "eta", 100.0)
    for one, name, title in ((ic, _num(0, g.unit, "Ic"), "I⁺ 在上、I⁻ 在下"), (odd, _num(0, g.unit, "I⁺ + I⁻"), "I⁺ + I⁻：正負差多少"), (wide, _num(0, g.unit, "ΔI = I⁺ − I⁻"), "ΔI = I⁺ − I⁻：超導範圍多寬"), (eta, "η (%)", "η =（I⁺ + I⁻）÷ ΔI")):
        one.set_ylabel(name)
        one.set_title(title, fontsize=9, loc="left")
    wide.set_ylim(0, None)
    g.room(ic, 0.14 * max(1, -(-len(g.ok) // 2)))
    g.key(ic, loc="upper center")
    return []


# ---------------------------------------------------------------- 第 3 頁
def real(g):
    """最小的 Ic（電壓第一次離開 0）、固定一個電流比電壓、往上往下掃拆成兩部分。"""
    seen, said = {i: w for i, w in g.leave.items() if i in g.ok}, []
    temps_ = sorted({g.Ts[i] for i in seen if g.Ts[i] is not None})
    cold = ""
    if len(temps_) > 1:                                                      # 好幾個溫度：只畫最低溫的往上、往下，疊在一起看不出誰是誰
        seen, cold = {i: w for i, w in seen.items() if g.Ts[i] == temps_[0]}, f"{fmt_T(temps_[0])}："
        said.append(f"「{REAL}」上面兩張只畫最低溫的 {fmt_T(temps_[0])}，要看別的溫度：左邊「溫度」只留那一個（▶ 換下一個）")
    byT = len({r[0] for r in g.two_way if r[0] is not None}) > 1
    if not seen:
        said.append(f"「{REAL}」：大的那一跳之前電壓都是 0，沒有更早的小台階，看大的那一跳就好")
    if not g.two_way:
        said.append(f"「{REAL}」：只有一個掃場方向，還要反過來掃（掃場 notebook 的 BACK = 1），才拆得出二極體效應和卡住的磁通")
    n = bool(seen) + bool(g.two_way)
    if not n:
        _blank(g.add(g.grid(1, 1)[0, 0], field=False), "大的那一跳之前電壓都是 0，又只有一個掃場方向：這一頁沒有東西可以比。\n再反過來掃一次（掃場 notebook 的 BACK = 1），就拆得出二極體效應和卡住的磁通", alone=True)
        return said
    g.n_rows = n if g.roomy else 2 * n
    gs = g.grid(n, 2) if g.roomy else g.grid(2 * n, 1)                       # 沒有的那一排不留空位，寫在文字結果
    cell = lambda r, c: gs[r, c] if g.roomy else gs[2 * r + c, 0]      # noqa: E731
    row = 0
    if seen:
        ic, volt = g.add(cell(0, 0)), g.add(cell(0, 1))
        at = LV.draw(ic, volt, seen, [T.WAY.get(T.group_way(q), "") if cold else g.name(i) for i, q in enumerate(g.pairs)], [T.group_way(q) for q in g.pairs], g.ss, g.fs, g.unit, g.xlab)
        ic.set_title(f"{cold}電壓第一次離開 0 的地方（細線 = 大的那一跳）", fontsize=9, loc="left")
        volt.set_title(f"{cold}固定 {at}，比電壓（疊得起來 = 對稱）", fontsize=9, loc="left")
        for one in (ic, volt):
            one.axvline(0, color="0.8", lw=0.8, zorder=0, gid="nohover")
            g.room(one)
            g.key(one, loc="upper center")
        row = 1
    if g.two_way and byT:
        TW.draw([g.add(cell(row, c), field=False) for c in (0, 1)], g.two_way, g.ss, g.fs, g.unit, g.bu)
    elif g.two_way:
        one = g.add(gs[row, :] if g.roomy else gs[2 * row:, 0])
        TW.draw([one], g.two_way[:1], g.ss, g.fs, g.unit, g.bu)
        one.set_xlabel(g.xlab)
    return said


# ---------------------------------------------------------------- 第 4 頁
def upper(g):
    """更上面的那一跳：對磁場、正負差、和第一個 Ic 比。"""
    gs = g.grid(2, 2) if g.roomy else g.grid(3, 1)
    cells = (gs[0, 0], gs[1, 0], gs[:, 1]) if g.roomy else (gs[0, 0], gs[1, 0], gs[2, 0])
    ic, odd, two = g.add(cells[0]), g.add(cells[1]), g.add(cells[2], field=False)
    many, none, said = len(g.ok) > 1, [], []
    g.zero(ic)
    g.zero(odd)
    for i in g.ok:
        u = g.high.get(i)
        if u is None:
            none.append(g.names[i])
            continue
        q = g.got[i]
        for w, k, first, mk in ((1, "p", q["p"], "o"), (-1, "n", q["n"], "s")):
            c = g.cols[i] if many else T.COL[w]
            ic.plot(u["B"] / g.ss, w * u[k] / g.fs, "-", lw=1.2, color=c, label=(g.tagged[i] if w > 0 else "_nolegend_") if many else ("I⁺" if w > 0 else "I⁻"))
            two.plot(first / g.fs, u[k] / g.fs, mk, ls="none", ms=3, color=c, mfc=c if w > 0 else "none", label=f"{g.names[i]} {'I⁺' if w > 0 else '|I⁻|'}" if many else ("I⁺" if w > 0 else "|I⁻|"))
        odd.plot(u["B"] / g.ss, u["dc"] / g.fs, "-", lw=1.1, color=g.cols[i] if many else HU.ODD, label=g.tagged[i] if many else "_nolegend_")
        x, y = np.r_[q["p"], q["n"]], np.r_[u["p"], u["n"]]
        fine = np.isfinite(x + y)
        r = float(np.corrcoef(x[fine], y[fine])[0, 1]) if fine.sum() > 8 and np.std(x[fine]) * np.std(y[fine]) > 0 else np.nan
        said.append(f"上面那個 peak{'（' + g.names[i] + '）' if many else ''}：大約 {np.nanmedian(y) / g.fs:.3g} {g.unit}，和第一個 Ic "
                    + ("看不出有沒有關係" if not np.isfinite(r) else "一起變（落在一條線上，例如第一個跳了之後發熱）" if r > 0.7 else "反過來變" if r < -0.7 else "沒有一起變") + (f"，相關 {r:+.2f}".replace("-", "−") if np.isfinite(r) else "")
                    + "。接面已經有電壓，不算 JDE")
    if len(none) == len(g.ok):
        for one in (ic, odd, two):
            one.remove()
        g.axes, g.first = [], None
        _blank(g.add(g.grid(1, 1)[0, 0], field=False), "上面沒有另一跳，或電流掃得不夠大", alone=True)
        return [f"上面那個 peak：{'、'.join(none) if many else ''}沒有看到（沒有、電流沒有掃到那麼大，或每個磁場亂跳）"]
    for one, name, title in ((ic, _num(0, g.unit, "上面那一跳"), "上面那一跳對磁場（接面已經有電壓，不算 JDE）"), (odd, _num(0, g.unit, "I⁺ + I⁻"), "上面那一跳的正負差"), (two, _num(0, g.unit, "上面那一跳"), "一個磁場一點：落在一條線上 = 跟著第一個動")):
        one.set_ylabel(name)
        one.set_title(title, fontsize=9, loc="left")
    two.set_xlabel(_num(0, g.unit, "第一個 Ic"))
    g.key(ic, loc="center")
    g.key(two)
    return said + ([f"上面那個 peak：{'、'.join(none)} 沒有看到，沒有畫"] if none else [])


# ---------------------------------------------------------------- 第 5 頁
def passes(g):
    """每一趟的細線和平均：第一個 Ic｜上面那一跳（有的話）。量的時候的溫度不在這裡：使用者自己按才讀，畫在另外一塊畫布（gui/heatstrip.py）。"""
    show = [i for i in g.ok if any(len(AV.members(s)) > 1 for s in g.pairs[i])][:MOST]
    if not show:
        _blank(g.add(g.grid(1, 1)[0, 0]), "每個溫度都只有一趟：沒有好幾趟可以比。\n同一個溫度多走幾趟（掃場 notebook 的 PASSES），一起選起來", alone=True)
        return ["「每一趟」：選的每個溫度都只有一趟，沒有好幾趟可以比"]
    second = any(g.high.get(i) for i in show)
    cols = 1 + second
    down = not g.roomy
    gs = g.grid(len(show) * cols, 1) if down else g.grid(len(show), cols)
    for r, i in enumerate(show):
        at = [gs[r * cols + k, 0] if down else gs[r, k] for k in range(cols)]
        each = _each(g, i)
        plans = [("Ic", "第一個 Ic", {w: (q["B"], g.side(q), each[w]) for w, q in zip((1, -1), g.pairs[i])})]
        if second:
            u = g.high.get(i)
            plans.append(("上面那一跳", "上面那一跳", None if u is None else {1: (u["B"], u["p"], u["each"][1]), -1: (u["B"], u["n"], u["each"][-1])}))
        for k, (ylab, title, data) in enumerate(plans):
            one = g.add(at[k])
            if data is None:
                _blank(one, "這個溫度沒有看到上面那一跳")
                continue
            for w, (B, y, each) in data.items():
                for n, (b, v) in enumerate(each):
                    one.plot(b / g.ss, v / g.fs, "-", lw=0.7, alpha=0.45, color=T.COL[w], gid="nohover", label="細線 = 每一趟" if r == 0 and n == 0 and w > 0 else "_nolegend_")
                one.plot(*GL.join(B / g.ss, y / g.fs), "-", lw=1.5, color=T.COL[w], label="I⁺ 平均" if w > 0 else "|I⁻| 平均")
            one.set_ylabel(_num(0, g.unit, ylab))
            one.set_title((f"{g.tagged[i]}　" if k == 0 else "") + title, fontsize=9, loc="left")
            if r == 0 and k == 0:
                g.room(one)
                g.key(one, loc="upper center")
    g.fig._lta_passes = [(g.tagged[i], g.xlab, g.ss, _walks(g.pairs[i])) for i in show]
    return []


def _each(g, i):
    """第一個 Ic 每一趟自己的線 {1: [(B, I⁺)…], −1: …}。平均那條用的是哪一種 Ic，每一趟就用哪一種（不然細線和粗線讀的是不同的地方）。"""
    a, b = (AV.members(q) for q in g.pairs[i])
    key = {LV.KINDS[1]: ("p", "n"), LV.KINDS[2]: ("P", "N")}.get(g.kind)
    if key and i in g.leave and len(a) == len(b):
        seen = [LV.look(x, y) for x, y in zip(a, b)]
        if all(w is not None for w in seen):
            return {s: [(w["B"], w[k]) for w in seen] for s, k in zip((1, -1), key)}
    return {s: [(m["B"], g.side(m)) for m in q] for s, q in zip((1, -1), (a, b))}


def _walks(pair):
    """一組的每一趟 → [(名字, [(info, 量的順序的磁場)…])…]。正、負輪流量的兩筆是同一段時間：算同一趟。"""
    out = []
    for q in [m for s in pair for m in AV.members(s)]:
        it, m = q["it"], q["m"]
        parts = [(w["it"].info, w["m"].slow_1d) for w in it.scans] if hasattr(it, "scans") else [(it.info, m.slow_1d)]
        when = str(getattr(it.info, "start", ""))
        for o in out:
            if abs(_sec(o[1]) - _sec(when)) < 600:                           # 輪流量的兩筆同時開始
                o[0].append(str(it.run_id))
                break
        else:
            out.append([[str(it.run_id)], when, parts])
    return [(f"第 {k + 1} 趟", parts) for k, (ids, _w, parts) in enumerate(sorted(out, key=lambda o: o[1]))]


def _sec(text):
    from datetime import datetime
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return float("nan")


DRAW = {ONE: one_temp, TEMPS: temps, REAL: real, UPPER: upper, PASSES: passes}


def rows(page, n, roomy, second=False):
    """這一頁要幾列（決定圖多高、要不要往下捲）。"""
    n = min(n, MOST)
    return {ONE: 2 if n == 1 else n, TEMPS: 2 if roomy else 4, REAL: 2 if roomy else 4, UPPER: 2 if roomy else 3, PASSES: n if roomy else n * (1 + second)}[page]
