"""方波的 notebook（v2.222.0；v2.223.0 起程式和 notebook 分開，使用者 2027-01-01「我希望整合一下code 之後會需要換溫度 換樣品」）。

存出來兩個檔，放在同一個資料夾：
  · jde_square.py：程式，整份照抄 notebook/jde_square.py（正本），平常不用打開。在和量測電腦一樣的 qcodes 0.38.1（Python 3.9）環境用模擬、假儀器試過；要改先在那個環境重跑一次、VERSION 加一號。
  · .ipynb：只有五格——① 樣品（換樣品才改）② 這次（換溫度才改）③ 一鍵量完 ④ 總表 ⑤ 單獨做一步。
真的儀器現在還鎖著（安全數值沒有填），量方波先用這一份；做法和控制台的方波（square.py）一樣。
這裡不執行那個程式、也不讀使用者的 notebook；儀器位址、實驗室的程式都不在裡面，只用他初始化之後的變數名稱（appl_current、meas_voltage_…、magnet_y）。
"""
from __future__ import annotations

import json
import os
import re

PROGRAM = "jde_square.py"
SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notebook", PROGRAM)      # 這個資料夾不是套件（裡面要 qcodes）：只當文字讀
USUAL = "appl_current, meas_voltage_K2, magnet_y.field"          # 實驗室 notebook 的寫法：電流源、電壓表、磁場


def program():
    """jde_square.py 的全文。"""
    with open(SOURCE, encoding="utf-8") as f:
        return f.read()


def version(text=None):
    """程式的版本（V9）：檔名、每一格第一行、跑的時候印出來的都有，才不會用到舊的（使用者 2027-01-01「可以用version number表示 避免我複製錯」）。看不出來 → ""。"""
    m = re.search(r'(?m)^VERSION = "(\w+)"', program() if text is None else text)
    return m.group(1) if m else ""


def _num(x):
    """3e-4 → 300e-6；0.0125 → 0.0125；None → None（照使用者看得懂的寫法）。"""
    if x is None:
        return "None"
    x = float(x)
    if x and abs(x) <= 1e-3:
        for e in (-6, -9, -12):
            if abs(x) >= 0.999 * 10.0 ** e:
                return f"{x / 10.0 ** e:.6g}e{e}"
    return f"{x:.6g}"


def _mT(B):
    return f"{1e3 * B:.4g}"


def _span(f):
    """一個磁場 → 1.8；一段 → (-2.5, -0.5)；沒有 → None。"""
    return "None" if f is None else f"({_mT(f[0])}, {_mT(f[1])})" if isinstance(f, (tuple, list)) else _mT(f)


