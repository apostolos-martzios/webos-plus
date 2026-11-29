# Install and verify the extended settings build

This fork build is **0.6.0b4**, with **TV agent protocol 3**. It targets Home Assistant 2026.11 or later. The recordings in `tests/fixtures/` came from a rooted 2019 LG C9. The modified integration has been tested with those recordings, a local SSH server, and Home Assistant 2026.11.3. Testing the deployed code on a physical TV is still pending.

## Install this local development branch

1. Make a Home Assistant backup. Keep the existing LG webOS TV Plus config entry and the official LG webOS TV integration. Their pairing and entity registry data are separate from the integration files.
2. Extract the supplied ZIP. It contains `custom_components/webos_plus/` and `tv/agent.sh` under `webos-plus-extended-root-settings/`. Alternatively use a checkout of `feature/extended-root-settings`. The upstream README install button downloads the upstream build.
3. If Marketplace/HACS manages an existing copy, back up its component folder first. In Marketplace/HACS, open the **upstream repository** and uninstall its download, then remove it from **Custom repositories** if present. Keep the TV entry in **Settings → Devices & services**. Do this before copying the new files and restart HA after the replacement is in place. A manual copy managed this way has no upstream download registered to overwrite it. Exclude this component from any separate file-sync or update automation.
4. Copy the extracted `custom_components/webos_plus` directory into the `custom_components` directory alongside your HA `configuration.yaml`. The following shell example uses HA OS's `/config` path. On HA Container/Core, substitute the mounted configuration directory. Set `source_dir` to the absolute path of the extracted folder on the machine doing the copy. Run the backup block **before** uninstalling a HACS download.

   ```sh
   cd /config && test -f configuration.yaml || exit 1
   backup_dir=$(mktemp -d ./webos-plus-backup.XXXXXX) || exit 1
   if [ -d custom_components/webos_plus ]; then
     cp -a custom_components/webos_plus "$backup_dir/webos_plus" || exit 1
   fi
   printf 'Keep this backup directory: %s/%s\n' "$PWD" "$backup_dir"
   ```

   After the HACS step, in the same shell or a new shell in the HA config directory:

   ```sh
   cd /config && test -f configuration.yaml || exit 1
   source_dir=/absolute/path/to/webos-plus-extended-root-settings
   test -f "$source_dir/custom_components/webos_plus/manifest.json" || exit 1
   mkdir -p custom_components || exit 1
   stage=$(mktemp -d ./webos-plus-install.XXXXXX) || exit 1
   cp -a "$source_dir/custom_components/webos_plus" "$stage/new" || exit 1
   if [ -d custom_components/webos_plus ]; then
     mv custom_components/webos_plus "$stage/previous" || exit 1
   fi
   mv "$stage/new" custom_components/webos_plus || exit 1
   cat custom_components/webos_plus/manifest.json
   ```

5. Confirm the manifest shows `0.6.0b4`. Restart **Home Assistant**. For an existing entry, open **Settings → Devices & services → LG webOS TV Plus → Configure**. For a first installation, choose **Add integration → LG webOS TV Plus**, enter the TV's address and accept pairing on the TV. Configure this integration through the UI. If using the supplied development sandbox, its sample `webos_plus:` YAML line is unnecessary and HA flags it during configuration checking.

### Installing through Marketplace/HACS later

A local Git branch is unavailable to HACS. The ZIP procedure above works immediately. If you later publish a release containing this branch **on your fork**, uninstall the previous repository download as above. In Marketplace/HACS open **⋮ → Custom repositories**, enter `https://github.com/apostolos-martzios/webos-plus`, select **Integration**, then **Add**. Open that fork's listing, choose **Download** (or **Redownload**), and select the release containing this code. Enable pre-release versions for the repository if the release is marked as a prerelease. Verify the selected release and installed manifest before restarting HA. The fork's default branch currently contains the original code. Keep automatic updates for this integration off wherever configured and review the source and version before accepting another download. HACS installs the HA component only. Install the agent separately.

## Install or upgrade the TV agent

