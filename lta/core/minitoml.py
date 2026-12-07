"""小型 TOML 讀取器：Python 3.9 / 3.10 沒有內建 tomllib、又沒裝 tomli 時用（量測電腦 qcodes 0.38.1 + Python 3.9）。

支援 settings.toml、jobs/*.toml 用到的語法：註解、[表格]、[[表格陣列]]、a.b = 1（點分隔的鍵）、
"字串"（含跳脫字元）、'字串'（不跳脫，Windows 路徑用）、三引號多行字串、整數、小數、true/false、
陣列（可以跨行、結尾逗號、中間有註解）、行內表格 {a = 1}。不支援日期時間（會當成錯誤）。
Python 3.11 以上用內建的 tomllib，這個檔案不會被用到。
"""
from __future__ import annotations

import re

_BARE = re.compile(r"[A-Za-z0-9_-]+")
_NUM = re.compile(r"[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|inf|nan|"
                  r"(?:\d[\d_]*)?(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?)")
_ESC = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


class TOMLDecodeError(ValueError):
    pass


class _P:
    def __init__(self, text):
        self.s = text.replace("\r\n", "\n")
        self.i = 0

    def err(self, msg):
        line = self.s.count("\n", 0, self.i) + 1
        raise TOMLDecodeError(f"{msg}（第 {line} 行）")

    def peek(self, n=1):
        return self.s[self.i:self.i + n]

    def ws(self, newlines=False):
        """跳過空白（newlines=True 連換行、註解一起跳過）。"""
        while self.i < len(self.s):
            c = self.s[self.i]
            if c in " \t":
                self.i += 1
            elif newlines and c == "\n":
                self.i += 1
            elif c == "#":
                j = self.s.find("\n", self.i)
                self.i = len(self.s) if j < 0 else (j if not newlines else j + 1)
            else:
                break

    def end_line(self):
        self.ws()
        if self.i < len(self.s) and self.s[self.i] != "\n":
            self.err(f"這一行多了「{self.s[self.i:self.i + 10].splitlines()[0]}」")
        self.i += 1

    # ---- 鍵 ----
    def key_part(self):
        c = self.peek()
        if c == '"':
            return self.basic_str()
        if c == "'":
            return self.literal_str()
        m = _BARE.match(self.s, self.i)
        if not m:
            self.err("這裡應該是名稱（鍵）")
        self.i = m.end()
        return m.group(0)

    def key(self):
        parts = [self.key_part()]
        self.ws()
        while self.peek() == ".":
            self.i += 1
            self.ws()
            parts.append(self.key_part())
            self.ws()
        return parts

    # ---- 字串 ----
    def basic_str(self):
        if self.peek(3) == '"""':
            return self.multi_basic()
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s) or self.s[self.i] == "\n":
                self.err("字串沒有結束（少了 \"）")
            c = self.s[self.i]
            if c == '"':
                self.i += 1
                return "".join(out)
            if c == "\\":
                out.append(self.escape())
                continue
            out.append(c)
            self.i += 1

    def escape(self):
        c = self.s[self.i + 1:self.i + 2]
        if c in _ESC:
            self.i += 2
            return _ESC[c]
        if c in ("u", "U"):
            n = 4 if c == "u" else 8
            h = self.s[self.i + 2:self.i + 2 + n]
            if len(h) != n or not re.fullmatch(r"[0-9A-Fa-f]+", h):
                self.err("\\u 後面要接十六進位")
            self.i += 2 + n
            return chr(int(h, 16))
        self.err(f"不認得的跳脫字元 \\{c}（Windows 路徑請改用單引號 '...'）")

    def multi_basic(self):
        self.i += 3
        if self.peek() == "\n":
            self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                self.err('多行字串沒有結束（少了 """）')
            if self.peek(3) == '"""':
                self.i += 3
                while self.peek() == '"':          # 結尾可以多一兩個引號
                    out.append('"')
                    self.i += 1
                return "".join(out)
            c = self.s[self.i]
            if c == "\\":
                nxt = self.s[self.i + 1:self.i + 2]
                if nxt in (" ", "\t", "\n"):           # 行尾反斜線：接到下一行，去掉空白
                    self.i += 1
                    while self.i < len(self.s) and self.s[self.i] in " \t\n":
                        self.i += 1
                    continue
                out.append(self.escape())
                continue
            out.append(c)
            self.i += 1

    def literal_str(self):
        if self.peek(3) == "'''":
            self.i += 3
            if self.peek() == "\n":
                self.i += 1
            j = self.s.find("'''", self.i)
            if j < 0:
                self.err("多行字串沒有結束（少了 '''）")
            while self.s[j + 3:j + 4] == "'":
                j += 1
            out, self.i = self.s[self.i:j], j + 3
            return out
        j = self.i + 1
        while j < len(self.s) and self.s[j] not in "'\n":
            j += 1
        if j >= len(self.s) or self.s[j] != "'":
            self.err("字串沒有結束（少了 '）")
        out, self.i = self.s[self.i + 1:j], j + 1
        return out

    # ---- 值 ----
    def value(self):
        c = self.peek()
        if c == '"':
            return self.basic_str()
        if c == "'":
            return self.literal_str()
        if c == "[":
            return self.array()
        if c == "{":
            return self.inline_table()
        for word, val in (("true", True), ("false", False)):
            if self.s.startswith(word, self.i) and not _BARE.match(self.s, self.i + len(word)):
                self.i += len(word)
                return val
        m = _NUM.match(self.s, self.i)
        tok = m.group(0) if m else ""
        if not tok or tok in "+-":
            self.err("看不懂這個值")
        nxt = self.s[m.end():m.end() + 1]
        if nxt and (nxt.isalnum() or nxt in ":-"):
            self.err("看不懂這個值（日期時間不支援）")
        self.i = m.end()
        t = tok.replace("_", "")
        low = t.lstrip("+-").lower()
        if low in ("inf", "nan"):
            return float(t)
        if low.startswith(("0x", "0o", "0b")):
            return int(t, 0)
        if any(ch in t for ch in ".eE"):
            return float(t)
        return int(t)

    def array(self):
        self.i += 1
        out = []
        while True:
            self.ws(newlines=True)
            if self.peek() == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws(newlines=True)
            if self.peek() == ",":
                self.i += 1
            elif self.peek() == "]":
                self.i += 1
                return out
            else:
                self.err("陣列裡少了逗號或 ]")

    def inline_table(self):
        self.i += 1
        out = {}
        self.ws()
        if self.peek() == "}":
            self.i += 1
            return out
        while True:
            self.ws()
            k = self.key()
            if self.peek() != "=":
                self.err("少了 =")
            self.i += 1
            self.ws()
            _set(out, k, self.value(), self)
            self.ws()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() == "}":
                self.i += 1
                return out
            else:
                self.err("行內表格少了逗號或 }")


