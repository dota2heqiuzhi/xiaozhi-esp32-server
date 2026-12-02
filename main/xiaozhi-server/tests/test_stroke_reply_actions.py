from dataclasses import replace
import unittest

from core.utils.stroke_query import (
    StrokeClarification, contextual_stroke_clarification, display_character, is_stroke_choice_reply,
    parse_stroke_follow_up, propose_word_from_attempts, resolve_stroke_reply,
)


class StrokeReplyActionTests(unittest.TestCase):
    archive = StrokeClarification("旦", "traditional", (), word="档案", proposed_character="档")

    def assert_glyph(self, text, expected, previous=None, **args):
        result = resolve_stroke_reply(text, previous or self.archive, **args)
        self.assertIsInstance(result, dict, (text, result))
        self.assertEqual(display_character(**result), expected)

    def test_natural_confirm_and_correct_the_named_word(self):
        self.assert_glyph("是的，就是这个。", "檔")
        self.assert_glyph("对，就是。", "檔")
        for reply in ("就是。", "嗯，就是。", "对，就是不知道。"):
            self.assertIsNone(resolve_stroke_reply(reply, self.archive))
        self.assert_glyph("不是，我说的是第二个。", "案")
        self.assert_glyph("不是第一个，是第二个。", "案")
        self.assert_glyph("我要后面那个", "案")
        self.assert_glyph("不是前面的，是后面那个", "案")
        self.assert_glyph("不是，是这个词的第二个", "案")
        self.assert_glyph("我想看开头那个", "檔")
        self.assert_glyph("不是，我说的是第二个。", "案", follow_up_action="reject", evidence="不是")
        self.assertTrue(is_stroke_choice_reply("是的，就是这个", self.archive))
        self.assert_glyph("是的，就是这个。", "档", replace(self.archive, script="simplified"))

    def test_model_can_connect_novel_positive_phrasing_with_quoted_evidence(self):
        text = "你说的正是我想找的那个字。"
        args = dict(follow_up_action="confirm", evidence="正是我想找的那个字")
        self.assertIsNone(resolve_stroke_reply(text, self.archive))
        self.assert_glyph(text, "檔", **args)
        self.assertIsNone(resolve_stroke_reply(text, self.archive, **(args | {"evidence": "我想写的"})))
        self.assertIsNone(resolve_stroke_reply(text, self.archive, **(args | {"evidence": "那个字"})))

    def test_model_selected_index_must_be_spoken_and_bound_to_the_current_word(self):
        text = "我想瞧瞧那个排在第二位的字。"
        args = dict(follow_up_action="select_position", position=2, evidence="排在第二位的字")
        self.assertIsNone(resolve_stroke_reply(text, self.archive))
        self.assert_glyph(text, "案", **args)
        for change in ({"position": 1}, {"position": True}, {"evidence": "我想"}, {"evidence": "排在第一位"}):
            self.assertIsNone(resolve_stroke_reply(text, self.archive, **(args | change)))

    def test_rejection_carries_the_word_without_reoffering_the_disputed_character(self):
        for text in ("不是这个字", "我不是说这个字", "这个字不对", "刚才那个字错了",
                     "我问了好几次了，都不是这个字", "不对"):
            with self.subTest(text=text):
                state = resolve_stroke_reply(text, self.archive, follow_up_action="confirm", evidence="是")
                self.assertIsInstance(state, StrokeClarification)
                self.assertEqual(state.word, "档案")
                self.assertFalse(state.proposed_character)
                self.assertIn(("档案", "档"), state.rejected)
                self.assertIsNone(parse_stroke_follow_up("是的，就是这个", state))
                self.assertIsNone(parse_stroke_follow_up("第一个", state))
                self.assertIsNone(parse_stroke_follow_up("档案的档", state))
                self.assert_glyph("第二个", "案", state)

    def test_negated_position_or_multiple_choices_never_authorize_a_glyph(self):
        for text in (
            "不是第二个", "不是，不要第二个", "第一个还是第二个",
            "不是第一个，是第一个", "我不知道是不是第二个",
            "对了，讲个故事", "我想让第二个小朋友先讲", "是的，就是这个吗？",
        ):
            with self.subTest(text=text):
                result = resolve_stroke_reply(
                    text, self.archive, follow_up_action="select_position", position=2, evidence="第二个",
                )
                self.assertNotIsInstance(result, dict)
                self.assertIsNone(parse_stroke_follow_up(text, self.archive))
        state = resolve_stroke_reply("不是第二个", self.archive)
        self.assertIn(("档案", "案"), state.rejected)
        self.assertIsNone(parse_stroke_follow_up("第二个", state))
        state = resolve_stroke_reply("第一个还是第二个？", self.archive)
        self.assertEqual(state.word, self.archive.word)
        self.assert_glyph("第二个", "案", state)

    def test_broad_spatial_or_competing_reference_cannot_select_wrong_target(self):
        long_word = StrokeClarification("机", "traditional", (), word="洗衣机", proposed_character="机")
        self.assertIsNone(parse_stroke_follow_up("后面那个", long_word))
        for text in ("那个没错的字是第二个小朋友写的", "我想看大象那个词的第二个字", "不是今天小朋友说的那个字"):
            self.assertNotIsInstance(resolve_stroke_reply(
                text, self.archive, follow_up_action="select_position", position=2, evidence=text,
            ), dict)

    def test_result_can_be_corrected_but_a_successful_lookup_is_not_a_question(self):
        shown = replace(self.archive, displayed=True)
        self.assert_glyph("不是，我说的是第二个", "案", shown)
        self.assertIsInstance(resolve_stroke_reply("不是这个字", shown), StrokeClarification)
        for text in ("对呀", "是的，就是这个", "第二个", "对了，讲个故事", "我想听音乐"):
            self.assertIsNone(resolve_stroke_reply(text, shown, follow_up_action="confirm", evidence=text))
            self.assertFalse(is_stroke_choice_reply(text, shown))
        self.assertIsNone(resolve_stroke_reply("不是，我说的是第二个", None))
        self.assertIsNone(resolve_stroke_reply("对", replace(self.archive, proposed_character="")))

    def test_word_definition_and_earlier_sound_only_offer_a_confirmation(self):
        previous = StrokeClarification("旦", "traditional", ())
        text = "我说的是老师把资料放进文件夹的那个词。"
        for phrase, earlier, heard, word, char, quote, glyph in (
            (text, "但的旦字怎么写", "旦", "档案", "档", "老师把资料放进文件夹的那个词", "檔"),
            ("是那种在海里游、会从头顶喷水的那种动物", "京字怎么写", "京", "鲸鱼", "鲸", "会从头顶喷水", "鯨"),
            ("我想查的词是可以用橡皮擦掉的写字工具", "比字怎么写", "比", "铅笔", "笔", "用橡皮擦掉", "筆"),
        ):
            with self.subTest(phrase=phrase):
                proposal = propose_word_from_attempts(
                    phrase, (earlier,), replace(previous, character=heard), char, word, evidence=quote,
                )
                self.assertIsInstance(proposal, StrokeClarification)
                self.assertTrue(proposal.from_explanation)
                self.assertIn("按你说的用法", proposal.prompt)
                self.assert_glyph("对", glyph, proposal)
        for attempt, state, current, evidence, earlier in (
            ("档案", previous, text, "你没这样说", ("但的旦字怎么写",)),
            ("档案", previous, text, "那个词", ("但的旦字怎么写",)),
            ("档案", previous, text, "", ("但的旦字怎么写",)),
            ("档案", previous, text, "老师把资料放进文件夹", ()),
            ("档案", None, text, "老师把资料放进文件夹", ("旦字怎么写",)),
            ("档案", previous, text, "老师把资料放进文件夹", ("猫字怎么写",)),
            ("档案", previous, "给我讲一个老师整理文件夹的故事", "老师整理文件夹", ("但的旦字怎么写",)),
            ("档案", previous, "我的意思是你讲个故事", "你讲个故事", ("旦字怎么写",)),
            ("档案", previous, "我想查的词是老师把资料放进抽屉用的词，不是档案", "把资料放进抽屉", ("旦字怎么写",)),
            ("档案", replace(previous, rejected=frozenset({("档案", "档")})), text, "放进文件夹", ("旦字怎么写",)),
            ("档案", replace(previous, displayed=True), text, "放进文件夹", ("旦字怎么写",)),
        ):
            with self.subTest(current=current, evidence=evidence, earlier=earlier):
                self.assertIsNone(propose_word_from_attempts(current, earlier, state, "档", attempt, evidence=evidence))

    def test_new_literal_word_after_rejection_asks_for_its_position(self):
        rejected = resolve_stroke_reply("不是这个字", self.archive)
        self.assertTrue(is_stroke_choice_reply("换成钢琴", rejected))
        self.assertEqual(contextual_stroke_clarification("换成钢琴", rejected, spoken=True).word, "钢琴")
        for text, word, second in (("钢琴", "钢琴", "琴"), ("换成鲸鱼", "鲸鱼", "魚")):
            with self.subTest(text=text):
                state = contextual_stroke_clarification(text, rejected, context_phrase=word, spoken=True)
                self.assertIsInstance(state, StrokeClarification)
                self.assertEqual(state.word, word)
                self.assertFalse(state.proposed_character)
                self.assert_glyph("第二个", second, state)
        for text, candidate in (("钢琴", "电琴"), ("再见", "再见"), ("我想听故事", "故事"),
                                ("档案", "档案"), ("钢琴", "")):
            self.assertIsNone(contextual_stroke_clarification(text, rejected, context_phrase=candidate, spoken=True))
        self.assertIsNone(contextual_stroke_clarification("钢琴", None, context_phrase="钢琴", spoken=True))