Use the **same checkout or extracted ZIP** for the agent and component. The following commands run on your workstation from its top-level directory. Use your existing trusted administrative SSH connection for this one-time installation. Replace `TV_HOST` with the TV's host name or address. The HA-generated key is a separate, restricted key.

```sh
tv_host=TV_HOST
ssh "root@$tv_host" 'mkdir -p /var/lib/webos-plus && chmod 755 /var/lib/webos-plus'
ssh "root@$tv_host" 'set -e
  cd /var/lib/webos-plus
  umask 077
  new=$(mktemp ./agent.new.XXXXXX)
  trap '\''rm -f "$new"'\'' EXIT
  cat > "$new"
  sh -n "$new"
  chmod 755 "$new"
  test "$(sh "$new" version)" = "{\"version\":3}"
  if [ -f agent ]; then
    backup=$(mktemp ./agent.previous.XXXXXX)
    cp -p agent "$backup"
    printf "Previous agent saved at %s/%s\n" "$PWD" "$backup"
  fi
  mv -f "$new" agent' < tv/agent.sh
ssh "root@$tv_host" '/var/lib/webos-plus/agent version'
```

Expect `{"version":3}`. Save the printed previous-agent path when upgrading. The replacement happens after the syntax and version checks. A TV reboot is unnecessary. If an existing restricted key already points to `/var/lib/webos-plus/agent`, keep it. The next successful stats poll negotiates the protocol.

For a new agent installation:

1. In the integration's **Configure** dialog, enable **Root agent** and submit. HA generates an Ed25519 key and shows its **complete restricted public-key line**.
2. On the TV, using your administrative SSH session, prepare the file and append the line exactly as displayed. `cat` below accepts literal input. Paste the one line, press Enter, then Ctrl-D. Preserve existing administrative keys.

   ```sh
   umask 077
   mkdir -p /home/root/.ssh && chmod 700 /home/root/.ssh
   touch /home/root/.ssh/authorized_keys && chmod 600 /home/root/.ssh/authorized_keys
   printf '\n' >> /home/root/.ssh/authorized_keys
   cat >> /home/root/.ssh/authorized_keys
   ```

3. Check that the pasted line begins with `command="/var/lib/webos-plus/agent",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty`. Submit the HA dialog while the TV is on. It tests the fixed `version` command and pins the TV's SSH host key on first successful setup. Use a trusted local network for enrollment. Subsequent connections verify the stored key. HA retains the private key in its config entry. Protect HA backups accordingly.

## What to expect

| Installation | Readback and controls |
| --- | --- |
| Agent disabled | SSAP supplies supported settings. The picture selector retains its original options and assumed last HA-selected mode. Automated HDR-aware selection requires agent readback. |
| Agent v1/v2 | Existing stats and reported picture mode remain usable. v2 includes network/storage. The integration uses the legacy stats format. An observed legacy SDR context retains the original selector list. |
| Agent v3 | One grouped picture read and one grouped sound read per normal settings refresh. If a firmware rejects advanced keys as a group, the agent client tries a smaller fixed group and remembers a successful fallback for the current foreground app/power session. |
| Agent enabled but unreachable | The integration continues to load. Root-only readings expire on polling failure, and configuration entities can still receive supported SSAP updates. Until a picture context is available, the rooted selector has no alternative modes. |

The existing controls keep their unique IDs and write transport. **Backlight** represents OLED Light on the C9. Brightness, contrast, color, energy saving, sound mode and picture mode use the same controls as before. Sound output prefers its dedicated subscription and can fall back to root readback, including `external_arc`. Contrast and color remain disabled by default.

The C9 can accept a write without delivering the SSAP update needed to show its result. Also, aiowebostv 2.0 permits one subscription per URI. Subscribing separately to sound at the same URI displaced picture updates in 0.5.1. This build keeps one subscription, preferring picture, and periodically reads settings missing from the subscription or root snapshot. The precise SSAP rejection or response on an individual C9 still requires observation on that TV.

