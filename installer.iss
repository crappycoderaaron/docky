; Docky installer -- Inno Setup 7 (also compiles on 6.6+).
; Built by .github/workflows/build-windows-exe.yml; see docs/WINDOWS_EXE.md.

#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif

[Setup]
; Fixed id: lets future versions upgrade this install in place.
AppId={{6F2B8E0C-5D0E-4B7B-9C55-2D1E7A0D0C11}
AppName=Docky
AppVersion={#AppVersion}
AppPublisher=Aaron
DefaultDirName={autopf}\Docky
DisableProgramGroupPage=yes
UninstallDisplayName=Docky
UninstallDisplayIcon={app}\docky.exe
OutputBaseFilename=DockySetup
; Modern wizard that follows the Windows light/dark setting.
WizardStyle=modern dynamic
; 64-bit only (the bundled Python and WebView2 are x64), installed as a real
; 64-bit app in "Program Files", not "Program Files (x86)".
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 1809+: needed for the now-playing (media session) API.
MinVersion=10.0.17763
Compression=lzma2/max
SolidCompression=yes
; docky.exe needs admin (hardware sensors), so the installer does too: one
; UAC prompt here, and it can then register the no-prompt autostart task.
PrivilegesRequired=admin
; Upgrading over a running copy: close it instead of failing on locked files.
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "autostart"; Description: "Start Docky when I sign in to Windows (no admin prompt)"; GroupDescription: "Options:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Options:"; Flags: unchecked

[InstallDelete]
; Drop the previous version's bundled runtime so stale modules never linger.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\docky\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "native\LibreHardwareMonitorLib.dll"; DestDir: "{app}\native"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Docky"; Filename: "{app}\docky.exe"
Name: "{autodesktop}\Docky"; Filename: "{app}\docky.exe"; Tasks: desktopicon

[Run]
; Autostart = a Task Scheduler logon task that runs elevated without a UAC
; prompt. (A Startup-folder shortcut to an admin app prompts at every login.)
Filename: "{app}\docky.exe"; Parameters: "--register-autostart"; Tasks: autostart; Flags: runhidden waituntilterminated; StatusMsg: "Setting up start with Windows..."
Filename: "{app}\docky.exe"; Parameters: "--unregister-autostart"; Check: not WizardIsTaskSelected('autostart'); Flags: runhidden waituntilterminated
; runascurrentuser: start it from the already-elevated installer. The default
; (original, unelevated user) is what used to fail with Windows error 740.
Filename: "{app}\docky.exe"; Description: "Start Docky now"; Flags: nowait postinstall skipifsilent runascurrentuser

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM docky.exe /F"; Flags: runhidden; RunOnceId: "StopDocky"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN Docky"; Flags: runhidden; RunOnceId: "RemoveAutostart"

[Code]
const
  WebView2Key = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Url = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
  OldUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\Aaron''s Dashboard_is1';

{ Docky's window is drawn by the WebView2 runtime. Windows 11 always has it;
  a few Windows 10 machines don't. }
function WebView2Installed: Boolean;
var
  Version: String;
begin
  Result := (RegQueryStringValue(HKLM32, WebView2Key, 'pv', Version)
             or RegQueryStringValue(HKCU, WebView2Key, 'pv', Version))
            and (Version <> '') and (Version <> '0.0.0.0');
end;

procedure InstallWebView2;
var
  ResultCode: Integer;
begin
  try
    DownloadTemporaryFile(WebView2Url, 'MicrosoftEdgeWebview2Setup.exe', '', nil);
    Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '',
         SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    MsgBox('Docky needs the Microsoft Edge WebView2 Runtime, and it could not be '
           + 'downloaded automatically. Install it from microsoft.com/edge/webview2 '
           + 'and start Docky again.', mbInformation, MB_OK);
  end;
end;

{ Version 1 was installed as "Aaron's Dashboard" (dashboard.exe, 32-bit
  location, Startup-folder shortcut). Remove it so two copies don't fight
  over the same port. Settings are unaffected: v1 had none. }
procedure RemoveVersion1;
var
  Uninstaller: String;
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM dashboard.exe /F', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  if RegQueryStringValue(HKLM32, OldUninstallKey, 'UninstallString', Uninstaller) then
    Exec(RemoveQuotes(Uninstaller), '/VERYSILENT /NORESTART', '', SW_HIDE,
         ewWaitUntilTerminated, ResultCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    RemoveVersion1;
  if (CurStep = ssPostInstall) and not WebView2Installed then
    InstallWebView2;
end;
