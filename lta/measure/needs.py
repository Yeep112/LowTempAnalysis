"""還缺什麼（v0.2.0）：真實儀器模式之前要準備的每一項，現在的狀態、去量測電腦的哪裡找、怎麼給。

狀態：ok（好了）、auto（程式自己找到了，請看一眼對不對）、todo（要你做）、wait（要先做別項）。
不用 Tk，控制台的「📋 還缺什麼」視窗、`python -m lta measure check` 的報告、自我測試都用這裡的清單。
"""
from __future__ import annotations

from . import config as C
from . import fridgelog as FL
from . import ranges as R

OK, AUTO, TODO, WAIT = "ok", "auto", "todo", "wait"
MARK = {OK: "✓", AUTO: "✓？", TODO: "✗", WAIT: "…"}


def _item(key, title, state, detail, where):
    return {"key": key, "title": title, "state": state, "detail": detail, "where": where}


def _kinds(cfg):
    out = {}
    for name, o in (cfg.get("outputs") or {}).items():
        out.setdefault(o.get("kind"), []).append((name, o))
    return out


def _limits_state(outs):
    """某一類輸出（閘極、電流、磁場）的上限和速率填了沒。"""
    if not outs:
        return WAIT, "還沒有這一類的輸出（先做「輸出接法」）"
    miss = []
    for name, o in outs:
        for key, lab in (("max_abs", "上限"), ("rate", "速率")):
            try:
                ok = float(o.get(key)) > 0
            except (TypeError, ValueError):
                ok = False
            if not ok:
                miss.append(f"{name} 的{lab}")
    if miss:
        return TODO, "還沒填：" + "、".join(miss)
    return OK, "、".join(f"{n} ±{o['max_abs']:g} {o.get('unit', '')}、{o['rate']:g} {o.get('unit', '')}/s" for n, o in outs)


def _ref(rep):
    nbs = (rep or {}).get("notebooks") or []
    return (nbs[0].get("reference") if nbs else None) or {}


