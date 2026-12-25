"""真實儀器驗證清單（v2.92.0）：在量測電腦上第一次用真實儀器時，先接 1 kΩ 假負載，一項一項確認，最後才接樣品。

- 能自動看的項目（真實模式解鎖了沒、notebook kernel、控制台是不是真實儀器、安全停止之後是不是都歸零、IV 擬合出來的電阻）
  按「重新檢查」會自動打勾；其他的要你自己對照 notebook 後打勾，可以寫備註（例如 notebook 讀到的數值）。
- 打勾的狀態存在量測的使用者資料夾 verify_checklist.json（這台電腦自己的），關掉再開還在；「清除全部」重來。
- 純函式（不用 Tk），畫面在 verify_ui.py。
"""
from __future__ import annotations

import json
import time

from . import paths as P

FILE = "verify_checklist.json"
R_LOAD = 1000.0                 # 假負載 1 kΩ
R_TOL = 0.05                    # IV 擬合出來的電阻在 ±5% 以內才算對

# (key, 標題, 怎麼做)
ITEMS = [
    ("load", "樣品先不要接：電流源接 1 kΩ 假負載",
     "IVVI（或 2400／2440）的輸出接一顆 1 kΩ 電阻，電壓量測接在電阻兩端。換算錯、range 沒撥對時不會傷到樣品。"),
    ("unlock", "真實模式解鎖了（授權＋確認過的安全數值）", "控制台「⚙ 設定與解鎖」→「🔓 解鎖真實模式…」一步一步填完、最後確認。"),
    ("notebook", "notebook 沒有連著儀器", "量測 notebook 先關掉儀器連線（station.close_all_registered_instruments()）或停止 kernel。"),
    ("real", "控制台切到真實儀器，儀器都連上了", "按「切換到真實儀器」，紀錄裡沒有 ✗、狀態不是紅字。"),
    ("read", "讀值和 notebook 一樣", "同一時間在 notebook 和控制台各讀一次電壓、溫度，數字要一樣（備註寫兩邊讀到的值）。"),
    ("ramp", "手動設定電流：+1e-7 A → 電壓約 +1e-4 V（1 kΩ）",
     "「手動控制」設定電流 1e-7，看它慢慢升上去；讀到的電壓 ÷ 電流 ≈ 1000 Ω。range／gain 撥錯會差 10 倍以上。"),
    ("gate", "閘極 0 → 1 V → 0：慢慢升降、沒有超過上限", "設定 BG（或 TG）1 V 再回 0；設一個超過上限的值，要被擋下。"),
    ("stop", "按「■ 安全停止」：電流、閘極都回到 0", "先把電流、閘極設成不是 0，再按安全停止；全部回到 0 才算過。"),
    ("iv", "1D 量測 IV ±1 μA、21 點：擬合電阻約 1 kΩ", "「1D 量測」量一筆 IV，這裡會用最後一筆的資料擬合 V = R·I。"),
    ("compare", "和 notebook 量的同一個設定對照", "用 notebook 量同樣的 IV，在分析頁把兩筆疊在一起看，要重疊。"),
    ("sample", "都對了：輸出歸零、拔掉假負載、接樣品", "安全停止 → 關掉輸出 → 拔假負載 → 接樣品。之後量測照常用。"),
]
KEYS = [k for k, _t, _h in ITEMS]


