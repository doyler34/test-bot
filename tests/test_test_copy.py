import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panel.config import PanelConfig, ServerConfig, load_config
from panel.db import PanelDB
from panel.rcon import RconError
from panel.servers import ServerManager


class TestCopyTests(unittest.IsolatedAsyncioTestCase):
    def manager(self, test_copy):
        config = PanelConfig(database=":memory:", discord_webhook="https://discord.com/api/webhooks/1/x",
                             test_copy=test_copy, servers=[ServerConfig("one", "One", rcon_port=1, rcon_password="pw")])
        manager = ServerManager(config, PanelDB(":memory:"))
        state = manager.states["one"]
        state.online, state.client = True, mock.Mock(command=mock.AsyncMock(return_value="ok"))
        return manager, state.client

    async def test_the_test_copy_reads_players_but_sends_nothing_else(self):
        manager, client = self.manager(True)
        self.assertEqual(await manager.command("one", "#players"), "ok")
        with self.assertRaisesRegex(RconError, "test copy"):
            await manager.kick("one", "4")
        with self.assertRaisesRegex(RconError, "test copy"):
            await manager.command("one", "#ban create x 0 y")
        client.command.assert_awaited_once_with("#players")
        self.assertFalse(manager.alerts.enabled)

    async def test_the_real_panel_still_sends(self):
        manager, client = self.manager(False)
        await manager.kick("one", "4")
        client.command.assert_awaited_once_with("#kick 4")
        self.assertTrue(manager.alerts.enabled)

    def test_it_is_read_from_the_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel.json"
            path.write_text(json.dumps({"test_copy": True}))
            self.assertTrue(load_config(path).test_copy)
            path.write_text("{}")
            self.assertFalse(load_config(path).test_copy)


if __name__ == "__main__":
    unittest.main()
