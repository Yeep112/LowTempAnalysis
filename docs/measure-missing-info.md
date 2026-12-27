# 🔬 量測：還缺的資料

這份在公開的 repo：**只寫缺什麼、拿到後的結論**，不寫實驗室的檔案內容、儀器位址、電腦名稱、帳號、別人的名字、真實樣品名稱。
實驗室環境的細節筆記（2026-12-20～21 對過的檔案、路徑）留在私人 repo `Yeep112/LowTempAnalysis-Measure` 的 `docs/missing-info.md`。
缺的東西不要自己猜，特別是安全數值。

## 已知（2026-12-21）
- 量測電腦：Python 3.9、qcodes 0.38.1（Anaconda base 環境）；量測電腦檢查（v0.2.0）實際跑過，25 秒。
- 量測 notebook 放在樣品資料夾；`%run` 到 D 槽最上層的 `init_fridge.py`；冷凍機的 init 檔在 `D:\fridge_specific`。
- 資料庫：放在 notebook 的資料夾，檔名 `<資料夾名稱>_<日期>_NN.db`；reuse 用資料夾裡路徑排序最後的 .db。
- 儀器組合：IVVI、Keithley 2400／2440／2000／DMM6500、SR830 lock-in、AMI430 三軸磁鐵（init 檔裡註解切換）。
- range：Irange 1e-7～1e-3、Vrange 1e-3～1e1，可以調（2e-6、5e-6 這種也會用）；Gain 先抓 1～1e4。
- 輸出和儀器的對應不固定（會用其他台 2440），要用新的接法時使用者會說。
- 溫度：BlueFors 的 Fridge log 在 SynologyDrive 的 `02 Data\Fridge log`；CH9 = FSE（樣品 holder），CH6 MXC、CH5 still、CH3 磁鐵、CH2 4K、CH1 50K。
- **Jupyter 在量測電腦上跑在防毒軟體的沙箱裡**：已經請使用者確認 .db 在真的資料夾有沒有、請管理的人把 Jupyter 排除在沙箱外。
- 自動更新：跟著 LowTempAnalysis（不用金鑰、不用 Yeep Hub）。

## 還缺（真實儀器模式要這些才能打開；v2.89.0 起在「🔓 解鎖真實模式」一步一步填）
1. 安全數值：閘極（BG、TG）上限和升降速率、電流上限、磁場上限和速率、閘極電壓源的 compliance。
2. 這次樣品用哪一種接法（IVVI／2440／2400／lock-in），輸出各接哪一台的哪個參數。
3. 磁鐵控制器的設定（在 notebook 跑「📋 還缺什麼 → 複製磁鐵查詢程式」，把結果貼給 Claude）。
4. .db 是在真的 D 槽，還是只在沙箱裡。
5. 電腦授權：量測電腦按「申請授權」，代碼傳給 Yeep 簽。
6. 溫度穩定的條件（v2.169.0「每個溫度量正、負兩張」用）：現在先用「CH9 最近 3 筆都在 ±1 %（最少 5 mK）裡」、每個溫度最多等 3 小時，
   這兩個是 Claude 選的、小視窗裡可以改；實際換溫度要等多久、你平常差多少才開始量，還沒有使用者給的數字。
