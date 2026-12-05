"""DLNA/UPnP renderers as the house's speakers: Sonos, receivers, TVs.

Found with SSDP (an M-SEARCH for MediaRenderer, now and every few minutes),
played on with UPnP's AVTransport (SetAVTransportURI, Play, Pause, Stop) and
RenderingControl (the volume): the renderer fetches the address itself.
Nothing but the standard library.

Configuration (the manager's "plugins": {"dlna": {...}}):

    "search_every": 300        # seconds between looking for renderers
"""
from __future__ import annotations

import socket
import threading
import time
import urllib.request
from typing import Any, Optional
from urllib.parse import urljoin
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from ovos_phal_plugin_media_output import OutputError, OutputPlugin
from ovos_utils.log import LOG

from . import content_type

SSDP = ("239.255.255.250", 1900)
RENDERER = "urn:schemas-upnp-org:device:MediaRenderer:1"
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
DEVICE_NS = "{urn:schemas-upnp-org:device-1-0}"
TIMEOUT = 5
STATES = {"PLAYING": "playing", "TRANSITIONING": "playing", "PAUSED_PLAYBACK": "paused",
          "STOPPED": "idle", "NO_MEDIA_PRESENT": "idle"}


def ssdp_search(wait: float = 3.0) -> set[str]:
    """The description addresses (LOCATION) of the renderers that answer."""
    message = "\r\n".join(["M-SEARCH * HTTP/1.1", f"HOST: {SSDP[0]}:{SSDP[1]}",
                           'MAN: "ssdp:discover"', "MX: 2", f"ST: {RENDERER}", "", ""]).encode()
    found: set[str] = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(0.5)
        sock.sendto(message, SSDP)
        until = time.monotonic() + wait
        while time.monotonic() < until:
            try:
                data, _ = sock.recvfrom(65507)
            except socket.timeout:
                continue
            for line in data.decode("utf-8", "replace").splitlines():
                key, _, value = line.partition(":")
                if key.strip().lower() == "location" and value.strip():
                    found.add(value.strip())
    finally:
        sock.close()
    return found


def read_description(location: str, xml: bytes) -> Optional[dict[str, Any]]:
    """A renderer from its device description: udn, name, and its services'
    control addresses."""
    root = ElementTree.fromstring(xml)
    base = (root.findtext(f"{DEVICE_NS}URLBase") or "").strip() or location
    for device in root.iter(f"{DEVICE_NS}device"):
        services = {}
        for s in device.iter(f"{DEVICE_NS}service"):
            kind = (s.findtext(f"{DEVICE_NS}serviceType") or "").strip()
            control = (s.findtext(f"{DEVICE_NS}controlURL") or "").strip()
            if kind in (AVT, RC) and control:
                services[kind] = urljoin(base, control)
        if AVT in services:
            return {"udn": (device.findtext(f"{DEVICE_NS}UDN") or location).strip().removeprefix("uuid:"),
                    "name": (device.findtext(f"{DEVICE_NS}friendlyName") or "").strip() or location,
                    "avt": services[AVT], "rc": services.get(RC), "location": location}
    return None


def didl(uri: str, meta: dict[str, Any], mime: str) -> str:
    """What is played, as DIDL-Lite: some renderers show it, some need it."""
    parts = ['<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
             'xmlns:dc="http://purl.org/dc/elements/1.1/" '
             'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">',
             '<item id="1" parentID="0" restricted="1">',
             f"<dc:title>{escape(str(meta.get('title') or 'OVOS'))}</dc:title>"]
    if meta.get("artist"):
        parts.append(f"<upnp:artist>{escape(str(meta['artist']))}</upnp:artist>")
    if meta.get("album"):
        parts.append(f"<upnp:album>{escape(str(meta['album']))}</upnp:album>")
    if meta.get("image"):
        parts.append(f"<upnp:albumArtURI>{escape(str(meta['image']))}</upnp:albumArtURI>")
    parts.append("<upnp:class>object.item.audioItem.musicTrack</upnp:class>")
    parts.append(f'<res protocolInfo="http-get:*:{escape(mime)}:*">{escape(uri)}</res>')
    parts.append("</item></DIDL-Lite>")
    return "".join(parts)