Root settings refresh about every 30 seconds while on, with a refresh on a foreground app change or wake. The existing TV Stats app retains its five-second telemetry interval. Root-backed Picture mode, Energy saving and Sound mode selectors display the requested option after a successful HA write until the settled read reports the actual value. Repeated writes share a readback after a 1.5-second settling period. A later regular poll also catches delayed changes. SSH requests are serialized on one reusable, pinned connection. A root snapshot supersedes older observations for its keys. A newer valid SSAP observation can update the state immediately. Empty or failed SSAP reads cannot erase a valid root value. Missing root keys drop out on the next sample. Power loss or an app transition invalidates the old context, including in-flight responses. Settings entities become unavailable while off. The main coordinator continues its normal reachability checks.

Enable additional entities on the TV's HA device page under **Entities** (show disabled entities). They are disabled by default and read-only:

| Reading | Interpretation |
| --- | --- |
| Active picture input, Dynamic range | Raw identifiers such as `dtv`, `hdmi3`, `sdr`, `hdrALLM`. The existing picture mode select also reports the active mode. |
| HDR type, Auto low latency mode | `sdr` → SDR, `hdrALLM` → HDR and ALLM on. Other signals leave ALLM unknown. `hdr` or `dolbyHdr` requires a matching active mode family to classify. An unrecognized range stays raw with unknown HDR type. |
| Sharpness, Peak brightness, HDR dynamic tone mapping, TruMotion blur/judder | Actual values for the active picture. Tone mapping preserves the exact `HGIG` identifier. Missing motion values in the HDR fixture only mean they were absent from that capture. |
| eARC support, AI Sound, Auto volume | Raw sound settings, including `off`. ARC output and eARC support are distinct. |

The recordings establish reads for the eight advanced settings. Their accepted write values, ranges, and behavior with ARC/HGiG on the C9 remain unverified. Those entities expose readings. The optional future settings and panel maintenance functions are outside this build.

### Picture-mode options

Protocol 3 queries `getSystemSettingDesc` at context changes, periodically rechecks the descriptor (five-minute cache), and checks the live picture context before a mode change. It accepts a valid `Array` or active, visible `ArrayExt` entries, filtered to the family of the active mode. The current mode stays visible even if unexpected. If the firmware omits the descriptor, returns an ambiguous list, or the current family cannot be established, only the current mode is shown. An unsupported selection from a stale dashboard is rejected. A content change in the small interval between the final TV read and write cannot be made atomic by HA.

