# Build the Windows application and installer.
# Usage:  powershell -ExecutionPolicy Bypass -File build_windows.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$python = if (Test-Path "D:\tools\anac\python.exe") { "D:\tools\anac\python.exe" } else { "python" }
& $python -m PyInstaller --noconfirm --clean ControlLab.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if (-not $iscc) {
    foreach ($candidate in @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe")) {
        if (Test-Path $candidate) { $iscc = $candidate; break }
    }
}
if (-not $iscc) {
    Write-Host "PyInstaller build is ready at dist\ControlLab, but Inno Setup (ISCC.exe) was not found."
    Write-Host "Install Inno Setup 6, then run: ISCC.exe ControlLab.iss"
    exit 0
}
& $iscc "ControlLab.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Write-Host "Installer written to dist\installer"
