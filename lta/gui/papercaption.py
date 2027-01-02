"""圖說的草稿（v2.197.0，使用者 2026-12-29）：(a)(b)(c) 各是什麼、溫度、磁場、軸有沒有打斷、比例尺多長……照圖上真的有的寫。

只用固定的句型，不連網、不寫物理結論。軟體不知道的（樣品、虛線是什麼意思、箭頭指什麼）寫成〔…〕，要自己補：用 blanks() 數還剩幾個。
"""
from __future__ import annotations

import re

import numpy as np

from ..core import mathsafe as MS, repair as RP, takenout as TO
from ..core.measurement import plain
from ..core.quiet import swallowed as _swallowed
from . import paperfig as PF, papermarks as PM, papersheet as PS, panels as PN

_EN = {"V": "voltage", "I": "current", "R": "resistance", "T": "temperature", "dV/dI": "differential resistance", "dI/dV": "differential conductance", "d²V/dI²": "second derivative", "Ic": "critical current", "Ir": "retrapping current",
       "ΔI": "current difference", "η": "diode efficiency", "Tc": "critical temperature", "G": "conductance", "n": "carrier density", "D": "displacement field", "Φ": "magnetic flux", "J": "current density"}
_ZH = {"V": "電壓", "I": "電流", "R": "電阻", "T": "溫度", "dV/dI": "微分電阻", "dI/dV": "微分電導", "d²V/dI²": "二次微分", "Ic": "臨界電流", "Ir": "回到超導的電流", "ΔI": "電流差", "η": "二極體效率", "Tc": "臨界溫度", "G": "電導",
       "n": "載子濃度", "D": "位移電場", "Φ": "磁通", "J": "電流密度"}
_FIELD = {"⊥": ("out-of-plane magnetic field", "垂直樣品的磁場"), "∥": ("in-plane magnetic field", "平行樣品的磁場")}


def facts(app):
    """畫這張圖的時候才知道的：每一筆的溫度、大家都一樣的磁場和閘極、有沒有平均、扣了多少電流零點、有兩種 Ic 的時候用的是哪一種。"""
    from ..analysis2d._average import how_many
    from ..core import runfilter as RF
    out = {"analysis": app.current[app.category].name, "T": [], "same": [], "mean": [], "zero": "", "which": 0, "taken": {}, "fixed": 0}
    try:
        infos = [it.info for it in (app.last_items or []) if getattr(it, "info", None) is not None]
        out["T"] = sorted({float(f"{i.T_K:.3g}") for i in infos if i.T_K is not None})
        for text in (RF.field_text, RF.voltage_text):
            got = {text(str(i.exp_name or "")) for i in infos}
            out["same"] += [t for t in got if t] if len(got) == 1 else []
        out["mean"] = how_many(getattr(app.result, "text", ""))           # 真的平均了的才寫（只打開參數、沒有重掃的不算；v2.198.0）
        out["zero"], out["which"] = how_read(getattr(app.result, "text", ""))
        out["taken"] = dict(getattr(app.fig, "_lta_taken", None) or {})            # 自己拿掉幾點、修過幾處（v2.217.0）
        out["fixed"] = (0 if RP.PAUSED[0] else sum(RP.count(i.run_id) for i in infos)) + int(getattr(app.fig, "_lta_nfix_n", 0) or 0)
    except Exception:                                             # 名稱寫法特別的：圖說少寫一句，不要擋住圖
        _swallowed()
    return out


ONCE = ("Lines connect the remaining", "The data were corrected", "手動拿掉", "原始資料手動修過", "Ic is taken", "Ic 取", "A current offset", "The current offset", "已扣掉電流零點", "每一對各扣", "淡色的那幾段", "Pale segments", "空心的點是", "Open symbols")      # 整張圖說只寫一次的（(a)、(b) 都一樣時）


def how_read(text):
    """文字結果 → (扣掉的電流零點「3 μA」、每一筆扣的不一樣 = "?"、沒有扣 = "", 有兩種 Ic 時用的是第幾個；只有一種 = 0)（v2.211.0）：論文要寫 Ic 怎麼定的、數據動過什麼。"""
    t = str(text or "")
    m = re.search(r"已扣掉電流零點(?: ([−\-+]?[0-9.]+(?:e[−\-+]?\d+)?\s*[A-Za-zμ]+)|：)", t)
    first = any(w in t for w in ("現在用第一個 Ic", "這裡用的是第一個 Ic", "，Ic 用這裡的 "))
    second = any(w in t for w in ("現在用第二個 Ic", "這裡用的是第二個 Ic"))
    at_zero = 3 if t.startswith("Ic = 電壓第一次離開 0") else 4 if t.startswith("Ic = 大的那一跳") else 0      # JDE 頁換過的（v2.227.0）
    return (m[1] or "?") if m else "", at_zero or 0 if at_zero or first and second else 1 if first else 2 if second else 0


