"""座標軸寫的對不對：每個功能 × 每種資料處理都畫一次，照軸上寫的名稱、單位把數字換回 SI，和已知答案比（v2.165.0）。

使用者 2026-12-26：「將微分過後的數據再微分一次就是二次微分，要稍微注意一下座標軸表示的正確度，同時檢查所有功能的座標軸都正確」。
只看名稱看不出錯：「V (mV)」寫得好好的，畫的可能是 dV/dI。所以用算得出答案的假資料（V(I) = R·(I − Ic·tanh(I/Ic))，
一次、二次、三次微分都有公式），把圖上每一條線、每一張色圖的數字乘回單位，和公式比倍率、比形狀。

  - 軸名稱、單位在這裡自己解讀，不用 measurement.py 的函式（不然兩邊錯在一起也看不出來）。
  - 倍率差 4 % 以上、形狀對不上 → 不對。加了平移（+ shift、減平均、對齊平台）的允許差一個常數；減背景的不比。
  - 另外看：微分疊著寫（d(dV/dI)/dI）、沒有名稱、沒有單位、數字太大太小（單位沒換）。

自我測試跑常用的幾種處理（約 10 秒）；全部：python -m lta axes（約 40 秒，會印每個功能比了幾條）。
"""
from __future__ import annotations

import collections
import re
import time

import numpy as np

R, IC = 5.0, 2e-4                      # 施加電流：Ω、A
G, V0 = 2e-6, 0.12                     # 施加電壓：S、V
B_MAX, B0 = 0.01, 0.02                 # 色圖：Ic(B) = IC·(1 − (B/B0)²)
IAC = 2e-9                             # lock-in 的交流激發
I_MAX, V_MAX = 1e-3, 0.5


def _f(x, n, g, x0):
    """g·(x − x0·tanh(x/x0)) 的 n 次微分。"""
    t = np.tanh(x / x0)
    s = 1 - t * t
    return (g * (x - x0 * t), g * t * t, 2 * g * t * s / x0, 2 * g * (s * s - 2 * t * t * s) / x0 ** 2)[n]


def ic_at(b):
    return IC * (1 - (b / B0) ** 2)


def make(add, rng, contacts="I+_1, I-_2, V+_3, V-_4"):
    """假資料（selftest.make_db 的 extra）：1D 施加電流（三個溫度）、施加電壓、有 lock-in 的；2D 一樣三種。回傳 {代號: [run, …]}（代號前面加 t_，不和 make_db 自己的撞名）。"""
    x, v = np.linspace(-I_MAX, I_MAX, 2001), np.linspace(-V_MAX, V_MAX, 1601)
    dc, li = ("meas_voltage_K2", "V", ["appl_current"]), ("meas_voltage_Lockin1", "V", ["appl_current"])
    ap = ("appl_current", "A", [])
    out = {"t_iv": [add("IV", f"IV_{contacts}, T_{t}K", [ap, dc], ["appl_current", "meas_voltage_K2"], np.column_stack([x, _f(x, 0, R, IC)]))
                  for t in ("1.6", "2.0", "2.4")]}
    out["t_lock"] = [add("IV", f"IV_{contacts}, T_1.6K, Iac={IAC:g}", [ap, dc, li], ["appl_current", "meas_voltage_K2", "meas_voltage_Lockin1"],
                       np.column_stack([x, _f(x, 0, R, IC), IAC * _f(x, 1, R, IC)]))]
    out["t_lockonly"] = [add("IV", f"IV_{contacts}, T_1.6K, Iac={IAC:g}", [ap, li], ["appl_current", "meas_voltage_Lockin1"],
                           np.column_stack([x, IAC * _f(x, 1, R, IC)]))]
    out["t_vi"] = [add("VI", f"VI_{contacts}, T_1.6K", [("appl_voltage", "V", []), ("meas_current_K2", "A", ["appl_voltage"])],
                     ["appl_voltage", "meas_current_K2"], np.column_stack([v, _f(v, 0, G, V0)]))]
    b, i = np.meshgrid(np.linspace(-B_MAX, B_MAX, 41), np.linspace(-I_MAX, I_MAX, 401), indexing="ij")
    b, i = b.ravel(), i.ravel()
    f0, f1 = _f(i, 0, R, ic_at(b)), IAC * _f(i, 1, R, ic_at(b))
    on = ["y_field", "appl_current"]
    ax2 = [("y_field", "T", []), ap]
    name = f"IV_vs_By_{contacts}, T_1.6K"
    out["t_map"] = [add("IV vs By", name, ax2 + [("meas_voltage_K2", "V", on)], on + ["meas_voltage_K2"], np.column_stack([b, i, f0]))]
    out["t_maplock"] = [add("IV vs By", f"{name}, Iac={IAC:g}", ax2 + [("meas_voltage_K2", "V", on), ("meas_voltage_Lockin1", "V", on)],
                          on + ["meas_voltage_K2", "meas_voltage_Lockin1"], np.column_stack([b, i, f0, f1]))]
    out["t_maplockonly"] = [add("IV vs By", f"{name}, Iac={IAC:g}", ax2 + [("meas_voltage_Lockin1", "V", on)], on + ["meas_voltage_Lockin1"],
                              np.column_stack([b, i, f1]))]
    return out


