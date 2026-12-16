"""找功能的引擎（yeep-core 1.8.0，使用者 2026-12-17「方便使用者找到想找的功能」）。內容（有哪些功能、在哪裡）由各軟體自己給。

做什麼
  variants(字, 同義字)                 打的字 → 一組可以互相代替的字（「臨界電流」也算「Ic」）
  near_in(字, 文字)                    打錯一個字也算（中文：同長度的一段只差一個字；英文：一個字母的增刪改），3 個字以上才容錯
  score(查詢, 欄位們, 權重, 同義字)     每個字（或同義字）都要出現才算；標題 3、在哪裡 2、說明 1（可以自己給權重）；0 = 沒找到
  search(項目, 查詢, fields, …)        排好的結果；先找完全有的，太少（< 3）才用容錯再找一次；用過的次數加分
  nearest(項目, 查詢, fields, k=3)      找不到時：對到最多個字的幾個（「最接近的」）
  keys_of(文字)                         說明裡的快捷鍵（「Ctrl+S」「F1」）
  UseLog(路徑)                          用了幾次、最後一次什麼時候（只存在這台電腦；最多 MAX 個，超過丟最少用的）
     .add(key) .count(key) .top(k, prefix) .recent(k, prefix) .rows() .save()
  MissLog(路徑)                         找不到的字（最近 200 個，同一個字合併計數）：之後補同義字、說明；.remove(字)
  load_synonyms(路徑) / add_synonym(路徑, 字, 意思和哪個字一樣)   使用者自己加的同義字（json）

怎麼用
  items = [(標題, 在哪裡, 說明, …), …]
  res = search(items, "臨界電留", fields=lambda e: e[:3], synonyms=MY_SYN, uses=lambda e: log.count(key_of(e)))

依賴：只有標準函式庫；Python 3.9 可以跑。
"""
from __future__ import annotations

import json
import os
import re
import time

BASE_SYNONYMS = (
    ("匯出", "輸出", "export", "存成", "另存"),
    ("存", "儲存", "save"),
    ("刪除", "刪掉", "移除", "拿掉", "delete"),
    ("打開", "開啟", "讀", "載入", "匯入", "open", "import"),
    ("復原", "還原", "undo"),
    ("設定", "選項", "偏好", "settings"),
    ("找", "搜尋", "尋找", "search", "find"),
    ("快捷鍵", "熱鍵", "hotkey", "shortcut"),
    ("說明", "教學", "help"),
    ("複製", "copy", "剪貼簿"),
    ("放大", "縮放", "zoom"),
)
WEIGHTS = (3.0, 2.0, 1.0)

_ASCII_WORD = re.compile(r"[a-z0-9_]+")
_LEAD = re.compile(r"^[^\w（(]+")
_KEY_RE = re.compile(r"(?<![A-Za-z])((?:Ctrl|Alt|Shift|Cmd)(?:\s*\+\s*(?:Ctrl|Alt|Shift|Cmd))*\s*\+\s*"
                     r"(?:F\d{1,2}|[A-Za-z0-9]|Enter|Tab|Space|Delete|Del|Esc|←|→|↑|↓|[=+\-\[\]/,.])"
                     r"|F\d{1,2})(?![A-Za-z0-9])")


def variants(token, synonyms=()):
    """打的一個字 → 可以互相代替的一組字（小寫）。同義字的任一組含這個字（或這個字含那一組的字）就整組都算。"""
    t = str(token).lower()
    out = {t}
    for grp in tuple(BASE_SYNONYMS) + tuple(synonyms or ()):
        low = [str(g).lower() for g in grp]
        if t in low or any(len(g) >= 2 and g in t for g in low if not g.isascii()) \
                or any(len(g) >= 3 and g == t for g in low):
            out.update(low)
    return out


