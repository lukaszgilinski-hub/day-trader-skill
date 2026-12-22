@echo off
rem Starts today's session by hand (the Task Scheduler runs Python directly). Only one copy can run.
cd /d "%~dp0.."
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m autotrader run
  goto :end
)
py -3 -c "import sys" >nul 2>nul
if %errorlevel%==0 (
  py -3 -m autotrader run
) else (
  python -m autotrader run
)
:end
pause
