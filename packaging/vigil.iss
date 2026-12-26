; Inno Setup script for the Vigil one-directory bundle.
; Build the bundle first with scripts\build_cpu.ps1, then run
; scripts\build_installer.ps1. ISCC is not downloaded by the repository.

#define MyAppName "Vigil"
#ifndef MyAppVersion
#define MyAppVersion "3.3.2"
#endif
#define MyAppPublisher "Vigil"
#define MyAppExeName "Vigil.exe"
#define MyAppId "{{09BF1F07-BF5E-4BD0-BB2B-1F22EF085D00}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=Vigil-{#MyAppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=..\src\vigil\gui\resources\vigil.ico
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "service"; Description: "Install Vigil as a Windows service (starts at boot; requires administrator and the winservice extra)"; GroupDescription: "Server options:"; Flags: unchecked

[Files]
Source: "..\dist\Vigil\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{#MyAppName} (Web UI + Desktop)"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--web"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\vigil-cli.exe"; Parameters: "service install --config ""{userappdata}\Vigil\config.toml"" --data-dir ""{localappdata}\Vigil"""; StatusMsg: "Installing Vigil Windows service..."; Flags: runhidden waituntilterminated; Tasks: service

[UninstallRun]
Filename: "{app}\vigil-cli.exe"; Parameters: "service stop"; Flags: runhidden waituntilterminated
Filename: "{app}\vigil-cli.exe"; Parameters: "service uninstall"; Flags: runhidden waituntilterminated
