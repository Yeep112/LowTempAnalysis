"""lock-in 量測一次看三張：直流 V–I、dV/dI（lock-in 讀數 ÷ 交流激發）、相位（v2.70.0，使用者 2026-12-17）。

同一筆 run 通常有三個量測值：meas_voltage_K2（直流電壓）、meas_voltage_Lockin1（lock-in 的振幅）、meas_voltage_Lockin1_P（相位）。
交流激發照 core/pipeline.lockin_amp 的順序自動找：這一筆手動填的 → 量測時的儀器設定（appl_current_AC）→ 實驗名稱的
Iac=… / lockin_1e-9 → 資料庫檔名的 lockin_1e-9 → 1 nA（並提醒）。
橫軸可以換成直流電壓：每一點的 dV/dI（lock-in）對到同一點量到的直流 V（看 MAR、能隙用，不用積分）。
這個功能直接讀原始的三個通道（不經過「🧪 資料處理」）。
"""
from __future__ import annotations

import re

import numpy as np

from ..core import pipeline as PL
from ..core.measurement import is_lockin_name, si_scale
from ..core.registry import LOCKIN_AMP, P, Result, analysis

NAME = "lock-in 三張（V–I、dV/dI、相位）"
PANELS = ["三張都畫", "V–I + dV/dI", "dV/dI + 相位", "只畫 dV/dI"]
XAXES = ["I（施加的電流）", "V（直流電壓：dV/dI 對 V）"]
_PHASE_RE = re.compile(r"(_p|_phase|_theta|θ|_deg)$", re.I)


def channels(names, units):
    """(直流電壓, lock-in 振幅, 相位) 的量測值名稱；沒有的是 None。"""
    names = list(names or [])
    units = units or {}

    def unit(n):
        return str(units.get(n, "") or "").strip().lower()
    phase = [n for n in names if is_lockin_name(n) and (unit(n) in ("deg", "degree", "degrees", "°", "rad")
                                                        or _PHASE_RE.search(n))]
    amp = [n for n in names if is_lockin_name(n) and n not in phase and unit(n) == "v"]
    dc = [n for n in names if not is_lockin_name(n) and unit(n) == "v"]
    return (dc[0] if dc else None), (amp[0] if amp else None), (phase[0] if phase else None)


def _requires(info):
    return not getattr(info, "is_2d", False) and channels(info.measured, info.units)[1] is not None


def _col(ds, name):
    """(施加的電流, 這個量測值)：量測值分開存（tables）時用它自己的那幾列。"""
    x = ds.setpoints[0]
    tbl = (getattr(ds, "tables", None) or {}).get(name) or ds.data
    return np.asarray(tbl[x], float), np.asarray(tbl[name], float)


def amp_of(it):
    """這一筆的交流激發振幅和來源。"""
    return PL.lockin_amp({}, getattr(it.info, "exp_name", ""), LOCKIN_AMP.get(it.run_id), PL.auto_ac(it.info))


def dc_at(ds, dc, I):
    """直流電壓在電流 I 的值（直流和 lock-in 同一列存的就直接用；不然照電流內插）。"""
    Id, Vd = _col(ds, dc)
    if len(Id) == len(I) and np.allclose(Id, I, equal_nan=True):
        return Vd
    ok = np.isfinite(Id) & np.isfinite(Vd)
    o = np.argsort(Id[ok])
    return np.interp(I, Id[ok][o], Vd[ok][o], left=np.nan, right=np.nan)


@analysis("1D", NAME, group="看資料", icon="〰", order=35, modes=("current_bias",), requires=_requires, params=[
    P("panels", "畫哪幾張", PANELS[0], PANELS, tip="上下排、共用橫軸：直流 V–I、dV/dI（lock-in ÷ 交流激發）、相位"),
    P("lk_x", "橫軸", XAXES[0], XAXES,
      tip="V = 每一點的 dV/dI 對到同一點量到的直流電壓（K2）：看 MAR、能隙用；超導段會擠在 V = 0"),
    P("lk_offset", "dV/dI 疊圖平移（Ω/條，0 = 不平移）", 0.0, tip="好幾筆時 dV/dI 每一條往上移多少（Ω）"),
    P("phase_lim", "相位只畫 ±（度，0 = 全部）", 0.0,
      tip="正常態很遠的地方相位會亂跳（±180°），只看中間時填例如 30"),
], help="lock-in 量測一次看三張：直流 V–I、dV/dI = lock-in 讀數 ÷ 交流激發（自動找 appl_current_AC、名稱或檔名的 lockin_1e-9）、"
        "相位；橫軸可以換成直流電壓（dV/dI 對 V）。")