def _edit1(a, b):
    """a、b 只差一個字母（增、刪、改）。"""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(x != y for x, y in zip(a, b)) == 1
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def near_in(token, hay):
    """打錯一個字也算：token 3 個字以上。中文：hay 裡同長度的一段只差一個字；英文：某個字只差一個字母（4 個字母以上）。"""
    t = str(token).lower()
    h = str(hay).lower()
    if t in h:
        return True
    if len(t) < 3:
        return False
    if t.isascii():
        if len(t) < 4:
            return False
        return any(_edit1(t, w) for w in _ASCII_WORD.findall(h) if abs(len(w) - len(t)) <= 1)
    n = len(t)
    for i in range(0, max(len(h) - n + 1, 0)):
        seg = h[i:i + n]
        if seg[0] != t[0] and seg[-1] != t[-1]:
            continue                                     # 頭尾都不一樣：一定差兩個以上
        if sum(x != y for x, y in zip(seg, t)) <= 1:
            return True
    return False


def score(query, fields, weights=WEIGHTS, synonyms=(), fuzzy=False):
    """每個字（或它的同義字、容錯時差一個字的）都要出現在某一欄；分數 = 出現的那一欄的權重加起來（取最高的那欄）。0 = 沒找到。"""
    q = [t for t in str(query or "").lower().split() if t]
    if not q:
        return 1.0
    low = [str(f or "").lower() for f in fields]
    total = 0.0
    for t in q:
        vs = variants(t, synonyms)
        best = 0.0
        for k, f in enumerate(low):
            w = weights[k] if k < len(weights) else 1.0
            if any(v in f for v in vs):
                best = max(best, w)
            elif fuzzy and best < w * 0.5 and near_in(t, f):
                best = max(best, w * 0.5)
        if best <= 0:
            return 0.0
        total += best
    if low:                                              # 標題（去掉開頭的圖示）就是打的字（或同義字）開頭：加分
        head = _LEAD.sub("", low[0])
        if any(head.startswith(v) for v in variants(q[0], synonyms)):
            total += 2.0
    return total


def search(items, query, fields=lambda e: e[:3], weights=WEIGHTS, synonyms=(), uses=None, limit=80):
    """排好的結果：先找完全有的（含同義字）；少於 3 個再用容錯（打錯一個字）再找一次。uses(項目) → 用過幾次（加分）。"""
    q = str(query or "").strip()
    if not q:
        return list(items[:limit])

    def run(fuzzy):
        out = []
        for i, e in enumerate(items):
            sc = score(q, fields(e), weights, synonyms, fuzzy)
            if sc <= 0:
                continue
            if uses is not None:
                try:
                    n = int(uses(e) or 0)
                except Exception:
                    n = 0
                sc += min(3.0, (n ** 0.5) / 2)
            out.append((-sc, i, e))
        out.sort(key=lambda x: (x[0], x[1]))
        return [e for _s, _i, e in out]
    res = run(False)
    if len(res) < 3:
        more = [e for e in run(True) if not any(e is r for r in res)]
        res += more
    return res[:limit]


def nearest(items, query, fields=lambda e: e[:3], synonyms=(), k=3):
    """找不到時：對到最多個字的 k 個（一個字都對不到就容錯再看）；沒有 → []。"""
    q = [t for t in str(query or "").lower().split() if t]
    if not q:
        return []
    scored = []
    for i, e in enumerate(items):
        low = " ".join(str(f or "") for f in fields(e)).lower()
        hit = 0.0
        for t in q:
            vs = variants(t, synonyms)
            if any(v in low for v in vs):
                hit += 1.0
            elif near_in(t, low):
                hit += 0.6
            elif len(t) >= 2 and any(t[j:j + 2] in low for j in range(len(t) - 1)):
                hit += 0.3                                  # 至少有兩個字連在一起對得到
        if hit > 0:
            scored.append((-hit, i, e))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [e for _h, _i, e in scored[:k]]


def keys_of(text):
    """說明裡的快捷鍵 → 「Ctrl+S / F1」（最多兩個）；沒有 → ""。"""
    out = []
    for m in _KEY_RE.finditer(str(text or "")):
        k = re.sub(r"\s*\+\s*", "+", m.group(1))
        if k not in out:
            out.append(k)
    return " / ".join(out[:2])


# ---------------------------------------------------------------------------------------------- 用了幾次
def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


