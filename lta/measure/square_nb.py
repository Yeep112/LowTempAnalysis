"""方波的 notebook：一格全包（v2.222.0；v2.224.0 起一格，使用者 2027-01-01「需要定義還有執行的都整合在一起 萬一要到新的notebook能直接使用」「並且指導使用者一次要跑甚麼」）。

一格裡由上往下：DO（要做哪一步）→ 設定（名稱照使用者用慣的 V7）→ 程式（整份照抄 notebook/jde_square.py，不用看）→ 執行。
每次跑完最下面會寫「→ 下一步：DO = ?」（看資料庫裡這個接點、這個溫度量過什麼），照著改 DO 再跑同一格。
正本在和量測電腦一樣的 qcodes 0.38.1（Python 3.9）環境用模擬、假儀器試過；要改先在那個環境重跑一次、VERSION 加一號。
真的儀器現在還鎖著（安全數值沒有填），量方波先用這一份；做法和控制台的方波（square.py）一樣。
這裡不執行那個程式、也不讀使用者的 notebook；儀器位址、實驗室的程式都不在裡面，只用他初始化之後的變數名稱（appl_current、meas_voltage_…、magnet_y）。
"""
from __future__ import annotations

import json
import os
import re

SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notebook", "jde_square.py")      # 這個資料夾不是套件（裡面要 qcodes）：只當文字讀
USUAL = "appl_current, meas_voltage_K2, magnet_y.field"          # 實驗室 notebook 的寫法：電流源、電壓表、磁場

GUIDE = """# 方波量測　@VER@

下面只有一格，複製到任何 notebook 都能用，不用別的檔案。

1. 先跑你平常的初始化（資料庫、`appl_current`、`meas_voltage_K2`、`magnet_y`），溫度設好、等穩定。
2. `DO = 0` 跑一次：不動儀器，看設定對不對、做到哪。
3. 看最下面的「**→ 下一步：DO = ?**」，照著改最上面的 `DO`，再跑同一格。一直重複，到它說量完了為止。

通常的順序是 0 → 8 → 1 → 3 → 4 → 2 → 3 → 4：先沿著磁場掃一遍（每個磁場 +I、-I 輪流量，看哪裡正負差最多），再到正的磁場定電流、方波、IV，最後換負的磁場。想放著讓它自己跑就用 `DO = 9`。
按 ■ 可以隨時停，電流會回 0，量到的有存；下次從 `DO = 0` 看做到哪。"""

TOP = """# ━━━━━ @VER@ ━━━━━ 方波量測（一格全包）。先跑你平常的初始化，再跑這一格
# 每次跑完，最下面會寫「→ 下一步：DO = ?」：照著改 DO，再跑同一格就好

DO = 0
#    0  檢查設定，看做到哪、下一步跑什麼（不動儀器）
#    8  決定去哪個磁場：掃場（SCAN），每個磁場 +I、-I 輪流各掃 SCAN_N 次 I_c，看哪裡差最多；每一條 IV 也存成平常的 2D。換溫度先做這個
#    1  正的磁場：走過去、定方波的電流
#    2  負的磁場：走過去、定方波的電流
#    3  量方波（停在現在的磁場）
#    4  量 IV：0 → ±I 再走回來（停在現在的磁場）
#    5  量 IV：正、負翻過來疊在一起，各掃 REPEAT 次，看每次差多少
#    6  只畫圖，不動儀器（哪一筆寫在 RUN）
#    7  總表：這個接點每個溫度的 I_c、效率，不動儀器
#    9  全部自動：8（還沒掃過的話）→ 1 → 3 → 4 → 2 → 3 → 4
#    一次做好幾個就寫 DO = (1, 3, 4)
"""

END = """if getattr(globals().get("jde"), "TEXT", None) != CODE:      # 程式沒有換就不重新載入：定好的磁場、電流留著
    import types
    jde = types.ModuleType("jde")
    exec(compile(CODE, "jde @VER@", "exec"), jde.__dict__)
    jde.TEXT = CODE
jde.main(DO, {k: globals()[k] for k in jde.NAMES}, globals())"""


def program():
    """jde_square.py 的全文。"""
    with open(SOURCE, encoding="utf-8") as f:
        return f.read()


