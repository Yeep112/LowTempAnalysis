"""掃場 2D（+I、−I 輪流、每個 peak 都量細）的 notebook：一格全包（v2.225.0，使用者 2027-01-01「幫我整合這兩個 並且換樣品 換溫度等等需求都要考慮到」「有數個peak都要能判斷」）。

一格由上往下：DO → 設定（一行一個，寫了什麼時候要改）→「以下不用改」→ 程式（整份照抄 notebook/scan2d.py）。
I_MAX（樣品能承受多少電流）沒有填就不會動儀器；這裡只把使用者自己填的、或選的那一筆量過的最大電流帶進來。
不執行那個程式、不讀使用者的 notebook；只用他初始化之後的變數名稱。
"""
from __future__ import annotations

import json
import os
import re

from .square_nb import USUAL, names

SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notebook", "scan2d.py")
CUT = "# ─────────────── 以下不用改 ───────────────\n"
TOP = """# ━━━━━ 掃場 2D　@VER@ ━━━━━ +I、-I 一次量完。先跑你平常的初始化，再跑這一格
DO = 0                                     # 0 = 只檢查設定、估時間（不動儀器）；1 = 開始量；2 = 不量，只畫「每個溫度疊在一起」
"""


def program():
    """notebook/scan2d.py 裡真的要放進去的那一段。"""
    with open(SOURCE, encoding="utf-8") as f:
        text = f.read()
    return text[text.index("# 〔到這裡〕\n") + len("# 〔到這裡〕\n"):].strip("\n") + "\n"


def version():
    with open(SOURCE, encoding="utf-8") as f:
        return re.search(r'(?m)^VERSION = "(\w+)"', f.read()).group(1)


def amps(x):
    """5e-4 → 500e-6；沒有 → None。"""
    if not x:
        return "None"
    for e in (-6, -9):
        if abs(x) >= 0.999 * 10.0 ** e:
            return f"{x / 10.0 ** e:.6g}e{e}"
    return f"{x:.6g}"


