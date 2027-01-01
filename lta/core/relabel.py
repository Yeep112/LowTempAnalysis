"""✎ 改標籤（v2.180.0，使用者 2026-12-28：「有時候標題會打錯 導致提取出來的溫度或磁場等等的標籤錯誤…讓我可以更改提取後的標籤 不修改到原始數據」）。

溫度、磁場、閘極、接點都是從實驗描述（T_2.4K、By_-2.5mT、BG_26=20V、I+_1…）讀出來的，描述打錯就全部跟著錯：
排序、圖例、標題、找同一組溫度、Ic vs T 的橫軸。所以改的是「軟體讀到的那一份描述」，在讀資料庫那一層（core/db.QDB）就換掉，
全部的分析、批次、Notebook 一起生效；**原始的 .db 一個字都不改**，隨時可以回到描述原本寫的。

存的地方：<.db 資料夾>/01 Figure/gui/title_fixes.json：{db 檔名: {"GUID 或 run:編號": {"desc": 改過的, "raw": 資料庫寫的}}}。
資料庫那邊的描述如果後來變了（raw 對不上），這一筆改過的就不套用。純 Python，沒有 Tk。"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from .runfilter import PIN_A, PIN_Z, _FSCALE, _FSET, _NUM, field_settings, field_text, voltage_settings

FIELDS = ("T", "B", "gate", "pins")
NAMES = {"T": "溫度", "B": "磁場", "gate": "閘極", "pins": "接點", "desc": "整段描述"}
HINTS = {"T": "2.4 K、300 mK", "B": "By -2.5 mT；空白 = 沒加磁場", "gate": "BG=20, TG=-15（V）", "pins": "I+_1, V+_2, V-_3, I-_4；或 1-2-3-4"}

_T = re.compile(r"T_([0-9]*\.?[0-9]+)\s*(mK|K)", re.I)                              # 和 db._RE_T 一樣：軟體讀得到的寫法
_T_ODD = re.compile(r"(?<![A-Za-z0-9])T\s*[_=]?\s*[0-9][0-9.,pP ]*\s*(?:mK|K)?(?=\s*(?:,|$|_I[+-]))", re.I)      # 打錯的：T_2,4K、T=2.4K、T2p4K
_PIN = re.compile(PIN_A + r"[IV][+-]?_\d+(?![\dA-Za-z]|\.\d)" + PIN_Z)
_SWEEP = re.compile(r"_I[+-]_I[+-]\s*$")
_VTOK = re.compile(rf"(?<![A-Za-z0-9])(([A-Za-z][A-Za-z0-9]*?)(?:_\d+)?)\s*=\s*({_NUM})\s*(mV|V)(?![A-Za-z])")
_UNITS = {u.lower(): u for u in ("T", "mT", "kG", "G", "Oe")}


class Wrong(ValueError):
    """填的看不懂：訊息直接給使用者看。"""


def _g(v):
    return f"{v:.10g}"


def _ascii(text):
    return str(text or "").replace("−", "-").replace("＝", "=").replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",").strip()


# ---------------------------------------------------------------- 描述 → 每一樣現在是多少
def read(desc):
    """描述裡讀得到的：{"T": "2.4 K", "B": "By -2.5 mT", "gate": "BG=20, TG=-15", "pins": "I+_1, V+_2, V-_3, I-_4"}；沒有 = ""。"""
    desc = str(desc or "")
    m = _T.search(desc)
    return {"T": f"{_g(float(m[1]))} {'mK' if m[2].lower() == 'mk' else 'K'}" if m else "",
            "B": field_text(desc).replace("−", "-"),
            "gate": ", ".join(f"{k}={_g(v)}" for k, v in voltage_settings(desc)),
            "pins": ", ".join(_PIN.findall(desc))}


# ---------------------------------------------------------------- 使用者填的 → 數值
def parse_T(text):
    """「2.4」「2.4 K」「300mK」→ "2.4K"；空白 → ""。"""
    t = _ascii(text)
    if not t:
        return ""
    m = re.fullmatch(r"(?:T\s*[_=]?\s*)?([0-9]*\.?[0-9]+)\s*(mK|K)?", t, re.I)
    if not m or not float(m[1]) > 0:
        raise Wrong(f"溫度「{text}」看不懂：寫成 2.4 K 或 300 mK")
    return f"{_g(float(m[1]))}{'mK' if (m[2] or '').lower() == 'mk' else 'K'}"


def parse_B(text, now=()):
    """「By -2.5 mT」「-2.5」（單位、方向照原本的 now）→ [("y", -2.5, "mT")]；空白、0 → []。"""
    t, out = _ascii(text), []
    for k, part in enumerate(p.strip() for p in t.split(",")):
        if not part:
            continue
        m = re.fullmatch(rf"(?:B_?([xyzXYZ]?)\s*[_=:]?\s*)?({_NUM})\s*(mT|uT|μT|µT|kG|G|Oe|T)?", part, re.I)
        if not m:
            raise Wrong(f"磁場「{part}」看不懂：寫成 By -2.5 mT")
        was = now[k] if k < len(now) else None
        v, unit = float(m[2]), m[3]
        if unit is None:
            if v == 0 and not was:
                continue
            if was is None:
                raise Wrong(f"磁場「{part}」沒有單位：寫成 By {part} mT（或 T）")
            unit = was[3]
        unit = _UNITS.get(unit.lower(), "μT")
        ax = (m[1] or "").lower() or (was[0] if was and m[1] is None else "")
        out.append((ax, v, unit))
    return out


def parse_gate(text, now=()):
    """「BG=20, TG=-15」（V；可以寫 mV）、只有一個閘極時可以只寫數字 → [("BG", 20.0)]；空白 → []。"""
    out = []
    for part in (p.strip() for p in _ascii(text).split(",")):
        if not part:
            continue
        m = re.fullmatch(rf"(?:([A-Za-z][A-Za-z0-9]*?)(?:_\d+)?\s*[=:]\s*)?({_NUM})\s*(mV|V)?", part, re.I)
        if not m:
            raise Wrong(f"閘極「{part}」看不懂：寫成 BG=20（單位 V）")
        key = m[1]
        if key is None:
            if len(now) != 1:
                raise Wrong(f"閘極「{part}」是哪一個：寫成 BG={part}")
            key = now[0][0]
        key = next((k for k, _v in now if k.lower() == key.lower()), key)
        if any(k == key for k, _v in out):
            raise Wrong(f"閘極 {key} 寫了兩次：寫成 {key}=20, TG=-15")
        out.append((key, float(m[2]) * (1e-3 if (m[3] or "").lower() == "mv" else 1.0)))
    return out


def parse_pins(text):
    """「I+_1, V+_2, V-_3, I-_4」照寫；「1-2-3-4」= I+、V+、V−、I− 依序；「20-46」= 兩點 I、V。空白 → []。"""
    t = _ascii(text)
    if not t:
        return []
    got = _PIN.findall(t)
    if got and not re.sub(r"[,\s]", "", _PIN.sub("", t)):
        return got
    nums = re.fullmatch(r"\d+(?:\s*[-–—,\s]\s*\d+)+", t)
    nums = re.findall(r"\d+", t) if nums else []
    if len(nums) == 4:
        return [f"{a}_{n}" for a, n in zip(("I+", "V+", "V-", "I-"), nums)]
    if len(nums) == 2:
        return [f"I_{nums[0]}", f"V_{nums[1]}"]
    raise Wrong(f"接點「{text}」看不懂：寫成 I+_1, V+_2, V-_3, I-_4，或 1-2-3-4（依序是 I+、V+、V−、I−）")


# ---------------------------------------------------------------- 換掉描述裡的那一段
def _tidy(desc):
    """拿掉一段之後多出來的逗號、空白。"""
    d = re.sub(r"\s*,(?:\s*,)+", ",", desc)
    d = re.sub(r",\s*(?=_I[+-]_I[+-]\s*$)", "", d)
    return re.sub(r"^\s*,\s*|\s*,\s*$", "", d).strip()


def _insert(desc, token, after=()):
    """描述裡本來沒有的：接在 after（依序找得到的第一個）後面，都沒有就放最後（掃描方向 _I-_I+ 的前面）。"""
    for pat in after:
        found = list(pat.finditer(desc))
        if found:
            k = found[-1].end()
            return f"{desc[:k]}, {token}{desc[k:]}"
    m = _SWEEP.search(desc)
    k = m.start() if m else len(desc.rstrip())
    head = desc[:k]
    return f"{head}{', ' if head else ''}{token}{desc[k:]}"


def _swap(desc, spans, words):
    """spans（由前往後）換成 words：一樣多就一個換一個；不一樣多 → 全部放在第一個的位置。"""
    if len(spans) != len(words):
        words = [", ".join(words)] + [""] * (len(spans) - 1)
    for (a, b), w in reversed(list(zip(spans, words))):
        desc = desc[:a] + w + desc[b:]
    return _tidy(desc)


def _put_T(desc, text):
    tok = parse_T(text)
    m = _T.search(desc) or _T_ODD.search(desc)
    if m:
        return _swap(desc, [m.span()], [f"T_{tok}" if tok else ""])
    return _insert(desc, f"T_{tok}", (_PIN,)) if tok else desc


def _put_B(desc, text):
    flat = desc.replace("−", "-")                     # 一個字換一個字：位置不變
    spans, now = [m.span() for m in _FSET.finditer(flat)], field_settings(desc)
    want = parse_B(text, now)
    if [(a, round(v * _FSCALE[u], 12)) for a, v, u in want] == [(a, round(t, 12)) for a, t, _v, _u in now]:
        return desc                                   # 沒有改：原本的寫法照舊
    words = [f"B{a}_{_g(v)}{u}" for a, v, u in want]
    if spans:
        return _swap(desc, spans, words)
    return _insert(desc, ", ".join(words), (_T, _PIN)) if words else desc


def _put_gate(desc, text):
    ms, now = list(_VTOK.finditer(desc)), voltage_settings(desc)
    want = parse_gate(text, now)
    if want == now:
        return desc
    full = {m[2]: m[1] for m in ms}                   # BG → BG_26（描述裡連接點編號一起寫的）
    words = [f"{full.get(k, k)}={_g(v)}V" for k, v in want]
    if ms:
        return _swap(desc, [m.span() for m in ms], words)
    return _insert(desc, ", ".join(words), (_T, _PIN)) if words else desc


def _put_pins(desc, text):
    ms, want = list(_PIN.finditer(desc)), parse_pins(text)
    if [m[0] for m in ms] == want:
        return desc
    if ms:
        return re.sub(r"_(?=,|$)", "", _swap(desc, [m.span() for m in ms], want), count=0 if want else 1)
    if not want:
        return desc
    head, sep, rest = desc.partition(",")
    return f"{head}_{', '.join(want)}{sep}{rest}" if re.fullmatch(r"\w+", head.strip() or "-") else _insert(desc, ", ".join(want))


_PUT = {"T": _put_T, "B": _put_B, "gate": _put_gate, "pins": _put_pins}


def write(desc, changes):
    """描述換上新的標籤：changes = {"T": "2.4 K", "B": …}（只寫要改的；空白 = 拿掉那一樣）→ 新的描述。
    寫完再讀一次，讀回來不是填的那個就不改（Wrong）：不會留下「以為改了、軟體讀到別的」。"""
    new = str(desc or "")
    for k in FIELDS:
        if k in changes:
            new = _PUT[k](new, changes[k])
    got = read(new)
    for k in FIELDS:
        if k in changes and not same(k, got[k], changes[k], read(desc)):
            raise Wrong(f"{NAMES[k]}「{changes[k]}」寫不進這一段描述，請直接改整段描述")
    return new


def same(key, a, b, now=None):
    """兩種寫法是不是同一個值（2400 mK = 2.4 K）。now：原本的，沒寫單位、方向時照它。"""
    def val(x):
        if key == "T":
            t = parse_T(x)
            return "" if not t else round(float(t[:-2]) / 1000 if t.endswith("mK") else float(t[:-1]), 12)
        if key == "B":
            return [(ax, round(v * _FSCALE[u], 12)) for ax, v, u in parse_B(x, field_settings(_as_desc(now, "B")))]
        if key == "gate":
            return [(k, round(v, 12)) for k, v in parse_gate(x, voltage_settings(_as_desc(now, "gate")))]
        return parse_pins(x)
    return val(a) == val(b)


def _as_desc(now, key):
    t = (now or {}).get(key, "")
    return ", ".join(f"{p.strip()}V" for p in t.split(",") if p.strip()) if key == "gate" else t


@lru_cache(maxsize=2048)
def changed(new, raw):
    """改過的那一份和資料庫寫的，哪幾樣不一樣：("T", "B")。清單每一列都會問。"""
    a, b = read(raw), read(new)
    return tuple(k for k in FIELDS if a[k] != b[k] and not same(k, a[k], b[k], a))


def differs(new, raw):
    """改了哪幾樣，給人看的：「溫度 24 K → 2.4 K、磁場 沒寫 → By −2.5 mT」；只改了別的字 → 「描述的字」；沒改 → ""。"""
    a, b = read(raw), read(new)
    say = lambda t: (t or "沒寫").replace("-", "−") if t and "_" not in t else t or "沒寫"      # noqa: E731
    out = [f"{NAMES[k]} {say(a[k])} → {say(b[k])}" for k in changed(new, raw)]
    return "、".join(out) or ("描述的字" if new != raw else "")


def note(infos, most=3):
    """文字結果那一行：「標籤改過（資料庫沒動）：run 53 溫度 24 K → 2.4 K」；都沒改過 → ""。"""
    got = [f"run {i.run_id} {differs(i.exp_name, i.raw_name)}" for i in infos if getattr(i, "raw_name", "")]
    more = f"…（共 {len(got)} 筆）" if len(got) > most else ""
    return "✎ 標籤改過（資料庫沒動）：" + "；".join(got[:most]) + more if got else ""


# ---------------------------------------------------------------- 存、讀
def path_for(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(str(db_path))), "01 Figure", "gui", "title_fixes.json")


def key_of(run_id, guid):
    return str(guid) if guid else f"run:{int(run_id)}"


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load(db_path):
    """這個資料庫改過的：{GUID 或 run:編號: {"desc", "raw"}}；檔案壞了、看不懂的那幾筆當作沒改過。"""
    got = _read(path_for(db_path)).get(os.path.basename(str(db_path)))
    return {str(k): {"desc": v["desc"], "raw": v["raw"]} for k, v in (got if isinstance(got, dict) else {}).items()
            if isinstance(v, dict) and isinstance(v.get("desc"), str) and isinstance(v.get("raw"), str) and v["desc"] != v["raw"]}


def save(db_path, fixes):
    """先寫到暫存檔再換過去：寫到一半當掉，原本的還在。存不了 → OSError（叫的人告訴使用者）。"""
    p = path_for(db_path)
    d = _read(p)
    if fixes:
        d[os.path.basename(str(db_path))] = fixes
    else:
        d.pop(os.path.basename(str(db_path)), None)
    if not d and not os.path.exists(p):
        return p
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)
    return p
