"""量完的通知（v2.94.0）：量完一筆、或整串排隊做完時，用 Telegram 傳訊息，附上最後一張圖。

- Telegram 的 bot、聊天室和分析頁共用（▾ 工具 →「📨 Telegram 通知…」，`lta/core/telegram.py`，yeep-core 那一份）；沒設定就不傳。
- 開關存在量測的使用者資料夾 notify.json：`each`（每量完一筆就傳）、`queue`（整串排隊做完傳一則總結）、`photo`（附圖）、
  `temp`（v2.169.0：輪到下一個溫度，請你去設冷凍機；等不到也會說。預設關，自己打開才傳；只寫溫度和還有幾個，不寫樣品名稱）。
- 沒網路或離線模式：文字先排隊，連上再補傳（圖不存，省空間）——同分析頁的通知。
- 圖在引擎的背景執行緒用 matplotlib Agg 畫（不碰 Tk），標題「run N · 名稱」和控制台的即時圖一樣。
- 分析頁「量測中自動更新」看到同一筆量完也會通知：引擎傳過的記在 notified.json，分析頁就不重複傳（`was_notified`）。
"""
from __future__ import annotations

import io
import json
import os
import time

from . import paths as P

FILE = "notify.json"
SENT = "notified.json"
DEFAULTS = {"each": True, "queue": True, "photo": True, "temp": False}      # temp：新的一種訊息，自己打開才傳


def prefs():
    d = dict(DEFAULTS)
    try:
        with open(P.path(FILE), encoding="utf-8") as f:
            got = json.load(f)
        if isinstance(got, dict):
            d.update({k: bool(got[k]) for k in DEFAULTS if k in got})
    except (OSError, ValueError):
        pass
    return d


