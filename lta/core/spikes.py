"""移除的跳點（v2.72.0，使用者 2026-12-17）：記在「那一筆資料」上，所有分析功能都自動拿掉；原始 .db 不動。

SPIKES = {run_id: {量測值名稱: {第幾列, …}}}（每個資料庫各自存在 per-run 設定的 "__spikes__"）。
「第幾列」= 那個量測值在資料庫裡的第幾個點（Dataset.curve / tables 的順序）；匯出時每一點另外記掃描量的值，
換電腦、run 編號變了也能照 GUID + 掃描值對回來。
"""
from __future__ import annotations

import numpy as np

SPIKES: dict = {}
USED: set = set()         # 這次畫圖真的用到、而且有移除點的 (run, 量測值)（v2.217.0：文字結果、圖說要寫拿掉幾點；app._render 每次先清空）
PAUSED = [False]          # v2.115.0「原始資料模式」：開著時移除的點先放回來看（紀錄不動，關掉模式就再拿掉）


def pause(on):
    PAUSED[0] = bool(on)
    from . import repair
    repair.PAUSED[0] = bool(on)                       # 手動修過的（平滑、補點…）也一起先放回來
    return PAUSED[0]


def removed(run_id, channel):
    """這一筆、這個量測值移除了哪幾列（set）。原始資料模式（PAUSED）時 = 沒有。"""
    if PAUSED[0]:
        return set()
    got = set((SPIKES.get(int(run_id)) or {}).get(channel) or ())
    if got:
        USED.add((int(run_id), channel))
    return got


def recorded(run_id, channel):
    """紀錄上移除了哪幾列（不管有沒有暫停）。"""
    return set((SPIKES.get(int(run_id)) or {}).get(channel) or ())


def count(run_id):
    """這一筆總共移除了幾點（清單「✂ N」）。"""
    return sum(len(v) for v in (SPIKES.get(int(run_id)) or {}).values())


def key_of(run_id, channel):
    """快取用：處理過的資料要跟著移除的點變。"""
    return tuple(sorted(removed(run_id, channel)))


def all_key(run_id):
    """快取用：這一筆每個通道拿掉了哪些點；沒有 → ""。"""
    ch = {} if PAUSED[0] else SPIKES.get(int(run_id)) or {}
    return repr(sorted((c, tuple(sorted(v))) for c, v in ch.items() if v)) if ch else ""


def apply(y, run_id, channel):
    """量測值陣列 → 移除的那幾列換成 NaN（回傳新的陣列，原本的不動）。"""
    gone = removed(run_id, channel)
    if not gone:
        return y
    y = np.array(y, float, copy=True)
    idx = [i for i in gone if 0 <= i < len(y)]
    y[idx] = np.nan
    return y


def toggle(run_id, channel, indices, on=None):
    """加入 / 拿掉移除的點。on=None：全部都已經移除 → 放回，不然 → 全部移除。回傳 (做了什麼 "移除" / "放回", 幾點)。"""
    rid = int(run_id)
    cur = set((SPIKES.get(rid) or {}).get(channel) or ())
    idx = {int(i) for i in indices}
    if not idx:
        return None, 0
    if on is None:
        on = not idx <= cur
    cur = (cur | idx) if on else (cur - idx)
    ch = SPIKES.setdefault(rid, {})
    if cur:
        ch[channel] = cur
    else:
        ch.pop(channel, None)
        if not ch:
            SPIKES.pop(rid, None)
    return ("移除" if on else "放回"), len(idx)


def clear(run_id=None):
    if run_id is None:
        SPIKES.clear()
    else:
        SPIKES.pop(int(run_id), None)


def to_store(sp=None):
    """存檔用（JSON）：{"81": {"meas_voltage_K2": [12, 13]}}。"""
    sp = SPIKES if sp is None else sp
    return {str(r): {c: sorted(int(i) for i in v) for c, v in chans.items() if v} for r, chans in sp.items() if chans}


def from_store(data):
    out = {}
    for r, chans in (data or {}).items():
        try:
            out[int(r)] = {str(c): {int(i) for i in v} for c, v in (chans or {}).items() if v}
        except (TypeError, ValueError):
            continue
    return {r: c for r, c in out.items() if c}


