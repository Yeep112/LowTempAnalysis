"""推新版之前，在和量測電腦一樣的舊環境（Python 3.9、matplotlib 3.5）把視窗測試跑過，記在 tools/old_env.json（v2.192.0，使用者 2026-12-29）。

v2.191.0、v2.191.1 都只有雲端那台舊環境沒過，本機沒有先抓到 → 使用者看到「收不了」。做法（在雲端的 Linux 工作環境，約 5 分鐘）：

    uv python install 3.9 && uv venv -p 3.9 /tmp/old
    uv pip install -p /tmp/old/bin/python "numpy<2" "scipy<1.12" "matplotlib>=3.5,<3.6" "pyparsing<3.1" openpyxl     # 和 .github/workflows/test.yml 那台一樣
    export LD_PRELOAD="/usr/lib/x86_64-linux-gnu/libtcl8.6.so /usr/lib/x86_64-linux-gnu/libtk8.6.so" TCL_LIBRARY=/usr/share/tcltk/tcl8.6 TK_LIBRARY=/usr/share/tcltk/tk8.6
    xvfb-run -a -s "-screen 0 1920x1080x24" /tmp/old/bin/python tools/old_env.py 1        # 兩半可以同時跑
    xvfb-run -a -s "-screen 0 1920x1080x24" /tmp/old/bin/python tools/old_env.py 2
    python tools/old_env.py --check                                                      # 推之前：程式改過就要重跑

LD_PRELOAD 那行：uv 的 Python 帶的 Tk 沒有一般字型（只有點陣字），字太寬，視窗測試會停在前面、後面沒測到；借系統的 Tk 就和一般電腦一樣。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from lta import selftest as S
    if "--check" in sys.argv:
        ok, say = S.old_env_state()
        print(("✓ " if ok else "✗ ") + say)
        return 0 if ok else 1
    part = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] in ("1", "2") else None
    if part is None:
        print(__doc__)
        return 1
    if S._mpl_at_least(3, 6):
        print("✗ 這個 Python 的 matplotlib 不是 3.5，跑了也看不出舊環境的問題")
        return 1
    mark = S.code_mark()                                      # 開始跑的時候的程式：跑到一半又改了，記的就對不上，要重跑
    if not S.main(part=part):
        return 1
    file = ROOT / S.OLD_ENV
    was = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    was[f"part{part}"] = mark
    file.write_text(json.dumps(was, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"✓ 記在 {S.OLD_ENV}：{S.old_env_state()[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
