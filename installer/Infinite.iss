; Infinite — instalador completo (painel, hub, voz, CLI, PWA)
#define MyAppName "Infinite"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Infinite"
#define MyAppExeName "Infinite.exe"
#define MyAppCliName "InfiniteCMD.exe"

[Setup]
AppId={{8E4C2A19-6F70-4D3B-B91C-5A7E3F0D2B18}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=Uso pessoal exclusivo de Rodrigo
DefaultDirName={autopf}\Infinite
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=no
OutputDir=..\dist\installer
OutputBaseFilename=Infinite-Setup-v{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=infinite.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=LICENSE.txt
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
CloseApplications=yes
RestartApplications=no
ChangesEnvironment=no
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Assistente pessoal local
VersionInfoProductName={#MyAppName}

[Languages]
Name: "portuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "startmenu"; Description: "Atalhos no menu Iniciar (painel, hub, voz, diagnóstico)"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\Infinite\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Infinite"; Filename: "{app}\{#MyAppExeName}"; Comment: "Painel do Infinite neste PC"; Tasks: startmenu
Name: "{group}\Infinite Hub (celular e relógio)"; Filename: "{app}\{#MyAppCliName}"; Parameters: "--serve"; Comment: "Sobe o hub local na LAN"; Tasks: startmenu
Name: "{group}\Infinite Voz"; Filename: "{app}\{#MyAppCliName}"; Parameters: "--voice"; Comment: "Modo voz contínuo"; Tasks: startmenu
Name: "{group}\Diagnosticar Infinite"; Filename: "{app}\{#MyAppCliName}"; Parameters: "--doctor"; Comment: "Diagnóstico do ambiente"; Tasks: startmenu
Name: "{group}\Desinstalar Infinite"; Filename: "{uninstallexe}"; Tasks: startmenu
Name: "{autodesktop}\Infinite"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\*.log"

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
end;
