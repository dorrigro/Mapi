; Infinite Control Panel - Inno Setup Script
#define MyAppName "Infinite Control Panel"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Infinite"
#define MyAppExeName "InfiniteControlPanel.exe"

[Setup]
AppId={{B9F7E3A2-9D42-4C8B-B8F0-9A906B902E77}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\InfiniteControlPanel
DefaultGroupName={#MyAppName}
OutputDir=..\dist\installer
OutputBaseFilename=InfiniteControlPanel-Setup-v1.0.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "portuguese"; MessagesFile: "compiler:Languages\Portuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\InfiniteControlPanel\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
