"""
Now-playing info and transport control.

Uses Windows' System Media Transport Controls (the same source as the media
flyout on the Windows volume popup). That gives Docky, for whatever is
playing -- Apple Music, Spotify, a browser tab -- the real title, artist,
cover art and play/pause state, and lets it send play/pause/next/previous
straight to that player without touching keyboard focus.

If that API is unavailable, commands fall back to the global media keys, which
is all the old version ever did (and why it always said "Not playing").
"""

import asyncio
import base64
import logging
import threading

log = logging.getLogger("dashboard")

ACTIONS = ("play_pause", "next", "previous")
EMPTY = {"available": False, "app": None, "title": None, "artist": None,
         "playing": False, "can_next": False, "can_previous": False, "art": None}


def pretty_source(app_id):
    """Readable player name from an AppUserModelID / exe name."""
    if not app_id:
        return None
    name = app_id.split("!")[0]
    if name.lower().endswith(".exe"):
        return name[:-4]
    if "_" in name and "." in name:           # Publisher.AppName_hash
        name = name.split("_")[0].split(".")[-1]
    elif "." in name:                         # com.squirrel.Discord.Discord
        name = name.split(".")[-1]
    return name


def art_data_url(data):
    if not data:
        return None
    mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


class MediaController:
    def __init__(self, emit, media_key, dev_mode=False, name_for=None):
        self._emit = emit
        self._media_key = media_key      # fallback: press a global media key
        self._dev_mode = dev_mode
        self._name_for = name_for or (lambda app_id: None)
        self._state = dict(EMPTY)
        self._lock = threading.Lock()
        self._loop = None
        self._queue = None
        self._started = False

    # ---- public API (any thread) -------------------------------------------

    def start(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._thread, daemon=True, name="media").start()

    def state(self):
        with self._lock:
            return self._state

    def command(self, action):
        if action not in ACTIONS:
            return
        if self._loop is None or self._queue is None:
            self._media_key(action)
            return
        self._loop.call_soon_threadsafe(self._queue.put_nowait, action)

    # ---- internals ----------------------------------------------------------

    def _publish(self, state):
        with self._lock:
            changed = state != self._state
            self._state = state
        if changed:
            self._emit("media", state)

    def _thread(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._queue = asyncio.Queue()
        main = self._fake() if self._dev_mode else self._smtc()
        self._loop = loop
        try:
            loop.run_until_complete(main)
        except Exception as e:  # noqa: BLE001 -- WinRT missing/failed: keep the
            # buttons working through media keys instead of taking the app down.
            log.warning("now-playing unavailable, using media keys: %s", e)
        self._loop = None
        self._publish(dict(EMPTY))

    async def _fake(self):
        tracks = [("Midnight City", "M83"), ("Instant Crush", "Daft Punk"),
                  ("The Less I Know The Better", "Tame Impala")]
        index, playing = 0, True
        while True:
            title, artist = tracks[index % len(tracks)]
            self._publish({"available": True, "app": "Apple Music (dev mode)",
                           "title": title, "artist": artist, "playing": playing,
                           "can_next": True, "can_previous": True, "art": None})
            action = await self._queue.get()
            if action == "play_pause":
                playing = not playing
            else:
                index += 1 if action == "next" else -1

    async def _smtc(self):
        from winrt.runtime import ApartmentType, init_apartment
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
        )

        try:
            init_apartment(ApartmentType.MULTI_THREADED)
        except Exception as e:  # noqa: BLE001 -- already initialised on this thread
            log.debug("init_apartment: %s", e)
        manager = await Manager.request_async()
        art_key, art, art_tries = None, None, 0

        def pick():
            # Prefer whatever is actually playing over what Windows thinks is
            # "current" (often a paused browser tab).
            for session in manager.get_sessions():
                if session.get_playback_info().playback_status == Status.PLAYING:
                    return session
            return manager.get_current_session()

        while True:
            try:
                action = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except TimeoutError:
                action = None
            try:
                session = pick()
                if action:
                    handled = False
                    if session is not None:
                        if action == "play_pause":
                            handled = await session.try_toggle_play_pause_async()
                        elif action == "next":
                            handled = await session.try_skip_next_async()
                        else:
                            handled = await session.try_skip_previous_async()
                    if not handled:
                        self._media_key(action)
                    await asyncio.sleep(0.15)  # let the player report its new state
                    session = pick()
                if session is None:
                    art_key = art = None
                    self._publish(dict(EMPTY, available=True))
                    continue
                info = session.get_playback_info()
                props = await session.try_get_media_properties_async()
                title = (props.title if props else "") or None
                artist = (props.artist if props else "") or None
                source = session.source_app_user_model_id
                key = (source, title, artist)
                # Cover art often lands a moment after the title changes, so
                # retry a few polls before settling for none.
                if key != art_key:
                    art_key, art, art_tries = key, None, 0
                if art is None and art_tries < 5 and props is not None:
                    art_tries += 1
                    art = art_data_url(await _read_thumbnail(props.thumbnail))
                self._publish({
                    "available": True,
                    "app": self._name_for(source) or pretty_source(source),
                    "title": title, "artist": artist,
                    "playing": info.playback_status == Status.PLAYING,
                    "can_next": bool(info.controls.is_next_enabled),
                    "can_previous": bool(info.controls.is_previous_enabled),
                    "art": art,
                })
            except Exception as e:  # noqa: BLE001 -- a player closing mid-query
                # throws; just try again on the next tick.
                log.debug("media poll failed: %s", e)


async def _read_thumbnail(reference):
    if reference is None:
        return None
    from winrt.windows.storage.streams import DataReader

    try:
        stream = await reference.open_read_async()
        size = int(stream.size)
        if not 0 < size <= 4 * 1024 * 1024:
            return None
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(size)
        data = bytearray(size)
        reader.read_bytes(data)
        return bytes(data)
    except Exception as e:  # noqa: BLE001 -- art is optional
        log.debug("thumbnail read failed: %s", e)
        return None
