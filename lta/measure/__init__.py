"""🔬 量測（v2.88.0 從私人 repo LowTempAnalysis-Measure v0.2.0 併進來，使用者 2026-12-21 決定）。

量測引擎是另一個程序（`python -m lta.measure engine`），唯一持有儀器；控制台、LowTempAnalysis 的介面只送指令。
設定、儀器位址、授權檔在 %LOCALAPPDATA%\\LowTempAnalysis\\measure（`paths.user_dir()`），不進 repo。
實驗室的程式碼、儀器位址、安全數值都不放在這裡；真實儀器模式要電腦授權＋使用者確認過的安全數值才打開。
"""
from __future__ import annotations

import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = "LowTempAnalysis"


def version() -> str:
    from .. import __version__
    return __version__
