"""被吞掉的錯誤（v2.117.0）：`except Exception: pass` 的地方改叫 `swallowed()`，行為一樣（照樣不往外丟），
只是記下「哪個檔第幾行、什麼錯、幾次」。以前這些錯誤使用者和開發的人都看不到；現在在 📦 打包錯誤記錄、
AI 連線的 get_diagnostics、效能報告裡看得到最常發生的幾個。

很輕：只在真的發生例外時做事（一次查表 + 計數），不寫檔、不印東西、沒有執行緒。最多記 200 個位置。
只能 import 標準函式庫（任何模組都可以用）。
"""
from __future__ import annotations

import os
import sys
import time

MAX_SITES = 200
SITES: dict = {}          # (檔名, 行號) -> {"n": 次數, "err": 最後一次的錯誤, "t": 最後一次的時間}
TOTAL = [0]
WATCH = None              # 自我測試用（v2.145.0）：設成 {} 就另外記 (檔名, 函式, 錯誤種類, 出錯的地方) -> [次數, 錯誤]，reset() 不會清掉；平常是 None、不做事


def swallowed():
    """在 except 區塊裡呼叫：記下現在這個例外是在哪裡被吞掉的。任何情況都不會再丟出錯誤。"""
    try:
        et, ev, tb = sys.exc_info()
        if et is None:
            return
        TOTAL[0] += 1
        f = sys._getframe(1)
        if WATCH is not None:
            _watch(et, ev, tb, f)
        key = (os.path.basename(f.f_code.co_filename), f.f_lineno)
        rec = SITES.get(key)
        if rec is None:
            if len(SITES) >= MAX_SITES:
                return
            rec = SITES[key] = {"n": 0, "err": "", "t": 0.0, "func": f.f_code.co_name}
        rec["n"] += 1
        rec["err"] = f"{et.__name__}: {str(ev)[:160]}"
        rec["t"] = time.time()
    except Exception:                                  # 紀錄本身出錯也不能影響原本的程式
        pass
    finally:
        et = ev = tb = None


def _watch(et, ev, tb, f):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    at = ""
    while tb is not None:                              # 最裡面那個「自己的程式」：錯是從哪裡出來的
        c = tb.tb_frame.f_code
        if os.path.abspath(c.co_filename).startswith(here):
            at = f"{os.path.basename(c.co_filename)}:{c.co_name}"
            line = tb.tb_lineno
        tb = tb.tb_next
    key = (os.path.basename(f.f_code.co_filename), f.f_code.co_name, et.__name__, at)
    rec = WATCH.setdefault(key, [0, ""])
    rec[0] += 1
    rec[1] = f"第 {line} 行：{str(ev)[:200]}" if at else str(ev)[:200]


def note(where, text):
    """不是例外、但值得知道的事（例如「畫面已經不在的 App 還在收背景結果」）：和被忽略的錯誤記在一起，診斷看得到。"""
    try:
        TOTAL[0] += 1
        key = (str(where), 0)
        rec = SITES.get(key)
        if rec is None:
            if len(SITES) >= MAX_SITES:
                return
            rec = SITES[key] = {"n": 0, "err": "", "t": 0.0, "func": ""}
        rec["n"] += 1
        rec["err"] = str(text)[:300]
        rec["t"] = time.time()
    except Exception:
        pass


def top(n=8):
    """最常發生的 n 個位置：[{"where": "app.py:123 func", "n": 次數, "err": 最後一次的錯誤}]。"""
    rows = sorted(SITES.items(), key=lambda kv: (-kv[1]["n"], kv[0]))[: max(int(n), 0)]
    return [{"where": (f"{k[0]}:{k[1]} {v.get('func', '')}".strip() if k[1] else str(k[0])), "n": v["n"], "err": v["err"]}
            for k, v in rows]


def summary_text(n=8):
    """給錯誤記錄、效能報告看的幾行字。沒有 = 一行「沒有」。"""
    if not TOTAL[0]:
        return "被忽略的錯誤：沒有"
    lines = [f"被忽略的錯誤：{TOTAL[0]} 次、{len(SITES)} 個地方（程式選擇忽略、沒有往外報的；通常無害，一直重複的那幾個值得看）"]
    for r in top(n):
        lines.append(f"  {r['n']} 次　{r['where']}　{r['err']}")
    return "\n".join(lines)


def reset():
    SITES.clear()
    TOTAL[0] = 0
