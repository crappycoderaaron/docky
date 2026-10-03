"""
Touchscreen Dashboard — Backend

One self-contained app. Three jobs:
  1. Turn button taps into Apple Music media-key presses.
  2. Watch running processes; switch into "game mode" when a known
     game launches.
  3. Read CPU/GPU temps directly (LibreHardwareMonitorLib linked in —
     not a separate program the user installs or runs).

Opens as its own window via pywebview — no browser, no localhost URL
to type. See docs/WINDOWS_EXE.md for how this gets built and shipped.
"""

import logging
import os
import sys
import threading
import time

import psutil
from flask import Flask, send_from_directory
from flask_socketio import SocketIO

# DEV_MODE=true (set in docker-compose.dev.yml) skips OS-level calls and
# fakes hardware stats, so this runs safely in the Fedora dev container.
# On the real Windows build, leave it unset/false.
DEV_MODE = os.environ.get("DEV_MODE", "false").lower() == "true"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    # --windowed builds have no console (sys.stderr is None), so log to a
    # file next to the exe instead of crashing on the default StreamHandler.
    filename=(os.path.join(os.path.dirname(sys.executable), "dashboard.log")
              if getattr(sys, "frozen", False) else None),
)
log = logging.getLogger("dashboard")

app = Flask(__name__, static_folder=".")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# Map process name -> label shown in game mode. Add your own games here.
GAME_PROCESSES = {
    "VALORANT-Win64-Shipping.exe": "VALORANT",
    "r5apex.exe": "APEX LEGENDS",
}

# Map tile id (matches dashboard.html's launch('steam') calls) -> what to
# run. Use the real .exe path, or a URL/protocol string for things like
# Steam games (steam://rungameid/...) or the browser.
# EDIT THESE to match your actual install paths.
APP_LAUNCHERS = {
    "steam": r"C:\Program Files (x86)\Steam\steamapps\common\MarvelRivals\MarvelRivals_Launcher.exe",
    "valorant": r"C:\Riot Games\VALORANT\live\VALORANT.exe",
    "apex": r"steam://rungameid/1172470",  # Steam game ID, adjust if needed
    "discord": r"C:\Users\Aaron\AppData\Local\Discord\Update.exe --processStart Discord.exe",
    "browser": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
}

current_mode = "normal"

# ---- Apple Music control ---------------------------------------------------
#
# These use real OS media keys (ctypes -> user32.keybd_event), NOT app-level
# shortcuts. Media keys are a separate virtual-key range that Windows routes
# to the active media session (Apple Music) regardless of which window has
# keyboard focus -- so pressing "next track" while a game is focused won't
# leak into the game's controls the way Ctrl/Space combos would.
#
# Trade-off: there's no global media-key equivalent for "show now playing" or
# "mini player" -- those stay as Apple-Music-only shortcuts (FOCUS_ONLY below)
# and will only work if Apple Music actually has focus. Fine for occasional
# use, just don't expect them to work mid-match.

if not DEV_MODE:
    import ctypes
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002

    def _key(vk):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    def _combo(*vks):
        for vk in vks:
            user32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(vks):
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

VK = {
    "play_pause": 0xB3,   # VK_MEDIA_PLAY_PAUSE
    "next": 0xB0,         # VK_MEDIA_NEXT_TRACK
    "previous": 0xB1,     # VK_MEDIA_PREV_TRACK
    "vol_up": 0xAF,       # VK_VOLUME_UP
    "vol_down": 0xAE,     # VK_VOLUME_DOWN
}

# App-focus-required fallbacks (Ctrl, Shift, L, M, Space virtual-key codes)
VK_CTRL, VK_SHIFT, VK_SPACE, VK_L, VK_M = 0x11, 0x10, 0x20, 0x4C, 0x4D
FOCUS_ONLY = {
    "now_playing": (VK_CTRL, VK_L),
    "mini_player": (VK_CTRL, VK_SHIFT, VK_M),
}

@socketio.on("music_command")
def handle_music_command(data):
    action = data.get("action")
    if DEV_MODE:
        log.info("DEV_MODE: would send media action %s", action)
        return
    if action in VK:
        _key(VK[action])
    elif action in FOCUS_ONLY:
        _combo(*FOCUS_ONLY[action])

@socketio.on("launch_app")
def handle_launch_app(data):
    import subprocess
    app_id = data.get("app")
    target = APP_LAUNCHERS.get(app_id)
    if not target:
        log.warning("launch requested for unknown app: %s", app_id)
        return
    if DEV_MODE:
        log.info("DEV_MODE: would launch %s -> %s", app_id, target)
        return
    try:
        if target.startswith(("http://", "https://", "steam://")):
            os.startfile(target)  # Windows-only: opens URLs/protocols via default handler
        else:
            subprocess.Popen(target, shell=True)
    except Exception as e:  # noqa: BLE001 -- user-editable paths, any failure mode possible
        log.warning("failed to launch %s: %s", app_id, e)

