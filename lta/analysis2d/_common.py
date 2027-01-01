"""2D 分析共用工具：讀色圖資料、平移原點（B0）、色階、可點擊切線的色圖。

2D 資料一律是 Map2D：slow（慢軸，例如磁場、閘極）× fast（快軸，例如電流）→ z（量測值）。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

from dataclasses import dataclass

import time

import numpy as np
from matplotlib import colormaps

from ..core import gapless as GL
from ..core import hues as HU
from ..core.common import word_ink
from ..core.measurement import at as at_label, is_field, plain, si_scale, tex_safe

CMAPS = ["magma", "inferno", "viridis", "plasma", "cividis", "hot", "RdBu_r", "coolwarm", "gray"]
RANGES = ["自動", "全範圍", "手動", "1–99 %（v2.203 以前的自動）"]


def cmap_param(default="magma", **kw):
    """「色盤」參數（v2.205.0：以前 13 頁各記各的）：換了一頁，其他頁一起換。有正有負的圖（預設紅藍、白色 = 0）自己一組，不會被換成單向的。"""
    from ..core.colornorm import TWO_SIDED
    from ..core.registry import P
    two = default in TWO_SIDED
    return P("cmap", "色盤", default, CMAPS, shared="cmap 有正有負" if two else "cmap", **dict(dict(
        tip="換了之後，別的色圖頁面也一起換" + ("（只換有正有負、中間白色 = 0 的那幾頁）" if two else "（有正有負的紅藍色圖不會跟著換）")), **kw))


# ---------------------------------------------------------------------------
# 計算核心（批次分析 batch/jobs/field.py 也用這些）
# ---------------------------------------------------------------------------
def switching_current(I_row, V_row, threshold_V):
    """從 I=0 往正方向走，|V − V(I≈0)| 第一次超過門檻前的電流。單位隨輸入。"""
    ok = np.isfinite(I_row) & np.isfinite(V_row)
    I_row, V_row = I_row[ok], V_row[ok]
    order = np.argsort(I_row, kind="stable")
    I_s, V_s = I_row[order], V_row[order]
    if not len(I_s):
        return np.nan
    V0 = V_s[np.argmin(np.abs(I_s))]
    pos = I_s >= 0
    I_p, V_p = I_s[pos], V_s[pos]
    sw = np.flatnonzero(np.abs(V_p - V0) > threshold_V)
    if len(sw) == 0:
        return np.nan
    return I_p[max(sw[0] - 1, 0)]


IC_THERMAL = "扣掉熱擾動（圓的轉折：RSJ＋溫度擬合）"             # v2.164.0（rounded.py）
IC_METHODS = ["電壓門檻 |V − V(0)|", "斜率變化最大（d²V/dI² 峰，不用門檻）", IC_THERMAL]
IC_WIN_TIP = ("比較切換點前後各幾點的平均斜率：1 = notebook 原本的 diff(slope)（最尖但最怕雜訊）；"
              "3–7 比較穩，切換不夠陡（圓滑）時用大一點")
IC_METHOD_TIP = ("電壓門檻：從 I = 0 往外走，|V − V(0)| 第一次超過門檻前的電流（訊號是 mV 等級時好用）。\n"
                 "斜率變化最大：每一列算 dV/dI，取 dV/dI 跳最多的地方（超導 → 有電阻），不用設門檻，"
                 "μV / nA 等級的小訊號、或每一列的背景電壓不一樣時比較穩。\n"
                 "扣掉熱擾動：溫度讓轉折變圓時，門檻找到的是「剛離開零電壓」的電流，比沒有熱擾動時的 Ic 小。"
                 "這個方法用 RSJ＋溫度的模型擬合整張圖，得到沒有熱擾動時的 Ic；模型對不上就照電壓門檻，並寫出來。")


def is_slope_method(method):
    return str(method or "").startswith("斜率")


BG_SUB_LABEL = "扣掉背景 V = R·I 再用門檻判斷（超導段有電阻時）"
BG_SUB_TIP = ("每一列（每個方向）用低電流（0 ~ ¼ 個切換電流）的 V–I 斜率當背景電阻 R，扣掉 R·I 之後超導段 ≈ 平的，"
              "門檻就只會在真正切換的地方被超過。")
BG_HIDE_TIP = ("\n覺得不準：取消勾選就回到原本的判斷。不想再看到這個選項：在選項上按右鍵 →「隱藏這個選項」"
               "（所有分析頁一起隱藏、當作不扣；參數區最下面可以再恢復）。")


IC_EDGE_M = "描邊（往兩邊追、不超導的不畫；和「描出 Ic 邊界」同一套設定）"
IC_TRACE_M = "描出隨磁場變的那條（不理一直不動的橫線；和「描出隨磁場變的 Ic」同一套設定）"      # v2.167.0（ic_trace.map_ic）
IC_MAP_METHODS = (IC_EDGE_M, IC_TRACE_M)      # 要看整張圖才找得到的（不是一條一條找）
IC_ALL = IC_METHODS + list(IC_MAP_METHODS)
IC_SECTION = "切換電流怎麼找"      # v2.67.0：Ic vs B、多筆 Ic(B) 疊圖、J(x) 用同一套（shared，改一頁其他頁跟著改）


def uses_threshold(method):
    """這個判斷方式有沒有用到電壓門檻（描邊、描線、斜率法不用）。"""
    return not is_slope_method(method) and method not in IC_MAP_METHODS


TRACE_TIP = ("\n描出隨磁場變的那條：圖上有一直不動的橫線（引線、接點自己的轉變）時用，不會描到橫線上；"
             "設定在「描線（怎麼找）」那一區，手動移過、排除過的點也算")


def ic_find_params(default_method=None, edge=True, thr_old=(), tip_bg=""):
    """「切換電流怎麼找」：判斷方式、門檻、斜率法的點數 / 平滑、扣背景；所有找 Ic 的頁共用同一個值（shared）。
    edge=True：多「描邊」（和「描出 Ic 邊界」同一套）、「描出隨磁場變的那條」（和「描出隨磁場變的 Ic」同一套），參數另外放。thr_old：門檻以前的 key（例如 J(x) 的 df_thr）。"""
    from ..core.registry import P
    ch = IC_METHODS + [IC_TRACE_M] if edge == "trace" else IC_ALL if edge else IC_METHODS       # "trace"：沒有描邊、有描線（正負對折 2D，v2.204.0）
    tip = IC_METHOD_TIP + ("\n描邊：從 B₀ 往兩邊一列一列追 dV/dI 的峰，不超導的尾巴不畫、突出的點拿掉；"
                           "設定在「描邊（Ic 邊界怎麼找）」那一區，和「描出 Ic 邊界」同一套" if edge is True else "") + (TRACE_TIP if edge else "") + \
        "\n這一區所有找 Ic 的頁共用（Ic vs B、多筆 Ic(B) 疊圖、J(x)）：改一頁，其他頁跟著改"
    slope = lambda p: is_slope_method(p.get("ic_method"))      # noqa: E731
    return [
        P("ic_method", "切換電流怎麼判斷", default_method or IC_METHODS[0], ch, tip=tip, section=IC_SECTION,
          shared=True),
        P("thr", "切換門檻 |V − V(0)|（mV，0 = 自動）", 0.0, section=IC_SECTION, shared=True,
          old_keys=tuple(thr_old), active=lambda p: uses_threshold(p.get("ic_method")), needs="判斷方式選「電壓門檻」",
          tip="電壓離開 V(0) 超過這個值就算切換。0 = 自動：雜訊的 5 倍，或正常態電壓的 5 %，取大的；超導段有共同的背景電阻會先扣掉。"
              "用了多少寫在文字結果；想自己定就填數字，或在門檻檢查那張圖拖曳虛線"),
        P("ic_win", "斜率法：前後各比較幾點的平均斜率（1 = notebook 原本做法）", 5, section=IC_SECTION, shared=True,
          active=slope, needs="判斷方式選「斜率變化最大」", tip=IC_WIN_TIP),
        P("ic_smooth", "斜率法：先平滑 V（點數，0 = 不平滑）", 0, raw=0, tag="平滑 V {v}", section=IC_SECTION, shared=True,
          active=slope, needs="判斷方式選「斜率變化最大」", tip="雜訊大、切換點亂跳時試 5–11；太大會把切換點抹平往後移"),
        bg_sub_param(tip=tip_bg, section=IC_SECTION, shared=True,
                     active=lambda p: uses_threshold(p.get("ic_method"))),
    ]


def bg_sub_param(b0=False, active=None, needs="判斷方式選「電壓門檻」", tip="", section=None, shared=False):
    """「扣掉背景 V = R·I」選項（每一頁都用同一個 key bg_sub，結果才會和 Ic vs B 頁一致）。
    b0=True：這一頁只有找 B₀ 時用到門檻（色圖、切線、疊圖），勾「以切換電流最大處為慢軸原點」才有作用。
    hideable：使用者右鍵隱藏後，所有頁都不顯示、計算時當作不扣。"""
    from ..core.registry import P
    if b0:
        return P("bg_sub", "找 B₀ 時扣掉背景 V = R·I（同 Ic vs B 頁）", False, raw=False, conditions=("field",),
                 hideable=True, section=B0_SECTION, active=lambda p: bool(p.get("shift")) and not str(p.get("x0", "") or "").strip(),
                 needs="上面勾了自動找 B₀、X 軸平移空白",
                 tip="找 B₀（切換電流最大處）用電壓門檻；超導段有電阻（背景電壓）時門檻會提早被超過，B₀ 會找偏。\n"
                     + BG_SUB_TIP + tip + BG_HIDE_TIP)
    return P("bg_sub", BG_SUB_LABEL, False, raw=False, tag="扣背景", hideable=True, section=section or BG_SECTION, shared=shared,
             active=active or (lambda p: uses_threshold(p.get("ic_method"))), needs=needs,
             tip=BG_SUB_TIP + tip + BG_HIDE_TIP)


def bg_compare_param():
    """「同時畫另一種 Ic（有扣 ↔ 沒扣背景）」：虛線疊在實線上，看扣背景改變了多少。"""
    from ..core.registry import P
    return P("bg_compare", "同時畫有扣 / 沒扣背景的 Ic（另一種用虛線）", False, hideable=True, hide_with="bg_sub",
             section=BG_SECTION,
             active=lambda p: uses_threshold(p.get("ic_method")), needs="判斷方式選「電壓門檻」",
             tip="實線 = 現在用的（勾了扣背景就是有扣），虛線 = 另一種；文字結果寫兩者差多少。"
                 "差很多的地方要小心：可能是背景擬合得不好（可以搭配「背景電阻 R(B)」看）")


def bg_R_param():
    """「背景電阻 R(B)」小圖：每一列低電流擬合的 R 對慢軸；跳動、離群的列標紅（那幾列扣背景不可靠）。"""
    from ..core.registry import P
    return P("bg_R", "畫背景電阻 R(B)（跳動、不可靠的列標紅）", False, hideable=True, section=BG_SECTION,
             tip="每一列（正、負方向各一條）低電流 0 ~ ¼ 個切換電流的 V–I 斜率 R，對慢軸畫在 Ic 圖下面。"
                 "R 突然跳動、或和其他列差很多（例如 Ic 很小、低電流那段已經碰到切換）的列標紅 ×，"
                 "勾了扣背景時右上的 Ic 也會在那幾列畫紅圈：那幾列扣背景不可靠")


def compare_lines(ax, x, ys, colors, label_alt, scale=1.0, offsets=None):
    """虛線畫另一種 Ic（和實線同顏色、同平移）。x：共用的慢軸或每條一個（list）；ys：[(主要, 另一種), …]（SI）。
    回傳 (|差| 平均, 差最大的那個差, 那個位置, 虛線們)；差 = 另一種 − 主要（SI）。"""
    diffs, handles = [], []
    for n, (y_main, y_alt) in enumerate(ys):
        xn = np.asarray(x[n] if isinstance(x, list) else x, float)
        off = 0.0 if offsets is None else offsets[n]
        h, = ax.plot(xn, np.asarray(y_alt, float) / scale + off, "--", lw=1.0, alpha=0.8, color=colors[n],
                     gid="nohover")
        handles.append(h)
        diffs.append((xn, np.asarray(y_alt, float) - np.asarray(y_main, float)))
    if label_alt:
        ax.plot([], [], "--", lw=1.0, color="0.35", label=label_alt)     # 圖例只放一條灰色虛線（每條顏色同實線）
    allx = np.concatenate([a for a, _d in diffs]) if diffs else np.array([])
    alld = np.concatenate([d for _a, d in diffs]) if diffs else np.array([])
    ok = np.isfinite(alld)
    if not ok.any():
        return np.nan, np.nan, np.nan, handles
    k = int(np.argmax(np.abs(np.where(ok, alld, 0))))
    return float(np.mean(np.abs(alld[ok]))), float(alld[k]), float(allx[k]), handles


def bg_on(p):
    """這次計算要不要扣背景（使用者隱藏了選項就一律不扣）。"""
    from ..core.registry import HIDDEN_PARAMS
    return bool(p.get("bg_sub")) and "bg_sub" not in HIDDEN_PARAMS


def slope_change_current(I_row, V_row, smooth=0, mode="increase", window=None, min_snr=0.0):
    """不用門檻的切換電流：只看 I > 0，dV/dI 變化最大（d²V/dI² 最大）的位置。
    · 同一個電流值有好幾點（來回掃、0 附近四捨五入）先平均，避免 dI = 0
    · smooth ≥ 3：先對 V 做 Savitzky–Golay 平滑（點數）
    · window：比較「後面 w 點的平均斜率 − 前面 w 點的平均斜率」（w = 1 就是 notebook 的 diff(slope)；
      預設 5，雜訊大、切換不夠陡時不會被單一點的斜率尖峰騙走；點太少時自動縮小）
    · mode="increase"：找 dV/dI 增加最多的點（超導 → 有電阻）；都沒有增加時改用 |變化| 最大
    · min_snr：斜率的跳躍小於雜訊（MAD 估計）的這麼多倍時當作沒有切換 → NaN；預設 0 = 不檢查（和 notebook 一樣一定給一個點）
    負方向：slope_change_current(−I, −V)。單位隨輸入。"""
    I_row = np.asarray(I_row, float)
    V_row = np.asarray(V_row, float)
    ok = np.isfinite(I_row) & np.isfinite(V_row) & (I_row > 0)
    if ok.sum() < 4:
        return np.nan
    Iu, inv = np.unique(I_row[ok], return_inverse=True)
    if len(Iu) < 4:
        return np.nan
    Vu = np.bincount(inv, weights=V_row[ok]) / np.bincount(inv)
    w = int(smooth or 0)
    if w >= 3 and len(Vu) > w + 2:
        from scipy.signal import savgol_filter
        w += (w % 2 == 0)
        Vu = savgol_filter(Vu, w, 2)
    slope = np.diff(Vu) / np.diff(Iu)
    n = len(slope)
    if n < 2 or not np.isfinite(slope).all():
        return np.nan
    win = int(window) if window else 5
    win = max(1, min(win, n // 8 if n >= 16 else 1))
    cs = np.concatenate([[0.0], np.cumsum(slope)])
    k = np.arange(n - 1)                       # 切換點在 Iu[k + 1]：前面 slope[k−w+1 … k]，後面 slope[k+1 … k+w]
    a0 = np.maximum(k + 1 - win, 0)
    b1 = np.minimum(k + 1 + win, n)
    before = (cs[k + 1] - cs[a0]) / (k + 1 - a0)
    after = (cs[b1] - cs[k + 1]) / (b1 - k - 1)
    c = after - before
    if mode == "increase" and np.nanmax(c) > 0:
        idx = int(np.nanargmax(c))
    else:
        idx = int(np.nanargmax(np.abs(c)))
    if min_snr and n >= 8:
        d = np.diff(slope)
        # V 的白雜訊 σ：diff(slope) 的 sd = √6·σ/dI；跳躍量 c 的 sd = √6·σ/(w·dI)
        sd_d = 1.4826 * np.median(np.abs(d - np.median(d)))
        if sd_d > 0 and abs(c[idx]) < min_snr * sd_d / win:
            return np.nan
    return float(Iu[idx + 1])


def peak_current(I_row, D_row, smooth=0):
    """量測值已經是 dV/dI（lock-in）：I > 0 裡 dV/dI 最大的位置就是切換電流。"""
    I_row = np.asarray(I_row, float)
    D_row = np.asarray(D_row, float)
    ok = np.isfinite(I_row) & np.isfinite(D_row) & (I_row > 0)
    if ok.sum() < 3:
        return np.nan
    Iu, inv = np.unique(I_row[ok], return_inverse=True)
    Du = np.bincount(inv, weights=D_row[ok]) / np.bincount(inv)
    w = int(smooth or 0)
    if w >= 3 and len(Du) > w + 2:
        from scipy.signal import savgol_filter
        w += (w % 2 == 0)
        Du = savgol_filter(Du, w, 2)
    return float(Iu[int(np.nanargmax(Du))])


def background_fit(I_row, V_row, smooth=0, window=None):
    """一列低電流（0 ~ ¼ 個真正的切換電流，切換電流用斜率法找）的 V–I 直線：超導段的背景電阻。
    回傳 (R [V/A], 截距 [V], 斜率法的切換電流) 或 None（點太少）。負向：background_fit(−I, −V)。"""
    I_row = np.asarray(I_row, float)
    V_row = np.asarray(V_row, float)
    ok = np.isfinite(I_row) & np.isfinite(V_row) & (I_row >= 0)
    if ok.sum() < 6:
        return None
    imax = float(np.nanmax(I_row[ok]))
    ic_true = slope_change_current(I_row, V_row, smooth, window=window)
    if np.isfinite(ic_true) and ic_true > 0:
        sel = ok & (I_row <= 0.25 * ic_true)
        if sel.sum() < 4:                       # Ic 很小（干涉的旁瓣、極小值附近）：用切換前的全部點，不要跨過切換
            sel = ok & (I_row < ic_true)
    else:
        sel = ok & (I_row <= 0.25 * imax)
        if sel.sum() < 4:
            sel = ok & (I_row <= 0.3 * imax)
    if sel.sum() < 3 or np.ptp(I_row[sel]) <= 0:
        return None
    R, c = np.polyfit(I_row[sel], V_row[sel], 1)
    return float(R), float(c), ic_true


def subtract_background(I_row, V_row, smooth=0, window=None):
    """V − R·I（R = 低電流的背景斜率）：超導段有電阻時，扣掉之後超導段 ≈ 平的，門檻法就能用。"""
    fit = background_fit(I_row, V_row, smooth, window)
    if fit is None:
        return np.asarray(V_row, float)
    return np.asarray(V_row, float) - fit[0] * np.asarray(I_row, float)


def background_rows(I, V, smooth=0, window=None):
    """每一列兩個方向的背景電阻 (Rp, Rn)（V/A，擬合失敗 = nan；有快取）。Rn 是 (−I, −V) 低電流的斜率。
    扣背景只要算一次：拖曳門檻、換門檻時不用每次重新擬合。"""
    I = np.asarray(I, float)
    V = np.asarray(V, float)

    def make():
        n = len(I)
        Rp, Rn = np.full(n, np.nan), np.full(n, np.nan)
        for k in range(n):
            f = background_fit(I[k], V[k], smooth, window)
            if f is not None:
                Rp[k] = f[0]
            f = background_fit(-I[k], -V[k], smooth, window)
            if f is not None:
                Rn[k] = f[0]
        return Rp, Rn
    try:
        key = ("bgrows", _fingerprint(I, V), int(smooth or 0), int(window or 0))
    except Exception:
        return make()
    a, b = _cached(key, make)
    return a.copy(), b.copy()


def background_jumps(S, R, Ic=None, threshold_V=5e-4, k=4.0, win=7):
    """背景電阻 R(B) 不可靠的列（那幾列扣背景不準）：
    · 跳動：和前後幾列的中位數差 > k 倍的穩健標準差（MAD）
    · 離群：和全部的中位數差超過 |中位數|（R 變兩倍以上或變號，例如 Ic 很小、低電流那段已經碰到切換）
    兩種都要「差 × Ic ≥ 門檻的 0.2 倍」（真的會改變門檻判斷）才算；其他列大多擬合成功時，擬合失敗的列
    （背景 × Ic 也夠大時）也算。
    R 隨 B 平滑、小幅變化不算。回傳 bool 陣列（和 S 同順序）。"""
    S = np.asarray(S, float)
    R = np.asarray(R, float)
    n = len(R)
    bad = np.zeros(n, bool)
    if n < 5:
        return bad
    o = np.argsort(S, kind="stable")
    Rs = R[o]
    ok = np.isfinite(Rs)
    if ok.sum() < 5:
        return bad
    h = max(1, int(win) // 2)
    with np.errstate(all="ignore"):
        med = np.array([np.nanmedian(Rs[max(0, i - h):i + h + 1]) if np.isfinite(Rs[max(0, i - h):i + h + 1]).any()
                        else np.nan for i in range(n)])
    resid = np.abs(Rs - med)
    sig = 1.4826 * float(np.nanmedian(resid[ok]))
    ic = np.full(n, np.nan) if Ic is None else np.asarray(Ic, float)[o]
    pos = np.isfinite(ic) & (ic > 0)
    ref = float(np.nanmedian(ic[pos])) if pos.any() else np.nan
    icr = np.where(pos, ic, ref)
    Rg = float(np.nanmedian(Rs[ok]))
    dev = np.abs(Rs - Rg)
    sig_g = 1.4826 * float(np.nanmedian(dev[ok]))
    jump = resid > k * max(sig, 1e-15)
    outl = (dev > abs(Rg)) & (dev > k * max(sig_g, 1e-15))
    size = np.where(jump, resid, 0.0) + np.where(outl & ~jump, dev, 0.0)
    matters = (size * icr >= 0.2 * threshold_V) if np.isfinite(ref) else np.ones(n, bool)
    b = ok & (jump | outl) & matters
    if ok.sum() >= 0.6 * n:                     # 擬合不出來（沒扣到）：背景大到會影響門檻判斷才算
        b |= ~ok & ((abs(Rg) * icr >= 0.2 * threshold_V) if np.isfinite(ref) else True)
    bad[o] = b
    return bad


def ic_of(I_row, V_row, method=None, threshold_V=5e-4, smooth=0, window=None, zorder=0, bg=False):
    """一列的正向切換電流（依方法）。負向：ic_of(−I, −V, …)。
    zorder=1：量測值是 lock-in 的 dV/dI → 不管方法，直接找 dV/dI 的峰（負向時呼叫端傳 (−I, D)）。
    bg=True（門檻法）：先扣掉低電流的背景 V = R·I 再判斷（超導段有電阻時）。"""
    if zorder == 1:
        return peak_current(I_row, V_row, smooth)
    if is_slope_method(method):
        return slope_change_current(I_row, V_row, smooth, window=window)
    if bg:
        V_row = subtract_background(I_row, V_row, smooth, window)
    return switching_current(I_row, V_row, threshold_V)


def ic_rows(I, V, method=None, threshold_V=5e-4, smooth=0, negative=True, window=None, zorder=0, bg=False):
    """每一列的 (Ic+, |Ic−|)（SI，有快取）。I, V：(N_slow, N_fast)。zorder=1：V 其實是 lock-in 的 dV/dI。
    bg=True：門檻法先扣掉每一列（每個方向）低電流的背景 V = R·I。"""
    sgn = 1.0 if zorder == 1 else -1.0                  # dV/dI 是偶函數：負向時不用變號

    def make():
        n = len(I)
        if bg and zorder != 1 and not is_slope_method(method):     # 扣背景：每列的 R 只擬合一次（有快取）
            Rp, Rn = background_rows(I, V, smooth, window)
            Rp, Rn = np.nan_to_num(Rp), np.nan_to_num(Rn)
            p = np.array([switching_current(I[k], V[k] - Rp[k] * I[k], threshold_V) for k in range(n)], float)
            m = (np.array([switching_current(-I[k], -V[k] + Rn[k] * I[k], threshold_V) for k in range(n)], float)
                 if negative else np.full(n, np.nan))
            return p, m
        p = np.array([ic_of(I[k], V[k], method, threshold_V, smooth, window, zorder, bg) for k in range(n)], float)
        m = (np.array([ic_of(-I[k], sgn * V[k], method, threshold_V, smooth, window, zorder, bg) for k in range(n)],
                      float) if negative else np.full(n, np.nan))
        return p, m
    try:
        key = ("icrows", _fingerprint(I, V), bool(is_slope_method(method)),
               0.0 if is_slope_method(method) else float(threshold_V), int(smooth or 0), bool(negative),
               int(window or 0), int(zorder or 0), bool(bg) and not is_slope_method(method))
    except Exception:
        return make()
    a, b = _cached(key, make)
    return a.copy(), b.copy()


def _is_switch(x, y, ic):
    """這一列（I > 0）在 ic 的前後真的是「電阻小 → 電阻大」嗎：前段斜率 + 誤差 < 後段斜率的一半（正常態、雜訊挑到的假點 → False）。"""
    if not np.isfinite(ic):
        return False
    ok = np.isfinite(x) & np.isfinite(y)
    out = []
    for m in (ok & (x > 0) & (x <= 0.8 * ic), ok & (x > ic)):
        if m.sum() < 4 or np.ptp(x[m]) <= 0:
            return False
        c, res, *_ = np.polyfit(x[m], y[m], 1, full=True)
        s = np.sqrt(float(res[0]) / max(m.sum() - 2, 1)) if len(res) else 0.0
        out.append((abs(float(c[0])), s / (np.std(x[m]) * np.sqrt(m.sum()))))
    (r0, e0), (r1, e1) = out
    return r0 + 2 * e0 < 0.5 * (r1 - 2 * e1)


def auto_slope(I, V, negative=True, smooth=0, window=None):
    """v2.134.0：電壓門檻一列都找不到（門檻比整張圖的電壓都大，例如 nA 的樣品只有幾十 μV）時，自動改用「斜率變化最大」。
    斜率法在沒有超導的資料上也一定會給一個點，所以只留前後真的有轉變的列；超導的列太少（< 3 列或 < 15 %）→ None（照舊寫找不到）。"""
    p, m = ic_rows(I, V, IC_METHODS[1], 0.0, smooth, negative, window)
    I, V = np.asarray(I, float), np.asarray(V, float)
    p = np.array([v if _is_switch(I[k], V[k], v) else np.nan for k, v in enumerate(p)], float)
    m = np.array([v if _is_switch(-I[k], -V[k], v) else np.nan for k, v in enumerate(m)], float)
    n = int((np.isfinite(p) | np.isfinite(m)).sum())
    return (p, m) if n >= max(3, 0.15 * len(p)) else None


def peak_center(S, Ic, I_row=None):
    """Ic 最大處的慢軸位置（Ic 差不到半個電流步階的點一起平均）。回傳 (位置, Ic 最大)。"""
    S = np.asarray(S, float)
    Ic = np.asarray(Ic, float)
    ok = np.isfinite(Ic) & np.isfinite(S)
    if not ok.any():
        raise ValueError("找不到切換電流")
    peak = float(np.nanmax(Ic[ok]))
    dI = np.nan
    if I_row is not None:
        steps = np.abs(np.diff(np.unique(np.asarray(I_row, float)[np.isfinite(I_row)])))
        dI = float(np.median(steps)) if len(steps) else np.nan
    top = ok & (Ic >= peak - 0.5 * dI) if np.isfinite(dI) else ok & (Ic >= peak)
    return float(S[top].mean()), peak


def near_T(a, b, tol=0.03):
    """同一個溫度：差 3 % 以內，或 5 mK 以內——稀釋冷凍機最低溫時溫度計自己就會差幾 mK，10.0 和 10.6 mK 不是兩個溫度（v2.168.0）。沒有記溫度的不擋。"""
    return a is None or b is None or abs(a - b) <= max(tol * max(a, b), 0.005)


def halves(m):
    """2D → {1: dict, -1: dict}：每個磁場的那一半，|I| 由小到大。out = 每條都是往外掃（0 → 最大）；idx = 原本是第幾條。
    蛇形掃（一條往外、一條往回）：有遲滯的只留往外掃的那幾條，snake = 往回的小多少（v2.208.0）。"""
    S, turned = np.nanmedian(m.slow.values, axis=1), getattr(m, "turned", None)
    out = {}
    for side in (1, -1):
        rows, bs, outs, ids, full = [], [], [], [], None
        for j, (b, x, y) in enumerate(zip(S, m.fast.values, m.z.values)):
            k = np.isfinite(x) & np.isfinite(y) & (side * x >= 0)
            if k.sum() < 8 or not np.isfinite(b) or np.ptp(x[k]) <= 0:
                continue
            u, v = np.abs(x[k]), y[k]
            full = np.sort(np.abs(x[np.isfinite(x) & (side * x >= 0)])) if full is None else full
            outs.append(bool(u[-1] > u[0]) != bool(turned is not None and turned[j]))
            o = np.argsort(u, kind="stable")
            rows.append((u[o], v[o]))
            bs.append(float(b))
            ids.append(j)
        if len(rows) >= 3:
            out[side] = dict(B=np.array(bs), rows=rows, out=np.mean(outs) > 0.5, idx=np.array(ids), full=full)
            if turned is not None and min(np.mean(outs), 1 - np.mean(outs)) > 0.2:
                from ..core.legs import snake
                h, out_ = out[side], np.array(outs, bool)
                h.update(out=True, snake=snake(h, ~out_))
                if h["snake"]:
                    h.update(B=h["B"][out_], idx=h["idx"][out_], rows=[r for r, k in zip(rows, out_) if k])
    return out


def fmt_current(A):
    """1.23e-7 → '123 nA'（自動單位）。"""
    if not np.isfinite(A):
        return "—"
    a = abs(A)
    for s, u in ((1e-3, "mA"), (1e-6, "μA"), (1e-9, "nA")):
        if a >= s:
            return f"{A / s:.4g} {u}"
    return f"{A / 1e-12:.4g} pA"


def current_unit(values):
    """顯示 Ic 用的 (除數, 單位)：依最大值挑 μA / nA …"""
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    mx = float(np.max(np.abs(v))) if v.size else 1e-6
    for s, u in ((1e-3, "mA"), (1e-6, "μA"), (1e-9, "nA")):
        if mx >= s:
            return s, u
    return 1e-12, "pA"


def find_B0(B, I, V, threshold_mV=0, search_mT=None, method=None, smooth=0, window=None, info=None, bg=False):
    """正向切換電流最大的慢軸位置。B, I, V 為 SI 的 (N_slow, N_fast) 陣列。
    method：IC_METHODS 之一（預設電壓門檻）。回傳 (B0 [SI], Ic_peak [A], 每列的 Ic)（有快取）。
    電壓門檻用不了時（訊號只有 μV、或超導那段就有背景電阻，|V| 到不了門檻 / 一開始就超過）自動改用斜率變化最大；
    info（dict）會填 "how"（"門檻" / "斜率" / "斜率（自動改用）"）與 "why"（為什麼改用）。"""
    slope = is_slope_method(method)
    try:
        key = ("b0", _fingerprint(B, I, V), 0.0 if slope else float(threshold_mV or 0),
               tuple(search_mT) if search_mT else None, slope, int(smooth or 0), int(window or 0),
               bool(bg) and not slope)
    except Exception:
        b0, ic, arr, how = _find_B0(B, I, V, threshold_mV, search_mT, method, smooth, window, bg)
        if info is not None:
            info.update(how)
        return b0, ic, arr
    b0, ic, arr, how = _cached(key, lambda: _find_B0(B, I, V, threshold_mV, search_mT, method, smooth, window, bg))
    if info is not None:
        info.update(how)
    return b0, ic, arr.copy()


def one_sided(B):
    """磁場只掃一邊（例如 0 → 1 mT、−2 → 0 mT、0.5 → 1.5 mT，不跨過 0）：切換電流對稱的中心 B₀ 找不出來
    （找到的只是掃描範圍邊上），就不要自動平移（使用者 2026-12-15：0~1 mT 的圖被平移了 45 μT，原點應該照量測的）。
    容許一點點雜訊：跨過 0 的那一邊不到整段的 2% 也算一邊。"""
    b = np.asarray(B, float).ravel()
    b = b[np.isfinite(b)]
    if b.size < 2:
        return True
    lo, hi = float(b.min()), float(b.max())
    span = hi - lo
    if span <= 0:
        return True
    tol = 0.02 * span
    return lo >= -tol or hi <= tol


SMALL_CROSS = 0.10          # 跨過 0 的那一邊不到整段的 10%：B₀ 可能不準（提醒）；介面「跨過 0 太少就提醒」可以改
B0_SECTION = "對準磁場中心 B₀"
BG_SECTION = "扣背景（超導段有電阻）"
SLOPE_SECTION = "斜率法"
FRAUN_SECTION = "Fraunhofer 擬合"
STACK_SECTION = "曲線間距"
STYLE_SECTION = "樣式、圖例"   # 參數面板裡同一類放一起（自動找 B₀、門檻、X 軸平移、虛線、提醒門檻）


def cross_frac(pct=None):
    """「跨過 0 太少就提醒（%）」→ 比例；空白、看不懂、超出 0–50% → 預設 SMALL_CROSS。"""
    try:
        v = float(pct)
    except (TypeError, ValueError):
        return SMALL_CROSS
    return v / 100.0 if 0 <= v <= 50 else SMALL_CROSS


def cross_param(**kw):
    """「跨過 0 太少就提醒」的門檻（所有功能共用同一個值），放在「對準磁場中心 B₀」那一區。"""
    from ..core.registry import P
    kw.setdefault("conditions", ("field",))
    kw.setdefault("active", lambda p: bool(p.get("shift")) and not str(p.get("x0", "") or "").strip())
    kw.setdefault("needs", "上面勾了自動找 B₀、X 軸平移空白")
    return P("cross_pct", "跨過 0 太少就提醒：短的那邊 < 掃場範圍的幾 %", 10, section=B0_SECTION, shared=True,
             tip="例如掃 −0.05 → 1 mT：跨過 0 的那邊只有整段的 5%，找到的 B₀ 可能不準，文字結果會提醒。"
                 "0 = 不提醒；所有功能共用這個值", **kw)


def small_cross(B, frac=None):
    """有跨過 0、但跨過去的那一邊很短（例如 −0.05 → 1 mT）：回傳 (短的那邊長度, 整段長度)；不是這種情況 → None。
    frac：門檻（整段的比例），None = SMALL_CROSS。"""
    frac = SMALL_CROSS if frac is None else frac
    if one_sided(B):
        return None
    b = np.asarray(B, float).ravel()
    b = b[np.isfinite(b)]
    lo, hi = float(b.min()), float(b.max())
    short = min(-lo, hi)
    span = hi - lo
    return (short, span) if span > 0 and short < frac * span else None


ORIGIN_MARK = "↔ 原點"


def at_text(v, axis):
    """切線在哪裡（圖例）：+0.5、-2；平移過、相減剩下的 8.9e-16 寫 0（v2.169.0）。"""
    top = float(np.nanmax(np.abs(np.asarray(axis, float)))) if np.size(axis) else 0.0
    return "0" if abs(v) <= 1e-9 * top else f"{v:+.4g}"


def origin_note(sym, origin, unit, who=""):
    """軸平移過之後，文字結果要寫的一行（使用者 2026-12-24：原本的原點、平移後的原點各是多少；收起來的說明列也看得到）。
    origin：新原點在原本軸上的位置（顯示單位）。沒有平移 → ""。"""
    if not origin or not np.isfinite(origin):
        return ""
    s, u = plain(sym), f" {unit}" if unit else ""
    return f"{ORIGIN_MARK}{who}：平移後的 0 = 原本的 {s} = {origin:+.4g}{u}；原本的 {s} = 0 現在在 {-origin:+.4g}{u}"


def before_label(v):
    """匯出的 CSV：平移之前那一欄的名稱。"""
    unit = v.s_label.rsplit("(", 1)[-1].rstrip(")") if "(" in v.s_label else ""
    return f"{plain(v.m.slow.sym)} before shift" + (f" ({unit})" if unit else "")


def shift_actions(v):
    """文字結果上面的一鍵按鈕：只掃一邊但想對準 → 把切換電流最大的位置填進「X 軸平移」；跨過 0 太少 → 不要平移。"""
    acts = []
    st = getattr(v, "shift_state", "")
    if st == "one_sided" and v.b0_suggest is not None:
        b = float(v.b0_suggest)
        unit = plain(v.s_label).rsplit("(", 1)[-1].rstrip(")") if "(" in v.s_label else ""
        acts.append((f"對準 B₀（X 軸平移填 {b:.4g} {unit}）",
                     lambda app, b=b: app.set_params({"x0": f"{b:.6g}"},
                                                     f"X 軸平移填 {b:.4g} {unit}（切換電流最大的位置；Ctrl+Z 復原）")))
    elif st == "small_cross":
        acts.append(("不要平移（照原始數據）",
                     lambda app: app.set_params({"shift": False}, "取消「以切換電流最大處為慢軸原點」（Ctrl+Z 復原）")))
    elif st == "manual" and getattr(v, "revert", ""):           # 按過「對準 B₀」（或自己填了平移）：一鍵清掉
        acts.append((v.revert, lambda app, t=v.revert: app.set_params(
            {"x0": ""}, ("清掉 X 軸平移，回到自動找 B₀" if "自動" in t else "清掉 X 軸平移，回到原始數據（沒有平移）")
            + "（Ctrl+Z 復原）")))
    return acts


def side_param():
    """掃描有正有負時畫哪一邊（v2.161.0：以前是「只用正偏壓」打勾；自動 = 看哪一邊隨慢軸有變化）。"""
    from ..core import sides as SD
    from ..core.registry import P
    return P("positive_only", "畫哪一邊（掃描的正 / 負）", SD.AUTO, SD.CHOICES, renamed=SD.RENAMED,
             tip="自動：負電流那半每一條都長一樣（沒有隨磁場、閘極變）→ 只畫正的，反過來也一樣；兩邊都有變化或分不清楚 → 兩邊都畫。"
                 "判斷的理由寫在文字結果，按「兩邊都畫」可以改回來")


def side_of(p, it, v):
    """→ (show："both"／"pos"／"neg", 文字結果的一行, 一鍵按鈕)。"""
    from ..core import sides as SD
    show, got = SD.choose(p.get("positive_only"), it, v.m)
    unit = v.f_label.rsplit("(", 1)[-1].rstrip(")") if "(" in v.f_label else ""
    text = SD.sentence(show, got, plain(v.m.fast.sym), plain(v.m.slow.sym), v.f_scale or 1.0, unit)
    acts = SD.buttons([it.run_id], show, got, plain(v.m.fast.sym))
    if str(p.get("positive_only")) == SD.BOTH:           # 選了兩邊，但這一筆只有一邊有變化：一鍵回到自動（不然之後每一筆都兩邊）
        side, _g = SD.choose(SD.AUTO, it, v.m)
        if side != "both":
            acts = [(f"只畫 {plain(v.m.fast.sym)} {'>' if side == 'pos' else '<'} 0（自動判斷）", lambda app: app.set_params(
                {"positive_only": SD.AUTO}, "回到自動判斷畫哪一邊（Ctrl+Z 復原）"))]
    return show, text, acts


def side_mask(F, Z, show):
    """不畫的那半變空的（色階也只看畫的那半）。"""
    return Z if show == "both" else np.where((F > 0) if show == "pos" else (F < 0), Z, np.nan)


def side_lim(ax, show, on_x=False):
    if show != "both":
        kw = {("left" if on_x else "bottom") if show == "pos" else ("right" if on_x else "top"): 0}
        ax.set_xlim(**kw) if on_x else ax.set_ylim(**kw)


def shift_status(v):
    """參數區「對準磁場中心 B₀」小標題右邊的狀態：自動 B₀ = …、手動 …、只掃一邊沒有平移、沒有平移。"""
    st = getattr(v, "shift_state", "")
    unit = plain(v.s_label).rsplit("(", 1)[-1].rstrip(")") if "(" in v.s_label else ""
    o = v.origin / v.s_scale if v.s_scale else 0.0
    if st == "manual":
        return f"手動：原點 {o:.4g} {unit}"
    if st in ("auto", "small_cross"):
        return f"自動：B₀ = {o:.4g} {unit}" + ("　⚠ 可能不準" if st == "small_cross" else "")
    if st == "one_sided":
        return "只掃一邊，沒有平移"
    return "沒有平移"


def b0_status(v):
    """Result.section_status 用：只有磁場資料才寫（閘極資料這一區沒有小標題）。"""
    m = getattr(v, "m", None)
    if m is None or not is_field(m.slow.name, m.slow.unit):
        return {}
    return {B0_SECTION: shift_status(v)}


def shift_tag(v):
    """圖上 run 編號旁邊的小字：只掃一邊、沒有平移時寫「原始數據，沒有平移」。"""
    return "（原始數據，沒有平移）" if getattr(v, "shift_state", "") == "one_sided" else ""


def threshold_unusable(I, V, Ic, threshold_V, bg=False):
    """電壓門檻法判斷不了的資料（回傳原因字串；可以用 → ""）：
    · 大部分的列都找不到 |V − V(0)| > 門檻（訊號只有 μV 等級）
    · 超導那段本身就有電阻：低電流的 V–I 斜率不小（背景電阻），門檻其實是被背景電壓「爬」過去的，不是切換"""
    I = np.asarray(I, float)
    V = np.asarray(V, float)
    n = len(Ic)
    found = np.isfinite(Ic)
    vmax = float(np.nanmax(np.abs(V - np.nanmedian(V[:, :1])))) if V.size else np.nan
    if found.sum() < max(3, 0.5 * n):
        return (f"電壓門檻 {threshold_V * 1e3:g} mV 在 {n - int(found.sum())}/{n} 列找不到切換"
                + (f"（|V| 最大只有 {vmax * 1e3:.3g} mV）" if np.isfinite(vmax) else ""))
    if bg:                                             # 已經扣掉背景了：只看找不找得到
        return ""
    # 背景電阻：每列 0 ~ 0.25·Ic 的斜率 × Ic 和門檻比（只看找得到的列，取中位數）
    ratios = []
    for k in np.flatnonzero(found)[:: max(1, int(found.sum()) // 40)]:
        x, y = I[k], V[k]
        ok = np.isfinite(x) & np.isfinite(y) & (x >= 0) & (x <= 0.25 * Ic[k])
        if ok.sum() >= 4 and np.ptp(x[ok]) > 0:
            r = np.polyfit(x[ok], y[ok], 1)[0]
            ratios.append(abs(r) * Ic[k] / threshold_V)
    if ratios and np.median(ratios) > 0.5:
        return ("超導那段就有背景電阻（低電流的 V–I 斜率 × Ic 已經是門檻的 "
                f"{np.median(ratios):.2g} 倍），門檻判斷的是背景電壓爬過去的位置，不是切換")
    return ""


def voltage_noise(V):
    """電壓的雜訊 σ（每一列相鄰兩點相減的 MAD，取各列的中位數；切換的那一跳只佔少數點，不影響）。"""
    V = np.asarray(V, float)
    out = []
    for row in V[:: max(1, len(V) // 60)]:
        q = np.diff(row[np.isfinite(row)])
        if len(q) >= 8:
            out.append(1.4826 * np.median(np.abs(q - np.median(q))) / np.sqrt(2))
    return float(np.median(out)) if out else np.nan


AUTO_K, AUTO_FRAC = 5.0, 0.05     # 自動門檻 = max(5σ, 正常態電壓的 5 %)：編的資料試過 3～6 %，5 % 最壞的情況最好


def _looks_ohmic(rows, thr, top):
    """整張都像一條直線（低電流就有和正常態差不多的電阻）：沒有超導，門檻找到的不是切換。"""
    lo, hi = [], []
    for x, y in rows:
        near = np.argsort(np.abs(x))[:max(6, int((np.abs(x) <= 0.25 * top).sum()))]
        far = np.abs(x) >= 0.6 * top
        if np.ptp(x[near]) > 0 and far.sum() >= 4:
            lo.append(abs(np.polyfit(x[near], y[near], 1)[0]))
            hi.append(np.median(np.abs(y[far]) / np.abs(x[far])))
    return bool(lo) and np.percentile(lo, 25) > 0.7 * np.median(hi)


def auto_threshold(I, V, background=True):
    """v2.163.0：電壓門檻照資料決定（以前固定 0.5 mV：正常態電壓只有 0.5～1 mV 的樣品，Ic 會差一倍以上）。
    → dict(thr [V], R=超導段共同的背景電阻 [Ω]（0 = 沒有）, noise=σ [V], vn=正常態的電壓 [V], by="noise"／"size")，算不出來 → None。
    背景：低電流斜率最小的那一群列（還在超導的）；扣完看不到切換的不扣（整張都是正常態，ohmic=True）。一張圖扣同一個 R，
    比每一列各自擬合穩（谷底那幾列的低電流段已經不超導了，各自擬合會扣錯）。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    if I.ndim != 2 or I.shape[1] < 12:
        return None

    def make():
        r = np.arange(0, len(I), max(1, len(I) // 150))
        top = float(np.nanmax(np.abs(I)))
        rows, d2 = [], []
        for k in r:
            ok = np.isfinite(I[k]) & np.isfinite(V[k])
            x, y = I[k][ok], V[k][ok]
            if len(x) >= 12 and top > 0:
                o = np.argsort(x, kind="stable")
                x, y = x[o], y[o]
                d2.append(np.median(np.abs(np.diff(y, 2))))
                rows.append((x, y - y[int(np.argmin(np.abs(x)))]))
        if len(rows) < 3:
            return None
        noise = 1.4826 * float(np.median(d2)) / np.sqrt(6)

        def level(R):
            """扣掉 R 之後：正常態（|I| 最大的兩成）的電壓、自動門檻。"""
            v = [np.median(np.abs((y - R * x)[np.abs(x) >= 0.8 * top])) for x, y in rows if (np.abs(x) >= 0.8 * top).any()]
            vn = float(np.median(v)) if v else 0.0
            return vn, max(AUTO_K * noise, AUTO_FRAC * vn)
        R = 0.0
        vn, thr = level(0.0)
        if background:
            lows, ses = [], []
            for x, y in rows:
                near = np.argsort(np.abs(x))[:max(6, int((np.abs(x) <= 0.1 * top).sum()))]
                if np.ptp(x[near]) > 0:
                    lows.append(np.polyfit(x[near], y[near], 1)[0])
                    ses.append(noise / (np.std(x[near]) * np.sqrt(len(near))))
            if len(lows) >= 3:
                lows, se = np.array(lows), float(np.median(ses))
                cut = np.percentile(lows, 10) + 3 * se + 0.02 * abs(np.percentile(lows, 10))
                R1 = float(np.median(lows[lows <= cut]))              # 斜率最小的那一群 = 還在超導的列
                if R1 > 0:
                    _v, t1 = level(R1)                                # 用找到的切換點把背景擬合準一點（低電流那幾點太少）
                    fits = []
                    for x, y in rows:
                        z = np.abs(y - R1 * x) > max(t1, AUTO_K * noise)
                        lim = float(np.min(np.abs(x[z]))) if z.any() else top
                        m = np.abs(x) <= 0.6 * lim
                        if m.sum() >= 6 and lim >= 0.15 * top:
                            fits.append(np.polyfit(x[m], y[m], 1)[0])
                    R1 = float(np.median(fits)) if len(fits) >= 3 else R1
                v1, t1 = level(R1)
                # 背景真的會影響門檻（掃到底時超過門檻的一半），而且扣完還看得到切換（不是整張都是正常態的直線）
                if R1 * top > 0.5 * thr and v1 >= 10 * noise:
                    R, vn, thr = R1, v1, t1
        if not thr > 0:
            return None
        by = "noise" if AUTO_K * noise > AUTO_FRAC * vn else "size"
        first = _first_step(rows, R, thr, noise)
        if first:
            thr, by = first, "step"
        return dict(thr=thr, R=R, noise=noise, vn=vn, by=by,
                    ohmic=bool(background and not R and _looks_ohmic(rows, thr, top)))
    try:
        return _cached(("autothr", _fingerprint(I, V), bool(background)), make)
    except Exception:
        return make()


def _first_step(rows, R, thr, noise):
    """v2.164.0：好幾個電壓台階的資料，第一個台階可能比「正常態電壓的 5 %」還低 → 會整個跳過。
    看每一條：從低門檻（8σ）到原本的門檻之間，是不是一離開零電壓就先跳到一個平台（圓的轉折是慢慢爬上去的，不算）。
    四成以上的列都這樣 → 門檻改成第一個台階高度的四成。回傳新的門檻或 None。"""
    low = 8 * noise
    if not 0 < low < 0.6 * thr:
        return None
    n, heights = 0, []
    for x, y in rows:
        z = np.abs(y - R * x)
        for sg in (1, -1):
            k = np.flatnonzero(sg * x > 0)
            if len(k) < 12:
                continue
            k = k[np.argsort(np.abs(x[k]), kind="stable")]
            a, u = np.abs(x[k]), z[k]
            hi = np.flatnonzero(u > thr)
            if not len(hi) or hi[0] < 6:
                continue
            n += 1
            lo = np.flatnonzero(u[:hi[0]] > low)
            lo = [i for i in lo if i + 1 < len(u) and u[i + 1] > low]            # 單獨一點跳過去的是雜訊
            if not lo or lo[0] < 4 or hi[0] - lo[0] < 3:
                continue
            i = int(lo[0])
            if u[i + 1] - u[i - 1] >= max(0.25 * thr, 1.2 * low):              # 兩點之內就跳上去（圓的轉折一點一點爬，跳不了這麼多）
                heights.append(float(np.median(u[i + 1:hi[0]])))
    return max(low, 0.4 * float(np.median(heights))) if n >= 3 and len(heights) >= 0.4 * n else None


def resolve_threshold(value, I, V, scale=1e-3, bg=False, default=5e-4):
    """參數的門檻（0、空白 = 自動）→ (門檻 [V], 拿去判斷的 V, 自動的結果或 None)。自動時順便扣掉共同的背景（勾了「扣背景」、或把它隱藏的不扣）。"""
    try:
        t = float(value or 0)
    except (TypeError, ValueError):
        t = 0.0
    if t > 0:
        return t * scale, V, None
    from ..core.registry import HIDDEN_PARAMS
    got = auto_threshold(I, V, background=not bg and "bg_sub" not in HIDDEN_PARAMS)
    if not got:
        return default, V, None
    return got["thr"], (np.asarray(V, float) - got["R"] * np.asarray(I, float) if got["R"] else V), got


ROUND_MIN = 1.1          # 「電壓到正常態的三成」的電流 ÷ Ic：跳躍式 1.02、沒有熱擾動的 RSJ 1.04；超過這個 = 轉折是圓的，Ic 會少算約一成


def is_rounded(I, V, Icp):
    """轉折是不是圓的（v2.164.0）：Ic 大的那幾列，從離開零電壓走到「電壓 = 正常態的三成」要多走多少電流。回傳比值（看不出來 = 0）。"""
    I, V, Icp = np.asarray(I, float), np.asarray(V, float), np.asarray(Icp, float)
    if not np.isfinite(Icp).any():
        return 0.0
    out = []
    for x, y, c in zip(I, V, Icp):
        m = np.isfinite(x) & np.isfinite(y) & (x > 0)
        if not np.isfinite(c) or c < 0.5 * np.nanmax(Icp) or m.sum() < 10:
            continue
        o = np.argsort(x[m])
        a, u = x[m][o], np.abs(y[m][o])
        far = a >= 0.9 * a[-1]
        hit = (u >= 0.3 * float(np.median(u[far] / a[far])) * a) & (a > c)
        if hit.any():
            out.append(float(a[np.argmax(hit)]) / max(c, float(a[1])))
    return float(np.median(out)) if len(out) >= 3 else 0.0


def thermal_rows(method, I, V, Icp, negative=True):
    """判斷方式選「扣掉熱擾動」時：從電壓門檻的 Ic 出發擬合整張圖（V 是沒扣過背景的）。
    回傳 rounded.fit_rows 的 dict（"ok" = False：模型對不上，照門檻的 Ic）；不是這個方法、資料不夠 → None。"""
    if method != IC_THERMAL:
        return None
    from .rounded import fit_rows
    got = auto_threshold(I, V)

    def make():
        return fit_rows(I, V, Icp, got["noise"] if got else 0.0, negative)
    try:
        return _cached(("thermal", _fingerprint(I, V, np.asarray(Icp, float)), bool(negative)), make)
    except np.linalg.LinAlgError:
        return None


def thermal_text(fit, T=None):
    """「扣掉熱擾動」用了什麼、可不可信的那一句。"""
    if fit is None:
        return "⚠ 扣掉熱擾動：資料太少，沒辦法擬合 → 這次照電壓門檻"
    if not fit["ok"]:
        return f"⚠ 扣掉熱擾動：模型對不上這筆資料（扣掉雜訊還差正常態電壓的 {fit['misfit'] * 100:.2g} %）→ 這次照電壓門檻；轉折不是熱擾動弄圓的，或是跳躍式的"
    tk = fit["T"]
    temp = f"{tk * 1e3:.3g} mK" if tk < 1 else f"{tk:.3g} K"
    here = f"，樣品溫度 {T * 1e3:.3g} mK" if isinstance(T, (int, float)) and 0 < T < 1 else \
        f"，樣品溫度 {T:.3g} K" if isinstance(T, (int, float)) and T >= 1 else ""
    return (f"RSJ＋溫度擬合：R = {fit['R']:.4g} Ω" + (f"、串聯電阻 {fit['Rs']:.3g} Ω" if fit["Rs"] > 0.01 * fit["R"] else "")
            + f"、γ = {fit['gamma']:.3g}，熱擾動相當於 {temp}{here}"
            + ("（比樣品溫度高很多：線路的雜訊，或不是單純的 RSJ）" if here and tk > 3 * T else ""))


def bg_known(got):
    """自動門檻已經看過有沒有共同的背景（有就扣掉了）：不用再提醒背景電阻。使用者把「扣背景」隱藏的照舊提醒。"""
    from ..core.registry import HIDDEN_PARAMS
    return bool(got) and not got.get("ohmic") and "bg_sub" not in HIDDEN_PARAMS


def too_high_reason(I, V, thr):
    """自己填的門檻比這筆資料該用的大很多（4 倍以上）→ 直接說門檻太高；不然 ""。
    沒有這個判斷時，門檻太高也會被說成「有背景電阻」（低電流段取到正常態去了），原因是錯的。"""
    got = auto_threshold(I, V)
    if not got or got["ohmic"] or got["R"] or thr <= 4 * got["thr"]:
        return ""
    volt = lambda x: f"{x * 1e3:.3g} mV" if x >= 1e-3 else f"{x * 1e6:.3g} μV"      # noqa: E731
    return f"門檻 {volt(thr)} 太高（照這筆資料的雜訊和電壓，大約 {volt(got['thr'])} 就夠）：量到的是正常態電壓碰到門檻的電流，不是切換"


def ic_doubt(I, Icp, Icn=None, why="", note="", rows=()):
    """Ic 那幾張結果卡能不能信（v2.163.0）→ {卡片名稱: 原因}。why：門檻法用不了；note、rows：門檻太高／貼著雜訊的列。"""
    out = {}
    top = float(np.nanmax(np.abs(I))) if np.size(I) else np.nan
    for name, ic in (("Ic+ 最大", Icp), ("|Ic−| 最大", Icn)):
        if ic is None or not np.isfinite(ic).any():
            continue
        k = int(np.nanargmax(ic))
        if why:
            out[name] = why
        elif float(ic[k]) >= 0.97 * top:
            out[name] = "落在電流掃描範圍的邊上：真正的 Ic 可能更大，或根本不是切換"
        elif note and (k in set(int(r) for r in rows) or len(rows) > 0.5 * len(ic)):
            out[name] = "這幾列量到的是電壓碰到門檻的電流，不是切換"
    return out


def auto_threshold_text(got):
    """「自動 25.5 μV（正常態電壓的 5 %）」那一段。"""
    def volt(x):
        return f"{x * 1e3:.3g} mV" if x >= 1e-3 else f"{x * 1e6:.3g} μV"
    why = "雜訊 σ 的 5 倍" if got["by"] == "noise" else "第一個電壓台階的四成" if got["by"] == "step" else f"正常態電壓 {volt(got['vn'])} 的 5 %"
    return f"自動 {volt(got['thr'])}（{why}）" + (f"，已扣掉超導段共同的背景 R = {got['R']:.3g} Ω" if got["R"] else "")


THR_MOVED = 0.8          # 門檻減半，Ic 剩不到這個比例 = 這一列的 Ic 是跟著門檻走的
THR_NOISE = 8.0          # 建議的門檻至少是電壓雜訊的幾倍
THR_SIZE = 0.05          # 少掉的量至少是最大 Ic 的這個比例才算（只有剛好在谷底的那幾列差一點點：不提）


def threshold_too_high(I, V, Icp, Icn, threshold_V, smooth=0, negative=True, window=None, bg=False):
    """電壓門檻是不是設太高（v2.150.0）。回傳 None（沒問題，或判斷不了）或
    dict(n=找得到的列數, moved=會變的列數, worst=最多少掉的比例, suggest=建議的門檻（V）, noise=電壓雜訊, rows=哪幾列)。

    原理：真正的切換是電壓一下子跳起來，門檻減半找到的電流不變。Ic × 正常態電阻比門檻小的列（Ic 小的地方：Fraunhofer 的谷、旁瓣），
    切換那一跳不夠高，要再沿著正常態 V = R·I 走一段才碰到門檻 → 量到的電流是「門檻 ÷ R」，比真正的切換電流大，而且門檻減半就跟著少一半。
    所以：門檻減半（要還比雜訊大 THR_NOISE 倍、而且不會變成被背景電阻爬過去）之後，Ic 剩不到 THR_MOVED、
    而且少掉的量 ≥ 最大 Ic 的 THR_SIZE 的列夠多（≥ 3 列而且 ≥ 一成）才提。
    建議的門檻：一直減半到「再減半也不太變了」或碰到雜訊／背景電阻的限制為止。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    Icp = np.asarray(Icp, float)
    Icn = np.asarray(Icn, float) if negative else np.full(len(Icp), np.nan)
    noise = voltage_noise(V)
    if not np.isfinite(noise) or threshold_V <= 0 or not np.isfinite(Icp).any():
        return None
    floor = THR_NOISE * noise
    dI = float(np.nanmedian(np.abs(np.diff(I, axis=1)))) if I.shape[1] > 1 else 0.0
    top = float(np.nanmax(np.concatenate([Icp[np.isfinite(Icp)], Icn[np.isfinite(Icn)]])))
    size = max(2 * dI, THR_SIZE * top)

    def rows_at(t):
        return ic_rows(I, V, IC_METHODS[0], t, smooth, negative, window, 0, bg)

    def moved(a_p, a_n, b_p, b_n):
        out = np.zeros(len(a_p), bool)
        worst = 0.0
        for a, b in ((a_p, b_p), (a_n, b_n)):
            ok = np.isfinite(a) & np.isfinite(b) & (a > 0)
            m = ok & (b < THR_MOVED * a) & (a - b > size)
            out |= m
            if m.any():
                worst = max(worst, float(np.max(1 - b[m] / a[m])))
        return out, worst

    def usable(t, p_):
        return t >= floor and not threshold_unusable(I, V, p_, t, bg)

    t = threshold_V / 2
    if t < floor:
        return None
    hp, hn = rows_at(t)
    if not usable(t, hp):
        return None
    m0, worst = moved(Icp, Icn, hp, hn)
    n = int((np.isfinite(Icp) | np.isfinite(Icn)).sum())
    if m0.sum() < max(3, 0.1 * n):
        return None
    cp, cn = hp, hn
    for _ in range(6):                                    # 再往下：還會變、而且還能用，就繼續減半
        t2 = t / 2
        if t2 < floor:
            break
        np_, nn_ = rows_at(t2)
        if not usable(t2, np_):
            break
        m2, _w = moved(cp, cn, np_, nn_)
        if m2.sum() < max(3, 0.1 * n):
            break
        t, cp, cn = t2, np_, nn_
    all_m, worst = moved(Icp, Icn, cp, cn)
    return dict(n=n, moved=int(all_m.sum()), worst=worst, suggest=float(t), noise=noise, rows=np.flatnonzero(all_m))


def threshold_note(*args, **kw):
    """門檻太高 → (提醒的那一行, 一鍵動作)；沒有 → ("", None)。"""
    return threshold_check(*args, **kw)[:2]


def threshold_check(I, V, Icp, Icn, thr, smooth=0, negative=True, window=None, bg=False, key="thr", unit="mV", scale=1e-3):
    """門檻太高 → (提醒的那一行, 一鍵動作, 受影響的是哪幾列)；沒有 → ("", None, [])。key／unit／scale：門檻那個參數的名字、單位、
    換成 V 要乘多少（Ic vs B 是 thr [mV]，Ic vs Vg 是 thr_uV [μV]，v2.152.0）。"""
    try:
        got = threshold_too_high(I, V, Icp, Icn, float(thr) * scale, smooth, negative, window, bg)
    except Exception:
        return "", None, []
    if not got:
        try:                                              # v2.153.0：雜訊大到門檻不能再降 → 只能說哪一段不能信（沒有一鍵改）
            fl = None if bg else threshold_floor(I, V, Icp, Icn, float(thr) * scale, negative)
        except Exception:
            fl = None
        if not fl:
            return "", None, []
        return (f"⚠ 門檻 {float(thr):g} {unit} 可能太高，而且電壓雜訊大（σ ≈ {fl['noise'] / scale:.2g} {unit}），門檻不能再降："
                f"{fl['at']}/{fl['n']} 列的 Ic 貼在「門檻 ÷ 正常態電阻」≈ {fmt_current(fl['floor'])} 附近，量到的可能只是 V = R·I 碰到門檻的位置。"
                f"Ic 小於 {fmt_current(fl['floor'])} 的地方，這筆資料分不出來（斜率法在這種雜訊下更不穩，不建議換）；"
                "要看更小的 Ic 得降低量測的電壓雜訊", None, fl["rows"])
    new = float(f"{got['suggest'] / scale:.2g}")
    line = (f"⚠ 門檻 {float(thr):g} {unit} 可能太高：{got['moved']}/{got['n']} 列的切換電流是跟著門檻走的（門檻改成 {new:g} {unit}，這些列的 Ic 會變小，"
            f"最多少 {got['worst']:.0%}）。這些列切換時電壓跳得比門檻小，現在量到的是正常態 V = R·I 碰到門檻的電流，比真正的切換電流大"
            f"——Ic 小的地方（谷、旁瓣）最明顯。{new:g} {unit} 是電壓雜訊的 {got['suggest'] / got['noise']:.0f} 倍")
    text = f"門檻改成 {new:g} {unit}"
    act = (text, lambda app: app.set_params({key: f"{new:g}"}, f"切換門檻 {float(thr):g} → {new:g} {unit}：{got['moved']} 列的 Ic 變小（Ctrl+Z 復原）"))
    return line, act, got["rows"]


def threshold_floor(I, V, Icp, Icn, threshold_V, negative=True):
    """雜訊大到門檻不能再降時（threshold_too_high 沒辦法用「減半」判斷）：看有沒有很多列的 Ic 貼在「門檻 ÷ 正常態電阻」附近（v2.153.0）。
    回傳 None 或 dict(n, at=貼著的列數, floor=門檻 ÷ R_N [A], rn, noise, rows)。
    R_N：每一列 |I| ≥ 最大電流 80 % 那一段的斜率，取中位數。貼著 = Ic ≤ 1.3 × floor；floor 要 ≥ 最大 Ic 的一成才算
    （不然只是谷底那幾列差一點點）。這裡**不建議改用斜率法**：編的資料驗證過，雜訊 ≥ 門檻的 1/25 時斜率法在谷的地方
    九成位數的誤差是最大 Ic 的 1.5 倍以上，比門檻法的系統誤差（約四成）更糟。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    Icp = np.asarray(Icp, float)
    Icn = np.asarray(Icn, float) if negative else np.full(len(Icp), np.nan)
    noise = voltage_noise(V)
    if not np.isfinite(noise) or threshold_V <= 0 or threshold_V / 2 >= THR_NOISE * noise:
        return None                                       # 門檻還能降：那是 threshold_too_high 的事
    rn = []
    for k in range(0, len(I), max(1, len(I) // 60)):
        x, y = I[k], V[k]
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() < 12:
            continue
        top_i = np.nanmax(np.abs(x[ok]))
        for sgn in (1, -1):
            m = ok & (sgn * x >= 0.8 * top_i)
            if m.sum() >= 4 and np.ptp(x[m]) > 0:
                rn.append(abs(float(np.polyfit(x[m], y[m], 1)[0])))
    rn = float(np.median(rn)) if rn else np.nan
    both = np.concatenate([Icp[np.isfinite(Icp)], Icn[np.isfinite(Icn)]])
    if not np.isfinite(rn) or rn <= 0 or not len(both):
        return None
    floor, top = threshold_V / rn, float(np.max(both))
    if floor < 2 * THR_SIZE * top:
        return None
    at = (np.isfinite(Icp) & (Icp <= 1.3 * floor)) | (np.isfinite(Icn) & (Icn <= 1.3 * floor))
    n = int((np.isfinite(Icp) | np.isfinite(Icn)).sum())
    if at.sum() < max(3, 0.1 * n):
        return None
    return dict(n=n, at=int(at.sum()), floor=floor, rn=rn, noise=noise, rows=np.flatnonzero(at))


def hollow_points(ax, x, ys, rows, colors):
    """門檻太高時受影響的那幾列：在 Ic 圖上畫成空心（白底、原本的顏色的邊），圖例多一項（v2.152.0）。"""
    rows = np.asarray(rows, int)
    if not len(rows):
        return
    first = True
    for y, col in zip(ys, colors):
        if y is None:
            continue
        ok = rows[np.isfinite(np.asarray(y, float)[rows])]
        if len(ok):
            ax.plot(np.asarray(x)[ok], np.asarray(y, float)[ok], "o", ms=5, mfc="white", mec=col, mew=1.2, zorder=4, gid="nohover",
                    label="跟著門檻走（偏大）" if first else None)
            first = False


def _find_B0(B, I, V, threshold_mV=0, search_mT=None, method=None, smooth=0, window=None, bg=False):
    B_list = B[:, 0]
    if is_slope_method(method):
        thr_ = 5e-4
    else:                                                # v2.163.0：門檻 0 = 自動
        thr_, V, _auto = resolve_threshold(threshold_mV, I, V, bg=bg)
    Ic = np.array([ic_of(I[k], V[k], method, thr_, smooth, window, 0, bg) for k in range(len(B_list))])
    how = {"how": "斜率" if is_slope_method(method) else ("門檻（扣背景）" if bg else "門檻"), "why": ""}
    if not is_slope_method(method):
        why = threshold_unusable(I, V, Ic, thr_, bg or bg_known(_auto))
        if why:
            Ic2 = np.array([slope_change_current(I[k], V[k], smooth, window=window) for k in range(len(B_list))])
            if np.isfinite(Ic2).sum() >= max(3, np.isfinite(Ic).sum()):
                Ic, how = Ic2, {"how": "斜率（自動改用）", "why": why}
    search = np.isfinite(Ic)
    if search_mT:
        lo, hi = search_mT
        if lo is not None:
            search &= B_list >= lo * 1e-3
        if hi is not None:
            search &= B_list <= hi * 1e-3
    if not search.any():
        raise ValueError("搜尋範圍內找不到切換電流")
    Ic_peak = np.nanmax(Ic[search])
    steps = np.abs(np.diff(np.sort(np.unique(I[0]))))
    dI = np.median(steps) if len(steps) else np.nan
    top = search & (Ic >= Ic_peak - 0.5 * dI) if np.isfinite(dI) else search & (Ic >= Ic_peak)
    return float(B_list[top].mean()), float(Ic_peak), Ic, how


# ---------------------------------------------------------------------------
# 顯示用的資料
# ---------------------------------------------------------------------------
@dataclass
class View:
    """縮放成顯示單位的 2D 資料。"""
    S: np.ndarray          # 慢軸（顯示單位，可能已平移）
    F: np.ndarray          # 快軸
    Z: np.ndarray          # 量測值
    s_label: str
    f_label: str
    z_label: str
    s_scale: float
    f_scale: float
    z_scale: float
    origin: float          # 平移量（SI）
    note: str
    m: object              # 原始 Map2D
    shift_state: str = ""  # "one_sided"（只掃一邊，沒平移）/ "small_cross"（跨過 0 很少，B₀ 可能不準）/ "auto" / "manual" / ""
    b0_suggest: object = None   # 只掃一邊時：切換電流最大的位置（顯示單位），給「對準 B₀」按鈕、色圖上的虛線
    revert: str = ""            # 磁場資料填了「X 軸平移」：「↺ 回到不平移」按鈕的文字（清掉平移之後會怎樣）

    @property
    def s_axis(self):
        return self.S[:, 0]


def to_float(text):
    """'7.8' → 7.8；空白或看不懂 → None。"""
    try:
        s = str(text).strip()
        return float(s) if s else None
    except (TypeError, ValueError):
        return None


LOCKIN_VAC_NOTE = ("量測值是 lock-in 量到的交流電壓振幅 V_ac（不是直流電壓，也不是 dV/dI）：V_ac–I 和直流 V–I 看起來差不多，"
                   "但物理意義不同——量到的是交流響應。如果施加的是直流偏壓 + 小交流激發，V_ac = (dV/dI)·I_ac，"
                   "可以在「資料處理」加「lock-in → dV/dI」換成微分電阻")

X0_PARAM_LABEL = "X 軸平移：原點設在（慢軸單位，例如 mT；空白 = 磁場自動找 B₀、其他不平移）"


def load_view(it, shift=False, threshold_mV=0, manual=None, method=None, smooth=0, window=None, bg=False,
              cross=None):
    """讀一筆 2D 資料並縮放。
    manual：手動原點（慢軸顯示單位，例如 7.8 mT），有填就用它（任何 2D 資料都可以）；
    沒填且 shift=True、磁場、I→V 時，以切換電流最大處為慢軸原點 B₀。
    cross：「跨過 0 太少就提醒」的門檻（%），None = 預設 10%。"""
    m = it.map2d()
    origin, note, state, suggest, revert = 0.0, "", "", None, ""
    x0 = to_float(manual)
    field = is_field(m.slow.name, m.slow.unit)
    if shift and not field:
        shift = False                     # 自動 B₀ 只對磁場資料有意義（閘極電壓等不自動平移）
    if x0 is not None:
        ps, us = si_scale(m.slow.values, m.slow.unit, name=m.slow.name)
        origin = x0 * ps
        note = f"{plain(m.slow.sym)[0]}₀ = {x0:g} {us}（手動）"
        state = "manual"
        if field:                         # 「↺ 回到不平移」：清掉之後會自動找 B₀ 還是照原始數據
            auto = shift and m.mode == "current_bias" and not one_sided(m.slow.values)
            revert = "↺ 清掉 X 軸平移（回到自動找 B₀）" if auto else "↺ 回到不平移（原始數據）"
    elif shift:
        if m.mode != "current_bias":
            note = "（平移原點只適用於快軸施加電流、量電壓的資料，已略過）"
        elif one_sided(m.slow.values):
            ps, us = si_scale(m.slow.values, m.slow.unit, name=m.slow.name)
            lo, hi = np.nanmin(m.slow.values) / ps, np.nanmax(m.slow.values) / ps
            state = "one_sided"
            note = (f"{plain(m.slow.sym)[0]} 只掃一邊（{lo:.4g} → {hi:.4g} {us}，沒有跨過 0），找不出對稱中心 B₀："
                    "原始數據，沒有平移")
            try:                                          # 硬要對準時給一個參考位置（按鈕一鍵填進「X 軸平移」）
                cand, _pk, _ = find_B0(m.slow.values, m.fast.values, m.z.values, threshold_mV,
                                       method=method, smooth=smooth, window=window, bg=bg)
                suggest = cand / ps
                note += f"\n　↳ 切換電流最大在 {plain(m.slow.sym)} = {suggest:.4g} {us}；確定要對準就按上面的「對準 B₀」"
            except Exception:
                _swallowed()
        else:
            info = {}
            origin, Ic_peak, _ = find_B0(m.slow.values, m.fast.values, m.z.values, threshold_mV,
                                         method=method, smooth=smooth, window=window, info=info, bg=bg)
            ps, us = si_scale(m.slow.values, m.slow.unit, name=m.slow.name)
            how = ("，斜率法" if info.get("how", "").startswith("斜率") else
                   "，扣背景" if "扣背景" in info.get("how", "") else "")
            note = f"{m.slow.sym[0]}₀ = {origin / ps:.4f} {us}（Ic+ max {fmt_current(Ic_peak)}{how}）"
            if info.get("why"):
                note += f"\n　↳ 找 B₀：{info['why']} → 自動改用「斜率變化最大」（不用門檻）"
            state = "auto"
            sc = small_cross(m.slow.values, cross_frac(cross))
            if sc is not None:
                state = "small_cross"
                lo, hi = np.nanmin(m.slow.values) / ps, np.nanmax(m.slow.values) / ps
                note += (f"\n⚠ 跨過 0 的範圍很小（{lo:.4g} → {hi:.4g} {us}），B₀ 可能不準；"
                         "不對的話按上面的「不要平移」，或在「X 軸平移」填原點")
    from ..core.measurement import is_lockin_name
    if is_lockin_name(m.z.name) and m.z.unit == "V":
        note = "\n".join(x for x in (note, LOCKIN_VAC_NOTE) if x)
    ps, us = si_scale(m.slow.values, m.slow.unit, name=m.slow.name)
    pf, uf = si_scale(m.fast.values, m.fast.unit, name=m.fast.name)
    pz, uz = si_scale(m.z.values, m.z.unit, name=m.z.name)
    s_sym = m.slow.sym + (f" − {m.slow.sym[0]}₀" if origin else "")
    if origin:
        note = "\n".join(x for x in (origin_note(m.slow.sym, origin / ps, us), note) if x)
    return View((m.slow.values - origin) / ps, m.fast.values / pf, m.z.values / pz,
                f"{s_sym} ({us})", f"{m.fast.sym} ({uf})", f"{m.z.sym} ({uz})" if uz else m.z.sym,
                ps, pf, pz, origin, note, m, state, suggest, revert)


# ---------------------------------------------------------------------------
# 閘極軸換算：V_g → 載子濃度 n、化學勢 μ、位移場 D（介電層設定在 core/gatecal.py，介面「⚡ 閘極換算」）
# ---------------------------------------------------------------------------
GATE_X = ["閘極電壓 V_g（原始）", "載子濃度 n（10¹² cm⁻²）", "化學勢 μ（eV，石墨烯 Dirac 能帶）",
          "位移場 D（V/nm，雙閘極）"]
GATE_X_TIP = ("n = C(V_g − V₀)/e，C = ε₀ε_r/d（平行板電容）；μ = sgn(n)·ħv_F·√(π|n|)（石墨烯）；"
              "D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)]/(2ε₀)。介電層厚度、ε_r、Dirac 點 V₀、v_F 在「工具 → ⚡ 閘極換算」"
              "設定（每個閘極各一組，存在這個資料庫）")
GATE_OTHER_TIP = ("例如掃 TG、名稱裡有 BG_26=20V：n 加上 C_BG(20 V − V_BG0)/e（這時 V₀ 是雙閘極的中性點座標）。"
                  "沒勾 = 和 notebook 一樣只看掃的那個閘極")


def gate_x_params():
    from ..core.registry import P
    return [P("gate_x", "閘極軸顯示成", GATE_X[0], GATE_X, conditions=("gate", "dualgate"), tip=GATE_X_TIP,
              section="閘極軸換算"),
            P("gate_other", "n、D 加上名稱裡另一個閘極的固定電壓（例如 BG_26=20V）", False, conditions=("gate",),
              active=lambda p: str(p.get("gate_x") or GATE_X[0]) != GATE_X[0], needs="閘極軸選 n、μ 或 D",
              tip=GATE_OTHER_TIP, section="閘極軸換算")]


def _other_gate(m, swept, name):
    """實驗名稱裡另一個閘極的固定電壓：'BG_26=20V' → ('appl_BG' 之類的參數名稱, 20.0)；找不到 → None。"""
    import re
    from ..core import gatecal as G
    side = G._side(swept)
    want = "bottom" if side == "top" else "top"
    for key, val, unit in re.findall(r"(?<![A-Za-z0-9])([A-Za-z]+)(?:_\d+)?\s*=\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(m?V)\b",
                                     str(name or "")):
        k = key.lower()
        if k in ("i", "t", "b"):
            continue
        cand = [n for n in G.GATE_CAL if not n.startswith("__") and k in n.lower()] or [f"appl_{key}"]
        pname = cand[0]
        if G._side(pname) == want and pname != swept:
            return pname, float(val) * (1e-3 if unit == "mV" else 1.0)
    return None


def gate_axis_fn(m, ax, mode, other=False, name="", n_gates=1):
    """一個閘極軸的換算：回傳 (fn(V_g [V] 陣列) → 顯示值, 軸標籤, 說明 list)；不換（V_g、或兩個閘極時的 D）→ None。
    給色圖、3D 瀑布圖、跨 run 比較等共用。"""
    from ..core import gatecal as G
    mode = str(mode or GATE_X[0])
    if mode == GATE_X[0]:
        return None
    notes = []
    o = G.opts()
    cal = G.get(ax.name)
    notes += G.formula_lines(ax.name, cal)
    ma = G.mat_ascii(cal) or ("b" if G._side(ax.name) == "bottom" else "t")
    sub = "" if n_gates == 1 else f"_{{\\mathrm{{{ma}}}}}"
    v_s0 = float(cal.get("V0") or 0.0)
    q_other = 0.0
    dual_v0 = None
    if other and n_gates == 1:
        hit = _other_gate(m, ax.name, name)
        if hit:
            cal_o = G.get(hit[0])
            pair = (ax.name, hit[0]) if G._side(ax.name) == "bottom" else (hit[0], ax.name)
            vb0, vt0, src = G.dual_offsets(*pair)
            if src != "各閘極的 V₀":                     # 有雙閘極中性點（電荷中性線校正過）：兩個閘極都用它
                v_s0, v_o0 = (vb0, vt0) if pair[0] == ax.name else (vt0, vb0)
                dual_v0 = v_s0
            else:
                v_o0 = float(cal_o.get("V0") or 0.0)
            q_other = G.capacitance(cal_o) * (hit[1] - v_o0)
            notes.append(f"加上另一個閘極 {hit[0]} = {hit[1]:g} V（名稱裡的固定值）：n += C_o·(V_o − V_o0)/e，中性點用 {src}")
            notes += G.formula_lines(hit[0], cal_o)
        else:
            notes.append("名稱裡找不到另一個閘極的固定電壓（例如 BG_26=20V），只用掃的那個閘極")

    def dens(Vg):
        Vg = np.asarray(Vg, float)
        n = G.capacitance(cal) * (Vg - dual_v0) / G.E if dual_v0 is not None else G.density(Vg, cal)
        return n + q_other / G.E
    if mode == GATE_X[1]:
        fn, lab = (lambda Vg: dens(Vg) / 1e16), f"$n{sub}$ ($10^{{12}}$ cm$^{{-2}}$)"
        if o["qc"]:
            notes.append("n 含石墨烯量子電容（e ΔV = e²n/C + μ）")
    elif mode == GATE_X[2]:
        fn, lab = (lambda Vg: G.mu_of_n(dens(Vg), o["vF"])), f"$\\mu{sub}$ (eV)"
        notes.append(G.mu_formula(o["vF"]) + ("；n 含量子電容" if o["qc"] else ""))
    else:
        if n_gates == 2:
            return None
        sign = 1.0 if G._side(ax.name) == "bottom" else -1.0

        def fn(Vg):
            q = G.capacitance(cal) * (np.asarray(Vg, float) - v_s0)
            return sign * (q - q_other) / (2 * G.EPS0) / 1e9
        lab = "$D$ (V/nm)"
        notes.append("D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)] / (2ε₀)  [V/nm]")
    return fn, lab, notes


def gate_arrays(v, S, F, mode, other=False, name="", only_slow=False):
    """顯示用的 S、F（顯示單位）→ 換算後的 (S, F, s_label, f_label, 說明)。不是閘極的軸不動。
    S、F 可以是 derivative_view 的輸出（先微分再換軸，微分還是對 V_g）。"""
    from ..core.measurement import is_gate, is_field
    mode = str(mode or GATE_X[0])
    if mode == GATE_X[0]:
        return S, F, v.s_label, v.f_label, ""
    m = v.m
    out = [S, F, v.s_label, v.f_label]
    notes = []
    axes = [(0, m.slow, lambda a: a * v.s_scale + v.origin), (1, m.fast, lambda a: a * v.f_scale)]
    gates = [k for k, ax, _ in axes if is_gate(ax.name, ax.unit) and not is_field(ax.name, ax.unit)]
    if only_slow:
        gates = [k for k in gates if k == 0]
    for k, ax, to_si in axes:
        if k not in gates:
            continue
        got = gate_axis_fn(m, ax, mode, other, name, len(gates))
        if got is None:
            notes.append("位移場 D 要兩個閘極一起算：用「雙閘極色圖」")
            continue
        fn, lab, nts = got
        out[k] = fn(to_si(np.asarray(out[k], float)))
        out[2 + k] = lab
        notes += [t for t in nts if t not in notes]
    return out[0], out[1], out[2], out[3], "\n".join(notes)


def gate_cards(v, p):
    """閘極軸有換算時的結果卡：每個閘極用的介電層（讓人一眼看到是用什麼算的）。"""
    from ..core import gatecal as G
    from ..core.measurement import is_gate, is_field
    if not p or str(p.get("gate_x") or GATE_X[0]) == GATE_X[0]:
        return []
    out = []
    for ax in (v.m.slow, v.m.fast):
        if is_gate(ax.name, ax.unit) and not is_field(ax.name, ax.unit):
            out.append((ax.name.split("_")[-1] if "_" in ax.name else ax.name, G.short(ax.name)))
    return out


def convert_view(v, p, name="", only_slow=False):
    """load_view 的結果依 p["gate_x"] 換閘極軸（n、μ、D）；回傳新的 View（note 多一行換算說明）。"""
    mode = p.get("gate_x") if p else None
    if not mode or mode == GATE_X[0]:
        return v
    S, F, sl, fl, note = gate_arrays(v, v.S, v.F, mode, bool(p.get("gate_other")), name, only_slow)
    from dataclasses import replace
    return replace(v, S=S, F=F, s_label=sl, f_label=fl, note="\n".join(x for x in (v.note, note) if x))


def smooth_rows(Z, window, axis=None):
    """沿快軸（每一列）平滑；window < 3 不處理。v2.203.0：跳變、窄的峰留著（以前整條抹：微分後的亮線變寬、色階跟著變大）。
    axis：這是哪個量（電表直接量的電壓、電流 → 單點的尖刺順便拿掉，v2.204.0）。"""
    window = int(window or 0)
    if window < 3 or Z.shape[1] < 5:
        return Z
    from ..core.edgesmooth import keep_edges
    from ..core.pipeline import meter_reading
    return keep_edges(Z, window, axis is not None and meter_reading(axis))


D_AXES = ["沿快軸（4 點 dV/dI、2 點 dI/dV）", "沿慢軸（例如 dI/dV_g、dV/dB）"]
D_AXES_OLD = {"沿快軸（例如 dV/dI、dI/dV）": D_AXES[0]}
D_ORDERS = ["一次微分", "二次微分"]


def gate_axis(m):
    """閘極是哪一軸："slow" / "fast"；兩軸都不是閘極回傳 None。"""
    from ..core.measurement import is_gate, is_field
    if is_gate(m.slow.name, m.slow.unit) and not is_field(m.slow.name, m.slow.unit):
        return "slow"
    if is_gate(m.fast.name, m.fast.unit) and not is_field(m.fast.name, m.fast.unit):
        return "fast"
    return None


# ---------------------------------------------------------------------------
# 計算結果快取：同一張圖、同樣的設定（例如在量測值色圖和微分色圖之間切換、背景預先算下一筆）直接用
# ---------------------------------------------------------------------------
_CACHE = {}
_CACHE_MAX = 8


def _fingerprint(*arrays):
    import zlib
    out = []
    for a in arrays:
        a = np.ascontiguousarray(a)
        out.append((a.shape, str(a.dtype), zlib.crc32(a.view(np.uint8).ravel() if a.size else b"")))
    return tuple(out)


import threading as _threading
_LOCK = _threading.Lock()


def _cached(key, make, box=None, most=None):
    """算過的留著。box、most：自己的一份、最多幾個——結果很小、一次要看很多張的用自己的（共用的只留 8 個，都是整張圖）。"""
    box, most = _CACHE if box is None else box, most or _CACHE_MAX
    with _LOCK:
        hit = box.pop(key, None)
        if hit is not None:
            box[key] = hit                            # 移到最新
            return hit
    val = make()
    with _LOCK:
        box[key] = val
        while len(box) > most:
            box.pop(next(iter(box)))
    return val


def _copy_result(res):
    return tuple(r.copy() if isinstance(r, np.ndarray) else r for r in res)


def pre_order(m, axis="fast"):
    """量測值已經是對快軸的幾次微分（lock-in 量到的 dV/dI → 1；見 pipeline 的 lock-in 步驟）。"""
    if axis in ("slow", 0, D_AXES[1]):
        return 0
    return int(getattr(m.z, "d_order", 0) or 0)


def slope_axis(z, x):
    """量測值（z）對電流（x）本身就是 dV/dI 的形狀（1D、2D 同一個規則，說明見 is_slope）。"""
    from ..core.measurement import ac_slope, is_lockin_name
    k = int(getattr(z, "d_order", 0) or 0)
    if k or z.unit != "V" or x.unit != "A" or not is_lockin_name(z.name):
        return k == 1
    return _cached(("ac", _fingerprint(np.asarray(x.values, float), np.asarray(z.values, float))), lambda: (ac_slope(x.values, z.values),), _ACS, 100)[0]


_ACS = {}                # lock-in 的通道是 dV/dI 還是 V–I 的形狀：每一張只看一次


def is_slope(m):
    """量測值本身就是 dV/dI 的形狀：除過交流激發的 lock-in（pre_order = 1），或還沒除的 lock-in 通道（差一個倍率；v2.208.0）。
    找 Ic 只看形狀，所以兩種都直接找峰；以前還沒除的被當成 V，正常態一直是定值，寫成「電流沒掃到 Ic」。
    lock-in 的通道不一定是斜率：掃的就是交流電流自己的時候，V_ac–I 和 V–I 一樣。只看名稱會弄錯，要看資料（measurement.ac_slope）。"""
    return slope_axis(m.z, m.fast)


def deriv_name(m, wrt, n, axis="fast"):
    """n 次微分的符號（lock-in 的 dV/dI 再微分一次 → d²V/dI²，不是 d(dV/dI)/dI）。
    lock-in 的已經有兩次、只要一次 → 照手上的寫（v2.165.0）；資料處理微分過的再微分 → 次數加上去；對另一個軸 → d²V/(dI dB)。"""
    from ..core.measurement import deriv_symbol
    k = pre_order(m, axis)
    if k:
        return deriv_symbol(m.z.d_base_sym or m.z.sym, wrt.sym, max(int(n), k))
    return deriv_symbol(m.z.sym, wrt.sym, n)


def derivative_si(m, smooth=0, axis="fast", order=1):
    """SI 單位的微分：回傳 (slow 格點, fast 格點, D, 對誰微分的 Axis, 單位)。
    smooth：沿微分的方向先平滑（Savitzky–Golay 點數）；order 2 = 二次微分。結果有快取（回傳複本）。
    order 是對「原本的量」的次數：lock-in 量到的 dV/dI（已經微分過一次）要 dV/dI 時直接用、要二次時只再微分一次。"""
    n = 2 if order in (2, "2", D_ORDERS[1]) else 1
    k = pre_order(m, axis)
    if k:
        if n <= k:
            Z = smooth_rows(np.asarray(m.z.values, float), smooth, m.z)
            return m.slow.values.copy(), m.fast.values.copy(), np.where(np.isfinite(Z), Z, np.nan), m.fast, m.z.unit
        order = n - k
    try:
        key = ("d", _fingerprint(m.slow.values, m.fast.values, m.z.values), m.z.unit, m.slow.unit, m.fast.unit,
               m.slow.name, m.fast.name, m.z.name, int(smooth or 0), str(axis), str(order))
    except Exception:
        return _derivative_si(m, smooth, axis, order)
    return _copy_result(_cached(key, lambda: _derivative_si(m, smooth, axis, order)))


def _derivative_si(m, smooth=0, axis="fast", order=1):
    from ..core.measurement import derivative_unit
    slow = axis in ("slow", 0, D_AXES[1])
    ax_i = 0 if slow else 1
    Z = smooth_rows(m.z.values.T, smooth).T if slow else smooth_rows(m.z.values, smooth, m.z)
    X = m.slow.values if slow else m.fast.values
    S, F = m.slow.values, m.fast.values
    wrt = m.slow if slow else m.fast
    unit = m.z.unit
    for _ in range(2 if order in (2, "2", D_ORDERS[1]) else 1):
        if Z.shape[ax_i] < 2:
            raise ValueError("這個方向的點太少，沒辦法微分")
        with np.errstate(divide="ignore", invalid="ignore"):
            Z = np.diff(Z, axis=ax_i) / np.diff(X, axis=ax_i)
        if slow:
            mid = lambda A: (A[:-1] + A[1:]) / 2          # noqa: E731
            X, S, F = mid(X), mid(S), F[:-1]
        else:
            mid = lambda A: (A[:, :-1] + A[:, 1:]) / 2    # noqa: E731
            X, S, F = mid(X), S[:, :-1], mid(F)
        unit = derivative_unit(unit, wrt.unit)
    Z = np.where(np.isfinite(Z), Z, np.nan)
    return S, F, Z, wrt, unit


def derivative_view(v: View, smooth=0, edge_skip=0, axis=D_AXES[0], order=D_ORDERS[0]):
    """dZ/dF 或 dZ/dS（相鄰點差分），可以做兩次（二次微分）。回傳 (S, F, D, 標籤, 縮放)，S、F 是顯示單位。
    smooth：沿微分方向先平滑的點數；edge_skip：每條掃描頭尾各去掉幾點（避免掃描端點的假尖峰）。
    axis：D_AXES[1] 或 "slow" = 沿慢軸（例如閘極電壓 → dI/dVg）；"gate" = 自動找閘極那一軸；
    order：D_ORDERS[1] 或 2 = 二次微分。標籤用 mathtext：$dI/dV$、$d^{2}I/dV_{g}^{2}$。"""
    m = v.m
    axis = D_AXES_OLD.get(axis, axis)
    if axis == "gate":
        axis = gate_axis(m) or "fast"
    n = 2 if order in (2, "2", D_ORDERS[1]) else 1
    S, F, D, wrt, unit = derivative_si(m, smooth, axis, n)
    k = int(edge_skip or 0)
    if k > 0 and D.shape[1] > 2 * k + 2:
        D[:, :k] = np.nan
        D[:, -k:] = np.nan
    pd, ud = si_scale(D, unit, per=abs(v.f_scale if wrt is m.fast else v.s_scale))
    return ((S - v.origin) / v.s_scale, F / v.f_scale, D / pd,
            f"{deriv_name(m, wrt, n, axis)} ({ud})", pd)


class AutoLim(tuple):
    """自動算出來的色階範圍（v2.81.0：雙色色盤時 add_map 會把它改成以 0 為中心；手動填的不動）。"""


DIVERGING = ("RdBu_r", "RdBu", "coolwarm", "bwr", "seismic", "PuOr", "PiYG", "BrBG", "RdYlBu", "Spectral")


def centered(vlim, cmap):
    """雙色色盤（RdBu、coolwarm…）＋ 自動範圍 ＋ 資料有正有負：範圍改成 ±max，0 在色盤正中間（白色）。"""
    name = getattr(cmap, "name", cmap)
    if not isinstance(vlim, AutoLim) or str(name) not in DIVERGING or vlim[0] is None:
        return vlim
    lo, hi = float(vlim[0]), float(vlim[1])
    if lo < 0 < hi:
        m = max(-lo, hi)
        return AutoLim((-m, m))
    return vlim


BODY = 0.6           # 有亮線的圖：最大的那一片（正常態）佔顏色的幾成，剩下的留給亮線


def _auto_limits(Z, lo, hi):
    """自動色階（v2.204.0，建議 4）：lo、hi 是以前的 1–99 %。超導跳到正常態的亮線只有一兩格寬，但是電流點少的時候佔的格子超過 1 %，
    上限就被它撐大（編的資料：同一個樣品，161 點 3.9 Ω、101 點 28 Ω），正常態和弱的結構全部變暗。
    這裡先把一兩格寬的亮線拿掉，看剩下那一片的範圍：那一片佔六成，亮線在最上面。沒有亮線、或整張只有線和雜訊的 → 照以前的。"""
    if Z.ndim != 2 or Z.shape[1] < 12 or Z.shape[0] < 2 or not hi > lo:
        return lo, hi
    from numpy.lib.stride_tricks import sliding_window_view as win
    Z = Z[:: max(len(Z) // 200, 1)]
    Z = Z[np.isfinite(Z).all(axis=1)] if np.isfinite(Z).all(axis=1).mean() > 0.5 else np.where(np.isfinite(Z), Z, np.nanmedian(Z))
    flat = np.median(win(Z, 5, axis=1), axis=2)                          # 五格的中位數：一兩格寬的線不見，一整片的留著
    rest = Z[:, 2:-2] - flat
    a, b = np.percentile(flat, [1, 99])
    noise = 1.4826 * float(np.median(np.abs(rest)))
    if not b - a > 6 * noise or not b > a:
        return lo, hi
    out = [lo, hi]
    for k, line, top in ((1, rest > max(0.5 * (b - a), 8 * noise), a + (b - a) / BODY), (0, -rest > max(0.5 * (b - a), 8 * noise), b - (b - a) / BODY)):
        if line.any(axis=1).mean() >= 0.1 and (k or lo < a - 0.3 * (b - a)):      # 一成以上的掃描有亮線（往下的：要真的低出去才算）
            peak = float(np.median((Z[:, 2:-2] if k else -Z[:, 2:-2])[line]))
            out[k] = min(top, peak) if k else max(top, -peak)
    return (lo if out[0] == lo else out[0], out[1]) if out[1] > out[0] else (lo, hi)


def color_limits(Z, mode, vmin=0.0, vmax=1.0):
    Zf = Z[np.isfinite(Z)]
    if not len(Zf):
        return None, None
    if mode == RANGES[0]:
        return AutoLim(_auto_limits(np.asarray(Z, float), *np.percentile(Zf, [1, 99])))
    if mode == RANGES[3]:
        return AutoLim(np.percentile(Zf, [1, 99]))
    if mode == RANGES[1]:
        return AutoLim((float(Zf.min()), float(Zf.max())))
    return float(vmin), float(vmax)


def _even(v):
    """等間距（容許 2% 誤差）的單調數列 → 回傳間距；否則 None。"""
    v = np.asarray(v, float)
    if len(v) < 2 or not np.isfinite(v).all():
        return None
    d = np.diff(v)
    if not (np.all(d > 0) or np.all(d < 0)):
        return None
    step = (v[-1] - v[0]) / (len(v) - 1)
    return step if np.allclose(d, step, rtol=0.02, atol=0) else None


def regular_grid(X, Y):
    """X、Y 是不是規則網格（慢軸、快軸都等間距、每一列的快軸都一樣）。是 → (xs, ys, dx, dy)。"""
    try:
        xs, ys = np.asarray(X[:, 0], float), np.asarray(Y[0, :], float)
        dx, dy = _even(xs), _even(ys)
        if dx is None or dy is None:
            return None
        if np.nanmax(np.abs(np.asarray(Y, float) - ys[None, :])) > 0.1 * abs(dy):
            return None
        if np.nanmax(np.abs(np.asarray(X, float) - xs[:, None])) > 0.1 * abs(dx):
            return None
        return xs, ys, dx, dy
    except (IndexError, ValueError, TypeError):
        return None


def _first_leg(Y):
    """每一條來回掃（0 → 最大 → 0、−V → +V → −V、0 → +I → 0 → −I → 0）→ (去程是哪幾格, 色條加寫的字)；同一條連續量兩次 → 第一次；只往一個方向掃 → None。"""
    from ..core import legs as LG
    Y = np.asarray(Y, float)
    if Y.ndim != 2 or Y.shape[1] < 16 or not np.isfinite(Y[0]).all():
        return None
    y = Y[0]
    d = np.diff(y)
    if (d >= 0).all() or (d <= 0).all() or not np.nanmax(np.abs(Y - y)) < float(np.median(np.abs(d[d != 0]))):      # 每一條都一樣掃才行
        return None
    got = LG.pieces(y)
    if len(got) < 2:
        return None
    a, b, _way = got[0]
    if b - a >= 7 and abs(y[b] - y[a]) > 0.8 * np.ptp(y):
        return slice(a, b + 1), "（去程）" if any(q[2] != _way and q[1] - q[0] >= 7 for q in got) else "（第一次）"
    both = LG.loop(Y) if abs(y[0]) < 0.05 * np.max(np.abs(y)) else None              # 從 0 開始、正負兩邊各來回一次：兩邊都用往外掃的
    return (both["out"], "（去程）") if both else None


def _one_leg(X, Y, Z, under, zlabel):
    """來回掃的只畫一個方向（v2.208.0）：以前回程蓋在去程上面，看到的是退回超導的邊界；磁場來回的兩段中心不一樣，也混在一起。色條寫畫的是哪一段。
    切出來的盡量是原本陣列的一部分（不是複製的）：⌫ 修 noise 改了，旁邊的切線才會一樣。"""
    from ..core.legs import one_way
    if np.ndim(X) != 2 or np.ndim(Y) != 2 or np.shape(X) != np.shape(Z):
        return X, Y, Z, under, zlabel
    leg = _first_leg(Y)
    leg = _first_leg(X) if leg is None else leg                                     # X、Y 對調的圖
    part = one_way(X) or one_way(Y)
    if leg is None and part is None:
        return X, Y, Z, under, zlabel
    i = slice(None) if part is None else slice(int(part["rows"][0]), int(part["rows"][-1]) + 1)
    X, Y, Z, under = (None if a is None else np.asarray(a)[i][:, slice(None) if leg is None else leg[0]] for a in (X, Y, Z, under))
    return X, Y, Z, under, zlabel + ("" if leg is None else leg[1]) + ("" if part is None else f"（往{'上' if part['way'] > 0 else '下'}掃的）")


MAP_CAP = 2400        # 每個方向最多畫幾格（螢幕、論文 300 dpi 都綽綽有餘）


def _display_cap(Z, cap=MAP_CAP):
    """色圖每個方向超過 cap 格：每 k 格取平均（不是跳著取，雜訊不會變成假條紋）。只影響畫面 / 存圖的像素，不影響數值。"""
    Z = np.asarray(Z, float)
    if Z.ndim != 2 or max(Z.shape) <= cap:
        return Z
    k0, k1 = max(1, -(-Z.shape[0] // cap)), max(1, -(-Z.shape[1] // cap))
    n0, n1 = Z.shape[0] // k0 * k0, Z.shape[1] // k1 * k1
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(Z[:n0, :n1].reshape(n0 // k0, k0, n1 // k1, k1), axis=(1, 3))


def log_after(D, label, signed=False):
    """微分（或量測值）算完之後才取 log₁₀（v2.160.0）→ (log 過的, 新的名稱, 取不了 log 的格子)。
    signed：本來就有正有負的（二次微分…）取絕對值；dV/dI 不取絕對值，≤ 0 的格子（雜訊）取不了 log。"""
    D = np.asarray(D, float)
    val = np.abs(D) if signed else D
    under = np.isfinite(D) & ~(val > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.log10(np.where(val > 0, val, np.nan))
    name, _, unit = str(label).partition(" (")
    name = f"|{name}|" if signed else name
    unit = unit.rstrip(")")
    return out, f"log$_{{10}}$({name} [{unit}])" if unit else f"log$_{{10}}$({name})", under


def noise_floor(D, vlim):
    """log₁₀(dV/dI) 色階的自動下限（v2.160.0）→ (新的 vlim, 雜訊 3σ 或 None)。
    超導區的 dV/dI 是 0 附近的雜訊，有正有負；取 log 後正的那一半會變成一片亂點，看起來像有結構。
    負的那一半的大小就是雜訊：σ = 1.4826 × 中位數。比 3σ 小的塗成最低的顏色；只改色階，數字、切線不變。"""
    D = np.asarray(D, float)
    neg = -D[np.isfinite(D) & (D < 0)]
    if vlim[0] is None or len(neg) < max(20, 0.01 * np.isfinite(D).sum()):
        return vlim, None
    s3 = 3 * 1.4826 * float(np.median(neg))
    lo = float(np.log10(s3)) if s3 > 0 else -np.inf
    if not vlim[0] < lo < vlim[0] + 0.8 * (vlim[1] - vlim[0]):      # 雜訊蓋過大半的色階：不動
        return vlim, None
    return AutoLim((lo, vlim[1])), s3


def add_map(fig, ax, X, Y, Z, cmap, vlim, zlabel, under=None):
    """畫色圖並掛上給滑鼠讀值用的資料。
    規則網格用 imshow（大色圖畫、縮放、重畫快約 5 倍），不規則的才用 pcolormesh。"""
    from ..core import repair as RP
    mkey, (X, Y, Z, under, zlabel) = None, _one_leg(X, Y, Z, under, zlabel)
    if RP.MAP_HOOK is not None:                       # v2.139.0：⌫ 修 noise「只有這張圖」（先改好再畫，切線、滑鼠讀值才一樣）
        Z, mkey = RP.MAP_HOOK(Z)
    vlim = centered(vlim, cmap)                       # v2.81.0：雙色色盤 + 有正有負 → 0 在正中間
    shown = Z
    if under is not None and np.any(under) and np.shape(under) == np.shape(Z):
        # v2.160.0：dV/dI ≤ 0（零電阻附近的雜訊）取不了 log：色圖塗成最低的顏色。留白的話 hot 這種色盤會看成最高的
        fin = np.asarray(Z, float)[np.isfinite(np.asarray(Z, float))]
        low = vlim[0] if vlim[0] is not None else (float(fin.min()) if len(fin) else 0.0)
        shown = np.where(under & ~np.isfinite(np.asarray(Z, float)), low, Z)
    reg = regular_grid(X, Y)
    if reg is not None:
        xs, ys, dx, dy = reg
        Zp = np.asarray(shown, float)
        if dx < 0:                                      # 由大往小掃 → 翻過來，軸的方向維持由小到大
            xs, Zp, dx = xs[::-1], Zp[::-1], -dx
        if dy < 0:
            ys, Zp, dy = ys[::-1], Zp[:, ::-1], -dy
        Zp = _display_cap(Zp)                         # v2.84.0：比螢幕像素多很多的色圖先縮小再畫（讀值照樣用全部的點）
        mesh = ax.imshow(Zp.T, origin="lower", aspect="auto", interpolation="nearest", cmap=cmap,
                         vmin=vlim[0], vmax=vlim[1],
                         extent=(xs[0] - dx / 2, xs[-1] + dx / 2, ys[0] - dy / 2, ys[-1] + dy / 2))
    else:
        mesh = ax.pcolormesh(X, Y, shown, cmap=cmap, shading="auto", vmin=vlim[0], vmax=vlim[1],
                             rasterized=True)
    X2, Y2 = np.asarray(X, float), np.asarray(Y, float)
    if (X2.ndim == 2 and Y2.ndim == 2 and X2.shape == np.shape(Z)
            and not (np.allclose(X2, X2[:, :1], equal_nan=True) and np.allclose(Y2, Y2[:1, :], equal_nan=True))):
        mesh.lta_grid = (X2, Y2, Z, zlabel, "2d")          # 斜的網格（例如雙閘極 n–D）：滑鼠讀值找 2D 最近點
    else:
        mesh.lta_grid = (X[:, 0], Y[0, :], Z, zlabel)
    if mkey is not None:
        mesh._lta_mapkey = mkey
    ax.grid(False)
    cb = fig.colorbar(mesh, ax=ax, pad=0.02)
    cb.set_label(zlabel)
    return mesh


CUT_HINT = ("左鍵點色圖加切線 · 在切線上按住可拖曳 · 在切線（色圖上的線或右邊的曲線）上按右鍵刪除那一條、"
            "Delete 鍵刪除剛選的那一條 · 色圖空白處按右鍵全部清除 · Ctrl + 拖曳：任意方向的線（量斜率）· "
            "上面「✂ 切線」：一次產生一組、複製 / 貼上、斜率清單")


def follow(art, main):
    """art（畫在別張圖上的記號，例如色圖上的切線位置）是在指 main 那張圖：main 摺疊時一起藏（gui/panels.extras）。回傳 art。"""
    art._lta_follow = main
    return art


def suggest_mark(ax, x):
    """色圖上標出建議的 B₀（只掃一邊、沒有平移時）：點虛線＋上方小字。
    在介面上點這條虛線（或小字）一下 = 按「對準 B₀」（app._suggest_hit 認 _b0_align）。"""
    ln = ax.axvline(x, color="cyan", ls=":", lw=1.1, alpha=0.85, gid="nohover")
    t = ax.text(x, 0.98, " 建議 B₀（點一下對準）", transform=ax.get_xaxis_transform(), color="cyan", fontsize=7,
                va="top", ha="left", gid="b0_suggest", clip_on=True)
    t._b0_align = ln._b0_align = float(x)
    return t


def first_cut_x(x_axis, origin_line=False, zero_cut=False):
    """第一條切線畫在哪：有平移（B − B₀）→ 0；沒平移的磁場資料、範圍包含 0 → 0（B = 0）；其他 → 中間那一欄。"""
    xs = np.asarray(x_axis, float)
    if origin_line:
        return 0.0
    fin = xs[np.isfinite(xs)]
    if zero_cut and fin.size and fin.min() <= 0.0 <= fin.max():
        return 0.0
    return float(xs[len(xs) // 2])


def map_with_cut(fig, X, Y, Z, labels, cmap, vlim, cut=True, title="", origin_line=False,
                 cut_title="cut", show_origin=True, cut_marks=True, first_cut=True, stack=None, suggest=None,
                 zero_cut=False, under=None, peaks=None):
    """色圖（左）＋ 切線面板（右）。回傳點擊處理函式（左鍵加切線、右鍵刪除）或 None。
    peaks（v2.205.0）：{第幾條掃描: [(切線橫軸的位置, 字)…]}：選取的那條切線上標出 Ic 在哪裡（主要的、先跳的小峰）。
    labels = (x 軸, y 軸, z 軸)
    suggest：只掃一邊、沒有平移時「切換電流最大的位置」（建議的 B₀）：色圖上畫點虛線，按「對準 B₀」之前就看得到
    zero_cut（v2.115.0）：沒有平移（沒勾 B₀）的磁場資料，第一條切線畫在 B = 0（範圍有包含 0 時；沒有就照舊畫在中間）"""
    xl, yl, zl = labels
    if cut:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.45, 1], wspace=0.04)   # 色條與右圖之間留空間
        ax = fig.add_subplot(gs[0])
        ax_cut = fig.add_subplot(gs[1])
        ax_cut._lta_cutpanel = True                      # v2.102.0：多張圖開關叫它「✂ 切線圖」、✂ 切線選單可以收起
    else:
        ax = fig.add_subplot(111)
        ax_cut = None
    add_map(fig, ax, X, Y, Z, cmap, vlim, zl, under=under)
    ax.set_xlabel(xl)
    ax.set_ylabel(yl)
    if title:
        ax.set_title(title, fontsize=9)
    if origin_line and show_origin:
        ax.axvline(0, color="cyan", ls="--", lw=0.8, alpha=0.7, gid="nohover")
    elif suggest is not None and show_origin and np.isfinite(suggest):
        suggest_mark(ax, suggest)
    if ax_cut is None:
        return None

    X_axis = X[:, 0]
    state = {"lines": [], "marks": [], "xs": [], "n": 0, "sel": None, "offs": [], "step": 0.0,
             "slopes": [], "slope_arts": [], "sdrag": None, "post": None, "zl": zl}
    palette = colormaps["tab10"]
    ax_cut.set_xlabel(yl)
    ax_cut.set_ylabel(zl)

    def folded():
        return not ax_cut.get_visible()

    def cut_z(i):
        """第 i 條切線的值；有「再處理」（v2.159.0：再微分、log…）就先套上去。色圖本身不變。"""
        z = np.asarray(Z[i], float)
        return np.asarray(state["post"](np.asarray(Y[i], float), z), float) if state["post"] else z

    def cut_xz(i):
        """第 i 條切線要畫的 (x, z)：移除的跳點不留洞，線直接接到下一點（v2.216.0）。"""
        return GL.join(Y[i], cut_z(i))

    def hint():
        """一條切線都沒有：右邊寫一句怎麼加（v2.165.0，使用者 2026-12-26 的截圖：右邊空的一格）。只在螢幕上，不存進圖檔（legendhide）。"""
        old = state.pop("hint", None)
        if old is not None:
            old.remove()
        if not state["lines"]:
            state["hint"] = ax_cut.text(0.5, 0.5, "點一下色圖，\n這裡就畫那個位置的切線", transform=ax_cut.transAxes, ha="center", va="center",
                                        fontsize=10, color="0.55", gid="lta_screen")

    def restack():
        """右邊好幾條切線：自動等距（剛好不重疊）或照逐條平移的設定往上移。"""
        lines = state["lines"]
        if not stack or not lines:
            state["offs"], state["step"] = [0.0] * len(lines), 0.0
            for ln in lines:
                ln.set_ydata(ln.lta_raw)
                ln.lta_offset = 0.0
            ax_cut.set_ylabel(state["zl"])
            return
        from ..core import stacking
        offs, used = stacking.stack([ln.lta_raw for ln in lines], 0.0, stack.get("step", 0.0),
                                    stack.get("manual", ""), stack.get("auto", False))
        for ln, o in zip(lines, offs):
            ln.set_ydata(np.asarray(ln.lta_raw, float) + o)
            ln.lta_offset = o
        state["offs"], state["step"] = offs, used
        if any(offs):
            name, _, u = state["zl"].partition(" (")
            ax_cut.set_ylabel(f"{name} + shift ({u}" if u else f"{state['zl']} + shift")
        else:
            ax_cut.set_ylabel(state["zl"])

    def add_cut(x):
        i = int(np.argmin(np.abs(X_axis - x)))
        c = palette(state["n"] % 10)
        state["n"] += 1
        x_, z_ = cut_xz(i)
        ln, = ax_cut.plot(x_, z_, color=c, lw=1.3, label=at_text(X_axis[i], X_axis))
        ln.lta_raw = z_
        state["lines"].append(ln)
        if state.get("hint") is not None:
            hint()
        restack()
        state["xs"].append(float(X_axis[i]))
        if cut_marks:
            state["marks"].append(follow(ax.axvline(X_axis[i], color=c, lw=1.4, gid="nohover"), ax_cut))
            if folded():                                 # 切線圖收著：切線記著，色圖上不畫（打開就看得到；v2.130.0）
                state["marks"][-1].set_visible(False)
        ax_cut.relim()
        ax_cut.autoscale_view()
        ax_cut.legend(fontsize=7, title=getattr(ax_cut, "_lta_leg_title", None) or tex_safe(f"{cut_title} @ {xl}"), title_fontsize=7)
        select(len(state["lines"]) - 1)

    def untag():
        for a in state.pop("tags", ()):
            try:
                a.remove()
            except (ValueError, NotImplementedError):          # 已經跟著清掉了
                pass

    def tag():
        """選取的那條切線：Ic 在哪裡、多少（很小的峰肉眼看不到，要指出來）。"""
        untag()
        k = state.get("sel")
        if not peaks or k is None or not (0 <= k < len(state["xs"])) or k >= len(state["lines"]):
            return
        ln, out = state["lines"][k], []
        u, w = np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)
        high = np.nanmax(w) if np.isfinite(w).any() else 0.0
        mine = peaks.get(int(np.argmin(np.abs(X_axis - state["xs"][k]))), ())
        up = dict(rotation=90) if len(mine) > 2 else {}       # 好幾個 peak：字直著寫，不會疊在一起（v2.224.0）
        for at, text in mine:
            j = int(np.nanargmin(np.abs(u - at)))
            near = w[max(j - 2, 0):j + 3]
            top = float(np.nanmax(near)) if np.isfinite(near).any() else 0.0
            tall = top > 0.75 * high                          # 最高的那根：字寫在旁邊，不要超出圖
            out.append(ax_cut.annotate(text, (at, top), xytext=((4 if at < np.nanmean(u) else -4, 0) if up else (9, -3)) if tall else (0, 16), textcoords="offset points",
                                       ha=("left" if at < np.nanmean(u) else "right") if tall and up else "left" if tall else "center", va="top" if tall else "bottom", fontsize=7.5, **up, color=ln.get_color(), arrowprops=None if tall else dict(arrowstyle="-|>", lw=0.9, color=ln.get_color(), shrinkA=0, shrinkB=1), gid="nohover"))
        state["tags"] = out

    def select(k):
        """「選取」的切線畫粗一點（Delete 鍵刪的就是它）。"""
        state["sel"] = k
        tag()
        for j, ln in enumerate(state["lines"]):
            ln.set_linewidth(2.4 if j == k else 1.3)
        for j, mk in enumerate(state["marks"]):
            mk.set_linewidth(2.6 if j == k else 1.4)

    def remove_cut(k):
        """只刪掉第 k 條切線（色圖上的線和右邊的曲線一起）。"""
        if k is None or not (0 <= k < len(state["lines"])):
            return False
        state["lines"].pop(k).remove()
        if k < len(state["marks"]):
            state["marks"].pop(k).remove()
        state["xs"].pop(k)
        restack()
        leg = ax_cut.get_legend()
        if leg:
            leg.remove()
        if state["lines"]:
            ax_cut.relim()
            ax_cut.autoscale_view()
            ax_cut.legend(fontsize=7, title=getattr(ax_cut, "_lta_leg_title", None) or tex_safe(f"{cut_title} @ {xl}"), title_fontsize=7)
            select(min(k, len(state["lines"]) - 1))
        else:
            state["sel"] = None
            hint()
        return True

    def clear():
        for a in state["lines"] + state["marks"]:
            a.remove()
        untag()
        state.update(lines=[], marks=[], xs=[], n=0, sel=None)
        leg = ax_cut.get_legend()
        if leg:
            leg.remove()
        hint()

    if first_cut:
        add_cut(first_cut_x(X_axis, origin_line, zero_cut))
    else:
        hint()

    def refresh_legend():
        ax_cut.relim()
        ax_cut.autoscale_view()
        ax_cut.legend(fontsize=7, title=getattr(ax_cut, "_lta_leg_title", None) or tex_safe(f"{cut_title} @ {xl}"), title_fontsize=7)

    def mark_near(event, tol=7):
        """滑鼠附近（像素）的切線標記序號。"""
        best, k_best = tol, None
        for k, mk in enumerate(state["marks"] if not folded() else []):      # 看不到的切線不能被點到、拖走
            xd = mk.get_xdata()[0]
            px_, _ = ax.transData.transform((xd, 0))
            if abs(px_ - event.x) <= best:
                best, k_best = abs(px_ - event.x), k
        return k_best

    def line_near(event):
        """右邊切線圖上，滑鼠附近的那條曲線序號。"""
        best, k_best = None, None
        for k, ln in enumerate(state["lines"]):
            ln.set_pickradius(6)
            hit, info = ln.contains(event)
            if hit:
                return k
        return k_best

    def move_cut(k, x):
        i = int(np.argmin(np.abs(X_axis - x)))
        state["marks"][k].set_xdata([X_axis[i], X_axis[i]])
        state["xs"][k] = float(X_axis[i])
        ln = state["lines"][k]
        x_, ln.lta_raw = cut_xz(i)
        ln.set_data(x_, ln.lta_raw + getattr(ln, "lta_offset", 0.0))     # 拖曳中先用原本的平移，放開再重新等距
        ln.set_label(at_text(X_axis[i], X_axis))

    # ---- 只重畫切線面板：色圖畫一次存成背景，之後加 / 移 / 清切線都只重畫右邊那張和標記線
    fast = {"bg": None, "own": False, "size": None, "left": None}

    def _invalidate(event=None):
        if not fast["own"]:
            fast["bg"] = None

    def _capture(canvas):
        fig = canvas.figure
        old = getattr(canvas, "_lta_cut_cid", None)
        if old is not None and getattr(canvas, "_lta_cut_owner", None) is not on_mouse:
            try:
                canvas.mpl_disconnect(old)
            except Exception:
                _swallowed()
            old = None
        if old is None:
            canvas._lta_cut_cid = canvas.mpl_connect("draw_event", _invalidate)
            canvas._lta_cut_owner = on_mouse
        arts = [ax_cut] + state["marks"]
        for a in arts:
            a.set_animated(True)
        fast["own"] = True
        try:
            canvas.draw()                                   # 唯一一次整張重畫（含色圖）
            fast["bg"] = canvas.copy_from_bbox(fig.bbox)
            fast["size"] = canvas.get_width_height()
            fast["left"] = None
        finally:
            fast["own"] = False
            for a in arts:
                a.set_animated(False)

    def redraw(canvas):
        """把目前的切線狀態畫上去；不支援 blitting 時退回整張重畫。"""
        fig = canvas.figure
        try:
            if fast["bg"] is None or fast["size"] != canvas.get_width_height():
                _capture(canvas)
            canvas.restore_region(fast["bg"])
            fig.draw_artist(ax_cut)
            for mk in state["marks"]:
                ax.draw_artist(mk)
            canvas.blit(fig.bbox)
            renderer = canvas.get_renderer()
            left = ax_cut.get_tightbbox(renderer).x0          # 刻度字變寬 → 重新排版一次
            if fast["left"] is None:
                fast["left"] = left
            elif left < fast["left"] - 3:
                fast["bg"] = None
                canvas.draw_idle()
                return
            fast["own"] = True                                # 讓滑鼠讀值框拿到最新的畫面當背景
            try:
                from matplotlib.backend_bases import DrawEvent
                canvas.callbacks.process("draw_event", DrawEvent("draw_event", canvas, renderer))
            finally:
                fast["own"] = False
        except Exception:
            fast["bg"] = None
            canvas.draw_idle()

    def drag_frame(canvas, k):
        """拖曳中：其他切線也存成背景，每一步只畫被拖的那條線和標記（座標範圍變了才重畫右圖）。"""
        d = state["drag"]
        ln, mk = state["lines"][k], state["marks"][k]
        lims = (ax_cut.get_xlim(), ax_cut.get_ylim())
        try:
            if d.get("bg") is None or d.get("lims") != lims:
                if fast["bg"] is None or fast["size"] != canvas.get_width_height():
                    _capture(canvas)
                canvas.restore_region(fast["bg"])
                ln.set_animated(True)
                try:
                    canvas.figure.draw_artist(ax_cut)
                finally:
                    ln.set_animated(False)
                for j, m in enumerate(state["marks"]):
                    if j != k:
                        ax.draw_artist(m)
                d["bg"] = canvas.copy_from_bbox(canvas.figure.bbox)
                d["lims"] = lims
            canvas.restore_region(d["bg"])
            ax_cut.draw_artist(ln)
            ax.draw_artist(mk)
            canvas.blit(canvas.figure.bbox)
        except Exception:
            d["bg"] = None
            redraw(canvas)

    # ---- 任意方向的切線 / 量斜率（Ctrl + 拖曳）
    def _unit(label):
        return label[label.rfind("(") + 1:label.rfind(")")] if "(" in label and label.endswith(")") else ""
    s_unit = f"{_unit(yl) or '1'}/{_unit(xl) or '1'}"

    def profile(x0, y0, x1, y1, n=200):
        """沿著直線取色圖的值（最近的格點）。回傳 (快軸座標, 值)。"""
        xs_ = np.linspace(x0, x1, n)
        ys_ = np.linspace(y0, y1, n)
        Xa = np.asarray(X[:, 0], float)
        Ya = np.asarray(Y[0, :], float)
        ix = np.abs(Xa[None, :] - xs_[:, None]).argmin(axis=1)
        iy = np.abs(Ya[None, :] - ys_[:, None]).argmin(axis=1)
        return ys_, np.asarray(Z, float)[ix, iy]

    def add_slope(x0, y0, x1, y1, note=""):
        dx = x1 - x0
        m = (y1 - y0) / dx if dx else np.inf
        t = y0 - m * x0 if np.isfinite(m) else np.nan
        k = len(state["slopes"])
        art, = ax.plot([x0, x1], [y0, y1], "-", color="white", lw=1.6, gid="nohover")
        art.set_path_effects([__import__("matplotlib.patheffects", fromlist=["x"]).withStroke(linewidth=3.2,
                                                                                               foreground="black")])
        txt = ax.annotate(f"#{k + 1}", (x1, y1), color="white", fontsize=8, gid="nohover",
                          bbox=dict(boxstyle="round,pad=0.15", fc="black", alpha=0.55, lw=0))
        prof = None
        if abs(y1 - y0) > 1e-12 * max(abs(y0), abs(y1), 1):
            fy, fz = profile(x0, y0, x1, y1)
            if state["post"]:
                fz = state["post"](fy, fz)
            prof, = ax_cut.plot(fy, fz, ls=(0, (5, 2)), color="0.25", lw=1.2, label=f"斜線 #{k + 1}")
        state["slopes"].append(dict(x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1), m=float(m), t=float(t),
                                    note=note, unit=s_unit, xl=xl, yl=yl))
        state["slope_arts"].append((art, txt, prof))

    def remove_slope(k):
        if not (0 <= k < len(state["slopes"])):
            return False
        state["slopes"].pop(k)
        for a in state["slope_arts"].pop(k):
            if a is not None:
                a.remove()
        for j, (_, txt, prof) in enumerate(state["slope_arts"]):     # 重新編號
            txt.set_text(f"#{j + 1}")
            if prof is not None:
                prof.set_label(f"斜線 #{j + 1}")
        return True

    def slope_near(event, tol=7):
        for k, (art, _, _) in enumerate(state["slope_arts"]):
            art.set_pickradius(tol)
            if art.contains(event)[0]:
                return k
        return None

    def slope_notify():
        cb = getattr(on_mouse, "slopes_changed", None)
        if cb is not None:
            try:
                cb([dict(sl) for sl in state["slopes"]])
            except Exception:
                _swallowed()

    def _ctrl(event):
        mods = getattr(event, "modifiers", None) or ()
        return "ctrl" in mods or "control" in str(getattr(event, "key", "") or "")

    def on_mouse(event):
        """左鍵點一下：在那個位置加切線（右邊畫 IV）；在切線上按住（或按住拖曳）：把那條切線移到別的位置；
        右鍵：清除。Ctrl + 拖曳：畫一條任意方向的線（量斜率、右邊畫沿線的值）。"""
        canvas = event.canvas
        name = event.name
        sd = state.get("sdrag")
        if name == "button_press_event" and event.button == 1 and event.inaxes is ax and _ctrl(event) \
                and event.xdata is not None:
            ln_, = ax.plot([event.xdata, event.xdata], [event.ydata, event.ydata], "--", color="white", lw=1.4,
                           gid="nohover")
            state["sdrag"] = dict(x0=event.xdata, y0=event.ydata, art=ln_)
            return
        if sd is not None:
            if name == "motion_notify_event" and event.inaxes is ax and event.xdata is not None:
                sd["art"].set_data([sd["x0"], event.xdata], [sd["y0"], event.ydata])
                canvas.draw_idle()
                return
            if name == "button_release_event":
                state["sdrag"] = None
                sd["art"].remove()
                if event.inaxes is ax and event.xdata is not None and \
                        (abs(event.xdata - sd["x0"]) > 0 or abs(event.ydata - sd["y0"]) > 0):
                    add_slope(sd["x0"], sd["y0"], event.xdata, event.ydata)
                    refresh_legend()
                    slope_notify()
                fast["bg"] = None
                canvas.draw_idle()
                return
            return
        if name == "button_press_event" and event.button == 3 and event.inaxes is ax:
            k = slope_near(event)
            if k is not None:                          # 在斜線上按右鍵：刪掉那一條
                remove_slope(k)
                if state["lines"] or state["slopes"]:
                    refresh_legend()
                fast["bg"] = None
                canvas.draw_idle()
                slope_notify()
                return
        if name == "button_press_event":
            if event.button == 3 and event.inaxes is ax and folded():
                return                                 # 切線圖收著：右鍵不要把看不到的切線清掉
            if event.button == 3 and event.inaxes in (ax, ax_cut):
                k = mark_near(event, tol=9) if event.inaxes is ax else line_near(event)
                if k is not None:
                    remove_cut(k)                  # 在切線上按右鍵：只刪那一條
                elif event.inaxes is ax:
                    clear()                        # 色圖空白處按右鍵：全部清除
                else:
                    return
                redraw(canvas)
                notify()
                return
            if event.inaxes is not ax or event.xdata is None:
                return
            if event.button != 1:
                return
            k = mark_near(event)
            if k is not None:
                select(k)
            state["press"] = dict(x=event.x, y=event.y, t=time.time(), xdata=event.xdata, k=k)
            state["drag"] = None
            return
        press = state.get("press")
        if press is None:
            return
        if name == "motion_notify_event":
            if press["k"] is None:
                return
            d = state.get("drag")
            if d is None:
                held = time.time() - press["t"] >= 0.25
                moved = abs(event.x - press["x"]) > 6
                if not (held or moved):
                    return
                d = state["drag"] = dict(k=press["k"])
                lab_ = state["lines"][press["k"]].get_label()            # v2.157.0：這條切線上的 ◆ 轉折點先藏起來（拖的時候線一直在變；
                for mk_ in ax_cut.lines:                                 # 放開之後 notify → 介面照新的位置重標）
                    if (getattr(mk_, "_lta_kink", None) or ("",))[-1] == lab_:
                        mk_.set_visible(False)
            x = event.xdata if event.inaxes is ax else None
            if x is None:
                inv = ax.transData.inverted()
                x = inv.transform((event.x, event.y))[0]
                x = min(max(x, X_axis.min()), X_axis.max())
            move_cut(d["k"], x)
            untag()
            yk = np.asarray(state["lines"][d["k"]].get_ydata(), float)
            yk = yk[np.isfinite(yk)]
            lo, hi = sorted(ax_cut.get_ylim())
            if yk.size and (yk.min() < lo or yk.max() > hi):   # 超出範圍才放大（放開時再整理）
                ax_cut.relim()
                ax_cut.autoscale_view()
            drag_frame(canvas, d["k"])
            return
        if name == "button_release_event":
            state["press"] = None
            d, state["drag"] = state.get("drag"), None
            if d is not None:                      # 拖曳結束
                restack()
                refresh_legend()
                tag()
                redraw(canvas)
                notify()
                return
            if abs(event.x - press["x"]) <= 6 and abs(event.y - press["y"]) <= 6:
                if press["k"] is not None:         # 點在既有的切線上 → 只是選取它（Delete 鍵可刪）
                    select(press["k"])
                    redraw(canvas)
                    return
                add_cut(press["xdata"])            # 點在空白處 → 加切線
                redraw(canvas)
                notify()

    def remove_selected(canvas=None):
        """Delete 鍵：刪掉選取的那一條（最後加的、點過或拖過的）。回傳有沒有刪。"""
        k = state.get("sel")
        if k is None and state["lines"]:
            k = len(state["lines"]) - 1
        if not remove_cut(k):
            return False
        if canvas is not None:
            redraw(canvas)
        notify()
        return True

    def step_selected(canvas=None, d=1):
        """← / →：選取的那一條切線（沒選 = 最後加的）移到隔壁第 d 格的掃描位置（v2.106.0）。回傳新的位置或 None。"""
        k = state.get("sel")
        if k is None and state["lines"]:
            k = len(state["lines"]) - 1
        if k is None or not (0 <= k < len(state["lines"])):
            return None
        i = int(np.argmin(np.abs(X_axis - state["xs"][k])))
        j = min(max(i + int(d) * (1 if X_axis[-1] >= X_axis[0] else -1), 0), len(X_axis) - 1)
        if j == i:
            return None
        move_cut(k, X_axis[j])
        restack()
        refresh_legend()
        tag()
        try:
            ax_cut.relim()
            ax_cut.autoscale_view()
        except Exception:
            _swallowed()
        if canvas is not None:
            redraw(canvas)
        notify()
        return float(X_axis[j])

    def notify():
        cb = getattr(on_mouse, "changed", None)
        if cb is not None:
            try:
                cb(list(state["xs"]))
            except Exception:
                _swallowed()

    def set_cuts(xs):
        """換成指定的切線位置（介面用來還原上次的切線；空清單 = 沒有切線）。"""
        clear()
        for x in xs:
            try:
                add_cut(float(x))
            except (TypeError, ValueError):
                pass

    def set_post(fn=None, label=None):
        """切線圖的再處理（v2.159.0）：fn(x, y) → 新的 y（None = 拿掉）、label = 新的 Y 軸名稱。現在的切線、之後加的、拖的都套。"""
        state["post"], state["zl"] = fn, (label or zl) if fn else zl
        for ln, x in zip(state["lines"], state["xs"]):
            x_, ln.lta_raw = cut_xz(int(np.argmin(np.abs(X_axis - x))))
            ln.set_data(x_, ln.lta_raw + getattr(ln, "lta_offset", 0.0))
        for sl, (_a, _t, prof) in zip(state["slopes"], state["slope_arts"]):
            if prof is not None:
                fy, fz = profile(sl["x0"], sl["y0"], sl["x1"], sl["y1"])
                prof.set_data(fy, fn(fy, fz) if fn else fz)
        restack()
        ax_cut.relim()
        ax_cut.autoscale_view()
        tag()

    on_mouse.set_post = set_post
    on_mouse.cut_labels = (yl, zl)
    on_mouse.full_events = True        # 介面會把按下、移動、放開都交給它
    on_mouse.drag_ax = ax
    on_mouse.get_cuts = lambda: list(state["xs"])
    on_mouse.set_cuts = set_cuts
    on_mouse.remove_selected = remove_selected
    on_mouse.step_selected = step_selected
    on_mouse.curve_info = lambda: dict(
        key="curve_offsets", labels=[ln.get_label() for ln in state["lines"]],
        colors=[ln.get_color() for ln in state["lines"]], offsets=list(state["offs"]),
        step=(stack or {}).get("step") or state["step"], base=0.0,
        raws=[ln.lta_raw for ln in state["lines"]]) if stack is not None else None
    on_mouse.changed = None            # 介面設定：切線改變時呼叫 changed([x, …])，用來記住位置

    def set_slopes(lst):
        while state["slopes"]:
            remove_slope(len(state["slopes"]) - 1)
        for sl in lst or []:
            try:
                add_slope(float(sl["x0"]), float(sl["y0"]), float(sl["x1"]), float(sl["y1"]), sl.get("note", ""))
            except (KeyError, TypeError, ValueError):
                pass
        if state["lines"] or state["slopes"]:
            refresh_legend()

    def set_note(k, note):
        if 0 <= k < len(state["slopes"]):
            state["slopes"][k]["note"] = str(note)
            slope_notify()

    def recolor(cmap_name=None):
        """切線重新上色：None = tab10 輪流；色盤名稱 = 依位置由小到大漸層。"""
        n = len(state["lines"])
        if not n:
            return
        if cmap_name:
            cm = colormaps[cmap_name]
            order = np.argsort(np.argsort(state["xs"]))
            cols = [cm(0.1 + 0.8 * (o / max(n - 1, 1))) for o in order]
        else:
            cols = [palette(k % 10) for k in range(n)]
        for k, c in enumerate(cols):
            state["lines"][k].set_color(c)
            if k < len(state["marks"]):
                state["marks"][k].set_color(c)
        refresh_legend()
        fast["bg"] = None

    on_mouse.recolor = recolor
    on_mouse.get_slopes = lambda: [dict(sl) for sl in state["slopes"]]
    on_mouse.set_slopes = set_slopes
    on_mouse.remove_slope = lambda k: (remove_slope(k), slope_notify())[0]
    on_mouse.set_slope_note = set_note
    on_mouse.slopes_changed = None     # 介面設定：斜線改變時呼叫 slopes_changed([dict, …])
    on_mouse.axis_labels = (xl, yl, zl)
    return on_mouse




# ---------------------------------------------------------------------------
# 二極體效應（非互易）：Ic+ − |Ic−|
# ---------------------------------------------------------------------------
def current_step(I):
    """電流一格多大（SI；每一列的中位數）。"""
    d = np.abs(np.diff(np.asarray(I, float), axis=-1))
    d = d[np.isfinite(d) & (d > 0)]
    return float(np.median(d)) if d.size else 0.0


def diode_axis(ax, S, Icp, Icn_abs, scale, unit, step=0.0, s_label=""):
    """在 Ic 圖加右軸：ΔIc = Ic+ − |Ic−|（顯示單位）。回傳文字結果的幾行。
    step（電流一格，SI）：ΔIc 連續幾點都不超過一格 = 只是讀到哪一格的差別，不畫右軸（v2.134.0；以前放大到整張圖，看起來像很大的訊號）。"""
    d = (np.asarray(Icp, float) - np.asarray(Icn_abs, float))
    if not np.isfinite(d).any():
        return []
    top = float(np.nanmax(np.abs(np.concatenate([np.asarray(Icp, float), np.asarray(Icn_abs, float)]))))
    d = np.where(np.abs(d) <= 1e-9 * top, 0.0, d)        # 浮點誤差（1e-14 nA）不要被畫成二極體效應
    o = np.argsort(S)
    if step > 0:
        ds = d[o][np.isfinite(d[o])]
        run3 = [np.median(ds[k:k + 3]) for k in range(max(ds.size - 2, 1))]     # 連續三點的中位數：只跳一點的不算
        if np.max(np.abs(run3)) <= 1.01 * step and np.max(np.abs(ds)) > 0:
            return [f"二極體效應：看不出來（ΔIc = Ic+ − |Ic−| 都在電流一格 {step / scale:.3g} {unit} 左右，右軸不畫）"]
    ax_r = ax.twinx()
    ax_r.plot(*GL.join(S[o], d[o] / scale), "-", color=HU.ODD, lw=1.3, alpha=0.85, label="ΔIc = Ic+ − |Ic−|（右軸）")
    ax_r.axhline(0, color=HU.ODD, lw=0.7, ls=":", alpha=0.6, gid="nohover")
    ink = word_ink(HU.ODD, ax_r)
    ax_r.set_ylabel(f"ΔIc ({unit})" if unit else "ΔIc", color=ink)
    ax_r.tick_params(axis="y", color=HU.ODD, labelcolor=ink)
    m = float(np.nanmax(np.abs(d)))
    lim = 1.15 * m if m > 0 else (0.05 * top if top > 0 else scale)
    ax_r.set_ylim(-lim / scale, lim / scale)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax_r.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, fontsize=8)
    if m == 0:
        return ["二極體效應：Ic+ 和 |Ic−| 一樣（ΔIc ≈ 0）"]
    k = int(np.nanargmax(np.abs(d)))
    tot = Icp[k] + Icn_abs[k]
    eta = d[k] / tot if tot else np.nan
    return [f"二極體效應：|ΔIc| 最大 {d[k] / scale:+.4g} {unit} @ {at_label(s_label, S[k]) if s_label else f'{S[k]:+.4g}'}，"
            f"η = (Ic+ − |Ic−|)/(Ic+ + |Ic−|) = {eta * 100:+.1f}%"]


# ---------------------------------------------------------------------------
# Fraunhofer：Ic(B) = Ic₀ · |sin(π(B − B₀)/ΔB) / (π(B − B₀)/ΔB)|
# ---------------------------------------------------------------------------
PHI0 = 2.067833848e-15     # 磁通量子 h/2e (Wb)


def _sinc_abs(B, Ic0, B0, dB):
    x = np.pi * (B - B0) / dB
    with np.errstate(invalid="ignore", divide="ignore"):
        y = np.where(np.abs(x) < 1e-9, 1.0, np.sin(x) / x)
    return Ic0 * np.abs(y)


def fraunhofer_fit(B, Ic, lo=None, hi=None):
    """B（任意單位）、Ic → dict(Ic0, B0, dB, d_Ic0, d_B0, d_dB, r2, n, func, why, of)；擬合失敗回傳 None。
    lone = 整條不是干涉圖案（core/fraun.seen）：各頁不給 ΔB、有效面積，寫 core/fraun.lone 的說明。
    lo / hi：只用這個範圍的點（例如只擬合中央幾個 lobe）。
    起點不是猜的：所有可能的 ΔB 先掃過一遍（core/fraun.search，v2.178.0）。why = 這個 ΔB 為什麼不能信（空白 = 可以）；of = 範圍裡有幾個磁場（n 個有 Ic）。"""
    from ..core import fraun
    from ..core.lazy import curve_fit
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    ok = np.isfinite(B) & np.isfinite(Ic)
    if lo is not None:
        ok &= B >= lo
    if hi is not None:
        ok &= B <= hi
    of = int((np.isfinite(B) & (B >= (-np.inf if lo is None else lo)) & (B <= (np.inf if hi is None else hi))).sum())
    B, Ic = B[ok], Ic[ok]
    if len(B) < 6 or not np.nanmax(Ic) > 0:
        return None
    found = fraun.search(B, Ic)
    if not found:
        return None
    _r, dB, B0, a0 = found[0]
    Ic0 = float(np.max(Ic))
    span = B.max() - B.min()
    # 先把 Ic 正規化成 ~1（nA 等級的 Ic 和 μT 等級的 B 差 10¹¹ 倍，不正規化時 B₀、ΔB 會卡在初始猜測不動）
    y = Ic / Ic0
    try:
        popt, pcov = curve_fit(_sinc_abs, B, y, p0=[min(max(a0, 1e-3), 2.99), B0, dB], x_scale=[1.0, max(dB, 1e-300), max(dB, 1e-300)],
                               bounds=([0, B.min(), span / 200], [3.0, B.max(), span * 2]), maxfev=20000)
    except Exception:
        return None
    err = np.sqrt(np.clip(np.diag(pcov), 0, np.inf)) if pcov is not None and np.all(np.isfinite(pcov)) \
        else np.full(3, np.nan)
    popt = np.array([popt[0] * Ic0, popt[1], popt[2]])
    err = np.array([err[0] * Ic0, err[1], err[2]])
    pred = _sinc_abs(B, *popt)
    ss = float(np.sum((Ic - Ic.mean()) ** 2))
    r2 = 1 - float(np.sum((Ic - pred) ** 2)) / ss if ss > 0 else np.nan
    why = fraun.why(B, Ic, found)
    if why and len(B) < 0.8 * of:
        why += f"（{of} 個磁場只描到 {len(B)} 個）"
    lone = not fraun.seen(B, Ic, found, whole=True)          # v2.205.0：只有一個中央峰、沒有側峰 → 不是「不準」，是看不出有沒有干涉
    return dict(why=why, lone=lone, of=of, Ic0=float(popt[0]), B0=float(popt[1]), dB=float(abs(popt[2])), d_Ic0=float(err[0]),
                d_B0=float(err[1]), d_dB=float(err[2]), r2=r2, n=len(B), x=B, y=Ic, resid=Ic - pred,
                rmse=float(np.sqrt(np.mean((Ic - pred) ** 2))),
                func=lambda x, q=tuple(popt): _sinc_abs(np.asarray(x, float), *q))


def fraunhofer_width(f, unit=""):
    """fraunhofer_fit 的結果再看電流均不均勻（core/fraun.spread，和「超電流分布 J(x)」同一套；v2.180.0）。
    均勻的：不變。不均勻的：|sinc| 的 ΔB 會差（集中在兩邊差到幾倍、集中在中間大三成），面積、聚集因子跟著錯
    → f["dB"]、f["d_dB"] 換成照整個圖案算的，原本的留在 f["sinc_dB"]；f["odd"] = 一句說明；f["why"] 連「看不準」一起寫；f["r2_all"] = 不均勻的式子合不合。"""
    from ..core import fraun
    if f is None or "sinc_dB" in f:
        return f
    if f.get("lone"):
        f.update(sinc_dB=f["dB"], odd="", r2_all=f["r2"], why=fraun.lone(f["x"], f["y"], f["dB"], unit, f["of"]))
        return f
    q = fraun.spread(f["x"], f["y"], f["dB"], f["B0"])
    f["sinc_dB"], f["odd"], f["r2_all"] = f["dB"], "", f["r2"]
    if q["how"] == "free":
        half = 0.5 * (q["hi"] - q["lo"])
        f.update(dB=q["dB"], d_dB=max(half, f["d_dB"] if np.isfinite(f["d_dB"]) else 0.0), r2_all=q["r2"])
        f["odd"] = (f"電流不均勻{fraun.where(q)}：ΔB 照整個圖案算是 {q['dB']:.4g} {unit}（和「超電流分布 J(x)」同一套）；"
                    f"當成均勻的 |sinc|（虛線）是 {f['sinc_dB']:.4g} {unit}")
        unseen = f["why"].startswith(("只看得到中央峰", "第一個谷"))          # 看不到谷：不管均不均勻都推不出寬度
        f["why"] = f["why"] if unseen else fraun.width_doubt(q, f["sinc_dB"], unit)
    elif q["floor"] > 0.02 and q["tall"] > 0:                # 均勻、但是谷沒有到 0：連底一起擬合（不加底 ΔB 會大 2 %，虛線也對不上側峰）
        top, b0, d = float(np.max(f["y"])), f["B0"], q["dB"]
        f.update(dB=d, d_dB=f["d_dB"] * d / f["sinc_dB"], floor=q["floor"] * top, Ic0=(q["tall"] + q["floor"]) * top,
                 func=lambda x, w=(q["tall"] * top, b0, d), c=q["floor"] * top: c + _sinc_abs(np.asarray(x, float), *w))
        f["resid"] = f["y"] - f["func"](f["x"])
        ss = float(np.sum((f["y"] - f["y"].mean()) ** 2))
        f["r2"] = f["r2_all"] = 1 - float(np.sum(f["resid"] ** 2)) / ss if ss > 0 else np.nan
        f["rmse"], f["sinc_dB"] = float(np.sqrt(np.mean(f["resid"] ** 2))), d
    if q["how"] == "even" and not f["why"] and fraun.width_doubt(q, f["sinc_dB"], unit):      # 圖案和均勻的一樣，只是掃得不夠寬：提一下，不算不可信（量過：480 個圖案裡這種的沒有一個差超過 10%）
        f["loose"] = f"側峰看得不夠多：電流不均勻的話，ΔB 在 {q['lo']:.3g} ～ {q['hi']:.3g} {unit} 之間都說得通；多掃幾個側峰就分得出來"
    return f


def fraunhofer_rep(f, s_scale, unit, run=None, label=""):
    """擬合結果 → 統一格式的 rep（core/fitreport）：ΔB、B₀、Ic₀、A_eff 都有 ± 誤差。"""
    from ..core import fitreport as FR
    dB_T = f["dB"] * s_scale
    A = PHI0 / dB_T * 1e12 if dB_T > 0 else np.nan          # μm²
    dA = A * f["d_dB"] / f["dB"] if f["dB"] and np.isfinite(f["d_dB"]) else np.nan
    a = abs(f["Ic0"])
    cs, cu = (1e-3, "mA") if a >= 1e-3 else (1e-6, "μA") if a >= 1e-6 else (1e-9, "nA") if a >= 1e-9 else (1e-12, "pA")
    B0 = f["B0"] if abs(f["B0"]) > 1e-4 * f["dB"] else 0.0
    return FR.make("Fraunhofer 擬合", [
        FR.par("ΔB", f["dB"], f["d_dB"], unit), FR.par("B₀", B0, f["d_B0"], unit, offset=True),
        FR.par("Ic₀", f["Ic0"] / cs, f["d_Ic0"] / cs, cu), FR.par("A_eff", A, dA, "μm²")],
        k=3, r2=f["r2"], n=f["n"], rmse=f.get("rmse"), resid=f.get("resid"), rmse_unit=cu, rmse_scale=cs, run=run, label=label)


def fraunhofer_report(f, s_scale, unit, W_um=0.0, L_um=0.0):
    """擬合結果 → (文字, 結果卡)。s_scale：顯示單位 → T。"""
    dB_T = f["dB"] * s_scale
    A = PHI0 / dB_T if dB_T > 0 else np.nan                 # m²
    A_um2 = A * 1e12
    from ..core import fitreport as FR
    rep = fraunhofer_rep(f, s_scale, unit)
    f["rep"] = rep
    lines = FR.lines(rep, low_r2=False)        # R² 偏低時下面有更具體的說明（換 Dynes–Fulton、只擬合中央）
    lines.insert(5, "　　（有效面積 A_eff = Φ₀/ΔB）")
    if f.get("odd"):
        lines.insert(1, "　" + f["odd"])
    cards = [("ΔB", f"{f['dB']:.4g} {unit}"), ("A_eff", f"{A_um2:.4g} μm²")]
    if W_um > 0 and L_um > 0:
        Ageo = W_um * L_um
        F = A_um2 / Ageo
        lines.append(f"　幾何面積 W·L = {Ageo:.4g} μm² → 磁通聚集因子 F = A_eff / (W·L) = {F:.3g}")
        cards.append(("F", f"{F:.3g}"))
    if W_um > 0:
        wide = (PHI0 / (W_um * L_um * 1e-12)) / s_scale if L_um > 0 else np.nan
        narrow = 1.84 * PHI0 / (W_um * 1e-6) ** 2 / s_scale
        txt = f"　預期週期：寬接面 Φ₀/(W·L) = {wide:.4g} {unit}　·　窄接面 1.84Φ₀/W² = {narrow:.4g} {unit}" \
            if np.isfinite(wide) else f"　預期週期（窄接面）1.84Φ₀/W² = {narrow:.4g} {unit}"
        lines.append(txt)
        closer = None
        if np.isfinite(wide):
            closer = "窄接面" if abs(np.log(f["dB"] / narrow)) < abs(np.log(f["dB"] / wide)) else "寬接面"
            lines.append(f"　實測 ΔB 比較接近「{closer}」的公式")
        if closer != "寬接面":
            lines.append("　⚠ 很窄的接面（寬度小於電極的 Pearl 長度，薄膜常見）週期會改成 ΔB ≈ 1.84Φ₀/W²，"
                         "這時候 Φ₀/ΔB 不是真的面積，聚集因子也不能這樣算")
    if f.get("why"):
        lines.append(f"　⚠ 這個 ΔB 不可信：{f['why']}")
        if f["n"] < 0.8 * f["of"]:
            lines.append("　　先把沒描到的磁場補起來（調「切換電流怎麼判斷」、開平滑，或到「描出隨磁場變的 Ic」看哪裡描不到），再看 ΔB")
    elif f["n"] < 0.8 * f.get("of", 0):
        lines.append(f"　（{f['of']} 個磁場描到 {f['n']} 個：週期看得出來，缺的補起來會更準）")
    if f.get("floor"):
        lines.insert(1, f"　Ic 的谷沒有到 0（底大約 {fmt_current(f['floor'])}）：連這個底一起擬合")
    if f.get("loose"):
        lines.append("　" + f["loose"])
    if f["r2"] < 0.8 and not f.get("odd"):
        lines.append("　注意：R² 偏低，圖案可能不是理想的 sinc（電流分布不均勻、SQUID 形狀等）："
                     "可以試「超電流分布 J(x)（Dynes–Fulton）」，或用 Shift + 拖曳只擬合中央幾個 lobe")
    return lines, cards


def see_both(under, over):
    """兩條線幾乎重疊時，後畫的會把先畫的整條蓋住，看起來像少畫一條（v2.191.0）：先畫的改成粗一點的線＋大一點的空心點，從旁邊露出來。
    沒有重疊就不動。要在做圖例之前叫，圖例才會跟著變。→ 有沒有改。"""
    if under is None or over is None:
        return False
    (x, y), (u, v) = (np.asarray(ln.get_data(), float) for ln in (under, over))
    a, b = np.isfinite(x) & np.isfinite(y), np.isfinite(u) & np.isfinite(v)
    if a.sum() < 4 or b.sum() < 4:
        return False
    o = np.argsort(u[b], kind="stable")
    gap = np.abs(np.interp(x[a], u[b][o], v[b][o], left=np.nan, right=np.nan) - y[a])
    high = max(float(np.ptp(y[a])), float(np.ptp(v[b])), 0.05 * float(np.max(np.abs(y[a]))), 1e-300)
    if not np.isfinite(gap).any() or np.nanmean(gap < 0.015 * high) < 0.4:
        return False
    under.set(linewidth=over.get_linewidth() + 2.6, zorder=min(under.get_zorder(), over.get_zorder()) - 0.1)
    if under.get_marker() not in (None, "", "None", " "):
        under.set(markersize=over.get_markersize() + 3.4, markerfacecolor="none", markeredgewidth=1.1)
        if a.sum() > 150:                                                       # 點很密：空心點擠成一片，線粗一點就看得到
            under.set_marker("")
    return True
