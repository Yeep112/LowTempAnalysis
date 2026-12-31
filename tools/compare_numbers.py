"""發佈前跑一次：和上一版比每個功能的數字，寫進更新說明（v2.191.0）。

    python tools/compare_numbers.py                 # 和 tools/numbers.json 記的上一版比，更新它和 release.json 的「數字：」那一行
    python tools/compare_numbers.py --show          # 只印出來，不寫檔
    python tools/compare_numbers.py --skip-last     # 上一版推了但使用者沒收（雲端沒過）：和更早、他真的在用的那一版比
說明在 lta/numcheck.py。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MPLBACKEND", "Agg")


def now():
    from lta import selftest as S
    from lta import numcheck as N
    from lta.core import tmpfiles as TMP
    from lta.core.db import QDB
    tmp, runs = TMP.mkdtemp("lta_numbers_"), {}
    try:
        path = os.path.join(tmp, "numbers.db")
        runs.update(S.make_db(path))
        db = QDB(path)
        return N.collect(db, runs)
    finally:
        TMP.remove(tmp)


def main():
    from lta import numcheck as N
    # 同一版重跑、或上一版推了但使用者沒收（--skip-last）：都和他現在用的那一版比
    file, rel_path = ROOT / N.PATH, ROOT / "release.json"
    rel, new = json.loads(rel_path.read_text(encoding="utf-8")), now()
    if not file.exists():
        file.write_text(json.dumps(dict(version=rel["version"], against="", old={}, values=new), ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"✓ 第一次：記下 {len(new)} 種情況（v{rel['version']}）")
        return 0
    was = json.loads(file.read_text(encoding="utf-8"))
    against, old = (was["against"], was["old"]) if was["against"] and (was["version"] == rel["version"] or "--skip-last" in sys.argv) else (was["version"], was["values"])
    changed = N.compare(old, new, strict=False)
    line = N.say(changed, len(set(old) & set(new)), against)
    print(line)
    for name, q, a, b, far in changed[:60]:
        print(f"  {name}　{q}：{a} → {b}（{100 * far:{'.0f' if far >= 0.1 else '.2g'}} %）")
    gone = sorted(set(old) - set(new))
    if gone:
        print("  這版沒有的情況：" + "、".join(gone[:12]))
    if "--show" in sys.argv:
        return 0
    touched = {name for name, *_ in changed}
    file.write_text(json.dumps(dict(version=rel["version"], against=against, old={k: v for k, v in old.items()}, values=new, changed=sorted(touched)), ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    rel["notes"] = [t for t in rel["notes"] if not t.startswith(N.HEAD)] + [line]
    rel_path.write_text(json.dumps(rel, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ 寫好 {N.PATH}、release.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
