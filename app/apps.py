"""
Installed-app discovery, icons and launching.

Discovery uses the same list the Windows Start menu is built from
(`Get-StartApps` -> the shell's AppsFolder). That one source covers classic
desktop programs, Store/UWP apps (Apple Music, Xbox, ...) and anything else
with a Start menu entry, and every entry can be launched and asked for its
icon by the same id -- no per-app paths to maintain.
"""

import json
import logging
import os
import re
import struct
import subprocess
import threading
import uuid
import zlib
from hashlib import sha1
from urllib.parse import urlparse

import config

log = logging.getLogger("dashboard")

ICON_SIZE = 96
LINK_SCHEMES = ("http", "https", "steam")

# Start menu clutter nobody wants as a dock tile.
_NOISE = re.compile(
    r"uninstall|readme|read me|release notes|documentation|\bhelp\b|license|"
    r"\bmanual\b|website|web site|\bfaq\b|changelog|report a (bug|problem)|"
    r"\bsdk\b|command prompt for|\bdebuggable\b",
    re.IGNORECASE,
)

# Names pre-ticked on first run, in tile order. Only ones actually installed
# are used; everything else stays available in the checklist.
_FIRST_RUN = ("steam", "discord", "valorant", "ubisoft connect", "apple music",
              "spotify", "google chrome", "microsoft edge", "firefox")

# Things that should open where they want to (usually the primary screen):
# games and game launchers. Just the default for the per-app
# "open on Docky's screen" switch -- it can be flipped in the checklist.
_GAME_HINT = re.compile(
    r"steam://|com\.epicgames\.launcher://|valorant|riot|league of legends|"
    r"ghost recon|apex legends|counter-strike|fortnite|\bsteam\b|epic games|"
    r"ubisoft|battle\.net|ea app|xbox|rockstar|gog galaxy",
    re.IGNORECASE,
)

_DEV_CATALOG = [
    {"id": "dev.steam", "name": "Steam"},
    {"id": "dev.discord", "name": "Discord"},
    {"id": "dev.valorant", "name": "VALORANT"},
    {"id": "dev.breakpoint", "name": "Tom Clancy's Ghost Recon Breakpoint"},
    {"id": "dev.chrome", "name": "Google Chrome"},
    {"id": "dev.applemusic", "name": "Apple Music"},
    {"id": "dev.spotify", "name": "Spotify"},
    {"id": "dev.obs", "name": "OBS Studio"},
    {"id": "dev.notepad", "name": "Notepad"},
    {"id": "dev.calc", "name": "Calculator"},
]

_catalog = None
_catalog_lock = threading.Lock()


# ---- Discovery --------------------------------------------------------------

def parse_start_apps(text):
    """Turn `Get-StartApps | ConvertTo-Json` output into [{"id", "name"}]."""
    text = (text or "").strip().lstrip("﻿")
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, dict):  # PowerShell emits a bare object for one result
        data = [data]
    seen, apps = set(), []
    for item in data:
        name = str(item.get("Name") or "").strip()
        app_id = str(item.get("AppID") or "").strip()
        if not name or not app_id or app_id in seen or _NOISE.search(name):
            continue
        seen.add(app_id)
        apps.append({"id": app_id, "name": name})
    apps.sort(key=lambda a: a["name"].lower())
    return apps


def _scan():
    cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
           "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[:300])
    return parse_start_apps(out.stdout.decode("utf-8", "replace"))


def catalog(dev_mode=False, refresh=False):
    """Every installed app with a Start menu entry. Cached; refresh rescans."""
    global _catalog
    with _catalog_lock:
        if _catalog is None or refresh:
            if dev_mode:
                _catalog = list(_DEV_CATALOG)
            else:
                try:
                    _catalog = _scan()
                    log.info("found %d installed apps", len(_catalog))
                except Exception as e:  # noqa: BLE001 -- PowerShell may be
                    # blocked or missing; keep whatever we had rather than die.
                    log.warning("app scan failed: %s", e)
                    _catalog = _catalog or []
        return list(_catalog)


# ---- Tiles ------------------------------------------------------------------

def wants_second_screen(app):
    """Default for the per-tile 'open on Docky's screen' switch."""
    return not _GAME_HINT.search(app["name"] + " " + app["id"])


def make_tile(app):
    return {"id": app["id"], "name": app["name"], "kind": "app",
            "second_screen": wants_second_screen(app)}


def default_tiles(apps):
    tiles = []
    for wanted in _FIRST_RUN:
        for app in apps:
            if app["name"].lower() == wanted or app["name"].lower().startswith(wanted + " "):
                if all(t["id"] != app["id"] for t in tiles):
                    tiles.append(make_tile(app))
                break
    return tiles


