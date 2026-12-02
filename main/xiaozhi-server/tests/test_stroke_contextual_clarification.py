import unittest

from core.utils import stroke_query


class StrokeContextualClarificationTests(unittest.TestCase):
    def ask(self, text, previous=None, **candidate):
        return stroke_query.contextual_stroke_clarification(text, previous, spoken=True, **candidate)

    def verify_answer(self, text, previous, expected):
        result = stroke_query.parse_stroke_follow_up(text, previous)
        self.assertIsInstance(result, dict)
        self.assertEqual(stroke_query.display_character(**result), expected)

    def test_two_partial_attempts_create_question_and_bound_confirmation(self):
        first = self.ask("但的旦字怎么写", character="档", context_phrase="档案")
        self.assertEqual(first.character, "旦")
        self.assertEqual(first.word, "")
        self.assertIn("说完整的词", first.prompt)
        self.assertNotIn("課室", first.prompt)
        self.assertFalse(stroke_query.is_stroke_choice_reply("对", first))

        proposal = self.ask("案的动字怎么写", first, character="动", context_phrase="案")
        self.assertEqual(proposal.prompt, "你是想看檔案的第一个字吗？")
        for answer in ("对呀", "对", "係呀", "啱呀"):
            with self.subTest(answer=answer):
                self.assertTrue(stroke_query.is_stroke_choice_reply(answer, proposal))
                self.verify_answer(answer, proposal, "檔")
        self.verify_answer("第二個", proposal, "案")
        for answer in ("好啊", "嗯", "我想听故事", "不是，今天下雨"):
            with self.subTest(answer=answer):
                self.assertFalse(stroke_query.is_stroke_choice_reply(answer, proposal))
                self.assertIsNone(stroke_query.parse_stroke_follow_up(answer, proposal))

    def test_concrete_correction_wins_and_rejected_proposal_stays_cleared(self):
        first = self.ask("但的旦字用简体怎么写")
        proposal = self.ask("案的动字怎么写", first)
        self.assertEqual(proposal.script, "simplified")
        self.verify_answer("对", proposal, "档")
        self.verify_answer("不是，是檔案的案", proposal, "案")
        self.verify_answer("唔係，係課室第二個", proposal, "室")

        self.assertTrue(stroke_query.is_stroke_choice_reply("不对", proposal))
        self.assertIsNone(stroke_query.parse_stroke_follow_up("不对", proposal))
        rejected = self.ask("不对", proposal)
        self.assertEqual(rejected.proposed_character, "")
        self.assertNotEqual(rejected.prompt, first.prompt)
        self.assertIsNone(stroke_query.parse_stroke_follow_up("对", rejected))
        self.assertIsNone(stroke_query.parse_stroke_follow_up("档案", rejected))
        retry = self.ask("案的动字怎么写", rejected)
        self.assertEqual(retry.proposed_character, "")

    def test_bare_grounded_word_can_answer_generic_question(self):
        first = self.ask("但的旦字怎么写")
        self.verify_answer("档案", first, "檔")
        self.assertIsNone(stroke_query.parse_stroke_follow_up("我想听故事", first))
        self.assertTrue(stroke_query.is_stroke_choice_reply("案", first))
        self.assertIsNone(stroke_query.parse_stroke_follow_up("案", first))
        proposal = self.ask("案", first)
        self.assertEqual(proposal.prompt, "你是想看檔案的第一个字吗？")
        self.assertIsNone(self.ask("我想听故事", proposal))

    def test_partial_word_without_question_ending_needs_live_context(self):
        first = self.ask("但的旦字怎么写？")
        self.assertFalse(stroke_query.needs_stroke_candidate("案的动。", spoken=True))
        self.assertIsNone(self.ask("案的动。", character="", context_phrase="案的动"))
        self.assertTrue(stroke_query.is_stroke_choice_reply("案的动。", first))
        self.assertIsNone(stroke_query.parse_stroke_follow_up("案的动。", first))
        proposal = self.ask("案的动。", first, character="", context_phrase="案的动")
        self.assertEqual(proposal.prompt, "你是想看檔案的第一个字吗？")

    def test_different_transcripts_change_question_without_losing_latest_sound(self):
        first = self.ask("但的旦字怎么写？")
        second = self.ask("单的弹字怎么写？", first)
        self.assertEqual(second.character, "弹")
        self.assertNotEqual(second.prompt, first.prompt)
        self.assertIn("说完整的词", second.prompt)
        self.assertIn("第几个字", second.prompt)

    def test_literal_word_waits_for_position(self):
        for text in ("烤箱两个字怎么写", "烤箱怎么写", "請問烤箱兩個字點寫"):
            with self.subTest(text=text):
                self.assertTrue(stroke_query.needs_stroke_candidate(text, spoken=True))
                choice = stroke_query.verify_stroke_candidate(text, "烤", "烤箱", spoken=True)
                self.assertIsInstance(choice, stroke_query.StrokeClarification)
                self.assertIn("第一个字，还是第二个字", choice.prompt)
                self.verify_answer("第一个", choice, "烤")
                self.verify_answer("後面嗰個", choice, "箱")
                self.assertFalse(stroke_query.is_stroke_choice_reply("是", choice))
                self.assertIsNone(stroke_query.parse_stroke_follow_up("第九个", choice))
        for text in ("作文怎么写", "故事怎么写", "信怎么写", "请问信怎么写", "帮我写一句话"):
            with self.subTest(text=text):
                self.assertFalse(stroke_query.needs_stroke_candidate(text, spoken=True))
                self.assertIsNone(self.ask(text))

    def test_model_tool_can_ground_an_uncurated_whole_word_but_needs_a_position(self):
        text = "雨伞怎么写？"
        self.assertFalse(stroke_query.needs_stroke_candidate(text, spoken=True))
        result = stroke_query.verify_stroke_candidate(text, "伞", "雨伞", spoken=True, allow_empty_candidate=True)
        self.assertIsInstance(result, stroke_query.StrokeClarification)
        self.assertEqual(result.word, "雨伞")
        self.assertEqual(result.proposed_character, "")
        self.verify_answer("第二个", result, "傘")
        for guessed_word in ("", "雨", "雨傘", "雨伞套"):
            with self.subTest(guessed_word=guessed_word):
                result = stroke_query.verify_stroke_candidate(
                    text, "伞", guessed_word, spoken=True, allow_empty_candidate=True,
                )
                self.assertIsNone(result)
        self.assertIsNone(stroke_query.verify_stroke_candidate(text, "伞", "雨伞", spoken=True))

    def test_composition_guidance_does_not_enter_lookup_even_on_a_model_candidate(self):
        for word in ("作文", "故事", "信"):
            with self.subTest(word=word):
                result = stroke_query.verify_stroke_candidate(
                    f"{word}怎么写", word[0], word, spoken=True, allow_empty_candidate=True,
                )
                self.assertIsNone(result)
        self.assertTrue(stroke_query.needs_stroke_candidate("信字怎么写", spoken=True))
        self.assertEqual(self.ask("作文两个字怎么写").word, "作文")

    def test_model_must_ground_past_word_and_current_sound(self):
        evidence = {"character": "档", "context_phrase": "档案", "previous_text": "老师让我们整理档案。"}
        proposal = self.ask("淡字怎么写", **evidence)
        self.assertEqual(proposal.prompt, "你是想看檔案的第一个字吗？")
        for text, change in (
            ("淡字怎么写", {"previous_text": "老师让我们整理书包。"}),
            ("淡字怎么写", {"character": "動"}),
            ("猫字怎么写", {}),
        ):
            with self.subTest(text=text, change=change):
                result = self.ask(text, **(evidence | change))
                self.assertEqual(result.proposed_character, "")
        self.assertIsNone(self.ask("我想去学校。", **evidence))

    def test_past_topic_questions_work_without_model_word_or_character(self):
        for candidate in (
            {"character": "淡"},
            {"character": "淡", "context_phrase": "淡字"},
            {"character": "", "context_phrase": "档案"},
            {},
        ):
            with self.subTest(candidate=candidate):
                proposal = self.ask("淡字怎么写", previous_text="老师让我们整理档案。", **candidate)
                self.assertEqual(proposal.prompt, "你是想看檔案的第一个字吗？")
        for previous in ("老师让我不要整理档案。", "老师提到檔案和清淡。", "老师让我们先上课。"):
            with self.subTest(previous=previous):
                result = self.ask("淡字怎么写", character="淡", previous_text=previous)
                self.assertEqual(result.proposed_character, "")
        filler = self.ask("课字怎么写", character="课", previous_text="老师让我们先上课。")
        self.assertFalse(filler.proposed_character)

    def test_literal_prior_confirmation_is_not_limited_to_school_list(self):
        candidate = {"character": "笔", "context_phrase": "鉛筆"}
        proposal = self.ask("比字怎么写", previous_text="我把鉛筆收好了。", **candidate)
        self.assertEqual(proposal.prompt, "你是想看鉛筆的第二个字吗？")
        self.verify_answer("对", proposal, "筆")
        self.verify_answer("第一个", proposal, "鉛")

        ambiguous = self.ask("比字怎么写", previous_text="我把鉛筆和鋼筆都收好了。", **candidate)
        self.assertEqual(ambiguous.proposed_character, "")
        filler = self.ask("靶字怎么写", character="把", context_phrase="我把", previous_text="我把鉛筆收好了。")
        self.assertEqual(filler.proposed_character, "")
        uncommon = self.ask(
            "悲字怎么写", character="杯", context_phrase="保温杯", previous_text="我把保溫杯放在桌上了。",
        )
        self.assertEqual(uncommon.prompt, "你是想看保温杯的第三个字吗？")
