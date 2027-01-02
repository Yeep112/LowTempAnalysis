"""圖上的字換成英文（v2.191.0，使用者 2026-12-28）：論文、報告的圖不用一個一個改。

做法：只在「畫的那一瞬間」換掉，畫完馬上換回中文（speak）。介面裡點圖例、拖標籤、記自己改的名字，靠的都是原本的字，換掉存著會對不上；
畫面、存圖、PDF、複製都是同一個 Figure.draw，所以都一樣。一行字要整行都翻得出來才換——你自己取的中文名稱照原樣，不會變成半中半英。
新的圖出現沒有翻譯的字：自我測試（check_figtext_v2191）會列出是哪一句，加進 WORDS。
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from functools import lru_cache, wraps

from . import mathsafe as MS

LANGS = {"zh": "中文", "en": "English"}
_CJK = re.compile("[\u4e00-\u9fff]")

# 照長的先換；{} 不用管數字：數字、單位、run 編號留在原地
WORDS = {
    # 軸、物理量
    "溫度": "temperature", "電流": "current", "頻率": "frequency", "平均振幅": "mean amplitude", "振幅": "amplitude", "相位": "phase", "次數": "count",
    "殘差": "residual", "量測值": "measured value", "間距": "spacing", "轉變電流": "transition current", "最大的 Ic": "largest Ic", "圓頂距離": "dome distance",
    "脊線高度": "ridge height", "脊線上的點": "ridge points", "沿著電荷中性線的高度": "height along the charge-neutrality line", "差": "difference",
    "去程 − 回程": "forward − backward", "（+）−（−）": "(+) − (−)", "（減掉背景）": " (background subtracted)", "（去程）": " (forward)", "（第一次）": " (1st sweep)", "（往上掃的）": " (up sweep)", "（往下掃的）": " (down sweep)", " − 背景": " − background",
    "（粗線）": " (thick line)", "（微分，左軸）": " (derivative, left axis)", "（曲線，右軸）": " (curve, right axis)", "（右軸）": " (right axis)", "右軸": "right axis", "左軸": "left axis",
    "run（照量的先後）": "run (in order measured)", "（反對稱化）": " (antisymmetrized)",
    # 正負、方向
    "I < 0 翻成正的": "I < 0 (flipped)", "I < 0 翻過來": "I < 0 (flipped)", "V < 0 翻過來": "V < 0 (flipped)", "I < 0，磁場也反過來": "I < 0, field also reversed",
    "（虛線 I < 0：電流、磁場都反過來）": " (dashed, I < 0: current and field both reversed)", "，B 反過來": ", B reversed",
    "往上掃": "sweep up", "往下掃": "sweep down", "去程": "forward", "回程": "backward", "實線：": "solid: ", "虛線：": "dashed: ", "升溫": "warming", "降溫": "cooling",
    "從正磁場過來": "coming from positive field", "從負磁場過來": "coming from negative field",
    # 描線、Ic
    "照 dV/dI 的峰": "from dV/dI peak", "照原始的 V": "from raw V", "原本的 0": "original 0", "外側停住的值": "outer plateau", "電壓門檻": "voltage threshold",
    "描出隨磁場變的那條": "traced edge that moves with field", "描邊": "edge tracing", "斜率變化最大": "largest slope change", "扣掉熱擾動": "thermal rounding removed", "疊圖：": "overlay: ", "包絡": "envelope", "邊界不明顯": "unclear edge", "邊界": "edge", "（描錯的點：上下拖 = 移動、點一下 = 排除）": "", "轉折點": "kink",
    "擷取出來的 Ic(B)（空心 = 邊界不明顯）": "extracted Ic(B) (open = unclear edge)", "接面（剛離開零電壓）": "junction (onset of voltage)", "bulk（不隨磁場動）": "bulk (field independent)",
    "接面最大": "junction maximum", "接面（|x| ≤ W/2）": "junction (|x| ≤ W/2)", "要讀的磁場": "fields read out", "固定磁場的 IV：▲ 往上走到、▼ 往下走到": "IV at fixed field: ▲ reached going up, ▼ going down",
    "；空心 I < 0": "; open: I < 0", "；紅圈 = 和描線對不上": "; red circle = off the trace",
    "Ic⁺ 大最多的磁場": "field where Ic⁺ exceeds most", "|Ic⁻| 大最多的磁場": "field where |Ic⁻| exceeds most", "最大的 Ic（照 dV/dI 的峰）": "largest Ic (from dV/dI peak)",
    "最大的 Ic（照原始的 V）": "largest Ic (from raw V)", "對閘極電壓": " vs gate voltage", "對溫度": " vs temperature", "對磁場": " vs field", "，照 dV/dI 的峰": ", from dV/dI peak", "，照原始的 V": ", from raw V",
    "靠相鄰溫度": "using neighbouring temperatures", "沒有看到超導轉變：不給 ": "no superconducting transition seen: not giving ",
    # 主要跳變之前的小台階、沒有配成對的（v2.205.0）
    "第一個 Ic（最先跳的）": "first Ic (small early step)", "第二個 Ic（主要跳上去的）": "second Ic (main jump)", "細點線：用第一個 Ic": "thin dotted: first Ic", "細點線：用第二個 Ic": "thin dotted: second Ic",
    "第一個 Ic": "first Ic", "第二個 Ic": "second Ic",
    "第一個 ": "first ", "第二個 ": "second ", "（最先跳的）": " (small early step)", "（主要跳上去的）": " (main jump)", "固定 ": "at ", " 的 Ic 對溫度": ": Ic vs temperature",
    "電流沒掃到 Ic（真正的更大）": "Ic beyond the sweep (true value is larger)", "電流從這裡開始掃（真正的更小）": "sweep starts here (true value is smaller)", "真正的更大（電流沒掃到）": "larger than this (not reached)",
    "電流沒掃到 Ic：至少這麼大": "current did not reach Ic: at least this large",
    "沒掃到 I⁺：真正的更大": "I⁺ not reached: true value is higher",
    "沒掃到 I⁻：真正的更小": "I⁻ not reached: true value is lower",
    "（沒有配對）": " (unpaired)", "，只有 I⁺": ", I⁺ only", "，只有 I⁻": ", I⁻ only",
    "細線：平均之前的每一張": "thin: each scan before averaging", "空心：用原始的 V 補的": "open: filled in from raw V", "空心：跳開的點，沒有算進去": "open: outliers, not used",
    "淡的點：反對稱化之前": "faint: before antisymmetrising", "（空心 = 不可信）": " (open: not reliable)",
    "淡色：只有一邊先跳一小步": "pale: small first step on one side only", "空心：先跳的那一小步": "open: small first step", "往回走": "return sweep", "翻過來的 |Ic⁻|": "mirrored |Ic⁻|", "建議的磁場": "suggested field", "分得出來的最小差": "smallest resolvable difference", "效率 η": "efficiency η", " 翻上來": " (flipped)",
    "方波可以用": "usable for square wave", "正中間": "middle",
    "（沒有 run ": " (without run ", "：缺另一種電流）": ": other current missing)", "沒有看到干涉（側峰）": "no interference (side lobes) seen", "中性點": "neutral point",
    # JDE
    "ΔI = I⁺ − I⁻：超導範圍多寬": "ΔI = I⁺ − I⁻: width of the superconducting range", "I⁺ + I⁻：正負不對稱多少（灰色裡面 = 和 0 分不出來）": "I⁺ + I⁻: asymmetry (gray: not distinguishable from 0)", "η：灰色裡面 = 和 0 分不出來": "η (gray: not distinguishable from 0)",
    "I⁺ + I⁻：正負不對稱多少（看二極體效應）": "I⁺ + I⁻: asymmetry (diode effect)",
    "看不出差": "no difference resolved", "有，磁場換邊就反號": "diode effect, odd in field", "有，還有一部分不反號": "diode effect, partly even in field", "有差，分不出是不是磁場造成的": "asymmetric, origin unclear",
    "有差，中心兩邊不夠對稱": "asymmetric, field range too one-sided", "混了遲滯，分不出來": "mixed with hysteresis", "，η ": ", η ", "η：灰色 = 分不出來": "η (gray: not resolved)",
    "η 對溫度（碰到 0 = 看不出來）": "η vs temperature (touching 0: not resolved)", "ΔI 最大對溫度": "largest ΔI vs temperature",
    "不隨磁場反號的部分": "part even in field", "你填的零磁場": "zero field (entered)", "對稱中心": "symmetry centre", "中間是補掃的": "re-scan in the middle", "±：每一趟差多少": "±: pass to pass", "電壓第一次離開 0 的地方（細線 = 大的那一跳）": "first departure from zero voltage (thin: large jump)",
    "先離開 0": "first departure", "，比電壓": ": voltage", "固定 ": "at ", "−I，磁場翻過來": "−I, field reversed", "I⁺ 和 |I⁻| 疊在一起（± = 每一趟差多少）": "I⁺ and |I⁻| (± = pass to pass)", "I⁺ 和 |I⁻| 疊在一起": "I⁺ and |I⁻|", "量到的電壓（點 = 描出來的 Ic）": "measured voltage (dots: traced Ic)",
    "的跳點（▲ 變大、▼ 變小）": " jumps (▲ up, ▼ down)", "的跳點": " jumps", "ΔI ÷ 各自的最大值：比形狀": "ΔI ÷ its own maximum: comparing shapes", "ΔI ÷ 最大": "ΔI ÷ max", "ΔI 最大": "ΔI max",
    "I⁺ + I⁻ 差最多": "largest |I⁺ + I⁻|", "對溫度：ΔI 最大、不對稱最大": "vs temperature: largest ΔI and asymmetry", "跳點在哪個磁場：直的往上 = 不隨溫度移": "field of each jump: vertical = does not move with temperature",
    "兩個圓頂的距離": "distance between the two domes", "和 Ic 成正比（電流自己的磁場）": "proportional to Ic (self-field)",
    "往上、往下掃拆成兩部分（淡色 = ±）": "up and down sweeps separated into two parts (shaded: uncertainty)",
    "往上、往下掃拆開的兩部分對溫度（誤差線 = 兩倍誤差）": "two parts from up and down sweeps vs temperature (error bars: 2 s.e.)",
    "不隨掃場方向變的": "same for both sweep directions",
    "跟著掃場方向換的": "reverses with sweep direction",
    "往上掃比往下掃多移多少": "shift of the up sweep relative to the down sweep",
    # JDE 的五頁（v2.230.0）
    "灰色裡面 = 和 0 分不出來": "inside the band: not resolved from 0",
    "灰 = 分不出來": "band: not resolved",
    "：正負差多少": ": asymmetry",
    "疊在一起（淡色 = ±）": "(shaded: ±)",
    "（淡色 = ±）": " (shaded: ±)",
    "I⁺ 和 |I⁻| 疊在一起（淡色 = ±）": "I⁺ and |I⁻| (shaded: ±)",
    "I⁺ 在上、I⁻ 在下": "I⁺ above, I⁻ below",
    "點 = 描出來的 Ic": "dots: traced Ic",
    "一個磁場一點：落在一條線上 = 跟著第一個動": "one point per field: on one line = follows the first jump",
    "上面沒有另一跳，或電流掃得不夠大": "no further jump, or the current range is too small",
    "這個溫度沒有看到上面那一跳": "no upper jump at this temperature",
    "上面那一跳對磁場（接面已經有電壓，不算 JDE）": "upper jump vs field (junction already resistive, not JDE)",
    "上面那一跳的正負差": "asymmetry of the upper jump",
    "上面那一跳": "upper jump",
    "（疊得起來 = 對稱）": " (overlap = symmetric)",
    "大小": "size",
    "磁滯": "hysteresis",
    "細線 = 每一趟": "thin: each pass",
    "大的那一跳之前電壓都是 0，又只有一個掃場方向：這一頁沒有東西可以比。": "No early departure and only one field-sweep direction: nothing to compare here.",
    "再反過來掃一次（掃場 notebook 的 BACK = 1），就拆得出二極體效應和卡住的磁通": "Sweep back as well to separate the diode effect from trapped flux.",
    "每個溫度都只有一趟：沒有好幾趟可以比。": "Only one pass per temperature: nothing to compare.",
    "同一個溫度多走幾趟（掃場 notebook 的 PASSES），一起選起來": "Take more passes at the same temperature and select them together.",
    "量的不是電壓，": "not a voltage map,",
    "畫不出正負拼起來的色圖": "no combined ±I map",
    "每個溫度都看不出整條移了多少": "shift not resolved at any temperature",
    "四張的嚴格檢查：電流、磁場、掃的方向一起反過來，還差多少": "time-reversal check of four maps: difference left after reversing current, field and sweep",
    "往上掃的 I⁺ − 往下掃的 I⁻": "I⁺ (sweep up) − I⁻ (sweep down)", "往下掃的 I⁺ − 往上掃的 I⁻": "I⁺ (sweep down) − I⁻ (sweep up)",
    "（一對一點）": " (one point per pair)", "平均的 95 % 範圍": "95 % interval of the mean", "平均，誤差棒 = 95 % 範圍": "mean, error bar = 95 % interval", "平均": "mean",
    # 擬合、背景
    "擬合檢查（紅 = 模型）": "fit check (red = model) ", "斜率法檢查": "slope-method check", "門檻檢查": "threshold check", "　⚠ 背景電阻：門檻被綠線爬過去（×），不是切換": "  ⚠ background resistance crosses the threshold (×), not switching",
    "（低電流的斜率）": " (slope at low current)", "背景 R": "background R", "擬合的週期": "fitted period", "，電流不均勻，只當參考": ", non-uniform current, for reference only", "，電流不均勻": ", non-uniform current", "，不可信": ", not reliable",
    "（擬合": " (fit", "（手動）": " (manual)", "擬合": "fit", "每筆的直線擬合": "line fit of each run", "截距": "intercept", "（誤差大，見文字結果）": " (large error, see text)", "TLM：R 對間距": "TLM: R vs spacing",
    "固定 bulk Tc": "bulk Tc fixed", "自由 Tc, p, q": "Tc, p, q free", "共用 Tc": "shared Tc", "接面 / 薄膜模型": "junction / thin-film model", "SNS 鄰近效應": "SNS proximity effect",
    "帶號（DF）": "signed (DF)", "標準 DF（對稱）": "standard DF (symmetric)", "由 J(x) 反算（只用接面內）": "recalculated from J(x) (junction only)", "量到的": "measured",
    "虛線 = 高偏壓直線，× = 外插到 V = 0（I₀）": "dashed = high-bias line, × = extrapolated to V = 0 (I₀)", "實線 = 資料、虛線 = 背景": "solid = data, dashed = background", "直線": "line",
    "原本的曲線": "original curve", "每條的頻譜平均": "mean spectrum of all lines",
    "（去 − 回）": " (forward − backward)", "沒有回程可以相減": "no backward sweep to subtract", "（兩側）": " (both sides)", "MAR：dV/dI 對 V": "MAR: dV/dI vs V", "開「＋ 標 MAR」才有": "needs “+ mark MAR”",
    "至少要 2 個不同間距才能做 TLM": "at least 2 different spacings are needed", "（接線表或逐筆設定表填間距）": "(enter them in the wiring table)",
    # 閘極
    "中性點：等於雙閘極圖上的電荷中性線": "neutrality points: the charge-neutrality line of the dual-gate map", "以 D = 0 鏡射": "mirrored about D = 0", "每筆的 R_CNP": "R_CNP of each run", "每筆的中性點": "neutrality point of each run",
    "沿著中性線：中性點的峰值電阻（不同 D）": "along the neutrality line: peak resistance (different D)", "筆 R vs Vg（★ = 中性點）": "runs of R vs Vg (★ = neutrality point)", "（R_CNP 對稱）": " (R_CNP symmetric)", "另一閘極": "other gate",
    "（青線：n = 0）": " (cyan: n = 0)", "（可以拖曳）": "", "預覽（C_t 用斜率、D = 0 = 星號）": "preview (C_t from the slope, D = 0 at the star)", "電荷中性線": "charge-neutrality line",
    "同一個電流 I": "same current I", "的切線": " cuts", "同一位置的切線：固定": "cuts at the same position: fixed", "（X、Y 對調）": " (X, Y swapped)", "（垂直樣品）": " (perpendicular to sample)",
    # 處理
    "微分 平滑": "derivative, smoothing", "SG 平滑微分": "SG smoothed derivative", "微分平滑": "derivative smoothing", "二次微分": "2nd derivative", "三次微分": "3rd derivative", "再微分": "differentiated again", "微分": "derivative",
    "內插修補": "gaps interpolated", "去尖峰": "spikes removed", "去跳點": "spikes removed", "平滑": "smoothing", "從 0 開始": "starting from 0", "扣背景": "background subtracted", "扣電流零點": "current offset subtracted", "減平均": "mean subtracted", "減偏移": "offset subtracted",
    "Ic 的隨機跳動對溫度": "random spread of Ic vs temperature", "：小於（半格電流）": ": below (half a current step)", "熱擾動的樣子（只調高度）": "thermal fluctuations (height adjusted only)", "第幾次讀數": "reading number", "時間 (s)": "time (s)", "，只放前面": " (first part only)", "第幾段": "segment number", "對磁場、溫度：一個溫度一列，灰色 = 沒有量": " vs field and temperature: one row per temperature, grey = not measured", "和理想差多少": "difference from ideal", "有電阻的那一邊": "resistive side", "超導的那一邊": "superconducting side",
    "：和中位數差": ": from the median", "：剩下的電阻": ": residual resistance", "切錯的那幾段": "wrong segments",
    "對齊平台": "plateaus aligned", "正規化": "normalized", "取絕對值": "absolute value", "絕對值": "absolute value", "再處理：": "then: ", "移除": "removed", "手動修": "manually repaired", "手動平移": "manually shifted", "原始": "raw",
    "線性化": "linearized", "去上限": "clipped part removed", "參考": "reference", "平移 y": "shifted in y", "對稱化": "symmetrized", "裁切": "cropped", "平移": "shifted",
}
_TAIL = {"（": " (", "）": ")", "：": ": ", "，": ", ", "、": ", ", "；": "; ", "。": ". ", "　": "  ", "｜": "|", "「": "“", "」": "”", "＋": "+", "／": "/", "？": "?"}
_FIRST = [(re.compile(r"中性點不隨 (.+) 動"), r"neutral point does not move with \1"), (re.compile(r"第\s*(\d+)\s*次降溫"), r"cooldown \1"), (re.compile(r"bulk 第\s*(\d+)\s*條"), r"bulk line \1"), (re.compile(r"到 ([\d.]+ m?V)"), r"up to \1"), (re.compile(r"⇕ 拖曳"), "")]
_LAST = [(re.compile(r"(\d)\s*點"), r"\1 points"), (re.compile(r"(\d)\s*處"), r"\1 places"), (re.compile(r"(\d)\s*筆"), r"\1 runs")]
_FIND = re.compile("|".join(re.escape(k) for k in sorted(WORDS, key=len, reverse=True)))


@lru_cache(maxsize=4096)
def english(text):
    """一段字 → 英文；有哪一段（一行、「　｜ 」隔開的）翻不出來，那一段照原樣。"""
    if not text or not (_CJK.search(text) or any(c in text for c in _TAIL)):
        return text
    parts = re.split(r"(\n|　｜ )", text)
    return "".join({"　｜ ": "  |  "}.get(p, p) if k % 2 else _part(p) for k, p in enumerate(parts))


def _part(text):
    if not text:
        return text
    out = text
    for pat, to in _FIRST:
        out = pat.sub(to, out)
    out = _FIND.sub(lambda m: WORDS[m[0]], out)
    for pat, to in _LAST:
        out = pat.sub(to, out)
    if _CJK.search(out):
        return text
    out = re.sub(r"(?<=\S) {2,}(?=\S)", " ", out)
    for a, b in _TAIL.items():
        out = out.replace(a, b)
    out = re.sub(r"\( +", "(", re.sub(r" +([,;:)])", r"\1", out)).strip()
    return out[:1].upper() + out[1:] if _CJK.match(text) else out          # 中文開頭的（軸名稱、標題）：英文第一個字母大寫


def left(text):
    """翻完還有中文的那幾段（測試用）。"""
    return [p for p in re.split(r"\n|　｜ ", english(text)) if _CJK.search(p)]


def texts(fig):
    """圖上所有寫字的地方：標題、軸名稱、刻度下面的字、圖例、註解。"""
    for t in (getattr(fig, "_suptitle", None), getattr(fig, "_supxlabel", None), getattr(fig, "_supylabel", None)):
        if t is not None:
            yield t
    yield from fig.texts
    legs = list(fig.legends)
    for ax in fig.axes:
        yield from (ax.title, ax._left_title, ax._right_title, ax.xaxis.label, ax.yaxis.label)
        if hasattr(ax, "zaxis"):
            yield ax.zaxis.label
        yield from ax.texts
        legs += [a for a in (ax.get_legend(), *ax.artists) if a is not None and hasattr(a, "get_texts")]
    for lg in legs:
        yield lg.get_title()
        yield from lg.get_texts()


@contextmanager
def swapped(fig, lang="en"):
    """這一段裡圖上的字是英文，出來就換回中文。自己打的（fig._lta_own_text）不動。"""
    if lang != "en" or getattr(fig, "_lta_speaking", False):
        yield fig
        return
    own, back, ticks = getattr(fig, "_lta_own_text", ()) or (), [], []
    fig._lta_speaking = True
    try:
        for t in texts(fig):
            s, was = t.get_text(), MS.original(t)                            # 舊的 matplotlib（量測電腦）把「I⁺」換成 I$^{+}$ 才畫得出來：照原本的字翻，再換成畫得出來的
            new = s if s in own or was in own else english(was)
            new = s if new == was else MS.drawable(new)
            if new != s:
                back.append((t, s))
                t._text = new                                                # 不用 set_text：那會把整張圖標成「要重畫」
        for ax in fig.axes:                                                  # 刻度寫字的（類別）
            for axis in (ax.xaxis, ax.yaxis):
                f = axis.get_major_formatter()
                seq = getattr(f, "seq", None)
                if seq is not None and any(_CJK.search(str(x)) for x in seq):
                    ticks.append((f, seq))
                    f.seq = [english(str(x)) for x in seq]
        yield fig
    finally:
        zh, old = {t.get_text(): s for t, s in back}, {id(t) for t, _s in back}
        for t, s in back:
            t._text = s
        for t in texts(fig) if zh else ():                                   # 中間重建過的圖例（擋到資料就搬家）是照英文做的：也換回原本的字
            if id(t) not in old and t.get_text() in zh:
                t._text = zh[t.get_text()]
        for f, seq in ticks:
            f.seq = seq
        fig._lta_speaking = False


def speak(fig, lang, own=()):
    """這張圖以後畫出來（畫面、存檔、複製）都用 lang（"zh" = 照原本）。own：自己打的字，不換。"""
    fig._lta_lang, fig._lta_own_text = lang, tuple(own)
    if lang == "en":
        _install()


def _install():
    """只在有人用英文時才接上；沒有設 _lta_lang 的圖完全照舊。"""
    from matplotlib.figure import Figure
    if getattr(Figure, "_lta_speaks", False):
        return
    Figure._lta_speaks = True
    for name in ("draw", "get_tightbbox"):
        def wrap(real):
            @wraps(real)
            def go(self, *a, **k):
                with swapped(self, getattr(self, "_lta_lang", "zh")):
                    return real(self, *a, **k)
            return go
        setattr(Figure, name, wrap(getattr(Figure, name)))