# ---------------------------------------------------------------- 一個一個名字
def _split(label):
    """軸的名稱 → (符號, 單位)：「$V$ (μV)」→ ("V", "μV")。"""
    s = plain(MS.as_signs(str(label or ""))).replace("$", "").replace("\n", " ").strip()
    m = re.fullmatch(r"(.*?)\s*[（(]([^()（）]*)[)）]", s)
    return (m[1].strip(), m[2]) if m else (s, "")


def called(label, lang):
    """「V (μV)」→ "voltage V"；看不懂的照圖上寫的。"""
    sym = _split(label)[0].replace("_", "")
    if sym.lower() in ("temperature", "溫度"):
        return "溫度" if lang == "zh" else "temperature"
    key = sym.replace(" ", "")
    side = next((s for s in _FIELD if s in key), None) if key[:1] == "B" else None
    if side:
        word = _FIELD[side][lang == "zh"]
    elif re.fullmatch(r"B[xyz₀0]?", key):
        word = ("magnetic field", "磁場")[lang == "zh"]
    else:
        word = (_ZH if lang == "zh" else _EN).get(key)
    return sym if not word else f"{word} {sym}"


def _list(v, lang):
    v = [str(x) for x in v]
    if lang == "zh":
        return "、".join(v)
    return v[0] if len(v) == 1 else ", ".join(v[:-1]) + " and " + v[-1]


def _numbers(got, sym, lang):
    """[1.6, 1.8, 2.0]（K）→ "T = 1.6, 1.8 and 2.0 K"；很多個 → "T = 1.6–4 K"。"""
    unit, v = got[0][0], sorted({x for _u, x in got})
    text = [f"{x:.4g}" for x in v]
    n = max(len(t.partition(".")[2]) for t in text) if not any("e" in t for t in text) else None
    text = [(t if n is None else f"{x:.{n}f}").replace("-", "−") for t, x in zip(text, v)]      # 1.6、1.8、2.0：小數位數一樣
    say = f"{text[0]}–{text[-1]}" if len(text) > 6 else _list(text, lang)
    return f"{sym} = {say} {unit}"


def _hot(name):
    """這個軸是溫度嗎。"""
    s = _split(name)[0].lower()
    return s in ("t", "溫度") or "temperature" in s


def _tidy(text):
    """中文和英文、數字中間空一格。"""
    text = re.sub(r"(?<=[A-Za-z0-9⊥∥⁺⁻%])(?=[\u4e00-\u9fff])", " ", text)
    return re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z0-9|Δη])", " ", text)


