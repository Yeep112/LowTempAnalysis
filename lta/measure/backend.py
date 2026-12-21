"""儀器後端：模擬（SimBackend）和真的 qcodes（QcodesBackend）。引擎只透過 get(param) / set(param, value) 碰儀器。

param 一律寫成「儀器.參數」（例如 ivvi.dac1、keithley_2.amplitude），和 notebook 裡的 qcodes 參數同名。
"""
from __future__ import annotations

import importlib
import math
import os
import random
import sys
import threading
import time


class BackendError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 模擬儀器：電流源＋兩個閘極、電錶（1 kΩ 假負載）、磁鐵
# ---------------------------------------------------------------------------
class SimBackend:
    mode = "sim"
    R_LOAD = 1000.0          # 和真實驗證一樣：先接 1 kΩ 假負載

    def __init__(self, cfg=None, noise=1e-9, fail_after=None):
        self.values = {"src.current": 0.0, "src.tg": 0.0, "src.bg": 0.0, "src.vbias": 0.0, "src.output": 1, "magnet.by": 0.0}
        # 模擬「儀器上的實體開關」（v0.2.0）：電流 = 電流源的輸出 × Irange；電錶讀到 = 電壓 × Gain_K2。
        # 換 range／gain 時引擎會呼叫 set_hardware（模擬使用者也去撥了開關）；測試可以故意不撥，看換算錯的樣子。
        self.hw = {"Irange": 1.0, "Gain_K2": 1.0}
        self.hw.update({k: float(v) for k, v in ((cfg or {}).get("ranges") or {}).items() if k in self.hw})
        self.noise = noise
        self.fail_after = fail_after          # 測試用：第 N 次 set 之後丟錯（模擬儀器沒回應）
        self.sets = 0
        self._lock = threading.Lock()

    def connect(self):
        return [f"模擬儀器：{k}" for k in ("src", "dmm", "magnet")]

    def get(self, param):
        with self._lock:
            if param == "dmm.voltage":
                current = self.values["src.current"] * self.hw["Irange"]
                return (current * self.R_LOAD * (1 if self.values["src.output"] else 0) + random.gauss(0, self.noise)) \
                    * self.hw["Gain_K2"]
            if param == "dmm.current":                   # v2.89.0：電壓偏壓（給 V 量 I），同一個 1 kΩ
                return self.values["src.vbias"] / self.R_LOAD * (1 if self.values["src.output"] else 0) \
                    + random.gauss(0, self.noise / self.R_LOAD)
            if param == "dmm.temperature":
                return 0.012 + 0.0002 * math.sin(time.time() / 30)
            if param not in self.values:
                raise BackendError(f"模擬儀器沒有 {param}")
            return self.values[param]

    def set(self, param, value):
        with self._lock:
            self.sets += 1
            if self.fail_after is not None and self.sets > self.fail_after:
                raise BackendError(f"{param} 沒有回應（模擬）")
            if param not in self.values:
                raise BackendError(f"模擬儀器沒有 {param}")
            self.values[param] = value

    def set_hardware(self, ranges):
        with self._lock:
            self.hw.update({k: float(v) for k, v in (ranges or {}).items() if k in self.hw})

    def close(self):
        pass


# ---------------------------------------------------------------------------
# 真的儀器：qcodes（只在量測電腦的 qcodes 環境跑；這裡的雲端測試沒有 qcodes，只測「找不到就清楚說明」）
# ---------------------------------------------------------------------------
class QcodesBackend:
    mode = "real"

    def __init__(self, cfg):
        self.cfg = cfg
        self.inst = {}
        self.station = None

    def _import(self, spec):
        mod, _, cls = spec.partition(":")
        lab = self.cfg.get("lab_code") or ""
        for extra in (lab, os.path.join(lab, "drivers")):
            if extra and os.path.isdir(extra) and extra not in sys.path:
                sys.path.append(extra)
        try:
            return getattr(importlib.import_module(mod), cls)
        except (ImportError, AttributeError) as e:
            raise BackendError(f"找不到驅動程式 {spec}：{e}")

    def connect(self):
        try:
            import qcodes as qc
        except ImportError:
            raise BackendError("這個 Python 沒有 qcodes：真實模式要在量測電腦的 qcodes 環境執行")
        names = (self.cfg.get("profiles") or {}).get(self.cfg.get("profile"), list(self.cfg.get("instruments") or {}))
        self.station = qc.Station()
        msgs = []
        for var in names:
            d = (self.cfg.get("instruments") or {}).get(var)
            if not d:
                continue
            cls = self._import(d["driver"])
            kw = dict(d.get("kwargs") or {})
            args = [d.get("name") or var]
            if d.get("address"):
                if "port" in kw:                 # AMI430 這類網路儀器：address= 關鍵字
                    kw["address"] = d["address"]
                else:
                    args.append(d["address"])
            try:
                obj = cls(*args, **kw)
            except Exception as e:                # 驅動程式各自丟不同的錯，一律包成說明
                from .procs import busy_hint
                raise BackendError(f"連不上 {var}：{busy_hint(e)}")
            self.inst[var] = obj
            self.station.add_component(obj)
            msgs.append(f"已連線 {var}")
        return msgs

    def _param(self, param):
        var, _, rest = param.partition(".")
        obj = self.inst.get(var)
        if obj is None:
            raise BackendError(f"{var} 沒有連線（不在目前的儀器組態裡）")
        for part in rest.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                raise BackendError(f"{param} 不存在")
        return obj

    def get(self, param):
        try:
            return self._param(param).get()
        except BackendError:
            raise
        except Exception as e:
            raise BackendError(f"讀 {param} 失敗：{e}")

    def set(self, param, value):
        try:
            self._param(param).set(value)
        except BackendError:
            raise
        except Exception as e:
            raise BackendError(f"設定 {param} 失敗：{e}")

    def close(self):
        for obj in self.inst.values():
            try:
                obj.close()
            except Exception:
                pass
        self.inst.clear()


def make(cfg, mode):
    if mode == "sim":
        return SimBackend(cfg)
    return QcodesBackend(cfg)
