[Setup]
AppName=Aaron's Dashboard
AppVersion=1.0
DefaultDirName={autopf}\AaronDashboard
DefaultGroupName=Aaron's Dashboard
OutputBaseFilename=DashboardSetup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=admin
; dashboard.exe is built with --uac-admin (needed for hardware sensors),
; so it always demands elevation to launch. A non-admin installer can't
; cleanly hand off to launch an elevated process right after install
; (Windows error 740) -- so the installer itself requires admin too.
; Net effect: one UAC prompt during install instead of a broken handoff,
; and the app still separately prompts for UAC on every future launch.
DisableProgramGroupPage=yes

[Tasks]
Name: "autostart"; Description: "Start Dashboard automatically when Windows starts"; GroupDescription: "Additional options:"; Flags: checkedonce

[Files]
Source: "dist\dashboard.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "native\LibreHardwareMonitorLib.dll"; DestDir: "{app}\native"; Flags: ignoreversion

[Icons]
Name: "{group}\Dashboard"; Filename: "{app}\dashboard.exe"
Name: "{userstartup}\Dashboard"; Filename: "{app}\dashboard.exe"; Tasks: autostart

; No [Run] section: auto-launching an elevation-required exe right after
; a non-interactive install step was triggering Windows error 740.
; Launching from the Start Menu shortcut instead goes through Explorer,
; which handles the UAC elevation prompt correctly. Launch manually after
; install via Start Menu > Aaron's Dashboard.