def panel(kid, n, spec, lang):
    """第 n 張子圖 → 一段話（不含編號）。"""
    zh, g, fact = lang == "zh", kid.groups[n], getattr(kid, "facts", None) or {}
    ax = g["main"]
    own = spec["axes"].get(str(kid.keep[n])) or {}
    x, y = called(ax.get_xlabel() or kid.labels.get(id(ax), ""), lang), called(ax.get_ylabel(), lang)
    m = PN._map_art(ax)
    names = [t for t, c in kid.curves() if any(str(a.get_label()) == t for q in g["axes"] for a in (*q.lines, *q.collections, *q.patches)) and not (spec["curves"].get(t) or {}).get("hide")]
    vals = PF.values(names)
    same_unit = bool(vals) and all(vals) and len({v[0] for v in vals}) == 1 and all(re.fullmatch(r"[^A-Za-zηΔ⊥∥]*(?:[A-Za-z]+\s*=\s*)?[−\-0-9.eE+]+\s*[A-Za-zμ]+(?:\s*\(.*\))?", n_) for n_ in names)
    out, when = [], []
    hot = _hot(ax.get_xlabel()) or _hot(ax.get_ylabel())
    if same_unit and not (hot and vals[0][0] in ("K", "mK")):
        sym = {"K": "T", "mK": "T"}.get(vals[0][0]) or ("B" if vals[0][0] in ("T", "mT", "μT") else "")
        when.append(_numbers(vals, sym, lang).lstrip(" ="))
    maps = [q for q in kid.groups if q is not g and PN._map_art(q["main"]) is not None]
    plain_no = [float(t.replace("−", "-")) for t in names if re.fullmatch(r"[−\-]?[0-9.]+(?:e[−\-+]?\d+)?", t)]
    if m is None and maps and names and len(plain_no) == len(names):      # 色圖旁邊的切線：名字只寫數字，單位在色圖的 X 軸
        sym, unit = _split(maps[0]["main"].get_xlabel())
        when.append(_numbers([(unit, v) for v in plain_no], sym, lang))
        names, same_unit = [], False
    if not (same_unit and vals[0][0] in ("K", "mK")) and fact.get("T") and not hot:
        when.append(_numbers([("K", t) for t in fact["T"]], "T", lang))
    fields = {_split(ax.get_xlabel())[0][:1], _split(ax.get_ylabel())[0][:1]}
    for t in fact.get("same", ()):
        if not (t[:1] == "B" and "B" in fields and "=" not in t):
            when.append(re.sub(r"^(B\S*) (?=[−\-0-9])", r"\1 = ", t))
    at = ("，" + "、".join(when) if zh else " at " + _list(when, lang)) if when else ""
    if getattr(ax, "name", "") == "3d":
        out.append(f"{y}、{x} 的三維圖{at}" if zh else f"Three-dimensional view of {y} and {x}{at}")
    elif m is not None:
        cax = PN._cax(g)
        c = called((cax.get_ylabel() if cax is not None else "") or (kid.tops[id(ax)].get_xlabel() if id(ax) in kid.tops else ""), lang)
        out.append(f"{c}對{x}、{y}的色圖{at}" if zh else f"Color map of {c or '〔color scale〕'} as a function of {x} and {y}{at}")
        lo, hi = m.get_clim()
        if m.get_cmap().name in PF._TWO_SIDED and lo is not None and abs(lo + hi) < 1e-6 * max(abs(lo), abs(hi), 1e-300):
            out.append("白色是 0" if zh else "White denotes zero")
        cuts = [ln for ln in ax.lines if ln.get_visible() and ln.get_gid() == "nohover" and ln.get_linestyle() == "-" and len(ln.get_xdata()) == 2 and ln.get_xdata()[0] == ln.get_xdata()[1]]
        if cuts and len(kid.groups) > 1:
            out.append("直線 = 切線的位置" if zh else f"The vertical line{'s mark' if len(cuts) > 1 else ' marks'} where the line cut{'s are' if len(cuts) > 1 else ' is'} taken")
    else:
        out.append(f"{y}對{x}{at}" if zh else f"{y[:1].upper() + y[1:] if y[:2] not in ('dV', 'dI') else y} as a function of {x}{at}")
        twin = next((a for a in g["axes"] if a is not ax and getattr(a, "_colorbar_info", None) is None and a.get_ylabel()), None)
        if twin is not None:
            out.append(f"右軸：{called(twin.get_ylabel(), lang)}" if zh else f"Right axis: {called(twin.get_ylabel(), lang)}")
        if names and not same_unit and len(names) > 1:
            short = kid.short_names({**spec, "italic": False})
            shown = [re.sub(r" -$", " −", plain(MS.as_signs(short.get(t, t))).replace("$", "").replace("I_c", "Ic")) for t in names]
            out.append(("各條線：" if zh else "Curves: ") + _list(shown, lang) if len(shown) <= 6 else ("各條線見圖例" if zh else "Curves are labeled in the legend"))
    if fact.get("mean"):
        n = set(fact["mean"])
        n = str(n.pop()) if len(n) == 1 else "〔幾〕" if zh else "〔how many〕"
        out.append(f"{'每條' if len(fact['mean']) >= len(names) else '有些線'}是同樣條件重掃的 {n} 張平均" if zh else f"{'Each curve is' if len(fact['mean']) >= len(names) else 'Some curves are'} the average of {n} repeated scans")
    if n == 0 and fact.get("which"):
        out.append((("Ic 取最先離開零電壓的地方（主要跳上去之前先跳的那一小步）", "Ic is taken at the first small step out of the zero-voltage state, before the main jump"),
                    ("Ic 取主要跳上去的地方，沒有用之前先跳的那一小步", "Ic is taken at the main voltage jump; the smaller step at lower current is not used"),
                    ("Ic 取電壓第一次離開 0 的電流（扣掉串聯的小電阻之後，超過雜訊五倍）", "Ic is the current at which the voltage first departs from zero (five times the noise, after subtracting a small series resistance)"),
                    ("Ic 取大的那一跳的電流；在那之前電壓已經先離開 0", "Ic is taken at the large voltage jump; the voltage departs from zero at a lower current"))[fact["which"] - 1][0 if zh else 1])
    if n == 0 and fact.get("zero"):
        v = fact["zero"]
        out.append(("每一對各扣了自己的電流零點：〔多少〕" if zh else "The current offset of each pair has been subtracted: 〔values〕") if v == "?" else f"已扣掉電流零點 {v}" if zh else f"A current offset of {v} has been subtracted")
    if n == 0:
        out += TO.caption(fact.get("taken"), fact.get("fixed") or 0, zh)
    if any(getattr(ln, "_lta_pale", False) and ln.get_visible() for q in g["axes"] for ln in q.lines):
        out.append("淡色的那幾段只有一邊的電流先跳一小步" if zh else "Pale segments: only one current polarity shows the small first step")
    if any(getattr(ln, "_lta_hollow", False) and ln.get_visible() for q in g["axes"] for ln in q.lines):
        out.append("空心的點是主要跳上去之前先跳的那一小步" if zh else "Open symbols: the small first step before the main jump")
    if any(type(c).__name__ == "ErrorbarContainer" for q in g["axes"] for c in q.containers):
        out.append("誤差棒：〔代表什麼〕" if zh else "Error bars: 〔what they represent〕")
    if spec["refs"]:
        lines = [ln for q in g["axes"] if getattr(q, "_colorbar_info", None) is None for ln in q.lines if ln.get_visible() and ln.get_gid() == "nohover" and ln.get_linestyle() not in ("None", "-", "none", " ", "")]
        zero = [ln for ln in lines if len(ln.get_ydata()) and (np.allclose(np.asarray(ln.get_ydata(), float), 0) or np.allclose(np.asarray(ln.get_xdata(), float), 0))]
        if lines:
            out.append(("虛線是 0" if zh else "The dashed line marks zero") if len(zero) == len(lines) else ("虛線：〔是什麼〕" if zh else "Dashed line: 〔meaning〕"))
    for a, name in (("x", ax.get_xlabel()), ("y", ax.get_ylabel())):
        lo, hi = own.get(a + "break0"), own.get(a + "break1")
        if getattr(getattr(ax, a + "axis"), "_lta_break", None) and lo is not None and hi is not None:
            sym, unit = _split(name)
            rng = f"{lo:g}–{hi:g}{' ' + unit if unit else ''}".replace("-", "−")
            out.append(f"{sym} 軸在 {rng} 打斷" if zh else f"The {sym} axis is broken at {rng}")
    return out


