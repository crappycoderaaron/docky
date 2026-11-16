"""
Keeping Docky out of the game's way.

Three separate problems, each handled here:

1. Touching Docky must not take keyboard focus. A fullscreen game that loses
   focus minimises or drops out of exclusive mode. Docky's window is created
   "no-activate" (like the on-screen keyboard), and a small watchdog hands
   focus straight back if Windows activates it anyway.

2. An app started from Docky normally jumps to the foreground. After a launch
   the guard watches for the new window and gives focus back to what you were
   doing (see focus_guard in config.py for when).

3. Launched apps should open on Docky's monitor, not on top of the game. The
   same guard moves the new window to the target monitor, into the space next
   to Docky when there is room.

The geometry and decision logic is plain Python (tested on any OS); the
user32 calls live in _Win and are only touched on Windows.
"""

import logging
import threading
import time

log = logging.getLogger("dashboard")

WATCH_SECONDS = 20       # how long to look for a launched app's window
SETTLE_SECONDS = 8       # keep watching this long after the first window shows
RAISE_SECONDS = 6        # window in which an already-open app may be raised
MIN_SIDE_SPACE = 480     # px next to Docky needed to tile an app beside it

# Shell surfaces that become "foreground" briefly but are never the launched app.
_SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW",
                  "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
                  "MultitaskingViewFrame", "TaskSwitcherWnd", "ForegroundStaging",
                  "TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow"}


# ---- Pure logic -------------------------------------------------------------

def covers(window, monitor):
    """True if rect `window` fully covers rect `monitor` (a fullscreen window)."""
    return (window[0] <= monitor[0] and window[1] <= monitor[1]
            and window[2] >= monitor[2] and window[3] >= monitor[3])


