; Inno Setup script for a per-user Windows installer.
; Build after PyInstaller has produced dist\ControlLab\ControlLab.exe.
; ISCC.exe packaging\ControlLab.iss

#define MyAppName "经典控制实验室"
#define MyAppVersion "0.1.1"
#define MyAppPublisher "ControlLab contributors"
#define MyAppExeName "ControlLab.exe"
#define ProjectRoot ExtractFileDir(RemoveBackslash(SourcePath))

[Setup]
SourceDir={#ProjectRoot}
AppId={{6F1F2C2E-8B7A-4E2B-9C41-8B0E4A1D5C73}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\ControlLab
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#ProjectRoot}\dist\installer
OutputBaseFilename=ControlLab-{#MyAppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："; Flags: unchecked

[Files]
Source: "dist\ControlLab\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent
