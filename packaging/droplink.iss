; droplink.iss — DropLink Windows kurulum betiği (Inno Setup 6/7)
; Derleme: packaging\build.ps1 (önce PyInstaller ile dist\DropLink\ klasörünü üretir)

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "DropLink"
#define AppExe "DropLink.exe"
#define AudioPort "50500"
#define DiscoveryPort "50555"

[Setup]
AppId={{6B0F3C2E-8D47-4E8B-9C1A-2F5D7A9E4B13}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=DropLink
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=DropLink-Setup-{#AppVersion}
SetupIconFile=droplink.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Windows açılışında DropLink'i sistem tepsisinde başlat"; GroupDescription: "Diğer:"; Flags: unchecked

[Files]
Source: "..\dist\DropLink\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{commonstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--minimized"; Tasks: autostart

[Run]
; Alıcı modu ve otomatik keşif için gelen UDP trafiğine izin ver (özel + etki alanı ağları)
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""DropLink"""; Flags: runhidden waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""DropLink"" dir=in action=allow program=""{app}\{#AppExe}"" protocol=UDP localport={#AudioPort},{#DiscoveryPort} profile=private,domain"; Flags: runhidden waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""DropLink"""; Flags: runhidden waituntilterminated; RunOnceId: "DropLinkFirewall"
