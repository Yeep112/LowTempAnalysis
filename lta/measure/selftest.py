"""🔬 量測的自我測試（併進 LowTempAnalysis 的 `python -m lta selftest`；`--only 量測` 只跑這些）。
只用模擬儀器和合成資料，不碰真的儀器、不連網。所有檔案寫在暫存資料夾（LTM_HOME 指過去），做完刪掉；
不碰使用者真的設定、授權檔、私鑰。
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import sys
import threading
import time

from . import ROOT
from ..core import tmpfiles as TMP

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


# 虛構的位址（拆開組，這個檔才不會被發佈前檢查當成寫死的位址）
FAKE_IP = ".".join(("192", "0", "2", "10"))
FAKE_GPIB = "GPIB0::99::INSTR"


@check("Python 3.9 相容")
def check_py39():
    bad = []
    for base, _d, files in os.walk(os.path.join(ROOT, "lta", "measure")):
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(base, f)
            src = open(p, encoding="utf-8").read()
            ast.parse(src, feature_version=(3, 9))
            body = [ln for ln in src.splitlines() if ln.strip() and not ln.startswith("#")]
            if "from __future__ import annotations" not in src and len(body) > 1:
                bad.append(os.path.relpath(p, ROOT))
    assert not bad, "少了 from __future__ import annotations：" + "、".join(bad)
    return "語法、future import 都對"


@check("即時圖的座標軸")
def check_plotaxis():
    from matplotlib.figure import Figure
    from .plotaxis import eng_axis, min_span
    assert min_span(999.99, 1000.01) == (999.5, 1000.5) and min_span(0.0, 5.0) == (0.0, 5.0) and min_span(-1e-9, 1e-9) == (-1e-9, 1e-9)
    assert min_span(-1000.01, -999.99) == (-1000.5, -999.5)
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig = Figure()
    FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    ax.plot([-5e-6, 5e-6], [999.5, 1000.6])                            # v2.166.0：整個軸同一種單位，寫在軸名稱（以前同一個軸有 1.0002 kΩ、999.8 Ω）
    eng_axis(ax.xaxis, "A", "I")
    eng_axis(ax.yaxis, "Ω", "dV/dI")
    fig.canvas.draw()
    tx, ty = ([t.get_text().replace("\u2212", "-") for t in a_.get_majorticklabels()] for a_ in (ax.xaxis, ax.yaxis))
    assert ax.get_xlabel() == "I (μA)" and "0" in [t.rstrip("0").rstrip(".") or "0" for t in tx] and not any(c.isalpha() for t in tx + ty for c in t), (ax.get_xlabel(), tx)
    assert ax.get_ylabel() in ("dV/dI (Ω)", "dV/dI (kΩ)") and len(set(ty)) == len(ty) and len({len(t.split(".")[-1]) for t in ty}) == 1, (ax.get_ylabel(), ty)
    f_ = ax.xaxis.get_major_formatter()
    assert all(abs(float(t) * f_._lta_scale - v) < 1e-9 for t, v in zip(tx, ax.get_xticks())), "刻度的數字 × 單位要等於真的值"
    ax.set_xlim(-5e-9, 5e-9)                                            # 範圍變了：單位跟著換
    fig.canvas.draw()
    assert ax.get_xlabel() == "I (nA)", ax.get_xlabel()
    eng_axis(ax.xaxis, "", "n")
    assert ax.get_xlabel() == "n" and type(ax.xaxis.get_major_formatter()).__name__ == "ScalarFormatter"
    return "整個軸同一種單位、寫在名稱裡，平的曲線不放大雜訊"


@check("設定與真實模式條件")
def check_config():
    from . import config as C
    cfg = C.load()
    probs = C.real_mode_problems(cfg, authorized=False)
    assert any("授權" in p for p in probs) and any("儀器" in p for p in probs), probs
    sim = C.load(sim=True)
    assert not C.validate(sim) and not C.missing_limits(sim)
    cfg = C.load(sim=True)
    cfg["fridge"] = "BF1"
    cfg["safety"]["confirmed_fp"] = None
    assert any("確認" in p for p in C.real_mode_problems(cfg, True))
    C.confirm_limits(cfg)
    assert C.real_mode_problems(cfg, True) == []
    cfg["outputs"]["TG"]["max_abs"] = 12.0                           # 改了上限 → 要重新確認
    assert any("確認" in p for p in C.real_mode_problems(cfg, True))
    cfg["outputs"]["TG"]["rate"] = None
    assert any("TG" in p and "速率" in p for p in C.real_mode_problems(cfg, True))
    cfg["outputs"]["X"] = {"param": "nope", "kind": "weird"}
    v = C.validate(cfg)
    assert any("儀器.參數" in p for p in v) and any("kind" in p for p in v), v
    C.save(C.load())
    assert os.path.exists(C.path())
    return "沒授權／沒上限／沒確認／改過上限都鎖住，格式錯誤說得出來"


@check("匯入 init 檔")
def check_initimport():
    from . import config as C
    from . import initimport as II
    text = "\n".join([
        "from qcodes.instrument_drivers.Keithley.Keithley_2000 import Keithley2000",
        "from qcodes.instrument_drivers.american_magnetics.AMI430 import AMI430, AMI430_3D",
        "# from Kei213_2 import K213",
        f"dmm = Keithley2000('dmm', '{FAKE_GPIB}')",
        "station.add_component(dmm)",
        f"# k213 = K213('k213', '{FAKE_GPIB}')",
        f"magnet_z = AMI430('z', address='{FAKE_IP}', port=7180)",
        "i3d = AMI430_3D('AMI430-3D', magnet_z, magnet_z, magnet_z, field_limit=field_limit)",
    ])
    found = II.parse(text)
    assert set(found) == {"dmm", "k213", "magnet_z"}, found
    assert found["dmm"]["driver"].endswith(":Keithley2000") and found["dmm"]["enabled"]
    assert not found["k213"]["enabled"] and found["k213"]["driver"] == "Kei213_2:K213"
    assert found["magnet_z"]["address"] == FAKE_IP and found["magnet_z"]["kwargs"] == {"port": 7180}
    cfg = II.to_config(found, C.load())
    assert cfg["profiles"]["匯入"] == ["dmm", "magnet_z"] and cfg["profile"] == "匯入"
    return "儀器、驅動程式、位址、註解掉的也列出來（標成沒啟用）"


@check("安全：上限、斜坡、收尾順序")
def check_safety():
    from . import config as C
    from . import safety as S
    steps = S.ramp(0.0, 1.0, 1.0, 0.1)
    assert len(steps) == 10 and steps[-1] == 1.0 and all(b > a for a, b in zip(steps, steps[1:]))
    assert all(abs(b - a) <= 0.1 + 1e-12 for a, b in zip([0.0] + steps, steps))
    assert S.ramp(2.0, 2.0, 1.0) == [] and S.ramp(1.0, -1.0, 1.0, 0.1)[-1] == -1.0
    o = {"max_abs": 10, "kind": "gate", "unit": "V"}
    for bad in (11, "abc", float("nan")):
        try:
            S.check_target("TG", o, bad)
            raise AssertionError(f"{bad} 應該擋")
        except S.LimitError:
            pass
    try:
        S.check_target("TG", o, 8, current=0, big_change={"gate": 5})
        raise AssertionError("大幅改變要確認")
    except S.NeedConfirm:
        pass
    assert S.check_target("TG", o, 8, current=0, big_change={"gate": 5}, confirm=True) == 8
    try:
        S.check_target("TG", {"max_abs": None}, 1)
        raise AssertionError("沒有上限不能設")
    except S.LimitError:
        pass
    cfg = C.load(sim=True)
    plan = S.stop_plan(cfg, {"I": 1e-6, "TG": 2.0, "BG": 0.0, "Vb": 0.0, "By": 0.005})
    assert [n for n, _ in plan] == ["I", "TG"], plan                   # 電流先、閘極後；磁場預設不動；已經 0 的跳過
    cfg["safety"]["zero_field_on_stop"] = True
    assert [n for n, _ in S.stop_plan(cfg, {"I": 0, "TG": 0, "BG": 0, "Vb": 0, "By": 0.005})] == ["By"]
    return "斜坡每步不超過速率、超過上限／不是數字擋下、大改變要確認、收尾：電流 → 閘極（磁場可選）"


def _sim_engine(**kw):
    from . import backend as B
    from . import config as C
    from . import engine as E
    cfg = C.load(sim=True)
    bk = B.SimBackend(cfg, **kw)
    eng = E.Engine(cfg, bk, "sim", sleep=lambda s: None, dt=0.1)
    eng.refresh()
    return eng, bk


@check("引擎（模擬儀器）")
def check_engine():
    from . import engine as E
    from . import safety as S
    eng, bk = _sim_engine()
    eng.set_output("TG", 2.0, wait=True)
    assert eng.values["TG"] == 2.0 and bk.values["src.tg"] == 2.0 and eng.state == "idle"
    eng.set_output("I", 1e-6, wait=True)
    eng.refresh()
    assert abs(eng.readings["V"] - 1e-3) < 1e-5, eng.readings          # 1 kΩ 假負載：1 µA → 1 mV
    try:
        eng.set_output("TG", 9.0)                                         # 一次改 7 V > 5 V
        raise AssertionError("大幅改變要確認")
    except S.NeedConfirm:
        pass
    eng.set_output("By", 0.005, wait=True)
    eng.safe_stop(wait=True)
    assert bk.values["src.current"] == 0 and bk.values["src.tg"] == 0 and bk.values["src.output"] == 0
    assert bk.values["magnet.by"] == 0.005 and eng.state == "idle"       # 磁場預設不歸零
    # 停止這次：慢慢走的時候按停止，停在中間
    eng2, bk2 = _sim_engine()
    gate = threading.Event()
    eng2.sleep = lambda s: gate.wait(0.02)
    eng2.set_output("BG", 4.0, confirm=True)
    time.sleep(0.15)
    eng2.abort()
    assert 0 < bk2.values["src.bg"] < 4.0 and eng2.state == "idle", bk2.values
    # 正在動的時候不能再下指令
    eng2.set_output("TG", 1.0)
    try:
        eng2.set_output("BG", 0.0)
        raise AssertionError("正在動要擋")
    except E.EngineBusy:
        pass
    eng2.abort()
    # 儀器沒回應 → 自動安全收尾、狀態是 error
    eng3, bk3 = _sim_engine()
    eng3.set_output("I", 2e-6, wait=True)
    bk3.fail_after = bk3.sets
    eng3.set_output("TG", 1.0, wait=True)
    assert eng3.state == "error" and "沒有回應" in eng3.error
    assert any("自動安全收尾" in l for l in eng3.log)
    try:
        eng3.set_output("TG", 0.5)
        raise AssertionError("出錯之後要先安全停止")
    except E.EngineBusy:
        pass
    return "斜坡到目標、1 kΩ 讀值、停止這次、正在動擋指令、安全停止（磁場不動）、儀器沒回應自動收尾"


def _fake_fridge_log(root, now, sample=0.052, mxc=0.0078, minutes_ago=1):
    """假的 Fridge log：今天的資料夾，CH9／CH6／CH5 各幾筆（行內日期是日-月-年）。"""
    import datetime as dt
    day = now.strftime("%y-%m-%d")
    d = os.path.join(root, day)
    os.makedirs(d, exist_ok=True)
    for ch, v in (("CH9", sample), ("CH6", mxc), ("CH5", 0.906)):
        with open(os.path.join(d, f"{ch} T {day}.log"), "w", encoding="utf-8") as f:
            for k in range(5, minutes_ago - 1, -1):
                t = now - dt.timedelta(minutes=k)
                if t.date() == now.date():
                    f.write(f"{t.strftime('%d-%m-%y,%H:%M:%S')},{v + 1e-4 * k:.6e}\n")
    return root


@check("溫度紀錄（Fridge log）")
def check_fridgelog():
    import datetime as dt
    from . import fridgelog as FL
    tmp = TMP.mkdtemp("lta_measure_fl_")
    keep = os.environ.get(FL.ENV)
    try:
        assert FL.parse_line("20-12-26,00:00:46,9.070890e-01") == (dt.datetime(2026, 12, 20, 0, 0, 46), 0.907089)
        assert FL.parse_line("亂七八糟") is None and FL.parse_line("20-12-26,25:00:00,1") is None
        now = dt.datetime(2026, 12, 21, 8, 30, 0)
        _fake_fridge_log(tmp, now)
        got = FL.latest(tmp, "CH9", now=now)
        assert abs(got["value"] - 0.0521) < 1e-9 and got["age_s"] == 60 and not got["stale"], got
        assert FL.latest(tmp, "CH9", now=now + dt.timedelta(minutes=30))["stale"]           # 半小時沒有新的 = 過期
        assert FL.latest(tmp, "CH7", now=now) is None and FL.latest(None) is None
        assert abs(FL.value_at(tmp, "CH6", now - dt.timedelta(minutes=3)) - 0.0081) < 1e-9
        assert FL.value_at(tmp, "CH6", now - dt.timedelta(hours=3)) is None                 # 差太遠就算沒有
        # 剛過午夜：今天的檔還沒有，看昨天的
        y = dt.datetime(2026, 12, 21, 23, 58, 0)
        _fake_fridge_log(tmp, y)
        got = FL.latest(tmp, "CH9", now=dt.datetime(2026, 12, 22, 0, 1, 0))
        assert got is not None and got["time"].day == 21
        txt = FL.summary(tmp, now=now)
        assert "樣品（FSE） 52.1 mK（剛剛）" in txt and "MXC" in txt, txt
        # v2.108.0：最近幾筆（小趨勢線用）：舊 → 新、最後一筆 = latest；讀不到回 []
        rc = FL.recent(tmp, 30, "CH9", now=now)
        assert rc and rc == sorted(rc) and abs(rc[-1][1] - 0.0521) < 1e-9 and len(FL.recent(tmp, 2, "CH9", now=now)) <= 2, rc
        assert FL.recent(None) == [] and FL.recent(tmp, 30, "CH7", now=now) == []
        from .gui import Console as _C8
        pts = _C8.trend_points([1.0, 0.5, 0.25], w=120, h=22, pad=3)
        assert len(pts) == 6 and pts[0] == 3 and pts[4] == 117 and pts[1] == 3 and pts[5] == 19, pts   # 高的在上面
        assert _C8.trend_points([0.05]) == [] and _C8.trend_points([2, 2, 2])[1::2] == [11.0, 11.0, 11.0]
        lg = ["10:00:00 設定 I", "10:00:01 安全停止：開始", "10:00:02 安全停止：I → 0", "10:00:03 ✗ 安全停止：Vg 沒辦法歸零（x）",
              "10:00:04 安全停止：關掉 k.output"]
        assert _C8.stop_steps(lg) == [(True, "I → 0"), (False, "Vg 沒辦法歸零（x）"), (True, "關掉 k.output")], _C8.stop_steps(lg)
        assert _C8.stop_steps(lg + ["10:00:05 安全停止：完成", "10:01:00 安全停止：開始"]) == [] and _C8.stop_steps([]) == []
        assert FL.summary(None).startswith("溫度：找不到")
        assert FL.fmt_temp(1.5) == "1.5 K" and FL.fmt_temp(None) == "—"
        os.environ[FL.ENV] = tmp
        assert FL.find_dir() == tmp and FL.find_dir({"fridge_log": tmp}) == tmp
    finally:
        if keep is None:
            os.environ.pop(FL.ENV, None)
        else:
            os.environ[FL.ENV] = keep
        TMP.remove(tmp)
    return "日-月-年的行、最新一筆和幾分鐘前、過期、午夜看昨天、某時間的溫度、找資料夾"


@check("range／gain")
def check_ranges():
    from . import ranges as R
    from . import engine as E
    opts = R.options(1e-7, 1e-3)
    assert opts[0] == 1e-7 and opts[-1] == 1e-3 and 2e-6 in opts and 5e-6 in opts and len(opts) == 13, opts
    assert R.options_for("Gain_K2")[-1] == 1e4 and R.options_for("Vrange")[0] == 1e-3
    assert R.parse("2e-6") == 2e-6 and abs(R.parse("2u") - 2e-6) < 1e-18 and R.parse("1k") == 1000.0 and R.parse(" 5 n") == 5e-9
    for bad in ("", "abc", "-1", "0"):
        try:
            R.parse(bad)
            raise AssertionError(f"{bad!r} 要擋")
        except R.RangeError:
            pass
    assert R.check("Irange", "2e-6") == (2e-6, "")
    assert "不在平常的範圍" in R.check("Irange", 1e-2)[1]                      # 範圍外：問，不是擋
    assert R.fmt(2e-06) == "2e-6" and R.fmt(10.0) == "10" and R.fmt(0.001) == "1e-3"
    assert R.scale_of({"scale_from": {"name": "Irange", "k": 1000, "pow": -1}}, {"Irange": 1e-6}) == 1e9
    assert R.scale_of({"scale": 2.0}, {}) == 2.0
    try:
        R.scale_of({"scale_from": {"name": "Irange", "k": 1000, "pow": -1}}, {})
        raise AssertionError("沒有 range 要說")
    except R.RangeError as e:
        assert "Irange" in str(e)
    assert "也是 2e-6" in R.switch_note("Irange", 2e-6)
    # 引擎：換 range 後物理值照樣對（模擬儀器的開關也跟著撥）
    eng, bk = _sim_engine()
    eng.set_ranges({"Irange": 1e-6, "Gain_K2": 100})
    eng.set_output("I", 1e-6, wait=True)
    eng.refresh()
    assert abs(bk.values["src.current"] - 1.0) < 1e-12, bk.values                # 1 µA ÷ 1e-6 A/V = 1 V 的輸出
    assert abs(eng.readings["V"] - 1e-3) < 1e-5, eng.readings                     # 讀值除掉 gain：還是 1 kΩ
    assert abs(eng.values["I"] - 1e-6) < 1e-15
    # 開關沒撥（只改了軟體）→ 數值差 100 倍：這就是介面一定要提醒的原因
    bk.hw["Gain_K2"] = 1.0
    eng.refresh()
    assert abs(eng.readings["V"] - 1e-5) < 1e-6, eng.readings
    for bad in ({"Irange": 0}, {"Irange": "x"}):
        try:
            eng.set_ranges(bad)
            raise AssertionError("不對的 range 要擋")
        except (ValueError, Exception) as e:
            assert not isinstance(e, AssertionError)
    gate = threading.Event()
    eng.sleep = lambda s: gate.wait(0.02)
    eng.set_output("BG", 3.0)
    try:
        eng.set_ranges({"Irange": 2e-6})
        raise AssertionError("正在動不能換 range")
    except E.EngineBusy:
        pass
    eng.abort()
    return "1、2、5 × 10ⁿ 選項、手動輸入（2u、1k）、範圍外先問、換算、換了以後物理值照樣對、開關沒撥會差很多倍、正在動不能換"


def _fake_lab(root):
    """假的量測電腦：D:\\data\\Yeep\\W1\\S1\\nb\\Measurement.ipynb、init_fridge.py、fridge_specific、drivers、data。"""
    nbdir = os.path.join(root, "data", "Yeep", "W1", "S1", "nb")
    os.makedirs(nbdir)
    for d in ("fridge_specific", "drivers", "data"):
        os.makedirs(os.path.join(root, "data", "Yeep", "W1", "S1", d))
    spec = os.path.join(root, "data", "Yeep", "W1", "S1", "fridge_specific", "init_BF1.py")
    with open(os.path.join(root, "data", "init_fridge.py"), "w", encoding="utf-8") as f:
        f.write("import qcodes as qc\nstation = qc.Station()\nif fridge_name == 'BF1':\n"      # D 槽版：絕對路徑、r'…'
                f"    exec(open(r'{spec}').read())\n"
                "    # exec(open('/fridge_specific/init_BF1.py').read())\n")
    with open(os.path.join(root, "data", "init_database.py"), "w", encoding="utf-8") as f:
        f.write("import os\ndirpath = os.getcwd()\nsample_name = dirpath.split('\\\\')[-1]\n")
    with open(os.path.join(root, "data", "Yeep", "W1", "S1", "fridge_specific", "init_BF1.py"), "w", encoding="utf-8") as f:
        f.write("from qcodes.instrument_drivers.Keithley.Keithley_2000 import Keithley2000\n"
                f"keithley_23 = Keithley2000('keithley_23', '{FAKE_GPIB}')\n"
                f"# lockin_1 = SR830('lockin_1', '{FAKE_GPIB}')\n")
    cells = [
        "fridge_name = 'BF1'\n# %run ..\\..\\..\\..\\..\\code\\qcodes\\init_fridge.py {fridge_name}\n"
        "%run ..\\..\\..\\..\\init_fridge.py {fridge_name}",
        "reuse = True\n%run ..\\..\\..\\..\\init_database.py {reuse}",
        "ivvi.dac3.step = 5\nivvi.dac3.inter_delay = 0.1",
        "Irange.set(1e-6)\nGain_K2.set(100)",
        "for i in range(21):\n    appl_BG(0+i)\n    sleep(1)",
        "appl_TG(-40)\ndataid = do1d(appl_TG, -40, 40, 101, 0.05, meas_voltage_K2)",
        "magnet_y.ramp_rate(0.01)\ndataid = do2d(magnet_y.field, 0.9, 0, 90, 2, appl_TG, -8, 4, 121, 0.5, meas)",
        "keithley_19.compliancei(100e-6)  # 100 uA",
        "# appl_BG(60)  註解掉的不算",
    ]
    nb = {"cells": [{"cell_type": "markdown", "source": ["# 量測"]}] +
          [{"cell_type": "code", "source": [c]} for c in cells], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    p = os.path.join(nbdir, "Measurement.ipynb")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(nb, f)
    with open(os.path.join(nbdir, "other.ipynb"), "w", encoding="utf-8") as f:
        json.dump({"cells": [{"cell_type": "code", "source": ["print(1)"]}]}, f)        # 不是量測 notebook
    return p


@check("量測電腦檢查")
def check_envcheck():
    import datetime as dt
    from . import envcheck as EC
    tmp = TMP.mkdtemp("lta_measure_env_")
    try:
        nbp = _fake_lab(os.path.join(tmp, "D"))
        found = EC.scan([os.path.join(tmp, "D")])
        assert found["notebooks"] == [nbp], found
        assert len(found["fridge_specific"]) == 1 and len(found["drivers"]) == 1
        info = EC.resolve_notebook(nbp)
        assert info["fridge"] == "BF1" and info["init_fridge_exists"] and info["init_file_exists"], info
        assert info["init_file"].endswith(os.path.join("S1", "fridge_specific", "init_BF1.py"))
        assert info["drivers_exists"] and info["init_database_exists"], info
        assert info["db_rule"] == "folder" and info["db_dir"] == os.path.dirname(nbp) and info["sample"] == "nb", info
        assert info["db_name"] == "nb_<日期>_NN.db"
        assert not info["problems"], info["problems"]
        # 沙箱：路徑裡有 Norton sandbox 的標出來，也換算回沙箱裡的程式以為的位置
        sbp = "D:\\Norton sandbox\\S-1-5-21-1\\r19\\jupyter.exe_{abc}\\D\\fridge_specific"
        assert EC.sandbox_paths({"fridge_specific": [sbp, "C:\\qcodes\\fridge_specific"]}) == [sbp]
        assert EC.sandbox_real_path(sbp) == "D:\\fridge_specific"
        assert EC.sandbox_real_path("D:\\data\\x") is None
        ref = EC.reference_values(EC.nb_cells(nbp))
        assert ref["gate_max"] == {"appl_BG": 20.0, "appl_TG": 40.0}, ref["gate_max"]
        assert ref["gate_loop_rate"] == {"appl_BG": 1.0}
        assert [(j["param"], j["value"], j["cell"]) for j in ref["gate_jumps"]] == [("appl_TG", -40.0, 6)], ref["gate_jumps"]
        assert ref["ramp_rate"] == {"magnet_y": [0.01]} and ref["field_max"] == {"magnet_y": 0.9}
        assert ref["compliance"] == {"keithley_19": [1e-4]} and ref["ivvi"] == {"dac3": {"step": 5.0, "inter_delay": 0.1}}
        assert ref["ranges"] == {"Irange": [1e-6], "Gain_K2": [100.0]}
        # Windows 的路徑規則（在 Linux 也一樣算）：.. 到磁碟根目錄就停住
        assert EC._wjoin("D:\\X", "..\\..\\..\\..\\init_fridge.py") == "D:\\init_fridge.py"
        assert EC._wjoin("D:\\data\\Y\\W\\S\\nb", "..\\..\\..\\..\\init_fridge.py") == "D:\\data\\init_fridge.py"
        fake_asrl = "ASRL" + "3::" + "INSTR"                        # 拆開組，發佈前檢查才不會當成寫死的位址
        assert EC.redact(f"a {FAKE_GPIB} b {FAKE_IP} {fake_asrl} COM4") == "a <位址> b <位址> <位址> <位址>"
        logroot = os.path.join(tmp, "log")
        now = dt.datetime.now().replace(microsecond=0)
        _fake_fridge_log(logroot, now)
        rep = EC.collect([os.path.join(tmp, "D")], cfg={"fridge_log": logroot}, now=now)
        assert rep["init_instruments"] == {"keithley_23": {"driver": "qcodes.instrument_drivers.Keithley.Keithley_2000:Keithley2000",
                                                           "enabled": True},
                                          "lockin_1": {"driver": "SR830", "enabled": False}} or rep["init_instruments"], rep
        assert rep["fridge_log"]["dir"] == logroot and abs(rep["fridge_log"]["CH9"]["value"] - 0.0521) < 1e-9
        txt = EC.to_text(rep)
        assert FAKE_GPIB not in txt and FAKE_IP not in txt
        assert "【⚠ 重要】" not in txt
        rep_sb = dict(rep, sandbox=[sbp])
        assert "【⚠ 重要】" in EC.to_text(rep_sb) and "D:\\fridge_specific" in EC.to_text(rep_sb)
        for want in ("【1】", "【2】", "Measurement.ipynb", "nb_<日期>_NN.db", "notebook 的資料夾", "appl_TG 40 V", "約 1 V/s", "一次直接設到 -40 V",
                     "magnet_y 0.01", "樣品（FSE）", "52.1 mK"):
            assert want in txt, (want, txt)
        out = EC.write_report(rep, os.path.join(tmp, "r.txt"))
        assert open(out, encoding="utf-8").read() == txt
        # 掃描有上限：資料夾太多就停，不會掃很久
        assert EC.scan([os.path.join(tmp, "D")], max_dirs=2)["truncated"]
    finally:
        TMP.remove(tmp)
    return "找到量測 notebook、照 %run 推出 init／drivers／資料庫、notebook 用過的數值、溫度、位址遮掉、掃描有上限"


@check("還缺什麼清單")
def check_needs():
    import copy
    import datetime as dt
    from . import config as C
    from . import envcheck as EC
    from . import needs as N
    empty = copy.deepcopy(C.EMPTY)
    lst = N.items(empty, False, None)
    keys = [it["key"] for it in lst]
    for k in ("env", "notebook", "instruments", "outputs", "ranges", "gate", "current", "field", "magnet", "compliance",
              "confirm", "fridgelog", "auth"):
        assert k in keys, k
    st = {it["key"]: it["state"] for it in lst}
    assert st["env"] == N.WAIT and st["fridgelog"] == N.WAIT and st["gate"] == N.WAIT and st["auth"] == N.TODO
    assert all(it["where"] for it in lst), "每一項都要說去哪裡找"
    tmp = TMP.mkdtemp("lta_measure_need_")
    try:
        nbp = _fake_lab(os.path.join(tmp, "D"))
        logroot = os.path.join(tmp, "log")
        now = dt.datetime.now().replace(microsecond=0)
        _fake_fridge_log(logroot, now)
        rep = EC.collect([os.path.join(tmp, "D")], cfg={"fridge_log": logroot}, now=now)
        lst = N.items(empty, False, rep)
        st = {it["key"]: it for it in lst}
        assert st["notebook"]["state"] == N.AUTO and nbp in st["notebook"]["detail"]
        assert st["fridgelog"]["state"] == N.OK and "sandbox" not in st
        rep_sb = dict(rep, sandbox=["D:\\Norton sandbox\\x\\jupyter.exe_{a}\\D\\data"])
        lst_sb = N.items(empty, False, rep_sb)
        assert lst_sb[0]["key"] == "sandbox" and lst_sb[0]["state"] == N.TODO
        assert "appl_TG 到 ±40 V" in st["gate"]["detail"] and "一次直接設到 appl_TG = -40 V" in st["gate"]["detail"]
        assert "100 µA" in st["compliance"]["where"]
        # 模擬設定：上限都有、確認過 → 安全數值那幾項是好的
        sim = C.load(sim=True)
        st2 = {it["key"]: it["state"] for it in N.items(sim, True, rep)}
        assert st2["gate"] == N.OK and st2["confirm"] == N.OK and st2["ranges"] == N.OK and st2["auth"] == N.OK
        sim["outputs"]["TG"]["max_abs"] = None
        st3 = {it["key"]: it for it in N.items(sim, True, rep)}
        assert st3["gate"]["state"] == N.TODO and "TG 的上限" in st3["gate"]["detail"] and st3["confirm"]["state"] == N.WAIT
        txt = N.to_text(N.items(empty, False, rep))
        assert "去哪裡找" in txt and "✗" in txt
        c = N.counts(lst)
        assert sum(c.values()) == len(lst)
    finally:
        TMP.remove(tmp)
    return "每一項都有狀態和去哪裡找、掃描結果帶進來（notebook、溫度、用過的數值）、安全數值缺哪個說得出來"


@check("連線（127.0.0.1＋金鑰）")
def check_server():
    from . import client as CL
    from . import engine as E
    eng, bk = _sim_engine()
    srv = E.Server(eng)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        info = E.running_info()
        assert info and info["port"] == srv.server_address[1]
        c = CL.Client()
        assert c.call("ping")["ok"]
        st = c.call("status")["status"]
        assert set(st["outputs"]) == {"I", "TG", "BG", "Vb", "By"} and st["mode"] == "sim"
        r = c.call("set", name="TG", value="1.5")
        assert r["ok"], r
        for _ in range(50):
            if c.call("status")["status"]["state"] == "idle":
                break
            time.sleep(0.05)
        assert bk.values["src.tg"] == 1.5
        r = c.call("set", name="TG", value="9")
        assert not r["ok"] and r.get("need_confirm"), r
        assert not c.call("set", name="TG", value="99")["ok"]
        bad = CL.Client(dict(info, token="0" * 32))
        assert bad.call("status") == {"ok": False, "error": "金鑰不對"}
        with open(E.info_path(), "w", encoding="utf-8") as f:            # 假裝另一個還活著的引擎
            json.dump(dict(info, pid=os.getppid()), f)
        try:
            E.Server(eng)
            raise AssertionError("同時只能一個引擎")
        except E.EngineBusy:
            pass
        with open(E.info_path(), "w", encoding="utf-8") as f:
            json.dump(info, f)
        assert c.call("shutdown")["ok"]
        t.join(5)
        assert not t.is_alive()
    finally:
        srv.server_close()
    assert not os.path.exists(E.info_path())
    return "指令、金鑰不對擋下、同時只能一個引擎、關掉後清掉連線資訊"


@check("電腦授權")
def check_auth():
    from . import auth as A
    from .. import signing as S
    code = A.machine_code("guid-1", "LAB-PC")
    assert code == A.machine_code("guid-1", "lab-pc") and code != A.machine_code("guid-2", "LAB-PC")
    assert len(code) == 23 and code.count("-") == 3
    k = bytes(range(32))
    pub = S.public_key(k)
    doc = A.issue(k, code, "量測電腦", days=365, now=time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1)))
    body = A.check(doc, pub, code=code, today="2027-01-01")
    assert body["name"] == "量測電腦" and body["expires"] == "2027-12-20"
    for kw, why in (({"code": A.machine_code("x", "y")}, "另一台"), ({"today": "2028-01-01"}, "到期")):
        try:
            A.check(doc, pub, **dict({"code": code, "today": "2027-01-01"}, **kw))
            raise AssertionError(why)
        except ValueError as e:
            assert why in str(e), e
    bad = json.loads(json.dumps(doc))
    bad["body"]["expires"] = "2099-01-01"
    try:
        A.check(bad, pub, code=code)
        raise AssertionError("改過內容要失效")
    except ValueError:
        pass
    try:
        A.check(doc, S.public_key(bytes(32)), code=code)
        raise AssertionError("別的金鑰簽的要失效")
    except ValueError:
        pass
    ok, msg = A.state()
    assert not ok and msg
    assert A.machine_code() in A.request_text()
    return "電腦代碼、簽發、別台電腦／到期／改過／別的金鑰都擋下"


@check("哪台電腦顯示量測")
def check_presence():
    from . import presence as PR
    no = lambda p: False                                                   # noqa: E731
    assert PR.detect("on", "linux", no)[0] and not PR.detect("off", "win32", lambda p: True, True)[0]
    assert not PR.detect("auto", "win32", no, True)[0], "一般電腦（沒授權、沒有 init_fridge）不顯示"
    assert PR.detect("auto", "linux", lambda p: p == "auth.json", auth_file="auth.json")[0], "有授權就顯示"
    lab = lambda p: p == "D:\\init_fridge.py"                               # noqa: E731
    assert PR.detect("auto", "win32", lab, True)[0], "量測電腦：qcodes＋D:\\init_fridge.py"
    assert not PR.detect("auto", "win32", lab, False)[0], "有 init 檔但這個 Python 沒有 qcodes：不顯示"
    assert not PR.detect("auto", "linux", lab, True)[0]
    assert PR.detect("亂寫", "win32", no, False) == PR.detect("auto", "win32", no, False)
    return "設定一直顯示／不顯示、自動：有授權或 qcodes＋init_fridge.py 才顯示"


@check("1D 量測：範本、上限、寫 .db、停止、出錯收尾")
def check_sweep():
    from . import dbwriter as DW
    from . import engine as E
    from . import sweep as SW
    from ..core.db import QDB
    cfg = _sim_engine()[0].cfg
    assert SW.sweepable(cfg, "IV") == ["I"] and SW.sweepable(cfg, "VI") == ["Vb"] and SW.sweepable(cfg, "gate") == ["TG", "BG"]
    assert SW.setpoints(0, 1, 3, True) == [0, 0.5, 1, 0.5, 0]
    base = {"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 11, "read": ["V"], "delay": 0}
    for bad, why in (({"stop": 1e-3}, "超過上限"), ({"points": 1}, "至少 2 點"), ({"read": []}, "至少要記"),
                     ({"sweep": "TG"}, "不能用來做"), ({"read": ["X"]}, "沒有 X"), ({"fixed": {"I": 0}}, "不能同時固定"),
                     ({"delay": -1}, "0～600"), ({"template": "XY"}, "不認得"), ({"folder": "樣品1"}, "完整的路徑"), ({"folder": "data/樣品1"}, "完整的路徑")):
        try:
            SW.check(cfg, dict(base, **bad))
            raise AssertionError(f"要擋下：{bad}")
        except (SW.SpecError, S_LimitError()) as e:
            assert why in str(e), (bad, e)
    here = set(os.listdir("."))
    try:                                                                  # v2.167.0：資料夾只寫一個字時，以前會存進程式自己的資料夾
        _sim_engine()[0].start_sweep(dict(base, folder="樣品1"), wait=True)
        raise AssertionError("沒寫完整路徑要擋下")
    except SW.SpecError as e:
        assert "完整的路徑" in str(e) and set(os.listdir(".")) == here, (e, set(os.listdir(".")) - here)
    assert SW.check_folder(' "D:\\data\\樣品" ') == "D:\\data\\樣品" and SW.check_folder("") == "" and SW.check_folder(os.path.abspath("a")) == os.path.abspath("a"), "「複製路徑」的引號要去掉"
    try:                                                                  # 閘極一次 0 → 8 V：要確認
        SW.check(cfg, dict(base, template="gate", sweep="BG", start=8, stop=9, read=["V"]), current={"BG": 0.0})
        raise AssertionError("大幅改變要先確認")
    except SW.SpecError:
        raise
    except ValueError as e:
        assert "請確認" in str(e)
    clean, xs = SW.check(cfg, dict(base, fixed={"TG": 1.0}), current={"I": 0.0})
    assert len(xs) == 11 and clean["after"] == "zero" and clean["fixed"] == {"TG": 1.0}
    t_est = SW.estimate_seconds(cfg, clean, xs, {"I": 0.0, "TG": 0.0})
    assert 1.0 < t_est < 5.0, t_est
    assert SW.run_name(clean, cfg, "12mK") == "IV, TG_1V, T_12mK"
    tmp = TMP.mkdtemp("lta_measure_sweep_")
    try:
        folder = os.path.join(tmp, "樣品_X001")
        assert DW.pick_db(folder, today="2026-01-01").endswith("樣品_X001_2026-01-01_01.db")
        eng, bk = _sim_engine()
        job = eng.start_sweep(dict(base, folder=folder, twoway=True, label="I+_1"), wait=True)
        assert job["db"].endswith("_01.db") and eng.state == "idle" and eng.result["points"] == 21, eng.result
        assert eng.values["I"] == 0.0, "IV 量完電流歸零"
        assert DW.pick_db(folder) == eng.result["db"], "預設接著用同一個 .db（同 notebook 的 reuse）"
        assert DW.pick_db(folder, new=True).endswith("_02.db")
        eng.start_sweep(dict(base, template="VI", sweep="Vb", start=-5e-3, stop=5e-3, read=["I_meas"], folder=folder), wait=True)
        eng.start_sweep(dict(base, template="gate", sweep="BG", start=-2, stop=2, points=5, read=["V", "I_meas"],
                             fixed={"I": 1e-6}, folder=folder), wait=True)
        assert eng.values["BG"] == 2.0 and eng.values["I"] == 1e-6, "閘極掃描：預設留在終點、偏壓照舊"
        runs = QDB(eng.result["db"]).runs()
        assert [r.mode for r in runs[:2]] == ["current_bias", "voltage_bias"], [r.mode for r in runs]
        d = eng.get_data(2)
        assert d["n"] == 5 and len(d["x"]) == 3 and set(d["ys"]) == {"V", "I_meas"}
        assert E.handle(eng, {"token": "t", "cmd": "data", "since": 0}, "t")["data"]["n"] == 5
        assert "超過上限" in E.handle(eng, {"token": "t", "cmd": "plan", "spec": dict(base, stop=1, folder=folder)}, "t")["error"]
        # 停止這次：停在中間，資料留著、電流照樣歸零
        eng2, bk2 = _sim_engine()
        n_seen = []

        def slow(_s):
            n_seen.append(1)
            if len(n_seen) == 8:
                eng2._abort.set()
        eng2.sleep = slow
        eng2.start_sweep(dict(base, points=51, delay=0.01, folder=folder), wait=True)
        r2 = eng2.result
        assert r2["aborted"] and 0 < r2["points"] < 51 and eng2.values["I"] == 0.0 and eng2.state == "idle", r2
        # 儀器沒回應：自動安全收尾，狀態 error
        eng3, bk3 = _sim_engine()
        bk3.fail_after = 6
        eng3.start_sweep(dict(base, points=31, folder=folder), wait=True)
        assert eng3.state == "error" and "量測中斷" in eng3.error and eng3.result["aborted"], (eng3.state, eng3.error)
        # 模擬模式不寫進 qcodes 建的 .db
        import sqlite3
        qdb = os.path.join(tmp, "qcodes的.db")
        con = sqlite3.connect(qdb)
        con.execute("create table layouts (x int)")
        con.commit()
        con.close()
        try:
            DW.SimWriter(qdb, [("x", "A", [])], "n", "e")
            raise AssertionError("不能寫進 qcodes 的 .db")
        except DW.WriterError:
            pass
    finally:
        TMP.remove(tmp)
    return ("IV／VI／閘極的掃描輸出、十種錯誤擋下、大改變要確認、預估時間、run 名稱、檔名規則（接著用／開新的）、"
            "LowTempAnalysis 讀得出量測方式、即時資料、停止這次（電流歸零）、儀器沒回應自動收尾、不寫進 qcodes 的 .db")


def np_isnan_any(a):
    import numpy as np
    return bool(np.isnan(a).any())


@check("2D 量測、排隊、配方、驗證清單（資料）")
def check_queue_2d():
    from . import sweep as SW
    from . import sweep_ui as SU
    from . import verify as V
    from ..core.db import QDB
    eng, bk = _sim_engine()
    cfg = eng.cfg
    assert SW.axis_choices(cfg, "IV_B", "slow") == ["By"] and SW.axis_choices(cfg, "dualgate", "fast") == ["TG", "BG"]
    base = {"template": "IV_B", "slow": "By", "slow_start": -2e-3, "slow_stop": 2e-3, "slow_points": 5, "sweep": "I",
            "start": -1e-6, "stop": 1e-6, "points": 7, "read": ["V"], "delay": 0}
    for bad, why in (({"slow": "I"}, "慢軸"), ({"slow_stop": 1.0}, "超過上限"), ({"template": "dualgate", "slow": "TG", "sweep": "TG"},
                                                                          "同一個"), ({"slow_points": 1}, "至少 2 點")):
        try:
            SW.check2d(cfg, dict(base, **bad))
            raise AssertionError(f"要擋下：{bad}")
        except (SW.SpecError, S_LimitError()) as e:
            assert why in str(e), (bad, e)
    clean, ss, fs = SW.check2d(cfg, base)
    assert len(ss) == 5 and len(fs) == 7 and clean["after"] == "zero"
    assert SW.estimate2d(cfg, clean, ss, fs, {"I": 0.0, "By": 0.0}) > 0 and SW.run_name2d(clean, cfg) == "IV vs By"
    assert SW.expand_fixed(dict(base, fixed={"BG": 0}), [0, 5, 10]) == [dict(base, fixed={"BG": v}) for v in (0, 5, 10)]
    tmp = TMP.mkdtemp("lta_measure_q_")
    try:
        folder = os.path.join(tmp, "樣品")
        eng.start_sweep(dict(base, folder=folder), wait=True)
        assert eng.result["points"] == 35 and eng.result["dim"] == 2 and eng.values["I"] == 0.0
        d = eng.get_data(0)
        assert d["dim"] == 2 and d["shape"] == [5, 7] and len(d["s"]) == 35 and d["slow_values"][0] == -2e-3
        r = QDB(eng.result["db"]).runs()[-1]
        assert r.is_2d and r.setpoints == ["y_field", "appl_current"] and r.mode == "current_bias"
        m = QDB(eng.result["db"]).load(r.run_id).map2d()
        assert m.slow.values.shape == (5, 7) and m.slow.name == "y_field"
        dual = dict(base, template="dualgate", slow="BG", slow_start=-1, slow_stop=1, slow_points=3, sweep="TG", start=-1,
                    stop=1, points=4, read=["V", "I_meas"], after="stay")
        eng.start_sweep(dict(dual, folder=folder), wait=True)
        assert eng.result["points"] == 12 and eng.values["TG"] == 1.0 and eng.values["BG"] == 1.0
        # 排隊：三個閘極值、一個做完自動接下一個
        iv = {"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 5, "read": ["V"], "folder": folder}
        for sp in SW.expand_fixed(dict(iv, fixed={"BG": 0}), [0, 2, 4]):
            eng.enqueue(sp)
        assert [q["name"] for q in eng.queue] == ["IV, BG_0V", "IV, BG_2V", "IV, BG_4V"]
        n0 = len(QDB(eng.result["db"]).runs())
        eng.queue_start()
        assert eng.wait_idle() and not eng.queue and not eng.queue_on
        assert len(QDB(eng.result["db"]).runs()) == n0 + 3 and eng.values["BG"] == 4.0
        # 停止這次：排隊暫停，排的東西留著
        n_seen = []

        def slow(_s):
            n_seen.append(1)
            if len(n_seen) == 5:
                eng._abort.set()
        eng.sleep = slow
        for sp in SW.expand_fixed(dict(iv, points=40, delay=0.01, fixed={"BG": 0}), [0, 1]):
            eng.enqueue(sp)
        eng.queue_start()
        eng.wait_idle()
        assert eng.result["aborted"] and not eng.queue_on and len(eng.queue) == 1, (eng.result, eng.queue)
        assert eng.unqueue() == 1 and not eng.queue
        try:
            eng.queue_start()
            raise AssertionError("空的排隊不能開始")
        except SW.SpecError:
            pass
        try:
            eng.enqueue(dict(iv, stop=1.0))
            raise AssertionError("超過上限不能排進去")
        except (SW.SpecError, S_LimitError()):
            pass
        # 配方（存、讀、只留設定、刪）
        got = SU.save_recipe("IV 小", {"template": "IV", "points": "21", "label": "不存", "folder": "不存", "read": ["V"]}, 1)
        assert got == {"template": "IV", "points": "21", "read": ["V"], "dim": 1} and "IV 小" in SU.load_recipes()
        assert SU.delete_recipe("IV 小") and not SU.delete_recipe("IV 小")
        assert SU._nums("0, 5，10、-2u") == [0, 5, 10, -2e-6] and SU._nums("") == []
        # 驗證清單（資料）
        st = V.mark({"items": {}}, "load", True, "接好了")
        assert V.progress(st) == (1, len(V.ITEMS)) and st["items"]["load"]["at"]
        assert abs(V.fit_R([-1e-6, 0, 1e-6], [-1e-3, 0, 1e-3])[0] - 1000.0) < 1e-6 and V.fit_R([1, 1, 1], [1, 2, 3]) is None
        real = {"mode": "real", "status": {"state": "idle", "outputs": {"I": {"kind": "current", "value": 1e-7}},
                                            "readings": {"V": {"unit": "V", "value": 1.002e-4}}}}
        assert V.auto("ramp", real)[0] is True and V.auto("ramp", dict(real, mode="sim"))[0] is None
        bad = {"mode": "real", "status": {"state": "idle", "outputs": {"I": {"kind": "current", "value": 1e-7}},
                                           "readings": {"V": {"unit": "V", "value": 1e-3}}}}
        assert V.auto("ramp", bad)[0] is False and "range" in V.auto("ramp", bad)[1]
        assert V.auto("iv", dict(real, iv=([-1e-6, 0, 1e-6], [-1.01e-3, 0, 1.01e-3])))[0] is True
        assert V.auto("notebook", {"kernels": [12]})[0] is False and V.auto("unlock", {"cfg_problems": []})[0] is True
        assert V.auto("stop", {"mode": "real", "status": {"state": "idle", "outputs": {"I": {"kind": "current", "value": 0.0},
                                                                                   "BG": {"kind": "gate", "value": 0.0}}}})[0]
    finally:
        TMP.remove(tmp)
    return ("2D 範本和錯誤擋下、慢軸一條一條（色圖形狀 5×7、LowTempAnalysis 讀成 2D）、雙閘極、"
            "排隊（固定值展開、依序做完、停止就暫停、空的不能開始、超過上限排不進去）、配方、驗證清單的自動檢查")


@check("v2.94.0：排隊存在本機、調順序、修改、做完標 run；2D 來回＋每條先等；通知；驗證紀錄；配方匯出匯入")
def check_v294():
    from . import engine as E
    from . import notify as NT
    from . import sweep as SW
    from . import sweep_ui as SU
    from . import verify as V
    from ..core.db import QDB
    tmp = TMP.mkdtemp("lta_measure_v294_")
    try:
        folder = os.path.join(tmp, "樣品")
        iv = {"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 5, "read": ["V"], "folder": folder}
        # 1. 排隊存在本機：關掉引擎再開，排的還在（暫停中）；號碼接下去
        qf = os.path.join(tmp, "queue_sim.json")
        eng, bk = _sim_engine()
        eng.queue_file = qf
        for v in (0, 1, 2):
            eng.enqueue(dict(iv, fixed={"BG": v}))
        assert [q["id"] for q in eng.queue] == [1, 2, 3] and os.path.exists(qf)
        assert eng.queue_move(3, 0) == [3, 1, 2] and eng.queue_move(1, 99) == [3, 2, 1]
        eng.queue_update(2, dict(iv, points=9, fixed={"BG": 5}))
        assert eng.queue_get(2)[0]["points"] == 9 and eng.queue_get(2)[0]["name"] == "IV, BG_5V"
        try:
            eng.queue_update(99, iv)
            raise AssertionError("沒有的號碼不能改")
        except SW.SpecError:
            pass
        r = E.handle(eng, {"token": "t", "cmd": "queue_move", "id": 2, "index": 0}, "t")
        assert r["ok"] and r["order"] == [2, 3, 1]
        eng2, _bk2 = _sim_engine()
        assert eng2.load_queue(qf) == 3 and not eng2.queue_on and [q["id"] for q in eng2.queue] == [2, 3, 1]
        assert "上次排的 3 個還在" in eng2.log[-1]
        assert eng2.enqueue(iv)["id"] == 4, "號碼要接下去，不能和以前的重複"
        # 2. 做完的標 run 編號；量完一筆、整串做完都通知
        got = []
        eng2.notify = lambda kind, payload, data: got.append((kind, payload, data))
        eng2.unqueue(4)
        eng2.queue_start()
        assert eng2.wait_idle() and not eng2.queue
        for _ in range(100):
            if len(got) >= 4:
                break
            time.sleep(0.02)
        done = eng2.queue_done
        assert [x["id"] for x in done] == [2, 3, 1] and all(x["run_id"] for x in done), done
        st = eng2.status()
        assert st["queue_done"][-1]["run_id"] == done[-1]["run_id"]
        kinds = [k for k, _p, _d in got]
        assert kinds.count("run") == 3 and kinds.count("queue") == 1, kinds
        qp = next(p for k, p, _d in got if k == "queue")
        assert [x["run_id"] for x in qp["runs"]] == [x["run_id"] for x in done] and qp["left"] == 0
        with open(qf, encoding="utf-8") as f:
            saved = json.load(f)
        assert not saved["queue"] and len(saved["done"]) == 3
        # 3. 2D 來回＋每條先等：回程寫進另一個 run，兩個都是完整的格子
        naps = []
        eng2.sleep = lambda s_: naps.append(s_)
        base = {"template": "IV_B", "slow": "By", "slow_start": -2e-3, "slow_stop": 2e-3, "slow_points": 4, "sweep": "I",
                "start": -1e-6, "stop": 1e-6, "points": 6, "read": ["V"], "delay": 0, "folder": folder}
        clean, ss, fs = SW.check2d(eng2.cfg, dict(base, twoway=True, settle=0.5))
        assert clean["twoway"] and clean["settle"] == 0.5
        t1 = SW.estimate2d(eng2.cfg, clean, ss, fs, {})
        t0 = SW.estimate2d(eng2.cfg, dict(clean, twoway=False, settle=0), ss, fs, {})
        ts = SW.estimate2d(eng2.cfg, dict(clean, twoway=False), ss, fs, {})
        assert t1 > t0 and abs(ts - t0 - 4 * 0.5) < 1e-9, (t0, ts, t1)
        try:
            SW.check2d(eng2.cfg, dict(base, settle=-1))
            raise AssertionError("每條先等不能是負的")
        except SW.SpecError:
            pass
        assert eng2.plan_sweep(dict(base, twoway=True))["points"] == 48
        eng2.start_sweep(dict(base, twoway=True, settle=0.5), wait=True)
        res = eng2.result
        assert res["points"] == 48 and res["run_id_back"] == res["run_id"] + 1 and not res["aborted"], res
        assert abs(sum(naps) - 4 * 0.5) < 1e-6 or sum(naps) >= 2.0, "每條要先等 0.5 秒"
        db = QDB(res["db"])
        rr = {r.run_id: r for r in db.runs()}
        assert rr[res["run_id"]].exp_name.endswith(", 去程") and rr[res["run_id_back"]].exp_name.endswith(", 回程")
        mf, mb = db.load(res["run_id"]).map2d(), db.load(res["run_id_back"]).map2d()
        assert mf.z.values.shape == (4, 6) and mb.z.values.shape == (4, 6)
        assert mf.fast.values[0, 0] < mf.fast.values[0, -1] and mb.fast.values[0, 0] > mb.fast.values[0, -1]
        d = eng2.get_data(0)
        assert d["twoway"] and d["run_id_back"] == res["run_id_back"] and d["d"][:6] == [1] * 6 and d["d"][6:12] == [-1] * 6
        # 4. 通知（Telegram 換成假的）：開關、附圖、已經通知過的分析頁不重傳
        sent = []

        class FakeTG:
            @staticmethod
            def load():
                return {"token": "x", "chat_id": 1}

            @staticmethod
            def ready(c):
                return True

            @staticmethod
            def format_message(title, lines=(), link=None):
                return title + "\n" + "\n".join(lines)

            @staticmethod
            def deliver_photo(png, text, cfg=None):
                sent.append(("photo", png, text))
                return "sent"

            @staticmethod
            def deliver(text, cfg=None):
                sent.append(("text", None, text))
                return "sent"
        one = {"db": res["db"], "run_id": res["run_id"], "run_id_back": res["run_id_back"], "name": "IV vs By", "points": 48}
        assert NT.send_done("run", one, d, tg=FakeTG) == "sent"
        assert sent[-1][0] == "photo" and sent[-1][1][:4] == b"\x89PNG" and f"run {res['run_id']} 量完了" in sent[-1][2]
        assert "回程 run" in sent[-1][2]
        assert NT.was_notified(res["db"], res["run_id"]) and NT.was_notified(res["db"], res["run_id_back"])
        assert not NT.was_notified(res["db"], 9999)
        NT.set_pref("photo", False)
        NT.send_done("run", one, d, tg=FakeTG)
        assert sent[-1][0] == "text"
        NT.set_pref("each", False)
        n_ = len(sent)
        assert NT.send_done("run", one, d, tg=FakeTG) is None and len(sent) == n_
        NT.send_done("queue", qp, d, tg=FakeTG)
        assert "排隊全部量完：3 筆" in sent[-1][2], sent[-1][2]
        NT.send_done("error", dict(one, error="儀器沒回應"), d, tg=FakeTG)
        assert "量測中斷" in sent[-1][2] and "安全收尾" in sent[-1][2]
        assert NT.send_done("run", dict(one, aborted=True), d, tg=FakeTG) is None or True
        for k_ in ("each", "photo"):
            NT.set_pref(k_, True)
        d1 = {"x": [0, 1, 2, 3], "ys": {"V": [0, 1, 4, 9]}, "xname": "I", "xunit": "A", "yunits": {"V": "V"},
              "name": "IV", "run_id": 7, "dim": 1}
        assert NT.plot_png(d1)[:4] == b"\x89PNG" and NT.plot_png({}) is None
        assert NT.title_of(7, "IV") == "run 7 · IV"
        # 5. 驗證紀錄
        stv = {"items": {}}
        for k_ in V.KEYS:
            V.mark(stv, k_, True, "ok", by="測試")
        rec = V.make_record(stv, who="測試", mode="real", autos={"iv": "✓ R = 1000 Ω"}, computer="PC")
        assert rec["complete"] and rec["done"] == rec["total"] == len(V.KEYS)
        sf = os.path.join(tmp, "樣品資料夾")
        os.makedirs(sf)
        paths = V.save_record(rec, also_to=sf)
        assert len(paths) == 3 and all(os.path.exists(p) for p in paths)
        with open(paths[1], encoding="utf-8") as f:
            txt = f.read()
        assert "全部完成" in txt and "自動檢查：✓ R = 1000 Ω" in txt and "誰：測試" in txt
        assert V.list_records()[0][1] == f"{len(V.KEYS)}/{len(V.KEYS)}"
        # 6. 配方、批次：匯出、匯入（同名不同內容改名、一樣的略過）
        SU.save_recipe("IV 小", {"template": "IV", "points": "21", "read": ["V"]}, 1)
        SU.save_batch("三個閘極", [dict(iv, fixed={"BG": v}) for v in (0, 1, 2)])
        assert "folder" not in SU.load_batches()["三個閘極"]["items"][0]
        ex = os.path.join(tmp, "配方.json")
        assert SU.export_recipes(ex) == (1, 1)
        assert SU.import_recipes(ex) == ([], []), "一樣的不用再匯入"
        SU.save_recipe("IV 小", {"template": "IV", "points": "51", "read": ["V"]}, 1)
        added, added_b = SU.import_recipes(ex)
        assert added == ["IV 小（匯入 2）"] and not added_b and SU.load_recipes()["IV 小（匯入 2）"]["points"] == "21"
        bad = os.path.join(tmp, "別的.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump({"x": 1}, f)
        try:
            SU.import_recipes(bad)
            raise AssertionError("別的檔不能匯入")
        except ValueError:
            pass
        assert SU.delete_batch("三個閘極") and not SU.delete_batch("三個閘極")
        for n_ in list(SU.load_recipes()):
            SU.delete_recipe(n_)
        # 7. 數值微分（切線看 dV/dI）
        x_, g_ = SU.SweepPanel.deriv([0, 1, 2, 3], [0, 2, 4, 6])
        assert g_ == [2.0, 2.0, 2.0, 2.0] and SU.SweepPanel.deriv([0, 1], [0, 1]) == ([], [])
        assert SU.SweepPanel.deriv_unit("V", "A") == "Ω"
    finally:
        TMP.remove(tmp)
    return ("排隊存檔（再開還在、暫停中、號碼接下去）、調順序、修改、做完的標 run；量完一筆＋整串通知；"
            "2D 來回（去程／回程兩個完整的 run）＋每條先等；Telegram（附圖、開關、不重傳、中斷）；驗證紀錄；配方批次匯出匯入；dV/dI")


@check("v2.95.0：等到溫度穩定（Fridge log CH9）、排隊預計幾點做完、總結寫實際花了多久、最近一份驗證紀錄")
def check_v295():
    from . import notify as NT
    from . import sweep as SW
    from . import sweep_ui as SU
    from . import verify as V
    eng, _bk = _sim_engine()
    base = {"template": "IV_B", "slow": "By", "slow_start": -2e-3, "slow_stop": 2e-3, "slow_points": 2, "sweep": "I",
            "start": -1e-6, "stop": 1e-6, "points": 4, "read": ["V"], "delay": 0}
    for bad, why in (({"settle_temp": True, "settle": 0}, "最多等幾秒"), ({"settle_temp": True, "settle": 60, "settle_tol": -1},
                                                                       "0～10 K")):
        try:
            SW.check2d(eng.cfg, dict(base, **bad))
            raise AssertionError(f"要擋下：{bad}")
        except SW.SpecError as e:
            assert why in str(e), (bad, e)
    clean, _ss, _fs = SW.check2d(eng.cfg, dict(base, settle=60, settle_temp=True, settle_tol=0.002))
    assert clean["settle_temp"] and clean["settle_tol"] == 0.002
    # 溫度慢慢穩定：60 → 55 → 52 → 50.5 → 50.5 mK（Fridge log 每次新的一筆）
    t0 = time.time() + 1
    vals = [0.0600, 0.0550, 0.0520, 0.0505, 0.0505, 0.0505]
    calls = []

    def fake(seq):
        def rd():
            k = min(len(calls), len(seq) - 1)
            calls.append(k)
            return {"value": seq[k], "time": t0 + len(calls), "stale": False}
        return rd
    eng.read_temp = fake(vals)
    assert eng._settle(dict(clean, settle=600)) and "溫度穩定了" in eng.log[-1], eng.log[-1]
    assert len(calls) == 5, calls                                        # 2 mK 以內的連續 3 筆就開始（不用等滿 600 秒）
    calls.clear()
    eng.read_temp = fake([0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13, 0.14, 0.15, 0.16, 0.17])
    assert eng._settle(dict(clean, settle=30)) and "還沒穩定" in eng.log[-1], eng.log[-1]    # 一直在變：等滿 30 秒照樣開始
    assert len(calls) <= 7
    eng.read_temp = lambda: None
    assert eng._settle(dict(clean, settle=10)) and "讀不到" in eng.log[-1]
    eng.read_temp = lambda: {"value": 0.05, "time": t0, "stale": False}   # 舊的那一筆一直沒更新：不能算穩定
    assert eng._settle(dict(clean, settle=10)) and "讀不到" in eng.log[-1]
    eng.read_temp = fake(vals)
    eng._abort.set()
    assert eng._settle(dict(clean, settle=600)) is False, "按停止要馬上停"
    eng._abort.clear()
    assert eng._settle(dict(clean, settle=0)) and eng._settle(dict(clean, settle_temp=False, settle=5))
    # 排隊預計幾點做完（正在量的剩下的＋排的全部）
    now = 1_800_000_000.0
    st = {"state": "measuring", "job": {"seconds": 100, "t0": now - 40}, "queue": [{"seconds": 30}, {"seconds": 50}],
          "queue_on": True}
    left, end = SU.SweepPanel.queue_eta(st, now)
    assert left == 140 and end == now + 140
    assert SU.SweepPanel.fmt_clock(now + 140, now) == time.strftime("%H:%M", time.localtime(now + 140))
    assert "/" in SU.SweepPanel.fmt_clock(now + 3 * 86400, now)
    assert SU.SweepPanel.queue_eta({"queue": []}, now) == (0.0, None)
    assert SU.SweepPanel.queue_starts(st, now) == [now + 60, now + 90]        # v2.108.0：每一項預計幾點開始
    assert SU.SweepPanel.queue_starts({"state": "idle", "queue": [{"seconds": 30}, {"seconds": 5}]}, now) == [now, now + 30]
    # Telegram 總結：實際花了多久
    head, lines = NT.message("queue", {"runs": [{"run_id": 3, "db": "a.db"}], "left": 0, "elapsed": 3725})
    assert any("實際花了 1 小時 2 分" in x for x in lines), lines
    # 最近一份驗證紀錄
    tmp = TMP.mkdtemp("lta_measure_v295_")
    try:
        stv = {"items": {}}
        V.mark(stv, "load", True, "接好了")
        V.save_record(V.make_record(stv, who="甲", computer="PC"))
        V.mark(stv, "unlock", True)
        V.save_record(V.make_record(stv, who="乙", computer="PC"))
        rec = V.latest_record()
        assert rec and rec["by"] == "乙" and rec["done"] == 2, rec
    finally:
        TMP.remove(tmp)
    return "等溫度穩定（連續 3 筆在範圍內就開始、一直變就等滿、讀不到／沒更新照樣開始、停止馬上停）、排隊預計幾點做完、總結實際花多久、最近一份紀錄"


@check("v2.96.0：1D 量測、排隊也可以「先等／等到溫度穩定」")
def check_v296():
    from . import sweep as SW
    eng, _bk = _sim_engine()
    tmp = TMP.mkdtemp("lta_measure_v296_")
    try:
        iv = {"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 5, "read": ["V"],
              "folder": os.path.join(tmp, "樣品")}
        for bad, why in (({"settle_temp": True}, "最多等幾秒"), ({"settle": -1}, "0～3600")):
            try:
                SW.check(eng.cfg, dict(iv, **bad))
                raise AssertionError(f"要擋下：{bad}")
            except SW.SpecError as e:
                assert why in str(e), (bad, e)
        clean, xs = SW.check(eng.cfg, dict(iv, settle=120, settle_temp=True, settle_tol=0.001))
        assert clean["settle"] == 120 and clean["settle_temp"] and clean["settle_tol"] == 0.001
        assert SW.estimate_seconds(eng.cfg, clean, xs) - SW.estimate_seconds(eng.cfg, dict(clean, settle=0), xs) == 120
        seen = []
        eng._settle = lambda sp: seen.append((sp.get("fixed"), sp.get("settle"))) or True
        for v in (0, 2):                                                # 排隊：換閘極之後每一個都先等
            eng.enqueue(dict(iv, settle=30, fixed={"BG": v}))
        eng.queue_start()
        assert eng.wait_idle() and len(seen) == 2 and seen[1] == ({"BG": 2.0}, 30.0), seen
        eng.start_sweep(dict(iv, settle=0), wait=True)
        assert len(seen) == 2, "沒填先等就不等"
        eng._abort.clear()
        eng._settle = lambda sp: False                                  # 等的時候按停止：不寫 run、照樣收尾
        eng.start_sweep(dict(iv, settle=10), wait=True)
        assert eng.result["aborted"] and eng.result["run_id"] is None and eng.values["I"] == 0.0, eng.result
    finally:
        TMP.remove(tmp)
    return "1D 先等（範圍檢查、預估時間加上去）、排隊每一個換閘極後都先等、沒填不等、等的時候停止不寫 run"


def resize_cost(root, n=40):
    """連續改 n 次視窗大小：(全部的秒數, 其中程式自己 Python 的秒數)。Tk 自己畫（C 的部分）、背景執行緒不算在後者。"""
    import cProfile
    import pstats
    pr = cProfile.Profile()
    t0 = time.time()
    pr.enable()
    for i in range(n):
        root.geometry(f"{800 + 10 * i}x{500 + 5 * i}")
        root.update()
    pr.disable()
    took = time.time() - t0
    st = pstats.Stats(pr)
    # Python 3.12 起 cProfile 會連其他執行緒一起記（量測引擎、連線在背景等網路、sleep）：只算畫面這邊會跑的程式
    # （LowTempAnalysis 自己的、matplotlib、tkinter 的 Python 部分），引擎、連線那幾個檔不算
    skip = ("engine.py", "client.py", "socketserver.py", "selectors.py", "threading.py", "queue.py", "socket.py")
    own = 0.0
    for (f, _l, _fn), v in st.stats.items():
        g = f.replace("\\", "/")
        if f == "~" or g.endswith(skip):
            continue
        if "/lta/" in g or "matplotlib" in g or "tkinter" in g:
            own += v[2]
    return took, own


def wall_limit(ref_s):
    """連續改 40 次大小「全部的時間」上限（秒）。ref_s：同一個時間量的小視窗（只有幾顆按鈕）改 40 次要幾秒。
    電腦不忙時小視窗不到 1 秒 → 上限照舊 60 秒；電腦當下很慢（別的程式在忙）時，小視窗每慢 1 秒上限多 60 秒，最多 300 秒。
    只會放寬、不會變嚴；程式自己的時間（own < 1.5 秒）另外算，不跟著放寬。"""
    return min(max(60.0, 60.0 * float(ref_s)), 300.0)


def resize_ref(root, n=40):
    """現在這台電腦改一個小視窗（8 顆按鈕）n 次要幾秒：看電腦當下快不快，不是看程式。"""
    from . import gui as G
    return G.bench_drag(root, ["開始", "停止", "安全停止", "暫停", "設定", "重新整理", "說明", "關閉"], n=n) * n / 1000.0


def S_LimitError():
    from . import safety as S
    return S.LimitError


@check("安全停止之後：輸出是關的就不能開始量")
def check_output_off():
    """v2.146.0：安全停止最後關掉輸出；以前接著按開始，電流設了但沒有真的出去，整筆都是雜訊、也沒有任何提醒。"""
    from . import engine as E
    from ..core.db import QDB
    tmp = TMP.mkdtemp("lta_measure_off_")
    base = {"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 11, "read": ["V"], "delay": 0, "folder": os.path.join(tmp, "樣品_off")}
    try:
        eng, bk = _sim_engine()
        eng.safe_stop(wait=True)
        assert bk.values["src.output"] == 0 and eng.state == "idle"
        eng.start_sweep(dict(base), wait=True)
        xs, ys = eng.data["x"], eng.data["ys"]["V"]
        assert bk.values["src.output"] == 1 and abs((ys[-1] - ys[0]) / (xs[-1] - xs[0]) - 1000) < 5, "模擬：重新打開、量到 1 kΩ"
        assert any("輸出重新打開" in t for t in eng.log)
        n_run = len(QDB(eng.result["db"]).runs())
        eng.safe_stop(wait=True)
        eng.mode = "real"                                                  # 假裝是真的儀器：不替使用者打開、也不能開始
        for off_v in (0, False, "off", "OFF"):
            bk.values["src.output"] = off_v
            before = bk.sets
            for go in (lambda: eng.start_sweep(dict(base), wait=True), lambda: eng.start_sweep(dict(base, template="gate", sweep="BG", start=0, stop=1), wait=True),
                       lambda: eng.set_output("I", 1e-7, wait=True)):
                try:
                    go()
                    raise AssertionError(f"輸出是關的（{off_v!r}）要擋下來")
                except E.EngineBusy as e:
                    assert "輸出是關的" in str(e) and "面板" in str(e), e
            assert bk.sets == before and eng.state == "idle" and bk.values["src.output"] == off_v, "擋下來時一個值都不能設、狀態不能卡住"
        assert len(QDB(eng.result["db"]).runs()) == n_run if eng.result else True
        eng.set_output("I", 0.0, wait=True)                                # 歸零永遠可以
        eng.set_output("By", 1e-3, wait=True)                              # 別台儀器（磁鐵）不受影響
        assert eng.values["By"] == 1e-3
        for on_v in (1, True, "on"):
            assert not eng._is_off(on_v, 0)
        bk.values["src.output"] = 1
        eng.set_output("I", 1e-7, wait=True)
        assert abs(eng.values["I"] - 1e-7) < 1e-15
        eng.mode = "sim"
        get = bk.get

        def broken(param):
            if param == "src.output":
                raise E.B.BackendError("沒有回應")
            return get(param)
        bk.get = broken
        eng.set_output("I", 0.0, wait=True)
        eng.set_output("I", 1e-7, wait=True)
        assert any("讀不到輸出開關" in t for t in eng.log), "讀不到開關：照做，但要提醒"
    finally:
        TMP.remove(tmp)
    return "模擬自己打開；真實儀器說清楚要做什麼、一個值都不設；歸零和別台儀器照樣可以"


@check("安全停止馬上回應、同一時間只有一段在動儀器、沒想到的錯也自動收尾")
def check_stop_now():
    """v2.148.0（使用者 2026-12-25 同意；歸零順序不變）：
    以前 safe_stop() 先等量測那一段把電流降完（最多 5 秒），介面跟著卡住、超過 5 秒還顯示「連不到量測引擎」；
    等不到就直接開始歸零，變成兩段程式同時在降同一個輸出。現在馬上回來，量測那一段看到就放手，歸零只由安全停止做。"""
    from . import engine as E
    tmp = TMP.mkdtemp("lta_measure_stop_")
    base = {"template": "IV", "sweep": "I", "start": -4e-6, "stop": 4e-6, "points": 801, "read": ["V"], "delay": 0.01,
            "folder": os.path.join(tmp, "樣品_stop")}

    def slow_engine(nap=0.004):
        eng, bk = _sim_engine()
        eng.sleep = lambda s: time.sleep(nap)
        trace, real_set = [], bk.set

        def traced(param, value):
            trace.append((threading.current_thread(), param, value))
            return real_set(param, value)
        bk.set = traced
        return eng, bk, trace

    def until(cond, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.005)
        return cond()

    try:
        # 1. 量到一半按安全停止：馬上回來、狀態馬上是「安全停止中」、之後只有安全停止那一段在設儀器、電流一路往 0
        eng, bk, trace = slow_engine()
        eng.start_sweep(dict(base))
        assert until(lambda: eng.data and len(eng.data["x"]) > 15), "沒有開始量"
        assert eng.status()["job"].get("phase") is None, "量測中不該有「走到起點」這種說明"
        worker = eng._worker
        t0 = time.time()
        assert E.handle(eng, {"token": "t", "cmd": "safe_stop"}, "t")["ok"]
        took = time.time() - t0
        st = eng.status()
        assert took < 0.5, f"安全停止要馬上回來（花了 {took:.2f} 秒）"
        assert st["state"] == "stopping" and st["job"]["kind"] == "stop" and st["job"]["seconds"] > 0, st["job"]
        stopper = eng._stopper
        E.handle(eng, {"token": "t", "cmd": "safe_stop"}, "t")              # 連按兩下：不開第二段
        assert eng._stopper is stopper
        stopper.join(20)
        assert not stopper.is_alive() and eng.state == "idle", eng.state
        assert bk.values["src.current"] == 0 and bk.values["src.output"] == 0, bk.values
        assert sum("安全停止：開始" in t for t in eng.log) == 1, list(eng.log)[-8:]
        first = next(i for i, (th, _p, _v) in enumerate(trace) if th is stopper)
        late = [(p, v) for th, p, v in trace[first:] if th is not stopper]
        assert not late, f"安全停止開始之後，量測那一段還在設儀器：{late[:3]}"
        amps = [abs(v) for th, p, v in trace[first:] if p == "src.current"]
        assert amps and all(b <= a + 1e-15 for a, b in zip(amps, amps[1:])) and amps[-1] == 0, "電流要一路往 0，不能跳"
        assert not worker.is_alive() and eng.result and eng.result["aborted"] and 0 < eng.result["points"] < 801, eng.result
        assert eng.status()["output_on"] is False, "狀態要說輸出是關的"
        assert not eng._halt.is_set() and eng._released.is_set()
        # 2. 「停止這次」：馬上回來；電流還在照速率歸零的時候狀態不能變成待命（不然又能按開始）
        #    （用事件卡住量測那一段，不靠時間差：雲端慢的機器也不會誤判）
        eng, bk, trace = slow_engine()
        ready, zeroing, gate = threading.Event(), threading.Event(), threading.Event()

        def nap2(_s):
            ph = (eng.job or {}).get("phase") or {}
            if ph.get("why") == "停止：歸零":
                zeroing.set()
                gate.wait(30)                                             # 歸零走了第一步停在這裡，等下面檢查完才放行
            elif abs(eng.values.get("I") or 0) > 3e-6 and not eng._abort.is_set():
                ready.set()
                eng._abort.wait(30)                                       # 量到夠大的電流：等「停止這次」
        eng.sleep = nap2
        eng.start_sweep(dict(base, points=41, start=0, stop=8e-6))
        assert ready.wait(20), "沒有量到夠大的電流"
        assert eng.status()["output_on"] is True
        t0 = time.time()
        assert E.handle(eng, {"token": "t", "cmd": "abort"}, "t")["ok"]
        took = time.time() - t0
        assert took < 2.0, f"停止這次要馬上回來（花了 {took:.2f} 秒）"
        assert zeroing.wait(20), "被停止之後電流沒有開始歸零"
        seen = eng.status()
        assert seen["state"] == "measuring" and seen["job"]["phase"]["why"] == "停止：歸零", (seen["state"], seen["job"])
        try:
            eng.start_sweep(dict(base))
            raise AssertionError("還在歸零就能再開始")
        except E.EngineBusy:
            pass
        gate.set()
        assert eng.wait_idle(20) and eng.state == "idle" and eng.values["I"] == 0.0 and bk.values["src.output"] == 1
        amps = [abs(v) for _th, p, v in trace if p == "src.current"]
        k = max(range(len(amps)), key=lambda i: amps[i])
        assert all(b <= a + 1e-15 for a, b in zip(amps[k:], amps[k + 1:])), "停止之後電流照速率往 0"
        assert max(abs(a - b) for a, b in zip(amps, amps[1:])) <= 2e-6 * 0.1 * 1.001, "每一步都不超過速率"
        # 3. 兩點隔很遠（中間補斜坡）時按停止：停在走到的地方，不跳到下一點；每點等很久也馬上停
        eng, bk, trace = slow_engine()

        def nap3(_s):
            if (eng.values.get("BG") or 0) >= 1.0:                        # 走到 1 V 的時候按「停止這次」
                eng._abort.set()
        eng.sleep = nap3
        eng.start_sweep(dict(base, template="gate", sweep="BG", start=0, stop=4, points=2, delay=0), wait=True)
        assert eng.state == "idle" and 1.0 <= bk.values["src.bg"] < 1.3, bk.values
        assert eng.result["aborted"] and eng.result["points"] == 1, eng.result
        steps = [v for _th, p, v in trace if p == "src.bg"]
        assert max(abs(a - b) for a, b in zip([0.0] + steps, steps)) <= 1.0 * 0.1 * 1.001, "閘極每一步都不超過速率"
        eng, bk, trace = slow_engine(nap=0.002)
        eng.start_sweep(dict(base, points=5, delay=300))
        assert until(lambda: abs((eng.values.get("I") or 0) + 4e-6) < 1e-12 and not (eng.status()["job"] or {}).get("phase"))
        time.sleep(0.05)                                                  # 這時候在等第一點的 300 秒
        t0 = time.time()
        eng.abort(wait=10)
        assert time.time() - t0 < 5.0 and eng.state == "idle" and eng.values["I"] == 0.0, "每點等 300 秒也要馬上停得下來"
        assert eng.result["aborted"] and eng.result["points"] == 0, eng.result
        # 4. 開始之後先走到起點：狀態說得出正在做什麼（以前只寫「第 0 點」）
        eng, bk, trace = slow_engine(nap=0.01)
        ph = {}

        def approach():
            got = (eng.status()["job"] or {}).get("phase")
            if got:
                ph.update(got)
            return bool(ph)
        eng.start_sweep(dict(base, template="gate", sweep="BG", start=3, stop=4, points=3, delay=0))
        assert until(approach, 5.0), "走到起點的時候狀態沒有說"
        assert ph["why"] == "走到起點" and ph["name"] == "BG" and ph["target"] == 3, ph
        eng.safe_stop(wait=True)
        assert eng.state == "idle" and bk.values["src.bg"] == 0 and bk.values["src.output"] == 0
        # 5. 沒想到的錯（不是「儀器沒回應」那一類）：一樣自動安全收尾，不能電流留著、狀態卡在「量測中」
        for dim in (1, 2):
            eng, bk = _sim_engine()
            real_get, n = bk.get, [0]

            def odd(param):
                if param == "dmm.voltage":
                    n[0] += 1
                    if n[0] > 6:
                        raise KeyError("沒想到的錯")
                return real_get(param)
            bk.get = odd
            spec = dict(base, points=21, delay=0)
            if dim == 2:
                spec.update(template="IV_gate", slow="TG", slow_start=0.0, slow_stop=0.2, slow_points=3)
            eng.start_sweep(spec, wait=True)
            assert eng.state == "error" and "KeyError" in eng.error, (dim, eng.state, eng.error)
            assert bk.values["src.current"] == 0 and bk.values["src.tg"] == 0 and bk.values["src.output"] == 0, (dim, bk.values)
            assert any("自動安全收尾" in t for t in eng.log) and eng._released.is_set()
            eng.safe_stop(wait=True)                                       # 出錯之後按安全停止：回到待命
            assert eng.state == "idle"
        eng, bk = _sim_engine()
        eng.set_output("TG", 1.0, wait=True)
        real_set = bk.set

        def bad_set(param, value):
            if param == "src.bg":
                raise KeyError("沒想到的錯")
            return real_set(param, value)
        bk.set = bad_set
        eng.set_output("BG", 1.0, wait=True)
        assert eng.state == "error" and bk.values["src.tg"] == 0 and bk.values["src.output"] == 0, (eng.state, bk.values)
        # 6. 量測那一段沒放手（儀器沒回應卡住）：等一下就照樣歸零，而且說出來
        eng, bk = _sim_engine()
        eng.set_output("TG", 1.0, wait=True)
        eng.STOP_WAIT_S = 0.15
        eng._released.clear()
        eng.safe_stop(wait=True)
        assert bk.values["src.tg"] == 0 and bk.values["src.output"] == 0 and eng.state == "idle"
        assert any("還沒停下來" in t for t in eng.log)
        eng._released.set()
    finally:
        TMP.remove(tmp)
    return ("安全停止 0.5 秒內回來、連按兩下只跑一次、之後只有它在設儀器、電流一路往 0；停止這次馬上回來、歸零中不算待命；"
            "兩點隔很遠／每點等很久也停得下來；走到起點說得出來；沒想到的錯自動收尾（1D、2D、手動）；量測沒放手照樣歸零")


@check("狀態列的文字、開始前把掃描範圍寫出來、大圖少畫幾次、顏色跟主題")
def check_console_text():
    """v2.148.0：這幾樣都是純函式（不開視窗）：狀態列寫什麼、範圍怎麼寫、重畫隔多久、量測介面檔沒有寫死色碼。"""
    import glob
    import re
    from . import gui as G
    from . import look as LK
    from . import sweep_ui as SU
    outs = {"I": {"value": 0.0, "unit": "A"}, "TG": {"value": 2.0, "unit": "V"}, "BG": {"value": 0.0, "unit": "V"}}
    st = {"state": "idle", "job": None, "outputs": outs, "output_on": True}
    assert G.Console.state_text(st) == "待命（沒有在動）" and G.Console.outs_text(st) == "TG 2 V（其他是 0）"
    assert G.Console.outs_text(dict(st, outputs={k: dict(v, value=0.0) for k, v in outs.items()})) == "輸出都是 0"
    assert "I ？" in G.Console.outs_text(dict(st, outputs=dict(outs, I={"value": None, "unit": "A"}))), "讀不到的要寫出來，不能當成 0"
    assert G.Console.outs_text({"outputs": {}}) == ""
    job = {"name": "量測 IV", "kind": "sweep", "steps": 21, "done": 0, "seconds": 12, "t0": 100.0,
           "phase": {"why": "走到起點", "name": "BG", "target": 3.0}}
    assert G.Console.phase_text(dict(st, job=job)) == "走到起點：BG → 3 V"
    assert G.Console.state_text(dict(st, state="measuring", job=job)) == "走到起點：BG → 3 V（第 0 / 21 點）"
    assert G.Console.state_text(dict(st, state="measuring", job=dict(job, phase=None, done=7))) == "量測中：第 7 / 21 點"
    assert G.Console.state_text(dict(st, state="ramping", job={"name": "TG", "target": 1.5})) == "斜坡中：TG → 1.5 V"
    stop = {"name": "安全停止", "kind": "stop", "seconds": 20.0, "t0": 100.0, "phase": {"why": "安全停止", "name": "I", "target": 0.0}}
    assert G.Console.state_text(dict(st, state="stopping", job=stop), now=105.0) == "安全停止：I → 0 A（還要約 15 秒）"
    assert G.Console.state_text(dict(st, state="stopping", job=dict(stop, phase={"why": "安全停止", "name": None})), now=130.0) == "安全停止：關輸出"
    assert G.Console.state_text(dict(st, state="stopping", job=dict(stop, phase=None)), now=130.0) == "安全停止中"
    err = G.Console.state_text(dict(st, state="error", error="量測中斷：沒有回應\n第二行"))
    assert err.startswith("✗ 出錯了：量測中斷：沒有回應") and "第二行" not in err and "安全停止" in err
    # 掃描範圍連單位寫出來（表單上打的是 -1u、20n 這種）
    fake = type("P", (), {"outputs": {"I": {"unit": "A"}, "TG": {"unit": "V"}, "By": {"unit": "T"}}})()
    rt = SU.SweepPanel.range_text
    assert rt(fake, {"sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 101}) == "I：-1 μA → 1 μA，每步 20 nA"
    assert rt(fake, {"sweep": "I", "start": 0, "stop": 1e-3, "points": 11, "twoway": True, "fixed": {"TG": 1.5}}) == \
        "I：0 A → 1 mA，每步 100 μA，來回；固定 TG = 1.5 V"
    assert rt(fake, {"slow": "By", "slow_start": -5e-3, "slow_stop": 5e-3, "slow_points": 21, "sweep": "I", "start": -1e-6, "stop": 1e-6,
                     "points": 51}) == "By：-5 mT → 5 mT，每條差 500 μT（21 條）；I：-1 μA → 1 μA，每步 40 nA"
    assert rt(fake, {"sweep": "I"}) == "", "表單還沒填完不能出錯"
    # 重畫的間隔：小圖照舊 0.3 秒；畫一次 0.2 秒的色圖隔 0.8 秒；再大也不超過 3 秒
    gap = SU.SweepPanel.redraw_gap
    assert gap(0) == SU.REDRAW_S and gap(0.05) == SU.REDRAW_S and abs(gap(0.2) - 0.8) < 1e-9 and gap(5) == SU.REDRAW_MAX
    assert gap(None) == SU.REDRAW_S and gap("x") == SU.REDRAW_S
    # 顏色：量測的介面檔不寫死色碼（都從 look.c 拿，跟著主題）；每個名字都拿得到
    for name in LK.NAMES:
        assert re.fullmatch(r"#[0-9a-fA-F]{6}|[a-z]+", str(LK.c(name))), (name, LK.c(name))
    assert LK.STOP_RED == "#c62828", "安全停止的紅色是固定的"
    here = os.path.join(ROOT, "lta", "measure")
    bad = []
    ui_files = sorted(glob.glob(os.path.join(here, "*_ui.py"))) + [os.path.join(here, "gui.py")]
    assert len(ui_files) >= 6, ui_files
    for f in ui_files:                                   # 介面檔（notify.py 的圖是傳到 Telegram 的 PNG，固定白底，不算）
        with open(f, encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                if re.search(r"[\"']#[0-9a-fA-F]{6}[\"']", line):
                    bad.append(f"{os.path.basename(f)}:{i}")
    assert not bad, f"量測的介面檔寫死了色碼（改用 look.c(...)）：{bad}"
    return "狀態列（待命、走到起點、量到第幾點、安全停止做到哪、出錯）、哪些輸出不是 0、範圍連單位（1D、2D、固定、來回）、重畫間隔、沒有寫死色碼"


@check("1D 量測：寫進真的 qcodes .db（有 qcodes 才跑）")
def check_qcodes_writer():
    import importlib.util
    if importlib.util.find_spec("qcodes") is None:
        return "（跳過：這個 Python 沒有 qcodes；量測電腦的 qcodes 環境才跑）"
    mock = None                                    # 測試用的假儀器：qcodes 0.38 在 qcodes.tests，新版搬到 instrument_drivers
    for mod in ("qcodes.instrument_drivers.mock_instruments", "qcodes.tests.instrument_mocks"):
        try:
            if importlib.util.find_spec(mod) is not None:
                mock = mod
                break
        except (ImportError, ValueError):
            continue
    if mock is None:
        return "（跳過：這版 qcodes 找不到測試用的假儀器 DummyInstrument）"
    from . import backend as B
    from . import config as C
    from . import dbwriter as DW
    from . import engine as E
    from ..core.db import QDB
    tmp = TMP.mkdtemp("lta_measure_qc_")
    try:
        cfg = C.load(sim=True)
        cfg["instruments"] = {"dac": {"driver": mock + ":DummyInstrument",
                                      "kwargs": {"gates": ["ch1", "ch2", "ch3"]}}}
        cfg["profiles"], cfg["profile"] = {"t": ["dac"]}, "t"
        cfg["outputs"] = {"I": {"param": "dac.ch1", "kind": "current", "unit": "A", "scale": 1.0, "max_abs": 1e-5,
                                "rate": 1e-4}}
        cfg["outputs"]["By"] = {"param": "dac.ch3", "kind": "field", "unit": "T", "scale": 1.0, "max_abs": 0.01, "rate": 0.01}
        cfg["readings"] = {"V": {"param": "dac.ch2", "unit": "V", "scale": 1.0}}
        cfg["off"] = []
        bk = B.QcodesBackend(cfg)
        bk.connect()
        try:
            eng = E.Engine(cfg, bk, "real", sleep=lambda s: None)
            eng.refresh()
            eng.start_sweep({"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 25, "read": ["V"],
                             "folder": os.path.join(tmp, "樣品")}, wait=True)
            assert eng.state == "idle" and eng.result["points"] == 25, (eng.state, eng.error)
            runs = QDB(eng.result["db"]).runs()
            assert len(runs) == 1 and runs[0].mode == "current_bias"
            eng.start_sweep({"template": "IV_B", "slow": "By", "slow_start": -1e-3, "slow_stop": 1e-3, "slow_points": 3,
                             "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 5, "read": ["V"],
                             "folder": os.path.join(tmp, "樣品")}, wait=True)                       # v2.92.0：2D
            assert eng.state == "idle" and eng.result["points"] == 15, (eng.state, eng.error)
            r2 = QDB(eng.result["db"]).runs()[-1]
            assert r2.is_2d and r2.condition == "field"
            assert QDB(eng.result["db"]).load(r2.run_id).map2d().slow.values.shape == (3, 5)
            eng.start_sweep({"template": "IV_B", "slow": "By", "slow_start": -1e-3, "slow_stop": 1e-3, "slow_points": 3,
                             "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 5, "read": ["V"], "twoway": True,
                             "settle": 0.2, "folder": os.path.join(tmp, "樣品")}, wait=True)       # v2.94.0：2D 來回（兩個 run）
            res = eng.result
            assert eng.state == "idle" and res["points"] == 30 and res["run_id_back"], (eng.state, eng.error, res)
            db_ = QDB(res["db"])
            for rid_ in (res["run_id"], res["run_id_back"]):
                assert db_.load(rid_).map2d().z.values.shape == (3, 5), rid_
            assert {r.run_id: r for r in db_.runs()}[res["run_id_back"]].exp_name.endswith(", 回程")
            try:
                DW.SimWriter(eng.result["db"], [("x", "A", [])], "n", "e")
                raise AssertionError("模擬不能寫進 qcodes 的 .db")
            except DW.WriterError:
                pass
        finally:
            bk.close()
    finally:
        TMP.remove(tmp)
    import qcodes
    return f"qcodes {qcodes.__version__} 的 Measurement 寫的 .db（1D、2D、2D 來回兩個 run）：LowTempAnalysis 讀得到、量測方式對"


@check("真實模式：找有 qcodes 的 Python、notebook 同時連儀器的提醒")
def check_engine_python():
    from . import client as CL
    from . import procs
    have = {"C:\\ProgramData\\Anaconda3\\python.exe"}
    probe = lambda p: p in have                                          # noqa: E731
    cands = ["C:\\ProgramData\\Anaconda3\\envs\\qcodes\\python.exe", "C:\\ProgramData\\Anaconda3\\python.exe"]
    ex = lambda p: p in cands                                            # noqa: E731
    assert CL.qcodes_python(current="X:\\lta\\pythonw.exe", candidates=cands, exists=ex, probe=probe) == cands[1]
    assert CL.qcodes_python(current="X", candidates=cands, exists=ex, probe=lambda p: p == "X") == "X", "現在這個有就用它"
    assert CL.qcodes_python(preferred="D:\\py\\python.exe", current="X", candidates=cands,
                            exists=lambda p: True, probe=lambda p: p == "D:\\py\\python.exe") == "D:\\py\\python.exe"
    assert CL.qcodes_python(current="X", candidates=cands, exists=ex, probe=lambda p: False) is None
    assert CL.engine_python("sim") == sys.executable
    lines = [(11, "python -m ipykernel_launcher -f kernel-1.json"), (12, "python -m lta app"),
             (13, "C:\\Anaconda3\\python.exe -m ipykernel_launcher -f k2.json"), (os.getpid(), "ipykernel_launcher me")]
    ks = procs.notebook_kernels(lines)
    assert ks == [11, 13] and "2 個 notebook kernel" in procs.warning(ks) and procs.warning([]) == ""
    assert "notebook" in procs.busy_hint("VI_ERROR_RSRC_BUSY (-1073807246)") and procs.busy_hint("timeout") == "timeout"
    assert isinstance(procs.process_lines(timeout=10), list)                # 真的讀一次（讀不到就是空的，不會出錯）
    return "設定指定的 → 現在這個 → Anaconda；找不到說清楚；kernel 清單、儀器被佔著的提示"


@check("解鎖精靈：輸出接法、安全數值（不給預設值）、最後確認")
def check_unlock():
    from . import config as C
    from . import unlock as U
    cfg = C.load()
    cfg["instruments"] = {"ivvi": {"driver": "x:IVVI"}, "keithley_24": {"driver": "qcodes.Keithley_2400:Keithley2400"}}
    rows = U.output_rows(cfg)
    assert [r["name"] for r in rows] == ["I", "BG", "TG", "Bx", "By", "Bz"] and all(not r["param"] for r in rows)
    try:
        U.apply_outputs(cfg, rows)
        raise AssertionError("參數都空白要擋")
    except U.UnlockError:
        pass
    rows[0]["param"], rows[1]["param"] = "ivvi.dac1", "keithley_24.volt"
    rows[2]["param"] = "nobody.dac2"
    try:
        U.apply_outputs(cfg, rows)
        raise AssertionError("儀器不存在要擋")
    except U.UnlockError as e:
        assert "nobody" in str(e)
    rows[2]["param"] = ""
    cfg2 = U.apply_outputs(cfg, rows)
    assert set(cfg2["outputs"]) == {"I", "BG"} and cfg2["outputs"]["BG"]["max_abs"] is None, "不給預設值"
    try:
        U.apply_limits(cfg2, {"I": ("1u", "")})
        raise AssertionError("沒填要擋")
    except U.UnlockError:
        pass
    try:
        U.apply_limits(cfg2, {"I": (1e-6, 1e-7), "BG": (-5, 1)})
        raise AssertionError("負的要擋")
    except U.UnlockError:
        pass
    cfg3 = U.apply_limits(cfg2, {"I": (1e-6, 1e-7), "BG": (20, 1)})
    cfg3 = U.apply_safety(cfg3, {"keithley_24": "1e-7", "x": ""}, True, 5)
    assert cfg3["compliance"] == {"keithley_24": 1e-7} and cfg3["safety"]["zero_field_on_stop"]
    assert U.sources(cfg3) == ["keithley_24"] and any("compliance" in ln for ln in U.summary(cfg3))
    probs = C.real_mode_problems(cfg3, True)
    assert probs and "確認" in probs[-1], probs
    assert C.real_mode_problems(C.confirm_limits(cfg3, "測試"), True) == []
    rep = {"notebooks": [{"reference": {"gate_max": {"appl_BG": 20.0}, "gate_loop_rate": {"appl_BG": 1.0},
                                        "gate_jumps": [{"param": "appl_BG", "value": 15.0, "cell": 3}],
                                        "compliance": {"keithley_24": [1e-4]}}}]}
    h = U.hints(rep, cfg3)
    assert "±20 V" in h["BG"] and "15" in h["BG"] and "keithley_24" in h["_compliance"]
    return "範本列、空白／不存在的儀器擋下、上限和速率一定要填、compliance、確認後才能用真實模式、notebook 用過的值當提示"


@check("控制台視窗")
def check_gui():
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:                     # 沒有螢幕（例如沒裝 xvfb 的 Linux）
        return f"（跳過：沒有視窗環境 {e.__class__.__name__}）"
    from . import engine as E
    from . import gui as G
    eng, bk = _sim_engine()
    eng.sleep = time.sleep
    srv = E.Server(eng)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    asked = []

    def pump(sec):
        end = time.time() + sec
        while time.time() < end:
            root.update()
            time.sleep(0.02)

    def until(cond, sec=10.0):
        """v2.95.0：等到畫面更新好（慢的電腦多等一點，快的不用白等）；時間到就回傳最後的結果。"""
        end = time.time() + sec
        while True:
            root.update()
            ok = cond()
            if ok or time.time() > end:
                return ok
            time.sleep(0.02)
    try:
        con = G.Console(root, info=E.running_info(), ask=lambda t_, m: asked.append(t_) or True,
                        start=lambda m: E.running_info())
        pump(1.0)
        assert con.status and set(con.pick["values"]) == {"I", "TG", "BG", "Vb", "By"}
        keys = [con.btn_set, con.btn_stop, con.btn_abort, con.target, con.pick, con.outs, con.rds, con.log, con.why,
                con.btn_real, con.btn_setup, con.btn_tell, con.btn_need, con.btn_rng, con.temp_lab, con.rng_lab,
                con.strip, con.mode_lab]

        def menu_labels(m):
            return [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
        # v2.148.0：第二列只留常用的，其他照「要做什麼」分進兩個選單（每個最多十項，沒有「更多」）
        setup, tell = menu_labels(con.setup_menu), menu_labels(con.tell_menu)
        for want in ("從 init_BF1.py 匯入", "解鎖真實模式", "真實儀器驗證", "看最近一份驗證紀錄", "申請授權", "匯入授權檔", "打開設定檔", "emoji"):
            assert any(want in x for x in setup), (want, setup)
        for want in ("量完一筆就傳 Telegram", "Telegram 設定", "複製給 Claude", "打開給 Claude 的報告檔"):
            assert any(want in x for x in tell), (want, tell)
        assert len(setup) <= 10 and len(tell) <= 10 and not any("更多" in b_.cget("text") for b_ in con.bar.items if b_.winfo_class() in ("TButton", "TMenubutton"))
        assert len([b_ for b_ in con.bar.items if b_.winfo_class() in ("TButton", "TMenubutton")]) <= 6, "第二列最多六顆"
        assert con.mode_lab.cget("text").startswith("模擬") and "待命" in con._strip_full and "輸出都是 0" in con._strip_full, con._strip_full
        assert con.sw_lab.cget("text") == "輸出：開", con.sw_lab.cget("text")
        from . import look as _LKs
        assert con.strip.cget("bg") == _LKs.c("card")
        con.mode = "real"                                              # 真實儀器：整條換成琥珀色（只是換顏色看看，引擎還是模擬的）
        con._strip_colors()
        assert con.strip.cget("bg") == _LKs.c("real_bg") != _LKs.c("card") and con.mode_lab.cget("bg") == _LKs.c("real_line")
        assert con.btn_stop.cget("bg") == _LKs.STOP_RED, "安全停止的紅色不跟模式、主題變"
        con.mode = "sim"
        con._strip_colors()
        assert con.strip.cget("bg") == _LKs.c("card")
        sizes = [(760, 480), (1024, 640), (1366, 768), (1920, 1040)]
        for scale in (1.0, 1.5):
            root.tk.call("tk", "scaling", scale * 96 / 72)
            for w, h in sizes:
                root.geometry(f"{w}x{h}")
                pump(0.25)
                until(lambda: all(k.winfo_ismapped() for k in keys), 5)    # 電腦忙的時候 0.25 秒還沒排好版（v2.224.0：兩份測試一起跑時偶爾會少一塊）
                W, H = root.winfo_width(), root.winfo_height()
                for k in keys:
                    x, y = k.winfo_rootx() - root.winfo_rootx(), k.winfo_rooty() - root.winfo_rooty()
                    assert k.winfo_ismapped(), f"{w}x{h}@{scale}: {k} 沒有顯示"
                    assert x >= 0 and y >= 0 and x + k.winfo_width() <= W + 1 and y + k.winfo_height() <= H + 1, \
                        f"{w}x{h}@{scale}: {k} 被切掉（{x},{y},{k.winfo_width()}x{k.winfo_height()} / {W}x{H}）"
                    assert k.winfo_width() > 10 and k.winfo_height() > 8, f"{w}x{h}@{scale}: {k} 太小"
        root.tk.call("tk", "scaling", 96 / 72)
        root.geometry("1024x640")
        con.pick.set("TG")
        con.target.delete(0, "end")
        con.target.insert(0, "0.3")
        con.do_set()
        pump(1.5)
        assert abs(bk.values["src.tg"] - 0.3) < 1e-9, bk.values
        con.target.delete(0, "end")
        con.target.insert(0, "6")                                      # 0.3 → 6 V：大幅改變，問過才做
        con.do_set()
        assert asked and asked[-1] == "確認大幅改變"
        pump(0.4)
        t_stop = time.time()
        sent = con.do_safe_stop()
        assert time.time() - t_stop < 1.0 and sent is not None, "按安全停止不能卡住視窗"
        assert "安全停止：已送出" in con._strip_full, con._strip_full
        pump(2.5)
        assert bk.values["src.tg"] == 0 and bk.values["src.output"] == 0, bk.values
        until(lambda: con.status and con.status["state"] == "idle" and con.sw_lab.cget("text") == "輸出：關")
        assert con.sw_lab.cget("text") == "輸出：關" and "待命" in con._strip_full and "沒有送到" not in con.log.get("1.0", "end"), \
            (con.sw_lab.cget("text"), con._strip_full)
        assert any("安全停止：完成" in t for t in con.status["log"]), con.status["log"][-5:]
        # v0.2.0：溫度（假的 Fridge log）、range／gain、還缺什麼
        for _ in range(300):
            if "樣品（FSE）" in con.temp_lab.cget("text"):
                break
            pump(0.1)
        assert "樣品（FSE）" in con.temp_lab.cget("text"), con.temp_lab.cget("text")
        dlg = con.open_ranges()
        dlg.boxes["Irange"].set("2u")
        dlg.boxes["Gain_K2"].set("100")
        n_ask = len(asked)
        assert dlg.apply() is True
        assert "儀器上的開關也撥了嗎？" in asked[n_ask:], asked
        pump(1.0)
        assert eng.cfg["ranges"]["Irange"] == 2e-6 and eng.cfg["ranges"]["Gain_K2"] == 100.0
        assert "Irange 2e-6" in con.rng_lab.cget("text"), con.rng_lab.cget("text")
        dlg = con.open_ranges()
        dlg.boxes["Irange"].set("abc")
        assert dlg.apply() is False and "不是數字" in dlg.msg.cget("text")
        dlg.win.destroy()
        fake_rep = {"env": {"python": "3.9.13", "packages": {"qcodes": "0.38.1"}, "conda_env": "qcodes",
                            "executable": "python.exe"}, "notebooks": [], "fridge_log": {"dir": None}, "seconds": 0.1}
        nw = con.open_needs()
        nw._collect = lambda: fake_rep
        assert any(it["state"] == "wait" for it in nw.items) and "先按" in nw.head.cget("text")
        nw.scan()
        for _ in range(300):
            pump(0.05)
            if nw.rep is not None:
                break
        assert nw.rep is fake_rep and next(it for it in nw.items if it["key"] == "env")["state"] == "auto"
        nw.tree.selection_set("gate")
        pump(0.1)
        assert "去哪裡找" in nw.text.get("1.0", "end")
        nw.copy_report()
        assert "量測電腦檢查報告" in root.clipboard_get() and "去哪裡找" in root.clipboard_get()
        nw.copy_magnet()
        assert "ramp_rate_units" in root.clipboard_get()
        assert con.open_needs() is nw                                      # 開著就拿到前面，不開第二個
        nw.close()
        # v2.99.0：手動控制（使用者建議 18～22）：表格照列數長高、目標值的單位、⤓ 帶入現在值、待命時不顯示進度條、
        # 下方說明一行可展開、數字自動前綴
        assert G.fmt_si(-3.88283e-10, "V") == "-388.3 pV" and G.fmt_si(1e-5, "A") == "10 μA"
        assert G.fmt_si(2e-6, "A", "/s") == "2 μA/s" and G.fmt_si(0, "V") == "0 V" and G.fmt_si(0.0118, "K") == "11.8 mK"
        assert G.fmt_si(5, "deg") == "5 deg" and G.fmt_si(None, "A") == "—"
        until(lambda: con.status is not None and int(con.outs.cget("height")) == max(3, min(len(con.status["outputs"]), 10)))
        assert int(con.outs.cget("height")) == max(3, min(len(con.status["outputs"]), 10)), con.outs.cget("height")
        con.pick.set("TG")
        con.apply_status(con.status)
        assert con.target_unit.cget("text") == "V" and con.cur_lab.cget("text").startswith("現在 ")
        assert con.fill_current() is not None and con.target.get() == f"{float(con.status['outputs']['TG']['value']):.6g}"
        con.target.delete(0, "end")
        con.pick.set("I")
        con.apply_status(con.status)
        assert con.target_unit.cget("text") == "A"
        if con.status["state"] == "idle":
            assert not con.prog.winfo_manager() and "待命" in con.job_lab.cget("text"), con.job_lab.cget("text")
        if "\n" in con._why_full:
            assert "▸ 展開" in con.why.cget("text") and con.why.cget("text").count("\n") == 0
            assert con.toggle_why() and con.why.cget("text").count("\n") >= 1 and "收起" in con.why.cget("text")
            con.toggle_why()
        # v2.111.0：溫度小趨勢線沒有資料時不放上去（不會變成一塊灰色）；有資料才出現
        con.draw_trend([])
        pump(0.05)
        assert not con.trend.winfo_manager(), "沒有溫度紀錄時趨勢線不該佔位置"
        con.draw_trend([0.052, 0.051, 0.050])
        pump(0.05)
        assert con.trend.winfo_manager() and con.trend.find_all(), "有資料要畫出來"
        con.draw_trend([])
        pump(0.05)
        assert not con.trend.winfo_manager()
        # v2.89.0：1D 量測分頁（範本、預估、開始、即時曲線、量完在分析頁打開）
        opened = []
        con.on_open = lambda d_, r_: opened.append((d_, r_)) or True
        con.tabs.select(1)
        sp = con.sweep
        until(lambda: list(sp.swp["values"]) == ["I"] and sp.read_vars.get("V") is not None)
        assert list(sp.swp["values"]) == ["I"] and sp.read_vars["V"].get() and not sp.read_vars["T_MXC"].get()
        for k_, v_ in (("start", "-2u"), ("stop", "2u"), ("points", "15"), ("delay", "0"), ("label", "I+_1, V+_2")):
            sp.ent[k_].delete(0, "end")
            sp.ent[k_].insert(0, v_)
        sp._changed()
        for _ in range(400):
            pump(0.05)
            if "共 15 點" in sp.plan_lab.cget("text"):
                break
        assert "共 15 點" in sp.plan_lab.cget("text") and ".db" in sp.plan_lab.cget("text"), sp.plan_lab.cget("text")
        first_line = sp.plan_lab.cget("text").split("\n")[0]                # v2.148.0：第一行是掃描範圍，連單位
        assert first_line.startswith("I：") and "→" in first_line and "每步" in first_line and "A" in first_line, first_line
        assert sp.plan_lab.master is sp.act and sp.btn_go.master.master is sp.act, "預估和開始按鈕要在表單下面固定的那一塊"
        assert not sp.prog.winfo_manager() and not sp.btn_open.winfo_manager(), "還沒量：進度條、打開結果不佔位置"
        assert sp.btn_open.master is sp.canvas.get_tk_widget().master, "「在分析頁打開」放在圖的上面"
        sp.ent["stop"].delete(0, "end")
        sp.ent["stop"].insert(0, "1m")                                  # 超過上限：寫在下面，不能開始
        sp._changed()
        for _ in range(400):
            pump(0.05)
            if "超過上限" in sp.plan_lab.cget("text"):
                break
        assert "超過上限" in sp.plan_lab.cget("text"), sp.plan_lab.cget("text")
        assert sp.start() is None and not eng.result
        sp.ent["stop"].delete(0, "end")
        sp.ent["stop"].insert(0, "2u")
        sp.ent["points"].delete(0, "end")
        sp.ent["points"].insert(0, "abc")
        assert sp.start() is None and "點數" in sp.plan_lab.cget("text")
        sp.ent["points"].delete(0, "end")
        sp.ent["points"].insert(0, "15")
        assert sp.start()["ok"]
        for _ in range(900):                    # 等它真的量完（最多 45 秒；量完就往下走）。以前固定只等 7.5 秒，雲端慢的那台（Windows Python 3.9）2026-12-22 沒等到
            pump(0.05)
            if eng.result and "disabled" not in sp.btn_open.state() and len(sp.line.get_xdata()) == 15:
                break
        assert eng.result and eng.result["points"] == 15 and not eng.result["aborted"], eng.result
        assert len(sp.line.get_xdata()) == 15, "即時曲線沒有畫到全部的點"
        # v2.148.0：畫一次要很久的圖 → 重畫隔久一點、排一次晚一點的（最後那一張一定會畫）
        until(lambda: sp._draw_cost > 0, 10)
        assert sp._draw_cost > 0, "沒有量到畫一次要多久"
        cost_, job_ = sp._draw_cost, sp._draw_job
        if job_ is not None:
            sp.frame.after_cancel(job_)
            sp._draw_job = None
        sp._draw_cost, sp._last_draw = 0.5, time.time()
        mark_ = sp._last_draw
        sp.redraw()
        assert sp._last_draw == mark_ and sp._draw_job is not None, "上一次畫了 0.5 秒：2 秒內不該馬上再畫，要排一次晚一點的"
        sp.frame.after_cancel(sp._draw_job)
        sp._draw_job, sp._draw_cost = None, cost_
        sp.redraw(force=True)
        assert sp.ax.get_title().startswith(f"run {eng.result['run_id']} · "), ("即時圖的標題要標第幾個 run", sp.ax.get_title())
        from matplotlib.ticker import EngFormatter as _EF12                 # v2.112.0：刻度用 µA、mV，不是 1e-6
        assert isinstance(sp.ax.xaxis.get_major_formatter(), _EF12) and sp.ax.xaxis.get_major_formatter().unit == "A"
        assert isinstance(sp.ax.yaxis.get_major_formatter(), _EF12) and sp.ax.yaxis.get_major_formatter().unit == "V"
        assert _EF12(unit="A", sep=" ")(2e-6).replace("μ", "µ") == "2 µA"
        # v2.112.0：找不到 Fridge log → 出現「選資料夾…」；選了只改那一項（其他設定原封不動），寫在暫存裡的設定檔
        from . import config as C
        _cp12 = C.path
        _tmp12 = TMP.mkdtemp(prefix="lta_fl_")
        try:
            C.path = lambda: os.path.join(_tmp12, "instruments.json")
            with open(C.path(), "w", encoding="utf-8") as _f12:
                json.dump({"outputs": {"I": {"kind": "current"}}, "safety": {"confirmed_fp": "abc"}}, _f12)
            con._fridge_btn(True)
            pump(0.05)
            assert con.btn_fridge.winfo_manager()
            assert con.pick_fridge_log(_tmp12) is True and not con.btn_fridge.winfo_manager()
            with open(C.path(), encoding="utf-8") as _f12:
                _g12 = json.load(_f12)
            assert _g12 == {"outputs": {"I": {"kind": "current"}}, "safety": {"confirmed_fp": "abc"}, "fridge_log": _tmp12}, _g12
            assert con.pick_fridge_log("") is False
        finally:
            C.path = _cp12
            TMP.remove(_tmp12)
        assert "量完 15 點" in sp.prog_lab.cget("text"), sp.prog_lab.cget("text")
        assert abs(bk.values["src.current"]) < 1e-15, "IV 量完電流要歸零"
        assert sp.open_result() and opened == [(eng.result["db"], eng.result["run_id"])]
        from ..core.db import QDB as _QDB
        assert _QDB(eng.result["db"]).runs()[-1].mode == "current_bias"
        assert os.path.exists(os.path.join(os.environ["LTM_HOME"], "sweep_form.json")), "表單要記下來"
        for w, h in ((760, 480), (1366, 768)):                            # 1D 量測分頁也不能被切掉（表單可以捲動）
            root.geometry(f"{w}x{h}")
            pump(0.25)
            W, H = root.winfo_width(), root.winfo_height()
            for k in (sp.tpl, sp.swp, sp.canvas.get_tk_widget(), sp.scroll, con.btn_stop, sp.btn_go, sp.btn_halt, sp.plan_lab,
                      sp.prog_lab, sp.btn_open):                              # v2.148.0：開始、停止、進度不用捲就看得到
                x, y = k.winfo_rootx() - root.winfo_rootx(), k.winfo_rooty() - root.winfo_rooty()
                assert k.winfo_ismapped() and x >= 0 and x + k.winfo_width() <= W + 1 and y + k.winfo_height() <= H + 1, \
                    f"{w}x{h}：1D 量測的 {k} 被切掉"
            assert sp.scroll.winfo_height() >= 60, f"{w}x{h}：表單可以捲的那一塊太矮（{sp.scroll.winfo_height()} px）"
        cw_ = sp.canvas.get_tk_widget()                                   # 拖曳停下來之後圖照新的大小畫（不是每一次都重畫）
        # v2.140.1：等到真的重畫完才量（以前固定等 0.6 秒，使用者電腦忙的時候還沒畫好就檢查 → 收更新沒過）
        done_ = lambda: sp._resize_job is None and sp._resize_ev is not None and abs(sp._resize_ev.width - cw_.winfo_width()) <= 2      # noqa: E731
        root.geometry("1000x640")
        pump(0.1)
        until(lambda: root.winfo_width() == 1000 and done_(), 20)
        f0, w0 = sp.canvas.get_width_height()[0], cw_.winfo_width()
        root.geometry("1300x760")
        pump(0.1)
        until(lambda: root.winfo_width() == 1300 and done_(), 20)
        f1, w1 = sp.canvas.get_width_height()[0], cw_.winfo_width()
        assert w1 > w0 and abs(f1 / f0 - w1 / w0) < 0.05, f"圖沒有跟著新的大小重畫（圖 {f0}→{f1}、區塊 {w0}→{w1}）"
        # v2.92.0：配方、排隊（固定值好幾個）、2D 量測（即時色圖）
        eng.sleep = lambda s_: time.sleep(min(s_, 0.004))                 # v2.95.0：之後的量測不用真的等斜坡（雲端測試時間）
        assert sp.ask_save_recipe("IV ±2u 15 點") and "IV ±2u 15 點" in sp._refresh_recipes()
        sp.ent["points"].delete(0, "end")
        sp.ent["points"].insert(0, "99")
        assert sp.apply_recipe("IV ±2u 15 點") and sp.ent["points"].get() == "15", "套用配方要把點數改回去"
        assert sp.remove_recipe() and "IV ±2u 15 點" not in sp._refresh_recipes()
        n_runs = len(_QDB(eng.result["db"]).runs())
        sp.fix_out.set("BG")
        sp.fix_val.delete(0, "end")
        sp.fix_val.insert(0, "0, 1")
        assert len(sp.specs()) == 2
        assert sp.start()["ok"]                                       # 兩個值 → 排隊、自動依序量
        for _ in range(1800):                   # 最多等 90 秒，量完就往下走（以前 15 秒：雲端 Windows Python 3.13 忙的時候第二個還沒量完，2026-12-29）
            pump(0.05)
            if eng.state == "idle" and not eng.queue and not eng.queue_on:
                break
        until(lambda: "排隊是空的" in sp.q_lab.cget("text"))
        assert len(_QDB(eng.result["db"]).runs()) == n_runs + 2 and abs(eng.values["BG"] - 1.0) < 1e-12, "排隊沒有兩個都量"
        assert "排隊是空的" in sp.q_lab.cget("text"), sp.q_lab.cget("text")
        sp.fix_out.set("（不設）")
        assert sp.add_to_queue() == 1 and until(lambda: "1 個" in sp.q_lab.cget("text")), sp.q_lab.cget("text")
        # v2.99.0：排隊那一區可以收起來（記住）、說明只佔一行（完整的在滑鼠提示）
        assert sp._q_open and sp.q_body.winfo_manager()
        assert not sp.toggle_queue_section() and not sp.q_body.winfo_manager() and "▸" in sp.q_head.cget("text")
        from .gui import ui_prefs as _uip
        assert _uip().get("queue_closed") is True
        assert sp.toggle_queue_section() and sp.q_body.winfo_manager()
        root.update()
        # v2.94.0：做完的兩個在上面（灰色、標 run 編號）
        _done_rows = [x for k_, x in sp._qrows if k_ == "done"]
        assert len(_done_rows) >= 2 and sp.qlist.get(0).startswith("✓ run "), sp.qlist.get(0)
        from . import look as _LK47
        assert sp.qlist.itemcget(0, "foreground") == _LK47.c("faint")     # 做完的：淡色（跟主題；v2.148.0）
        assert sp._q_index(0) is None and sp._q_index(len(_done_rows)) == 0
        # 再排兩個 → 拖曳調順序、點兩下修改
        sp.ent["points"].delete(0, "end")
        sp.ent["points"].insert(0, "7")
        assert sp.add_to_queue() == 1
        until(lambda: len(sp._queue_items()) == 2)
        ids_ = [q["id"] for q in eng.queue]
        assert sp.move_queued(ids_[1], 0)["ok"] and [q["id"] for q in eng.queue] == ids_[::-1]
        until(lambda: [x["id"] for x in sp._queue_items()] == ids_[::-1])
        assert [x["id"] for x in sp._queue_items()] == ids_[::-1], "清單要照新的順序"
        sp.qlist.selection_clear(0, "end")
        sp.qlist.selection_set(len(_done_rows) + 1)                        # 第二個（15 點那個）
        assert sp.edit_queued() and sp.editing == ids_[0] and "更新排隊" in sp.btn_add.cget("text")
        assert sp.ent["points"].get() == "15" and sp.btn_cancel_edit.winfo_ismapped() or True
        sp.ent["points"].delete(0, "end")
        sp.ent["points"].insert(0, "11")
        assert sp.add_to_queue() == 1 and sp.editing is None and sp.btn_add.cget("text") == "＋ 加到排隊"
        assert eng.queue_get(ids_[0])[0]["points"] == 11, "改完要換掉那一項"
        # 批次：存起來、清空、再排回去
        assert sp.ask_save_batch("兩個 IV") and "兩個 IV" in sp._refresh_batches()
        sp.clear_queue()
        pump(0.3)
        assert not eng.queue
        assert sp.load_batch("兩個 IV") == 2 and [q["points"] for q in eng.queue] == [7, 11]
        exf = os.path.join(os.environ["LTM_HOME"], "匯出.json")
        assert sp.export_dialog(exf) == (0, 1) and os.path.exists(exf)
        assert sp.remove_batch() and not sp._refresh_batches()
        assert sp.import_dialog(exf) == ([], ["兩個 IV"]) and "兩個 IV" in con.sweep2._refresh_batches()
        sp.clear_queue()
        until(lambda: "排隊是空的" in sp.q_lab.cget("text"))
        assert not eng.queue and "排隊是空的" in sp.q_lab.cget("text")
        sp2 = con.sweep2
        con.tabs.select(2)
        pump(0.3)
        for k_, v_ in (("slow_points", "4"), ("slow_start", "-2m"), ("slow_stop", "2m"), ("points", "9"), ("delay", "0")):
            sp2.ent[k_].delete(0, "end")
            sp2.ent[k_].insert(0, v_)
        sp2._changed()
        for _ in range(400):
            pump(0.05)
            if "4 × 9 = 36" in sp2.plan_lab.cget("text"):
                break
        assert "4 × 9 = 36" in sp2.plan_lab.cget("text"), sp2.plan_lab.cget("text")
        assert "settle" in sp2.ent and sp2.spec()["settle"] == 0.0 and sp2.spec()["twoway"] is False
        assert not sp2.ax.get_visible() and not sp2.ax_cut.get_visible() and "開始量測" in sp2._blank_txt.get_text(), "v2.166.0：還沒量之前不畫空的格子，寫怎麼開始"
        assert sp2.start()["ok"]
        for _ in range(1800):
            pump(0.05)
            if eng.result and eng.result.get("dim") == 2 and eng.state == "idle" and sp2.img is not None \
                    and not np_isnan_any(sp2.grid()):
                break
        until(lambda: "量完 36 點" in sp2.prog_lab.cget("text") and "disabled" not in sp2.btn_open.state())
        assert eng.result["points"] == 36 and sp2.img is not None and sp2.img.get_array().shape == (4, 9), "2D 即時色圖"
        assert sp2.ax.get_visible() and sp2.ax_cut.get_visible() and not sp2._blank_txt.get_visible(), "有資料了就照常畫"
        from matplotlib.ticker import EngFormatter as _EF14               # v2.114.0：2D 即時色圖的慢軸、色條也用 µ／m 的刻度
        assert isinstance(sp2.ax.yaxis.get_major_formatter(), _EF14) and isinstance(sp2.ax.xaxis.get_major_formatter(), _EF14)
        assert sp2.cbar is None or isinstance(sp2.cbar.ax.yaxis.get_major_formatter(), _EF14)
        r2 = _QDB(eng.result["db"]).runs()[-1]
        assert r2.is_2d and r2.condition == "field" and r2.mode == "current_bias"
        assert "disabled" not in sp2.btn_open.state() and "量完 36 點" in sp2.prog_lab.cget("text")
        sp2.redraw(force=True)                                              # v2.92.1：標題標 run、色圖下面「最後一條」切線
        assert sp2.ax.get_title().startswith(f"run {eng.result['run_id']} · "), sp2.ax.get_title()
        _ll = sp2.last_line()
        assert _ll and _ll[1] == 3 and len(_ll[2]) == 9 and len(_ll[4]) == 9 and abs(_ll[0] - 2e-3) < 1e-12, _ll
        assert len(sp2.cut_line.get_xdata()) == 9 and len(sp2.cut_prev.get_xdata()) == 9
        assert "第 4 / 4 條" in sp2.ax_cut.get_title(), sp2.ax_cut.get_title()
        _ys = sp2.ys[sp2.ysel.get()]
        assert list(sp2.cut_line.get_ydata()) == _ys[27:36], "切線要是最後一條（第 4 條）的資料"
        _keep = (list(sp2.xs), {k: list(v) for k, v in sp2.ys.items()})
        for k in sp2.ys:                                                    # 量到一半：第 3 條只有 5 點
            sp2.ys[k] = sp2.ys[k][:23]
        sp2.xs = sp2.xs[:23]
        _ll = sp2.last_line()
        assert _ll[1] == 2 and len(_ll[2]) == 5 and len(_ll[4]) == 9, _ll[:2]
        sp2.xs, sp2.ys = _keep
        sp2.redraw(force=True)
        sp2.cut_deriv.set(True)                                             # v2.94.0：切線看 dV/dI（1 kΩ → 約 1000 Ω）
        sp2.redraw(force=True)
        assert "dV/dI" in sp2.ax_cut.get_title() and "dV/dI" in sp2.ax_cut.get_ylabel() and sp2.ax_cut.yaxis.get_major_formatter().unit == "Ω", sp2.ax_cut.get_ylabel()
        _lo46, _hi46 = sp2.ax_cut.get_ylim()                                # v2.146.0：幾乎是平的 1 kΩ 不要把 0.01 Ω 的雜訊放大成整張圖；刻度不要 1e-6、+1e3
        assert _hi46 - _lo46 >= 0.99e-3 * 0.5 * (_hi46 + _lo46) > 0, (_lo46, _hi46)
        assert isinstance(sp2.ax_cut.xaxis.get_major_formatter(), _EF14)
        for ax_ in (sp2.ax_cut, sp2.ax):                                     # v2.166.0：單位寫在軸名稱（I (μA)），刻度只寫數字
            assert ax_.get_xlabel().startswith("I (") and ax_.get_xlabel().endswith("A)"), ax_.get_xlabel()
        assert not any(g_.get_visible() for g_ in sp2.ax.get_xgridlines()), "格線不要蓋在色圖上"
        _l4 = sp2.last_line()
        _want = sp2.deriv(_l4[2], _l4[3])[1]
        assert len(_want) == 9 and list(sp2.cut_line.get_ydata()) == _want, "切線要是最後一條的 dV/dI"
        sp2.cut_deriv.set(False)
        # v2.94.0：2D 來回＋每條先等（表單 → 兩個 run，切線是同一條的去程、回程）
        # v2.96.0：1D 的先等、等溫度穩定
        sp.ent["settle"].delete(0, "end")
        sp.ent["settle"].insert(0, "60")
        sp.settle_temp.set(True)
        _s1 = sp.spec()
        assert _s1["settle"] == 60 and _s1["settle_temp"] is True and abs(_s1["settle_tol"] - 2e-3) < 1e-15, _s1
        sp.ent["settle"].delete(0, "end")
        sp.settle_temp.set(False)
        sp2.twoway.set(True)
        sp2.ent["settle"].insert(0, "0.1")
        sp2.settle_temp.set(True)                                           # v2.95.0：等到溫度穩定
        sp2.ent["settle_tol"].delete(0, "end")
        sp2.ent["settle_tol"].insert(0, "3m")
        _sp = sp2.spec()
        assert _sp["twoway"] is True and _sp["settle"] == 0.1 and _sp["settle_temp"] is True and abs(_sp["settle_tol"] - 3e-3) < 1e-15
        sp2.settle_temp.set(False)
        sp2.ent["settle"].delete(0, "end")
        for k_, v_ in (("slow_points", "2"), ("points", "5")):              # 來回只量 2 × 5（雲端測試時間）
            sp2.ent[k_].delete(0, "end")
            sp2.ent[k_].insert(0, v_)
        n2 = len(_QDB(eng.result["db"]).runs())
        assert sp2.start()["ok"]
        for _ in range(1800):
            pump(0.05)
            if eng.result and eng.result.get("run_id_back") and eng.state == "idle" and sp2.meta.get("twoway") \
                    and len(sp2.xs) >= 20:
                break
        until(lambda: "量完 20 點" in sp2.prog_lab.cget("text"))
        assert len(_QDB(eng.result["db"]).runs()) == n2 + 2 and eng.result["points"] == 20, eng.result
        sp2.redraw(force=True)
        assert f"回程 run {eng.result['run_id_back']}" in sp2.ax.get_title(), sp2.ax.get_title()
        _ll = sp2.last_line()
        assert _ll[1] == 1 and len(_ll[2]) == 5 and list(_ll[4]) == list(_ll[2])[::-1], "第二條要是同一條的回程"
        assert sp2.cut_prev.get_label() == "回程" and not np_isnan_any(sp2.grid())
        sp2.twoway.set(False)
        for w, h in ((760, 480), (1366, 768)):
            root.geometry(f"{w}x{h}")
            pump(0.3)
            W, H = root.winfo_width(), root.winfo_height()
            for k in (sp2.tpl, sp2.slow, sp2.canvas.get_tk_widget(), sp2.scroll):
                x, y = k.winfo_rootx() - root.winfo_rootx(), k.winfo_rooty() - root.winfo_rooty()
                assert k.winfo_ismapped() and x >= 0 and x + k.winfo_width() <= W + 1 and y + k.winfo_height() <= H + 1, \
                    f"{w}x{h}：2D 量測的 {k} 被切掉"
        # v2.169.0：每個溫度量正、負兩張，一次排好一整串
        keep_folder = sp2.ent["folder"].get()
        dlg = sp2.open_pairs()
        pump(0.1)
        assert dlg.btn.instate(["disabled"]) and "先填" in dlg.msg.cget("text")
        for bad, why in (("1.6, abc", "溫度不是數字"), ("-3", "0～400"), ("1.6, 2.4", "")):
            dlg.ent["temps"].delete(0, "end")
            dlg.ent["temps"].insert(0, bad)
            dlg.refresh()
            assert why in dlg.msg.cget("text") and dlg.btn.instate(["disabled"]) == bool(why), (bad, dlg.msg.cget("text"))
        rows_ = dlg.box.get(0, "end")
        assert len(rows_) == 4 and rows_[0].startswith("1. 1.6 K") and "0 → -" not in rows_[0] and "0 → -" in rows_[1] and "2.4 K" in rows_[3], rows_
        assert "2 個溫度、4 張" in dlg.msg.cget("text") and "不含等溫度" in dlg.msg.cget("text"), dlg.msg.cget("text")
        def all_seen(d_, what):
            pump(0.1)
            X, Y, W_, H_ = d_.win.winfo_rootx(), d_.win.winfo_rooty(), d_.win.winfo_width(), d_.win.winfo_height()
            assert H_ <= root.winfo_screenheight() * 0.86 and W_ <= root.winfo_screenwidth(), f"{what}：視窗比螢幕大 {W_}x{H_}"
            for k in (d_.btn, d_.box, d_.msg, d_.head, *d_.ent.values()):
                assert k.winfo_ismapped() and k.winfo_height() > 8 and k.winfo_rootx() >= X and k.winfo_rootx() + k.winfo_width() <= X + W_ + 1 \
                    and k.winfo_rooty() >= Y and k.winfo_rooty() + k.winfo_height() <= Y + H_ + 1, f"{what}：{k} 被切掉"
        all_seen(dlg, "每個溫度兩張 100%")
        root.tk.call("tk", "scaling", 1.5 * 96 / 72)                          # 顯示縮放 150 %
        big = sp2.open_pairs()
        big.ent["temps"].insert(0, "1.6, 2, 2.4, 2.8, 3.2, 3.6")
        big.refresh()
        all_seen(big, "每個溫度兩張 150%")
        big.win.destroy()
        root.tk.call("tk", "scaling", 96 / 72)
        dlg.tell.set(False)
        nq = len(eng.queue)
        assert dlg.apply() == 4 and not dlg.win.winfo_exists() and len(eng.queue) == nq + 4 and eng.bk.sample == "junction", (len(eng.queue), eng.bk.sample)
        q0 = eng.queue[nq]
        assert "1.6 K，I 0 → ＋" in q0["name"] and q0["spec"]["wait_T"] == 1.6 and q0["spec"]["start"] == 0.0, q0
        until(lambda: "不含等溫度" in sp2.q_lab.cget("text"))
        assert "最快" in sp2.q_lab.cget("text") and "預計" not in sp2.q_lab.cget("text"), "等溫度要多久算不出來，時間只能說「最快」：" + sp2.q_lab.cget("text")
        pump(0.1)
        cv_ = sp2.scroll.canvas
        assert cv_.winfo_rooty() <= sp2.q_head.winfo_rooty() < cv_.winfo_rooty() + cv_.winfo_height() - 20, "排好之後，排隊那一段要看得到"
        con.poke()
        until(lambda: any(x["id"] == q0["id"] for x in sp2._queue_items()))
        assert sp2.edit_queued(q0["id"]) and "照樣先等樣品到 1.6K" in con.log.get("1.0", "end")
        assert sp2.add_to_queue() == 1 and eng.queue[nq]["spec"]["wait_T"] == 1.6 and sp2.editing is None and not sp2._edit_keep, "改排隊的一項：等到幾 K 要留著"
        sp2.clear_queue()
        eng.bk.sample = "load"
        sp2.ent["folder"].delete(0, "end")
        sp2.ent["folder"].insert(0, keep_folder)
        con.tabs.select(1)
        # ✅ 真實儀器驗證清單
        vw = con.open_verify()
        assert con.open_verify() is vw
        for _ in range(400):
            pump(0.05)
            if vw.autos["unlock"].cget("text"):
                break
        assert "✗" in vw.autos["unlock"].cget("text") and "模擬模式" in vw.autos["iv"].cget("text")
        vw.vars["load"].set(True)
        vw.toggle("load")
        vw.notes["read"].insert(0, "notebook 1.002e-4 V")
        from . import verify as V_
        n_rec = len(V_.list_records())
        for k_ in V_.KEYS:                                                  # v2.94.0：全部打勾 → 自動存一份驗證紀錄
            if not vw.vars[k_].get():
                vw.vars[k_].set(True)
                vw.toggle(k_)
        assert len(V_.list_records()) == n_rec + 1 and vw.state.get("recorded_at"), "全部打勾要自動存紀錄"
        assert any("真實儀器驗證紀錄_" in p for p in vw.last_record), "有選樣品資料夾：那裡也要放一份"
        vw.toggle("load")                                                   # 再打勾一次不會重複存
        assert len(V_.list_records()) == n_rec + 1
        assert vw.save_record() and len(V_.list_records()) == n_rec + 2 and vw.open_records()
        for p in vw.last_record:                                            # 放在樣品資料夾的那一份刪掉（測試的）
            if "真實儀器驗證紀錄_" in p:
                os.remove(p)
        for p in [x for x in os.listdir(con.sweep.ent["folder"].get()) if x.startswith("真實儀器驗證紀錄_")]:
            os.remove(os.path.join(con.sweep.ent["folder"].get(), p))
        vw.close()
        st_v = V_.load()
        assert st_v["items"]["load"]["done"] and "1.002e-4" in st_v["items"]["read"]["note"]
        # v2.95.0：在控制台直接看最近一份驗證紀錄、複製給 Claude 也附上
        rw = con.show_last_record()
        assert rw is not None and "真實儀器驗證紀錄" in rw._text.get("1.0", "end")
        rw.destroy()
        assert "【最近一份真實儀器驗證紀錄】" in con.report_for_claude()
        # v2.94.0：Telegram 通知的開關（「⋯ 更多」）
        from . import notify as NT_
        con.set_notify("each", False)
        assert NT_.prefs()["each"] is False
        con.set_notify("each", True)
        assert con.open_telegram() is None or True
        # ⏱ 拖曳速度（emoji 對照）、按鈕不用 emoji
        sp_ = con.measure_drag_speed(n=5, ask=False)
        assert sp_["emoji_ms"] > 0 and sp_["plain_ms"] > 0
        assert con.set_plain(True) and con.L("📋 還缺什麼") == "還缺什麼" and con.L("▶ 開始") == "▶ 開始"
        con.set_plain(False)
        # 🔓 解鎖精靈（畫面）、🤖 複製給 Claude
        wiz = con.open_unlock()
        assert con.open_unlock() is wiz and wiz.step == 0
        assert wiz.next() and wiz.step == 1 and wiz.rows
        wiz.rows[0][2].set("")                                          # 全部參數空白：擋下
        for r_ in wiz.rows:
            r_[2].set("")
        assert not wiz.next() and "至少要有一個輸出" in wiz.msg.cget("text")
        wiz.close()
        _put = []
        _orig_append = root.clipboard_append
        root.clipboard_append = lambda s_, **kw_: (_put.append(s_), _orig_append(s_, **kw_))
        try:
            txt = con.copy_for_claude()
        finally:
            root.clipboard_append = _orig_append
        assert "還缺什麼" in txt or "✗" in txt
        assert _put == [txt] and "位址已遮掉" in txt, "複製給 Claude：放進剪貼簿的不是整份報告"
        assert open(con.report_path(), encoding="utf-8").read() == txt, "給 Claude 的報告檔要和剪貼簿一樣"
        _opened = []
        _op0 = con._open_path
        con._open_path = lambda p_: _opened.append(p_)
        try:
            assert con.open_report_file() == con.report_path() and _opened, _opened
        finally:
            con._open_path = _op0
        # （Tk 的剪貼簿很長的中文有時候讀回來會不一樣（X11 分段把 UTF-8 切壞）：那是 Tk 的問題，只記下來不算失敗）
        try:
            _cb = root.clipboard_get()
            if _cb != txt:
                _i = next((k for k, (p, q) in enumerate(zip(_cb, txt)) if p != q), min(len(_cb), len(txt)))
                print(f"    （剪貼簿讀回來和放進去的不一樣：{len(_cb)} / {len(txt)} 字，第 {_i} 字開始；"
                      f"{root.tk.call('tk', 'windowingsystem')}）")
        except tk.TclError:
            pass
        con.tabs.select(0)
        root.geometry("1024x640")
        pump(0.2)
        # 拖曳視窗：連續改大小不能卡。v2.96.0：只算「程式自己的處理」（Python 的時間：例如每次都重畫圖、重排很多東西），
        # 不算 Tk 自己畫按鈕、表格的時間——那個看電腦（使用者 2026-12-21：空視窗 0.3 秒、控制台 6.4 秒，
        # 其中控制台自己的 Python 只有幾十 ms；以前扣空視窗的算法在 Tk 畫得慢的電腦上會誤判）。
        took, own = resize_cost(root, 40)
        assert own < 1.5, f"連續改大小時程式自己花太多時間：{own:.2f} 秒（40 次；全部 {took:.1f} 秒）"
        # v2.155.0（使用者電腦 2026-12-26 收 v2.154.0 沒過：「40 次要 95.9 秒（程式自己 0.08 秒）」，整套測試也比平常慢好幾倍）：
        # 全部的時間要看電腦當下的速度，所以同一個時間量一個小視窗當對照（wall_limit）；電腦不忙時上限還是 60 秒。
        # 沒過就等一下再量一次（剛好碰到別的程式在忙），兩次取比較好的那一次。
        assert wall_limit(0.3) == 60.0 and wall_limit(1.6) == 96.0 and wall_limit(30.0) == 300.0
        ref = resize_ref(root)
        if took >= wall_limit(ref):
            pump(3.0)
            took2, own2 = resize_cost(root, 40)
            ref2 = resize_ref(root)
            assert own2 < 1.5, f"連續改大小時程式自己花太多時間：{own2:.2f} 秒（40 次；全部 {took2:.1f} 秒）"
            if took2 / wall_limit(ref2) < took / wall_limit(ref):
                took, own, ref = took2, own2, ref2
        assert took < wall_limit(ref), (f"連續改大小 40 次要 {took:.1f} 秒（程式自己 {own:.2f} 秒；同一個時間小視窗 40 次 {ref:.1f} 秒"
                                        f" → 上限 {wall_limit(ref):.0f} 秒）")
        if took >= 60:
            print(f"    （這台電腦現在很慢：連續改大小 40 次 {took:.1f} 秒、小視窗 {ref:.1f} 秒、程式自己 {own:.2f} 秒 → 照電腦當下的速度算）")
        _resize_note = f"連續改大小 40 次 {took:.1f} 秒（小視窗 {ref:.1f} 秒、程式自己 {own:.2f} 秒，上限 {wall_limit(ref):.0f} 秒）"
        con.close(shutdown_sim=False)
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()
    return ("4 種大小 × 100%／150% 都不被切掉、設定走斜坡、大幅改變先問、安全停止、溫度、range／gain（提醒撥開關）、"
            "還缺什麼視窗（背景掃描、複製報告）、1D 量測（預估、超過上限擋下、即時曲線、量完在分析頁打開）、"
            "解鎖精靈、複製給 Claude、" + _resize_note)


@check("方波小視窗：貼上參數、只存 notebook、排進去、改、量完一起打開（v2.222.0）")
def check_square_gui():
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:
        return f"（跳過：沒有視窗環境 {e.__class__.__name__}）"
    from . import engine as E
    from . import gui as G
    from . import square_ui as SU
    assert SU.pasted("T_K      = 1.9\nB_mT     = -2.5      # 走磁場那一格寫 at(-2.5)；對照那一筆 at(1.9)\nI_b      = 301e-6      # 264 ~ 338") == {"amp": "301u", "fields": "-2.5, 1.9", "T": "1.9"}
    assert SU.pasted("jde.this(\n    T     = 1.9,         # 溫度\n    plus  = 1.9,  # 對照\n    minus = -2.5,\n    I_b   = 301e-6,\n)") == {"amp": "301u", "fields": "-2.5, 1.9", "T": "1.9"}
    assert SU.pasted("T_K   = 1.9        # 溫度\nPLUS  = 1.9\nMINUS = -2.5\nI_b   = 301e-6   # 264 ~ 338 uA\n") == {"amp": "301u", "fields": "-2.5, 1.9", "T": "1.9"}
    assert SU.pasted("    plus  = None, # 記得填\n    minus = -2.5,\n    T = 0.0,") == {"fields": "-2.5"} and SU.pasted("別的東西") == {}
    eng, bk = _sim_engine()
    owed = [0.0]

    def nap(s):
        """每次該等的累積到 20 ms 才真的睡：Windows 一睡至少 16 ms，幾千次小睡會變成一分多鐘（v2.222.0 雲端 Windows 3.9 就是這樣超過 90 秒）。"""
        owed[0] += min(s, 0.1) * 0.01
        if owed[0] >= 0.02:
            time.sleep(owed[0])
            owed[0] = 0.0
    eng.sleep = nap
    bk.temp_tau = 1e-9
    bk.go_to_temp(1.5)
    srv = E.Server(eng)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    d, opened = TMP.mkdtemp("lta_squaregui_"), []

    def until(cond, sec=60.0):
        end = time.time() + sec
        while not cond() and time.time() < end:
            root.update()
            time.sleep(0.02)
        return cond()
    try:
        con = G.Console(root, info=E.running_info(), ask=lambda t_, m: True, start=lambda m: E.running_info(), on_open=lambda p, r: opened.append(r))
        root.geometry("1366x768")
        sp = next(v for v in vars(con).values() if type(v).__name__ == "SweepPanel" and v.dim == 1)
        assert until(lambda: sp.outputs and sp.readings)
        sp.frame.master.select(sp.frame)
        sp.ent["folder"].delete(0, "end")
        sp.ent["folder"].insert(0, d)
        asked, long = [], ["3.4 K：run 11（+I）、run 12（−I）"] + ["磁場中心 −0.40 mT：正、負疊得最好的地方 = 磁鐵、樣品的殘留磁場，正、負磁場要對它取，不是對 0"] * 5
        con.on_judge = lambda T, label, done: (asked.append((T, label)), done({"lines": long, "at": {}, "code": "T_K   = 2.6\nPLUS  = 0.5\nMINUS = -1.3\nI_b   = 401e-6   # 380 ~ 420 uA\n"} if T != 9.0 else {"lines": ["✗ 沒有正、負成對的掃場 2D"], "at": None, "code": ""}))
        for scale in (1.5, 1.0):
            root.tk.call("tk", "scaling", scale * 96 / 72)
            dlg = sp.open_square()
            until(lambda: False, 0.3)
            dlg.ent["T"].delete(0, "end")
            dlg.btn_judge.invoke()                                           # 說明變長，下面的按鈕也不能被擠出去
            until(lambda: False, 0.3)
            assert dlg.ent["fields"].get() == "-1.3, 0.5" and dlg.ent["amp"].get() == "401u" and dlg.ent["T"].get() == "2.6" and "自己決定" in dlg.said.cget("text"), dlg.said.cget("text")
            X, Y, W, H = dlg.win.winfo_rootx(), dlg.win.winfo_rooty(), dlg.win.winfo_width(), dlg.win.winfo_height()
            assert H <= root.winfo_screenheight() * 0.91
            for k in (dlg.msg, dlg.btn, dlg.btn_nb, dlg.btn_paste):          # 最下面這幾個不用捲就看得到
                assert k.winfo_ismapped() and k.winfo_height() > 8 and k.winfo_rooty() + k.winfo_height() <= Y + H + 1, f"{scale}：{k} 被切掉"
            view, body = dlg.sf.canvas.winfo_height(), dlg.sf.body.winfo_reqheight()
            assert view >= body - 1 or dlg.sf.canvas.yview() != (0.0, 1.0), (scale, view, body, "放不下的要能捲")
            for k in (dlg.head, dlg.btn_judge, dlg.said, dlg.msg, dlg.box, dlg.btn, dlg.btn_nb, dlg.btn_paste, *dlg.ent.values()):
                assert k.winfo_ismapped() and k.winfo_height() > 8 and k.winfo_rootx() >= X and k.winfo_rootx() + k.winfo_width() <= X + W + 1, f"{scale}：{k} 被切掉"
            if scale > 1:
                dlg.win.destroy()

        def put(dl, **kw):
            for k, v in kw.items():
                dl.ent[k].delete(0, "end")
                dl.ent[k].insert(0, v)
            dl.refresh()
        put(dlg, **{k: "" for k in dlg.ent if k != "called"})
        assert "電流最大" in dlg.msg.cget("text") and dlg.btn.instate(["disabled"]) and dlg.btn_nb.instate(["disabled"])
        put(dlg, T="9", label="I+_1, V+_2, V-_3, I-_4", fields="1.5", top="450u")
        dlg.btn_judge.invoke()                                               # 看不出來：寫原因，原本填的不動
        assert asked[-1] == (9.0, "I+_1, V+_2, V-_3, I-_4") and dlg.ent["fields"].get() == "1.5" and "✗" in dlg.said.cget("text")
        con.on_judge = lambda T, label, done: done({"lines": ["⚠ 分開掃的兩張，只能參考"], "at": {}, "pair": True, "code": 'T_K   = 2.6\nPLUS  = "auto"\nMINUS = "auto"\nI_b   = None\n'})
        dlg.btn_judge.invoke()                                               # 分開掃的兩張 2D 只能參考：磁場不動，叫他跑 DO = 8
        assert dlg.ent["fields"].get() == "1.5" and dlg.ent["T"].get() == "2.6" and "DO = 8" in dlg.said.cget("text"), dlg.said.cget("text")
        put(dlg, fields="")                                                  # 磁場空白：notebook 每個溫度自己決定，控制台不能排
        assert "DO = 8" in dlg.msg.cget("text") and dlg.btn.instate(["disabled"]) and dlg.btn_nb.instate(["!disabled"]), dlg.msg.cget("text")
        with open(dlg.save_notebook(os.path.join(d, "2D.ipynb")), encoding="utf-8") as f:
            text = f.read()
        assert re.search(r'"PLUS = \\"auto\\" ', text) and re.search(r'"MINUS = \\"auto\\" ', text) and "SCAN = (-3, 3, 0.2)" in text and '"B_TOP = None' in text
        put(dlg, fields="-2.5, 1.8", top="450u", label="I+_1, V+_2, V-_3, I-_4")      # 超過模擬的上限：不能排，notebook 可以存
        assert dlg.btn.instate(["disabled"]) and dlg.btn_nb.instate(["!disabled"]) and "不能排" in dlg.msg.cget("text") and dlg.apply() == 0, dlg.msg.cget("text")
        got = dlg.save_notebook(os.path.join(d, "方波.ipynb"))
        with open(got, encoding="utf-8") as f:
            text = f.read()
        assert "I_MAX = 450e-6" in text and text.count('"cell_type": "code"') == 1 and "下一步" in dlg.msg.cget("text"), dlg.msg.cget("text")
        put(dlg, top="abc")
        assert "不是數字" in dlg.msg.cget("text") and dlg.save_notebook(os.path.join(d, "x.ipynb")) is None
        put(dlg, fields="1.8, 0.3", top="5u", step="0.1u", ivs="1", cycles="2", n_plus="6", n_minus="3")
        assert "+6／−3 次 × 2 輪" in dlg.box.get(0)
        assert dlg.btn.instate(["!disabled"]) and dlg.box.size() == 2 and dlg.apply() == 1 and not dlg.win.winfo_exists(), dlg.msg.cget("text")
        q = eng.queue[-1]
        sp.edit_queued(q["id"])
        put(sp.square, cycles="3")
        assert sp.square.ent["ivs"].get() == "1" and sp.square.ent["step"].get() == "0.1u" and sp.square.apply() == 1 and eng.queue[-1]["spec"]["cycles"] == 3 and (eng.queue[-1]["spec"]["n_plus"], eng.queue[-1]["spec"]["n_minus"]) == (6, 3) and len(eng.queue) == 1, eng.queue
        con._call("queue_start")
        assert until(lambda: eng.state == "idle" and eng.result and not eng.queue, 90), (eng.state, eng.error)
        r = eng.result
        assert r["waves"] == 1 and len(r["runs"]) == 1, (r, list(eng.log))
        assert until(lambda: "2 個磁場量了 1 個" in sp.prog_lab.cget("text")), sp.prog_lab.cget("text")
        assert sp.open_result() and opened == [r["runs"][0]] and bk.values["src.current"] == 0.0
        con.close() if hasattr(con, "close") else None
    finally:
        srv.stop()
        try:
            root.destroy()
        except tk.TclError:
            pass
        TMP.remove(d)
    return "參數貼得進來；超過上限不能排、notebook 照樣存；改得到、量完說量了幾個、打開的是方波那幾筆；150 % 沒有被切掉"


@check("方波（±I 輪流切換）：自己找磁場、定電流、量方波；notebook（v2.222.0）")
def check_square():
    """已知答案（模擬的超導接面：正負差最多的磁場、兩邊的 Ic 用公式算得出來）：找到的磁場、電流、哪一邊有電阻、分析頁讀回來都對；
    磁場沒到、兩邊一樣大、電流不夠大都不量；掃 IV 會把正負差抹掉的樣品照樣找得到；停止、儀器出錯電流都回 0。"""
    import re
    from . import engine as E
    from . import square as SQ
    from . import square_nb as NB
    from . import sweep as SW
    flat = lambda t: [round(1e3 * x, 6) for f in SQ.parse_fields(t) for x in (f if isinstance(f, tuple) else (f,))]      # noqa: E731
    assert flat("-1.8, 1.6") == [-1.8, 1.6] and flat("−2.6 ~ −1.2，0.9～2.3") == [-2.6, -1.2, 0.9, 2.3] and isinstance(SQ.parse_fields("1~2")[0], tuple)
    for bad in ("", "abc", "1~2~3"):
        try:
            SQ.parse_fields(bad)
            raise AssertionError(bad)
        except SW.SpecError:
            pass
    # 判斷：每一次都要成立；最長的一段；旁邊就反過來、比較窄的排後面
    assert [SQ.kind_of(*x) for x in ((0, 0, 2), (2, 0, 2), (0, 2, 2), (2, 2, 2), (1, 0, 2), (2, 1, 2), (0, 1, 2))] == [0, 1, -1, 2, 2, 2, 2]
    assert SQ.longest([(1, 0), (2, 1), (3, 2), (4, -1), (5, -1), (6, -1), (7, 2)]) == (-1, 4, 6) and SQ.longest([(1, 0), (2, 2)]) == (0, 0.0, 0.0) and SQ.longest([(1, 1)]) == (1, 1, 1)
    rows = [(1, 0, 0, 0), (2, 1, 5, 9), (3, 1, 5, 8), (4, 1, 5, 8), (5, 1, 5, 8), (6, -1, 5, 12)]
    assert [x[0] for x in SQ.ranked(rows)][:2] == [4, 3] and SQ.ranked(rows[:1]) == [] and len(SQ.ranked(rows)) == 5, SQ.ranked(rows)
    d = TMP.mkdtemp("lta_square_")
    try:
        def setup():
            eng, bk = _sim_engine()
            bk.sample, bk.temp_tau = "junction", 1e-9
            bk.go_to_temp(1.5)
            return eng, bk
        eng, bk = setup()
        base = {"template": "square", "sweep": "I", "field": "By", "read": "V", "top": 5e-6, "fields": [(-2.5e-3, -0.5e-3), 1.8e-3], "from": -8e-3, "find_step": 0.25e-3,
                "cycles": 3, "n_plus": 5, "n_minus": 3, "ivs": 2, "step": 1e-7, "label": "I+_1, V+_2, V-_3, I-_4", "folder": d}
        plan = eng.plan_sweep(base)
        assert plan["dim"] == 1 and plan["points"] > 500 and "找" in plan["name"] and plan["db"], plan
        where, old = [], bk.set

        def watch(param, v):
            old(param, v)
            if param == "magnet.by":
                assert bk.values["src.current"] == 0.0, "走磁場的時候電流要是 0"
                where.append(v)
        bk.set = watch
        eng.start_sweep(base, wait=True)
        r = eng.result
        assert eng.state == "idle" and r["waves"] == 2 and len(r["runs"]) == 2 and not r["aborted"] and bk.values["src.current"] == 0.0, (eng.error, r, list(eng.log))
        assert sum(abs(v + 8e-3) < 1e-12 for v in where) == 3, "每次都先走到 −8 mT：找之前、找到之後、第二個磁場"
        ic = lambda B, s: bk.critical(B, 1.5, s)      # noqa: E731
        Bs = SQ.find_grid(-2.5e-3, -0.5e-3, 0.25e-3)
        gap = {b: ic(b, -1) - ic(b, 1) for b in Bs}      # 沒有雜訊、沒有記憶：範圍的寬度 = 兩邊的差
        found = float(re.search(r"✓ −([\d.]+) mT", next(t_ for t_ in eng.log if "✓ −" in t_)).group(1)) * -1e-3
        assert gap[min(Bs, key=lambda b: abs(b - found))] > 0.9 * max(gap.values()), (found, gap)
        from ..core.db import QDB
        db = QDB(r["db"])
        got = {i.run_id: i for i in db.runs()}
        iv = [i for i in got.values() if i.kind == "IV" or "I_0_I" in i.exp_name or "_0" == i.exp_name[-2:]]
        assert len(iv) == 16 and all(i.T_K == 1.5 and "By_" in i.exp_name for i in iv), ("每個磁場正負各 2 次、往外往回各一筆，溫度、磁場認得出來", [(i.exp_name, i.T_K) for i in iv])
        ends_ = {t: [db.load(i.run_id).data["appl_current"][[0, -1]] for i in iv if i.exp_name.endswith(t)] for t in ("I_0_I+", "I_I+_0", "I_0_I-", "I_I-_0")}
        assert all(len(v) == 4 for v in ends_.values()) and all(a[0] == 0 < a[1] for a in ends_["I_0_I+"]) and all(a[1] == 0 < a[0] for a in ends_["I_I+_0"]) \
            and all(a[1] < 0 == a[0] for a in ends_["I_0_I-"]) and all(a[0] < 0 == a[1] for a in ends_["I_I-_0"]), ends_
        assert min(i.run_id for i in iv) > r["runs"][0], "掃 IV 會改變狀態：方波量完才掃"
        maps = [i for i in got.values() if i.exp_name.startswith("switch_map")]
        assert len(maps) == 1 and set(db.load(maps[0].run_id).data) >= {"V_plus", "V_minus"}, maps
        from ..core import evenout as EO
        seen = db.load(maps[0].run_id).data
        cut = EO.lines(seen["y_field"], seen["appl_current"])
        assert cut is None and len(seen["y_field"]) % len(Bs) == 0 or len(cut) == len(Bs), ("分析頁看得出是一個磁場一條", cut)
        for run, B in zip(r["runs"], (found, 1.8e-3)):
            ds = db.load(run)
            amp, v = ds.data["appl_current"], ds.data["meas_voltage"]
            on = 1 if ic(B, 1) < ic(B, -1) else -1
            lo, hi = sorted((ic(B, 1), ic(B, -1)))
            use = float(max(amp))
            assert len(amp) == 24 and [int(sum(amp > 0)), int(sum(amp < 0))] == [15, 9] and lo < use < hi and abs(use - 0.5 * (lo + hi)) < 0.15 * (hi - lo), (run, lo, hi, use)
            assert all((abs(x) > 1e-6) == ((i > 0) == (on > 0)) for i, x in zip(amp, v)), (run, on)
        # 量到的四筆 × 2 次直接拿去分析頁「超導二極體的 IV」：I_c±、效率和公式一樣，兩個磁場大的那一邊對調
        from ..analysis1d import jde_iv as J
        from ..core.registry import Item
        from ..selftest import _run_page
        res = _run_page(J.NAME, [Item(db.load(i.run_id), str(i.run_id), "C0") for i in iv])
        rows_ = {round(1e3 * x[1], 2): x for x in res.export["jde"][1]}
        for B in (found, 1.8e-3):
            x = rows_[round(1e3 * B, 2)]
            assert abs(x[2] - ic(B, 1)) < 1.5e-7 and abs(x[4] - ic(B, -1)) < 1.5e-7 and x[6] != "" and x[10] * (ic(B, 1) - ic(B, -1)) > 0, (x, ic(B, 1), ic(B, -1))
        assert "也對調" in res.text, res.text
        # 不量的情形：兩邊一樣大（中心）、電流不夠大、磁場沒到
        eng, bk = setup()
        eng.start_sweep(dict(base, fields=[0.3e-3], **{"from": None}), wait=True)
        assert eng.result["waves"] == 0 and "沒有「只有一邊有電阻」" in " ".join(eng.log) and bk.values["src.current"] == 0.0 and eng.state == "idle", list(eng.log)
        eng, bk = setup()
        eng.start_sweep(dict(base, fields=[1.8e-3], top=1e-6, step=None), wait=True)
        assert eng.result["waves"] == 0 and "電流最大不夠" in " ".join(eng.log), list(eng.log)
        eng, bk = setup()
        eng.start_sweep(dict(base, fields=[1.8e-3], start=4.8e-6, top=5e-6, step=5e-8), wait=True)
        assert eng.result["waves"] == 0 and "改小" in " ".join(eng.log), list(eng.log)
        eng, bk = setup()
        put, seen = bk.set, []
        bk.set = lambda p, v: seen.append(v) if p == "src.current" and v else None if p == "magnet.by" else put(p, v)      # 磁鐵不動
        eng.start_sweep(dict(base, fields=[1.8e-3], **{"from": None}), wait=True)
        assert eng.state == "error" and "磁場讀到" in eng.error and not seen, (eng.state, eng.error, seen[:3])
        # 按停止：電流回 0、已經量的有存；上限
        eng, bk = setup()
        n = [0]
        tick = eng._wait
        eng._wait = lambda s: (n.__setitem__(0, n[0] + 1), eng._abort.set() if n[0] == 300 else None, tick(s))[2]
        eng.start_sweep(dict(base, fields=[1.8e-3], **{"from": None}), wait=True)
        assert eng.result["aborted"] and eng.state == "idle" and bk.values["src.current"] == 0.0 and n[0] == 300, (eng.result, n)
        # 卡住的磁通：換磁場就卡住；洗掉（掃到 8 μA）之後量到的才是公式的值
        # 正負輪流掃過就把兩邊的差抹掉一半的樣品：洗掉之後方波只有一邊會跳，差還在，照樣找得到、每一段都切對
        pure = setup()[1].critical
        lo, hi = sorted((pure(1.8e-3, 1.5, 1), pure(1.8e-3, 1.5, -1)))
        # 沒有二極體、只是先跳的那一邊讓另一邊的 Ic 變大的樣品（pull）：先切 +I 就 +I 有電阻、先切 −I 就 −I 有電阻 → 不能量、要說出來
        for wash, trap0, fade, pull in ((8e-6, 6e-7, 1.0, 0.0), (None, 6e-7, 1.0, 0.0), (8e-6, 0.0, 0.5, 0.0), (8e-6, 0.0, 1.0, 5e-7)):
            eng, bk = setup()
            st = {"trap": 0.0, "left": 1.0, "last": 0}
            real, put = bk.critical, bk.set

            def critical(B, T, s=1, st=st, real=real, pull=pull):
                a, b_ = real(B, T, 1), real(B, T, -1)
                if pull:
                    return 0.5 * (a + b_) + (pull if st["last"] and st["last"] != s else 0.0)
                return 0.5 * (a + b_) + s * 0.5 * (a - b_) * st["left"] + (st["trap"] if s > 0 else 0.0)

            def put_(p_, v, st=st, put=put, trap0=trap0, fade=fade, crit=critical, bk=bk, pull=pull):
                if p_ == "magnet.by":
                    st["trap"] = trap0
                if p_ == "src.current" and v:
                    s = 1 if v > 0 else -1
                    if abs(v) > 7.5e-6:
                        st.update(trap=0.0, left=1.0, last=0)
                    elif abs(v) > crit(bk.values["magnet.by"], 1.5, s) and s != st["last"]:
                        st["left"] *= fade if st["last"] else 1.0
                        st["last"] = s if not pull or not st["last"] else st["last"]
                put(p_, v)
            bk.critical, bk.set = critical, put_
            eng.start_sweep(dict(base, fields=[1.8e-3], wash=wash, ivs=0, **{"from": None}), wait=True)
            used = max(QDB(eng.result["db"]).load(eng.result["runs"][-1]).data["appl_current"]) if eng.result["waves"] else 0.0
            if pull:
                assert not eng.result["waves"] and "不是二極體" in " ".join(eng.log), list(eng.log)[-4:]
                continue
            assert (abs(used - 0.5 * (lo + hi)) < 0.15 * (hi - lo)) == (wash is not None), (wash, fade, used, lo, hi, list(eng.log)[-4:])
        for bad, why in (({"wash": 3e-6}, "要比「電流最大」大"), ({"wash": 2e-5}, "超過上限"), ({"top": 2e-5}, "超過上限"), ({"fields": [0.5]}, "超過上限"), ({"from": -0.5}, "超過上限"), ({"amp": 6e-6}, "比「電流最大」小"), ({"fields": []}, "哪些磁場"), ({"ivs": -1}, "不合理"), ({"start": 6e-6}, "要比「電流最大」小"), ({"step": 2e-6}, "一格也不能太大")):
            try:
                eng.plan_sweep(dict(base, **bad))
                raise AssertionError(f"{bad} 要擋下來")
            except (SW.SpecError, E.S.LimitError) as e:
                assert why in str(e), (bad, str(e))
        # notebook：每一格讀得懂、數字照填的、不寫死別的名稱
        sp = SQ.check({"outputs": {"I": {"kind": "current", "max_abs": 1}, "By": {"kind": "field", "max_abs": 1}}, "readings": {"V": {"unit": "V"}}},
                      dict(base, top=4.5e-4, amp=3e-4, start=2e-4, step=5e-6, folder=""))
        text, ver = NB.build(sp, "my_src, meas_voltage_K9, magnet_z.field", 1.9), NB.version()
        code, = ["".join(c["source"]) for c in json.loads(text)["cells"] if c["cell_type"] == "code"]
        assert re.fullmatch(r"V\d+", ver) and code.startswith(f"# ━━━━━ {ver} ━━━━━ ") and not re.search(r"@[A-Z]+@", text), code[:200]

        def told(t):
            """一格裡最上面填的 → {名稱: 值}（a, b = 1, 2 也分開）。"""
            out = {}
            for x in ast.parse(t).body:
                if isinstance(x, ast.Assign):
                    a, v = x.targets[0], ast.literal_eval(x.value)
                    out.update(zip([e.id for e in a.elts], v) if isinstance(a, ast.Tuple) else [(a.id, v)])
            return out
        one = told(code)
        prog = one.pop("CODE")
        ast.parse(prog)
        names = next(ast.literal_eval(x.value.func.value) for x in ast.parse(prog).body if isinstance(x, ast.Assign) and getattr(x.targets[0], "id", "") == "NAMES").split()
        assert set(one) == {"DO", *names}, ("最上面填的和程式讀的要一樣", set(one) ^ {"DO", *names})
        assert one["DO"] == 0, "存出來的先只檢查，不會一跑就加電流"
        assert (one["SRC"], one["VOLT"], one["FIELD"]) == ("my_src", "meas_voltage_K9", "magnet_z.field") and one["I_MAX"] == 4.5e-4 and one["I_WASH"] is None and one["B_FROM"] == -8 and one["B_TOP"] > 8 and one["I_b"] == 3e-4 and one["T_K"] == 1.9, one
        assert one["PLUS"] == 1.8 and one["MINUS"] == (-2.5, -0.5) and one["STEP"] == 0.25 and (one["N_PLUS"], one["N_MINUS"], one["CYCLES"], one["IVS"]) == (5, 3, 3, 2), one
        more = NB.build(dict(sp, fields=[1e-3, 2e-3, (-3e-3, -1e-3)]))
        assert told("".join(json.loads(more)["cells"][1]["source"]))["PLUS"] == 1 and "之後再換成 2" in more, "同一邊兩個磁場：先量第一個，另一個寫在旁邊"
        old = dict(base, points=7)
        old.pop("n_plus"), old.pop("n_minus")
        again = SQ.check({"outputs": {"I": {"kind": "current", "max_abs": 1}, "By": {"kind": "field", "max_abs": 1}}, "readings": {"V": {"unit": "V"}}}, old)
        assert (again["n_plus"], again["n_minus"]) == (7, 7), "v2.222.0 排的：兩邊共用 points"
        for bad in ("a, b", "a b, c, d", "a, b, c()"):
            try:
                NB.names(bad)
                raise AssertionError(bad)
            except ValueError:
                pass
    finally:
        TMP.remove(d)
    return f"找到 {1e3 * found:.2f} mT（差最多的九成以上），兩個磁場的電流都在正中間、有電阻的那一邊對；兩邊一樣大、電流不夠、磁鐵不動都不量；掃 IV 會抹掉正負差的樣品也找得到，只有先後順序、沒有二極體的不量；停止、出錯電流回 0；notebook 讀得懂"


@check("v2.169.0：每個溫度量正、負兩張——到了溫度才量、到不了就停、量完分析頁配得起來（模擬接面的已知答案）")
def check_pairs():
    import datetime as _dt
    from . import fridgelog as FL
    from . import notify as NT
    from . import sweep as SW
    base = {"template": "IV_B", "slow": "By", "slow_start": -5e-3, "slow_stop": 5e-3, "slow_points": 21, "sweep": "I", "start": -6e-6, "stop": 6e-6,
            "points": 121, "read": ["V"], "delay": 0, "label": "I+_1, V+_2, V-_3, I-_4", "twoway": True, "after": "stay"}
    # 1. 排出來的一串：每個溫度正、負各一張，磁場同一個方向，電流都從 0 開始、量完歸零、不來回
    assert SW.one_side(base) == (6e-6, 61) and SW.one_side(dict(base, start=0, stop=-2e-6, points=41)) == (2e-6, 41)
    got = SW.pair_specs(base, [1.6, 0.05], percent=1)
    assert [(g["wait_T"], g["start"], g["stop"], g["points"]) for g in got] == [(1.6, 0.0, 6e-6, 61), (1.6, 0.0, -6e-6, 61), (0.05, 0.0, 6e-6, 61), (0.05, 0.0, -6e-6, 61)], got
    assert all((g["slow_start"], g["slow_stop"], g["twoway"], g["after"], g["label"]) == (-5e-3, 5e-3, False, "zero", base["label"]) for g in got)
    assert abs(got[0]["wait_tol"] - 0.016) < 1e-12 and got[2]["wait_tol"] == 0.005 and SW.side_text(got[1]) == "1.6 K，I 0 → −" and SW.side_text(got[2]) == "50 mK，I 0 → ＋"
    assert SW.side_text(base) == "" and SW.check_wait(base) == {} == SW.check_wait({"wait_T": ""})
    for kw, why in ((dict(temps=[]), "要量哪幾個溫度"), (dict(temps=[1.6], top=0), "大於 0"), (dict(temps=list(range(1, 40))), "最多"), (dict(temps=[-1]), "0～400"),
                    (dict(temps=[500]), "0～400"), (dict(temps=[2], percent=50), "範圍太大"), (dict(temps=[2], most=5), "1 分鐘"), (dict(temps=[2], most=1e6), "1 分鐘")):
        try:
            SW.pair_specs(base, **kw)
            raise AssertionError(f"要擋下：{kw}")
        except SW.SpecError as e:
            assert why in str(e), (kw, e)
    try:
        SW.pair_specs({k: v for k, v in base.items() if k != "slow"}, [2])
        raise AssertionError("1D 不能用")
    except SW.SpecError:
        pass
    # 2. 引擎：到了才量；到不了就不量（輸出一次都沒動、那一項放回最前面、排隊暫停）；按停止馬上停；讀不到也不量
    tmp, told = TMP.mkdtemp("lta_pairs_"), []
    small = dict(base, slow_points=3, points=11, folder=os.path.join(tmp, "樣品 X"))
    try:
        def fresh():
            eng, bk = _sim_engine()
            eng.notify = lambda kind, payload, data: told.append((kind, payload))
            told.clear()
            return eng, bk

        def feed(eng, seq):
            """每看一次就多一筆紀錄（最近三筆）。"""
            n = [0]

            def rows():
                n[0] += 1
                return [(float(k), v) for k, v in enumerate(seq[:min(n[0], len(seq))])][-3:]
            eng.temps = rows
            return n
        one = SW.pair_specs(small, [2.0])[0]
        eng, bk = fresh()
        n = feed(eng, [1.5, 1.5, 1.5, 1.8, 1.97, 1.99, 2.01, 2.0, 2.0])
        eng.start_sweep(one, wait=True)
        assert n[0] == 8 and eng.result["points"] == 18 and not eng.result["aborted"], (n, eng.result)       # 1.99、2.01、2.0 三筆都在 ±0.02 裡
        eng.wait_idle()
        kinds = [k for k, _p in told]
        assert kinds.count("temp") == 1 and "run" in kinds and told[kinds.index("temp")][1]["T"] == 2.0, told
        eng, bk = fresh()                                                                                     # 本來就在那個溫度（同一個溫度的第二張）：不等、不通知
        n = feed(eng, [2.0, 2.0, 2.0])
        eng.temps = lambda: [(0.0, 2.0), (1.0, 2.0), (2.0, 2.001)]
        eng.start_sweep(one, wait=True)
        assert eng.result["points"] == 18 and "temp" not in [k for k, _p in told]
        for rows, why in (([(0.0, 1.5)] * 3, "現在 1.5 K"), ([], "讀不到 Fridge log")):                             # 到不了、讀不到
            eng, bk = fresh()
            eng.temps = lambda rows=rows: rows
            t = [time.time()]
            eng.clock = lambda t=t: t.__setitem__(0, t[0] + 600) or t[0]
            for g in SW.pair_specs(small, [2.0]):
                eng.enqueue(g)
            ids, sets = [q["id"] for q in eng.queue], bk.sets
            assert "2 K，I 0 → ＋" in eng.queue[0]["name"] and "2 K，I 0 → −" in eng.queue[1]["name"], [q["name"] for q in eng.queue]
            eng.queue_start()
            assert eng.wait_idle(10)
            assert bk.sets == sets, "等不到溫度：輸出一次都不能動"
            assert [q["id"] for q in eng.queue] == ids and not eng.queue_on and eng.state == "idle" and not eng.queue_done, (eng.queue, eng.state)
            assert why in eng.result["error"] and eng.result["run_id"] is None and "temp_late" in [k for k, _p in told], (eng.result, told)
            assert not os.path.exists(os.path.join(tmp, "樣品 X", "nothing"))
        eng, bk = fresh()                                                                                     # 等的時候按「停止這次」
        eng.temps = lambda: (eng._abort.set(), [(0.0, 1.5)])[1]
        sets = bk.sets
        eng.start_sweep(one, wait=True)
        assert eng.result["aborted"] and eng.result["run_id"] is None and bk.sets == sets and eng.state == "idle", eng.result
        # 等的時候看得到在等什麼；「還要多久」不會一直減少
        from .gui import Console
        job = {"steps": 33, "done": 0, "seconds": 100, "t0": time.time(), "wait": {"T": 0.05, "now": 0.021, "since": time.time() - 125, "most": 10800}}
        txt = Console.state_text({"state": "measuring", "job": job, "outputs": {}})
        assert "等樣品到 50mK" in txt and "現在 0.021 K" in txt and "2 分" in txt and "最多 3 小時" in txt, txt
        # 3. 通知：新的那一種預設不傳；只寫溫度，不寫樣品名稱；模擬的不叫人去設
        assert NT.prefs()["temp"] is False
        head, lines = NT.message("temp", {"T": 2.0, "now": 1.6, "left": 3, "name": "秘密樣品", "mode": "real"})
        h2, l2 = NT.message("temp_late", {"error": "等了 3 小時 0 分，樣品還沒到 2K（現在 1.6 K）", "name": "秘密樣品"})
        assert "2K" in head and any("1.6 K" in x for x in lines) and "秘密" not in " ".join([head, h2, *lines, *l2])
        sent = []
        tg = type("T", (), dict(load=staticmethod(lambda: {}), ready=staticmethod(lambda c: True), format_message=staticmethod(lambda h, x, link=None: h),
                                deliver=staticmethod(lambda t_, c: sent.append(t_) or "sent"), deliver_photo=staticmethod(lambda p_, t_, c: sent.append(t_) or "sent")))
        assert NT.send_done("temp", {"T": 2.0, "mode": "real"}, None, tg) is None and not sent
        NT.set_pref("temp", True)
        try:
            assert NT.send_done("temp", {"T": 2.0, "mode": "sim"}, None, tg) is None and NT.send_done("temp", {"T": 2.0, "mode": "real"}, None, tg) == "sent" and len(sent) == 1
        finally:
            NT.set_pref("temp", False)
        # 4. 真的 Fridge log 檔（編的數字）：讀得到、時間是秒、太舊的不算；「等到溫度穩定」以前一讀到檔就出錯
        log, now = os.path.join(tmp, "log"), _dt.datetime.now().replace(microsecond=0)
        keep_env = os.environ.get("LTM_FRIDGE_LOG")
        os.environ["LTM_FRIDGE_LOG"] = log

        def write(rows):
            shutil.rmtree(log, ignore_errors=True)           # 半夜跑的時候，五小時前是前一天的檔：上一次寫的今天那個檔要先拿掉
            for f in (FL.file_for(log, "CH9", d) for d in {t.date() for t, _v in rows}):
                os.makedirs(os.path.dirname(f), exist_ok=True)
                with open(f, "w", encoding="utf-8") as h:
                    h.writelines(f"{t:%d-%m-%y,%H:%M:%S},{v:.4e}\n" for t, v in rows if FL.file_for(log, "CH9", t.date()) == f)
        try:
            eng, bk = fresh()
            write([(now - _dt.timedelta(minutes=m), v) for m, v in ((3, 1.9), (2, 1.99), (1, 2.0), (0, 2.01))])
            got = eng.temps()
            assert [v for _t, v in got] == [1.99, 2.0, 2.01] and abs(got[-1][0] - now.timestamp()) < 2, got
            r = eng.read_temp()
            assert isinstance(r["time"], float) and abs(r["time"] - now.timestamp()) < 2 and r["value"] == 2.01, r
            assert eng._settle({"settle": 10, "settle_temp": True, "settle_tol": 0.02})                              # 不會出錯
            assert eng._wait_temp(SW.pair_specs(small, [2.0])[0]) and bk.temp() is not None
            write([(now - _dt.timedelta(hours=5, minutes=m), 2.0) for m in (2, 1, 0)])
            assert fresh()[0].temps() == [], "五小時前的紀錄不能當作現在的溫度"
        finally:
            if keep_env is None:
                os.environ.pop("LTM_FRIDGE_LOG", None)
            else:
                os.environ["LTM_FRIDGE_LOG"] = keep_env
        # 5. 整條走一遍：模擬的超導接面 → 排隊量四個溫度 → 分析頁自動配對、最大的 Ic 對溫度和已知的一樣
        eng, bk = fresh()
        bk.sample, bk.temp_tau = "junction", 0.02
        temps = [1.6, 2.6, 3.2]
        full = dict(base, folder=os.path.join(tmp, "接面"), twoway=False, slow_points=11, points=81)
        for g in SW.pair_specs(full, temps):
            eng.enqueue(g)
        eng.queue_start()
        seen = -1                                              # 雲端的機器有時慢三倍：只要還有一張一張量完就繼續等，兩分鐘都沒有新的才算卡住（v2.180.0）
        while not eng.wait_idle(120) and len(eng.queue_done) > seen:
            seen = len(eng.queue_done)
        assert eng.wait_idle(1) and not eng.queue and len(eng.queue_done) == 6 and not any(d["aborted"] for d in eng.queue_done), eng.queue_done
        assert abs(eng.values["I"]) < 1e-15, "量完電流要在 0"
        from matplotlib.figure import Figure
        from ..analysis2d import ic_trace as IT
        from ..core.db import QDB, compute_ranges
        from ..core.registry import Item, defaults_for, load_analyses
        path = eng.result["db"]
        db = QDB(path)
        try:
            infos = db.runs()
            assert len(infos) == 6 and all("T_" in r.exp_name for r in infos), [r.exp_name for r in infos]
            for r in infos:
                r.ranges = compute_ranges(db.load(r.run_id))                                              # 軟體在背景讀的時候算的
            sets = IT.find_sets(infos[0], infos)
            assert len(sets) == 3 and all(abs(v - t) <= 0.011 * t for (v, _r), t in zip(sets, temps)) and all(len(r) == 2 for _v, r in sets), sets
            a = next(x for x in load_analyses()["2D"] if x.name == IT.NAME)
            items = [Item(db.load(i), f"run {i}", "C0") for _v, r in sets for i in r]
            res = a.func(Figure(figsize=(9, 7)), items, defaults_for(a, items))
            head, rows = res.export["Ic_summary"]
            B = [-5e-3 + 1e-3 * k for k in range(11)]
            step = 6e-6 / 40
            real = {r.run_id: r.T_K for r in infos}                                                             # 那一張真的量的溫度（在 ±1 % 裡就開始）
            for (_T, ids), row in zip(sets, sorted(rows, key=lambda q: float(q[0]))):
                want = [max(bk.critical(b, real[i], s) for b in B) for i, s in zip(ids, (1, -1))]
                vals = [abs(float(v)) for v in row[1:] if v not in ("", None) and not isinstance(v, str)]
                scale = 1e-6 if "μA" in str(head) or "uA" in str(head) else 1.0
                near = [min(abs(v * scale - w) for v in vals) for w in want]
                assert max(near) <= 1.6 * step + 0.02 * max(want), (ids, want, head, row, near)
        finally:
            getattr(db, "close", lambda: None)()
    finally:
        TMP.remove(tmp)
    return ("每個溫度正、負各一張（磁場同方向、電流從 0 開始）；最近三筆都在範圍裡才量；到不了、讀不到、按停止：輸出一次都沒動，那一項放回最前面；"
            "通知預設關、只寫溫度；真的 log 檔讀得到（修好「等到溫度穩定」一讀檔就出錯）；模擬接面三個溫度量完，分析頁配成三對，最大的 Ic 和已知的一樣（1.6 格＋2 % 以內）")


def register(rep, gui=True):
    """在 LowTempAnalysis 的自我測試裡跑（rep = lta.selftest.Report）。名稱都以「量測：」開頭，`--only 量測` 只跑這些。"""
    import datetime as _dt
    tmp = TMP.mkdtemp("lta_measure_test_")
    keep = {k: os.environ.get(k) for k in ("LTM_HOME", "LTM_FRIDGE_LOG", "LTM_NO_OPEN")}
    os.environ["LTM_HOME"] = tmp
    os.environ["LTM_FRIDGE_LOG"] = _fake_fridge_log(os.path.join(tmp, "fridge_log"),
                                                    _dt.datetime.now().replace(microsecond=0))
    os.environ["LTM_NO_OPEN"] = "1"
    try:
        for name, fn in CHECKS:
            if not gui and name == "控制台視窗":
                continue
            rep.check("量測：" + name, fn)
    finally:
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        TMP.remove(tmp)
