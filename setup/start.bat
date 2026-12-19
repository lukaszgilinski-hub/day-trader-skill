@echo off
rem Starts today's session. Used by the Task Scheduler; you can also double-click it.
cd /d "%~dp0.."
set PYTHONUTF8=1
where python >nul 2>nul
if %errorlevel%==0 (
  python -m autotrader run
) else (
  py -3 -m autotrader run
)
