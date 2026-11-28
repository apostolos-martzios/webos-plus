# LG webOS TV Plus: notes for working on this repo

Custom Home Assistant integration `webos_plus` for LG webOS TVs, built on `aiowebostv`
(the library behind HA's own `webostv`). This file is the developer guide. **The backlog is in
`TODO.md`, the release history in `CHANGELOG.md`.** Personal setup (hosts, deploy commands,
the live HA instance) is in `CLAUDE.local.md`, which is gitignored. Read it if it exists.

To pick up the work, read `TODO.md` ("Next up") and `CLAUDE.local.md`, then ask the user
which item to do.

Related: `../webos-plus-stats` is a webOS app (TV Stats, app id `com.github.eftalor.tvstats`)
that shows the agent's sensors as live graphs on the TV. It is a separate repo, **local only
by the user's choice** (see its `CLAUDE.local.md`).

## Rules

- **This repository is public.** Never commit IPs, MAC addresses, hostnames, entity IDs from
  a real home, tokens, SSH keys or pairing keys. Before each commit run the leak check
  (Release checklist). Personal details go in `CLAUDE.local.md` only.
- Commits use the author's GitHub no-reply email (already set in this repo's local git config).
- Do not send commands to the TV that change what is on screen or its settings without the
  user's OK. Reading state is fine. Test settings changes as "set, then revert".
- The bundled remote card is third-party code (see Layout). Never edit it in place; update it
  only by replacing it with an unmodified upstream release and updating the notices.

## Layout

```
custom_components/webos_plus/
  __init__.py        setup; registers services, the static path /webos_plus_static/ and the
                     dashboard script (add_extra_js_url); optional root agent coordinator
  coordinator.py     WebOsPlusCoordinator: connection + power state, settings subscriptions,
                     WoL turn-on, luna "invisible alert" writes.
                     WebOsPlusAgentCoordinator: polls the root agent (stats) every 30 s,
                     every 5 s while a TV Stats app (STATS_APP_IDS) is in the foreground
  agent.py           asyncssh client for the root agent; key generation; host-key pinning
  entity.py          base classes: WebOsPlusEntity (always available), WebOsPlusOnEntity
                     (available while on), WebOsPlusAgentEntity; device_info(); cmd decorator
  media_player.py    power, volume, sources, app icon, media browser (apps + inputs), sound mode,
                     entity services button / command / select_sound_output
  select.py          picture/sound mode, sound output, energy saving, Input (HDMI/AV, names
                     from the TV; shows the app in front as an extra option)
  number.py switch.py button.py sensor.py   settings, screen, Free memory, sensors
  config_flow.py     user -> pairing (60 s window) -> entry; reauth; options (WoL broadcast,
                     MACs, Root agent -> "agent" step shows the authorized_keys line, tests it)
  services.py services.yaml strings.json translations/en.json (keep the last two identical)
  frontend/
    webos-plus-dashboard.js        OUR dashboard strategy "custom:webos-plus"
    lg-remote-control.js           madmicio's card 2.1.0, UNMODIFIED (MIT)
    LICENSE-lg-remote-control.txt  its license (must ship next to it)
  brand/             icon/logo PNGs (light + dark, 1x + 2x) served by HA's brands API from
                     the integration folder; the webOS logo + a red "+" (HA restart to pick up)
tv/agent.sh          root agent for the TV (BusyBox sh + awk), forced command of one SSH key
THIRD_PARTY_NOTICES.md  credits + full MIT text for the bundled card
docs/logo.png docs/dark_logo.png  README title logo: brand/*logo@2x.png cropped to the letters
hacs.json            HACS metadata (min HA 2026.11.0)
```

## How it works (key facts, verified on a 55UP7550, webOS 6.0)

- **Off is a state, not "unavailable".** While off, a TCP check on port 3000 runs every 5 s
  (every 1 s for 45 s after a turn-on request) and the websocket connects as soon as it opens.
- **Turn on** = Wake-on-LAN to every MAC the TV reported at pairing (wired + Wi-Fi) plus
  `power_on` if still connected (Active Standby). Needs "Turn on via Wi-Fi" on the TV.
- **Pairing**: aiowebostv waits only 10 s; `async_pair` raises `RECEIVE_TIMEOUT` to 60 s.
- **aiowebostv drops subscriptions on every reconnect**, so settings are re-subscribed in
  `_async_update_data` after each connect.
- **SSAP `settings/getSystemSettings`** can read and subscribe: picture backlight, brightness,
  contrast, color, energySaving; sound soundMode. **pictureMode, eyeComfortMode, sleepTimer and
  language are refused.** `com.webos.media/getForegroundAppInfo` 404, `getCurrentSWInformation` 401.
- **Writes without root**: `system.notifications/createAlert` with `onclose` = the luna URI
  (e.g. `luna://com.webos.settingsservice/setSystemSettings`), then `closeAlert`. No result is
  returned; the subscription confirms the change.
