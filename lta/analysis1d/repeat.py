"""同一個條件重複量很多次的 IV → I⁺、I⁻ 的平均和誤差、I⁺ + I⁻ 是不是 0（v2.182.0，使用者 2026-12-28）。

「零磁場降溫後 I⁺、I⁻ 各量 10 次以上，看平均是不是 0」——這是分出零磁場 JDE 和殘留磁場、卡住的磁通最直接的一步。

三張圖共用橫軸（照量的先後，刻度寫 run 編號）：I⁺；I⁻（不翻轉，保留負號）；I⁺ + I⁻ 一對一個點、每一組的平均和 95 % 範圍。
上面兩張縱軸的長度一樣，跳得多不多可以直接比。三個以上的磁場再多一張：I⁺ + I⁻ 對磁場，看在哪裡變成 0。

一組 = 溫度、磁場、閘極一樣，磁場從同一邊過來（描述寫 from 8mT），同一次降溫。
第幾次降溫：照冷凍機 log 看兩筆中間樣品有沒有升到幾 K 以上（v2.183.0，core/fridgelog.WarmLog）；自己填了 run 編號就照填的。
log 的溫度、時間不寫進文字、CSV（那些 AI 連線也讀得到），只寫從哪幾筆分開。
轉折點和 1D 的正負對折同一個找法（core/kink.py），手動移過、排除的和「接面和 bulk 的轉變對磁場」共用。
"""
from __future__ import annotations

import numpy as np

from ..analysis2d import _izero as I0
from ..analysis2d import ic_trace as T
from ..analysis2d._common import _cached, _fingerprint, to_float
from ..core import hues as HU
from ..core import leftout as LO
from ..core import measurement as M
from ..core.fridgelog import ABOVE, above_of
from ..core import repeat as R
from ..core.registry import P, Result, analysis, sharp
from ..core.runfilter import run_span
from ._common import crossed, empty_page
from .mirror import halves, is_odd

NAME = "重複量 I⁺、I⁻（I⁺ + I⁻ 是不是 0）"
LEG = ["往外掃（0 → 最大，切換電流）", "往回掃（最大 → 0，回復電流）"]
COOL, FIX = "怎麼分組", "手動修正"
_KINKS = {}


# ---------------------------------------------------------------- 讀
def _first(x, y, order):
    from ..core.kink import first_kink
    got = first_kink(x, y, side=1, order=order)
    return (float(got["x"]) if got else None,)


def readings(items, p, off=lambda run: 0.0):
    """每一筆的每一段掃描 → [dict(run, it, side, leg = 這一筆的第幾段, at = 先後, ic（A，正的；找不到 = NaN）, step, cond, off = 排除了, moved)…]，照量的先後。"""
    from ..analysis2d.next_scan import came_from
    from ..core.runfilter import field_settings, voltage_settings
    from ._common import pre_order
    fixed, gone, out = T.parse_marks(p.get("tr_fix")), T.parse_marks(p.get("tr_exclude")), []
    want = p.get("rp_leg", LEG[0]) == LEG[0]
    for it in items:
        c = sharp(it).curve()
        order = min(2, max(pre_order(c.y), int(getattr(c.y, "times", 0) or 0)))
        hs = halves(c.x.values, c.y.values)
        odd = is_odd([dict(q) for q in hs]) if len({q["side"] for q in hs}) == 2 else order == 0
        exp = getattr(it.info, "exp_name", "")
        said, src = field_settings(exp), came_from(it.info)
        cond = (None if it.T is None else float(f"{it.T:.2g}"), tuple((ax, round(b, 9)) for ax, b, _v, _u in said), tuple(voltage_settings(exp)), 0 if not src else 1 if src > 0 else -1)
        n = {1: 0, -1: 0}
        for q in hs:
            if q["out"] != want:
                continue
            s, k = q["side"], n[q["side"]]
            n[s] += 1
            y = -q["y"] if odd and s < 0 else q["y"]
            ic, = _cached(("rp", _fingerprint(q["x"], y), order), lambda: _first(q["x"], y, order), _KINKS, 2000)
            own = fixed.get((it.run_id, s, "v"), {}).get(k)
            out.append(dict(run=it.run_id, it=it, side=s, leg=k, ic=(own if own is not None else ic if ic is not None else np.nan) + s * off(it.run_id), moved=own is not None,
                            off=k in gone.get((it.run_id, s, "v"), {}), step=float(np.median(np.diff(np.unique(q["x"])))), cond=cond, B=said[0][1] if said else 0.0, axis=said[0][0] if said else ""))
    out.sort(key=lambda r: (r["run"], r["leg"], -r["side"]))
    for i, r in enumerate(out):
        r["at"] = i
    return out


