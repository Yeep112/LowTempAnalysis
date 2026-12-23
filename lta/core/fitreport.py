"""擬合結果的統一格式（v2.125.0）。

以前每個擬合各寫各的：有的寫 ± 誤差、有的沒有；有的寫 R²、有的只寫點數；匯出的欄位名稱也都不一樣。
這裡把一個擬合整理成同一種 dict（下面叫 rep），文字、品質提醒、匯出的表都從它出來：

    rep = make("Fraunhofer 擬合", [par("ΔB", 1.234, 0.005, "mT"), …], y=Ic, pred=模型值, k=3, run=153)
    lines(rep)        → ["Fraunhofer 擬合（120 點，R² = 0.9987）", "　ΔB = 1.234 ± 0.005 mT", …, "　⚠ …"]
    line(rep)         → 一行的寫法（一次列很多筆 run 的分析用）
    Result(..., fits=[rep, …])     → table(fits)：每個參數一列，⊞ 數值表的「擬合參數」、匯出到資料夾時的 fit_params.csv

（不放進 Result.export：只有一張表的分析，「⇩ CSV」是直接問檔名，多一張表會變成問資料夾，打亂原本的用法。）

純 numpy，沒有 Tk、沒有 scipy（輕量：只是整理數字和文字）。
"""
from __future__ import annotations

import numpy as np

from .physics import fmt_pm

NAME = "擬合參數"          # 數值表裡的名稱
FILE = "fit_params"        # 匯出的檔名
COLS = ["fit", "run_id", "param", "value", "error", "unit", "R2", "RMSE", "n"]
# 品質提醒的門檻（寫在文字裡，使用者看得到是用什麼標準）
REL_ERR = 0.5        # ± 誤差 ≥ 數值的 50% → 這個參數定不準
MIN_DOF = 3          # 點數 − 參數個數 < 3 → 誤差不可靠
LOW_R2 = 0.8
CORR_WARN = 1.5       # 相鄰的殘差有相關、± 誤差低估超過這個倍數 → 提醒
CORR_MIN_N = 20


def stats(y, pred, k=0):
    """資料 y、模型值 pred、k 個自由參數 → dict(n, k, dof, r2, rmse)。NaN 的點不算。"""
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    ok = np.isfinite(y) & np.isfinite(pred)
    y, pred = y[ok], pred[ok]
    n = int(y.size)
    if n == 0:
        return dict(n=0, k=int(k), dof=0, r2=float("nan"), rmse=float("nan"))
    resid = y - pred
    ss = float(((y - y.mean()) ** 2).sum())
    return dict(n=n, k=int(k), dof=n - int(k),
                r2=1 - float(resid @ resid) / ss if ss > 0 else float("nan"),
                rmse=float(np.sqrt(np.mean(resid ** 2))))


