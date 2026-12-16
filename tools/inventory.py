"""功能盤點表：每一區有哪些按鈕、選單、分析功能，每個功能的參數在哪一區（v2.67.0，使用者 2026-12-17）。

    python tools/inventory.py           # 寫 docs/功能盤點.md
    python tools/inventory.py --check   # 只檢查有沒有過期（自我測試也跑）

內容全部從 lta/helptext.py 的 REGIONS、ACTIONS（最後一欄 = 區域）和每個分析功能的參數（P.section = 參數區的哪一區）來，
和 F1 說明中心的「🗺 功能地圖」是同一份。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "功能盤點.md"


def _cell(t):
    return str(t).replace("|", "／").replace("\n", " ")


def render():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from lta import helptext as H
    from lta.core.registry import ANALYSES, by_section, load_analyses
    load_analyses(plugins=False)
    by_region = {}
    for title, desc, _kw, _code, where in H.ACTIONS:
        code, detail = H.split_where(where)
        by_region.setdefault(code, []).append((title, detail, desc))
    n_an = sum(len(v) for v in ANALYSES.values())
    n_par = sum(len(a.params) for v in ANALYSES.values() for a in v)
    lines = ["# 功能盤點表（自動產生，不要手改）", "",
             "主視窗由上往下、由左往右，每一區有什麼。和 LowTempAnalysis 裡 F1 說明中心的「🗺 功能地圖」是同一份。",
             "改了 `lta/helptext.py` 的 ACTIONS（最後一欄是區域）、REGIONS，或分析功能的參數之後跑 "
             "`python tools/inventory.py` 重新產生；自我測試會檢查有沒有過期。", "",
             f"共 {len(H.ACTIONS)} 個按鈕 / 選單 / 設定、{n_an} 個分析功能、{n_par} 個參數。", "", "## 目錄", ""]
    for code, name in H.REGIONS:
        if code == "left" or code == H.PARAM_REGION or by_region.get(code):
            lines.append(f"- {name}")
    for code, name in H.REGIONS:
        if code == "left":
            lines += ["", f"## {name}", "", "| 分組 | 分析功能 | 做什麼 |", "|---|---|---|"]
            for cat, lst in ANALYSES.items():
                for a in lst:
                    lines.append(f"| {cat} · {_cell(a.group)} | {a.icon} {_cell(a.name)} | {_cell((a.help or '').split('。')[0])} |")
        elif code == H.PARAM_REGION:
            lines += ["", f"## {name}", "", "選了哪個分析功能，這裡就是那個功能的參數；照參數區的小標題分區。", ""]
            for row in by_region.get(code, []):
                lines.append(f"- ⚙ {row[0]}（{row[1]}）：{_cell(row[2])}")
            for cat, lst in ANALYSES.items():
                for a in lst:
                    if not a.params:
                        continue
                    lines += ["", f"### {cat}：{a.icon} {_cell(a.name)}", "", "| 參數區的哪一區 | 參數 | 說明 |", "|---|---|---|"]
                    for prm in by_section(list(a.params)):
                        tip = prm.tip or H.tip(a.name, prm.key)
                        lines.append(f"| {_cell(prm.section or '（沒有小標題）')} | {_cell(prm.label)} | {_cell(tip)} |")
        elif by_region.get(code):
            lines += ["", f"## {name}", "", "| 功能 | 在這一區的哪裡 | 做什麼 |", "|---|---|---|"]
            for title, detail, desc in by_region[code]:
                lines.append(f"| {_cell(title)} | {_cell(detail)} | {_cell(desc)} |")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    text = render()
    if "--check" in argv:
        old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if old != text:
            print("✗ docs/功能盤點.md 過期了：跑 python tools/inventory.py 重新產生")
            return 1
        print("✓ docs/功能盤點.md 是最新的")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"✓ 寫好 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
