import asyncio
import json
from queue import Queue
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core.connection import ConnectionHandler
from core.handle import intentHandler, receiveAudioHandle
from core.providers.tts.dto.dto import ContentType
from core.utils.dialogue import Dialogue, Message
from core.utils.stroke_query import StrokeClarification
from plugins_func.functions import lookup_stroke
from plugins_func.functions.lookup_stroke import StrokeLookupTurn, lookup_stroke_function_desc
from plugins_func.register import Action, ActionResponse


class StrokeLLMRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn = ConnectionHandler.__new__(ConnectionHandler)
        self.conn.config = {}
        self.conn.logger = Mock()
        self.conn.need_bind = False
        self.conn.max_output_size = 0
        self.conn.client_is_speaking = False
        self.conn.cmd_exit = []
        self.conn.intent_type = "function_call"
        self.conn.executor = Mock()
        self.conn.loop = asyncio.get_running_loop()
        self.conn.session_id = "test-session"
        self.conn.dialogue = Dialogue()
        self.conn.memory = None
        self.conn.pending_stroke_clarification = None
        self.conn.tool_call_stats = {"last_call_turn": -1, "consecutive_no_call": 0}
        self.conn.tts = SimpleNamespace(tts_text_queue=Queue(), tts_one_sentence=Mock())
        self.conn.func_handler = SimpleNamespace(
            has_tool=lambda name: name == "lookup_stroke",
            get_functions=lambda: [lookup_stroke_function_desc],
            handle_llm_function_call=AsyncMock(),
        )
        self.conn.llm = Mock()
        self.enterContext(patch.object(intentHandler, "checkWakeupWords", return_value=False))
        self.subtitle = self.enterContext(patch.object(receiveAudioHandle, "send_stt_message"))

    async def queue_turn(self, transcript, *, subtitle=None):
        await receiveAudioHandle.startToChat(self.conn, transcript, spoken=True)
        self.subtitle.assert_awaited_once_with(self.conn, transcript, display_override=subtitle)
        self.conn.executor.submit.assert_called_once()
        scheduled = self.conn.executor.submit.call_args
        self.assertEqual(scheduled.args[:2], (self.conn.chat, transcript))
        self.assertTrue(scheduled.kwargs["spoken"])
        self.conn.llm.response_with_functions.assert_not_called()
        return scheduled

    async def test_clear_stroke_request_uses_one_model_call_and_one_tool_reply(self):
        transcript = "洗衣机的机子怎么写？"
        arguments = {"character": "机", "context_phrase": "洗衣机", "script": "traditional"}
        encoded_arguments = json.dumps(arguments, ensure_ascii=False)
        split_at = len(encoded_arguments) // 2
        self.conn.llm.response_with_functions.return_value = [
            (None, [SimpleNamespace(
                index=0, id="call-1", function=SimpleNamespace(
                    name="lookup_stroke", arguments=encoded_arguments[:split_at],
                ),
            )]),
            (None, [SimpleNamespace(
                index=0, id=None, function=SimpleNamespace(
                    name=None, arguments=encoded_arguments[split_at:],
                ),
            ), SimpleNamespace(
                index=1, id="call-2", function=SimpleNamespace(
                    name="lookup_stroke", arguments='{"character":"子"}',
                ),
            )]),
        ]
        reply = "这是洗衣機的機字。"
        self.conn.func_handler.handle_llm_function_call.return_value = ActionResponse(
            Action.RESPONSE, response=reply,
        )

        scheduled = await self.queue_turn(transcript, subtitle="查询中...")
        await asyncio.to_thread(*scheduled.args, **scheduled.kwargs)

        self.conn.llm.response_with_functions.assert_called_once()
        self.conn.llm.response.assert_not_called()
        dialogue = self.conn.llm.response_with_functions.call_args.args[1]
        self.assertEqual(dialogue[-1], {"role": "user", "content": transcript})
        self.conn.func_handler.handle_llm_function_call.assert_awaited_once()
        call = self.conn.func_handler.handle_llm_function_call.await_args.args[1]
        self.assertEqual(call["name"], "lookup_stroke")
        self.assertEqual(json.loads(call["arguments"]), arguments)
        turn = self.conn.func_handler.handle_llm_function_call.await_args.kwargs["stroke_turn"]
        self.assertIsInstance(turn, StrokeLookupTurn)
        self.assertEqual(turn.text, transcript)
        self.assertEqual(turn.sentence_id, self.conn.sentence_id)
        self.conn.tts.tts_one_sentence.assert_called_once()
        self.assertEqual(self.conn.tts.tts_one_sentence.call_args.kwargs["content_detail"], reply)
        self.assertEqual(self.conn.tts.tts_one_sentence.call_args.kwargs["sentence_id"], turn.sentence_id)

    async def test_ordinary_conversation_uses_the_same_model_without_a_tool(self):
        transcript = "我今天在学校很开心。"
        reply = "学校里有什么开心的事呀？"
        self.conn.llm.response_with_functions.return_value = [(reply, None)]
        self.enterContext(patch("core.connection.textUtils.get_emotion", new_callable=AsyncMock))

        scheduled = await self.queue_turn(transcript)
        await asyncio.to_thread(*scheduled.args, **scheduled.kwargs)

        self.conn.llm.response_with_functions.assert_called_once()
        self.conn.llm.response.assert_not_called()
        self.conn.func_handler.handle_llm_function_call.assert_not_awaited()
        self.assertTrue(any(
            message.content_type == ContentType.TEXT and message.content_detail == reply
            for message in self.conn.tts.tts_text_queue.queue
        ))

    async def test_garbled_voice_lookup_speaks_one_retry_without_another_model_call(self):
        transcript = "弗劳尔获者霍是怎么写？"
        arguments = {"character": "", "context_phrase": "弗劳尔获者霍", "evidence": transcript}
        self.conn.llm.response_with_functions.return_value = [(None, [SimpleNamespace(
            index=0, id="garbled-request", function=SimpleNamespace(
                name="lookup_stroke", arguments=json.dumps(arguments, ensure_ascii=False),
            ),
        )])]
        self.enterContext(patch.object(lookup_stroke, "send_display_message", new_callable=AsyncMock))
        preview = self.enterContext(patch.object(lookup_stroke, "_preview_image", new_callable=AsyncMock))
        self.conn.mcp_client = object()

        async def handle(conn, call, *, stroke_turn):
            return await lookup_stroke.lookup_stroke(conn, turn=stroke_turn, **json.loads(call["arguments"]))

        self.conn.func_handler.handle_llm_function_call.side_effect = handle
        await asyncio.to_thread(self.conn.chat, transcript, spoken=True)

        self.conn.llm.response_with_functions.assert_called_once()
        self.conn.llm.response.assert_not_called()
        self.conn.func_handler.handle_llm_function_call.assert_awaited_once()
        self.conn.tts.tts_one_sentence.assert_called_once()
        spoken = self.conn.tts.tts_one_sentence.call_args.kwargs["content_detail"]
        self.assertRegex(spoken, r"再说|再讲|再念|重复|重说")
        self.assertEqual(self.conn.dialogue.dialogue[-1].content, spoken)
        preview.assert_not_awaited()

    async def test_family_long_conversation_retains_history_without_general_tool_reminder(self):
        self.conn.config["character_lookup"] = {"only_model_tool": True}
        self.conn.tool_call_stats["last_call_turn"] = 0
        for _ in range(4):
            self.conn.dialogue.put(Message(role="user", content="我们接着讲故事。"))
            self.conn.dialogue.put(Message(role="assistant", content="小兔子走进森林。"))
        self.conn.llm.response_with_functions.return_value = [("小兔子找到了朋友。", None)]
        self.enterContext(patch("core.connection.textUtils.get_emotion", new_callable=AsyncMock))
        await asyncio.to_thread(self.conn.chat, "后来呢？", spoken=True)

        request = self.conn.llm.response_with_functions.call_args
        self.assertEqual(request.kwargs["functions"], [lookup_stroke_function_desc])
        sent = [message["content"] for message in request.args[1]]
        self.assertIn("小兔子走进森林。", sent)
        self.assertIn("后来呢？", sent)
        self.assertNotIn("<tool_calling>", "\n".join(sent))

    async def test_acknowledging_a_displayed_character_only_closes_an_unwanted_followup(self):
        self.enterContext(patch("core.connection.textUtils.get_emotion", new_callable=AsyncMock))
        shown = StrokeClarification("档", "traditional", (), word="档案", proposed_character="档", displayed=True)
        for text, generated, expected in (
            ("对。", "好呀，还想看哪个字？", "好。"),
            ("谢谢。", "还可以再查一个字。", "不客气。"),
            ("对。", "好呀。", "好呀。"),
            ("你猜我今天去了哪里？", "是动物园吗？", "是动物园吗？"),
        ):
            with self.subTest(text=text, generated=generated):
                self.conn.last_displayed_stroke = (monotonic() + 30, shown)
                self.conn.tts.tts_text_queue = Queue()
                self.conn.llm.reset_mock()
                self.conn.llm.response_with_functions.return_value = [(generated, None)]
                await asyncio.to_thread(self.conn.chat, text, spoken=True)
                self.conn.llm.response_with_functions.assert_called_once()
                self.conn.func_handler.handle_llm_function_call.assert_not_awaited()
                spoken = [item.content_detail for item in self.conn.tts.tts_text_queue.queue
                          if item.content_type == ContentType.TEXT]
                self.assertEqual(spoken, [expected])
                self.assertEqual(self.conn.dialogue.dialogue[-1].content, expected)

    async def test_stroke_request_without_a_model_tool_call_asks_for_clarification(self):
        transcript = "小智我忘了档案的档字怎么写了"
        invented_answer = "在档案里就写作当。"
        self.conn.llm.response_with_functions.return_value = [(invented_answer, None)]
        self.enterContext(patch("core.connection.textUtils.get_emotion", new_callable=AsyncMock))
        self.enterContext(patch.object(lookup_stroke, "send_display_message", new_callable=AsyncMock))

        async def clarify(conn, call, *, stroke_turn):
            return await lookup_stroke.lookup_stroke(conn, turn=stroke_turn, **json.loads(call["arguments"]))

        self.conn.func_handler.handle_llm_function_call.side_effect = clarify
        scheduled = await self.queue_turn(transcript, subtitle="查询中...")
        await asyncio.to_thread(*scheduled.args, **scheduled.kwargs)

        self.conn.llm.response_with_functions.assert_called_once()
        self.conn.llm.response.assert_not_called()
        self.conn.func_handler.handle_llm_function_call.assert_awaited_once()
        call = self.conn.func_handler.handle_llm_function_call.await_args.args[1]
        self.assertEqual(call["name"], "lookup_stroke")
        self.assertEqual(json.loads(call["arguments"]), {})
        self.assertFalse(self.conn.func_handler.handle_llm_function_call.await_args.kwargs["stroke_turn"].model_called_tool)
        self.conn.tts.tts_one_sentence.assert_called_once()
        self.assertIn("哪个字", self.conn.tts.tts_one_sentence.call_args.kwargs["content_detail"])
        self.assertFalse(any(
            message.content_type == ContentType.TEXT for message in self.conn.tts.tts_text_queue.queue
        ))