def lockin3(fig, items, p):
    show = {PANELS[0]: ("dc", "ac", "ph"), PANELS[1]: ("dc", "ac"), PANELS[2]: ("ac", "ph"),
            PANELS[3]: ("ac",)}.get(p.get("panels"), ("dc", "ac", "ph"))
    by_v = p.get("lk_x") == XAXES[1]
    rows, lines, warn = [], [], []
    data = []
    for it in items:
        ds = it.ds
        dc, ac, ph = channels(ds.dependents, ds.units)
        if ac is None:
            lines.append(f"run {it.run_id:>4}  沒有 lock-in 通道，略過")
            continue
        I, Vac = _col(ds, ac)
        amp, src = amp_of(it)
        if src == PL.LOCKIN_SRC_NONE:
            warn.append(it.run_id)
        Vdc = dc_at(ds, dc, I) if dc else None
        Iph, Ph = _col(ds, ph) if ph else (None, None)
        data.append(dict(it=it, I=I, R=Vac / amp, Vdc=Vdc, Iph=Iph, Ph=Ph, amp=amp, src=src, dc=dc, ph=ph))
    if not data:
        raise ValueError("選的資料沒有 lock-in 通道（名稱有 Lockin 的量測值）")
    if by_v and any(d["Vdc"] is None for d in data):
        raise ValueError("要用直流電壓當橫軸，這筆要有直流電壓的通道（例如 meas_voltage_K2）；橫軸改回「I」")
    show = tuple(k for k in show if k != "dc" or any(d["Vdc"] is not None for d in data))
    show = tuple(k for k in show if k != "ph" or any(d["Ph"] is not None for d in data)) or ("ac",)
    axes = fig.subplots(len(show), 1, sharex=True, squeeze=False)[:, 0]
    ax = dict(zip(show, axes))
    xs_all = np.concatenate([(d["Vdc"] if by_v else d["I"]) for d in data])
    sx, ux = si_scale(xs_all[np.isfinite(xs_all)], "V" if by_v else "A")
    sR, uR = si_scale(np.concatenate([d["R"] for d in data]), "Ω")
    off_step = float(p.get("lk_offset") or 0.0)
    for k, d in enumerate(data):
        it = d["it"]
        x = (d["Vdc"] if by_v else d["I"]) / sx
        off = k * off_step
        if "ac" in ax:
            ax["ac"].plot(x, d["R"] / sR + off / sR, color=it.color, lw=1.1, label=it.label)
        if "dc" in ax and d["Vdc"] is not None:
            sV, _uV = si_scale(np.concatenate([q["Vdc"] for q in data if q["Vdc"] is not None]), "V")
            ax["dc"].plot(x, d["Vdc"] / sV, color=it.color, lw=1.1, label=it.label)
        if "ph" in ax and d["Ph"] is not None:
            xp = (dc_at(it.ds, d["dc"], d["Iph"]) if by_v else d["Iph"]) / sx
            ax["ph"].plot(xp, d["Ph"], color=it.color, lw=0.9, label=it.label)
        R = d["R"]
        far = np.abs(d["I"]) > 0.7 * np.nanmax(np.abs(d["I"]))
        near = np.abs(d["I"]) < 0.05 * np.nanmax(np.abs(d["I"]))
        lines.append(f"run {it.run_id:>4}  {it.label:<14} I_ac = {d['amp']:.3g} A（{d['src']}）"
                     f"　dV/dI：零偏壓附近 {np.nanmedian(R[near]) if near.any() else np.nan:.4g} Ω、"
                     f"兩側 {np.nanmedian(R[far]) if far.any() else np.nan:.4g} Ω")
        rows += [[it.run_id, it.T, a, b, c] for a, b, c in
                 zip(d["I"], d["Vdc"] if d["Vdc"] is not None else np.full(len(R), np.nan), R)]
    xl = (f"V ({ux})（直流）" if by_v else f"I ({ux})")
    if "dc" in ax:
        sV, uV = si_scale(np.concatenate([q["Vdc"] for q in data if q["Vdc"] is not None]), "V")
        ax["dc"].set_ylabel(f"V_DC ({uV})")
    if "ac" in ax:
        ax["ac"].set_ylabel(f"dV/dI ({uR})" + ("  + shift" if off_step else ""))
    if "ph" in ax:
        ax["ph"].set_ylabel("相位 (°)")
        lim = float(p.get("phase_lim") or 0.0)
        if lim > 0:
            ax["ph"].set_ylim(-lim, lim)
    axes[-1].set_xlabel(xl)
    if len(data) > 1:
        axes[0].legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    hint = ""
    if warn:
        hint = (f"run {', '.join(map(str, warn[:4]))} 找不到交流激發（先用 1 nA）：資料庫檔名或實驗名稱加 lockin_1e-9，"
                "或「〰 每筆的激發振幅」填")
    head = ["dV/dI = lock-in 讀數 ÷ 交流激發 I_ac；I_ac 自動找：量測時的儀器設定（appl_current_AC）→ 名稱 / 檔名的 lockin_1e-9", ""]
    cards = [("I_ac", f"{data[0]['amp']:.3g} A")]
    return Result(text="\n".join(head + lines), hint=hint, cards=cards,
                  export={"lockin": (["run_id", "T_K", "I (A)", "V_DC (V)", "dV/dI (Ω)"], rows)})