# ---------------------------------------------------------------- 讀軸名稱（自己解讀）
_PRE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
_SUP = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789"))
_DIM = {"Ω": {"V": 1, "A": -1}, "V": {"V": 1}, "A": {"A": 1}, "S": {"A": 1, "V": -1}, "T": {"T": 1}, "K": {"K": 1}, "1": {}}
_WORDS = ("（粗線）", "（減掉背景）", " + shift", "殘差 ", " − 背景", "相鄰點的差 ")


def unit_si(u):
    """「kΩ/μA」→ (1e9, {"V": 1, "A": -2})；看不懂 → None。"""
    f, d = 1.0, collections.Counter()
    num, *den = str(u or "").split("/")
    for part, sign in [(t, 1) for t in num.split("·") if t] + [(t, -1) for t in den]:
        m = re.fullmatch(r"(.+?)(⁻?)([⁰¹²³⁴⁵⁶⁷⁸⁹]*)", part)
        p = int("".join(_SUP[c] for c in m.group(3)) or 1) * (-1 if m.group(2) else 1) * sign
        b = next((b for b in _DIM if m.group(1).endswith(b) and m.group(1)[:-len(b)] in _PRE), None)
        if b is None:
            return None
        f *= _PRE[m.group(1)[:-len(b)]] ** p
        for k, v in _DIM[b].items():
            d[k] += v * p
    return f, {k: v for k, v in d.items() if v}


def label(text):
    """軸名稱 → dict(name, unit, log, abs, extra)。"""
    from .core.measurement import plain
    t = plain(text or "").replace("\n", " ").strip().replace(" (norm.)", "［norm］").replace("(norm.)", "［norm］")
    extra = [w for w in _WORDS if w in t]
    for w in extra:
        t = t.replace(w, "")
    m = re.fullmatch(r"log(?:₁₀|_10)\s*[|(](.+?)(?: \[(.+)\])?[|)]", t)
    if m:
        return dict(text=t, name=m.group(1).strip("|"), unit=m.group(2) or "", log=True, abs=False, extra=extra)
    m = re.fullmatch(r"(.*?)\s*\(([^()]*)\)", t)
    name, unit = (m.group(1), m.group(2)) if m else (t, "")
    a = re.fullmatch(r"\|(.+)\|", name)
    return dict(text=t, name=(a.group(1) if a else name).strip(), unit=unit, log=False, abs=bool(a), extra=extra)


def order_of(name):
    """「d²V/dI²」→ ("V", "I", 2)；不是微分 → (name, "", 0)。"""
    m = re.fullmatch(r"d([²³]?)(.+?)/d([^/²³]+)([²³]?)", name)
    if not m or m.group(1) != m.group(4):
        return name, "", 0
    return m.group(2), m.group(3), int(_SUP.get(m.group(1), 1) or 1)


