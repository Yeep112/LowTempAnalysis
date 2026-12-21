"""python -m lta measure <指令>（也可以 python -m lta.measure <指令>）

  console [--real]                 量測控制台（預設模擬模式；--real 用真實儀器，要有授權和確認過的安全數值）
  check                            量測電腦檢查：自己找 notebook、init 檔、qcodes 環境、溫度紀錄，列出還缺什麼（只讀）
  engine [--real]                  只開量測引擎（控制台會自己開，平常不用打這個）
  auth request                     印出這台電腦的授權申請（電腦代碼）
  auth issue <電腦代碼> [--name 名稱] [--days 天數]   （Yeep 的電腦）簽一張授權檔
  auth import <授權檔>             匯入授權檔
  auth status                      這台電腦有沒有授權
  import-init <init_BF1.py>        從實驗室的 init 檔匯入儀器清單（只讀、不執行）
  selftest [--only a,b] [--no-gui] 自我測試
"""
from __future__ import annotations

import sys


def _opt(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        return argv[i + 1] if i + 1 < len(argv) else default
    return default


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    cmd = argv[0] if argv else "console"
    mode = "real" if "--real" in argv else "sim"
    if cmd == "console":
        from . import gui
        gui.main(mode)
        return 0
    if cmd == "engine":
        from . import engine
        try:
            engine.serve(mode)
        except engine.EngineBusy as e:
            print(f"✗ {e}")
            return 1
        return 0
    if cmd == "check":
        from . import envcheck
        return envcheck.main(argv[1:])
    if cmd == "selftest":
        print("量測的自我測試已經併進 LowTempAnalysis：python -m lta selftest --only 量測")
        return 1
    if cmd == "import-init" and len(argv) > 1:
        from . import config as C
        from . import initimport as II
        with open(argv[1], encoding="utf-8") as f:
            found = II.parse(f.read())
        print("已存到", C.save(II.to_config(found, C.load())))
        for k, d in found.items():
            print(f"  {'✓' if d['enabled'] else '·'} {k}：{d['driver']}")
        return 0
    if cmd == "auth":
        from . import auth as A
        sub = argv[1] if len(argv) > 1 else "status"
        if sub == "request":
            print(A.request_text())
        elif sub == "status":
            print(A.state()[1])
        elif sub == "import" and len(argv) > 2:
            ok, msg = A.import_file(argv[2])
            print(("✓ " if ok else "✗ ") + msg)
            return 0 if ok else 1
        elif sub == "issue" and len(argv) > 2:
            import json
            import os
            from .. import signing as S
            secret = S.load_private_key()
            if secret is None:
                print("✗ 這台電腦沒有 LowTempAnalysis 的發佈私鑰（只有 Yeep 的開發電腦有；收更新時產生的那把）")
                return 1
            days = _opt(argv, "--days")
            doc = A.issue(secret, argv[2], _opt(argv, "--name", ""), days=float(days) if days else None)
            out = f"量測授權_{doc['body']['machine']}.json"
            with open(out, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
            print("✓ 已產生", os.path.abspath(out), "——把這個檔傳給那台電腦，在控制台按「匯入授權檔」")
        else:
            print(__doc__)
            return 1
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
