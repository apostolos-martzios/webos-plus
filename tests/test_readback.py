"""Coordinator, entity and transport regression tests with recorded C9 responses."""

import asyncio
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import asyncssh
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.webos_plus.agent import (
    MAX_REPLY,
    AgentError,
    AgentReplyError,
    TvAgent,
    generate_key,
)
from custom_components.webos_plus.coordinator import WebOsPlusAgentCoordinator, WebOsPlusCoordinator
from custom_components.webos_plus.number import NUMBERS, PictureNumber
from custom_components.webos_plus.select import SETTING_SELECTS, PictureModeSelect, SettingSelect
from custom_components.webos_plus.settings import parse_settings

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


class Parsing(unittest.TestCase):
    def test_mixed_numbers_and_bad_fields(self):
        for bad in (None, "no", " ", [], {}, True, -1, 101, 1.1, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                reply = fixture("hdr")
                reply["settings"].update(brightness=bad, color=None)
                parsed = parse_settings("picture", reply)
                self.assertNotIn("brightness", parsed)
                self.assertNotIn("color", parsed)
                self.assertEqual(parsed["contrast"], 100)
                self.assertEqual(parsed["backlight"], 100)
                self.assertEqual(parsed["hdrDynamicToneMapping"], "HGIG")

    def test_invalid_envelope(self):
        for data in (
            [],
            None,
            {},
            {"settings": []},
            fixture("sound"),
            fixture("sdr") | {"returnValue": False},
        ):
            self.assertEqual(parse_settings("picture", data), {})


class AgentProtocol(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        hostkey = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode().strip()
        self.agent = TvAgent("localhost", generate_key(), hostkey)

    async def asyncTearDown(self):
        await self.agent.async_close()

    async def test_transport_and_timeout(self):
        for error, attempts in ((OSError(), 2), (TimeoutError(), 1)):
            connect = AsyncMock(side_effect=error)
            with patch.object(self.agent, "_async_connect", connect), self.assertRaises(AgentError):
                await self.agent.async_run("stats")
            self.assertEqual(connect.await_count, attempts)

    async def test_command_timeout_closes_channel_and_connection(self):
        conn = MagicMock()
        conn.wait_closed = AsyncMock()
        with (
            patch.object(self.agent, "_async_connect", AsyncMock(return_value=conn)),
            patch.object(self.agent, "_read_reply", AsyncMock(side_effect=TimeoutError())),
            self.assertRaises(AgentError),
        ):
            await self.agent.async_run("picture")
        conn.close.assert_called_once()
        self.assertIsNone(self.agent._conn)

    async def test_bad_replies_do_not_echo_remote_output(self):
        secret = b"sensitive-sentinel"
        for raw, status in (
            (secret, 0),
            (b"[" + secret + b"]", 0),
            (b"x" * (MAX_REPLY + 1), 0),
            (b"{}", 127),
            (b'{"error":"sensitive-sentinel"}', 0),
        ):
            proc = AsyncMock()
            proc.close = Mock()
            proc.exit_status = status
            proc.stdout.read.side_effect = [raw, b""]
            conn = MagicMock()
            conn.create_process = AsyncMock(return_value=proc)
            with (
                self.assertNoLogs("custom_components.webos_plus", level="DEBUG"),
                self.assertRaises(AgentReplyError) as caught,
            ):
                await self.agent._read_reply(conn, "picture")
            self.assertNotIn(secret.decode(), str(caught.exception))

    async def test_forced_command_exact_match(self):
        script = Path(__file__).resolve().parents[1] / "tv/agent.sh"
        for command in ("picture unexpected", "picture;false", "sound $extra", "unknown", ""):
            with self.assertRaises(AgentError):
                await self.agent.async_run(command)
            result = await asyncio.to_thread(
                subprocess.run,
                ["sh", script],
                env={"SSH_ORIGINAL_COMMAND": command},
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout), {"error": "unknown command"})


class Synchronization(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.hass = HomeAssistant(temp.name)
        self.entry = Mock(
            title="Test TV",
            unique_id="test",
            data={"host": "localhost"},
            pref_disable_polling=False,
        )
        self.tasks = []

        def create_task(hass, coro, name):
            task = asyncio.create_task(coro, name=name)
            self.tasks.append(task)
            return task

        self.entry.async_create_background_task.side_effect = create_task
        self.client = Mock()
        self.client.is_connected.return_value = True
        self.client.tv_state.is_on = True
        self.client.tv_state.current_app_id = "live"
        self.client.tv_info.system = {}
        self.client.request = AsyncMock(return_value={})
        self.client.subscribe = AsyncMock()
        self.main = self.entry.runtime_data = WebOsPlusCoordinator(
            self.hass, self.entry, self.client
        )
        await self.main.async_handle_update(self.client.tv_state)
        self.replies = {
            "stats": {"version": 3},
            "telemetry": {"version": 3},
            "picture": fixture("sdr"),
            "sound": fixture("sound"),
        }
        self.ssh = AsyncMock()
        self.ssh.async_run.side_effect = lambda cmd: self.replies.get(cmd, {})
        self.poll = self.main.agent = WebOsPlusAgentCoordinator(
            self.hass, self.entry, self.main, self.ssh
        )
        self.light = PictureNumber(self.entry, NUMBERS[0])
        self.mode = PictureModeSelect(self.entry)

    async def asyncTearDown(self):
        await asyncio.gather(*self.tasks)
        await self.main.async_shutdown()
        await self.poll.async_shutdown()

    async def sample(self):
        self.poll._next_settings = 0
        await self.poll.async_refresh()

    async def test_remote_and_context_changes_reach_existing_entities(self):
        for name, mode, light, source, mapping in [
            ("sdr", "eco", 80, "dtv", "on"),
            ("hdr", "hdrGame", 100, "hdmi3", "HGIG"),
            ("sdr", "eco", 80, "dtv", "on"),
        ]:
            self.replies["picture"] = fixture(name)
            await self.sample()
            self.assertEqual(self.mode.current_option, mode)
            self.assertEqual(self.light.native_value, light)
            self.assertEqual(self.light.unique_id, "test_backlight")
            self.assertEqual(self.main.root_settings["input"], source)
            self.assertEqual(self.main.root_settings["hdrDynamicToneMapping"], mapping)
            self.assertEqual("truMotionBlur" in self.main.settings, name == "sdr")
            self.assertEqual(
                SettingSelect(self.entry, SETTING_SELECTS[0]).current_option, "standard"
            )
            self.assertEqual(SettingSelect(self.entry, SETTING_SELECTS[1]).current_option, "auto")

    async def test_empty_ssap_cannot_erase_root(self):
        await self.main._async_subscribe_settings()
        pushed = self.client.subscribe.await_args.args[0]
        await self.sample()
        for reply in (
            {},
            {"settings": {"backlight": None}},
            {"returnValue": False, "settings": {"backlight": 0}},
        ):
            await pushed(reply)
            self.assertEqual(self.light.native_value, 80)
        await pushed({"settings": {"backlight": 73}})
        self.assertEqual(self.light.native_value, 73)
        await self.sample()
        self.assertEqual(self.light.native_value, 80)

    async def test_selects_keep_requested_value_until_settled_read(self):
        await self.sample()
        sound, energy = (SettingSelect(self.entry, d) for d in SETTING_SELECTS)
        self.client.request.return_value = {"alertId": "test"}
        snapshot = self.main.root_settings.copy()
        before_write = time.monotonic()
        await sound.async_select_option("music")
        await energy.async_select_option("off")
        self.main.replace_root(snapshot, before_write)
        self.main._apply_standard("picture", fixture("sdr"), time.monotonic(), full=False)
        self.assertEqual((sound.current_option, energy.current_option), ("music", "off"))
        # The TV applied sound but refused energy saving. Both actual values win.
        self.main.replace_root(snapshot | {"soundMode": "music"}, time.monotonic() + 2)
        self.assertEqual((sound.current_option, energy.current_option), ("music", "auto"))
        await energy.async_select_option("off")
        self.main.replace_root({})
        self.assertFalse(self.main._pending_selects)

    async def test_basic_category_fallback_independent_of_sound(self):
        self.replies["picture"] = {"returnValue": False}
        self.replies["picture-basic"] = fixture("sdr")
        await self.sample()
        self.assertEqual(self.light.native_value, 80)
        self.replies["picture-basic"] = {}
        await self.sample()
        self.assertIsNone(self.light.native_value)
        self.assertEqual(self.main.settings["soundMode"], "standard")

    async def test_legacy_missing_and_recovered_agent(self):
        self.replies["stats"] = {"version": 2, "picture_mode": "eco", "dynamic_range": "sdr"}
        await self.sample()
        self.assertEqual(self.mode.current_option, "eco")
        self.assertEqual(self.ssh.async_run.await_count, 1)
        self.ssh.async_run.side_effect = AgentError("unreachable")
        with self.assertLogs("custom_components.webos_plus", "ERROR"):
            await self.sample()
        self.assertFalse(self.poll.last_update_success)
        self.assertIsNone(self.mode.current_option)
        self.replies["stats"] = {"version": 3}
        self.ssh.async_run.side_effect = lambda cmd: self.replies.get(cmd, {})
        await self.sample()
        self.assertEqual(self.light.native_value, 80)

    async def test_non_root_subscription_and_grouped_sound_read(self):
        self.main.agent = None
        self.client.request.return_value = fixture("sound")
        await self.main._async_subscribe_settings()
        self.client.subscribe.assert_awaited_once()
        pushed = self.client.subscribe.await_args.args[0]
        await pushed(fixture("sdr"))
        self.assertEqual(self.main.settings["brightness"], 50)
        self.assertEqual(self.main.settings["soundMode"], "standard")
        self.ssh.async_run.assert_not_called()

    async def test_off_during_poll_and_wake(self):
        started, resume = asyncio.Event(), asyncio.Event()

        async def respond(command):
            if command == "picture":
                started.set()
                await resume.wait()
            return self.replies.get(command, {})

        self.ssh.async_run.side_effect = respond
        poll = asyncio.create_task(self.sample())
        await started.wait()
        self.client.tv_state.is_on = False
        await self.main.async_handle_update(self.client.tv_state)
        resume.set()
        await poll
        self.assertFalse(self.light.available)
        self.assertEqual(self.main.settings, {})
        self.ssh.async_run.reset_mock()
        await self.sample()
        self.ssh.async_run.assert_not_called()
        self.client.tv_state.is_on = True
        await self.main.async_handle_update(self.client.tv_state)
        await asyncio.gather(*self.tasks)
        self.assertEqual(self.light.native_value, 80)
        self.assertTrue(self.light.available)

    async def test_simultaneous_refreshes_share_one_settings_sample(self):
        await asyncio.gather(self.poll.async_refresh(), self.poll.async_refresh())
        commands = [c.args[0] for c in self.ssh.async_run.await_args_list]
        self.assertEqual(commands.count("picture"), 1)
        self.assertEqual(commands.count("sound"), 1)

    async def test_slider_write_settles_and_reads_actual_value(self):
        self.client.request.return_value = {"alertId": "test"}
        await self.sample()
        for value in (81, 82, 83):
            await self.light.async_set_native_value(value)
        self.assertEqual(self.light.native_value, 80)
        self.assertEqual(self.client.request.await_count, 6)
        self.replies["picture"]["settings"]["backlight"] = "82"
        await asyncio.sleep(1.6)
        await asyncio.gather(*self.tasks)
        self.assertEqual(self.light.native_value, 82)
        self.assertEqual(sum(c.args == ("picture",) for c in self.ssh.async_run.await_args_list), 2)

    async def test_reject_invalid_writes_before_io(self):
        for category, key, value in (
            ("picture", "other", 1),
            ("shell", "backlight", 50),
            ("sound", "soundMode", "standard;echo"),
            ("picture", "color", 101),
            ("picture", "color", 1.5),
            ("picture", "color", True),
        ):
            with self.assertRaises(HomeAssistantError):
                await self.main.async_set_setting(category, key, value)
        self.client.request.assert_not_called()

    async def test_mode_discovery_and_context_guard_at_write_time(self):
        items = [
            {"value": mode, "visible": True, "active": True}
            for mode in ("eco", "cinema", "hdrEffect", "hdrGame", "hdrCinema")
        ]
        items += [
            {"value": "vivid", "active": False, "visible": True},
            {"value": "normal", "active": True, "visible": False},
        ]
        self.replies["picture-modes"] = {
            "returnValue": True,
            "results": [
                {
                    "key": "pictureMode",
                    "category": "picture",
                    "vtype": "ArrayExt",
                    "values": {"arrayExt": items},
                }
            ],
        }
        await self.sample()
        self.assertEqual(self.mode.options, ["eco", "cinema", "hdrEffect"])
        self.replies["picture"] = fixture("hdr")
        with self.assertRaises(HomeAssistantError):
            await self.mode.async_select_option("cinema")
        self.client.request.assert_not_called()
        await asyncio.gather(*self.tasks)
        self.assertEqual(self.mode.options, ["hdrGame", "hdrCinema"])
        self.client.request.return_value = {"alertId": "test"}
        before_write = time.monotonic()
        await self.mode.async_select_option("hdrCinema")
        self.assertEqual(self.mode.current_option, "hdrCinema")
        snapshot = self.main.root_settings.copy()
        self.assertEqual(snapshot["pictureMode"], "hdrGame")
        self.main.replace_root(snapshot, before_write)
        self.assertEqual(self.mode.current_option, "hdrCinema")
        # A post-settle read can report that the TV kept the previous mode.
        self.main.replace_root(snapshot, time.monotonic() + 2)
        self.assertEqual(self.mode.current_option, "hdrGame")
        await self.mode.async_select_option("hdrCinema")
        self.main.replace_root(snapshot | {"pictureMode": "hdrCinema"}, time.monotonic() + 2)
        self.assertEqual(self.mode.current_option, "hdrCinema")
        self.assertNotIn("pictureMode", self.main._pending_selects)
        self.replies["picture"]["settings"]["pictureMode"] = "hdrCinema"
        await self.mode.async_select_option("hdrGame")
        self.assertEqual(self.mode.current_option, "hdrGame")
        self.replies["picture"] = fixture("sdr")
        await self.sample()
        self.assertEqual(self.mode.current_option, "eco")
        self.assertIn("eco", self.mode.options)
        self.assertNotIn("hdrGame", self.mode.options)

    async def test_unexpected_mode_and_diagnostics(self):
        from custom_components.webos_plus.binary_sensor import AllmSensor
        from custom_components.webos_plus.sensor import SettingsSensor

        hdr = SettingsSensor(self.entry, "hdr_type", "dynamicRange")
        tone = SettingsSensor(self.entry, "hdr_dynamic_tone_mapping", "hdrDynamicToneMapping")
        allm = AllmSensor(self.entry, "allm")
        await self.sample()
        self.assertEqual(hdr.native_value, "sdr")
        self.assertIsNone(allm.is_on)
        self.replies["picture"] = fixture("hdr")
        await self.sample()
        self.assertEqual(hdr.native_value, "hdr")
        self.assertEqual(tone.native_value, "HGIG")
        self.assertIs(allm.is_on, True)
        self.replies["picture"]["dimension"]["dynamicRange"] = "newRange"
        self.replies["picture"]["settings"]["pictureMode"] = "unexpectedMode"
        await self.sample()
        self.assertEqual(self.mode.options, ["unexpectedMode"])
        self.assertEqual(self.mode.current_option, "unexpectedMode")
        self.assertIsNone(hdr.native_value)
        self.assertIsNone(allm.is_on)

    async def test_push_received_during_grouped_read_wins(self):
        await self.main._async_subscribe_settings()
        push = self.client.subscribe.await_args.args[0]

        async def during_read(command):
            if command == "sound":
                await push({"settings": {"backlight": 77}})
            return self.replies.get(command, {})

        self.ssh.async_run.side_effect = during_read
        await self.sample()
        self.assertEqual(self.light.native_value, 77)


class Descriptions(unittest.TestCase):
    def test_synthetic_descriptors_and_other_model_evidence(self):
        from custom_components.webos_plus.settings import described_modes, hdr_type, picture_choices

        row = {
            "key": "pictureMode",
            "vtype": "Array",
            "values": {"array": ["dolbyHdrCinema", "eco", "dolbyHdrGame", "bad;id"]},
        }
        reply = {"returnValue": True, "results": [row]}
        choices = described_modes(reply)
        self.assertNotIn("bad;id", choices)
        sample = {"pictureMode": "dolbyHdrGame", "dynamicRange": "dolbyHdr"}
        self.assertEqual(picture_choices(sample, choices), ["dolbyHdrCinema", "dolbyHdrGame"])
        self.assertEqual(hdr_type(sample), "dolby_vision")
        self.assertIsNone(hdr_type(sample | {"dynamicRange": "unverified"}))
        for invalid in (
            row | {"ui": {"active": False}},
            row | {"key": "other"},
            row | {"values": []},
            row | {"category": "sound"},
            {"key": None},
        ):
            self.assertEqual(described_modes(reply | {"results": [invalid]}), [])
        self.assertEqual(described_modes(reply | {"returnValue": False}), [])
        self.assertEqual(picture_choices(sample, []), ["dolbyHdrGame"])