# ---- Background: game detection --------------------------------------------

def watch_processes():
    global current_mode
    while True:
        running = {p.name() for p in psutil.process_iter(["name"])}
        new_mode = "normal"
        for proc_name, label in GAME_PROCESSES.items():
            if proc_name in running:
                new_mode = label
                break
        if new_mode != current_mode:
            current_mode = new_mode
            socketio.emit("mode", {"mode": current_mode})
        time.sleep(2)

# ---- Background: hardware stats --------------------------------------------
#
# CPU/GPU temps need a hardware-access library on Windows -- there's no way
# around that, it's an OS restriction, not a tooling choice. Rather than
# requiring LibreHardwareMonitor as a separate running program, its library
# (LibreHardwareMonitorLib.dll, MPL-2.0, free) is linked straight into this
# process via pythonnet. It's bundled inside the installer, not something
# the user installs or runs on its own.
#
# This DOES still trigger a Windows UAC prompt on launch -- any app reading
# per-core sensors needs elevation, no matter whose code does it. That's a
# one-click permission prompt, not an install.
#
# One-time DEV step (not for end users): grab LibreHardwareMonitorLib.dll
# from NuGet and drop it in native/ before building -- see native/GET_DLL.md.

_hw_computer = None

def _init_hardware():
    global _hw_computer
    if DEV_MODE:
        return
    try:
        import clr
        # Installed alongside the exe (see installer.iss), not inside the
        # onefile bundle -- so this looks next to the actual .exe, not _MEIPASS.
        exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
            else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        clr.AddReference(os.path.join(exe_dir, "native", "LibreHardwareMonitorLib"))
        from LibreHardwareMonitor.Hardware import Computer
        _hw_computer = Computer()
        _hw_computer.IsCpuEnabled = True
        _hw_computer.IsGpuEnabled = True
        _hw_computer.Open()
    except Exception as e:  # noqa: BLE001 -- intentional: the hardware lib
        # can throw all sorts of errors depending on the PC's sensors, and
        # we want to fall back to "no temps" rather than crash either way.
        log.warning("hardware library not available: %s", e)
        _hw_computer = None

def _read_temps():
    if _hw_computer is None:
        return None, None
    from LibreHardwareMonitor.Hardware import SensorType
    cpu = gpu = None
    for hw in _hw_computer.Hardware:
        hw.Update()
        sensors = list(hw.Sensors)
        for sub in hw.SubHardware:
            sub.Update()
            sensors += list(sub.Sensors)
        for sensor in sensors:
            if sensor.SensorType != SensorType.Temperature or sensor.Value is None:
                continue
            name = sensor.Name
            if "Package" in name or ("Core" in name and "Average" not in name and cpu is None):
                cpu = sensor.Value
            if "GPU Core" in name or "Hot Spot" in name:
                gpu = sensor.Value
    return cpu, gpu

def watch_hardware():
    while True:
        if DEV_MODE:
            socketio.emit("stats", {"cpu": 55, "gpu": 62})  # fake values
        else:
            try:
                cpu_temp, gpu_temp = _read_temps()
                socketio.emit("stats", {"cpu": cpu_temp, "gpu": gpu_temp})
            except Exception as e:  # noqa: BLE001 -- same reasoning as above
                log.warning("hardware read failed: %s", e)
        time.sleep(2)

# ---- Static frontend --------------------------------------------------------

def resource_path(filename):
    """Works both in dev and inside a PyInstaller --onefile exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, filename)

@app.route("/")
def index():
    return send_from_directory(os.path.dirname(resource_path("dashboard.html")), "dashboard.html")

# ---- Entry point: runs the server, then opens a native app window ----------

def _run_server():
    # DEV_MODE (Docker): bind 0.0.0.0 so the container's port mapping can
    # actually reach it from your Fedora browser.
    # Production (Windows): bind 127.0.0.1 -- only the local pywebview
    # window needs to reach it, no reason to expose it further.
    host = "0.0.0.0" if DEV_MODE else "127.0.0.1"
    socketio.run(app, host=host, port=5000, allow_unsafe_werkzeug=True)

if __name__ == "__main__":
    _init_hardware()
    threading.Thread(target=watch_processes, daemon=True).start()
    threading.Thread(target=watch_hardware, daemon=True).start()
    threading.Thread(target=_run_server, daemon=True).start()

    if DEV_MODE:
        # No GUI in the Fedora dev container -- just keep the server up
        # so you can hit http://localhost:5000 from the host browser.
        while True:
            time.sleep(3600)
    else:
        import webview
        time.sleep(0.5)  # give Flask a moment to bind before loading it
        webview.create_window("Aaron's Dashboard", "http://127.0.0.1:5000",
                               width=480, height=800, resizable=True)
        webview.start()