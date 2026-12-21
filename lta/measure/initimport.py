"""從實驗室的 init_BF1.py「讀出」儀器清單（只解析、不執行那個檔）。

實驗室的寫法：

    from qcodes.instrument_drivers.Keithley.Keithley_2000 import Keithley2000
    dmm = Keithley2000('dmm', 'GPIB0::99::INSTR')
    magnet_z = AMI430("z", address='…', port=7180)
    station.add_component(dmm)

被註解掉的那幾行（`# keithley_24 = …`）也一起列出來，標成 enabled = False，方便之後切換儀器組態。
結果只存在使用者電腦（instruments.json），不進 repo。
"""
from __future__ import annotations

import ast
import re

_COMMENTED = re.compile(r"^\s*#\s*([A-Za-z_]\w*\s*=\s*[A-Za-z_][\w.]*\(.*\))\s*$")


def _const(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        return -node.operand.value
    return None


def _imports(tree) -> dict:
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}:{a.name}"
    return out


def _calls(tree, imports, enabled) -> dict:
    found = {}
    for node in tree.body if hasattr(tree, "body") else []:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Call)):
            continue
        call = node.value
        cls = call.func.id if isinstance(call.func, ast.Name) else None
        if not cls or cls not in imports:
            continue
        args = [_const(a) for a in call.args]
        kwargs = {k.arg: _const(k.value) for k in call.keywords if k.arg}
        if any(isinstance(a, ast.AST) for a in call.args if _const(a) is None) and not args:
            continue
        name = args[0] if args and isinstance(args[0], str) else node.targets[0].id
        address = args[1] if len(args) > 1 and isinstance(args[1], str) else kwargs.pop("address", None)
        if any(v is None for v in kwargs.values()):          # 參數是變數（例如 AMI430_3D 的 magnet_x）→ 不是單純的儀器
            continue
        found[node.targets[0].id] = {"name": name, "driver": imports[cls], "address": address,
                                     "kwargs": {k: v for k, v in kwargs.items()}, "enabled": enabled}
    return found


def parse(text: str) -> dict:
    """回傳 {變數名稱: {"name", "driver", "address", "kwargs", "enabled"}}。"""
    tree = ast.parse(text)
    imports = _imports(tree)
    for line in text.splitlines():                            # 被註解掉的 import 也要認得（例如 # from Kei213_2 import K213）
        m = re.match(r"^\s*#\s*(from\s+[\w.]+\s+import\s+[\w, ]+)\s*$", line)
        if m:
            try:
                imports.update({k: v for k, v in _imports(ast.parse(m.group(1))).items() if k not in imports})
            except SyntaxError:
                pass
    out = _calls(tree, imports, True)
    for line in text.splitlines():
        m = _COMMENTED.match(line)
        if not m:
            continue
        try:
            sub = ast.parse(m.group(1))
        except SyntaxError:
            continue
        for k, v in _calls(sub, imports, False).items():
            out.setdefault(k, v)
    return out


def to_config(found: dict, cfg: dict, profile: str = "匯入") -> dict:
    """把解析結果放進設定：instruments 全部放（含註解掉的），組態只放啟用的那幾台。"""
    insts = cfg.setdefault("instruments", {})
    for var, d in found.items():
        insts[var] = {"driver": d["driver"], "name": d["name"], "address": d["address"], "kwargs": d["kwargs"]}
    cfg.setdefault("profiles", {})[profile] = [v for v, d in found.items() if d["enabled"]]
    cfg["profile"] = profile
    return cfg
