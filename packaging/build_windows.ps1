# Build using the interpreter selected by the caller; nothing is installed here.
# Example setup: & .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
# Example build: .\packaging\build_windows.ps1 -Python .\.venv\Scripts\python.exe
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$Python = "python",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$SpecPath = Join-Path $PSScriptRoot "ControlLab.spec"
$InstallerScript = Join-Path $PSScriptRoot "ControlLab.iss"

$PythonCommand = Get-Command -Name $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1
$ResolvedPython = & $PythonCommand.Source -c "import sys; print(sys.executable)"
if ($LASTEXITCODE -ne 0 -or -not $ResolvedPython) { throw "The selected Python interpreter could not start." }
$ResolvedPython = ($ResolvedPython | Select-Object -Last 1).Trim()
Write-Host "Build interpreter: $ResolvedPython"
& $ResolvedPython -c "import PyInstaller, numpy, scipy, serial, tkinter; print('PyInstaller ' + PyInstaller.__version__)"
if ($LASTEXITCODE -ne 0) {
    throw "Build dependencies are missing. Use this interpreter: & '$ResolvedPython' -m pip install -r '$ProjectRoot\requirements-build.txt'"
}

Push-Location -LiteralPath $ProjectRoot
try {
    & $ResolvedPython -m PyInstaller --noconfirm --clean --distpath (Join-Path $ProjectRoot "dist") --workpath (Join-Path $ProjectRoot "build") $SpecPath
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    if ($SkipInstaller) {
        Write-Host "Application ready at $ProjectRoot\dist\ControlLab"
        return
    }
    $Compiler = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $CompilerPath = if ($Compiler) { $Compiler.Source } else { $null }
    if (-not $CompilerPath) {
        foreach ($Candidate in @(
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe")) {
            if (Test-Path -LiteralPath $Candidate -PathType Leaf) { $CompilerPath = $Candidate; break }
        }
    }
    if (-not $CompilerPath) {
        Write-Host "Application ready at $ProjectRoot\dist\ControlLab; Inno Setup (ISCC.exe) was not found."
        Write-Host "To build the installer later: ISCC.exe '$InstallerScript'"
        return
    }
    & $CompilerPath $InstallerScript
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
    Write-Host "Installer ready at $ProjectRoot\dist\installer"
}
finally {
    Pop-Location
}
