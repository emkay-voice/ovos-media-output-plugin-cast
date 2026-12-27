"""Chromecasts as the house's speakers (ovos-PHAL-plugin-media-output).

Chromecasts, Google and Nest speakers, smart TVs with Chromecast built in and
cast groups are found on the network (mDNS, pychromecast) and played on with
the default media receiver: the speaker fetches the address itself. The DLNA
renderers are dlna.py's, a plugin of their own in the same package.

Configuration (the manager's "plugins": {"cast": {...}}):

    "known_hosts": ["192.168.1.30"]   # Chromecasts mDNS doesn't reach (another VLAN)
"""
from __future__ import annotations

import mimetypes
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

from ovos_phal_plugin_media_output import OutputError, OutputPlugin
from ovos_utils.log import LOG

#: the Chromecast's states as an output's
STATES = {"PLAYING": "playing", "BUFFERING": "playing", "PAUSED": "paused", "IDLE": "idle"}
#: how long connecting to a Chromecast may take
CONNECT_SECONDS = 10
#: the audio types by ending (not every system's mimetypes knows flac or opus)
AUDIO = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".oga": "audio/ogg",
         ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav"}
VIDEO = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".m3u8": "application/x-mpegURL"}


def content_type(uri: str, meta: dict[str, Any]) -> str:
    """The mime type for the receiver: given, else by the address's ending, else mp3."""
    if meta.get("mime"):
        return str(meta["mime"])
    path = urlparse(uri).path.lower()
    if meta.get("video"):
        return next((mime for ending, mime in VIDEO.items() if path.endswith(ending)), "video/mp4")
    for ending, mime in AUDIO.items():
        if path.endswith(ending):
            return mime
    guessed = mimetypes.guess_type(path)[0]
    return guessed if guessed and guessed.startswith(("audio/", "video/")) else "audio/mpeg"


def cast_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    """The default receiver's music track metadata, or a film's."""
    data: dict[str, Any] = {"metadataType": 1 if meta.get("video") else 3}
    names = (("title", "title"), ("artist", "subtitle")) if meta.get("video") else \
        (("title", "title"), ("artist", "artist"), ("album", "albumName"))
    for ours, theirs in names:
        if meta.get(ours):
            data[theirs] = str(meta[ours])
    if meta.get("image"):
        data["images"] = [{"url": str(meta["image"])}]
    return data


