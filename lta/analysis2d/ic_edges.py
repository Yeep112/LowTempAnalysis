"""干涉圖案：描出 Ic 的邊界（I > 0、I < 0 分開），擷取出來和平滑的包絡一起畫、存檔，給「多筆 Ic(B) 疊圖」比較不同 Vg。

使用者 2026-12-16：磁場的 2D 圖要能描出 I>0、I<0 的干涉圖案（實線）、單獨擷取出來，照不同 Vg 疊圖；
以前自己描的方法在 Ic 很小的尾巴會亂跳、一格一格的鋸齒。這裡的描法：
  · 每一列（每個磁場）算 dV/dI，超導段的電阻 R_s（I ≈ 0 附近）、正常態的電阻 R_n（最外面那段）
  · R_n − R_s 太小（那個磁場已經不超導了）→ 不畫（不硬找一個點）
  · 邊界的定義（可以選）：dV/dI 的峰（亮線，拋物線找峰頂、不受格點限制）/ R 升到 R_s、R_n 中間 / 電壓門檻；
    亮線不夠明顯時自動改用「升到中間」
  · 從超導最強的那一列（通常是 B₀）開始，往兩邊一格一格追：只在上一格附近找，不會跳到雜訊
  · 單獨突出的點（和旁邊的中位數差很多）拿掉
  · 包絡：沿磁場的高斯平滑（寬度用磁場單位），振盪 = Ic − 包絡
"""
from __future__ import annotations

import os
from functools import lru_cache

import numpy as np

from ..core import evenout as EO
from ..core import hues as HU
from ..core import limits as LM
from ..core import measurement as M
from ..core.registry import P, Result, analysis, sharp
from ..analysis1d._common import crossed, legend_under
from ._common import _cached, _fingerprint, is_slope, cmap_param, RANGES, add_map, color_limits, current_unit, derivative_view, fmt_current, load_view, log_after, \
    to_float, B0_SECTION

GROUP = "算物理量（週期、電流分布）"
NAME = "描出 Ic 邊界（I>0 / I<0 干涉圖案）"
OVERLAY_NAME = "多筆 Ic(B) 疊圖（干涉圖案比較）"
EDGE_SECTION = "描邊（Ic 邊界怎麼找）"
SIDES = ["兩邊都要（I>0、I<0）", "只要 I>0", "只要 I<0"]
METHODS = ["dV/dI 的峰（亮線）", "R 升到超導和正常態中間", "電壓門檻 |V − V(0)|"]
RIGHTS = ["擷取出來的 Ic(B)（虛線 = 包絡）", "振盪：Ic − 包絡", "不要", "振盪的頻譜（FFT，橫軸 1/ΔB）"]
FLAG_TEXT = {0: "", 1: "不超導（R_n − R_s 太小）", 2: "找不到邊界", 3: "突出的點（拿掉）", 4: "你排除的", 5: "電流沒掃到 Ic"}
ENV_METHODS = ["高斯平滑", "通過每個 lobe 谷底的連線", "Fraunhofer 理論曲線（|sinc| 擬合）"]
EDGE_KEYS = ["edge_method", "edge_thr", "edge_min_step", "edge_track", "edge_despike", "edge_smooth"]
# 每一筆另外設：文字裡的名字（中英都認）→ 參數
OVR_NAMES = {"method": "edge_method", "方法": "edge_method", "thr": "edge_thr", "門檻": "edge_thr",
             "min_step": "edge_min_step", "超導": "edge_min_step", "超導才描": "edge_min_step",
             "track": "edge_track", "追": "edge_track", "despike": "edge_despike", "去尖刺": "edge_despike",
             "smooth": "edge_smooth", "平滑": "edge_smooth"}
OVR_SHORT = {"edge_method": "method", "edge_thr": "thr", "edge_min_step": "min_step", "edge_track": "track",
             "edge_despike": "despike", "edge_smooth": "smooth"}
METHOD_SHORT = {"peak": 0, "峰": 0, "half": 1, "中間": 1, "threshold": 2, "門檻": 2}
PHI0 = 2.067833848e-15
COL_P, COL_N = HU.ON_MAP[1], HU.ON_MAP[-1]                # 疊在色圖上面的；右邊那張用 HU.SIGN

METHOD_TIP = ("dV/dI 的峰：超導 → 正常的那條亮線，用峰頂附近三點的拋物線找真正的峰頂（線比較平順）；亮線不夠明顯時自動改用「升到中間」。\n"
              "R 升到中間：R 從超導（R_s）升到正常態（R_n）一半的地方，雜訊大、亮線糊掉時比較穩。\n"
              "電壓門檻：|V − V(0)| 第一次超過門檻（和「切換電流 Ic vs B」的門檻一樣）。")


def edge_params(active=None, needs=""):
    """描邊的參數（「描出 Ic 邊界」和「多筆 Ic(B) 疊圖」共用同一個值：shared=True）。"""
    kw = dict(section=EDGE_SECTION, shared=True)
    if active is not None:
        kw.update(active=active, needs=needs)
    return [
        P("edge_method", "邊界怎麼定", METHODS[0], METHODS, tip=METHOD_TIP, **kw),
        P("edge_thr", "電壓門檻 (mV)", 0.05, tip="「邊界怎麼定」選電壓門檻時用；訊號是 μV 等級時改小", **kw),
        P("edge_min_step", "超導才描：(R_n − R_s) / R_n 至少", 0.15,
          tip="那個磁場的超導段電阻 R_s 和正常態 R_n 差不到這個比例 → 已經不超導，不描（尾巴不會亂跳）；"
              "尾巴還是亂跳就調大（0.2–0.3），描得太短就調小", **kw),
        P("edge_track", "往兩邊追：只在上一格附近幾個點裡找（0 = 不追）", 8,
          tip="從超導最強的那一列往兩邊一格一格追，每一列只在上一列的邊界 ± 這麼多個電流點裡找；"
              "Ic 變化很快（lobe 很尖）時調大，雜訊跳來跳去時調小", **kw),
        P("edge_despike", "拿掉突出的點：和旁邊幾列比（0 = 不拿）", 3, raw=0, tag="去跳點",
          tip="每個點和前後這麼多列的中位數比，差超過 3 倍的離散度就拿掉（單獨一點的尖刺）", **kw),
        P("edge_smooth", "先沿電流平滑 V（點數，0 = 不平滑）", 0, raw=0, tag="平滑 V {v}", tip="雜訊很大時試 3–5；太大會把邊界抹寬", **kw),
        P("env_method", "包絡怎麼算", ENV_METHODS[0], ENV_METHODS,
          tip="高斯平滑：沿磁場平滑，振盪在包絡上下；通過每個 lobe 谷底的連線：找每個 lobe 的谷底連起來，"
              "振盪 = Ic − 谷底連線（都 ≥ 0），比較接近干涉本身（谷底少於兩個時自動改用高斯平滑）；這兩種的週期都直接從 Ic 算，和包絡無關；"
              "Fraunhofer 理論曲線：用 Ic₀|sinc(π(B − B₀)/ΔB)| 擬合，振盪 = Ic − 理論曲線，看偏離理想 Fraunhofer 多少（文字結果寫 R²、偏離的 RMS），週期是偏離的部分的週期",
          **kw),
        P("env_w", "包絡的寬度（磁場單位，空白 = 自動：掃描範圍的 1/8）", "",
          tip="高斯平滑：平滑的寬度，寬一點 → 包絡比較平、振盪比較明顯；谷底連線：兩個谷底至少隔這個寬度的一半（小的起伏不算谷底）",
          **kw),
        P("edge_per_run", "每一筆另外設（run: 參數=值; …）", "",
          tip="某一筆雜訊比較大、要用不同的描邊設定時寫在這裡，其他筆照上面共用的。例如 61: smooth=5, min_step=0.25; 63: method=half。"
              "名字：method（peak / half / threshold）、thr（mV）、min_step、track、despike、smooth；"
              "在「描出 Ic 邊界」按圖上方「✎ 只有這一筆另外設…」用表格填比較方便", **kw),
        P("edge_exclude", "排除的點（在色圖上點一下邊界的點就會加進來；run+列 / run−列）", "",
          tip="在「描出 Ic 邊界」的色圖上點一下描錯的點 → 排除（紅色 ×），再點一下放回；例如 58+120 = run 58 的 I>0、第 120 列。"
              "每一筆分開記，疊圖、CSV、批次（exclude）都照這裡", **kw),
        P("edge_fix", "手動移過的點（在色圖上把描到的點上下拖就會加進來）", "",
          tip="描錯一兩格時不用排除：在「描出 Ic 邊界」的色圖上按住那個點上下拖到對的位置（變成 ◆），再點一下 ◆ 用 ↑ ↓ 細調；"
              "右鍵 ◆ 可以恢復自動。例如 58+120=123.4uA = run 58 的 I>0、第 120 列放在 123.4 μA。疊圖、CSV、週期都用移過的位置", **kw),
    ]


def fft_range_params(active=None, needs=""):
    """FFT 只用一段磁場（兩頁共用）。"""
    kw = dict(section="振盪的週期（FFT）", shared=True)
    if active is not None:
        kw.update(active=active, needs=needs)
    return [
        P("fft_lo", "FFT 只用這段磁場：下限（空白 = 全部）", "",
          tip="在「描出 Ic 邊界」的色圖上 Shift + 拖曳選一段（Shift + 右鍵清除）：振盪的週期只用這一段算，"
              "看中央和兩邊 lobe 的週期有沒有變；頻譜會把全部的（虛線）和這一段的（實線）一起畫", **kw),
        P("fft_hi", "FFT 只用這段磁場：上限（空白 = 全部）", "", tip="同上", **kw),
        P("fft_seg", "自動分段算週期", SEGMENTS[0], SEGMENTS,
          tip="一次列出每一段的 ΔB，不用手動拖：中央 lobe、左邊、右邊（照最大的 lobe 兩邊的谷底分），或等分成 3 段；"
              "色圖上用淡色標出每一段，頻譜每一段一條細線", **kw),
    ]


def parse_per_run(text):
    """'61: smooth=5, min_step=0.25; 63: method=half' → {61: {"edge_smooth": 5, "edge_min_step": 0.25}, 63: {...}}。"""
    out = {}
    for blk in str(text or "").replace("；", ";").replace("：", ":").replace("，", ",").split(";"):
        if ":" not in blk:
            continue
        head, body = blk.split(":", 1)
        try:
            rid = int(head.strip().lstrip("#").replace("run", "").strip())
        except ValueError:
            continue
        d = {}
        for kv in body.split(","):
            if "=" not in kv:
                continue
            k, v = (t.strip() for t in kv.split("=", 1))
            key = OVR_NAMES.get(k.lower(), OVR_NAMES.get(k)) or (k if k in EDGE_KEYS else None)
            if not key or not v:
                continue
            if key == "edge_method":
                if v.lower() in METHOD_SHORT or v in METHOD_SHORT:
                    d[key] = METHODS[METHOD_SHORT.get(v.lower(), METHOD_SHORT.get(v))]
                elif v in METHODS:
                    d[key] = v
                continue
            try:
                d[key] = int(float(v)) if key in ("edge_track", "edge_despike", "edge_smooth") else float(v)
            except ValueError:
                continue
        if d:
            out.setdefault(rid, {}).update(d)
    return out


