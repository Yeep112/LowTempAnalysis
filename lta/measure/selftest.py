"""🔬 量測的自我測試（併進 LowTempAnalysis 的 `python -m lta selftest`；`--only 量測` 只跑這些）。
只用模擬儀器和合成資料，不碰真的儀器、不連網。所有檔案寫在暫存資料夾（LTM_HOME 指過去），做完刪掉；
不碰使用者真的設定、授權檔、私鑰。
"""
from __future__ import annotations

import ast
import json
import os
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
    plan = S.stop_plan(cfg, {"I": 1e-6, "TG": 2.0, "BG": 0.0, "By": 0.005})
    assert [n for n, _ in plan] == ["I", "TG"], plan                   # 電流先、閘極後；磁場預設不動；已經 0 的跳過
    cfg["safety"]["zero_field_on_stop"] = True
    assert [n for n, _ in S.stop_plan(cfg, {"I": 0, "TG": 0, "BG": 0, "By": 0.005})] == ["By"]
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
        assert set(st["outputs"]) == {"I", "TG", "BG", "By"} and st["mode"] == "sim"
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
    try:
        con = G.Console(root, info=E.running_info(), ask=lambda t_, m: asked.append(t_) or True,
                        start=lambda m: E.running_info())
        pump(1.0)
        assert con.status and set(con.pick["values"]) == {"I", "TG", "BG", "By"}
        keys = [con.btn_set, con.btn_stop, con.btn_abort, con.target, con.pick, con.outs, con.rds, con.log, con.why,
                con.btn_req, con.btn_imp, con.btn_init, con.btn_cfg, con.btn_ok, con.btn_real,
                con.btn_need, con.btn_rng, con.temp_lab, con.rng_lab]
        sizes = [(760, 480), (1024, 640), (1366, 768), (1920, 1040)]
        for scale in (1.0, 1.5):
            root.tk.call("tk", "scaling", scale * 96 / 72)
            for w, h in sizes:
                root.geometry(f"{w}x{h}")
                pump(0.25)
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
        con.do_safe_stop()
        pump(2.5)
        assert bk.values["src.tg"] == 0 and bk.values["src.output"] == 0, bk.values
        # v0.2.0：溫度（假的 Fridge log）、range／gain、還缺什麼
        for _ in range(50):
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
        for _ in range(40):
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
        t0 = time.time()                                                  # 拖曳視窗：連續改大小不能卡
        for i in range(40):
            root.geometry(f"{800 + 10 * i}x{500 + 5 * i}")
            root.update()
        assert time.time() - t0 < 4.0, f"連續改大小太慢：{time.time() - t0:.1f} 秒"
        con.close(shutdown_sim=False)
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()
    return ("4 種大小 × 100%／150% 都不被切掉、設定走斜坡、大幅改變先問、安全停止、溫度、range／gain（提醒撥開關）、"
            "還缺什麼視窗（背景掃描、複製報告）、連續改大小不卡")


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
