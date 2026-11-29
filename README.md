# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/dark_logo.png"><img alt="webOS+ logo" src="docs/logo.png" height="32"></picture> LG webOS TV Plus

A Home Assistant custom integration for LG webOS TVs, built on the same
[`aiowebostv`](https://github.com/home-assistant-libs/aiowebostv) library as the
built-in **LG webOS TV** integration, with a few things the built-in one doesn't do.

> **Development build 0.6.0b3** adds grouped picture and sound readback for older rooted TVs. The original 0.5.1 release was tested on an LG 55UP7550. This branch uses real LG C9 recordings and still needs physical C9 verification. [Install this build, upgrade the agent, test and roll back](docs/extended-root-settings.md)

## What's different

| | Built-in `webostv` | LG webOS TV Plus |
|---|---|---|
| TV off | entity becomes *unavailable* | entity is **off**, everything stays usable |
| Turn on | needs your own Wake-on-LAN automation | **built in** (MACs are picked up while pairing) |
| Noticing the TV turned on | reconnect attempt every 10 s | cheap port check every 5 s, every 1 s after a turn-on request |
| Picture/sound settings | — | backlight, brightness, contrast, color, energy saving, sound mode, picture mode |
| Sound output | service call only | select entity |
| More-info popup | play/pause, volume, source | adds **Browse** (apps and inputs with their icons, tap to launch) and **sound mode** |
| Power state | on/off | sensor: on, screen off, standby, off |
| Pairing | 10 s to accept on the TV | 60 s |

Settings are changed without root (the TV runs a `luna://` call on behalf of an
invisible notification) and are kept in sync by available SSAP updates and grouped reads. Agent v3 can
read the active picture and sound settings on older rooted TVs.

**Picture mode** can be set but not read back without root on webOS 6, so its
state is the last value set from Home Assistant, unless the optional root agent
is enabled (see below).

## Entities

- `media_player`: power, volume, apps and inputs (with the names set on the TV), app icon,
  media browser with app icons, sound mode
- `select`: input (HDMI, AV, ... with the names set on the TV), picture mode, sound mode,
  sound output, energy saving
- `number`: backlight, brightness (contrast and color are disabled by default)
- `switch`: screen (turn the panel off while sound keeps playing)
- `sensor`: power state, current app

With the root agent: `sensor` free memory (attribute: top 5 processes), memory used,
swap used, CPU, Netflix memory, network in/out (Mbit/s), app and data storage used
(attributes: total/used/free), last boot, load (disabled by default); `button` free
memory; and the picture mode select shows the TV's real value.

## Dashboard (built in)

The integration ships a ready-made dashboard: a remote control, the TV's picture and sound
settings, and (with the root agent) a TV health section with memory, CPU and a Free memory
button. Nothing else to install.

**Settings → Dashboards → Add dashboard → LG webOS TV Plus.** It finds every TV of this
integration by itself (one tab per TV) and updates when entities are added. Optional
settings, in the dashboard's raw configuration editor:

```yaml
strategy:
  type: custom:webos-plus
  entity: media_player.my_tv         # only this TV
  color_buttons: true                # show the RED/GREEN/YELLOW/BLUE buttons
  sources:                           # app buttons on the remote (exact app names on the TV)
    - {name: Netflix, icon: mdi:netflix}
    - {name: Prime Video, icon: amazon}
    - {name: Disney+, icon: disney}
    - {name: HBO Max, icon: mdi:movie-open-play}
```

Without `sources`, up to four of Netflix, YouTube, Prime Video, Disney+, HBO Max, Apple TV
and Spotify are shown, if installed on the TV. Built-in logos exist for `amazon`, `disney`,
`dazn` and `nowtv`; anything else uses an `mdi:` icon.

The remote is the [LG WebOS Remote Control card](https://github.com/madmicio/LG-WebOS-Remote-Control)
by madmicio, bundled unmodified (MIT license, see [Credits](#credits)). If you already
installed that card through HACS, your copy is used instead.

## Services

Same names and fields as the built-in integration, so remote cards written for it work
once their actions point at `webos_plus` instead of `webostv`:
`webos_plus.button` (`button: LEFT`), `webos_plus.command` (`command`, optional `payload`),
`webos_plus.select_sound_output` (`sound_output`).

The built-in dashboard does this for you. To use the
[LG WebOS Remote Control card](https://github.com/madmicio/LG-WebOS-Remote-Control) on a
dashboard of your own (it calls `webostv.*` directly), override each key, for example:

```yaml
keys:
  UP:
    service: webos_plus.button
    data: {entity_id: media_player.my_tv, button: UP}
  PLAY:
    service: webos_plus.command
    data: {entity_id: media_player.my_tv, command: media.controls/play}
```

## Install the original upstream release

For the C9 development build, follow the [fork installation guide](docs/extended-root-settings.md).

[![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eftalor&repository=webos-plus&category=integration)

1. Click the button above, or in Marketplace/HACS add the custom repository
   `eftalor/webos-plus` (type Integration). You can also copy `custom_components/webos_plus`
   into your Home Assistant `config/custom_components/` by hand.
2. Download "LG webOS TV Plus" and restart Home Assistant.
3. Settings → Devices & services → Add integration → **LG webOS TV Plus**, or click:

   [![Open your Home Assistant instance and start setting up LG webOS TV Plus.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=webos_plus)

4. Enter the TV's IP address, press Submit, and accept the prompt on the TV.

On the TV, turn on **Turn on via Wi-Fi** (sometimes "Mobile TV On") so Wake-on-LAN works,
and give the TV a fixed IP address.

It can run next to the built-in integration (the TV accepts several paired apps).

## Root agent (optional, rooted TVs only)

On a TV rooted with [webOS Homebrew](https://www.webosbrew.org/) the integration can read
what SSAP won't tell it. It runs `tv/agent.sh` over SSH as the *forced command* of a key that
Home Assistant generates, so that key can only run the agent's fixed commands
including `version`, `stats` and `free-memory`. Protocol 3 adds fixed grouped reads and a picture-mode descriptor query. Telemetry normally runs every 30 seconds while the TV is on. Network and storage need agent
version 2 (copy the new `tv/agent.sh` again after updating from 0.4.x).

**TV Stats app (coming soon):** webos-plus-stats is a separate
webOS app that shows these sensors as live graphs on the TV itself. While it is on screen the
integration polls the agent every 5 s instead of 30 s.

1. Copy `tv/agent.sh` to `/var/lib/webos-plus/agent` on the TV and `chmod 755` it.
2. In Home Assistant: the integration's **Configure** → tick **Root agent** → Submit.
   The next step shows a line beginning with `command="/var/lib/webos-plus/agent",...`.
3. Append that line to `/home/root/.ssh/authorized_keys` on the TV, then press Submit.
   The TV's SSH host key is pinned on the first successful test.

**Free memory** closes apps left running in the background. It never closes the app on
screen, Home, inputs, Live TV, AirPlay or the screensaver.

## Roadmap

- Notifications (toasts) and more settings.

## Credits

- **Remote control card:** [LG WebOS Remote Control](https://github.com/madmicio/LG-WebOS-Remote-Control)
  by Maurizio "madmicio" and contributors, MIT license. Version 2.1.0 is included unmodified
  as `custom_components/webos_plus/frontend/lg-remote-control.js`, together with its license
  (`frontend/LICENSE-lg-remote-control.txt`). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Logo:** based on the webOS logo from the Home Assistant brands repository
  (`brands/webostv`), with a "+" added. webOS and LG are trademarks of LG Electronics; this
  project is not affiliated with or endorsed by LG.
- **TV library:** [aiowebostv](https://github.com/home-assistant-libs/aiowebostv), as used by
  Home Assistant's own LG webOS TV integration.

## License

MIT
