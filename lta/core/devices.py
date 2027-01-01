"""這個資料庫裡有幾個樣品（v2.166.0，使用者 2026-12-26：「同時會量好幾個樣品…到 400 多筆」）。

實驗描述寫著用到哪些接點（I+_1, V+_2, V-_3, I-_4；兩點是 I_20, V_46）。同一次降溫裡，一個接點只會接到一個樣品，
所以**有共用接點的量測算同一個樣品**：1-2-3-4 和 3-4-5-6 是同一個，11-12-13-14 是另一個。不用另外填什麼。
看不出接點的（描述沒寫）另外放一組。不用 Tk、不讀資料，只看描述。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from .runfilter import PIN_A, PIN_Z

_PIN = re.compile(PIN_A + r"([IV])[+-]?_(\d+)(?![\dA-Za-z]|\.\d)" + PIN_Z)      # V_0.1、I_1e-9 是數值，不是接點


@lru_cache(maxsize=8192)                                            # 同一個描述會問很多次（分樣品、找另一張、找每個溫度）
def wiring(name):
    """描述 → (接法的寫法, 用到的接點)。四點「I 1–4 · V 2–3」、兩點「1–4」；同一組接點正反接算同一種。看不出來 → ("", 空的)。"""
    got = {"I": [], "V": []}
    for kind, n in _PIN.findall(str(name or "")):
        if int(n) not in got[kind]:
            got[kind].append(int(n))
    i, v = sorted(got["I"]), sorted(got["V"])
    pins = frozenset(i + v)
    if len(pins) < 2:
        return "", frozenset()
    if len(i) >= 2 and len(v) >= 2:
        return f"I {i[0]}–{i[-1]} · V {v[0]}–{v[-1]}", pins
    return "–".join(str(p) for p in sorted(pins)), pins


_LEAD = re.compile(PIN_A + r"I([+-])_(\d+)(?!\d)" + PIN_Z)


@lru_cache(maxsize=8192)
def leads(name):
    """描述 → (I+ 接哪個接點, I− 接哪個)；沒有寫正負 → None。"""
    got = dict(_LEAD.findall(str(name or "")))
    return (int(got["+"]), int(got["-"])) if len(got) == 2 else None


def same_way(a, b, loose=False):
    """兩個描述是不是同一種接法：進出電流、量電壓的接點都一樣，電流也從同一頭進（v2.213.0：以前只看用到哪幾個接點，反著接、換接點的也當成同樣條件重掃拿去平均）。
    loose：有一個看不出接點的不擋。"""
    wa, wb = wiring(a), wiring(b)
    if loose and not (wa[1] and wb[1]):
        return True
    la, lb = leads(a), leads(b)
    return wa == wb and (la == lb or None in (la, lb))


def pins_text(pins):
    """{1, 2, 3, 4, 7} → 「1–4、7」。"""
    out, run = [], []
    for p in sorted(pins) + [None]:
        if run and (p is None or p != run[-1] + 1):
            out.append(str(run[0]) if len(run) == 1 else f"{run[0]}、{run[-1]}" if len(run) == 2 else f"{run[0]}–{run[-1]}")
            run = []
        if p is not None:
            run.append(p)
    return "、".join(out)


@dataclass
class Device:
    runs: list = field(default_factory=list)      # run 編號（照原本的順序）
    pins: set = field(default_factory=set)
    sets: dict = field(default_factory=dict)      # 接法 → [run 編號]

    @property
    def first(self):
        """最早的那一筆：拿來認這個樣品（新的 run 進來時不會變）。"""
        return min(self.runs)


def split(pairs):
    """[(run 編號, 描述)] → ([Device]（照最早的 run 排）, [看不出接點的 run])。"""
    root, where, loose = {}, [], []

    def find(p):
        while root[p] != p:
            root[p] = root[root[p]]
            p = root[p]
        return p
    for rid, name in pairs:
        text, pins = wiring(name)
        if not pins:
            loose.append(rid)
            continue
        first = None
        for p in pins:
            root.setdefault(p, p)
            if first is None:
                first = find(p)
            else:
                root[find(p)] = first
        where.append((rid, text, pins))
    out = {}
    for rid, text, pins in where:
        d = out.setdefault(find(next(iter(pins))), Device())
        d.runs.append(rid)
        d.pins |= pins
        d.sets.setdefault(text, []).append(rid)
    return sorted(out.values(), key=lambda d: d.first), loose


def letter(k):
    """0 → A、25 → Z、26 → AA。"""
    s = ""
    k += 1
    while k:
        k, r = divmod(k - 1, 26)
        s = chr(65 + r) + s
    return s
