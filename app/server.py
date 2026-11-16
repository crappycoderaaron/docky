"""
Docky -- touchscreen dashboard backend.

One self-contained app:
  1. Sound: real master volume/mute, mic mute and a per-app mixer (audio.py).
  2. Music: now-playing info + transport for any player (media.py).
  3. Apps: installed programs found automatically, shown as icon tiles,
     chosen from a checklist (apps.py).
  4. Launching without stealing focus from a game, with launched windows
     moved to Docky's screen (winfocus.py).
  5. Game mode when a known game runs, and CPU/GPU temps read directly
     (LibreHardwareMonitorLib linked in -- nothing extra to install or run).

Opens as its own window via pywebview -- no browser, no localhost URL to
type. See docs/WINDOWS_EXE.md for how this gets built and shipped.
"""

import logging
import os
import sys
import threading
import time

import apps
import autostart
import config
import psutil
from audio import AudioController
from flask import Flask, Response, abort, request, send_from_directory
from flask_socketio import SocketIO
from media import MediaController
from winfocus import FocusGuard

# DEV_MODE=true (set in docker-compose.dev.yml) skips OS-level calls and
# fakes hardware, audio, media and the app list, so this runs safely in the
# Fedora dev container. On the real Windows build, leave it unset/false.
DEV_MODE = os.environ.get("DEV_MODE", "false").lower() == "true"
FROZEN = getattr(sys, "frozen", False)
PORT = 5000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    # --windowed builds have no console (sys.stderr is None), so log to a
    # file in the data folder instead of crashing on the default StreamHandler.
    filename=os.path.join(config.data_dir(), "docky.log") if FROZEN else None,
)
log = logging.getLogger("dashboard")


