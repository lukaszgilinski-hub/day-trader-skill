# Rejestruje zadanie w Harmonogramie zadań Windows: automat startuje w dni robocze o 14:00 czasu polskiego
# (sesja w USA zaczyna się o 15:30, a przez kilka tygodni w roku o 14:30), czeka na sesję,
# handluje, zamyka wszystko przed końcem i kończy się po raporcie.
# Uruchom w PowerShell z folderu projektu:  powershell -ExecutionPolicy Bypass -File setup\install_task.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { $python = (Get-Command py -ErrorAction Stop).Source }
$bat = Join-Path $root "setup\start.bat"

$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 14:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 10) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Day-Trader Autotrader" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Automat day tradingu (konto paper Alpaca)" -Force | Out-Null

Write-Host "Zadanie 'Day-Trader Autotrader' zarejestrowane: pon-pt 14:00, budzi komputer, nadrabia po uśpieniu."
Write-Host "Python: $python"
Write-Host "Podgląd na żywo w czasie sesji: http://127.0.0.1:8765/"