def area_beside(work, dock, min_space=MIN_SIDE_SPACE):
    """
    Where a launched app should go on the monitor with work area `work`,
    given Docky occupies `dock` (both (left, top, right, bottom)).

    Returns the largest free strip left/right/above/below Docky if one is at
    least `min_space` wide/tall; otherwise the whole work area (e.g. Docky
    fills a small touchscreen, or is not on this monitor at all).
    """
    left, top, right, bottom = work
    if dock is None or dock[2] <= left or dock[0] >= right or dock[3] <= top or dock[1] >= bottom:
        return work
    strips = [
        (left, top, max(left, dock[0]), bottom),      # left of Docky
        (min(right, dock[2]), top, right, bottom),    # right of Docky
        (left, top, right, max(top, dock[1])),        # above
        (left, min(bottom, dock[3]), right, bottom),  # below
    ]
    best = max(strips, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    if best[2] - best[0] < min_space or best[3] - best[1] < min_space:
        return work
    return best


def pick_monitor(monitors, setting, dock_rect):
    """
    Choose the monitor launched apps go to. `monitors` is a list of
    {"name", "rect", "work", "primary"}. Returns one of them or None.
    """
    if not monitors:
        return None
    for monitor in monitors:
        if monitor["name"] == setting:
            return monitor
    if dock_rect is not None:  # "docky": the monitor holding most of the dock
        def overlap(m):
            r = m["rect"]
            w = min(r[2], dock_rect[2]) - max(r[0], dock_rect[0])
            h = min(r[3], dock_rect[3]) - max(r[1], dock_rect[1])
            return max(0, w) * max(0, h)
        best = max(monitors, key=overlap)
        if overlap(best) > 0:
            return best
    secondary = [m for m in monitors if not m["primary"]]
    return secondary[0] if secondary else monitors[0]


def should_protect(mode, is_fullscreen, is_game):
    """Does the window that had focus before a launch get it back?"""
    if mode == "always":
        return True
    if mode == "fullscreen":
        return bool(is_fullscreen or is_game)
    return False


def pick_return_target(game, last_fullscreen, last_other):
    """
    What "Back to game" returns to. Each argument is (window, label) or None,
    already checked to still exist: a running known game wins, then the last
    fullscreen window that had focus, then whatever had focus last.
    """
    return game or last_fullscreen or last_other


def initial_dock_rect(monitors, saved, width=480, height=800):
    """Where Docky's own window opens: last position, else a secondary screen."""
    if saved and len(saved) == 4:
        x, y, w, h = saved
        for m in monitors:
            r = m["rect"]
            if r[0] <= x + w // 2 < r[2] and r[1] <= y + 20 < r[3] and w >= 200 and h >= 200:
                return [x, y, w, h]
    secondary = [m for m in monitors if not m["primary"]]
    if not secondary:
        return None  # single screen: let Windows place it
    work = secondary[0]["work"]
    return [work[0], work[1], min(width, work[2] - work[0]), min(height, work[3] - work[1])]


# ---- Windows calls ----------------------------------------------------------

class _Win:
    """Thin user32 wrapper. Instantiated only on Windows."""

    GWL_EXSTYLE = -20
    WS_EX_NOACTIVATE = 0x08000000
    WS_EX_TOOLWINDOW = 0x00000080
    SW_SHOWNOACTIVATE = 4
    SW_RESTORE = 9
    SWP_NOZORDER, SWP_NOACTIVATE, SWP_ASYNC = 0x0004, 0x0010, 0x4000

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        u = self.u = ctypes.windll.user32
        self.k = ctypes.windll.kernel32
        self.dwm = ctypes.windll.dwmapi
        hwnd, rect_p = wintypes.HWND, ctypes.POINTER(wintypes.RECT)
        self.EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd, wintypes.LPARAM)
        self.MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, rect_p, wintypes.LPARAM)
        signatures = {
            "GetForegroundWindow": (hwnd, []),
            "SetForegroundWindow": (wintypes.BOOL, [hwnd]),
            "IsWindow": (wintypes.BOOL, [hwnd]),
            "IsWindowVisible": (wintypes.BOOL, [hwnd]),
            "IsIconic": (wintypes.BOOL, [hwnd]),
            "ShowWindow": (wintypes.BOOL, [hwnd, ctypes.c_int]),
            "GetWindowRect": (wintypes.BOOL, [hwnd, rect_p]),
            "GetWindowTextLengthW": (ctypes.c_int, [hwnd]),
            "GetWindowTextW": (ctypes.c_int, [hwnd, wintypes.LPWSTR, ctypes.c_int]),
            "GetClassNameW": (ctypes.c_int, [hwnd, wintypes.LPWSTR, ctypes.c_int]),
            "GetWindow": (hwnd, [hwnd, wintypes.UINT]),
            "GetWindowLongW": (wintypes.LONG, [hwnd, ctypes.c_int]),
            "SetWindowLongW": (wintypes.LONG, [hwnd, ctypes.c_int, wintypes.LONG]),
            "GetWindowThreadProcessId": (wintypes.DWORD, [hwnd, ctypes.POINTER(wintypes.DWORD)]),
            "AttachThreadInput": (wintypes.BOOL, [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]),
            "SetWindowPos": (wintypes.BOOL, [hwnd, hwnd, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_int, ctypes.c_int, wintypes.UINT]),
            "EnumWindows": (wintypes.BOOL, [self.EnumWindowsProc, wintypes.LPARAM]),
            "EnumDisplayMonitors": (wintypes.BOOL, [wintypes.HDC, rect_p,
                                                    self.MonitorEnumProc, wintypes.LPARAM]),
            "MonitorFromWindow": (wintypes.HANDLE, [hwnd, wintypes.DWORD]),
            "GetMonitorInfoW": (wintypes.BOOL, [wintypes.HANDLE, ctypes.c_void_p]),
        }
        for name, (restype, argtypes) in signatures.items():
            fn = getattr(u, name)
            fn.restype, fn.argtypes = restype, argtypes
        self.k.GetCurrentThreadId.restype = wintypes.DWORD

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                        ("szDevice", wintypes.WCHAR * 32)]
        self.MONITORINFOEXW = MONITORINFOEXW

    @staticmethod
    def _tuple(rect):
        return (rect.left, rect.top, rect.right, rect.bottom)

    def _monitor_info(self, handle):
        info = self.MONITORINFOEXW()
        info.cbSize = self.ctypes.sizeof(info)
        if not self.u.GetMonitorInfoW(handle, self.ctypes.byref(info)):
            return None
        return {"name": info.szDevice, "rect": self._tuple(info.rcMonitor),
                "work": self._tuple(info.rcWork), "primary": bool(info.dwFlags & 1)}

    def monitors(self):
        found = []

        def collect(handle, _hdc, _rect, _lparam):
            info = self._monitor_info(handle)
            if info:
                found.append(info)
            return True

        self.u.EnumDisplayMonitors(None, None, self.MonitorEnumProc(collect), 0)
        found.sort(key=lambda m: (not m["primary"], m["rect"][0], m["rect"][1]))
        return found

    def rect(self, hwnd):
        r = self.wintypes.RECT()
        return self._tuple(r) if self.u.GetWindowRect(hwnd, self.ctypes.byref(r)) else None

    def pid(self, hwnd):
        pid = self.wintypes.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        return pid.value

    def class_name(self, hwnd):
        buf = self.ctypes.create_unicode_buffer(128)
        self.u.GetClassNameW(hwnd, buf, 128)
        return buf.value

    def title(self, hwnd):
        buf = self.ctypes.create_unicode_buffer(256)
        self.u.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def foreground(self):
        return self.u.GetForegroundWindow() or 0

    def is_fullscreen(self, hwnd):
        rect = self.rect(hwnd)
        info = self._monitor_info(self.u.MonitorFromWindow(hwnd, 2))  # nearest
        return bool(rect and info and covers(rect, info["rect"]))

    def app_windows(self):
        """Visible, titled, top-level windows a user would call 'an app window'."""
        found = set()

        def collect(hwnd, _lparam):
            if (self.u.IsWindowVisible(hwnd)
                    and not self.u.GetWindow(hwnd, 4)  # GW_OWNER: skip owned dialogs
                    and self.u.GetWindowTextLengthW(hwnd) > 0
                    and not self.u.GetWindowLongW(hwnd, self.GWL_EXSTYLE) & self.WS_EX_TOOLWINDOW
                    and not self._cloaked(hwnd)):
                found.add(hwnd)
            return True

        self.u.EnumWindows(self.EnumWindowsProc(collect), 0)
        return found

    def _cloaked(self, hwnd):
        value = self.wintypes.DWORD()
        self.dwm.DwmGetWindowAttribute(
            self.wintypes.HWND(hwnd), 14, self.ctypes.byref(value), 4)  # DWMWA_CLOAKED
        return bool(value.value)

    def set_noactivate(self, hwnd, on):
        style = self.u.GetWindowLongW(hwnd, self.GWL_EXSTYLE)
        style = style | self.WS_EX_NOACTIVATE if on else style & ~self.WS_EX_NOACTIVATE
        self.u.SetWindowLongW(hwnd, self.GWL_EXSTYLE, style)

    def move(self, hwnd, rect):
        """Place a window without activating it or changing its z-order."""
        self.u.ShowWindow(hwnd, self.SW_SHOWNOACTIVATE)  # un-maximise/un-minimise
        self.u.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1],
                            self.SWP_NOZORDER | self.SWP_NOACTIVATE | self.SWP_ASYNC)

    def focus(self, hwnd):
        """
        Give keyboard focus to hwnd. Windows only lets the foreground thread
        hand focus on, so briefly join the input queue of whoever has it now
        (the app that just took focus -- never the game's own thread).
        """
        if not hwnd or not self.u.IsWindow(hwnd):
            return False
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, self.SW_RESTORE)
        current = self.u.GetForegroundWindow()
        if current == hwnd:
            return True
        me = self.k.GetCurrentThreadId()
        other = self.u.GetWindowThreadProcessId(current, None) if current else 0
        attached = bool(other and other != me and self.u.AttachThreadInput(me, other, True))
        try:
            return bool(self.u.SetForegroundWindow(hwnd))
        finally:
            if attached:
                self.u.AttachThreadInput(me, other, False)


