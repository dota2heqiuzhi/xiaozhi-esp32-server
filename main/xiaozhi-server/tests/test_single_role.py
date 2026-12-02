import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from config import config_loader
from core.handle.textHandle import handleTextMessage
from core.providers.tools.base import ToolDefinition, ToolType
from core.providers.tools.unified_tool_manager import ToolManager
from plugins_func.register import Action


class SingleRoleTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_role_switch_does_not_change_prompt_or_start_tts(self):
        dialogue = ["已经聊过的内容"]
        conn = SimpleNamespace(
            logger=Mock(),
            prompt="你是小智",
            change_system_prompt=Mock(),
            dialogue=SimpleNamespace(dialogue=dialogue.copy()),
            tts=Mock(),
            websocket=SimpleNamespace(send=AsyncMock()),
        )

        await handleTextMessage(conn, '{"type":"role_switch"}')

        self.assertEqual(conn.prompt, "你是小智")
        self.assertEqual(conn.dialogue.dialogue, dialogue)
        conn.change_system_prompt.assert_not_called()
        conn.websocket.send.assert_not_awaited()
        self.assertEqual(conn.tts.mock_calls, [])

    @patch.dict("os.environ", {"XIAOZHI_PROMPT_TEMPLATE": "data/agent-base-prompt.txt"})
    @patch.object(config_loader, "init_service")
    @patch.object(config_loader, "get_server_config", new_callable=AsyncMock)
    async def test_deployment_prompt_path_overrides_manager_path(self, get_server_config, init):
        get_server_config.return_value = {"server": {}, "prompt_template": "manager-prompt.txt"}

        config = await config_loader.get_config_from_api_async({
            "manager-api": {"url": "http://manager.example"},
            "prompt_template": "default-prompt.txt",
            "character_lookup": {"only_model_tool": True},
        })

        self.assertEqual(config["prompt_template"], "data/agent-base-prompt.txt")
        self.assertEqual(config["character_lookup"], {"only_model_tool": True})

    async def test_household_tool_visibility_and_execution_after_mcp_registration(self):
        server_names = ["get_lunar", "lookup_stroke", "handle_exit_intent"]
        device_names = ["self_get_device_status", "self_audio_speaker_set_volume",
                        "self_screen_set_brightness", "self_screen_set_theme"]
        for restricted in (True, False):
            with self.subTest(restricted=restricted):
                conn = SimpleNamespace(config={"character_lookup": {"only_model_tool": restricted}})
                manager = ToolManager(conn)
                for kind, names in ((ToolType.SERVER_PLUGIN, server_names), (ToolType.DEVICE_MCP, device_names)):
                    executor = Mock()
                    executor.get_tools.return_value = {
                        name: ToolDefinition(name, {"function": {"name": name}}, kind) for name in names
                    }
                    executor.execute = AsyncMock()
                    manager.register_executor(kind, executor)
                    manager.get_function_descriptions()
                manager.refresh_tools()
                expected = ["lookup_stroke"] if restricted else server_names + device_names
                self.assertEqual(manager.get_supported_tool_names(), expected)
                self.assertEqual([item["function"]["name"] for item in manager.get_function_descriptions()], expected)
                result = await manager.execute_tool("self_audio_speaker_set_volume", {"volume": 40})
                if restricted:
                    self.assertIs(result.action, Action.NOTFOUND)
                    executor.execute.assert_not_awaited()
                else:
                    executor.execute.assert_awaited_once()
