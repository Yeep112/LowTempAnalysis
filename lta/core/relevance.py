"""左邊的功能清單：選的這幾筆用得到哪些、用不到的為什麼用不到（v2.176.0，使用者 2026-12-27：「功能越來越多 有更聰明的整理方式嗎」）。

只看清單上本來就有的東西（掃描軸、通道、範圍、溫度、接點、選了幾筆），不讀資料，換一筆不到 1 ms。
拿不準就當作用得到：收錯會找不到功能，沒收只是多一張卡片。"""
from __future__ import annotations

from .measurement import is_field, is_gate
from .runfilter import sweep_side

TEMPS = {"轉折點追蹤": 3, "IV 轉折點 + Ic vs T": 3, "Ic vs T 擬合": 3}      # 要幾個不同的溫度才有意義


def _x(info):
    s = getattr(info, "setpoints", None) or []
    return str(s[-1]) if s else ""


def _is_temp(name):
    n = str(name).lower()
    return "temp" in n or n in ("t", "t_k") or n.startswith("t_") and not n.startswith("t_b")


def _sides(infos):
    """這幾筆的電流合起來掃了哪幾邊：{1}、{-1}、{1, -1}；不知道 → None。"""
    out = set()
    for i in infos:
        if getattr(i, "ranges", None) is None:
            return None
        s = sweep_side(i)
        out |= {s[1]} if s else {1, -1}
    return out


def _one_way(info):
    """掃描軸只往一個方向走一次；不知道 → None。"""
    r = (getattr(info, "ranges", None) or {}).get(_x(info))
    if not r or len(r) < 3 or not r[2]:
        return None
    return len(r[2]) <= 2


def repeated(infos):
    """同一個條件（溫度、磁場、閘極）最多有幾筆；一筆裡來回掃好幾次的照次數算（清單記得的折返點）。"""
    from .runfilter import field_settings, voltage_settings
    n = {}
    for i in infos:
        exp, T = getattr(i, "exp_name", ""), getattr(i, "T_K", None)
        r = (getattr(i, "ranges", None) or {}).get(_x(i))
        legs = max(1, (len(r[2]) - 1) // 2) if r and len(r) > 2 and r[2] else 1
        k = (None if T is None else float(f"{float(T):.2g}"), field_settings(exp), tuple(voltage_settings(exp)))
        n[k] = n.get(k, 0) + legs
    return max(n.values(), default=0)


def reason(a, infos):
    """這個功能為什麼現在用不到；用得到（或拿不準）→ ""。"""
    if not infos:
        return ""
    name, n = a.name, len(infos)
    if not all(a.accepts(i) for i in infos):
        return "這筆沒有 lock-in 的通道" if name.startswith("lock-in") else "要橫軸是第幾次讀數、同時記錄電流和電壓的量測" if name.startswith("±I 輪流切換") else "這種量測方式不能用"
    Ts = {round(float(i.T_K), 3) for i in infos if getattr(i, "T_K", None) is not None}
    for head, need in TEMPS.items():
        if name.startswith(head) and len(Ts) < need:
            return f"要選 {need} 個以上的溫度（現在 {len(Ts)} 個）"
    if a.category == "1D":
        x = _x(infos[0])
        if name.startswith("接面和 bulk"):                                   # v2.181.0：很多筆停在不同磁場的 IV 才用得到，平常收著
            from .runfilter import field_settings
            B = {(field_settings(getattr(i, "exp_name", "")) or ((None, 0.0),))[0][1] for i in infos}
            if len(B) < 5:
                return f"要選 5 個以上不同的磁場（現在 {len(B)} 個）"
        if name.startswith("重複量"):                                        # v2.182.0：正、負各量幾次才用得到，平常收著
            s = _sides(infos)
            if s is not None and len(s) < 2:
                return f"只有{'正' if s == {1} else '負'}電流：再選{'負' if s == {1} else '正'}電流的"
            if repeated(infos) < 4:
                return "要選同一個溫度、磁場重複量的（正、負電流各 2 次以上）"
        if name.startswith("上下掃") and all(_one_way(i) is True for i in infos):
            return "只往一個方向掃，沒有回程可以比"
        if name.startswith("降溫曲線") and x and not _is_temp(x) and (is_field(x, "") or is_gate(x, "") or x.startswith("appl")):
            return "橫軸不是溫度"
        if name.startswith("霍爾") and x and not is_field(x, "") and (is_gate(x, "") or x.startswith("appl") or _is_temp(x)):
            return "橫軸不是磁場"
        if name.startswith("TLM"):
            from .devices import wiring
            pins = {wiring(getattr(i, "exp_name", ""))[1] for i in infos}
            if len(pins) < 2:
                return "要選兩組以上不同的接點"
    elif n < 2:
        if name.startswith(("跨 run", "多筆 Ic(B)")):
            return "要選兩張以上"
        if name.startswith("磁場方向並排"):
            return "要選不同磁場方向的兩張以上"
    if name.startswith("正負對折"):
        s = _sides(infos)
        if s is not None and len(s) < 2:
            return f"只有{'正' if s == {1} else '負'}電流：再選一筆{'負' if s == {1} else '正'}電流的"
    if a.needs_sc and all(getattr(i, "_sc", None) == "no" for i in infos):
        return "這筆沒有看到超導轉變"
    return ""


def reasons(analyses, infos):
    """{功能名稱: 為什麼用不到}（用得到的不列）。"""
    out = {a.name: reason(a, infos) for a in analyses}
    return {k: v for k, v in out.items() if v}
