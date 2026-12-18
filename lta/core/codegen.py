"""📜 複製成 Python 程式碼（v2.77.0）：介面上這張圖怎麼來的 → 一段可以貼進 Jupyter 的程式（用 lta.api 畫出一樣的圖）。

學 Zurich Instruments LabOne 的做法：介面上做的事都能變成程式碼，軟體裡試出來的參數可以直接接到論文要的自訂圖。
這裡只有純文字處理（不碰 tkinter），介面在 gui/app.py 的 python_snippet() 收集狀態後呼叫 snippet()。"""
from __future__ import annotations

import math
import pprint

VIEW_DIGITS = 6


def _clean(v):
    """參數值 → 可以寫進程式的 Python 值（numpy 數字、tuple 都換成一般的）。"""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, int):
        return int(v)
    try:
        import numpy as np
        if isinstance(v, np.generic):
            return _clean(v.item())
    except Exception:
        pass
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {(_clean(k) if not isinstance(k, str) else k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return str(v)


def changed_params(params, defaults):
    """只留和預設不一樣的參數（程式比較短、看得出改了什麼）；"_" 開頭的是內部用的，不寫。"""
    out = {}
    for k, v in (params or {}).items():
        if str(k).startswith("_"):
            continue
        v = _clean(v)
        if isinstance(v, dict) and not v:
            continue
        d = _clean((defaults or {}).get(k, object()))
        if v == d:
            continue
        out[k] = v
    return out


def _round_view(view):
    out = []
    for v in view or []:
        w = dict(v)
        for key in ("xlim", "ylim"):
            if key in w and w[key] is not None:
                w[key] = [float(f"{float(x):.{VIEW_DIGITS}g}") for x in w[key]]
        out.append(w)
    return out


def _lit(v, indent):
    text = pprint.pformat(v, width=100, sort_dicts=False)
    pad = " " * indent
    return text.replace("\n", "\n" + pad)


def snippet(state):
    """state：tool_root、db、guids、runs、analysis、params、pipeline、channel、labels、colors、view、suptitle、
    style、version、when、note（說明那一行）。回傳一整段程式碼（字串）。"""
    s = dict(state or {})
    lines = []
    head = f"# LowTempAnalysis v{s.get('version', '?')} 產生（{s.get('when', '')}）：{s.get('analysis', '')}"
    lines.append(head)
    if s.get("note"):
        lines.append(f"# {s['note']}")
    lines.append("# 改參數、換 run 直接改下面的字；api.analyses() 列出所有功能，help(api.plot) 看每個欄位的意思")
    lines.append("import sys")
    lines.append(f"sys.path.insert(0, {s.get('tool_root', '')!r})   # LowTempAnalysis 的程式資料夾")
    lines.append("from lta import api")
    lines.append("")
    args = [f"    {s.get('db', '')!r},"]
    if s.get("guids"):
        runs = s.get("runs") or []
        tag = f"   # run {', '.join(str(r) for r in runs)}" if runs else ""
        args.append(f"    guids={_lit(list(s['guids']), 10)},{tag}")
    else:
        args.append(f"    runs={_lit(list(s.get('runs') or []), 9)},")
    args.append(f"    analysis={s.get('analysis', '')!r},")
    if s.get("params"):
        args.append(f"    params={_lit(s['params'], 11)},")
    if s.get("pipeline"):
        args.append(f"    pipeline={_lit(_clean(s['pipeline']), 13)},   # 🧪 資料處理")
    if s.get("channel"):
        args.append(f"    channel={s['channel']!r},")
    if s.get("labels"):
        args.append(f"    labels={_lit(list(s['labels']), 11)},")
    if s.get("colors"):
        args.append(f"    colors={_lit(list(s['colors']), 11)},")
    if s.get("figsize"):
        args.append(f"    figsize={tuple(round(float(x), 2) for x in s['figsize'])!r},")
    if s.get("view"):
        args.append(f"    view={_lit(_round_view(s['view']), 9)},   # 每張子圖的範圍、軸名稱（和介面上一樣）")
    if s.get("suptitle"):
        args.append(f"    suptitle={s['suptitle']!r},")
    if s.get("style"):
        args.append(f"    style={_lit(_clean(s['style']), 10)},   # 字的大小、格線")
    lines.append("fig, res = api.plot(")
    lines.extend(args)
    lines.append(")")
    lines.append("print(res.text)                       # 文字結果（和介面下面那一欄一樣）")
    lines.append("for name, value in res.cards:         # 圖上方的數字")
    lines.append("    print(name, value)")
    lines.append("fig  # 在 notebook 裡顯示；存檔：fig.savefig(\"fig.png\", dpi=300) 或 \"fig.pdf\"")
    if s.get("guids") or s.get("runs"):
        lines.append("")
        lines.append("# 只要原始資料（numpy 陣列、SI 單位）：")
        first = (s.get("guids") or [None])[0]
        if first:
            lines.append(f"# d = api.data({s.get('db', '')!r}, guid={first!r})")
            lines.append("# 用 qcodes 讀也一樣：from qcodes.dataset import initialise_or_create_database_at, load_by_guid")
            lines.append(f"#   initialise_or_create_database_at({s.get('db', '')!r}); "
                         f"load_by_guid({first!r}).get_parameter_data()")
        else:
            lines.append(f"# d = api.data({s.get('db', '')!r}, run={(s.get('runs') or [0])[0]!r})")
    return "\n".join(lines) + "\n"