def cooldowns(text):
    """「新的一次降溫從哪幾筆開始」→ 由小到大的 run 編號。"""
    return sorted({int(v) for t in str(text or "").replace("，", ",").replace("、", ",").split(",") for v in [to_float(t)] if v is not None})


def splits(items, p):
    """新的一次降溫從哪幾筆開始 → (run 編號…, 怎麼來的 "typed" 自己填的／"log" 照冷凍機 log／"none" 沒有 log, 中間沒有 log 的 [(前, 後)…])。"""
    if str(p.get("rp_cool") or "").strip():
        first = min(it.run_id for it in items)
        return [r for r in cooldowns(p.get("rp_cool")) if r > first], "typed", []
    warm = getattr(getattr(items[0], "book", None), "warm", None)
    if warm is None:
        return [], "none", []
    new, blank = warm.starts([it.info for it in items], above_of(p.get("rp_warm")))
    return sorted(new), "log", blank


def _said_split(starts, how, blank, p):
    """怎麼分的，一行字（不寫 log 裡的溫度、時間）。"""
    if how != "log":
        return []
    above = above_of(p.get("rp_warm"))
    out = [f"照冷凍機 log 分：run {'、'.join(map(str, starts))} 之前升到 {above:g} K 以上過，從那裡開始算新的一次降溫（不對就自己填）" if starts else
           f"照冷凍機 log：這幾筆中間沒有升到 {above:g} K 以上，當作同一次降溫"] if starts or len(blank) == 0 else []
    if blank:
        some = "、".join(f"{a} 和 {b}" for a, b in blank[:3]) + ("…" if len(blank) > 3 else "")
        out.append(f"run {some} 中間的 log 不完整，看不出來有沒有升溫，當作同一次降溫：有的話自己填")
    return out


def _filler(starts):
    """圖上方的一鍵：把照 log 找到的填進參數，之後自己改。"""
    return lambda app: app.set_params({"rp_cool": ", ".join(map(str, starts))}, "照冷凍機 log 找到的已經填進去：多了就刪掉，少了就加上")


def blocks(reads, starts=()):
    """照條件、第幾次降溫分組，組裡配對 → [dict(cond, cool, plus, minus, pairs = [(正, 負)…], A = 每一對的 I⁺ + I⁻, stat, p, n = 兩邊各自的 summary, mixed = 正負輪流量)…]，照先後。至少兩對。"""
    by = {}
    for r in reads:
        r["cool"] = int(np.searchsorted(starts, r["run"], side="right")) if len(starts) else 0
        if np.isfinite(r["ic"]) and not r["off"]:
            by.setdefault((r["cond"], r["cool"]), []).append(r)
    out = []
    for (cond, cool), rs in by.items():
        plus, minus = [r for r in rs if r["side"] > 0], [r for r in rs if r["side"] < 0]
        two = [(plus[i], minus[j]) for i, j in R.pair([r["at"] for r in plus], [r["at"] for r in minus])]
        if len(two) < 2:
            continue
        step = max(r["step"] for r in rs)
        A = np.array([a["ic"] - b["ic"] for a, b in two])
        out.append(dict(cond=cond, cool=cool, plus=plus, minus=minus, pairs=two, A=A, stat=R.summary(A, step), p=R.summary([r["ic"] for r in plus], step), n=R.summary([r["ic"] for r in minus], step),
                        step=step, mixed=R.alternating([r["at"] for r in plus], [r["at"] for r in minus]), B=rs[0]["B"], axis=rs[0]["axis"], first=min(r["at"] for r in rs)))
    return sorted(out, key=lambda b: b["first"])


