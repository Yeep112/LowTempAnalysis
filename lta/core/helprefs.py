"""說明文字對照實際介面。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

說明卡片、導覽、搜尋、狀態列訊息常寫「⚙ 設定 →「外觀」勾「離線模式」」這種路徑。介面改了、說明沒跟著改，
使用者就會找不到。自我測試打開設定視窗，收集每個分頁裡所有的字，用這裡的函式比對：
說明提到的分頁要存在、分頁後面「」括起來的選項 / 按鈕要真的在那個分頁裡。

  scan_sources(根資料夾, 副檔名)  → [(檔案:行, 那一行)]：原始碼裡含「⚙ 設定」的行
  find_refs(文字, 分頁名稱們)      → [(分頁, 選項或 None)]：「⚙ 設定 → 分頁（→ / 勾 / 的）「選項」」
                                     分頁照實際的名稱找（最長的先比，所以「AI 連線」這種有空白的也找得到）；
                                     沒有「→」的（「⚙ 設定 裡修改」）不算
  unknown_tab(文字, 分頁名稱們)    → 「⚙ 設定 →」後面不是任何一個分頁時，回傳後面那幾個字（給錯誤訊息）
  has_item(選項, 那個分頁所有的字)  → 選項在不在（忽略空白、「…」，開頭的圖示可有可無）
  check(來源們, 分頁→字們)          → 對不上的 [(檔案:行, 說明)]（空的 = 全部對得上）

依賴：只用標準函式庫（os、re）；能在 Python 3.9 跑。這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import os
import re

KEY = "⚙ 設定"
_ARROW = re.compile(r"⚙ ?設定\s*→\s*")
_JOIN = re.compile(r"^[」\s]*(?:→|勾選?|的|裡的|按|分頁)?[：:\s]*")


def scan_sources(root, exts=(".py",), skip=("selftest", "helprefs")):
    out = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith((".", "__"))]
        for n in sorted(fn):
            if not n.endswith(tuple(exts)) or any(s in n for s in skip):
                continue
            p = os.path.join(dp, n)
            try:
                with open(p, encoding="utf-8") as f:
                    for i, line in enumerate(f, 1):
                        if "設定" in line and "⚙" in line:
                            out.append((f"{os.path.relpath(p, root)}:{i}", line))
            except (OSError, UnicodeDecodeError):
                continue
    return out


def _norm(s):
    return re.sub(r"[\s…]|\.\.\.", "", str(s))


def _strip_icon(s):
    """開頭的圖示（⌫、⇪、✈、☁…）拿掉：說明可能寫或不寫圖示。"""
    s = str(s).strip()
    while s and not (s[0].isalnum() or "一" <= s[0] <= "鿿" or s[0] in "「（(\""):
        s = s[1:].lstrip()
    return s


def _after(text, tabs):
    """每一個「⚙ 設定 →」後面的字（連同它的位置）。"""
    for m in _ARROW.finditer(text):
        yield text[m.end():]


def _match_tab(rest, tabs):
    r = rest.lstrip("「")
    for t in sorted(tabs, key=len, reverse=True):
        if r.startswith(t):
            return t, r[len(t):]
    return None, rest


def find_refs(text, tabs):
    refs = []
    for rest in _after(text, tabs):
        tab, tail = _match_tab(rest, tabs)
        if tab is None:
            continue
        item = None
        m = _JOIN.match(tail)
        tail = tail[m.end():] if m else tail
        if tail.startswith("「"):
            end = tail.find("」")
            if end > 1:
                item = tail[1:end]
        refs.append((tab, item))
    return refs


def unknown_tab(text, tabs):
    bad = []
    for rest in _after(text, tabs):
        tab, _ = _match_tab(rest, tabs)
        if tab is None:
            word = re.split(r"[\s」，、。）)：:\"'→]", rest.lstrip("「"), maxsplit=1)[0]
            if word:
                bad.append(word[:20])
    return bad


def has_item(item, texts):
    want = _norm(_strip_icon(item))
    if not want:
        return True
    for t in texts:
        got = _norm(_strip_icon(t))
        if want in got or (got and got in want and len(got) >= 2):
            return True
    return False


def check(sources, texts_by_tab):
    """sources：[(哪裡, 文字)]；texts_by_tab：{分頁: [那個分頁裡所有的字]}。回傳對不上的 [(哪裡, 說明)]。"""
    tabs = list(texts_by_tab)
    bad = []
    for where, text in sources:
        for w in unknown_tab(text, tabs):
            bad.append((where, f"沒有「{w}」這個分頁（有：{'、'.join(tabs)}）"))
        for tab, item in find_refs(text, tabs):
            if item and not has_item(item, texts_by_tab.get(tab, ())):
                bad.append((where, f"「{tab}」分頁裡找不到「{item}」"))
    return bad
