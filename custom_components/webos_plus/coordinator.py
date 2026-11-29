"""Coordinator for LG webOS TV Plus.

Differences from the built-in webostv coordinator:
- A TV that is off is a normal state, never "unavailable".
- While off, a cheap TCP check runs every few seconds and the websocket
  connects as soon as the port opens, so "on" shows up fast.
- Power on is built in (Wake-on-LAN), no automation needed.
- One settings subscription plus grouped reads keep picture and sound in sync.
"""

import asyncio
import time
from contextlib import suppress
from datetime import timedelta
from typing import Any, override

from aiowebostv import WebOsClient, WebOsTvPairError, WebOsTvState
from aiowebostv.exceptions import WebOsTvError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_CLIENT_SECRET, CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from wakeonlan import send_magic_packet

from .agent import AgentError, AgentReplyError, TvAgent
from .const import (
    AGENT_POLL,
    AGENT_POLL_LIVE,
    CONF_BROADCAST,
    CONF_MACS,
    DEFAULT_BROADCAST,
    ENERGY_SAVING,
    FAST_WINDOW,
    GET_SYSTEM_SETTINGS,
    LOGGER,
    LUNA_SET_SYSTEM_SETTINGS,
    PICTURE_MODES,
    POLL_FAST,
    POLL_OFF,
    SOUND_MODES,
    STATS_APP_IDS,
    SUBSCRIBED_SETTINGS,
    WEBOSTV_EXCEPTIONS,
    WS_PORT,
)
from .settings import SLIDERS, described_modes, identifier, number, parse_settings, picture_choices

WRITE_SETTLE_SECONDS = 1.5

type WebOsPlusConfigEntry = ConfigEntry[WebOsPlusCoordinator]


async def async_port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    """Return True if a TCP connection to host:port succeeds quickly."""
    try:
        async with asyncio.timeout(timeout):
            _reader, writer = await asyncio.open_connection(host, port)
    except OSError, TimeoutError:
        return False
    writer.close()
    with suppress(OSError):
        await writer.wait_closed()
    return True


async def async_luna_request(client: WebOsClient, uri: str, params: dict[str, Any]) -> None:
    """Call a luna service through an invisible alert (works without root).

    The TV runs the alert's onclose action with system rights. There is no
    result; read the value back (or rely on a subscription) to confirm.
    """
    buttons = [{"label": "", "onClick": uri, "params": params}]
    payload = {
        "message": " ",
        "buttons": buttons,
        "onclose": {"uri": uri, "params": params},
        "onfail": {"uri": uri, "params": params},
    }
    alert = await client.request("system.notifications/createAlert", payload)
    await client.request("system.notifications/closeAlert", {"alertId": alert["alertId"]})


