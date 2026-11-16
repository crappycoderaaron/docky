"""Logic that runs the same on any OS (CI runs this on Linux)."""
import json
import struct
import time
import zlib

import apps
import autostart
import config
import media
import winfocus
from audio import AudioController, clamp_percent, session_label

# ---- sound -------------------------------------------------------------------

def test_clamp_percent():
    assert clamp_percent(42.4) == 42
    assert clamp_percent("77") == 77
    assert clamp_percent(-5) == 0
    assert clamp_percent(250) == 100
    assert clamp_percent(None) is None
    assert clamp_percent("loud") is None
    assert clamp_percent(float("nan")) is None


def test_session_label():
    assert session_label("Discord.exe") == "Discord"
    assert session_label("") == "System sounds"


def _wait_for(predicate, timeout=3):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_volume_round_trip_reaches_ui():
    """Setting the volume changes the state and is pushed back to the UI."""
    events = []
    audio = AudioController(lambda name, data: events.append((name, data)), dev_mode=True)
    audio.start()
    assert _wait_for(lambda: audio.state() is not None)

    audio.set_volume(13)
    assert _wait_for(lambda: audio.state()["volume"] == 13)
    audio.set_volume(900)          # clamped, not rejected
    assert _wait_for(lambda: audio.state()["volume"] == 100)
    audio.set_volume("garbage")    # ignored
    audio.set_mute()
    assert _wait_for(lambda: audio.state()["muted"] is True)
    audio.set_mic_mute()
    assert _wait_for(lambda: audio.state()["mic_muted"] is True)
    audio.set_app_volume("Discord", 5)
    assert _wait_for(lambda: audio.state()["apps"][0]["volume"] == 5)
    assert audio.state()["volume"] == 100
    assert events[-1] == ("audio", audio.state())


# ---- music -------------------------------------------------------------------

def test_pretty_source():
    assert media.pretty_source("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App") == "AppleMusicWin"
    assert media.pretty_source("Spotify.exe") == "Spotify"
    assert media.pretty_source("com.squirrel.Discord.Discord") == "Discord"
    assert media.pretty_source("") is None


def test_art_data_url():
    assert media.art_data_url(b"\x89PNG\r\n\x1a\nrest").startswith("data:image/png;base64,")
    assert media.art_data_url(b"\xff\xd8jpeg").startswith("data:image/jpeg;base64,")
    assert media.art_data_url(b"") is None


def test_media_falls_back_to_keys_when_api_is_down():
    pressed = []
    controller = media.MediaController(lambda *_: None, pressed.append)
    controller.command("next")          # never started -> no now-playing API
    controller.command("format_disk")   # unknown actions are dropped
    assert pressed == ["next"]


# ---- installed apps ----------------------------------------------------------

START_APPS = json.dumps([
    {"Name": "Discord", "AppID": "com.squirrel.Discord.Discord"},
    {"Name": "Uninstall Discord", "AppID": "x.uninstall"},
    {"Name": "Apple Music", "AppID": "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App"},
    {"Name": "Steam", "AppID": "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}\\Steam\\steam.exe"},
    {"Name": "Discord", "AppID": "com.squirrel.Discord.Discord"},
    {"Name": "", "AppID": "nameless"},
])


def test_parse_start_apps_filters_and_sorts():
    found = apps.parse_start_apps("\ufeff" + START_APPS)
    assert [a["name"] for a in found] == ["Apple Music", "Discord", "Steam"]


def test_parse_start_apps_single_and_empty():
    assert apps.parse_start_apps('{"Name": "Notepad", "AppID": "np"}') == [
        {"id": "np", "name": "Notepad", "category": "other"}]
    assert apps.parse_start_apps("") == []


def test_default_tiles_only_use_installed_apps():
    tiles = apps.default_tiles(apps.parse_start_apps(START_APPS))
    assert [t["name"] for t in tiles] == ["Steam", "Discord", "Apple Music"]
    by_name = {t["name"]: t for t in tiles}
    assert by_name["Discord"]["second_screen"] is True
    assert by_name["Steam"]["second_screen"] is False   # launchers open where they like