def format_per_run(d):
    """parse_per_run 的反向：{61: {...}} → '61: smooth=5, min_step=0.25; 63: method=half'。"""
    names = {0: "peak", 1: "half", 2: "threshold"}
    parts = []
    for rid in sorted(d):
        kv = []
        for key in EDGE_KEYS:
            if key not in d[rid]:
                continue
            v = d[rid][key]
            if key == "edge_method":
                txt = names[METHODS.index(v)] if v in METHODS else str(v)
            else:
                txt = f"{float(v):g}"
            kv.append(f"{OVR_SHORT[key]}={txt}")
        if kv:
            parts.append(f"{rid}: " + ", ".join(kv))
    return "; ".join(parts)


def run_params(p, rid):
    """這一筆實際用的描邊設定：共用的 + 「每一筆另外設」裡這一筆的。"""
    ov = parse_per_run(p.get("edge_per_run", "")).get(int(rid))
    if not ov:
        return p
    q = dict(p)
    q.update(ov)
    return q


EDGES_FORMAT = "lta-edge-settings"


def edges_to_json(exclude_text, per_run_text, guids, db_path="", fix_text=""):
    """排除的點、每一筆另外設 → 存檔用的 dict（每一筆記 run 編號和 GUID：換電腦、資料庫改名也對得上）。
    guids：{run_id: GUID}。"""
    ex = parse_exclude(exclude_text)
    pr = parse_per_run(per_run_text)
    runs = {}
    for (rid, sgn), rows in ex.items():
        r = runs.setdefault(str(rid), {"guid": guids.get(rid, ""), "exclude": [], "settings": {}})
        r["exclude"] += [f"{'+' if sgn > 0 else '-'}{k}" for k in sorted(rows)]
    for rid, d in pr.items():
        r = runs.setdefault(str(rid), {"guid": guids.get(rid, ""), "exclude": [], "settings": {}})
        r["settings"] = {OVR_SHORT[k]: v for k, v in d.items()}
    for (rid, sgn), rows in parse_fix(fix_text).items():
        r = runs.setdefault(str(rid), {"guid": guids.get(rid, ""), "exclude": [], "settings": {}})
        r["moved"] = dict(r.get("moved") or {}, **{f"{'+' if sgn > 0 else '-'}{k}": v for k, v in sorted(rows.items())})      # A
    return {"format": EDGES_FORMAT, "version": 1, "db": os.path.basename(str(db_path or "")), "runs": runs}


def edges_plan(data, guid_to_rid, have_ids=None):
    """讀回之前先看：檔案裡每一筆會套到這個資料庫的哪一筆。[dict(file_run, rid（None = 略過）, how, n_exc, settings, note)]。"""
    if not isinstance(data, dict) or data.get("format") != EDGES_FORMAT:
        raise ValueError("不是描邊設定檔（format 不是 lta-edge-settings）")
    plan = []
    for key, r in (data.get("runs") or {}).items():
        rid, how, note = guid_to_rid.get(r.get("guid") or ""), "GUID 對得上", ""
        if rid is None:
            try:
                rid = int(key)
            except ValueError:
                rid = None
            how = "照 run 編號（GUID 對不上）" if r.get("guid") else "照 run 編號"
            if rid is not None and have_ids is not None and rid not in have_ids:
                rid, note = None, "這個資料庫沒有這一筆，略過"
        elif str(rid) != str(key):
            note = f"檔案裡是 run {key}，這個資料庫是 run {rid}"
        plan.append(dict(file_run=key, rid=rid, how=how, n_exc=len(r.get("exclude") or []), n_fix=len(r.get("moved") or {}),
                         settings=dict(r.get("settings") or {}), note=note))
    return plan


def plan_text(plan, db_name=""):
    """edges_plan → 給人看的幾行（確認視窗用）。"""
    out = [f"讀回之後會套到{('「' + db_name + '」的') if db_name else '這個資料庫的'}這幾筆："]
    for e in plan:
        if e["rid"] is None:
            out.append(f"  ✗ 檔案的 run {e['file_run']}：{e['note'] or '對不上'}")
            continue
        st = ", ".join(f"{k}={v}" for k, v in e["settings"].items())
        out.append(f"  ✓ run {e['rid']}（{e['how']}）：排除 {e['n_exc']} 個點" + (f"、移過 {e['n_fix']} 個點" if e.get("n_fix") else "") + (f"、另外設 {st}" if st else "")
                   + (f"　← {e['note']}" if e["note"] else ""))
    n = sum(1 for e in plan if e["rid"] is not None)
    out.append(f"共 {n} 筆會套用（和現在的設定合在一起）。")
    return "\n".join(out)


def goto_run(app, rid):
    """跳到「描出 Ic 邊界」看這一筆（2D 色塊點一下格子用）。"""
    app._guide().goto_feature(app, NAME)
    try:
        if not app.tree.exists(str(rid)):
            app.status(f"run {rid} 不在現在的清單裡（清掉搜尋或篩選再試）", "warn")
            return False
        app.tree.selection_set([str(rid)])
        app.tree.see(str(rid))
        app._on_select()
    except Exception:
        return False
    app.status(f"描出 Ic 邊界：run {rid}", "info")
    return True


def edges_from_json(data, guid_to_rid, have_ids=None):
    """存檔的 dict → (排除的點文字, 每一筆另外設文字, [說明])。先照 GUID 找這個資料庫的 run，找不到再照 run 編號
    （have_ids：這個資料庫有的 run；None = 不檢查）。"""
    if not isinstance(data, dict) or data.get("format") != EDGES_FORMAT:
        raise ValueError("不是描邊設定檔（format 不是 lta-edge-settings）")
    toks, pr, notes = [], {}, []
    for key, r in (data.get("runs") or {}).items():
        rid = guid_to_rid.get(r.get("guid") or "")
        how = "GUID"
        if rid is None:
            try:
                rid = int(key)
            except ValueError:
                continue
            how = "run 編號"
            if have_ids is not None and rid not in have_ids:
                notes.append(f"run {key}：這個資料庫沒有（GUID 也對不上），略過")
                continue
        if how == "GUID" and str(rid) != str(key):
            notes.append(f"run {key} → 這個資料庫的 run {rid}（照 GUID）")
        for t in r.get("exclude") or []:
            t = str(t).strip().replace("−", "-")
            if t[:1] in "+-" and t[1:].isdigit():
                toks.append(f"{rid}{t}")
        if r.get("settings"):
            d = parse_per_run(f"{rid}: " + ", ".join(f"{k}={v}" for k, v in r["settings"].items()))
            if d:
                pr[rid] = d[rid]
    return ", ".join(toks), format_per_run(pr), notes


def fix_from_json(data, plan):
    """存檔裡手動移過的點 → edge_fix 的文字；plan = edges_plan 的結果（檔案的 run 對到這個資料庫的哪一筆）。"""
    toks = []
    for e in plan:
        moved = ((data.get("runs") or {}).get(e["file_run"]) or {}).get("moved")
        for k, v in (moved.items() if isinstance(moved, dict) and e["rid"] is not None else ()):
            if str(k)[:1] in "+-" and str(k)[1:].isdigit():
                try:
                    toks.append(f"{e['rid']}{k}={fix_value(float(v))}")
                except (TypeError, ValueError):
                    continue
    return ", ".join(toks)


# ---- 手動移過的點（v2.144.0，使用者 2026-12-24）：'58+120=123.4uA, 58-3=-20uA'
def fix_value(v):
    """A → 「123.4uA」（mA、uA、nA 挑一個，6 位有效數字）。"""
    a = abs(float(v))
    k, u = (1e3, "mA") if a >= 1e-3 else (1e6, "uA") if a >= 1e-6 or a == 0 else (1e9, "nA")
    return f"{float(v) * k:.6g}{u}"


def parse_fix(text):
    """→ {(58, 1): {120: 1.234e-4}, …}（A）。看不懂的略過。"""
    from ..core.numparse import parse
    out = {}
    for tok in str(text or "").replace("，", ",").split(","):
        if "=" not in tok:
            continue
        head, val = tok.split("=", 1)
        for (rid, sgn), rows in parse_exclude(head).items():
            try:
                v = float(parse(val.strip()))
            except ValueError:
                continue
            if np.isfinite(v):
                for r in rows:
                    out.setdefault((rid, sgn), {})[r] = v
    return out


def set_fix(old, pid, v):
    """pid（58+120）放在 v（A）；v = None → 恢復自動。別的點不動。"""
    pid = str(pid).replace("−", "-")
    keep = [t.strip() for t in str(old or "").replace("，", ",").split(",") if t.strip() and t.split("=")[0].strip().replace("−", "-") != pid]
    return ", ".join(keep + ([] if v is None else [f"{pid}={fix_value(v)}"]))


def merge_fix(a, b):
    """兩份移過的點合在一起（同一點用 b 的）。"""
    out = str(a or "")
    for (rid, sgn), rows in parse_fix(b).items():
        for r, v in rows.items():
            out = set_fix(out, point_id(rid, sgn, r), v)
    return out


def without(text, pid):
    """排除的點文字裡拿掉這一點。"""
    return ", ".join(t.strip() for t in str(text or "").replace("，", ",").split(",") if t.strip() and t.strip().replace("−", "-") != str(pid))


def merge_exclude(a, b):
    """兩份排除的點合在一起（不重複）。"""
    out = []
    for t in str(a or "").replace("，", ",").split(",") + str(b or "").replace("，", ",").split(","):
        t = t.strip().replace("−", "-")
        if t and t not in out:
            out.append(t)
    return ", ".join(out)


def parse_exclude(text):
    """'58+120, 58-3' → {(58, 1): {120}, (58, -1): {3}}。看不懂的略過。"""
    out = {}
    for tok in str(text or "").replace("，", ",").split(","):
        t = tok.strip().replace("−", "-")
        k = max(t.rfind("+"), t.rfind("-"))
        if k <= 0:
            continue
        try:
            rid, row = int(t[:k]), int(t[k + 1:])
        except ValueError:
            continue
        out.setdefault((rid, 1 if t[k] == "+" else -1), set()).add(row)
    return out


def point_id(rid, sgn, row):
    return f"{int(rid)}{'+' if sgn > 0 else '-'}{int(row)}"


def homes(m, rid):
    """每一條是哪一筆的第幾條 → [(run, 第幾條)…]：好幾筆接成一張的各記各的（v2.219.0）。"""
    return list(zip(m.src["run"].tolist(), m.src["row"].tolist())) if m.src else [(int(rid), j) for j in range(len(m.z.values))]