def load():
    try:
        with open(P.path(FILE), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault("items", {})
            return d
    except (OSError, ValueError):
        pass
    return {"items": {}}


def save(state):
    with open(P.path(FILE), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    return state


def mark(state, key, done, note=None, by=""):
    it = state.setdefault("items", {}).setdefault(key, {})
    it["done"] = bool(done)
    if note is not None:
        it["note"] = str(note)
    it["at"] = time.strftime("%Y-%m-%d %H:%M") if done else ""
    if by:
        it["by"] = by
    return state


def progress(state):
    done = sum(1 for k in KEYS if (state.get("items", {}).get(k) or {}).get("done"))
    return done, len(KEYS)


def fit_R(x, y):
    """V = R·I + V0 的最小平方擬合 → (R, V0)。點太少或電流都一樣 → None。"""
    pts = [(float(a), float(b)) for a, b in zip(x, y) if a == a and b == b]
    n = len(pts)
    if n < 3:
        return None
    mx = sum(a for a, _b in pts) / n
    my = sum(b for _a, b in pts) / n
    sxx = sum((a - mx) ** 2 for a, _b in pts)
    if sxx <= 0:
        return None
    R = sum((a - mx) * (b - my) for a, b in pts) / sxx
    return R, my - R * mx


def auto(key, ctx):
    """能自動看的項目：(過了?, 說明)；看不出來 → (None, "")。ctx 由控制台給：
    authorized、cfg_problems（真實模式還差什麼）、mode、status、kernels、iv=(x, y)。"""
    st = ctx.get("status") or {}
    if key in ("ramp", "stop", "iv") and ctx.get("mode") != "real":     # 模擬儀器的數字不算數
        return None, "（現在是模擬模式：切到真實儀器、接上假負載再檢查）"
    if key == "unlock":
        probs = ctx.get("cfg_problems")
        if probs is None:
            return None, ""
        return (not probs), ("可以用真實模式了" if not probs else "還差：" + "；".join(probs[:2]))
    if key == "notebook":
        ks = ctx.get("kernels")
        if ks is None:
            return None, ""
        return (not ks), ("沒有 notebook kernel 在跑" if not ks else f"還有 {len(ks)} 個 notebook kernel 在跑")
    if key == "real":
        if ctx.get("mode") != "real":
            return False, "控制台現在是模擬模式"
        bad = st.get("state") == "error"
        return (not bad), ("真實儀器，連線正常" if not bad else "✗ " + str(st.get("error") or "出錯了"))
    if key == "ramp":
        outs, rds = st.get("outputs") or {}, st.get("readings") or {}
        cur = next((d.get("value") for d in outs.values() if d.get("kind") == "current" and d.get("value")), None)
        volt = next((d.get("value") for d in rds.values() if d.get("unit") == "V" and d.get("value") is not None), None)
        if not cur or volt is None:
            return None, "設定一個不是 0 的電流再按「重新檢查」"
        R = volt / cur
        ok = abs(R - R_LOAD) <= R_TOL * R_LOAD
        return ok, f"現在 V ÷ I = {R:.4g} Ω" + ("" if ok else "（應該約 1000 Ω：range／gain 對嗎？）")
    if key == "stop":
        outs = st.get("outputs") or {}
        vals = [d.get("value") for d in outs.values() if d.get("kind") in ("current", "gate")]
        if not vals or any(v is None for v in vals):
            return None, ""
        ok = all(abs(v) < 1e-12 for v in vals) and st.get("state") == "idle"
        return ok, "電流、閘極都是 0" if ok else "還有輸出不是 0"
    if key == "iv":
        x, y = ctx.get("iv") or ([], [])
        got = fit_R(x, y)
        if got is None:
            return None, "先在「1D 量測」量一筆 IV"
        R, V0 = got
        ok = abs(R - R_LOAD) <= R_TOL * R_LOAD
        return ok, f"擬合 R = {R:.4g} Ω、偏移 {V0:.3g} V" + ("" if ok else "（應該約 1000 Ω ± 5%）")
    return None, ""


def fmt_ok(ok):
    return {True: "✓", False: "✗", None: "…"}[ok]


# ---------------------------------------------------------------- v2.94.0：驗證紀錄（全部打勾時自動存一份）
RECORD_DIR = "verify_records"


def record_dir():
    import os
    d = os.path.join(P.user_dir(), RECORD_DIR)
    os.makedirs(d, exist_ok=True)
    return d


def make_record(state, who="", mode=None, autos=None, computer=None):
    """一份紀錄：日期、誰、哪台電腦、模式、每一項（打勾了沒、什麼時候、誰、備註、自動檢查的結果）。"""
    import platform
    autos = autos or {}
    items = []
    for key, title, _how in ITEMS:
        it = state.get("items", {}).get(key) or {}
        items.append({"key": key, "title": title, "done": bool(it.get("done")), "at": it.get("at", ""),
                      "by": it.get("by", ""), "note": it.get("note", ""), "auto": autos.get(key, "")})
    done, n = progress(state)
    return {"format": "lta-measure-verify", "version": 1, "date": time.strftime("%Y-%m-%d %H:%M:%S"), "by": who,
            "computer": computer if computer is not None else platform.node(), "mode": mode, "done": done, "total": n,
            "complete": done == n, "items": items}


def record_text(rec):
    """給人看的版本（.txt，和 .json 存在一起）。"""
    lines = [f"真實儀器驗證紀錄　{rec['date']}", f"誰：{rec.get('by') or '（沒有設定名字）'}　電腦：{rec.get('computer', '')}"
             f"　模式：{rec.get('mode') or ''}", f"完成 {rec['done']} / {rec['total']}" + ("（全部完成）" if rec.get("complete") else ""), ""]
    for i, it in enumerate(rec["items"], start=1):
        lines.append(f"{'✓' if it['done'] else '✗'} {i}. {it['title']}")
        extra = [x for x in (it.get("at") and f"{it['at']}" + (f" {it['by']}" if it.get("by") else ""),
                             it.get("note") and f"備註：{it['note']}", it.get("auto") and f"自動檢查：{it['auto']}") if x]
        for x in extra:
            lines.append(f"     {x}")
    return "\n".join(lines) + "\n"


def save_record(rec, also_to=None):
    """存到量測的使用者資料夾 verify_records/（.json＋.txt）；also_to = 樣品資料夾（只放 .txt）。回傳存的路徑。"""
    import os
    stamp = rec["date"].replace("-", "").replace(":", "").replace(" ", "_")
    base = os.path.join(record_dir(), f"verify_{stamp}")
    k = 2
    while os.path.exists(base + ".json"):                 # 同一秒存兩次：不蓋掉
        base = os.path.join(record_dir(), f"verify_{stamp}_{k}")
        k += 1
    paths = []
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    paths.append(base + ".json")
    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write(record_text(rec))
    paths.append(base + ".txt")
    if also_to and os.path.isdir(also_to):
        p = os.path.join(also_to, f"真實儀器驗證紀錄_{os.path.basename(base)[7:]}.txt")
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(record_text(rec))
            paths.append(p)
        except OSError:
            pass
    return paths


def list_records():
    """[(日期, 完成幾項/幾項, .json 路徑)]，新的在前面。"""
    import os
    out = []
    d = record_dir()
    for name in sorted(os.listdir(d), reverse=True):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                r = json.load(f)
            out.append((r.get("date", ""), f"{r.get('done', 0)}/{r.get('total', 0)}", os.path.join(d, name)))
        except (OSError, ValueError):
            continue
    return out


def latest_record():
    """最近一份驗證紀錄（dict）；沒有 → None。"""
    for _date, _n, p in list_records():
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None