def find(y, k=6.0, w=7):
    """自動找跳點：和附近 w 點的中位數差超過 k × 雜訊（MAD；很乾淨的資料至少一個點到點的距離或 1‰）的點的索引。
    台階、超導轉變不算（中位數保留台階）。"""
    from scipy.ndimage import median_filter
    y = np.asarray(y, float)
    ok = np.isfinite(y)
    if ok.sum() < w + 2:
        return []
    yy = np.where(ok, y, np.nanmedian(y))
    med = median_filter(yy, size=w, mode="nearest")
    r = yy - med
    mad = 1.4826 * np.median(np.abs(r[ok] - np.median(r[ok])))
    step = float(np.median(np.abs(np.diff(yy[ok])))) if ok.sum() > 2 else 0.0
    # 很乾淨的資料 MAD ≈ 0：至少一個點到點的距離（斜坡上跳點旁邊的點只差半步，不會被當成跳點）、或 1‰ 的大小
    mad = max(mad, step, 1e-3 * float(np.nanmedian(np.abs(yy))))
    if mad <= 0:
        return []
    return [int(i) for i in np.flatnonzero(ok & (np.abs(r) > k * mad))]


def signals(rows, near=3, share=0.02):
    """好幾筆一起找到的「跳點」裡，哪些其實是訊號：前後 near 筆（照溫度、磁場排好）一半以上在差不多的橫軸位置也往同一邊跳（v2.205.0，
    使用者 2026-12-30：「要能分辨不是跳點，是訊號，主要根據他的周圍都有同樣訊號」）。rows = [(x, y, 找到的索引)…] → [是訊號的索引 set…]。"""
    spots, width = [], 0.0
    for x, y, idx in rows:
        x, y = np.asarray(x, float), np.asarray(y, float)
        med = float(np.nanmedian(y)) if np.isfinite(y).any() else 0.0
        spots.append([(int(i), float(x[i]), 1 if y[i] > med else -1) for i in idx if i < len(x) and np.isfinite(x[i])])
        if np.isfinite(x).any():
            width = max(width, float(np.nanmax(x) - np.nanmin(x)))
    out, tol = [], max(share * width, 1e-300)
    for k, mine in enumerate(spots):
        others = [spots[j] for j in range(max(k - near, 0), min(k + near + 1, len(spots))) if j != k]
        out.append({i for i, at, sg in mine if len(others) >= 2 and sum(any(s == sg and abs(b - at) <= tol for _i, b, s in o) for o in others) >= max(2, 0.5 * len(others))})
    return out


def export_json(infos, datasets=None):
    """匯出：{"format": "lta-spikes", "runs": {GUID 或 run: {"run_id", "points": {量測值: [[列, 掃描值], …]}}}}。"""
    from . import repair
    fix = repair.to_store().get("raw") or {}
    runs = {}
    for rid in sorted(set(SPIKES) | {int(r) for r in fix}):
        chans = SPIKES.get(rid) or {}
        info = infos.get(rid)
        guid = str(getattr(info, "guid", "") or "") if info is not None else ""
        ds = (datasets or {}).get(rid)
        pts = {}
        for ch, idx in chans.items():
            xs = None
            try:
                if ds is not None:
                    xs = np.asarray(ds.data[ds.setpoints[0]], float)
            except Exception:
                xs = None
            pts[ch] = [[int(i), (float(xs[i]) if xs is not None and 0 <= i < len(xs) else None)] for i in sorted(idx)]
        runs[guid or str(rid)] = {"run_id": int(rid), "points": pts}
        if fix.get(str(rid)):                            # v2.139.0：手動修過的（平滑、直線補、接回去）
            runs[guid or str(rid)]["fix"] = fix[str(rid)]
    return {"format": "lta-spikes", "version": 1, "runs": runs}


def import_json(data, guid_to_run, fixes=None):
    """fixes：給一個 dict → 手動修過的（"fix"）放進去 {run_id: {通道: [op…]}}。
    讀回：照 GUID 對到這個資料庫的 run（沒有 GUID 就照 run 編號）；回傳 (新的 SPIKES, 對上幾筆, 略過幾筆)。"""
    if not isinstance(data, dict) or data.get("format") != "lta-spikes":
        raise ValueError("這不是移除跳點的檔（「⌫ 跳點」→「⇩ 匯出」存的才讀得到）")
    out, ok, skip = {}, 0, 0
    for key, r in (data.get("runs") or {}).items():
        rid = guid_to_run.get(key)
        if rid is None:
            try:
                rid = int(r.get("run_id")) if key.isdigit() or not guid_to_run else None
            except (TypeError, ValueError, AttributeError):
                rid = None
        if rid is None:
            skip += 1
            continue
        chans = {}
        for ch, pts in (r.get("points") or {}).items():
            chans[str(ch)] = {int(p[0]) for p in pts if isinstance(p, (list, tuple)) and p}
        if fixes is not None and isinstance(r.get("fix"), dict) and r["fix"]:
            fixes[int(rid)] = r["fix"]
        if chans or (fixes is not None and int(rid) in fixes):
            if chans:
                out[int(rid)] = chans
            ok += 1
    return out, ok, skip
