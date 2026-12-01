; Build with packaging\build_windows.ps1 or compile with Inno Setup 7.
; The versioned PyInstaller bundle must already exist for direct ISCC builds.

#define MyAppName "经典控制实验室"
#define MyAppVersion "0.2.0"
#define MyAppPublisher "ControlLab contributors"
#define MyAppURL "https://gitee.com/apracity/control-theroy"
#define MyAppExeName "ControlLab.exe"
#define ProjectRoot ExtractFileDir(RemoveBackslash(SourcePath))

[Setup]
SourceDir={#ProjectRoot}
AppId={{6F1F2C2E-8B7A-4E2B-9C41-8B0E4A1D5C73}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoProductVersion={#MyAppVersion}
VersionInfoDescription=ControlLab Windows Setup
DefaultDirName={localappdata}\Programs\ControlLab
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#ProjectRoot}\dist\installer
OutputBaseFilename=ControlLab-{#MyAppVersion}-Setup
SetupIconFile=assets\control_lab_black_yellow.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
MinVersion=10.0
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "zhcn"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
zhcn.CreateDesktopShortcut=创建桌面快捷方式
zhcn.ShortcutGroup=快捷方式
zhcn.StartApplication=启动 %1
en.CreateDesktopShortcut=Create a desktop shortcut
en.ShortcutGroup=Shortcuts
en.StartApplication=Launch %1

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopShortcut}"; GroupDescription: "{cm:ShortcutGroup}"; Flags: unchecked

[Files]
Source: "dist\windows\{#MyAppVersion}\ControlLab\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:StartApplication,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
