# 開發紀錄（給接手的對話 / AI 看）

每次改程式都在這裡記一段：改了什麼、改了哪些檔案、為什麼這樣做、還沒做完的。
**開始改之前先讀這份**，再到 GitHub 看 `pending` 和 `claude/*` 分支有沒有還沒發佈的工作，
新的工作要接在它們後面（不然推 pending 會蓋掉別人的）。
使用者看的更新說明在 `release.json`（`notes` 是這一版、`history` 是以前的版本）；這份寫給開發的人，可以寫技術細節。
最新的寫在最上面。

---

## 進行中

（目前沒有）


## v2.157.0（2026-12-26，低溫分析的對話）— 轉折點加「兩段直線」的找法、再處理開給所有畫曲線的 1D 功能、切線的轉折點對切線位置

使用者 12-26 11:01 貼回 v2.156.0 建議的第 1～4 項（沒有第 5 項、沒有另外的字）。接在還沒收的 v2.153.0～v2.156.0 後面（使用者電腦 main 還是 v2.152.0）。
第 2 項（開給哪些功能）、第 4 項（並存還是取代）原本寫「先問」，使用者沒回答 → 選不會拿掉東西、之後一句話就能改的：能開的都開、並存。回覆裡有說。
- **`lta/core/kink.py`：第二種找法 `_fit_stats`**：每一點 k，裡面 L+1 點和外面 L+1 點各擬合一條直線（累積和，O(n)；L = 這一邊點數 ÷ 25，6～15），
  D = 斜率差、J = 兩條線在中間的高度差；`_zscore` 和這一邊自己的起伏比（1.4826·MAD；整條都彎的曲線不會到處都算）。
  畫 dV/dI、d² 時先 `_integrate` 回像 V 的曲線再做（直接在 dV/dI 上看台階，雜訊 0.2 只認出四成）。`hot = hot_c | hot_t`。
  - 一群裡有 |d²| 的峰（`gc`）→ 和以前一樣定位（`by="curv"`）；**只取最前面連在一起的那一個峰**——新找法的窗很寬，會把相鄰兩個轉折連成一群，
    不切開的話 `lead` 跨到第二個、`sharp_in` 會挑比較大的那個（自我測試的假樣品 2.8 K：center −18 被 inner −80 搶走，就是這樣抓到的）。
  - 只有新找法認出來（`by="fit"`）→ 位置 = z 最大的那一點（`how="fit"`）。實測比平台直線準（雜訊 0.4：92～96 % 在 1 格以內，平台直線 66～79 %）。
  - `frac`（只算夠大的）照舊比 |d²| 的峰：緩的轉折在這個量上本來就小，開了就跳過。
  - 實測見 release.json；一筆 1001 點兩邊 ≈ 1 ms。沒解決：雜訊是轉折的兩倍以上（1.6）還是標到後面；圓的轉折（RSJ）埋在雜訊裡現在找得到，但是早 2～7 格。
- **`lta/gui/postproc.py`**：`SKIP = (spectrum, ic_vs_T, resistance, tlm)`，其他 1D 都開。只處理「橫軸和主圖一樣、線對得到 run」的子圖（`main_xl`、`owners`）。
  自我測試「每個分析畫一次」那一段，每個開給的功能套一次 `["diff"]` 再拿掉（17 個，15 個有線被改；上下掃比較、降溫曲線用 IV 的假資料沒有線被改）。
- **`lta/analysis2d/_common.py`**：開始拖一條切線時，把那條切線的 ◆（`_lta_kink[-1] == 線的名字`）藏起來；放開 `notify` → `kinkmark.refresh_cuts` 重標。
  （上一版寫「平移切線沒有通知」是只看了 `restack`：加、刪、移、拖完其實都有 `notify`。）
- **切線的趨勢**：`kinkmark.cut_trend` → `res.trend`（每條切線一份 `fitreport.make`，`run` = −1、−2…，`rep["x"] = {切線的軸: 位置}`）；
  `fitplot_ui.all_reps`（fits + trend）、`x_axes` 讀 `rep["x"]`、點一下負的編號寫它的名字不去加粗 run。`res.trend` 不進 ⊞ 數值表的擬合參數、⇩ CSV（轉折點自己有表）。
  `refresh_cuts` 也更新 `res.trend` 和開著的趨勢視窗。和「切換電流 Ic vs B」並存。
- 測試：`check_kink`（緩轉折 × 雜訊 0.2 / 0.4 × 畫 V / dV/dI、只有雜訊和平滑曲線不誤判、兩個靠近的轉折標第一個、tanh、埋在雜訊裡的 RSJ）；
  介面（每個功能套再處理、切線移一格 ◆ 跟著、趨勢視窗橫軸 = 切線的軸、點一下寫「切線 …」）。
- **隱私**：沒有碰使用者的資料；都是編的曲線。
- **還沒做**：再處理後的 Y 範圍記住；`fit` 的窗寬（L）、門檻沒有做成可以調的；兩個很靠近（< L 點）的緩轉折分不開。


## v2.156.0（2026-12-26，低溫分析的對話）— 再處理（再微分 / log / |Y| / 平滑）、轉折點：點一下指定、2D 切線、平台直線定位；文字結果的單位；收更新前先量電腦速度

使用者 12-26 09:46 貼回 v2.155.0 的六項建議：「沒做的都做」。接在還沒收的 v2.153.0～v2.155.0 後面（使用者電腦 main 還是 v2.152.0）。
- **再處理 `lta/gui/postproc.py`（新）**：`apply(app, a, items, res, fig)` 在 `_show` 裡 `kinkmark.apply` 前面叫（另開的視窗也是）。
  `gui_settings["post"][功能名稱]` = 代碼的清單（`diff`、`log`、`abs`、`smooth`，最多 4 步，順序 = 選的順序）。只改 `kinkmark.data_lines(ax)` 那幾條線的 y。
  - 同一張子圖上不是資料線的東西（`transData` 的單點記號、擬合線、文字、collection、patch）先藏起來，垂直線留著；`ax._lta_erase = []`（⌫ 修 noise 的點對不上）。
  - `relabel`：Y 軸名稱跟著改，`ratio_unit`（mV ÷ μA → kΩ；認不出來的照寫）。`ax._lta_post`、`ax._lta_post_order`（轉折點用：原本的次數 + 再微分幾次；有 log / abs 就不設）。
  - `app_raw.proc_tags` 最後加 `postproc.tags` → 接在標題後面（和減平均那些一樣）；`_apply_ranges`：`ax._lta_post` 的子圖不套記住的 Y 範圍。
  - `res.text` 加一段說明、`res.export["再處理（微分→log）"]`（run_id, x, y）。原始資料模式不做（`chain_of` 回 []）。
  - 只開給 `MODULES = (curve, derivative, curve_and_derivative, lockin3, lockin_d2)`：其他功能的圖上自己的記號多，藏掉之後容易誤會。
  - 入口：`app._aux_buttons()` 多 `postproc.aux_items`（「再處理 ▾」→ `tk.Menu`）；`guide.action_map["post"]`、`helptext.ACTIONS`。
  - 已知：逐條平移的圖再微分後會疊回同一個高度；疊圖（左右兩個軸）名稱帶「（粗線）」時新名稱會變成 `d(…)/dI` 很長。
- **轉折點 `lta/gui/kinkmark.py`**：
  - `series()`：每一條要找的線 = (橫軸, run, sub)。2D（`target_axes` = `_lta_cutpanel` 的子圖）每條切線一條，`sub` = 圖例上的切線位置；
    手動位置的名字 `key` = 橫軸 + 「｜」+ sub。`refresh_cuts(app)` 接在 `app._cuts_changed`（加、刪切線沒有整張重畫）。2D 不放 `res.fits`、不給「對溫度」。
  - `arm` / `armed` / `place`：「◆ 點一下指定」（`res.actions`）→ `_drag_press` 左鍵先問 `kinkmark.place`：最近的線（垂直 60 px 內）、吸到量測點、`set_item_value`。90 秒內可以連續點。
  - 文字結果：`how == "band"` 寫「≈」、`"mid"` 寫「？」。
- **`lta/core/kink.py`**：`_band_onset`（平台 40 點擬合直線、往外連續 3 點離開 3σ、V 的圖取兩線交點前面的量測點；dV/dI 的圖直接看台階：
  第一個離開的點不到後面的 75% 就是平台最後一點）。只在逐點法（`sharp`）失敗時用。一開始把 dV/dI 積分回 V 再做，累積的雜訊會假觸發（最差早 8 格），改掉。
  實測（編的緩轉折，雜訊 0.1 / 0.15，V 和 dV/dI 各 300 條裡用到 band 的 525 條）：全部 1 格以內。
  **沒解決的**：緩轉折 + 雜訊大時第一步（平滑後 |d²| ≥ 8σ）就沒認出來 → 標到後面比較陡的（編的例子：斜率每格變 0.72、雜訊 ≥ 0.2 就這樣）。
  要改成「兩邊各擬合一條直線、看斜率差」那種找法才會好，會動到所有的數字，先沒做（已經列進建議）。
- **文字結果的單位**：`derivative.d_unit` / `si_text`；`derivative._plot`、`curve_and_derivative` 的「（SI）」拿掉，÷ R_N 後不寫單位。
- **`lta/selftest.py`**：`machine_speed()`（numpy 排序 + Python 迴圈，三次取最快）、`speed_note(ms, path)`（和 `selftest_speed.json` 裡最快的比，≥ 2 倍印提醒；
  檔案在真的 `%LOCALAPPDATA%\LowTempAnalysis`，只有幾個毫秒數）。只在整套跑時量；不影響任何測試的門檻。
- 測試：`check_kink`（加平台直線 40 條）、`check_postproc`、`check_speed_note`；介面：點一下指定（太遠不放、吸到量測點、另一邊不動、沒按不會亂放、Ctrl+Z）、
  再處理（線 = 原本的微分、名稱、標題、CSV、轉折點的次數、四步上限、藏記號、每個功能各記、沒開的功能、拿掉後和原本一樣）、2D 切線（每條各標、點色圖多一條、拖、回到自動）。
- **隱私**：沒有碰使用者的資料；測試都是編的。`selftest_speed.json` 只存毫秒數。
- **還沒做**：再處理開給其他功能、2D 切線圖的再處理；切線逐條平移後 ◆ 不會馬上跟（`restack` 沒有叫 `changed`）；找法換成兩段直線的斜率差。


## v2.155.0（2026-12-26，低溫分析的對話）— ◆ 轉折點：任何曲線圖都能加（輔助列），標在起跳點

使用者 12-25 23:37：「想對做到一半的這種圖…作進一步分析，例如再微分或是取 log、從 I=0 向外找電流轉折點並描繪出來…不用一定要到特定介面才能處理數據」；
12-26 00:59「轉折點的定義是第一個斜率改變量最大的點」；01:14 貼圖（箭頭指在平台的最後一點）：「剛開始跳起來那個點 我定義他是轉折點」。
這一版只做「轉折點」這一項（使用者：「先這樣試看看 之後有需要再調整」）；「任何圖都能再微分／取 log」那一層還沒做。
- **`lta/core/kink.py`（新，只用 numpy）**：`first_kink(x, y, side, order, need=8, frac=0.3, smooth=5)`。
  1. 哪一個：平滑 5 點後的 d²（`order_of(Y 軸名稱)`：畫的是 V → 微分兩次、dV/dI → 一次、d² → 直接用），從 0 往外第一群
     |d²| ≥ `need` × 雜訊（這一邊的 1.4826·MAD）；`frac` > 0 時還要 ≥ `frac` × 這一邊最大的。
     **預設 `frac` = 0**（一開始是 0.3，看了使用者的圖改掉）：他負的那一邊先有一個比較緩的轉折、後面才是陡很多的台階，箭頭指的是前面那個；
     估起來前面那個的 |d²| 只有後面的一成不到，0.3 會把它跳過。右鍵「只算夠大的」= 0.3（`kinkmark.BIG`）。
  2. 標在哪（**起跳點**，不是中心；一開始做的是半高重心，使用者貼圖後改）：`_raw` 沒平滑的二次差分，在前緣（這一群最前面同號的那幾點 ± 5 點）
     找第一個 ≥ max(前緣最大的 1/4, 4 × 逐點雜訊) 的點。分不出來（`sharp=False`）→ 前緣的半高重心，文字結果寫「≈」。
  - `segments` / `side_part`：來回掃畫在同一條線上 → 照方向切段，這一邊優先用往外掃的那一段（切換，不是 retrapping）；方向一直變（橫軸是量到的值）→ 不切。
  - `_grid`：零星幾對靠太近的點（掉頭、兩段接起來）拿掉後面那點；到處都不平均 → 放到等間隔。兩端 `smooth` 點不找；`_smooth` 兩端照斜率延伸
    （用平的補，直線的兩端會變成假的轉折）；|d²| 還要有曲線大小的十億分之一（沒雜訊的直線只剩浮點誤差）。
  - 已知的偏差：畫 d²V/dI²（兩次中央差分）的圖早一格；雜訊 ≈ 剛抬起來那一段時最多晚到真正跳上去的地方（實測見 `check_kink` 的 `weak`）。
- **`lta/gui/kinkmark.py`（新）**：`apply(app, a, items, res, fig, drags)` 在 `_show` 裡 `_apply_panel_hide` 之後叫（只讀畫出來的線，不改資料）。
  - 線 ↔ run：`match`（顏色唯一 → 圖例名稱 → 小標題的 run → 照順序）；`data_lines` 不要 `gid="nohover"`、可拖的、少於 20 點的。
  - 同一種橫軸的子圖共用一個位置（第一張有那筆 run 的子圖當來源），每張都畫一顆（上下對照兩顆、疊圖左右軸各一顆）。
  - 手動位置存在 `per_run[store_key]["轉折點"][run]`，文字像「＋邊 12.3 · −邊 不標　@ I (μA)」（`parse` / `fmt` / `set_side`）：
    走 `set_item_value` → Ctrl+Z、存檔都是現成的；連橫軸名稱一起記，橫軸換了（單位、I ↔ V）就不套用。逐筆設定表不會多一欄（它只列功能自己的 per_item 參數）。
  - 開關 `gui_settings["kink_on"][功能名稱]`、`kink_need`（預設 8）、`kink_frac`（預設 0；所有功能共用，右鍵選單改：選單的函式改完設定、把原本的文字傳回去 → 只重畫）。
  - 結果：`res.text` 後面接一段、`res.export["轉折點（橫軸）"]`、`res.fits` 加 `fitreport.make("轉折點（I）", …)` → ⊞ 數值表和 📈 擬合參數對溫度直接有
    （`open_vs` 打開那個視窗並選好）；`res.actions` 加「📈 轉折點對溫度／閘極」「↺ 全部回到自動」。
  - 不給標：2D、`spectrum`、兩個本來就在找轉折點的功能、名稱有「對 V」的（`available`）。這張圖沒有夠長的曲線就不列那一顆（`app._kink_ok`）。
- **`app.py`**：`_aux_buttons()`（功能自己的 `P.aux` + `kinkmark.aux_items`），`_show_aux`、`_merge_aux_into_fix` 改用它；`toggle_kink`。
  `app_output.pop_out` 也標（不能拖）。`fitplot_ui`：這個量沒有誤差時不寫「誤差棒 = ±1σ」。`guide.action_map["kink"]`、`helptext.ACTIONS`。
- 量到的：找一張 4 筆 × 601 點的圖 2.4 ms。
- **隱私**：使用者貼的圖是真的量測（有資料庫名稱、數值）→ 沒有抄進 repo；測試用的曲線是編的（`check_kink` 的數字刻意和那張圖不一樣）。沒有用 AI 連線看使用者的畫面。
- 測試：`check_kink`（三種曲線 × 雜訊 × 三種畫法 324 個都在平台最後一點；小台階、只有雜訊、直線、只掃一邊、來回掃有遲滯、橫軸不平均、文字讀寫）；
  介面（預設不標、開了每筆兩邊對假樣品的真值、拖／不能過 0／不標／Ctrl+Z／全部回到自動／小的也算／對溫度的視窗／另開的視窗／每個功能各記／「對 V」不給）。
- **收更新沒過（v2.154.0，使用者電腦 12-26 01:35，Yeep Hub `get_receive_tail`）**：`量測：控制台視窗`「連續改大小 40 次要 95.9 秒（程式自己 0.08 秒）」，
  整套 18 分鐘（雲端 6 分鐘）；v2.152.0 同一項有過、`lta/measure` 這兩版沒改 → 電腦當時在忙。`lta/measure/selftest.py`：
  `wall_limit(ref)` = min(max(60, 60 × 小視窗 40 次的秒數), 300)、`resize_ref`（`gui.bench_drag` 8 顆按鈕）；沒過等 3 秒再量一次取比較好的；
  `own < 1.5` 不動。只會放寬不會變嚴，電腦不忙時（小視窗 < 1 秒）和以前一樣。雲端模擬（12 個吃滿 CPU 的程式、2 核）：控制台 0.3 → 2.1 秒、小視窗 → 0.1 秒，比例約 20，
  和使用者 12-21 說的（空視窗 0.3 秒、控制台 6.4 秒）差不多。**沒驗證到的**：使用者電腦上小視窗當時是不是也慢（如果慢的原因不是 CPU，這個對照沒用）；
  測試的說明現在會印這三個數字，下次看紀錄就知道。這算動到收更新的測試：已經在回覆裡跟使用者說明，他不同意就改回固定 60 秒。
- **還沒做**：2D 色圖、切線面板的轉折點；「任何圖都能再微分／log／平滑」的處理列；沒找到的那一邊不能直接在圖上點一下指定（現在只能調敏感度）；
  「對 V」的圖（2 點量測 V→I 其實有意義，要先分清楚哪個是掃的量）；📈 視窗的標題還叫「擬合參數」。


## v2.154.0（2026-12-26，低溫分析的對話）— 圖沒有佔滿（右邊空白）的保險、圖例的排法跟著圖的寬度、拖過的圖例不擠掉圖

使用者 12-25 23:41～23:44 三張截圖（v2.152.0，1D 微分疊圖 14 筆）：「介面排版看起來有些問題」「最右邊空白介面應該要能利用」。
看到的：圖只佔圖區左邊約七成（兩張截圖圖區寬度不一樣，都是七成左右）、右邊空白；圖例是 4 欄的（圖窄才會有的排法），一張在圖裡面左上、一張在座標軸右邊。
- **重現不出來的部分**（寫清楚，下一個對話不要重查）：雲端試過 視窗 1300 ↔ 2576 來回、專注模式進出、減平均開關、重新整理、設定列放右邊、固定大小
  ——圖的寬度都等於圖區的寬度（`host == canvas == fig px`），被忽略的錯誤 0 筆。固定大小會留空白，但那時圖例是一欄的、而且空白不是固定比例，對不上。
  不設 `LTA_SELFTEST` 的話雲端開不起來（有視窗在等），所以「平常模式」的預設沒有試到。**沒有用 AI 連線去看使用者的畫面**（要先問，會涉及隱私）。
- **保險**（`app._check_fig_size`、`_schedule_size_check`；`_layout_plot` 最後排一次，停 0.7 秒後量）：`fig.bbox.size` 和畫布元件的大小差 > 3 %（> 8 px），
  0.5 秒後再量還是一樣 → `FigureCanvasTkAgg.resize`、`_relayout_next`、重畫，`quiet.note("app._check_fig_size", …)` 記一筆（錯誤記錄裡看得到）。
  不動的時候：正在調整大小（`canvas._resize_job`）、存圖中（`_exporting`，`_export_figure` 設）、正在拖點／拖圖例、畫布還沒顯示。
- **重現得出來的兩個**：
  1. 圖窄（< `LEGEND_BELOW_PX` = 560 px）時 `finish()` 把圖例放下面排 4 欄；視窗放大後不會自己換回來（要重畫才會）。
     → 那個圖例標 `_lta_below`；`_legend_form_check`（大小檢查通過後叫）：圖寬 ≥ 1.1 × 560、設定是自動 → `_schedule_plot`。
  2. 存了拖過的位置（`labels[功能]["legend"]`）＋ 4 欄的圖例 → `_place_legend` 照搬到右邊外面，constrained 排版替它留位置，座標軸只剩 13 % 寬。
     → `_place_saved_legend`：超過 1 欄（> 20 項是 2 欄）先 `relegend(ncol=…)` 再放（同樣情況 64 %）；放在外面而且寬 > 圖的 42 % → 這次放回 `(1.01, 1)`、狀態列說明。
     `analysis1d/_common.relegend`：同一個圖例換排法重做（名字、`lta_orig`、透明度、標題照舊）。
- 第一次推上去 Windows 3.9（matplotlib 3.5）沒過：圖例幾欄在 3.5 叫 `_ncol`、3.6 起叫 `_ncols` → `legend_ncols()`（程式和測試都改用它；不然量測電腦上多欄的不會重排）。
- 測試：`check_peak_width` 裡 `relegend`；介面：把圖的大小改小 → 第一次只排再量、第二次調回來＋記一筆、存圖中不動；拖過位置的圖例三種情況；`_legend_form_check`。
- **還沒做／要問使用者**：那個七成的原因。收了這版還有的話請他傳錯誤記錄（會有 `app._check_fig_size` 那一筆和當時的大小）。
  使用者 23:37 另外問「分析到一半的圖想再微分／取 log／從 I = 0 往外找轉折點…不用一定要到特定介面」要怎麼安排：這版沒有做，回覆裡先提方案等他選。

## v2.153.0（2026-12-25，低溫分析的對話）— 處理接在標題後面（軸名稱都不寫 Δ）、圖例標題改名、藏起空的 run、雜訊大時的門檻提醒

使用者 23:04 把 v2.152.0 之後那張清單的 1～4 貼回來，加一句「減平均等外加修飾功能 可以顯示在標題 接續原本標題一直往後加上去 讓我清楚就可以了」
（= 第 2 項的答案：軸名稱不用寫 Δ，做了什麼寫在標題）。開工時 v2.152.0 還沒收；推之前使用者收了，rebase 到 main（v2.152.0 簽章）上。
- **推之前**：本機完整自我測試 336 s、小螢幕 1024×768 346 s 都過；`updategate.look_at` 對 main：要問的 0 項。
- **處理接在標題後面**（`gui/app_raw.py` `tags_into_title`、`title_without_tags`、`TITLE_SEP`；`app._apply_labels` 在 `_drop_dup_titles` 之後叫）：
  `fig._lta_proc_tags`（`_draw_proc_tags` 本來就會算）接在 `fig._suptitle` 後面，角落那個 `TAG_GID` 的字拿掉；`fig._lta_title_tags = (Text, 接上去的那一段)`。
  沒有標題／自己改過的標題（`custom`）／設定 `proc_tags` 關掉 → 不接（前兩種照舊寫角落）。再套一次標籤不會接兩次。
  存圖不留（`proc_tags_save` 關）：`_export_figure` 暫時把那一段拿掉、存完放回。改標題的小視窗預填用 `title_without_tags`（不然按確定會把那一段存成自己的標題）。
  另外開的視窗（`app_output` 的 `_render(fig…)`）沒有走 `_apply_labels`，照舊是角落小字。
- **軸名稱都不寫 Δ**（`core/pipeline.py` `axis_after`）：`bg`、`ref`（相減）、`submean`（含每欄、扣平面）都不改 sym；相除（`ref` ÷）照舊寫「V / V(run N)」（單位都沒了，是不同的量）。
- **圖例標題改名**（`app._legend_title_at`、`_rename_legend_title`、`set_legend_title`、`_apply_legend_titles`）：存在 `labels[功能]["legend_title"][軸序號]`；
  套用時順便設 `ax._lta_leg_title`，`_common.map_with_cut` 三個重畫切線圖例的地方先看它（加一條切線不會變回自動的）。「圖例名稱恢復自動」也會清掉。
- **藏起空的 run**：`gui_settings["hide_empty"]`、`_visible_runs` 過濾（`live_run_id()` 那一筆不藏）、⊞ 選單的勾選（`set_hide_empty`）。
- **雜訊大時的門檻提醒**（`_common.threshold_floor`，`threshold_check` 在 `threshold_too_high` 沒結果時叫；`bg` 開著不做）：
  條件 = 門檻 ÷ 2 < 8σ（降不了）＋「門檻 ÷ R_N」≥ 最大 Ic 的一成＋Ic ≤ 1.3 × 它的列 ≥ 3 列且 ≥ 一成。R_N = 各列 |I| ≥ 80 % 那段斜率的中位數。沒有一鍵動作。
  **先驗證的結果**（161 × 401 編的 Fraunhofer，Ic0·R = 1 mV、門檻 0.5 mV）：雜訊 20／40／100 µV 時，斜率法（平滑 0／5／11 點都試了）在谷的地方
  九成位數誤差 = Ic0 的 136～191 %（中位數 3～70 %），門檻法是固定偏大 25～39 %。所以不建議、也不提供「改用斜率法」。
  新的提醒在同樣的資料：R_N 差 < 2 %、門檻 ÷ R_N 差 < 2 %、真正 Ic 很小的列全部標到；Ic0·R = 10 mV（門檻 ÷ R 只有 5 %）不提；雜訊小時走原本「一鍵改」那條。
- 測試：`check_pipeline`（不寫 Δ）、`check_threshold_too_high`（`threshold_floor` 的真值、安靜的情況、功能裡沒有一鍵改）、介面（標題接上去／不接兩次／存圖不留／
  圖例標題右鍵改名、重畫還在、恢復自動／藏起空的 run）。
- **還沒做**：門檻法先平滑 V 再判斷（Ic vs B 的門檻法沒有平滑；加了雜訊大的資料就能降門檻，但會改數字，要先問）；另外開的視窗也把處理接在標題後面；框跟著峰移動。

## v2.152.0（2026-12-25，低溫分析的對話）— 減平均不寫 ΔV、軸名稱改名更好找、色條名稱不重複、上下排每個功能各記、Ic vs Vg 門檻檢查＋空心點

使用者 22:19 把 v2.151.0 之後那張清單 5 項整張貼回來，加一句「要能手動更改軸的名稱 不用寫ΔV vs I 其實就是V vs I 微分後就是dV vs dI」。接在還沒收的 v2.151.0 後面。
- **減平均的名稱**（`core/pipeline.py` `axis_after`）：`submean` 只有 `_is_col(st)`（每欄減、整張扣平面）才加 Δ；每條減自己的平均／中位數 = 整條平移，名稱照舊。
  測試對過：每條減平均再微分的值和直接微分一樣（`check_pipeline`）。`bg`（扣背景）、`ref`（減參考）照舊寫 Δ（那是真的不一樣的量）。
- **手動改軸名稱**：功能本來就有（點兩下標籤 `_rename_label`、「畫面 → ✎ 標題、軸標籤…」、「✎ 軸名稱（所有圖）」），滑鼠停上去只有狀態列一行字 → 使用者不知道。
  加：`_label_tip`（滑鼠停在標籤上，圖上浮一個小 Label「✎ 點兩下改名」，不重畫圖；離開圖、移開就收）；`_drag_press` 右鍵點在標籤上 → `_rename_label`。
- **色條名稱不重複**（`gui/panels.py` `dedupe_cbar_labels`，`fix_ticks` 最後叫）：色條的名稱 == 緊鄰右邊那張看得到的圖的 Y 軸名稱 → 色條的 label `set_visible(False)`；
  每次排版重看（上下排、右邊那張收起來、名稱不一樣 → 回來）。只動看不看得到，不改文字。
- **上下排每個功能各記**：`gui_settings["layout_by"][store_key]`；`app.layout_now()`（原本 8 個地方讀 `plot_style["layout"]` 都改讀它）；
  `toggle_stack` 只寫這個功能的；在「▦ 多張圖・大小」重選 = 這個功能自己記的清掉（`_restyle`）。
- **Ic vs Vg 門檻檢查＋空心點**（`analysis2d/_common.py` `threshold_check`（多回傳哪幾列；`key`／`unit`／`scale` 參數）、`hollow_points`；`switching.py`、`gate.py`）：
  `gate.py` 的門檻單位是 μV（`thr_uV`）；`extra = diode_axis(...)` 以前會蓋掉前面的 `extra`，改成接在後面。疊圖（`ic_overlay`）沒有畫空心點（好幾筆疊在一起會太亂）。
- **提示的滑鼠提示**：`hint_lines()` 一件事一行。（上一張清單寫「改成滑鼠提示」，實際上 v2.85.0 就有了，這次只改排法。）
- 測試：`check_pipeline`（名稱、值）、`check_threshold_too_high`（空心點、Ic vs Vg）、介面（色條名稱三種情況、每個功能各記、選單重選、浮出的小字、右鍵改名、`hint_lines`）。
- **還沒做**：雜訊大到門檻不能再低時的提醒；清單一鍵藏起空的 run；框跟著峰移動；切線圖圖例標題（「… @ B⊥ (mT)」）不能直接改名。


## v2.151.0（2026-12-25，低溫分析的對話）— 多張圖上下排的開關、「● 量測中」不蓋住 X 軸名稱、色圖文字結果的格點

使用者 21:23 傳了正在量 2D 的截圖（色圖（微分）+ 點擊切線）：「多張圖 放上下挺好的」「觀察一下圖片中 各種功能優化一下」。截圖裡真的資料不寫在這裡。
- **上下排的開關**（`gui/app.py` `_rebuild_panel_strip` 最後的 `_stack_btn`、`toggle_stack()`）：改的就是 `style_vars["layout"]`（`ST.LAYOUTS[0] ↔ [1]`），
  本來就會存、會重新排版；只是以前藏在「▦ 多張圖・大小」的下拉選單。**沒有改預設**（使用者那句話可以是「想要」也可以是「看到自動上下排覺得不錯」，先給一鍵）。
- **「● 量測中…」**（`gui/app_db.py` `_update_live_badge`）：以前 `place` 在圖（canvas）的左下角 → 蓋住最下面那張圖的 X 軸名稱。
  改成 `pack(side="bottom", before=self._panel_host)` 在圖的外面；沒有在量 → `pack_forget`。一樣不會存進圖檔。
- **色圖的文字結果**（`analysis2d/color_map.py` `grid_line`）：「N 條 × M 點　慢軸 範圍，每步；快軸 範圍，每步」（顯示的單位）；量測值和微分兩個色圖都用。
- 截圖裡看到、這版**沒改**的：色條的名稱和右邊切線圖的 Y 軸名稱一樣、緊貼在一起（上下排就沒有這個問題；拿掉其中一個在自動上下排時會變成沒有名稱）；
  「減平均」之後微分的名稱是 dΔV/dI（減的如果是每條自己的平均，其實就是 dV/dI：要先確認減的是哪個方向才能改名字）；上面那行操作提示太長被切掉。
- 測試：介面（開關切兩次、位置、存進設定；量測中那一列在圖的外面、量完收起來；色圖文字有格點）、`check_empty_run` 加 `grid_line`。


## v2.150.0（2026-12-25，低溫分析的對話）— Ic vs B 門檻太高的提醒、框的邊可以拖、清單標出正在量／還沒有點的 run、2D 的每步

使用者 17:38 回「1235都做」（v2.149.0 之後那張評估過的清單的第 1、2、3、5 項）。開工時 v2.149.0 還沒收、接在 pending 後面做；推之前使用者收了（main 多了「v2.149.0 簽章」），rebase 到 main 上。測試全部用編的資料。
- **3 門檻太高**（`analysis2d/_common.py`：`voltage_noise`、`threshold_too_high`、`threshold_note`；`switching.py`、`ic_overlay.py` 接上）
  - 問題：門檻法是「|V − V(0)| 第一次超過門檻前的電流」。Ic × 正常態電阻 < 門檻的列，切換那一跳不夠高，要沿著 V = R·I 再走一段才碰到門檻
    → 量到「門檻 ÷ R」，比真正的 Ic 大；Fraunhofer 的谷、旁瓣被填平。以前只有「一半以上的列找不到」和「背景電阻」會提，這種不會。
  - 判斷：門檻減半再算一次（`ic_rows` 有快取），Ic 剩不到 `THR_MOVED` = 0.8、而且少掉的量 ≥ 最大 Ic 的 `THR_SIZE` = 5 % 的列 ≥ 3 列且 ≥ 一成才提。
    減半後的門檻要 ≥ `THR_NOISE` = 8 × 電壓雜訊（每列相鄰差的 MAD），而且 `threshold_unusable` 說能用（不能變成被背景電阻爬過去）；不然不提。
    建議的門檻：一直減半到「再減半也不太變」或碰到上面兩個限制。真正的切換（一下子跳起來）門檻減半 Ic 不變，所以好的資料不會被提。
  - 量到的（161 × 401 的編的 Fraunhofer，知道每列真正的 Ic）：Ic0·R = 1 mV、門檻 0.5 mV → 谷的地方中位誤差 Ic0 的 38～40 %，
    建議 0.0625 mV，改完 0.7～1.1 %、沒有找不到的列；Ic0·R = 10 mV、門檻已經 0.05 mV、雜訊 40 µV 三種都不提；超導段有背景電阻時建議 0.125 mV（沒有低到被爬過去）。
    多算的時間：7～21 ms（第一次；之後 `ic_rows` 有快取）。
  - **不自動改**：只多一行提醒和一顆「門檻改成 … mV」（`set_params({"thr": …})`，Ctrl+Z）。疊圖：各筆建議的裡面取最大的（每一筆都能用）。
  - 沒做：`gate.py`（Ic vs Vg）沒有接這個檢查（它本來也沒有 `threshold_unusable`）；雜訊大到不能降門檻時沒有改用斜率法比對。
- **1 框的邊可以拖**（`analysis1d/peak_width.py`：`move_edge`、`remove_named`；`_draw_curves` 每個框兩條 `axvline` + `Drag`，`value` 回 `{"peaks": fn}`）
  - 用現成的拖曳（`app._near_draggable` 本來就認 `axvline`）、方向鍵（`nudge`）、右鍵選單。對面自動加的（mirrored）：x → −x、lo ↔ hi，改的是原本那個框。
  - `app._drag_press`：有 SpanTool 要接這一下（Shift 或按了「＋ 框…」）時不開始拖點——不然 Shift + 拖曳在框的邊附近會兩個一起動。
- **2 正在量／還沒有點的 run**（`core/db.py` `is_empty`；`gui/app_db.py` `empty_runs`／`run_is_empty`／`live_run_id`；`gui/app_runs.py` `_pts_cell`、`empty` tag；`gui/app.py` `_items`、`plot`、`_render`、`skipped_text`）
  - `_items()`：選超過一筆時，`is_empty(ds)` 的略過（記在 `_skipped_empty`）；文字結果第一行寫略過哪幾筆；全部都空 → `_message`。只選一筆空的：照舊（功能自己的訊息）。
  - `_preload`：空的 run 記進 `empty_runs()`、不畫縮圖不做體檢。重現過錯誤記錄那一句：2D、有列但量測值是空的 run，縮圖 `reshape_grid` 丟 `ValueError`、被吞掉；
    2 筆 × 重新整理 3 次：以前 6 筆、現在 0 筆（要關掉舊電腦模式才重現得出來：雲端只有 2 核會自動開，不畫縮圖）。
  - 「正在量」沿用 `_run_in_progress` 的定義（最後一筆、沒有完成時間、15 分鐘內有寫入），`live_run_id()` 整張清單只問一次。
- **5 2D 的每步**：`compute_ranges` 在 2D 快軸那一格多放第 4 個數字「一條幾點」；`grid_shape(ranges, n_points)`；`rangecache` 讀寫都收 4 個（**沒有升 VERSION**：
  升了所有資料庫都要重讀一遍）。以前記的 2D 範圍沒有這個數字 → `_preload` 在資料本來就會讀（畫縮圖）時順便重算；舊電腦模式只有「每步」那一欄有顯示才為了它讀，
  讀了還是看不出來的記在 `_regrid_tried` 不再重試。`_step_cell`（快軸）、`_step_tip`（兩個軸）、`_step_key`。`ai/tools.py` 回傳的 `ranges` 2D 快軸也會多這一格。
- **測試**：`check_threshold_too_high`（新的一項：真值、不該提的四種、兩個功能的一鍵改）；`check_peak_width`（`move_edge`）；`check_empty_run`（`is_empty`、`grid_shape`、範圍快取來回）；
  介面：拖框的邊（含對面的、右鍵拿掉、Shift 不抓邊）、略過空的 run（一筆／全部）、清單的 ●／變淡／2D 每步。
- **「舊版檢查新版」**：沒有多連網、叫別的程式，沒動 `tools/gate.json` 列的檔案（`updategate.look_at` 對 main：要問的 0 項）。
- **推之前**：本機完整自我測試 327 s、小螢幕 1024×768 321 s 都過；`tools/inventory.py`、`tools/verify_report.py`（30／30）重跑過；`tools/prepush.py` ✓。


## v2.149.0（2026-12-25，低溫分析的對話）— 半高寬：框要比的峰；資料清單：點數、每步、⊞ 欄位；錯誤記錄裡的三個錯

使用者 14:09「一些訊息資料 我希望也能顯示出來 例如點數等等」、15:21／15:32 半高寬要比的不是自動挑的那個峰（「用滑鼠選取特定的peak是不是也能採納或是有更好的建議」）、
16:21 傳了錯誤記錄（沒有文字）。真的資料的數字、樣品、路徑不寫在這裡；測試全部用編的資料。
- **半高寬「要比的峰」**（`analysis1d/peak_width.py`、`core/peakwidth.py`、`gui/interact.py`）
  - 原因：自動挑的是「最靠近 0 的明顯峰」，明不明顯用**整條曲線**的雜訊（`noise_of`）乘 `need`。旁邊有很高的峰、進了正常態雜訊又大時，
    靠近 0 那幾個矮的不夠明顯 → 挑到外面高的那個（全部是「≤」）。
  - 做法（評估過三種：點一下峰／框範圍／清單勾）：**框範圍**。點一下只指定一個溫度的位置，峰會隨溫度移動、有的溫度沒有，別的溫度還是要猜；
    框一段 = 對每個溫度都講清楚「在這裡面找」，沒有就是沒有。點峰的功能本來就有（拖 ▼ = 這一筆指定位置），留著當逐筆修正。
  - `PW.local_noise(x, d, a, b)`：框左右各多看一個框寬（至少 30 點）的 `noise_of`；`PW.pick_in`：框裡 `find_peaks(prominence ≥ need × 附近雜訊)`，
    最突出的；有上一個溫度的位置時，突出程度 ≥ 最大的一半的裡面挑最近的；沒有 → `None`。`PW.track_in(curves, a, b, manual, need)`。
  - 參數 `peaks`（文字：`A: 10 μA ~ 40 μA; B: …`，最多 `MAX_PEAKS` = 6；`parse_peaks`／`fmt_peaks`／`add_peak`（重疊一半以上 = 改那一個）／`remove_peak`）、
    `mirror`（對面對稱的位置也量；跨過 0 的、對面自己有框的不加）。`Group(side, name, lo, hi, target, pair, mirrored, crossing)`、`groups_of(p, sx)`：
    沒有框 = 原來的 ±兩邊（`target=False`，走原來的 `PW.track`，**數字不變**）。有框時 `side`／`join`／`rule`／`lo`／`hi` 用不到（`active`），收起來。
  - 逐筆設定 `pk_at`／`pk_half` 的寫法沒變（`+`／`-` 開頭），`get_at`／`set_at`／`get_half` 多收 `Group`：同一邊有兩個框時看值落在哪個框（`owns`）；
    「這一筆不要」寫 `none@<框的中間>`（`none`、`none+`、`none-` 照舊）。
  - 圖：框 = 淡色帶＋名字（對面的加 ′），一個框一個顏色（`PEAK_COLORS`，對面同色、虛線方塊）；`style_of`。關係圖圖例「A · I > 0」；
    超過 2 組時結果卡一組一張（低溫 → 高溫）。匯出 `peak_fwhm` 最後多一欄 `framed_peak`。
  - `SpanTool`：`spec` 多 `add(a, b)`／`remove(x)`／`none`。`app._span_arm`（圖上方「＋ 框要比的峰」設的時間，90 秒內的一次左鍵拖曳不用 Shift）；
    Shift + 右鍵 → `remove`。放開時先 `_drop_patch()` 再 `set_params`（以前重畫後才拿，`patch.remove()` 對已經清掉的圖丟 `NotImplementedError`、被吞掉）。
  - `app._on_param_change`：以前只有勾選、下拉改了才 `_refresh_active`；現在功能裡有任何 `active` 的參數就都叫（`peaks` 是打字的，框了以後「對面也量」要出現）。
- **資料清單**（`gui/app_runs.py`、`gui/app.py`）：欄位多 `step`（「每步」：1D 整條掃描的路 ÷ (點數 − 1)，`run_step`／`_step_cell`；2D、讀取中不寫）；
  `_fit_tree_columns` 收的順序改成 時間 → 每步 → 第二個範圍（**點數不再收**）；`gui_settings["tree_cols_on"]` = 使用者自己勾的，窄也不收；
  搜尋列 `_cols_btn`（⊞）→ `tree_cols_popup`；`tree_cols_menu_build()`（不跳出來的，給測試）會把「太窄先收起來」的欄標出來，再勾一次 = 釘住。
- **錯誤記錄裡的**（只記結論）：
  1. 逐筆設定的格子按 Enter 沒反應＋`StopIteration`：參數區拿 `_panel_cache` 留著的那一份時，`item_tree` 換回來了但 `self._item_cols` 還是最後**建**的那張表的。
     → `_edit_item_cell` 的欄位改讀表自己的 `tr["columns"]`、對不上就說；快取多存 `item_cols` 和 `undo`（↶ ↷ 按鈕也一樣是舊的）。
  2. 選到還沒有點的 run（正在量）：`curve.py` 的 `np.nanmin` 丟 numpy 的錯。→ 那一筆寫「還沒有資料點」，全部都沒有 → 中文的 `ValueError`。
  3. 滾輪在下拉選單上：`ScrollFrame._dispatch` 對沒有 `yview` 的元件叫 `yview()`（被吞掉，畫面沒事）。→ 先看 `hasattr`。
  另外記錄裡有 40 筆「這筆 run 沒有資料點」（`app_db.py`）：選了還沒開始量的 run、訊息本身是對的，沒改。
- **測試**：`check_peak_width` 加一段（框的矮峰對真值、有沒有峰、對面、文字的讀寫、各組的逐筆設定）；`check_empty_run`（新的一項）；
  介面：框（按鈕 → 拖、沒按不算、Shift + 右鍵拿掉、清掉）、`mirror` 開關、兩個框的圖例和卡片、切功能回來改格子、清單的欄位／釘住、下拉選單上的滾輪。
  測試裡 `Treeview.bbox(iid, "#3")` 的 x 和 `identify_column` 在自我測試的視窗裡對不上（差一欄），所以點格子的位置用 `identify_column` 掃出來。
- **「舊版檢查新版」**：這版沒有多連網、叫別的程式，也沒動 `tools/gate.json` 列的檔案（推之前 `updategate.look_at(".", "origin/main", "HEAD")`：要問的 0 項、提一下的 0 項）。
- **推之前**：本機完整自我測試 382 s、小螢幕 1024×768 342 s 都過；`tools/inventory.py`、`tools/verify_report.py`（30／30）重跑過；`tools/prepush.py` ✓。
- **還沒做**：框的範圍不能在圖上拖邊緣調整（要重框，或改那一格的數字）；框跟著溫度移動（峰移出框的溫度會寫沒有，要框大一點）；
  2D 清單的「每步」；量測頁沒有動。


## v2.148.0（2026-12-25，低溫分析的對話）— 量測頁：安全停止馬上回應、狀態列、開始固定在下面、換外觀控制台留著

（開工時佔的是 v2.147.0、推了 `claim/v2.147.0`；做的時候 Daybook 對話用同一個號碼推了「舊版檢查新版」上 pending，所以接在它後面、改成 v2.148.0。）
使用者 11:29 要「資深工程師的角度」看量測頁，11:43 回「1到8都做」（第 1 項動到安全收尾，列清單時先問過）。全部只用模擬儀器量過、測過。
- **1 安全停止（引擎）**：以前 `safe_stop()` 先 `abort()`（`join` 最多 5 秒）才開始：介面卡 1.5～5 秒，超過 5 秒控制台還寫「連不到量測引擎」；
  等不到就直接開歸零的執行緒 → 量測那一段和安全停止**同時在設同一個輸出**（量到 31 次交錯）。現在：`_halt`（安全停止要接手）、
  `_released`（量測／斜坡那一段不碰儀器了）、`_stopper`（連按兩下只跑一段）、`_stop_lock`（收尾一次一份）。`safe_stop()` 馬上回來，
  歸零的執行緒等 `_released`（最多 `STOP_WAIT_S` = 5 秒，等不到寫進紀錄、照樣歸零）。`_ramp_to` 看到 `_halt` 一律放手（連 `abortable=False`
  的量完歸零也是：歸零交給安全停止，順序不變）。`abort(wait=)`：介面送來的只等 0.3 秒；量測那一段還活著就不把狀態改成待命。
  `_step_to`（點和點之間補的斜坡）、每點等（改用 `_wait`）都看得到停止。順序、速率、`safety.py` 都沒改。
- **1 沒想到的錯**：`_run_sweep`／`_run_sweep2d`／`_run_ramp` 加 `except Exception` → `_sweep_failed`／`_fail`（自動安全收尾）＋ `finally: _released.set()`；
  `_safe_stop_run` 的 `refresh()`、每個輸出、關輸出都各自接住任何錯（一個失敗不擋下一個）。測試用 `KeyError` 重現：以前電流留在 1.8 µA、狀態卡在量測中。
- **1 介面**：`Console._send_now`（背景送、結果回主執行緒 `_sent`）；`do_safe_stop`／`do_abort` 不再在主執行緒等。量到：呼叫 5 ms、畫面最長停 68～88 ms。
- **3 狀態列**：`Console._build_strip`／`show_strip`／`state_text`／`outs_text`／`phase_text`（後三個是純函式）。引擎 `job["phase"]`（`_phase`：走到起點、
  量測前、換下一條、量完歸零、安全停止的哪個輸出）、`job["kind"]`、`status()["output_on"]`（`_read_switches`：待命時跟著 `refresh` 讀；量測中不另外問儀器）。
  狀態列高度固定、不照內容長寬（`pack_propagate(False)`）：字變長不會把視窗撐大；放不下用 `one_line` 變「…」。真實儀器：琥珀色（紅色留給安全停止）。
- **2 開始固定在下面**：`SweepPanel.act`（`frame` 的第 1 列）放預估、開始／加到排隊／停止、進度；進度條、進度文字有東西才 `grid`。「📈 在分析頁打開」搬到圖的上面（有量完的 run 才出現），左邊那一塊矮約 48 px。
  表單的 canvas 要求高度改 160（以前是 Tk 預設 7 cm，125% 時 331 px）；嵌在主視窗的 `_measure_view` `pack_propagate(False)`——
  不然下面那一塊長高時整頁要求的高度超過視窗，主視窗最下面的狀態列被擠出去（探測時真的發生）。
- **5 範圍**：`SweepPanel.range_text(spec)`（表單 → 「I：-1 μA → 1 μA，每步 20 nA」；2D、固定、來回），在送去問引擎之前算好、跟預估一起顯示。
- **6 按鈕**：第二列六顆以內：還缺什麼、range／gain、（量過的 notebook）、`btn_setup`「⚙ 設定與解鎖」（`setup_menu`）、`btn_tell`「🔔 通知與回報」（`tell_menu`）、
  切換到真實儀器；溫度那一段（`trow`）也是 `FlowBar` 的一項。沒有「⋯ 更多」（同分析頁 2026-12-24 的規則：照要做什麼分）。`btn_init`／`btn_ok`／`btn_verify`／
  `btn_claude`／`btn_more`／`more_menu` 沒有了；說明文字裡的位置（needs、config、unlock_ui、verify、helptext、README）跟著改。
- **7 顏色**：新檔 `measure/look.py` 的 `c(名字)`（muted、ok、error、info、field…，深色時狀態色調亮）；六個介面檔的 38 個寫死色碼都換掉，
  自我測試擋（`check_console_text`：`*_ui.py`＋`gui.py` 不能有 `"#rrggbb"`）。`tk.Text`／`Listbox` 給底色（深色時不再是白的）。`notify.py` 的圖是傳 Telegram 的 PNG，不算。
- **4 換外觀**：`App.rebuild()` 存 `measure=self._measure_keep()`（存表單、`con.close(shutdown_sim=False)`、記模式／分頁／有沒有顯示／視窗位置），
  新的 App `_measure_reopen`（引擎還在才開、回到同一個分頁；原本在看分析就留在分析）。以前：引擎照量、控制台不見、舊的輪詢執行緒還在跑。
- **8 重畫**：`SweepPanel.redraw_gap(cost)` = cost × 4，夾在 0.3～3 秒；`draw_event` 量每次真的畫多久。41×201 的色圖（一次約 0.18 秒）從每 0.5 秒一次變成約每 1 秒一次。
- 測試：`量測：安全停止馬上回應…`（6 段約 1 秒；用事件卡住量測那一段，不靠時間差）、`量測：狀態列的文字…`、控制台視窗（選單內容、最多六顆、開始按鈕在 760×480 也看得到、按安全停止不卡視窗）、
  主程式 `_measure_keep`／`_measure_reopen`。
- 沒做、之後可以做：真實儀器上的驗證（等使用者的安全數值；先接 1 kΩ 假負載）；進度條在深色主題的底色（ttk 外皮的事，分析頁也一樣）；
  量測引擎的程序裡被忽略的錯誤也盤點一次。


## v2.147.0（2026-12-25，Daybook 對話）— 收更新時由現在這一版檢查新版｜狀態：推 pending（接在還沒收的 v2.146.0 後面）

使用者 2026-12-25 要「舊版檢查新版」，所有軟體都要有（11:30 貼回清單）。原因：軟體和檢查都是 AI 寫的，同一次更新可以兩個一起改。
- `lta/updater.py` `gate_check`：`_receive` 裡雲端通過之後、`merge` 之前。用 `lta/core/updategate.py`（yeep-core 1.15.0）；保護清單 `tools/gate.json`。
- 規則在 `CLAUDE.md`「更新不能自己放寬保護」。測試：`lta/selftest.py`（用暫存的 git repo 走一次收更新）。介面、分析、量測沒有改。
- 這一版自己是舊的收更新程式收的，下一版開始才會檢查。

## v2.146.0（2026-12-25，低溫分析的對話）— 筆電螢幕的參數區變高、圖例先找空的角落、輸出是關的不能開始量

使用者 01:49「整個介面功能還有什麼能繼續更新的 持續做」。先用 1536×864、125% 的 53 張截圖和實際操作找問題，再修。
- **參數區**：同樣的視窗原本只露出一兩個參數（約 80 px）。`_mid_tight`：`prm` 比 `MID_TIGHT`（400）矮 → 收起「存圖大小」下拉（⚙ 存圖設定裡就有）、「篩選參數」變成 ⌕（`_place_filter_row`、`_pf_want`）。
  `prm` 的高度不受自己收放影響，不會來回跳。標題那一格一定留著（使用者 2026-12-24）。
- **工具列**：`TINY_IN`（圖那一欄 < 520）：copy → 輸出、focus → 畫面，少折一行（約 36 px）。
- **圖例**：`_legend_covers` 改成看實際放的位置（loc="best" 也要看：它只保證蓋得最少）、scatter 的點、點很少的線的線段、★ 這種標記（蓋到就一定移）；`_free_corner` 先換角落。
  `tidy_legends` 開頭先問 `get_xlim/get_ylim`：matplotlib 的自動範圍是延後算的，沒問就會用 0～1 去判斷。
- **量測：輸出是關的**（改測試時發現）：安全停止會關輸出（`off`），之後沒有任何地方打開或檢查 → 接著量的整筆是雜訊；先設電流再開輸出則會跳一大步到樣品。
  `Engine._need_output_on`（`start_sweep`、`set_output` 目標不是 0 時）：真實模式 → 擋下、說明要到面板打開，**軟體不替使用者打開輸出**；模擬模式自己打開。歸零、別台儀器不受影響。安全收尾本身（`safe_stop`、`safety.py`）沒有改。
- **量測即時圖**：`measure/plotaxis.py`（`eng_axis`、`min_span`），切線、色條、Telegram 小圖共用；刻度已經帶單位時軸名稱不再寫「(A)」。
- 量測頁介面的檔（`sweep_ui`、`verify_ui`、`needs_ui`）被忽略的錯誤也會記下來、進 `check_swallowed`；引擎和安全收尾照舊不動（`tools/quiet_codemod.py` 開頭寫的決定）。
- 沒做：收更新時少跑窄視窗檢查（要使用者明確同意才能改「收更新整套跑」）。


## v2.145.0（2026-12-25，低溫分析的對話）— 被忽略的錯誤也算沒通過、半高寬頁寫「建議重掃」

使用者 00:55 選了評估過的 1、2。
- **被忽略的錯誤**：v2.144.0 的 `tidy_legends` 在 matplotlib 3.5 遇到色條就 AttributeError，被 `_swallowed()` 吞掉、整段沒作用，測試照樣全過。
  `core/quiet.WATCH`（平常 None；自我測試設成 {}）另外記 (檔名, 函式, 錯誤種類, 出錯的地方)；`selftest.check_swallowed` 最後一起看。不算：OSError、視窗已關的 TclError、`KNOWN_SWALLOWED`（要寫原因）。
  雲端和 Linux 會擋；使用者電腦上（收更新）只列出來（那台可能少裝可有可無的套件，不能因此收不了；要擋就設 `LTA_STRICT=1`）。量測引擎的子程序不在範圍內。
  第一次盤點整套測試只有 9 種：修了 `_place_bars`（重建過的群組還在名單裡 → 整段排版中斷，v2.135.0 起）、`settings_dialog._walk_texts` 改成只接 TclError、測試用的假 ctx 補上 db。
- **建議重掃**：`core/peakwidth.rescan`、`rescan_all`、`nice_down`；`peak_width._rescan_text`。間隔 = 現在的 1/5 以下、取 1／2／5 × 10ⁿ；範圍 = 峰左右各 6 個量到的寬度，夾在這次掃過的範圍裡（不會建議更大的電流）。
  已知答案：真實寬度 0.6、1.2、2 格的峰照建議再量一次，寬度差 8 % 以內、不再標「≤」。量到的數字（FWHM）沒有改。


## v2.144.1（2026-12-25，Yeep Hub 對話）— 隱私規則加「規則和詢問不算保障」（只改規則）｜狀態：已推 pending

使用者 00:53 要求：Daybook 的隱私規則多的那一段放進每個軟體。`CLAUDE.md`、`AGENTS.md` 那一節多四行（原稿在 Yeep Hub 的 `CLAUDE.md`），程式沒有改。
不用單獨收：下一版接在這後面做，一起收就好。



## v2.144.0（2026-12-24，低溫分析的對話）— Ic 邊界的點可以手動移、圖例不蓋資料、每種分析的窄視窗檢查、元件實際操作測試

使用者 22:18 貼回評估過的三條建議。
- **描邊點手動移**：新的共用參數 `edge_fix`（`58+120=123.4uA`；`ic_edges.py` 的 `parse_fix`、`set_fix`、`merge_fix`）。`apply_exclude` 先套固定值、再套排除（同一點兩個都有 → 排除優先，放回時是移過的位置）。
  `PickTool` 加 `move`／`moved`：從點上往上下拖（|dy| > 2|dx|）= 移動，斜的、橫的 = 框選，點一下 = 排除。移過的點畫 ◆，用原本的 `lta_drag`（方向鍵、右鍵恢復自動／排除）。
  `Drag.value` 可以回傳 `{參數: fn(舊文字)}`，一次改兩個參數、一次 Ctrl+Z。描邊設定檔多 `moved`（舊檔照樣讀得到）；批次 `fix`。
- **圖例**：`_common.tidy_legends`（重新排版時跑一次，只管「圖例位置＝自動」的圖）：蓋住資料、佔太大、右邊放不下 → `legend_under` 放到圖下面，長名字折行（`_fold`，原名留在 `lta_orig`）。
  使用者拖過的、改過名字的、藏起來的都照舊。`tidy_ylabels`：上下疊三張以上、軸名稱比圖高 → 同一欄同名的只留中間那張。
- **窄視窗**：自我測試把圖區縮到 400 px 左右，40 種分析各畫一次，檢查超出圖外、被擠扁、圖例蓋住（`narrow_problems`；約 20 秒）。抓到的都修了：Ic vs T 擬合、背景相減標題、疊圖右軸、
  3D 瀑布圖（v2.137.0「放得下就縮進一個畫面」把 `_lta_rows` 的兩個畫面高蓋掉了）。
  圖區又窄又矮時 constrained 排版會**整個放棄**（不是擠，是完全沒排：色條壓在圖中間、Y 軸名稱被切掉；雲端 Mac 的測試抓到「雙閘極：電荷中性線」）→
  `_layout_failed` 看座標軸還在不在沒排過的位置，是就 `_grow_plot` 把圖加高、往下捲，並記住這種圖在這個寬度要多高（`_need_more`，只在這次執行）。
  量測電腦的 matplotlib 3.5：色條的座標軸沒有 `get_subplotspec`、也沒有 `matplotlib.layout_engine`（有色條的圖整段會白做）→ 用 `_common._spec`、`get_constrained_layout`。
- **元件實際操作**：`selftest.operate_widgets`：按鈕七種、勾選、單選、下拉三種、上下鍵、分頁、輸入框五種、捲軸兩個方向、滑桿，真的按／選／打字／拖（v2.141.0 的捲軸看起來正常但拖不動，當時沒有測試抓得到）。
- 數字：沒有手動移點就和 v2.143.0 完全一樣（驗證案例 30/30）。


## v2.143.0（2026-12-24，低溫分析的對話）— 修好捲軸、峰的半高寬 FWHM 對 T、標題放在設定列

- **捲軸拖不動**（使用者 21:09）：v2.141.0 的 ttk 零件叫 `Lta.vthumb`、`Lta.vtrough`；ttk 是照名字最後一段（`thumb`、`trough`）找滑塊來擺位置的，所以滑塊永遠佔滿整條。
  改成 `Ltav.thumb`…；軌道加底色、滑塊最短 32 px。測試：394 列的清單真的拖一次、視窗裡每個捲軸都要有滑塊和軌道。
- **標題**（同一則）：功能沒有刪掉，但 v2.140.0 拿掉「⋯ 更多」後只剩「畫面 ▾」和「多張圖・大小」裡的 ✎，疊圖自動標題又是空白的（點不到）→ 圖例、顏色、排序那一列加「標題」（`set_fig_title`、`_sync_title`；和 ✎ 視窗存同一個地方）。
- `RowTip`：提示開著時每 0.25 秒看滑鼠下面是不是同一列，不是就收（以前用捲軸、鍵盤捲走會留著別筆的小圖）。
- `Flow.reflow`：裡面的元件全部收起來的群組不再佔位置（窄視窗時圖上方以前空一整列）。
- **Ctrl+K 找過的**（使用者 21:54「尋找介面可以紀錄曾經尋找過哪些功能」）：`core/findlog.py`，存 `%LOCALAPPDATA%\LowTempAnalysis\find_history.json`（只在本機、不跟著匯出設定）。
  沒打字時分段列：🕘 找過的（8 個，寫當時打的字）、⭐ 常用、最近用過、全部功能；打一樣的字或開頭 → 上次選的排第一。
- **峰的半高寬 FWHM 對 T**（使用者 21:13）：`core/peakwidth.py`（純計算）、`analysis1d/peak_width.py`。左右的底不一樣高時各用自己的半高；寬峰的峰頂用拋物線（最高點會被雜訊墊高）；
  分辨率 = 理想台階經過同樣的微分後的寬度，量到的太接近它就標「≤」（`limit_of`：很窄的峰落在兩點中間會量成兩格寬）。`clear_ones`：台階邊緣的小凸起不算峰。
  兩邊都量是預設（使用者 21:52「兩條線各自比較 I>0 或 I<0」），`join` 可以分開兩張。逐筆設定 `pk_at`、`pk_half`（正、負兩邊用 ; 分開）。


## v2.142.0（2026-12-24，低溫分析的對話）— 真實資料核對轉折線／平台、擬合不用修過的點、同一張圖不畫兩次、深色「液氦・夜」

使用者貼回評估過的建議 1–5。
- **真實資料核對**（使用者以前給的樣品 .db；資料不在 repo，只寫結論）：
  - `core/plateau`：同一組接點各溫度的平台高度很一致；同樣的資料「減平均」會被兩端不對稱帶偏很多。沒有改程式。
  - `core/steps.auto_lines`：和使用者原本 notebook 填的位置（`DEFAULT_LINES_TEXT`）比，差幾格的程度（填的是搜尋起點，不是精確值）。找到三個錯：
    1. `_side_steps`「挑最大、遮掉旁邊、再挑最大」會挑到寬斜坡的半山腰 → 和已挑到的台階之間要掉下來一次（< 0.9 倍）才算另一個。
    2. `_link` 規定每條都要配到，內圈消失後整個溫度放棄 → 配不到就少配一條；相鄰溫度縮到不到 0.45 倍不接（以前 0.2 倍，會接到別條線）。
    3. `floored_log` 用整條估雜訊，一側吵 20 倍時低估 → 正負電流各自估。
  - 沒有轉變的 5 組接點：修完都沒有誤報。
- **擬合不用修過的點**：`@analysis(..., fits=True)` → `registry._fitting`（有修過的筆才複製一份 `Item.fitting=True`）→ `repair.apply_curve(fitting)` 把平滑、直線補當成拿掉；佔一半以上照用。
  重複 200 次：直線補一段的 ± 只有約 2 % 蓋得住真值，拿掉後 68 %。新的擬合類分析記得加 `fits=True`。資料處理的「平滑」（整條）沒有動，照舊只提醒。
- **同一張圖畫兩次**：`App.plot()` 只把 `_plot_job` 設成 None、沒有 `after_cancel` → 排好的那次照樣畫。開視窗測試 132 → 101 s（雲端）。
- **自動找完手動微調**（使用者 19:31「自動尋找後也要能手動微調」）：`gui/nudge.py`（新）——點一下可以拖的點 = 選起來，方向鍵移一格（`Drag.step`，沒給 = 軸範圍 1/500）；
  圈畫在 Tk 畫布上，存圖不會有。`Drag.also` = 動這一點時一起改的參數。`steps.lines_text` 把自動的線寫成文字（`only`／`manual` 選項），參數 `mine`＋`FINDS[3]`；
  拖曳、方向鍵、右鍵都會先固定（`step_transitions.freeze`），不然換了選的 run、名稱對調時，調過的點會跑到別條線。真實資料：固定前後每一點完全一樣。
- `_begin_group`／`_end_group` 可以一層包一層；`_apply_changes` 復原時，現在這一頁就有那個參數就不跳頁（共用設定的功能以前會跳到「線性化」）。
- **窄視窗圖被擠扁**（Mac 雲端畫布 329 px 寬才看得到；v2.141.0 也有）：放在圖裡面的圖例比圖寬 → constrained layout 替它留位置 → 圖剩 7 px 寬。
  `_common.free_inner_legends(fig)`（每次重新排版前，`_relayout_next`）讓沒有指定位置的圖例不參與排版；放右邊、放下面（`bbox_to_anchor`）的照舊。`ic_edges` 圖窄於 420 px 時圖例一欄。
- 測試：圖只畫一次之後，旁邊的面板改變畫布大小、0.15 秒後才重新排版，這時候算的像素位置是舊的 → `_plot_done` 等到圖和畫布一樣大才往下測
  （比 `app.fig.bbox.size`；`canvas.get_width_height()` 是除過 device_pixel_ratio 的，不能拿來和 `winfo_width()` 比）。以前多畫一次剛好蓋掉這個時間差。
  搜尋框打字的測試清掉文字後，等清單回來、把 run 選回來再往下測（以前偶爾圖還沒回來）。
- `colors.look_dark`、`LOOK_DARK`；`toggle_dark` 和 Yeep Hub 的共用深色：現在是「液氦」系列就換到「液氦・夜」，其他配色照舊。
- `chan_row` 移到標題下面自己一整行。

### 追加（2026-12-24，Yeep Hub 對話）— 會涉及使用者隱私的改動先問（只改規則，版本號不變）

使用者 20:39 要求寫進每個 Yeep 軟體的 repo：「如果有任何對話需要更改任何東西 要涉及我的隱私的時候在那個對話提醒『這樣做會涉及我的隱私』再三跟我確認 除非我同意 不然就是忽略不做」。
- `CLAUDE.md`、`AGENTS.md` 多「會涉及使用者隱私的改動」。原稿在 Yeep Hub 的 `CLAUDE.md`，要改先改那裡，再用 Yeep Hub 的 `tools/privacy_rule.py <資料夾> --write` 放過來。程式沒有改。
- 使用者 20:48 補一條（同一節最後）：修改、優化時自己建測試檔把功能測過，用完刪掉。

## v2.141.0（2026-12-24，低溫分析的對話）— 介面重新設計（「液氦」配色、自己畫的圖示、圓角外皮）

使用者：「用藝術總監的角度來審視…符合美術生的審美 讓人看到眼前一亮…而不是單純很陽春的設定介面跟按鈕操作」。
看到的問題：沒有主題（和任何表單程式一樣）、每樣東西一樣重（到處是框線）、圖示是字型裡的符號（粗細不一）、直角圓角混用、勾選是 ×、下拉選單雙層框。
方向：顏色從稀釋冷凍機來；**只有一個讓人記住的東西**＝標題列刻的 |sinc| 干涉紋；鍍金只給「▶ 繪圖」；其他安靜、少框線、一套圓角。
- `gui/icons.py`（新）：24×24 格子、同一支筆的雙色圖示 95 個（Pillow 放大 8 倍畫）；`FEATURE`（分析 → 圖示）、`KIND`、`GLYPH`（按鈕文字開頭的符號 → 圖示）。
- `gui/skin.py`（新）：ttk 的 image element（九宮格）；一種元件一張小圖、換配色只換內容。`width=1, height=1, padding=…` 一定要寫：沒寫時 ttk 用圖的大小當最小、用 border 當內距
  （按鈕會被撐高、捲軸胖一倍 → 窄螢幕的圖變窄，截圖檢查「圖比顯示的地方寬」抓到的）。`On.…` = 放在淡主色底上的版本。`restore()` 回到 clam。
- `gui/brand.py`（新）：標題列的干涉紋、圖示換色。標題列放不下時先把按鈕名稱縮成兩個字，再不夠就不放紋路（功能優先）。
- `monoicons._options`：多了 `_draw`（符號 → 圖示）、`_on_soft`、tk 勾選框換外皮。自我測試照文字符號跑（`DRAWN` 關著）；`lta screenshot` 會打開，截圖和使用者看到的一樣。
- `widgets.Pill`、`round_box`、`repaint_round`；`FeatureList._look` 統一畫功能卡片；`colors.look_theme`、`LOOK_BASE`；`App._migrate_look` 只把用「預設藍」的人換一次。
- 速度（雲端 2 核）：開視窗約 0.9 → 1.1–1.3 s；1D ↔ 2D 約 70 → 110 ms（一開始 280 ms：每次都重新量字、重畫；而且 `_FONTS` 和 `text_width` 的同名互相清掉）。
- 沒動：圖上資料的顏色（`PLOT_CYCLE`）、存圖的樣子、量測的安全停止。


## v2.140.1（2026-12-24，低溫分析的對話）— 收更新在使用者電腦沒過：測試的等待時間

使用者的電腦：`量測：控制台視窗` 失敗「圖 935→569、區塊 569→869」＝量到的是**前一個**大小，圖還沒重畫（固定 `pump(0.6)`，那台那時比較忙，整套 514 s）。
- `measure/selftest.py`：改成等 `sp._resize_job is None` 而且最後一次 `<Configure>` 的寬 = 現在的寬（最多 20 s）才量。程式本身沒改。
- 驗證：把重畫故意延遲 1.5 s → 舊的測試一定失敗、新的通過。**測試裡要等畫面更新的，一律用 `until(條件)`，不要固定秒數。**


## v2.140.0（2026-12-24，低溫分析的對話）— 選資料 → 處理 → 輸出、對齊平台、拿掉「⋯ 更多」

使用者（附照片）：手動選幾筆之後要能微分、取對數、複製／匯出，由當下決定匯出原始疊圖或處理過的；打 run 編號就能選；「更多」裡面太多要重新整理；
DC drift 造成整條平移，要一鍵對齊超導平台、也能手動調。
- `gui/workbar.py`（新）：標題下面的「處理」「平移」「輸出」三列（`app._work_open`，和修 noise 同一個位置、互斥）。一鍵開關 = `pipeline.quick_toggle`（照 `QUICK_RANK` 插到該在的位置）。
  `offscreen(raw, data)`：背景畫「單純疊圖」；借用 `raw_mode`＋`SP.pause`，畫完一定還原。數據給沒有疊圖平移的。
- `core/figdata.py`（新）：直接讀圖 → 表格。原因：上下對照、疊圖、上下掃比較、所有色圖的 `res.export` 是空的，FFT 只有峰。`export_csv` 沒有表時也走這裡。
- `core/plateau.py`（新）：從電流 0 往兩邊走到離開平台（6 倍雜訊或範圍的 0.2 %），取中位數；沒有平台 → 電流 0 附近。`pipeline` 的 offset 多一種「超導平台（自動找）」。
  合成資料（12 條、Ic+ 470–558 μA、偏移 ±2.5 mV）誤差 < 20 μV；同樣的資料「減平均」會把平台推開 8 mV（使用者照片上的樣子）→ `curvecheck.mean_shift` 會提醒。
- `gui/shift_ui.py`（新）：手動平移，存在 `repair.RAW` 的 `{"op": "shift", "dy"}`（SI），`pipeline.with_shift` 放在最後一個歸零步驟後面、微分前面。`count()` 不算它。
- `pipeline` 新步驟 `unclip`：每一條各自拿掉頂到上限的平台（一開始做成「只留 ±X」，會把每條往上跳的地方切掉，改掉了）。
- `gui/pickbar.py`（新）、`runfilter.split_runs`：兩個以上的編號 = 「或」；只有一個數字照舊（run 或名稱裡有）。最近 6 組、取名的組合存在 `_view`。
- 工具列：`ICON_IN`、`MENU_GROUPS`、`_menu_items`；`icon_where` 回傳 "bar"／"proc"／"cmp"／"view"。很窄時（< 520 px）圖的設定三顆收進「畫面」。
- 沒做完：使用者的真實資料還沒對過（平台的判斷只用合成資料驗證）。


## v2.139.0（2026-12-24，低溫分析的對話）— ⌫ 修 noise：任何分析的圖都能手動修

使用者：「不論是做過什麼分析 例如微分 或是取log之類的 或是原始圖 都要能手動調整處理雜訊等等」。
- `core/repair.py`（新）：`RAW {run: {通道: [op]}}` 改原始資料、`VIEW {功能: {線的鍵: [op]}}` 只改圖。op = `cut / line / smooth / level`，同一段再修 = 換掉上一次的。
  `registry.raw_curve`、`raw_map` 套用 RAW；`proc_key` 把拿掉的點和修改都算進快取的鍵（修掉「拿掉跳點後 `linearized` 還用舊快取」）。
- `gui/noise_ui.py`（新）：畫好之後 `tag_lines` 幫每條線記鍵（哪一筆｜第幾張圖｜圖例剩下的字｜第幾條），所以**新的分析不用另外接**；
  `raw_from_view`：橫軸就是掃描的那個量才換回原始的第幾點，來回掃分不出去回程、或橫軸是別的量（頻率、量到的電壓）→ 只能修這張圖。
  上下共用橫軸時軸名只在下面那張，`x_factor` 往共用的軸找。那一列放在 `_head_extra`（取代提示、結果卡），不蓋住圖。
- `interact.EraserTool`：色圖優先於疊在上面的點（`alt` = 改選）；框到好幾筆 → `_only` 輪流；從圖外 40 px 內開始拖也算；超過 30 點改用螢光筆底色。
  那一列第一格寬度固定、「平滑」一直用同一種樣式：文字變了按鈕不移位（實際連按「▸」時按到過「直線補」）；`alt` 存成（文字, 方法名稱, 參數）跟著 `_noise_sel` 走，修完重畫還能接著改選。
  `app_raw._legend_outside`：圖例在右邊外面時處理標籤改寫右下角（以前和第一行圖例疊在一起）。
  **元件的屬性不要叫 `_w`**（Tk 自己的路徑，會整個不見）。
- 存在 per-run 設定的 `__fix__`、`*_spikes.json` 的 `fix`、結果檔 `provenance.manual_repairs`（`docs/data-format.md`）。原始資料模式會先放回 RAW 和 VIEW。
- 驗證：`check_repair`（直線補、平滑、接回去對照已知答案；沒選到的點一點都沒變；放回一模一樣）；介面測試在曲線、微分、扣背景、R(T)、色圖、Ic(B) 上實際框。
- 限制：平滑、補上的點不是量到的，拿去擬合誤差會偏小 → 按鈕的說明寫了建議用「拿掉」。整段平滑後，和旁邊相接的地方微分會有和雜訊差不多大的小跳動。


## v2.138.0（2026-12-24，低溫分析的對話）— 自動找轉折線、清單縮矮、少量文字寬度

- `core/steps.auto_lines`：`floored_log`（雜訊以下壓平，不然超導段取 log 全是假台階）→ `_side_steps`（每筆每側最多 3 個台階）→ `_link`（線不交叉、一起縮的配法；
  看不出是哪一條就不接，`seen` 記有接到的溫度，`detect` 不會在別的溫度硬找）。位置是「電阻開始變大」，有圓角時比斜率最大的位置小（合成資料最多差 7 格／400 點）。
- `step_transitions.use_auto`：預設「自動判斷」只在設定完全沒改、而且每一筆都掃不到預設 edge 時才用 → 原本樣品的結果不變。自動時不經過兩側線性化（edge 可能切到轉折）。
- `ic_vs_T.gather`：自動找而且只有一個轉變、沒有手動修改 → 用 `direct_positions`（斜率最大，T_c 比較準：2.196 對 2.2 K；用台階位置是 2.156）。
- `_fit_list`：只改畫面；存的是 `_mid_base`。參數區 < 260 px 時先讓出「完整描述、全選那一排」（筆電上本來就看不到）。拖過分隔線 → `_mid_manual`，這次開著不再動。
- 效能（py-spy 取樣，不要用 cProfile：3.12 會把別的執行緒算進來）：`Font.measure` 佔介面測試 13 % → `widgets.text_width` 快取；`_decimate_lines` 的 findobj 每張圖約 20 ms → 只看 `ax.lines`。
  介面測試的主執行緒 115 → 99 s（第一項）。剩下最大的是 matplotlib 自己畫圖（約 1/3）。


## v2.137.0（2026-12-24，低溫分析的對話）— 用完全沒有理工背景的角度操作後的修正

做法：全新的使用者資料夾、1536×864，只用滑鼠照直覺點（不看說明），記下卡住的地方；再用 52 個日常用語試搜尋。
- `lta/plain.py`（新，只有文字）：`PLAIN` 每個功能一句話＋重點、`GLOSS` 結果卡符號、`EVERYDAY` 日常用語 → ACTIONS 代碼。**加新功能要補一條 PLAIN**（`check_plain_words` 會擋；那一句不能用符號）。
- `gui/plainbar.py`（新）：標題下面那一行、「看懂這張圖」小視窗、還沒開資料時中間欄的三步說明（`cover`）。`plain_on` 沒設過時跟著簡單模式。
- `app_cond._auto_pick`：只有使用者真的按了滑鼠才會（`Tooltip.pressed_within`；bind_all 比元件自己的動作晚，所以等 60 ms 再看）。`gui_settings["auto_pick"]` 可關。
- `Tooltip._press`：按過之後滑鼠離開 12 px 才再提示。
- `linearized.auto_edges`：只有「預設 edges」沒改過、而且這筆掃不到時才用掃描範圍的 70 %；自己填的照填的（填錯要說）。
- `ic_vs_T.direct_positions`＋`SOURCES[2]`：斜率變化最大＋`_is_switch`；前兩種來源**全部是 0 才**自動改用（有找到點的結果不變）。曲線名稱用 outer，最終圖的設定才對得到。
- `_show_error`：單行的 ValueError 用黃色「這筆資料還畫不出這張圖」。
- 選單：`_tools_menu_build` 最後兩個 cascade；ACTIONS 的位置改成「🧹 清理與檢查 → …」。
- 還沒做：左欄的 4P／1D／磁場對完全的新手還是難懂（使用者自己每天用，不改名稱）；1536×864 時參數區只看得到 3–4 項。


## v2.136.0（2026-12-24，低溫分析的對話）— 核對霍爾／Ic 邊界／Landau fan、用不到的參數收起來、不畫空的座標軸

- **核對（合成資料、已知答案）**，三項都進自我測試和 `docs/驗證案例.md`：
  - 霍爾 `hall.slope_err`：把斜率寫成「原始點 × 權重」再傳遞誤差（取代 `antisym_slope_err`，那個假設磁場等距，不等距時低估 3 成）。
    `even_slope`：混進來的 R_xx 變多快 → 磁場零點差 10 mT 會讓 n 偏超過 1 % 時提醒。
    **還沒解決**：隨機漂移時誤差仍低估（放大倍數有標出來，但估不準）；這要靠來回掃，不是換公式。
  - `ic_edges.grid_bin`：dV/dI 在很密的電流軸上全是雜訊（1001 點、2 μV：只描到 31 %、27 % 錯）→ 先平均成約 160 格；雜訊 > 0.8 × 電阻差時再加倍（至少留 80 格）。
    ≤ 240 點而且雜訊小 → 完全不動。dV/dI 峰法本來就偏大約 0.7 格，沒有改（照舊）。
  - `landau_fan.fan_fit`：讓 ν 線上的 R 比旁邊低最多的 (C, V₀)；誤差用磁場分段 jackknife。第二好的答案 > 0.7 倍、或落在搜尋範圍邊上 → 說不確定。
    約 0.5 s，所以預設關、按一鍵才算。量子電容開著時不給「填進閘極換算」。
- **用不到的參數**：`app._apply_unused`（在 `_apply_sections` 最後）。只決定顯示，值照存、照傳；`reveal_param` 會先打開。篩選、步驟、「說明寫在參數下面」時不收。
  `n_basic` 改成算「現在有作用的」有 6 個，所以上面固定看得到 6 個能用的（以前「切換電流」前 8 個有 5 個是灰的）。
- **`_common.empty_page`**：沒東西可畫時用它，不要自己畫空的座標軸。上下掃比較的按鈕 `select_return_runs`：最多看 60 筆、3 秒，先找橫軸一樣的。
- `physics.fmt_pm`：誤差比數值大時照誤差的大小寫。


## v2.135.0（2026-12-24，低溫分析的對話）— 開啟舊檔（最近 10 個）、量過的 notebook、左欄圖示名稱、圖上方少一兩列

- **開啟舊檔**：`gui/dbpicker.py` 改成兩頁的視窗（資料庫 / 量過的 notebook）；標題列按鈕、「資料庫」那格、Ctrl+O、起始頁都開它。
  `gui_settings["recent_dbs"]` 照舊是路徑清單（`RECENT_N` = 10），時間另外放 `recent_dbs_t`；`recent_info()` 連找不到的也回傳，`recent_dbs()` 只給還在的（開軟體時用）。範例資料不列。
- **量過的 notebook**：`core/notebooks.py`（只讀）。開好資料庫後在背景看同一個資料夾有沒有 `init_fridge`／`init_database` 的 .ipynb → `recent_nbs`。
  資料庫不在同一個資料夾時用 `envcheck.resolve_notebook` 推。量測控制台多一個 `on_notebooks`（單獨開的控制台沒有）。沒有動引擎、安全收尾。
- 個人的位置（recent_*）不會跟著「設定包」匯出（`settingspack`）。
- **左欄圖示**：短名稱和圖示在 `core/flow.RAIL`（測試檢查不重複、寬度）；加新功能時補一行，沒補就用名稱前 4 個字。
- **`_place_bars`**：`fix_bar`、`panel_strip` 的 parent 改成右邊的卡片，用 `pack(in_=…)` 在「自己那一列」和「⋯ 更多那一列」之間搬；放不放得下看 reqwidth。
- `_panel_need`：兩欄差 8 % 以內、上下兩張每張還有 225 px 以上 → 縮進畫面。
- 範例資料的 I–V 改成 RSJ 和高斯摺積（原本的公式在 I = 0 附近有不該有的小峰）。


## v2.134.0（2026-12-24，低溫分析的對話）— 用新人、量測中、做報告、檢查數字四種角度實際操作後的修正

做法：匯出沒有 .git 的一份、全新的使用者資料夾，在 1536×864（= 1920×1080 的 125 %）和 1366×768 上用滑鼠點過一遍。
- `gui/startpage.py`（新）：起始頁（`build_open`）和「這個檔案裡有什麼」（`build_db`）。小圖 `assets/start_*.png` 由 `tools/make_start_thumbs.py` 產生。
  點範例 → `app._start_tile` → `_finish_open` 之後 `run_pending`。圖區大小變了會重排（`_card_resized`）。
- `demo_extra`：多 RSJ 的 IV（7 個溫度）和 Fraunhofer 色圖（ΔB = 2 mT），名稱有 `demo`；範例資料庫換檔名（重建）。`examples._groups` 不把它們和 mA 的混在一起。
- `_common.auto_slope`：門檻法一列都找不到時才用；`_is_switch` 要前段斜率 + 誤差 < 後段的一半。正常態 120 次（含 10 μV 雜訊）沒有誤判。
  接在 switching、dynes_fulton、ic_overlay；參數不改，按「固定用斜率變化最大」才改。
- `diode_axis(step=)`：連續三點的中位數不超過電流一格 → 不畫。
- `_panel_w_px`：兩欄而且上下排要捲動時，每張最窄從 520 放寬到 416 px（只有預設值時）。
- 單色圖示 `_KEEP` 自動包含換過去的字形（🧪 → ⚗ 自己又被拿掉）；測試會掃介面程式裡短的 emoji 字串。
- 配色：`derive_theme` 淺色時標題列 = 底色加白；深色時 `MODE_COLORS` 用亮色、`PLOT_DARK["bg"]` = 卡片色。參考使用者 2026-12-24 給的手機主題影片（同色系、填滿＝開著），不放角色圖、不做毛玻璃。
- 使用者 2026-12-24：**以後的優化建議都要先專業評估再給**（依據、好處、代價、結論），寫進 `CLAUDE.md`。


## v2.133.0（2026-12-24，低溫分析的對話）— 振盪週期 ΔB 對照真值後重做；數值表圈點

- **`ic_edges.osc_period` 多了 `ic=`**：給 |Ic| 就用 ln|Ic|（谷變成等高的週期訊號），不給照舊看殘差（包絡選 Fraunhofer 理論時）。
  以前對「|Ic| − 包絡」做 FFT，標準 |sinc| 掃 ±2.5／±4／±8／±15 個週期得到 1.7／1.9／3.0／5.1 倍。
  權重 f^0.7；`sure` = 換成 f^0.5、f^0.9 還是同一個週期。合成 1296 組（含 6 % 雜訊）：對而且可靠 1042、對但標不確定 170、錯而且標不確定 75、錯但說可靠 9。
- **`spectrum2d.field_period`**：每個磁場把 |V| 少掉的面積開根號（∝ Ic）、dV/dI 用低於正常電阻的部分（不削平的話轉折的尖峰會抵掉）→ `osc_period`。
- `check_osc_period`（Fraunhofer、谷底不到 0、SQUID、cos、Fraunhofer 包絡 + SQUID；A 和 nA；色圖；SdH）加進驗證案例。
- **數值表**：`table_ui.find_points` 用「兩個座標都對上」找點，不猜欄位名稱；圈圈是 fig 的 artist（`fig._lta_table_marks`），`legendhide.clean_legends`（存圖都會經過）時藏起來。
- `field_dirs` 的 `hide_line`：線用 `follow(ln, 色圖)`；`panels._trim_legend` 把跟著藏的線從圖例拿掉、還原時換回來。
- 簡報籃 `origins`：從文字結果的「↔ 原點」那幾行取。
- SdH 頻率、過剩電流（I_exc、R_N 和誤差）核對過，沒有錯。還沒核對：Landau fan 的斜率、霍爾在有 R_xx 混入時。


## v2.132.0（2026-12-24，低溫分析的對話）— 中性點、T_c 誤差用已知答案核對後重做

- **中性點**（`gate.neutrality_fit`）：1/R² 對 V 的三次擬合（二次 = 對稱的峰，三次項給電子、電洞不對稱），範圍是半高以上。誤差 = 擬合誤差 ⊕ 有沒有三次項差的一半。
  比較過四種（二次／三次 × 50 %／70 % 高度）：二次的散佈最小，但左右不對稱（遷移率 0.7 倍）時偏 0.2–0.8 V；三次的偏差小很多，散佈還是比以前小。
  誤差 ÷ 實際差 0.8–1.0。`charge_neutrality` 留著當點太少時的備援。峰在範圍的最邊緣 → 不報。
- **T_c**（`physics._crossing`）：附近一段擬合 T 對 ln(r/(1−r))，誤差看散佈。以前 err 只有 R 的雜訊 ÷ 斜率（v2.128.0 我寫「低估到 1/3」，重算之後最多 80 倍）。
  轉變裡不到 4 點：兩點內插，誤差加 0.15 × 間隔。R_N：dR/dT 掉到 5 % 的那一點往上半個寬度取中位數。
- `cnp_line._robust_line`：3 點、或完全共線時殘差是捨入誤差，3 × MAD 會把全部的點當離群 → 門檻加下限。
- `ic_vs_T` 的 `ic_def`；預設不變（使用者的 notebook 用兩邊相減）。
- `check_neutrality`（含台階位置）加進驗證案例；`check_tc_robust` 改成和真值比（含偏差），加溫度波動 2、10 mK。
- 還沒核對：SdH／Landau fan 的有效質量、excess current 在有雜訊時、FFT 週期的誤差。


## v2.131.0（2026-12-24，低溫分析的對話）— 用答案已知的資料核對 FET、Ic vs T，修三個算錯的地方

這兩個功能以前沒有「答案已知」的測試（驗證案例裡沒有）。

- **Ic vs T**（`core/icfit.py`）：初始值和上下限是固定的 mA 數字（A = 20、Ic0 ≤ 50…）。Ic 是 0.1 μA 時離答案差幾萬倍，`curve_fit` 停在半路：
  SNS 的 A 差 100 倍、R² = −0.6，沒有提醒。改成除以這條曲線最大的 Ic 再擬合（Stage 3 全部曲線除以同一個數字，權重不變），mA 等級的結果和以前一樣（比到小數三位）。
  查過其他的非線性擬合（Fraunhofer 已經正規化過、BCS 用 meV）沒有同樣的問題。**新的擬合一定要先正規化，並用 1、1e-4、1e-6 倍的資料測。**
- **顯示單位**（`ic_vs_T.show_unit`）：≥ 0.1 mA 照舊 mA，其他 μA、nA。計算和 CSV 一律還是 mA。
- **FET**（`analysis1d/fet.py`）：`off_current`（滑動中位數的最小值）；最大跨導切線：自動平滑加寬到跨導雜訊 < 2 %，再把「和最大值分不出來」的整段擬合一條線；
  SS 每段至少跨一個數量級，誤差 ×2（挑最陡的那段的不確定，重複模擬定的）。誤差對照散佈：Vth 0.85、gm 1.0–1.1、SS 1.0–1.2。
- `check_fet_truth`、`check_ic_T_scale` 加進驗證案例。
- `Result.hint_folded`：有子圖收起來時的提示。`_common.before_label`：CSV 平移前的欄（一律加在最後，照欄位順序讀的程式不受影響）。
- 還沒核對：轉折點追蹤（台階的位置）、R vs Vg 的中性點、T_c 誤差裡的溫度波動。


## v2.130.0（2026-12-24，低溫分析的對話）— 🔌 指定通道；多張圖的隱藏重做；磁場軸平移寫出兩個原點

**指定通道**（`core/chanmap.py` 純函式、`gui/channels_ui.py` 視窗、`core/db.py` 讀檔時套用）
- 全部的分析都照「名稱＋單位」認通道，所以在讀資料庫那一層換成標準名稱和 SI，分析不用改。設定存 `<.db 資料夾>/01 Figure/gui/channels.json`（單獨一個檔，不放 per_run_settings：
  那份是介面關閉時整份重寫的）；「其他資料庫也這樣」存 gui_settings 的 `channels_default`，自己存過（就算是空的）就不套預設。
- `RunInfo.chan_sig`（指紋）進範圍快取的 key；`chan_from` 給清單提示。編號照設定的順序，讀清單和讀資料才會一致。
- 提醒列（`update_bar`）只在一半以上的 run「主要的軸」認不出來時出現；附帶的欄（時間、頻率）認不出來不提醒。只在合成資料試過，等別的實驗室的檔。

**隱藏**（使用者：「有數個圖顯示的時候隱藏功能要做好，瀑布圖那邊隱藏並沒有完全隱藏起來」）
- 把每個多張圖的功能、每一張都收一次看過。找到五種：別張圖上的記號還在、共用的 X 刻度／圖例／色條跟著不見、一筆一張時有一張變特別大、記的是「第幾張」所以換選取會收到別筆、同名的開關分不出來。
- `gui/panels.py`：`extras()`（記號、色條、圖例、刻度；可還原，記在 `fig._lta_undo`）、`_regrid()`、`fix_ticks()`（重複叫沒關係，換排法、改軸名稱後再叫一次）。
  新的分析在色圖上畫「指著另一張圖」的記號時用 `analysis2d/_common.follow(記號, 那張圖的主軸)`；`check_panel_hide` 會每一張都收一次檢查。
- 只存某一張圖（`Keep`）時記號**不**藏：論文裡色圖常要標切線在哪；畫面上本來就收著的照畫面。
- 切線圖收著時：點色圖照樣記住切線，但色圖上不畫；右鍵不會清掉看不到的切線。
- `_view["panels_hidden_runs"]` 另外存（舊版讀 `panels_hidden` 會 `int()`，不能放別的東西進去）。
- 3D 的 `axison` 一直是 False，以前 `_primary_axes` 不算它 → 瀑布圖從來沒有拿到捲動的高度。

**原點**（使用者：「要標記出原本的原點、平移後的原點是多少，可以在下方說明列」）
- `_common.origin_note()`，`load_view` 有平移就放在 note 第一行；多筆疊圖、方向並排、J(x) 各自加。收起來的文字結果那一列也先寫它。

- 還沒做：GitHub 頁面的簡介和 topics（雲端權限不能改 repo 設定，要使用者自己貼）；「上下掃比較」的範例資料是空白圖（範例沒有回程），要換一筆。


## v2.129.0（2026-12-23，低溫分析的對話）— 給新使用者的第一印象

使用者問「市面上這麼多軟體，怎麼說服別人用我們的」。查了 plottr、arbok-inspector、InSpectra Gadget、pyplotter、Labber、Origin 各自的說明：
它們是通用的瀏覽 / 處理 / 擬合，沒有看到 Fraunhofer、Dynes–Fulton、雙閘極、TLM 這種現成的分析 → 這是我們的優勢；劣勢是沒人看得出來（README 沒有圖、沒有英文、開頭講自己的 notebook）。

- 空白畫面加 `open_demo`（`_show_open_card`）。
- `gui/demo_extra.py`：範例資料庫多 8 筆；`selftest.make_db(path, extra=…)` 接在後面，**測試用的 26 筆和 run 編號不變**。資料庫檔名換日期（舊的不會更新）。做的時候先寫 `.making` 再改名。
- `examples._groups`：有些功能要特定的資料（TLM、霍爾、T_c、Landau、lock-in、跨 run），以前拿第一組就畫，TLM 畫出錯誤訊息、跨 run 畫不出來。
  新的分析需要特定資料時：在 `demo_extra` 加資料、在 `examples.WANT` 加一行；`check_first_look` 會擋住畫不出來或畫出錯誤訊息的。
- 霍爾沒填電流時用 `dualgate._bias_current` 讀名稱裡的 `I=…`。**會改變數字**：以前量電壓又沒填電流時 R_H、n 差一個電流倍數（有提醒）。
- `residual_inset(min_w=…)`：子圖太窄不畫。
- README 重寫開頭、`README.en.md`、`docs/images/`（全部合成資料；`tools/readme_figs.py` 產生總覽圖）。
- 還沒做（要使用者決定）：英文介面、GitHub 頁面的簡介和 topics、Release 下載檔、讀 qcodes 以外的格式。


## v2.128.0（2026-12-23，低溫分析的對話）— 修 T_c 在重複溫度時算錯；T_c、RRR、遷移率的 ± 誤差；殘差相關的提醒

- **修 bug（會影響數值）**：`physics.tc_levels` 對排序後的 T 直接 `np.gradient(Rs, T)`，間距 0（溫度計解析度）或很小（停在一個溫度、溫度雜訊）時 dR/dT 是無限大或全是雜訊，
  「轉變最陡的地方」找錯 → R_N、T_c 全錯。合成資料：解析度 10 mK，T_c 真值 4.00 K，以前平均 3.23 K、R_N 21 Ω（真值約 100）；沒有重複值的資料以前就對。
  修：`merge_T` 先把差不到 0.1 %（最少 0.2 mK）的溫度合成一點。轉變比 0.1 % T 還窄的資料會被抹掉一點，目前沒看過這種。
- `tc_detail` 回傳誤差：`point_noise`（相鄰三點二次差的中位數）÷ 當地斜率，加上 R_N 的誤差（×2，挑哪一點也有不確定；倍數是用重複模擬定的）。Monte Carlo：誤差 ÷ 散佈 0.85～1.32。
  沒算：溫度本身的雜訊（溫度波動 2 mK 時會低估到 1/3）、溫度計校正。
- 霍爾遷移率：ρ□ 的誤差用整條 R_xx 的 `point_noise`（B ≈ 0 只取 3 個點，用那 3 點自己的散佈會低估 40 %）。
- `fitreport.corr_factor`：殘差自相關加總 → ± 低估幾倍（移動平均 w 點 = √w）；≥ 1.5 倍才提醒。只提醒，不改 ± 的數字。
- 查過所有 `np.gradient(y, x)`：`ic_edges`（去掉重複電流）、`pipeline`（除以 0 變 NaN）沒問題；`fet` 補上重複閘極電壓的平均。
- 「開檔＋清單」查過：60 筆的資料庫 0.12 s，不慢。`perf` 那個 2 s 是把「第一次把整個畫面畫完」也算進去 → 分成兩項。


## v2.127.0（2026-12-23，低溫分析的對話）— 開軟體少建 85 個元件；擬合參數圖可以自己填橫軸、點點看是哪一筆

- **先量再改**：雲端「介面截圖」那台每次都有 `cProfile：啟動：建立 App`（`gh api …/jobs/<id>/logs`，要用 `grep -a`，log 有 38 MB）。Windows 上建立視窗 1.56 s 裡 1.35 s 是建 349 個 Tk 元件
  （一個約 4 ms；本機 Linux 整個只要 0.28 s，看不出來）。其中 88 個在三列平常收著的設定裡。
- `_build_style_bar` 只建三個空的 Flow；變數在 `_row_vars()`（開軟體就有，畫圖、換功能、復原都會讀寫），元件在 `_build_row_style / _size / _general`，`_set_style_rows` 要展開時 `_ensure_row(key)` 才建。
  還沒建時 `gen_widgets`、`range_entries` 是空的 dict、`_range_ax_box` 是 None：**新加的程式碼碰這幾個要用 `.get()` 或接住**。第一次建「通用」那列時補做 `_bind_general`、`_refresh_range_row`。
- 還有 74 個元件開啟時看不到（holder 詢問列 11、1D/2D 切換 13、結果卡的收合列…），一塊一塊都很小，沒有動。
- 第一個有表情符號的元件要多花 0.2～0.3 s（雲端是「🔬 量測」、使用者電腦是「🔍 找功能」）：推測是 Windows 第一次找字型的時間，換到哪個元件都一樣，沒有動。
- 第一次推 Mac 沒過：新加的檢查「三列設定的每一組都不能比那一列寬」在 Mac 抓到「通用」那列有一組太寬（Mac 的下拉選單比較寬，本來就會被切掉）→ 拆成小組。**Flow 的一組不要放三個以上的下拉選單。**
- `fitplot_ui`：`custom_axis`（用 `registry.series_values` 的寫法）、`nearest`、`set_axis / ask_axis / _on_click`；自己填的存在 `app._fitplot_custom`（只在記憶體）。


## v2.126.0（2026-12-23，低溫分析的對話）— 📈 擬合參數對溫度、閘極；查到「畫面不在的 App 還在輪詢」的原因

- **查到了**（v2.119.0 起一直懸著的那個）：error.log 12:57:12、14:23:52 的行號對得上**舊版**的程式（14658 行 = v2.113.0 的 `status_dot.configure`），
  但 traceback 印出來的原始碼是新版的（檔案已經被更新換掉）→ 出錯的是**正在關掉的舊程式**，不是剛開的新程式（`restart()` 先開新的、再 `_close()` 自己；兩個程式寫同一個 error.log）。
  `_close()` 沒有設 `_dead`、沒有取消 `_poll_job`；拆整個介面要 1～2 秒、中間會處理事件，輪詢照跑 → 碰到拆掉的燈。本機用「Destroy 時 update()」重現，錯誤訊息一模一樣。
  修：`_close()` 存完設定後先標 `_dead`、取消排程、`withdraw()`，再 `destroy()`；`_poll_queue` 的迴圈每一則都檢查 `_dead`。v2.122.0 的 `_ui_gone()` 留著當保險。
  **看 traceback 時先比行號和程式內容對不對得上**：對不上 = 執行中的是舊版。
- `gui/fitplot_ui.py`：純函式 `params / x_axes / best_axis / series / draw / as_tsv` ＋ `FitPlotWindow`（`app._fitplot_win`）。數字只讀 `Result.fits`（要有 `run`），不重算。
  橫軸用 `ic_overlay.name_settings` 讀實驗名稱的「名稱_接腳=值單位」。使用者選過的參數、橫軸記在 `_want`，暫時沒有時換預設、再有就換回來。
- `perflog.user_modal`：Windows 的 `GetGUIThreadInfo` 看是不是在拖曳視窗 / 開選單，是的話不記「卡住」。只有 Windows 有作用，雲端只驗得到「平常是空字串」。
- 使用者電腦的效能紀錄（v2.123.0，19:32 讀的）：開軟體 2.5～3.1 s（v2.117.0 以前中位數 3.0 s），`scipy.signal` 那 0.8 s 已經不見了，現在最大的是「建立視窗」1.7～2.3 s。
- 還沒做：橫軸不能自己填數值（名稱沒寫閘極的 run）、不能兩個參數疊在一起、TLM / Fraunhofer 單筆（rep 沒有 run）不能用。


## v2.125.0（2026-12-23，低溫分析的對話）— 擬合結果統一格式；16 項清單的第 7 項

- 新檔 `lta/core/fitreport.py`（純 numpy）：`par()`、`make()` 組成一個 dict（rep），`lines()`／`line()` 出文字、`warnings()` 出提醒、`table()` 出表。
  新的擬合一律用它，不要自己組「± 」字串。位置參數（B₀、截距）要給 `offset=True`，不然接近 0 時會被說「定不準」。換算出來的參數不算自由參數：`k` 要自己給（TLM k=2）。
- `Result.fits`（registry）放 rep。**沒有放進 `Result.export`**：只有一張表的分析「⇩ CSV」是直接問檔名，多一張表會變成問資料夾。
- 接上：`_common.fraunhofer_rep`（switching、ic_overlay）、hall、excess、resistance（含 R vs T）、tlm、derivative 的 BCS、ic_vs_T（全部模型）。
- **修 bug：霍爾反對稱化的 ± 誤差**。R_a(−B) = −R_a(B)，`linfit` 把它們當獨立的點。`hall.antisym_slope_err` 把同一個 |B| 的權重先合起來再平方相加；
  Monte Carlo 3000 次：對稱範圍舊的 0.71 倍、新的 1.01；範圍 −0.2～1 T 舊的 1.28、新的 1.00。格點沒有對齊 0 時（內插會平滑雜訊）新的約 0.88，還是低估一點，沒有再修。
- `linfit` 多回傳 `dab`（a、b 的共變異）、`y`；過剩電流 I₀ = −b/a 的誤差要用到（a、b 高度相關）。`fit_bcs` 改回傳 dict。
- 這些 ± 都是 1σ 的「擬合統計誤差」：不含系統誤差（接點、增益校正、W 量錯），雜訊有相關時（濾波過、平滑過）會低估。
- `physics.residual_inset(data=…, skip=…)` 用 `quiet_corner` 挑資料最少的角落；`RESID_ON` 由設定 `fit_resid` 控制，改了馬上重畫。
- 還沒接：`background`（平滑背景，不是參數擬合）、`tc_rrr`、`cuts` 的反曲段；`ic_overlay` 沒有殘差小圖（多筆疊圖放不下）。批次輸出不看 `fit_resid`（一律畫）。

## v2.124.0（2026-12-23，低溫分析的對話）— run 清單「🏷 只看某一組」（第幾次降溫 / 標籤 / 沒有標籤的）；16 項清單的第 13 項

- **沒有做成可以收合的群組列**：清單（Treeview）的 iid 就是 run 編號，`tree.selection()`、`int(i)`、`tree.exists(str(rid))`、上下鍵、縮圖、右鍵選單到處都假設每一列是一筆 run；
  插入群組列要全部改。改成和 📅 日期一樣的「只看某一組」篩選：`RunsMixin.group_ok / run_groups / group_filter_text / set_group_filter / group_menu`、
  `_visible_runs` 多一步；狀態在 `self._group_filter`（None／("cd", n)／("tag", 名稱)／("notag",)），換資料庫歸零（`app_db`）。按鈕 `_group_btn` 在 📅 旁邊。
  `helptext.ACTIONS` 代碼 `group`（`list: 🏷`）、`guide`。測試在視窗測試「兩筆 IV」那一段。
- **第一次推，雲端四台（Mac、Windows 3.9／3.11／3.13）全部卡到逾時被取消**：我的視窗測試叫了 `app.group_menu()`，裡面是 `tk_popup`——
  Windows、Mac 上它會等到選單關掉才回來，Linux（本機 xvfb）馬上回來，所以本機整套過、雲端卡死。修：`group_menu_build()` 只建選單、`group_menu()` 才跳出來，測試叫 build。
  加了 `check_no_popup_in_tests`：AST 找出所有裡面有 `tk_popup` 的函式（25 個），自我測試的原始碼裡不能出現直接呼叫（`show_search_history` 例外，以前就有）。
  **以後加選單一律分成 build 和 popup 兩個函式。**
- 搜尋框 `ttk.Entry(width=8)`：多了 🏷 之後 1366×768 125% 的「全部方向」選單被擠到只剩半個字；搜尋框要的寬度改小（照樣 fill/expand）就放得下。
- 使用者還沒回積木式量測的兩個問題（重複的量只要等差還是也要任意值；重複到一半失敗要整串停還是跳過）→ 那一項先不動。
- 改的檔：`gui/{app,app_runs,app_db,guide}.py`、`helptext.py`、`selftest.py`、`README.md`。


## v2.123.0（2026-12-23，低溫分析的對話）— ⊞ 數值表（16 項清單的第 8 項）

- `gui/table_ui.py`（新）：`tables(result)`（讀 `Result.export`：名稱 → (表頭, 列)，就是「⇩ CSV」那一份）、`sort_rows`（數字 → 文字 → 空的，不改原本的列）、
  `fmt_cell`、`run_col`、`as_tsv`；`TableWindow`（選表的下拉、Treeview、點表頭排序、點一列 → `app._highlight_item(run_id)`、複製 TSV、最多顯示 `MAX_ROWS` 2000 列）。
  `app.open_value_table()`；畫完圖（`_hub_status` 後面）視窗開著就 `refresh()`（留在同一張表、同一個排序）。⋯ 更多、`helptext.ACTIONS` 代碼 `table`、`guide`。
- 為什麼不是「右邊加一欄」：右邊圖區已經有文字結果、切線圖、設定列；再塞一欄會把圖擠小。先做成可以開著放旁邊的小視窗，使用者用了覺得要固定在旁邊再改。
- 沒有逐筆數字的功能（單純的曲線、色圖）表就是資料本身——有用但不是「結果表」。之後要讓每個分析都有一張「每筆一列的結果」表，得逐個分析補 export（先看使用者用不用）。
- 測試：`check_value_table`；視窗測試在「兩筆 IV」那一段（開、排序兩次、點一列線變粗、複製、重畫後更新、關）。
- 改的檔：`gui/{table_ui,app,guide}.py`、`helptext.py`、`selftest.py`、`README.md`。


## v2.122.0（2026-12-23，低溫分析的對話）— 簡報籃的投影片小字多寫溫度、處理（16 項清單的第 14 項）；清單對照現有功能

- `gui/basket_ui.py`：`add()` 多記 `temps`（[最低, 最高]）、`proc`（"原始" / 處理標籤 / ""）；`sub_line(e)` 組那行小字（舊項目沒有這兩個鍵 → 只寫 run）；`export` 改用它。
  測試 `check_basket_subline`。
- **16 項清單我當初沒先對照現有功能就列了，這次逐項查**（跟使用者說了）：
  已經有的：第 6 項（任意方向切線 = 色圖上 Ctrl + 拖曳，`analysis2d/_common.py`「任意方向的切線 / 量斜率」）、第 11 項（Telegram 附圖，`measure/notify.py` 的 `photo`）、
  第 16 項（開資料庫回到上次的分類、功能、篩選、選取，`_restore_view`）、第 12 項的一部分（`today_text()`：今天量幾筆、分析幾次、存圖幾張）。
  做完的：1–5、14、15。部分有的：第 7 項（Ic vs T、Fraunhofer 有 R² 和 ±σ，沒有統一的殘差小圖）、第 8 項（逐筆設定表有，逐筆「結果數值」表沒有）。
  真的還沒有的：第 9 項（量測時記樣品資訊）、第 10 項（積木式量測，要先給使用者看流程）、第 13 項（清單依降溫次數 / 樣品分組收合）。
- 改的檔：`gui/basket_ui.py`、`selftest.py`。


## v2.121.0（2026-12-23，低溫分析的對話）— 兩筆 run 相減 / 相除（16 項清單的第 5 項）：資料處理的「參考 run」那一步

- **做法的選擇**：沒有做「虛擬的一筆 run」（要動清單、RunInfo、快取、存檔，牽涉很大），改成資料處理（pipeline）的一步 `ref`：
  參數 `run`（參考的 run 編號，空白 = 不做）、`op`（`PL.REF_OPS`：相減 / 相除）。這樣所有分析功能自動都能用，也跟著原始資料模式、處理標籤、Ctrl+Z。
- `core/pipeline.py`：`REF["loader"]`／`set_ref_loader(fn)`（`fn(run_id, 通道, "curve"/"map")` → 原始的 Curve／Map2D 或 None）、`RefError`（訊息直接給使用者看）、
  `_interp_on`（參考不用排好、重複的 x 取平均、超出範圍 = NaN）、`_ref_apply`（相除時參考是 0 → NaN）。
  1D：`apply_curve` → `_resolve_refs_1d` 把參考讀進來、**先做排在它前面的步驟**，放進 `st["_ref"]`（不進快取鍵，鍵用的是原本的步驟）→ `run_1d` 的 `ref` 分支。
  2D：`apply_map` 改成叫 `_rows_all`（原本的迴圈搬進去，多一種「整張一起算」的步驟）；`_ref_map` 要求列數一樣、逐條內插。參考自己做前面的步驟時不再往下找別的參考。
  `axis_after`：相減 → 符號前面加 Δ；相除 → 沒有單位、`X / X(run N)`。`short_tags`：「− run N」「÷ run N」，沒填 run 的不列。
- `gui/app_raw.py`：`_ref_data`（主視窗的 loader：同一個資料庫、同一個通道，沒有就用那一筆的第一個；移除的跳點照樣拿掉）、`ref_run_now()`、`set_ref_run(run_id, divide)`
  （加在最前面、lock-in 那一步後面；raw 模式開著會先關掉）。`App.__init__` 叫 `PL.set_ref_loader(self._ref_data)`。清單右鍵（`_run_menu_build`）多三項。
- **還沒做**：批次（`batch/`）和 `lta.api` 沒有設 loader → `RefError`「這裡拿不到別筆的資料」；快取鍵沒有包含參考那一筆的跳點／資料版本（參考變了要重新整理）；
  跨資料庫的參考（現在只能同一個 .db）。
- 測試：`check_ref_run`（已知答案：線性參考相減後剩下三次項、相除、範圍外 NaN、先微分再相減 = dV/dI − 1000 Ω、色圖逐條、列數不同、找不到、沒有 loader）；
  視窗測試：色圖自己減自己 = 0、自己除以自己 = 1、取消之後標籤消失。`tools/verify_report.py` 的 `CASES` 加了這一項。
- **畫面不在的 App 還在輪詢（同一版一起修）**：使用者收了 v2.119.0 之後再讀 `get_diagnostics`：14:23:52（開軟體後 2 秒，v2.117.0 的程式）又出現一次
  和 12:57 一模一樣的錯誤：`_on_pending` 過了 `self._dead` 的檢查，可是 `status_dot`（`.!frame3.!label` = 第一個 App 的狀態列）已經不在。
  也就是「第一個 App 的畫面被拿掉了、但 `_dead` 還是 False」。讀了 `rebuild()`（先設 `_dead` 才 destroy）、`_check_shared_look`、`launcher`，**還沒找到哪條路會這樣**。
  影響：v2.119.0 讓 `status()` 不再出錯 → 這個殭屍 App 會繼續往下跳出「有新版本待發佈」，和真的 App 重複。
  修：`DbMixin._ui_gone()`（`status_dot.winfo_exists()`）→ `_poll_queue` 一開始發現畫面不在就 `_dead = True`、`quiet.note("畫面不在的 App 還在輪詢", gen、佇列幾則、視窗現在的子元件)`。
  **下一步**：使用者收了這一版、開幾次軟體後讀 `get_diagnostics` 的 `swallowed_errors`，看那筆 note 的子元件清單（有沒有第二個狀態列 = 有沒有重建過），才能找根因。
- 踩到的：helptext 的 `listmenu: …` 要寫選單項目**開頭**的字（含符號「⊖ 當參考」）；一開始把選單項目加到圖上 ⓘ 的選單（`app_output`）而不是清單右鍵（`app._run_menu_build`）。
- 改的檔：`core/pipeline.py`、`gui/{app,app_raw}.py`、`helptext.py`、`selftest.py`、`tools/verify_report.py`、`docs/驗證案例.md`、`README.md`。


## v2.120.0（2026-12-23，低溫分析的對話）— 拆 app.py 第二、三塊：「run 清單」→ `app_runs.py`、「外加條件」→ `app_cond.py`（只搬不改）

- 和 v2.118.0 同一套做法：先分析（用到 app.py 自己的名字 0 個、和其他 mixin 同名 0 個、彼此同名 0 個、沒有 global）→ 搬 → AST 找沒定義的名字（三個檔都是空的）→ 整套自我測試。
  `class App(RunsMixin, CondMixin, DbMixin, RawMixin, OutputMixin, MeasureMixin)`。app.py 13,718 → 11,850 行。
- 剩下的區：版面 4,382、功能與參數 4,019、繪圖 2,653（這一區用到 app.py 自己的 `STACK_DIRS`、`_Cancelled`、`_LOOK`、`island_text`、`island_worthy`、`shared_prefs`，
  而且區裡有一個 class 層級的 import，要先處理才能搬）。版面那一區太大，要先在裡面再分小區（標題列、左欄、中欄、右欄、樣式列）。
- 改的檔：`gui/app.py`、`gui/app_runs.py`（新）、`gui/app_cond.py`（新）、`docs/README.md`。


## v2.119.0（2026-12-23，低溫分析的對話）— 從使用者電腦的紀錄找到的三個問題：輪詢出錯就停、status 碰到不在的元件、待發佈視窗畫很久

使用者收完 v2.117.0 後我讀了 `get_perf_log`、`get_diagnostics`：
- **error.log 2026-12-23 12:57:12**：`_poll_queue → _on_pending → status → status_dot.configure` → `TclError: invalid command name ".!frame3.!label"`
  （行號對得上的是 v2.112.0 的 app.py）。狀態列的燈那時候不在了；為什麼不在還不確定（開軟體後 1 秒，猜是套 Yeep Hub 共用外觀的重建和輪詢撞在一起）。
  **更嚴重的是後果**：`_poll_queue` 只接 `queue.Empty`，別的例外一丟出來，最後那行 `root.after(..., self._poll_queue)` 就不會跑 → 輪詢永遠停掉，
  之後背景算好的圖、讀好的資料都不會再回到畫面，只能重開。修：`except Exception` → `root.report_callback_exception`（和以前一樣寫進 error.log）、
  `_poll_errors` 加一、照樣排下一次；`status()` 的 `status_dot.configure` 包 `tk.TclError`。
- **之前追的「卡住約 3 秒」**：v2.114.0 加的 `where` 抓到了：`wait_window ← notes_dialog ← _on_pending ← _poll_queue`。三次都是我剛推完新版本之後，
  是「有新版本待發佈」那個視窗在畫（一次好幾版的說明全部展開；時間花在 Tk 裡面，多半是符號字的字型 fallback）。**不是分析時卡**。
  修：`_on_pending` 傳 `collapse_from=1`（和「這版新增了什麼」一樣只展開最新的）。有沒有變快要等下次推多版時看 stall 紀錄。
- **啟動時間**：12:57 那筆 `startup_steps` 沒有 scipy.signal、總共 2.51 s（之前中位數 3.0 s），但同一秒的 traceback 是舊版的行號，那一次可能是新舊檔混著跑，
  不能當成確定的數字。等使用者下次正常開軟體再讀。
- `swallowed_errors` 讀到 0（那個行程還沒有 `quiet`）。
- 同一個錯 30 秒內只回報一次（`_poll_err_last`）：真的軟體的回報會跳錯誤視窗（`launcher._report_callback`），輪詢不停之後同一個錯可能每 0.2 秒來一次。
- **雲端有一次卡住，原因不明**：第一次推 v2.119.0，截圖那一台的「介面操作效能」（`python -m lta perf`，只是量測）在畫完 T_c 那張之後 9 分鐘沒有任何輸出，
  整台逾時 → 整輪 cancelled。同一個 commit 重跑 74 秒就過，本機也正常。沒有 traceback，不知道卡在哪。先在 workflow 給那一步 `timeout-minutes: 6`
  （卡住就跳過，不拖垮整輪）。**如果再發生**：`lta/perf.py` 的 `settle` 每 5 ms 手動叫一次 `_poll_queue`，而 `_poll_queue` 每次都會再排一個 `after`，
  排程會越疊越多——這是最可疑的地方。**同一版就修了**：`_poll_queue` 排下一次之前先 `after_cancel` 上一個（`_poll_job`），永遠只有一條；
  視窗測試手動叫 25 次後用 `after info` 確認只排著一條。軟體自己本來就只有一條，行為不變；受影響的是 selftest、screenshot、perf 這些手動叫的程式。
  這是不是那次卡住的原因沒有證據（重跑就過了），只是把最可疑的拿掉。
- 測試：視窗測試裡讓 `_on_update_info` 丟錯 → `_poll_queue()` 不往外丟、有回報、有排下一次、下一則照樣處理；`status_dot` 換成已經 destroy 的元件 → `status()` 不出錯。
- 改的檔：`gui/app_db.py`、`gui/app.py`、`selftest.py`。


## v2.118.0（2026-12-23，低溫分析的對話）— 拆 app.py 第一塊：「資料庫」那一區 → `gui/app_db.py`（只搬不改）

- `gui/app.py` 的「資料庫」那一區（57 個方法、6 個類別常數，1,172 行）原封不動搬到 `gui/app_db.py` 的 `DbMixin`；`class App(DbMixin, RawMixin, OutputMixin, MeasureMixin)`。
  `DbMixin` 排最前面：這些方法原本是 App 自己的（優先於其他 mixin），順序要一樣。搬之前確認過：和三個 mixin 沒有同名方法、App 裡沒有重複定義、這一區沒有 `global`。
- 唯二的改動：`lite()` 裡的 `App._old_pc` 改成在函式裡 `from .app import App`（循環載入）；`CATS` 搬到 `app_db.py`，`app.py` 從那裡 import。
- 檢查方法（下次搬別區照做）：AST 找「用到但沒定義的名字」兩個檔都是空的 → 整套自我測試 → 雲端。`docs/README.md` 架構那一節寫了 mixin 的分工和注意事項。
- app.py 14,886 → 13,714 行。剩下最大的兩區：「版面」4,382 行、「功能與參數」4,019 行；下一塊建議搬「run 清單」（947 行）或「外加條件」（923 行）。
- 改的檔：`gui/app.py`、`gui/app_db.py`（新）、`docs/README.md`。


## v2.117.0（2026-12-23，低溫分析的對話）— 啟動不載入 scipy、被吞掉的錯誤記下來（審視找到的兩個短處）

- **啟動不載入 scipy**：`gui/launcher.py` 啟動畫面那一步原本 `import scipy.signal`（使用者電腦 0.79 s）。拿掉了。
  **我之前說錯**：我跟使用者說「scipy 改成用到才載入要動很多分析模組」——其實分析模組早就都走 `core/lazy.py`（用到才載入），
  `_warm_matplotlib`（視窗出來 0.9 s 後）也已經在背景 `preload()`；真正拖慢啟動的只有 launcher 這一行。`check_quiet` 用另一個 Python 行程確認
  `import lta.gui.launcher, lta.gui.app` 之後 `sys.modules` 裡沒有 scipy。收更新後讀 `get_perf_log` 的 `startup_steps_median_s` 確認實際省多少。
- **被吞掉的錯誤**：`core/quiet.py`（`swallowed()`、`top()`、`summary_text()`；只在真的有例外時做一次查表加計數，最多 200 個位置，不寫檔）。
  `tools/quiet_codemod.py` 把寬鬆的 `except Exception: pass` 換成 `except Exception: _swallowed()`：328 處、49 個檔，**行為不變**。
  **沒動**：`lta/measure/`（量測引擎、安全收尾不為了顯示去改）、yeep-core 複製來的檔、自我測試。`--check` 列出還沒換的；`check_quiet` 擋新的。
  看得到的地方：`perf_ui.report` 最後一段、`bug_report` 的環境資訊「被忽略的錯誤」、AI 連線 `get_diagnostics` 的 `swallowed_errors`。
  下一步：使用者用幾天後讀 `get_diagnostics`，次數最多的那幾個位置逐一看是真的可以忽略還是藏了 bug。
- 改的檔：`core/quiet.py`（新）、`tools/quiet_codemod.py`（新）、codemod 動到的 49 個檔（每個檔多一行 import）、`gui/{launcher,perf_ui,app}.py`、`ai/tools.py`、`selftest.py`。


## v2.116.0（2026-12-23，低溫分析的對話）— 外觀第二批（圓角卡片、空白畫面、簡潔樣式、字級）、方法段落、驗證案例表

使用者 2026-12-23：「用收購方的角度審視」→ 我列了優缺點 →「把短處補起來」「長處繼續放大」「繼續審視然後持續更新」。這一版先做便宜又有用的。
**審視時我說錯的一點**：我說「數值正確性的證據不足」——其實 `selftest.py` 裡本來就有十幾個對已知答案的數值檢查（Fraunhofer ΔB、hBN 厚度 57.8 nm 找回 57.8 nm…），
只是沒有任何文件看得到。真的缺的是「和 notebook 用真實資料逐項比對」（真實資料不進 repo，要在使用者電腦做）。已經跟使用者更正。

- **圓角卡片**：`widgets.round_corners(outer)`（`card()` 自動叫）：四個角各蓋一個小 Label，圖是 `fx.corner()`（外面 = 卡片上一層的底色、弧線 = 邊框色、裡面 = 卡片色）。
  `place(x=-1, y=-1)` 蓋到邊框那一圈上。`CORNERS`、`repaint_corners()`（`apply_fx` 會叫；外觀效果關掉 = `place_forget`）。卡片的結構沒有改。
- **空白畫面**：`fx.draw_empty_art(canvas, w, h, accent)` 畫在 `_show_open_card` 的卡片最上面（fx 開著才有），多一行三步驟。
- **簡潔樣式**：`style.DEFAULT_STYLE["clean"]`、`STYLE_PRESETS["簡潔（少框線、淡格線）"]`、`style._clean_axes`（色圖、3D、位置一樣的雙軸不動；`ax._lta_clean` 記著，換回時還原成 rcParams 的值）。
  `apply_style_preset` 把 `clean` 寫進 `plot_style`。
- **字級**：`theme.desc_size()`（可用高度 ≥ 1000 → 9，不然 8），只用在 `FeatureList` 的說明小字。其他 T.font(8) 沒動（app.py 還有 38 處，下次再看哪些該跟著）。
- **方法段落**：`RawMixin.methods_text()` / `copy_methods()`（`app_raw.py`）；⋯ 更多、`helptext.ACTIONS` 代碼 `methods`、`guide` 對應。
- **驗證案例表**：`tools/verify_report.py`（`CASES` = 自我測試裡的函式名稱 → 跑一次把回傳的說明寫成 `docs/驗證案例.md`）。`check_v2116` 檢查每個案例都在、文件都列到、沒有 ✗。
  加新的數值檢查時：函式要回傳一句帶數字的說明，再加進 `CASES`、重跑工具。
- 縮成圖示時「原始」= 「◇原」。
- **沒做**：轉場（Tk 沒有半透明）；深色模式重調（要看使用者電腦的實際畫面）；統一圖示（v2.83.0 已經有單色字形，這次只補了「◇原」）。
- **審視找到的**（v2.117.0 處理了第一項）：非測試的程式有 1,564 個 except，其中 345 個是 `except Exception: pass`（錯誤被吞掉，使用者和開發的人都看不到）；
  `map_with_cut` 一個函式 517 行；`app.py` 14,900 行。打算：先加一個很輕的「被吞掉的錯誤」計數（不改行為），再一次搬一塊拆 `app.py`。
- 改的檔：`gui/{fx,widgets,app,app_raw,style,theme,guide}.py`、`helptext.py`、`selftest.py`、`tools/verify_report.py`（新）、`docs/驗證案例.md`（新）、`README.md`。


## v2.115.0（2026-12-23，低溫分析的對話）— 原始資料模式、處理標籤、第一條切線在 B = 0；外觀效果（回饋按鈕、漸層、動態島）

使用者 2026-12-23：貼回 16 項建議（全部要做，依序）＋「看起來有點陽春，加一點美感：回饋性按鈕、漸層色、動態島」＋外觀 13 項「都做吧」、總開關要加。
這一版 = 16 項的 1–4 ＋ 外觀 1–3、5、9、13 和總開關。**還沒做**：外觀 4（圓角卡片）、6（字級）、7（圖示統一）、8（空白畫面示意圖）、10（轉場）、
11（深色模式重調）、12（圖的簡潔樣式）→ 下一版；16 項的 5–16 排在後面（第 10 項積木式量測要先畫流程給使用者確認、第 15 項 scipy 延後載入等使用者決定）。

- **原始資料模式**（`gui/app_raw.py` 的 `RawMixin`，排在 App 的 mixin 最前面）：`app.raw_mode`（不存檔，每次開軟體都是關）、`toggle_raw()`。
  哪些參數算「處理」寫在參數自己身上：`registry.P` 多 `raw`（不處理時的值；預設 `NO_RAW` = 不算處理）和 `tag`（有作用時的標籤，`{v}` = 現在的值）。
  `registry.raw_params(a, p)`、`registry.proc_tags(a, p)`。`App._params()` 最後一步：`raw_mode` 開著就套 `raw_params`（**設定、輸入框都不動**）。
  資料處理的步驟：`app.steps_now()`（raw 時 = []），`_items`、提示、筆記、歷史圖、複製成 Python 都改用它；資料處理視窗、減平均按鈕看的還是設定本身。
  橡皮擦移除的點：`spikes.PAUSED` / `pause()`，`removed()` 暫停時回傳空的（`recorded()` 看紀錄）；`key_of` 跟著變所以快取不會拿錯。開原始模式時橡皮擦先關掉。
  結果檔：raw 時不記 spikes；參數記的是套過 raw 的值（重現得出同一張圖）。
  標了 raw 的參數：shift / center（B − B₀）、x0、bg_sub、微分前平滑 smooth、edge_smooth、ic_smooth、edge_despike、despike、patch、微分方法（SG）、tw_smooth_mode。
  **沒標**（故意）：FFT 的 detrend、背景相減那個功能自己的參數、merge（同一掃描值取平均）、疊圖平移、偵測用的 median／d2_window —— 那些是功能本身或只是顯示。
  新加會動到資料的參數時記得寫 `raw=`、`tag=`（`check_raw_mode` 會檢查 raw_params 之後一定沒有標籤）。
- **處理標籤**：`app.proc_tags()` = 步驟的短標籤（`pipeline.short_tags`）＋參數的標籤＋「移除 N 點」。標題旁邊的 `proc_chip`（以前只有資料處理才出現）
  改成列全部；`_render` 畫完叫 `_draw_proc_tags`（`fig.text`，gid `lta_proc_tags`，右上角 7 pt 灰字；raw 寫「原始」）。
  設定 `proc_tags`（圖上標，預設開）、`proc_tags_save`（存圖留著，預設開；關 → `_export_figure` 存的時候藏起來）、`proc_tags_name`（檔名加處理，預設關）。
- **第一條切線**：`analysis2d/_common.first_cut_x`、`map_with_cut(zero_cut=)`；`color_map._zero_cut`（磁場、沒有 X／Y 對調）。
  注意：helper 不能放在 `@analysis(...)` 和函式中間（會被當成分析功能註冊——這次踩到）。
- **外觀效果**：`gui/fx.py`（`ON`、`gradient` 有快取、`GradButton`、`GradLine`、`install_feedback`、`hover`）、`gui/island.py`（`Island`：`show` / `busy` / `live`）。
  `theme.setup_ttk`：`fx_on()` 時滑過變亮、按下變深、清單列高 28。`widgets.ChoiceBar`：沒選的 `fx.hover`，選中的蓋一張漸層畫布（`_overlay`；底下的標籤照舊，
  測試、版面都還是看標籤）。`widgets.card` 多一條陰影線（`SHADOWS`、`repaint_shadows`）。`app.apply_fx()`：設定儲存後馬上生效。
  動態島接在 `status()`（ok／warn／error；`ISLAND_SKIP` 的「完成：…」不放）、`_set_busy`、量測控制台的 `Console.on_activity`（`sweep_ui` 只多呼叫一個顯示用的 callback，沒有碰引擎和安全收尾）。
  踩到的：Windows 的 Python 3.9／3.11 `cget("bd")`、`cget("padx")` 回傳 Tcl 物件，不能直接 `float()` → 一律 `widget.winfo_pixels(str(值))`
  （`widgets._pixels`；雲端第一次 3.9、3.11 兩台掛在這裡，3.13 和 Mac、Linux 沒事）；tk 元件不能有叫 `_w` 的屬性（那是 Tk 的路徑名）；`Canvas.lift()` 是畫布圖形用的，抬元件要 `tk.Misc.tkraise(cv)`；`place(in_=框)` 的原點在框的內距裡面。
- 主題多兩套：`colors.THEME_PRESETS`「灰藍（低彩度）」「高對比（投影用）」。
- 改的檔：`core/registry.py`、`core/pipeline.py`、`core/spikes.py`、`analysis1d/{_common,derivative,linearized,lockin_d2}.py`、
  `analysis2d/{_common,color_map,compare,cuts,field_dirs,gate,ic_edges,ic_overlay,overlay,switching,waterfall3d,cnp_line}.py`、
  `gui/{app,app_output,app_raw,app_measure,fx,island,widgets,theme,colors,settings_dialog,guide,codegen_ui,history_ui}.py`、`measure/{gui,sweep_ui}.py`、`helptext.py`、`selftest.py`。
- 測試：`check_raw_mode`、`check_fx`；視窗測試在 2D 磁場色圖那一段（勾 B₀＋平滑 5 → 標籤 → 原始 → 存圖藏小字 → 回來；動態島三種狀態、漸層快取、總開關）。


## v2.114.0（2026-12-23，低溫分析的對話）— PNG 帶操作紀錄、B₀ 區標成附加、卡住時記停在哪

- **PNG 帶操作紀錄（借鑑清單 16）**：`app_output._savefig` 存 PNG（`fig is self.fig`、設定 `png_provenance` 預設開）時 `metadata={"LowTempAnalysis": json}`；
  內容是 `RS.build(...)`（schema 2），但 **user=""、db_path 只有檔名、不放 text／cards**（圖會傳給別人）。`read_png_meta`（PIL 的 `Image.text`）。
  `app.open_png_provenance(path)`：資料庫用「現在開著的／最近開過的（檔名一樣而且有那個 GUID）」找，再用 `OR.find_guid` 在這些資料夾、圖檔旁邊、data_root 找；之後走原本的 `_open_req`／`_apply_open_request`。
  `open_result_file` 選到 .png 就轉過去；工具選單和 helptext 的字改了。
- **B₀ 區是附加**：`App.SEC_ADDON`、`_addon_closed()`（那一區的參數都沒改過才預設收起來）併進 `_sec_default_closed`；小標題前面加「附加 · 」。
  注意 `_section_closed`：那個功能在 `sec_closed` 有紀錄（自己收／展開過）就照紀錄，預設不管用。測試先把狀態設成展開再測收／展開。
- **卡住時記停在哪**：`perflog.where_text(frame)`（只列 lta／tkinter／matplotlib 的「檔名:行號 函式」，最裡面 4 層）、`PerfLog._watch`（daemon 執行緒，0.25 s 醒一次，只比 `_expect`）、
  `_watch_once`；`beat()` 把 `where` 寫進 stall 紀錄。使用者 2026-12-23 貼回清單同意加。`_close` 叫 `stop_watchdog`。
  目的：查「換功能：曲線（IV / VI）」卡 2.7 s、3.0 s 那兩次（`during` 是最後一個動作的名字，可能早就做完了——例如其實是選單開著、拖視窗）。`perf_ui.report` 的卡住那幾行以前讀錯 key（what／action），改成 during＋where。
- `measure/sweep_ui._draw_map`：慢軸、色條 `eng_axis`。
- **沒做「找功能搜尋框晚一點建」**：使用者電腦最新一筆（v2.112.0）建立視窗 1.44 s ＝ 上方列·找功能 0.285、上方列其他 0.10、左欄 0.155、中欄 0.30、右欄（圖）0.53。
  找功能只是一個 ttk.Entry，0.285 s 幾乎確定是「第一個用到符號字（🔍）的元件」付的字型 fallback 成本，晚建只是把成本換給下一個有符號的按鈕。沒有 Windows 可以驗證，沒動。
  也量了「scipy 丟到背景執行緒先載入」：本機 0.88 s → 0.95 s，沒有變快（GIL），不做。啟動要再快只剩「scipy 改成用到才載入」（動很多分析模組，最多省 0.7 s）。
- 還沒做：借鑑清單 13（量測時記樣品資訊）、9（擬合報告框）、11（積木式量測，要先給使用者看設計）。

## v2.113.0（2026-12-23，低溫分析的對話）— 找 B₀ 變成附加功能（預設關）

使用者 2026-12-23：「現在會主動尋找 B0，我想看最原始的資料；找尋最大 Ic 用的 B0 我希望變成一個附加功能，我需要的時候再打開」。
- `P("shift", …)` 的預設 True → **False**：`analysis2d/color_map.py`（COMMON，色圖那幾個功能共用）、`cuts.py`、`overlay.py`、`switching.py`（`field_dirs`、`ic_edges`、`ic_overlay` 本來就是 False）。
  `load_view(shift=False)` 本來就不呼叫 `find_B0`，所以沒勾就完全不找（也省掉那段計算）。「X 軸平移」手動填的、`df_x0`（Dynes–Fulton 自己的中心）不受影響。
- **連帶影響（已寫在更新說明）**：`saved_params` 只存和預設不同的值 → 以前沒動過的現在變成不平移；分析範本、批次設定檔沒寫 `shift` 的，磁場軸也變成原始的 B。
- helptext（`shift`、`x0`、色圖的 read）、README 跟著改；測試 `check_b0_optional`（所有功能的 shift 預設是 False；`load_view` 沒勾 = 原始、勾了 = 移到 Ic 最大處）。
- 不要再把預設改回 True（要改先問使用者）。

## v2.112.0（2026-12-23，低溫分析的對話）— 控制台單位、Fridge log 選資料夾、重複的標題

- `measure/sweep_ui.SweepPanel.eng_axis(axis, unit)`：1D 即時曲線兩個軸用 `EngFormatter`（只改刻度的顯示；2D 色圖的軸還沒改）。
- `measure/config.set_fridge_log(folder)`：讀原本的 instruments.json、只改 `fridge_log`、寫回去（不經過 `load()` 的預設值合併，安全數值和確認指紋不會被動到）；
  `measure/gui`：`btn_fridge`（「找不到 Fridge log」才 pack）、`pick_fridge_log`。測試把 `C.path` 換到暫存。
- `app._drop_dup_titles()`（`_apply_labels` 裡）：只有一張子圖有標題、它的字整個包含在大標題裡而且不完全一樣才清掉。
- **沒做「卡住時多記一點」**：要知道卡住當下在做什麼得開一條一直在跑的監看執行緒，跟「保持輕量」衝突；先不做。
- 使用者收了 v2.111.0 後讀到啟動細分（一次）：建立視窗 2.12 s ＝ **上方列 0.87**、右欄（圖）0.69、中欄 0.30、左欄 0.21、狀態列 0.03。
  上方列本機只要 57 ms，量測電腦判斷（`presence.detect`）只是幾個 `os.path.exists`；猜是第一次用字型／emoji 的成本，沒有證據 →
  這版在 `_build_header` 裡再加 `_build_lap`（「上方列·圖示／標題文字／量測按鈕／資料庫選單／找功能」，剩下的「視窗：上方列」＝右邊那排按鈕）。**還是先量，沒有改快。**

## v2.111.0（2026-12-22，低溫分析的對話）— 看了使用者真實畫面後的修正

使用者開了 AI 連線：螢幕很大、視窗最大化、**沒開資料庫**（資料庫選單空的、`list_databases` 是空的）。`get_perf_log` 的 `startup_steps_median_s`：
numpy 0.09、scipy.signal 0.72、matplotlib 0.22、載入分析功能 0.33、**建立視窗 1.9**（開啟軟體中位數 2.8 s）。大頭是建立視窗，不是 scipy。
- `app.remember_db`／`recent_dbs`（`gui_settings["recent_dbs"]`，最多 `RECENT_N`=6；settingspack 的 SKIP 加了它，設定包不帶路徑）、
  `_open_last_db`（`_scan_dbs`：data_root 不在；`dblist`：掃不到 .db → 開上次的；自我測試中不動作）。
- `_show_open_card`／`_hide_open_card`：db 是 None 時 `_welcome` 在 canvas 上 place 一張卡片（開啟資料庫＋最近開過的），`_reset_plot_area` 拿掉；那時三個步驟不畫、標題移到上面。
- `_welcome`（db 是 None）把文字結果收起來（`save=False`，`_text_auto_closed`）；`_set_text` 有內容時 `_text_auto_reopen`。**有開資料庫、只是沒選 run 時不收**（不然每次取消選取版面會跳）。
- `measure/gui`：`trend` 的底色跟視窗、`draw_trend` 沒有資料就 `pack_forget`。
- `app._build` 的 `lap()` → `_build_times`；`launcher` 併進 `startup_steps`（「視窗：上方列／版面／左欄／中欄／右欄（圖）／狀態列／其他」）。
  **還沒改快**：本機 `App()` 238 ms、331 個元件、1866 次 Tk 呼叫，沒有單一熱點；使用者電腦上慢 8 倍的原因要等這版的細分數字（猜是 4K 大圖的第一次繪製，沒有證據）。
- 還沒做（使用者挑的之外）：控制台即時曲線的單位、Fridge log 選資料夾按鈕、2D 標題重複、卡住時多記一點；借鑑清單的 16、13、9、11。

## v2.110.0（2026-12-22，低溫分析的對話）— 向其他軟體借鑑（第一批）：照這筆再量一次、跟著量

使用者 2026-12-22：對照 plottr-inspectr、pyplotter、Labber、Origin、MeasureLINK 提了 17 項，說「依照免費功能…依次製作」（不買軟體、不加付費的東西；保持輕量）。
- `core/db.QDB.measure_spec(run_id)`：讀 🔬 量測寫的 spec（模擬：snapshot 的 `lta_measure`；qcodes：runs 表的 `lta_measure` 欄）。只讀。
- `app_measure.remeasure(run_id)`：`panel.fill_spec(spec)`——**只填表單，不送任何指令給引擎**（測試檢查引擎還是 idle）；控制台沒開就請使用者先開。選單在 `_axinfo_menu`。
- `app.follow_run(rid)`＋設定 `follow_new`（`refresh()` 發現新的 run 時選最大的那個）。
- 盤點後本來就有的：1 ⭐／✗ 標記和「只看 ⭐」、2／17 ⓘ 儀器設定和兩筆比較（`snapshot_ui`）、12 排隊暫停再繼續、14 量測前的預估（`request_plan`）。
- **沒做 5（拖檔開啟）**：Tk 本身不支援從檔案總管拖進來，要多裝 `tkinterdnd2`（量測電腦的環境不能裝套件）。
- 還沒做（依次）：6 結果待更新標示、7 批次總表、8 範本套整個資料夾、9 擬合報告框、10 樣式主題、11 積木式量測、13 量測時記樣品資訊、16 圖檔帶操作紀錄。

## v2.109.0（2026-12-22，Yeep Hub 對話）— 測試防護（yeep-core 1.13.0 testguard）；畫面和功能都沒改

- 使用者貼回 Yeep Hub 的清單「測試防護搬進 yeep-core，LowTempAnalysis、Magic Tool 接上；各 repo 的 CLAUDE.md 加開工前先叫 `get_pending_summary`」，19:12 說都收完了（v2.108.0 已發佈）才動。
- `lta/core/`：`--modules` 加 `testguard`（yeep-core 1.13.0）；其他 15 個檔指紋和 1.12.0 一樣。`selftest.YEEP_CORE_MODULES`、`docs/shared-code.md`（多一列）、CLAUDE.md 的複製指令跟著改。
- `selftest.main()` 開頭 `testguard.guard_receivemark(receivemark)`、`finally` 換回來（軟體裡按自我測試跑的不能留著）；收更新那一段多檢查「真的資料夾碰不到」。
- CLAUDE.md／AGENTS.md：開工前先叫 `get_pending_summary`；自我測試不能碰真的收更新紀錄。
- 同一版再加（20:00 使用者貼回清單第 3 條）：yeep-core 1.14.0 `guard_shared_data`——自我測試裡樣品標籤（`sample_tags.json`）、Telegram 設定和排隊的訊息也只能在暫存裡（本來就把 LOCALAPPDATA 指到暫存，這是多一道保險）。`lta/core/testguard.py` 換成 1.14.0，其他檔不變。
  **防護一開就抓到一個**：Mac／Linux 的 Telegram 設定位置不看 LOCALAPPDATA（`lta/core/identity.py` 只有 Windows 才看），自我測試開的軟體 `_auto_update` → `_flush_telegram`
  會去讀真的 `telegram_outbox.json`（有排隊的訊息而且連得到網路就會真的補傳）。Windows（使用者電腦）本來就在暫存的 LOCALAPPDATA 底下，沒有這個問題。
  改法：`selftest.main()` 整段把 `YEEP_TELEGRAM` 指到暫存、結束換回來（中間兩段自己換的照舊會換回這個值）。
- 雲端 Windows Python 3.9 那台「量測：控制台視窗」沒過一次（`eng.result` 還是 None：模擬掃 15 點固定只等 7.5 秒，那台沒等到；其他四台有過、上一個 commit 五台都過）。
  `lta/measure/selftest.py` 那個等待改成「等到量完、最多 45 秒」。**只改測試的等待，引擎和安全相關的程式沒動。**
- **沒改**：`lta/measure/`、分析、任何畫面；`updater.py` 沒動。

## v2.108.0（2026-12-22）— 30 項建議第四批（量測控制台、流暢度）：30 項做完

- `measure/sweep_ui`：`queue_starts(st, now)`，排隊列每一項「HH:MM 開始」（`shown` 的 key 多了格式化後的時間，分鐘變了才重畫）。
- `measure/fridgelog.recent(root, n)`（只讀檔案尾巴）；`measure/gui`：`trend`（120×22 的 Canvas）、`trend_points`、`draw_trend`（在原本 30 秒一次的 `_temp_loop` 裡順便讀，沒有新的執行緒）。
- `measure/gui.Console.stop_steps(lines)`：**從引擎的紀錄文字讀**做到哪一步，只顯示在 `job_lab`；`engine._safe_stop_run`、`safety.stop_plan` 完全沒動。
- `app._cancel_load`（Esc；把 `_compute_gen` 加一，背景執行緒下一筆就停）、`app.find_setting(q)`、`CommandPalette.refresh` 打字時加一項 `action:find_setting`（分組後不一定在最後一列）、
  `pipeline_ui.multi_data` 2D 用 `map2d()` 中間那一條、`_close` 存檔前先寫狀態。
- 盤點後本來就有的：23 控制台的即時曲線（`SweepPanel.add_data／redraw／_draw_map`）、28 換資料庫（背景開、縮圖滑到才算）、30 Telegram 待送（右下角 `net_lab` 寫幾筆待同步）、27 的進度（`_set_busy` 的「讀取資料 k/n」）。
- 還沒做：啟動時 scipy 改成用到才載入（等使用者電腦的 `startup_steps` 紀錄：開 AI 連線後 `get_perf_log` 的 `startup_steps_median_s`）。

## v2.107.0（2026-12-22）— 30 項建議第三批（資料處理、匯出、設定）

- `settings_dialog`：`find_all(q)`／`find(q, again)`（會 `_build_all()`；捲到那一項、tk.Label 閃一下）；`copy_transparent` 選項。
- `pipeline_ui`：`MULTI`「前 3 筆疊在一起」（`multi_data`，只有 1D）、`step_times`（1D 逐步累加量、2D 只量整筆）、`times_text`。
- `app_output`：`file_size_text`、`_savefig`（`_export_transparent` 只在 `copy_figure` 期間打開）、`_export_figure` 把 `hover.pins` 的 artist 暫時藏起來。
- `batch/runner`：`failed_path`（使用者資料夾的 `batch_failed.json`）、`load_failed`／`save_failed`（沒有失敗而且以前沒記過就不寫檔：自我測試不會碰使用者的檔）；
  `python -m lta run … --failed`；`--pause` 時有沒過的會問要不要重跑。
- 建議 26（第一次用某功能的說明）沒做：參數區上方本來就有那個功能的一行說明和說明卡片。
- 還沒做：21–24（量測控制台）、27–30（讀檔進度、換資料庫、關閉時存檔、Telegram 待送）。

## v2.106.0（2026-12-22）— 30 項建議第二批（圖區、切線）

- `gui/hover.py`：`pin()`／`clear_pins()`／`current()`（釘住的標記是 ax.annotate，gid nohover，換圖 `reset()` 就沒了；圖上的字只用 Δ 符號，不靠中文字型）；
  `_legend_line()`／`_highlight()`：加粗的疊線是 animated 的 Line2D，掛在 **figure**（不進 ax.lines，不影響範圍、圖例、其他工具），跟讀值框一起 blit。
- `gui/cbardrag.py`（新）：色條拖動，拖的時候只 `set_clim`＋`draw_idle`，放開 `commit()` 用 `_begin_group/_end_group` 寫 range=手動、vmin、vmax。功能沒有這三個參數就不動作；工具列平移／放大開著不搶。
- `analysis2d/_common.map_with_cut`：`on_mouse.step_selected(canvas, d)`；`app._step_cut`（← →、Shift 五格）。
- `app._key_pin`（P）。建議 5 滾輪縮放本來就有（`ctrl_zoom`，Ctrl+滾輪），沒重做。
- 已知：釘住的標記在存圖時也會存進去（要不要自動藏起來還沒決定）。
- 還沒做：16、17、18–20、21–24、25、26、27–30。

## v2.105.0（2026-12-22）— 30 項建議第一批（輕量的小東西）

使用者 2026-12-22：30 項建議「都做，並且要保持輕量化，不要太重」→ 不加套件、不加常駐背景工作；每項用 class 綁定或現有資料。
- 做了：`widgets.nudge_text`／`install_number_nudge`（TEntry／Entry 的 class 綁定，有 textvariable 時一次 `setvar`）；`app._key_cut_panel`（C）；
  `app.selection_summary()`（放在「已選」chip 的提示，沒有另外佔一列）；`app._filter_typed`（`all_runs` > `FILTER_DEBOUNCE_RUNS`=300 才延後 180 ms，少的照舊馬上列，測試不用改）；
  `_grab_panel_thumbs` 切線圖沒有線就不放縮圖。
- 盤點後本來就有的（不用做）：1 清單點標題排序（`_sort_by`）、3 右鍵選同一組的所有溫度、8 3D 視角（elev／azim 參數）、13 改過的參數「●」點一下回預設、15 分析組合。
- 還沒做（下一批起）：5 滾輪縮放（注意：圖的空白處點兩下已經是專注模式，不能再拿來回全圖）、6 讀值框釘住＋Δ、7 圖例 hover 加粗、9 色條拖動上下限、
  12 切線鍵盤移動、16 預覽疊 3 筆、17 步驟耗時、18–20 匯出、21–24 控制台、25 設定搜尋、26 第一次用的說明、27 讀檔進度、28–30。

## v2.104.0（2026-12-22）— 效能紀錄：一週最慢 5 件事、啟動各步驟

- `gui/perflog.py`：`counts_as_slow`／`NOT_SLOW`、`week_top(entries, n, days)`、`startup_breakdown`（最近 5 次中位數）、`entry_name`（舊版沒名稱的 startup 補說明）；
  `summarize(entries, only_slow=False)`：AI 的 `get_perf_log` 照舊全部列（另加 `startup_steps_median_s`、`week_top5`），效能報告和設定頁用 `only_slow=True`。
- 那兩筆 67 秒的 startup 是 `_finish_open` 記的「開軟體到第一次開好資料庫」（含使用者選檔的時間）：現在寫 `what="第一次開好資料庫", user_wait=True`，不進排行榜。
- `launcher.main`：每一步 `lap()`，`app.startup_done(seconds, steps=)` 記一筆 `startup_steps`。**還沒把 scipy 改成用到才載入**：等使用者電腦的實際數字（本機 importtime 看 scipy.signal 最大，它自己會帶進 scipy.stats）。
- 設定「效能」一節：`perf_ui.week_summary`；效能報告文字多「最近 7 天」「開啟軟體每一步」。
- `panel` 紀錄加 `first`／`first_any`。**沒做預先建色圖參數區**：panel cache 的 key 含 `_active_conditions()`（跟選的 run 有關），沒選 2D 資料時預先建的 key 對不上；本機第一次建 46 ms、第二次 34 ms，看不出第一次特別慢（Windows 的 0.48 s 要靠新的 first 標記確認）。
- 接下來：使用者 2026-12-22 說 30 項建議「都做，保持輕量」（清單排序、讀值框釘住、切線快捷鍵、參數還原、匯出、控制台…），分四批 v2.105 起；每批量開啟時間、不加套件。

## v2.103.0（2026-12-21）— 流暢度：清單、拖動、3D 瀑布圖

- **清單（建議 31）沒有改成「只列 50 筆」**：先量（合成 546 筆）`_fill_tree` 4.2 秒，其中 4.0 秒是 `_autofit_columns` 的 4378 次字型量測（不是插入列）。
  改成每欄內容去重後才量、量過的字存在 `app._fw_cache`（key = 字型 `actual()`，換字型／縮放才重量，上限 5000 筆）；
  `_visible_runs` 的「最近 N 天」日子集合只算一次（以前每筆呼叫 `date_ok`→`_all_days`）。結果 4.2 s → 0.14 s，鍵盤切換、全選、`_held_sel` 都不用動。
- **拖動 blitting（建議 32）**：`hover.Hover.rubber(ax, art)`／`rubber_done(art)`：橡皮筋 artist（animated）跟讀值框一起用 `copy_from_bbox` 的背景 blit；
  沒有背景（剛換圖）或剛變 animated → 回 False，呼叫的人退回 `draw_idle`。`interact.rubber()/rubber_done()` 給 `SpanTool`（Shift+拖曳選範圍）、`PickTool`／`EraserTool`（框選）、`SplitTool`（分界線；按下時先 `canvas.draw()` 一次讓背景裡沒有那條線）用。
  框放開時 `_drop_rect` 會 `draw_idle`（blit 畫的框不在背景裡，要擦掉）。測試：`開啟並畫圖`裡數 `draw_idle`／`blit` 次數。
- **3D 瀑布圖窄版面**：`waterfall3d`（左邊加色圖）圖區長寬比 < 1.5 → 2×1（色圖上、3D 下，`left=0.2` 留 Y 軸名稱位置、`hspace=0.62` 不讓 3D 標題壓到色圖 X 名稱）；`set_box_aspect(None, zoom=0.86)` 留邊給 3D 軸標籤。
  測試 `check_waterfall_narrow`（窄／寬兩種都檢查位置關係和 `clipped_labels`）。
- **量過、沒做的**：
  - 建議 33「2D 先畫低解析度」：合成大色圖 400×800 讀檔 0.25 s／畫 0.24 s；800×1200（約 100 萬點）讀檔 0.7 s（`fetchall` 0.37 + `np.array` 0.15）／畫 0.27 s。`imshow` 加 `_display_cap` 之後畫圖不是瓶頸；讀檔改 `np.fromiter` 有 NULL 的問題、只省約 0.1 s，沒改。
  - 建議 34「啟動完才做檢查」：本機（Linux，沒有真實資料庫）`App()` 0.19 s，視窗出來後主執行緒只有一次 86 ms 的匯入；0.7 s 左右那次 ~550 ms 的停頓是背景執行緒（更新檢查）搶 GIL。
    使用者電腦的 AI 連線沒開，讀不到 `get_perf_log`；有真實的啟動紀錄再決定要不要動。
- 還沒做：切線圖縮圖在還沒有切線時是空白（畫 ✂ 圖示）、切換切線圖的快捷鍵、資料處理預覽「疊 3 筆比較」。

## v2.102.0（2026-12-21）— 切線圖可以收起＋上一版的改進清單

- 使用者（截圖 run 125 微分色圖）：下面的切線圖有時候不想看 → `analysis2d/_common.map_with_cut` 給切線面板 `ax_cut._lta_cutpanel = True`；
  `app.cut_panel_index()`、`app.toggle_cut_panel(show=None)`（用多張圖的摺疊，收起來時點色圖照樣加切線、記著）；`cuts_ui.cut_menu` 最上面「▭ 收起下面的切線圖／▤ 顯示切線圖」；
  `helptext.ACTIONS` 加「收起 / 顯示切線圖」（action `cut_panel`）。狀態列訊息用 `_after_plot_once` 在畫完之後再寫一次（不然被「完成：…」蓋掉）。
  （參數「顯示切線面板」本來就有，但藏在參數區「右邊的切線」，而且關掉後點色圖不會加切線。）
- `panels.short_label()`：開關用短名字（@、（、：之前，最多 10 字），切線面板「✂ 切線圖」；完整名字放 Tooltip。
- `pipeline_ui`：選好幾筆時「預覽哪一筆」下拉（`set_preview_run`）；不在快取 → `_load_bg`（`app._bg(db.load)`，讀好放進 `app.cache` 再畫）。
- `minipreview.mini_plot_png(curves=, labels=)`、`app_curves(app)`：設定的預覽用選取的 1D、已經讀進來的資料（`si_scale` 換單位）；`label._real` 給測試。
- `guide.CommandPalette.short_row()`（`ROW_MAX`=34 個中文字寬）：太長的列在「　」「 = 」「：」前切掉加「…」，`describe` 最上面放完整名稱。
- `measure/gui.copy_for_claude` 同時寫 `paths.path("給Claude的報告.txt")`；⋯ 更多「📂 打開給 Claude 的報告檔」→ `open_report_file()`。
- `analysis1d/_common.legend_cost()`：自動時比較右邊佔寬度比例和下面佔高度比例，佔得少的那邊（`finish` 傳圖例名稱進去估寬度）。
- `docs/功能盤點.md` 重新產生（`tools/inventory.py`）。
- 還沒做：流暢度 31～34（大資料庫先 50 筆、blitting、2D 先畫低解析度、啟動完才檢查）；3D 瀑布圖在窄的圖區被擠很小（截圖 26，X 軸標籤超出）。

## v2.101.0（2026-12-21）— 介面建議第五批：預覽、縮圖、按鈕風格

- `gui/minipreview.py`（新）：`mini_plot_png`（合成 IV 曲線，用設定的顏色、深色圖區）、`before_after_png`（處理前後左右兩張）、`photo`／`photo_png`。
- `settings_dialog.py`：外觀預覽多一張真的圖（`_theme_prev`）、數據顏色下面 `_cycle_prev`；`_plot_preview(label, dark)` 停 150 ms 再畫（`_pp_drawn` 計數給測試）。
- `pipeline_ui.py`：`preview_data()`（選取第一筆、只用 `app.cache` 裡已經讀進來的；2D 取中間那一條）、`draw_preview()`（refresh 後 200 ms）；第一次有圖時 `sf.fit` 一次。
- `app.py`：`_grab_panel_thumbs()` 從 `canvas.buffer_rgba()` 切出每張看得到的子圖、縮成 `PANEL_THUMB_H`=16 px（×縮放）PNG 放到多張圖的開關（`compound="left"`）；快取 `_panel_thumbs`（上限 60），摺起來的用上次的。
- 按鈕：`gui/`、`measure/` 沒設 style 的 50 個 ttk 按鈕都指定 Accent／Ghost／Small；`check_button_styles` 擋新的沒設樣式的按鈕（bench_drag 例外）。
- `analysis1d/_common.legend_below`：圖裡有兩個以上子圖格子 → 不放下面（截圖 17 的 Ic 圖）。
- `measure/selftest.py`：「複製給 Claude」改成攔 `clipboard_append` 檢查放進去的內容；`clipboard_get()` 讀回來不一樣只印一行（X11 長中文分段被切壞；v2.100.0 版本號多一個字就剛好切在中文字中間）。雲端 Windows／Mac 也失敗過，看下一輪 log 印的是不是同一個原因。
  → 下一輪 log：win32、aqua 也一樣在第 2075 字（多 2 字）：是 Tk 自己讀回剪貼簿時每 4000 bytes 一段解碼、把中文字切壞（`clipboard get` 走 Tk 內部的 selection handler）；別的程式貼上是整段拿，應該沒事。
- v2.101.0 第一輪雲端 Windows 3.13：「量完 run 的 Telegram 通知 20 秒內沒有送出」（其他平台都過）→ 等到 60 秒，失敗時印狀態列。

## v2.100.0（2026-12-21）— 介面建議第四批：小視窗＋外觀（一部分）

- `widgets.notes_dialog(collapse_from=)`：index 之後的版本收成一行，點整列展開（`win._lta_blocks`）；`app._prompt_update` 有兩版以上才收。截圖測捲動前先全部展開。
- `guide.CommandPalette`：`GROUPS`／`group_of`／`_fill_grouped`，打了字且結果 > 5 筆才分組；分組標題不能選（`self._rows` 對應 listbox 列 → 結果 index；`_sel_index()`、`move` 跳過標題）。
- `analysis1d/_common.py`：`legend_below(fig, n)`（只對 `fig._lta_gui` 的主畫面圖、3 筆以上、寬 < `LEGEND_BELOW_PX`=560 px）；`finish()` 用 `offset_copy` 把圖例放到軸下面（ncol ≤ 4）。
  `fig._lta_legend` 由設定 `legend_place`（auto／right／below，⚙ 設定 → 資料與輸出）決定，`plot()`、`_apply_labels` 都會設。存圖用同一張 fig，所以存出來和畫面一樣。
- 左欄 ①②③ 標題 font 10 → 11 bold（字級層次）。
- `selftest.py`：「≡ 文字結果」小面板的位置檢查只在主視窗看得到（`winfo_viewable` 且 rooty > 0）時做：v2.99.0 雲端印出那一列 rooty = 0～26。
- 還沒做（移到下一版）：24 設定的真實預覽、25 資料處理前後預覽、28 按鈕風格統一、17 多張圖縮圖；之後 31～34 流暢度。

## v2.99.0（2026-12-21）— 介面建議第三批：量測控制台

- `measure/gui.py`：`fmt_si(v, unit, per)`（p～M 前綴，A／V／T／K／Ω／Hz／S／W 才換）；輸出、讀值表 `height` 照列數（3～10）；
  目標值旁 `target_unit`、`cur_lab`＋`⤓ 帶入現在值`（`fill_current()`）；idle 時 `prog.grid_remove()`＋「● 待命」；
  `set_why()`／`toggle_why()`：下方說明預設一行「▸ 展開（N 項）」，點一下展開／收起。
- `measure/sweep_ui.py`：排隊區 `q_head`（點整列收起／展開，ui.json `queue_closed`）＋ `q_body`；`_hint()`：灰色說明一行＋Tooltip（先等、每條先等／來回）。
- 測試：控制台視窗加 fmt_si、表格高度、單位、帶入現在值、待命、說明展開、排隊收起（記住）。
- v2.98.0 雲端 Windows 三台還是沒過「小面板要在那一列上面」（貼在那一列上方也一樣，Windows 回報的位置差幾 px）：檢查改成「面板底不能超過那一列的一半」（那一列點得到），訊息帶數字。
- v2.99.0 雲端印出數字：那一列 rooty = 0～26（Windows 雲端那時候主視窗沒顯示在螢幕上，位置不準）→ 只在視窗看得到時檢查位置。

## v2.98.0（2026-12-21）— 介面建議第二批：標題列＋左欄

- `widgets.ChoiceBar`：`set_compact()`（一行小標籤「名稱 · 筆數」，直排改一列兩個，「 × 」省成「×」；副標進滑鼠提示）、
  dim（0 筆）的平常一行灰字、精簡時藏起來（正在選的除外）。`app.left_compact()`／`apply_left_compact()`／`set_left_compact()`（設定 left_compact，沒設 = 矮螢幕自動）。
- 量測方式的說明只寫最多的那一種 mode（`_update_conditions`）。
- 標題列：`HDR_TEXT` 三段（完整／兩個字／圖示），`fit_header()` 一段一段縮放（`_hdr_level`、`_hdr_needs` 記每一段要的寬度）；`_set_hdr_compact()` 保留（= 圖示那段）。
  `FIND_SHORT`「🔍 找功能」；「⟳ 重整」改到「自動更新」前面；`App.db_label()`：<樣品>_<日期>_NN.db →「樣品　MM-DD·NN」（選單的 key，找檔案都用路徑，沒影響）。
- 版本號有新版時加「●」。建議 11（常用／進階兩層）：🔰 簡單模式本來就有（只顯示常用參數，其他在進階設定；第一次用預設簡單），這版沒改。
- 測試：標題列三段（兩個字那段：開檔、重整、🔍 找功能）、⟳ 在自動更新旁邊。
- v2.97.0 雲端 Windows 三台沒過「小面板要在文字結果那一列上面」：小面板改成 `place(in_=self._text_bar, rely=0, anchor="sw")` 貼在那一列正上方（不自己算邊距）。

## v2.97.0（2026-12-21）— 介面建議第一批：排版（標題、文字結果、清單、底部按鈕）

- 使用者建議 12「Y 軸標籤被切掉」：查了是 Tooltip 小框（「∘」）蓋住，不是排版；v2.96.0 的 Tooltip 改好就沒了。
  `screenshot.clipped_labels()`：截圖時檢查文字超出畫布、Y 標籤蓋到刻度（旋轉文字外框留白 8 px 以內不算）。剩下 3D 瀑布圖的 X 標籤（3D 軸，之後再看）。
- 13：`widgets.two_lines()`、`one_line(..., lines=2)`；功能名稱 `plot_title` 用兩行。
- 15：`app._short_title()`：自動大標題比圖寬（TextToPath 量）→ suptitle「run 9 · 1.6 K」＋ `fig.supxlabel(完整名稱, 7.5pt 灰)`。
- 16：`toggle_text()`：圖的區域 < 380 px → `show_text_peek()`（place 在右欄、文字結果那一列上面，不改圖的大小；✕／Esc／點同一列收起）；摘要「▸ 展開｜…」放前面。
- 7：`_small_screen()` 時搜尋範例那行不 pack（`_check_search` 有問題才 pack 在 `_search_row` 後面）。
- 10：底部 ⧉ 只放圖示＋Tooltip。8（描述欄）：已經有清單下面那一行和列提示，這次沒改。
- 測試：文字結果整列可點改成「分隔塊或小面板」都算；小面板內容一樣、不擠圖、在那一列上面。

## v2.96.0（2026-12-21）— ✎ 軸名稱改選單（種類、預設名稱、顯示單位）、1D 先等／等溫度穩定、收更新沒過的「連續改大小」、截圖拆一台

- **軸名稱選單**（`lta/core/measurement.py`）：`AXIS_KINDS`（電流、電壓、背電極 bg、頂電極 tg、閘極、磁場、溫度、電阻、角度、其他：每種的名稱、單位選項）、
  `PARAM_UNIT`（參數 → 顯示單位，`si_scale(name=)` 最優先，`parse_unit` 檢查和這一軸的單位對得上）、`PARAM_KIND`＋`kind_of()`（沒選的依單位、名稱、閘極上下猜）。
  `app.edit_gate_roles()` 每一列：種類（readonly）→ 名稱（可打的下拉）、顯示單位（可打的下拉）；閘極選背電極／頂電極會同步上面的「上下」。
  存在每個資料庫 `__units__`、`__kinds__`（勾「其他資料庫也預設」→ 設定 `param_units`、`param_kinds`）；`names.load/apply`、`api.Session.apply` 也讀。
  種類和自動猜的一樣就不存（閘極的種類存成「上下」）。名稱帶單位 → `strip_unit` 拿掉＋狀態列提醒。
- **1D 先等**：`sweep.check_settle()`（1D、2D 共用）、`check()` 收 settle／settle_temp／settle_tol、`estimate_seconds` 加上去；
  引擎 `_run_sweep` 走到起點後 `_settle(spec)`（被停止 → 不寫 run、照樣收尾）。表單「開始前先等 s」＋「等到溫度穩定」。
- **收更新沒過**（使用者電腦 v2.95.0：「連續改大小太慢：6.4 秒（空視窗 0.3 秒）」）：profile 看到 Python handler 40 次只有約 0.01 秒，其他是 Tk 自己畫；
  `measure/selftest.resize_cost()` 用 cProfile 扣掉 `_tkinter` 本身的時間，只檢查程式自己的（< 1.5 秒），全部另外 < 60 秒。
- **雲端**：`.github/workflows/test.yml` 新增「Windows · 介面截圖（Python 3.13）」一台（only_shots：不跑自我測試），3.13 那台不截圖了。
- 截圖多一張「軸名稱_視窗」；截圖時檢查圖上的文字有沒有超出畫布、Y 軸標籤有沒有蓋到刻度（`screenshot.clipped_labels`，`LTA_SHOT_DEBUG=1` 多印尺寸）。
- 第一次推 v2.96.0 雲端 Windows 3.13 沒過：`resize_cost` 用 cProfile，Python 3.12 起 cProfile 會記到所有執行緒（引擎、連線在背景 `select.poll`、sleep），
  算成「程式自己」1.87 秒。改成只算畫面執行緒會跑的檔（lta、matplotlib、tkinter；排除 engine／client／socketserver…）。模擬慢電腦（每次多等 0.07 秒）：程式自己 0.01 秒。
- **提示框**（使用者建議 9；截圖裡「∘」小框蓋住 Y 軸標籤、「原始資料…」蓋住參數區，都是停著的滑鼠下面版面變動跳出來的）：`widgets.Tooltip` 改成要真的有滑鼠移動
  （`bind_all <Motion>` 記時間）、顯示前確認滑鼠在元件上、同一時間一個、8 秒自動收、捲動／按鍵收。
- `app._apply_labels`：子圖標題、X 軸標籤 `set_wrap(True)`（太長換行）。量測即時圖 `<Configure>` 改成真的 debounce（每次重新計時 0.2 秒）。
- 改的檔：`lta/core/{measurement,names}.py`、`lta/api.py`、`lta/gui/app.py`、`lta/measure/{sweep,sweep_ui,engine,selftest}.py`、`lta/selftest.py`、
  `lta/screenshot.py`、`.github/workflows/test.yml`、`release.json`、這份。
- 使用者貼了 33 項介面建議（排版、標題列＋左欄、量測控制台、小視窗＋外觀、流暢度），排成 v2.97.0～v2.101.0 依序做。

## v2.95.0（2026-12-21）— 修重複單位、等到溫度穩定、排隊預計做完時間、看最近一份驗證紀錄、量測控制台測試變快

- **重複單位**（使用者照片：run 73「dV/dI (nA) (Ω)」「I (nA) (μA)」）：`measurement.symbol()` 結果過 `strip_unit()`（尾巴的「(nA)」「[mV]」「（μA）」拿掉；
  只有單位或不是單位的照原樣）。自訂軸名稱、`names.mapping` 一樣處理。原因可能是參數名稱帶單位，或以前在 ✎ 軸名稱打了「I (nA)」（v2.91 換成 SI 之後就多一個）；
  使用者的 AI 連線沒開，沒辦法確定是哪一個，兩種都修、都有測試（`資料庫單位帶前綴` 那一項）。
- **等到溫度穩定**：spec `settle_temp`、`settle_tol`（K，預設 2 mK）；`engine._settle()`：每 5 秒讀一次 `read_temp`（預設 Fridge log CH9），
  只算「這次開始等之後」、時間不一樣的讀值，最近 3 筆差 ≤ 範圍就開始；等滿 `settle` 秒還沒穩定／讀不到 → 照樣開始，紀錄寫原因。
- **排隊預計做完**：`SweepPanel.queue_eta/fmt_clock/queue_text`，每次狀態都重算；Telegram 總結 `elapsed`（`_batch_t0` 在 queue_start 記）。
- **驗證紀錄**：`verify.latest_record()`；控制台「⋯ 更多 → 📄 看最近一份驗證紀錄」（`show_last_record`）；`report_for_claude` 附上。
- **控制台更新**：`_call()` 之後 `poke()`（`_wake` 事件），狀態馬上更新。
- **雲端測試時間**（v2.94.0 Windows 3.13 跑了約 14 分鐘，上限 18）：`量測：控制台視窗` 52 → 23 秒：配方之後的段落引擎用短的 sleep（斜坡不用真的等）、
  2D 來回改成 2 × 5、固定的 pump(0.8) 改成 `until(條件, 10 秒)`（有 poke 了；第一次推的時候只改成 pump(0.3)，雲端 Windows 3.9 太慢沒等到「量完 36 點」→ 改成等到條件成立）。
- 使用者傳了實際的 .db（Ann_19__21_winnie_003，只讀、沒放進 repo、暫存的副本刪了）：run 73 的電流存的是 A（±500 μA）、參數名稱 appl_current、單位 A，
  所以多出來的「(nA)」是 ✎ 軸名稱自訂的「I (nA)」；用副本確認 v2.95.0 標成「I (μA)」「dV/dI (Ω)」。
- 改的檔：`lta/core/{measurement,names}.py`、`lta/measure/{engine,sweep,sweep_ui,notify,verify,gui,selftest}.py`、`lta/selftest.py`、`README.md`、`release.json`、這份。

## v2.94.0（2026-12-21）— 量測：排隊存檔／調順序／修改／批次、2D 來回＋每條先等、dV/dI 切線、Telegram 通知、驗證紀錄、配方匯出匯入；檔名 run 在前

- **排隊**（`lta/measure/engine.py`）：`queue_file`（serve() 設成 `queue_<mode>.json`，測試不設就不存）、`load_queue()`（再開維持暫停）、
  `queue_get`／`queue_update`／`queue_move`／`clear_done`（handle 也有同名指令）、`queue_done`（最近 20 個：id、run_id、run_id_back、aborted）。
  `start_sweep(qid=)` 記正在量的是排隊哪一號；`_finished(ok)` 統一處理：記到做完清單 → 通知 → 接下一個。開始不了的那一項放回最前面（以前會不見）。
- **2D 來回＋每條先等**：`sweep.check2d` 收 `twoway`、`settle`（0～3600 s）；`estimate2d` 算進去。引擎 `_run_sweep2d` 重寫：
  來回時開兩個 writer（去程「…, 去程」、回程「…, 回程」，各自是完整的格子；回程快軸由大到小，分析頁 `add_map` 本來就會翻）；
  `self.data["d"]`（1 去程／-1 回程）給介面分開畫。`_wait()` 用 self.sleep 一小段一小段等（測試的假 sleep 不會空轉）。
  qcodes 真實模式同時開兩個 Measurement（qcodes 支援）；**改 dbwriter／2D 時在 qcodes 0.38.1 的環境跑一次**（這版用 uv 建的 Py3.9＋qcodes 0.38.1 跑過）。
- **通知** 新檔 `lta/measure/notify.py`：`send_done(kind, payload, data)`（run／queue／error），開關 `notify.json`（each、queue、photo），
  圖用 Agg 畫（`plot_png`）；量測的 run 記在 `notified.json`，分析頁 `_notify_finished_runs` 用 `was_notified` 跳過（不重複）。
  引擎在背景執行緒呼叫，失敗只寫進紀錄。控制台「⋯ 更多」三個開關＋「Telegram 設定」（`Console(on_telegram=app.open_telegram)`）。
- **介面**（`lta/measure/sweep_ui.py`）：排隊清單 `_qrows`（做完的灰色＋排的）、拖曳 `_q_press/_q_motion/_q_release` → `move_queued`、
  點兩下 `edit_queued` → `fill_spec` → 按鈕變「✔ 更新排隊 #N」（`cancel_edit`）；批次 `save_batch/load_batches/delete_batch`（batches.json，不存資料夾）；
  配方 `export_recipes/import_recipes`（格式 `lta-measure-recipes`，同名不同內容改名「（匯入 2）」）；2D「切線看 dV/dI」（`deriv`、`deriv_unit`）、
  來回時第二條畫同一條的回程（橘色）。
- **驗證紀錄**（`verify.py` `make_record/record_text/save_record/list_records`；`verify_ui.py`）：全部打勾的那一刻自動存（`recorded_at`，取消一項再全勾會再存）。
- **檔名**：`app_output._default_name()` 改成 `run12_微分`；`basket_ui.default_pptx_name()`。
- 測試：`量測：v2.94.0：…`（引擎、通知、紀錄、匯出匯入）、`量測：控制台視窗` 加了排隊做完列／拖曳／修改／批次／匯出匯入、2D dV/dI、2D 來回、自動紀錄；
  LTA 視窗測試加檔名。截圖多「量測_1D量測_排隊」「量測_2D量測_來回_切線dVdI」。
- 改的檔：`lta/measure/{engine,sweep,sweep_ui,notify(新),verify,verify_ui,gui,selftest}.py`、`lta/gui/{app_measure,app_output,basket_ui}.py`、
  `lta/selftest.py`、`lta/screenshot.py`、`lta/helptext.py`、`README.md`、`release.json`、這份。

## v2.93.0（2026-12-21）— 圖標題標 run 編號、2D 即時色圖加「最後一條」切線

- **標題標 run**（使用者：每一筆量測的數據標題都要標第幾個 run）：
  - 量測 `lta/measure/sweep_ui.py`：`SweepPanel.title()` →「run N · 名稱」（1D 曲線、2D 色圖都用；`meta["run_id"]` 來自引擎 `get_data`）。
  - 分析頁 `lta/gui/app.py`：`auto_title()` 改成「run N · 名稱」（`run_title(name, ids)`：好幾筆同名 → `run 7, 8 · 名稱`，超過 4 筆 → `run 7–15（9 筆）· 名稱`）；
    名稱不一樣的好幾筆照舊不加（圖例分得出來）。長標題 `suptitle(..., wrap=True)` 自動換行。
  - `_suptitle_for`：以前存的標題是某一筆的資料名稱「或」`run N · 那個名稱` → 都當成沒改過（換一筆資料標題跟著換）。
  - 自我測試：`軟體視窗` 的標題段落改成比對 `run N · 名稱`、加 `run_title` 檢查、存的是別筆的 run 標題也要換。
- **2D「最後一條」切線**：2D 面板的圖改成上下兩張（gridspec 3:1.6），下面 `ax_cut` 畫正在量的那一條（藍）和上一條（灰）；
  `last_line()` 回傳（慢軸值、第幾條、xs、ys、上一條 xs、ys）；標題「最後一條：By = 0.005 T（第 21 / 21 條，41 點）」。
  測試在 `量測：控制台視窗`（量完 4×9 → 第 4 條；砍到 23 點 → 第 3 條 5 點、上一條 9 點）。
- 改的檔：`lta/gui/app.py`、`lta/measure/sweep_ui.py`、`lta/measure/selftest.py`、`lta/selftest.py`、`release.json`、這份。

## v2.92.0（2026-12-21）— 2D 量測、排隊、配方、驗證清單、⇄ 單位標記、不倒數重開；修使用者電腦收更新沒過的兩項

- **收更新沒過**（v2.91.0 在使用者電腦）：
  - `量測：1D 量測：寫進真的 qcodes .db`：使用者電腦的 qcodes 比較新，`qcodes.tests.instrument_mocks` 搬到 `qcodes.instrument_drivers.mock_instruments`；
    測試兩個都找，都沒有就跳過。在 qcodes 0.38.1（Py3.9）和 0.63.0（Py3.12）都跑過（1D、2D）。
  - 「軟體視窗：開啟並畫圖」的 Telegram 段落：量完 run 的通知要先在背景畫縮圖，整套測試一起跑時 2 秒不夠 → 最多等 20 秒。
- **2D 量測**（第 3 階段）：`sweep.TEMPLATES2D`（IV_B、IV_gate、dualgate）、`check2d`、`estimate2d`、`run_name2d`；引擎 `_run_sweep2d`
  （慢軸照速率走到每個值、快軸每條從起點掃到終點、掃完照速率走回起點；寫 [慢軸, 快軸] 兩個 setpoint，同 do2d）。
  `get_data` 多 `s`、`shape`、`slow_values`、`dim`。控制台多一個「2D 量測」分頁（`SweepPanel(dim=2)`，即時色圖 imshow，沒量到的是 NaN）。
- **排隊**：引擎 `queue`（`enqueue` 先檢查、`unqueue`、`queue_start`、`queue_pause`、`_queue_next`：做完接下一個；停止這次／出錯／安全停止 → 暫停，排的留著）；
  指令 `enqueue`、`unqueue`、`queue_start`、`queue_pause`；狀態 `queue`、`queue_on`。介面「＋ 加到排隊」、排隊清單（移除、清空、開始／暫停）；
  「固定」填好幾個值 → `sweep.expand_fixed` 一個值一個 spec，「開始量測」直接全部排隊開始。
- **配方**：`sweep_ui.save_recipe`／`load_recipes`／`delete_recipe`（recipes.json；只存 RECIPE_KEYS，不含說明、資料夾）；1D、2D 各自的配方。
- **驗證清單**：`measure/verify.py`（ITEMS 11 項、`auto()` 自動檢查：解鎖、notebook kernel、真實模式、V÷I、安全停止歸零、IV 擬合 R；模擬模式不算數）＋`verify_ui.py`
  （背景檢查、過了自動打勾、備註、存在 verify_checklist.json）。控制台按鈕「✅ 真實儀器驗證…」。
- **拖曳速度／emoji**：`gui.bench_drag`（同樣的按鈕列有／沒有 emoji 各量一次）、`Console.measure_drag_speed`（差 25% 以上而且 > 3 ms 就建議）、
  「按鈕不用 emoji」（ui.json plain_labels，下次打開生效；`Console.L()`）。申請授權、匯入授權檔、打開設定檔收進「⋯ 更多」（Menubutton）。
- **⇄ 單位標記**：`RunInfo.raw_units`（`db.prefixed_units`）；清單「量測」欄加 ⇄，滑鼠提示寫原本的單位。
- **不倒數重開**：倒數視窗「以後都直接重開，不用倒數」、⚙ 設定 →「更新」可以改回；gui_settings `restart_no_countdown`。
- 測試：量測新增「2D 量測、排隊、配方、驗證清單（資料）」；控制台視窗測試加配方、排隊（兩個值）、2D 分頁（預估、即時色圖、排版）、驗證清單、拖曳速度、不用 emoji；
  qcodes 測試加 2D；主視窗「收了新版」加不倒數；單位測試加 raw_units。截圖加「量測_2D量測_即時色圖」「量測_驗證清單」。
- 還沒做：排隊存檔（關掉引擎排的就沒了）、2D 的來回掃、量測完成的 Telegram 通知（量測頁自己的）、真實儀器實際驗證（等安全數值）。

## v2.91.0（2026-12-21）— 帶前綴的單位（nA、μV）換成 SI；更新完自動重開

- **單位**（使用者 2026-12-21：「自動讀取座標軸的功能沒有貼合 data 本身，導致分析還有微分會計算錯誤」，附 run 12 的截圖）：
  實驗室的 ScaledParameter 把 appl_current 存成 unit="nA"（數字 −1000…1000 = ±1 μA）。以前整套程式假設 .db 裡是 SI，
  直接把 nA 的數字當成 A：自動單位挑錯（±1000 標成 μA，或標成「I (nA) (nA)」）、derivative_unit 變成「V/nA」、dV/dI 差 1e9 倍、
  量測方式判斷成 generic（清單顯示「I (nA)→V」，IV 的功能被擋掉）。
  修法：`core/measurement.base_unit()`（p、n、u、µ、μ、m、k、M、G × A、V、T、K、Ohm、Ω、S、Hz、W；其他單位不動），
  `core/db.py` 的 `_parse_description`（RunInfo 的單位 → 量測方式、清單）和讀資料（數值一起乘、tables 也乘；原本的單位留在 `Dataset.raw_units`）。
  `core/rangecache.py` 的 VERSION 1 → 2（以前存的掃描範圍是沒換過的數字，作廢重算）。
  測試：「資料庫單位帶前綴（nA、μV）：換成 SI，軸和微分才對」（SimWriter 寫 nA／μV 的 .db → 量測方式 I→V、軸 ±1000 nA、選 μA 時 ±1、dV/dI = R、掃描範圍 −1 → +1 μA）。
- **更新完自動重開**（使用者 2026-12-21）：`kind == "updated"` 不再跳「更新完成」對話框，直接 `restart()`；
  資料夾被換成新版（收更新.bat、Yeep Hub、別的視窗）→ `_auto_restart`：倒數 10 秒的小視窗（現在重開／這次先不要），
  正在計算（`_compute_job`）或量測（控制台狀態 measuring／ramping／stopping）時每 15 秒再看一次，做完才重開；每個版本只做一次；自我測試不做。
  原本的 `_ask_restart`（問要不要）留著沒用到。`restart()` 在 Windows 改用 pythonw.exe（不跳黑色視窗）。
  測試：開視窗的「收了新版：倒數後自動關掉舊的、開新的」。
- 量測控制台連續改大小變慢（雲端中文 Windows 40 次 4.3 秒，門檻 4 秒）：`_wrap` 原本綁在視窗上（視窗裡每個元件改大小都叫一次 Python），
  改成綁在說明文字自己身上、寬度差不到 8 px 不重排；本機 Python 呼叫從 5.5 萬次降到 1.3 萬次。雲端 Windows 還是 4.1 秒：
  測試改成先量「同樣改一個空視窗 40 次」當基準（雲端 Windows 空視窗 0.1 秒，控制台多花 3.4～4.1 秒 → 真的慢），再減少重排：
  FlowBar 位置沒變就不重新 place、job_lab 的換行寬度沒變就不設；1D 量測的即時曲線拖曳時不每次重畫（停 0.15 秒後畫一次，
  原本在 1D 分頁拖曳 40 次要 2 秒，現在 0.15 秒）；1D 分頁說明文字的換行寬度也一樣差不到 8 px 不重排。
  雲端 Windows 改完還是多花 3.4～3.9 秒（Python 的處理已經很少，剩下是那台沒有顯示卡的虛擬機上 Tk 自己畫按鈕、表格），
  門檻改成「控制台多花 < 5 秒」：抓得到「每次都重畫圖」這種程式造成的卡頓（+2 秒以上），不會因為雲端機器慢就失敗。
  之後如果在量測電腦上覺得拖曳會卡，再看是不是按鈕上的 emoji（Windows 找替代字型比較慢）。
- 雲端測試的時間上限 12 → 18 分鐘（`.github/workflows/test.yml`）：截圖多了量測的三張 × 三種大小，Windows 3.13 自我測試＋截圖就到 10.5 分鐘，
  最後一步「介面操作效能」（只是量測）被 12 分鐘的上限砍掉。

## v2.90.0（2026-12-21）— Telegram 改用 yeep-core 的共用版（Tallomi「全部都做」對話）

- 使用者 2026-12-21 11:13（Tallomi 對話貼回的改進清單）：「LowTempAnalysis 改用 yeep-core 1.11.0 的 Telegram 模組」。
  1.11.0 少了附圖（`send_photo`／`deliver_photo`，v2.82.0 量完的 run 附縮圖），先在 yeep-core 1.12.0 補上（從這裡搬過去），再複製回來。
- `lta/core/telegram.py` 換成 yeep-core 1.12.0 複製來的（`--modules` 加 telegram）；`_yeep_core.json` 1.12.0；`selftest.YEEP_CORE_MODULES` 加 telegram.py；
  `docs/shared-code.md` 加一列（指紋 `bfc8682dfcce`）、vendor 指令；CLAUDE.md 的 vendor 指令。
- 和以前那份的差別（用的人看不到）：User-Agent "Yeep"、沒設定時的錯誤訊息不寫選單位置（呼叫的地方本來就先看 `ready()`）、
  附圖的 multipart 檔名 photo.png、`get_updates()`（這邊沒用）、`deliver_photo` 補傳排隊時帶著 opener。
- 接在 v2.89.0（另一個對話，量測第 2 階段）後面。雲端：ci-check 分支（v2.88.0 + 這版）四個平台都過；接上 v2.89.0 後推 pending 再跑一次。
- Magic Tool 的 `docs/shared-code.md` 還沒有 telegram 那一列（Magic Tool 沒用 telegram，`check_shared_remote.py` 會略過）：Magic Tool 下一版補上、worklog 記一筆。


## v2.89.0（2026-12-21）— 🔬 第 2 階段 1D 量測、控制台嵌進主視窗、解鎖精靈（使用者貼回的改進清單 8 項全做）

1. **1D 量測**：`lta/measure/sweep.py`（範本 IV／VI／gate、`check` 每個設定值都檢查上限、大改變要確認、`estimate_seconds`、`run_name`）；
   引擎 `plan_sweep`／`start_sweep`／`_run_sweep`／`get_data`，指令 `plan`、`sweep`、`data`；狀態多 `measuring`、`result`、`data_n`。
   `lta/measure/dbwriter.py`：`QcodesWriter`（qcodes Measurement，真實模式）、`SimWriter`（模擬，只寫自己建的、有 `lta_measure_sim` 表的 .db；
   遇到 qcodes 建的一律拒絕）；檔名規則同 D 槽的 init_database.py。`config.db_name()` 照 notebook 的參數名稱。
   模擬儀器多一個電壓偏壓 `Vb`（src.vbias）和電流讀值 `I_meas`（同一個 1 kΩ）。
   控制台 `lta/measure/sweep_ui.py`：表單（ScrollFrame、數字用 `core/numparse`）、0.5 秒後背景 plan、即時曲線（最多 0.3 秒重畫一次）、
   「📈 在分析頁打開」→ `Console.open_in_analysis` → LowTempAnalysis 的 `measure_open_run`（`_open_req` + `open_db`）。表單記在 `sweep_form.json`。
   控制台改成「手動控制」「1D 量測」兩個分頁，■ 安全停止移到右上角（兩個分頁都看得到）。
2. **notebook 同時連儀器**：`lta/measure/procs.py`（程序清單找 ipykernel；Windows PowerShell Get-CimInstance）；`Console.before_real_action`
   在切到真實儀器、真實模式開始量測前問；背景每 30 秒更新一次（真實模式）；`backend` 連不上時 `busy_hint` 補「可能 notebook 正連著」。
3. **真實模式的 Python**：`client.qcodes_python()`／`engine_python()`（設定檔 `engine_python` → 現在這個 → Anaconda／miniconda 的 base 和 envs\qcodes），只用 find_spec。
4. **解鎖精靈**：`lta/measure/unlock.py`（純函式，不給預設值）＋`unlock_ui.py`（五步）；控制台「確認安全數值…」換成「🔓 解鎖真實模式…」。
5. **說明卡**：`MeasureMixin._measure_intro`（量測電腦第一次、看過記 `measure_intro_seen`；自我測試不跳）。
6. **標題列縮成圖示**：`App.fit_header`（標題列的 reqwidth > 寬度 → `_set_hdr_compact`：按鈕只留圖示、寬度 3、搜尋框和資料庫選單變窄；
   寬度夠了再展開）。原本在 Linux 1366×768 125% 右邊的按鈕被切掉（字比較寬），現在放得下。`_hdr_text()` 是按鈕文字的唯一來源。
7. **控制台嵌進主視窗**：`Console(frame, on_open=, actions=)`（不是視窗就不設 title／protocol）；`MeasureMixin` 的 `show_measure_view`／`show_analysis_view`／
   `toggle_measure_view`／`measure_pop_out`；`App._body`；設定 `measure_window`（tab／window，▾ 工具裡可以改）。關主視窗時模擬引擎一起關（`app_output._close`）。
8. **🤖 複製給 Claude**：控制台按鈕（還缺什麼＋上一次的檢查報告 `last_check.txt`，位址遮掉）；還缺什麼視窗的「⧉ 複製報告」改名；
   `python -m lta measure check` 在 Windows 用 clip 直接放進剪貼簿。
- 測試：量測的新項目「1D 量測：範本、上限、寫 .db、停止、出錯收尾」「1D 量測：寫進真的 qcodes .db（有 qcodes 才跑）」「真實模式：找有 qcodes 的 Python…」「解鎖精靈…」；
  控制台視窗測試加 1D 量測分頁（預估、超過上限擋下、即時曲線、在分析頁打開、排版）、解鎖精靈、複製給 Claude；
  主視窗測試加分頁／回到分析／在分析頁打開剛量完的 run／另開視窗、說明卡、「標題列放不下：按鈕縮成圖示」。
  qcodes 那一項在 qcodes 0.38.1＋Python 3.9 的環境跑過（DummyInstrument 當儀器，真的 QcodesBackend → 引擎 → QcodesWriter → LowTempAnalysis 讀）。
  截圖（`lta/screenshot.py`）加「量測_手動控制」「量測_1D量測_即時曲線」「量測_解鎖精靈_輸出接法」。
- 還沒做：2D 量測（IV vs B、雙閘極…，第 3 階段）、排隊、量測配方存檔、量測完成的 Telegram 通知、真實儀器在量測電腦上照檢查清單驗證（等安全數值）。


## v2.88.0（2026-12-21）— 🔬 量測併進 LowTempAnalysis（只有量測電腦顯示）

- 使用者 2026-12-21：「整合到目前的軟體」「量測電腦可以只收更新、不一定要裝 Yeep Hub」「一般使用者的電腦僅需要分析，只有量測電腦會用到量測，
  保留 notebook 的功能供檢查使用」。→ 原本另一個對話做的私人 repo `Yeep112/LowTempAnalysis-Measure`（v0.1.0、v0.2.0，沒發佈過）
  整個搬成 `lta/measure/`；那個 repo 停在 v0.2.0，不再更新（它的 worklog 記了一筆）。量測電腦跟著 LowTempAnalysis 的自動更新拿新版。
- `lta/measure/`：`engine.py`（另一個程序 `python -m lta.measure engine`，127.0.0.1＋金鑰，唯一持有儀器）、`backend.py`（模擬儀器 1 kΩ／qcodes）、
  `safety.py`、`config.py`、`client.py`、`auth.py`、`initimport.py`、`envcheck.py`（量測電腦檢查，只讀）、`needs.py`／`needs_ui.py`（還缺什麼）、
  `fridgelog.py`（CH9 = FSE）、`ranges.py`／`ranges_ui.py`、`gui.py`（控制台）、`selftest.py`（`register(rep)`，名稱都是「量測：…」）。
  搬的時候改的：`paths.py` 改成 LowTempAnalysis 的 `user_dir()\measure`（測試可用 LTM_HOME）；`__init__` 的版本用 LowTempAnalysis 的；
  `auth.py` 用 LowTempAnalysis 的 `signing`（發佈私鑰簽電腦授權，只剩一把）；engine 用 `lta/core/receivemark`；
  拿掉量測 repo 自己的 `release.py`、`signing.py`、`core/receivemark.py`、bat，和做到一半的 GitHub 唯讀金鑰自動更新（不需要了）。
  量測電腦檢查的報告沒有桌面時改存在量測的使用者資料夾（以前會存到目前資料夾，可能被加進 git）。
- 也帶進來 v0.2.0 之後還沒推的：量測電腦檢查認得 D 槽版 `init_fridge.py` 的 `exec(open(r'D:\…'))`、註解掉的行不算；
  `init_database.py` 的「資料夾規則」（資料庫在 notebook 的資料夾、`<資料夾名稱>_<日期>_NN.db`）；**Norton 沙箱**偵測（報告最上面【⚠ 重要】、還缺什麼第一項）。
- `lta/measure/presence.py`：要不要顯示上方的 🔬 量測。設定 `measure_ui`（auto／on／off，預設 auto）；auto = 有量測授權檔，
  或（Windows）這個 Python 有 qcodes 而且有 `D:\init_fridge.py`／`C:\qcodes\init_fridge.py`。不建資料夾、不掃描。
- `lta/gui/app_measure.py`（`MeasureMixin`）：左上角標題下面的「🔬 量測」（只有量測電腦顯示，取代英文副標 `_subtitle`，標題列不會變寬：第一次推上雲端時放在右邊的按鈕列，Mac 上被擠出視窗，改成這樣；測試檢查標題列沒變寬）、「▾ 工具」裡的「🔬 量測…」和
  「🔬 上方的量測按鈕」（自動／一直顯示／不顯示）、`open_measure()`：引擎在背景開（`submit`），控制台是 Toplevel，同時只開一個。
  `helptext.ACTIONS` 加「🔬 量測（量測控制台）」（Ctrl+K），`guide.py` 的動作 `measure`。
- `python -m lta measure <console|check|engine|auth …|import-init>`（`lta/__main__.py` 先看第一個字是 measure 就交給 `lta/measure/__main__.py`）。
- 測試：量測的 12 項掛在 `lta/selftest.py`（MCP 之後，`MS.register(rep, gui)`），加「哪台電腦顯示量測」；
  開視窗的段落「🔬 量測：上方按鈕只有量測電腦、工具選單、控制台」（一般電腦不顯示、設成一直顯示時按鈕沒被切掉、接上模擬引擎、第二次開拿到同一個）。
- 文件：README「🔬 量測」、`docs/README.md` 架構和資料夾、CLAUDE.md／AGENTS.md「🔬 量測」一節（安全、不放進 repo 的東西）、
  `docs/measure-decisions.md`（從量測 repo 搬來，改了「誰能用、怎麼更新」）、`docs/measure-missing-info.md`（**公開版：只寫缺什麼**；實驗室細節留在私人 repo）。
- 還沒做：第 2 階段（1D 量測：IV、VI、閘極掃描、即時曲線、完成後在分析頁打開）；真實儀器模式等安全數值；引擎和 notebook 同時連儀器的提醒；
  控制台在 LowTempAnalysis 用的 Python 沒有 qcodes 時，真實模式要改用量測電腦的 qcodes Python 開引擎（第 2 階段一起做）。


## v2.87.0（2026-12-20）— 範例全部換成虛構值、jobs\quad_002.toml 不再追蹤、收更新留住使用者的 jobs

- 使用者 2026-12-20 同意把真實樣品的名稱、接點、run 編號換成虛構的（接著 v2.86.0）。
- 換掉的地方：README（篩選欄例子、批次分析、結果放在哪、設定檔寫法、在 Jupyter 裡用、和原本 notebook 的差異那一段拿掉具體 run 和數值）、
  `Explore.ipynb`、`擴充指南.md`、`jobs/_template.toml` 的說明、`lta/__init__.py`、`lta/core/db.py`、`openrun.py`、`results.py`、`yeepurl.py`、
  `docs/data-format.md`、`lta/gui/app.py`（篩選說明、打包錯誤記錄的例子）、`lta/selftest.py` 的 `CONTACTS` 和篩選測試。
  虛構值：資料庫 `W000_X001_2026-01-01_01.db`、樣品 X001、接點 `I+_1, V+_2, V-_3, I-_4`、run 12 / 34（同 `lta/core/fakevalues.py`）。
- `jobs/quad_002.toml`：`git rm --cached`（`.gitignore` 本來就擋 `jobs/*.toml`，只是這個檔以前就被追蹤）。自我測試的 TOML 讀取測試改讀 `_template.toml`。
  同事的電腦用自動更新，本來就不動 jobs，不受影響。
- **使用者的開發資料夾**：收更新用的是電腦上「舊版」的收更新程式，git 合併會把 `jobs\quad_002.toml` 刪掉 →
  請使用者收之前先備份；忘了的話用 `git show HEAD~2:jobs/quad_002.toml > jobs\quad_002.toml` 之類找回（GitHub 歷史裡也有）。
- 以後不會再發生：`updater.keep_user_files()`（收更新合併後）：`git diff --diff-filter=D 合併前 HEAD` 裡符合 `USER_FILE_GLOBS`（`jobs/*.toml`，`_template.toml` 除外）
  的檔，從合併前的 commit 寫回資料夾（已經有的不蓋）。測試在 `check_integration_prep`（`user_files_to_restore`、假的 git 跑 `keep_user_files`）。
- 還沒換：yeep-core 複製來的檔和 `docs/shared-code.md` 裡的 P038（要先改 yeep-core）；release.json 舊版說明不改。

## v2.86.0（2026-12-20）— 發佈前檢查（預設分支、SHA-1、拼出來的 IP）、資料與隱私、虛構範例值

- 來自「量測整合」的對話（使用者要把量測功能和分析整合；量測引擎放在新的**私人** repo `Yeep112/LowTempAnalysis-Measure`，
  只裝在授權的電腦，實驗室所有人都能在那台量測電腦上用；這一版只做 LowTempAnalysis 這邊的準備，量測頁面還沒做）。
- `lta/release_check.py`：`repo_problems(run, remote)`：`git rev-parse --show-object-format` 是 sha256 → 不能發佈；
  `git ls-remote --symref origin HEAD` 的預設分支不是 main → 不能發佈（2026-12-20 YeepHub 的預設分支被設成 pending，一直沒人發現）。
  `check(..., remote=False)` 預設不連網（自我測試用），`updater.pre_release_check` 傳 `remote=True`；連不上、舊版 git 就跳過那一項。
  新樣式「用字串拼出來的 IP」：自我測試以前把 IP 拆成兩段字串相加，繞過了「寫死的 IP」檢查，拼出的是冷凍機溫控的真實位址。
- 新 `lta/core/fakevalues.py`：`SAMPLE`（X001）、`WAFER`、`DB_NAME`、`CONTACTS`、`LAN_IP`、`DOC_IP`、`GPIB`。範例、測試要用樣品編號、IP 一律從這裡拿。
- 自我測試、`lta/api.py`、`lta/gui/app.py`、`lta/core/fabinfo.py` 的樣品編號 P038（另一位使用者的編號）→ X001。
  **還沒換**：yeep-core 複製來的 `hubstatus.py`、`sampletags.py`、`yeepmsg.py` 和 `docs/shared-code.md`（要先在 yeep-core 改）；release.json 的舊版說明不改。
- README 新增「資料與隱私」（照 `bugreport.make_report` 實際放的東西寫：環境資訊、紀錄檔最後一段、設定檔含路徑、選擇附上的圖，不含 .db）。
- 這份紀錄拿掉量測電腦的名稱和遠端連線方式（公開 repo）。之後實驗室環境的細節寫在私人的量測 repo `docs/`，真的 IP、位址只放 `%LOCALAPPDATA%`。
- 測試：`check_integration_prep` 加拼出來的 IP、`repo_problems`（假的 git：main／pending／sha256／舊版 git／不連網）、fakevalues 本身不被擋。
- **等使用者決定**：`jobs/quad_002.toml`、README 和 `Explore.ipynb` 裡的 quad_002 檔名、接點、run 編號是真的樣品；要換成虛構的嗎？
  （`.gitignore` 已經擋 `jobs/*.toml`，但這個檔以前就被追蹤；直接從 repo 刪掉，收更新時會連使用者開發資料夾裡的那份一起刪，所以先不動。）
- 下一步（量測整合）：量測頁面外框（有電腦授權＋有裝量測引擎才出現）、和量測引擎的介接；預設分支／雜湊的判斷搬進 yeep-core 共用。

## v2.85.0（2026-12-18）— 第二份清單

- 這次在雲端裝了 python3-tk（Python 3.12，apt）＋ Xvfb，真的開視窗跑完整自我測試和截圖（以前只有假 Tk）；
  因此找到 v2.83.0 雲端沒過的原因：matplotlib 工具列按鈕的 width / height 是圖示的「18p」，拿掉圖示時要一起給字數、行數。
- 「圖上方併 1–2 列」：widgets `one_line(label, text, expand=False)`（只佔一行、放不下變「…」、完整的在 `label._lta_full`；
  expand=True 點一下展開）＋ `core/textfit.fit_text`（二分搜尋，不用 Tk）。用在 `plot_title`（`app.title_text()` 拿完整標題，
  ai/tools 改用它）、`plot_hint`、`prm_title`、`help_lab`（可展開）、搜尋例子（有警告時 `_lta_open=True` 完整顯示）。
  `_merge_aux_into_fix()`：有一鍵按鈕時把輔助按鈕放進同一個 Flow（「│ 輔助：」和第一顆同一組）；`_fix_short()` 一鍵按鈕超過 16 字縮短。
- holder：問題、三顆按鈕一行（Flow）；`_holder_note` 不再顯示，改成目前當作的那顆用 SmallAccent。`_ensure_list_rows()`：清單至少 5 列（參數區至少 240 px，使用者拖過就不動）。
- 「底色三種」：theme `apply_theme` 設定 `bg_three`（預設開）→ STRIPE / SUBTLE / CHIP / TEXT_BG / HOVER = BG。
- 「可搜尋資料庫選單」：新的 `lta/gui/dbpicker.py`（`entries`、`toggle_fav`、`DbPicker`）；`db_combo` 的 `<Button-1>` 開它（設定 `db_picker`）。
  gui_settings `db_favs`；`_start_db()` + `last_db`、設定 `start_db`（上次開的 / 最新的）。自我測試不記 last_db。
- 「存圖規則固定」：app_output `save_rule()`、`set_save_rule()`、`_rule_path()`、`_write_csvs()`；`_save_with` 沒給路徑且有規則 → 直接存；
  結果檔小視窗的「以後都這樣」勾選、⚙ 存圖設定的「固定存圖規則」那一列。
- 「分析範本背景算」：summary_ui `_step` 用 `app.submit` 在背景算（範本指定通道的照舊在主執行緒），`stop()`、按鈕變「■ 停止」。
- 「IcRN vs Vg」：analysis2d/gate.py `ic_vs_gate` 參數 `icrn`、`rn_pct`（用 `resistance_vs_slow`），匯出多三欄、卡片「Ic·R_N 最大」。
- 設定包也不帶 `last_db`、`db_favs`、`startup_hist`。
- 測試：`check_v285_compact`、GUI lap「v2.85.0：一行標題 / 說明、holder 一行、可搜尋資料庫選單、固定存圖規則、三種底色」、範本背景 / 停止。

## v2.84.0（2026-12-18）— 45 項改進第 5 批：流暢度與收納

- 第 14 項（拆 app.py，第二份清單也有）：「輸出」那一段（存圖、CSV、結果檔、筆記、存圖大小…約 2300 行）搬到新的
  `lta/gui/app_output.py` 的 `OutputMixin`，`class App(OutputMixin)`；import 照抄 app.py 的開頭，`pop_out` 從 `.app` 局部 import
  `SmoothCanvas`、`FitToolbar`、`install_ctrl_zoom`（避免循環 import）。其他段落之後可以照這樣再拆。
- 第 14 項後半：launcher 開好視窗後呼叫 `app.startup_done(秒)`：perflog 記 `startup`、gui_settings `startup_hist`（最近 5 次）、
  狀態列版本號 `_ver_lab` 變成「v2.84.0 · 3.2 s」，點一下開效能報告。
- 第 15 項：`analysis2d/_common.py` `_display_cap(Z, cap=MAP_CAP=2400)`：每個方向超過就每 k 格 `nanmean`（不是跳著取）；只在 `add_map` 的 imshow 用，
  讀值、CSV 不受影響。
- 第 17 項：新的 `lta/gui/perf_ui.py`（`report(app)` 用 perflog.summarize；視窗 Treeview ＋「⧉ 複製報告」）；`app.open_perf_report`。
- 第 18 項：`_fig_dir()` = `01 Figure\gui\<YYYY-MM-DD>`（設定 `fig_by_date`，預設開）；存圖、CSV、HTML 的對話框起始資料夾改用它。
  筆記、per-run 設定、history 仍在 `_out_dir()`（路徑不變，舊連結不會斷）。
- 第 19 項＋第二份清單「樣品成果庫」＋第 31 項：新的 `lta/core/library.py`（不用 Tk：`scan`、`filt`、`write_index`、`board`、`next_name`）
  和 `lta/gui/library_ui.py`（`LibraryWindow` 兩個分頁；`add_to_paper`、`save_paper_figure`（同名覆寫 png / pdf / .mtres.json）、
  `reexport`：`open_result_file` → `app._after_plot_once` 在畫好時存檔、下一張）。app 加 `_after_plot_once` 鉤子（畫完呼叫一次）。
- 第 41 項：新的 `lta/core/dbwatch.py` `DataVersion`（唯讀連線一直開著，PRAGMA data_version）；`_live_loop` 檔案時間變了還要
  `_db_really_changed()` 才重讀。
- 第 44 項：新的 `lta/core/settingspack.py`（export / read / merge；SKIP 擋 token、路徑、最近開過、視窗位置、搜尋紀錄、今天）；
  app `export_settings_pack` / `import_settings_pack`（匯入前備份 `gui_settings_匯入前_<時間>.json`）；⚙ 設定「關於」三個按鈕。
- 第 45 項：`bugreport.make_report(figure_png=)`，打包對話框加「附上目前畫面上的圖」。
- 本來就有的：第 16 項（背景預先讀、rangecache）、第 20 項（搜尋框 ↓ 的 📌 釘選就是存起來的搜尋）、
  第 43 項（筆記已經寫成 `01 Figure\gui\分析筆記_<資料庫>.md`）。
- 測試：`check_v284_store`（不開視窗）、GUI lap「v2.84.0：論文圖板、成果庫、效能報告、設定包、日期資料夾」
  （設定包那段把 `style.settings_path` 換到暫存資料夾，不碰真的設定）。

## v2.83.0（2026-12-18 21:00–）— 45 項改進第 4 批：外觀

- 第 3 項：`rows_side()`（gui_settings rows_side；沒選過 → 平常 True、自我測試 False）、`_apply_rows_side()`（`_rows_box` 改用 place
  浮在 `plot_host` 右上角，寬 SIDE_W=380；`_set_style_rows` 最後呼叫）、`set_rows_side()`、⋯ 更多一項。
- 第二份清單「工具列圖示」：`glyph_toolbar(tb)`（`_buttons` 的 Home/Back/Forward/Pan/Zoom 換成 ⌂ ← → ✥ ⌕ 字形，刪掉 `_image_file`
  讓 matplotlib 換 DPI 時不再換回圖示）；深色模式不用再墊淺色底。
- 第 11 項：新的 `lta/gui/monoicons.py`（換 `tkinter.Misc._options`：建元件、configure、選單 add 的 text / label 經過 `mono()`；
  MAP 常用 emoji → 單色字形，其他 emoji 拿掉）；`main()` 照設定 `mono_icons` 裝（沒設定 → 平常開、自我測試關）；
  guide `_find_text`、`_count_click` 比對也過 mono()。清單的 textvariable（狀態列訊息）、Treeview 標題不會換（不經過 _options）。
- 第 12 項：theme `PLOT_DARK` / `PLOT_LIGHT`、`apply_mpl_style` 在 DARK 時用深色 rc；新的 `lta/gui/darkfig.py`
  `light_export(fig)`（存圖、筆記、簡報籃暫時換白底、深色字，離開時換回）；`toggle_dark()`（theme_base ↔ 夜藍，記住原本的 theme_base_light，rebuild）。
- 第 13 項：style `STYLE_PRESETS`（字、lw、export）、`CYCLES`（Okabe–Ito）、`_line_widths`（lw > 0 改有名字的資料線，原本的記在 `_lta_lw0`）、
  EXPORT_PRESETS 加簡報 16:9；app `apply_style_preset`、`set_color_cycle`；樣式列最前面兩個下拉選單。
- 第 25 項：`undock_figure()`（右邊整塊 `pw.forget` → `wm manage`，WM_DELETE_WINDOW → `wm forget` + add_pane 放回；Tk 不支援 → 圖的快照視窗）。
- 第 39 項：theme `PLOT_FONT_SAME`（設定 plot_font_same，預設 True）：中文字型放第一個、DejaVu Sans 備援；mathtext.fontset = stixsans。

測試：`check_v283_look`（mono、深色存白底再換回、簡報線寬、Okabe–Ito）；GUI lap「v2.83.0：…」（樣式組、配色、側欄 place/pack、拖出再放回、工具列字形、mono 裝上）。

## v2.82.0（2026-12-18 20:00–）— 45 項改進第 3 批：整合

一起推的：yeep-core 1.10.0（新的 `pptx.py`，從 Magic Tool 的 fab/pptx_writer.py 搬過去）、Magic Tool v0.69.0（轉接 + 「▶ 在 LowTempAnalysis 打開」）。

- 第 32 項＋第二份清單「簡報籃」：新的 `lta/gui/basket_ui.py`（籃子在 user_dir/basket，`LTA_BASKET_DIR` 測試用；`add` 用 clean_legends 存 PNG、
  記標題 / run / 結果卡 / 改過的參數 / 備註；`export` 用 `lta/core/pptx.py`：封面 + 每頁一張圖、右邊表格）；Ctrl+B、⋯ 更多兩項、ACTIONS basket。
- 第 6 項：新的 `lta/gui/sample_ui.py`（`overview(app)` 給介面和測試；「📤 在 Magic Tool 打開」用原本的 send_sample_to_magictool）。
- 第 29 項＋第二份清單「製程資料」：新的 `lta/core/fabinfo.py`（從 .db 往上三層找 `<資料夾>.json`，schema 1 的 steps；`stack`、`afm_hbn`、
  `metals`、`top_hbn_nm`、`summary`、`gate_suggestion`）；app `fab_record`（依資料庫記住）、清單下面那一行「🧪 …」、閘極換算「⇩ 帶入」。
  沒做 W/L：Magic Tool 的紀錄沒有通道寬長（霍爾的 W/L 還是自己填）。
- 第 5 項：`telegram.send_photo`（標準函式庫 multipart）、`deliver_photo`（離線 / 傳圖失敗 → 文字）；`_thumb_png_bytes(size=)`；設定 `notify_photo`。
- 第 30 項：`fridgelog.cooldowns(root, ch="2")`（每天 4K 板最低 < 10 K 算冷，前一天熱或隔 > 3 天 → 新的一次；快取）、`cooldown_of`；
  清單欄「cd」（有 log 才出現）、排序、清單下面那一行「❄ 第 N 次降溫」；背景算完重排清單。
- 第 7 項：Yeep Hub 卡片的 items 多「今天」（`_bump_today`：每次畫圖 plots、存圖 / 加簡報籃 saves；這個資料庫今天開始的 run）。
  真的時間軸要改 Yeep Hub 的卡片（hubstatus 格式沒有 timeline），這版先用一列摘要，之後要的話改 Yeep Hub。
- 第 28 項：本來就有（`run_eta`，圖左下角、Yeep Hub 卡片）。

測試：`check_v282_integration`（製程紀錄、兩次降溫、send_photo 的 multipart（假的 opener）、簡報籃 → 2 頁 pptx）；
GUI lap「v2.82.0：簡報籃、樣品總覽、今天」；Telegram 那段測試多 mock `send_photo`，確認量完的 run 附 PNG。

## v2.81.0（2026-12-18 19:20–）— 45 項改進第 2 批：分析

照使用者 18:40「可以直接整合相似功能」：SdH 併進「FFT 頻譜」（橫軸換成 1/B）、SQUID 面積併進 FFT（橫軸是磁場時）、
Shapiro 併進「直方圖」（填微波頻率）、2D 背景扣平面併進資料處理的「減平均」、掃描速度檢查併進資料體檢；
第二份清單的「過剩電流 I_exc、I_c·R_N」「降溫曲線 T_c / RRR（升降溫遲滯）」也在這一版做。

- 新的 `lta/core/physics.py`：常數、`linfit`（值 ± 誤差、殘差）、`fmt_pm`（很大很小寫成 (a ± b)×10ⁿ）、`residual_inset`（擬合殘差小圖，
  `ax.lta_inset = True`，`_label_axes` 和 panels 都不算它）、霍爾 / SdH / ν、`btk_excess`（BTK T=0 數值積分，Z=0 = 4/3）、
  `excess_ratio`（SNS = 2 × NS，OTBK）、`z_from_excess`（二分法）、`tc_levels`（R_N = 轉變最陡處往上 dR/dT 掉到 5 %）。
- 新的 1D：`hall.py`（群組「霍爾 × 量子振盪」order 300；反對稱化 `antisym`）、`excess.py`（order 109）、`tc_rrr.py`（order 110，
  `rt_of` 找單位 K 的那一欄、`split_dir` 平滑後依 dT 分升降溫）、`sweep_compare.py`（看資料 order 38，`hysteresis`）。
- 新的 2D：`landau_fan.py`（閘極 order 230，`requires` 一軸 V 一軸 T；ν 線用 `gatecal.density`）。
- `spectrum.py`：FFT 補零 4 倍 + 拋物線內插（SdH 測試 20 T 誤差 < 3 %）；`_inv_b`；ΔB → Φ₀/ΔB；直方圖 Shapiro 線。
- `pipeline.py`：SUBMEAN 加「整張扣平面」（`sub_plane`；`_is_col` 也認「整張」）；1D 是減直線。
- `analysis2d/_common.py`：`color_limits` 自動範圍回傳 `AutoLim`；`add_map` → `centered()`：雙色色盤 + 有正有負 → ±max。
- 新的 `lta/core/health.py` + app：`run_health(r)`（meta：點數 < 10、沒有結束時間（最新的一筆不算）、有 lock-in 通道且每點 < 3τ；
  data：空的點 > 10 %、1D 跳點 > 2 %、2D 最後一列不完整、phase 中位數偏 > 15°）；背景預讀 `_health_from`（讀 snapshot 的 time_constant）；
  清單「量測」欄 + 「 △」、`_update_range_cells` 補上、列的提示寫原因；設定 `health_marks`。
- 第 10 項擬合統一：新的擬合都用 `PH.linfit` / `fmt_pm` / `residual_inset`；舊的擬合只先補了「電阻 R（直線擬合）」的殘差，其他的還沒（之後慢慢換）。

測試：`check_v281_physics`（BTK 4/3、Z 反推、霍爾 n 和 μ、SdH n、I_exc、T_c 和升降溫差、遲滯範圍、扣平面、色階、體檢）；GUI lap「v2.81.0：資料體檢 △」。

## v2.80.0（2026-12-18 18:36–）— 45 項改進第 1 批：參數區和清單

使用者 18:36：「看起來不錯 全部都做 不過記得軟體盡量輕一點」（45 項建議，分 5 批：v2.80–v2.84；18:40 的第二份清單排在 v2.85.0）。
18:40 使用者：「你也可以直接整合相似功能」→ 第 4 項（參數區彈出成獨立視窗）和第二份清單的「資料／參數切換」合成一個「⇱ 放大」。

- 第 1 項 參數分區：本來就有（常用 6 個 + 進階設定、小標題可收起）。補：小標題寫「改過 N」；進階設定 ≥ 12 項（`SEC_FOLD_MIN`）時，
  只在進階設定裡的小標題那幾區預設收起（`_sec_default_closed`，自己點過就照 `sec_closed` 存的；自我測試中不做）。
- 第 2 項：`changed_keys()`、`_refresh_dots()`（參數列 column 2 一個 ●，`param_frame._lta_dots`）、`reset_param(key)`（走 set_params，Ctrl+Z 可復原）、
  `set_only_changed()`（併進 `_apply_param_filter`：篩選字和只看改過的可以同時用）。「● 改過 N 項」點一下 = 只看改過的。
- 第 4 項 + 第二份「欄寬自動」「資料／參數切換」：`auto_width()`（root `<Configure>` 0.4 s 防抖；圖 < 視窗一半 → 左欄縮成圖示（`_auto_rail`，
  自己按的不動）→ 中欄縮到至少 380；變寬展開回來；設定 `auto_width`）；`mid_focus("list"/"params"/None)`（Paned minsize 暫時降到 34 px；
  `_save_sash` 存放大之前的位置）。沒做 `wm manage` 的獨立視窗：Tk 搬元件到別的視窗不穩，用放大代替。
- 第 21 項：⭐ 釘選、🕘 最近用過本來就有；加「★ 常用」（`feat_frequent()`：`usage` 的 feature: 次數 ≥ 5 的前 3 個；設定 `feat_frequent`）。
- 第 22 項：新的 `lta/core/numparse.py`（1n、1 nA、2.5k、500μ、−3、4K = 4；名稱有「（μA）」就換成 μA）；`P.parse` 先試 float，不行才用它；
  數字欄 `<KeyRelease>` → `_num_hint` 在狀態列寫「= 0.001」。
- 第 23 項：清單多「dur」（量了多久，`RunInfo.duration_s`）、「tags」兩欄，放在 columns 最後面（values 的順序不變），預設不顯示；
  欄位標題右鍵 `tree_cols_menu()`、`set_tree_col()`（`tree_cols_off`）；拖過的欄寬 `tree_widths`（`_autofit_columns` 跳過）；排序 `tree_sort`。
- 第 24、27 項：本來就有（點狀態列看最近 80 則、狀態列「設定紀錄」）；「↶ 復原」按右鍵 = 設定紀錄。
- 第 26 項：新的 `lta/core/cardtable.py`（to_tsv 數值 / 誤差 / 單位分三欄、to_latex、to_markdown）；結果卡後面「⧉ 表格」→ `cards_menu()` / `copy_cards(fmt)`。

測試：`check_v280_parse`；GUI lap「v2.80.0：只看改過的…」。

## v2.79.0（2026-12-18 16:09–）— 圖例隱藏修好、存圖也藏、⧉ 複製不擋圖例

使用者傳影片（描出 Ic 邊界，右邊「擷取出來的 Ic(B)」）：「有些隱藏功能沒有作用並且隱藏後要存圖，記得存的圖也要隱藏該曲線，還有其他問題，優化一下」。
從影片看到的問題和原因：

- **點「Ic+」「|Ic−|」只有圖例變淡，線上的點還在**：`ic_edges` 把實心 / 空心的點畫成另外兩條沒有名字的線（`_childN`），
  `_apply_hidden` 只藏有名字的 → 點留著，看起來像沒藏。
  → 新的 `lta/gui/legendhide.py`：`owner_label(ax, art)` 沒有名字、在資料座標、顏色（線色 / 點的邊色、填色）和前面某條有名字的線一樣、
  X 範圍在那條線裡面 → 算那條線的（快取在 `art._lta_auto_owner`）。參考線（axhline，不是 transData）、別的顏色（紅色 ×）不跟。
  只看 Line2D、PathCollection、PolyCollection（誤差帶），色圖（QuadMesh、`lta_grid`）不看。
- **「|Ic−| 包絡」點了也藏不掉**：舊 matplotlib（< 3.6）`mathsafe.fix_glyphs` 把圖例文字的「−」換成「-」，存進隱藏清單的是「|Ic-| 包絡」，
  和線的名字「|Ic−| 包絡」對不到。→ `fix_glyphs` 換字前記 `t.lta_orig`；比對一律用 `legendhide.label_key`（「−」「-」、下標數字當成一樣），
  `toggle()` 會把同名的舊寫法一起拿掉（以前存的「|Ic-| 包絡」點一下就能顯示回來）。
- **存圖要不要有藏起來的**：本來就看 `get_visible()`（PNG / PDF / SVG / HTML 都不會畫），但圖例會留著變淡的那一項、點也還在。
  → `legendhide.clean_legends(fig)`：暫時換成只有看得到的項目的圖例（位置、字體大小、欄數、外框照舊；全部藏起來 → 沒有圖例），
  離開時 `ax.legend_` 換回原本的。`_export_figure`（存圖、複製圖、存圖視窗預覽）和 `add_note` 的附圖都包在裡面。
- **⧉ 複製 / ⓘ 擋住右上角圖例的第一項**（影片裡「Ic+」被蓋住、要點旁邊）：`_axcopy_spot()` 依序試 圖框上緣外右邊 → 圖框裡右上 → 左上 → 上緣外左邊，
  避開圖例和小標題的範圍。
- **多張圖摺起一張時，圖例的子圖編號會跑掉**：`_label_axes()` 只算看得到的子圖，摺起一張時點掉的項目存成別的編號，打開後套到別張圖。
  → 摺起來的子圖（`_lta_folded`）也算編號；標題 / 軸標籤 / 圖例的點擊判斷跳過看不到的子圖。
- 描出 Ic 邊界的色圖：圖例 4 項以上排兩欄（影片裡上下排的時候色圖很矮，6 項的圖例蓋掉左半邊）。

測試：`check_legend_hide`（不開視窗：點跟著藏、「−」「-」、clean_legends 換回）；GUI lap「v2.79.0：圖例隱藏…」：
`_toggle_legend_item` 後同色的點藏起來、`_save_with` 時圖例沒有那一項、存完換回、⧉ 複製的位置不碰到右上角的圖例。

還沒做：圖例「全部顯示」只在右鍵選單裡；藏起來的項目在存圖視窗沒有另外提示。

## v2.78.0（2026-12-18 13:45–）— 簡單／完整模式、歷史圖存檔＋筆記、範本程式碼、樣品標籤共用、HTML 下載 CSV

使用者 13:45 貼回改進清單的五項（第五項的 Magic Tool 部分在 Magic Tool v0.68.0 做）。

- 🔰 簡單 / 🧰 完整（`app.py`）：`gui_settings["ui_mode"]`；`_default_ui_mode`（設定是空的 → 簡單；原本在用 → 完整；自我測試 → 完整）；
  `ui_simple`、`set_ui_mode`、`_apply_ui_mode`；標題列 `_mode_btn`；`SIMPLE_MORE`（pipe、clim、submean、erase、cut、focus 收進「⋯ 更多」）、
  圖的設定三顆（`_row_btns`）在 `_apply_overflow` 收起、`_more_items` 加回；`_relayout_head` 簡單模式不放 aux_bar；
  `_adv_open` / `_toggle_adv`：簡單模式進階設定先收起，點一下這次打開（`_adv_session`）。ACTIONS「🔰 簡單 / 🧰 完整模式」（uimode）。
- 🗂 歷史圖（`gui/history_ui.py`）：`file_for`（樣品資料夾 01 Figure\gui\fig_history_<db>.json.gz）、`_jsonable` / `_from_json`（線存 float32、
  每條 SAVE_PTS=1500 點、參數只存 json 得下的）、`load_file`、`save_now`、`schedule_save`（畫完 3 秒、背景執行緒）；`_entries` 第一次用到那個資料庫時讀檔。
  `to_note`：從記下的線重畫一張圖 → notes\、`app.add_note(...)` 再補 image。視窗多「📝 存成筆記」。
- 📊 範本程式碼：`api.run_template`（一筆一筆 `plot`、收結果卡、一筆錯不影響其他筆）；`core/codegen.template_snippet`；
  `summary_ui.code_text` / `show_code`（視窗共用 `codegen_ui.show_code`）。
- 🏷 樣品標籤共用：yeep-core 1.9.0 `sampletags`（vendor 進 `lta/core`，`--modules` 加 sampletags；`docs/shared-code.md` 加一列，兩個 repo 一樣）；
  `App.sample_tags` / `set_sample_tags`（Ctrl+Z："__stags__"）；`tag_dialog` 多「樣品 X 的標籤」；`#標籤` 篩選時樣品的標籤也算；清單下面那一行寫。
- 🌐 HTML（`core/htmlfig.py`）：`#tools` 每張子圖一顆「⬇ 下載 CSV」（`csvOf`：線 = 線名稱、x、y；色圖 = x、y、z；前面加 BOM，Excel 不會亂碼）；MAX_LINE 6000 → 20000。
- selftest：`check_v278_tools`（不開視窗）；GUI 段「v2.78.0：簡單模式、歷史圖存檔＋筆記、範本程式碼、樣品標籤」。

## v2.77.0（2026-12-18 11:41–）— 學市面上的量測／分析軟體（一開始做在 v2.76.0 裡，推之前使用者收了 v2.76.0 → 改成 v2.77.0）

使用者 11:39「比較一下現在市面上有的量測平台…我的軟體可以再怎麼調整」→ 我比了 plottr、arbok-inspector、pyplotter、Labber、
LabOne、MeasureLINK、Origin，提了八項；11:41 把八項全部貼回來（= 全部做）。

1. 📜 複製成 Python 程式碼（LabOne）：新 `lta/api.py`（不碰 tkinter：`plot`、`data`、`Session`（讀樣品資料夾的 per_run 設定 + 使用者的
   gui_settings，和 `App._apply_gate_roles` / `_apply_current_unit` 一樣套到全域；`applied()` 畫完還原）、`describe_view` / `finish`
   （範圍、軸名稱、log））；`core/codegen.py`（`changed_params` 只寫改過的參數、`snippet` 產生程式）；`gui/codegen_ui.py`（收集狀態、視窗、存 .py）。
2. 🗂 歷史圖（LabOne History）：`gui/history_ui.py`；`App._show` 畫完 `record()`（記線的資料、每條最多 4000 點，同一張圖重畫只更新那一筆；
   最多 40 筆，⭐ 的不擠掉）；視窗勾選疊圖（每一筆一種線型）、改名、↺ `restore()`。`pin_figure` 也把最新的那筆 ⭐。
3. 📊 分析範本（Origin）：`core/summary.py`（結果卡的字 → 數字、SI、CSV、HTML 報告）、`gui/summary_ui.py`（範本存在 gui_settings["templates"]；
   一筆一筆在主執行緒畫（`after` 之間讓介面喘口氣）；「同一組的所有溫度」用 `same_group_runs`；自動更新每 5 秒看 `stale()`）。
4. 🏷 標籤（Labber）：`App.run_tags`（per_run 的 "__tags__"）、`set_run_tags`（Ctrl+Z："__tags__"）、`add_tags`、`tag_dialog`、`tag_prefix`
   （清單描述前面）；`_visible_runs` 的 `#標籤` / `-#標籤`；`runfilter.token_problem` 不把 # 當成寫錯的條件。
5. 大資料庫（arbok-inspector）：📅 `date_menu` / `set_date_filter`（今天、最近 N 天、某一天）；`BIG_DB = 1000` 筆以上一開只列最近 7 天；
   `_preload_order`（看得到的、新的先讀；大資料庫只讀看得到的）；新 `core/rangecache.py`（算好的範圍照 GUID＋點數記在使用者資料夾
   range_cache\；自我測試不寫，除非給 LTA_RANGE_CACHE_DIR）。沒有做「清單照日期分組成樹狀」：清單的程式和測試有 30 幾處把每一列當成 run，風險太大。
6. 🌡 冷凍機 log（pyplotter、MeasureLINK）：`core/fridgelog.py`（BlueFors：每天一個 yy-mm-dd 資料夾，CHn T/R、maxigauge、Flowmeter）、
   `gui/fridge_ui.py`；設定 gui_settings["fridge_log"]（folder、main、names）；`App.fridge_text` 接到清單下面那一行。
7. 🌐 互動 HTML（arbok-inspector 的 Plotly）：`core/htmlfig.py`（自己的 canvas JS，不用網路：縮放、框選、平移、看數值、色圖 Z、圖例開關）；
   存圖多一個 HTML、`App.save_html` / `save_html_dialog`。
8. FFT／直方圖：`analysis1d/spectrum.py`（「FFT 頻譜（找週期、雜訊頻率）」「直方圖（數值分布、雜訊 σ、跳點）」）、`analysis2d/spectrum2d.py`
   （「FFT／直方圖（色圖…）」）。做成功能而不是資料處理的一步：FFT 換掉了 X 軸，其他功能接在後面沒有意義。
- 入口：⋯ 更多（範本、程式碼、HTML、冷凍機、歷史圖）、清單右鍵（標籤、範本、冷凍機）、Ctrl+K（helptext.ACTIONS 都加了，action_map 也是）。
- selftest：`check_api_codegen`、`check_v276_tools`（不開視窗）；GUI 段「v2.76.0：Python 程式碼、歷史圖、範本總表、標籤、📅、冷凍機、HTML」。

## v2.76.0（2026-12-18 10:52–）— 乾淨的介面：白色標題列、按鈕收進「⋯ 更多」、標題列的「🔍 找功能」

使用者 10:49（截圖，圖上方六、七列按鈕和設定）：「功能越來越多，按鈕介面開始有點太複雜…一般人也要能一目瞭然」；
我提了六點建議後 10:52：「功能放在哪，使用者也要能知道，通過搜尋關鍵字的方式等等。開始吧；要注意美觀，讓整體介面輕一點、乾淨一些，配色也可以好看一點」。

- 配色（`gui/colors.py`、`gui/theme.py`）：新預設 `THEME_PRESETS["清爽（預設）"]`（白色標題列、底色 `#f4f6fb`、框線淡一點 `mix(bg, #94a3b8, 0.22)`）；
  以前的預設改名「藍紫（深色標題）」，舊設定的「藍紫（預設）」經 `PRESET_ALIASES` 對到新的預設；`_header_shades`：亮的標題列 → 深色字、淡灰按鈕，
  `T.header_is_light()` → `Header.TButton` 滑過去是淡主色底（不是整塊深藍）、標題列下面一條 1px 線（`app._header_line`）。
- 標題列 `_build_find_box`：「🔍 找功能、設定…（Ctrl+K）」（看起來是搜尋框，點進去或打字 → `CommandPalette(app, query=…)`，打的字帶過去）；
  `CommandPalette` 多了 `query`。
- 圖上方那排按鈕（`app.py`）：`ICON_ORDER`／`ICON_ONLY`（色階、切線只在 2D；橡皮擦只在 1D）／`ICON_MORE`（標籤、釘選、筆記一律在「⋯ 更多」）／`OVERFLOW`（窄螢幕再收）；
  `icon_shown`、`icon_where`（bar／more／1D／2D）、`_icon_anchor`；`_apply_overflow` 照固定順序重排（建好時、`_apply_accent` 換 1D／2D 時）；
  「⋯ 更多」一直在（`_more_items` 跟著收起來的按鈕變）。
- 找功能指位置（`guide.point_action`）：找到的按鈕收在「⋯ 更多」→ 閃「⋯ 更多」、狀態列「在：圖上方那一排按鈕 › ⋯ 更多 ›「…」」；只有 2D／1D 有 → 說要切過去、閃 1D／2D 切換。
  `helptext.ACTIONS`：新「🔍 找功能」「⋯ 更多」，釘選、筆記的位置改成「⋯ 更多 → …」；`action_map` 加 `palette`、`more`。
- 樣式三列：`_rows_exclusive` 預設 True（一次開一列）、`style_rows_open` 預設全收；說明卡「怎麼用」預設收起；
  `_migrate_clean_ui`（`gui_settings["ui_clean_v276"]`）第一次開把以前記住的展開狀態清掉一次。
- 「一鍵：」那一列：第一個 `SmallAccent`、其他 `Small`（以前整排大的主色按鈕）。
- 試過把「輔助」參數移到進階設定（圖上方已經有「＋」），但會把「對準磁場中心 B₀」那一區拆散（selftest 同一類放一起），沒做。
- selftest GUI 段「乾淨的介面：按鈕收進「⋯ 更多」、找功能」。
- 還沒做：簡單／完整模式、Magic Tool 也照這套整理。

## v2.75.1（2026-12-17 18:56–）— d²V/dI² 的疊圖平移、清單完整的實驗描述

使用者 18:56 錄影：「shift 的功能好像沒有作用；另外實驗描述那邊好像因為排版問題不能看到完整資訊」。

- `lockin_d2.py`：通用設定的 `offset`（和 `item_offset`）改成移下面的 d²V/dI²（v2.75.0 是移上面的 dV/dI，使用者把上面關掉後就像沒作用）；
  上面的 dV/dI 照 `_step` 自動等距；`_lta_offset_ax` 改標在 d²V/dI² 那張（⇕ 自動、✎ 逐條照它算）。
- `app.py`：清單下面 `desc_line`（完整的實驗描述，`_show_desc`：滑鼠指的那筆 / 選的第一筆，自己換行，點一下複製 `_copy_desc_line`）；
  `_fit_tree_columns`：描述欄至少要 `_desc_need()`（最長的描述的字寬，最多清單寬的 55 %），不夠先收「時間」「I 範圍」「點數」；`_fill_tree` 之後重算。
- selftest：`check_lockin_d2` 平移照下面、上面跟著、逐條；GUI 段 desc_line。

## v2.75.0（2026-12-17 18:30–）— lock-in dV/dI 再對 I 微分（d²V/dI²、log）

使用者 18:30（lock-in 三張疊圖截圖，圈出 ±500 nA 附近的小凸起）：「增加一個新功能，對 lock-in 的 y 軸對 I 作微分，我想看某些特定的跳點是否真實存在，
並且微分後也可以開 log 讓跳點更明顯」。

- 新 `lta/analysis1d/lockin_d2.py`：`NAME = "lock-in dV/dI 再對 I 微分（d²V/dI²）"`（看資料，order 35.5，requires 和 lock-in 三張一樣）；
  lock-in 的 R = `lockin3._col(ac) ÷ amp_of`（同一個 I_ac 順序、`iac_all` / `iac_run`）、橡皮擦拿掉的點 NaN；`d2_legs`（去程 / 回程分開 `compute_derivative`）；
  `auto_window`（每段點數 1 %、≥ 11、單數；參數 window 0 = 自動）；`YS`（d²V/dI² / log₁₀|d²V/dI²|，`_logabs`）；單位 = dV/dI 的單位 ÷ I 的單位（例如 kΩ/nA）；
  `show_top`（上面畫 dV/dI，sharex，`add_erasable` + `mark_removed`，`_lta_offset_ax`）；通用設定 `offset` 不是 0 時下面那張照 2–98 % 範圍自動等距（`_step`）；匯出 `d2VdI2`。
- `flow.MERGES`：新卡片「lock-in」= lock-in 三張｜再微分 d²V/dI²；helptext.FEATURES 說明卡。
- selftest `check_lockin_d2`（合成 ±500 nA 小台階 → d²V/dI² 最大的尖峰在 ±500 nA；log、只畫下面、疊圖平移、橡皮擦）。

## v2.74.0（2026-12-17 17:37–）— 2D 的「＋ 輔助」、輔助記住常開的、疊圖分界可以拖、二次微分疊圖

使用者 17:37 把上一輪「可以改進的」五項貼回來（第 2 項 Magic Tool 的「輔助」列由我決定：這一版先做 LowTempAnalysis，Magic Tool 另外一版）。

- 2D 輔助（新 key，預設關，`aux=True, shared=True`）：`color_map.py` `aux_b0line`（原 origin_line：B₀ 虛線、只掃一邊時建議的 B₀）、
  `cuts.py` `aux_detect`（原 detect：transition point / bulk）、`cnp_line.py` `aux_cross`（原 cross：十字線）；helptext.PARAM_HELP 的 key 一起改。
- 輔助記住常開的：所有 aux 參數 `shared=True`（同一個 key 的功能一起變，`_sync_shared`）；`gui_settings["aux_on"]`（`_on_param_change` 寫；
  `_aux_default(prm)`：建立參數變數 `_param_var`、換資料庫 `_apply_saved_params` 時沒有存過的值就用它）→ 換功能、換資料庫都帶上。
- 疊圖分界：`_common.split_of / split_y / SPLIT_RANGE`、參數 `tw_split`（0.2–0.8，預設 0.52；曲線佔 0.90 − 微分）；`place_twin` 在右軸畫一條
  `lta_split` 的虛線 + 「⇕ 拖曳」（`lta_split_label`）；`gui/interact.SplitTool`（滑到線上游標變上下箭頭、按住拖、放開 `set_params({"tw_split"})`；
  橡皮擦開著時不搶）；`_attach_tools` 接上；`_export_figure` 存圖時把這兩個藏起來（和量測中的線一樣）。
- `curve_and_derivative.py`：`NAME_OV2 = "曲線 + 二次微分 疊圖"`（自己的 store，`d_order` 預設二次）；`flow.MERGES`「IV 曲線」加「二次微分 疊圖」；helptext 說明卡。
- selftest：`check_twin_smooth` 加分界位置 / 高度、二次微分卡片、所有 aux 預設關且共用；GUI 段加「換功能帶上標 MAR」「拖分界 → tw_split」「關掉也跟著」。
- 使用者 17:55（錄影：通用設定的電流單位、磁場單位）「增加平常常用的選項，例如電壓」：`measurement.VOLT_CHOICES`、`VOLT_MAX_SHOWN`、
  `_volt_skip`（閘極名稱 `is_gate` 或換算後 > 1e5 → 照自動）；`si_scale(..., name=)`（`Axis.scaled`、`axis_scale`、2D `load_view` 帶軸名稱）；
  app：`gen_vars["vunit"]`、「電壓單位」下拉（電流單位後面）、`_on_volt_unit`、`gui_settings["volt_unit"]`、`_apply_current_unit` 寫 `UNIT_OVERRIDE["V"]`；
  helptext.ACTIONS「電壓單位」、guide action；selftest `check_volt_unit`、GUI 段換 μV / mV。
- 使用者 18:05（錄影：lock-in 三張拿掉左邊一排點後紅 × 還在）「那些叉叉為何還存在，套用後可以隱藏嗎」：`_common.mark_removed`（紅 × 標 `lta_spike_mark`，
  可見與否照 `SHOW_SPIKE_MARKS["on"]`）取代 `ax.plot(**SPIKE_X)`（曲線、微分、lock-in 三張）；app `_sync_spike_marks`（`toggle_eraser` 時對一次、
  重畫時由 mark_removed 照目前的開關）；存圖時一律藏起來。GUI 測試：開著看得到、關掉 / 重畫後藏著。
- Magic Tool 的「輔助：」列另外做在 Magic Tool v0.67.0。

## v2.73.0 追加（2026-12-17 17:12–）— ＋ 輔助（預設只看原始的圖）、疊圖：原始的微分整條＋曲線放下面、跳躍不畫平的

使用者 17:12「原始的 IV 圖斜率變化處應該是相對垂直的，不要因為要貼合微分圖就做出平坦點（附範例圖）；疊圖仍要看到整張微分圖，你現在的做法壓縮或縮減到原始資料了」、
17:15「找 delta 或其他輔助分析功能可以都改成有功能按鈕讓我手動外加嗎，有時候我單純只想看原始圖（IV、一次微分、二次微分）」、
17:18（附 v2.70 的疊圖）「這張圖就不錯顯示出所有原始數據，只需要把 IV 往下移」。v2.73.0 還沒收 → 包進同一版。

- `lta/core/registry.py`：`P.aux`（輔助：預設關，圖上方「＋ 輔助」一顆一顆開）。
- 輔助參數（新 key，舊的存檔值不帶過來 = 預設關）：`derivative.py` `aux_mar`（原 mar_show）、`aux_dips`（原 dips）、`vs_T`（aux=True）；
  `_mar_setup`：`aux_mar` / `aux_dips` 都沒開、橫軸也不是 eV/Δ → 回傳 None（不自動找 Δ、沒有 Δ(0) 卡片）；
  `lockin3.py` `aux_k2`（原 compare；比例一定算、虛線開了才畫）、`aux_phase`（灰色；點數文字一定寫，`phase_tol` 只是門檻）、`aux_formula`（原 show_formula）；
  `curve.py` `hyst`（aux=True）。
- `lta/gui/app.py`：`aux_bar`（`_head_extra` 裡、一鍵列下面；收成一行時也顯示）、`aux_params()`、`toggle_aux(key)`（`set_params`，Ctrl+Z）、`_show_aux()`（每次畫完）；
  helptext.ACTIONS「＋ 輔助」（cards 區）、guide action `aux`、MAR 功能說明改成先按「＋ 標 MAR 位置」。
- `_common.py`：`TW_SMOOTH` 改成「不平滑（預設）/ 原始的 + 平滑的 / 只畫平滑的」、key `tw_smooth_mode`（`want_smooth` 只看使用者選的，不再自動）；
  `tw_robust` → `tw_clip`（預設關：Y 範圍包含全部的點）；`tw_zero` → `tw_place`（`TW_PLACE`：預設「曲線放下面、微分放上面」`place_twin`：
  微分佔上面 52 %、曲線佔下面 38 %，中間空 3 %，兩邊都照全部的資料；「0 對齊」「各自滿版」）；`align_zero` 有一邊的資料全部同號就不對齊（不擠成一半）；
  `jump_gaps` 改成和附近 15 點的點距中位數比（8 倍、且 ≥ 0.5 % 範圍、≥ 2 × 全部的中位數）：雜訊 3 μV 時 30 μV 的跳躍也抓得到，斜率改變不會被當成跳躍。
- `derivative.py`：原始的微分不再在跳躍處斷開（跳躍那一點的大 dV/dI 是原始資料）；`derivative_legs(split_jumps=)` 只有平滑的才照跳躍切段；
  `_plot_iv` 斷開、不畫點線；`JUMP_NOTE` 說明「原本的 V 對 I 圖在那裡是垂直的一段」。`lockin3` 橫軸 V 時也不斷開（原始的照畫）。
- selftest：`check_twin_smooth` 重寫（預設不平滑、不切、整條在範圍內、微分在上半曲線在下半；兩種平滑；0 對齊）；MAR / lock-in / BCS 的檢查打開對應的 aux；
  GUI 段：dV/dI 對 V 的輔助預設關、沒有 Δ(0) 卡片、toggle_aux、Ctrl+Z。
- 還沒做：Magic Tool、2D 色圖的輔助（建議 B₀ 線、描邊…）還沒改成「＋ 輔助」。

## v2.73.0（2026-12-17 16:59–）— ⌫ 橡皮擦：先選、按 Enter 或再按一次橡皮擦才套用

使用者 16:59 錄影（lock-in 三張、橡皮擦框選左邊 I = −0.7 μA 那一排，一放開就拿掉了）：「選取後按 enter 套用?」。

- `lta/gui/interact.py` `EraserTool`：`pending = {(run_id, 通道): {第幾點}}`；`erase_at` / `erase_box` 只選（`_select`：還有沒選的 → 全選，全部都選了 → 取消選），
  回傳現在選了幾點；`_redraw` 畫紅圈（`MARK`）＋ 座標軸上方「已選 N 點：Enter 拿掉 / 放回、Esc 取消」＋ 狀態列；`apply`（Enter：`app.toggle_spikes`，
  選的全部都已經拿掉 → 放回）、`cancel`（Esc）；`on_key`（matplotlib key_press_event）；按下去時 canvas `focus_set`（收得到 Enter）；
  建立時寫 `app._eraser_tool`、`disconnect` 清掉。
- `lta/gui/app.py`：root 綁 `<Return>` `<KP_Enter>` `<Escape>` → `_eraser_key`（有選取、焦點不在輸入框 / 清單 / 圖本身時才處理，`break`）；
  `toggle_eraser` 關掉時**套用**沒套用的選取（使用者 17:02「或是再次按下橡皮擦時套用」）；說明文字、Tooltip、helptext、README、lock-in 三張的 hint 改成新的用法。
- selftest GUI 段：點一下只選（沒拿掉、圖上有「已選 1 點」）、再點一次取消、Esc 不改、Enter 套用、框選 → apply、放回也是選 → apply。

## v2.72.2（2026-12-17 16:39–）— lock-in 三張：虛線說明、疊圖平移接通用設定

使用者 16:39 截圖（run 87–93 lock-in 三張只畫 dV/dI）：「lock in 的虛線代表甚麼意思 要說明一下 然後疊圖也要能平移」。

- `lta/analysis1d/lockin3.py`：參數 `lk_offset`（Ω）換成 `offset`（Y 軸顯示單位，和 `curve.py` 一樣）＋ `ITEM_OFFSET`（逐筆）→ 通用設定那一列的
  「疊圖平移、⇕ 自動、✎ 逐條」都接上（`_general_map` 看 `offset`）；舊的 `lk_offset` 不搬（單位不同，原本預設 0）。
  K2 數值微分的虛線不進圖例（label 前面加 `_`），圖例改成每筆一條實線 + 一條說明「虛線 = 直流 K2 的 V–I 數值微分（核對 I_ac）」（一筆也畫）；
  圖例放在 dV/dI 那張；文字結果開頭寫實線 / 虛線是什麼；`compare` 參數名稱加「（虛線）」；dV/dI 座標軸標 `_lta_offset_ax`。
- `lta/gui/app.py`：`_curve_lines` 先找 `_lta_offset_ax` 的座標軸（「⇕ 自動」「✎ 逐條」照 dV/dI 那張算，不是第一張的 V–I）。
- selftest：`check_lockin3` 加圖例說明、通用平移、逐條平移。

## v2.72.0 → v2.72.1（2026-12-17 15:40–）— 疊圖：微分雜訊很大時畫平滑的（整條看得到）；電壓跳躍不畫成平的（v2.72.1）

使用者 15:40 截圖（run 89，9003 點、相鄰點差分）：「這樣疊圖看不到完整的圖形」——dV/dI 只剩一片 ±15 kΩ 的雜訊，
`robust_ylim` 照 0.5–99.5 % 切，上下都被切掉，看不出形狀。

- `lta/analysis1d/_common.py`：`TW_SMOOTH`（自動 / 平滑的 + 淡淡的原本的 / 不平滑）、參數 `tw_smooth`（加在 `TWIN_PARAMS`，兩張疊圖都有）；
  `deriv_noisy`、`smooth_window`（每段點數 / 60，11–401 單數）、`want_smooth`（微分方法已經是 SG 或選「不平滑」→ 不加）、
  `plot_smooth_over`（原本的變淡、不進圖例、`lta_raw_of_smooth`；平滑的 lw 1.5、`lta_smooth`）、`smooth_ylim`（Y 範圍照平滑的線；原本的超過 20 % 的點超出範圍
  且是「自動」→ 藏起來（`set_visible(False)`、gid nohover），不然左上角寫超出幾點）、`fit_ylim`、`clip_note`；`robust_ylim` 有切的時候也寫 `clip_note`。
- `curve_and_derivative.py`（曲線 + 微分 疊圖）、`derivative.py`（dV/dI 對 V + I–V 疊圖；÷ R_N 時平滑的也除）：疊圖時用上面這些；橡皮擦的點放在平滑的線上；
  `derivative.py` 的 per_ax 區塊重設線寬 / 透明度時跳過平滑的兩種線。文字結果、hint 說明畫的是平滑幾點。
- 使用者 15:58（run 90 截圖，圈出 I–V 在 V ≈ ±100 μV 的兩段平線）「這裡不會是平坦的？這樣會讓別人誤會」：電流偏壓下 V 在 Ic 跳過去，
  中間沒有量到的點，I 對 V 畫起來是一段水平線。`_common.jump_gaps`（相鄰兩點差 > max(25 × 一般點距, 2 % 範圍)）、`break_jumps`（插 NaN）、`JUMP_NOTE`；
  `_plot_iv`：實線斷開、每個跳躍用點線 `(0, (1, 2))` 連（gid nohover），回傳斷了幾處；`derivative_legs(with_other=True)`：每一段再照量到的 V（或 lock-in 的直流 V）
  的跳躍切開分別微分（平滑不會跨過跳躍變成假的尖峰）；`_plot` 橫軸是 V 時線也斷開；文字結果、hint 寫點線的意思；`lockin3` 橫軸是 V 時 dV/dI 也斷開。
- selftest：`check_twin_smooth`（兩張疊圖：平滑的整條在 Y 範圍內、原本的藏起來；兩條都畫時左上角寫超出幾點；不平滑；不吵的資料不加）。

## v2.71.0 追加（2026-12-17 14:50–）— ⌫ 跳點記在那一筆資料上、橡皮擦、自動找跳點、✂ N、同一組的所有溫度、÷ R_N、隨溫度小圖 + BCS

使用者 14:49 / 14:50 選了第 8、9、1–6 項。v2.71.0 使用者還沒收，所以**包進同一版 v2.71.0**（同一份更新說明，收一次就好）。

- 新 `lta/core/spikes.py`：`SPIKES = {run_id: {量測值名稱: {第幾列}}}`（「第幾列」= 那個量測值在資料庫裡的第幾個點，和 `Dataset.curve` / `tables` 同順序）；
  `removed`、`count`、`key_of`（快取鍵）、`apply`（換成 NaN，回傳新陣列）、`toggle`、`to_store` / `from_store`、`find`（中位數濾波 + MAD；
  雜訊下限 = max(MAD, 點到點距離的中位數, 1‰)：斜坡上跳點旁邊的點只差半步，不會被當成跳點；台階保留）、`export_json` / `import_json`（照 GUID）。
- `lta/core/registry.py`：`Item.raw_curve()` → `_despike`（移除的點換 NaN）；沒有資料處理時 `_curve` 也走 `raw_curve`；`_shared` 的快取鍵加 `spikes.key_of`，
  拿掉 / 放回後處理過的資料自動重算。**所有用 `it.curve()` 的功能都自動拿掉**（微分的 `clean_sort` 本來就會丟 NaN）。
- `lta/analysis1d/_common.py`：`add_erasable(ax, rid, 通道, xs, ys, idx)`（存在 `ax._lta_erase`）、`erasable_of(fig)`、`SPIKE_X`（紅 ×）、
  `erasable_curve`（曲線類：原始點的位置；沒資料處理 → × 畫原本的位置，有 → 畫在線上；資料處理改了點數就不做）、
  `erasable_on_line`（微分類：原始第 i 點放在 x = 掃描值 / 直流 V、y = 同一段（去程 / 回程）的線在那裡的值）。
  接上：`curve.py`、`derivative.py`（dV/dI 對 I、對 V；對 V 用直流 V 或量到的 V）、`curve_and_derivative.py`（兩條都能擦）、`lockin3.py`。
- `lta/analysis1d/lockin3.py`：`_col(ds, name, despike=True)` 套用共用的跳點；dV/dI、直流 V（和 lock-in 同一列時）都交給橡皮擦；
  拿掉 `pick`（改成全域的橡皮擦）；v2.71 的參數 `lk_spikes` 還是會拿掉，結果下面「⇢ 搬到共用的跳點」一鍵搬過去；`find_spikes` 改呼叫 `spikes.find`。
- `lta/gui/interact.py`：`EraserTool`（點一下 = 最近的原始點，12 px 內；拖曳框選 = 框起點所在的座標軸；全部已移除 → 放回）；`PickTool` 在橡皮擦開著時讓開。
- `lta/gui/app.py`：圖上方「⌫ 橡皮擦」開關（`toggle_eraser`、游標變 X；右鍵選單 `_eraser_menu`：自動找、放回、匯出、讀回）；`_wrap_click` 在橡皮擦開著時不處理左鍵；
  `_attach_tools` 每次都接 `EraserTool`；`toggle_spikes(groups, on=None)`、`set_spikes_store`、`_after_spikes`（存檔、Ctrl+Z `("__spikes__", …)`、重填清單、重畫）、
  `clear_spikes`、`export_spikes` / `import_spikes`；per-db 設定存 `"__spikes__"`（開資料庫時 `spikes.clear()` 再讀）；清單模式欄加「✂N」（`_spike_mark`）；
  清單右鍵「🌡 選同一組的所有溫度」「🌡 同一組、只選某個溫度範圍…」（`same_group_runs`、`select_same_group`、`ask_same_group_range`；沒有同一組時灰掉）、
  「↺ 放回這幾筆移除的跳點」；結果檔 `_result_data` 帶 `spikes` → `results.build(..., spikes=)` 寫 `provenance.removed_points`。
- 新 `lta/gui/spikes_ui.py`：`SpikeFinder`（靈敏度 k、比較幾點 w、表格（套用 ✓ / run / T / 名稱 / 通道 / 找到 / 已移除）、紅圈預覽、◀ ▶ / 全部、✓ 套用）；
  找哪幾個通道 = 圖上交給橡皮擦的那幾條（沒有就每一筆的量測值）；每 250 ms 看圖有沒有重畫，重畫了就重畫紅圈。
- `lta/core/measurement.py`：`temp_group_key(名稱)`（拿掉 T_1.2K / T_300mK / T=0.05K）、`parse_t_range`（0.03-0.5、<0.5、>1、30mK~0.5K）。
- `lta/analysis1d/derivative.py`（第 8、9 項）：參數小標題「正規化、隨溫度」：`norm_rn`、`rn_frac`、`vs_T`；`r_n_of`、`ic_of`（粗估）、`fit_bcs`（scipy curve_fit）、
  `_vs_T_panels`（右邊三張：Ic(T)、R_N(T)、MAR V_n(T) + BCS；dV/dI 對 I 時第三張寫「dV/dI 對 V 才有」）；匯出 `vs_T`、`bcs_fit`，卡片「BCS Δ(0)」「BCS T_c」。
- `lta/core/results.py`：`build(..., spikes=None)`；`docs/data-format.md` 加 `provenance.removed_points` 和 `*_spikes.json` 格式。
- helptext.ACTIONS 四項（eraser、spikefind、spikes_io、samegroup）、guide 的 action_map；`docs/功能盤點.md` 重新產生。
- selftest：`check_norm_vs_T`（合成 Δ 0.2 meV、T_c 1 K → 擬合 0.2009 meV、1.002 K）、`check_spikes`（同一組、溫度範圍、find 不抓台階、
  曲線 / dV/dI 對 I／V / 曲線 + 微分都拿掉、交給橡皮擦、紅 ×、快取跟著變、匯出 / 讀回、結果檔）、`check_lockin3` 改成共用的跳點；
  GUI 段「⌫ 橡皮擦、自動找跳點、同一組的所有溫度」（點一下、清單 ✂1、紅 ×、Ctrl+Z、框選、匯出 / 讀回、存進設定、框選放回、同一組、溫度範圍、自動找視窗 ◀ ▶ / 全部）。
- 還沒做：2D 色圖的橡皮擦（跳點在色圖上是一整條掃描的某一點，之後做）；「資料處理」改了點數（例如重新取樣）的圖不能擦（會提示）。

## v2.67.0（2026-12-17）— 找功能：F1「🗺 功能地圖」、按鈕記「區域」、參數帶過去、功能盤點表（按鈕都沒搬）

使用者 23:59「整理一下 都做」後，00:09 改成「先做 F1 加強和功能地圖：馬上就比較好找，不用先搬任何按鈕；TIPS 只記了說明文字，
沒記在哪個畫面、哪一區：每項多一個「區域」欄位，以後盤點表和 F1 功能地圖都能自動產生，位置也會準確」，00:24「方便使用者找到想找的功能」。
所以這版**沒有搬按鈕、沒有改分組**。之前做到一半的「功能整理 A」（分組改「我想知道什麼」、共用找 Ic、下一步、⭐ 釘選 / 最近用過）
留在**本機分支 `wip/v2.67-organize`**（ed744c4，沒推），等使用者說要搬再接著做（要從新的 main 重新套）。

- `lta/helptext.py`：`REGIONS`（主視窗由上往下、由左往右 16 區的代碼和名稱）、`REGION_NAMES`、`PARAM_REGION`；
  **ACTIONS 每一項多第 5 欄「區域」**：「代碼: 細節」（例如 `"icons: 🎚 色階（或在色條上點兩下）"`）；
  `split_where`、`where_text`、`where_token`（細節裡要找的按鈕字）、`region_of(元件)`（往上找 `_lta_region`）、`param_where`
  （參數的區域不用寫：照 registry 的 `P.section`）。ACTIONS 多一項「🗺 功能地圖」（代碼 map）。
- `lta/gui/app.py`：主視窗的容器標 `_lta_region`（header、left、list、params、plotbar（▶ 繪圖那列和存圖大小那列）、icons、general（第三列）、
  figtitle、cards（_head_extra）、status、text）；`reveal_param(key)`：打開收起來的進階設定 / 小標題那一區、捲過去、閃一下（`_revealed_param` 給測試）。
- `lta/gui/guide.py`：`reveal_param(app, 功能, key)`；`action_map` 加 map；`_entries`（Ctrl+K）ACTIONS 的說明第一行「在：…」、搜尋比對區域的字、
  參數項目改成帶到那一格；HelpCenter：目錄第一項「🗺 功能地圖」（`_page_map`：每一區的 ACTIONS、③ 分析功能照分組、目前功能的參數照小標題，藍字帶過去；
  `map_regions` 給測試）、目錄最後列所有 ACTIONS（`_page_action`：在哪裡、做什麼、→ 打開）和參數（`_page_param`：哪些功能有、在哪一區）；
  功能說明頁的參數照小標題分區、點名稱帶過去；開頭頁、功能頁、📘 說明選單都有功能地圖的連結。
- `tools/inventory.py` → `docs/功能盤點.md`（自動產生；`--check`）。
- selftest：`check_where`（每個 ACTIONS 有區域、REGIONS 不重複、token、region_of、param_where、盤點表是最新的）；
  GUI 段「功能地圖、按鈕和參數在哪一區」：`_check_regions`（主視窗看得到的那幾區：找得到那個按鈕字，至少一個要在記的那一區，在別區找到就失敗）、
  開功能地圖頁、action / param 頁、進階設定裡的參數帶過去會自動打開、Ctrl+K 的「在：」。HelpCenter 目錄多一項 → 「和「…」有關」那一列改看 entries[2]。
- 雲端第一次（be86ae2）：Windows 3.9 的「干涉圖案：點一下排除」框選放回那一步沒過（v2.66.0 簽章後 main 的 Mac 也是同一個）：
  重畫後版面動了一點，第二次框選還用舊座標軸算的像素位置 → 有幾點沒框到、沒放回。改成用新的座標軸重算框的位置（只改測試）。

## v2.71.0（2026-12-17 14:11–14:30）— lock-in 三張加強、跳點橡皮擦、疊圖好讀、圖例隱藏 / 改名分開；接回第四批 12 項

使用者貼回 7 項（1 數值微分比對、2 相位亂跳標灰、3 lock-in 三張接 MAR、4 清單標沒有 I_ac、5 疊圖 0 對齊、6 疊圖每筆一張、7 接回第四批），
又說：lock-in 的 dV/dI 怎麼算要寫出來、可以改（檔名有時寫錯，不改原始檔、只改分析）；手動移除跳點（像拉曼的橡皮擦，不改原始 data）；
疊圖的 IV 看不清楚（怎麼放比較好讀）；圖例點兩下改名時那條線會先消失（隱藏、改名分開，例如右鍵改名）。
- `lta/analysis1d/lockin3.py`：`amp_of(it, p)`（逐筆 `iac_run` → `iac_all` →〰 每筆 → 自動）、文字「怎麼算」、圖上公式（`show_formula`）、
  「✎ 改 run N 的 I_ac…」（`edit_iac` → `set_item_value`）；`numeric_dvdi`（K2 數值微分虛線 + 比例 + 建議 I_ac）；`bad_phase` / `_spans`（灰色）；
  `lk_spikes`（`parse_spikes`，Result.pick 點一下 / 框選，紅 ×；`find_spikes` 自動、`_add_spikes`；↺ 放回）；MAR（`_mar_setup` / `_mar_marks`，只在橫軸 V）。
- `lta/core/pipeline.py`：`lockin_channels`、`missing_ac`（清單「〰?」用）；app：`run_no_iac`、清單、tooltip、右鍵選單、填完重畫清單。
- `lta/analysis1d/_common.py`：`TWIN_PARAMS`（tw_multi / tw_zero / tw_robust）、`twin_axes`、`align_zero`、`robust_ylim`、`style_twin`；
  `curve_and_derivative` / `derivative`（dV/dI 對 V 疊圖）用：曲線粗實線在上層、微分細、軸同色、每筆一張小圖。
- `lta/gui/app.py` 圖例：點一下延遲 `LEG_DBL_MS` 才隱藏（點兩下 = 改名，取消那一下）；右鍵 `_legend_menu`（改名 / 隱藏 / 全部顯示）。
- 第四批（`wip/v2.68-batch4` cherry-pick）：前處理步驟（pipeline bg 擴充、linearize、`DETAIL`、FeatureList 不列、pipeline_ui「↗ 詳細」、
  `add_pipeline_step`、ACTIONS step_bg / step_linearize）、合起來的卡片記住（merge_last）、步驟真的做完（Result.step_marks、`_mark_steps`）、
  組合匯出 / 匯入 + 結果檔 provenance.preset（`preset_info` 改成和存組合一樣比 saved_params）、★ 自動放上面 + no_auto_params（也加進參數區快取的 key）、
  文字結果複製一段、這是什麼點參數（howtos_for_param）、地圖只看常用、Ctrl+K 改成（parse_set / set_param_entries）、第一次提示（most_tuned：
  畫面順序可能是舊的 → 補上這個功能全部的參數）、每月整理（monthly_advice / apply_advice / undo_advice）。selftest check_batch4、check_lockin3、GUI 第四批。

## v2.70.0（2026-12-17 12:32）— 曲線和微分「疊圖」（雙 Y 軸）；dV/dI 對 V 也是一張有三個選項的卡片

使用者：「dV/dI vs V 以及 dV/dI vs I 與 1D 的 IV，除了有上下對照圖，也要有直接兩者疊圖」（附超導 I–V 和 dI/dV 疊在同一張、左右兩個 Y 軸的圖）、
「這種分類不錯」（IV 曲線卡片：曲線｜dV/dI 對 I｜上下對照）。
- `lta/analysis1d/curve_and_derivative.py`：`_cd(twin)`；新功能 `NAME_OV = "曲線 + 微分 疊圖"`（`store` = 上下對照，共用參數）：
  左軸微分（實線）、`twinx` 右軸曲線（虛線），一筆時曲線用 `contrast_color`；hint 說哪條是哪個軸。
- `lta/analysis1d/derivative.py`：`NAME_V_UD`、`NAME_V_OV`（`store=NAME_V`，MAR 設定共用），`_plot(iv_mode=)`：上下對照（上 I–V、下 dV/dI，sharex）
  或疊圖（右軸 I）；`_plot_iv`：I 對量到的 V（lock-in 用積分的 V；eV/Δ(T) 時每一筆除以自己的 Δ）。
- `lta/analysis1d/_common.py`：`contrast_color`（只有一筆、兩條線疊在一起時第二條的顏色）。
- `lta/core/flow.py`：IV 曲線卡片加「疊圖」；新卡片「dV/dI 對 V（MAR）」（dV/dI 對 V｜上下對照｜疊圖）。helptext 三個新功能的說明卡；selftest `check_dvdi_vs_v` 加這些。
- （同一版，使用者 12:47）「data 會有量 lock-in 的訊號所以會有三種圖；可以自動抓到 appl_current_AC 給多少的話直接帶入，不行的話檔名會提供，如 lockin_1e-9」
  （附 plottr：meas_voltage_K2、meas_voltage_Lockin1、meas_voltage_Lockin1_P）：
  - `lta/core/pipeline.py`：`ac_from_tag`（lockin_1e-9、lockin=0.5nA；至少一個分隔字元、< 0.1 才算，避免 Lockin1 這種通道編號）、
    `ac_from_snapshot`（儀器設定裡名字像 appl_current_AC / I_ac 的參數）、`auto_ac(info)`（快取；儀器設定 → 資料庫檔名）；
    `lockin_amp(..., auto)` 順序：手動填 → 儀器設定 → 名稱 Iac / lockin_ → 檔名 → 預設 → 1 nA。`apply_curve` / `apply_map` / `lockin_steps` 多 `auto`。
  - `lta/core/registry.py` Item 把 `auto_ac(info)` 傳進去；`lta/gui/app.py` 每筆激發振幅的視窗、提醒也用。
  - 新功能 `lta/analysis1d/lockin3.py`「lock-in 三張」（`requires` 有 lock-in 通道；直接讀原始三個通道，不經過資料處理）。
  - `derivative.dc_of`：dV/dI 對 V 遇到 lock-in（pre_order ≥ 1）且同一筆有直流 V 通道 → 每一段用直流 V（`derivative_legs(dcs=)`、`_plot_iv`）。
  - selftest `check_lockin3`。

## v2.69.0（2026-12-17 11:42）— dV/dI 對 V 自己一張卡片、參數分開；開著時收了新版問要不要重開

使用者（收了 v2.68.0 之後）：「改了選單後現在打不開，然後我想要兩個功能分開，不要混在一起」。
- 查了使用者電腦：Yeep Hub 記的上次打開是 00:58（v2.66.0 那時開的），crash.log / app.log 之後沒有新的「啟動」，也沒有 error.log
  → 開著的是收更新以前的舊視窗（裡面沒有新功能），應該是在舊視窗裡找不到 / 打不開。新版本身在雲端 4 個平台、使用者電腦的收更新自我測試都通過。
- `lta/analysis1d/derivative.py`：「微分 dV/dI 對 V」不再 `store=NAME`（參數各自記），搬到「超導 × 溫度」那一組最上面（order 100、圖示 ⫶），
  介面名稱「dV/dI 對 V（MAR 隨溫度）」。`lta/core/flow.py`：「IV 曲線」卡片拿掉這個選項（只剩曲線｜dV/dI 對 I｜上下對照）。
- `lta/gui/app.py`：`_ask_restart(版本)`：`_auto_update` 發現資料夾已經是新版（`_restart_pending`）時，跳一次「現在重新開啟嗎？」
  （每個版本只問一次；`LTA_SELFTEST` 不問），按「是」= `restart()`（同一個資料庫）。
- helptext、README、selftest（`check_dvdi_vs_v` 改成檢查分開：store 不同、不在合起來的卡片、在超導 × 溫度）。
- 第四批（使用者 10:46 的 12 項）還是暫停，在本機 `wip/v2.68-batch4`（要從 v2.69.0 重新接）。

## v2.68.0 第四批之前插隊：「微分 dV/dI 對 V」（MAR 隨溫度；2026-12-17 11:04–11:07）

使用者：「先幫我做 dV/dI vs. V 的分析功能，我現在有 dV/dI vs. I，改一下 x 軸」「當然要區分 dV/dI vs. V 以及 dV/dI vs. I」
「dV/dI vs. V 主要是要分析溫度變化下的 Multiple Andreev reflections」，附了論文的圖（不同溫度疊開、虛線連起 2Δ/n 的谷、eV/Δ 的橫軸）。
v2.68.0 還沒收 → 同一版。

- `lta/analysis1d/derivative.py`：新功能 `NAME_V = "微分 dV/dI 對 V"`（`store=NAME`：和「微分 dV/dI · dI/dV」共用參數；原本的介面名稱改成
  「微分 dV/dI 對 I」，內部名稱不變）。`_plot(by_v)` 兩個共用；`derivative_legs(with_other=True)` 每一段（去程 / 回程）多回傳量到的量；
  `other_axis`：一般資料用同一段的 y(x) 內插，lock-in（y 已是 dV/dI）用 dV/dI 對 I 積分（I = 0 → V = 0）。
  MAR（`MAR_PARAMS`，小標題「MAR（多重 Andreev 反射）」，只在對 V 的頁面）：`delta_T`（BCS 近似 tanh(1.74√(Tc/T−1))）、
  `find_dips`（等間距內插、savgol 平滑、prominence = 幾倍雜訊且 ≥ 2% 全範圍）、`auto_delta`（最低溫最外面的谷 = 2Δ/e，有 Tc 換回 Δ(0)）、
  `_mar_setup` / `_mar_marks`：±2Δ(T)/ne 標「|」、同一階虛線連每個溫度、▼ 谷、文字結果 n ≈ 2Δ/eV、匯出 `mar_dips`、卡片 Δ(0)；
  橫軸 `xnorm` = eV/Δ(T)（每一筆除以自己的 Δ，畫 ±2/n 的直虛線）。
- `lta/core/flow.py`：「IV 曲線」合起來的卡片多一個選項「dV/dI 對 V（MAR）」，原本的「微分」改叫「dV/dI 對 I」；下一步 微分 → dV/dI 對 V。
- `lta/helptext.py`：FEATURES 加「微分 dV/dI 對 V」說明卡；dV/dI 對 I 的 FAQ 指過去。
- `lta/selftest.py`：`check_dvdi_vs_v`（對 V / 對 I 的橫軸、來回掃、lock-in 積分、合成 MAR 三個溫度：自動 Δ ≈ 0.2 meV、谷的 n ≈ 1, 2, 3、虛線、eV/Δ 對齊）。
- **第四批（使用者 10:46 貼回的 12 項）暫停**：做到一半放在本機分支 `wip/v2.68-batch4`（沒推），使用者說繼續再接上
  （GUI 測試卡在「☰ 組合」的 preset_info：vmin / vmax 被當成改過，要比對 saved_params 而不是 current_param）。

## v2.68.0（2026-12-17 00:59「看起來不錯 都做吧」：「目前版本可改進」14 項；做完時使用者已經收了 v2.67.0 → 換下一個版本號）

- **yeep-core 1.8.0 `findhelp`**（新模組，vendor 進 `lta/core`；`YEEP_CORE_MODULES`、`docs/shared-code.md` 多一列 `findhelp.py`。
  Magic Tool 還沒用（它的 v0.66.0 `featuremap.py` 有自己的同義字、次數）：**Magic Tool 的 worklog 這次沒寫**（另一個對話正在改 Magic Tool，
  只推 LTA）；之後 Magic Tool 換成 findhelp 時兩邊 shared-code.md 那一列才會一樣（`check_shared_remote` 遇到對方沒有的模組會略過）。
- `helptext.SYNONYMS`（Ic ↔ 臨界電流 …）；ACTIONS 多：whatis（keys: Shift+F1）、run_menu（listmenu）、set_theme / set_colors / set_data /
  set_launch / set_update（settings 各分頁）；HOWTO 多「找不到某個功能、按鈕、參數在哪裡」（action map）。`where_token`：先切到「（」「 →」「、」之前，
  那段有「…」才取引號裡的（「🧪 資料處理 →「lock-in → dV/dI」」→「🧪 資料處理」）。
- `guide.py`：`_entries` 每項多 key（feature: / flow: / howto: / action: / param:）和 point（Shift+Enter）；`_rank`（findhelp.score、
  完全有的太少才容錯、用過次數加分）、`_miss`、`top_used` / `recent_used`；`region_widget`、`_find_text`、`flash_box`（ttk 按鈕也看得到的閃框：
  四條 tk.Frame place 在外面）、`point_region`、`point_action`；CommandPalette（沒打字 ⭐ / 🕘 在最上面 `labels`、找不到 → nearest + 功能地圖 `nearest`、
  `run(point=True)`、Shift+Enter）；HelpCenter（⭐ 你最常用的、`_fill` 用 `_rank`、找不到最接近的、`_key_of`、地圖每區 `_region_head` 的「👁 指給我看」
  `eyes`、匯出 CSV / PDF 按鈕）；`map_rows`、`export_map_csv`（utf-8-sig）、`export_map_pdf`（matplotlib 一頁 A4 橫、三欄框）；
  `WhatIs`（bindtags 最前面加 LtaWhatIs：點下去不會按到按鈕；`describe`、`show`、`stop`；Shift+F1、📘 說明選單）。
- `app.py`：`_init_usage`（`usage` = UseLog（使用者資料夾 usage.json）、`misses` = MissLog（search_misses.json）、一分鐘存一次、關掉時存）、
  `use(key)`（功能切換、參數改（不含復原）、reveal、palette / 地圖執行）、`_count_click`（bind_class TButton / Button / TCheckbutton / Label 的
  ButtonRelease，字開頭對到 ACTIONS 的就記）；`_tools_menu_build`、`_run_menu_build`（拆出來，自我測試讀選單項目）；`_header`；
  「⌕ 篩選參數」（`_pf_frame`、`param_filter_var`、`_apply_param_filter`、`_after_params_built`，參數 ≥ 9 個才出現；`_pf_shown` 自己記，
  `reveal_param` 先清掉篩選）。`widgets.Tooltip` 記在元件上（`_lta_tip`，這是什麼讀得到）。
- 整理 A（原本在本機 `wip/v2.67-organize` 的 ed744c4）cherry-pick 進來：分組改「我想知道什麼」、共用找 Ic（含描邊、`old_keys`、`migrate_params`）、
  `lta/core/flow.py` 下一步、功能清單 ⭐ 釘選 / 🕘 最近用過（gui_settings feat_pins / feat_recent）、`check_organize`。
- selftest：`check_where` 加同義字 / 容錯 / nearest；`_check_regions` 也檢查「▾ 工具」和 run 清單右鍵選單（`_menu_labels`，真的 Tk / 假的都可以），
  記了位置但畫面上沒看到的印出來（`app._regions_unseen`）；GUI 段加 Ctrl+K 同義字、找不到、Shift+Enter 不執行不計次、⭐ 最常用、
  HelpCenter 最常用 / 找不到 / 👁、匯出 CSV / PDF（暫存用完刪）、這是什麼、篩選參數（用參數最多的功能，做完切回來）。
- 雲端第一次（36f1d73）：「這是什麼」測試點的「📌 釘選」在雲端的視窗寬度只剩圖示「📌」→ 測試改看開頭；
  `_count_click`、`WhatIs.describe` 也認只剩圖示的按鈕（字 ≤ 3 個、是那個按鈕字的開頭）。
- 雲端第二次（c1be420）：只有「Windows 3.11 cp950 + bat」那一台在最後「測試的暫存資料用完都刪掉」沒過（lta_selftest_ 刪不掉，其他 3 台都過）：
  Windows 剛關掉的檔案晚一點才放開 → `temp_gone` 再試 6 次（gc、等 0.5 秒），還是刪不掉就列出裡面剩哪些檔（下次看得出是誰）。

## v2.68.0 第三批（2026-12-17 01:42 使用者貼回「目前版本可改進」12 項；v2.68.0 還沒收 → 同一版）

- 第 1 項（Magic Tool 改用 findhelp）**沒做**：使用者寫「另一個對話改完 Magic Tool 之後再做」，那個對話（v0.66.0）還在進行中。
- yeep-core 1.8.0（還是同一號，只有 LTA 用）：`MissLog.remove`、`load_synonyms`、`add_synonym`；重新 vendor、shared-code.md 指紋更新。
- 找不到的字：`guide.synonyms(app)`（內建 + 使用者 `synonyms.json`）、地圖最下面 `_misses_section`（`miss_links`、`ask_synonym(q, means=)`、`drop_miss`）。
- `map_rows` / CSV 多「建議」欄（參數改 ≥ 20 次才建議；前 ADV_BASIC 個算基本；常用 = ≥ max(3, 四分位)）。
- Ctrl+K 參數：`param_value`，標題「＝ 現在的值」，搜尋文字含現在的值和預設。
- 第一次小導覽：`App.show_intro_tour(step)`、`INTRO_TOUR`、gui_settings `intro_seen`（自我測試環境不自動跳）、📘 說明選單、ACTIONS intro。
- 這是什麼點圖裡：`WhatIs.figure_part(x, y)`（legend / axes / colorbar / title / xaxis / yaxis / figure）、`FIG_PARTS`；文字結果也有說明。
- 參數區照用了幾次：`_auto_basic`（param:名稱 ≥ AUTO_BASIC_MIN=3 次，最多 AUTO_BASIC_N=4 個連同 📌；只在有進階設定的功能；
  gui_settings `auto_basic` 可以關；自我測試環境要 `_auto_basic_test` 才做）；參數區是留著重用的（`_panel_cache`），新的順序下次建的時候才換。
  「● 改過 N 項」：`changed_params`、`prm_changed`、`_refresh_changed`（參數改、建好時）。
- ☰ 組合：`presets` / `save_preset` / `apply_preset`（組合裡的照組合，其他回預設，一次算一步）/ `delete_preset`、`_preset_menu`（gui_settings presets[store]）。
- 一鍵按鈕：`_show_fixes(actions, keep=)`、`_fix_split`（解法 keep 個一定顯示；其他照 `fix:`（數字換成 #）用了幾次，最多 FIX_VISIBLE=3）、
  `_fix_more_menu`（FIX_GROUPS 分組）、`_run_fix` 記次數；`_fix_visible` / `_fix_more`（測試）。錯誤的解法全部顯示（keep = 全部）。
- 文字結果分段：`_set_text` → `_insert_folded`（≥ 3 段而且 ≥ 8 行才分；第一段摘要；每段第一行加「▸ / ▾」和「（N 行）」，內容用 tag elide）、
  `toggle_text_fold`（gui_settings text_folds 記住，最多 200 個）。注意 AI 連線讀 `app.text` 會看到 ▸ / ▾。
- 步驟列：`ic_edges.STEPS`（名稱、參數、按鈕開頭、進到這一步改的參數、跳到哪頁）、`ic_edges.steps` / `ic_overlay.steps`（①②③ 跳回描邊頁）；
  app `_build_step_bar`、`set_step(i)`（None = 全部）、`_apply_step_filter`、`_steps_done`、`_pending_step`（跳頁後接著切那一步，同步做）；
  `_filtered_stores`：離開時還在篩選 / 步驟的參數區，回來先全部放回。
- 合併功能（卡片）：`lta/core/flow.py` 的 `MERGES` / `merge_map` / `merge_of`；`widgets.FeatureList._make_merged_card`（選項 chips、`members`、`active`），
  `cards` 每個成員都指到同一張卡片；`select` / `set_enabled` 照唯一的卡片走。底下的功能沒改（設定、結果檔、批次、MCP 不用對應）。
- ACTIONS 多：presets、param_filter、intro、找不到的字（map）。selftest：GUI 段加上面每一項；`check_where` 加 MERGES 檢查。
- 雲端（92e38de）：Windows 3.9 那台 Tk 一直報「bad window path name …!flow.!frame」：步驟列重建時把 Flow 的群組元件刪掉，
  Flow 還記著舊的群組去排 → `Flow.clear()`，`reflow` 也跳過已經不在的群組；同一台「待同步清單」背景送完等太久（被那些錯誤拖慢）→ 等到 6 秒。

## v2.66.0（2026-12-16）— FFT 只看一段 / 自動分段、另外設的預覽（並排）、色塊換量 / 點格子、排除的點存檔（讀回先確認）、批次 HTML 總表｜狀態：已推 pending

本來要併進 v2.65.0，做完時使用者剛好收了 v2.65.0 → 改成 v2.66.0。
使用者 22:43：貼回「可改進」5 點。
- FFT 只用一段：`fft_range_params`（shared、區「振盪的週期（FFT）」：`fft_lo` / `fft_hi`），描邊頁 `Result.span`（Shift + 拖曳在色圖上，
  和 PickTool 不衝突：PickTool 遇到 Shift 不動作）、色圖上 axvspan、文字寫和全部的差幾 %、頻譜實線 / 虛線；`osc_period(x, y, lo, hi)`；
  疊圖的 `_fft_panel` 也照（疊圖自己的 lo / hi 是整張圖的顯示範圍，不一樣）。
- 預覽：`app.ask_fields(..., preview=fn(fig, vals))` → 視窗裡 Figure + FigureCanvasTkAgg 和「👁 預覽」（打開時先畫一次；填錯的數字在圖上說）；
  `ic_edges.preview_edges`（新設定實線、實心 / 空心，現在的白色虛線，標題寫描到幾點）、`_vals_to_params`。
- 疊圖 `fft_qty`（`FFT_QTYS`：ΔB / A_eff / Ic 最大值 / 偏離 Fraunhofer 的 RMS %）→ 線圖、2D 色塊都照；`_fft_panel` 重寫（每筆都算 Ic 最大值，
  選 RMS 時每筆 `fraunhofer_fit`）；export `fft_periods` 9 欄（找不到週期的也列）。
- 存 / 讀回：`ic_edges.edges_to_json` / `edges_from_json`（format = lta-edge-settings，每一筆 GUID、exclude ["+120", "-3"]、settings）、
  `merge_exclude`；`app.export_edge_settings(path)` / `import_edge_settings(path, replace)`（預設合在一起）；描邊頁、疊圖（描邊）的按鈕。
- 批次 HTML：`_png64`、`_edges_html`（設定、疊圖 + ΔB 圖、每一筆的表、每一筆的描邊圖，圖用 base64 放在檔案裡）；`html`（預設 true）、`fft_lo_mT` / `fft_hi_mT`。
- 測試：預覽、存 / 讀回（GUID 對到別的 run 編號）、FFT 一段、fft_qty 三種、HTML；GUI 加預覽、存 / 讀回（暫存資料夾用完刪）。

**第二批（使用者 23:38，v2.66.0 還沒收 → 併進同一版）**：貼回「可改進」5 點。
- 自動分段：`ic_edges.SEGMENTS`、`fft_segments`（中央 lobe = |Ic| 先平滑（寬 L/6）從最大值往兩邊走到第一個谷底，找不到用 ± L/6；等分 3 段）、
  `segment_periods`；參數 `fft_seg`（在 `fft_range_params` 裡，兩頁共用）。描邊頁：色圖頂端色帶 + 名稱、文字「各段的週期」、
  頻譜每段一條細線（x 範圍也照分段的頻率）、export `fft_segments`；疊圖 `_fft_panel` 文字 + export；批次 `segments`（lobe / thirds）。
  模擬 sinc 包絡時：整段 FFT 抓到 sinc 的 lobe（452 μT），分段後中央、右邊都是正確的 60 μT —— 分段的用處。
- 預覽並排：`preview_edges` 改 1×2（左現在、右新設定，`_edge_counts` 描到 / 描不到 / 不明顯，suptitle「預覽 run N」）。
- 色塊點格子：`_fft_panel` 在色塊的 ax 上記 `_lta_cells`（(V_BG 索引, V_TG 索引) → run）；疊圖 `Result.on_click`（有 `.app`，
  `_attach_tools` 會塞進 app）→ `ic_edges.goto_run(app, rid)`（goto_feature 到描邊頁、選那一筆；不在清單裡就說）。
- 批次 HTML：每筆頻譜小圖（`spec_png`）、「ΔB 偏離平均」欄、偏離最多的 1/4 標色（tr.hot ≥ 10 %、tr.warm）、「各段 ΔB」欄。
- 讀回確認：`edges_plan` / `plan_text`；`app.import_edge_settings(confirm=True)` 先 `messagebox.askokcancel` 列出要套到哪幾筆
  （`app._edge_plan` 給測試看），測試用 confirm=False。


## v2.65.0（2026-12-16）— 干涉圖案：點一下 / 框選排除、實心 / 空心、谷底 / Fraunhofer 包絡、FFT 週期和頻譜、照閘極排、每一筆另外設｜狀態：已發佈（main「v2.65.0 簽章」）

使用者 20:18 貼回 v2.64.0 的「可改進」5 點。
- `ic_edges.py`：`_one_side` 回傳多一個「邊界不明顯」（看不到亮線改用升到中間、(R_n − R_s) < 2 × min_step、跟丟後重新接上）→ `trace_edges` 的 `wp` / `wn`；
  圖上實心 / 空心的點（`gid="nohover"`），右邊的曲線也是。`edge_exclude`（shared，「run+列 / run−列」）：`parse_exclude`、`point_id`、
  `apply_exclude`（旗標 4「你排除的」，排除前的值在 `raw_p` / `raw_n` 畫紅 ×）；`Result.pick`（key = edge_exclude，點描到的點和紅 ×）、
  「↺ 放回 run N 排除的 n 個點」。`env_method`（shared）：`minima_envelope`（前後 width/2 之內最小的點當谷底、谷底之間線性內插；
  尾巴往下掉得比振盪快時谷底會不見）、`make_env`；包絡用 |Ic| 算再乘回正負號。`osc_period`（均勻取樣、減掉 L/5 的平滑、Hann、補零 16 倍、
  至少 2 個週期、拋物線峰頂；誤差 = 頻率解析度一半）—— 一開始沒減慢起伏、下限 1.5 個週期，小振幅那筆抓到 3.3 mT 的假週期。
  `gate_values`（BG / TG 開頭，沒有就照順序）。色圖加 `_lta_last_scan`（量測中最新那一條）。
- `ic_overlay.py`：`order` / `order_desc`（照 V_BG→V_TG、V_TG→V_BG、Ic 最大值；排完 items 也跟著換）、包絡用 `make_env`、
  `fft` → `_fft_panel`（右邊 ΔB 對 V_TG、每個 V_BG 一條；一個閘極就對那個；沒有閘極照筆數）、export `fft_periods`。
  `what` 的振盪 / ÷ 改成用 |Ic| 算（`d["p0"]`、`d["env_p"]` 留給 FFT）。
- 批次 `ic_edges`：`env`、`exclude`、`order`、`fft`（`ic_edges_fft.csv`、`ic_edges_fft_dB`）、CSV 的 flag 寫 weak。
- 測試：`check_ic_edges` 加實心 / 空心、排除、谷底包絡、FFT（0.12 mT ± 6%）、閘極排序、ΔB 面板、批次 fft；
  GUI 新段「干涉圖案：點一下排除描錯的點」（PickTool 送點擊 → edge_exclude、文字和 CSV 有「你排除的」、清掉；最後回到原本的功能，
  不然後面「同一類的參數放一起」那段會拿到描邊頁的參數）。

**第二批（使用者 22:05，v2.65.0 還沒收 → 併進同一版）**：貼回「可改進」5 點。
- `interact.PickTool`：spec 的 `box=True` → 拖曳（> 8 px）畫框（`on_motion` 畫淡藍 Rectangle），放開 `toggle_box`：框裡還有沒排除的 → 全部排除，
  全部都排除了 → 全部放回。只有描邊頁開（其他頁的 pick 行為不變）。
- 每一筆另外設：`edge_per_run`（shared 文字參數「61: smooth=5, min_step=0.25; 63: method=half」，中英名字都認）、`parse_per_run`、
  `format_per_run`、`run_params`；`extract` 先套這一筆的（結果多 `own`）→ 描邊頁、疊圖都照；描邊頁按鈕「✎ 只有 run N 另外設描邊…」
  （`edit_run_override` → 新的 `app.ask_fields(title, fields, on_ok)` 小視窗，不擋主視窗；和共用的一樣的不記）、「↺ 用回共用的」
  （`set_run_override`）。疊圖的文字列出哪幾筆用自己的。批次 `per_run`（文字或 TOML 表）。
- 包絡 `ENV_METHODS[2]` Fraunhofer 理論曲線：`_common.fraunhofer_fit` 的 func 當包絡，說明寫 ΔB、B₀、R²、RMS(Ic − 理論)/Ic₀。批次 `env = "fraunhofer"`。
- 頻譜：描邊頁 `RIGHTS[3]`（每邊一條、最大 = 1、峰的位置虛線）；疊圖 `fft_view`（`FFT_VIEWS`：線 / 2D 色塊 imshow + 格子寫 ΔB + 色條 /
  頻譜往上平移）。2D 色塊要每筆都有 V_BG、V_TG，不然改畫線圖。
- 測試：`check_ic_edges` 加每一筆另外設（解析、往返、run_params、按鈕、假 app 的 ask_fields）、Fraunhofer 包絡、頻譜、2D 色塊、批次 per_run / fraunhofer；
  GUI 的排除那段加框選（排除 → 放回；重畫後座標軸換新的要重新拿）和「✎ 只有這一筆另外設」小視窗。

## v2.64.0（2026-12-16）— 干涉圖案（Ic 邊界）一組、描法改善、滾輪不換選項｜狀態：已發佈（main「v2.64.0 簽章」）

使用者 16:09–16:32：磁場 2D 圖要描出 I<0、I>0 的干涉圖案、單獨擷取、照不同 Vg 疊圖（建議獨立一組），自己描的方法（橘、灰）
在尾巴亂跳、有鋸齒，問怎麼改善；影片：捲參數區時色盤跟著滾輪換。回「開始」。
- 新的 `lta/analysis2d/ic_edges.py`（組「干涉圖案（Ic 邊界）」，order 111）：`trace_edges`（每一列 `_row` 排序、dV/dI；`_one_side`：
  R_s = |I| < 5% 的中位數、R_n = 最外 20%，(R_n − R_s)/R_n < min_step → 旗標 1 不畫；找「升到中間」的位置（R 先 3 點平滑、
  之後還要連續 2 點 ≥ 中間 = `_crossings(hold=2)`），dV/dI 的峰在那附近 ±3 點找、亮線夠明顯（≥ R_n + 0.15(R_n − R_s)）才用拋物線峰頂；
  檢查邊界裡面大多超導、外面是正常態；從「|Ic| 和前後幾列的中位數最大」的那一列往兩邊追，照前兩列的走勢往前推再在 ±track 點裡找，
  跟丟 3 列以上用那一列自己找的重新接上；Hampel 去尖刺 → 旗標 3）、`envelope`（沿 B 的高斯平滑）、`sweep_note`、`extract`、`edge_params`（shared=True，兩頁共用）。
  掃描兩端（|I| > 97%）不找（np.gradient 的端點不準）。
- 模擬資料（Fraunhofer 狀 + 0.12 振盪、R_s 300、R_n 600、亮線 +500 Ω）：V 雜訊 6e-8（dV/dI ≈ 85 Ω）時 I>0 誤差中位數 0.1 nA、
  以前的單純 argmax 在 1e-7 時中位數 20 nA。雜訊再大（1.5e-7）會開始斷，那時用「先沿電流平滑 V」。
- `ic_overlay.py`：組改成「干涉圖案（Ic 邊界）」order 112；`ic_method` 多 `EDGE_M`（`_item_ic` 用 `ic_edges.extract`）；
  `what`（Ic / 振盪 / ÷ 包絡；Fraunhofer 只在 Ic 時做）；`{vg}` 標籤（`vg_text`）；`label_at`（曲線旁邊左右交錯，`annotate`）；
  `thrm`（只有電壓門檻才有門檻相關的文字、比較）。
- 批次 `ic_edges`（`batch/jobs/field.py`）。README、範本、helptext（FEATURES 卡、HOWTO 一則、疊圖的步驟）。
- `widgets.install_no_wheel_change(root)`：TCombobox / TSpinbox / Spinbox 的滾輪 class binding 換成什麼都不做（不回傳 break，
  ScrollFrame 的 bind_all 照樣捲）；`prepare(root)` 呼叫。GUI 測試對參數區的下拉選單送 MouseWheel，值不能變。
- 測試：`check_ic_edges`（精度、不超導、三種定義、去尖刺、包絡、掃描方向、描邊頁、疊圖、批次）；分析功能逐一畫圖的測試自動包含新功能。


## v2.63.0（2026-12-16）— ❔ 怎麼做照目前的功能推薦、量測中的剩餘時間｜狀態：已發佈（和 v2.64.0 一起收）

原本當 v2.62.0 的第三批推上 pending，但使用者剛好收了第二批（main = v2.62.0 簽章）→ 併 main、改成 v2.63.0。
使用者 16:03：「❔ 怎麼做」照目前的功能自動推薦（畫 Ic vs B 時先列 B₀、門檻）。
- `helptext.related_howtos(analysis, limit)`：分數 = 就是這個功能 +4、這個功能有那一則的參數區 +3（core 的再 +5：B₀、找 Ic 門檻）、
  提到的參數 +1（最多 2）、外加條件（磁場）+1。HOWTO 每則多 `params`、`conditions`、`core`；「描述寫錯方向」不掛功能（只看條件）。
- 新的 3 則：找切換電流 Ic（門檻、斜率法）、超導段有電阻扣背景、Fraunhofer 擬合（區：斜率法、扣背景、Fraunhofer 擬合 → 小標題也有 ❔）。
- 用到的地方：`HelpCenter` 目錄最上面「— ❔ 和「功能」有關的怎麼做 —」（★ 開頭；`_context_analysis`：從功能說明打開的用那個功能，否則主視窗現在的）、
  功能說明頁「❔ 怎麼做（這個功能常用到的）」、參數區說明卡的連結（前 2 則）、`app.show_howto(None)` 開最相關的、
  Ctrl+K 沒打字時排最上面（打字時分數 ×1.25）。
- 測試：`check_howto_related`（每則的功能 / 參數 / 參數區都存在；Ic vs B 前三名有門檻和 B₀；色圖、方向並排的順序），GUI 測說明中心的 ★ 和 Ctrl+K。

**量測中的剩餘時間（使用者 16:24，v2.63.0 還沒收 → 併進來）**
- 新的 `lta/core/eta.py`：`shape_points`（run_description 的 shapes → 總點數）、`estimate`（幾 %、已量、速度、還要多久、幾點量完、一行文字 + 提示）、
  `rate_from`（最近 10 分鐘、至少隔 20 秒、點數有增加的兩次；否則平均）、`similar_total`（前一筆同種實驗名稱、同樣掃描軸、量完的點數）、`fmt_dur`。
- `RunInfo.shape_total`（db.py 讀 run_description 時算）。總點數優先順序：自己填（`_view["eta_total"]`）→ shapes → 前一筆同樣的量測。
- app：`run_eta(rid, record)`（`_eta_hist` 記每次重新讀的點數，最多 60 筆）、`_update_live_badge` 的文字和提示、
  標籤右鍵 `_eta_menu`（⏱ 總共幾點… / ↺ 回到自動）、`set_eta_total`、`_eta_schedule`（每 30 秒倒數，資料庫沒變也更新）；
  Yeep Hub 卡片多一列「量測中」。HOWTO 多一則「量測中：看還要多久」。
- 限制：qcodes 每次 add_result 一列；量測程式把每個量測值分開 add_result 時，列數會是點數的好幾倍（自己填總點數時填列數就好）。
- 測試：`check_eta`；GUI 的量測中那段加自己填總點數 → 50 %、清掉。


## v2.62.0（2026-12-16）— 改描述的顯示、方向並排加切線和 B/B_c、holder 分隔線、批次方向總表｜狀態：已發佈（使用者收了，main「v2.62.0 簽章」）

使用者 15:05 貼回 v2.61.0 的 5 點。

- **改描述的顯示**：`_view["desc_fix"] = {run_id 字串: 實際方向}`；`app.desc_shown(r)`（By → Bz、後面 ✎）用在清單的實驗描述、滑鼠提示（加「原本的描述」）、
  `run_info_text`（「原本寫」）；`run_dir_warning` 對改過的回 ""。`fix_desc_dir(ids, on)`；`_warn_dirs` 在圖上方一鍵按鈕加「✎ 改描述的顯示」
  （`_show_fixes`，換掉舊的那一顆），清單右鍵「✎ 改描述的顯示」「↺ 還原成原本的描述」。資料庫不動。
- **方向並排**（`analysis2d/field_dirs.py`）：`right`（同一個電流的切線 / Ic(B) / 不要）、`axis`（原本 / 每張同一個範圍 / (B − B₀)/B_c）。
  切線：`on_click` 點任一張色圖 → `draw_cut(I)` 每個方向取最近的那一欄（色圖上同色虛線），`on_click.draw_cut` 給測試。
  不同筆的磁場單位換成第一筆的（`ref_scale`）。B_c：新的 `zero_bias_R`（|I| < 10% 的直線斜率）、`critical_field(B, I, V)`（R₀ 升到最小 + 50%（正常 − 最小），
  兩邊交點的中間 = B₀）——一開始用 Ic 掉到 10%，但斜率法在正常態會在掃描端點找到假的 Ic，改用零偏壓電阻；`normal_rows` 把正常態那幾列的 Ic 設成 NaN。
- **清單分隔線**：`_seg_boundaries()`（照清單現在的順序，上一列和這一列 holder 不一樣）、`_place_seg_marks()`（`tk.Frame` 線 + 標籤 `place` 在 Treeview 上，
  `tree.bbox` 定位；捲動（yscrollcommand）、`<Configure>`、`_fill_tree` 之後重畫）。沒用假的列，清單的 iid 還是全部都是 run。
- **批次 field_dirs**：`batch/jobs/field.py` 新的 job（Ic+ 斜率法、正常態不畫、照方向分顏色，B⊥ 實線、B∥ 虛線；`normalize`；存 `field_dirs_Ic_summary[_norm]`）。
- 測試：新 `check_field_dirs`（臨界場、切線換位置、同一個範圍、B/B_c、批次存檔）；`check_holder` 的方向並排排除右邊那張；
  GUI holder 那段加分隔線位置、改描述的顯示（⚠ 消失、run_info「原本寫」、還原）。
- 中途犯錯：插分隔線的程式時把 `def run_field_axis` 那一行蓋掉了（函式本體接到上一個函式後面），假 Tk 測試抓到，補回來。

**第二批（使用者 15:30，v2.62.0 還沒收 → 併進同一版）**：貼回「可改進」5 點 + 「功能很多，多一點說明，例如怎麼手動調整 B₀」。
- 方向並排切線（`field_dirs._cut_panel`）：`right` 多「同一個磁場的切線」（`CUT_B`，每個方向取最近的那一列，電流換成第一筆的單位、色圖上直的虛線）；
  新參數 `cut_at`（空白 = 中間），區「右邊的切線」；`on_click.step(±1)`（照第一筆的格子）、`position()`、`label()`；
  `_LAST_CUT`（module 層的 dict，key = run＋描述、切法、磁場軸）記住點過 / 移過的位置，打的數字沒變就用記住的（換參數重畫後還在）。
  `Result.actions`：◀ 上一格、▶ 下一格（`_step` 只重畫 canvas，不重算）、📌 填進「切線位置」、📋 複製 B_c、B₀ 表（`app.copy_text`，新的）。
  注意：`draw_cut` 的單位從 SI 改成色圖的電流單位（測試跟著改）。
- B_c、B₀：`Result.export["方向的臨界場"]`（CSV）；新的 `Result.file_cards`（只進結果檔 `results.cards`、不顯示在圖上方）→ `app._result_data` 併進去。
  結果檔格式沒變（還是 cards 的 label / value），`docs/data-format.md` 補一句，所以不用動 Magic Tool。
- `app.seg_range(rid)`、`seg_warn_ids(rid)`：同一個 holder 分段裡描述寫錯的 run；`_warn_dirs` 多一顆「✎ 這一段（…）全部改」，清單右鍵也有。
- 批次 `field_dirs`：照溫度（`fmt_T`）分子圖、`field_dirs_Bc_bar`（橫軸溫度、每個方向一根，B∥ 斜線）、`field_dirs_Bc.csv`；範本加 `temperatures`。
- 說明：`helptext.HOWTO`（9 則：why / steps / tips / feature / action / sections）、`SECTION_HELP`（區名 → 那一則）、`howto_text`；
  說明中心目錄多一組「❔ 怎麼做」（`HelpCenter._page_howto`：→ 前往功能、→ 打開、📋 複製這段說明、其他則的連結）；
  `guide.action_map(app)` 從 `_entries` 抽出來共用；Ctrl+K 多「❔ 怎麼做：…」；📘 說明選單、⋯ 更多選單多一項；
  參數區小標題右邊的 ❔（`app._section_help`，進參數區快取）→ `app.show_howto(名稱)`。
- 測試：`check_field_dirs` 加 ◀ ▶、打數字、重畫後記住、同一個磁場的切線、CSV 表、file_cards、複製表、批次兩個溫度和 B_c 長條圖 / CSV；
  GUI：小標題的 ❔、seg_warn_ids、說明中心「怎麼做」那一頁、每則的功能 / 動作存在、Ctrl+K 找得到。
- 雲端 Windows 3.9（matplotlib 3.5）第一次推第二批時沒過：「閘極微分」的 `dV/dV_{\mathrm{TG}}`、`V$_\mathrm{TG}$ (V)` 突然「看不懂」
  （同一份程式第一批時過了 → 偶發）。原因：matplotlib 的數學式解析器（pyparsing packrat 快取）是共用的，不能兩個執行緒同時用，
  舊版看不懂一個式子之後快取也沒清。修法：`mathsafe.harden_parser()` 包住 `_mathtext.Parser.parse`（RLock、失敗時清快取），
  `mathsafe.ok` 和 `app._guard_mathtext` 都會呼叫；`check_mathsafe` 加 4 個執行緒同時解析（夾著看不懂的）、之後畫有下標的標籤。
  量測電腦也會遇到（量測中自動更新在背景算、畫面在畫），所以是真的修，不是只讓測試過。

## v2.61.0（2026-12-16）— holder 分段、方向篩選、描述提醒、方向並排、批次檔名帶方向｜狀態：已推 pending

使用者 14:37 貼回 5 點（原本要併進 v2.60.0，推之前使用者剛好收了 v2.60.0：prepush 擋下來、沒有推，改成 v2.61.0）。
- **holder 分段**：`_view["holder_segs"] = [[從哪個 run 開始, holder], …]`；`app.holder_segments()`、`holder_for(rid)`、`holder_for_items(items)`、
  `set_holder_from(rid, h | None)`、`holder_summary()`。`measurement.current_holder()` / `holder_as(h)`（thread-local：畫某一筆、清單每一列、滑鼠提示時
  暫時用那一段的 holder；`field_symbol`、`field_role` 都問 `current_holder()`）。`_render` 包 `holder_as(holder_for_items(items))`。
  清單右鍵「🧲 從 run N 開始換 holder」、`holder_menu` 列分段、可以拿掉。
- **方向篩選**：`DIR_FILTERS`、`dir_var`、`_dir_cb`（`_update_holder_bar` 有 x/y/z 磁場才放）；`_visible_runs` 照 `run_field_role(r)`（每一段的 holder）。
- **描述提醒**：`measurement.desc_dirs(text)`（「…, By」→ {'y'}，前後不能是英數字，Bypass 不算）、`dir_mismatch(desc, axis, holder)`；
  `app.run_field_axis`、`run_dir_warning`；清單「量測」加 ⚠、`_row_tip_text`、畫完 `_warn_dirs()`（狀態列）、`run_info_text` 寫磁場方向和提醒。
- **方向並排**：新 `analysis2d/field_dirs.py`（multi、最多 6 筆；B⊥ → B∥x → B∥y → B∥z → run 排；同一個色階 `color_limits(全部)`、只留最右邊色條；
  微分或量測值、每筆 B₀）。helptext FEATURES 有說明卡。
- **批次檔名**：`field._dir_tag(ds, job, ctx)` → `_Bperp` / `_Bpar_z` / 不分方向 `_Bz`；field_map、field_dVdI_map、field_cuts 的 tag；`dir_in_name = false` 關掉。
- 測試：`check_holder` 加 thread-local、別的執行緒不受影響、描述提醒、檔名、方向並排（順序、同一個色階、一條色條、⚠）；
  GUI holder 那段加分段（清單 B⊥ / B∥y）、方向篩選、`run_dir_warning`。

## v2.60.0（2026-12-16）— 樣品的 holder 決定 B⊥、B∥｜狀態：已推 pending

使用者 14:20：磁場有三個方向，依樣品放的 holder 決定——平行板：y 垂直樣品、x 和 z 平行樣品；垂直板：z 垂直樣品、x 和 y 平行樣品。
都要能畫，一開始要能告訴軟體樣品在哪一種 holder，平行場通常有兩個方向，要標清楚。（截圖：run 58 是 Bz × I → V，量測中。）

- `measurement`：`HOLDERS`、`HOLDER_PERP`、`HOLDER_HELP`、`FIELD_HOLDER`（介面開資料庫時設定；沒設當平行板 = 以前的 y = B⊥）、
  `field_axis(name)`（…x_field / magnet_z_field → 'z'）、`field_symbol(axis)`（B⊥ / B∥x / B∥y / B∥z；不分方向 Bx / By / Bz）、`field_role`。
  `SYMBOLS` 拿掉 x/y/z_field（`auto_symbol` 先問 `field_axis`）。`math_sym`「B∥z」→ `B_{\parallel z}`；`plain` 認 `\parallel`；`tex_safe` 數學式外面的 ∥ 也換。
- 介面：`app.holder()`（`_view["holder"]`，每個資料庫）、`set_holder(h)`（`holder_ok` = 回答過；套用 → 存 → 清單 → 重畫）、`_apply_gate_roles` 設 `M.FIELD_HOLDER`。
  資料清單上面的問題列 `_holder_bar`（有 x/y/z 磁場、還沒回答才出現；三顆按鈕用 `Flow` 會換行）、通用設定「樣品 holder」下拉、工具選單、Ctrl+K「holder」（`holder_menu`）。
- 批次：`field._field_label(ds, job, ctx)` 依 `_holder(ctx, job)`（設定檔 holder > 介面 `__view__` > 平行板）；`_gui_view(ctx)` 讀 per_run_settings。README、範本有寫。
- 截圖順便：「● 量測中…」放左下角（原本左上角蓋住標題）；「最新」線改半透明虛線（只量了兩條時整條蓋住資料）。
- 測試：新 `check_holder`（三種 holder 的符號、微分、plain、tex_safe、批次、mathtext 畫得出 \parallel）；GUI `_lap("樣品的 holder")`（問題列、垂直板 → 清單 B∥y、圖的軸名稱）。

## v2.59.0（2026-12-16）— plottr 的功能：複製資訊、儀器設定、減平均、R/θ、交換 X/Y、自動更新間隔｜狀態：已推 pending

使用者 01:20 貼回 6 點。原本要併進 v2.58.0，但使用者剛好收了 v2.58.0：prepush 說 ✗，指令卻用 `| tail -1 && git push` 串起來（tail 的結束碼是 0）→
還是推上了 pending（0ed58c8，標 v2.58.0）。馬上接上 main（merge）、改成 v2.59.0 再推一個 commit（沒有 force push）。
**以後 prepush 一定單獨跑、看結束碼：`python3 tools/prepush.py && git push …`，不要接 `| tail`。**

- **plottr 的其他功能**（使用者 01:20 貼回 6 點）：
  - **複製資訊**：`app.run_info_text(ids)`／`copy_run_info(ids)`（資料庫、run、GUID、實驗描述、量測種類、時間、點數、掃描軸範圍、溫度、檔案、`yeepurl.build` 連結）。
    run 清單右鍵（`_color_menu`）加「📋 複製這筆的資訊」「⧉ 複製這筆的圖」（`copy_run_figure`：畫好的直接 `copy_figure`，沒畫的設 `_copy_after_plot` 畫完再複製）、
    「ⓘ 量測時的儀器設定…」（兩筆 = 比較）。子圖右上角的 `_axcopy_b` 改成 Frame（`_axcopy_lab` ⧉ ＋ `_axinfo_lab` ⓘ → `_axinfo_menu`）；`_plotted_ids()`。
  - **儀器設定**：`QDB.snapshot(run_id)`（runs 表 snapshot 欄）；新 `core/snapshot.py`（`flatten` 去掉 station / instruments / parameters 這些容器層、
    參數寫「值 單位」、時間戳記等不顯示；`parameters` 底下的名稱不過濾，lock-in 的 offset 不會不見；`diff`、`text_of`、`fake` 給測試）；
    新 `gui/snapshot_ui.py`（樹狀、搜尋、兩筆比較只看不一樣的、複製）。合成資料庫 `make_db` 每筆存 `snapshot.fake(run_id)`。
  - **減平均**：`pipeline.STEPS["submean"]`（每條掃描減平均 / 中位數、每欄減沿慢軸的平均 / 中位數）；`apply_map` 拆段：「每欄」要整張一起算（`_rows` 一條一條做）。
  - **R、θ**：`db.xy_pairs`（名稱 …X / …Y、單位一樣）、`add_polar`（`QDB.load` 讀完自動加；量測值分開存時 tables 也加）；θ 單位 deg → 符號 θ。
  - **交換 X / Y**：`color_map` 的 COMMON 加 `swap`，`_swap()` 轉置 S、F、Z、對調軸名稱；交換時不畫 B₀ 垂直虛線和建議 B₀、`fast_sym`／只用正偏壓改用 X 軸。
  - **自動更新間隔**：`app.live_s()`（gui_settings `live_s`，預設 10）、`_live_loop` 另外排（原本在 10 秒一次的 `_auto_update` 裡）、`_live_menu`（右鍵勾選框）、
    設定「資料與輸出」；`_run_in_progress`（沒有完成時間、最後一筆、15 分鐘內有寫入）→ `_update_live_badge` 在畫布左上角放 Tk 標籤（不會進圖檔）。
  - 測試：`check_pipeline`（減平均、R/θ）、新 `check_snapshot`、`check_b0_fallback`（交換 X / Y）、GUI `_lap("複製資訊、儀器設定、自動更新間隔")`。
    本機假 Tk 的 Treeview.insert 補上 text / 自動 iid（只在 /tmp 的測試工具）。

**第二批（01:43，v2.59.0 還沒收，併進同一版）**：使用者貼回 5 點。
- **儀器設定加到圖上**：`app.snap_fig_paths()`／`set_snap_on_fig(path, on, replot)`（存在 `_view["snap_fig"]`，每個資料庫）、`snap_fig_line(items)`
  → `snapshot.fig_line`（一樣寫一個值、不一樣寫最小 … 最大、文字不同寫「各筆不同」；同名參數加儀器名 `short_name`）。`_apply_labels` 把這行接在 suptitle 下面。
  `_snap_flat(rid)` 快取（量測中的那筆每次重讀）。視窗：「📌 加到圖上／從圖上拿掉」（多選、點兩下）、列前面標 📌、底色。
- **清單的儀器設定欄**：Treeview 加 `snap` 欄（`_apply_range_columns` 有選才顯示，欄名「ⓘ 名稱」）；`set_snap_col(path)`（`_view["snap_col"]`）、
  `_load_snap_col()` 用新的 `app.submit(work, done)`（背景執行緒 → queue 的 "call" → 主執行緒）；開資料庫、重新整理有新 run 時重讀。
  排序 `_snap_key`（數字優先）；搜尋框 `_snap_filter`：「名稱=值」「名稱=a..b」「名稱>a」（名稱 = 欄名、參數名或「儀器」）。
- **減平均快速開關**：`_submean_btn`（🎚 色階旁邊，窄螢幕收進「⋯」，OVERFLOW 加 submean）、`submean_on()`、`toggle_submean()`（加或打開那一步、總開關打開、
  套用範圍不含這一類就改成全部；關 = 那一步關掉），走 `set_pipeline` 所以有 Ctrl+Z；`_update_proc_chip` 更新按鈕文字（✓）。
- **交換 X / Y**：`switching` 加 `swap`（左邊色圖轉置、Ic 點 (Ic, B)、選取線 axhline、點色圖用 ydata；右邊不變）；`overlay.position_overlay` 加 `swap`
  （位置在快軸：`cut(kind, k)` 取欄；dV/dI 照樣沿快軸微分、取最近的那一欄；只畫正電流在交換時不用）。
- **最新掃描線**：`color_map._mark_last`、`switching` 在色圖軸記 `_lta_last_scan = ("v"|"h", 位置)`；`app._draw_live_scan(on)`（`_update_live_badge` 呼叫）
  畫橘色細線＋「最新」（gid `lta_live`），`_export_figure` 存圖／複製時先藏起來；hover 不讀這條線。
- 測試：`check_b0_fallback`（switching、overlay 交換）；GUI 複製資訊那一段加：最新線（存圖時藏起來）、加到圖上（標題下面那行）、清單欄（背景讀、篩選）、
  減平均開關＋Ctrl+Z、視窗的兩顆按鈕。

## v2.58.0（2026-12-16）— 每張子圖右上角「⧉ 複製」｜狀態：已推 pending

使用者 00:53 貼 plottr 的截圖：Copy Figure 很方便，每張分析的圖都要有；其他好用的功能先提出來討論（還沒做）。

- `app._axcopy_motion`（motion_notify_event）：滑鼠在某張子圖（`panels.groups` 的一組，色條、右軸算主圖）上 → `_axcopy_place(main)`
  在主圖右上角 `place` 一個 `tk.Label("⧉ 複製")`（Tk 座標 = 圖的像素 × 元件寬 / 圖寬）；移出子圖 0.5 s、移出整張圖 0.9 s 收起，移到按鈕上不收。
  拖曳、框選放大時不出現；`fig.clear()` 前一律 `_axcopy_hide()`。
- `copy_figure(vector, panel=None)`：panel 有給、子圖 ≥ 2 張時用 `PN.Keep(fig, [panel])`（和「⬇ 存圖」選幾張同一套）暫時只留那張排滿再存，結束還原、重新排版。
  狀態列寫「…：「名稱」這張圖」或「整張圖」。Shift + 點 → 向量圖（SVG / Mac PDF）。
- helptext「複製圖到簡報」加說明與搜尋字（子圖、plottr…）。
- **量測電腦排版**（使用者 01:02 截圖，v2.57.0、matplotlib 3.5）：
  - `app.flat_toolbar(tb)`（`FitToolbar.__init__` 呼叫）：工具列的 Button / Checkbutton 改 relief flat、overrelief groove、bd 1
    （3.6 起 matplotlib 預設就是這樣；3.5 是凸起的粗框，看起來很重、像跑版）。測試看 `toolbar._buttons` 5 個都是 flat。
  - 「…才有作用」接在標籤後面，太長會讓左欄標籤擠成三行：B₀ 那區的 needs 改短「上面勾了自動找 B₀、X 軸平移空白」（多筆 Ic(B)：「上面勾了每筆以自己的 B₀ 為中心」）。
  - 截圖裡勾選框右邊很淡、有細框的字：看起來是工具提示正在淡出時剛好被截到（Windows 關提示框的動畫），不是排版；使用者若說一直都在再查。
- 測試：GUI `_lap("每張子圖右上角的 ⧉ 複製")`：第 1 張、色條算第 0 張、只匯出 1 張、整張照舊、可見狀態還原。本機假 Tk 照舊停在「色階視窗不能調大小」（假 Tk 限制）。

## v2.57.0（2026-12-15）— 參數區同一類放一起、B₀ 平移的後續｜狀態：已推 pending

使用者 18:57 貼回 v2.56.1 的「可以改進的地方」5 點；18:58 補充「對準磁場中心的功能看要不要放在一起」「同一種類功能放一起比較好找」。

**第二批（19:17，v2.57.0 還沒收，併進同一版）**：使用者貼回 5 點。
- **小標題收起／展開**：小標題改成 Frame（左：`▾/▸ 名稱`，右：狀態小字），整列點一下 `_toggle_section(store, sec)`；
  `gui_settings["sec_closed"][store]` 記收起的區。`_apply_sections()` 藏 / 顯示那一區的 widget（`_section_widgets`，建參數時用 children 差集收集），
  進階設定收起時不動那些 widget（交給 `_apply_adv`；`_apply_adv` 最後一定呼叫 `_apply_sections`）。`_sec_hidden_keys` 給測試。
  快取的參數區 `ent["sections"]` 存 (heads, all, widgets, keys, store)。
- **小標題狀態**：`Result.section_status = {區名: 文字}`；`app.set_section_status()` 在畫完（不是先畫一部分）時更新，錯誤時清空。
  `_common.shift_status(v)`／`b0_status(v)`（只有磁場資料）；色圖、微分色圖、切線、疊圖、切換電流用 `b0_status`，多筆 Ic(B) 寫「每筆各自對準：n / N 筆有平移」。
- **其他頁分區**：`registry.sections({key: 區名}, [...])` 標上去；`_common` 加 `BG_SECTION`、`SLOPE_SECTION`、`FRAUN_SECTION`、`STACK_SECTION`、`STYLE_SECTION`，
  `bg_sub_param()`（非 b0）、`bg_compare_param`、`bg_R_param` 在「扣背景」，`gate_x_params` 在「閘極軸換算」。切換電流頁順序改成
  判斷方式 → B₀ → 斜率法 → 扣背景 → … → Fraunhofer；多筆 Ic(B) 斜率法移到 B₀ 後面。`app._build_params_inner`：常用／進階的分界不切開同一區
  （往後延到那一區結束；只剩一項在進階就全部放常用）。
- **點建議 B₀ 對準**：`suggest_mark` 的虛線、小字帶 `_b0_align`；`app._wrap_click` 先 `_suggest_click(event)`（小字 contains 或虛線左右 4 px）→
  `set_params({"x0": …})`。沒有切線面板（沒有 on_click）時也接一個只認建議 B₀ 的點擊。
- **批次 small_cross_pct**：`field._cross_pct(ctx, job)`：設定檔 > 介面在這個資料庫設的（per_run_settings.json `__params__` 裡任何一個 cross_pct）> 預設；
  提醒寫出門檻和來源。README、`jobs/_template.toml`（註解）、helptext FAQ、`python -m lta types` 的說明都有寫。

- **參數分區**：`registry.P` 加 `section`（同一類，上面一行小標題）、`shared`（所有功能共用同一個值）；`registry.by_section()` 把同一類排在一起
  （放在那一類第一個出現的位置）。`app._build_params_inner` 在常用 / 進階各自分區，小標題 `▪ <名稱>`，同一類在進階設定裡接著的寫「（續）」；
  只有一個參數的類別不寫小標題（例如閘極資料只剩「X 軸平移」）。📌 釘到常用的不分區。`app._section_heads`、`app._param_order` 給測試用。
  - 「對準磁場中心 B₀」（`_common.B0_SECTION`）：shift、b0_thr、x0、cross_pct、origin_line、bg_sub(b0=True)；色圖、切換電流、切線、疊圖、多筆 Ic(B)（center）。
  - 色圖另外分「色階」（range、vmin、vmax）、「右邊的切線」（cut、cut_marks、first_cut、offset、stack_auto、curve_offsets）。
- **↺ 回到不平移**：`View.revert`（磁場資料、X 軸平移有填時）；`shift_actions` 對 manual 加按鈕，`set_params({"x0": ""})`。
  跨過 0、勾自動 B₀ 的資料寫「↺ 清掉 X 軸平移（回到自動找 B₀）」，其他寫「↺ 回到不平移（原始數據）」。閘極資料不加。
- **建議 B₀ 虛線**：`map_with_cut(..., suggest=)` → `suggest_mark(ax, x)`：點虛線（gid nohover）＋「 建議 B₀」小字；只在 one_sided、有建議位置、
  「在 B₀ 畫虛線」（origin_line，標籤改了、key 不變）打勾時畫。
- **提醒門檻**：`cross_param()`（key `cross_pct`，預設 10 %，shared=True）；`cross_frac(pct)`（空白、看不懂、超出 0–50 → 預設）；
  `small_cross(B, frac)`、`load_view(..., cross=)`。共用：`app._sync_shared` 改其他設定群組的 saved_params / 變數（`_loading_params` 擋掉 Ctrl+Z 重複記），
  復原時再走一次同步，兩邊一起回來。批次用 job 的 `small_cross_pct`。
- **批次（磁場）**：`batch/jobs/field.py` 的 `_b0()`（回傳 B0、說明、有沒有平移，記一行「平移：…」）、`_log_shifts()`（好幾筆時最後列「每一筆有沒有平移：」）；
  field_map / field_dvdi_map / field_cuts 都用。順便修：只掃一邊沒平移時 field_map、field_dvdi_map 的軸名稱還寫「−B0」、檔名加 _shifted。
- **舊 matplotlib 提示**：`mathsafe.GLYPH_NOTE`；`app._guard_mathtext` 在 `fix_glyphs` 有換時說一次（`app._glyph_told`），數學式寫錯的警告優先。
- 測試：`check_b0_fallback` 加虛線、回到不平移、門檻、批次 `_b0`／`_log_shifts`；GUI 加 `_lap("同一類的參數放一起")`（順序、小標題、共用值同步＋Ctrl+Z）、
  標籤數學式那段加「舊 matplotlib 說一次」。本機假 Tk 跑到「色階視窗不能調大小」停（假 Tk 的限制，沒改之前也一樣），雲端用真的 Tk。

## v2.56.1（2026-12-15）— B₀ 平移的提示與按鈕、舊 matplotlib 方框字｜狀態：已推 pending

使用者 17:06 貼回 v2.55.2 的「可以改進的地方」4 點。另外 v2.56.0 收更新時（main 72246ed）還沒包含 c85eddf（方框字修正，推上 pending 晚了一步），
所以那一條搬到這一版（merge main 接上，不 force push）。

- `analysis2d/_common.py`：`View` 多 `shift_state`（one_sided / small_cross / auto / manual）、`b0_suggest`（只掃一邊時照樣算切換電流最大的位置，顯示單位）；
  `small_cross(B)`（跨過 0 的那邊 < 10%）、`shift_actions(v)`（「對準 B₀（X 軸平移填 …）」→ `set_params({"x0": …})`；跨過 0 很少 →「不要平移」→ `shift=False`）、
  `shift_tag(v)`（「（原始數據，沒有平移）」）。`load_view` 的 note 跟著寫。
- 色圖（量測值、微分）的標題 `run N（原始數據，沒有平移）`；色圖、微分色圖、指定位置切線、疊圖、Ic vs B 的 `Result.actions` 加 `shift_actions(v)`。
- `ic_overlay`：`center` 勾選時只掃一邊的那筆不平移，每一筆的結果行寫「只掃一邊，沒有平移」或「平移 +45.2 μT（跨過 0 的範圍很小，可能不準）」。
- 自我測試 `check_b0_fallback` 加：按鈕把 B₀ 填進 x0、標題小字、small_cross、多筆 Ic(B) 每筆說明。
- 雲端「量測電腦」那台（matplotlib 3.5）抓到兩件事：(1) pyparsing 3.1 以後和 matplotlib 3.5 的數學式不相容（`_state_stack` None）→ 那台釘 `pyparsing<3.1`
  （量測電腦的 Anaconda 是 3.0.x，error.log 裡數學式能正常解析）；`fix_glyphs` 換之前也先 `ok()`，這台畫不了數學式就不換。
  (2) 「套到同類」照軸名稱記範圍，舊 matplotlib 畫完軸名稱被換成 `B$_{0}$`，前後對不上 → `app._axis_key`（`safe_glyphs` 正規化）存、找、取消都用它（舊的 key 也找得到）。

## v2.56.0（2026-12-15，Yeep Hub 對話）— 磁場單位可以選｜狀態：已推 pending

- **（另一個對話，併進還沒收的 v2.56.0）舊 matplotlib 的方框字**：使用者 17:04 截圖量測電腦 run 37 的 X 軸「B⊥ − B₀ (μT)」畫成「B⊥ □ B□ (μT)」，
  「不用翻譯英文沒關係」。matplotlib 3.6 以後主字型沒有的字會借別的字型畫，3.5（量測電腦 Anaconda）不會 → 「−」（U+2212）、「₀」（下標）變方框。
  `core/mathsafe.py`：`needs_glyph_fix()`（matplotlib < 3.6；`FORCE_GLYPH_FIX` 給測試）、`safe_glyphs`（數學式外面「−」→「-」、₀…₉ → `$_{0}$`；
  $ 不成對就換成一般數字）、`fix_glyphs(fig)`。`app._guard_mathtext`（每次畫）、`_export_figure_inner`（存圖）、縮圖都先跑。`check_mathsafe` 加測試。

使用者 16:54（截圖：run 36 的色圖，X 軸 B⊥ (μT)、0→1 mT）：「磁場的大小也要能更改 mT、μT 等等」。接在另一個對話的 v2.55.2（還沒收）後面，說明搬到 history。
- `core/measurement.py`：`FIELD_CHOICES`（自動／nT／μT／mT／T）；`UNIT_OVERRIDE` 本來就是照基本單位（電流 "A"），磁場用 "T"（磁場軸一律存 T，`is_field`）。溫度是 "K"，不受影響。
- `gui/app.py`：通用設定那一列「電流單位」旁邊多「磁場單位」下拉（`gen_vars["bunit"]`、`gen_widgets["bunit"]`、設定存 `field_unit`）；`_apply_current_unit` 兩個一起套；
  `_on_field_unit`（存設定、套用、重畫 run 清單 `_fill_tree`（「B 範圍」欄跟著換）、重畫圖）；`_on_current_unit` 也重畫 run 清單。
  「套到同類」的範圍是照軸名稱（例如 `B⊥ (μT)`）記的：換單位後名稱不同，不會把 μT 的數字套到 mT 的軸上。
- `helptext.py` 提到磁場單位。自我測試 `check_field_unit`（「磁場單位（nT／μT／mT／T）：所有圖和 run 清單照它」）：色圖的軸、run 清單的範圍、電流單位各自管、溫度不受影響。
- 測試：本機完整自我測試全過（1920×1080 的虛擬螢幕；沙盒預設 640×480 的「真正的啟動流程」本來就會 BadAlloc，和這版無關）。

## v2.55.2（2026-12-15）— 磁場只掃一邊不自動對準 B₀｜狀態：已推 pending

使用者 16:41：run 36（B⊥ 0 → 1 mT）被「以切換電流最大處為慢軸原點」平移了 45 μT，但只掃一邊本來就判斷不了；
16:43：「只有掃場範圍有過 0（例如 −1 ~ 1 mT）才需要判斷 B 的偏移量，要看原始數據決定」。

- `analysis2d/_common.one_sided(B)`：原始慢軸沒有跨過 0（容許跨過去的那邊不到整段 2% 的雜訊）→ True。
- `load_view(shift=True)`：磁場、I→V、`one_sided` → 不找 B₀、origin 0，note 寫「只掃一邊（0 → 1 mT，沒有跨過 0），找不出對稱中心 B₀：原點照量測的」。
  手動「X 軸平移」優先順序不變。色圖、切線、切換電流、疊圖都經過 `load_view`。
- 批次 `batch/jobs/field.py`（三個 job）：`shift_B0` 也先看 `one_sided`，log「磁場只掃一邊，不平移」。
- 四個分析的 `P("shift")` 加 tip、helptext FAQ 補一句。
- 自我測試 `check_b0_fallback` 加：`one_sided` 各種範圍、0 → 1 mT 的 `load_view` / `value_map` 不平移、跨過 0 的照舊平移。

## v2.55.1（2026-12-15，量測電腦開不起來）— 啟動順序、數學式寫錯不再整個出錯｜狀態：已推 pending

使用者 13:54：量測電腦（`D:\LowTempAnalysis-main`，Anaconda3 Python 3.9，用自動更新收到 v2.55.0）X 標籤在「改標籤名稱」打成
`V$_\mathrm BG}$ (V)`（少一個 {）→ 這個分析每一筆都「發生錯誤」；之後用工作列釘選的圖示開，完全開不起來（工作管理員也沒有）。
`crash.log` 最後的「啟動」停在 13:32；用 cmd 跑 `python -m lta app` 看到 `ImportError: DLL load failed while importing _sqlite3`。

- **啟動順序**（`lta/gui/launcher.py` `main`）：以前先 `_open_request`（import `core/openrun` → `sqlite3`）才 `setup_environment()`（補 Anaconda 的
  `Library\bin` 等 DLL 路徑）。用 `run_analysis.bat` 開時 bat 已經設好 PATH 所以沒事；釘選圖示（RelaunchCommand = pythonw LowTempAnalysis.pyw）、
  直接雙擊 `.pyw` 沒經過 bat → sqlite3 載入失敗 → pythonw 安靜結束。現在 `setup_environment()` 一定最先做；`_open_request` 出錯用 `_startup_failed`
  寫 `error.log`（「啟動前」）＋ Windows 訊息框。`check_mathsafe` 檢查 main 裡的順序。
- **數學式寫錯**（`lta/core/mathsafe.py`，新）：`ok`（用 `cbook.is_math_text` 判斷是不是數學式，再用 `MathTextParser` 試；有快取）、`plain`（$ → \$）、
  `sanitize(fig)`（整張圖的 Text 都檢查，看不懂的換成一般文字）。`app._draw_now` 先 `_guard_mathtext`，換掉的在狀態列提醒（`after(1)`，等「完成：」之後）。
  「改標籤名稱」（`_rename_label`）、「改圖例名稱」、「標題、軸標籤與範圍」（`edit_labels.apply` 回傳 False）寫錯不存，紅字說怎麼改。
- **圖畫不出來時**：「✎ 標題、軸標籤與範圍」以前只在狀態列說「先畫出圖」（看起來沒反應）；現在這個分析有存標題/標籤/範圍就問要不要全部恢復自動再畫。
- 自我測試：`check_mathsafe`、GUI `_lap("標籤數學式寫錯")`。
- **改在哪裡**（使用者 14:23「按確定所有圖的軸都會被改；有時只想改同類型或單一張」）：`labels[分析]["plots"]["runs:16"]` 放「只有這張圖」的
  `suptitle` / `axes[k].title|xlabel|ylabel|zlabel`（`_plot_key`、`_plot_labels`、`_drop_plot_labels`），`_apply_labels`、`_suptitle_for` 最後套用（最優先）。
  `_rename_label`、`edit_labels` 多一排「只有這張圖（run …）／「分析」的所有圖」（`gui_settings["label_scope"]` 記住，預設 plot）；選「所有圖」會把這張圖
  自己的同一個標籤拿掉。「只有這張圖」只存和這個分析不一樣的。範圍（xlim/ylim）照舊是整個分析。參數改名（所有圖）照舊在 `edit_gate_roles`。
- **新量測在別的分類**（使用者 14:25「量測的 data 沒有即時更新」：其實讀到了 28/28，run 27、28 是 2D 電場×電流，人在 1D）：`refresh` 把不在目前
  分類 / 量測方式的新 run 記在 `_fresh_runs`，狀態列寫「run 27, 28 在「2D 電場 × 電流」」；`_update_conditions` 在那一格、量測方式加「🆕 N」，看過就拿掉。
- **舊 matplotlib**（使用者 14:29 量測電腦 2D 色圖 `'Axes' object has no attribute 'get_subplotspec'`；量測電腦 Anaconda 是 matplotlib 3.5）：
  `gui/panels.spec_of(ax)`（沒有這個方法 → None）取代直接呼叫；雲端「量測電腦」那一台改 `matplotlib>=3.5,<3.6`。
  matplotlib 3.5 也沒有 `Colormap.resampled`：`core/common.cmap_n(名稱, n)`（有就 resampled，沒有用 `_resample`），切線、批次 iv/field/tseries 改用它。
- 自我測試：`_lap("標籤改在哪裡")`、`_lap("新量測在別的分類")`。
- 給量測電腦的暫時解法（已告訴使用者）：用 `run_analysis.bat` 開；`<db 資料夾>\01 Figure\gui\per_run_settings.json` 把 `mathrm BG}` 換成 `mathrm{BG}`。

## v2.55.0（2026-12-15，Yeep Hub 對話）— 跟著 Yeep Hub 的外觀、把樣品傳給 Magic Tool｜狀態：已推 pending

使用者 10:49 貼回改進清單（第 3、4 項）。2.54.0 還沒收，接在它後面（說明搬到 history）。同一批：yeep-core 1.7.0、Yeep Hub v0.18.0、Magic Tool v0.65.0。

- `lta/core` 重新複製 yeep-core 1.7.0（yeepmsg 多 `forget_taken`、`clear_prefs`）；docs/shared-code.md 的 yeepmsg 指紋、「另一邊」改成 Magic Tool 也有在用（Magic Tool 那份一起改）。
- 共用外觀：`gui/app.py` 的 `shared_prefs`／`look_settings`／`apply_look`（`prepare` 和 `rebuild` 都走它；`_LOOK` 記這次套用的 prefs 的 t）。
  深淺色和自己的不一樣才換基準色（深 `SHARED_DARK_BASE`、淺 `SHARED_LIGHT_BASE`），字大小乘在介面大小上；**存檔的設定不改**。
  `_check_inbox`（打開、回到前面，2 秒最多一次）順便 `_check_shared_look`：prefs 的 t 變了 → `after_idle` 重建一次、狀態列說。舊的 App（重建過）不再收（`_dead`）。
  自我測試（沒設 YEEPHUB_STATUS_DIR）不讀這台電腦的共用設定。
- 把樣品傳給 Magic Tool：`send_sample_to_magictool`／`current_sample`；圖的「⋯」多一項（看不出樣品編號就灰掉）。只傳 `{"sample": …}`。
  Magic Tool 不會被叫起來（LowTempAnalysis 不碰 Yeep Hub 的內部），打開或切過去時才收。
- 自我測試「沒有網路」那一項加：傳給 Magic Tool、看不出樣品編號時警告、`look_settings` 四種情況、prefs 開／沒變／關的重建次數。

## v2.54.0（2026-12-15，Yeep Hub 對話）— 軟體之間：收別的軟體傳來的訊息（帶資料打開、新版發佈）｜狀態：已推 pending

- **整張圖的標題預設用資料名稱**（另一個對話，使用者 2026-12-15 11:01「每個 data 都會有名稱，標題先預設 data 標題、可以修改」；併進還沒收的 v2.54.0，
  因為 `claim/v2.55.0` 有別的對話佔著）：
  - `app.auto_title(items)`：選的資料實驗描述都一樣 → 那個名稱；不一樣或沒有 → 空白；`gui_settings["auto_title"]`（預設開）關掉 → 空白。
  - `app._suptitle_for(a, items)` → (顯示的, 自動的, 有沒有改過)。存的 `labels[分析]["suptitle"]` 剛好是這個資料庫**別筆**資料的名稱 → 當成沒改
    （以前標題要自己打名稱，存的是「依資料庫、分析」，換一筆資料標題就錯了）。
  - `_apply_labels(a, items)`：改過的照舊；沒改過、功能自己沒有標題（`res.title`）→ `fig.suptitle(資料名稱, fontsize=11)`。
  - `edit_labels`：整張圖的標題先填好（改過的或資料名稱），下面一行「資料名稱：…」「↺ 用資料名稱」「沒填時用資料名稱當標題（所有圖）」；
    存的時候和資料名稱一樣就存空白（之後換資料會跟著換）。「全部恢復自動」→ 資料名稱。圖上點兩下改標題（`_rename_label`）一樣。
  - 自我測試 `_lap("整張圖的標題用資料名稱")`。

使用者 2026-12-14 22:55「軟體間溝通流暢」清單 21～30、12-15 09:15「繼續」。2.53.1 還沒收，併進這一版（release.json 的說明合在一起）。

- `lta/core` 重新複製 yeep-core 1.6.0，`--modules` 多 `yeepmsg`（`selftest.YEEP_CORE_MODULES`、CLAUDE.md／AGENTS.md、docs/shared-code.md 一起改；
  **Magic Tool 的 docs/shared-code.md 還沒改**，等它那邊「切頁變快」的對話推完再補，兩邊要一樣）。
- `lta/gui/app.py`：`_check_inbox`（打開 1.5 秒後、視窗回到前面時，最多 2 秒一次，不輪詢）、`_find_db`（只比對 `_db_paths` 裡已經知道的資料庫：db 名字＋資料夾名，
  或名字裡有 sample 的最新一個）、`_handle_message`（open／updated／note）、`_select_pending_run`（開好資料庫後選 run，`_finish_open` 裡排）。
- `_hub_status`：context 多 `sample`（檔名開頭像樣品編號才放，`SAMPLE_IN_NAME`）。`_check_inbox` 第一次時 `yeepmsg.announce`（Yeep Hub 體檢比對訊息格式）。
- 雲端第一次沒過：hubstatus 指紋和 docs/shared-code.md 不一樣（yeep-core 1.6.0 一開始改了 hubstatus）→ yeep-core 改回不動 hubstatus、改用 `announce`；
  `check_user_paths` 的 allowed 加 `yeepmsg.py`（和 hubstatus 一樣要算 `%LOCALAPPDATA%\Yeep`）；shared-code.md 加 yeepmsg 那一列。
- `lta/ai/tools.py specs`：每個工具多 `annotations.readOnlyHint`（Yeep Hub v0.17.0 的 AI 連線只轉只能看的）。
- 自我測試「沒有網路」多一段：假的 App 收三封訊息（找得到、找不到、新版），`readOnlyHint`。本機 `--only 沒有網路` 通過。

## v2.53.1（2026-12-15，Yeep Hub 對話）— 用完的 claim 分支由 GitHub Actions 自動刪｜狀態：已推 pending

使用者 00:10「除了 Tallomi 都加上去吧」：Claude 在雲端刪不了分支（代理擋，HTTP 403），`claim/` 分支一直留著要使用者手動刪。只加 CI，軟體本身沒有改。

- `.github/workflows/claim-cleanup.yml`、`.github/claim_cleanup.py`（各 Yeep repo 同一份，測試在 Yeep Hub 的 `tests/test_claim_cleanup.py`）：每次推 pending／發佈到 main 時，
  從 commit 第一行找出最大的版本號，`claim/<版本>` ≤ 它的刪掉，比較大的（別的對話正在做的）留著；只碰 `claim/x.y.z`，`claude/*`、main、pending 都不動。
- CLAUDE.md／AGENTS.md 的多對話規則改成「推上 pending 之後由 Actions 自動刪」。release.json 2.53.1。

## v2.53.0（2026-12-14，推到 pending）— 加進 Claude Desktop 前先檢查、收更新留下最後幾行（yeep-core 1.5.0）

使用者 20:45 貼回 Yeep Hub 的改進清單第 3、4 項（這兩項在 LowTempAnalysis 的部分）。

- `lta/core` 重新複製 yeep-core 1.5.0，`--modules` 多 `mcpconfig`（`selftest.YEEP_CORE_MODULES`、CLAUDE.md／AGENTS.md、`docs/shared-code.md` 跟著改；shared-code.md 和 Magic Tool 一起改）。
- `lta/ai/mcp_server.py`：`desktop_config_path`／`add_to_desktop_config` 改用 `mcpconfig`（只動自己那一項、留 .bak、寫完再讀確認、Store 版位置），多 `desktop_has_us`。
- `lta/gui/ai_ui.py` `_add_desktop`：先 `claude_running()`，Claude Desktop 開著就請你先完全結束（它開著會把設定存回去、蓋掉剛加的；2026-12-14 Yeep Hub 就是這樣）。
- `lta/updater.receive`：印出來的最後幾行存進 `.git/yeep-receive.json`（`RM.finish(tail=)`）。Yeep Hub v0.11.0 起在卡片、通知、AI 說原因。
- 22:16 追加（Yeep Hub 清單第 2 項）：`updater.confirmed_in_hub()`——`YEEP_RECEIVE_BY=yeephub` 而且 `YEEP_RECEIVE_CONFIRMED=1`（Yeep Hub 按「收更新」前問過你，不是 AI 叫的）
  就不再問「收下並發佈？」，Yeep Hub 可以在背景收（Yeep Hub 看到 `lta/updater.py` 裡有 `YEEP_RECEIVE_CONFIRMED` 才在背景收，所以舊版的收更新照舊開視窗）。
  直接在資料夾雙擊照舊問。`receive` 的 `ask` 讀到檔尾（背景沒有人回答）當成空白：「強制上傳？」那一題空白＝取消。
- 自我測試：網路那一項多「收更新留下最後幾行」「加進 Claude Desktop 不動別的設定」。

## v2.52.0（已發佈）— yeep.json、Yeep Hub 卡片的即時數據（yeep-core 1.1.1 hubstatus）

- 16:44 追加：推 pending 之前的檢查 `tools/prepush.py`（yeep-core 1.3.0 `prepush` 重新複製）：版本號要比 main 新（收過的版號不再推）、接在最新的 pending 和 main 後面。CLAUDE.md／AGENTS.md 加一條。只給 Claude 推之前用，不影響軟體本身。

- 13:15 追加：yeep-core 1.3.0 receivemark 多一次性標記（Mac 的 Yeep Hub 用 Terminal 開 .command，環境變數傳不過去；`by_now(folder=)` 讀、`start` 用過就刪），重新複製。

- **收更新兩邊互相提醒**（使用者 12:29、12:35：資料夾收更新保留，以後可能從 Yeep Hub 或各自收，一邊收時互相提醒）：
  yeep-core 1.3.0 `receivemark` 重新 vendor 進 `lta/core`（`YEEP_CORE_MODULES` 8 個、`docs/shared-code.md` 兩個 repo 一起加一列）。
  `updater.receive` 包一層：開始 `RM.start`（Yeep Hub 或另一個視窗正在收 → 不開始）、印「上次收更新」、結束 `finish`／沒東西可收 `cancel`；原本的流程改名 `_receive(out=)`。
  自我測試 `check_netstate` 多測正在收會擋、對方收完會說、沒東西可收不蓋掉。CLAUDE.md／AGENTS.md 加「收更新兩種收法都要能用，而且互相提醒」。

接在 main 的 048816d（v2.51.0 簽章）後面；pending 比 main 舊、沒有未發佈的工作。`claim/v2.51.0` 是舊的（v2.51.0 已發佈），請使用者在 GitHub 的 Branches 頁刪。
這版沒推 `claim/v2.52.0`：Claude 的環境刪不了 GitHub 上的分支，推了會留一個要使用者手動刪的；同一個對話一次只做一個軟體。

- 使用者 2026-12-14：每個 Yeep 軟體放一份 `yeep.json`，並寫即時數據給 Yeep Hub 的卡片（LowTempAnalysis：最近分析的檔）。格式見 YeepHub 的 `docs/integration.md`。
- `yeep.json`（新，repo 最上層）：YeepHub 的 `tools/make_yeep_json.py lowtempanalysis` 產生；git 追蹤 → 自動進簽章 manifest、裝好的資料夾也有。
- **共用程式**：yeep-core 1.1.0 新增 `hubstatus.py`（1.1.1 只補說明的「依賴」，Magic Tool 的測試要求）；`python <yeep-core>/tools/vendor.py lta/core --no-init --modules tmpfiles,testtiming,netstate,sharedqueue,helprefs,hubstatus`
  重新複製（其他五個指紋沒變）。`selftest.YEEP_CORE_MODULES` 加 hubstatus；`check_user_paths` 的 allowed 加 hubstatus.py（它寫的是共用的 `%LOCALAPPDATA%\Yeep\status`，跟 netstate 一樣）。
  `docs/shared-code.md` 加一列、改「六個」、紀錄一筆（**和 Magic Tool 那份一起改**；Magic Tool 的 v0.64.0 還沒收，併進那一版）。
- `lta/gui/app.py`：`_hub_status(a, items)`，在 `_show` 畫完（狀態列「完成：…」之後）呼叫：items = 最近分析（檔名）、分析（1D／2D + 分析名稱）、run；
  line = 一行摘要加時間；context = `run`、`db`（檔名不含副檔名，只在字元是 Yeep Hub 接受的那些時才放）給 Yeep Hub 外掛的 `{db}`、`{run}` 用。
  `LTA_SELFTEST` 而且沒設 `YEEPHUB_STATUS_DIR` 時不寫（screenshot、perf 也設 LTA_SELFTEST）；任何錯誤都不影響畫圖。
- `selftest.main`：`YEEPHUB_STATUS_DIR` 指到這次測試的暫存資料夾，結束還原。GUI 自我測試新段落 `_lap("Yeep Hub 卡片的即時數據")`：
  畫完圖後讀回來檢查內容、位置在暫存資料夾裡、拿掉環境變數時不寫。
- 追加（同一版、還沒收；使用者 11:14 的清單）：context 多 `folder` = .db 所在資料夾的**名稱**（不是完整路徑；字元不在 Yeep Hub 接受的範圍就不放），外掛可以寫 `D:\\Data\\{folder}`。GUI 自我測試多檢查一行。
- 追加（使用者 11:39 從 Yeep Hub 收 v2.52.0，雲端還在跑，等了 83 秒就「讀不到 GitHub 上的測試結果」停了）：原因多半是沒登入的 GitHub API 一小時只有 60 次，Yeep Hub（每個軟體查 check-runs、compare）和收更新每 20 秒查一次一起用。`updater.wait_for_ci`：連續讀不到 6 次才放棄（中間讀到一次就重算；以前累計 3 次）、每 30 秒查一次（以前 20）；`ci_report` 認得 HTTP 403／429 + `X-RateLimit-Remaining: 0` → `ratelimit`，等到 `X-RateLimit-Reset`（在 20 分鐘內）再查，等不到就說幾點再收（`explain_ci`）。自我測試「發佈前 GitHub 測試把關」多兩段。
- 追加（使用者 12:03 收 Yeep Hub 也遇到「rate limit exceeded」，同意借用已登入的 GitHub 帳號）：yeep-core 1.2.0 `ghauth` 重新複製（`--modules …,hubstatus,ghauth`）；`updater._get` 對 api.github.com 加 Authorization、401 就不借用再試；`remote_commit` 改用 `_get`。自我測試設 `YEEP_NO_GH_TOKEN=1`（結束還原）、`YEEP_CORE_MODULES` 加 ghauth。`docs/shared-code.md` 加一列（和 Magic Tool 那份一樣）。
- release.json：v2.52.0（`updater.push_history`）。
- 測試：本機完整自我測試（含開視窗，Linux + xvfb + Python 3.12）全部通過；雲端四個平台見 Actions。
- 追加：yeep-core 1.1.1（hubstatus 只補說明的「依賴」，程式沒變）重新複製、shared-code.md 指紋改 `711471654183`；`--only yeep,共用,使用者資料夾` 通過（1.1.0 時已跑過完整自我測試）。

## v2.51.0（推到 pending，等使用者收更新）

接在 main 的 4171025（v2.50.0 簽章）後面；pending（3f6caaa）比 main 舊、已經收過，沒有未發佈的工作。
整合第 1、2 階段（使用者 2026-12-12「開始整合」，主對話派的整合任務）；開工時推 `claim/v2.51.0` 佔版本號，推上 pending 後刪掉。

**第 2 階段：共用程式改從 yeep-core 複製（yeep-core 1.0.0）**
- 共用程式的正本搬到獨立 repo `Yeep112/yeep-core`（private，1.0.0，從 Magic Tool v0.63.0 的 `magic/yeep_core/` 原封不動抽出，指紋都沒變）。
  這邊用 `python <yeep-core>/tools/vendor.py lta/core --no-init --modules tmpfiles,testtiming,netstate,sharedqueue,helprefs` 重新複製，
  五個檔內容沒變，多了 `lta/core/_yeep_core.json`（版本、來源、每個檔的指紋；git 追蹤 → 自動進簽章 manifest）。
- 自我測試：`yeep_core_problems(names)`（`selftest.py`）比對 `_yeep_core.json` 和 `docs/shared-code.md` 的指紋，取代原本四個地方各自比對 shared-code.md；
  被直接改 → 「不要直接改複製來的檔，先改 Yeep112/yeep-core、發新版本，再用它的 tools/vendor.py 重新複製」。
  新項目 `check_yeep_core`：五個都列在 manifest、假裝改一個抓得到、manifest 不見抓得到、`_yeep_core.json` 沒被 .gitignore 擋。
- `docs/shared-code.md` 整份換成整合任務給的版本（和 Magic Tool 那份一模一樣，沒改文字）；`tools/check_shared_remote.py` 照樣通過。
- `CLAUDE.md` / `AGENTS.md`「和 Magic Tool 共用的程式碼」改成：正本在 yeep-core，`lta/core/` 是複製的固定版本。
- Magic Tool 那邊同時由另一個對話換成 yeep-core 整包（它的 worklog 記它的）。
- **Mac 使用者資料夾統一**（整合規劃說「Mac 路徑有兩種」，實際是四種）：以前沒有 `%LOCALAPPDATA%` 時各檔案自己算——
  `~/.local/share/LowTempAnalysis`（runner、AI、perflog）、工具資料夾 `logs/`（launcher、names：介面設定、記錄）、
  `~/LowTempAnalysis`（簽章私鑰、說明圖、範例資料庫）、`~/Library/Application Support`（自我測試計時）。
  新增 `lta/core/paths.py`：`user_dir()` = `%LOCALAPPDATA%\LowTempAnalysis`（Windows 不變）／Mac `~/Library/Application Support/LowTempAnalysis`／
  其他 `~/.local/share/LowTempAnalysis`；第一次用時把舊位置的檔案**複製**過來（新位置已有的不蓋、舊的不刪、工具資料夾 logs/ 只搬小檔），
  留 `.paths_migrated` 只做一次。`launcher.log_dir`、`names._settings_path`、`runner.user_dir`、`ai.info_path`、`perflog.log_path`、
  `signing.key_path`（新位置沒有、舊的有就用舊的）、`examples.cache_dir/demo_path`、`selftest.times_path` 都改用它。
  測試 `check_user_paths`（假的 home 模擬 Mac 搬移、只搬一次、程式裡不能再自己組路徑）。

**第 1 階段：規則修正**
- **游標放最後**（使用者 2026-12-11 的規則）：`widgets.install_cursor_end(root)`（`prepare()` 呼叫）用 `bind_class` 把 `<FocusIn>` 套到
  Entry / TEntry / Spinbox / TSpinbox / TCombobox / Text（after_idle：等滑鼠點下去的預設動作做完才把游標移到最後、清掉全選、`xview_moveto(1)`；
  唯讀、disabled 的不動）。之前只有搜尋框的歷史選單會 `icursor("end")`。
  GUI 測試 `_lap("輸入框游標放最後")`：`cursor_end_problems()` 點進主視窗每個可以打字的輸入框、真的用滑鼠點搜尋框最前面；
  「說明對照介面」那段也檢查設定視窗全部分頁的輸入框。
- **「≡ 文字結果」整列可點**：標題、說明文字、列的空白處都綁 `toggle_text`（展開 ↔ 收起；以前展開後點說明文字沒反應）；
  展開時說明寫「▾ 點這一列收起（拖曳上方分隔線可以放大）」。GUI 測試 `_lap("文字結果整列可點")`。
- 兩條規則寫進 `CLAUDE.md` / `AGENTS.md` 固定規則；「好幾個對話同時更新」整節（整合任務給的原文）加在固定規則後面；worklog 加「## 進行中」。

**第 1 階段：⚡ 快速改善**
- **開 .db 不再 count(*)**（`core/db.py`）：`table_rows(con, table)` 用 `select max(rowid)`（qcodes 結果表只往後加、id 從 1 連號，等於筆數；
  只讀 B-tree 最後一頁），WITHOUT ROWID 的表才退回 count(*)。`n_points` 的用途（清單點數、縮圖快取 key、偵測 run 變長、min_points、重複取最多點）都要的是筆數，結果一樣。
  測試 `check_point_counts`：每筆和 count(*) 一樣、開檔時沒有任何 count(、WITHOUT ROWID 和不存在的表。
- **色階、一組切線視窗可以調大小 + 捲動**（`clim_ui.py`、`cuts_ui.py`）：按鈕列固定在最下面，其他放 `ScrollFrame`；
  新的 `widgets.fit_scroll_dialog(win, sf, bottom, place)`：剛好包住內容但不超過螢幕 88%、`resizable(True, True)`、minsize。
  `series_dialog` 回傳視窗（測試用）。GUI 測試 `_dialog_fits`：能調大小、一開始包住內容、拖很小時按鈕還在、內容能捲。兩個檔案補 `from __future__ import annotations`。
- **批次圖檔預設 png**：`settings.example.toml`、`batch/context.py`、設定視窗的預設都改 png（下拉選單 png 排第一）；
  已經有 `settings.toml` 的照舊（範本複製來的 `jpg` 和自己選的 `jpg` 分不出來，所以一律照舊；要換在 ⚙ 設定 → 資料與輸出）。GUI 的「存圖」本來就預設 png。
  測試 `check_fig_format`。
- **外部擴充資料夾**（自動更新會整個換掉 `lta\`，同事自己加的分析會消失）：`registry.plugin_dir()` = `user_dir()/plugins`；
  `load_analyses()` 最後 `load_plugins()`：載入每個不以 `_` 開頭的 `.py`（模組名 `lta_plugins.*`），壞掉的（語法錯、import 錯、和內建參數衝突）
  只略過那一個並還原 ANALYSES，記在 `PLUGIN_ERRORS`；App 開啟 3 秒後 `_plugin_notice` 在狀態列說哪個檔、什麼錯。
  ⚙ 設定 → 啟動與安裝：多一行「外部擴充」位置和「開啟外部擴充資料夾」按鈕；Ctrl+K「開啟外部擴充資料夾」（`helptext.ACTIONS` `plugins` → `app.open_plugin_dir`）。
  `擴充指南.md` 加 4.1（位置、import 要寫完整、錯誤怎麼顯示、同名會取代內建）。測試 `check_plugins`。

**測試**：開發途中 `--only`；推之前本機完整 `python -m lta selftest`（xvfb，含 GUI）、`--no-gui`、截圖 1366×768 125% / 150%、`tools/check_shared_remote.py`。
雲端上一次 full：每次推 pending 都是四台全部（public repo）。

**還沒做**：
- 已經有 `settings.toml` 的電腦批次圖檔還是 jpg（分不出是不是自己選的）；要的話在設定改一次。
- 外部擴充只支援單一 `.py`（不支援資料夾 / 套件）；擴充沒有自己的自我測試。
- `numbering.py` 這邊還是沒用（之後做「樣品資料夾」時用 vendor 多複製一個）。

## v2.50.0（已發佈：4171025 v2.50.0 簽章）

接在 main 的 d182d92（v2.49.0 簽章）後面；pending 上沒有未發佈的工作。使用者 12-12 13:11「可以更新了」（上一輪提的 6 + 4 項）。

- **📋 待同步清單**（`lta/gui/queue_dialog.py`，新）：狀態列右下角選單第一項、Ctrl+K「待同步清單」（`helptext.ACTIONS` 的 `queue_list` → `app.open_queue`）。
  Treeview 列出排隊的 Telegram 通知（時間、種類、內容；合併過的寫「N 則合併」）：⇪ 全部送出（`sync_now()`）、⇪ 送出選的（`sync_now(ids=…)`）、
  ✕ 刪除選的（先問；`telegram.remove(ids)`）、離線模式勾選；下面列出同一台電腦 Magic Tool 排隊的（共用摘要，只能看）。
  按鈕放最下面、內容可以捲動；`_refresh_net` 時清單開著就 `fill()`。
- **手動送出規則和 Magic Tool 一樣**：本來就是離線模式下按「立刻同步」也送（送完還是離線模式）；Magic Tool 這次改成一樣。
- **共用的待同步摘要** `lta/core/sharedqueue.py`（和 Magic Tool `magic/yeep_core/sharedqueue.py` 一模一樣，正本在 Magic Tool）：
  `app._share_queue()`（`_refresh_net` 時，內容變了才寫）寫 `%LOCALAPPDATA%\Yeep\queues\lta.json`；滑鼠提示寫「同一台電腦：Magic Tool 有 N 筆待送」。
- **恢復提示**：`_net_flash(text)` 讓狀態列右下角顯示「🌐 已連線，補送 N 筆」約 8 秒（`sync_now` 補傳成功、`_flush_telegram` 自動補傳成功時）。
- **排太久提醒**：Telegram 通知排超過 7 天 → 狀態列提醒一次（`sharedqueue.remind_due`，同一批只提醒一次，`queues/lta.remind.json`），清單上面也寫著。
- **Telegram 排隊上限**（`lta/core/telegram.py`）：`OUTBOX_MAX` 50 → 200，超過時最舊的 `merge()` 成一則摘要（`merged` 則數、`titles`，`queued()` 照實際則數算）；
  補傳時超過 3 天的合併成一則「離線時排了超過 3 天的 N 則通知」（以前直接丟掉）。每則有 `id`（舊的沒有就用時間補），
  `items()` / `remove(ids)` / `flush(ids=…)` / `summary_items()` 給清單和共用摘要用。
- **說明對照介面** `lta/core/helprefs.py`（共用）：GUI 自我測試「說明對照介面」段落打開設定視窗、建好所有分頁，收集每個分頁的字，
  掃 `lta/` 原始碼裡「⚙ 設定 → 分頁 →「選項」」：分頁不存在、選項找不到就失敗。
- **CI 互相比對共用指紋**：`tools/check_shared_remote.py`（兩個 repo 一模一樣）讀 Magic Tool main / pending 的 `docs/shared-code.md`，
  這邊共用檔案的指紋要和其中一個一樣；Magic Tool 還沒有的模組略過；讀不到只提醒。`test.yml` 在「Windows · Python 3.13」那一台跑。
- 測試：`check_sharedqueue`（摘要、7 天只提醒一次、說明對照、兩份指紋）、`check_telegram`（3 天合併、200 上限合併、只送選的、刪除）、
  GUI `_lap("待同步清單")`、`_lap("說明對照介面")`。
- Magic Tool 同時記在它的 v0.63.0 worklog（共用 `sharedqueue.py`、`helprefs.py`、`check_shared_remote.py`）。

## v2.49.0（推到 pending，等使用者收更新）

接在 main 的 40150ab（v2.48.0 簽章）後面（本來接在 v2.48.0 後面做，使用者先收了 v2.48.0，所以 rebase 並換成下一個版本號）。

- **分段計時、兩邊共用、列出項目**（2026-12-11 02:00 使用者要求）：
  - Magic Tool 另一個對話先做了更細的計時（每個 `_gui_` 測試各自計時、巢狀扣掉裡面的）；抽成共用的 `testtiming.py`
    （正本 Magic Tool `magic/yeep_core/testtiming.py`，這邊複製成 `lta/core/testtiming.py`，記在 `docs/shared-code.md`，自我測試比對指紋）。
    這邊原本自己寫的計時（Report 的 prev / ticker / slowest、`_fmt_dur`、`load_times` / `save_times`）全部換成它。
  - 「軟體視窗：開啟並畫圖」用 `_lap("名稱")` 分成 35 段（`run_gui` 的 `go()` 裡每個頂層註解前面自動插一行，名稱取註解開頭；
    第一段「開啟軟體、每個分析畫一次」在 `go_timed` 開頭；`Report.check` 結束時 `lap_end`）。新加介面測試的段落也要加 `_lap`。
  - 預計時間：照上次每一段的時間扣掉這次做完的，再乘這次比上次快慢（0.5 ～ 2 倍），每做完一段、最多每 45 秒印一次（不用背景執行緒了）。
    只有整套跑、全部通過才存時間（舊格式也讀得懂；key 改成 `check:名稱`、`gui:段落`，所以第一次的預計時間不準，跑過一次就好）。
  - `python -m lta selftest --list`（`list_items`）：列出 `rep.check("…")` 和 `_lap("…")` 的名稱（`item_names` 從原始碼找），
    加上上次整套跑才知道的名稱（例如每個分析功能一項），附上次花多久。`--only` 選到其中一段時跑整個開視窗的測試（`check(..., also=段落)`）。
  - Magic Tool 同時記在它的 v0.62.0 worklog（`--list`、selftest 改用 `yeep_core/testtiming.py`）。

- **離線模式、狀態列常駐網路狀態、收更新先看網路**（2026-12-11 12:46 使用者要求）：
  - `lta/core/netstate.py` 換成和 Magic Tool 共用的一份（正本 `magic/yeep_core/netstate.py`；原本這邊 v2.47 寫的搬過去加了離線模式）：
    `offline_mode` / `set_offline_mode`（`%LOCALAPPDATA%\Yeep\network.json`，只改 offline；`YEEP_NETWORK` 測試用）、`MODE_MSG`、
    `state_text`，`is_offline_error` 也認得別的套件包過一層的連線錯誤。記在 `docs/shared-code.md`，自我測試比對指紋。
    Magic Tool v0.63.0 的離線模式（另一個對話做的待送清單）也跟著這個共用開關。
  - `app.py`：`offline_mode()` / `set_offline_mode()`、`sync_now()`（立刻補傳 Telegram）、狀態列右下角 `net_lab`
    （「🌐 已連線 / 🌐 離線 / ✈ 離線模式・N 筆待同步」，`_refresh_net` 每 30 秒；點一下 `net_menu`：離線模式、立刻同步、檢查網路）、
    開軟體 5 秒後 `_net_start`（看一次網路）。離線模式時：`check_update(manual=False)` 不查、`_probe_network` 不自動試、
    `_flush_telegram` 不補傳、AI 連線不看網路、Telegram `deliver(offline_mode=…)` 直接排隊不連網。
  - `core/telegram.py`：`deliver(..., offline_mode=None)`（None = 看共用開關）、`_enqueue`。
  - `settings_dialog.py`「更新」分頁：「✈ 離線模式」勾選框（馬上生效）+ 說明；`helptext.ACTIONS` + `guide.py`（Ctrl+K 搜「離線」「同步」）。
  - `updater.receive`：開始前 `NS.probe`，沒網路 → 「現在離線，連上網路再收」，資料夾不動。
  - selftest `main` 把 `YEEP_NETWORK` 指到暫存；`check_offline`（開關、state_text、包過一層的錯誤、指紋、收更新先看網路）、
    `check_telegram`（離線模式不連網、立刻同步才傳）、GUI（狀態列、離線模式不自動檢查更新、排隊數）。

## v2.48.0（已發佈：40150ab v2.48.0 簽章）

接在 main 的 23000f7（v2.47.0 簽章）後面；pending 上沒有未發佈的工作。

- **開發途中只跑受影響的測試、一批做完才推 pending**（2026-12-11 使用者同意，寫進 CLAUDE.md / AGENTS.md）：
  - `selftest.Report(log, only=, prev=)`：`only` = 只跑名字含這些字的項目；`check(..., always=True)` 的準備工作（載入所有模組、產生測試資料）一定跑。
  - `python -m lta selftest --only Telegram,暫存`（`__main__.py` 加 `--only`）。結束時印「略過 N 項。發佈前一定要整套跑」。
  - 要給使用者收更新的最後一版照樣整套跑（本機 + 雲端全部平台）；收更新.bat 也整套跑（要省得先問使用者）。
- **最慢的 5 項、預計還要幾分鐘**（使用者要求）：
  - `Report.summary(total)`：結束時列最慢的 5 項（時間、佔整體 %）。
  - 每項時間存在真的 `%LOCALAPPDATA%\LowTempAnalysis\selftest_times_gui.json`（`--no-gui` 另存 `_nogui`；只有整套跑才存）；
    下次跑時開頭說「上次整套跑了 N」；`Report.start_ticker(60)` 背景每 60 秒印「⏱ 預計還要約 N 分鐘」
    （還沒跑的項目上次的時間加起來 + 正在跑的那項扣掉已經跑的；剩不到 45 秒就不印）。開視窗的大測試是一整項，跑很久時也看得到進度。
    收更新.bat 是用子行程跑 `python -m lta selftest`，畫面會直接看到這些行。
  - 測試：`check_report_timing`。

## v2.47.0（推到 pending，等使用者收更新）

接在 main 的 1d6d02c（v2.46.0 簽章）後面；推之前 pending 沒有未發佈的工作、也沒有 `claude/*` 分支。

- **共用程式碼紀錄**（使用者要求：之後 numbering.py 抽成兩邊共用時，兩個 repo 的 worklog 都要記）：
  - 新增 `docs/shared-code.md`，和 Magic Tool repo 的 `docs/shared-code.md` **一模一樣**：共用的程式碼 / 檔案格式、正本在哪、
    另一邊有沒有在用、最近一次改、指紋（換行統一成 `\n` 的 SHA-256 前 12 碼）。
  - 第一筆：`numbering.py`，正本在 Magic Tool `magic/yeep_core/numbering.py`（v0.54.0 新增，pending 上還沒發佈），
    能從 .db 路徑 / 檔名找出樣品編號（`find_in_name`）與使用者（`user_from_path`）。**這邊還沒用、還沒複製**；
    做「樣品資料夾」時整個複製成 `lta/core/numbering.py`（不要改內容），並在 selftest 加指紋比對（Magic Tool 的
    `tests/test_shared_code.py` 已經在比對正本）。複製那次兩個 repo 的 worklog 都要記一筆。
  - 也列了兩邊各自寫、格式要一樣的：identity.json、結果檔 schema 2、yeep://。
  - `CLAUDE.md`、`AGENTS.md` 共用規則加一條；Magic Tool 那邊同時記在它的 v0.54.0 worklog（commit 75d57b3，推到它的 pending）。
- **離線說明**（使用者的規則：每個功能都要有離線版本）：
  - 新增 `lta/core/netstate.py`：`is_offline_error(例外)`（找不到主機、逾時、被拒絕、網路斷了 → 離線；HTTP 錯誤碼、格式錯 → 不是）、
    `probe()`（HEAD https://api.github.com/，走系統 proxy；有回應就算有網路，包含 403）、`OFFLINE_MSG`。沒有寫死 IP。
  - `lta/gui/app.py`：
    - `check_update` 背景失敗時用 `is_offline_error` 分類，`_on_update_info(..., offline)`：離線 → `_set_offline("檢查軟體更新", retry_update=True)`；
      手動按時改成說明「目前沒有網路…不用再按」（不是看不懂的 urlopen 錯誤）。之後檢查成功也會清掉離線狀態。
    - `_set_offline(what, retry_update, quiet)`：狀態列「🌐 離線中，連上網路再自動檢查（檢查軟體更新、AI 連線…）」，同一件事不重複說。
    - `_auto_update`：離線中每分鐘（`_watch_tick % 6 == 3`）`_probe_network()` 背景探測；回來 → `_back_online()`：
      狀態列「🌐 已連上網路」、剛才沒檢查成的更新再檢查一次、補傳 Telegram、更新 AI 標籤 / 視窗。
    - `start_ai` 後 `_check_ai_network()`（自我測試時不跑）：AI 連線本身在本機（離線也開得起來），沒網路就標離線；
      `_refresh_ai_lab` 離線時「🤖 AI 連線中（…）· 🌐 離線中」（橘色）；`ai_ui.py` 視窗多一行說明。
    - Telegram 排隊時 `_set_offline("Telegram 通知", quiet=True)`（原本的排隊說明不蓋掉），網路回來會馬上補傳、不用等 5 分鐘。
  - `lta/ai/tools.py` `get_ci_status`：讀不到 GitHub 時分「離線中」和「網路通但 GitHub 額度用完 / 暫時有問題」。
  - `lta/__main__.py` `cmd_update`：沒網路時印說明，不丟 traceback。
  - 測試：`selftest.check_offline`（各種例外分類、假的 HEAD 回應、shared-code.md 在）；GUI 自我測試：離線狀態列、手動按的說明、
    AI 標籤、還是沒網路維持離線、網路回來自動再檢查一次更新。
- 還沒做：Magic Tool 的「檢查更新」離線說明（同樣的做法可以搬過去，最好等 netstate 也放進共用模組時一起）。
- **暫存資料用完就刪**（2026-12-10 使用者要求，寫進 repo；同一個 v2.47.0，還沒發佈所以沒換版本號）：
  - 新增 `lta/core/tmpfiles.py`，和 Magic Tool 的 `magic/yeep_core/tmpfiles.py` **一模一樣**（正本在 Magic Tool，記在 `docs/shared-code.md`，
    自我測試比對指紋）：`mkdtemp(prefix)` 記下來、`remove()`、atexit `cleanup()`、`sweep_old("lta_")` 清掉超過兩天沒動過的殘留。
  - 以前會留下的：`perf.py` 的 `lta_perf_`（沒刪）、存圖預覽 `lta_prev_`（每開一次存圖視窗留一個，現在視窗關掉就刪）、
    自我測試的 `lta_fakekey_`、`lta_save_`、`lta_saverange_`、`lta_reopen_`（收更新每跑一次留幾個）。
  - 全部 `tempfile.mkdtemp` 改成 `TMP.mkdtemp`（selftest、app、perf、screenshot、updater）；複製圖 60 秒後 `TMP.remove`。
  - `app.py` 啟動 6 秒後背景 `sweep_old("lta_")`（自我測試時不跑）。
  - 測試：`check_tmpfiles`（建立 / 刪除 / prefix 一定要給 / 清兩天前殘留只動 lta_ / 程式裡不能自己 mkdtemp / 指紋）；
    `main()` 最後「測試的暫存資料用完都刪掉」：cleanup 刪不掉就失敗，並 `sweep_old("lta_")`（使用者電腦上以前留下的也會清）。
  - `CLAUDE.md`、`AGENTS.md` 加規則：暫存一律用 tmpfiles、用完刪；Claude 在雲端或使用者電腦上測試留下的東西做完也要刪。
  - Magic Tool 同時做了一樣的事（v0.60.0）：它的自我測試以前每跑一次留下約 30 個 `magic_*` 暫存資料夾。
- **🧹 清理暫存按鈕**（2026-12-10 使用者要求「Low Temp 也可以照做」；同一個 v2.47.0）：
  - `lta/core/tmpfiles.py` 同步 Magic Tool 的新版（`find_old` / `clean` / `describe` / `empty_tmp`，指紋已更新在 `docs/shared-code.md`）。
  - `app.clean_temp(quiet=False)`：▾ 工具 →「🧹 清理暫存（沒有在用的）」，背景 `TMP.clean("lta_", MANUAL_AGE_S)`（超過 1 小時沒動過），
    狀態列＋對話框顯示找到幾個、刪了幾個、空出多少。LowTempAnalysis 沒有留下沒 prefix 的 tmp，所以不開 `empty_tmp`
    （Magic Tool 的自動清理和按鈕會清那些）。`helptext.ACTIONS` + `guide.py`（Ctrl+K 搜「暫存」）。
  - 測試：`check_tmpfiles` 加 clean / describe / 空 tmp；GUI 自我測試按清理（假的暫存資料夾）。
- **先顯示有幾個可以清、看大小再清（超過 90 天的錯誤紀錄 / 舊備份）**（2026-12-10 11:00 使用者要求；同一個 v2.47.0）：
  - `lta/core/tmpfiles.py` 同步 Magic Tool（`old_log_blocks` / `trim_log_blocks`：只刪日期在 90 天前的「===== YYYY-MM-DD」段落，
    原地 r+b 改寫，軟體開著也可以；`old_backups(folder, days, keep_newest=1)`），指紋已更新。
  - 新增 `lta/core/housekeep.py`：`scan(log_dir, backup_dir, tmp_root)` 三組 tmp（預設勾）/ old_logs / backups（預設不勾、`names` 列檔名）、
    `delete_groups`、`human`。只有這邊用（Magic Tool 有自己的 `magic/core/cleanup.py`，規則一樣）。
  - 新增 `lta/gui/cleanup_dialog.py`：▾ 工具 →「🧹 看大小再清…」，背景 `_bg` 算，勾了按「🧹 清掉勾的」；按鈕都有 Tooltip。
  - `app.py`：工具選單「🧹 清理暫存」後面接「目前 N 個可以清」（`_temp_count`，`_refresh_temp_count` 背景算：開軟體清完、打開選單、清完都會再算）；
    `open_cleanup`；`helptext.ACTIONS` + `guide.py`（Ctrl+K 搜「紀錄」「備份」）。
  - 測試：`check_housekeep`（合成的紀錄檔、三份備份、舊暫存，`_cleanup_fixture`）；GUI：數量、看大小再清預設不勾、勾了才清；
    截圖多「清理暫存_看大小再清」。

## v2.46.0（已發佈：1d6d02c v2.46.0 簽章）

接在 main 的 9387e7e（v2.45.0 簽章）後面；推之前 pending 沒有未發佈的工作、也沒有 `claude/*` 分支。

- **開發紀錄**：新增這份 `docs/worklog.md`（和 Magic Tool 同樣的規則）；`CLAUDE.md`、`AGENTS.md` 的共用規則第一條：
  開始改之前先讀這份、看 pending / `claude/*`，改完記進來。`lta/release_check.py` 的 `REQUIRED_DOCS` 加上 `docs/worklog.md`
  （收更新時少了這份就不發佈）；selftest 改成比對 `len(RC.REQUIRED_DOCS)`。
- **Telegram 離線排隊**（使用者的規則：每個功能都要有離線版本）：
  - `lta/core/telegram.py`：`deliver()` 沒網路（`TelegramError` 訊息有「連不上」）→ 存進
    `%LOCALAPPDATA%\Yeep\telegram_outbox.json`（最多 50 則、超過 3 天不補傳）；其他錯誤（token 錯）照樣丟出、不排隊。
    `flush()` 照順序補傳，訊息前面加「（離線時排隊，MM/DD HH:MM 發生）」；`notify()` 改用 `deliver()`。
  - `lta/gui/app.py`：`_notify_finished_runs` 改用 `TG.deliver`，排隊時狀態列說明；`_flush_telegram()` 每 5 分鐘
    （`_auto_update` 的 `_watch_tick % 30 == 1`）有排隊就背景補傳。
  - 測試：`selftest.check_telegram` 加離線排隊、還是沒網路要留著、恢復後照順序補傳、超過 3 天丟掉、token 錯不排隊。

### 還沒做
- 監看程式常駐（`python -m lta monitor`，關掉介面也通知、`/status`）、通知附縮圖、量測整合（等使用者給量測的 code；
  架構討論見下面 v2.45.0 的「之後」）。
- 結果檔帶出樣品資料夾：等 Magic Tool 定好樣品資料夾規則（Magic Tool 的 `magic/yeep_core/numbering.py` 有
  `find_in_name` / `user_from_path` 可以從 db 路徑找樣品編號，之後可以共用）。

---

## v2.45.0（已發佈）

- `lta/core/telegram.py`（新）：Bot API（`getMe` / `getUpdates` / `sendMessage`，用 urllib，不用另外裝套件）；
  token 格式檢查、`redact()` 遮掉任何像 token 的字串；設定存共用的 `%LOCALAPPDATA%\Yeep\telegram.json`，
  Windows 用 DPAPI（ctypes 呼叫 `CryptProtectData`）加密存在 `token_dpapi`，其他系統存 `token` + 權限 600；
  `find_chat()` 從使用者對 bot 按的 Start 找私人聊天的 chat_id；訊息 HTML，`yeep://` 連結放 `<code>`
  （Telegram 不會把自訂開頭的網址變成可以點的連結 → 複製後 Win+R 貼上）。
- `lta/gui/app.py`：`open_telegram()` 設定視窗（① token「連線」② 「找我的帳號」③ 通知開關、傳測試訊息成功順便儲存、移除設定）；
  網路在背景跑 `_bg(work, done)`（結果用 `root.after` 回主執行緒）；`_notify_finished_runs()`：`refresh()` 時比較
  「有 completed_timestamp（duration_s 不是 NaN）」的 run，新量完的通知，一次最多 5 則，開檔時記下 `_tg_done` 不補傳舊的。
- `lta/__main__.py` `cmd_run_all`：做完 `TG.notify("batch", ...)`。
- 使用者的 bot：Yeep 助手（@yeep_assistant_bot）；token 只在使用者電腦，**不要跟使用者要 token**。

### 之後：量測軟體整合（和使用者討論過的方向，還沒開始）
- 放進同一個 repo / 同一套發佈，但**量測、監看各自是獨立的程序**：`python -m lta measure`（用量測電腦有 qcodes 0.38.1 的 Python）、
  `python -m lta monitor`（24 小時、讀 .db 與 Bluefors 溫度、Telegram、`/status`）；分析介面當掉或收更新不能中斷量測。
- 量測範本沿用 `@analysis` / `P(...)` 的寫法（`@measurement`）；儀器上限、安全收尾（停止時 ramp 回 0）；
  AI 連線（MCP）與 Telegram 都**不能控制儀器**，只能看；Bluefors 只讀；量測中延後收更新。
- 量測電腦：qcodes 0.38.1 + Python 3.9；資料 `D:\data\<使用者>\<樣品編號>\<樣品編號>_<日期>_<序號>.db`；
  Bluefors 兩個網址在實驗室內網（存在設定檔，不寫進程式碼）；使用者自己包的 do1d / do2d 沒有 `set_shapes`。
- 版本順序：①監看（只讀，先做）②量測範本 ③量完自動分析。

---

## v2.44.0（已發佈）

- `lta/core/openrun.py`：`OpenRequest` 加 `result`、`url`；`from_url()`；`resolve_full()`（結果檔 → 資料庫、runs、分析、參數；
  db 搬走了用 GUID 在結果檔附近與 data_root 找；別的軟體的結果檔不重現）。
- `lta/core/yeepurl.py`（新）：`parse` / `build`；共用轉送表 `%LOCALAPPDATA%\Yeep\handlers.json`（每個軟體一行）；
  `register_windows`（HKCU，已經被別的軟體註冊就不搶、`is_lta_command` 認得舊位置的 LTA 才換）、`unregister_windows`（只刪自己的）、
  `dispatch`（不是 lta 的連結轉給 handlers.json 裡的軟體）；`setup_lta()` 啟動 4 秒後背景執行、`install()` 也會跑；
  環境變數 `LTA_NO_YEEP_REGISTER` 讓 GUI 自我測試不動真的登錄。
- `lta/gui/app.py`：`_apply_open_request()` 支援 runs / analysis / params；`restore_params()`（全域參數用 `set_params`、
  逐筆用 `_set_raw` + `_refresh_item_table`）；`open_result_file()`（工具選單、Ctrl+K）；`App(open_request=...)`。
- `lta/gui/launcher.py` `_open_request()`：給別的軟體的 `yeep://` 直接轉送、不開介面；`LowTempAnalysis.pyw --url`、
  `run_analysis.bat` 拖 `.json`。

## v2.43.0（已發佈）：整合準備

- 文件：`CLAUDE.md`、`AGENTS.md`（內容相同）、`docs/README.md`、`docs/data-format.md`。
- `lta/core/results.py`：結果檔 `*.mtres.json` schema 2（provenance：qcodes_guid、db_path、run_id、runs、params、app、
  app_version、user）；`read()` 認得 schema 1、拒絕比自己新的 schema。存圖 / CSV 後 `offer_result_file()` 問要不要存、存在哪
  （`gui_settings["result_file"]`：ask / auto / off，「存圖設定」可以改；`result_dir` 記住上次的資料夾）。
- `lta/core/identity.py`：共用 `%LOCALAPPDATA%\Yeep\identity.json`（只改 name，保留其他軟體的欄位；`YEEP_IDENTITY` 測試用）。
- `lta/core/db.py`：`RunInfo.guid`；`with_lock_retry()`（database is locked 時 0.2 / 0.4 / 0.8 / 1.6 秒重試）；`run_by_guid()`。
- `lta/core/openrun.py`：`--db` / `--run` / `--guid`。
- `lta/release_check.py`：發佈前檢查（noreply email、文件、無 .db / token / IP / Google Sheet 網址），`updater.receive()` 與
  `publish()` 都會跑；簽章 commit 一律用 noreply 身分（`_identity`）。
- `lta/core/minitoml.py`：Python 3.9 沒有 tomllib / tomli 時讀 settings.toml。CI 加「Windows · Python 3.9（numpy 1.x）」。
- selftest 的合成 .db 改成 qcodes 0.38 的 runs 欄位（含 GUID：`selftest.fake_guid`）。

## v2.42.0 以前

只有使用者看的更新說明：`release.json` 的 `history`。主要的設計：分析功能一個檔案一個（`@analysis`、`P(...)`，見 `擴充指南.md`）、
Ic / B₀ 判斷集中在 `lta/analysis2d/_common.py`（門檻 / 斜率 / lock-in 峰值、扣背景 `background_rows`、`background_jumps`）、
座標範圍（自己的 > 套到同類 > 自動）、AI 連線（`lta/ai/`，擁有者可改、其他人只能看）。