def test_classify():
    cases = {
        "VALORANT": "game", "Call of Duty": "game", "Steam": "game",
        "Tom Clancy's Ghost Recon Breakpoint": "game", "Battle.net": "game",
        "Discord": "chat", "Microsoft Teams": "chat",
        "Apple Music": "music", "Spotify": "music", "YouTube Music": "music",
        "Google Chrome": "browser", "Microsoft Edge": "browser", "Firefox": "browser",
        "Notepad": "other", "OBS Studio": "other", "Xbox Game Bar": "game",
    }
    for name, expected in cases.items():
        assert apps.classify(name) == expected, name
    # a Steam shortcut is a game whatever it is called
    assert apps.classify("Hades II", "steam://rungameid/1145350") == "game"
    # ...and the Store id is enough for Apple Music
    assert apps.classify("Music", "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App") == "music"


def test_category_of_fills_in_old_tiles_and_links():
    assert apps.category_of({"id": "x", "name": "Discord", "kind": "app"}) == "chat"
    assert apps.category_of({"id": "x", "name": "Discord", "category": "other"}) == "other"
    assert apps.category_of({"id": "link:1", "name": "Discord", "kind": "link"}) == "link"


def test_first_run_picks_games_chat_music_and_one_browser():
    catalog = [{"id": f"g{i}", "name": f"Steam game {i}", "category": "game"} for i in range(20)]
    catalog += [{"id": n, "name": n} for n in
                ("Discord", "Spotify", "Apple Music", "Firefox", "Google Chrome", "Notepad")]
    tiles = apps.default_tiles(catalog)
    kinds = [t["category"] for t in tiles]
    assert kinds.count("game") == apps.FIRST_RUN_GAMES
    assert kinds.count("chat") == 1 and kinds.count("music") == 2
    assert kinds.count("browser") == 1 and "other" not in kinds


def test_neighbour_index_moves_within_a_category():
    tiles = [{"id": "a", "category": "game"}, {"id": "b", "category": "chat"},
             {"id": "c", "category": "game"}, {"id": "d", "category": "chat"}]
    assert apps.neighbour_index(tiles, 2, "up") == 0      # skips the chat tile between
    assert apps.neighbour_index(tiles, 0, "down") == 2
    assert apps.neighbour_index(tiles, 0, "up") is None   # already first game
    assert apps.neighbour_index(tiles, 3, "down") is None


def test_make_link():
    link = apps.make_link("", "youtube.com/feed")
    assert link["url"] == "https://youtube.com/feed"
    assert link["name"] == "youtube.com"
    assert link["kind"] == "link" and link["id"].startswith("link:")
    assert apps.make_link("x", "file:///C:/Windows/System32/cmd.exe") is None
    assert apps.make_link("x", "javascript://alert(1)") is None
    assert apps.make_link("x", 'https://a.com/" & calc') is None
    assert apps.make_link("x", "") is None


def test_launch_rejects_unknown_targets():
    for bad in ({"id": "evil", "kind": "app"}, {"id": "l", "kind": "link", "url": "file:///x"}):
        try:
            apps.launch(bad, known_ids={"good"})
        except ValueError:
            continue
        raise AssertionError("launch should have refused " + str(bad))


def _decode_png(png):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, chunks = 8, {}
    while pos < len(png):
        length, kind = struct.unpack(">I4s", png[pos:pos + 8])
        body = png[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])[0]
        assert crc == zlib.crc32(kind + body)
        chunks[kind] = body
        pos += 12 + length
    width, height = struct.unpack(">II", chunks[b"IHDR"][:8])
    raw = zlib.decompress(chunks[b"IDAT"])
    rows = [raw[y * (width * 4 + 1) + 1:(y + 1) * (width * 4 + 1)] for y in range(height)]
    return width, height, rows


def test_encode_png_unpremultiplies_and_swaps_channels():
    # one row: opaque blue-ish pixel, then 50%-alpha premultiplied red
    bgra = bytes([200, 20, 10, 255]) + bytes([0, 0, 64, 128])
    width, height, rows = _decode_png(apps.encode_png(bgra, 2, 1))
    assert (width, height) == (2, 1)
    assert rows[0][:4] == bytes([10, 20, 200, 255])
    assert rows[0][4:] == bytes([127, 0, 0, 128])


def test_encode_png_treats_alphaless_icons_as_opaque():
    _, _, rows = _decode_png(apps.encode_png(bytes([1, 2, 3, 0] * 4), 2, 2))
    assert rows[0][:4] == bytes([3, 2, 1, 255])


# ---- focus / window placement -------------------------------------------------

