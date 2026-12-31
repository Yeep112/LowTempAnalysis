"""常用的物理換算（v2.81.0）：霍爾、SdH、過剩電流（OTBK / BTK）、T_c、RRR、Shapiro、擬合的 ± 誤差。

都是純 numpy，沒有 Tk；selftest 的 check_v281_physics 對照解析解。
"""
from __future__ import annotations

import numpy as np

E = 1.602176634e-19          # C
H = 6.62607015e-34           # J·s
KB = 1.380649e-23            # J/K
PHI0 = H / (2 * E)           # Wb
RK = H / E ** 2              # Ω（von Klitzing，25812.807 Ω）


# ---------------------------------------------------------------- 擬合（統一：值、± 誤差、殘差）
def linfit(x, y):
    """y = a·x + b，回傳 dict(a, b, da, db, dab = cov(a, b), x, y, resid, r2, n)；點不夠 → None。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if x.size < 3 or np.ptp(x) == 0:
        return None
    A = np.vstack([x, np.ones_like(x)]).T
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = y - A @ coef
    dof = max(x.size - 2, 1)
    s2 = float(resid @ resid) / dof
    try:
        cov = s2 * np.linalg.inv(A.T @ A)
        da, db, dab = float(np.sqrt(cov[0, 0])), float(np.sqrt(cov[1, 1])), float(cov[0, 1])
    except np.linalg.LinAlgError:
        da = db = dab = float("nan")
    ss = float(((y - y.mean()) ** 2).sum())
    return dict(a=float(coef[0]), b=float(coef[1]), da=da, db=db, dab=dab, x=x, y=y, resid=resid,
                r2=1 - float(resid @ resid) / ss if ss > 0 else float("nan"), n=int(x.size))


def fmt_pm(v, dv, unit="", digits=3):
    """「12.3 ± 0.4 μA」：誤差留兩位有效數字，數值跟著對齊；很大或很小的數字寫成 (2.01 ± 0.03)×10¹²。"""
    u = f" {unit}" if unit else ""
    if v is None or not np.isfinite(v):
        return "—"
    if dv is None or not np.isfinite(dv) or dv <= 0 or dv < 1e-7 * abs(v):
        return f"{v:.{digits + 1}g}{u}"
    e = int(np.floor(np.log10(max(abs(v), dv))))             # 誤差比數值大：照誤差的大小寫（以前會寫成 (3 ± 5316)×10⁻⁶）
    sc = 10.0 ** e if abs(e) >= 4 else 1.0
    vv, dd = v / sc, dv / sc
    nd = min(max(0, 1 - int(np.floor(np.log10(dd)))), 8)
    body = f"{vv:.{nd}f} ± {dd:.{nd}f}"
    if sc != 1.0:
        sup = str(e).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))
        return f"({body})×10{sup}{u}"
    return body + u


def sci(v, digits=2):
    """很大、很小的數字：18200 → 「1.8×10⁴」（一萬以下、千分之一以上照平常寫）。"""
    if v is None or not np.isfinite(v):
        return "—"
    if v == 0 or 1e-3 <= abs(v) < 1e4:
        return f"{float(f'{v:.{digits + 1}g}'):g}".replace("-", "−")
    e = int(np.floor(np.log10(abs(v) * (1 + 0.5 * 10.0 ** -digits))))
    return f"{v / 10.0 ** e:.{digits - 1}f}×10".replace("-", "−") + str(e).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))


RESID_ON = True          # ⚙ 設定 →「資料與輸出」→「擬合的圖在角落畫殘差小圖」（v2.125.0：可以關掉）
CORNERS = {"右下": (0.62, 0.05), "左下": (0.03, 0.05), "右上": (0.62, 0.72), "左上": (0.03, 0.72)}


def set_resid(on):
    global RESID_ON
    RESID_ON = bool(on)


def quiet_corner(ax, x, y, w=0.35, h=0.24, skip=()):
    """資料點最少的角落（"右下" / "左下" / "右上" / "左上"）：殘差小圖放那裡才不會蓋到資料。
    x、y 用圖上畫的單位；一樣少就照 右下 → 左下 → 右上 → 左上 的順序。skip：不要放的角落（例如圖例在那裡）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    best, least = "右下", None
    if x.size == 0:
        return best
    try:
        ax.get_xlim(), ax.get_ylim()                 # 先讓自動範圍算好，座標轉換才是對的
        fx, fy = ax.transAxes.inverted().transform(ax.transData.transform(np.column_stack([x, y]))).T
    except Exception:
        return best
    for name, (x0, y0) in CORNERS.items():
        if name in skip:
            continue
        n = int(((fx >= x0 - 0.03) & (fx <= x0 + w + 0.03) & (fy >= y0 - 0.05) & (fy <= y0 + h + 0.03)).sum())
        if least is None or n < least:
            best, least = name, n
    return best


