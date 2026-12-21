"""安全：上限、斜坡、大幅改變要確認、安全收尾的順序。全部是純函式，引擎和測試都用這一份。"""
from __future__ import annotations

import math

from . import config as C

DT = 0.1          # 斜坡每一步的間隔（秒）


class LimitError(ValueError):
    pass


class NeedConfirm(ValueError):
    pass


def check_target(name, out, target, confirm=False, current=None, big_change=None):
    """目標值合不合法：超過上限 → LimitError；一次改太多（例如閘極 > 5 V）且沒有確認 → NeedConfirm。"""
    try:
        target = float(target)
    except (TypeError, ValueError):
        raise LimitError(f"{name}：「{target}」不是數字")
    if math.isnan(target) or math.isinf(target):
        raise LimitError(f"{name}：目標值不是有限的數字")
    lim = out.get("max_abs")
    if lim is None or float(lim) <= 0:
        raise LimitError(f"{name} 還沒有上限，不能設定")
    if abs(target) > float(lim) * (1 + 1e-12):
        raise LimitError(f"{name}：{target:g} {out.get('unit', '')} 超過上限 ±{float(lim):g}")
    jump = (big_change or {}).get(out.get("kind"))
    if jump and current is not None and abs(target - current) > float(jump) and not confirm:
        raise NeedConfirm(f"{name} 一次要改 {abs(target - current):g} {out.get('unit', '')}（超過 {float(jump):g}），請確認")
    return target


def ramp(current, target, rate, dt=DT):
    """從 current 到 target，每 dt 秒最多走 rate×dt。回傳每一步的值（最後一個一定是 target；current 本身不算）。"""
    rate = float(rate)
    if rate <= 0:
        raise LimitError("升降速率要大於 0")
    span = target - current
    if span == 0:
        return []
    n = max(1, int(math.ceil(abs(span) / (rate * dt) - 1e-9)))
    return [current + span * (i / n) for i in range(1, n)] + [target]


def ramp_seconds(current, target, rate):
    return abs(target - current) / float(rate) if rate else float("inf")


def stop_plan(cfg, values):
    """安全收尾要做的事：[(輸出名稱, 0.0)…] 依 current → gate → field（設定要的話）→ other。已經是 0 的跳過。"""
    zero_field = bool((cfg.get("safety") or {}).get("zero_field_on_stop"))
    plan = []
    outs = cfg.get("outputs") or {}
    for kind in C.STOP_ORDER:
        for name, o in outs.items():
            if o.get("kind") != kind:
                continue
            if kind == "field" and not zero_field:
                continue
            if kind == "other" and not o.get("zero_on_stop", True):
                continue
            v = values.get(name)
            if v is None or abs(v) > 0:
                plan.append((name, 0.0))
    return plan
