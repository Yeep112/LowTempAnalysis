"""台階轉折點偵測（log10(dV/dI) 上的「往 |I| 變大方向往上跳」的台階）。

介面（analysis1d/step_transitions.py）、Ic 擬合（analysis1d/ic_vs_T.py）與批次分析
（batch/jobs/tseries.py 的 dvdi_vs_T）共用同一份計算。

轉折線設定：每條線一個 dict
    name        線名稱，例如 "outer +"
    side        "neg" / "pos"
    guess_uA    "edge" | 數字 | [[T, I], ...]（錨點，依溫度內插）
    search_uA   數字 | [[T, 寬度], ...]
    min_step    台階高度門檻（decade）
    window_uA   （可省略）台階偵測窗寬
    max_missing （可省略）連續幾個溫度找不到就停止追蹤

介面上用文字表示，一行一條線：
    名稱 | 猜測 | 搜尋寬 | 門檻 | 其他
    outer - | edge | 40 | 0.3
    inner - | 1.6:-500, 1.9:-460, 2.8:-80 | 60 | 0.05 | window=30 missing=2
"""
from __future__ import annotations

import numpy as np
from .lazy import median_filter

from . import linkup as LK
from .common import by_T

DEFAULT_LINES_TEXT = """\
outer - | edge | 40 | 0.3
inner - | 1.6:-500, 1.9:-460, 2.1:-380, 2.3:-280, 2.5:-190, 2.8:-80 | 60 | 0.05 | window=30 missing=2
center - | -150 | 60 | 0.15
center + | 1.6:225, 1.7:232, 1.8:240, 1.9:150, 2.0:125, 2.1:95, 2.2:70, 2.3:50, 2.4:40, 2.5:25, 2.6:20 | 1.6:50, 1.8:50, 1.9:30, 2.6:20 | 0.05 | missing=2
inner + | 1.6:530, 1.8:430, 2.0:320, 2.2:230, 2.3:265, 2.4:155, 2.5:125, 2.6:125, 2.8:120 | 1.6:60, 2.3:60, 2.4:30, 2.8:30 | 0.05 | window=30 missing=2
outer + | edge | 40 | 0.3"""

NONE_WORDS = {"none", "無", "x", "-", "刪除", "del", "nan"}


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def _pairs(text, what):
    """'1.6:-500, 1.9:-460' → [[1.6, -500], [1.9, -460]]；單一數字 → float"""
    text = str(text).strip().replace("，", ",").replace("：", ":")
    if ":" not in text:
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"{what} 需要數字或「溫度:值, 溫度:值」，收到：{text!r}")
    rows = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            T, v = part.split(":")
            rows.append([float(T), float(v)])
        except ValueError:
            raise ValueError(f"{what} 的「{part}」格式錯誤，要寫成 溫度:值，例如 1.6:-500")
    if not rows:
        raise ValueError(f"{what} 是空的")
    return sorted(rows)


def side_of(name, guess=None):
    n = name.strip()
    if n.endswith("-") or n.endswith("−") or n.startswith("neg"):
        return "neg"
    if n.endswith("+") or n.startswith("pos"):
        return "pos"
    if isinstance(guess, (int, float)):
        return "neg" if guess < 0 else "pos"
    if isinstance(guess, list):
        return "neg" if guess[0][1] < 0 else "pos"
    raise ValueError(f"無法判斷「{name}」在哪一側：名稱請以 + 或 - 結尾，或加上 side=neg / side=pos")