def expected(kind, xn, x, yn, b=None):
    """照軸名稱說的那個量，公式算出來的 (數值 SI, 維度)；這裡不會算的（R、Ic、次數…）→ None。kind："I" 施加電流、"V" 施加電壓。"""
    own, other, g, x0, top = ("I", "V", R, IC if b is None else ic_at(b), I_MAX) if kind == "I" else ("V", "I", G, V0, V_MAX)
    unit = {"I": "A", "V": "V"}
    base, den, n = order_of(yn)
    if xn == other:                                           # 橫軸是量到的：先換回施加的
        q = np.linspace(-top, top, 40001)
        x, xn = np.interp(x, _f(q, 0, g, x0), q), own
    if xn != own or base not in unit:
        return None
    if n == 0:
        return (_f(x, 0, g, x0), {unit[other]: 1}) if base == other else (x, {unit[own]: 1})
    if base == other and den == own:
        return _f(x, n, g, x0), {unit[other]: 1, unit[own]: -n}
    if base == own and den == other and n == 1:
        with np.errstate(divide="ignore"):
            return 1 / _f(x, 1, g, x0), {unit[own]: 1, unit[other]: -1}
    return None


def ratio(y, want, shift):
    """y ≈ a·want（＋常數）：回傳 (a, 形狀的 R²)；點太少 → None。1/0 附近、端點（最大的 3 %）不看。"""
    ok = np.isfinite(y) & np.isfinite(want)
    if ok.sum() < 30:
        return None
    y, want = y[ok], want[ok]
    k = np.abs(want) <= np.percentile(np.abs(want), 97)
    y, want = y[k], want[k]
    s = float(np.max(np.abs(want))) or 1.0
    A = np.column_stack([want / s] + ([np.ones_like(want)] if shift else []))
    c = np.linalg.lstsq(A, y, rcond=None)[0]
    return c[0] / s, 1 - np.sum((y - A @ c) ** 2) / max(np.sum((y - y.mean()) ** 2), 1e-300)


def judge(kind, xl, x, yl, y, b=None, shift=False):
    """這條線的數字和軸上寫的合不合：(結果, 說明)；結果 = "ok"、"bad"、"skip"（這個量這裡不會算）。"""
    X, Y = label(xl), label(yl)
    if "（減掉背景）" in Y["extra"] or " − 背景" in Y["extra"]:
        return "skip", "減過背景"
    ux, uy = unit_si(X["unit"]), unit_si(Y["unit"])
    if ux is None or uy is None:
        return "bad", f"單位看不懂：{X['text']} / {Y['text']}"
    got = expected(kind, X["name"], np.asarray(x, float) * ux[0], Y["name"], b)
    if got is None:
        return "skip", f"{X['name']} / {Y['name']}"
    want, dim = got
    if dim != uy[1]:
        return "bad", f"{Y['text']}：單位和名稱對不上"
    y, shift = np.asarray(y, float), shift or " + shift" in Y["extra"]
    if Y["log"]:                                              # 取不了 log 的格子（負的、0）是最低的顏色：不比
        y = np.where(y > np.nanmin(y) + 1e-9, y, np.nan)
        want = np.where((want > 0) | (order_of(Y["name"])[2] == 0), np.abs(want), np.nan)
        if shift:                                             # 往上移的是 log 之後的：比 log
            r = ratio(y + np.log10(uy[0]), np.log10(np.where(want > 0, want, np.nan)), True)
        else:
            r = ratio(10 ** y * uy[0], want, False)
    else:
        r = ratio(y * uy[0], np.abs(want) if Y["abs"] else want, shift)
    if r is None:
        return "skip", "點太少"
    ok = abs(r[0] - 1) <= 0.04 and r[1] >= 0.97
    return ("ok" if ok else "bad"), f"{X['text']} → {Y['text']}：是該有的 {r[0]:.4g} 倍、形狀 {r[1]:.3f}"


