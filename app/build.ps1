# Build M5HeartRate.exe (output: app\dist\M5HeartRate.exe)
# Usage (in the app folder):  .\build.ps1
# NOTE: keep this file ASCII-only. Windows PowerShell 5.1 reads BOM-less scripts as ANSI.
# PyInstaller logs to stderr, so check exit codes instead of using $ErrorActionPreference = "Stop".
Set-Location $PSScriptRoot

function Invoke-Step($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $exe $arguments" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Invoke-Step "python" @("-m", "venv", ".venv")
}
Invoke-Step ".\.venv\Scripts\python.exe" @("-m", "pip", "install", "-q", "-r", "requirements-dev.txt")
Invoke-Step ".\.venv\Scripts\python.exe" @("-m", "PyInstaller", "--noconfirm", "--clean", "M5HeartRate.spec")

Write-Host "Build complete: $PSScriptRoot\dist\M5HeartRate.exe" -ForegroundColor Green
