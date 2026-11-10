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
    assert {"tiles", "settings", "mode", "media"} <= names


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

    client.emit("set_tile", {"id": "dev.discord", "selected": True})
    client.emit("set_tile", {"id": "dev.valorant", "selected": True})
    client.emit("set_tile", {"id": "not.installed", "selected": True})
    tiles = _last(client, "tiles")["tiles"]
    assert [t["id"] for t in tiles] == ["dev.discord", "dev.valorant"]
    assert tiles[0]["second_screen"] is True and tiles[1]["second_screen"] is False

    client.emit("set_second_screen", {"id": "dev.valorant", "on": True})
    client.emit("move_tile", {"id": "dev.valorant", "direction": "up"})
    tiles = _last(client, "tiles")["tiles"]
    assert [t["id"] for t in tiles] == ["dev.valorant", "dev.discord"]
    assert tiles[0]["second_screen"] is True

    client.emit("set_tile", {"id": "dev.valorant", "selected": False})
    assert [t["id"] for t in _last(client, "tiles")["tiles"]] == ["dev.discord"]
    # and it survives a restart
    assert [t["id"] for t in server.config.load()["tiles"]] == ["dev.discord"]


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