class WebOsPlusCoordinator(DataUpdateCoordinator[None]):
    """Keep one LG TV connected whenever it is reachable."""

    config_entry: WebOsPlusConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: WebOsPlusConfigEntry, client: WebOsClient
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(seconds=POLL_OFF),
        )
        self.client = client
        self.host: str = entry.data[CONF_HOST]
        self._standard: dict[str, tuple[float, Any]] = {}
        self._root_sample_at = 0.0
        self.root_settings: dict[str, Any] = {}
        self.assumed_mode: str | None = None
        self.generation = 0
        self._app_id: str | None = None
        self._subscription: str | None = None
        self._subscription_token = object()
        self._next_standard = 0.0
        self._read_after_write: set[str] = set()
        self._settling_categories: set[str] = set()
        # Requested selector value and completion time of its successful write.
        self._pending_selects: dict[str, tuple[str, float]] = {}
        self._settle: asyncio.TimerHandle | None = None
        self._fast_until = 0.0
        # Set up later when the root agent is enabled
        self.agent: WebOsPlusAgentCoordinator | None = None
        self._was_on = False

    @property
    def settings(self) -> dict[str, Any]:
        """Latest valid observations. A new root sample supersedes earlier pushes."""
        values = self.root_settings | {key: value for key, (_, value) in self._standard.items()}
        now = time.monotonic()
        for key, (requested, written_at) in self._pending_selects.items():
            if now - written_at < AGENT_POLL:
                values[key] = requested
        return values

    @property
    def sound_output(self) -> str | None:
        """Prefer the dedicated sound-output subscription when the TV supports it."""
        return self.client.tv_state.sound_output or self.root_settings.get("soundOutput")

    @property
    def picture_mode(self) -> str | None:
        if self.agent:
            return self.settings.get("pictureMode")
        return self.assumed_mode

    def replace_root(self, sample: dict[str, Any], sampled_at: float = 0.0) -> None:
        """A snapshot supersedes older readings, including keys lost on context change."""
        context_changed = any(
            k in sample and k in self.root_settings and sample[k] != self.root_settings[k]
            for k in ("input", "dynamicRange", "pictureMode")
        )
        self._standard = {
            key: observation
            for key, observation in self._standard.items()
            if observation[0] > sampled_at or (key not in sample and not context_changed)
        }
        # A read already in progress at write time can still contain the old
        # option. Only a read started after settling can confirm or reject it.
        for key, (_, written_at) in list(self._pending_selects.items()):
            if context_changed or not sampled_at or sampled_at >= written_at + WRITE_SETTLE_SECONDS:
                del self._pending_selects[key]
        self._root_sample_at = sampled_at
        self.root_settings = sample

    def _apply_standard(self, category: str, payload: dict, started: float, *, full: bool) -> None:
        values = parse_settings(category, payload, internal=False)
        for key in SUBSCRIBED_SETTINGS[category]:
            # A GET can finish after a push or a root snapshot started later.
            if key in self._standard and self._standard[key][0] > started:
                continue
            if key in self.root_settings and self._root_sample_at > started:
                continue
            if key in values:
                self._standard[key] = (started, values[key])
            elif full:
                self._standard.pop(key, None)

    @property
    def is_on(self) -> bool:
        """Return True if the TV is on (screen on or off)."""
        return self.client.is_connected() and self.client.tv_state.is_on

    @property
    def power_state(self) -> str:
        """Return a simple power state: on, screen_off, standby or off."""
        if not self.client.is_connected():
            return "off"
        state = self.client.tv_state.power_state.get("state")
        if state == "Screen Off":
            return "screen_off"
        if state in ("Active Standby", "Suspend"):
            return "standby"
        if state == "Power Off":
            return "off"
        return "on" if self.client.tv_state.is_on else "off"

    @override
    async def _async_update_data(self) -> None:
        """Connect if the TV became reachable. Never fails while the TV is off."""
        fast = time.monotonic() < self._fast_until
        self.update_interval = timedelta(seconds=POLL_FAST if fast else POLL_OFF)

        if self.client.is_connected():
            if self.is_on and time.monotonic() >= self._next_standard:
                await self._async_read_standard()
            return
        if not await async_port_open(self.host, WS_PORT):
            return

        try:
            await self.client.connect()
        except WebOsTvPairError as err:
            raise ConfigEntryAuthFailed(f"The TV rejected the pairing key: {err}") from err
        except WEBOSTV_EXCEPTIONS as err:
            LOGGER.debug("%s: port open but connect failed: %r", self.host, err)
            return

        self._update_client_key()
        await self._async_subscribe_settings()

    async def _async_subscribe_settings(self) -> None:
        """Subscribe to settings; the library drops subscriptions on reconnect."""
        token = self._subscription_token = object()
        self._subscription = None
        for category, keys in SUBSCRIBED_SETTINGS.items():

            async def _on_settings(payload: dict, group: str = category) -> None:
                if token is self._subscription_token and self.is_on:
                    self._apply_standard(group, payload, time.monotonic(), full=False)
                    self.async_update_listeners()

            try:
                await self.client.subscribe(
                    _on_settings, GET_SYSTEM_SETTINGS, {"category": category, "keys": keys}
                )
            except asyncio.CancelledError:
                raise
            except (WebOsTvError, *WEBOSTV_EXCEPTIONS, ValueError, TypeError, KeyError) as err:
                LOGGER.debug(
                    "%s: %s subscription failed (%s)", self.host, category, type(err).__name__
                )
            else:
                # aiowebostv indexes subscriptions by URI. A second subscription
                # to this same endpoint would silently unsubscribe the first.
                self._subscription = category
                break
        if self.is_on:
            await self._async_read_standard()

    async def _async_read_standard(self) -> None:
        generation = self.generation
        self._next_standard = time.monotonic() + AGENT_POLL
        requested, self._read_after_write = self._read_after_write, set()
        for category, keys in SUBSCRIBED_SETTINGS.items():
            if all(k in self.root_settings for k in keys) or (
                category == self._subscription
                and category not in requested
                and all(k in self._standard for k in keys)
            ):
                continue
            started = time.monotonic()
            try:
                payload = await self.client.request(
                    GET_SYSTEM_SETTINGS, {"category": category, "keys": keys}
                )
            except asyncio.CancelledError:
                raise
            except (WebOsTvError, *WEBOSTV_EXCEPTIONS, ValueError, TypeError, KeyError) as err:
                LOGGER.debug("%s: %s read failed (%s)", self.host, category, type(err).__name__)
                payload = {}
            if generation != self.generation or not self.is_on:
                return
            self._apply_standard(category, payload, started, full=category != self._subscription)

    async def async_handle_update(self, tv_state: WebOsTvState) -> None:
        """Invalidate old snapshots across power and input/app transitions."""
        on = self.is_on
        app_id = tv_state.current_app_id if on else None
        if not self.client.is_connected():
            self._subscription_token = object()
        if on != self._was_on or app_id != self._app_id:
            # The first on callback can follow an initial SSAP subscription.
            if self._was_on or not on:
                self._standard.clear()
                self._read_after_write.update(SUBSCRIBED_SETTINGS)
            self.generation += 1
            self._was_on, self._app_id = on, app_id
            self.replace_root({})
            self._next_standard = 0
            if self.agent:
                self.agent.invalidate()
                self.agent.set_live(on and app_id in STATS_APP_IDS)
                if on:
                    self.config_entry.async_create_background_task(
                        self.hass, self.agent.async_request_refresh(), "webOS agent wake"
                    )
                else:
                    self.agent.async_set_updated_data({})
        self.async_update_listeners()

    @callback
    def _update_client_key(self) -> None:
        """Store a new client key if the TV issued one."""
        entry = self.config_entry
        if self.client.client_key and self.client.client_key != entry.data[CONF_CLIENT_SECRET]:
            self.hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_CLIENT_SECRET: self.client.client_key}
            )

    async def async_turn_on(self) -> None:
        """Wake the TV: magic packets to every known MAC, plus turnOn if reachable."""
        macs: list[str] = self.config_entry.data.get(CONF_MACS, [])
        broadcast = self.config_entry.options.get(CONF_BROADCAST, DEFAULT_BROADCAST)
        if macs:
            await self.hass.async_add_executor_job(
                lambda: send_magic_packet(*macs, ip_address=broadcast)
            )
            LOGGER.debug("%s: sent Wake-on-LAN to %s via %s", self.host, macs, broadcast)
        else:
            LOGGER.warning("%s: no MAC address known, cannot send Wake-on-LAN", self.host)
        if self.client.is_connected():
            # Active Standby (Quick Start+) keeps the websocket up.
            with suppress(*WEBOSTV_EXCEPTIONS):
                await self.client.power_on()
        self._fast_until = time.monotonic() + FAST_WINDOW
        await self.async_request_refresh()

    async def async_set_setting(self, category: str, key: str, value: Any) -> None:
        """Change a system setting (picture, sound, ...)."""
        if category == "picture" and key in SLIDERS:
            if number(key, value) is None:
                raise HomeAssistantError("Invalid picture slider value")
            value = int(value)
        else:
            options = {
                ("picture", "pictureMode"): self.picture_options,
                ("picture", "energySaving"): ENERGY_SAVING,
                ("sound", "soundMode"): SOUND_MODES,
            }.get((category, key), [])
            if (
                options
                and identifier(value)
                and value not in options
                and value == self.settings.get(key)
            ):
                return  # A reported vendor-specific mode is already active.
            if not identifier(value) or value not in options:
                raise HomeAssistantError("Unsupported setting or option")
        if key == "pictureMode" and self.agent:
            # A game or stream can enter HDR without the foreground app changing.
            # Check the live context before dispatching an option from an older UI.
            if not await self.agent.async_check_picture_mode(value):
                return
        generation = self.generation
        await async_luna_request(
            self.client, LUNA_SET_SYSTEM_SETTINGS, {"category": category, "settings": {key: value}}
        )
        if (
            key in ("pictureMode", "energySaving", "soundMode")
            and generation == self.generation
            and self.is_on
            and key in self.root_settings
            and (key != "pictureMode" or value in self.picture_options)
        ):
            self._pending_selects[key] = (value, time.monotonic())
            self.async_update_listeners()
        if key == "pictureMode" and not self.agent:
            self.assumed_mode = value
            self.async_update_listeners()
        self._settling_categories.add(category)
        if self._settle:
            self._settle.cancel()
        self._settle = self.hass.loop.call_later(WRITE_SETTLE_SECONDS, self._refresh_after_write)

    @property
    def picture_options(self) -> list[str]:
        if not self.agent:
            return PICTURE_MODES
        return self.agent.mode_options(self.root_settings)

    @callback
    def _refresh_after_write(self) -> None:
        self._settle = None
        self._read_after_write.update(self._settling_categories)
        self._settling_categories.clear()
        if not self.is_on:
            return
        self._next_standard = 0
        if self.agent:
            self.agent.request_settings()
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), "webOS settings readback"
        )

    @override
    async def async_shutdown(self) -> None:
        if self._settle:
            self._settle.cancel()
        await super().async_shutdown()


class WebOsPlusAgentCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the root agent for memory, CPU and picture mode while the TV is on."""

    config_entry: WebOsPlusConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WebOsPlusConfigEntry,
        main: WebOsPlusCoordinator,
        agent: TvAgent,
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{entry.title} agent",
            update_interval=timedelta(seconds=AGENT_POLL),
        )
        self.main = main
        self.agent = agent
        # previous network byte counters: (monotonic time, rx, tx)
        self._net_prev: tuple[float, int, int] | None = None

        self._version = 0
        self._mode_context: tuple | None = None
        self._mode_expires = 0.0
        self._mode_candidates: list[str] = []
        self._next_settings = 0.0
        self._basic: set[str] = set()

    def invalidate(self) -> None:
        """Discard capabilities and counters tied to the previous context."""
        self._next_settings = 0
        self._mode_context = None
        self._mode_candidates = []
        self._basic.clear()
        self._net_prev = None

    def request_settings(self) -> None:
        self._next_settings = 0
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), "webOS agent readback"
        )

    async def _read_category(self, category: str) -> dict:
        commands = (
            [f"{category}-basic"] if category in self._basic else [category, f"{category}-basic"]
        )
        generation = self.main.generation
        for command in commands:
            if not self._current(generation):
                return {}
            try:
                reply = await self.agent.async_run(command)
            except AgentReplyError as err:
                LOGGER.debug("Agent %s reply rejected: %s", command, err)
                continue
            if not self._current(generation):
                return {}
            if values := parse_settings(category, reply):
                if command.endswith("-basic") and category not in self._basic:
                    LOGGER.debug("Using basic agent %s query for this input", category)
                    self._basic.add(category)
                return values
        LOGGER.debug("No usable agent %s settings", category)
        return {}

    def mode_options(self, sample: dict) -> list[str]:
        if self._version in (1, 2) and sample.get("dynamicRange") == "sdr":
            mode = sample.get("pictureMode")
            if mode in PICTURE_MODES:
                return PICTURE_MODES
        return picture_choices(sample, self._mode_candidates)

    async def _discover_modes(self) -> list[str]:
        try:
            return described_modes(await self.agent.async_run("picture-modes"))
        except AgentError as err:
            LOGGER.debug("Picture mode description unavailable (%s)", type(err).__name__)
            return []

    async def async_check_picture_mode(self, option: str) -> bool:
        """Revalidate the selected identifier immediately before the existing write."""
        generation = self.main.generation
        try:
            sample = (
                await self._read_category("picture")
                if self._version >= 3
                else parse_settings("picture", await self.agent.async_run("picture"))
            )
            if not self._current(generation):
                raise HomeAssistantError("Picture context changed")
            if sample.get("pictureMode") == option:
                return False
            if self._version >= 3:
                options = picture_choices(sample, await self._discover_modes())
            else:
                options = self.mode_options(sample)
        except AgentError as err:
            raise HomeAssistantError("Could not verify the active picture context") from err
        if not self._current(generation) or option not in options:
            self.request_settings()
            raise HomeAssistantError("Picture mode is unavailable in the current context")
        return True

    @callback
    def set_live(self, live: bool) -> None:
        """Poll faster while a stats app shows the values on the TV."""
        self.update_interval = timedelta(seconds=AGENT_POLL_LIVE if live else AGENT_POLL)

    def _current(self, generation: int) -> bool:
        return self.main.is_on and generation == self.main.generation

    async def _sample_settings(self, generation: int) -> None:
        started = time.monotonic()
        self._next_settings = started + AGENT_POLL
        sample = await self._read_category("picture")
        if not self._current(generation):
            return
        sample.update(await self._read_category("sound"))
        if not self._current(generation):
            return
        context = tuple(sample.get(k) for k in ("input", "dynamicRange", "pictureMode"))
        if context != self._mode_context or started >= self._mode_expires:
            candidates = await self._discover_modes() if sample.get("pictureMode") else []
            if not self._current(generation):
                return
            self._mode_candidates, self._mode_context = candidates, context
            self._mode_expires = started + 300
        self.main.replace_root(sample, started)

    @override
    async def _async_update_data(self) -> dict[str, Any]:
        """Return the agent's stats, or {} while the TV is off."""
        if not self.main.is_on:
            self.invalidate()
            self.main.replace_root({})
            return {}
        generation = self.main.generation
        try:
            started = time.monotonic()
            command = "telemetry" if self._version >= 3 else "stats"
            data = await self.agent.async_run(command)
            self._version = data.get("version", 0) if type(data.get("version")) is int else 0
            if not self._current(generation):
                return {}
            if self._version < 3:
                sample = {
                    key: value
                    for key, field in (
                        ("pictureMode", "picture_mode"),
                        ("dynamicRange", "dynamic_range"),
                    )
                    if (value := identifier(data.get(field))) is not None
                }
                self.main.replace_root(sample, started)
            elif time.monotonic() >= self._next_settings:
                await self._sample_settings(generation)
                if not self._current(generation):
                    return {}
        except AgentError as err:
            if not self._current(generation):
                return {}
            self._version = 0
            self.invalidate()
            self.main.replace_root({})
            raise UpdateFailed(str(err)) from err
        self._add_net_rates(data)
        return data

    def _add_net_rates(self, data: dict[str, Any]) -> None:
        """Turn the agent's byte counters into average rates since the last poll."""
        counters = data.get("net_bytes")
        if not (isinstance(counters, list) and len(counters) == 2):
            return
        rx, tx = counters
        now = time.monotonic()
        prev, self._net_prev = self._net_prev, (now, rx, tx)
        if prev is None or now <= prev[0] or rx < prev[1] or tx < prev[2]:
            return  # first poll, or counters reset (TV rebooted)
        secs = now - prev[0]
        data["net_rx_bps"] = (rx - prev[1]) / secs
        data["net_tx_bps"] = (tx - prev[2]) / secs

    async def async_run(self, command: str) -> dict[str, Any]:
        """Run another agent command (free-memory, ...)."""
        return await self.agent.async_run(command)
