"""讀 Magic Tool 的樣品製程紀錄（v2.82.0，改進清單第 29 項＋使用者 18:40 的「從 Magic Tool 帶製程資料過來」）。

Magic Tool 把每個樣品的紀錄存在樣品資料夾裡的「<資料夾名稱>.json」（schema 1：label、type、status、results、
steps = [{kind, params, substeps}]）。這裡只讀、不改；找不到就什麼都不做。

  轉移 transfer：params.layers = [["hBN", 20], ["TaS2", 5], ["hBN", 40]]（由下往上，厚度可以是 None）
  AFM / RIE：params.hbn_nm（AFM 量到的 hBN 厚度）
  鍍膜 deposit（contact、top_gate 的子步驟）：params.layers = [["Cr", 10], ["Au", 70]]

用途：清單上方一行製程摘要；「⚡ 閘極換算」頂部閘極的介電層 = 最上面那層 hBN（一鍵帶入）。
"""
from __future__ import annotations

import json
import os

MAX_UP = 3                 # 從資料庫的資料夾往上找幾層
MAX_SIZE = 2 * 1024 * 1024


def _is_record(d):
    return isinstance(d, dict) and "steps" in d and ("label" in d or "folder" in d) and isinstance(d.get("steps"), list)


def find_record(db_path):
    """資料庫所在資料夾往上找 Magic Tool 的樣品紀錄；回傳 (路徑, dict) 或 (None, None)。"""
    if not db_path:
        return None, None
    d = os.path.dirname(os.path.abspath(str(db_path)))
    for _ in range(MAX_UP + 1):
        name = os.path.basename(d)
        cands = [os.path.join(d, name + ".json")]
        try:
            cands += sorted(os.path.join(d, f) for f in os.listdir(d)
                            if f.lower().endswith(".json") and f.startswith(name) and os.path.join(d, f) not in cands)
        except OSError:
            pass
        for p in cands:
            try:
                if os.path.getsize(p) > MAX_SIZE:
                    continue
                with open(p, encoding="utf-8") as f:
                    rec = json.load(f)
            except (OSError, ValueError):
                continue
            if _is_record(rec):
                return p, rec
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    return None, None


def _steps(rec):
    for st in rec.get("steps") or []:
        if not isinstance(st, dict):
            continue
        yield st
        for sub in st.get("substeps") or []:
            if isinstance(sub, dict):
                yield dict(sub, parent=st.get("kind"))


def _num(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def stack(rec):
    """所有轉移 / cover 的層，由下往上 [(材料, 厚度 nm 或 None)]。"""
    out = []
    for st in _steps(rec):
        if st.get("kind") in ("transfer", "cover"):
            for lay in ((st.get("params") or {}).get("layers") or []):
                if isinstance(lay, (list, tuple)) and lay:
                    out.append((str(lay[0]), _num(lay[1]) if len(lay) > 1 else None))
    return out


def afm_hbn(rec):
    """AFM / RIE 步驟量到的 hBN 厚度（nm），照時間順序。"""
    out = []
    for st in _steps(rec):
        v = _num((st.get("params") or {}).get("hbn_nm"))
        if v:
            out.append(v)
    return out


def metals(rec):
    """電極的金屬，例如 ["Cr/Au 10/70"]（contact、top gate 的鍍膜）。"""
    out = []
    for st in _steps(rec):
        if st.get("kind") == "deposit" or (st.get("params") or {}).get("layers") and st.get("parent") in ("contact", "top_gate"):
            lay = [x for x in ((st.get("params") or {}).get("layers") or []) if isinstance(x, (list, tuple)) and x]
            if lay and st.get("kind") not in ("transfer", "cover"):
                names = "/".join(str(x[0]) for x in lay)
                th = "/".join(f"{_num(x[1]):g}" for x in lay if len(x) > 1 and _num(x[1]) is not None)
                txt = names + (f" {th}" if th else "")
                if txt not in out:
                    out.append(txt)
    return out


def top_hbn_nm(rec):
    """頂部閘極的介電層：堆疊最上面那層 hBN 的厚度；沒寫 → AFM 量到的最後一個 hBN 厚度；都沒有 → None。"""
    for mat, th in reversed(stack(rec)):
        if mat.lower() == "hbn":
            if th:
                return th
            break
    a = afm_hbn(rec)
    return a[-1] if a else None


def summary(rec):
    """清單上方那一行：「P038 · Tri-TaS2 · hBN 40 / TaS2 5 / hBN 20 nm · Cr/Au 10/70 · 量測中」。"""
    if not rec:
        return ""
    parts = [str(rec.get("label") or "")]
    if rec.get("type"):
        parts.append(str(rec["type"]))
    st = stack(rec)
    if st:
        parts.append(" / ".join(f"{m} {t:g}" if t else m for m, t in reversed(st)) + " nm（由上往下）")
    ms = metals(rec)
    if ms:
        parts.append("、".join(ms[:2]))
    state = (rec.get("status") or {}).get("state")
    if state:
        parts.append({"active": "進行中", "hold": "暫停", "measuring": "量測中", "measured": "量完",
                      "abandoned": "放棄"}.get(state, state))
    return " · ".join(p for p in parts if p)


def gate_suggestion(rec):
    """頂部閘極建議的介電層 dict(material, eps_r, d_nm)；沒有 hBN 厚度 → None。"""
    d = top_hbn_nm(rec)
    if not d:
        return None
    return dict(material="hBN", eps_r=3.5, d_nm=float(d))
