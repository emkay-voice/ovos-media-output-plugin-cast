# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-media-output-plugin-cast/main/icon.png' card_color='#4285F4' width='50' height='50' style='vertical-align:bottom'/> ovos-media-output-plugin-cast

Chromecasts and DLNA renderers as the house's speakers, for
[ovos-PHAL-plugin-media-output](https://github.com/emkay-voice/ovos-PHAL-plugin-media-output):
"play Kim Larsen in the living room" on the Nest speaker or the Sonos there.

Made for [Emkay](https://emkay.ai) Home, works on any OpenVoiceOS with the speakers plugin.

```
pip install ovos-media-output-plugin-cast
```

**Alpha.**

Two output plugins in one package:

- **cast** – Chromecasts, Google and Nest speakers, TVs with Chromecast built
  in, and cast groups, found on the network (mDNS, PyChromecast). Played with
  the default media receiver.
- **dlna** – DLNA/UPnP media renderers: Sonos, many receivers and TVs, found
  with SSDP and played with AVTransport and RenderingControl. Only the
  standard library.

Either way the speaker fetches the address itself, so it must be one it can
reach and take: plain http on the LAN works everywhere (a Chromecast won't
take an https address with a home-made certificate – the manager's `rewrite`
is for that).

Give each speaker its room on the control panel's page "Speakers".

## Without the control panel

The settings are in `~/.config/mycroft/mycroft.conf`, under `PHAL` → `ovos-PHAL-plugin-media-output` → `plugins` → `cast`:

| Setting | Default | What it does |
|---|---|---|
| `known_hosts` | `[]` | Addresses of Chromecasts that aren't found by themselves, on another part of the network (VLAN) |
| `enabled` | `true` | The plugin itself. `false` turns it off |

For example, a Chromecast on another VLAN:

```json
{
  "PHAL": {
    "ovos-PHAL-plugin-media-output": {
      "plugins": {
        "cast": {
          "known_hosts": [
            "192.168.20.30"
          ]
        }
      }
    }
  }
}
```

If `mycroft.conf` already has a `PHAL` part, put this inside it. Restart OpenVoiceOS afterwards.

DLNA speakers have a part of their own beside `cast`, `dlna`, with `enabled` and
`search_every` (`300`): seconds between looking for speakers.

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-media-output-plugin-cast/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.

The Google Cast logo is a trademark of Google LLC. It is shown only to say what this plugin works with, taken from [Home Assistant's brands](https://github.com/home-assistant/brands); this plugin is not made or endorsed by them.