def items(cfg, authorized, rep=None):
    """完整清單（依照要做的順序）。rep：envcheck.collect() 的結果（沒有就是還沒掃描）。"""
    out = []
    scanned = rep is not None
    env = (rep or {}).get("env") or {}
    pk = env.get("packages") or {}
    ref = _ref(rep)

    # 1. 量測電腦的 Python／qcodes
    if not scanned:
        st, det = WAIT, "還沒掃描（按「🔍 掃描這台電腦」）"
    elif pk.get("qcodes"):
        st = AUTO
        det = (f"Python {env.get('python')}、qcodes {pk.get('qcodes')}、qcodes_contrib_drivers "
               f"{pk.get('qcodes_contrib_drivers') or pk.get('qcodes-contrib-drivers') or '沒有'}（{env.get('conda_env')}）")
    else:
        st, det = TODO, f"這個程式現在用的 Python（{env.get('executable')}）沒有 qcodes"
    out.append(_item("env", "Python／qcodes 環境", st, det,
                     "在量測電腦雙擊「量測電腦檢查.bat」，它會自己找名字是 qcodes 的 conda 環境。\n"
                     "如果還是說沒有 qcodes：開「Anaconda Prompt」，輸入 conda env list，把列出來的環境名稱告訴 Claude；"
                     "或在 notebook 跑 import sys; print(sys.executable)，把印出來的路徑告訴 Claude。"))

    # 0. 防毒沙箱（2026-12-21 在量測電腦發現 Jupyter 跑在 Norton sandbox 裡）
    sb = (rep or {}).get("sandbox") or []
    if scanned and sb:
        out.insert(0, _item("sandbox", "⚠ Jupyter 在防毒沙箱裡", TODO,
                            "這些檔在 Norton 的沙箱資料夾裡：\n" + "\n".join(sb[:5]),
                            "Norton 會把沙箱裡的程式（Jupyter）寫的檔轉存到 D:\\Norton sandbox\\…，在檔案總管的真的位置看不到；"
                            "沙箱被清空時可能會不見。\n"
                            "1. 用檔案總管（不要用 Jupyter）看量測資料夾裡有沒有最新的 .db；只有沙箱裡有的話，先複製一份到真的 D 槽或 SynologyDrive。\n"
                            "2. 請管理那台電腦的人在 Norton 把 jupyter.exe（或 Anaconda 資料夾）設成不要在沙箱裡執行。\n"
                            "量測軟體自己不在沙箱裡跑（雙擊 bat 開的），資料會寫在真的位置。"))

    # 2. notebook、init 檔
    nbs = (rep or {}).get("notebooks") or []
    if not scanned:
        st, det = WAIT, "還沒掃描"
    elif not nbs:
        st, det = TODO, "沒找到內容有 init_fridge 的 notebook"
    else:
        nb = nbs[0]
        bad = [p for p in nb.get("problems") or []]
        if not nb.get("init_file_exists"):
            bad.append("推不出 init 檔的位置")
        st = TODO if bad else AUTO
        det = f"{nb['notebook']}\ninit 檔：{nb.get('init_file') or '—'}" + ("\n⚠ " + "\n⚠ ".join(bad) if bad else "")
    out.append(_item("notebook", "量測 notebook 和 init 檔", st, det,
                     "程式會掃 D 槽、C:\\qcodes、桌面、文件，找內容有 init_fridge 的 .ipynb，照 notebook 裡的 %run 推出 init 檔。\n"
                     "找錯或找不到：在量測電腦打開你平常量測用的 notebook，Jupyter 分頁上方的路徑（或檔案總管）就是它的資料夾，"
                     "把那個資料夾告訴 Claude。"))

    # 3. 儀器清單
    insts = cfg.get("instruments") or {}
    if insts:
        on = [k for k, d in insts.items() if d.get("enabled", True)]
        st, det = OK, f"{len(insts)} 台（啟用 {len(on)} 台：{'、'.join(on)}）"
    else:
        st = TODO
        det = "還沒匯入" + (f"；掃描找到的 init 檔：{rep.get('init_file')}" if (rep or {}).get("init_file") else "")
    out.append(_item("instruments", "儀器清單（從 init 檔匯入）", st, det,
                     "按控制台上方「⚙ 設定與解鎖」→「從 init_BF1.py 匯入…」，選上一項找到的 init 檔（量測電腦現在用的是 D:\\fridge_specific\\init_BF1.py 那一份，"
                     "不是 C:\\qcodes 裡的舊版）。只讀、不執行那個檔；位址存在這台電腦，不會上傳。"))

    # 4. 輸出接法
    outs = cfg.get("outputs") or {}
    if outs:
        st, det = OK, "、".join(f"{n} = {o.get('param')}（{o.get('kind')}）" for n, o in outs.items())
    else:
        st, det = TODO, "還沒設定哪個參數是電流源、BG、TG、磁場"
    out.append(_item("outputs", "輸出接法", st, det,
                     "看 notebook「DC parameters」「AC parameters」那幾格（ScaledParameter 那幾行）：例如 IVVI 版是\n"
                     "  電流 = ivvi.dac1、電壓 = ivvi.dac2、BG = ivvi.dac3、TG = ivvi.dac4；2440 版電流 = keithley_24.volt。\n"
                     "告訴 Claude 這次樣品用哪一種接法（IVVI／2440／2400／lock-in），要用別台 2440 時也說一聲。"))

    # 5. range／gain
    rg = cfg.get("ranges") or {}
    need = [k for k in ("Irange", "Vrange") if k not in rg]
    if need:
        st, det = TODO, "還沒選：" + "、".join(need)
    else:
        st, det = OK, "、".join(f"{k} {R.fmt(v)}" for k, v in rg.items())
    used = ref.get("ranges") or {}
    out.append(_item("ranges", "range／gain", st,
                     det + ("\nnotebook 用過：" + "、".join(f"{k} {'、'.join(R.fmt(x) for x in v)}" for k, v in used.items())
                            if used else ""),
                     "在控制台右邊「range／gain」選（下拉或自己打，例如 2e-6）。\n"
                     "要和 IVVI 模組上的 range 開關、放大器的倍率一樣：去機櫃看一下開關現在撥在哪。"))

    kinds = _kinds(cfg)
    gm = ref.get("gate_max") or {}
    lr = ref.get("gate_loop_rate") or {}
    jumps = ref.get("gate_jumps") or []
    hint_gate = ""
    if gm:
        hint_gate += "\nnotebook 用過：" + "、".join(f"{k} 到 ±{v:g} V" for k, v in sorted(gm.items()))
    if lr:
        hint_gate += "；手動升降約 " + "、".join(f"{v:g} V/s" for v in sorted(set(lr.values())))
    for j in jumps:
        hint_gate += f"\n⚠ notebook 第 {j['cell'] + 1} 格一次直接設到 {j['param']} = {j['value']:g} V"
    st, det = _limits_state(kinds.get("gate"))
    out.append(_item("gate", "安全數值：閘極（BG、TG）", st, det + hint_gate,
                     "這要你（或老師、學長姐）決定，程式不會自己填：\n"
                     "・BG（SiO₂ 280 nm）：平常用的範圍就是你們確定安全的值。\n"
                     "・TG：跟頂部 hBN 厚度有關，每個樣品不一樣（Magic Tool 裡有厚度）。\n"
                     "・升降速率：notebook 的 for 迴圈是每秒 1 V。\n"
                     "填在設定檔（「打開設定檔」）的 outputs → max_abs、rate，或直接告訴 Claude。"))

    st, det = _limits_state(kinds.get("current"))
    out.append(_item("current", "安全數值：電流源", st, det,
                     "notebook 的 IV 掃到最大的電流就是參考（報告【4】有）；上限通常比最大的掃描範圍再大一點。"))

    fm = ref.get("field_max") or {}
    rr = ref.get("ramp_rate") or {}
    hint_f = ""
    if fm:
        hint_f += "\nnotebook 掃到：" + "、".join(f"{k} {v:g} T" for k, v in sorted(fm.items()))
    if rr:
        hint_f += "；ramp_rate 用過 " + "、".join(f"{k} {'、'.join(f'{x:g}' for x in v)}" for k, v in sorted(rr.items()))
    st, det = _limits_state(kinds.get("field"))
    out.append(_item("field", "安全數值：磁場", st, det + hint_f,
                     "硬體上限照 init_BF1.py：x < 1 T、y < 1 T、z < 9 T。平常要不要再設一個比較小的上限由你決定。\n"
                     "ramp rate 的單位（T/s 還是 T/min）要看磁鐵控制器的設定：見下一項。"))

    out.append(_item("magnet", "磁鐵控制器的設定", OK if cfg.get("magnet_checked") else TODO,
                     "程式不連儀器，所以讀不到；要你在 notebook 跑一格。" if not cfg.get("magnet_checked") else str(cfg["magnet_checked"]),
                     "在量測電腦：打開已經初始化好、而且現在**沒有在量**的 notebook，新增一格，貼上「⧉ 複製磁鐵查詢程式」的內容，"
                     "按 Shift+Enter，把印出來的結果貼給 Claude（只讀，不會改設定）。"))

    comp = cfg.get("compliance") or {}
    used_c = ref.get("compliance") or {}
    out.append(_item("compliance", "compliance", OK if comp else TODO,
                     ("、".join(f"{k} {v:g} A" for k, v in comp.items()) if comp else "還沒填") +
                     ("\nnotebook 用過：" + "、".join(f"{k} {'、'.join(f'{x:g}' for x in v)} A" for k, v in used_c.items())
                      if used_c else ""),
                     "接閘極的電壓源（2400／2440）要設多少 compliance：notebook 用過 100 µA，保護介電層通常會更小，問一下學長姐平常設多少。"))

    if outs and not C.missing_limits(cfg) and not C.validate(cfg):
        st = OK if (cfg.get("safety") or {}).get("confirmed_fp") == C.limits_fp(cfg) else TODO
        det = "已確認：" + str((cfg.get("safety") or {}).get("confirmed_at")) if st == OK else "填好了，還沒按確認"
    else:
        st, det = WAIT, "上面的安全數值都填好之後"
    out.append(_item("confirm", "確認安全數值", st, det, "按控制台上方「確認安全數值…」，逐項看過再按「是」。改了任何上限都要重新確認。"))

    # 溫度
    fl = (rep or {}).get("fridge_log") or {}
    root = fl.get("dir")
    if not scanned:                     # 還沒掃描就不讀（Synology 隨選同步可能要等，不能在主執行緒讀）
        st, det = WAIT, "還沒掃描"
    elif not root:
        st, det = TODO, "找不到 Fridge log 資料夾"
    else:
        got = fl.get("CH9")
        if got is None:
            st, det = TODO, f"{root}\n讀不到今天的樣品溫度（CH9）"
        else:
            age = got["age_s"]
            st = TODO if got.get("stale") else OK
            det = f"{root}\n樣品（CH9）{FL.fmt_temp(got['value'])}（{FL.fmt_age(age)}）"
    out.append(_item("fridgelog", "溫度紀錄（Fridge log）", st, det,
                     "預設在 使用者資料夾\\SynologyDrive\\02 Data\\Fridge log。找不到：打開 Synology Drive Client →「同步任務」→ 選擇性同步，"
                     "勾「02 Data」。建議在量測電腦對 Fridge log 按右鍵 →「固定在本機」（離線也讀得到、比較快）。"))

    out.append(_item("auth", "量測授權", OK if authorized else TODO,
                     "已授權" if authorized else "還沒有（模擬模式不需要）",
                     "按控制台上方「申請授權」，把顯示的電腦代碼傳給 Yeep；Yeep 簽好授權檔後，按「匯入授權檔…」。"))
    return out


def counts(lst):
    c = {OK: 0, AUTO: 0, TODO: 0, WAIT: 0}
    for it in lst:
        c[it["state"]] = c.get(it["state"], 0) + 1
    return c


def to_text(lst):
    lines = []
    for it in lst:
        lines.append(f"{MARK[it['state']]} {it['title']}")
        for ln in str(it["detail"]).splitlines():
            lines.append(f"    {ln}")
        if it["state"] in (TODO, WAIT):
            lines.append("    去哪裡找：")
            for ln in str(it["where"]).splitlines():
                lines.append(f"      {ln}")
    return "\n".join(lines)
