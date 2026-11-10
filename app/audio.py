"""
Sound control through the Windows Core Audio API (via pycaw).

The old approach tapped the volume-up/down media keys and drew a bar that was
hard-coded to 72%: the bar never moved, could not be dragged, and nothing ever
read the real level back. This talks to the audio endpoint itself, so Docky
can set an exact level, show the true one (also when it is changed elsewhere),
mute, mute the mic, and adjust each app separately like the Windows mixer.

All COM objects live on one worker thread; everything else talks to it through
a queue. COM audio interfaces are apartment-bound, and Flask-SocketIO runs
each handler on a different thread, so sharing them directly is asking for
random failures.
"""

import logging
import math
import queue
import threading

log = logging.getLogger("dashboard")

POLL_SECONDS = 0.25      # master volume / mute readback
SLOW_EVERY = 6           # every Nth poll: re-check default device + app list


def clamp_percent(value):
    """Coerce anything a client sends into a 0-100 int. None if not a number."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return round(max(0.0, min(100.0, number)))


def session_label(process_name):
    if not process_name:
        return "System sounds"
    return process_name[:-4] if process_name.lower().endswith(".exe") else process_name


class AudioController:
    def __init__(self, emit, dev_mode=False):
        self._emit = emit
        self._dev_mode = dev_mode
        self._commands = queue.Queue()
        self._state = None
        self._lock = threading.Lock()
        self._started = False

    # ---- public API (any thread) -------------------------------------------

    def start(self):
        if self._started:
            return
        self._started = True
        target = self._run_fake if self._dev_mode else self._run
        threading.Thread(target=target, daemon=True, name="audio").start()

    def state(self):
        with self._lock:
            return self._state

    def set_volume(self, percent):
        percent = clamp_percent(percent)
        if percent is not None:
            self._commands.put(("volume", percent))

    def set_mute(self, muted=None):
        """muted=None toggles."""
        self._commands.put(("mute", muted))

    def set_mic_mute(self, muted=None):
        self._commands.put(("mic_mute", muted))

    def set_app_volume(self, name, percent):
        percent = clamp_percent(percent)
        if percent is not None and isinstance(name, str):
            self._commands.put(("app_volume", name, percent))

    def set_app_mute(self, name, muted=None):
        if isinstance(name, str):
            self._commands.put(("app_mute", name, muted))

    # ---- shared -------------------------------------------------------------

    def _publish(self, state):
        with self._lock:
            changed = state != self._state
            self._state = state
        if changed:
            self._emit("audio", state)

    # ---- DEV_MODE: in-memory fake so the UI can be exercised on Linux -------

    def _run_fake(self):
        state = {"available": True, "device": "Fake Speakers (dev mode)",
                 "volume": 40, "muted": False, "mic_muted": False,
                 "apps": [{"name": "Discord", "volume": 80, "muted": False},
                          {"name": "VALORANT", "volume": 100, "muted": False},
                          {"name": "AppleMusic", "volume": 55, "muted": False}]}
        self._publish(dict(state))
        while True:
            cmd = self._commands.get()
            kind = cmd[0]
            if kind == "volume":
                state["volume"] = cmd[1]
            elif kind in ("mute", "mic_mute"):
                key = "muted" if kind == "mute" else "mic_muted"
                state[key] = (not state[key]) if cmd[1] is None else bool(cmd[1])
            else:
                apps = [dict(a) for a in state["apps"]]
                for app in apps:
                    if app["name"] == cmd[1]:
                        if kind == "app_volume":
                            app["volume"] = cmd[2]
                        else:
                            app["muted"] = (not app["muted"]) if cmd[2] is None else bool(cmd[2])
                state["apps"] = apps
            self._publish(dict(state))

    # ---- Windows ------------------------------------------------------------

    def _run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
            from pycaw.utils import AudioUtilities
            enumerator = AudioUtilities.GetDeviceEnumerator()
        except Exception as e:  # noqa: BLE001 -- no audio stack at all (rare:
            # a server/VM without the audio service). Report it, don't crash.
            log.warning("audio control unavailable: %s", e)
            self._publish({"available": False, "device": None, "volume": 0,
                           "muted": False, "mic_muted": False, "apps": []})
            return

        endpoint = _Endpoint(enumerator)
        tick = 0
        while True:
            try:
                cmd = self._commands.get(timeout=POLL_SECONDS)
            except queue.Empty:
                cmd = None
            force_slow = False
            try:
                while cmd is not None:
                    force_slow |= endpoint.apply(cmd)
                    try:
                        cmd = self._commands.get_nowait()  # drain slider bursts
                    except queue.Empty:
                        cmd = None
                tick += 1
                self._publish(endpoint.read(slow=force_slow or tick % SLOW_EVERY == 0))
            except Exception as e:  # noqa: BLE001 -- device unplugged mid-call,
                # driver hiccup, ...: drop the handles and re-acquire next loop.
                log.info("audio endpoint reset: %s", e)
                endpoint.reset()


class _Endpoint:
    """Default playback device + its per-app sessions. Worker thread only."""

    def __init__(self, enumerator):
        self._enumerator = enumerator
        self.reset()

    def reset(self):
        self._device_id = None
        self._device_name = None
        self._volume = None
        self._manager = None
        self._mic_muted = False
        self._apps = []          # last app list sent to the UI
        self._sessions = {}      # label -> [ISimpleAudioVolume, ...]

    def _acquire(self):
        """(Re)bind to the current default output; follows headset swaps."""
        import comtypes
        from pycaw.api.audiopolicy import IAudioSessionManager2
        from pycaw.api.endpointvolume import IAudioEndpointVolume
        from pycaw.utils import AudioUtilities

        try:
            device = self._enumerator.GetDefaultAudioEndpoint(0, 1)  # render, multimedia
        except comtypes.COMError:
            self.reset()
            return
        device_id = device.GetId()
        if device_id == self._device_id and self._volume is not None:
            return
        self._volume = device.Activate(
            IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None
        ).QueryInterface(IAudioEndpointVolume)
        self._manager = device.Activate(
            IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None
        ).QueryInterface(IAudioSessionManager2)
        self._device_id = device_id
        try:
            self._device_name = AudioUtilities.CreateDevice(device).FriendlyName
        except Exception:  # noqa: BLE001 -- the name is cosmetic
            self._device_name = None

    def _microphones(self):
        import comtypes
        from pycaw.api.endpointvolume import IAudioEndpointVolume

        mics, seen = [], set()
        for role in (1, 2):  # multimedia, communications (what Discord uses)
            try:
                device = self._enumerator.GetDefaultAudioEndpoint(1, role)  # capture
                device_id = device.GetId()
                if device_id not in seen:
                    seen.add(device_id)
                    mics.append(device.Activate(
                        IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None
                    ).QueryInterface(IAudioEndpointVolume))
            except comtypes.COMError:
                continue
        return mics

    def _refresh_sessions(self):
        import psutil
        from pycaw.api.audioclient import ISimpleAudioVolume
        from pycaw.api.audiopolicy import IAudioSessionControl2

        sessions, apps = {}, {}
        listing = self._manager.GetSessionEnumerator()
        for i in range(listing.GetCount()):
            try:
                control = listing.GetSession(i).QueryInterface(IAudioSessionControl2)
                if control.GetState() == 2:  # expired
                    continue
                pid = control.GetProcessId()
                name = psutil.Process(pid).name() if pid else ""
                simple = control.QueryInterface(ISimpleAudioVolume)
                label = session_label(name)
                sessions.setdefault(label, []).append(simple)
                # Several sessions per app (Chrome, Discord): show the loudest.
                entry = apps.setdefault(label, {"name": label, "volume": 0, "muted": True})
                entry["volume"] = max(entry["volume"],
                                      round(simple.GetMasterVolume() * 100))
                entry["muted"] = entry["muted"] and bool(simple.GetMute())
            except Exception as e:  # noqa: BLE001 -- session/process vanished mid-scan
                log.debug("audio session skipped: %s", e)
        self._sessions = sessions
        self._apps = sorted(apps.values(), key=lambda a: a["name"].lower())

    def apply(self, cmd):
        """Run one command. Returns True if the app list must be re-read."""
        self._acquire()
        if self._volume is None:
            return False
        kind = cmd[0]
        if kind == "volume":
            self._volume.SetMasterVolumeLevelScalar(cmd[1] / 100.0, None)
            if cmd[1] > 0 and self._volume.GetMute():
                self._volume.SetMute(0, None)  # dragging up from mute unmutes
        elif kind == "mute":
            muted = (not self._volume.GetMute()) if cmd[1] is None else bool(cmd[1])
            self._volume.SetMute(int(muted), None)
        elif kind == "mic_mute":
            mics = self._microphones()
            if mics:
                muted = (not mics[0].GetMute()) if cmd[1] is None else bool(cmd[1])
                for mic in mics:
                    mic.SetMute(int(muted), None)
            return True
        elif kind in ("app_volume", "app_mute"):
            self._refresh_sessions()
            for simple in self._sessions.get(cmd[1], []):
                if kind == "app_volume":
                    simple.SetMasterVolume(cmd[2] / 100.0, None)
                else:
                    muted = (not simple.GetMute()) if cmd[2] is None else bool(cmd[2])
                    simple.SetMute(int(muted), None)
            return True
        return False

    def read(self, slow):
        if slow or self._volume is None:
            self._acquire()
        if self._volume is None:
            return {"available": False, "device": None, "volume": 0,
                    "muted": False, "mic_muted": False, "apps": []}
        if slow:
            self._refresh_sessions()
            mics = self._microphones()
            self._mic_muted = bool(mics[0].GetMute()) if mics else False
        return {"available": True, "device": self._device_name,
                "volume": round(self._volume.GetMasterVolumeLevelScalar() * 100),
                "muted": bool(self._volume.GetMute()),
                "mic_muted": self._mic_muted,
                "apps": self._apps}
