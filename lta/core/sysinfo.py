"""電腦的記憶體與 CPU：決定快取上限、要不要開「舊電腦模式」。只用標準函式庫（不需要 psutil）。"""
from __future__ import annotations

import os
import sys

GB = 1024 ** 3
OLD_PC_RAM = 8 * GB          # 記憶體小於這個 → 舊電腦模式
OLD_PC_CPUS = 4              # CPU 核心數小於等於這個 → 舊電腦模式


def total_ram() -> int:
    """實體記憶體（bytes）；讀不到時回傳 0。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullTotalPhys)
            return 0
        if sys.platform == "darwin":
            import subprocess
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=3).stdout
            return int(out.strip() or 0)
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except Exception:
        return 0


def cpu_count() -> int:
    try:
        return int(os.cpu_count() or 0)
    except Exception:
        return 0


def is_old_pc(ram: int | None = None, cpus: int | None = None) -> bool:
    ram = total_ram() if ram is None else ram
    cpus = cpu_count() if cpus is None else cpus
    return (0 < ram < OLD_PC_RAM) or (0 < cpus <= OLD_PC_CPUS)


def describe(ram: int | None = None, cpus: int | None = None) -> str:
    ram = total_ram() if ram is None else ram
    cpus = cpu_count() if cpus is None else cpus
    r = f"{ram / GB:.1f} GB" if ram else "記憶體未知"
    return f"{r}、{cpus or '?'} 核心"


def cache_budget(lite: bool, ram: int | None = None) -> int:
    """資料快取的上限（bytes）：一般 = 記憶體的 25%（256 MB ~ 3 GB），舊電腦模式 = 12%（128 MB ~ 1 GB）。"""
    ram = total_ram() if ram is None else ram
    if not ram:
        ram = 4 * GB                                  # 讀不到就當作 4 GB，保守一點
    if lite:
        return int(min(max(ram * 0.12, 128 * 1024 ** 2), 1 * GB))
    return int(min(max(ram * 0.25, 256 * 1024 ** 2), 3 * GB))
