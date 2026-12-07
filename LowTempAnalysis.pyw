# 低溫量測分析：直接啟動軟體（工作列上釘選的圖示會執行這個檔案，不需要 run_analysis.bat）
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from lta.gui.launcher import main  # noqa: E402

main(argv=sys.argv[1:])            # 也可以：LowTempAnalysis.pyw --db "檔案.db" --run 153（或 --guid <GUID>）