def inset_fits(ax, min_w=1.6, min_h=1.2):
    """這張子圖夠不夠大（英吋）放角落的小圖。"""
    try:
        pos, fig = ax.get_position(), ax.figure
        return bool(pos.width * fig.get_figwidth() >= min_w and pos.height * fig.get_figheight() >= min_h)
    except (AttributeError, TypeError, ValueError):
        return False


def residual_inset(ax, x, resid, scale_x=1.0, scale_y=1.0, color="0.35", data=None, skip=(), min_w=1.6):
    """擬合的殘差：圖角落的一張小圖（v2.81.0）。回傳小圖的 ax；設定裡關掉了 → None。
    data=(x, y)（圖上畫的單位）：自動挑資料點最少的角落（v2.125.0）；沒給就放右下角（以前的位置）。"""
    if not RESID_ON:
        return None
    if not inset_fits(ax, min_w):                     # 子圖太小（好幾張擠在一起）：放不下，不畫（v2.129.0）
        return None
    loc = quiet_corner(ax, data[0], data[1], skip=skip) if data is not None else "右下"
    x0, y0 = CORNERS[loc]
    try:
        ins = ax.inset_axes([x0, y0, 0.35, 0.22])
    except Exception:
        return None
    ins.axhline(0, color="0.6", lw=0.6)
    ins.plot(np.asarray(x) / scale_x, np.asarray(resid) / scale_y, ".", ms=1.5, color=color, gid="nohover")
    ins.set_title("殘差", fontsize=6, pad=1)
    ins.tick_params(labelsize=5, length=2, pad=1)
    if loc.startswith("左"):                       # 左邊的角落：刻度數字放右邊，才不會疊到主圖的 y 軸
        ins.yaxis.tick_right()
    ins.patch.set_alpha(0.85)
    ins.set_zorder(5)
    ins.lta_inset = True
    ins.lta_corner = loc
    return ins


# ---------------------------------------------------------------- 霍爾、SdH、量子霍爾
def hall_density(RH):
    """霍爾係數 R_H = dR_xy/dB (Ω/T) → 二維載子濃度 n (m⁻²)；正 = 電洞、負 = 電子（照 R_xy 的符號慣例）。"""
    return 1.0 / (E * RH) if RH else float("nan")


def mobility(n, rho_sq):
    """μ = 1 / (e·|n|·ρ□)，m²/(V·s)。"""
    return 1.0 / (E * abs(n) * rho_sq) if n and rho_sq else float("nan")


def sdh_density(BF, g=4):
    """SdH 頻率 B_F (T) → n = g·e·B_F / h (m⁻²)；石墨烯 g = 4、一般 2DEG g = 2。"""
    return g * E * BF / H


def filling(n, B):
    """填充因子 ν = n·h / (e·B)。"""
    return n * H / (E * B)


def plateau_R(nu):
    """量子霍爾平台的電阻 h / (ν e²)。"""
    return RK / nu


# ---------------------------------------------------------------- Shapiro
def shapiro_V(n, f_hz):
    return n * H * f_hz / (2 * E)