def apply_exclude(tr, home, text, fix=""):
    """先放手動移過的點（mp / mn = 哪幾列移過），再把使用者排除的點拿掉（旗標 4），排除前的值留在 raw_p / raw_n（畫紅色 ×、點一下放回用）。
    home：homes() 的，或一個 run 編號（整張都是那一筆）。"""
    ex, moved = parse_exclude(text), parse_fix(fix)
    home = [(int(home), j) for j in range(max(len(tr["p"]), len(tr["n"])))] if np.isscalar(home) else home
    at = {w: j for j, w in enumerate(home)}

    def mine(book, sgn, n):
        """{這張圖的第幾列: 值}。"""
        return {at[r_, r]: (book[r_, sgn][r] if isinstance(book[r_, sgn], dict) else None) for r_ in dict.fromkeys(w[0] for w in home) for r in book.get((r_, sgn), ()) if at.get((r_, r), n) < n}
    for sgn, key in ((1, "p"), (-1, "n")):
        tr["m" + key] = np.zeros(len(tr[key]), bool)
        put = mine(moved, sgn, len(tr[key]))
        if put:
            rows = list(put)
            for k_, val in ((key, list(put.values())), ("f" + key, 0), ("w" + key, False), ("m" + key, True)):
                tr[k_] = np.array(tr[k_])
                tr[k_][rows] = val
        tr["raw_" + key] = np.array(tr[key], float)
        rows = list(mine(ex, sgn, len(tr[key])))
        if rows:
            tr[key] = np.array(tr[key], float)
            tr[key][rows] = np.nan
            tr["f" + key] = np.array(tr["f" + key])
            tr["f" + key][rows] = 4
            tr["w" + key] = np.array(tr["w" + key])
            tr["w" + key][rows] = False
    return tr