def _names(bs):
    """每一組的名字：只寫不一樣的（溫度、磁場、閘極、從哪邊過來、第幾次降溫）。"""
    differs = lambda f: len({f(b) for b in bs}) > 1      # noqa: E731
    mT = lambda b: f"{b * 1e3:g} mT".replace("-", "−") if abs(b) < 0.5 else f"{b:g} T".replace("-", "−")      # noqa: E731
    out = []
    for b in bs:
        t = []
        if differs(lambda q: q["cond"][0]) and b["cond"][0] is not None:
            t.append(f"{b['cond'][0]:g} K")
        if differs(lambda q: q["cond"][1]):
            t.append(mT(b["B"]))
        if differs(lambda q: q["cond"][2]):
            t.append("、".join(f"{k} {v:g} V".replace("-", "−") for k, v in b["cond"][2]) or "沒寫閘極")
        if differs(lambda q: q["cond"][3]):
            t.append({1: "從正磁場過來", -1: "從負磁場過來", 0: "沒寫從哪邊過來"}[b["cond"][3]])
        if differs(lambda q: q["cool"]):
            t.append(f"第 {b['cool'] + 1} 次降溫")
        runs = sorted({r["run"] for r in b["plus"] + b["minus"]})
        b["runs"] = run_span(runs).split("（")[0]
        out.append("、".join(t) or b["runs"])
    return out


# ---------------------------------------------------------------- 文字
def _pm(s, fs, unit, sign=False, k=1.0):
    """平均 ± 誤差，寫到誤差的兩位。"""
    e = s["err"] / fs
    d = max(0, 1 - int(np.floor(np.log10(e)))) if e > 0 else 2
    return f"{k * s['mean'] / fs:{'+' if sign else ''}.{d}f} ± {e:.{d}f} {unit}".replace("-", "−")


def _verdicts(bs, names, slope, fs, unit, ss, bu):
    """每一個條件：是不是 0、好幾次降溫一不一樣、從兩邊過來一不一樣 → 幾行字。"""
    out = []
    for b, name in zip(bs, names):
        s = b["stat"]
        head = f"{name}：" if len(bs) > 1 else ""
        out.append(f"{head}I⁺ + I⁻ = {_pm(s, fs, unit, True)}（{s['n']} 對；95 % 在 {(s['mean'] - s['half']) / fs:+.3g} ~ {(s['mean'] + s['half']) / fs:+.3g}）".replace("-", "−"))
        if s["n"] < R.LEAST:
            out.append(f"  → 只有 {s['n']} 對，還不能下結論：至少 {R.LEAST} 對，建議 10 對以上")
        elif s["sure"]:
            eta = 100 * s["mean"] / (b["p"]["mean"] + b["n"]["mean"])
            out.append(f"  → 不是 0（誤差的 {s['times']:.1f} 倍）：這個磁場{'正' if s['mean'] > 0 else '負'}電流撐得比較大，η = {eta:+.2g} %".replace("-", "−"))
        elif s["maybe"]:                                                    # 95 % 範圍沒有蓋到 0：不能寫「和 0 分不出來」，也還不能說確定
            more = R.enough(s["err"] * np.sqrt(s["n"]), abs(s["mean"]))
            out.append("  → 看起來不是 0，還不夠確定（95 % 的範圍沒有蓋到 0，這裡要到 99.7 % 才算）：" + (f"大約量到 {more} 對就會清楚" if more > s["n"] + 1 else "再多量幾對就會清楚"))
        else:
            top = abs(s["mean"]) + s["half"]
            goal = 0.01 * (b["p"]["mean"] + b["n"]["mean"])
            out.append(f"  → 和 0 分不出來；真的有的話，大小在 {top / fs:.2g} {unit} 以內（η {100 * top / (b['p']['mean'] + b['n']['mean']):.2g} % 以內）"
                       + (f"。要分得出 η = 1 %，照現在跳動的大小大約要 {R.enough(s['sd'], goal)} 對" if top > goal and R.enough(s["sd"], goal) > s["n"] else ""))
        if slope and s["sure"]:
            out.append(f"  相當於零點偏 {abs(s['mean'] / slope) / ss:.2g} {bu}（照每 1 {bu} 差 {abs(slope) * ss / fs:.3g} {unit}）：磁鐵的殘留磁場可能有這麼大，就還不能算零磁場 JDE")
    return out


