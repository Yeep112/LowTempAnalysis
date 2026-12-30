"""每一版的數字和上一版比（v2.191.0，使用者 2026-12-28）：同一批編的資料，每個功能跑一次，記下結果卡和表格的數字。

為什麼：以前好幾版修正過 Ic、ΔB、Tc 的算法，但是「這版哪些數字會變」靠寫更新說明的人記得。這裡自動比，差 0.1 % 以上就列出來。
發佈前：`python tools/compare_numbers.py` → 更新 tools/numbers.json，並在更新說明最後加一行「數字：…」。自我測試（check_numbers_v2191）會擋：
忘了重跑（版本不對、說明沒有那一行）、或程式改了數字卻沒有重跑。只用程式產生的資料，不碰使用者的。
"""
from __future__ import annotations

import json
import os
import re

import numpy as np

PATH = os.path.join("tools", "numbers.json")
SAME = 1e-3                 # 差這麼多以內算一樣
HEAD = "數字："              # 更新說明那一行的開頭
_TAG = re.compile(r"（[^（）]*(?:run \d|\d m?K)[^（）]*）")      # 「324 μA（1.6 K，run 60）」：括號裡是哪一筆，不是量到的數字。兩版裡只有一版寫這個的，拿掉再比（v2.205.0）
BARE = "（不含標籤）"
_NUM = re.compile(r"[−+-]?\d+(?:\.\d+)?(?:e[−+-]?\d+)?")
_TEN = re.compile(r"\(?([−+-]?\d+(?:\.\d+)?)(?: ± (\d+(?:\.\d+)?))?\)?×10([⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+)")      # 「4.9×10⁵」「(1.00 ± 0.02)×10¹²」是一個數字，不是 4.9 和 10
_PM = re.compile(r"^[^\d−+-]*[−+-]?\d+(?:\.\d+)?(?:e[−+-]?\d+)? ± (\d+(?:\.\d+)?(?:e[−+-]?\d+)?)")
ERR = "（±）"


def _short(x):
    return float(f"{x:.5g}") if np.isfinite(x) else None


