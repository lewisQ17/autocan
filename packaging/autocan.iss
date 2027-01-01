; Inno Setup script: wraps dist\AutoCAN (built by build_windows.ps1) in AutoCAN-Setup.exe. Per-user install, no admin rights.
; The version comes from pyproject.toml: build_windows.ps1 passes /DAppVersion=...
#ifndef AppVersion
  #error Geef het versienummer mee: iscc /DAppVersion=x.y.z packaging\autocan.iss
#endif
[Setup]
AppName=AutoCAN
AppVersion={#AppVersion}
DefaultDirName={autopf}\AutoCAN
DefaultGroupName=AutoCAN
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=AutoCAN-Setup
SetupIconFile=icons\AutoCAN.ico
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\AutoCAN.exe

[Files]
Source: "..\dist\AutoCAN\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\AutoCAN"; Filename: "{app}\AutoCAN.exe"
Name: "{autodesktop}\AutoCAN"; Filename: "{app}\AutoCAN.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Snelkoppeling op het Bureaublad"

[Run]
Filename: "{app}\AutoCAN.exe"; Description: "AutoCAN starten"; Flags: nowait postinstall skipifsilent
