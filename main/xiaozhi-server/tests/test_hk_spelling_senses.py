import unittest
from dataclasses import replace

from core.utils.stroke_query import (
    StrokeClarification, display_character, spelling_hint, spelling_reply, verify_stroke_candidate,
)


class SpellingSenseTests(unittest.TestCase):
    def lookup(self, word, sense, evidence, char="冲"):
        return verify_stroke_candidate(f"{word}的{char}字怎么写？", char, word, spoken=True,
                                       allow_empty_candidate=True, sense=sense, evidence=evidence)

    def test_cited_context_can_express_a_reviewed_meaning_in_a_new_way(self):
        for word, clue in (("冲奶粉", "奶粉"), ("在杯子里冲麦芽饮品", "麦芽饮品")):
            with self.subTest(word=word):
                args = self.lookup(word, "用水调洗", clue)
                self.assertEqual(display_character(**args), "沖")

    def test_wrong_meaning_unquoted_clue_and_vague_evidence_never_draw(self):
        for word, sense, clue in (
            ("冲奶粉", "向前猛跑或撞击", "奶粉"),
            ("冲东西", "用水调洗", "冲东西"),
            ("冲东西", "用水调洗", "奶粉"),
            ("冲麦芽饮品", "不存在的义项", "麦芽饮品"),
            ("冲奶粉", "用水调洗", "冲"),
        ):
            with self.subTest(word=word, sense=sense, clue=clue):
                self.assertIsInstance(self.lookup(word, sense, clue), StrokeClarification)

    def test_confirmed_dictionary_entry_and_requested_script_take_precedence(self):
        args = self.lookup("冲锋", "用水调洗", "冲锋")
        self.assertEqual(display_character(**args), "衝")
        args = verify_stroke_candidate("冲奶粉的冲字用简体怎么写", "冲", "冲奶粉", spoken=True,
                                       sense="用水调洗", evidence="奶粉")
        self.assertEqual(display_character(**args), "冲")

    def test_meaning_options_are_bound_to_the_actual_question(self):
        state = self.lookup("冲东西", "", "")
        self.assertIn("用水", state.prompt)
        self.assertIsNone(spelling_reply("对", state, "冲", "", ""))
        self.assertIsNone(spelling_reply("第二个还是第一个？", state, "冲", "", ""))
        self.assertIsNone(spelling_reply("今天下雨了", state, "冲", "用水调洗", "下雨"))
        args = spelling_reply("第二个", state, "", "", "")
        self.assertEqual(display_character(**args), "衝")
        args = spelling_reply("我说的是往前跑", state, "冲", "向前猛跑或撞击", "往前")
        self.assertEqual(display_character(**args), "衝")

    def test_bare_object_with_two_plausible_meanings_only_offers_a_guess(self):
        for label in ("用水调洗", "向前猛跑或撞击"):
            state = self.lookup("冲小车", label, "冲小车")
            self.assertIsInstance(state, StrokeClarification)
            self.assertEqual(state.sense_options, (label,))

    def test_clue_from_another_action_cannot_authorize_a_glyph(self):
        for word in ("喝了奶粉以后冲小车", "冲小车的时候喝奶粉", "拿着奶粉冲小车"):
            with self.subTest(word=word):
                self.assertIsInstance(self.lookup(word, "用水调洗", "奶粉"), StrokeClarification)

    def test_repeated_uncertainty_changes_the_question(self):
        state = self.lookup("冲小车", "用水调洗", "冲小车")
        self.assertIn("小车", state.prompt)
        self.assertIn("说「对」", replace(state, attempts=1).prompt)
        self.assertIn("换个词", replace(state, attempts=2).prompt)
        self.assertIsNone(spelling_reply("对", replace(state, attempts=2), "冲", "", ""))

    def test_denial_small_talk_and_explicit_correction(self):
        state = self.lookup("冲东西", "", "")
        for text in ("我没说奶粉", "别说奶粉了", "我还有奶粉", "今天的奶粉很好喝"):
            answer = spelling_reply(text, state, "冲", "用水调洗", "奶粉")
            self.assertNotIsInstance(answer, dict, text)
        for text in ("第一个不对，第二个才是", "我不要选第一个，我想选第二个",
                     "不是用水泡，是向前猛跑"):
            with self.subTest(text=text):
                answer = spelling_reply(text, state, "冲", "向前猛跑或撞击", text)
                self.assertEqual(display_character(**answer), "衝")
        denied = spelling_reply("不是这个，也不是那个", state, "冲", "", "")
        self.assertNotIsInstance(spelling_reply("对", denied, "冲", "", ""), dict)

    def test_unreviewed_meanings_show_only_a_dictionary_example_the_child_selects(self):
        state = self.lookup("杯甲乙", "", "", char="杯")
        self.assertIsInstance(state, StrokeClarification)
        self.assertIn("世界杯", state.sense_options)
        self.assertIsNone(spelling_reply("对", state, "杯", "世界杯", "对"))
        answer = spelling_reply("世界杯的写法", state, "", "", "")
        self.assertEqual(display_character(**answer), "盃")

    def test_conversation_and_known_words_do_not_get_a_meaning_menu(self):
        self.assertFalse(spelling_hint("你好呀", None, True))
        self.assertFalse(spelling_hint("冲锋的冲字怎么写", None, True))
        note = spelling_hint("冲奶粉的冲字怎么写", None, True)
        self.assertIn("用水调洗", note)
        self.assertNotIn("头上的毛发", note)