# ---------------------------------------------------------------- 描邊（純數值，批次、測試也用）
def _smooth1(y, n):
    n = int(n or 0)
    if n < 2:
        return y
    k = np.ones(n) / n
    pad = np.pad(y, (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, k, mode="valid")


def _row(I, V, smooth, order=0):
    """一列：照電流排好、拿掉 NaN、算 dV/dI。回傳 (I, V, R) 或 None。order = 1：量到的就是 dV/dI（lock-in）→ R 直接用，V 用積分（v2.179.0，以前又微分一次）。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    if ok.sum() < 7:
        return None
    o = np.argsort(I[ok], kind="stable")
    I, V = I[ok][o], V[ok][o]
    keep = np.concatenate([[True], np.diff(I) > 0])                  # 同一個電流量了兩次：留第一個
    I, V = I[keep], _smooth1(V[keep], smooth)
    if I.size < 7:
        return None
    if order:
        return I, np.r_[0.0, np.cumsum(0.5 * (V[1:] + V[:-1]) * np.diff(I))], V
    R = np.gradient(V, I)
    return I, V, R


def _crossings(R, target, idx, hold=0):
    """在 idx（往外走的順序）裡，R 從 < target 變成 ≥ target 的位置（線性內插的 index 小數）的 list。
    hold：之後至少還要連續幾點都 ≥ target（雜訊的單點尖刺不算）。"""
    out = []
    idx = list(idx)
    for j, (a, b) in enumerate(zip(idx[:-1], idx[1:])):
        if R[a] < target <= R[b]:
            nxt = idx[j + 2: j + 2 + hold]
            if hold and len(nxt) and not all(R[c] >= target for c in nxt):
                continue
            out.append(a + (target - R[a]) / (R[b] - R[a]) * (b - a) if R[b] != R[a] else float(b))
    return out


def _at(I, x):
    """小數 index → 電流（線性內插）。"""
    k = int(np.clip(np.floor(x), 0, I.size - 2))
    return float(I[k] + (x - k) * (I[k + 1] - I[k]))


def _one_side(I, V, R, sgn, method, thr, min_step, prev=None, window=0):
    """一列的一邊（sgn = +1：I>0，−1：I<0）。回傳 (邊界電流 SI 或 NaN, 旗標, 邊界的 index 小數)。"""
    imax = float(np.nanmax(np.abs(I)))
    zero = np.abs(I) <= 0.05 * imax
    if zero.sum() < 3:
        zero = np.argsort(np.abs(I))[:3]
    Rs = float(np.nanmedian(R[zero]))
    side = np.where(sgn * I > 0)[0]
    if side.size < 4:
        return np.nan, 2, None, False
    far = side[np.abs(I[side]) >= 0.8 * np.nanmax(np.abs(I[side]))]
    Rn = float(np.nanmedian(R[far])) if far.size else float(np.nanmedian(R[side]))
    if not np.isfinite(Rs) or not np.isfinite(Rn) or (Rn - Rs) < min_step * max(abs(Rn), 1e-30):
        return np.nan, 1, None, False
    out_idx = side if sgn > 0 else side[::-1]                         # 從 0 往外走的順序
    out_idx = out_idx[(np.abs(I[out_idx]) > 0.05 * imax * 0.5) & (np.abs(I[out_idx]) < 0.97 * imax)]   # 掃描兩端的微分不準
    lo_hi = None
    if prev is not None and window and window > 0:
        lo_hi = (prev - window, prev + window)
        out_idx = out_idx[(out_idx >= lo_hi[0] - 1) & (out_idx <= lo_hi[1] + 1)]
    if out_idx.size < 3:
        return np.nan, 2, None, False
    x, weak = None, False
    mid = Rs + 0.5 * (Rn - Rs)
    Rsm = _smooth1(R, 3)                                              # 找轉變的位置用稍微平滑過的（單點雜訊不算）
    pick = (lambda cr: min(cr, key=lambda c: abs(c - prev)) if (prev is not None and window) else cr[0])
    if method in (METHODS[0], METHODS[1]):
        cr = _crossings(Rsm, mid, out_idx, hold=2)
        if cr:
            x = pick(cr)
    if x is not None and method == METHODS[0]:                        # dV/dI 的峰：在升到中間的地方附近找亮線的峰頂
        c = int(round(x))
        near = side[(np.abs(side - c) <= 3)]
        if near.size:
            k = int(near[np.nanargmax(R[near])])
            if (R[k] - Rn) >= 0.15 * (Rn - Rs) and 0 < k < I.size - 1:   # 亮線夠明顯：拋物線找峰頂；不明顯就用升到中間
                y0, y1, y2 = R[k - 1], R[k], R[k + 1]
                den = y0 - 2 * y1 + y2
                x = float(np.clip(k + (0.5 * (y0 - y2) / den if den < 0 else 0.0), k - 1, k + 1))
            else:
                weak = True                                           # 看不到亮線，用升到中間的位置
    if method == METHODS[2]:                                          # 電壓門檻
        V0 = float(np.interp(0.0, I, V))
        cr = _crossings(np.abs(V - V0), float(thr), out_idx, hold=2)
        if cr:
            x = pick(cr)
    if x is None:
        return np.nan, 2, None, False
    # 檢查：邊界裡面（0 到邊界）大多是超導、外面幾點是正常態；不是的話是雜訊的峰，不算
    k = int(round(x))
    inner = side[(sgn * (k - side) > 1)] if sgn > 0 else side[(side - k) > 1]
    outer = side[(sgn * (side - k) > 1) & (np.abs(side - k) <= 6)]
    if inner.size >= 2 and np.nanmedian(R[inner]) >= mid:
        return np.nan, 2, None, False
    if outer.size >= 2 and np.nanmedian(R[outer]) <= mid:
        return np.nan, 2, None, False
    weak = weak or (Rn - Rs) < 2 * max(min_step, 0.1) * max(abs(Rn), 1e-30)   # 超導和正常態差不多 → 邊界不明顯
    return _at(I, x), 0, x, bool(weak)


def _despike(y, k):
    """Hampel：和前後 k 點的中位數差超過 3 × 1.4826 × MAD 的點 → True（要拿掉）。"""
    k = int(k or 0)
    out = np.zeros(len(y), bool)
    if k < 1:
        return out
    for j in range(len(y)):
        if not np.isfinite(y[j]):
            continue
        w = y[max(0, j - k): j + k + 1]
        w = w[np.isfinite(w)]
        if w.size < 3:
            continue
        med = np.median(w)
        mad = 1.4826 * np.median(np.abs(w - med))
        scale = max(mad, 0.02 * abs(med), 1e-15)
        out[j] = abs(y[j] - med) > 3 * scale
    return out


GRID = 160                                       # 描邊用的電流格數（v2.136.0）：找亮線、往兩邊追都是照「幾格」算的


def _bin_rows(rows, b, order=0):
    """每 b 個電流點平均成一格，重算 dV/dI（order = 1：量到的就是 dV/dI，直接平均）。"""
    if b < 2:
        return rows
    out = []
    for r in rows:
        m = r[0].size // b if r is not None else 0
        if m < 7:
            out.append(r)
            continue
        off = (r[0].size - m * b) // 2
        I, V, R = (a[off:off + m * b].reshape(m, b).mean(axis=1) for a in r)
        out.append((I, V, R if order else np.gradient(V, I)))
    return out


def grid_bin(rows, order=0):
    """要幾個點平均成一格。電流點很密時，一格的 dV/dI 雜訊很大、轉變也跨很多格，照格數找會漏掉或找錯
    （答案已知的資料：1001 點、2 μV 雜訊，找到的列從 31 % 變成 100 %）→ 平均到大約 GRID 格。
    雜訊比「正常態 − 超導」的電阻差還大時再加倍（至少留 80 格）。不到 GRID × 1.5 點、雜訊不大 → 1（和以前一樣）。"""
    good = [r for r in rows if r is not None]
    if not good:
        return 1
    n = int(np.median([r[0].size for r in good]))
    b = max(1, int(round(n / GRID))) if n > 1.5 * GRID else 1
    ratio = []
    for I, V, R in good[:: max(1, len(good) // 40)]:
        st = float(np.median(np.diff(I))) * b
        sig = 1.4826 * float(np.median(np.abs(np.diff(V, 2)))) / np.sqrt(6.0) / np.sqrt(b)
        far = np.abs(I) >= 0.8 * np.max(np.abs(I))
        if order:                                            # 直接量的 dV/dI：雜訊就是它自己的
            step = np.median(R[far]) - np.median(R[np.abs(I) <= 0.1 * np.max(np.abs(I))])
            if step > 0:
                ratio.append(1.4826 * float(np.median(np.abs(np.diff(R, 2)))) / np.sqrt(6.0) / np.sqrt(b) / step)
            continue
        slope = [np.polyfit(I[m], V[m], 1)[0] for m in (far & (I > 0), np.abs(I) <= 0.1 * np.max(np.abs(I))) if m.sum() >= 3]
        if len(slope) == 2 and st > 0 and slope[0] > slope[1]:
            ratio.append(sig / (np.sqrt(2.0) * st) / (slope[0] - slope[1]))
    if ratio and np.median(ratio) > 0.8 and n // (2 * b) >= 80:
        b *= 2
    return b


def trace_edges(I, V, method=METHODS[0], thr_V=5e-5, min_step=0.15, track=6, despike=3, smooth=0, order=0):
    """2D 的 I（N_慢 × N_快，SI）、V → 每一列的邊界：dict(p=Ic+（正）, n=Ic−（負）, fp, fn=旗標, wp, wn=邊界不明顯,
    start=從哪一列開始追)。order = 1：V 其實是量到的 dV/dI（lock-in）。旗標：0 好、1 不超導、2 找不到、3 突出的點（拿掉）。
    邊界不明顯（v2.65.0）：看不到亮線（用升到中間的位置）、超導和正常態差不多、或跟丟後重新接上的點 → 畫成空心。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    n = I.shape[0]
    rows = [_row(I[k], V[k], smooth, order) for k in range(n)]
    b = grid_bin(rows, order)
    rows = _bin_rows(rows, b, order)
    steps = [float(np.median(np.diff(r[0]))) for r in rows if r is not None]
    res = {"bin": b, "step": float(np.median(steps)) if steps else float("nan")}
    for sgn, key in ((1, "p"), (-1, "n")):
        ic = np.full(n, np.nan)
        fl = np.full(n, 2, int)
        idx = [None] * n
        wk = np.zeros(n, bool)
        free = [(_one_side(*r, sgn, method, thr_V, min_step) if r is not None else (np.nan, 2, None, False)) for r in rows]
        strength = np.array([abs(f[0]) if f[1] == 0 else np.nan for f in free])
        if np.isfinite(strength).any() and track:
            # 從哪一列開始追：|Ic| 和前後幾列的中位數最大的那一列（單獨一列找錯的大值不會被選到）
            med = np.array([np.nanmedian(strength[max(0, j - 3): j + 4]) if np.isfinite(strength[j]) else np.nan
                            for j in range(n)])
            near = np.where(np.isfinite(med) & np.isfinite(strength))[0]
            start = int(near[np.argmax(med[near] - 0.5 * np.abs(strength[near] - med[near]))])
            ic[start], fl[start], idx[start], wk[start] = free[start]
            for direction in (1, -1):
                prev, before = idx[start], None
                miss = 0
                k = start + direction
                while 0 <= k < n:
                    r = rows[k]
                    # 照前兩列的走勢往前推一點（lobe 的斜邊一列可以差好幾個點），再在附近找
                    guess = prev if before is None or miss else prev + float(np.clip(prev - before, -track, track))
                    if r is None:
                        fl[k] = 2
                        miss += 1
                    else:
                        v, f, x, w_ = _one_side(*r, sgn, method, thr_V, min_step, guess, int(track))
                        if f == 0:
                            ic[k], fl[k], idx[k], wk[k], before, prev, miss = v, 0, x, w_, prev, x, 0
                        elif f == 2 and miss >= 3 and free[k][1] == 0:     # 跟丟好幾列：用這一列自己找的重新接上
                            ic[k], fl[k], idx[k], before, prev, miss = free[k][0], 0, free[k][2], None, free[k][2], 0
                            wk[k] = True
                        else:
                            fl[k] = f
                            miss += 1
                    k += direction
            res["start_" + key] = start
        else:
            for k, f in enumerate(free):
                ic[k], fl[k], wk[k] = f[0], f[1], f[3]
            res["start_" + key] = None
        spike = _despike(ic, despike)
        ic[spike] = np.nan
        fl[spike] = 3
        res[key], res["f" + key], res["w" + key] = ic, fl, wk & (fl == 0)
    return res


def envelope(x, y, width):
    """沿 x 的高斯平滑（σ = width / 2），NaN 不算、但位置保留（NaN 的地方也給包絡值，只要附近有點）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    out = np.full(x.shape, np.nan)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3 or not width or width <= 0:
        return out
    sig = width / 2.0
    xs, ys = x[ok], y[ok]
    for j, xx in enumerate(x):
        if not np.isfinite(xx):
            continue
        w = np.exp(-0.5 * ((xs - xx) / sig) ** 2)
        if w.sum() > 1e-3:
            out[j] = float((w * ys).sum() / w.sum())
    return out


def minima_envelope(x, y, width):
    """通過每個 lobe 谷底的連線：谷底 = 前後 width/2 之內最小的點（小起伏不算）。回傳 (包絡, 谷底的 index)；
    谷底少於 2 個 → (None, 谷底)。包絡在第一個、最後一個谷底外面照端點的值延伸。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.where(np.isfinite(x) & np.isfinite(y))[0]
    if ok.size < 5 or not width or width <= 0:
        return None, []
    xs, ys = x[ok], y[ok]
    half = width / 2.0
    mins = []
    for j in range(1, xs.size - 1):
        win = np.abs(xs - xs[j]) <= half
        if ys[j] <= ys[win].min() and ys[j] < ys[max(j - 1, 0)] + 1e-30 and not (mins and xs[j] - xs[mins[-1]] < half):
            mins.append(j)
    if len(mins) < 2:
        return None, [int(ok[j]) for j in mins]
    env = np.full(x.shape, np.nan)
    good = np.isfinite(x)
    env[good] = np.interp(x[good], xs[mins], ys[mins])
    return env, [int(ok[j]) for j in mins]


def make_env(x, y, p, width=None):
    """照「包絡怎麼算」算包絡：(包絡, 說明)。width：顯示單位（None = env_width(p, x)）。"""
    w = env_width(p, x) if width is None else width
    if p.get("env_method") == ENV_METHODS[2]:                         # Fraunhofer 理論曲線
        from ._common import fraunhofer_fit
        f = fraunhofer_fit(x, y)
        if f is not None:
            xx = np.asarray(x, float)
            env = np.where(np.isfinite(xx), f["func"](np.nan_to_num(xx)), np.nan)
            yy = np.asarray(y, float)
            ok = np.isfinite(yy) & np.isfinite(env)
            dev = float(np.sqrt(np.mean((yy[ok] - env[ok]) ** 2)) / f["Ic0"]) if ok.any() and f["Ic0"] > 0 else np.nan
            return env, (f"Fraunhofer |sinc| 擬合（ΔB = {f['dB']:.4g}、B₀ = {f['B0']:.4g}、R² = {f['r2']:.3f}，"
                         f"偏離 = RMS(Ic − 理論) / Ic₀ = {dev * 100:.1f} %）")
        return envelope(x, y, w), f"Fraunhofer 擬合失敗，改用高斯平滑（寬 {w:.4g}）"
    if p.get("env_method") == ENV_METHODS[1]:
        env, mins = minima_envelope(x, y, w)
        if env is not None:
            return env, f"通過 {len(mins)} 個 lobe 谷底的連線（谷底至少隔 {w / 2:.4g}）"
        return envelope(x, y, w), f"谷底不到兩個，改用高斯平滑（寬 {w:.4g}）"
    return envelope(x, y, w), f"高斯平滑（寬 {w:.4g}）"


def osc_period(x, y, lo=None, hi=None, ic=None):
    """振盪的主要週期 → dict(dB, d_dB, f, spec_f, spec_a, sure) 或 None（範圍裡看不到 2 個週期）。

    ic（|Ic| 本身）有給 → 用 ln|Ic|（v2.133.0）：Fraunhofer、SQUID 都是「慢的包絡 × 週期性的谷」，取 log 之後谷是等高的週期訊號，
      和包絡、中央 lobe 的大小無關。以前對「|Ic| − 包絡」做 FFT：中央 lobe 又高又寬（兩倍週期），頻譜最高的是它，
      標準的 |sinc| 會算出 1.7–5 倍的 ΔB，磁場掃得越寬錯越多。
      頻譜 × f^0.7（壓低沒扣乾淨的慢起伏）、先扣掉雜訊的高度；慢的起伏用寬度逐次縮到 2 個週期的平滑扣掉。
      sure：權重改成 f^0.5、f^0.9 還是同一個週期才算可靠（合成資料 1300 次：錯的有八成五會標成不可靠）。
    ic 沒給 → 直接用 y（例如「偏離 Fraunhofer 理論」的殘差有沒有週期）。"""
    x = np.asarray(x, float)
    y = np.asarray(y if ic is None else ic, float)
    ok = np.isfinite(x) & np.isfinite(y)
    if lo is not None:                                                # 只用一段磁場（v2.65.0：看中央和兩邊 lobe 的週期有沒有變）
        ok &= x >= lo
    if hi is not None:
        ok &= x <= hi
    if ok.sum() < 12:
        return None
    xs, ys = x[ok], y[ok]
    o = np.argsort(xs)
    xs, ys = xs[o], ys[o]
    L = float(xs[-1] - xs[0])
    if L <= 0:
        return None
    n = max(64, int(xs.size))
    xu = np.linspace(xs[0], xs[-1], n)
    yu = np.interp(xu, xs, ys)
    if ic is None:
        r = _osc_peak(xu, yu, L, L / 5.0, 0.0, xs.size)               # 先減掉寬度 L/5 的平滑（包絡沒扣乾淨的慢起伏）
        return None if r is None else dict(r, sure=True)
    yu = np.abs(yu)
    top = float(np.max(yu))
    from ..core import fraun
    if not top > 0 or not fraun.seen(xs, np.abs(ys)):                # v2.205.0：只有一個中央峰、沒有側峰 → 沒有週期（以前三角形、尖峰形的也給 3.7 mT）
        return None
    noise = 1.4826 * float(np.median(np.abs(np.diff(ys, 2)))) / np.sqrt(6.0)      # 相鄰三點的二次差 → 雜訊的 σ
    g = np.log(yu + max(0.03 * top, 2.0 * noise))                    # 谷底碰到 0（或雜訊）時 log 不要衝到負無限大
    got = []
    for pw in (0.7, 0.5, 0.9):
        w, last, r = L / 5.0, None, None
        for _ in range(6):
            r = _osc_peak(xu, g, L, w, pw, xs.size)
            if r is None or (last is not None and abs(r["dB"] / last - 1) < 0.02):
                break
            last, w = r["dB"], min(w, 2.0 * r["dB"])
        got.append(r)
    if got[0] is None:
        return None
    sure = all(q is not None and abs(q["dB"] / got[0]["dB"] - 1) < 0.1 for q in got[1:])
    return dict(got[0], sure=sure)


def _osc_error(f, spec, f0, L, n0):
    """週期的誤差（相對的，v2.205.0）。以前寫「頻率解析度的一半」= 0.5 ÷ 週期數：10 個週期寫 5 %，其實差不到 0.5 %。
    編的圖案（小振盪、|sinc|、SQUID，2.5～30 個週期，1 萬多張）量的：圖案的形狀造成的 0.55 ÷ 週期數²；雜訊造成的 2.5 ×（雜訊 ÷ 振幅）÷ 週期數 ÷ √點數。"""
    N, ny = L * f0, 0.5 * n0 / L                                             # 週期數、量到的點看得到的最高頻率
    high = (f > 0.5 * ny) & (f <= ny)
    floor = float(np.median(spec[high])) if high.sum() > 8 else 0.0
    peak = float(spec[int(np.argmin(np.abs(f - f0)))])
    rough = floor / np.sqrt(np.log(2) * 0.375 * n0) / (2 * peak / (0.5 * n0)) if peak > 0 else 1.0      # 雜訊 ÷ 振幅（Hann 窗：Σw = n/2、Σw² = 3n/8）
    return float(np.hypot(0.55 / N ** 2, 2.5 * rough / (N * np.sqrt(n0))))


def _osc_peak(xu, yu, L, w, pw, n0=None):
    """均勻取樣的訊號：減掉寬度 w 的平滑、Hann 窗、補零 16 倍的 FFT，× f^pw 之後最高的峰（至少 2 個週期），拋物線找峰頂。"""
    n = xu.size
    a = yu - envelope(xu, yu, w)
    a = (a - np.nanmean(a)) * np.hanning(n)
    m = 16 * n
    spec = np.abs(np.fft.rfft(a, m))
    f, plain = np.fft.rfftfreq(m, d=(xu[1] - xu[0])), spec
    if pw:
        spec = np.maximum(spec - 1.5 * np.median(spec[f > 0.5 * f[-1]]), 0.0) * f ** pw
    sel = f >= 2.0 / L
    if not sel.any() or not np.isfinite(spec[sel]).any() or spec[sel].max() <= 0:
        return None
    k = int(np.where(sel)[0][np.argmax(spec[sel])])
    dk = 0.0
    if 0 < k < f.size - 1:
        a0, a1, a2 = spec[k - 1], spec[k], spec[k + 1]
        den = a0 - 2 * a1 + a2
        dk = 0.5 * (a0 - a2) / den if den < 0 else 0.0
    f0 = float(f[k] + dk * (f[1] - f[0]))
    if f0 <= 0:
        return None
    if pw and 0 < k < f.size - 1 and min(spec[k - 1:k + 2]) > 0:              # 乘上 f^pw 會把峰頂往高頻推（ΔB 偏小，大約 0.55 ÷ 週期數² ）：照峰的寬度推回去（v2.205.0）
        a0, a1, a2 = np.log(spec[k - 1:k + 2])
        bend = (a0 - 2 * a1 + a2) / (f[1] - f[0]) ** 2 + pw / f0 ** 2
        if bend < 0:
            f0 = max(f0 + pw / (f0 * bend), 0.8 * f0)
    dB = 1.0 / f0
    n0 = n if n0 is None else min(int(n0), n)
    return dict(dB=dB, d_dB=dB * _osc_error(f, plain * (n0 / n), f0, L, n0), f=f0, spec_f=f, spec_a=spec)


def no_period(x, ic, lo=None, hi=None, unit=""):
    """osc_period 沒有給週期的原因：看不到干涉時一句說明；其他（範圍裡不到 2 個週期、點太少）→ 空白。"""
    from ..core import fraun
    from ._common import fraunhofer_fit
    x, ic = np.asarray(x, float), np.abs(np.asarray(ic, float))
    use = np.isfinite(x) & np.isfinite(ic) & (x >= (-np.inf if lo is None else lo)) & (x <= (np.inf if hi is None else hi))
    if use.sum() < 12 or fraun.seen(x[use], ic[use]):
        return ""
    f = fraunhofer_fit(x[use], ic[use])
    return fraun.lone(x[use], ic[use], f["dB"] if f else None, unit)


MANY = 6                                         # 範圍裡有這麼多個週期，FFT 就可以信（隨機試：六個以上 95～100 % 對，兩三個的大多是錯的）


def check_period(x, ic, q, unit="", lo=None, hi=None):
    """FFT 的週期和「照整個圖案擬合」（core/fraun）對一下（v2.179.0）→ (要用的 ΔB, 說明, 不可信的原因)。
    磁場範圍裡只有兩三個振盪時，FFT 會被兩倍寬的中央峰帶著走：標準的 |sinc|、週期 4 mT 掃 ±10 mT，它說 7.2 mT 而且說可靠。"""
    if not q:
        return None, "", ""
    from ..core import fraun
    from ._common import fraunhofer_fit
    x, ic = np.asarray(x, float), np.abs(np.asarray(ic, float))
    span = np.isfinite(x) & (x >= (-np.inf if lo is None else lo)) & (x <= (np.inf if hi is None else hi))
    use = span & np.isfinite(ic)
    few = f"只描到 {int(use.sum())}／{int(span.sum())} 個磁場，週期看不準" if use.sum() < 0.5 * span.sum() else ""
    if use.sum() >= 12 and not few and np.ptp(x[use]) >= MANY * q["dB"]:       # 範圍裡有很多個振盪：FFT 就很準（說不確定的，Ic² 也是這個週期才算）
        again = None if q.get("sure", True) else fraun.beat(x[use], ic[use] / np.max(ic[use]))
        if q.get("sure", True) or (again and abs(again / q["dB"] - 1) < 0.1):
            q["sure"] = True
            return q["dB"], "", ""
    f = fraunhofer_fit(x, ic, lo, hi)
    if f is None or f["n"] < 9:
        return q["dB"], "", few
    s = fraun.spread(f["x"], f["y"], f["dB"], f["B0"])
    if fraun.like_squid(s):                                  # 只有兩邊有電流的：FFT 看到的就是兩邊的距離，和整個寬度本來就差一點
        return q["dB"], f"電流集中在兩邊（像 SQUID）：這是兩邊的距離對應的週期；整個寬度對應的 ΔB 大約 {s['dB']:.4g} {unit}（看「超電流分布 J(x)」）", few
    if abs(np.log(q["dB"] / s["dB"])) <= 0.15:               # 兩種做法一樣
        q["sure"] = q.get("sure", True) or not (few or fraun.width_doubt(s, f["dB"], unit))
        return q["dB"], "", few
    why = fraun.width_doubt(s, f["dB"], unit) or few or (f["why"] if s["how"] == "even" else "")
    return s["dB"], f"FFT 說 {q['dB']:.4g} {unit}，但和整個圖案對不上（範圍裡的振盪太少，中央的峰是兩倍寬，FFT 會被它帶著走）：改用照圖案擬合的 {s['dB']:.4g} {unit}", why


def ic_for_period(y, p):
    """算週期要用的 |Ic|；包絡選「Fraunhofer 理論曲線」時要看的是偏離理論的部分有沒有週期 → None（照舊用殘差）。"""
    return None if p.get("env_method") == ENV_METHODS[2] else np.abs(np.asarray(y, float))


def unsure(q):
    """接在週期後面的文字：不可靠時提醒。"""
    return "" if not q or q.get("sure", True) else "（⚠ 不確定：頻譜有好幾個差不多高的峰，看「振盪的頻譜」或把磁場範圍改一下）"


SEGMENTS = ["不分段", "中央 lobe、左邊、右邊（照最大的 lobe 兩邊的谷底分）", "等分成 3 段"]


def fft_segments(x, y, mode):
    """把磁場切成幾段（自動，不用手動拖）：[(名稱, 下限, 上限), …]。
    中央 lobe：|Ic| 先平滑（寬 = 範圍 / 6），從最大值往兩邊走到第一個谷底；找不到谷底就用最大值 ± 範圍 / 6。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 12 or mode not in SEGMENTS[1:]:
        return []
    xs, ys = x[ok], np.abs(y[ok])
    o = np.argsort(xs)
    xs, ys = xs[o], ys[o]
    lo, hi = float(xs[0]), float(xs[-1])
    L = hi - lo
    if mode == SEGMENTS[2]:
        return [("左 1/3", lo, lo + L / 3), ("中 1/3", lo + L / 3, lo + 2 * L / 3), ("右 1/3", lo + 2 * L / 3, hi)]
    sm = envelope(xs, ys, L / 6.0)
    k0 = int(np.nanargmax(sm))
    a, b = k0, k0
    while a > 0 and sm[a - 1] <= sm[a]:
        a -= 1
    while b < len(sm) - 1 and sm[b + 1] <= sm[b]:
        b += 1
    xa = xs[a] if a > 0 else xs[k0] - L / 6
    xb = xs[b] if b < len(sm) - 1 else xs[k0] + L / 6
    xa, xb = max(lo, float(xa)), min(hi, float(xb))
    if xb - xa < L / 10:
        xa, xb = max(lo, xs[k0] - L / 6), min(hi, xs[k0] + L / 6)
    return [("左邊", lo, xa), ("中央 lobe", xa, xb), ("右邊", xb, hi)]


def segment_periods(x, y_osc, y_ic, mode, ic=None):
    """每一段的週期：[(名稱, 下限, 上限, osc_period 結果或 None), …]。ic：見 osc_period。"""
    return [(n, a, b, osc_period(x, y_osc, a, b, ic)) for n, a, b in fft_segments(x, y_ic, mode)]


@lru_cache(maxsize=8192)
def gate_values(name):
    """實驗名稱裡的閘極電壓：(V_BG, V_TG)（認 BG / TG 開頭；沒有的話照名稱裡的順序；沒有就 None）。"""
    from .ic_overlay import name_settings
    vals = [(k.upper(), v) for k, v, u in name_settings(name or "") if u.upper().endswith("V") or not u]
    bg = next((v for k, v in vals if k.startswith("BG") or "BACK" in k), None)
    tg = next((v for k, v in vals if k.startswith("TG") or "TOP" in k), None)
    rest = [v for k, v in vals if not (k.startswith("BG") or "BACK" in k or k.startswith("TG") or "TOP" in k)]
    if bg is None and rest:
        bg = rest.pop(0)
    if tg is None and rest:
        tg = rest.pop(0)
    return bg, tg


def sweep_note(I_row):
    """快軸怎麼掃：從 −I 往 +I 掃時，I<0 那邊其實是回到超導（retrapping），不是切換（switching）。"""
    r = np.asarray(I_row, float)
    r = r[np.isfinite(r)]
    if r.size < 3:
        return ""
    d = np.diff(r)
    if (d > 0).all() and r[0] < 0 < r[-1]:
        return ("電流從 −I 往 +I 掃：I>0 那條是切換電流（switching），I<0 那條是回到超導的電流（retrapping，通常比較小），"
                "兩邊不對稱是正常的")
    if (d < 0).all() and r[0] > 0 > r[-1]:
        return "電流從 +I 往 −I 掃：I<0 那條是切換電流（switching），I>0 那條是回到超導的電流（retrapping）"
    if ((d > 0).any() and (d < 0).any()) and r[0] * r[-1] >= 0 and abs(r[0]) < 0.2 * np.max(np.abs(r)):
        return "電流從 0 往外掃（或來回掃）：兩邊都是切換電流"
    return ""


def env_width(p, x):
    """包絡寬度（顯示單位）：空白 = 掃描範圍的 1/8。"""
    w = to_float(p.get("env_w"))
    if w is None or w <= 0:
        xs = np.asarray(x, float)
        xs = xs[np.isfinite(xs)]
        w = (float(xs.max() - xs.min()) / 8.0) if xs.size > 1 else 0.0
    return w


_EDGES = {}                      # 描過的邊界（每張很小）：背景先算好，畫的時候直接拿（v2.205.0；以前每畫一次重描一次，大張的圖 0.1～0.4 秒）


def _edges_of(m, p):
    """描一張圖的邊界，算過的留著。給自己一份淺的複製：手動移過、排除的只改自己的（apply_exclude 不動原本的陣列）。"""
    how = (p.get("edge_method", METHODS[0]), float(p.get("edge_thr") or 0.05) * 1e-3, float(p.get("edge_min_step") or 0.0), int(p.get("edge_track") or 0),
           int(p.get("edge_despike") or 0), int(p.get("edge_smooth") or 0), 1 if is_slope(m) else 0)
    I, V = m.fast.values, LM.extended(m)
    return dict(_cached(("edges", _fingerprint(I, V)) + how, lambda: trace_edges(I, V, *how), _EDGES, 40))


def _warm(items, p, progress):
    """描邊、「有沒有兩種 Ic」先在背景算好，畫面不會停住。"""
    from ._small import note
    for k, it in enumerate(items):
        progress(k, len(items), f"描邊 run {it.run_id}")
        try:
            extract(it, p)
            note(sharp(it).map2d(), {}, it.run_id, page=2)
        except ValueError:                                                   # 不是這種資料：畫的時候會說原因
            continue


def extract(it, p, shift=None):
    """一筆 → dict(v=View, S=磁場（顯示單位）, p, n（SI；n 是負的）, fp, fn, note, env_w, own=這一筆另外設的)。
    shift：以自己的 B₀ 為原點（None = 照 p["center"]）。描邊設定：共用的 + 「每一筆另外設」裡這一筆的。"""
    own = parse_per_run(p.get("edge_per_run", "")).get(int(it.info.run_id), {})
    p = run_params(p, it.info.run_id)
    v = load_view(it, bool(p.get("center")) if shift is None else bool(shift))
    m = v.m
    if m.mode != "current_bias":
        raise ValueError(f"run {it.run_id} 不是「施加電流、量電壓」的 2D 資料，描不出切換電流的邊界")
    tr = _edges_of(m, p)
    S = np.asarray(v.s_axis, float)
    for q in LM.missed(it):                                                  # 整列都沒有電壓的：不是不超導，是電流沒掃到（v2.206.0）
        if q.get("low"):
            continue
        key = "fp" if q["side"] > 0 else "fn"
        tr[key] = np.where(q["on"] & (tr[key] > 0), 5, tr[key]) if len(tr[key]) == len(q["on"]) else tr[key]
    home = homes(m, it.info.run_id)
    apply_exclude(tr, home, p.get("edge_exclude", ""), p.get("edge_fix", ""))
    return dict(v=v, S=S, home=home, p=tr["p"], n=tr["n"], fp=tr["fp"], fn=tr["fn"], wp=tr["wp"], wn=tr["wn"],
                raw_p=tr["raw_p"], raw_n=tr["raw_n"], mp=tr["mp"], mn=tr["mn"], note=sweep_note(m.fast.values[0]), own=own,
                env_w=env_width(p, S), start=(tr.get("start_p"), tr.get("start_n")), bin=tr["bin"], step=tr["step"])


def grid_text(ex):
    """一格多大、有沒有先平均：Ic 大約準到這個程度。"""
    if not np.isfinite(ex.get("step", np.nan)):
        return ""
    from ._common import fmt_current
    b = int(ex.get("bin") or 1)
    return f"Ic 大約準到一格電流（{fmt_current(ex['step'])}" + (f"；電流點很密或雜訊大，每 {b} 點先平均成一格" if b > 1 else "") + "）"


def flags_text(fl):
    c = {k: int((np.asarray(fl) == k).sum()) for k in (0, 1, 2, 3, 4, 5)}
    parts = [f"{c[0]} 列有描到"]
    parts += [f"{c[k]} 列{FLAG_TEXT[k]}" for k in (1, 5, 2, 3, 4) if c[k]]
    return "，".join(parts)


@analysis("2D", NAME, group=GROUP, icon="⌇", order=140, multi=False, needs_sc="Ic", modes=("current_bias",), conditions=("field",), compute=_warm,
          params=[
    P("side", "擷取哪一邊", SIDES[0], SIDES, tip="I>0 實線（橘）、I<0 實線（灰）；虛線是平滑的包絡"),
    *edge_params(),
    *fft_range_params(),
    P("right", "右邊畫", RIGHTS[0], RIGHTS,
      tip="擷取出來的 Ic(B)：I<0 畫成 |Ic−|，和 I>0 疊在一起比；振盪：減掉平滑的包絡，只看干涉的起伏"),
    P("center", "以自己的 B₀（Ic 最大處）為原點", False, raw=False, tag="B − B₀", section=B0_SECTION,
      tip="不同 Vg 的剩磁不一樣時對齊中央；只掃一邊的照原始數據"),
    P("range", "色階範圍", RANGES[0], RANGES, section="色階"),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section="色階"),
    cmap_param("hot", section="色階"),
], help="一筆 IV vs 磁場的 2D 資料：描出 I>0、I<0 的 Ic 邊界（干涉圖案，實線）和平滑的包絡（虛線），"
        "右邊畫擷取出來的 Ic(B) 或振盪；⇩ CSV 存出來。好幾個 Vg 一起比用「多筆 Ic(B) 疊圖」（同樣的描邊設定）。")
def ic_edges(fig, items, p):
    it = items[0]
    ex = extract(it, p)
    v = ex["v"]
    side = p.get("side", SIDES[0])
    want_p, want_n = side != SIDES[2], side != SIDES[1]
    S, F, D, zlabel, _sc = derivative_view(EO.shown(v), int(p.get("edge_smooth") or 0))
    under = None
    if p.get("_log"):                                    # v2.160.0：處理列的 log₁₀ 只影響色圖顏色，邊界照原本的 V 描
        D, zlabel, under = log_after(D, zlabel)
    right = p.get("right", RIGHTS[0])
    has_right = right != RIGHTS[2]
    gs = fig.add_gridspec(1, 2 if has_right else 1, width_ratios=[1.35, 1] if has_right else [1])
    ax = fig.add_subplot(gs[0, 0])
    add_map(fig, ax, S, F, D, p.get("cmap", "hot"), color_limits(D, p["range"], p["vmin"], p["vmax"]), zlabel, under=under)
    x = ex["S"]
    fs = v.f_scale or 1.0
    w = ex["env_w"]
    rid = it.info.run_id
    if np.isfinite(x).any():
        ax._lta_last_scan = ("v", float(x[np.isfinite(x)][-1]))      # 量測中：最新量到的那一條（介面畫細線）
    sym = M.plain(M.symbol(v.m.slow.name, v.m.slow.unit))
    curves, cards, lines, env_notes, pick_pts, doubt = {}, [], [], [], [], {}
    for key, sgn, want, col, lab in (("p", 1, want_p, COL_P, "I>0"), ("n", -1, want_n, COL_N, "I<0")):
        if not want:
            continue
        y = ex[key]
        env_a, how = make_env(x, np.abs(y), p, w)                     # 包絡用 |Ic| 算（谷底連線在 I<0 也對）
        env = sgn * env_a
        env_notes.append(f"{lab} {how}")
        curves[key] = (y, env)
        ax.plot(x, y / fs, "-", color=col, lw=1.2, label=f"邊界（{lab}）")
        weak = np.asarray(ex["w" + key], bool) & np.isfinite(y)
        strong = ~np.asarray(ex["w" + key], bool) & np.isfinite(y)
        # 描邊的品質（v2.65.0）：可靠的點實心、邊界不明顯的空心；你排除的紅色 ×（點一下放回）
        ax.plot(x[strong], y[strong] / fs, "o", ms=2.6, color=col, mec=col, ls="none", gid="nohover")
        if weak.any():
            ax.plot(x[weak], y[weak] / fs, "o", ms=3.2, mfc="none", mec=col, mew=0.9, ls="none", gid="nohover",
                    label=f"邊界不明顯（{lab}）")
        exc = (np.asarray(ex["f" + key]) == 4) & np.isfinite(ex["raw_" + key])
        if exc.any():
            crossed(ax, x[exc], ex["raw_" + key][exc] / fs, label="你排除的（點一下放回）" if key == "p" or not want_p else None)
        moved = np.asarray(ex["m" + key], bool) & np.isfinite(y)
        for j in np.where(moved)[0]:                                  # 手動移過的：◆，可以再拖、方向鍵細調、右鍵恢復自動
            pid = point_id(ex["home"][j][0], sgn, ex["home"][j][1])
            mk, = ax.plot([x[j]], [y[j] / fs], "D", ms=5, color=col, mec="white", mew=0.9, ls="none", zorder=9, gid="nohover")
            mk.lta_drag = _fix_drag(pid, rid, fs, (ex.get("step") or 0.0) / fs / 5)
        for j in np.where(np.isfinite(y) | exc)[0]:
            yy = y[j] if np.isfinite(y[j]) else ex["raw_" + key][j]
            pick_pts.append((float(x[j]), float(yy / fs), point_id(ex["home"][j][0], sgn, ex["home"][j][1]), ax, bool(moved[j])))
        if np.isfinite(env).any():
            ax.plot(x, env / fs, "--", color=col, lw=1.4, label=f"包絡（{lab}）")
        fl = ex["f" + key]
        nw = int(weak.sum())
        lines.append(f"{lab}：{flags_text(fl)}" + (f"（其中 {nw} 列邊界不明顯，空心）" if nw else "")
                     + (f"，{int(moved.sum())} 列是你移的（◆）" if moved.any() else "")
                     + f"；最大 |Ic| = {fmt_current(np.nanmax(np.abs(y)) if np.isfinite(y).any() else np.nan)}")
        if np.isfinite(y).any():
            cards.append((f"|Ic{'+' if key == 'p' else '−'}| 最大", fmt_current(float(np.nanmax(np.abs(y))))))
    if grid_text(ex):
        lines.append(grid_text(ex))
    from ._small import note as two_kinds
    lines += two_kinds(sharp(items[0]).map2d(), p, rid, page=2)                 # v2.205.0：描邊描的是最亮的那條，先跳的小台階在另一頁
    ax.set_title(f"run {rid}：Ic 邊界（描錯的點：上下拖 = 移動、點一下 = 排除）", fontsize=10)
    ax.set_xlabel(v.s_label)
    ax.set_ylabel(v.f_label)
    legend_under(ax, 0.5 if has_right else 0.9)                       # v2.144.0：放在圖下面（以前在左下角，蓋住 I<0 的點）
    unit_s = v.s_label.rsplit('(', 1)[-1].rstrip(')') if '(' in v.s_label else ''
    periods, periods_all = {}, {}
    f_lo, f_hi = to_float(p.get("fft_lo")), to_float(p.get("fft_hi"))
    ranged = f_lo is not None or f_hi is not None
    for key, (y, env) in curves.items():                              # 振盪的週期（FFT；可以只用一段磁場）
        periods[key] = osc_period(x, np.abs(y) - np.abs(env), f_lo, f_hi, ic_for_period(y, p))
        periods_all[key] = osc_period(x, np.abs(y) - np.abs(env), ic=ic_for_period(y, p)) if ranged else periods[key]
    seg_mode = p.get("fft_seg", SEGMENTS[0])
    segs = {key: segment_periods(x, np.abs(y) - np.abs(env), np.abs(y), seg_mode, ic_for_period(y, p)) for key, (y, env) in curves.items()}
    seg_cols = ["#a78bfa", "#34d399", "#fbbf24", "#60a5fa"]
    first = next(iter(segs.values()), [])
    for k_, (nm, a_, b_, _q) in enumerate(first):                     # 色圖上標出每一段（用第一邊的分法）
        ax.axvspan(a_, b_, ymin=0.955, ymax=1.0, color=seg_cols[k_ % 4], alpha=0.9, lw=0, gid="nohover")
        ax.text(0.5 * (a_ + b_), 0.977, nm, transform=ax.get_xaxis_transform(), ha="center", va="center", fontsize=6.5,
                gid="nohover")
    if ranged:                                                        # 色圖上標出 FFT 用的那一段
        xa = x[np.isfinite(x)]
        ax.axvspan(f_lo if f_lo is not None else xa.min(), f_hi if f_hi is not None else xa.max(),
                   color="#2563eb", alpha=0.10, lw=0, gid="nohover")
    if has_right and right == RIGHTS[3]:                              # 振盪的頻譜：橫軸 1/ΔB，峰的位置 = 週期
        axr = fig.add_subplot(gs[0, 1])
        for key, q in periods.items():
            col, lab = (HU.PLUS, "I>0") if key == "p" else (HU.MINUS, "I<0")
            if q is None:
                continue
            a_ = q["spec_a"] / (np.nanmax(q["spec_a"][q["spec_f"] >= 0.5 * q["f"]]) or 1.0)
            axr.plot(q["spec_f"], a_, "-", color=col, lw=1.2,
                     label=f"{lab}{'（選的那段）' if ranged else ''}（ΔB = {q['dB']:.4g} {unit_s}）")
            axr.axvline(q["f"], color=col, ls=":", lw=1)
            for k_, (nm, a_, b_, qs) in enumerate(segs.get(key, [])):   # 每一段一條細線
                if qs is not None and key == next(iter(segs)):
                    sa = qs["spec_a"] / (np.nanmax(qs["spec_a"][qs["spec_f"] >= 0.5 * qs["f"]]) or 1.0)
                    axr.plot(qs["spec_f"], sa, "-", color=seg_cols[k_ % 4], lw=0.9, alpha=0.9,
                             label=f"{nm}（ΔB = {qs['dB']:.4g}）")
            qa = periods_all.get(key)
            if ranged and qa is not None:                             # 全部的（虛線）一起比
                aa = qa["spec_a"] / (np.nanmax(qa["spec_a"][qa["spec_f"] >= 0.5 * qa["f"]]) or 1.0)
                axr.plot(qa["spec_f"], aa, "--", color=col, lw=0.9, alpha=0.6,
                         label=f"{lab}（全部）（ΔB = {qa['dB']:.4g} {unit_s}）")
        fmax = max([3.0 * q["f"] for q in periods.values() if q]
                   + [1.6 * qs["f"] for lst in segs.values() for *_r, qs in lst if qs] or [1.0])
        axr.set_xlim(0, fmax)
        axr.set_ylim(0, 1.15)
        axr.set_xlabel(f"1 / ΔB (1/{unit_s})" if unit_s else "1 / ΔB")
        axr.set_ylabel("振盪的頻譜（最大 = 1）")
        axr.set_title("振盪的頻譜（FFT）：有兩個峰 = 兩個週期", fontsize=10)
        if any(periods.values()):
            axr.legend(fontsize=7)
    elif has_right:
        axr = fig.add_subplot(gs[0, 1])
        allv = np.concatenate([np.abs(c[0]) for c in curves.values()]) if curves else np.array([np.nan])
        cs, cu = current_unit(allv)
        for key, (y, env) in curves.items():
            col, lab = (HU.PLUS, "Ic+") if key == "p" else (HU.MINUS, "|Ic−|")
            ya, ea = np.abs(y), np.abs(env)
            wk = np.asarray(ex["w" + key], bool)
            yy = ya if right == RIGHTS[0] else ya - ea
            axr.plot(x, yy / cs, "-", lw=1.0, color=col, label=lab if right == RIGHTS[0] else f"{lab} − 包絡")
            axr.plot(x[~wk], yy[~wk] / cs, "o", ms=2.5, color=col, ls="none", gid="nohover")
            if wk.any():
                axr.plot(x[wk], yy[wk] / cs, "o", ms=3, mfc="none", mec=col, ls="none", gid="nohover")
            if right == RIGHTS[0] and np.isfinite(ea).any():
                axr.plot(x, ea / cs, "--", lw=1.4, color=col, label=f"{lab} 包絡")
        if right == RIGHTS[1]:
            axr.axhline(0, color="k", lw=0.6, alpha=0.5)
        axr.set_xlabel(v.s_label)
        axr.set_ylabel((f"Ic ({cu})" if right == RIGHTS[0] else f"Ic − 包絡 ({cu})"))
        axr.set_title("擷取出來的 Ic(B)（空心 = 邊界不明顯）" if right == RIGHTS[0] else "振盪（Ic − 包絡）", fontsize=10)
        if curves:
            legend_under(axr, 0.38)
    head = [f"描邊：{p.get('edge_method', METHODS[0])}；超導才描 (R_n − R_s)/R_n ≥ {float(p.get('edge_min_step') or 0):g}；"
            f"往兩邊追 ±{int(p.get('edge_track') or 0)} 點；拿掉突出的點 ±{int(p.get('edge_despike') or 0)} 列",
            f"包絡（沿 {sym}，{unit_s}）：" + "；".join(env_notes)]
    seg_rows = []
    for key, lst in segs.items():                                     # 自動分段：每一段的 ΔB
        if not lst:
            continue
        parts = []
        for nm, a_, b_, qs in lst:
            parts.append(f"{nm}（{a_:.4g} ~ {b_:.4g}）" + (f" ΔB = {qs['dB']:.4g} ± {qs['d_dB']:.2g}" + ("" if qs["sure"] else "（⚠ 不確定）") if qs else " 太短（不到 2 個週期）"))
            seg_rows.append(["I>0" if key == "p" else "I<0", nm, f"{a_:.6g}", f"{b_:.6g}",
                             f"{qs['dB']:.6g}" if qs else "", f"{qs['d_dB']:.3g}" if qs else ""])
        head.append(f"{'I>0' if key == 'p' else 'I<0'} 各段的週期（{unit_s}）：" + "；".join(parts))
    if ex.get("own"):
        head.append(f"run {rid} 用自己的描邊設定（「每一筆另外設」）：" + format_per_run({rid: ex["own"]}).split(": ", 1)[-1])
    for key, (y, env) in curves.items():
        q = periods.get(key)
        none = no_period(x, y, f_lo, f_hi, unit_s) if q is None and M.is_field(v.m.slow.name, v.m.slow.unit) and ic_for_period(y, p) is not None else ""
        if none:
            head.append(f"{'I>0' if key == 'p' else 'I<0'}：{none}")
            cards.append((f"ΔB（{'I>0' if key == 'p' else 'I<0'}）", "沒有看到干涉"))
        if q is not None:
            dB, said, why = check_period(x, y, q, unit_s, f_lo, f_hi) if ic_for_period(y, p) is not None else (q["dB"], "", "")
            A = PHI0 / (dB * v.s_scale) * 1e12 if dB > 0 else np.nan
            rng = (f"（只用 {f_lo if f_lo is not None else '…'} ~ {f_hi if f_hi is not None else '…'} {unit_s}）" if ranged else "")
            head.append(f"{'I>0' if key == 'p' else 'I<0'} 振盪的週期（{'FFT' if dB == q['dB'] else '照圖案擬合'}）{rng}：ΔB = {dB:.4g}"
                        + (f" ± {q['d_dB']:.2g}" if dB == q["dB"] else "") + f" {unit_s}，有效面積 Φ₀/ΔB = {A:.4g} μm²" + (unsure(q) if dB == q["dB"] else ""))
            head += [f"　{said}"] if said else []
            head += [f"　⚠ 這個 ΔB 不可信：{why}"] if why else []
            qa = periods_all.get(key)
            if ranged and qa is not None:
                head.append(f"　全部的磁場：ΔB = {qa['dB']:.4g} ± {qa['d_dB']:.2g} {unit_s}"
                            f"（差 {(q['dB'] - qa['dB']) / qa['dB'] * 100:+.1f} %）")
            cards.append((f"ΔB（{'I>0' if key == 'p' else 'I<0'}）", f"{dB:.4g} {unit_s}"))
            if why or (dB == q["dB"] and unsure(q)):
                doubt[cards[-1][0]] = why or "頻譜有好幾個差不多高的峰，不確定是哪一個"
    if ex["note"]:
        head.append("ⓘ " + ex["note"])
    if v.note:
        head.append(v.note)
    rows = []
    envs = {k: c[1] for k, c in curves.items()}
    for j in range(len(x)):
        def g(a):
            return "" if a is None or not np.isfinite(a[j]) else f"{a[j]:.6g}"

        def note(key, want):
            if not want:
                return ""
            t = FLAG_TEXT.get(int(ex["f" + key][j]), "")
            if not t and ex["m" + key][j]:
                return "手動移的"
            return t or ("邊界不明顯" if ex["w" + key][j] else "")
        rows.append([f"{x[j]:.6g}", g(ex["p"] if want_p else None), g(envs.get("p")),
                     g(ex["p"] - envs["p"] if "p" in envs else None), note("p", want_p),
                     g(ex["n"] if want_n else None), g(envs.get("n")),
                     g(ex["n"] - envs["n"] if "n" in envs else None), note("n", want_n)])
    export = {"ic_edges": ([v.s_label, "Ic+ (A)", "包絡+ (A)", "振盪+ (A)", "I>0 註記",
                            "Ic- (A)", "包絡- (A)", "振盪- (A)", "I<0 註記"], rows)}
    if seg_rows:
        export["fft_segments"] = (["邊", "段", f"下限 ({unit_s})", f"上限 ({unit_s})", f"dB ({unit_s})", "d_dB"], seg_rows)
    actions = [("→ 好幾個 Vg 疊在一起（多筆 Ic(B) 疊圖，同樣的描邊）",
                lambda app: app._guide().goto_feature(app, OVERLAY_NAME)),
               (f"✎ 只有 run {rid} 另外設描邊…", lambda app, r_=rid, q_=dict(p), it_=it: edit_run_override(app, r_, q_, it_))]
    if ex.get("own"):
        actions.append((f"↺ run {rid} 用回共用的描邊設定", lambda app, r_=rid: set_run_override(app, r_, None)))
    actions += [("⇩ 存排除的點和每一筆另外設…", lambda app: app.export_edge_settings()),
                ("⇧ 讀回排除的點…", lambda app: app.import_edge_settings())]
    file_cards = [(f"run {it.info.run_id} {k}", t) for k, t in cards]
    n_exc = sum(len(r_) for (r0, _s), r_ in parse_exclude(p.get("edge_exclude")).items() if r0 == rid)
    if n_exc:
        actions.append((f"↺ 放回 run {rid} 排除的 {n_exc} 個點", lambda app, r_=rid: app.set_params(
            {"edge_exclude": ", ".join(t for t in str(app.current_param("edge_exclude") or "").replace("，", ",").split(",")
                                       if t.strip() and not t.strip().replace("−", "-").startswith((f"{r_}+", f"{r_}-")))},
            f"放回 run {r_} 排除的點（Ctrl+Z 復原）")))
    n_fix = sum(len(r_) for (r0, _s), r_ in parse_fix(p.get("edge_fix")).items() if r0 == rid)
    if n_fix:
        actions.append((f"↺ run {rid} 移過的 {n_fix} 個點恢復自動", lambda app, r_=rid: app.set_params(
            {"edge_fix": ", ".join(t.strip() for t in str(app.current_param("edge_fix") or "").replace("，", ",").split(",")
                                   if t.strip() and not t.strip().replace("−", "-").startswith((f"{r_}+", f"{r_}-")))},
            f"run {r_} 移過的點恢復自動（Ctrl+Z 復原）")))
    if want_p and want_n:                                              # v2.162.0：有一邊是平的／兩邊對不對稱，提示一句（線照描）
        from ..core.sides import flat_side
        side_text, side_act = flat_side(it, v.m)
        lines += [side_text] if side_text else []
        actions += side_act
    marks = [("② 檢查", int(rid))]                                     # v2.68.0 步驟列：真的做完才打 ✓
    if any(np.isfinite(y_).any() for y_, _e in curves.values()):
        marks.append("① 描邊")
    if any(q_ for q_ in periods.values()):
        marks.append("③ 週期")
    return Result(text="\n".join(head + lines), cards=cards[:4], doubt=doubt, export=export, actions=actions, file_cards=file_cards, taken={rid: n_exc},
                  step_marks=marks,
                  pick=dict(ax=ax, key="edge_exclude", points=pick_pts, label="點", box=True,
                            move=lambda pid, yv, f_=fs: _fix_change(pid, yv * f_), moved=lambda pid: ("fix", pid)) if pick_pts else None,
                  span=dict(ax=ax, lo="fft_lo", hi="fft_hi", label="FFT 用的磁場範圍"),
                  hint="實線 = 描到的邊界（實心 = 可靠、空心 = 邊界不明顯）、虛線 = 包絡；"
                       "描錯的點：上下拖到對的位置（變 ◆，再點一下用 ↑ ↓ 細調、右鍵恢復自動）；點一下 = 排除、斜著拖 = 框選一段一次排除（Ctrl+Z 復原）；描得不好：調參數區「▪ 描邊」（❔ 有一步一步的說明）")


def _fix_change(pid, amp):
    """把 pid 移到 amp（A）要改的參數：{參數: fn(現在的文字) → 新文字}；原本排除的就放回來。"""
    return {"edge_fix": lambda old: set_fix(old, pid, amp), "edge_exclude": lambda old: without(old, pid)}


def _fix_drag(pid, rid, fs, step):
    from ..core.registry import Drag
    return Drag("edge_fix", rid, axis="y", value=lambda v, _old: _fix_change(pid, v * fs), group=("fix", pid), step=float(step) if np.isfinite(step) else 0.0,
                menu=[("恢復自動", lambda _old: {"edge_fix": lambda old: set_fix(old, pid, None)}),
                      ("排除這一點", lambda _old: {"edge_fix": lambda old: set_fix(old, pid, None),
                                              "edge_exclude": lambda old: merge_exclude(old, pid)})],
                tip=f"手動移過的點 {pid}：上下拖曳修改；點一下再按 ↑ ↓ 細調；右鍵恢復自動或排除")


def set_run_override(app, rid, values):
    """「每一筆另外設」裡 run 的那一段：values = {參數: 值}（None = 拿掉，用回共用的）。"""
    d = parse_per_run(app.current_param("edge_per_run") or "")
    if values:
        d[int(rid)] = dict(values)
    else:
        d.pop(int(rid), None)
    txt = format_per_run(d)
    app.set_params({"edge_per_run": txt}, (f"run {rid} 用自己的描邊設定" if values else f"run {rid} 用回共用的描邊設定")
                   + "（Ctrl+Z 復原）")
    return txt


def _vals_to_params(vals):
    out = {}
    for key, txt in vals.items():
        if key == "edge_method":
            out[key] = txt
            continue
        try:
            out[key] = int(float(txt)) if key in ("edge_track", "edge_despike", "edge_smooth") else float(txt)
        except (TypeError, ValueError):
            raise ValueError(f"「{txt}」不是數字")
    return out


def _edge_counts(ex, keys=("p", "n")):
    """描到 / 描不到 / 不明顯的列數（兩邊加起來）。"""
    got = sum(int(np.isfinite(ex[k]).sum()) for k in keys)
    miss = sum(int((~np.isfinite(ex[k])).sum()) for k in keys)
    weak = sum(int(np.asarray(ex["w" + k], bool).sum()) for k in keys)
    return got, miss, weak


def preview_edges(fig, it, p, vals):
    """預覽：左 = 現在的設定、右 = 新設定（vals），並排；每張標題寫描到 / 描不到 / 不明顯幾列。回傳新設定描到幾點。"""
    new = dict(p)
    new.update(_vals_to_params(vals))
    new["edge_per_run"] = ""                                          # 新設定就是這一筆的設定
    old = extract(it, p)
    ex = extract(it, new)
    axes = fig.subplots(1, 2, sharex=True, sharey=True)
    for ax, e, q, name in ((axes[0], old, run_params(p, it.info.run_id), "現在的設定"), (axes[1], ex, new, "新設定")):
        v = e["v"]
        S, F, D, zlabel, _sc = derivative_view(EO.shown(v), int(q.get("edge_smooth") or 0))
        if p.get("_log"):
            D, zlabel, _u = log_after(D, zlabel)
        add_map(fig, ax, S, F, D, p.get("cmap", "hot"), color_limits(D, p.get("range", RANGES[0]), p.get("vmin", 0),
                                                                      p.get("vmax", 1)), zlabel)
        x, fs = e["S"], v.f_scale or 1.0
        for key, col in (("p", COL_P), ("n", COL_N)):
            y, wk = e[key], np.asarray(e["w" + key], bool)
            ax.plot(x, y / fs, "-", color=col, lw=1.0)
            ax.plot(x[~wk], y[~wk] / fs, "o", ms=2.0, color=col, ls="none")
            if wk.any():
                ax.plot(x[wk], y[wk] / fs, "o", ms=2.6, mfc="none", mec=col, ls="none")
        got, miss, weak = _edge_counts(e)
        ax.set_title(f"{name}\n描到 {got}、描不到 {miss}、不明顯 {weak} 列", fontsize=8,
                     color="#1d4ed8" if name == "新設定" else "#374151")
        ax.set_xlabel(v.s_label, fontsize=8)
    axes[0].set_ylabel(ex["v"].f_label, fontsize=8)
    fig.suptitle(f"預覽 run {it.info.run_id}（左右比較，還沒有存）", fontsize=9)
    return _edge_counts(ex)[0]


def edit_run_override(app, rid, p, it=None):
    """小視窗：這一筆自己的描邊設定（預設 = 現在實際用的），按「好」寫進「每一筆另外設」；和共用的一樣的不寫。
    it：給預覽用（有的話視窗裡多一張圖和「👁 預覽」）。"""
    q = run_params(p, rid)
    fields = [("edge_method", "邊界怎麼定", q.get("edge_method", METHODS[0]), METHODS, METHOD_TIP),
              ("edge_thr", "電壓門檻 (mV)", q.get("edge_thr", 0.05), None, ""),
              ("edge_min_step", "超導才描：(R_n − R_s) / R_n 至少", q.get("edge_min_step", 0.15), None, ""),
              ("edge_track", "往兩邊追（點數）", q.get("edge_track", 8), None, ""),
              ("edge_despike", "拿掉突出的點（列數）", q.get("edge_despike", 3), None, ""),
              ("edge_smooth", "先沿電流平滑 V（點數）", q.get("edge_smooth", 0), None, "雜訊大的那筆試 3–5")]

    def ok(vals):
        out = {}
        for key, txt in vals.items():
            try:
                v = _vals_to_params({key: txt})[key]
            except ValueError:
                continue
            base = p.get(key)
            if key == "edge_method" and v != base or key != "edge_method" and (base is None or float(v) != float(base)):
                out[key] = v
        set_run_override(app, rid, out or None)
    return app.ask_fields(f"run {rid} 自己的描邊設定", fields, ok,
                          note=f"只改 run {rid}，其他筆照共用的設定（參數區「▪ 描邊」）。和共用的一樣的不會另外記。"
                               "之後在「每一筆另外設」看得到、也可以直接改文字。"
                               + ("按「👁 預覽」先看新設定描出來的線，滿意再按「好」。" if it is not None else ""),
                          **({"preview": lambda fig, vals: preview_edges(fig, it, p, vals)} if it is not None else {}))


# ---- v2.68.0：步驟列（使用者 2026-12-16「① 描邊 → ② 檢查 → ③ 週期 → ④ 多筆比較」）
# 每一步：(名稱, 只顯示的參數, 一鍵按鈕的開頭字, 進到這一步時改的參數, 跳到哪個功能)。參數區上面一排，點了只留那一步的參數和按鈕，看過的打勾；
# 「全部」= 原本的樣子。兩頁（描出 Ic 邊界、多筆 Ic(B) 疊圖）共用同一排：在另一頁的步驟點了就跳過去。
STEP_EDGE = ("side", "edge_method", "edge_thr", "edge_min_step", "edge_track", "edge_despike", "edge_smooth", "center",
             "range", "vmin", "vmax", "cmap")
STEP_CHECK = ("edge_exclude", "edge_fix", "edge_per_run", "env_method", "env_w", "right")
STEP_FFT = ("fft_lo", "fft_hi", "fft_seg", "env_method", "env_w", "right")
STEPS = [
    ("① 描邊", STEP_EDGE, ("→",), {}, None),
    ("② 檢查", STEP_CHECK, ("✎", "↺", "⇩", "⇧"), {"right": RIGHTS[0]}, None),
    ("③ 週期", STEP_FFT, ("→",), {"right": RIGHTS[3]}, None),
    ("④ 多筆比較", None, (), {}, OVERLAY_NAME),
]
ic_edges.steps = STEPS
ic_edges.steps_home = NAME