def _compare(bs, names, auto=False):
    """同一個條件的好幾次降溫、從兩邊過來的 → (幾行結論, "cool" 每次降溫會變號／"field" 從兩邊過來會變號／"")。"""
    out, by, turn = [], {}, ""
    for b in bs:
        by.setdefault(b["cond"], []).append(b)
    name_of = lambda c: names[next(i for i, b in enumerate(bs) if b["cond"] == c)].split("、第 ")[0]      # noqa: E731
    for cond, some in by.items():
        k = R.together([b["stat"] for b in some])
        turn = "cool" if k == "flip" else turn
        if k:
            out.append((f"{name_of(cond)}，" if len(by) > 1 else "") + f"{len(some)} 次降溫：" + {
                "same": "每次都不是 0，而且同一邊 → 不像卡住的磁通（每次降溫卡的位置不同，正負號會變）。剩下要排除的是磁鐵的殘留磁場，它每次也都一樣",
                "flip": "正負號會變 → 像降溫時卡住的磁通，不是零磁場 JDE",
                "some": f"有的確定不是 0、有的{'還不夠確定' if any(b['stat']['maybe'] for b in some) else '看不出來'} → 還不能下結論，那幾次多量幾對",
                "none": "都還不夠確定 → 每次降溫多量幾對" if any(b["stat"]["maybe"] for b in some) else "都和 0 分不出來 → 看不出零磁場 JDE"}[k])
    sides = {}
    for b in bs:
        if b["cond"][3]:
            sides.setdefault((b["cond"][:3], b["cool"]), {})[b["cond"][3]] = b["stat"]
    for two in sides.values():
        if len(two) == 2 and two[1]["sure"] and two[-1]["sure"]:
            other = two[1]["mean"] * two[-1]["mean"] < 0
            turn = turn or ("field" if other else "")
            out.append("磁場從正、負兩邊過來，" + ("正負號相反 → 是磁滯／殘留磁場造成的，不是零磁場 JDE" if other else "都是同一邊 → 不是磁滯造成的"))
    if turn != "field" and len({b["cool"] for b in bs}) == 1 and any(b["stat"]["sure"] for b in bs):
        out.append("只有一次降溫：還不能排除卡住的磁通。加熱到 Tc 以上、零磁場再降一次重量，把那幾筆也選起來" + ("" if auto else "，在「新的一次降溫從哪幾筆開始」填第一筆的 run 編號"))
    return out, turn


def _card(bs, best):
    """結果卡「是不是 0」：和文字結論一樣（v2.184.0：以前只看最清楚的那一次，上面寫「不是」、下面寫「還不能下結論」）。best = 卡片上寫平均的那一組。"""
    enough = [b["stat"] for b in bs if b["stat"]["n"] >= R.LEAST]
    sure = sum(s["sure"] for s in enough)
    if len({b["cond"] for b in bs}) == 1 and len(bs) > 1 and len(enough) > 0:      # 同一個條件的好幾次降溫：看全部的
        if sure == len(bs):
            return f"{len(bs)} 次降溫都不是"
        if sure:
            return f"還不能下結論（{len(bs)} 次裡 {sure} 次不是）"
        return "像不是，還不確定" if any(s["maybe"] for s in enough) else f"{len(bs)} 次都分不出來"
    return (f"不是（{best['times']:.1f} 倍誤差）" if best["sure"] else "對數太少" if best["n"] < R.LEAST else "像不是，還不確定" if best["maybe"] else "分不出來")


def _cautions(bs, names, reads, fs, unit):
    out = []
    for b, name in zip(bs, names):
        who = f"{name}：" if len(bs) > 1 else ""
        if not b["mixed"]:
            out.append(f"⚠ {who}正電流全部量完才量負電流：這段時間慢慢飄，會變成假的不對稱。下次 +、−、+、− 輪流量")
        if b["stat"]["drift"]:
            out.append(f"⚠ {who}I⁺ + I⁻ 從頭到尾一路變了 {b['stat']['drift'] / fs:+.2g} {unit}：磁場或溫度還在飄，等穩定再量".replace("-", "−"))
        if b["stat"]["wander"]:
            out.append(f"{who}隔壁幾次會一起偏（磁通跳來跳去、或慢慢飄）：有效的次數比較少，誤差已經放大")
        for side, s in (("plus", "I⁺"), ("minus", "I⁻")):
            far = R.far_off([r["ic"] for r in b[side]])
            if far:
                out.append(f"{who}{s} 有幾次離其他的很遠（run {'、'.join(str(b[side][i]['run']) for i in far[:5])}）：看一下是不是找錯地方，是的話點一下排除")
    lost = sorted({r["run"] for r in reads if not np.isfinite(r["ic"])})
    if lost:
        out.append(f"找不到跳起來的地方，沒有算：run {'、'.join(map(str, lost[:8]))}{'…' if len(lost) > 8 else ''}")
    n = sum(r["off"] for r in reads)
    if n:
        out.append(f"排除 {n} 次（Ctrl+Z 復原）")
    return out


