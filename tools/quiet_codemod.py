"""把 `except Exception: pass` 換成 `except Exception: _swallowed()`（v2.117.0；行為不變，只是記下來）。

    python tools/quiet_codemod.py --check   # 列出還沒換的（自我測試也檢查：不能再加新的）
    python tools/quiet_codemod.py           # 換掉

不動的檔：自我測試、`lta/core/quiet.py`、從 yeep-core 複製來的檔（指紋會擋）、整個 `lta/measure/`（量測引擎和安全收尾的程式不為了顯示去改）。
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LTA = ROOT / "lta"
NAME = "_swallowed"


def skip_files():
    out = {LTA / "core" / "quiet.py"}
    try:
        meta = json.loads((LTA / "core" / "_yeep_core.json").read_text(encoding="utf-8"))
        for fn in meta.get("files", meta):
            out.add(LTA / "core" / str(fn))
    except (OSError, ValueError):
        pass
    return out


def targets():
    skip = skip_files()
    for p in sorted(LTA.rglob("*.py")):
        rel = p.relative_to(LTA)
        if p in skip or "selftest" in p.name or rel.parts[0] == "measure":
            continue
        yield p


def _broad(h):
    return h.type is None or (isinstance(h.type, ast.Name) and h.type.id in ("Exception", "BaseException"))


def sites(src):
    """[(行號（1 起算）, 欄)]：寬鬆的 except 而且裡面只有 pass。"""
    out = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.ExceptHandler) and _broad(n) and len(n.body) == 1 and isinstance(n.body[0], ast.Pass):
            out.append((n.body[0].lineno, n.body[0].col_offset))
    return sorted(out)


def import_line(path):
    depth = len(path.relative_to(LTA).parts) - 1            # lta/x.py → 0；lta/gui/x.py → 1
    if path.parent == LTA / "core":
        return f"from .quiet import swallowed as {NAME}"
    return f"from {'.' * (depth + 1)}core.quiet import swallowed as {NAME}"


def convert(path):
    src = path.read_text(encoding="utf-8")
    found = sites(src)
    if not found:
        return 0
    lines = src.split("\n")
    for ln, col in found:
        raw = lines[ln - 1]
        b = raw.encode("utf-8")                              # ast 的欄是 UTF-8 位元組
        assert b[col:col + 4] == b"pass", (path, ln, raw)
        lines[ln - 1] = (b[:col] + f"{NAME}()".encode() + b[col + 4:]).decode("utf-8")
    imp = import_line(path)
    if not any(line.strip() == imp for line in lines):
        at = next((i + 1 for i, line in enumerate(lines) if line.startswith("from __future__ import")), None)
        if at is None:
            tree = ast.parse(src)
            first = tree.body[0] if tree.body else None
            at = first.end_lineno if (first is not None and isinstance(first, ast.Expr)
                                      and isinstance(getattr(first, "value", None), ast.Constant)
                                      and isinstance(first.value.value, str)) else 0
        lines.insert(at, imp)
    new = "\n".join(lines)
    ast.parse(new)                                          # 換完一定還要是合法的程式
    path.write_text(new, encoding="utf-8")
    return len(found)


def remaining():
    out = []
    for p in targets():
        for ln, _c in sites(p.read_text(encoding="utf-8")):
            out.append(f"{p.relative_to(ROOT).as_posix()}:{ln}")
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        left = remaining()
        print("\n".join(left[:40]) or "✓ 沒有 `except Exception: pass`")
        return 1 if left else 0
    total = files = 0
    for p in targets():
        n = convert(p)
        if n:
            total += n
            files += 1
    print(f"✓ 換了 {total} 處（{files} 個檔）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
