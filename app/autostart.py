"""
Start-with-Windows via Task Scheduler.

Docky needs admin rights (hardware sensors). A Startup-folder shortcut to an
admin app means a UAC prompt at every login -- or Windows silently not
starting it. A logon task with "run with highest privileges" starts it
elevated with no prompt, which is how elevated tray tools are meant to do it.

Built from XML instead of `schtasks /SC ONLOGON` flags because the flag form
bakes in two bad defaults: "only on AC power" and "kill after 3 days".
"""

import os
import subprocess
import tempfile
from xml.sax.saxutils import escape

TASK_NAME = "Docky"


def task_xml(exe_path, user):
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts the Docky touchscreen dashboard when you sign in.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>PT10S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe_path)}</Command>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args):
    return subprocess.run(["schtasks.exe", *args], capture_output=True, text=True, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def register(exe_path):
    """Create/replace the logon task. Needs an elevated process. Returns (ok, message)."""
    user = os.environ.get("USERNAME", "")
    domain = os.environ.get("USERDOMAIN", "")
    if not user:
        return False, "cannot determine the current user"
    fd, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(task_xml(exe_path, f"{domain}\\{user}" if domain else user))
        result = _schtasks("/Create", "/F", "/TN", TASK_NAME, "/XML", path)
    finally:
        os.unlink(path)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def unregister():
    result = _schtasks("/Delete", "/F", "/TN", TASK_NAME)
    return result.returncode == 0, (result.stdout + result.stderr).strip()