# ---------------------------------------------------------------- 過剩電流（BTK / OTBK）
def btk_excess(Z, n=4000):
    """BTK（NS，T = 0）的 e·I_exc·R_N / Δ（Z = 0 → 4/3）。"""
    Z = float(abs(Z))
    x1 = np.linspace(0, 1, n, endpoint=False) + 0.5 / n                 # E < Δ
    A1 = 1.0 / (x1 ** 2 + (1 - x1 ** 2) * (1 + 2 * Z ** 2) ** 2)
    g1 = (1 + Z ** 2) * (1 + A1 - (1 - A1)) - 1
    t = np.linspace(0, 12, n, endpoint=False) + 6.0 / n                # E > Δ：E = Δ·cosh t
    x2 = np.cosh(t)
    s = np.sqrt(x2 ** 2 - 1) / x2
    u2, v2 = 0.5 * (1 + s), 0.5 * (1 - s)
    gam = u2 + Z ** 2 * (u2 - v2)
    A2 = u2 * v2 / gam ** 2
    B2 = (u2 - v2) ** 2 * Z ** 2 * (1 + Z ** 2) / gam ** 2
    g2 = (1 + Z ** 2) * (1 + A2 - B2) - 1
    return float(g1.sum() / n + (g2 * np.sinh(t)).sum() * (12.0 / n))


def excess_ratio(Z, sns=True):
    """e·I_exc·R_N / Δ；SNS（OTBK）≈ 2 × NS（Z = 0 → 8/3）。"""
    return (2.0 if sns else 1.0) * btk_excess(Z)


def z_from_excess(ratio, sns=True):
    """量到的 e·I_exc·R_N/Δ → (Z, 透明度 D = 1/(1+Z²))；比 Z = 0 還大 → (0, 1)；≤ 0 → (inf, 0)。"""
    if not np.isfinite(ratio) or ratio <= 0:
        return float("inf"), 0.0
    if ratio >= excess_ratio(0.0, sns):
        return 0.0, 1.0
    lo, hi = 0.0, 20.0
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        if excess_ratio(mid, sns) > ratio:
            lo = mid
        else:
            hi = mid
    Z = 0.5 * (lo + hi)
    return Z, 1.0 / (1.0 + Z * Z)


def bcs_gap(Tc):
    """BCS：Δ(0) = 1.764·k_B·T_c（J）。"""
    return 1.764 * KB * Tc


# ---------------------------------------------------------------- T_c、RRR
def point_noise(y):
    """一條平滑曲線上每個點的雜訊（σ）：相鄰三點的二次差，用中位數（跳點、彎曲的地方不影響）。不到 5 點 → NaN。"""
    y = np.asarray(y, float)
    y = y[np.isfinite(y)]
    if y.size < 5:
        return float("nan")
    return 1.4826 * float(np.median(np.abs(y[:-2] - 2 * y[1:-1] + y[2:]))) / np.sqrt(6)


def merge_T(T, R, rel=1e-3, floor=2e-4):
    """照溫度排好，把幾乎一樣的溫度（差不到 T 的 0.1 %、最少 0.2 mK）合成一點（平均）。回傳 (T, R, 每點由幾個合成)。

    隨時間記錄的 R(T) 一定有重複的溫度（溫度計解析度、停在某個溫度等穩定）：間距 0 或很小時 dR/dT 是無限大或全是雜訊，
    「轉變最陡的地方」會找到不相干的位置（v2.128.0 修正：解析度 10 mK 的合成資料，T_c 4.00 K 以前算成 3.2 K）。"""
    T, R = np.asarray(T, float), np.asarray(R, float)
    ok = np.isfinite(T) & np.isfinite(R)
    o = np.argsort(T[ok], kind="stable")
    T, R = T[ok][o], R[ok][o]
    cut, i = [], 0
    while i < T.size:
        cut.append(i)
        i = max(i + 1, int(np.searchsorted(T, T[i] + max(abs(T[i]) * rel, floor), side="left")))
    if not cut:
        return T, R, np.zeros(0)
    n = np.diff(np.r_[cut, T.size])
    return np.add.reduceat(T, cut) / n, np.add.reduceat(R, cut) / n, n


