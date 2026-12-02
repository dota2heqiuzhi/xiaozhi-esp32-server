from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from plugins_func.functions import lookup_stroke
from plugins_func.register import Action


class StrokeFollowUpIntentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        for character in "获獲室瓏館龍檔案箱風足族霍機力利拿納曆歷":
            (Path(folder) / f"{ord(character):x}.gif").touch()
        self.conn = SimpleNamespace(
            pending_stroke_clarification=None,
            sentence_id=None,
            client_abort=False,
            config={"character_lookup": {"asset_directory": folder}},
            logger=Mock(),
            mcp_client=object(),
        )
        self.turn_number = 0
        self.preview = self.enterContext(patch.object(lookup_stroke, "_preview_image", new_callable=AsyncMock))
        self.enterContext(patch.object(lookup_stroke, "send_display_message", new_callable=AsyncMock))

    def begin_turn(self, text):
        self.turn_number += 1
        self.conn.sentence_id = f"turn-{self.turn_number}"
        return lookup_stroke.begin_stroke_turn(
            self.conn, text, spoken=True, sentence_id=self.conn.sentence_id,
        )

    async def request(self, text, character="", word="", script="traditional"):
        turn = self.begin_turn(text)
        result = await lookup_stroke.lookup_stroke(self.conn, character, word, script, turn=turn)
        self.assertIs(result.action, Action.RESPONSE)
        return result.response

    def assert_previewed(self, glyph):
        self.preview.assert_awaited_once()
        self.assertTrue(self.preview.await_args.args[1].endswith(f"/{ord(glyph):x}.gif"))
        self.assertEqual(self.preview.await_args.kwargs["sentence_id"], self.conn.sentence_id)

    async def test_repeated_na_queries_with_and_without_the_word_preview_the_requested_glyph(self):
        queries = ("拿东西的拿字怎么写？", "拿字怎么写？", "拿东西的拿字怎么写？")
        for turn_number, query in enumerate(queries, 1):
            response = await self.request(query, "拿", "拿东西")
            self.assertIn("拿", response)
            self.assertNotIn("？", response)
            self.assertIsNone(self.conn.pending_stroke_clarification)
            self.assert_previewed_glyphs("拿" * turn_number)
            self.assertTrue(self.preview.await_args.args[1].endswith("/62ff.gif"))
            self.assertEqual(self.preview.await_args.kwargs["sentence_id"], self.conn.sentence_id)

    async def test_bare_query_cannot_reuse_a_different_word_or_character_after_preview(self):
        for text, character, word in (("拿字怎么写？", "拿", "拿筷子"), ("纳字怎么写？", "纳", "接纳")):
            with self.subTest(text=text, word=word):
                await self.request("拿东西的拿字怎么写？", "拿", "拿东西")
                self.assert_previewed("拿")
                self.preview.reset_mock()
                await self.request(text, character, word)
                self.preview.assert_not_awaited()

    async def test_bare_spoken_na_still_needs_word_evidence(self):
        response = await self.request("拿字怎么写？", "拿", "拿东西")
        self.assertIn("词", response)
        self.preview.assert_not_awaited()

    async def test_unresolved_traditional_glyph_keeps_the_heard_context_without_guessing(self):
        response = await self.request("甲历的历字怎么写？", "历", "甲历")
        self.assertIn("甲历", lookup_stroke.to_simplified(response))
        self.preview.assert_not_awaited()
        acknowledged = await self.request("对。", "历", "甲历")
        self.assertIn("甲历", lookup_stroke.to_simplified(acknowledged))
        self.preview.assert_not_awaited()
        await self.request("历史的历怎么写？", "历", "历史")
        self.assert_previewed("歷")

    async def test_unintelligible_first_turn_asks_for_a_repeat_then_shows_the_clear_retry(self):
        response = await self.request("弗劳尔获者霍是怎么写？", word="弗劳尔获者霍")
        self.assertRegex(response, r"再说|再讲|再念|重复|重说")
        for misleading in ("課室", "课室", "弗劳尔", "不劳而获", "不勞而獲"):
            self.assertNotIn(misleading, response)
        self.preview.assert_not_awaited()

        await self.request("不劳而霍的霍怎么写？", "获", "不劳而获")
        self.assert_previewed("獲")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_child_can_repeat_just_the_word_and_target_after_garbled_speech(self):
        await self.request("弗劳尔获者霍是怎么写？")
        await self.request("不劳而获的获。", "获", "不劳而获")
        self.assert_previewed("獲")

    async def test_two_unintelligible_replies_offer_another_way_to_give_the_word(self):
        first = await self.request("弗劳尔获者霍是怎么写？", word="弗劳尔获者霍")
        second = await self.request("弗劳尔获者霍是怎么写？", word="弗劳尔获者霍")
        self.assertNotEqual(first, second)
        self.assertIn("换", second)
        self.assertIn("词", second)
        self.assertNotIn("課室", second)
        lookup_stroke.send_display_message.assert_awaited_with(self.conn, second)
        self.preview.assert_not_awaited()

    async def test_model_echoing_one_syllable_uses_only_unambiguous_recent_topic(self):
        self.begin_turn("老师让我们整理档案。")
        question = await self.request("淡字怎么写？", "淡", "淡")
        self.assertIn("檔案的第一个字", question)
        self.preview.assert_not_awaited()
        await self.request("对。")
        self.assert_previewed("檔")

        self.begin_turn("我今天听到了档案和清淡这两个词。")
        ambiguous = await self.request("淡字怎么写？", "淡", "淡")
        self.assertNotIn("第一个字", ambiguous)
        self.assertNotIn("第二个字", ambiguous)
        self.assertFalse(self.conn.pending_stroke_clarification[1].proposed_character)
        self.assert_previewed_glyphs("檔")

    async def test_unrelated_model_guess_cannot_turn_garbled_speech_into_a_confirmation(self):
        turn = self.begin_turn("弗劳尔获者霍是怎么写？")
        result = await lookup_stroke.lookup_stroke(
            self.conn, "机", confirmation_word="洗衣机", evidence="弗劳尔获者霍", turn=turn,
        )
        self.assertNotIn("洗衣", result.response)
        await self.request("对", "机", "洗衣机")
        self.preview.assert_not_awaited()

    async def test_model_can_repair_a_homophone_in_another_idiom_on_the_first_turn(self):
        response = await self.request("画蛇添族的族怎么写？", "足", "画蛇添足")
        self.assertIn("足", response)
        self.assert_previewed("足")

    async def test_partial_spelling_of_short_word_supports_a_question_before_preview(self):
        question = await self.request("手鸡的鸡怎么写？", "机", "手机")
        self.assertIn("手机", lookup_stroke.to_simplified(question))
        self.preview.assert_not_awaited()
        await self.request("对。")
        self.assert_previewed("機")

    async def test_two_real_homophonous_words_do_not_authorize_a_model_substitution(self):
        await self.request("权力的力怎么写？", "利", "权利")
        self.preview.assert_not_awaited()

    async def test_model_joins_new_word_across_incomplete_attempts_only_for_a_question(self):
        await self.request("丰的峰字怎么写", "峰", "丰")
        turn = self.begin_turn("筝的正字怎么写")
        question = await lookup_stroke.lookup_stroke(
            self.conn, character="风", confirmation_word="风筝", turn=turn,
        )
        self.assertIn("風箏的第一个字", question.response)
        self.preview.assert_not_awaited()
        await self.request("是的，就是这个。")
        self.assert_previewed("風")

    async def test_repeated_transcript_cannot_redisplay_a_rejected_result(self):
        await self.request("档案的档字怎么写", "档", "档案")
        rejected = await self.request("不是这个字", "档", "档案")
        repeated = await self.request("档案的档字怎么写", "档", "档案")
        self.assertNotEqual(repeated, rejected)
        self.assertIn("第几个字", repeated)
        self.assert_previewed_glyphs("檔")
        await self.request("不是，我说的是第二个")
        self.assert_previewed_glyphs("檔案")

    async def test_model_may_call_tool_for_a_plain_ack_after_display(self):
        await self.request("档案的档字怎么写", "档", "档案")
        self.assertEqual(await self.request("是的。", "档", "档案"), "好。")
        self.assert_previewed_glyphs("檔")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_new_spoken_word_wins_over_a_stale_model_suggestion(self):
        await self.request("档案的档字怎么写", "档", "档案")
        await self.request("不是这个字")
        turn = self.begin_turn("钢琴")
        response = await lookup_stroke.lookup_stroke(
            self.conn, "琴", "钢琴", confirmation_word="档案", turn=turn,
        )
        self.assertIn("鋼琴", response.response)
        self.assert_previewed_glyphs("檔")

    def assert_previewed_glyphs(self, expected):
        glyphs = [chr(int(Path(call.args[1]).stem, 16)) for call in self.preview.await_args_list]
        self.assertEqual("".join(glyphs), expected)

    async def test_short_answer_uses_verified_word_and_requested_script(self):
        question = await self.request("祸字用简体怎么写？", "祸", script="simplified")
        self.assertIn("说词就可以", question)
        self.preview.assert_not_awaited()

        await self.request("不劳而获。", "获", "不劳而获", script="simplified")

        self.assert_previewed("获")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_unrelated_next_turn_consumes_the_context(self):
        await self.request("货字怎么写？", "货")
        self.begin_turn("今天天气真好")
        await self.request("不劳而获", "获", "不劳而获")

        self.preview.assert_not_awaited()
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_expired_question_never_captures_later_conversation(self):
        await self.request("货字怎么写？", "货")
        _, clarification = self.conn.pending_stroke_clarification
        self.conn.pending_stroke_clarification = (0, clarification)
        await self.request("不劳而获", "获", "不劳而获")

        self.preview.assert_not_awaited()
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_new_explicit_question_uses_its_own_context(self):
        await self.request("货字怎么写？", "货")
        await self.request("課室嘅嗰個室字點樣寫㗎", "室", "課室")

        self.assert_previewed("室")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_partial_phrase_after_missing_target_asks_about_the_recognized_word(self):
        await self.request("字怎么写？")
        question = await self.request("龙门的龙。", "龙", "龙门")
        self.assertIn("龍門，还是玲瓏", question)
        self.preview.assert_not_awaited()

        await self.request("玲珑。", "珑", "玲珑")

        self.assert_previewed("瓏")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_short_unambiguous_school_word_answers_without_another_question(self):
        await self.request("字點寫？")
        await self.request("圖書館嘅館。", "館", "圖書館")

        self.assert_previewed("館")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_partial_phrase_requires_live_spelling_context(self):
        await self.request("龙门的龙。", "龙", "龙门")
        await self.request("字怎么写？")
        self.begin_turn("这是我的书。")

        self.preview.assert_not_awaited()
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_stale_tool_result_cannot_change_the_new_turn(self):
        stale = self.begin_turn("货字怎么写？")
        await self.request("字怎么写？")
        pending = self.conn.pending_stroke_clarification
        await lookup_stroke.lookup_stroke(self.conn, "货", turn=stale)

        self.preview.assert_not_awaited()
        self.assertEqual(self.conn.pending_stroke_clarification, pending)

    async def test_turn_changed_during_verification_leaves_no_stale_subtitle_or_clarification(self):
        turn = self.begin_turn("货字怎么写？")
        verify = lookup_stroke.verify_stroke_candidate

        def verify_after_new_turn(*args, **kwargs):
            self.begin_turn("我想听个故事。")
            return verify(*args, **kwargs)

        with patch.object(lookup_stroke, "verify_stroke_candidate", side_effect=verify_after_new_turn):
            result = await lookup_stroke.lookup_stroke(self.conn, "货", turn=turn)

        self.assertIs(result.action, Action.NONE)
        self.preview.assert_not_awaited()
        lookup_stroke.send_display_message.assert_not_awaited()
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_user_confirms_the_word_heard_even_when_the_model_proposes_another(self):
        first = await self.request("但的旦字怎么写", "旦", "但")
        second = await self.request("案的动字怎么写", "", "案的动字")
        self.assertNotEqual(first, second)
        self.assertIn("檔案的第一个字", second)
        lookup_stroke.send_display_message.assert_awaited_with(self.conn, second)
        self.preview.assert_not_awaited()

        answer = self.begin_turn("对呀")
        self.assertTrue(answer.needs_lookup_tool())
        await lookup_stroke.lookup_stroke(self.conn, "動", "動物", turn=answer)
        self.assert_previewed("檔")
        self.assertIsNone(self.conn.pending_stroke_clarification)

    async def test_recent_spoken_word_can_be_proposed_but_needs_an_answer(self):
        self.begin_turn("老师让我们整理档案。")
        turn = self.begin_turn("淡字怎么写？")
        result = await lookup_stroke.lookup_stroke(
            self.conn, "档", confirmation_word="档案", turn=turn,
        )
        self.assertIn("檔案的第一个字", result.response)
        self.preview.assert_not_awaited()
        reply = self.begin_turn("我想听故事。")
        self.assertFalse(reply.needs_lookup_tool())
        self.assertFalse(self.begin_turn("对").needs_lookup_tool())
        self.preview.assert_not_awaited()

    async def test_old_word_cannot_support_a_model_guess(self):
        self.begin_turn("老师让我们整理档案。")
        self.conn.recent_stroke_utterance = (0, "老师让我们整理档案。")
        turn = self.begin_turn("淡字怎么写？")
        result = await lookup_stroke.lookup_stroke(
            self.conn, "档", confirmation_word="档案", turn=turn,
        )
        self.assertNotIn("檔案", result.response)
        self.preview.assert_not_awaited()

    async def test_interrupted_question_does_not_accept_a_later_yes(self):
        self.begin_turn("老师让我们整理档案。")
        turn = self.begin_turn("淡字怎么写？")
        lookup_stroke.send_display_message.side_effect = lambda *_: self.begin_turn("我想听故事。")
        result = await lookup_stroke.lookup_stroke(
            self.conn, "档", confirmation_word="档案", turn=turn,
        )
        self.assertIs(result.action, Action.NONE)
        self.assertIsNone(self.conn.pending_stroke_clarification)
        self.assertFalse(self.begin_turn("对").needs_lookup_tool())
        self.preview.assert_not_awaited()