def parse_lines_text(text):
    """介面文字 → 轉折線 dict 的 list。"""
    lines = []
    for n, raw in enumerate(str(text).splitlines(), 1):
        raw = raw.split("#", 1)[0].strip()
        if not raw:
            continue
        f = [x.strip() for x in raw.replace("｜", "|").split("|")]
        if len(f) < 4:
            raise ValueError(f"轉折線第 {n} 行要有至少 4 欄：名稱 | 猜測 | 搜尋寬 | 門檻，收到：{raw}")
        name = f[0]
        if not name:
            raise ValueError(f"轉折線第 {n} 行沒有名稱")
        guess = "edge" if f[1].lower() in ("edge", "邊緣") else _pairs(f[1], f"「{name}」的猜測")
        line = dict(name=name, guess_uA=guess, search_uA=_pairs(f[2], f"「{name}」的搜尋寬"))
        try:
            line["min_step"] = float(f[3])
        except ValueError:
            raise ValueError(f"「{name}」的門檻需要數字，收到：{f[3]!r}")
        side = None
        for opt in " ".join(f[4:]).replace(",", " ").split():
            if opt.lower() in ("only", "manual"):        # v2.142.0：only = 只在列出的溫度找；manual = 完全不自動找，空心點自己拖
                line["seen"] = [r[0] for r in guess] if opt.lower() == "only" and isinstance(guess, list) else []
                continue
            if "=" not in opt:
                raise ValueError(f"「{name}」的其他設定要寫成 key=值，例如 window=30，收到：{opt}")
            k, v = (s.strip().lower() for s in opt.split("=", 1))
            if k in ("window", "window_ua"):
                line["window_uA"] = float(v)
            elif k in ("missing", "max_missing"):
                line["max_missing"] = int(float(v))
            elif k == "side":
                if v not in ("neg", "pos"):
                    raise ValueError(f"「{name}」side 只能是 neg 或 pos")
                side = v
            else:
                raise ValueError(f"「{name}」不認得的設定：{k}（可用 window、missing、side）")
        line["side"] = side or side_of(name, guess)
        lines.append(line)
    names = [l["name"] for l in lines]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ValueError(f"轉折線名稱重複：{', '.join(sorted(dup))}")
    if not lines:
        raise ValueError("沒有設定任何轉折線")
    return lines


def lines_text(lines):
    """轉折線 → 可以改的文字（parse_lines_text 讀得回來）：把自動找到的固定下來用。"""
    num = lambda v: f"{float(v):.7g}"                                   # noqa: E731
    pairs = lambda v: ", ".join(f"{num(T)}:{num(x)}" for T, x in v) if isinstance(v, (list, tuple)) else (v if isinstance(v, str) else num(v))      # noqa: E731
    out = []
    for q in normalize_lines(lines):
        opt = [f"window={num(q['window_uA'])}"] if q.get("window_uA") is not None else []
        opt += [f"missing={int(q['max_missing'])}"] if q.get("max_missing") is not None else []
        if q.get("seen") is not None:
            opt.append("only" if q["seen"] else "manual")
        opt.append(f"side={q['side']}")
        out.append(f"{q['name']} | {pairs(q['guess_uA'])} | {pairs(q['search_uA'])} | {num(q['min_step'])} | {' '.join(opt)}")
    return "\n".join(out)


def add_line_text(text, side, at_uA):
    """多加一條要自己拖的線（空心點先放在 at_uA）。回傳 (新的文字, 名稱)。"""
    sign = "-" if side == "neg" else "+"
    names = {q["name"] for q in parse_lines_text(text)} if str(text or "").strip() else set()
    k = next(k for k in range(1, 100) if f"line{k} {sign}" not in names)
    name = f"line{k} {sign}"
    return (str(text or "").rstrip() + f"\n{name} | {float(at_uA):.5g} | {abs(float(at_uA)) * 0.1:.5g} | 0.1 | manual side={side}").strip(), name


def normalize_lines(lines):
    """TOML / dict 寫法統一：{T: v} → [[T, v]]，補上 side。"""
    out = []
    for l in lines:
        l = dict(l)
        for k in ("guess_uA", "search_uA"):
            v = l.get(k)
            if isinstance(v, dict):
                l[k] = sorted([float(T), float(x)] for T, x in v.items())
        l.setdefault("search_uA", 40)
        l.setdefault("min_step", 0.1)
        if "side" not in l:
            l["side"] = side_of(l["name"], l.get("guess_uA"))
        out.append(l)
    return out