class CastOutputs(OutputPlugin):
    name = "cast"
    display_name = "Chromecast"

    def __init__(self, config: Optional[dict] = None, bus=None, browser=None):
        super().__init__(config, bus)
        self.lock = threading.RLock()
        self.casts: dict[str, Any] = {}       # uuid -> a connected pychromecast.Chromecast
        self.zconf = None
        self.browser = browser
        if browser is None:
            self._discover()

    # ---- finding them ------------------------------------------------------------
    def _discover(self) -> None:
        try:
            import zeroconf
            from pychromecast.discovery import CastBrowser, SimpleCastListener
        except ImportError as e:
            LOG.error(f"cast: pychromecast is missing: {e}")
            return
        listener = SimpleCastListener(add_callback=lambda *a: self._found(),
                                      remove_callback=lambda *a: self._found(),
                                      update_callback=lambda *a: self._found())
        self.zconf = zeroconf.Zeroconf()
        hosts = [h for h in self.config.get("known_hosts") or [] if isinstance(h, str)]
        self.browser = CastBrowser(listener, self.zconf, hosts or None)
        self.browser.start_discovery()

    def _found(self) -> None:
        self.on_changed()

    def _infos(self) -> dict[str, Any]:
        return dict(getattr(self.browser, "devices", None) or {}) if self.browser else {}

    def outputs(self) -> list[dict[str, Any]]:
        out = []
        for uuid, info in self._infos().items():
            item = {"id": str(uuid), "name": info.friendly_name or info.model_name or str(uuid)}
            if getattr(info, "cast_type", None) == "cast":       # else a speaker ("audio") or a group
                item["video"] = True
            cast = self.casts.get(str(uuid))
            if cast is not None:
                item.update(self._now(cast))
            out.append(item)
        return out

    # ---- one Chromecast ----------------------------------------------------------
    def _cast(self, output_id: str):
        with self.lock:
            cast = self.casts.get(output_id)
            if cast is not None:
                return cast
            info = next((i for u, i in self._infos().items() if str(u) == output_id), None)
            if info is None:
                raise OutputError("not_found", output_id)
            try:
                import pychromecast
                cast = pychromecast.get_chromecast_from_cast_info(info, self.zconf, tries=2,
                                                                  timeout=CONNECT_SECONDS)
                cast.wait(timeout=CONNECT_SECONDS)
            except Exception as e:
                raise OutputError("unavailable", f"{info.friendly_name}: {e}") from e
            cast.media_controller.register_status_listener(_Changed(self))
            self.casts[output_id] = cast
            return cast

    @staticmethod
    def _now(cast) -> dict[str, Any]:
        status = getattr(cast.media_controller, "status", None)
        state = STATES.get(getattr(status, "player_state", "") or "", "idle")
        volume = getattr(getattr(cast, "status", None), "volume_level", None)
        return {"state": state, "volume": round(volume, 3) if isinstance(volume, (int, float)) else None}

    def play(self, output_id: str, uri: str, meta: dict[str, Any]) -> None:
        cast = self._cast(output_id)
        try:
            cast.media_controller.play_media(
                uri, content_type(uri, meta), title=meta.get("title") or None,
                thumb=meta.get("image") or None,
                stream_type="BUFFERED" if meta.get("duration") else "LIVE",
                metadata=cast_metadata(meta), **({"current_time": meta["start"]} if meta.get("start") else {}))
            cast.media_controller.block_until_active(timeout=CONNECT_SECONDS)
        except Exception as e:
            raise OutputError("failed", str(e)) from e

    def control(self, output_id: str, action: str) -> None:
        cast = self._cast(output_id)
        mc = cast.media_controller
        try:
            if action == "pause":
                mc.pause()
            elif action == "resume":
                mc.play()
            elif action == "stop":
                mc.stop()
            else:
                raise OutputError("invalid", action)
        except OutputError:
            raise
        except Exception as e:
            raise OutputError("failed", str(e)) from e

    def set_volume(self, output_id: str, volume: float) -> None:
        try:
            self._cast(output_id).set_volume(max(0.0, min(float(volume), 1.0)))
        except OutputError:
            raise
        except Exception as e:
            raise OutputError("failed", str(e)) from e

    def state(self, output_id: str) -> dict[str, Any]:
        cast = self._cast(output_id)
        now = self._now(cast)
        status = getattr(cast.media_controller, "status", None)
        for ours, theirs in (("title", "title"), ("artist", "artist"), ("album", "album_name")):
            value = getattr(status, theirs, None)
            if value:
                now[ours] = value
        return now

    def status(self) -> dict[str, Any]:
        return {"ok": self.browser is not None}

    def shutdown(self) -> None:
        for cast in list(self.casts.values()):
            try:
                cast.disconnect(timeout=2)
            except Exception:
                pass
        self.casts.clear()
        try:
            if self.browser is not None and hasattr(self.browser, "stop_discovery"):
                self.browser.stop_discovery()
            if self.zconf is not None:
                self.zconf.close()
        except Exception:
            pass


class _Changed:
    """A Chromecast's media status listener: tell the manager it changed,
    not more than once a second."""

    def __init__(self, plugin: CastOutputs):
        self.plugin = plugin
        self.last = 0.0

    def new_media_status(self, status) -> None:
        now = time.monotonic()
        if now - self.last >= 1:
            self.last = now
            self.plugin.on_changed()

    def load_media_failed(self, *args) -> None:
        LOG.warning(f"cast: the Chromecast could not load the media: {args}")
