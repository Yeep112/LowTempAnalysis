"""成果庫、論文圖板的檔案部分（v2.84.0）：不用 Tk，掃資料夾、篩選、做 index.html、讀論文圖板。介面在 gui/library_ui.py。"""
from __future__ import annotations

import html
import json
import os
import re
import time

KINDS = {".png": "圖", ".jpg": "圖", ".pdf": "圖", ".svg": "圖", ".html": "互動 HTML", ".csv": "CSV",
         ".md": "筆記"}
RESULT_EXT = ".mtres.json"
MAX_ITEMS = 3000
SKIP_DIRS = {"cache", "__pycache__", ".git"}


def kind_of(name):
    low = name.lower()
    if low.endswith(RESULT_EXT):
        return "結果檔"
    return KINDS.get(os.path.splitext(low)[1])


def scan(root, max_items=MAX_ITEMS, depth=5):
    """root 底下的成果（新的在前）：[{path, rel, name, kind, t, size, folder}]。不開檔，只看檔名和時間。"""
    out = []
    if not root or not os.path.isdir(root):
        return out
    base = root.rstrip(os.sep).count(os.sep)
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
        if d.count(os.sep) - base >= depth:
            dirs[:] = []
        for f in files:
            k = kind_of(f)
            if not k or f.endswith(".tmp") or f == "index.html":
                continue
            p = os.path.join(d, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"path": p, "rel": os.path.relpath(p, root), "name": f, "kind": k,
                        "t": st.st_mtime, "size": st.st_size, "folder": os.path.relpath(d, root)})
    out.sort(key=lambda e: -e["t"])
    return out[:max_items]


def filt(items, text="", kind="全部"):
    words = [w for w in str(text or "").lower().split() if w]
    res = []
    for e in items:
        if kind not in ("", "全部") and e["kind"] != kind:
            continue
        hay = (e["rel"]).lower()
        if all(w in hay for w in words):
            res.append(e)
    return res


def write_index(root, items, title="成果庫"):
    """root/index.html：照日期分組，圖有縮圖（相對路徑，整個資料夾搬走也看得到），其他是連結。回傳路徑。"""
    groups = {}
    for e in items:
        groups.setdefault(time.strftime("%Y-%m-%d", time.localtime(e["t"])), []).append(e)
    parts = [f"<!doctype html><meta charset='utf-8'><title>{html.escape(title)}</title>",
             "<style>body{font-family:sans-serif;margin:24px;color:#222}h2{border-bottom:1px solid #ccc}"
             ".g{display:flex;flex-wrap:wrap;gap:12px}.c{width:220px;font-size:12px;word-break:break-all}"
             ".c img{width:220px;border:1px solid #ddd}</style>",
             f"<h1>{html.escape(title)}</h1><p>LowTempAnalysis 產生，{time.strftime('%Y-%m-%d %H:%M')}，共 {len(items)} 個檔案</p>"]
    for day in sorted(groups, reverse=True):
        parts.append(f"<h2>{day}</h2><div class='g'>")
        for e in groups[day]:
            href = html.escape(e["rel"].replace(os.sep, "/"))
            name = html.escape(e["name"])
            if e["name"].lower().endswith((".png", ".jpg", ".svg")):
                parts.append(f"<div class='c'><a href='{href}'><img src='{href}' loading='lazy'></a><br>{name}</div>")
            else:
                parts.append(f"<div class='c'>{html.escape(e['kind'])}：<a href='{href}'>{name}</a></div>")
        parts.append("</div>")
    p = os.path.join(root, "index.html")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    os.replace(p + ".tmp", p)
    return p


# ---------------------------------------------------------------- 論文圖板
def board(folder):
    """論文圖板上的圖：[{name, png, pdf, result, t, analysis, runs}]（照名字排，Fig1 < Fig2 < Fig10）。"""
    out = []
    if not folder or not os.path.isdir(folder):
        return out
    for f in os.listdir(folder):
        if not f.endswith(RESULT_EXT):
            continue
        name = f[:-len(RESULT_EXT)]
        res = os.path.join(folder, f)
        try:
            with open(res, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            data = {}
        prov = data.get("provenance") or {}
        an = data.get("analysis")
        out.append({"name": name, "result": res, "t": os.path.getmtime(res),
                    "png": os.path.join(folder, name + ".png"), "pdf": os.path.join(folder, name + ".pdf"),
                    "analysis": (an.get("name", "") if isinstance(an, dict) else str(an or "")),
                    "runs": [r.get("run_id") for r in (prov.get("runs") or []) if isinstance(r, dict)]})
    key = lambda e: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", e["name"])]
    return sorted(out, key=key)


def next_name(folder):
    names = {f.split(".")[0].lower() for f in os.listdir(folder)} if folder and os.path.isdir(folder) else set()      # 拼成一張的（.sheet.json）也算
    n = 1
    while f"fig{n}" in names:
        n += 1
    return f"Fig{n}"
