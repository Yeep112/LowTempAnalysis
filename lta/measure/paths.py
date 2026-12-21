"""量測用的資料夾：設定、儀器位址、授權檔、引擎連線資訊。不在程式資料夾、不進 repo。

位置 = LowTempAnalysis 的 `lta/core/paths.user_dir()` 底下的 `measure`
（Windows：%LOCALAPPDATA%\\LowTempAnalysis\\measure）。測試可以設 LTM_HOME 指到暫存資料夾。
"""
from __future__ import annotations

import os

from ..core import paths as _P

ENV = "LTM_HOME"


def user_dir(create: bool = True) -> str:
    d = os.environ.get(ENV) or os.path.join(_P.user_dir(create), "measure")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def path(name: str) -> str:
    return os.path.join(user_dir(), name)
