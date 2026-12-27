import uuid
from types import SimpleNamespace

import pytest

from ovos_media_output_plugin_cast import CastOutputs, cast_metadata, content_type

ID = uuid.UUID("6f1c0000-0000-0000-0000-000000000001")


class FakeMedia:
    def __init__(self):
        self.calls = []
        self.status = SimpleNamespace(player_state="IDLE", title=None, artist=None, album_name=None)

    def register_status_listener(self, listener):
        self.listener = listener

    def play_media(self, url, ctype, **kw):
        self.calls.append(("play", url, ctype, kw))
        self.status.player_state = "PLAYING"
        self.status.title = kw.get("title")

    def block_until_active(self, timeout=None):
        pass

    def pause(self):
        self.status.player_state = "PAUSED"

    def play(self):
        self.status.player_state = "PLAYING"

    def stop(self):
        self.status.player_state = "IDLE"


class FakeCast:
    def __init__(self):
        self.media_controller = FakeMedia()
        self.status = SimpleNamespace(volume_level=0.25)

    def wait(self, timeout=None):
        pass

    def set_volume(self, v):
        self.status.volume_level = v


@pytest.fixture
def plugin(monkeypatch):
    import pychromecast
    made = []

    def connect(info, zconf, **kw):
        made.append(FakeCast())
        return made[-1]
    monkeypatch.setattr(pychromecast, "get_chromecast_from_cast_info", connect)
    browser = SimpleNamespace(devices={ID: SimpleNamespace(friendly_name="Stuen", model_name="Nest Audio")})
    p = CastOutputs(browser=browser)
    p.made = made
    return p


def test_mime_and_metadata():
    assert content_type("http://h/abc.flac", {}) == "audio/flac"
    assert content_type("http://h/abc", {}) == "audio/mpeg"
    assert content_type("http://h/abc", {"mime": "audio/ogg"}) == "audio/ogg"
    assert cast_metadata({"title": "T", "album": "A", "image": "http://i"}) == \
        {"metadataType": 3, "title": "T", "albumName": "A", "images": [{"url": "http://i"}]}


def test_found_then_played(plugin):
    assert plugin.outputs() == [{"id": str(ID), "name": "Stuen"}]
    plugin.play(str(ID), "http://10.0.0.5:8395/abc.mp3", {"title": "Kvinde min", "duration": 200})
    kind, url, ctype, kw = plugin.made[0].media_controller.calls[0]
    assert (url, ctype, kw["stream_type"], kw["title"]) == \
        ("http://10.0.0.5:8395/abc.mp3", "audio/mpeg", "BUFFERED", "Kvinde min")
    assert plugin.outputs()[0]["state"] == "playing"
    plugin.control(str(ID), "pause")
    plugin.set_volume(str(ID), 0.6)
    assert plugin.state(str(ID)) == {"state": "paused", "volume": 0.6, "title": "Kvinde min"}
    assert len(plugin.made) == 1                 # connected once


def test_radio_is_live(plugin):
    plugin.play(str(ID), "http://10.0.0.5:8395/radio", {})
    assert plugin.made[0].media_controller.calls[0][3]["stream_type"] == "LIVE"


def test_a_film_on_a_screen(plugin):
    info = plugin.browser.devices[ID]
    assert "video" not in plugin.outputs()[0]
    info.cast_type = "cast"
    assert plugin.outputs()[0]["video"] is True
    plugin.play(str(ID), "https://x/a.mp4", {"title": "Film", "artist": "Someone", "video": True, "start": 90, "duration": 600})
    _, url, kind, kw = plugin.made[-1].media_controller.calls[-1]
    assert (url, kind, kw["current_time"], kw["stream_type"]) == ("https://x/a.mp4", "video/mp4", 90, "BUFFERED")
    assert kw["metadata"] == {"metadataType": 1, "title": "Film", "subtitle": "Someone"}
    assert content_type("https://x/live/index.m3u8?a=1", {"video": True}) == "application/x-mpegURL"