def names(text):
    """「電流源, 電壓表, 磁場」在 notebook 裡的名稱 → 三個字；看不懂 → ValueError。"""
    got = [x.strip() for x in str(text or USUAL).replace("，", ",").split(",") if x.strip()]
    if len(got) != 3 or not all(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", x) for x in got):
        raise ValueError(f"notebook 裡的名稱要三個，用逗號分開：{USUAL}")
    return got


def rounds(fields):
    """要量的磁場 → [(正的, 負的)…]：jde.this 一次量正、負各一邊；同一邊有好幾個就分幾次。"""
    mid = lambda f: 0.5 * (f[0] + f[1]) if isinstance(f, (tuple, list)) else f      # noqa: E731
    pos, neg = ([f for f in fields if (mid(f) >= 0) == side] for side in (True, False))
    return [(pos[k] if k < len(pos) else None, neg[k] if k < len(neg) else None) for k in range(max(len(pos), len(neg)))]


def _args(rows, width):
    """一行一個參數，= 和說明對齊。"""
    return "".join("\n" if r is None else f"    {r[0]:<{width}} = {r[1] + ',':<16} # {r[2]}\n" for r in rows)


def _this(spec, T, plus, minus):
    """「② 這次」的內容。"""
    rows = [("T", _num(T) if T is not None else "0.0", "溫度 (K)，寫進名稱" + ("" if T is not None else "：記得填")),
            ("plus", _span(plus), "正的磁場 (mT)：一個數字 = 就量那裡；(0.5, 2.5) = 在這一段裡找；None = 不量"), ("minus", _span(minus), "負的磁場"),
            ("step", _mT(spec["find_step"]), "找的時候每幾 mT 一個"), ("I_b", _num(spec["amp"]), "方波想用的電流 (A)：找到的範圍裡有它才用；None = 正中間")]
    rows += [("V_th", _num(spec["v_th"]), "電壓超過多少算有電阻 (V)")] if spec["v_th"] else []
    rows += [None, ("n_plus", str(spec["n_plus"]), "方波：+I 讀幾次"), ("n_minus", str(spec["n_minus"]), "      -I 讀幾次"), ("cycles", str(spec["cycles"]), "      這樣交替幾輪"),
             ("hold", _num(spec["hold"]), "      每一邊停幾秒；0 = 讀完就換"), ("ivs", str(spec["ivs"]), "方波之後 IV 掃幾次（往外掃、往回走）；0 = 不掃")]
    return "jde.this(\n" + _args(rows, 7) + ")"


def build(spec, called=USUAL, T=None):
    """整理好的 spec（square.check）→ .ipynb 的文字。「從多少開始試」「一格多少」不用寫：程式每個溫度自己先看一次。"""
    (src, volt, field), ver, cells = names(called), version(), []
    head = f"# ━━━━━ {ver} ━━━━━ "

    def put(kind, text):
        cell = {"cell_type": kind, "id": f"c{len(cells)}", "metadata": {}, "source": text.rstrip("\n").splitlines(True)}
        cells.append(cell if kind == "markdown" else dict(cell, execution_count=None, outputs=[]))
    put("markdown", f"# JDE 方波量測　{ver}\n\n`{PROGRAM}` 要和這份 notebook 放在同一個資料夾。先跑你平常的初始化（開資料庫、儀器），再往下跑。\n\n"
                    "| 格 | 什麼時候改 |\n|---|---|\n| ① 樣品 | 換樣品 |\n| ② 這次 | 換溫度、磁場、方波的次數 |\n| ③ 一鍵量完 | 不用改：每個磁場做 找電流 → 方波 → IV |\n"
                    "| ④ 總表 | 不動儀器，隨時可以看 |\n| ⑤ 單獨做一步 | 需要的時候才用 |\n\n量完在 LowTempAnalysis：方波開「±I 輪流切換」，四筆 IV 一起選開「超導二極體的 IV」，好幾個溫度也可以一起選。")
    rows = [("src", src, "電流源、電壓表、磁場：你初始化裡的名稱"), ("volt", volt, ""), ("field", field, ""), ("contacts", json.dumps(spec["label"] or "I+_, V+_, V-_, I-_", ensure_ascii=False), ""),
            ("I_max", _num(spec["top"]), "方波、IV 最大到多少 (A)：這個樣品能承受的"), ("I_wash", _num(spec["wash"]), "洗磁通掃到多少 (A)：要掃過更上面那一跳；None = 不洗"),
            ("B_from", _mT(spec["from"]) if spec["from"] is not None else "None", "每次都先走到這裡再走過去 (mT)，和你的 2D 一樣；None = 不先走"), ("B_max", _mT(max(abs(b) for b in ends(spec)) * 1.05), "磁場超過這個 (mT) 就不走"),
            ("wait", _num(spec["wait"]), "加電流後等多久才讀 (s)；用 lock-in 要大於時間常數的 5 倍"), ("rest", _num(spec["rest"]), "每次換方向前，在 0 停多久 (s)"), ("iv_wait", _num(spec["iv_wait"]), "IV、洗磁通每一點等多久 (s)"),
            ("b_wait", _num(spec["b_wait"]), "磁場到了之後再等多久 (s)"), ("database", '""', "空白 = 你現在在用的資料庫，編號接著往下；要換就貼 .db 的完整路徑")]
    put("code", head + "①  樣品：換樣品才改\nimport importlib, jde_square as jde\nimportlib.reload(jde)\n"
        f'if jde.VERSION != "{ver}": raise RuntimeError(f"旁邊的 {PROGRAM} 是 {{jde.VERSION}}，這份 notebook 是 {ver}：把一起存出來的那個放進來")\n\n'
        "jde.sample(\n" + re.sub(r"(?m) +# $", "", _args(rows, 8)) + ")")
    many = rounds(spec["fields"])
    for k, (plus, minus) in enumerate(many, 1):
        more = f"（第 {k} / {len(many)} 次）" if len(many) > 1 else ""
        put("code", head + f"②  這次{more}：換溫度才改（溫度要先自己設好、等它穩定）\n" + _this(spec, T, plus, minus))
        put("code", head + f'③  一鍵量完{more}。會動磁場、加電流；按 ■ 中斷電流會回 0，已經量到的有存\njde.run()                            # 只量一邊：jde.run("+") 或 jde.run("-")')
    put("code", head + "④  總表：這個樣品量過的每個溫度（不動儀器）\njde.table()")
    put("code", head + "⑤  單獨做一步：把要用的那一行前面的 # 拿掉\n"
        "# jde.square(n_plus=100, n_minus=100, cycles=10)   # 同一個磁場、電流，換次數再量一次方波（不用重找）\n"
        "# jde.iv_loop()                                    # 同一個磁場再量一次 IV\n"
        '# jde.draw_square(None, save="square.pdf")         # 只畫圖：哪一筆方波；None = 最後一筆\n'
        '# jde.draw_iv(None, save="iv.pdf")                 # 只畫圖：哪四筆 IV，例如 [11, 12, 13, 14]；None = 最後一組')
    return json.dumps({"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
                       "nbformat": 4, "nbformat_minor": 5}, ensure_ascii=False, indent=1)


def ends(spec):
    """會走到的每一個磁場（上限用）。"""
    return [b for f in spec["fields"] for b in (f if isinstance(f, (tuple, list)) else (f,))] + ([spec["from"]] if spec["from"] is not None else [])


def save(path, text):
    """notebook 和程式一起存 → 旁邊舊的程式改名成什麼（不一樣才改名，不會蓋掉他改過的）；沒有舊的、一樣的 → ""。"""
    here, new, moved = os.path.join(os.path.dirname(os.path.abspath(path)), PROGRAM), program(), ""
    if os.path.isfile(here):
        with open(here, encoding="utf-8", errors="replace") as f:
            old = f.read()
        if old != new:
            stem, k = f"{PROGRAM[:-3]}_舊的{version(old)}", 1
            while os.path.exists(os.path.join(os.path.dirname(here), moved := f"{stem}{'' if k == 1 else f'_{k}'}.py")):
                k += 1
            os.replace(here, os.path.join(os.path.dirname(here), moved))
    for p, t in ((here, new), (path, text)):
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(t)
    return moved
