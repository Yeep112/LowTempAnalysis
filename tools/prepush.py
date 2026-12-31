"""推 pending 之前的檢查（使用者 2026-12-14：收過的版號不要再推、pending 只疊不蓋）。Claude 每次推 pending 之前跑：

    python tools/prepush.py            # 先 git fetch，再檢查；有問題印 ✗、回傳 1（不要推）

內容在 yeep-core 的 `prepush`（複製在 lta/core/prepush.py）：版本號（release.json）要比 GitHub 上 main 的新、要接在 GitHub 上最新的 pending 和 main 後面。
也看舊環境的視窗測試是不是跑過現在這份程式（tools/old_env.py；v2.217.0：最後修了一個小地方就推、忘了重跑，雲端每一台都沒過，白等一輪）。
只讀 git 和檔案，不改任何東西。
"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("_yeep_prepush", os.path.join(ROOT, "lta", "core", "prepush.py"))
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)


def old_env():
    """舊環境跑過現在這份程式了嗎 → (跑過了, 說明)。"""
    sys.path.insert(0, ROOT)
    from lta import selftest
    return selftest.old_env_state()


def main(argv=None):
    code = P.main(ROOT, argv)
    ok, say = old_env()
    print(("✓ " if ok else "✗ ") + say)
    return code or (0 if ok else 1)


if __name__ == "__main__":
    sys.exit(main())