def resource_path(*parts):
    """Works both in dev and inside a PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


app = Flask(__name__, static_folder=resource_path("static"), static_url_path="/static")
# Same-origin only (the default). The old "*" let any web page open in a
# browser on this PC connect to Docky and press its buttons.
socketio = SocketIO(app, async_mode="threading")

# Map process name -> label shown in game mode. Add your own games here.
GAME_PROCESSES = {
    "VALORANT-Win64-Shipping.exe": "VALORANT",
    "GRB.exe": "GHOST RECON BREAKPOINT",
    "GRB_vulkan.exe": "GHOST RECON BREAKPOINT",
    "r5apex.exe": "APEX LEGENDS",
    "r5apex_dx12.exe": "APEX LEGENDS",
    "cod.exe": "CALL OF DUTY",
}

current_mode = "normal"
cfg = config.load()
cfg_lock = threading.RLock()

# ---- Key presses ------------------------------------------------------------
#
# Real OS media keys (ctypes -> user32.keybd_event). Windows routes these to
# the active media session regardless of which window has keyboard focus, so
# they never leak into a game's controls. Only used as the fallback when the
# now-playing API (media.py) is unavailable; volume no longer uses keys at all.

VK = {
    "play_pause": 0xB3,   # VK_MEDIA_PLAY_PAUSE
    "next": 0xB0,         # VK_MEDIA_NEXT_TRACK
    "previous": 0xB1,     # VK_MEDIA_PREV_TRACK
}

# Xbox Game Bar global shortcuts (work while a game has focus).
VK_LWIN, VK_ALT, VK_PRINTSCREEN, VK_R = 0x5B, 0x12, 0x2C, 0x52
GAME_ACTIONS = {
    "screenshot": (VK_LWIN, VK_ALT, VK_PRINTSCREEN),
    "record": (VK_LWIN, VK_ALT, VK_R),
}


def _press(*vks):
    if DEV_MODE:
        log.info("DEV_MODE: would press keys %s", [hex(v) for v in vks])
        return
    import ctypes
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 0x0002, 0)  # KEYEVENTF_KEYUP


def _media_key(action):
    if action in VK:
        _press(VK[action])


# ---- Controllers ------------------------------------------------------------

def _emit(event, data):
    socketio.emit(event, data)


def _app_name(app_id):
    for item in apps.catalog(DEV_MODE):
        if item["id"].lower() == (app_id or "").lower():
            return item["name"]
    return None


audio = AudioController(_emit, dev_mode=DEV_MODE)
media = MediaController(_emit, _media_key, dev_mode=DEV_MODE, name_for=_app_name)
guard = FocusGuard(lambda: dict(cfg), GAME_PROCESSES, dev_mode=DEV_MODE,
                   on_target=lambda name: _emit("return_target", {"name": name}))
_window = None  # the pywebview window, once created


# ---- Tiles / settings -------------------------------------------------------

def _tiles():
    with cfg_lock:
        # Tiles saved by an older version carry no category: fill it in.
        return [dict(t, category=apps.category_of(t)) for t in cfg["tiles"] or []]


def _return_target_name():
    """Label for the Back-to-game button; None when there is nothing to return to."""
    if DEV_MODE:  # no real windows in the dev container: pretend a game runs
        return "VALORANT (dev mode)"
    return guard.return_target_name()


def _save_tiles(tiles):
    with cfg_lock:
        cfg["tiles"] = tiles
        config.save(cfg)
    _emit("tiles", {"tiles": tiles})


def _ensure_first_run_tiles():
    """First start: pre-pick common apps that are actually installed."""
    catalog = apps.catalog(DEV_MODE)
    with cfg_lock:
        if cfg["tiles"] is not None:
            return
    _save_tiles(apps.default_tiles(catalog))


def _catalog_payload(refresh=False):
    catalog = apps.catalog(DEV_MODE, refresh=refresh)
    chosen = {t["id"]: t for t in _tiles()}
    rows = [{"id": a["id"], "name": a["name"], "kind": "app",
             "category": apps.category_of(a), "selected": a["id"] in chosen,
             "second_screen": chosen[a["id"]]["second_screen"] if a["id"] in chosen
             else apps.wants_second_screen(a)} for a in catalog]
    links = [dict(t, selected=True) for t in chosen.values() if t.get("kind") == "link"]
    return {"apps": rows, "links": links}


def _settings_payload():
    with cfg_lock:
        return {"focus_guard": cfg["focus_guard"], "target_monitor": cfg["target_monitor"],
                "monitors": [{"name": m["name"], "primary": m["primary"],
                              "size": [m["rect"][2] - m["rect"][0], m["rect"][3] - m["rect"][1]]}
                             for m in guard.monitors()]}


@socketio.on("connect")
def handle_connect():
    socketio.emit("tiles", {"tiles": _tiles()}, to=request.sid)
    socketio.emit("settings", _settings_payload(), to=request.sid)
    socketio.emit("mode", {"mode": current_mode}, to=request.sid)
    socketio.emit("return_target", {"name": _return_target_name()}, to=request.sid)
    if audio.state():
        socketio.emit("audio", audio.state(), to=request.sid)
    socketio.emit("media", media.state(), to=request.sid)


@socketio.on("get_catalog")
def handle_get_catalog(data=None):
    socketio.emit("catalog", _catalog_payload(bool((data or {}).get("refresh"))), to=request.sid)


@socketio.on("set_tile")
def handle_set_tile(data):
    """Checklist tick/untick for an installed app."""
    app_id, selected = data.get("id"), bool(data.get("selected"))
    tiles = [t for t in _tiles() if t["id"] != app_id]
    if selected:
        match = next((a for a in apps.catalog(DEV_MODE) if a["id"] == app_id), None)
        if match is None:
            return
        tiles.append(apps.make_tile(match))
    _save_tiles(tiles)


@socketio.on("set_second_screen")
def handle_set_second_screen(data):
    tiles = _tiles()
    for tile in tiles:
        if tile["id"] == data.get("id"):
            tile["second_screen"] = bool(data.get("on"))
    _save_tiles(tiles)


@socketio.on("move_tile")
def handle_move_tile(data):
    tiles = _tiles()
    index = next((i for i, t in enumerate(tiles) if t["id"] == data.get("id")), None)
    if index is None:
        return
    target = apps.neighbour_index(tiles, index, data.get("direction"))
    if target is not None:
        tiles[index], tiles[target] = tiles[target], tiles[index]
        _save_tiles(tiles)


@socketio.on("add_link")
def handle_add_link(data):
    tile = apps.make_link(data.get("name"), data.get("url"))
    if tile is None:
        socketio.emit("toast", {"text": "That link doesn't look right (use https://…)"},
                      to=request.sid)
        return
    _save_tiles(_tiles() + [tile])
    socketio.emit("catalog", _catalog_payload(), to=request.sid)


@socketio.on("remove_tile")
def handle_remove_tile(data):
    _save_tiles([t for t in _tiles() if t["id"] != data.get("id")])
    socketio.emit("catalog", _catalog_payload(), to=request.sid)


@socketio.on("set_option")
def handle_set_option(data):
    key, value = data.get("key"), data.get("value")
    with cfg_lock:
        valid = (key == "focus_guard" and value in config.FOCUS_GUARD_MODES) or (
            key == "target_monitor" and isinstance(value, str) and len(value) < 64)
        if not valid:
            return
        cfg[key] = value
        config.save(cfg)
    _emit("settings", _settings_payload())


@socketio.on("editing")
def handle_editing(data):
    """Settings opened/closed: Docky may only take keyboard focus while open."""
    on = bool(data.get("on"))
    if _window is not None:
        _window.focus = on  # pywebview re-applies no-activate from this flag
    guard.set_editing(on)


# ---- Launching --------------------------------------------------------------

@socketio.on("launch")
def handle_launch(data):
    tile = next((t for t in _tiles() if t["id"] == data.get("id")), None)
    if tile is None:
        log.warning("launch requested for unknown tile: %s", data.get("id"))
        return
    if DEV_MODE:
        log.info("DEV_MODE: would launch %s (second screen: %s)",
                 tile["name"], tile["second_screen"])
        return
    try:
        snapshot = guard.before_launch()
        apps.launch(tile, {a["id"] for a in apps.catalog()})
        guard.after_launch(snapshot, tile.get("second_screen", True))
    except Exception as e:  # noqa: BLE001 -- any shell failure: tell the user
        log.warning("failed to launch %s: %s", tile["name"], e)
        socketio.emit("toast", {"text": "Couldn't open " + tile["name"]}, to=request.sid)


# ---- Sound + music ----------------------------------------------------------

@socketio.on("set_volume")
def handle_set_volume(data):
    audio.set_volume(data.get("value"))


@socketio.on("toggle_mute")
def handle_toggle_mute():
    audio.set_mute()


@socketio.on("toggle_mic")
def handle_toggle_mic():
    audio.set_mic_mute()


@socketio.on("set_app_volume")
def handle_set_app_volume(data):
    audio.set_app_volume(data.get("name"), data.get("value"))


@socketio.on("toggle_app_mute")
def handle_toggle_app_mute(data):
    audio.set_app_mute(data.get("name"))


@socketio.on("music_command")
def handle_music_command(data):
    media.command(data.get("action"))


@socketio.on("back_to_game")
def handle_back_to_game():
    if DEV_MODE:
        log.info("DEV_MODE: would return focus to %s", _return_target_name())
        return
    if not guard.back_to_game():
        socketio.emit("toast", {"text": "Nothing to go back to"}, to=request.sid)


@socketio.on("game_action")
def handle_game_action(data):
    keys = GAME_ACTIONS.get(data.get("action"))
    if keys:
        _press(*keys)


# ---- Background: game detection --------------------------------------------

def watch_processes():
    global current_mode
    while True:
        running = {p.info["name"] for p in psutil.process_iter(["name"])}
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
# This is why Docky runs elevated -- any app reading per-core sensors needs
# it, no matter whose code does it.

_hw_computer = None

def _init_hardware():
    global _hw_computer
    if DEV_MODE:
        return
    try:
        import clr
        # Installed alongside the exe (see installer.iss), not inside the
        # PyInstaller bundle -- so this looks next to the actual .exe.
        exe_dir = os.path.dirname(sys.executable) if FROZEN \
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

# ---- HTTP -------------------------------------------------------------------

@app.route("/")
def index():
    return send_from_directory(resource_path(), "dashboard.html")


@app.route("/icon")
def icon():
    app_id = request.args.get("id", "")
    if DEV_MODE or not any(a["id"] == app_id for a in apps.catalog(DEV_MODE)):
        abort(404)  # dev container has no icons; the UI shows letter tiles
    png = apps.icon_png(app_id)
    if png is None:
        abort(404)
    return Response(png, mimetype="image/png", headers={"Cache-Control": "max-age=86400"})


# ---- Entry point ------------------------------------------------------------

def _run_server():
    # DEV_MODE (Docker): bind 0.0.0.0 so the container's port mapping can
    # actually reach it from your Fedora browser.
    # Production (Windows): bind 127.0.0.1 -- only the local pywebview
    # window needs to reach it, no reason to expose it further.
    host = "0.0.0.0" if DEV_MODE else "127.0.0.1"
    socketio.run(app, host=host, port=PORT, allow_unsafe_werkzeug=True)


def _remember_window():
    """Save Docky's position when it changes, so it reopens where you left it."""
    while True:
        time.sleep(5)
        rect = guard.dock_rect()
        with cfg_lock:
            if rect and rect != cfg.get("window"):
                cfg["window"] = rect
                config.save(cfg)


