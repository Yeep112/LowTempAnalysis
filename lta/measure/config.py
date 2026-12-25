"""儀器設定與安全數值（存在 %LOCALAPPDATA%\\LowTempAnalysis\\measure\\instruments.json，不進 repo）。

格式（JSON，標準函式庫就讀得了；量測電腦的 qcodes 環境不能裝 PyYAML 以外的東西，所以不用 YAML）：

    {
      "fridge": "BF1",
      "lab_code": "C:\\\\qcodes",                     # 實驗室程式（驅動程式）的位置，執行時才匯入
      "instruments": {"ivvi": {"driver": "模組:類別", "address": "…", "kwargs": {}}},
      "profiles": {"預設": ["ivvi", "keithley_2"]},  # 儀器組態：取代「註解掉幾行」
      "profile": "預設",
      "outputs": {                                  # 會輸出的東西：一律走斜坡＋上限
        "TG": {"param": "ivvi.dac1", "kind": "gate", "unit": "V", "scale": 1.0,
               "max_abs": null, "rate": null, "zero_on_stop": true}
      },
      "readings": {"V": {"param": "keithley_2.amplitude", "unit": "V", "scale": 1.0}},
      "off": [{"param": "keithley_24.output", "value": 0}],   # 安全收尾最後關掉的輸出
      "safety": {"confirmed_at": null, "confirmed_fp": null, "big_change": {"gate": 5.0},
                 "zero_field_on_stop": false}
    }

- kind：current（電流源）、gate（閘極電壓）、field（磁場）、other（例如電壓偏壓）。安全收尾：current → gate → （設定要的話）field → other。
- db_name（v2.89.0，可省略）：寫進 .db 的參數名稱。省略時照實驗室 notebook 的習慣：電流源 appl_current、閘極 appl_<名稱>、
  磁場 <x/y/z>_field、電壓偏壓 appl_voltage；讀值 meas_voltage_<名稱>（電壓）、meas_current（電流）、其他用名稱本身。
  LowTempAnalysis 照這些名稱判斷量測方式（給 I 量 V／給 V 量 I）。
- 數值換算：儀器上的值 = 物理值 × scale（例如分壓、放大倍率）。
- **真實模式的條件**（`real_mode_problems`）：這台電腦有量測授權；每個輸出都有 max_abs、rate（> 0）；
  使用者在介面上按過「確認安全數值」（confirmed_fp 和現在的上限一致；上限改了要重新確認）。缺任何一項就鎖住。
  上限、速率**一律由使用者填**，程式不給真實模式的預設值（模擬模式有自己的假數值）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time

from . import paths as P
from . import ranges as R

FILE = "instruments.json"
KINDS = ("current", "gate", "field", "other")
STOP_ORDER = ("current", "gate", "field", "other")

EMPTY = {
    "fridge": "BF1",
    "lab_code": "C:\\qcodes",
    "instruments": {},
    "profiles": {},
    "profile": "",
    "outputs": {},
    "readings": {},
    "off": [],
    "safety": {"confirmed_at": None, "confirmed_fp": None, "big_change": {"gate": 5.0}, "zero_field_on_stop": False},
    "ranges": {},                 # v0.2.0：Irange、Vrange、Gain_*（使用者在控制台選，要和儀器上的開關一樣）
    "compliance": {},             # v0.2.0：儀器名稱 → compliance（A）；先記下來，第 2 階段連線時設到儀器上
    "fridge_log": "",             # v0.2.0：Fridge log 資料夾（空的 = 自動找 SynologyDrive\02 Data\Fridge log）
}

# 模擬模式用的假儀器（數字是假的、只給模擬用；真實模式不會拿這裡的上限）
SIM = {
    "fridge": "SIM",
    "lab_code": "",
    "instruments": {"src": {"driver": "sim:Source"}, "dmm": {"driver": "sim:DMM"}, "magnet": {"driver": "sim:Magnet"}},
    "profiles": {"模擬": ["src", "dmm", "magnet"]},
    "profile": "模擬",
    "outputs": {
        "I": {"param": "src.current", "kind": "current", "unit": "A", "scale_from": {"name": "Irange", "k": 1.0, "pow": -1},
              "max_abs": 1e-5, "rate": 2e-6, "zero_on_stop": True},
        "TG": {"param": "src.tg", "kind": "gate", "unit": "V", "scale": 1.0, "max_abs": 10.0, "rate": 1.0, "zero_on_stop": True},
        "BG": {"param": "src.bg", "kind": "gate", "unit": "V", "scale": 1.0, "max_abs": 20.0, "rate": 1.0, "zero_on_stop": True},
        "Vb": {"param": "src.vbias", "kind": "other", "unit": "V", "scale": 1.0, "max_abs": 0.01, "rate": 0.002,
               "zero_on_stop": True, "db_name": "appl_voltage"},
        "By": {"param": "magnet.by", "kind": "field", "unit": "T", "scale": 1.0, "max_abs": 0.01, "rate": 0.002,
               "zero_on_stop": False},
    },
    "readings": {"V": {"param": "dmm.voltage", "unit": "V", "scale_from": {"name": "Gain_K2", "k": 1.0, "pow": 1}},
                 "I_meas": {"param": "dmm.current", "unit": "A", "scale": 1.0, "db_name": "meas_current"},
                 "T_MXC": {"param": "dmm.temperature", "unit": "K", "scale": 1.0}},
    "off": [{"param": "src.output", "value": 0}],
    "safety": {"confirmed_at": "模擬", "confirmed_fp": None, "big_change": {"gate": 5.0}, "zero_field_on_stop": False},
    "ranges": {"Irange": 1.0, "Vrange": 1.0, "Gain_K1": 1.0, "Gain_K2": 1.0},
    "compliance": {},
    "fridge_log": "",
}


class ConfigError(ValueError):
    pass


def path() -> str:
    return P.path(FILE)


def load(sim: bool = False) -> dict:
    if sim:
        cfg = copy.deepcopy(SIM)
        cfg["safety"]["confirmed_fp"] = limits_fp(cfg)
        return cfg
    cfg = copy.deepcopy(EMPTY)
    p = path()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            got = json.load(f)
        if not isinstance(got, dict):
            raise ConfigError("instruments.json 的格式不對（最外層要是 { }）")
        cfg.update(got)
        cfg["safety"] = dict(EMPTY["safety"], **(got.get("safety") or {}))
    return cfg


def save(cfg: dict) -> str:
    p = path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return p


def set_fridge_log(folder: str) -> str:
    """只改 Fridge log 資料夾這一項（v2.112.0）：讀原本的檔、改這個 key、寫回去；其他設定（輸出、安全數值）原封不動。"""
    p = path()
    got = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            got = json.load(f)
        if not isinstance(got, dict):
            raise ConfigError("instruments.json 的格式不對（最外層要是 { }）")
    got["fridge_log"] = str(folder or "")
    return save(got)


def limits_fp(cfg: dict) -> str:
    """上限、速率、換算的指紋：改了任何一個就要重新確認。"""
    body = {n: [o.get("param"), o.get("kind"), o.get("scale"), o.get("max_abs"), o.get("rate")]
            + ([o["scale_from"]] if o.get("scale_from") else [])
            for n, o in sorted((cfg.get("outputs") or {}).items())}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def validate(cfg: dict) -> list:
    """格式問題（不管安全數值填了沒）。回傳說明清單。"""
    probs = []
    insts = cfg.get("instruments") or {}
    for name, o in (cfg.get("outputs") or {}).items():
        par = str(o.get("param") or "")
        if "." not in par:
            probs.append(f"輸出 {name}：param 要寫成「儀器.參數」，例如 ivvi.dac1")
        elif par.split(".", 1)[0] not in insts:
            probs.append(f"輸出 {name}：儀器 {par.split('.', 1)[0]} 不在 instruments 裡")
        if o.get("kind") not in KINDS:
            probs.append(f"輸出 {name}：kind 要是 {'、'.join(KINDS)} 其中一個")
        try:
            R.scale_of(o, cfg.get("ranges"))
        except R.RangeError as e:
            probs.append(f"輸出 {name}：{e}")
        except (TypeError, ValueError):
            probs.append(f"輸出 {name}：scale 要是數字")
    for name, r in (cfg.get("readings") or {}).items():
        if "." not in str(r.get("param") or ""):
            probs.append(f"讀值 {name}：param 要寫成「儀器.參數」")
    prof = cfg.get("profile")
    if prof and prof not in (cfg.get("profiles") or {}):
        probs.append(f"儀器組態「{prof}」不在 profiles 裡")
    return probs


def missing_limits(cfg: dict) -> list:
    out = []
    for name, o in (cfg.get("outputs") or {}).items():
        for key, label in (("max_abs", "上限"), ("rate", "升降速率")):
            try:
                ok = float(o.get(key)) > 0
            except (TypeError, ValueError):
                ok = False
            if not ok:
                out.append(f"輸出 {name} 還沒有{label}")
    return out


def real_mode_problems(cfg: dict, authorized: bool) -> list:
    """真實模式為什麼還不能用（空的 = 可以）。"""
    probs = []
    if not authorized:
        probs.append("這台電腦還沒有量測授權（按「申請授權」把電腦代碼傳給 Yeep）")
    if not cfg.get("instruments"):
        probs.append("還沒有儀器設定（「⚙ 設定與解鎖」→「從 init_BF1.py 匯入」）")
    if not cfg.get("outputs"):
        probs.append("還沒有設定輸出（哪個參數是電流、閘極、磁場）")
    probs += validate(cfg)
    probs += missing_limits(cfg)
    s = cfg.get("safety") or {}
    if cfg.get("outputs") and not missing_limits(cfg) and s.get("confirmed_fp") != limits_fp(cfg):
        probs.append("安全數值還沒確認，或確認後又改過（按「確認安全數值」）")
    return probs


def confirm_limits(cfg: dict, who: str = "") -> dict:
    s = cfg.setdefault("safety", {})
    s["confirmed_fp"] = limits_fp(cfg)
    s["confirmed_at"] = time.strftime("%Y-%m-%d %H:%M") + (f"（{who}）" if who else "")
    return cfg


def db_name(name, spec, reading=False):
    """寫進 .db 的參數名稱（見最上面的說明）。"""
    if spec.get("db_name"):
        return str(spec["db_name"])
    unit = str(spec.get("unit") or "")
    if reading:
        if unit == "V":
            return "meas_voltage_" + name if not name.upper().startswith("V") or len(name) > 1 else "meas_voltage"
        if unit == "A":
            return "meas_current"
        return name
    kind = spec.get("kind")
    if kind == "current":
        return "appl_current"
    if kind == "gate":
        return "appl_" + name
    if kind == "field":
        axis = name.lower().lstrip("b")[:1] or "z"
        return f"{axis}_field" if axis in "xyz" else name
    if unit == "V":
        return "appl_voltage"
    return name
