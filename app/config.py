"""
Docky settings: one small JSON file per Windows user.

Lives in %LOCALAPPDATA%\\Docky (not next to the exe -- Program Files is
read-only for normal users and wiped on reinstall). DOCKY_DATA_DIR overrides
the location, which the tests and the dev container use.
"""

import json
import logging
import os
import threading

log = logging.getLogger("dashboard")

FOCUS_GUARD_MODES = ("fullscreen", "always", "off")

DEFAULTS = {
    # Ordered list of tiles shown in the app area. None = first run, so the
    # server picks sensible defaults from whatever is installed.
    # Each tile: {"id", "name", "kind": "app"|"link", "url"?, "second_screen"}
    "tiles": None,
    # When a launch from Docky may hand focus back to what you were doing:
    #   fullscreen -> only if a fullscreen app/known game had focus (default)
    #   always     -> every launch
    #   off        -> never
    "focus_guard": "fullscreen",
    # Which monitor launched apps are moved to: "docky" (the screen the
    # Docky window is on) or a monitor device name like "\\\\.\\DISPLAY2".
    "target_monitor": "docky",
    # Last window position [x, y, w, h] in physical pixels.
    "window": None,
}

_lock = threading.Lock()


def data_dir():
    base = os.environ.get("DOCKY_DATA_DIR")
    if not base:
        local = os.environ.get("LOCALAPPDATA")
        base = os.path.join(local, "Docky") if local \
            else os.path.join(os.path.expanduser("~"), ".config", "docky")
    os.makedirs(base, exist_ok=True)
    return base


def _path():
    return os.path.join(data_dir(), "config.json")


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as f:
            stored = json.load(f)
        if isinstance(stored, dict):
            cfg.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log.warning("config unreadable, using defaults: %s", e)
    if cfg["focus_guard"] not in FOCUS_GUARD_MODES:
        cfg["focus_guard"] = DEFAULTS["focus_guard"]
    return cfg


def save(cfg):
    """Write atomically so a crash mid-write can't leave a half file."""
    with _lock:
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, _path())
