@echo off
cd /d "%~dp0.."
set PYTHONUTF8=1
chcp 65001 >nul
set PY=python
py -3 -c "" >nul 2>nul && set PY=py -3
%PY% -m desk data
%PY% -m desk backtest
pause