def settings(contacts="", T=None, top=None, field=(-15.0, 15.0, 0.25), called=USUAL, note=""):
    """最上面的設定 → 字；填錯 → ValueError。top：A；field：mT。"""
    src, volt, mag = names(called)
    lo, hi, step = (float(v) for v in field)
    if not step or abs(hi - lo) < 2 * abs(step):
        raise ValueError("磁場要填從多少、到多少、一格多少（mT），至少三格")
    if max(abs(lo), abs(hi)) > 1000:
        raise ValueError(f"磁場的單位是 mT：{max(abs(lo), abs(hi)):g} mT 太大了")
    if top is not None and not top > 0:
        raise ValueError("電流最大要大於 0")
    q = lambda t: json.dumps(t, ensure_ascii=False)      # noqa: E731
    parts = [
        ("換溫度只改這個", [("T_K", f"{T:g}" if T else "None", "溫度 (K)，寫進名稱" + ("" if T else "：一定要填"))]),
        ("換樣品改這裡", [("CONTACTS", q(contacts or "I+_, V+_, V-_, I-_"), "接點，寫進名稱"),
                    ("I_MAX", amps(top), "每一條掃到多少 (A)：這個樣品能承受的" + ("" if top else "。一定要自己填")),
                    ("I_LIMIT", "None", "掃到 I_MAX 還沒有跳（I_c 更大）：None = 停下來問你；寫數字 = 自己加大，最多到這裡，不用你在旁邊"),
                    ("V_LIMIT", "None", "電壓超過多少 (V) 就停掉那一條，保護樣品；None = 不管"), ("NOTE", q(note), "要多寫進名稱的，例如 \"TG_-20V\"；空白 = 不寫")]),
        ("怎麼掃", [("B", f"({lo:g}, {hi:g}, {abs(step):g})", "磁場：從、到、一格 (mT)；反過來掃就把前兩個對調"),
                 ("B_FROM", '"auto"', "先走遠一點消磁再回來：\"auto\" = 起點外面 1 mT；數字 = 去那裡；None = 不先走"),
                 ("WAY", '"+-"', "\"+-\" = 0→+I、0→-I 輪流；\"+\" 或 \"-\" = 只掃一邊；\"full\" = -I_MAX 一路掃到 +I_MAX"),
                 ("POINTS", "50", "一條幾點（最少 40）；想省時間就把 B 的一格改大"),
                 ("FINE", '"auto"', "I_c 附近量細：\"auto\" = 自己找、跟著它移動；(300e-6, 480e-6) = 固定這一段；None = 整條一樣粗"),
                 ("LOW", "True", "I_c（大的那一跳）下面也量細：電壓先離開 0 的地方在那裡，看 JDE 要用，一條多四成的點；False = 不量細，比較快"),
                 ("PEAKS", '"auto"', "I_c 上面還有別的 peak 也量細（最多再三個，每條多三到六成的點）；None = 只顧 I_c，比較快"),
                 ("PASSES", '"auto"', "走幾趟：\"auto\" = 至少 2、最多 5，自己看夠不夠；數字 = 固定幾趟；(2, 3) = 至少、最多"),
                 ("BACK", "1", "正著掃完，自動再反過來掃幾趟；0 = 不反掃；\"ask\" = 量完先問你。正負差兩個方向都在同一邊才是二極體效應，跟著掃場方向換邊是磁通卡住"),
                 ("COMPARE", '"auto"', "量完再畫一張：每個溫度疊在一起（I_c、ΔI、I+ + I-、η；上面那個 peak 另外一張）。\"auto\" = 同一組接點，每個溫度拿最新的那一組；[12, 13] = 只用這幾筆 run；None = 不畫"),
                 ("REPEAT", "1", "一趟裡，每個磁場每一邊掃幾條"), ("FAST", "False", "True = 跳上去再多量一點就停（快，看不到上面的 peak）；False = 每條都掃到 I_MAX"),
                 ("TEMP", "None", "溫度計在你 notebook 裡的名稱：每個磁場先看溫度，離 T_K 超過 T_TOL 就等；None = 不看"), ("T_TOL", "0.05", "(K)")]),
        ("儀器（你初始化裡的名稱）", [("SRC", src, "電流源"), ("VOLT", f"[{volt}]", "電壓；要同時記 lock-in 就多寫幾個，用逗號分開"), ("FIELD", mag, "磁場；換方向就改這裡，名稱會自己變成 Bx、By、Bz")]),
        ("通常不用動", [("WAIT", "0.05", "每一點等多久才讀 (s)；有用 lock-in 要大於時間常數的 5 倍"), ("REST", "0.3", "每一條掃完，在 0 停多久 (s)"), ("B_WAIT", "0.1", "磁場到了之後再等多久 (s)")])]
    return "\n".join(f"# ── {title} ──\n" + "".join(f"{(k + ' = ' + v):<42} # {t}\n" for k, v, t in rows) for title, rows in parts)


def cell(**kw):
    """那一格的全文。"""
    return (TOP + "\n" + settings(**kw) + "\n" + CUT + program() + "\n\nscan_start()\n").replace("@VER@", version())


def build(**kw):
    """→ .ipynb 的文字。"""
    cells = [{"cell_type": "code", "id": "c0", "metadata": {}, "execution_count": None, "outputs": [], "source": cell(**kw).rstrip("\n").splitlines(True)}]
    return json.dumps({"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
                       "nbformat": 4, "nbformat_minor": 5}, ensure_ascii=False, indent=1)


def hours(field, sides=2, points=89, each=0.3):
    """一趟大約幾小時（每一點約 0.3 秒；真的多久看 notebook 印的，它會先量儀器多快）。"""
    lo, hi, step = (float(v) for v in field)
    return (abs(hi - lo) / abs(step) + 1) * (1.5 + sides * ((points + 10) * each + 0.3)) / 3600
