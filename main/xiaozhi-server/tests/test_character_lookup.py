import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.utils.hk_glyph import display_glyph, display_word, is_han_character, to_simplified
from plugins_func.functions import lookup_stroke as lookup
from plugins_func.register import Action


class HongKongGlyphTest(unittest.TestCase):
    def test_word_decides_between_glyphs(self):
        cases = {
            ("发", "头发"): "髮", ("发", "发现"): "發", ("获", "不劳而获"): "獲", ("获", "收获"): "穫",
            ("面", "面条"): "麵", ("面", "见面"): "面", ("只", "一只"): "隻", ("后", "后面"): "後",
            ("台", "台风"): "颱", ("干", "干净"): "乾", ("机", "洗衣机"): "機", ("档", "档案"): "檔",
        }
        for (char, word), glyph in cases.items():
            with self.subTest(word=word):
                self.assertEqual(display_glyph(char, word), (glyph, False))

    def test_single_form_needs_no_word(self):
        for char, glyph in {"儿": "兒", "龟": "龜", "慢": "慢", "线": "線", "里": "裏"}.items():
            self.assertEqual(display_glyph(char)[0], glyph)

    def test_ambiguous_without_word_uses_common_default_and_says_so(self):
        glyph, guessed = display_glyph("发")
        self.assertTrue(guessed)
        self.assertIn(glyph, {"發", "髮"})

    def test_model_written_traditional_is_kept(self):
        self.assertEqual(display_glyph("髮")[0], "髮")
        self.assertEqual(display_glyph("龍", "恐龙")[0], "龍")

    def test_simplified_request(self):
        self.assertEqual(display_glyph("機", "", "simplified"), ("机", False))

    def test_helpers(self):
        self.assertEqual(display_word("不劳而获"), "不勞而獲")
        self.assertEqual(to_simplified("洗衣機"), "洗衣机")
        self.assertTrue(is_han_character("景"))
        self.assertFalse(is_han_character("景色"))


class RequestTest(unittest.TestCase):
    def test_word_and_character(self):
        request = lookup.resolve_request("景", "背景")
        self.assertEqual((request["glyph"], request["word"], request["rest"]), ("景", "背景", ""))
        self.assertEqual(lookup.compose_reply(request, True), "这是背景的景字。")
        self.assertEqual(lookup.compose_reply(request, False), "我猜你问的是背景的景字，对吗？")

    def test_reply_spells_word_in_hong_kong_glyphs(self):
        request = lookup.resolve_request("获", "不劳而获")
        self.assertEqual(lookup.compose_reply(request, True), "这是不勞而獲的獲字。")

    def test_word_without_the_character_is_dropped(self):
        request = lookup.resolve_request("井", "背景")
        self.assertEqual(request["word"], "")
        self.assertEqual(lookup.compose_reply(request, True), "这是井字。")

    def test_whole_word_shows_first_character(self):
        request = lookup.resolve_request("烤箱", "")
        self.assertEqual((request["glyph"], request["word"], request["rest"]), ("烤", "烤箱", "箱"))
        self.assertIn("想看「箱」字再问我", lookup.compose_reply(request, True))

    def test_ambiguous_single_character_asks_for_word(self):
        request = lookup.resolve_request("发")
        self.assertIn("告诉我是哪个词", lookup.compose_reply(request, True))
        self.assertNotIn("告诉我是哪个词", lookup.compose_reply(lookup.resolve_request("发", "头发"), True))

    def test_no_character(self):
        self.assertIsNone(lookup.resolve_request("", "背景"))
        self.assertIsNone(lookup.resolve_request("？", ""))


def _conn():
    return SimpleNamespace(
        sentence_id="s1", client_abort=False, config={"character_lookup": {}},
        mcp_client=object(), logger=SimpleNamespace(bind=lambda **_: SimpleNamespace(info=lambda *_: None)),
    )


class ToolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        patcher = patch.object(lookup, "send_display_message", AsyncMock())
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_shows_guess_and_asks(self):
        with patch.object(lookup, "_preview_image", AsyncMock()) as preview:
            result = await lookup.lookup_stroke(_conn(), character="景", word="背景", sure=False)
        preview.assert_awaited_once()
        self.assertTrue(preview.await_args.args[1].endswith("/666f.gif"))
        self.assertIs(result.action, Action.RESPONSE)
        self.assertEqual(result.response, "我猜你问的是背景的景字，对吗？")

    async def test_sure_defaults_true_and_tolerates_string(self):
        with patch.object(lookup, "_preview_image", AsyncMock()):
            result = await lookup.lookup_stroke(_conn(), character="慢", word="慢腾腾")
            self.assertEqual(result.response, "这是慢騰騰的慢字。")
            result = await lookup.lookup_stroke(_conn(), character="慢", word="慢腾腾", sure="false")
            self.assertTrue(result.response.startswith("我猜"))

    async def test_preview_failure_is_spoken(self):
        with patch.object(lookup, "_preview_image", AsyncMock(side_effect=asyncio.TimeoutError())):
            result = await lookup.lookup_stroke(_conn(), character="機", word="洗衣机", sure=True)
        self.assertEqual(result.response, "这是洗衣機的機字。屏幕暂时没能打开笔顺图。")

    async def test_superseded_turn_stays_silent(self):
        conn = _conn()

        async def interrupted(*_args, **_kwargs):
            conn.sentence_id = "s2"
            raise RuntimeError("本轮查字已结束")

        with patch.object(lookup, "_preview_image", interrupted):
            result = await lookup.lookup_stroke(conn, character="機", word="洗衣机", sure=True)
        self.assertIs(result.action, Action.NONE)

    async def test_unknown_arguments_are_ignored(self):
        with patch.object(lookup, "_preview_image", AsyncMock()):
            result = await lookup.lookup_stroke(_conn(), character="拿", word="拿东西", sure=True, context_phrase="x")
        self.assertEqual(result.response, "这是拿東西的拿字。")

    def test_subtitle_only_for_writing_questions(self):
        conn = SimpleNamespace(func_handler=SimpleNamespace(has_tool=lambda name: name == "lookup_stroke"))
        self.assertEqual(lookup.stroke_lookup_subtitle(conn, "慢腾腾的慢怎么写？", spoken=True), "查询中...")
        self.assertIsNone(lookup.stroke_lookup_subtitle(conn, "元朗有什么好吃的？", spoken=True))


if __name__ == "__main__":
    unittest.main()


class RecentDialogueTest(unittest.TestCase):
    def test_carries_recent_turns_from_a_user_message(self):
        from core.utils import recent_dialogue
        from core.utils.dialogue import Message

        messages = [Message("system", "prompt"), Message("assistant", "hi"), Message("user", "父景的景字怎么写？"),
                    Message("assistant", tool_calls=[{"id": "c1"}]), Message("tool", "已显示 景", tool_call_id="c1"),
                    Message("assistant", "我猜你问的是背景的景字，对吗？"), Message("user", "x", is_temporary=True)]
        recent_dialogue.save("dev", messages)
        carried = recent_dialogue.restore("dev")
        self.assertEqual([m.role for m in carried], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(recent_dialogue.restore("dev"), [])

    def test_expires(self):
        from core.utils import recent_dialogue
        from core.utils.dialogue import Message

        with patch.object(recent_dialogue.time, "monotonic", return_value=0):
            recent_dialogue.save("dev2", [Message("user", "a")])
        with patch.object(recent_dialogue.time, "monotonic", return_value=recent_dialogue.KEEP_SECONDS + 1):
            self.assertEqual(recent_dialogue.restore("dev2"), [])
