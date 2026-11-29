"""Run the BusyBox-compatible dispatcher with a recording stand-in for luna-send."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from custom_components.webos_plus.settings import KEYS


class AgentScript(unittest.TestCase):
    def test_fixed_grouped_queries(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "agent"
            # Production deliberately fixes PATH. Change only the test copy's
            # search path so the real TV-side shell code calls the stand-in.
            source = (repo / "tv" / "agent.sh").read_text()
            script.write_text(source.replace("PATH=/bin:", f"PATH={tmp}:/bin:"))
            mock = Path(tmp) / "luna-send"
            mock.write_text('#!/bin/sh\nprintf "%s\\n" "$3" "$4" >> "$TRACE"\ncat "$FIXTURE"\n')
            mock.chmod(0o755)
            trace = Path(tmp) / "queries"
            cases = {
                "picture": ("picture", KEYS["picture"]),
                "sound": ("sound", KEYS["sound"]),
                "picture-basic": (
                    "picture",
                    {"pictureMode", "backlight", "brightness", "contrast", "color", "energySaving"},
                ),
                "sound-basic": ("sound", {"soundMode"}),
                "picture-modes": ("picture", {"pictureMode"}),
            }
            for command, (category, keys) in cases.items():
                with self.subTest(command=command):
                    trace.write_text("")
                    fixture = (
                        repo
                        / "tests"
                        / "fixtures"
                        / ("sdr.json" if category == "picture" else "sound.json")
                    )
                    result = subprocess.run(
                        ["sh", script],
                        env={
                            **os.environ,
                            "SSH_ORIGINAL_COMMAND": command,
                            "TRACE": str(trace),
                            "FIXTURE": str(fixture),
                        },
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=8,
                    )
                    uri, payload = trace.read_text().splitlines()
                    method = (
                        "getSystemSettingDesc"
                        if command == "picture-modes"
                        else "getSystemSettings"
                    )
                    self.assertEqual(uri, f"luna://com.webos.settingsservice/{method}")
                    args = json.loads(payload)
                    self.assertEqual(set(args), {"category", "keys"})
                    self.assertEqual(args["category"], category)
                    self.assertEqual(set(args["keys"]), keys)
                    self.assertEqual(json.loads(result.stdout), json.loads(fixture.read_text()))