def _maps(ax):
    """這張子圖的色圖：[(x 格點, y 格點, 數值, 色條名稱)]。"""
    out = []
    for im in list(ax.images) + [c for c in ax.collections if hasattr(c, "get_coordinates")]:
        cb = getattr(im, "colorbar", None)
        Z = np.ma.filled(np.ma.asarray(im.get_array(), float), np.nan)
        if cb is None or Z.ndim != 2:
            continue
        if hasattr(im, "get_coordinates"):
            C = im.get_coordinates()
            x, y = (0.25 * (C[:-1, :-1, k] + C[1:, :-1, k] + C[:-1, 1:, k] + C[1:, 1:, k]) for k in (0, 1))
        else:
            x0, x1, y0, y1 = im.get_extent()
            ny, nx = Z.shape
            x, y = np.meshgrid(x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx, y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny)
            y = y[::-1] if im.origin == "upper" else y
        out.append((x, y, Z, cb.ax.get_ylabel()))
    return out


NO_UNIT = re.compile(r"log|norm|R₀ / R_N|次數|run|x / W|振幅|脊線高度|^第|^ν|^η")
NESTED = re.compile(r"d\(d[²³]?|/d[A-Zθ][^ /(]*/d|dd[A-Z]")


def words(fig):
    """名稱本身的問題：[說明]。微分疊著寫、沒有名稱、沒有單位、單位沒換（數字幾萬、零點零零零幾）。"""
    from .core.measurement import plain
    from .gui import kinkmark as KM
    bad = []
    axes = [ax for ax in fig.axes if ax.get_visible() and ax.axison and not hasattr(ax, "_colorbar") and getattr(ax, "name", "") != "3d"]
    for ax in axes:
        if not (ax.lines or ax.images or ax.collections) or getattr(ax, "lta_inset", False):
            continue
        for w, t in (("橫軸", KM._xlabel(ax, fig)), ("縱軸", KM._ylabel(ax, fig, axes))):
            t = plain(t).strip()
            if not t:
                bad.append(f"{w}沒有名稱")
            elif NESTED.search(t):
                bad.append(f"微分疊著寫：{t}")
            elif not re.search(r"\([^()]+\)", t) and not NO_UNIT.search(t):
                bad.append(f"沒有單位：{t}")
            lim, scale = (ax.get_xlim(), ax.get_xscale()) if w == "橫軸" else (ax.get_ylim(), ax.get_yscale())
            big = max(abs(float(v)) for v in lim)
            if scale == "linear" and "norm" not in t and re.search(r"\([^()]+\)", t) and (big >= 1e5 or 0 < big < 1e-3):
                bad.append(f"單位沒換：{t}　範圍 {lim[0]:.3g} ~ {lim[1]:.3g}")
    return bad


def pipes(full=False):
    """(名稱, 步驟, 資料裡要不要有 lock-in, 允不允許差一個常數)。"""
    from .core import pipeline as PL
    st = PL.new_step
    d, up = st("deriv"), dict(st("offset"), how=PL.PLATEAU)
    out = [("原始", [], 0, 0), ("微分", [d], 0, 0), ("減平均、對齊、微分", [st("submean"), up, d], 0, 1), ("微分、log", [d, st("log")], 0, 0),
           ("lock-in", [st("lockin")], 1, 0), ("lock-in、微分", [st("lockin"), d], 1, 0)]
    if full:
        out += [("平滑", [st("smooth")], 0, 0), ("減平均", [st("submean")], 0, 1), ("對齊平台", [up], 0, 1), ("二次微分", [d, d], 0, 0), ("log", [st("log")], 0, 0),
                ("|y|", [st("abs")], 0, 0), ("正規化", [st("norm")], 0, 0)]
    return out