def corr_factor(resid):
    """殘差前後相關 → ± 誤差大約低估幾倍（1 = 每一點獨立）。

    資料平滑過（或 lock-in 時間常數太長）時，相鄰的點帶同一份雜訊，獨立的點沒有那麼多，擬合的公式卻當成都獨立。
    算法：√(1 + 2Σρ_k)，ρ_k 是殘差的自相關，加到第一次 ≤ 0 為止；移動平均 w 點 → √w。模型不對（殘差有規律）時也會很大。"""
    r = np.asarray(resid, float)
    r = r[np.isfinite(r)]
    if r.size < CORR_MIN_N:
        return 1.0
    r = r - r.mean()
    v = float(r @ r)
    if v <= 1e-18 * r.size * float(np.nanmax(np.abs(np.asarray(resid, float))) or 1.0) ** 2:       # 殘差是常數（只剩捨入誤差）
        return 1.0
    tau = 1.0
    for k in range(1, r.size // 2):
        q = float(r[:-k] @ r[k:]) / v
        if q <= 0:
            break
        tau += 2 * q
    return float(np.sqrt(tau))


def par(name, value, err=None, unit="", fixed=False, bound=False, text=None, offset=False):
    """一個參數。value / err 用「要給人看的單位」（unit）。fixed：沒有擬合、固定的；bound：貼著擬合範圍的邊界。
    offset：位置 / 偏移量（B₀、截距…），本來就可能是 0 → 不看相對誤差。
    text：自己決定數值怎麼寫（例如自動選 nA / μA）；沒給就用 fmt_pm。"""
    v = float(value) if value is not None else float("nan")
    e = float(err) if err is not None else float("nan")
    return dict(name=str(name), value=v, err=e, unit=str(unit or ""), fixed=bool(fixed), bound=bool(bound), text=text,
                offset=bool(offset))


def make(name, params, y=None, pred=None, k=None, r2=None, n=None, rmse=None, rmse_unit="", rmse_scale=1.0,
         run=None, label="", notes=(), resid=None):
    """組成 rep。給 y、pred 就自己算 R²、RMSE、點數；已經算好的也可以直接給 r2 / n / rmse。
    resid：已經有殘差（照橫軸排好）就給，用來看相鄰的點有沒有相關（給了 y、pred 會自己算）。
    k：自由參數的個數（沒給 = 不是固定的參數有幾個）。rmse_scale：RMSE 除以多少才是 rmse_unit。"""
    params = [p for p in params if p is not None]
    if k is None:
        k = sum(1 for p in params if not p["fixed"])
    st = stats(y, pred, k) if y is not None and pred is not None else dict(n=0, k=int(k), dof=0, r2=float("nan"),
                                                                           rmse=float("nan"))
    if r2 is not None:
        st["r2"] = float(r2)
    if n is not None:
        st["n"] = int(n)
        st["dof"] = int(n) - int(k)
    if rmse is not None:
        st["rmse"] = float(rmse)
    if resid is None and y is not None and pred is not None:
        resid = np.asarray(y, float) - np.asarray(pred, float)
    return dict(name=str(name), params=params, run=run, label=str(label or ""), notes=list(notes),
                corr=corr_factor(resid) if resid is not None else 1.0,
                rmse_unit=str(rmse_unit or ""), rmse_scale=float(rmse_scale) or 1.0, **st)


def par_text(p):
    """「ΔB = 1.234 ± 0.005 mT」；固定的參數、貼邊界的參數後面註明。"""
    body = p["text"] if p["text"] else fmt_pm(p["value"], None if (p["fixed"] or p["bound"]) else p["err"], p["unit"])
    tail = "（固定）" if p["fixed"] else "（貼邊界）" if p["bound"] else ""
    return f"{p['name']} = {body}{tail}"


def quality(rep):
    """「（120 點，R² = 0.9987）」：有什麼寫什麼。"""
    bits = []
    if rep["n"]:
        bits.append(f"{rep['n']} 點")
    if np.isfinite(rep["r2"]):
        bits.append(f"R² = {rep['r2']:.4f}")
    return f"（{'，'.join(bits)}）" if bits else ""


def who(rep):
    """「run 153  4.2 K：」；標籤本來就是 run 編號時不重複寫。"""
    if rep["run"] is None:
        return ""
    lab = rep["label"] if rep["label"] and rep["label"] != f"run {rep['run']}" else ""
    return f"run {rep['run']}" + (f"  {lab}" if lab else "") + "："


def head(rep):
    return f"{who(rep)}{rep['name']}{quality(rep)}"


def rmse_text(rep):
    if not np.isfinite(rep["rmse"]):
        return ""
    u = f" {rep['rmse_unit']}" if rep["rmse_unit"] else ""
    return f"RMSE = {rep['rmse'] / rep['rmse_scale']:.3g}{u}"


def warnings(rep, low_r2=True):
    """品質提醒（沒有問題 = []）。low_r2=False：這個擬合自己有更具體的 R² 說明，不用這裡的。"""
    out = []
    free = [p for p in rep["params"] if not p["fixed"]]
    if rep["n"] and rep["dof"] < MIN_DOF:
        out.append(f"只有 {rep['n']} 個點擬合 {rep['k']} 個參數：± 誤差不可靠，點多一點再看")
    for p in free:
        if p["bound"]:
            out.append(f"{p['name']} 貼著擬合範圍的邊界：數值和誤差都不可信（調整範圍或換模型）")
        elif p["offset"] or not np.isfinite(p["err"]) or not np.isfinite(p["value"]) or p["err"] <= 0:
            continue
        elif p["err"] >= abs(p["value"]):
            out.append(f"{p['name']} 和 0 分不出來（± 誤差比數值還大）")
        elif p["err"] >= REL_ERR * abs(p["value"]):
            out.append(f"{p['name']} 的 ± 誤差是數值的 {abs(p['err'] / p['value']) * 100:.0f}%：這組資料定不準這個參數")
    if low_r2 and np.isfinite(rep["r2"]) and rep["r2"] < LOW_R2:
        out.append(f"R² = {rep['r2']:.3f} 偏低（< {LOW_R2:g}）：模型可能不適合這組資料，看殘差有沒有規律")
    if rep.get("corr", 1.0) >= CORR_WARN and any(np.isfinite(p["err"]) for p in free):
        out.append(f"相鄰的點殘差很像（資料平滑過，或模型不適合）：± 誤差大約低估 {rep['corr']:.1f} 倍")
    return out + [str(n_) for n_ in rep["notes"]]


def lines(rep, indent="　", low_r2=True, rmse=True):
    """好幾行的寫法：標題一行，每個參數一行，最後是 RMSE 和提醒。"""
    out = [head(rep)] + [indent + par_text(p) for p in rep["params"]]
    if rmse and rmse_text(rep):
        out.append(indent + rmse_text(rep))
    return out + [f"{indent}⚠ {w}" for w in warnings(rep, low_r2)]


def line(rep, sep="　", low_r2=True):
    """一行的寫法：「run 153  標籤：R_H = … Ω/T　n = … cm⁻²　（57 點，R² = 0.9991）」；提醒接在後面（⚠）。"""
    out = (who(rep) or f"{rep['name']}：") + sep.join(par_text(p) for p in rep["params"]) + (sep + quality(rep) if quality(rep) else "")
    w = warnings(rep, low_r2)
    return out + (f"{sep}⚠ " + "；".join(w) if w else "")


def rows(rep):
    """匯出的列：每個參數一列（COLS 的順序）。"""
    def num(v):
        return float(v) if v is not None and np.isfinite(v) else ""
    return [[rep["name"], rep["run"] if rep["run"] is not None else "", p["name"], num(p["value"]),
             "" if p["fixed"] else num(p["err"]), p["unit"], num(rep["r2"]), num(rep["rmse"] / rep["rmse_scale"]),
             rep["n"] or ""] for p in rep["params"]]


def table(reps):
    """Result.fits → (COLS, 列)；沒有擬合 → None。"""
    out = [r for rep in reps or [] if rep for r in rows(rep)]
    return (list(COLS), out) if out else None