Only `eco` and `hdrGame` are confirmed active by the supplied C9 captures. The meaning of `dolbyHdr` with a Dolby picture mode has separate evidence from a G3. C9 Dolby Vision and Prime Video remain hardware checks. The OSE descriptor schema and G3 observations provide context for the implementation. [webOS settings service](https://www.webosose.org/docs/reference/ls2-api/com-webos-service-settings/) · [G3 active picture observations](https://rorygallagher2024.github.io/glasshouse/development/TV-RESEARCH/#the-picture-of-an-input-behind-home-g3-webos-922)

## Physical LG C9 acceptance checklist

Record a baseline from the TV menu before changing any value. For comparison reads, run the following **inside an administrative SSH session on the TV**, while the content is actively on screen. Each command is read-only.

```sh
/var/lib/webos-plus/agent version
/var/lib/webos-plus/agent picture
/var/lib/webos-plus/agent sound
/var/lib/webos-plus/agent picture-modes
```

To compare the agent with the internal service directly, run:

```sh
luna-send -f -n 1 'luna://com.webos.settingsservice/getSystemSettings' '{"category":"picture","keys":["pictureMode","backlight","brightness","contrast","color","energySaving","sharpness","hdrDynamicToneMapping","peakBrightness","truMotionBlur","truMotionJudder"]}'
luna-send -f -n 1 'luna://com.webos.settingsservice/getSystemSettings' '{"category":"sound","keys":["soundMode","soundOutput","eArcSupport","aiSound","autoVolume"]}'
luna-send -f -n 1 'luna://com.webos.settingsservice/getSystemSettingDesc' '{"category":"picture","keys":["pictureMode"]}'
```

- [ ] Turn on the C9, select SDR Live TV and enable the diagnostics you want to test. Allow one or two normal polls (about 30–60 seconds). Compare all seven existing settings with the TV menu and grouped reads. The reference SDR capture reports `dtv`, `sdr`, `eco`, and OLED Light 80. Your saved settings may differ.
- [ ] Change **Backlight** by one step in HA. Check the TV menu, wait for the settled read, then check again after a regular poll. Restore the original value using the physical remote and verify that HA follows.
- [ ] Change **Energy saving** through HA. Check its actual state against the menu after the next poll, then restore it. Select a different offered SDR picture mode, confirm readback, then restore the original. If only the current mode appears, record the descriptor and use the TV remote to test readback.
- [ ] Start an HDR game on the PS5 on HDMI 3. Compare the active input, range and mode with `hdmi3`, `hdrALLM` and `hdrGame`. Check OLED Light 100 if that is still your saved setting. Verify normalized HDR, ALLM on, and tone mapping `HGIG` against the TV. The tone-mapping entity in this build is read-only.
- [ ] Inspect the mode options during HDR. Check that SDR options have disappeared. If the TV returned usable HDR alternatives, compare them to its menu. Repeat the descriptor command while HDR is playing if the select shows only `hdrGame`.
- [ ] Return to SDR and check input, raw range, picture mode, backlight and tone mapping again. Confirm that a missing context-specific value clears instead of retaining its previous reading.
- [ ] Play actual HDR and Dolby Vision titles in Prime Video where available. Record `dimension`, active picture mode, descriptor and HA options during playback. Check behavior again after returning to the app menu. An unrecognized range should show its raw identifier and unknown classification.
- [ ] Check **Sound mode**, **Sound output**, **eARC support**, **AI Sound**, and **Auto volume** against the TV while ARC is active. Try an existing sound mode, verify, and restore it. The supplied sound reference reports `standard`, `external_arc` and all three advanced flags `off`.
- [ ] Turn the TV off. The media player should show off, settings should become unavailable, and no new SSH polling commands should start while off. Turn it on again and check that values return automatically. Restart HA and verify the pairing, enabled entities, settings and readback persist.
- [ ] Review **Settings → System → Logs**. Record any failures, agent protocol, active content, and which category or key was missing. Restore any personal settings changed during testing.

## Troubleshooting and rollback

- **All root readings missing:** check that the TV is awake, `/var/lib/webos-plus/agent version` prints version 3, the agent is root-owned and executable, and the generated public-key line is intact. Check that root SSH is available from the HA host. If the host key changed, verify the TV identity through your trusted administrative connection. The existing options flow reuses its stored pin. A changed TV host key requires verified re-enrollment. Keep host verification enabled.
- **Only one category missing:** compare `picture` with `picture-basic`, or `sound` with `sound-basic`, as arguments to `/var/lib/webos-plus/agent`. A successful reduced group gives core settings. Some firmware can reject a whole group even when a subset exists. A missing individual value in a successful reply leaves the other values usable.
- **Only one picture mode:** compare the output of `picture-modes` and `picture` during the same scene. Save sanitized captures with the firmware version. A single option is the intended fallback when alternatives cannot be verified.
- **Debug logging:** in **Settings → Devices & services → LG webOS TV Plus**, enable debug logging, reproduce one change and one complete poll, then disable logging. Alternatively set `logger.logs.custom_components.webos_plus` to `debug` under your existing `logger:` YAML configuration and restart. Keep SSH keys, pairing secrets, device identifiers and network addresses out of shared logs.
- **Disable root reads only:** uncheck **Root agent** in **Configure**. Existing HA pairing remains available for SSAP functions. To revoke access, remove only the line for the HA-generated forced-command key from `/home/root/.ssh/authorized_keys`.
- **Restore an earlier TV agent:** in an administrative TV shell, use the exact backup path printed at upgrade, for example by assigning it to `previous_agent`. Run the following. If this was a first installation, disabling the option and removing its restricted key is sufficient.

  ```sh
  previous_agent=/var/lib/webos-plus/agent.previous.REPLACE_WITH_SAVED_SUFFIX
  test -f "$previous_agent" && sh -n "$previous_agent" &&
    cp -p "$previous_agent" /var/lib/webos-plus/agent.restore &&
    mv -f /var/lib/webos-plus/agent.restore /var/lib/webos-plus/agent &&
    /var/lib/webos-plus/agent version
  ```

- **Restore the previous HA component:** from the HA configuration directory, use the backup made before installation. Move the development copy aside before restoring the original directory. Restart HA.

  ```sh
  cd /config && test -f configuration.yaml || exit 1
  backup_dir=./webos-plus-backup.REPLACE_WITH_SAVED_SUFFIX
  test -f "$backup_dir/webos_plus/manifest.json" || exit 1
  rollback_dir=$(mktemp -d ./webos-plus-rollback.XXXXXX) || exit 1
  mv custom_components/webos_plus "$rollback_dir/extended" &&
    cp -a "$backup_dir/webos_plus" custom_components/webos_plus
  ```

- **Return to upstream updates:** remove a fork download from HACS first if one was registered. Add `https://github.com/eftalor/webos-plus` under **Custom repositories → Integration**, download its desired release and restart HA. Keep the existing `webos_plus` config entry. The v3 agent still serves the older `stats` command if you leave it installed.

## Automated verification

From the repository root with the HA development environment active, run `python -m unittest discover -s tests -v`. This requires HA and the integration's manifest dependencies. The tests use isolated HA storage, fixture responses, a recording replacement for the TV's Luna utility, and a loopback SSH server. They do not require TV access.

The tests exercise Python 3.14.10 and Home Assistant 2026.11.3. The entry lifecycle test also opens the Add integration form. Run the suite with both the built-in LG integration’s pinned aiowebostv 1.1.1 and aiowebostv 2.0.0 to check library compatibility. Ruff checks (E4/E7/E9/F/B), ShellCheck, Python compilation and translation parity passed. The agent installation and upgrade commands were also exercised against a temporary local directory with an SSH stand-in.

### Changed files

Paths in the first group are under `custom_components/webos_plus/`.

| File | Change |
| --- | --- |
| `__init__.py` | Keeps agent polling active for settings even if telemetry entities are disabled. |
| `agent.py` | Restricts SSH commands, bounds replies and deadlines, validates telemetry, and reuses the pinned connection. |
| `config_flow.py` | Checks the protocol version returned during agent setup. |
| `const.py`, `binary_sensor.py` | Registers the binary-sensor platform and exposes positive ALLM evidence. |
| `coordinator.py` | Coordinates subscriptions, grouped reads, context changes, freshness, mode checks and settled readback. |
| `settings.py` | Validates mixed-type settings and interprets mode descriptors and HDR evidence. |
| `entity.py` | Makes agent-backed entities unavailable when the TV is off. |
| `number.py`, `select.py` | Existing sliders and selectors consume the reconciled values and context-specific options. |
| `media_player.py` | Uses the same sound-output fallback for media attributes and volume capabilities. |
| `sensor.py` | Adds disabled-by-default picture, sound and HDR diagnostics. |
| `strings.json`, `translations/en.json` | Supply entity names, HDR labels and refreshed agent option text. |
| `manifest.json` | Identifies the fork build as 0.6.0b4. |

| Repository path | Change |
| --- | --- |
| `tv/agent.sh` | Implements protocol 3 grouped reads, basic fallbacks, descriptor query and telemetry; retains legacy stats. |
| `tests/fixtures/sdr.json`, `hdr.json`, `sound.json` | Preserve the three supplied recordings in the fixtures directory. |
| `tests/test_readback.py` | Exercises parsing, coordination, bad inputs, context transitions and writes. |
| `tests/test_agent_script.py` | Executes the shell dispatcher and verifies its exact grouped Luna requests. |
| `tests/test_ssh.py` | Checks actual local SSH authentication, host pinning, connection reuse and command failure. |
| `tests/test_ha_entry.py` | Loads and unloads the integration in HA and checks published entity states. |
| `README.md`, `CHANGELOG.md`, `docs/extended-root-settings.md` | Identify the development build and document installation, compatibility, testing and recovery. |
