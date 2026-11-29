"""Boot HA with a config entry, isolated storage, and simulated TV transports."""

import json
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType
from unittest.mock import AsyncMock, Mock, patch

from aiowebostv import WebOsTvInfo, WebOsTvState
from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant


class EntryLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_existing_entry_publishes_real_states_and_unloads(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "custom_components").symlink_to(repo / "custom_components")
            hass = HomeAssistant(tmp)
            loader.async_setup(hass)
            hass.config.skip_pip = True
            try:
                await bootstrap.async_from_config_dict(
                    {
                        "frontend": {},
                        "http": {
                            "server_host": "127.0.0.1",
                        },
                    },
                    hass,
                )
                # Exercise the same handler lookup as Settings -> Add integration.
                flow = await hass.config_entries.flow.async_init(
                    "webos_plus", context={"source": "user"}
                )
                self.assertEqual(flow["type"], "form")
                self.assertEqual(flow["step_id"], "user")
                hass.config_entries.flow.async_abort(flow["flow_id"])
                entry = ConfigEntry(
                    domain="webos_plus",
                    title="Fixture TV",
                    source="user",
                    unique_id="fixture",
                    version=1,
                    minor_version=1,
                    discovery_keys=MappingProxyType({}),
                    subentries_data=[],
                    options={"root_agent": True},
                    data={
                        "host": "localhost",
                        "client_secret": "test",
                        "agent_private_key": "unused",
                        "agent_host_key": "unused",
                    },
                )
                client = Mock(
                    tv_info=WebOsTvInfo(),
                    tv_state=WebOsTvState(is_on=True, current_app_id="live"),
                    client_key="test",
                )
                client.is_connected.return_value = True
                client.request = AsyncMock(return_value={})
                client.register_state_update_callback = AsyncMock()
                client.disconnect = AsyncMock()
                ssh = AsyncMock()

                def load(name):
                    return json.loads((repo / "tests" / "fixtures" / f"{name}.json").read_text())

                replies = {
                    "stats": {"version": 3},
                    "telemetry": {"version": 3},
                    "picture": load("sdr"),
                    "sound": load("sound"),
                }
                ssh.async_run.side_effect = lambda cmd: replies.get(cmd, {})
                with (
                    patch("custom_components.webos_plus.WebOsClient", return_value=client),
                    patch("custom_components.webos_plus.TvAgent", return_value=ssh),
                ):
                    await hass.config_entries.async_add(entry)
                    await hass.async_block_till_done()
                    self.assertIs(entry.state, ConfigEntryState.LOADED)
                    self.assertEqual(
                        hass.states.get("select.fixture_tv_sound_mode").state, "standard"
                    )
                    for name, mode, light in (("sdr", "eco", 80), ("hdr", "hdrGame", 100)):
                        replies["picture"] = load(name)
                        entry.runtime_data.agent._next_settings = 0
                        await entry.runtime_data.agent.async_refresh()
                        self.assertEqual(
                            hass.states.get("select.fixture_tv_picture_mode").state, mode
                        )
                        self.assertEqual(
                            float(hass.states.get("number.fixture_tv_backlight").state), light
                        )
                    self.assertTrue(await hass.config_entries.async_unload(entry.entry_id))
                    ssh.async_close.assert_awaited_once()
            finally:
                await hass.async_stop(force=True)