def _plain(text):
    def one(m):
        e = m[3].translate(str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789"))
        return f"{m[1]}e{e}" + (f" ± {m[2]}e{e}" if m[2] else "")
    return _TEN.sub(one, str(text))


def numbers(res):
    """一個 Result → {"卡片名稱" 或 "表格/欄位": [數字…]}。表格的一欄只留 [幾個, 中位數, 最大的絕對值]。"""
    out = {}
    for name, text, *_ in res.cards or []:
        text = _plain(text)
        read = lambda t: [_short(float(x.replace("−", "-"))) for x in _NUM.findall(t)][:4]      # noqa: E731
        v, bare = read(str(text)), read(_TAG.sub("", str(text)))
        if v:
            out[str(name)] = v
        if v and bare and bare != v:
            out[str(name) + BARE] = bare
        pm = _PM.match(text)
        if pm:
            out[str(name) + ERR] = [_short(float(pm[1]))]
    for table, (head, rows) in list((res.export or {}).items())[:8]:
        for k, h in enumerate(head[:12]):
            v = np.array([r[k] for r in rows if k < len(r) and isinstance(r[k], (int, float, np.floating, np.integer)) and np.isfinite(r[k])], float)
            if len(v):
                out[f"{table}/{h}"] = [len(v), _short(float(np.median(v))), _short(float(np.max(np.abs(v))))]
    return out


def cases(db, runs):
    """→ 一個一個給 (名稱, 分析, items, 參數)。"""
    from . import selftest as S
    from .core.registry import defaults_for, load_analyses
    sets = {"1D": ("iv", "vi", "fet", "tlm"), "2D": ("map", "gate", "map2", "vmap", "dual")}
    reg = load_analyses()
    for cat, lst in reg.items():
        for a in lst:
            for key in sets[cat]:
                items = S._items(db, runs[key]) if runs.get(key) else []
                if items and all(a.accepts(it.info) for it in items):
                    p = defaults_for(a)
                    p.update({k: v for k, v in S.overrides(a).items() if k in p})
                    yield f"{a.name}｜{key}", a, items if a.multi else items[:1], p
    rng = np.random.default_rng(17)
    pair = lambda T, run, **kw: [S._shift_map(rng, run + k, s, 0.0, lo=-15e-3, hi=15e-3, n=101, T=T, top=3.4e-4 * (1 - 0.3 * (T - 1.6)), **kw)[0] for k, s in enumerate((1, -1))]      # noqa: E731
    made = {"一對": pair(1.6, 60), "三個溫度": [i for k, T in enumerate((1.6, 2.0, 2.4)) for i in pair(T, 70 + 2 * k)], "雜訊大": pair(1.6, 80, noise=2e-5),
            "有 bulk": [S._bulk_map(rng, 2.4, peak=3.3e-4, B0=(4e-3 if s else -4e-3), dB=7e-3, neg=s, run=90 + s, span=10e-3)[0] for s in (False, True)]}
    for a in reg["2D"]:
        if "field" not in (a.conditions or ()):
            continue
        for tag, items in made.items():
            yield f"{a.name}｜{tag}", a, items if a.multi else items[:1], defaults_for(a, items)


def collect(db, runs):
    """→ {情況: {量: [數字]}}；畫不出來的（這組資料本來就不適用）不記。"""
    from matplotlib.figure import Figure
    out = {}
    for name, a, items, p in cases(db, runs):
        try:
            if a.compute is not None:
                p = dict(p, _data=a.compute(items, dict(p), lambda *x, **k: None))
            got = numbers(a.func(Figure(figsize=(9, 7)), items, p))
        except Exception:                                                    # 這裡只比數字；畫不出來是別的測試的事
            continue
        if got:
            out[name] = got
    return out


def compare(old, new, tol=SAME, strict=True):
    """→ [(情況, 量, 舊的, 新的, 差幾成)…]，兩邊都有的才比。多出來、不見的功能不算數字變了。
    strict=False（寫更新說明用）：前面的數字一樣、只是後面多寫或少寫了一個（「0 %（−6 mT）」→「0 %」）的不算。"""
    out = []
    for name in sorted(set(old) & set(new)):
        for q in sorted(set(old[name]) & set(new[name])):
            a, b = old[name][q], new[name][q]
            err = [t[name][q + ERR][0] for t in (old, new) if t[name].get(q + ERR)]
            if not strict and (q.endswith(ERR) or err and a[0] is not None and b[0] is not None and abs(a[0] - b[0]) <= max(err)):      # 差不到自己寫的 ±：不算變了
                continue
            if len(a) != len(b):
                a, b = next(((x, y) for x in (a, old[name].get(q + BARE)) for y in (b, new[name].get(q + BARE)) if x and y and len(x) == len(y)), (a, b))
            if len(a) != len(b):
                n = min(len(a), len(b))
                if strict or a[:n] != b[:n]:
                    out.append((name, q, a, b, 1.0))
                continue
            big = max([abs(x) for x in (*a, *b) if x is not None] + [1e-300])
            far = max((abs((x or 0.0) - (y or 0.0)) / (max(abs(x or 0.0), abs(y or 0.0), 0.02 * big)) for x, y in zip(a, b)), default=0.0)
            if far > tol:
                out.append((name, q, a, b, far))
    return out


def say(changed, n, against):
    """更新說明的那一行。"""
    if not changed:
        return f"{HEAD}和 v{against} 比了 {n} 種編的資料，沒有改到數字"
    worst, only = {}, {}                                                       # only：只有 ± 變了、數字本身沒變的（v2.208.0：以前「± 差 7 %」看起來像 Ic 差 7 %）
    for name, q, _a, _b, far in changed:
        k = name.split("｜")[0]
        book = only if "+-" in q or "±" in q or q.endswith("error") else worst
        book[k] = max(book.get(k, 0.0), far)
    pct = lambda v: f"{100 * v:{'.0f' if v >= 0.1 else '.2g'}} %"      # noqa: E731
    top = [(v, f"「{k}」最多差 {pct(v)}") for k, v in worst.items()] + [(0.0, f"「{k}」只有 ± 差一點（{pct(v)}）") for k, v in only.items() if k not in worst]
    top.sort(key=lambda q: -q[0])
    return (f"{HEAD}和 v{against} 比了 {n} 種編的資料，會變的：" + "、".join(w for _v, w in top[:6])
            + (f"，另外 {len(top) - 6} 個功能也有" if len(top) > 6 else ""))


def load(root):
    with open(os.path.join(root, PATH), encoding="utf-8") as f:
        return json.load(f)