def make_link(name, url):
    """Validate a user-entered web link and build its tile. None if invalid."""
    name, url = (name or "").strip()[:40], (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in LINK_SCHEMES or not (parsed.netloc or parsed.path.strip("/")):
        return None
    if any(c in url for c in '"<>|^ \t\r\n'):
        return None
    return {"id": "link:" + uuid.uuid4().hex[:12], "name": name or parsed.netloc,
            "kind": "link", "url": url, "second_screen": True}


# ---- Launching --------------------------------------------------------------

def launch(tile, known_ids):
    """
    Start a tile's app or link through Explorer.

    Docky itself runs elevated (hardware sensors need it). Starting programs
    directly from here would make Discord, the browser, etc. run as admin too.
    Handing the request to explorer.exe makes the already-running, normal
    desktop shell do the launch, so apps start with normal rights -- and it is
    the one launch path that works for desktop apps, Store apps and URLs alike.
    """
    if tile.get("kind") == "link":
        target = tile.get("url", "")
        if urlparse(target).scheme not in LINK_SCHEMES:
            raise ValueError("link scheme not allowed")
    else:
        if tile["id"] not in known_ids:
            raise ValueError("not an installed app")
        target = "shell:AppsFolder\\" + tile["id"]
    subprocess.Popen(["explorer.exe", target],
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---- Icons ------------------------------------------------------------------

def encode_png(bgra, width, height):
    """
    Encode a top-down, premultiplied-alpha BGRA bitmap (what the Windows shell
    hands out) as an RGBA PNG. Pure Python so no imaging library is bundled.
    """
    if len(bgra) != width * height * 4:
        raise ValueError("bitmap size mismatch")
    # Old icons carry no alpha channel at all: every alpha byte is 0, which
    # would encode as a fully invisible image. Treat those as opaque.
    opaque = not any(bgra[3::4])
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # PNG filter type: none
        row = bgra[y * width * 4:(y + 1) * width * 4]
        for x in range(0, len(row), 4):
            b, g, r, a = row[x], row[x + 1], row[x + 2], row[x + 3]
            if opaque:
                a = 255
            elif 0 < a < 255:  # undo premultiplication
                r, g, b = (min(255, c * 255 // a) for c in (r, g, b))
            rows += bytes((r, g, b, a))

    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
            + chunk(b"IEND", b""))


def _shell_icon_bgra(parsing_name, size):
    """Ask the Windows shell for an item's icon. Returns (bgra, w, h)."""
    import ctypes
    from ctypes import POINTER, Structure, byref, c_int, c_long, c_void_p, wintypes

    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class SIZE(Structure):
        _fields_ = (("cx", c_long), ("cy", c_long))

    class IShellItemImageFactory(IUnknown):
        _iid_ = GUID("{bcc18b79-ba16-442f-80c4-8a59c30c463b}")
        _methods_ = (COMMETHOD([], HRESULT, "GetImage",
                               (["in"], SIZE, "size"),
                               (["in"], c_int, "flags"),
                               (["out"], POINTER(c_void_p), "phbm")),)

    class BITMAP(Structure):
        _fields_ = [("bmType", c_long), ("bmWidth", c_long), ("bmHeight", c_long),
                    ("bmWidthBytes", c_long), ("bmPlanes", wintypes.WORD),
                    ("bmBitsPixel", wintypes.WORD), ("bmBits", c_void_p)]

    class BITMAPINFOHEADER(Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", c_long), ("biHeight", c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", c_long), ("biYPelsPerMeter", c_long),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    shell32, gdi32, user32 = ctypes.windll.shell32, ctypes.windll.gdi32, ctypes.windll.user32
    shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(POINTER(IShellItemImageFactory))]
    shell32.SHCreateItemFromParsingName.restype = ctypes.HRESULT
    gdi32.GetObjectW.argtypes = [c_void_p, c_int, c_void_p]
    gdi32.GetDIBits.argtypes = [c_void_p, c_void_p, wintypes.UINT, wintypes.UINT,
                                c_void_p, c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [c_void_p]
    user32.GetDC.restype = c_void_p
    user32.GetDC.argtypes = [c_void_p]
    user32.ReleaseDC.argtypes = [c_void_p, c_void_p]

    try:
        comtypes.CoInitialize()  # per thread; harmless if already done
    except OSError:
        pass
    factory = POINTER(IShellItemImageFactory)()
    shell32.SHCreateItemFromParsingName(
        parsing_name, None, byref(IShellItemImageFactory._iid_), byref(factory))
    hbitmap = factory.GetImage(SIZE(size, size), 0x4)  # SIIGBF_ICONONLY
    try:
        bm = BITMAP()
        if not gdi32.GetObjectW(hbitmap, ctypes.sizeof(bm), byref(bm)):
            raise OSError("GetObject failed")
        width, height = bm.bmWidth, abs(bm.bmHeight)
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(header)
        header.biWidth, header.biHeight = width, -height  # negative = top-down
        header.biPlanes, header.biBitCount, header.biCompression = 1, 32, 0
        pixels = ctypes.create_string_buffer(width * height * 4)
        hdc = user32.GetDC(None)
        try:
            if not gdi32.GetDIBits(hdc, hbitmap, 0, height, pixels, byref(header), 0):
                raise OSError("GetDIBits failed")
        finally:
            user32.ReleaseDC(None, hdc)
        return pixels.raw, width, height
    finally:
        gdi32.DeleteObject(hbitmap)


def icon_png(app_id):
    """PNG bytes for an installed app's icon, cached on disk. None if unavailable."""
    cache_dir = os.path.join(config.data_dir(), "icons")
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, sha1(app_id.encode("utf-8")).hexdigest() + ".png")
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        pass
    try:
        png = encode_png(*_shell_icon_bgra("shell:AppsFolder\\" + app_id, ICON_SIZE))
    except Exception as e:  # noqa: BLE001 -- any shell/COM failure just means
        # "no icon"; the UI falls back to a letter tile.
        log.info("no icon for %s: %s", app_id, e)
        return None
    with open(path, "wb") as f:
        f.write(png)
    return png