def soap(control: str, service: str, action: str, args: dict[str, Any]) -> dict[str, str]:
    """Call a UPnP action; its answer's arguments."""
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args.items())
    envelope = ('<?xml version="1.0" encoding="utf-8"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>')
    request = urllib.request.Request(control, data=envelope.encode("utf-8"), method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{service}#{action}"'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            xml = answer.read()
    except Exception as e:
        raise OutputError("failed", f"{action}: {e}") from e
    out = {}
    for el in ElementTree.fromstring(xml).iter():
        if el.tag.endswith("Response"):
            for child in el:
                out[child.tag.split("}")[-1]] = child.text or ""
    return out


class DlnaOutputs(OutputPlugin):
    name = "dlna"
    display_name = "DLNA"

    def __init__(self, config: Optional[dict] = None, bus=None, search: bool = True):
        super().__init__(config, bus)
        self.renderers: dict[str, dict[str, Any]] = {}     # udn -> renderer
        self.states: dict[str, dict[str, Any]] = {}        # udn -> {state, volume}
        self.stopping = threading.Event()
        self.thread = None
        if search:
            try:
                self.thread = threading.Thread(target=self._search_loop, name="dlna", daemon=True)
                self.thread.start()
            except RuntimeError as e:
                LOG.info(f"dlna: no searching here ({e})")

    def _search_loop(self) -> None:
        every = max(30.0, float(self.config.get("search_every", 300)))
        while not self.stopping.is_set():
            try:
                self.search()
            except Exception as e:
                LOG.debug(f"dlna: search failed: {e}")
            self.stopping.wait(every)

    def search(self) -> None:
        found = {}
        for location in ssdp_search():
            try:
                with urllib.request.urlopen(location, timeout=TIMEOUT) as answer:
                    renderer = read_description(location, answer.read())
            except Exception as e:
                LOG.debug(f"dlna: {location}: {e}")
                continue
            if renderer:
                found[renderer["udn"]] = renderer
        if set(found) != set(self.renderers):
            self.renderers = found
            self.on_changed()
        else:
            self.renderers = found

    def outputs(self) -> list[dict[str, Any]]:
        return [{"id": udn, "name": r["name"], **self.states.get(udn, {})}
                for udn, r in self.renderers.items()]

    def _renderer(self, output_id: str) -> dict[str, Any]:
        r = self.renderers.get(output_id)
        if r is None:
            raise OutputError("not_found", output_id)
        return r

    def play(self, output_id: str, uri: str, meta: dict[str, Any]) -> None:
        r = self._renderer(output_id)
        mime = content_type(uri, meta)
        try:
            soap(r["avt"], AVT, "Stop", {"InstanceID": 0})
        except OutputError:
            pass                    # nothing was playing
        soap(r["avt"], AVT, "SetAVTransportURI",
             {"InstanceID": 0, "CurrentURI": uri, "CurrentURIMetaData": didl(uri, meta, mime)})
        soap(r["avt"], AVT, "Play", {"InstanceID": 0, "Speed": 1})
        self.states.setdefault(output_id, {})["state"] = "playing"

    def control(self, output_id: str, action: str) -> None:
        r = self._renderer(output_id)
        upnp = {"pause": ("Pause", {}), "resume": ("Play", {"Speed": 1}), "stop": ("Stop", {})}.get(action)
        if upnp is None:
            raise OutputError("invalid", action)
        soap(r["avt"], AVT, upnp[0], {"InstanceID": 0, **upnp[1]})
        self.states.setdefault(output_id, {})["state"] = \
            {"pause": "paused", "resume": "playing", "stop": "idle"}[action]

    def set_volume(self, output_id: str, volume: float) -> None:
        r = self._renderer(output_id)
        if not r.get("rc"):
            raise OutputError("failed", "this renderer has no volume")
        level = max(0, min(round(float(volume) * 100), 100))
        soap(r["rc"], RC, "SetVolume", {"InstanceID": 0, "Channel": "Master", "DesiredVolume": level})
        self.states.setdefault(output_id, {})["volume"] = level / 100

    def state(self, output_id: str) -> dict[str, Any]:
        r = self._renderer(output_id)
        info = soap(r["avt"], AVT, "GetTransportInfo", {"InstanceID": 0})
        now: dict[str, Any] = {"state": STATES.get(info.get("CurrentTransportState", ""), "idle")}
        if r.get("rc"):
            try:
                vol = soap(r["rc"], RC, "GetVolume", {"InstanceID": 0, "Channel": "Master"})
                now["volume"] = int(vol.get("CurrentVolume", "0")) / 100
            except (OutputError, ValueError):
                pass
        self.states[output_id] = {k: now[k] for k in ("state", "volume") if k in now}
        return now

    def shutdown(self) -> None:
        self.stopping.set()
