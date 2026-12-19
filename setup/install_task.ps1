# Rejestruje zadanie w Harmonogramie zadań Windows: automat startuje w dni robocze o 14:00 czasu polskiego
# (sesja w USA zaczyna się o 15:30, a przez kilka tygodni w roku o 14:30), czeka na sesję,
# handluje, zamyka wszystko przed końcem i kończy się po raporcie.
# Uruchom w PowerShell z folderu projektu:  powershell -ExecutionPolicy Bypass -File setup\install_task.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# Find a Python that really runs (not the Microsoft Store alias stub) and remember its full path.
function Test-Python($cmd, $pre) {
    try {
        $out = & $cmd @pre -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out) -and ($out -notmatch "WindowsApps")) { return $out.Trim() }
    } catch { }
    return $null
}
$python = $null
$venv = Join-Path $root ".venv\Scripts\python.exe"
if (Test-Path $venv) { $python = Test-Python $venv @() }
if (-not $python -and (Get-Command py -ErrorAction SilentlyContinue)) { $python = Test-Python "py" @("-3") }
if (-not $python -and (Get-Command python -ErrorAction SilentlyContinue)) { $python = Test-Python "python" @() }
if (-not $python) { throw "Nie znaleziono działającego Pythona 3. Zainstaluj go z python.org i uruchom skrypt ponownie." }

$action = New-ScheduledTaskAction -Execute $python -Argument "-m autotrader run" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 14:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 10) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Day-Trader Autotrader" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Automat day tradingu (konto paper Alpaca)" -Force | Out-Null

Write-Host "Zadanie 'Day-Trader Autotrader' zarejestrowane: pon-pt 14:00, budzi komputer, nadrabia po uśpieniu."
Write-Host "Python: $python"
Write-Host "Podgląd na żywo w czasie sesji: http://127.0.0.1:8765/"