def nameless(fig, items):
    """圖例寫的是某一筆的條件（「2.4 K」「By −0.5 mT」），卻沒寫是哪一筆 run 的那幾項
    （v2.174.0，使用者 2026-12-27「label 也要標記哪一 run，最後回來找資料才會迅速」）。"""
    from .core.runfilter import tell_apart
    if len(items) < 2:
        return []
    say = {w for t in tell_apart([it.info for it in items]).values() for w in t.split("、") if w and not re.fullmatch(r"[IV] [<>] 0", w)}
    ids = [re.compile(rf"(?<!\d){int(it.run_id)}(?!\d)") for it in items]
    out = []
    for leg in [ax.get_legend() for ax in fig.axes if ax.get_visible()] + list(fig.legends):
        for t in leg.get_texts() if leg is not None else ():
            s = t.get_text()
            if s.split("　")[-1].startswith(tuple(say)) and not any(r.search(s) for r in ids):
                out.append(s)
    return out


def untold(fig):
    """圖上有一段一段的淡色、空心點，圖例、標題、旁邊的字卻都沒有寫是什麼 → [(哪一張, 空心／淡, 幾點)]
    （v2.216.0，使用者 2026-12-31：「為何數據點部分是淺色的」）。單獨一、兩個記號（讀到的 Ic、箭頭）不算。"""
    from matplotlib.colors import to_rgba
    axes = [ax for ax in fig.axes if ax.get_visible()]
    texts = [t.get_text() for ax in axes for t in [ax.title, *ax.texts, *(ax.get_legend().get_texts() if ax.get_legend() else ())]]
    said, out = " ".join(texts), []

    def look(ln):
        face = ln.get_markerfacecolor()
        rgba = (0, 0, 0, 0) if isinstance(face, str) and face == "none" else to_rgba(face)
        dots = ln.get_marker() not in ("None", None, "", " ", "x", "+", "|", "_", ".", ",", "^", "v")
        return "空心" if dots and (rgba[3] < 0.05 or min(rgba[:3]) > 0.97) else "淡" if (ln.get_alpha() or 1) < 0.5 else ""
    for ax in axes:
        named = {look(ln) for ln in ax.lines if ln.get_label() in texts}
        for ln in ax.lines:
            x, y, how = np.asarray(ln.get_xdata()), np.asarray(ln.get_ydata()), look(ln)
            if not how or how in named or not ln.get_visible() or ln.get_label() in texts or x.shape != y.shape or x.dtype.kind not in "fiu" or y.dtype.kind not in "fiu":
                continue
            n = int((np.isfinite(x) & np.isfinite(y)).sum())
            if n >= 3 and how not in said and not (how == "淡" and "細線" in said):
                out.append((ax.get_title() or ax.get_ylabel(), how, n))
    return out


_UNIT = r"(?:[μumknpfMGT]?(?:A|V|Ω|T|K|W|Hz|S|m|s|F|eV)(?![A-Za-z])|°|%|條|點|倍|秒|分|度|個|×|、|）|\)|（[^）]*\()"      # 「、」：好幾個數字共用最後面那個單位；「（dV/dI (Ω)）」：單位寫在後面的括號裡
LEAK = re.compile(r"(?<![A-Za-z_])(?:nan|inf|None)(?![A-Za-z_])")                       # 沒有的數字要寫「—」或說沒有
BARE = re.compile(r"(?:~|@(?: [^\s=@]{1,8} =)?)\s*(?=([+\-−]?\d[\d.]*(?:e[+\-]?\d+)?))\1(?!\s*" + _UNIT + ")")


def raw_text(text):
    """文字結果裡不該出現的寫法（v2.218.0）→ 那幾行：LaTeX 原始碼（V$_\\mathrm{TG7}$）、nan、「A ~ B」「@ 位置」後面沒有單位。"""
    return [ln.strip() for ln in str(text).split("\n") if "$" in ln or "\\mathrm" in ln or LEAK.search(ln) or BARE.search(ln)]