def set_pref(key, value):
    if key not in DEFAULTS:
        raise KeyError(key)
    d = prefs()
    d[key] = bool(value)
    with open(P.path(FILE), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return d


# ---------------------------------------------------------------- 已經通知過的（分析頁不要重複傳）
def _norm(db):
    return os.path.normcase(os.path.abspath(str(db or "")))


def mark_notified(db, run_ids):
    try:
        with open(P.path(SENT), encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, list):
            d = []
    except (OSError, ValueError):
        d = []
    now = time.time()
    d = [x for x in d if isinstance(x, dict) and now - float(x.get("t", 0)) < 7 * 86400]   # 留一週
    for rid in run_ids:
        if rid is not None:
            d.append({"db": _norm(db), "run": int(rid), "t": now})
    try:
        with open(P.path(SENT), "w", encoding="utf-8") as f:
            json.dump(d[-500:], f)
    except OSError:
        pass


def was_notified(db, run_id):
    """分析頁用：這一筆量測引擎已經通知過了 → True。（只讀，不建資料夾）"""
    try:
        with open(os.path.join(P.user_dir(create=False), SENT), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    key = _norm(db)
    return any(isinstance(x, dict) and x.get("db") == key and x.get("run") == int(run_id) for x in d or ())


# ---------------------------------------------------------------- 圖、訊息
def title_of(run_id, name):
    name = str(name or "")
    return (f"run {run_id} · {name}" if name else f"run {run_id}") if run_id is not None else name


def plot_png(data, size=(7.2, 4.4), dpi=100):
    """引擎的即時資料 → PNG bytes（1D 曲線；2D 去程的色圖）。沒資料 → None。"""
    if not data or not data.get("x"):
        return None
    import numpy as np
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .plotaxis import eng_axis
    ys = data.get("ys") or {}
    if not ys:
        return None
    yk = next(iter(ys))
    yu = (data.get("yunits") or {}).get(yk, "")
    fig = Figure(figsize=size, dpi=dpi, layout="constrained")
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    x = np.asarray(data["x"], float)
    y = np.asarray(ys[yk], float)
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    if int(data.get("dim") or 1) == 2 and data.get("shape"):
        d = np.asarray((data.get("d") or [1] * n)[:n])
        x, y = x[d > 0], y[d > 0]                       # 2D 來回：色圖只畫去程（回程在另一個 run）
        ns, nf = int(data["shape"][0]), int(data["shape"][1])
        z = np.full(ns * nf, np.nan)
        z[:min(len(y), ns * nf)] = y[:ns * nf]
        sv = data.get("slow_values") or [0, 1]
        Z = z.reshape(ns, nf)
        x0, x1 = (float(x[0]), float(x[nf - 1])) if len(x) >= nf else (float(np.nanmin(x)), float(np.nanmax(x)))
        if x0 > x1:                                     # 由大往小掃：翻過來，軸維持由小到大
            x0, x1, Z = x1, x0, Z[:, ::-1]
        img = ax.imshow(Z, origin="lower", aspect="auto", interpolation="nearest", cmap="viridis",
                        extent=(x0, x1, sv[0], sv[-1]))
        ax.grid(False)
        eng_axis(fig.colorbar(img, ax=ax).ax.yaxis, yu, yk)
        eng_axis(ax.yaxis, data.get("sunit") or "", data.get("sname") or "")
    else:
        ax.plot(x, y, ".-", ms=3, lw=1, color="#1565c0")
        eng_axis(ax.yaxis, yu, yk)
        ax.grid(alpha=0.3)
    eng_axis(ax.xaxis, data.get("xunit") or "", data.get("xname") or "")
    ax.set_title(title_of(data.get("run_id"), data.get("name")), fontsize=10)
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    return buf.getvalue()


def message(kind, payload):
    """(標題, 幾行說明)。kind：run（量完一筆）、queue（整串排隊做完）、error（量測中斷）、temp（輪到下一個溫度）、temp_late（等不到）。"""
    if kind == "queue":
        runs = payload.get("runs") or []
        ids = [r.get("run_id") for r in runs if r.get("run_id") is not None]
        left = int(payload.get("left") or 0)
        head = ("🔬 排隊全部量完" if not left and not payload.get("stopped") else "🔬 排隊停了") + f"：{len(runs)} 筆"
        lines = []
        if ids:
            lines.append("run " + (", ".join(map(str, ids)) if len(ids) <= 6 else f"{ids[0]}–{ids[-1]}"))
        if runs:
            lines.append(os.path.basename(runs[-1].get("db") or ""))
        if payload.get("elapsed"):
            from .sweep import fmt_seconds
            lines.append(f"實際花了 {fmt_seconds(payload['elapsed'])}")
        if left:
            lines.append(f"還有 {left} 個在排（暫停中）")
        return head, lines
    if kind in ("temp", "temp_late"):
        from .sweep import fmt_T
        now = payload.get("now")
        if kind == "temp":
            return (f"🌡 輪到 {fmt_T(payload['T'])}：請把冷凍機設到這個溫度",
                    ["現在樣品（CH9）" + (f"{now:.4g} K" if now is not None else "讀不到"), "到了、穩定之後會自己開始量",
                     f"後面還有 {int(payload.get('left') or 0)} 個在排" if payload.get("left") else ""])
        return ("⚠ 等不到要的溫度，排隊停了", [str(payload.get("error") or "")[:200], "還沒開始量、輸出沒有動。溫度好了之後按「▶ 開始排隊」接著量"])
    rid = payload.get("run_id")
    name = payload.get("name") or ""
    db = os.path.basename(payload.get("db") or "")
    if kind == "error":
        return ("⚠ 量測中斷" + (f"：run {rid}" if rid is not None else ""),
                [name, db, f"{payload.get('points', 0)} 點", str(payload.get("error") or "")[:200], "已經自動安全收尾"])
    head = (f"⚠ run {rid} 停在第 {payload.get('points', 0)} 點" if payload.get("aborted")
            else f"✅ run {rid} 量完了")
    lines = [name, f"{db} · {payload.get('points', 0)} 點"]
    if payload.get("run_id_back") is not None:
        lines.append(f"回程 run {payload['run_id_back']}")
    return head, lines


def send_done(kind, payload, data, tg=None):
    """引擎量完時呼叫（在背景執行緒）。回傳 "sent"／"queued"／None（沒設定、關掉）。tg 給測試換掉 telegram 模組。"""
    if kind in ("run", "error") and payload.get("db"):     # 量測的 run 由這裡決定要不要通知（分析頁不再另外傳）
        mark_notified(payload["db"], [payload.get("run_id"), payload.get("run_id_back")])
    p = prefs()
    if (kind == "run" and not p["each"]) or (kind == "queue" and not p["queue"]) or (kind in ("temp", "temp_late") and not p["temp"]):
        return None
    if kind == "temp" and payload.get("mode") == "sim":      # 模擬的溫度自己會變，不用叫人去設
        return None
    if tg is None:
        from ..core import telegram as tg
    cfg = tg.load()
    if not tg.ready(cfg):
        return None
    if kind == "run" and payload.get("aborted"):
        return None                                      # 自己按停止的不用通知（出錯的另外傳 error）
    head, lines = message(kind, payload)
    link = None
    if kind == "run" and payload.get("db") and payload.get("run_id") is not None:
        try:
            from ..core import yeepurl
            link = yeepurl.build("lta", "open", db=payload["db"], run=payload["run_id"])
        except Exception:
            link = None
    text = tg.format_message(head, [x for x in lines if x], link)
    png = None
    if p["photo"] and kind in ("run", "queue"):
        try:
            png = plot_png(data)
        except Exception:
            png = None
    return tg.deliver_photo(png, text, cfg) if png else tg.deliver(text, cfg)
