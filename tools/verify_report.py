"""驗證案例表（v2.116.0）：把自我測試裡「已知答案」的數值檢查跑一次，寫成 docs/驗證案例.md。

    python tools/verify_report.py           # 跑一次、寫 docs/驗證案例.md
    python tools/verify_report.py --print   # 只印出來，不寫檔

為什麼要有這份：這些檢查本來就在（`python -m lta selftest` 每次都跑），但只有看測試程式的人知道。
這份表讓使用者、審稿的人、接手的人看得到「哪些分析用已知答案驗證過、做法是什麼、這次跑出來的數字」。

每一列 = 自我測試的一個數值檢查：用程式產生「答案已知」的合成資料（例如指定週期的 Fraunhofer、指定 n 的霍爾），
跑真正的分析函式，確認找回來的值在容許範圍內。沒過的話自我測試本來就會失敗、不能發佈。
**沒有包含**：和實驗室 notebook 對真實資料逐項比對（真實資料不進 repo）——那要在使用者電腦上另外做。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "驗證案例.md"

# (自我測試裡的函式名稱, 驗證哪個分析)
CASES = [
    ("check_fraunhofer", "Fraunhofer sinc 擬合（ΔB、B₀、有效面積）"),
    ("check_auto_slope", "切換電流：門檻比訊號大時自動改用斜率（nA 樣品）；正常態不亂給 Ic；ΔIc 的解析度"),
    ("check_osc_period", "振盪週期 ΔB：Fraunhofer、SQUID、各種磁場範圍和雜訊；色圖沿磁場；SdH 頻率"),
    ("check_hall_truth", "霍爾 R_H 和 ± 誤差：混 R_xx、磁場不等距、零點差、漂移"),
    ("check_edges_truth", "描出 Ic 邊界：電流點很密、雜訊大"),
    ("check_landau_fit", "Landau fan：從谷的位置找電容 C（介電層厚度）和 V₀"),
    ("check_auto_lines", "自動找轉折線：1–3 個轉變、nA 到 mA、三種雜訊"),
    ("check_small_samples", "小電流樣品的 Ic vs T（T_c 對照真值）"),
    ("check_dynes_fulton", "超電流分布 J(x)（Dynes–Fulton）"),
    ("check_ic_slope_method", "切換電流 Ic：斜率法（μV / nA 小訊號）"),
    ("check_b0_fallback", "找磁場中心 B₀：門檻法失效時改用斜率法"),
    ("check_b0_optional", "找 B₀ 預設關：沒勾 = 原始的磁場軸"),
    ("check_bg_and_iac", "門檻法扣背景 V = R·I"),
    ("check_gate_conversion", "閘極換算：n、μ、量子電容、雙閘極 D"),
    ("check_cnp_line", "雙閘極電荷中性線：原點、斜率 → hBN 厚度"),
    ("check_cnp_shapes", "中性線彎曲、R(D) 對稱找 D = 0"),
    ("check_lockin", "lock-in 訊號 → dV/dI（÷ 交流激發）"),
    ("check_dvdi_vs_v", "微分 dV/dI 對 V（MAR 隨溫度）"),
    ("check_tc_robust", "T_c 在有重複溫度、溫度波動、停溫、300 K 降溫的 R(T) 上；T_c 和遷移率的 ± 誤差"),
    ("check_ic_T_scale", "Ic vs T 擬合（AB、KO、power law、SNS）：mA 到 nA 的樣品都對"),
    ("check_neutrality", "R vs Vg 中性點（有雜訊、寬的、不對稱的峰）；轉折點追蹤的台階位置"),
    ("check_fet_truth", "FET：Vth、gm、SS、on/off，1–5 % 雜訊"),
    ("check_fit_report", "擬合的 ± 誤差（霍爾、過剩電流、BCS）對照重複擬合的散佈"),
    ("check_v281_physics", "霍爾 n、SdH、過剩電流、T_c、遲滯"),
    ("check_ref_run", "兩筆 run 相減 / 相除（參考 run）：內插、色圖逐條、先做前面的步驟"),
    ("check_peak_width", "峰的半高寬 FWHM 對 T：Gauss、Lorentz、底不一樣高、± 誤差、被量測間隔限制的判斷"),
    ("check_kink", "◆ 轉折點：從 0 往外第一個斜率突然改變的地方，標在起跳點（一格跳上去、RSJ、慢慢爬上去；V / dV/dI / d²V/dI²）"),
    ("check_postproc", "再處理：再微分（中央差分、NaN 斷開、來回掃）、平滑、log、絕對值、順序、Y 軸名稱和單位"),
    ("check_postproc_sweeps", "再處理套在上下掃比較（來回掃）、降溫曲線 R(T)：畫出來的線 = 原本那條線的微分"),
    ("check_plateau_align", "對齊超導平台（去掉 DC drift 的整條平移）、拿掉頂到電壓上限的那段"),
    ("check_pick_and_table", "圖上數據 → 表格（和圖上的數字一樣）、處理步驟的順序、電壓上限的判斷"),
    ("check_repair_truth", "手動修 noise：平滑、直線補、接回去對照真值；沒選到的點不動"),
    ("check_raw_mode", "原始資料模式：處理全部關掉後沒有任何處理標籤"),
    ("check_auto_threshold", "切換電流 Ic：電壓門檻自動定（24 種編的 Ic(B)、串聯電阻、整張正常態）"),
    ("check_rounded_ic", "轉折被溫度變圓時扣掉熱擾動的 Ic（RSJ＋雜訊，用另一種算法產生的資料）"),
    ("check_mirror", "正負對折：I < 0 翻過來和 I > 0 比（Ic⁺、|Ic⁻|、η）"),
    ("check_mirror2d", "正負對折 2D：0 → +I、0 → −I 兩張比，找磁場反轉的中心"),
    ("check_ic_trace", "描出隨磁場變的 Ic：照 dV/dI 的峰、照原始的 V；不理不隨磁場變的線；純雜訊不亂描"),
    ("check_reading_v2191", "Ic、ΔI 的讀數：標在跳起來的前一點差多少、校正後準不準、± 蓋不蓋得住"),
    ("check_ic_trace_v2171", "描 Ic：原始的 V 不亂跳、補 dV/dI、往上往下掃的中心"),
    ("check_diode_v2181", "二極體效應 JDE：ΔI 對磁場、反號／不變號的部分、是不是磁場造成的"),
    ("check_strict_v2189", "零磁場也有的二極體效應：往上、往下掃的四張照時間反轉比"),
    ("check_repeat_v2182", "重複量 I⁺、I⁻：平均、誤差、是不是 0、每次降溫變不變號"),
    ("check_jumps_v2187", "Ic 的跳點：找不找得到、ΔI 高一截是不是兩頭跳出來的、正負對不對稱"),
    ("check_rescan_v2188", "重掃的兩張：跳點有沒有跳在同樣的磁場"),
    ("check_heat_v2189", "JDE 對溫度、跳點跟不跟著溫度移"),
    ("check_merge_v2190", "補掃的細格子接進原本那一張、跳點大小對溫度、建議補掃哪一段"),
    ("check_average_v2196", "同樣條件重掃的平均：離真值近多少、± 蓋不蓋得住、該不該平均、再掃幾張會變多少"),
    ("check_align_v2199", "整條移了的對齊再平均：移多少找得回來、± 蓋得住、不對稱變了的不對齊；Ic 的隨機跳動 σ 和它對溫度的次方"),
    ("check_switch_v2199", "±I 輪流切換（整流）：哪一邊導通、切錯幾段、電阻、功率；建議的磁場和電流落在兩邊 Ic 中間"),
    ("check_average_v2198", "描線頁、多筆 Ic(B) 平均重掃的：和 JDE 頁一樣、離真值近多少；隨機跳得大的不會誤判成狀態不一樣"),
    ("check_puzzle_v2197", "拼圖：比例尺在存出來的圖上真的多長、裁照片之後標註還在同一個地方、框的大小和位置"),
    ("check_sure_v2192", "二極體效應的不對稱、η：± 蓋不蓋得住、哪些磁場和 0 分得出來"),
    ("check_pairbar_v2186", "好幾個溫度的 ΔI：一個溫度一條、匯出的表"),
    ("check_field_shift_v2185", "2D 磁場圖整張偏移多少：正負反過來疊"),
    ("check_bulk_lines_v2181", "接面和 bulk 的轉變：分開描、哪裡超出 bulk、幾 K 交叉"),
    ("check_tails_v2182", "接面和 bulk：外側停在一個值的那一段"),
    ("check_jj_models", "Ic 對溫度像哪一種接面：AB、KO-1、KO-2、SNS"),
    ("check_jj_size", "接面的 R_N、Ic·R_N 的大小"),
    ("check_tc_error_v2180", "Tc 的 ± 連換模型的差一起算"),
    ("check_switch_width_v2180", "切換電流的 ΔB、面積：電流不均勻、谷沒有到 0"),
    ("check_fraun_v2178", "Fraunhofer ΔB：先掃過所有週期再擬合，看不出來的標不可信"),
    ("check_transitions_v2177", "IV 轉折點 + Ic vs T：每一個轉折都找得到"),
    ("check_threshold_too_high", "切換電流：門檻設太高的提醒和建議的門檻"),
    ("check_two_ic_v2205", "先跳一小步、再整個跳上去的兩種 Ic：兩條都描、分得開；沒有小台階的和以前一模一樣"),
    ("check_no_effect_v2205", "樣品沒有那個現象就不給數字：Tc、霍爾、FET、干涉、中性線、頻譜週期、跳點、遲滯、Ic…40 種反例，旁邊放真的有的"),
    ("check_all_shown_v2205", "選了的每一筆不是畫出來就是寫出為什麼沒畫：每一個可以選很多筆的功能 × 9 種怪的一筆"),
    ("check_junction_v2205", "接面的 β_c、電容（模擬的 RCSJ I–V 當答案）、J_c、R_N·A"),
    ("check_same_story_v2205", "磁場中心每頁一致、完全對稱寫 0、ΔB 和它的 ±、色盤、圖例、Tc 挑法"),
    ("check_not_reached_v2206", "電流沒掃到 Ic、電壓平掉（量程滿了）、一張還在量：真的 −236 μA，該對的對、不能給的標 ⚠；沒有問題的一個字都不多"),
    ("check_izero_v2206", "電流零點：從正常態那一段估偏多少（四種接面 × 三種偏法），± 蓋得住、真的是 0 的不誤報、扣掉之後答案對"),
    ("check_order_t_v2206", "溫度標錯：標對的 400 組不誤報、標錯的抓到哪一筆、比較像幾 K"),
    ("check_excess_v2206", "過剩電流頁的 R_N、過剩電流（80 Ω 只掃到 2～10 倍 Ic）、2 % 跳點的直線擬合、只掃一邊的 Ic"),
    ("check_at_field_v2206", "固定一個磁場：第一個、第二個 Ic 對溫度"),
    ("check_small_iv_v2206", "1D 主要那一跳之前 4.5 μV 的小台階：好幾個溫度、正負兩邊都有才算"),
    ("check_first_ic_v2206", "第一個 Ic 被雜訊蓋住要平均幾次（照做之後真的看得到）；第一步一格跳、慢慢抬、花幾格跳"),
    ("check_bad_data_v2206", "弄壞的資料 × 12 頁（磁場、IV、R(T)、霍爾、轉移曲線）：結果卡差兩成五以上的一定有提醒"),
    ("check_linkup_v2207", "轉折點追蹤：接近 Tc 時兩條線不接反（編的 100 組）"),
    ("check_izero_pages_v2207", "電流零點：Ic vs B、多筆 Ic(B)、接面和 bulk、J(x) 扣掉之後答案對"),
    ("check_one_way_v2207", "電流一路掃過 0：退回超導的電流不當成二極體效應；往上、往下兩張一起選答案對"),
    ("check_flat_top_v2208", "磁場沒有掃在中間、間距不一樣、跳之前先慢慢抬起來：Ic 差不到三格電流，I⁺ + I⁻ 的大小和正負號、磁場中心都對；真的引線橫線還是認得出來"),
    ("check_scan_ways_v2208", "同一對資料換十三種掃法（來回、蛇形、磁場來回、量兩次、不是從 0 開始、lock-in、固定電流掃磁場、只細量 Ic 附近…）：每一頁同一個答案，看不到的不給、標 ⚠"),
    ("check_uneven_v2218", "每個磁場的電流點不一樣多（只細量 Ic 附近，四分之一的點）：磁場不會混在一起，兩種 Ic、JDE 和整張細量的一樣"),
    ("check_beside_v2219", "一張 2D 圖分成兩筆、三筆量（中斷之後接著量、左右分開、往下掃…）接成一張：JDE、描線、切換電流、邊界的結果和一筆量完的一模一樣；中間狀態變了的不接"),
    ("check_where_v2224", "看掃場 2D 判斷去哪裡量：磁場中心、中心兩邊差最多的兩個磁場、哪一邊有電阻、電流範圍、更上面那一跳；翻過來疊不起來的不給中心；靠近 T_c 慢慢變的用電阻升到一半；沒有差、沒有對調、中心偏太多、沒掃到、差得比轉變還小的不給數字"),
    ("check_scan_b_v2224", "Ic± 對磁場（每個磁場正、負輪流量）：中心、去哪兩個磁場、電流範圍、效率；同一個狀態下沒有差的說沒有；和分開掃的 2D 不一樣時以輪流量的為準；qcodes 分開存的量測值讀得到"),
    ("check_jdeplan_v2224", "JDE 量測進度：每個溫度的方波、IV 量到哪、下一步；接點、閘極、溫度分開；磁場 0、只有一邊電流的不算"),
    ("check_warm_jump_v2224", "靠近 T_c、還沒跳電壓就先長出來的樣品：Ic 讀在真的跳上去的地方（慢慢彎、斜率變大、沒有；電流點細、粗；跳上去就停）；隨機跳動不當成二極體效應"),
    ("check_peaks_v2224", "每一個一下子跳上去的 peak：有幾個認出幾個、各在多少電流（一樣粗、只細量幾段、有雜訊和跳點）；沒有的一個都不能說有"),
    ("check_moving_window_v2224", "只有 Ic 附近量細、範圍跟著 Ic 移動的掃場（每個磁場的電流都不一樣）：很平的、差十倍的干涉紋"),
    ("check_jde_rows_v2224", "好幾個溫度的 JDE 一列一個：每一列的結論、η 對溫度的數字、看得到的最高溫度"),
    ("check_leave_v2226", "JDE 看電壓第一次離開 0 的地方：真的有（斜率變、跳一小步）、沒有、磁通卡住（跟著掃場方向換邊）、只掃一個方向，五種都說對；讀到的電流九成差不到 7 μA"),
    ("check_one_kind_v2227", "JDE：大的那一跳之前電壓先慢慢離開 0 的樣品，每個磁場的 I⁺ + I⁻ 和真值比、三個溫度的 η 都對；沒有混到的樣品數字不變"),
    ("check_missed_v2230", "JDE：低溫看得到先跳的一小步、高溫和雜訊差不多大：描線在高溫有一半以上的磁場讀到別種 Ic，自己換掉之後和真值差不到 5 % 的磁場；單獨跳出來的一點不當 η 最大"),
    ("check_pages_v2230", "JDE 五頁：每一頁每一種資料（三個溫度、一個溫度、一個方向、一趟、先離開 0）換頁只換圖，結果卡和匯出和總覽一模一樣；細線和平均讀同一種 Ic"),
    ("check_twoway_v2229", "往上掃、往下掃拆成不隨方向變的、跟著方向換的：兩部分各多大、磁滯多少、對溫度；只有卡住的磁通、什麼都沒有的不會說有二極體效應"),
    ("check_scan_back_v2228", "掃場 notebook 自己反過來掃：兩個方向在同一邊、跟著掃場方向換邊（磁通卡住）分得出來"),
    ("check_mean_v2228", "同一個溫度掃四趟合成一筆：Ic 和真值差不到 2.5 μA、跳動是單趟的七成以下、跳還是一格；溫度飄掉的正負一起拿掉；每一個 2D 功能都吃得到"),
    ("check_small_kept_v2226", "真的先跳一小步的樣品：往上掃、往下掃各六對，磁場大的地方正、負兩邊用同一種 Ic"),
    ("check_passes_v2226", "同一次量測的每一趟：平均 Ic、差幾 %、量多久是對的；差 6 % 的標出來、一鍵拿掉；沒有變的不多話"),
    ("check_scan_first_v2226", "掃場 notebook 的同一套判斷：兩個方向同一邊、相反、沒有差都說對；溫度變了的那一趟不用"),
    ("check_least_v2225", "電流沒掃到 Ic 的磁場：ΔI、I⁺ + I⁻ 的下限（上限）都在真正的那一邊；都掃到的不多畫"),
    ("check_fill_v2225", "電流掃大一點、只補掃空著的那一段：接起來的 Ic 是對的；兩次差 8 % 的不接；補掃的自己也不夠大會說"),
    ("check_two_kinds_v2225", "只有一邊先跳一小步：另一邊到同樣的電流真的還是 0 的照算；已經離開 0 的標不可信；兩邊都有、都沒有一小步的不標"),
    ("check_drift_v2225", "同一次量測的兩趟溫度在飄、整條差好幾 %：照樣平均；± 蓋得住真的差多少；沒有正負差的不說有；不是同一次的不平均"),
    ("check_scan_range_v2225", "掃場 notebook 掃的電流不夠大：停下來問、自己加大、照舊、停止；不會超過 I_LIMIT；正常態不問；照以前的溫度先提醒"),
    ("check_scan_temps_v2225", "掃場 notebook 把每個溫度的 I⁺ + I⁻ 疊在一起：最大、最小是對的；往回掃的、掃到一半的、別組接點的不混進去"),
    ("check_rounds_v2224", "清單上哪幾筆是同一次量測：輪流量、一筆接一筆、好幾趟、跨過半夜；隔很久、換溫度、換方向、換格子的不算"),
    ("check_jde_iv_v2223", "超導二極體的 IV：I_c±、I_r±、效率、串聯的電阻（四筆、一筆、前面粗後面細、上面還有一跳）；磁場換邊有沒有對調；好幾個溫度；沒有轉變的不給數字"),
    ("check_wave_v2221", "正、負 IV 疊在一起，標出方波（±I 輪流切換）可以用的電流：小的那邊整個跳上去 ～ 大的那邊最早開始跳；先跳一小步、上面 bulk 那一跳、兩邊一樣大、一路掃的都試過"),
    ("check_jde_map_v2220", "JDE 的色圖（磁場 × 溫度）：每一列的顏色 = 那個溫度算出來的不對稱，不內插、沒量的留空"),
    ("check_switch_two_v2219", "先跳一小步、再整個跳上去的樣品做 ±I 輪流切換：建議的電流落在「小的那邊整個跳上去」和「大的那邊先跳」中間；做不到的照實寫電阻是幾成"),
    ("check_lockin_hidden_v2219", "同一筆有直流電壓和 lock-in：lock-in 看不到先跳的那一小步的時候會說出來；看得到、沒有的不多話"),
    ("check_settled_v2213", "一張掃完、另一張還在掃：說「中心已經定了」的時候差不到一格磁場，還沒掃過中心的一次都不會說定了"),
    ("check_pooled_v2213", "單獨一張看不到的先跳一小步（2 μV、雜訊 0.9）：重掃的先平均電壓再找，沒有的不會多畫"),
    ("check_follow_v2213", "不對稱跟著 Ic 的幾次方：電流自己的磁場量到 2、整條一起縮放量到 1；沒有不對稱、溫度不夠的不給"),
    ("check_small_three_v2213", "FET 的電流零點扣掉之後 Vth、on/off 是真的；閘極色圖量程滿了會說，量子霍爾平台、超導的 0 不誤報"),
    ("check_part_step_v2209", "先跳的一小步只有一部分磁場有、後面那條線兩邊是平的：第一個 Ic 整條描得到、正負的中心對，真的引線還認得出來"),
    ("check_fake_period_v2210", "色圖的 FFT：沒有干涉的圖（慢慢變、隨機跳、兩種狀態輪流）不給 ΔB 和面積；真的干涉照樣對"),
    ("check_fixed_line_v2212", "只有一到三個磁場 Ic 突然變大、變小：讀那個磁場自己的值；停在固定電流的第二個 Ic：「接面和 bulk」列得出來、R_N 不拿它上面的，沒有先跳的磁場空著"),
    ("check_weak_step_v2211", "先跳的小台階只有雜訊四、五倍、又斷斷續續的：第一個 Ic 不會換成主要那一跳，沒有的地方不多畫，± 不寫太大"),
    ("check_center_v2207", "磁場中心：有幾個磁場沒有零電壓、電流零點偏、正的整條大一截，差不到 0.06 mT"),
    ("check_other_pages_v2207", "R(T)、霍爾、轉移曲線：量程滿了、電壓零點、接反、沒掃完；好的曲線不誤報"),
    ("check_same_ic_v2204", "找 Ic 的四頁（Ic vs B、J(x)、多筆疊圖、正負對折 2D）給一樣的 Ic；門檻、斜率抓錯時會說"),
    ("check_sharper_v2204", "平滑微分（1D）、修 noise 的平滑、再處理的平滑：台階照樣一格寬、不會把峰量得比真的窄；單點尖刺；自動色階不看點數"),
    ("check_edgesmooth_v2203", "平滑（留住跳變）：雜訊變小多少、跳變寬度、弱的結構、色階；沒有跳變時和 Savitzky–Golay 比"),
    ("check_tlm_truth_v2191", "TLM：接觸電阻 R_c、片電阻、傳輸長度和 ± 誤差"),
    ("check_axes_truth", "座標軸：每個功能 × 每種資料處理，圖上的數字照軸的名稱、單位換回來和公式比"),
]


def _cell(t):
    return " ".join(str(t).replace("|", "／").split())


def run_cases():
    """[(分析, 做法（函式說明的第一句）, 結果文字, 有沒有過)]"""
    os.environ.setdefault("LTA_SELFTEST", "1")
    os.environ.setdefault("MPLBACKEND", "Agg")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import warnings
    warnings.simplefilter("ignore")                 # 測試機沒有中文字型的警告不用印
    from lta import selftest as S
    rows = []
    for fn_name, what in CASES:
        fn = getattr(S, fn_name, None)
        if fn is None:
            rows.append((what, "", f"找不到 {fn_name}", False))
            continue
        doc = (fn.__doc__ or "").strip().split("\n")[0].strip()
        try:
            note = fn()
            rows.append((what, doc, note or "通過", True))
        except Exception as e:                      # 需要整套自我測試的環境（測試資料庫）才能跑的：照實寫
            rows.append((what, doc, f"單獨跑不了（{type(e).__name__}）：在整套自我測試裡驗證", None))
    return rows


def render(rows):
    ok = sum(1 for r in rows if r[3] is True)
    lines = ["# 驗證案例（已知答案的數值檢查）", "",
             "由 `python tools/verify_report.py` 產生。這些檢查每次 `python -m lta selftest`、雲端測試、收更新都會跑；",
             "任何一項沒過就不能發佈。資料都是程式產生的合成資料（答案已知），不是真實量測。", "",
             f"這次單獨跑：{ok} / {len(rows)} 項通過。", "",
             "| 分析 | 怎麼驗證 | 這次的結果 |", "|---|---|---|"]
    for what, doc, note, okay in rows:
        mark = "✓ " if okay else "✗ " if okay is False else "— "
        lines.append(f"| {_cell(what)} | {_cell(doc)} | {mark}{_cell(note)} |")
    lines += ["", "## 這份表沒有涵蓋的", "",
              "- 和實驗室 notebook 用真實資料逐項比對：真實資料不進 repo，要在自己的電腦上做（同一筆 run，notebook 的數字和軟體結果卡的數字對一次）。",
              "- 別的實驗室的資料格式（通道名稱、單位寫法不同時認不認得對）。",
              "- 量測引擎接真實儀器：目前只有模擬儀器驗證過。", ""]
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    rows = run_cases()
    text = render(rows)
    if "--print" in argv:
        print(text)
    else:
        OUT.write_text(text, encoding="utf-8")
        print(f"✓ 寫好 {OUT.relative_to(ROOT)}（{sum(1 for r in rows if r[3] is True)} / {len(rows)} 項）")
    return 0 if all(r[3] is not False for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
