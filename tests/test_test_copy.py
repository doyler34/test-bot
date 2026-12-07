import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panel.config import PanelConfig, ServerConfig, load_config
from panel.db import PanelDB
from panel.rcon import RconError
from panel.servers import BY_PERSON, ServerManager


class TestCopyTests(unittest.IsolatedAsyncioTestCase):
    def manager(self, test_copy):
        config = PanelConfig(database=":memory:", discord_webhook="https://discord.com/api/webhooks/1/x",
                             test_copy=test_copy, servers=[ServerConfig("one", "One", rcon_port=1, rcon_password="pw")])
        manager = ServerManager(config, PanelDB(":memory:"))
        state = manager.states["one"]
        state.online, state.client = True, mock.Mock(command=mock.AsyncMock(return_value="ok"))
        return manager, state.client

    async def test_the_test_copy_only_kicks_and_bans_when_a_person_presses(self):
        manager, client = self.manager(True)
        self.assertEqual(await manager.command("one", "#players"), "ok")
        with self.assertRaisesRegex(RconError, "test copy"):
            await manager.kick("one", "4")
        with self.assertRaisesRegex(RconError, "test copy"):
            await manager.command("one", "#ban create x 0 y")
        client.command.assert_awaited_once_with("#players")
        pressed = BY_PERSON.set(True)
        try:
            await manager.kick("one", "4")
        finally:
            BY_PERSON.reset(pressed)
        client.command.assert_awaited_with("#kick 4")
        self.assertFalse(manager.alerts.enabled)

    async def test_a_server_added_during_a_button_press_still_watches_as_the_panel(self):
        manager, _ = self.manager(True)
        seen = []
        async def run(state):
            seen.append(BY_PERSON.get())
        manager._run = run
        pressed = BY_PERSON.set(True)
        try:
            manager.add_server(ServerConfig("two", "Two", rcon_port=2, rcon_password="pw"))
        finally:
            BY_PERSON.reset(pressed)
        await asyncio.gather(*manager._state_tasks["two"])
        self.assertEqual(seen, [False])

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