def _on_window_shown():
    try:
        guard.attach(_window.native.Handle.ToInt64())
        guard.place_dock(cfg.get("window"))
        threading.Thread(target=_remember_window, daemon=True).start()
    except Exception as e:  # noqa: BLE001 -- cosmetic features; never block startup
        log.warning("window setup failed: %s", e)


def _already_running():
    import socket
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", PORT)) == 0


def selftest(report_path):
    """
    `docky.exe --selftest out.json`: exercise every Windows integration once
    and write what happened. CI runs this against the packaged exe so a
    missing bundled module or broken API binding fails the build, not the user.
    """
    import json

    results = {}

    def check(name, fn):
        try:
            results[name] = {"ok": True, "detail": fn()}
        except Exception as e:  # noqa: BLE001 -- the point is to report it
            results[name] = {"ok": False, "detail": repr(e)}

    def check_audio():
        import pycaw.api.audioclient
        import pycaw.api.audiopolicy
        import pycaw.api.endpointvolume  # noqa: F401 -- must be in the bundle
        audio.start()
        deadline = time.time() + 10
        while audio.state() is None and time.time() < deadline:
            time.sleep(0.1)
        if audio.state() is None:
            raise RuntimeError("audio worker never reported a state")
        return audio.state()  # available=False is fine: CI machines have no sound card

    def check_media():
        import asyncio

        import winrt.windows.foundation
        import winrt.windows.foundation.collections
        import winrt.windows.storage.streams  # noqa: F401 -- must be in the bundle
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        async def probe():
            manager = await Manager.request_async()
            return {"sessions": len(manager.get_sessions())}

        return asyncio.run(asyncio.wait_for(probe(), 20))

    def check_apps():
        found = apps.catalog()
        if not found:
            raise RuntimeError("no installed apps found")
        icons = sum(1 for a in found[:15] if apps.icon_png(a["id"]))
        if not icons:
            raise RuntimeError("no icon could be extracted")
        return {"apps": len(found), "icons_of_first_15": icons}

    def check_focus():
        from winfocus import _Win
        win = _Win()
        probe = FocusGuard(dict, GAME_PROCESSES)
        probe._last_other = win.foreground()
        probe._refresh_target()  # the Back-to-game lookup, against real windows
        found = apps.catalog()
        return {"monitors": win.monitors(), "windows": len(win.app_windows()),
                "foreground": win.foreground(),
                "foreground_title": win.title(win.foreground()),
                "return_target": probe.return_target_name(),
                "categories": {c: sum(1 for a in found if a["category"] == c)
                               for c in apps.CATEGORIES}}

    def check_window_stack():
        import clr  # noqa: F401 -- pythonnet, for pywebview + sensors
        import webview  # noqa: F401
        return "imported"

    for name, fn in (("audio", check_audio), ("media", check_media), ("apps", check_apps),
                     ("focus", check_focus), ("window_stack", check_window_stack)):
        check(name, fn)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    return 0 if all(r["ok"] for r in results.values()) else 1