# ---------------------------------------------------------------------------
# 手動修正（逐筆文字：  outer + = 950; inner - = none ）
# ---------------------------------------------------------------------------
def parse_fix(text):
    """'outer + = 950; inner - = none' → {'outer +': 950.0, 'inner -': None}"""
    out = {}
    for part in str(text or "").replace("；", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        sep = "=" if "=" in part else (":" if ":" in part else None)
        if sep is None:
            raise ValueError(f"手動轉折點格式是「線名稱 = 位置(μA)」，例如 inner + = 430，收到：{part}")
        name, val = (s.strip() for s in part.rsplit(sep, 1))
        if val.lower() in NONE_WORDS:
            out[name] = None
        else:
            try:
                out[name] = float(val)
            except ValueError:
                raise ValueError(f"「{name}」的位置需要數字或 none，收到：{val!r}")
    return out


def format_fix(d):
    return "; ".join(f"{n} = {'none' if v is None else f'{v:.4g}'}" for n, v in d.items())


def set_fix(text, name, value):
    """在逐筆文字裡設定一條線：value = 數字、None（不畫點）或 'auto'（刪掉手動值）。"""
    d = parse_fix(text)
    if isinstance(value, str) and value == "auto":
        d.pop(name, None)
    else:
        d[name] = None if value is None else float(value)
    return format_fix(d)


# ---------------------------------------------------------------------------
# 偵測
# ---------------------------------------------------------------------------
def step_profile(I_uA, y_log, window_uA, median_uA):
    """回傳中值濾波後曲線，以及每一點左、右窗的平均值。"""
    dx = np.median(np.diff(I_uA))
    k = max(1, int(round(median_uA / dx)))
    if k % 2 == 0:
        k += 1
    y = median_filter(y_log, size=k, mode="nearest")
    w = max(2, int(round(window_uA / dx)))
    n = len(y)
    c = np.concatenate([[0.0], np.cumsum(y)])
    left = np.full(n, np.nan)
    right = np.full(n, np.nan)
    i = np.arange(w, n - w - 1)
    left[i] = (c[i] - c[i - w]) / w
    right[i] = (c[i + 1 + w] - c[i + 1]) / w
    return y, left, right


def find_step(I_uA, left, right, side, lo, hi, min_step):
    """在 [lo, hi] 內找往外側上升的最大台階。"""
    win = (I_uA >= lo) & (I_uA <= hi) & np.isfinite(left) & np.isfinite(right)
    score = left - right if side == "neg" else right - left
    cand = np.flatnonzero(win)
    if cand.size == 0:
        return None
    k = cand[np.argmax(score[cand])]
    if score[k] < min_step:
        return None
    return k, float(score[k])


def line_guess(line, p, last):
    g = line["guess_uA"]
    if isinstance(g, str) and g == "edge":
        return p["neg_edge"] if line["side"] == "neg" else p["pos_edge"]
    if isinstance(g, list):
        return by_T(g, p["T"], f"{line['name']} 的猜測")
    return float(g) if last is None else last


def detect(processed, lines, median_uA=9.0, step_window=15.0, max_missing=1, min_gap=20.0,
           manual=None):
    """溫度由低到高逐筆偵測。

    processed: [dict(run_id, T, label, I (μA), log, neg_edge, pos_edge), ...]
    manual:    {(線名稱, run_id): 位置 μA 或 None（不畫點）}
    回傳 (results, empty)
      results[name] = [dict(run_id, T, label, I_uA, y, step, manual), ...]
      empty[name]   = [dict(run_id, T, I_uA, y), ...]   沒找到的位置（介面畫成可拖曳的空心點）
    """
    manual = manual or {}
    lines = normalize_lines(lines)
    results = {l["name"]: [] for l in lines}
    empty = {l["name"]: [] for l in lines}
    state = {l["name"]: dict(last=None, missing=0, active=True) for l in lines}
    cache = {}

    def profile(p, w):
        key = (p["run_id"], w)
        if key not in cache:
            cache[key] = step_profile(p["I"], p["log"], w, median_uA)
        return cache[key]

    for p in sorted(processed, key=lambda q: q["T"]):
        I_uA = p["I"]
        for side in ("neg", "pos"):
            act = [l for l in lines if l["side"] == side
                   and (state[l["name"]]["active"] or (l["name"], p["run_id"]) in manual)]
            guesses = {l["name"]: line_guess(l, p, state[l["name"]]["last"]) for l in act}
            act.sort(key=lambda l: guesses[l["name"]] * (1 if side == "neg" else -1))
            bound = -np.inf if side == "neg" else np.inf
            for line in act:
                name = line["name"]
                st = state[name]
                y, left, right = profile(p, float(line.get("window_uA", step_window)))
                g = guesses[name]
                sw = by_T(line.get("search_uA", 40), p["T"], f"{name} 的搜尋寬")
                if side == "neg":
                    lo, hi = max(g - sw, bound + min_gap), min(g + sw, 0.0)
                else:
                    lo, hi = max(g - sw, 0.0), min(g + sw, bound - min_gap)
                key = (name, p["run_id"])
                is_manual = key in manual
                if is_manual:
                    if manual[key] is None:
                        k0 = int(np.argmin(np.abs(I_uA - g)))
                        empty[name].append(dict(run_id=p["run_id"], T=p["T"], I_uA=float(I_uA[k0]),
                                                y=float(y[k0]), removed=True))
                        continue
                    k = int(np.argmin(np.abs(I_uA - manual[key])))
                    step = np.nan
                else:
                    found = find_step(I_uA, left, right, side, lo, hi, float(line.get("min_step", 0.1)))
                    if line.get("seen") is not None and not any(abs(p["T"] - t) < 1e-5 for t in line["seen"]):
                        found = None                         # 自動找的線：那個溫度看不出是哪一條，不要硬湊一個點
                    if found is None:
                        k0 = int(np.argmin(np.abs(I_uA - np.clip(g, min(lo, hi), max(lo, hi)))))
                        empty[name].append(dict(run_id=p["run_id"], T=p["T"], I_uA=float(I_uA[k0]),
                                                y=float(y[k0]), removed=False))
                        if results[name]:
                            st["missing"] += 1
                            if st["missing"] > int(line.get("max_missing", max_missing)):
                                st["active"] = False
                        continue
                    k, step = found
                st["missing"] = 0
                st["last"] = float(I_uA[k])
                bound = float(I_uA[k])
                y_mark = (0.5 * (left[k] + right[k])
                          if np.isfinite(left[k]) and np.isfinite(right[k]) else y[k])
                I_val = float(manual[key]) if is_manual else float(I_uA[k])   # 手動值照原樣保留
                if is_manual:
                    st["last"] = bound = I_val
                results[name].append(dict(run_id=p["run_id"], T=p["T"], label=p.get("label", ""),
                                          I_uA=I_val, y=float(y_mark), step=step,
                                          manual=is_manual))
        # 停止追蹤的線：在這個溫度也標出空位，方便手動補點
        for l in lines:
            name = l["name"]
            if state[name]["active"] or any(q["run_id"] == p["run_id"] for q in results[name] + empty[name]):
                continue
            g = line_guess(l, p, state[name]["last"])
            y, _, _ = profile(p, float(l.get("window_uA", step_window)))
            k0 = int(np.argmin(np.abs(I_uA - g)))
            empty[name].append(dict(run_id=p["run_id"], T=p["T"], I_uA=float(I_uA[k0]),
                                    y=float(y[k0]), removed=False))
    return results, empty


# ---------------------------------------------------------------------------
# 自動找轉折線（v2.138.0）：預設的位置是原本 notebook 那個樣品的，換樣品時一條都找不到
# ---------------------------------------------------------------------------
AUTO_NAMES = ("outer", "inner", "center")            # 由外往內


def floored_log(I_uA, V_mV, frac=0.012):
    """log₁₀(dV/dI)，雜訊以下的部分壓成平的（超導段的 dV/dI ≈ 0，取 log 之後全是雜訊，會被當成台階）。
    回傳 (I 中點 μA, log, 一格 μA, 視窗點數)。"""
    I, V = np.asarray(I_uA, float), np.asarray(V_mV, float)
    d = np.diff(V) / np.diff(I) * 1e3                           # mV/μA = kΩ → Ω
    x = (I[:-1] + I[1:]) / 2
    ok = np.isfinite(d)
    x, d = x[ok], d[ok]
    if x.size < 20:
        return x, np.log10(np.maximum(np.abs(d), 1e-6)), np.nan, 0
    k = max(3, int(round(frac * x.size)) | 1)
    sm = median_filter(d, size=k, mode="nearest")
    c = np.convolve(np.pad(sm, k // 2, mode="edge"), np.ones(k) / k, "valid")
    top = float(np.percentile(np.abs(c), 90))
    floor = np.empty(x.size)                                    # v2.142.0：正、負電流各自估雜訊（有的資料一側特別吵，用整條估會把雜訊當成台階）
    for m in (x < 0, x >= 0):
        q = np.diff(d[m])
        noise = 1.4826 * np.median(np.abs(q - np.median(q))) / np.sqrt(2) if q.size > 5 else 0.0
        floor[m] = max(3 * noise / np.sqrt(k), 3e-3 * top, 1e-9)
    return x, np.log10(np.maximum(c, floor)), float(np.median(np.diff(x))), k


def _side_steps(x, y, k, min_step=0.12, top=3):
    """一筆的一側（x > 0 往外）：往上跳的台階 [(位置, 高度)]，由大到小，最多 top 個。"""
    w = max(3, 2 * k)
    n = x.size
    if n < 4 * w:
        return []
    c = np.concatenate([[0.0], np.cumsum(y)])
    i = np.arange(w, n - w)
    score = (c[i + w] - c[i] - (c[i] - c[i - w])) / w
    r = np.diff(y)
    noise = 1.4826 * np.median(np.abs(r - np.median(r)))        # 平滑過 → 相鄰點相關，門檻放寬
    thr = max(min_step, 6 * noise)
    out, took = [], []
    s = score.copy()
    while len(out) < top:
        j = int(np.argmax(s))
        if s[j] < thr:
            break
        # v2.142.0：和已經挑到的台階之間要掉下來一次。沒有 = 同一段寬斜坡的半山腰，不是另一個台階
        # （不然半山腰會擠掉真的那個台階）
        if all(score[min(j, q):max(j, q) + 1].min() < 0.9 * score[j] for q in took):
            near = np.abs(i - i[j]) <= w                        # 位置：台階左右平均的重心
            ww = np.clip(score[near], 0, None)
            out.append((float((x[i[near]] * ww).sum() / ww.sum()), float(s[j])))
            took.append(j)
            s[np.abs(i - i[j]) <= 2 * w] = -np.inf
        else:
            s[j] = -np.inf
    return out


def _link(cands, Ts):
    """各溫度的候選 → 連成線，由低溫往高溫。線不會交叉（外圈一直在外面），而且同一個樣品的幾條會一起縮：
    用「和上一個溫度相比縮了多少」最一致的配法，不是單純接最近的（高溫時外圈會縮到內圈上一次的位置）。
    可以跳過 1 個溫度。回傳 [{溫度序號: (位置, 高度)}]。"""
    from itertools import combinations
    tracks, shrink = [], 0.0
    for q in range(len(Ts)):
        free = sorted(cands[q], key=lambda c: -c[0])
        act = sorted((t for t in tracks if q - max(t) <= 2), key=lambda t: -t[max(t)][0])
        best, costs = None, []
        for n in range(min(len(act), len(free)), 0, -1):         # 配不到就少配一條（v2.142.0：高溫時內圈不見了，外圈還在，以前整個放棄）
            for ta in combinations(range(len(act)), n):
                for ca in combinations(range(len(free)), n):
                    r = np.array([np.log(max(free[c][0], 1e-300) / max(act[t][max(act[t])][0], 1e-300)) for t, c in zip(ta, ca)])
                    if np.abs(r).max() > 0.8:                    # 相鄰溫度縮到不到一半：多半是接到別條線，不要接
                        continue
                    cost = float(np.var(r) + 0.3 * np.mean(r - shrink) ** 2 + 3.0 * np.mean(np.clip(r - 0.02, 0, None) ** 2))
                    costs.append(cost)
                    if best is None or cost < best[0]:
                        best = (cost, ta, ca, float(np.mean(r)))
            if best is not None:
                break
        used = set()
        if best is not None and len(act) != len(free) and len(costs) > 1 and sorted(costs)[1] - best[0] < 0.12:
            continue                                         # 只剩幾條、看不出是哪一條：不猜（留空位，使用者可以拖曳補）
        if best is not None:
            for t, c in zip(best[1], best[2]):
                act[t][q] = free[c]
                used.add(c)
            shrink = min(best[3], 0.0)
        tracks += [{q: c} for k, c in enumerate(free) if k not in used]
    return tracks


def _named(found):
    """兩側各自連好的線 {"neg": [{溫度序號: (位置, 高度)}…], "pos": …}（由外往內）→ [(名稱, ±1, 線)]：兩側照平均位置配對。"""
    base, out = max(found.values(), key=len), []
    for side, sg in (("neg", -1), ("pos", 1)):
        used = set()
        for t in found[side]:
            pos0 = np.mean([v[0] for v in t.values()])
            j = min((a for a in range(len(base)) if a not in used), default=None,
                    key=lambda a: abs(np.mean([v[0] for v in base[a].values()]) - pos0))
            if j is not None:
                used.add(j)
                out.append((f"{AUTO_NAMES[j]} {'-' if sg < 0 else '+'}", sg, t))
    return out


def _line_order(line):
    """線的順序：負側由外往內、正側由內往外。"""
    b, s = line["name"].rsplit(" ", 1)
    k = AUTO_NAMES.index(b)
    return k if s == "-" else 2 * len(AUTO_NAMES) - 1 - k


def kink_lines(Ts, kinks, width, cell=None):
    """每個溫度的轉折（v2.177.0）→ 線。Ts：每一筆的溫度；kinks：[{-1: [(位置 μA, 大小)…], 1: …}]（和 Ts 同順序）；width：找的時候一窗多寬（μA）；cell：一格電流（μA）。
    → [(線（normalize 過的格式）, {第幾筆: 帶正負號的位置 μA})]；連不起來 → []。連線：linkup（正負一起連，v2.207.0）。"""
    order = sorted(range(len(Ts)), key=lambda a: Ts[a])
    need = min(len(Ts), 2 if len(Ts) < 4 else 3)
    lines = [ln for ln in LK.link([Ts[a] for a in order], [kinks[a] for a in order], cell or width / 10) if len(ln.seen()) >= need]
    size = {(q, sg, v): h for q, a in enumerate(order) for sg in (-1, 1) for v, h in kinks[a][sg]}
    best = sorted(lines, key=lambda ln: (-len(ln.seen()), -np.mean([size.get((q, sg, v), 0.0) for sg in (-1, 1) for q, v in ln.at[sg].items()])))[:len(AUTO_NAMES)]
    out = []
    for name, ln in zip(AUTO_NAMES, [ln for ln in lines if any(ln is b for b in best)]):
        for sg in (-1, 1):
            at = {order[q]: sg * float(v) for q, v in sorted(ln.at[sg].items())}
            if at:
                out.append((dict(name=f"{name} {'-' if sg < 0 else '+'}", side="neg" if sg < 0 else "pos", guess_uA=[[Ts[a], v] for a, v in at.items()], search_uA=float(1.5 * width),
                                 min_step=0.1, window_uA=float(width), max_missing=2, seen=sorted(Ts[a] for a in at)), at))
    return sorted(out, key=lambda q: _line_order(q[0]))


def auto_lines(curves):
    """curves: [(T, I μA, V mV)]。→ (lines（normalize 過的格式）, [每筆的 (x, log)], 說明) 或 lines = []（找不到）。"""
    order = sorted(range(len(curves)), key=lambda a: curves[a][0])
    prof = [floored_log(curves[a][1], curves[a][2]) for a in range(len(curves))]
    Ts = [curves[a][0] for a in order]
    need = 2 if len(Ts) < 4 else 3
    found = {}
    step = float(np.nanmedian([p[2] for p in prof])) if prof else np.nan
    if not np.isfinite(step):
        return [], prof, step
    for side, sg in (("neg", -1.0), ("pos", 1.0)):
        cands = []
        for a in order:
            x, y, _dx, k = prof[a]
            m = x * sg > 0
            xx, yy = (x * sg)[m], y[m]
            o = np.argsort(xx)
            cands.append(_side_steps(xx[o], yy[o], k))
        tr = [t for t in _link(cands, Ts) if len(t) >= need]
        tr.sort(key=lambda t: (-len(t), -np.mean([v[1] for v in t.values()])))
        found[side] = sorted(tr[:3], key=lambda t: -t[min(t)][0])
    # 兩側配對：只有一側有的線也留著；照最低溫的位置由外往內命名
    lines = []
    if not any(found.values()):
        return [], prof, step
    w = 2 * np.median([p[3] for p in prof]) * step
    for name, sg, t in _named(found):
        lines.append(dict(name=name, side="neg" if sg < 0 else "pos",
                          guess_uA=[[Ts[q], sg * v[0]] for q, v in sorted(t.items())], search_uA=float(1.5 * w),
                          min_step=float(max(0.1, 0.4 * np.median([v[1] for v in t.values()]))),
                          window_uA=float(w), max_missing=2, seen=sorted(Ts[q] for q in t)))
    lines.sort(key=_line_order)
    return lines, prof, step


def table(results, lines, runs):
    """→ {run_id: {name: I_uA 或 nan}}"""
    names = [l["name"] for l in lines]
    out = {r: {n: np.nan for n in names} for r in runs}
    for n in names:
        for q in results.get(n, []):
            out[q["run_id"]][n] = q["I_uA"]
    return out