def draft(parts, lang="en"):
    """parts = [(編號, 一格 kid, 那一格的設定 spec, [那一格上的標註])] → 一段圖說。編號空的（別格裡面的小圖）寫 Inset。"""
    zh, out, told = lang == "zh", [], set()
    stop, gap = ("。", "") if zh else (". ", " ")
    before = ""
    for letters, kid, spec, marks in parts:
        if isinstance(kid, PS.Picture):
            say = [["〔元件的光學影像〕" if zh else "〔Optical image of the device〕"]]
        elif isinstance(kid, PF.Paper):
            say = [panel(kid, n, spec, lang) for n in range(len(kid.groups))]
        else:
            continue
        kinds = {m["kind"] for m in marks}
        more = [(f"比例尺 {PM.length(m['um'])}" if zh else f"Scale bar, {PM.length(m['um'])}") for m in marks if m["kind"] == "bar"][:1]
        if "num" in kinds:
            more.append("數字是接點的編號" if zh else "Numbers label the contacts")
        for k, a, b in (("arrow", "箭頭", "Arrow"), ("box", "方框", "Box"), ("oval", "圓圈", "Circle")):
            if k in kinds:
                more.append(f"{a}：〔指什麼〕" if zh else f"{b}: 〔what it marks〕")
        say[-1] += more
        for n, s in enumerate(say):
            s = [t for t in s if t not in told]
            told |= {t for t in s if t.startswith(ONCE)}
            tag = letters[n] if n < len(letters) else ""
            if not tag:
                tag = (f"{before} 裡的小圖：" if zh else f"Inset of {before}:") if before else ""
            before = letters[n] if n < len(letters) and letters[n] else before
            text = (tag + (gap if tag and not tag.endswith("：") else "") + stop.join(s)).strip() + ("。" if zh else ".")
            out.append(_tidy(text) if zh else text)
    return ("" if zh else " ").join(out)


def blanks(text):
    """還有幾個地方要自己補。"""
    return len(re.findall("〔[^〕]*〕", str(text)))