def _left_over(T, R, RN):
    """轉變完還剩下的電阻（接點電阻、只有一部分超導）：低溫那一段是平的才算；還在往下掉、或幾乎到 0 → 0。"""
    m = max(3, T.size // 30)
    if T.size < 4 * m or not RN > 0:
        return 0.0
    a, b = float(np.median(R[:m])), float(np.median(R[m:2 * m]))
    return a if 0.05 * RN < a < 0.9 * RN and abs(b - a) < 0.1 * (RN - a) else 0.0


def _crossing(T, R, i, lv, RN, left=0.0):
    """R 跨過 lv·RN 的溫度：第 i 點附近的一整段，擬合「T 對 ln(r/(1−r))」的直線（r = R/RN；轉變的形狀在這個座標裡接近直線，
    所以可以用寬一點的範圍、T 當縱軸：溫度有雜訊時這個方向才不會偏）。範圍從窄的開始，不到 5 點才放寬。
    → (T, ±, dT/dR)；不到 4 點或斜率不對 → None（照兩點內插）。
    left：轉變完還剩下的電阻（v2.205.0）——低溫那一段平的不是轉變，以前也拿來擬合，剩三成、點少的時候 T_c = 4 K 寫成 6.5 K。"""
    if not RN > left or lv * RN <= left:
        return None
    r, lv = (R - left) / (RN - left), (lv * RN - left) / (RN - left)
    ok = (r > 0.02) & (r < 0.98)
    u = np.full(R.size, np.nan)
    u[ok] = np.log(r[ok] / (1 - r[ok]))
    u0 = np.log(lv / (1 - lv))
    idx = []
    for hw in (0.6, 1.0, 1.5):
        idx = []
        for rng_ in (range(i, -1, -1), range(i + 1, T.size)):
            miss = 0
            for q in rng_:
                if ok[q] and abs(u[q] - u0) <= hw:
                    idx.append(q)
                    miss = 0
                else:
                    miss += 1
                    if miss >= 5:                          # 連續 5 點都在範圍外：離開轉變了（不要拿到另一個轉變的點）
                        break
        if len(idx) >= 5:
            break
    if len(idx) < 4:
        return None
    k = np.array(sorted(idx))
    f = linfit(u[k] - u0, T[k])
    if f is None or f["a"] <= 0:
        return None
    small = {2: 1.32, 3: 1.2, 4: 1.14}.get(k.size - 2, 1.0)      # 點少：t 分布的 68 % 比 1σ 寬
    return f["b"], f["db"] * small, f["a"] / ((RN - left) * lv * (1 - lv))


def tc_detail(T, R, RN=None, levels=(0.1, 0.5, 0.9)):
    """R(T) → dict(T = {0.1: T…}, err = {0.1: ±…}, RN, dRN, sigma, n_in)。
    T：R 到 RN 的 10 / 50 / 90 % 的溫度，從低溫往上找第一次跨過。RN 沒給：轉變最陡的地方往上、dR/dT 掉到 5 % 那一點的 R。
    err：附近的點夠多（≥ 4）時看那一段實際的散佈（含溫度波動）；不夠時用 R 的雜訊 ÷ 斜率。都加上 RN 的誤差；
    **不含**溫度計校正、降溫太快的遲滯。
    n_in：轉變裡面（10～90 %）有幾個點。left：轉變完還剩下幾成（0 = 有掉到 0）。"""
    out = dict(T={}, err={}, RN=float("nan"), dRN=float("nan"), sigma=float("nan"), n_in=0, left=0.0)
    T, R, cnt = merge_T(T, R)
    if T.size < 5:
        return out
    d2 = np.abs(R[:-2] - 2 * R[1:-1] + R[2:]) / np.sqrt(1 / cnt[:-2] + 4 / cnt[1:-1] + 1 / cnt[2:])
    sig1 = 1.4826 * float(np.median(d2))                         # 原本一個點的雜訊（用中位數：轉變那幾點的彎曲不影響）
    sig = sig1 / np.sqrt(cnt)                                    # 合成之後每一點的
    dRN = 0.0
    if RN is None:                                  # 轉變最陡的地方往上，dR/dT 掉到峰值 5 % 的那一點 = 正常態的開始
        w = max(3, T.size // 50) | 1
        Rs = np.convolve(np.r_[np.full(w // 2, R[0]), R, np.full(w // 2, R[-1])], np.ones(w) / w, mode="valid")
        d = np.gradient(Rs, T)
        kp = int(np.nanargmax(d))
        rest = d[kp + w + 1:]                        # v2.205.0：上面的金屬電阻本來就一路變大（從 300 K 開始降溫的）→ 掉到「上面的斜率」附近就算，
        bg = float(np.median(rest)) if rest.size >= 4 else 0.0      # 不然永遠掉不到 5 %，R_N 會取到最高溫（T_c = 7 K 的 NbSe₂ 寫成 140 K）
        thr = bg + 0.05 * (d[kp] - bg) if bg > 0.04 * d[kp] else 0.05 * d[kp]
        after = np.flatnonzero(d[kp:] < thr)
        k = kp + int(after[0]) if after.size else T.size - 1
        up = np.flatnonzero((T >= T[k]) & (T <= T[k] + 0.5 * (T[k] - T[kp])))      # v2.132.0：那一點往上一小段取中位數
        near = R[up] if up.size >= 3 else R[k:k + 1]                                # （只取一點時，溫度有雜訊會挑早了、R_N 偏小）
        RN = float(np.median(near)) if up.size >= 3 else float(Rs[k])
        # ×2：挑哪一點也會被雜訊影響（重複模擬的散佈大約是平均誤差的兩倍）；再加上這一小段裡還在爬升的量
        dRN = 2 * float(sig[k]) / np.sqrt(max(w, near.size))
        if up.size >= 6:
            h = up.size // 2
            dRN = float(np.hypot(dRN, 0.5 * abs(np.median(near[h:]) - np.median(near[:h]))))
    pos, left = {}, _left_over(T, R, float(RN))
    out["left"] = left / float(RN) if RN else 0.0
    for lv in levels:
        y = lv * RN
        k = np.flatnonzero((R[:-1] < y) & (R[1:] >= y))
        if not k.size:
            continue
        i = int(k[0])
        pos[lv] = i
        f = (y - R[i]) / (R[i + 1] - R[i])
        out["T"][lv] = float(T[i] + f * (T[i + 1] - T[i]))
        a, b = max(i - 1, 0), min(i + 3, T.size)                 # 斜率用附近四點，不被單一點的雜訊帶走
        slope = float(np.polyfit(T[a:b] - T[i], R[a:b], 1)[0])
        noise = np.hypot((1 - f) * sig[i], f * sig[i + 1])
        out["err"][lv] = float(np.hypot(noise, lv * dRN) / slope) if slope > 0 else float("nan")
        loc = _crossing(T, R, i, lv, float(RN), left)
        if loc is not None and slope > 0:                # v2.132.0：轉變裡的點夠多 → 用附近一整段，誤差看實際的散佈
            out["T"][lv] = float(loc[0])                        # （溫度計自己的雜訊、溫度波動也在裡面；以前只算 R 的雜訊，低估好幾倍到幾十倍）
            res = 0.03 * float(np.median(np.diff(T[max(i - 3, 0):i + 4])))       # 溫度的解析度（捨入誤差每一筆都一樣，散佈看不出來）
            out["err"][lv] = float(np.sqrt(loc[1] ** 2 + (lv * dRN * loc[2]) ** 2 + res ** 2))
        elif slope > 0:                                    # 轉變裡沒幾個點：兩點之間是直線只是假設，差多少看間隔
            out["err"][lv] = float(np.hypot(out["err"][lv], 0.15 * (T[i + 1] - T[i])))
    if 0.1 in pos and 0.9 in pos:
        out["n_in"] = max(pos[0.9] - pos[0.1], 0)
    out.update(RN=float(RN), dRN=float(dRN), sigma=sig1)
    return out


def tc_levels(T, R, RN=None, levels=(0.1, 0.5, 0.9)):
    """R(T) → ({0.1: T, 0.5: T, 0.9: T}, RN)；要 ± 誤差用 tc_detail。"""
    d = tc_detail(T, R, RN, levels)
    return d["T"], d["RN"]