def main(argv):
    global _window
    if "--selftest" in argv:
        return selftest(argv[argv.index("--selftest") + 1])
    if "--register-autostart" in argv:
        ok, message = autostart.register(sys.executable)
        log.info("autostart register: %s %s", ok, message)
        return 0 if ok else 1
    if "--unregister-autostart" in argv:
        ok, message = autostart.unregister()
        log.info("autostart unregister: %s %s", ok, message)
        return 0 if ok else 1

    if not DEV_MODE and _already_running():
        log.info("Docky is already running; exiting")
        return 0

    _init_hardware()
    audio.start()
    media.start()
    threading.Thread(target=_ensure_first_run_tiles, daemon=True).start()
    threading.Thread(target=watch_processes, daemon=True).start()
    threading.Thread(target=watch_hardware, daemon=True).start()
    threading.Thread(target=_run_server, daemon=True).start()

    if DEV_MODE:
        # No GUI in the Fedora dev container -- just keep the server up
        # so you can hit http://localhost:5000 from the host browser.
        while True:
            time.sleep(3600)
    import webview
    time.sleep(0.5)  # give Flask a moment to bind before loading it
    # focus=False: a "no-activate" window, so touching Docky never pulls
    # keyboard focus away from the game on the other screen.
    _window = webview.create_window("Docky", f"http://127.0.0.1:{PORT}",
                                    width=480, height=800, resizable=True, focus=False)
    _window.events.shown += _on_window_shown
    webview.start()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