class UseLog:
    """用了幾次（key 自己定，例如 "feature:曲線"、"action:save"、"param:平滑"）。只存在這台電腦。"""
    MAX = 2000

    def __init__(self, path=None, clock=time.time):
        self.path = path
        self.clock = clock
        d = _read_json(path) if path else {}
        self.n = {str(k): int(v) for k, v in (d.get("n") or {}).items() if isinstance(v, (int, float))}
        self.t = {str(k): float(v) for k, v in (d.get("t") or {}).items() if isinstance(v, (int, float))}
        self.dirty = False

    def add(self, key, save=False):
        if not key:
            return 0
        k = str(key)
        self.n[k] = self.n.get(k, 0) + 1
        self.t[k] = float(self.clock())
        if len(self.n) > self.MAX:
            for kk, _v in sorted(self.n.items(), key=lambda kv: (kv[1], self.t.get(kv[0], 0)))[:len(self.n) - self.MAX]:
                self.n.pop(kk, None)
                self.t.pop(kk, None)
        self.dirty = True
        if save:
            self.save()
        return self.n[k]

    def count(self, key):
        return int(self.n.get(str(key), 0))

    def last(self, key):
        return self.t.get(str(key))

    def top(self, k=10, prefix=None):
        """用最多的 k 個 key（一樣多的比最近）；prefix 只看某一種。"""
        ks = [x for x in self.n if prefix is None or x.startswith(prefix)]
        ks.sort(key=lambda x: (-self.n[x], -self.t.get(x, 0)))
        return ks[:k]

    def recent(self, k=10, prefix=None):
        ks = [x for x in self.t if (prefix is None or x.startswith(prefix)) and x in self.n]
        ks.sort(key=lambda x: -self.t[x])
        return ks[:k]

    def rows(self):
        """[(key, 次數, 最後一次 time.time())]，用最多的在前面（匯出 CSV 用）。"""
        return [(k, self.n[k], self.t.get(k)) for k in self.top(len(self.n))]

    def save(self):
        if not self.path or not self.dirty:
            return False
        ok = _write_json(self.path, {"n": self.n, "t": self.t})
        if ok:
            self.dirty = False
        return ok


class MissLog:
    """找不到的字：最近 MAX 個（同一個字合併、記次數），之後補同義字或說明。"""
    MAX = 200

    def __init__(self, path=None, clock=time.time):
        self.path = path
        self.clock = clock
        d = _read_json(path) if path else {}
        self.items = [x for x in (d.get("items") or []) if isinstance(x, dict) and x.get("q")]

    def add(self, query, save=True):
        q = " ".join(str(query or "").split())
        if len(q) < 2:
            return None
        hit = next((x for x in self.items if x["q"] == q), None)
        if hit is None:
            hit = {"q": q, "n": 0}
            self.items.append(hit)
        hit["n"] = int(hit.get("n", 0)) + 1
        hit["t"] = float(self.clock())
        self.items.sort(key=lambda x: -x.get("t", 0))
        del self.items[self.MAX:]
        if save and self.path:
            _write_json(self.path, {"items": self.items})
        return hit

    def list(self):
        return list(self.items)

    def remove(self, query, save=True):
        """拿掉一個（已經處理了：加成同義字、或不用管）。回傳有沒有拿掉。"""
        q = " ".join(str(query or "").split())
        n = len(self.items)
        self.items = [x for x in self.items if x.get("q") != q]
        if save and self.path and len(self.items) != n:
            _write_json(self.path, {"items": self.items})
        return len(self.items) != n


# ---------------------------------------------------------------------------------------------- 自己加的同義字
def load_synonyms(path):
    """使用者自己加的同義字（json：{"groups": [[字, 字…], …]}）→ tuple of tuple；讀不到 → ()。"""
    d = _read_json(path) if path else {}
    out = []
    for g in d.get("groups") or []:
        if isinstance(g, list):
            words = [str(w).strip() for w in g if str(w).strip()]
            if len(words) >= 2:
                out.append(tuple(words))
    return tuple(out)


def add_synonym(path, word, means):
    """「word」的意思和「means」一樣：加進 means 所在的那一組（沒有就新開一組）。回傳新的那一組。"""
    word, means = str(word or "").strip(), str(means or "").strip()
    if not word or not means or word == means:
        return None
    groups = [list(g) for g in load_synonyms(path)]
    hit = next((g for g in groups if means in g or word in g), None)
    if hit is None:
        hit = [means]
        groups.append(hit)
    for w in (means, word):
        if w not in hit:
            hit.append(w)
    _write_json(path, {"groups": groups})
    return tuple(hit)
