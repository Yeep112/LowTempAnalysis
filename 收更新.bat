@echo off
REM ============================================================
REM  Developer only: test the update Claude pushed to "pending"
REM  (light; "full" as first argument = everything), sign, publish.
REM  Nothing is published if a test fails, here or in the cloud
REM  (Windows + Mac, always full).
REM ============================================================
if not exist "%~dp0lta\__main__.py" goto notool
call "%~dp0run_analysis.bat" receive %~1 & exit /b
exit /b

:notool
echo  [ERROR] Put this file inside the tool folder (next to run_analysis.bat).
pause
exit /b 1