def pale_words(fig, need=3.0):
    """白底的圖上看不清楚的字（軸的名字、刻度、標題、圖例、寫在圖裡的）→ [(對比, 字)…]（v2.218.0：軸的字跟著曲線的顏色，黃色只有 1.3：1）。
    色圖上的字（底下是顏色，不是白的）、有自己底色的框不算。"""
    from matplotlib.colors import to_hex
    from matplotlib.text import Text
    from .gui.colors import contrast, luminance
    page, out = to_hex(fig.get_facecolor()), []
    for ax in fig.axes:
        if not ax.get_visible() or luminance(page) < 0.5:
            continue
        on_map = bool(ax.images) or any(getattr(c, "get_array", lambda: None)() is not None for c in ax.collections)
        inside = {id(t) for t in ax.texts}
        for t in ax.findobj(Text):
            if not t.get_visible() or not t.get_text().strip() or t.get_bbox_patch() is not None or (on_map and id(t) in inside):
                continue
            k = contrast(to_hex(t.get_color()), page)
            if k < need:
                out.append((round(k, 1), t.get_text()[:24]))
    return out


def clipped(fig, share=0.02):
    """圖上有沒有曲線被縱軸的範圍切掉（使用者 2026-12-27：「好像有東西被蓋住 看不到完整分析數據」）→ [哪一張、哪一條、切掉幾成]。
    只看落在橫軸範圍裡的點；使用者自己縮放、手動填範圍的不會走到這裡。"""
    out = []
    for ax in fig.axes:
        if not ax.get_visible() or getattr(ax, "name", "") == "3d":
            continue
        (x0, x1), (y0, y1) = sorted(ax.get_xlim()), sorted(ax.get_ylim())
        slack = 1e-6 * (y1 - y0)
        for ln in ax.lines:
            if ln.get_transform() != ax.transData or not ln.get_visible():      # 參考線（axvline 這類）用的是別的座標
                continue
            try:
                x, y = np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)
            except (TypeError, ValueError):
                continue
            if x.shape != y.shape:
                continue
            ok = np.isfinite(x) & np.isfinite(y) & (x >= x0) & (x <= x1)
            if ax.get_yscale() == "log":
                ok &= y > 0
            if ok.sum() < 3:
                continue
            gone = float(((y[ok] < y0 - slack) | (y[ok] > y1 + slack)).mean())
            if gone > share:
                out.append(f"「{ax.get_title() or ax.get_ylabel()}」的 {ln.get_label()} 有 {gone:.0%} 在範圍外")
    return out


SETS = {"1D": [("t_iv", "I", 0), ("t_vi", "V", 0), ("t_lock", "I", 1), ("t_lockonly", "I", 1), ("fet", "", 0), ("tlm", "", 0)],
        "2D": [("t_map", "I", 0), ("t_maplock", "I", 1), ("t_maplockonly", "I", 1), ("gate", "", 0), ("vmap", "", 0), ("dual", "", 0)]}      # "" = 只看名稱


