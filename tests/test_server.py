"""The socket API the dashboard talks to, end to end in DEV_MODE."""
import time

import pytest
import server


@pytest.fixture()
def client():
    server._save_tiles([])
    server.audio.start()
    server.media.start()
    client = server.socketio.test_client(server.app)
    client.get_received()
    yield client
    client.disconnect()


def _last(client, name, timeout=3):
    deadline = time.time() + timeout
    found = None
    while time.time() < deadline:
        for event in client.get_received():
            if event["name"] == name:
                found = event["args"][0]
        if found is not None:
            return found
        time.sleep(0.05)
    raise AssertionError(f"no '{name}' event")


def test_page_and_static_are_served_but_source_is_not():
    http = server.app.test_client()
    assert b"Docky" in http.get("/").data
    assert http.get("/static/socket.io.min.js").status_code == 200
    assert http.get("/server.py").status_code == 404
    assert http.get("/icon?id=nope").status_code == 404


def test_connect_sends_current_state():
    client = server.socketio.test_client(server.app)
    names = {e["name"] for e in client.get_received()}
    assert {"tiles", "settings", "mode", "media", "return_target"} <= names


def test_volume_slider_sets_and_reports_volume(client):
    client.emit("set_volume", {"value": 31})
    assert _last(client, "audio")["volume"] == 31
    client.emit("toggle_mute")
    assert _last(client, "audio")["muted"] is True
    client.emit("set_app_volume", {"name": "Discord", "value": 9})
    apps_state = _last(client, "audio")["apps"]
    assert next(a for a in apps_state if a["name"] == "Discord")["volume"] == 9


def test_checklist_selects_orders_and_removes_apps(client):
    client.emit("get_catalog", {})
    catalog = _last(client, "catalog")
    assert len(catalog["apps"]) >= 5 and not any(a["selected"] for a in catalog["apps"])
    categories = {a["name"]: a["category"] for a in catalog["apps"]}
    assert categories["VALORANT"] == "game" and categories["Discord"] == "chat"
    assert categories["Spotify"] == "music" and categories["Notepad"] == "other"

    client.emit("set_tile", {"id": "dev.discord", "selected": True})
    client.emit("set_tile", {"id": "dev.valorant", "selected": True})
    client.emit("set_tile", {"id": "not.installed", "selected": True})
    tiles = _last(client, "tiles")["tiles"]
    assert [t["id"] for t in tiles] == ["dev.discord", "dev.valorant"]
    assert [t["category"] for t in tiles] == ["chat", "game"]
    assert tiles[0]["second_screen"] is True and tiles[1]["second_screen"] is False

    # ▲▼ reorder within a section: Call of Duty moves above VALORANT, and the
    # chat tile sitting between them in the saved order is left alone.
    client.emit("set_tile", {"id": "dev.cod", "selected": True})
    client.emit("set_second_screen", {"id": "dev.valorant", "on": True})
    client.emit("move_tile", {"id": "dev.cod", "direction": "up"})
    client.emit("move_tile", {"id": "dev.cod", "direction": "up"})   # already first: no-op
    tiles = _last(client, "tiles")["tiles"]
    assert [t["id"] for t in tiles] == ["dev.discord", "dev.cod", "dev.valorant"]
    assert tiles[2]["second_screen"] is True

    client.emit("set_tile", {"id": "dev.valorant", "selected": False})
    client.emit("set_tile", {"id": "dev.cod", "selected": False})
    assert [t["id"] for t in _last(client, "tiles")["tiles"]] == ["dev.discord"]
    # and it survives a restart
    assert [t["id"] for t in server.config.load()["tiles"]] == ["dev.discord"]


def test_tiles_saved_by_an_older_version_get_a_category(client):
    server._save_tiles([{"id": "dev.spotify", "name": "Spotify", "kind": "app",
                         "second_screen": True}])
    fresh = server.socketio.test_client(server.app)
    tiles = next(e for e in fresh.get_received() if e["name"] == "tiles")["args"][0]["tiles"]
    assert tiles[0]["category"] == "music"


def test_back_to_game_button(client):
    fresh = server.socketio.test_client(server.app)
    target = next(e for e in fresh.get_received() if e["name"] == "return_target")
    assert target["args"][0]["name"]            # dev mode pretends a game is running
    fresh.emit("back_to_game")                  # must not raise or toast in dev mode
    assert not [e for e in fresh.get_received() if e["name"] == "toast"]


def test_links_are_validated(client):
    client.emit("add_link", {"name": "Bad", "url": "file:///C:/x.exe"})
    assert "link" in _last(client, "toast")["text"]
    client.emit("add_link", {"name": "YouTube", "url": "youtube.com"})
    tiles = _last(client, "tiles")["tiles"]
    assert tiles[-1]["url"] == "https://youtube.com" and tiles[-1]["kind"] == "link"
    client.emit("remove_tile", {"id": tiles[-1]["id"]})
    assert _last(client, "tiles")["tiles"] == []


def test_options_reject_bad_values(client):
    client.emit("set_option", {"key": "focus_guard", "value": "always"})
    assert _last(client, "settings")["focus_guard"] == "always"
    client.emit("set_option", {"key": "focus_guard", "value": "whatever"})
    client.emit("set_option", {"key": "tiles", "value": []})
    client.emit("set_option", {"key": "focus_guard", "value": "fullscreen"})
    assert _last(client, "settings")["focus_guard"] == "fullscreen"


def test_music_buttons_drive_the_player(client):
    before = server.media.state()
    client.emit("music_command", {"action": "play_pause"})
    assert _last(client, "media")["playing"] is (not before["playing"])
    client.emit("music_command", {"action": "next"})
    assert _last(client, "media")["title"] != before["title"]


def test_temps_fall_back_to_none_without_hardware_lib():
    assert server._read_temps() == (None, None)
