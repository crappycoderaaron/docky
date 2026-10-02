[Setup]
AppName=Aaron's Dashboard
AppVersion=1.0
DefaultDirName={autopf}\AaronDashboard
DefaultGroupName=Aaron's Dashboard
OutputBaseFilename=DashboardSetup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest
; the exe itself is built with --uac-admin, so Windows prompts for
; elevation each time it *launches* (needed for hardware sensors) --
; the installer stays a normal, non-admin, per-user install.
DisableProgramGroupPage=yes

[Tasks]
Name: "autostart"; Description: "Start Dashboard automatically when Windows starts"; GroupDescription: "Additional options:"; Flags: checkedonce

[Files]
Source: "dist\dashboard.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "native\LibreHardwareMonitorLib.dll"; DestDir: "{app}\native"; Flags: ignoreversion

[Icons]
Name: "{group}\Dashboard"; Filename: "{app}\dashboard.exe"
Name: "{userstartup}\Dashboard"; Filename: "{app}\dashboard.exe"; Tasks: autostart

[Run]
Filename: "{app}\dashboard.exe"; Description: "Launch Dashboard now"; Flags: nowait postinstall skipifsilent