def version(text=None):
    """程式的版本（V11）：檔名、第一行、跑的時候印出來的都有，才不會用到舊的（使用者 2027-01-01「可以用version number表示 避免我複製錯」）。看不出來 → ""。"""
    m = re.search(r'(?m)^VERSION = "(\w+)"', program() if text is None else text)
    return m.group(1) if m else ""


def _num(x):
    """3e-4 → 300e-6；0.0125 → 0.0125；None → None（照使用者看得懂的寫法）。"""
    if x is None:
        return "None"
    x = float(x)
    if x and abs(x) <= 2e-3:
        for e in (-6, -9, -12):
            if abs(x) >= 0.999 * 10.0 ** e:
                return f"{x / 10.0 ** e:.6g}e{e}"
    return f"{x:.6g}"


def _mT(B):
    return f"{1e3 * B:.4g}"


def _span(f):
    """一個磁場 → 1.8；一段 → (-2.5, -0.5)；看 DO = 8 決定 → "auto"；沒有 → None。"""
    return "None" if f is None else '"auto"' if f == "auto" else f"({_mT(f[0])}, {_mT(f[1])})" if isinstance(f, (tuple, list)) else _mT(f)


def names(text):
    """「電流源, 電壓表, 磁場」在 notebook 裡的名稱 → 三個字；看不懂 → ValueError。"""
    got = [x.strip() for x in str(text or USUAL).replace("，", ",").split(",") if x.strip()]
    if len(got) != 3 or not all(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", x) for x in got):
        raise ValueError(f"notebook 裡的名稱要三個，用逗號分開：{USUAL}")
    return got


def sides(fields):
    """要量的磁場 → (正的, 負的, 放不下的)：一格一次量正、負各一邊；同一邊有好幾個 → 第一個，其他的寫在旁邊讓他之後換。"""
    mid = lambda f: 0.5 * (f[0] + f[1]) if isinstance(f, (tuple, list)) else f      # noqa: E731
    pos, neg = ([f for f in fields if (mid(f) >= 0) == side] for side in (True, False))
    return pos[0] if pos else None, neg[0] if neg else None, pos[1:], neg[1:]


def ends(spec):
    """會走到的每一個磁場（上限用）。"""
    return [b for f in spec["fields"] for b in (f if isinstance(f, (tuple, list)) else (f,))] + ([spec["from"]] if spec["from"] is not None else [])


def settings(spec, called=USUAL, T=None):
    """最上面的設定：名稱照 V7，一行一個，說明對齊。"""
    src, volt, field = names(called)
    plus, minus, more_p, more_m = sides(spec["fields"]) if spec["fields"] else ("auto", "auto", [], [])
    q = lambda t: json.dumps(t, ensure_ascii=False)      # noqa: E731
    later = lambda fs: f"；之後再換成 {'、'.join(_span(f) for f in fs)}" if fs else ""      # noqa: E731
    parts = [
        ("換樣品才改", [("CONTACTS", q(spec["label"] or "I+_, V+_, V-_, I-_"), "接點，寫進名稱"), ("I_MAX", _num(spec["top"]), "方波、IV 最大到多少 (A)：這個樣品能承受的"),
                    ("I_WASH", _num(spec["wash"]), "洗磁通掃到多少 (A)：要掃過更上面那一跳；None = 不洗"), ("B_FROM", _mT(spec["from"]) if spec["from"] is not None else "None", "每次都先走到這裡再走過去 (mT)，和你的 2D 一樣；None = 不先走"),
                    ("B_TOP", _mT(max((abs(b) for b in ends(spec)), default=0.0) * 1.05) if ends(spec) else "None", "磁場超過這個 (mT) 就不走" + ("" if ends(spec) else "；None = 不擋，最好填")), ("SRC, VOLT, FIELD", f"{q(src)}, {q(volt)}, {q(field)}", "電流源、電壓表、磁場在你 notebook 裡的名稱"),
                    ("DB", '""', "空白 = 你現在在用的資料庫，編號接著往下；要換就貼 .db 的完整路徑")]),
        ("換溫度才改", [("T_K", _num(T) if T is not None else "0.0", "溫度 (K)，寫進名稱" + ("" if T is not None else "：記得填")),
                    ("PLUS", _span(plus), "正的磁場 (mT)：\"auto\" = 看 DO = 8 掃出來的決定；(0.5, 2.5) = 在這一段裡找；一個數字 = 就量那裡；None = 不量" + later(more_p)), ("MINUS", _span(minus), "負的磁場" + later(more_m)),
                    ("SCAN", "(-3, 3, 0.2)", "DO = 8 掃場：從、到、一格 (mT)。想看整段就寫 (-15, 15, 0.2)"), ("SCAN_N", "3", "每個磁場 +I、-I 各掃幾次，取中位數（要平均的是 I_c，不是電壓）"),
                    ("SCAN_TOP", "None", "None = 跳上去就停（快，磁通也比較不會亂跑）；填數字 (A) = 每一條都掃到這麼大，看更上面那一跳"), ("SCAN_WASH", "True", "每個磁場先洗一次磁通；False = 不洗，跟著磁場走"), ("STEP", _mT(spec["find_step"]), "一段裡每幾 mT 找一個"), ("I_b", _num(spec["amp"]), "方波想用的電流 (A)：找到的範圍裡有它才用；None = 正中間")]),
        ("方波、IV", [("N_PLUS, N_MINUS", f"{spec['n_plus']}, {spec['n_minus']}", "+I 讀幾次、-I 讀幾次"), ("CYCLES", str(spec["cycles"]), "這樣交替幾輪"), ("HOLD", _num(spec["hold"]), "每一邊停幾秒；0 = 讀完就換"),
                    ("IVS", str(spec["ivs"]), "DO = 9 的時候，每個方波之後 IV 掃幾次；0 = 不掃"), ("REPEAT", "4", "DO = 5：正、負各掃幾次")]),
        ("只畫圖（DO = 6）", [("RUN", "None", "哪一筆（方波，或四筆 IV 裡的任何一筆）；None = 最後一次的"), ("SAVE", '""', "要另外存檔就寫檔名，例如 \"square_wave.pdf\"；平常的圖自動存在 jde_figures"), ("TITLE", '""', "圖上要寫的字；空白 = 溫度、磁場")]),
        ("通常不用動", [("SIMULATE", "False", "True = 模擬，不碰儀器"), ("SET_FIELD", "True", "True = 程式走磁場；False = 你自己設好，程式只檢查有沒有到"), ("WAIT", _num(spec["wait"]), "加電流後等多久才讀 (s)；用 lock-in 要大於時間常數的 5 倍"),
                    ("REST", _num(spec["rest"]), "每次換方向前，在 0 停多久 (s)"), ("IV_WAIT", _num(spec["iv_wait"]), "IV、洗磁通每一點等多久 (s)"), ("B_WAIT", _num(spec["b_wait"]), "磁場到了之後再等多久 (s)"),
                    ("V_TH", _num(spec["v_th"]), "電壓超過多少算有電阻 (V)；None = 自己看"), ("USE_LOCKIN, LOCKIN, I_AC", "False, \"meas_voltage_AC_L1\", 1e-6", "True = 同時記這個 lock-in 的電壓；I_AC = 交流電流 (A)")])]
    return "\n".join(f"# ── {title} ──\n" + "".join(f"{(k + ' = ' + v):<42} # {t}\n" for k, v, t in rows) for title, rows in parts)


def build(spec, called=USUAL, T=None):
    """整理好的 spec（square.check）→ .ipynb 的文字。「從多少開始試」「一格多少」不用寫：程式每個溫度自己先看一次。"""
    ver, text = version(), program().replace("from __future__ import annotations\n\n", "", 1).rstrip("\n")      # 貼在 exec 裡：那一行要在最前面才行，拿掉不影響
    if "'''" in text or text.endswith("\\"):
        raise ValueError("jde_square.py 裡不能有三個單引號")
    code = TOP + "\n" + settings(spec, called, T) + "\n# ─────────────── 以下不用改 ───────────────\nCODE = r'''\n" + text + "\n'''\n" + END
    cells = [{"cell_type": "markdown", "id": "c0", "metadata": {}, "source": GUIDE.replace("@VER@", ver).splitlines(True)},
             {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": code.replace("@VER@", ver).splitlines(True)}]
    return json.dumps({"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
                       "nbformat": 4, "nbformat_minor": 5}, ensure_ascii=False, indent=1)