PRIMARY = {"name": "D1", "rect": (0, 0, 2560, 1440), "work": (0, 0, 2560, 1400), "primary": True}
SECOND = {"name": "D2", "rect": (2560, 0, 4480, 1080), "work": (2560, 0, 4480, 1040),
          "primary": False}


def test_covers():
    assert winfocus.covers((0, 0, 2560, 1440), PRIMARY["rect"])
    assert winfocus.covers((-8, -8, 2568, 1448), PRIMARY["rect"])
    assert not winfocus.covers((0, 0, 2560, 1400), PRIMARY["rect"])


def test_should_protect():
    assert winfocus.should_protect("fullscreen", True, False)
    assert winfocus.should_protect("fullscreen", False, True)
    assert not winfocus.should_protect("fullscreen", False, False)
    assert winfocus.should_protect("always", False, False)
    assert not winfocus.should_protect("off", True, True)


def test_area_beside_docky():
    work = SECOND["work"]
    # Docky docked at the left edge -> app gets everything to its right
    assert winfocus.area_beside(work, (2560, 0, 3040, 800)) == (3040, 0, 4480, 1040)
    # Docky at the right edge -> app goes left of it
    assert winfocus.area_beside(work, (4000, 0, 4480, 1040)) == (2560, 0, 4000, 1040)
    # Docky fills a small touchscreen -> no room beside it, use the screen
    small = (2560, 0, 3360, 480)
    assert winfocus.area_beside(small, small) == small
    # Docky on another monitor -> whole work area
    assert winfocus.area_beside(work, (100, 100, 580, 900)) == work
    assert winfocus.area_beside(work, None) == work


def test_pick_monitor():
    both = [PRIMARY, SECOND]
    assert winfocus.pick_monitor(both, "docky", (2600, 10, 3080, 810)) is SECOND
    assert winfocus.pick_monitor(both, "docky", (100, 10, 580, 810)) is PRIMARY
    assert winfocus.pick_monitor(both, "D1", (2600, 10, 3080, 810)) is PRIMARY
    assert winfocus.pick_monitor(both, "unplugged", None) is SECOND
    assert winfocus.pick_monitor([], "docky", None) is None


def test_pick_return_target_prefers_game_then_fullscreen_then_last():
    game, full, last = (1, "VALORANT"), (2, "Some fullscreen app"), (3, "Discord")
    assert winfocus.pick_return_target(game, full, last) == game
    assert winfocus.pick_return_target(None, full, last) == full
    assert winfocus.pick_return_target(None, None, last) == last
    assert winfocus.pick_return_target(None, None, None) is None


def test_initial_dock_rect():
    both = [PRIMARY, SECOND]
    assert winfocus.initial_dock_rect(both, None) == [2560, 0, 480, 800]
    assert winfocus.initial_dock_rect(both, [3000, 100, 480, 800]) == [3000, 100, 480, 800]
    # saved on a monitor that is gone -> back to the secondary screen
    assert winfocus.initial_dock_rect(both, [9000, 100, 480, 800]) == [2560, 0, 480, 800]
    assert winfocus.initial_dock_rect([PRIMARY], None) is None


def test_focus_guard_is_inert_in_dev_mode():
    guard = winfocus.FocusGuard(dict, {"GRB.exe": "x"}, dev_mode=True)
    assert guard.monitors() == []
    assert guard.before_launch() is None
    guard.attach(123)
    guard.set_editing(True)
    guard.after_launch(None, True)
    assert guard.return_target_name() is None
    assert guard.back_to_game() is False
    assert guard.dock_rect() is None


# ---- config / autostart -------------------------------------------------------

def test_config_round_trip_and_bad_values():
    cfg = config.load()
    cfg["focus_guard"] = "always"
    cfg["unknown_key"] = 1
    config.save(cfg)
    assert config.load()["focus_guard"] == "always"
    assert "unknown_key" not in config.load()
    cfg["focus_guard"] = "nonsense"
    config.save(cfg)
    assert config.load()["focus_guard"] == "fullscreen"
    config.save(dict(config.DEFAULTS))


def test_autostart_task_runs_elevated_without_time_limit():
    xml = autostart.task_xml(r"C:\Program Files\Docky\docky.exe", r"PC\Aaron & Co")
    assert "<RunLevel>HighestAvailable</RunLevel>" in xml
    assert "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in xml
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml
    assert r"<Command>C:\Program Files\Docky\docky.exe</Command>" in xml
    assert "Aaron &amp; Co" in xml
