"""📊 分析範本＋總表＋報告（v2.77.0，使用者 2026-12-18，學 Origin 的 Analysis Template / Batch Processing）。

範本 = 功能 ＋ 參數 ＋ 資料處理 ＋ 量測通道（存在介面設定的 "templates"，每個資料庫都能用）。
套到很多筆 run（例如同一組的每個溫度）：每一筆各畫一次，圖上方的結果卡（Ic、Δ、R_N…）收進一張總表，
可以畫「結果對溫度」、存 CSV、輸出 HTML 報告（圖＋表，瀏覽器打開、可以印成 PDF；不用網路）。
這裡是不碰 tkinter 的部分（解析數字、表格、報告）；介面在 gui/summary_ui.py。"""
from __future__ import annotations

import base64
import csv
import html
import io
import math
import re
import time

_NUM = re.compile(r"([-+−]?\d+(?:\.\d+)?(?:[eE][-+−]?\d+)?)\s*([a-zA-Zμµ°ΩΩ%/·²³⁻¹]*)")
SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "μ": 1e-6, "µ": 1e-6, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9}
BASE_UNITS = ("A", "V", "Ω", "T", "K", "eV", "Hz", "S", "s")


def parse_value(text):
    """「1.23 μA」「Δ = 0.055 meV」「≈ 1.2 K（擬合）」→ (數值, 單位)；看不出數字 → (None, "")。
    ± 後面的誤差不算；= 後面的才算（「R_N = 12 Ω」取 12）。"""
    t = str(text or "").replace("−", "-")
    if "=" in t:
        t = t.split("=", 1)[1]
    t = t.split("±", 1)[0]
    m = _NUM.search(t)
    if not m:
        return None, ""
    try:
        v = float(m.group(1).replace("−", "-"))
    except ValueError:
        return None, ""
    if not math.isfinite(v):
        return None, ""
    return v, m.group(2) or ""


def to_si(value, unit):
    """(1.2, "μA") → (1.2e-6, "A")；認不得的單位照原樣。"""
    if value is None:
        return None, unit
    for base in sorted(BASE_UNITS, key=len, reverse=True):
        if unit.endswith(base) and len(unit) - len(base) == 1 and unit[0] in SI:
            return value * SI[unit[0]], base
    return value, unit


def columns(rows):
    """所有結果卡的名稱（照第一次出現的順序）。"""
    out = []
    for r in rows:
        for name in r.get("cards", {}):
            if name not in out:
                out.append(name)
    return out


def column_values(rows, col):
    """某一欄 → [(run, T, 數值（SI）, 單位)]；看不出數字的跳過。不同筆的單位前綴不一樣（nA、μA）也換成同一個 SI 單位。"""
    out = []
    for r in rows:
        v, u = parse_value((r.get("cards") or {}).get(col, ""))
        v, u = to_si(v, u)
        if v is not None:
            out.append((r["run"], r.get("T"), v, u))
    return out


def csv_text(rows, cols=None, delimiter=","):
    cols = cols or columns(rows)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    head = ["run", "T (K)", "實驗描述"]
    for c in cols:
        head += [c, c + "（數值）"]
    w.writerow(head)
    for r in rows:
        line = [r["run"], "" if r.get("T") is None else f"{r['T']:g}", r.get("desc", "")]
        for c in cols:
            txt = (r.get("cards") or {}).get(c, "")
            v, _u = parse_value(txt)
            line += [txt, "" if v is None else f"{v:g}"]
        w.writerow(line)
    return buf.getvalue()


def _img(png):
    return f'<img src="data:image/png;base64,{base64.b64encode(png).decode("ascii")}" alt="">' if png else ""


def report_html(title, template, rows, cols=None, summary_png=None, meta=None):
    """一個 .html 檔（圖都內嵌，不用網路）：範本設定、總表、結果對溫度的圖、每一筆的圖。"""
    cols = cols or columns(rows)
    e = html.escape
    meta = dict(meta or {})
    parts = ["<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>",
             f"<title>{e(title)}</title><style>",
             "body{font-family:'Microsoft JhengHei','PingFang TC','Noto Sans TC',sans-serif;margin:24px auto;max-width:1100px;"
             "color:#1f2937;background:#fff}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px;"
             "border-bottom:1px solid #e5e7eb;padding-bottom:4px}.sub{color:#6b7280;font-size:13px}"
             "table{border-collapse:collapse;font-size:13px;width:100%}th,td{border:1px solid #e5e7eb;padding:4px 8px;"
             "text-align:left}th{background:#f4f6fb}tr:nth-child(even) td{background:#fafbfd}"
             ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:14px}"
             ".card{border:1px solid #e5e7eb;border-radius:10px;padding:8px}.card img{width:100%}"
             ".card p{margin:4px 0;font-size:12px;color:#374151}code{background:#f4f6fb;padding:1px 4px;border-radius:4px}"
             "@media print{.card{break-inside:avoid}}</style></head><body>",
             f"<h1>{e(title)}</h1>",
             f"<div class='sub'>{e(meta.get('db', ''))}　{e(time.strftime('%Y-%m-%d %H:%M'))}　"
             f"{e(meta.get('app', 'LowTempAnalysis'))}</div>",
             "<h2>範本</h2><p>",
             f"功能：<b>{e(template.get('analysis', ''))}</b>"]
    if template.get("params"):
        parts.append("<br>參數：" + "；".join(f"<code>{e(str(k))} = {e(str(v))}</code>" for k, v in template["params"].items()))
    if template.get("pipeline_text"):
        parts.append(f"<br>資料處理：{e(template['pipeline_text'])}")
    if template.get("channel"):
        parts.append(f"<br>量測通道：<code>{e(template['channel'])}</code>")
    parts.append("</p><h2>總表</h2><table><tr><th>run</th><th>T (K)</th><th>實驗描述</th>"
                 + "".join(f"<th>{e(c)}</th>" for c in cols) + "<th>備註</th></tr>")
    for r in rows:
        T = "" if r.get("T") is None else f"{r['T']:g}"
        parts.append(f"<tr><td>{r['run']}</td><td>{T}</td><td>{e(r.get('desc', ''))}</td>"
                     + "".join(f"<td>{e((r.get('cards') or {}).get(c, ''))}</td>" for c in cols)
                     + f"<td>{e(('⚠ ' + r['error']) if r.get('error') else '')}</td></tr>")
    parts.append("</table>")
    if summary_png:
        parts.append(f"<h2>{e(meta.get('summary_title', '結果對溫度'))}</h2>{_img(summary_png)}")
    figs = [r for r in rows if r.get("png")]
    if figs:
        parts.append("<h2>每一筆的圖</h2><div class='grid'>")
        for r in figs:
            T = "" if r.get("T") is None else f"　T = {r['T']:g} K"
            cards = "；".join(f"{k}：{v}" for k, v in list((r.get("cards") or {}).items())[:4])
            parts.append(f"<div class='card'>{_img(r['png'])}<p><b>run {r['run']}</b>{e(T)}</p>"
                         f"<p>{e(cards)}</p></div>")
        parts.append("</div>")
    parts.append("<p class='sub' style='margin-top:30px'>LowTempAnalysis 📊 分析範本產生；瀏覽器「列印」可以存成 PDF。</p>")
    parts.append("</body></html>")
    return "".join(parts)
