"""Exercise the production asyncssh client over a local, key-only test server."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import asyncssh

from custom_components.webos_plus.agent import AgentError, AgentReplyError, TvAgent, generate_key


class LoopbackSSH(unittest.IsolatedAsyncioTestCase):
    async def test_pinning_reuse_multiline_json_and_agent_absence(self):
        user_key = generate_key()
        public = asyncssh.import_private_key(user_key).convert_to_public()
        host_key = asyncssh.generate_private_key("ssh-ed25519")
        connections = []

        class KeyOnly(asyncssh.SSHServer):
            def connection_made(self, conn):
                connections.append(conn)

            def public_key_auth_supported(self):
                return True

            def validate_public_key(self, username, key):
                return username == "root" and key == public

        raw = (Path(__file__).parent / "fixtures" / "hdr.json").read_text()

        async def reply(proc):
            if proc.command == "picture":
                proc.stdout.write(raw)
                proc.exit(0)
            else:
                proc.stderr.write("fixture missing agent")
                proc.exit(127)

        server = await asyncssh.create_server(
            KeyOnly, "127.0.0.1", 0, server_host_keys=[host_key], process_factory=reply
        )
        self.addCleanup(server.close)
        connect = asyncssh.connect

        def on_test_port(host, **kwargs):
            return connect(host, port=server.get_port(), **kwargs)

        def client(key):
            return TvAgent("127.0.0.1", user_key, key.export_public_key().decode().strip())

        with patch("custom_components.webos_plus.agent.asyncssh.connect", side_effect=on_test_port):
            agent = client(host_key)
            try:
                a, b = await asyncio.gather(agent.async_run("picture"), agent.async_run("picture"))
                self.assertEqual(a, json.loads(raw))
                self.assertEqual(a, b)
                self.assertEqual(len(connections), 1)
                with self.assertRaises(AgentReplyError):
                    await agent.async_run("stats")
            finally:
                await agent.async_close()
            wrong = client(asyncssh.generate_private_key("ssh-ed25519"))
            try:
                with self.assertRaises(AgentError):
                    await wrong.async_run("picture")
            finally:
                await wrong.async_close()
        server.close()
        await server.wait_closed()
