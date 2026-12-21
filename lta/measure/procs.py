"""這台電腦上有沒有 Jupyter notebook 的 kernel 在跑（v2.89.0）。

量測引擎和 notebook 不能同時連同一台儀器（IVVI 在序列埠、GPIB 也會打架）：切到真實儀器、開始量測之前，
有 kernel 在跑就先提醒「先在 notebook 關掉儀器連線（或停止 kernel）」。
沒辦法知道 kernel 連了哪幾台儀器，所以只提醒、不擋；讀不到程序清單（權限、逾時）就當作沒有，不影響量測。
只讀程序清單，不碰那些程序。Windows 用 PowerShell（Get-CimInstance），其他用 ps。
"""
from __future__ import annotations

import os
import subprocess
import sys

MARKS = ("ipykernel_launcher", "ipykernel", "jupyter-notebook", "jupyter-lab", "jupyter_notebook", "jupyterlab")
KERNEL_MARKS = ("ipykernel_launcher", "ipykernel")


def _run(args, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                          encoding="utf-8", errors="replace").stdout


def process_lines(timeout=6.0, platform=None):
    """[(pid, 命令列)]；讀不到 → []。"""
    plat = platform or sys.platform
    try:
        if plat.startswith("win"):
            out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                        "Get-CimInstance Win32_Process -Filter \"Name like 'python%' or Name like 'jupyter%'\" | "
                        "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"], timeout)
        else:
            out = _run(["ps", "-eo", "pid=,args="], timeout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    rows = []
    for ln in (out or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        pid, _, cmd = ln.replace("\t", " ").partition(" ")
        if pid.isdigit():
            rows.append((int(pid), cmd.strip()))
    return rows


def notebook_kernels(lines=None, me=None):
    """正在跑的 notebook kernel：[pid…]（不含自己）。lines 給測試用。"""
    me = os.getpid() if me is None else me
    rows = process_lines() if lines is None else lines
    return [pid for pid, cmd in rows if pid != me and any(m in cmd for m in KERNEL_MARKS)]


def warning(kernels):
    if not kernels:
        return ""
    return (f"這台電腦有 {len(kernels)} 個 notebook kernel 在跑。\n"
            "量測引擎和 notebook 不能同時連同一台儀器（IVVI、GPIB 會打架）：\n"
            "請先在 notebook 關掉儀器連線（例如 station.close_all_registered_instruments()），或停止那個 kernel。\n"
            "只用 notebook 讀資料、沒有連儀器的話可以繼續。")


BUSY_MARKS = ("RSRC_BUSY", "rsrc_busy", "Access is denied", "PermissionError", "could not open port",
              "being used by another process", "拒絕存取", "Resource busy")


def busy_hint(err):
    """連儀器的錯誤看起來像「別的程式正佔著」→ 補一句提醒。"""
    s = str(err)
    if any(m in s for m in BUSY_MARKS):
        return s + "（可能 notebook 或另一個程式正連著這台儀器：先在 notebook 關掉連線或停止 kernel，再試一次）"
    return s
