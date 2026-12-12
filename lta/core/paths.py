"""這台電腦、這個使用者自己的資料夾（設定、記錄、AI 連線資訊、簽章私鑰、外部擴充…），全部軟體只用這一個位置。

  Windows  %LOCALAPPDATA%\\LowTempAnalysis
  Mac      ~/Library/Application Support/LowTempAnalysis（和 Yeep 共用的 ~/Library/Application Support/Yeep 放在一起）
  其他     ~/.local/share/LowTempAnalysis

v2.51.0 以前 Mac 上分散在三個地方（各個檔案各自決定）：
  ~/.local/share/LowTempAnalysis（settings.toml、AI 連線、效能紀錄）、工具資料夾的 logs/（介面設定、記錄）、
  ~/LowTempAnalysis（簽章私鑰、說明圖、範例資料庫），自我測試的計時又在 ~/Library/Application Support。
第一次用新位置時把舊位置的檔案**複製**過來（新位置已經有的不蓋掉；舊的留著不刪，萬一要退回舊版也還在），
複製過一次就在新位置留 `.paths_migrated`，之後不再複製。Windows 一直都是 %LOCALAPPDATA%，不受影響。

只用標準函式庫（MCP 伺服器、收更新都會用到，不能載入 numpy）；能在 Python 3.9 跑。
"""
from __future__ import annotations

import os
import shutil
import sys

APP = "LowTempAnalysis"
MARK = ".paths_migrated"
TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALL = 20_000_000                  # 舊的工具資料夾 logs/ 裡只搬小於這個大小的檔（大的記錄檔不搬）
_DONE: set = set()


def base_dir(env=None, platform=None, home=None) -> str:
    """不建立資料夾、不搬檔，只算位置。env / platform / home 給測試用。"""
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA")
    if local:
        return os.path.join(local, APP)
    home = home or os.path.expanduser("~")
    if (platform or sys.platform) == "darwin":
        return os.path.join(home, "Library", "Application Support", APP)
    return os.path.join(home, ".local", "share", APP)


def old_dirs(env=None, platform=None, home=None, tool_root=None) -> list:
    """v2.51.0 以前（沒有 LOCALAPPDATA 時）用過的位置：[(資料夾, 只搬最上層的小檔案?)]。"""
    env = os.environ if env is None else env
    if env.get("LOCALAPPDATA"):
        return []
    home = home or os.path.expanduser("~")
    return [(os.path.join(home, ".local", "share", APP), False),
            (os.path.join(tool_root or TOOL_ROOT, "logs"), True),
            (os.path.join(home, APP), True)]


def migrate(new, olds) -> list:
    """把舊位置的檔案複製到 new（new 已經有的不蓋掉）；回傳複製了哪些（相對路徑）。"""
    copied = []
    for old, top_only in olds:
        if not os.path.isdir(old) or os.path.abspath(old) == os.path.abspath(new):
            continue
        try:
            names = sorted(os.listdir(old))
        except OSError:
            continue
        for name in names:
            src, dst = os.path.join(old, name), os.path.join(new, name)
            if os.path.exists(dst) or name == MARK:
                continue
            try:
                if os.path.isdir(src):
                    if top_only:
                        continue
                    shutil.copytree(src, dst)
                else:
                    if top_only and os.path.getsize(src) > _SMALL:
                        continue
                    shutil.copy2(src, dst)
                copied.append(name)
            except OSError:
                pass
    return copied


def user_dir(create=True, env=None, platform=None, home=None, tool_root=None) -> str:
    """這個使用者自己的資料夾；第一次（還沒有 .paths_migrated）會把舊位置的檔案複製過來。"""
    d = base_dir(env, platform, home)
    if not create:
        return d
    os.makedirs(d, exist_ok=True)
    if d in _DONE:
        return d
    _DONE.add(d)
    olds = old_dirs(env, platform, home, tool_root)
    mark = os.path.join(d, MARK)
    if olds and not os.path.exists(mark):
        copied = migrate(d, olds)
        try:
            with open(mark, "w", encoding="utf-8") as f:
                f.write("從舊位置複製過來的：" + ("、".join(copied) or "（沒有）") + "\n")
        except OSError:
            pass
    return d


def file(name, create=True) -> str:
    """使用者資料夾裡的一個檔案的完整路徑。"""
    return os.path.join(user_dir(create), name)