def _set(table, parts, val, p):
    for k in parts[:-1]:
        table = table.setdefault(k, {})
        if not isinstance(table, dict):
            p.err(f"「{k}」已經是一個值，不能再當表格")
    if parts[-1] in table:
        p.err(f"「{'.'.join(parts)}」重複了")
    table[parts[-1]] = val


def _walk(root, parts, p):
    """走到 [a.b] 指到的表格（中間遇到表格陣列就用最後一個元素）。"""
    t = root
    for k in parts:
        nxt = t.setdefault(k, {})
        if isinstance(nxt, list):
            if not nxt or not isinstance(nxt[-1], dict):
                p.err(f"「{k}」不是表格")
            nxt = nxt[-1]
        elif not isinstance(nxt, dict):
            p.err(f"「{k}」已經是一個值，不能再當表格")
        t = nxt
    return t


def loads(text):
    p = _P(text)
    root = {}
    cur = root
    while True:
        p.ws(newlines=True)
        if p.i >= len(p.s):
            return root
        if p.peek(2) == "[[":
            p.i += 2
            p.ws()
            parts = p.key()
            if p.peek(2) != "]]":
                p.err("少了 ]]")
            p.i += 2
            parent = _walk(root, parts[:-1], p)
            arr = parent.setdefault(parts[-1], [])
            if not isinstance(arr, list):
                p.err(f"「{'.'.join(parts)}」已經是表格，不能再當表格陣列")
            arr.append({})
            cur = arr[-1]
            p.end_line()
        elif p.peek() == "[":
            p.i += 1
            p.ws()
            parts = p.key()
            if p.peek() != "]":
                p.err("少了 ]")
            p.i += 1
            cur = _walk(root, parts, p)
            p.end_line()
        else:
            k = p.key()
            if p.peek() != "=":
                p.err("少了 =")
            p.i += 1
            p.ws()
            _set(cur, k, p.value(), p)
            p.end_line()


def load(fp):
    data = fp.read()
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return loads(data)