def run(db, runs, full=False, only=""):
    """回傳 dict(n={功能: 比過幾條}, bad=[(功能／資料／處理, 說明)], skip=Counter, s=秒)。"""
    from matplotlib.figure import Figure
    from .core import logorder as LO, registry as RG
    from .core.runfilter import labels
    from .gui import kinkmark as KM
    from .selftest import overrides
    n, bad, skip, t0 = collections.Counter(), [], collections.Counter(), time.time()
    keep = list(RG.PREFERRED_MEASURED)
    try:
        for cat, lst in RG.load_analyses().items():
            for a in [a for a in lst if only in a.name]:
                for key, kind, li in SETS[cat]:
                    RG.PREFERRED_MEASURED[:] = ["meas_voltage_Lockin1"] if li else []
                    ids = runs[key] if a.multi else runs[key][:1]
                    if not a.accepts(db.info(ids[0])):
                        continue
                    for pn, steps, need, shift in pipes(full):
                        if bool(need) != bool(li):                    # lock-in 的資料一定先 ÷ 交流激發
                            continue
                        where = f"{a.name}／{key.replace('t_', '')}／{pn}"
                        named = labels([db.info(r) for r in ids])
                        items = [RG.Item(db.load(r), named[r], f"C{k}", steps=steps) for k, r in enumerate(ids)]
                        fig = Figure(figsize=(11, 6.5))
                        p = RG.defaults_for(a, items)
                        p.update({k: v for k, v in overrides(a).items() if k in p})
                        p, _k = LO.apply(a, items, p)
                        try:
                            if a.compute is not None:
                                p = dict(p, _data=a.compute(items, dict(p), lambda *x: None))
                            a.func(fig, items, p)
                        except ValueError as e:                       # 這組假資料這個功能本來就畫不出來（例如要看得到週期）
                            skip[f"{a.name}：{str(e)[:40]}"] += 1
                            continue
                        bad += [(where, t) for t in words(fig)] + [(where, "被切掉：" + t) for t in clipped(fig)] + [(where, "圖例沒寫是哪一筆 run：" + t) for t in nameless(fig, items)]
                        if not kind:
                            continue

                        def see(*k, **kw):
                            got, why = judge(kind, *k, shift=bool(shift), **kw)
                            if got == "skip":
                                skip[why] += 1
                                return
                            n[a.name] += 1
                            if got == "bad":
                                bad.append((where, why))
                        for ax in fig.axes:
                            if not ax.get_visible() or not ax.axison and getattr(ax, "name", "") != "3d" or hasattr(ax, "_colorbar"):
                                continue
                            if getattr(ax, "name", "") == "3d":
                                for ln in ax.lines[:3]:
                                    x3, y3, z3 = (np.asarray(q, float) for q in ln._verts3d)
                                    if len(x3) > 50:
                                        see(ax.get_xlabel(), x3, ax.get_zlabel(), z3, b=float(np.nanmean(y3)) * unit_si(label(ax.get_ylabel())["unit"])[0])
                                continue
                            for x, y, Z, zl in _maps(ax):
                                XL = label(ax.get_xlabel())
                                if XL["name"].startswith("B") and label(ax.get_ylabel())["name"] in ("I", "V"):
                                    j = x.shape[1] // 3
                                    see(ax.get_ylabel(), y[:, j], zl, Z[:, j], b=float(np.nanmean(x[:, j])) * unit_si(XL["unit"])[0])
                            xl, yl = KM._xlabel(ax, fig), ax.get_ylabel()
                            if cat == "1D":
                                for ln in KM.match(ax, items).values():
                                    see(xl, ln.get_xdata(), yl, ln.get_ydata())
                            elif getattr(ax, "_lta_cutpanel", False):
                                for ln in KM.data_lines(ax)[:1]:
                                    see(xl, ln.get_xdata(), yl, ln.get_ydata(), b=float(str(ln.get_label())) * 1e-3)
    finally:
        RG.PREFERRED_MEASURED[:] = keep
    return dict(n=n, bad=bad, skip=skip, s=time.time() - t0)


def report(full=True, only=""):
    """指令 python -m lta axes：自己做假資料、比完印出來。回傳有幾個不對。"""
    import os
    from .core import tmpfiles as TMP
    from .core.db import QDB
    from .selftest import make_db
    d = TMP.mkdtemp("lta_axes_")
    try:
        path = os.path.join(d, "a.db")
        runs = make_db(path, extra=make)
        got = run(QDB(path), runs, full, only)
    finally:
        TMP.remove(d)
    print(f"比過 {sum(got['n'].values())} 條線／色圖、{len(got['n'])} 個功能（{got['s']:.0f} 秒）")
    for name, k in got["n"].most_common():
        print(f"  {k:4d}  {name}")
    print(f"不對的：{len(got['bad'])}")
    for w, t in got["bad"][:60]:
        print(f"  ✗ {w}：{t}")
    print("沒有比（這裡不會算那個量）：" + "、".join(f"{k} ×{v}" for k, v in got["skip"].most_common(20)))
    return len(got["bad"])
