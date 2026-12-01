# Build the desktop bundle and optional Setup.exe with the selected interpreter.
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$Python = "python",
    [string]$InnoSetupCompiler,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$SpecPath = Join-Path $PSScriptRoot "ControlLab.spec"
$InstallerScript = Join-Path $PSScriptRoot "ControlLab.iss"
$VersionLine = Select-String -LiteralPath $InstallerScript -Pattern '^#define MyAppVersion "([0-9]+\.[0-9]+\.[0-9]+)"$'
if (@($VersionLine).Count -ne 1) { throw "Set one MyAppVersion in ControlLab.iss." }
$Version = $VersionLine.Matches[0].Groups[1].Value

if (-not $SkipInstaller) {
    if ($InnoSetupCompiler) {
        $CompilerPath = (Get-Item -LiteralPath $InnoSetupCompiler).FullName
    } else {
        $CompilerCommand = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue
        $Candidates = @(
            ($CompilerCommand | Select-Object -First 1 -ExpandProperty Source),
            "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 7\ISCC.exe",
            "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe"
        )
        $CompilerPath = $Candidates |
            Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
            Select-Object -First 1
    }
    if (-not $CompilerPath -or -not (Test-Path -LiteralPath $CompilerPath -PathType Leaf)) {
        throw "Install Inno Setup 7 or pass its ISCC.exe with -InnoSetupCompiler. Use -SkipInstaller for only the portable program."
    }
}

$PythonCommand = Get-Command -Name $Python -CommandType Application | Select-Object -First 1
$ResolvedPython = $PythonCommand.Source
& $ResolvedPython -B -X utf8 -c "import struct, tkinter, PyInstaller, numpy, scipy, serial; raise SystemExit(0 if struct.calcsize('P') == 8 else 'The Windows package requires a 64-bit Python.')"
if ($LASTEXITCODE -ne 0) {
    throw "Use a 64-bit Python with Tk. Install build dependencies with: & '$ResolvedPython' -m pip install -r '$ProjectRoot\requirements-build.txt'"
}

$DistPath = Join-Path $ProjectRoot "dist\windows\$Version"
$WorkPath = Join-Path $ProjectRoot "build\windows\$Version"
$Bundle = Join-Path $DistPath "ControlLab"
$PortableExe = Join-Path $Bundle "ControlLab.exe"
foreach ($Path in @(
    (Join-Path $ProjectRoot "dist"),
    (Join-Path $ProjectRoot "dist\windows"),
    $DistPath,
    $Bundle
)) {
    $Existing = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue
    if ($Existing -and ($Existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Build output cannot use a directory link: $Path"
    }
}
Write-Host "Building ControlLab $Version with $ResolvedPython"
Push-Location -LiteralPath $ProjectRoot
try {
    & $ResolvedPython -B -X utf8 -m PyInstaller --noconfirm --distpath $DistPath --workpath $WorkPath $SpecPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $PortableExe -PathType Leaf)) {
        throw "PyInstaller did not produce $PortableExe"
    }
    Write-Host "Portable application: $PortableExe"
    if (-not $SkipInstaller) {
        & $CompilerPath -Q $InstallerScript
        $Installer = Join-Path $ProjectRoot "dist\installer\ControlLab-$Version-Setup.exe"
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $Installer -PathType Leaf)) {
            throw "Inno Setup did not produce $Installer"
        }
        Write-Host "Installer: $Installer"
        Get-FileHash -Algorithm SHA256 -LiteralPath $Installer
    }
}
finally {
    Pop-Location
}