- **Root agent** (optional): `tv/agent.sh` installed at `/var/lib/webos-plus/agent`, run as the
  forced command of an ed25519 key generated by the integration (stored in the config entry
  data `agent_private_key`); TV host key pinned on first success (`agent_host_key`). Commands:
  `version`, `stats` (meminfo, CPU from two /proc/stat samples, load, uptime, Netflix RSS, top 5
  processes, network byte counters, storage of /media, /var and /tmp, picture mode + dynamic
  range via luna), `free-memory` (closes background apps
  except the foreground app, Home, inputs, Live TV, AirPlay, screensaver, voice). Picture
  modes come from `getSystemSettingDesc` (root only); HDR content uses hdr*/dolbyHdr* modes.
  `VERSION` in `agent.sh` is the agent protocol version (2 since 0.5.0: network + storage).
  Bump it when the output changes; the TV keeps running the old copy until someone copies the
  new file to `/var/lib/webos-plus/agent` (there is no version check yet, see TODO).
- **Not everything works through the alert trick**: `luna://com.webos.surfacemanager/showInputPicker`
  is refused ("Not allowed to call method specified in the uri"), which is why 0.5.0 replaced
  the Show inputs button with an Input select (`client.set_input`).
- **TV shell quirks**: `luna-send` prints nothing when stdin is closed (no TTY): use
  `sleep 1 | luna-send -n 1 ...` or `ssh -tt`. BusyBox `timeout -t N`. Dropbear 2022.83.
- **Logo / brand images**: HA 2026.11 serves a custom integration's own `brand/` folder
  (`/api/brands/integration/webos_plus/<file>`; files `icon`, `logo`, `dark_*`, `@2x`; read at
  startup, so restart HA after changing them). They are the `webostv` images from
  brands.home-assistant.io with a red "+" (RGB 195,0,54, stroke 22 px at 2x, centred on the
  capitals) drawn with Pillow at 4x and downscaled; icons are the logo shrunk into a square.
  The README title uses the tight crops in `docs/`, baseline-aligned (no `align`), height 32.
  webOS/LG are LG trademarks; README Credits says so.
- **README buttons**: the My Home Assistant badges (`hacs_repository`, `config_flow_start`)
  are plain `my.home-assistant.io/redirect/...` links; no registration needed.
- **Dashboard strategy**: `window.customStrategies.push({type: "webos-plus", strategyType:
  "dashboard", ...})` + element `ll-strategy-dashboard-webos-plus` with `static async
  generate(config, hass)`. HA 2026.11 lists it under Add dashboard. Entities are found in
  `hass.entities` by `platform === "webos_plus"` and `translation_key` (not by entity_id, which
  users can rename). The card is lazy-loaded only if `lg-remote-control` isn't defined yet.
  The card hard-codes `webostv.*` services, so the strategy passes a `keys:` override for
  every key (buttons -> `webos_plus.button`, media keys -> `webos_plus.command`
  `media.controls/*`). The card's own sound-output popup still calls `webostv` (can't override).
- **HA 2026.11 specifics**: core uses `probatio` (imported as `vol`) instead of voluptuous;
  `typing.override`; `AddConfigEntryEntitiesCallback`; entity services via
  `service.async_register_platform_entity_service`. HACS is the core `marketplace` integration.
  Python 3.14 in the container.
- **HA writes `core.entity_registry` only after startup finishes** (minutes on a Pi), so
  registry checks right after a restart show old values.
- **Code changes need a full HA restart.** Reloading the config entry does not re-import
  Python modules. Frontend files are served with a 31-day cache; the strategy URL carries
  `?v=<first 12 hex of the file's SHA-256>`, so a changed file is picked up after a restart.

## Conventions

- Mac Python for local checks: `/opt/homebrew/bin/python3.12` (the system python3 is too old).
  `python3.12 -c "import ast; ast.parse(open(f).read())"` for syntax; the real import check
  runs inside the HA container (see `CLAUDE.local.md`).
- Entities: `_attr_has_entity_name = True`, `translation_key` for every entity (the dashboard
  strategy depends on it). Secondary entities get `EntityCategory.CONFIG`/`DIAGNOSTIC` so the
  auto-generated Overview shows only the media player.
- New strings go into both `strings.json` and `translations/en.json`.

## Release checklist

1. Bump `version` in `manifest.json`.
2. Update `README.md`: the `> Status: early (x.y.z)` line, plus sections for new features.
3. Add an entry to `CHANGELOG.md`; move done items in `TODO.md`.
4. Leak check (must print nothing):
   `git grep -nE '192\.168|10\.77\.|([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|BEGIN OPENSSH|living_room' -- . ':!custom_components/webos_plus/frontend/lg-remote-control.js' ':!CLAUDE.md'`
5. If `tv/agent.sh` changed: bump its `VERSION`, copy it to the TV, mention it in the
   CHANGELOG entry ("copy the new `tv/agent.sh` to the TV").
6. Deploy, restart HA, verify (see `CLAUDE.local.md`), then commit and push.
7. Tag and release: `git tag -a vX.Y.Z -m vX.Y.Z`, push the tag, then
   `gh release create vX.Y.Z --notes "<the CHANGELOG entry>"` (first release: v0.5.0).
8. If the bundled card is updated: replace the file with the unmodified release, verify its
   SHA-256 against the GitHub release digest, update version + checksum in
   `THIRD_PARTY_NOTICES.md` and README Credits.