# ---------------------------------------------------------------- 功能
def _warm(items, p, progress):
    for k, it in enumerate(items):
        progress(k, len(items), f"找轉折 run {it.run_id}")
        readings([it], p)
    progress(len(items), len(items), "看冷凍機 log")
    splits(items, p)


@analysis("1D", NAME, group="超導 × 溫度", icon="►", order=106.6, multi=True, needs_sc="Ic", modes=("current_bias",), compute=_warm, params=[
    P("rp_cool", "新的一次降溫從哪幾筆開始（run 編號，逗號分開）", "", section=COOL,
      tip="空白 = 照冷凍機 log 自動找（找不到 log 就當作同一次降溫）。自己填：重新降溫後的第一筆，例如 120, 150；填 0 = 全部是同一次。"
          "每一次降溫分開算平均，看正負號每次一不一樣：卡住的磁通每次會變"),
    P("rp_warm", "升到幾 K 以上算重新降溫（自動找的時候）", next(iter(ABOVE)), list(ABOVE), section=COOL, active=lambda p: not str(p.get("rp_cool") or "").strip(), needs="上一格空白（自動找）",
      tip="要比樣品裡 Tc 最高的那種超導高：NbSe₂ 約 7 K、Nb 約 9 K（用 Nb 電極的選 10 K）。看的是樣品 holder 的溫度（CH9）；沒有那個通道就用 🌡 冷凍機 log 視窗選的"),
    P("rp_leg", "比哪一段", LEG[0], LEG, section=COOL, tip="切換電流（往外掃）和回復電流（往回掃）本來就不一樣大，只能同一種比。一筆裡來回掃好幾次的，每一次都算"),
    P("rp_slope", "零磁場附近每 1 mT 差多少（圖上的電流單位）", "", section=COOL,
      tip="磁場掃描的 2D「二極體效應 JDE」文字結果有寫。填了就會把平均換算成「相當於零點偏多少 mT」。這裡選了三個以上的磁場就用這裡擬合的，不用填"),
    I0.param(FIX),
    *[q for q in T.trace_params() if q.key in ("tr_exclude", "tr_fix")],
], help="同一個溫度、磁場重複量很多次的 IV（正電流、負電流各量幾次，最好輪流量）：每一次的 I⁺、I⁻、I⁺ + I⁻，平均、誤差、是不是 0。分得出零磁場 JDE、卡住的磁通、殘留磁場。")
def repeat(fig, items, p):
    curves = [it.curve() for it in items]
    top = max(float(np.nanmax(np.abs(c.x.values))) for c in curves)
    fs, unit = M.si_scale(top, curves[0].x.unit)
    off0, runs_ = (lambda r: I0.value(p, fs, r)), [it.run_id for it in items]      # 扣掉電流零點（v2.206.0）
    reads = readings(items, p, off0)
    ok = [r for r in reads if np.isfinite(r["ic"])]
    starts, how, blank = splits(items, p)
    bs = blocks(reads, starts)
    if not bs:
        sides = {r["side"] for r in ok}
        why = "現在只有" + ("正" if 1 in sides else "負") + "電流的：再選負電流、正電流的（按住 Ctrl 或 Shift）" if len(sides) == 1 else \
            "溫度、磁場、閘極要一樣，正電流、負電流各兩次以上" if sides else "選的這幾筆找不到跳起來的地方"
        empty_page(fig, "要同一個條件重複量的 IV", why)
        return Result(text="要同一個溫度、同一個磁場重複量的 IV，正電流、負電流各兩次以上。" + why + "。")
    names = _names(bs)
    fields = sorted({round(b["B"], 9) for b in bs})
    fit = None
    if len(fields) >= 3 and len({b["cond"][0] for b in bs}) == len({b["cond"][2] for b in bs}) == 1:
        use = [b for b in bs if b["stat"]["n"] >= 2]
        fit = R.line_fit([b["B"] for b in use], [b["stat"]["mean"] for b in use], [max(b["stat"]["err"], 0.2 * b["step"]) for b in use])
    vs = len(fields) >= 3
    far = max(map(abs, fields)) if fields else 0.0
    ss, bu = (1.0, "T") if far >= 0.5 else (1e-3, "mT")
    typed = to_float(p.get("rp_slope"))
    slope = fit["slope"] if fit else abs(typed) * fs / 1e-3 if typed else None
    gs = fig.add_gridspec(3 + vs, 1, height_ratios=[1, 1, 1.15] + [1] * vs)
    a1 = fig.add_subplot(gs[0])
    a2, a3 = fig.add_subplot(gs[1], sharex=a1), fig.add_subplot(gs[2], sharex=a1)
    a1._lta_rows = 2
    col = {1: T.COL[1], -1: T.COL[-1]}
    pts, inside = [], {id(r) for b in bs for r in b["plus"] + b["minus"]}
    for ax, s in ((a1, 1), (a2, -1)):
        mine = [r for r in ok if r["side"] == s and not r["off"] and id(r) in inside]
        ax.plot([r["at"] for r in mine], [s * r["ic"] / fs for r in mine], "o" if s > 0 else "s", ms=4.5, color=col[s], ls="none", label="I⁺" if s > 0 else "I⁻")
        off = [r for r in ok if r["side"] == s and r["off"]]
        if off:
            crossed(ax, [r["at"] for r in off], [s * r["ic"] / fs for r in off])
        pts += [(float(r["at"]), float(s * r["ic"] / fs), T.point_id(r["run"], s, r["leg"], "v"), ax, r["moved"]) for r in mine + off]
        ax.set_ylabel(("I⁺" if s > 0 else "I⁻") + (f" ({unit})" if unit else ""))
    edge = lambda b: (min(r["at"] for r in b["plus"] + b["minus"]) - 0.45, max(r["at"] for r in b["plus"] + b["minus"]) + 0.45)      # noqa: E731
    for k, b in enumerate(bs):
        x0, x1 = edge(b)
        for ax, s, q in ((a1, 1, b["p"]), (a2, -1, b["n"])):
            ax.plot([x0, x1], [s * q["mean"] / fs] * 2, "-", color=col[s], lw=1.1, alpha=0.8, gid="nohover")
        s = b["stat"]
        a3.plot([0.5 * (u["at"] + v["at"]) for u, v in b["pairs"]], b["A"] / fs, "D", ms=4.5, color=HU.ODD, ls="none", label="I⁺ + I⁻（一對一點）" if k == 0 else "_nolegend_")
        a3.fill_between([x0, x1], [(s["mean"] - s["half"]) / fs] * 2, [(s["mean"] + s["half"]) / fs] * 2, color=HU.ODD, alpha=0.18, lw=0, label="平均的 95 % 範圍" if k == 0 else "_nolegend_", gid="nohover")
        a3.plot([x0, x1], [s["mean"] / fs] * 2, "-", color=HU.ODD, lw=1.6, label="平均" if k == 0 else "_nolegend_", gid="nohover")
        if k:
            for ax in (a1, a2, a3):
                ax.axvline(x0 - 0.05, color="0.75", lw=0.8, ls=":", gid="nohover")
    a3.axhline(0, color="0.4", lw=1.0, gid="nohover")
    # 上面兩張縱軸一樣長：跳得多不多可以直接比
    lims = []
    for s in (1, -1):
        y = np.array([s * r["ic"] / fs for r in ok if r["side"] == s and id(r) in inside])
        lims.append((float(y.min()), float(y.max())))
    span = max(max(b - a for a, b in lims), 6 * max(b["step"] for b in bs) / fs)
    room = 0.24 if 1 < len(bs) <= 6 else 0.0                                 # 最上面留給每一組的名字；兩張一起留，縱軸才一樣長
    for ax, (a, b) in zip((a1, a2), lims):
        ax.set_ylim(0.5 * (a + b) - 0.62 * span, 0.5 * (a + b) + (0.62 + room) * span)
    y = np.concatenate([b["A"] / fs for b in bs] + [[(b["stat"]["mean"] + k * b["stat"]["half"]) / fs] for b in bs for k in (-1, 1)] + [[0.0]])
    a3.set_ylim(y.min() - 0.08 * np.ptp(y), y.max() + 0.32 * np.ptp(y))
    a3.legend(fontsize=7.5, ncol=3, loc="upper center", columnspacing=1.3)
    a3.set_ylabel(f"I⁺ + I⁻ ({unit})" if unit else "I⁺ + I⁻")
    a1.set_xlim(-0.8, len(reads) - 0.2)
    if 1 < len(bs) <= 6:
        for b, name in zip(bs, names):
            a1.annotate(name.replace("、", "\n"), (np.mean(edge(b)), 0.97), xycoords=("data", "axes fraction"), ha="center", va="top", fontsize=7.5, color="0.35", gid="nohover")
    first = {}
    for r in reads:
        first.setdefault(r["run"], r["at"])
    show = list(first.items())[::max(1, -(-len(first) // 9))]
    a1.set_xticks([v for _r, v in show])
    a1.set_xticklabels([str(r) for r, _v in show])
    for ax in (a1, a2, a3):
        ax.set_xlabel("run（照量的先後）")
    if vs:
        ab = fig.add_subplot(gs[3])
        x = np.array([b["B"] / ss for b in bs])
        ab.axhline(0, color="0.4", lw=1.0, gid="nohover")
        ab.errorbar(x, [b["stat"]["mean"] / fs for b in bs], yerr=[b["stat"]["half"] / fs if np.isfinite(b["stat"]["half"]) else 0.0 for b in bs], fmt="D", ms=5, color=HU.ODD, capsize=3, lw=1.1, label="平均，誤差棒 = 95 % 範圍")
        if fit:
            g = np.array([min(x.min(), fit["zero"] / ss), max(x.max(), fit["zero"] / ss)])
            ab.plot(g, fit["slope"] * (g * ss - fit["zero"]) / fs, "--", color="0.4", lw=1.1, label="直線", gid="nohover")
        axes_ = {b["axis"] for b in bs if b["axis"]}
        ab.set_xlabel(f"$B_{next(iter(axes_))}$ ({bu})" if len(axes_) == 1 else f"B ({bu})")
        ab.set_ylabel(a3.get_ylabel())
        ab.legend(fontsize=7.5)
    lines = _verdicts(bs, names, slope, fs, unit, ss, bu) if len(bs) <= 3 else []
    if len(bs) > 3:
        lines = T.text_table([["條件", "對數", f"I⁺ + I⁻ ({unit})", "95 % 範圍", "是誤差的幾倍", "是不是 0"]] + [
            [n, str(b["stat"]["n"]), _pm(b["stat"], fs, "", True).strip(), f"± {b['stat']['half'] / fs:.2g}", f"{b['stat']['times']:.1f}", "不是 0" if b["stat"]["sure"] else "對數太少" if b["stat"]["n"] < R.LEAST else "還不確定" if b["stat"]["maybe"] else "分不出來"] for b, n in zip(bs, names)])
    if fit:
        lines += [f"I⁺ + I⁻ 在 {fit['zero'] / ss:.3g} ± {fit['zero_err'] / ss:.1g} {bu} 變成 0，每 1 {bu} 差 {abs(fit['slope']) * ss / fs:.3g} {unit}：".replace("-", "−")
                  + "沒有零磁場 JDE 的話，那裡就是真正的零磁場。用霍爾探頭或另一個樣品量到的零點和它不一樣，才是零磁場 JDE"]
    said, turn = _compare(bs, names, how == "log")
    lines = [*said, *lines] if len(bs) > 1 else lines + [f"→ {t}" for t in said]      # 好幾組：結論放最上面；中間不空行（空行以下的段落會收起來）
    lines += _said_split(starts, how, blank, p)
    lines += _cautions(bs, names, reads, fs, unit)
    sure = [b["stat"]["mean"] for b in bs if b["stat"]["sure"]]
    lines = I0.told(p, fs, unit, runs_) + lines + ([I0.caveat(sure[0], fs, unit)] if not I0.filled(p, fs, runs_) and len(sure) and not fit and not turn else [])
    lines += ["", "每一組的 I⁺、I⁻（平均 ± 誤差；「跳」= 每次差多少，標準差）："] + ["  " + t for t in T.text_table(
        [["", "I⁺", "跳", "I⁻", "跳", "對數", "run"]] + [[n if len(bs) > 1 else "全部", _pm(b["p"], fs, unit), f"{b['p']['sd'] / fs:.2g}", _pm(b["n"], fs, unit, k=-1.0), f"{b['n']['sd'] / fs:.2g}", str(b["stat"]["n"]), b["runs"].replace("run ", "")]
                                                          for b, n in zip(bs, names)])]
    if p.get("rp_leg") == LEG[1]:
        lines.append("現在比的是回復電流（往回掃）")
    best = max(bs, key=lambda b: (b["stat"]["n"] >= R.LEAST, b["stat"]["times"]))
    s = best["stat"]
    more = f"（{names[bs.index(best)]}）" if len(bs) > 1 else ""
    cards = [("I⁺ + I⁻ 平均", _pm(s, fs, unit, True) + more), ("是不是 0", {"cool": "每次降溫會變號", "field": "從兩邊過來會變號"}[turn] if turn else _card(bs, s)),
             ("I⁺", _pm(best["p"], fs, unit)), ("I⁻", _pm(best["n"], fs, unit, k=-1.0))]
    u = unit.replace("μ", "u")
    rows = [[n, a["run"], b_["run"], a["ic"] / fs, -b_["ic"] / fs, (a["ic"] - b_["ic"]) / fs] for b, n in zip(bs, names) for a, b_ in b["pairs"]]
    mean = [[n, b["B"], b["cool"] + 1, b["stat"]["n"], b["p"]["mean"] / fs, b["p"]["err"] / fs, -b["n"]["mean"] / fs, b["n"]["err"] / fs, b["stat"]["mean"] / fs, b["stat"]["err"] / fs, b["stat"]["half"] / fs, "yes" if b["stat"]["sure"] else "no"] for b, n in zip(bs, names)]
    advice = []
    if any(b["stat"]["sure"] for b in bs) and not turn and not any(b["cond"][3] for b in bs):
        advice.append("排除殘留磁場：磁場先升到 +、再回到 0 量一組；升到 −、再回到 0 再量一組（描述寫 from 8mT、from -8mT，軟體會分開算）。正負號跟著變就是磁滯")
    if not vs:
        advice.append("在 0 附近再量兩個以上的磁場（例如 −0.5、0.5 mT）各幾對，一起選起來：直接看 I⁺ + I⁻ 在哪個磁場變成 0")
    if max(b["stat"]["n"] for b in bs) < 10:
        advice.append("I⁺、I⁻ 輪流各量 10 次以上：現在最多 " + str(max(b["stat"]["n"] for b in bs)) + " 對")
    actions = [("把找到的降溫填進去，自己改", _filler(starts))] if how == "log" and starts else [("設定冷凍機 log（自動分第幾次降溫）", lambda app: app.open_fridge())] if how == "none" else []
    if len(bs) == 1 and min(len(bs[0]["plus"]), len(bs[0]["minus"])) >= 2 and not any(b["cond"][3] for b in bs):
        actions.append(("方波要灌多少電流（正負疊在一起看）", open_wave))
    there = {r["run"] for b in bs for r in b["plus"] + b["minus"]}
    lines = LO.said([(it.run_id, "條件（溫度、磁場、閘極）和別筆不一樣、正負配不到兩對，或找不到跳起來的地方") for it in items if it.run_id not in there]) + lines
    return Result(text="\n".join(lines), cards=cards, advice=advice, actions=actions, taken={r: sum(q["off"] for q in reads if q["run"] == r) for r in {q["run"] for q in reads}},
                  export={"repeat": (["set", "run_plus", "run_minus", f"I+ ({u})", f"I- ({u})", f"I+ + I- ({u})"], rows),
                          "repeat_mean": (["set", "B in name (T)", "cooldown", "pairs", f"I+ ({u})", "err", f"I- ({u})", "err", f"I+ + I- ({u})", "err", "95% half width", "not zero"], mean)},
                  pick=dict(ax=a1, axes=[a1, a2], key="tr_exclude", points=pts, label="點", box=True, move=lambda pid, yv: T._moved(pid, abs(yv) * fs, off0), moved=lambda pid: ("fix", pid)) if pts else None,
                  hint="找錯的那一次：在上面兩張圖上下拖到對的位置、點一下 = 排除（Ctrl+Z 復原）")


def offer(app, text):
    """正負對折那一頁：同一個條件有三對以上才給這個按鈕。"""
    from ..core.relevance import repeated
    return text if repeated(app._selected_infos()) >= 6 else None


def open_page(app):
    app.features.select(NAME)


open_page.offer = offer


def open_wave(app):
    """正負對折那一頁，直接標出方波可以用的電流（v2.221.0）。"""
    from . import mirror as MR
    app.features.select(MR.NAME)
    MR.show_wave(app)