# ---- The guard --------------------------------------------------------------

class FocusGuard:
    """
    Owns Docky's window handle and runs the watchdog + per-launch watchers.
    In DEV_MODE (or off Windows) every method is a harmless no-op.
    """

    def __init__(self, get_config, game_processes, dev_mode=False, on_target=None):
        self._get_config = get_config
        self._games = {name.lower(): label for name, label in game_processes.items()}
        self._on_target = on_target or (lambda name: None)
        self._target = (0, None)     # (window, label) "Back to game" goes to
        self._last_fullscreen = 0    # last fullscreen window that had focus
        self._win = None if dev_mode else self._make_win()
        self._hwnd = 0
        self._editing = False        # settings open: Docky may take focus
        self._last_other = 0         # last foreground window that wasn't Docky
        self._watch_id = 0

    @staticmethod
    def _make_win():
        try:
            return _Win()
        except Exception as e:  # noqa: BLE001 -- not Windows / API missing
            log.warning("focus guard disabled: %s", e)
            return None

    # ---- setup --------------------------------------------------------------

    def monitors(self):
        return self._win.monitors() if self._win else []

    def attach(self, hwnd):
        """Call once Docky's window exists."""
        if not self._win:
            return
        self._hwnd = hwnd
        self._win.set_noactivate(hwnd, True)
        threading.Thread(target=self._watchdog, daemon=True, name="focus-watchdog").start()

    def place_dock(self, saved):
        if not self._win or not self._hwnd:
            return
        rect = initial_dock_rect(self._win.monitors(), saved)
        if rect:
            x, y, w, h = rect
            self._win.u.SetWindowPos(self._hwnd, None, x, y, w, h,
                                     _Win.SWP_NOZORDER | _Win.SWP_NOACTIVATE)

    def dock_rect(self):
        """[x, y, w, h] of Docky's window, for saving."""
        if not self._win or not self._hwnd or self._win.u.IsIconic(self._hwnd):
            return None
        r = self._win.rect(self._hwnd)
        return [r[0], r[1], r[2] - r[0], r[3] - r[1]] if r else None

    def set_editing(self, on):
        """
        Settings need the keyboard (search box, link URLs), so while they are
        open Docky becomes a normal focusable window; closing them makes it
        no-activate again and returns focus to where it was.
        """
        if not self._win or not self._hwnd:
            return
        self._editing = bool(on)
        self._win.set_noactivate(self._hwnd, not on)
        if on:
            self._win.focus(self._hwnd)
        elif self._last_other:
            self._win.focus(self._last_other)

    # ---- watchdog: Docky must not hold focus --------------------------------

    def _watchdog(self):
        win, had_focus, tick = self._win, False, 0
        while True:
            time.sleep(0.15)
            tick += 1
            try:
                if tick % 7 == 0:  # about once a second
                    self._refresh_target()
                fg = win.foreground()
                if fg != self._hwnd:
                    had_focus = False
                    if fg and win.class_name(fg) not in _SHELL_CLASSES:
                        self._last_other = fg
                        if win.is_fullscreen(fg):
                            self._last_fullscreen = fg
                elif not self._editing and not had_focus:
                    had_focus = True  # act once per activation, never fight
                    if self._last_other:
                        win.focus(self._last_other)
            except Exception as e:  # noqa: BLE001 -- windows vanish under us
                log.debug("focus watchdog: %s", e)

    # ---- "Back to game" -----------------------------------------------------

    def _game_label(self, hwnd):
        """Label of the known game owning hwnd, else None."""
        try:
            import psutil
            return self._games.get(psutil.Process(self._win.pid(hwnd)).name().lower())
        except Exception:  # noqa: BLE001 -- process gone or access denied
            return None

    def _is_game(self, hwnd):
        return self._game_label(hwnd) is not None

    def _candidate(self, hwnd):
        """(hwnd, label) if hwnd is still a window worth returning to."""
        win = self._win
        if not hwnd or hwnd == self._hwnd or not win.u.IsWindow(hwnd):
            return None
        return hwnd, (win.title(hwnd).strip() or "previous app")[:28]

    def _refresh_target(self):
        win = self._win
        game = None
        for hwnd in win.app_windows():
            label = self._game_label(hwnd)
            if label and hwnd != self._hwnd:
                game = (hwnd, label)
                break
        target = pick_return_target(game, self._candidate(self._last_fullscreen),
                                    self._candidate(self._last_other)) or (0, None)
        if target[1] != self._target[1]:
            self._on_target(target[1])
        self._target = target

    def return_target_name(self):
        return self._target[1]

    def back_to_game(self):
        """Hand keyboard focus to the game (restoring it if minimised)."""
        if not self._win:
            return False
        self._refresh_target()
        return bool(self._target[0]) and self._win.focus(self._target[0])

    # ---- per-launch watcher --------------------------------------------------

    def before_launch(self):
        """Snapshot taken just before starting an app. Pass to after_launch."""
        if not self._win:
            return None
        fg = self._win.foreground()
        if fg == self._hwnd:
            fg = self._last_other if not self._editing else 0
        return {"windows": self._win.app_windows(), "foreground": fg}

    def after_launch(self, snapshot, second_screen):
        if not self._win or snapshot is None:
            return
        self._watch_id += 1
        threading.Thread(target=self._watch_launch, daemon=True, name="launch-watch",
                         args=(self._watch_id, snapshot, second_screen)).start()

    def _watch_launch(self, watch_id, snapshot, second_screen):
        import os

        win, cfg = self._win, self._get_config()
        before, previous = snapshot["windows"], snapshot["foreground"]
        protect = 0
        if previous and win.u.IsWindow(previous) and should_protect(
                cfg.get("focus_guard"), win.is_fullscreen(previous), self._is_game(previous)):
            protect = previous
        skip_pids = {os.getpid()}
        if previous:
            skip_pids.add(win.pid(previous))
        handled = set()
        started = time.monotonic()
        deadline = started + WATCH_SECONDS

        while time.monotonic() < deadline and watch_id == self._watch_id:
            time.sleep(0.1)
            try:
                fg = win.foreground()
                candidates = win.app_windows() - before
                # An app that was already running just raises its old window
                # instead of opening a new one. Only trust that early on, so a
                # window you click yourself later isn't mistaken for it.
                if fg and fg not in (previous, self._hwnd) and (
                        fg not in before or time.monotonic() - started < RAISE_SECONDS):
                    candidates.add(fg)
                for hwnd in candidates - handled:
                    handled.add(hwnd)
                    if (win.pid(hwnd) in skip_pids or win.class_name(hwnd) in _SHELL_CLASSES
                            or self._is_game(hwnd)):
                        continue
                    if second_screen:
                        self._move_to_target(hwnd, cfg)
                    deadline = min(deadline, time.monotonic() + SETTLE_SECONDS)
                if protect and fg != protect and fg != self._hwnd:
                    if not win.u.IsWindow(protect):
                        protect = 0
                    elif win.class_name(fg) not in _SHELL_CLASSES or win.u.IsIconic(protect):
                        win.focus(protect)
            except Exception as e:  # noqa: BLE001 -- windows vanish under us
                log.debug("launch watch: %s", e)

    def _move_to_target(self, hwnd, cfg):
        win = self._win
        monitors = win.monitors()
        if len(monitors) < 2:
            return  # one screen: nowhere better to put it
        dock = win.rect(self._hwnd) if self._hwnd else None
        target = pick_monitor(monitors, cfg.get("target_monitor"), dock)
        if target is None:
            return
        win.move(hwnd, area_beside(target["work"], dock))
        log.info("moved launched window to %s", target["name"])
