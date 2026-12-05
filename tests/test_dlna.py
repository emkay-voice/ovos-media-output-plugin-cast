import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ovos_media_output_plugin_cast.dlna import AVT, RC, DlnaOutputs, didl, read_description

DESCRIPTION = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <device>
  <deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
  <friendlyName>Stue - Sonos</friendlyName>
  <UDN>uuid:RINCON_123</UDN>
  <serviceList>
   <service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
    <controlURL>/MediaRenderer/AVTransport/Control</controlURL></service>
   <service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
    <controlURL>/MediaRenderer/RenderingControl/Control</controlURL></service>
  </serviceList>
 </device>
</root>"""


class Renderer:
    """A renderer that answers SOAP and remembers what it was told."""

    def __init__(self):
        self.calls = []
        self.state = "STOPPED"
        self.volume = 30
        renderer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = DESCRIPTION.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                action = self.headers["SOAPACTION"].strip('"').split("#")[1]
                sent = self.rfile.read(int(self.headers["Content-Length"])).decode()
                renderer.calls.append((action, sent))
                out = ""
                if action == "Play":
                    renderer.state = "PLAYING"
                elif action == "Pause":
                    renderer.state = "PAUSED_PLAYBACK"
                elif action == "GetTransportInfo":
                    out = f"<CurrentTransportState>{renderer.state}</CurrentTransportState>"
                elif action == "GetVolume":
                    out = f"<CurrentVolume>{renderer.volume}</CurrentVolume>"
                body = ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                        f'<u:{action}Response xmlns:u="x">{out}</u:{action}Response>'
                        '</s:Body></s:Envelope>').encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.location = f"http://127.0.0.1:{self.server.server_port}/desc.xml"


@pytest.fixture
def renderer():
    r = Renderer()
    yield r
    r.server.shutdown()


def test_description_gives_the_control_addresses():
    r = read_description("http://10.0.0.7:1400/xml/device_description.xml", DESCRIPTION.encode())
    assert r["udn"] == "RINCON_123" and r["name"] == "Stue - Sonos"
    assert r["avt"] == "http://10.0.0.7:1400/MediaRenderer/AVTransport/Control"
    assert r["rc"].endswith("/MediaRenderer/RenderingControl/Control")


def test_didl_is_escaped():
    text = didl("http://h/a.mp3?x=1&y=2", {"title": "Rock & Roll"}, "audio/mpeg")
    assert "Rock &amp; Roll" in text and "x=1&amp;y=2" in text


def test_play_pause_volume_state(renderer):
    plugin = DlnaOutputs(search=False)
    plugin.renderers["RINCON_123"] = read_description(renderer.location, DESCRIPTION.encode())
    assert plugin.outputs()[0]["name"] == "Stue - Sonos"
    plugin.play("RINCON_123", "http://10.0.0.5:8395/abc.flac", {"title": "Kvinde min"})
    actions = [a for a, _ in renderer.calls]
    assert actions == ["Stop", "SetAVTransportURI", "Play"]
    sent = renderer.calls[1][1]
    assert "http://10.0.0.5:8395/abc.flac" in sent and "audio/flac" in sent and "Kvinde min" in sent
    plugin.control("RINCON_123", "pause")
    plugin.set_volume("RINCON_123", 0.55)
    assert "<DesiredVolume>55</DesiredVolume>" in renderer.calls[-1][1]
    renderer.volume = 55
    assert plugin.state("RINCON_123") == {"state": "paused", "volume": 0.55}


def test_unknown_renderer(renderer):
    from ovos_phal_plugin_media_output import OutputError
    with pytest.raises(OutputError) as e:
        DlnaOutputs(search=False).play("nope", "http://x/a.mp3", {})
    assert e.value.code == "not_found"
