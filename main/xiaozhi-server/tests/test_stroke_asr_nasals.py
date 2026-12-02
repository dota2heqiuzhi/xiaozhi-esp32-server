import unittest
from unittest.mock import patch

from core.utils import stroke_query


class StrokeASRNasalTests(unittest.TestCase):
    def test_trusted_words_correct_a_unique_mandarin_nasal(self):
        cases = (
            ("档案的淡字怎么写？", "淡", "档案", "檔"),
            ("档案的淡字用简体怎么写？", "淡", "档案", "档"),
            ("小智，我忘了檔案的淡字到底怎麼寫。", "淡", "档案", "檔"),
            ("市場的鏟字點樣寫？", "鏟", "市场", "場"),
            ("签名的民字怎么写？", "民", "签名", "名"),
        )
        for text, candidate, word, glyph in cases:
            with self.subTest(text=text):
                result = stroke_query.verify_stroke_candidate(text, candidate, word, spoken=True)
                self.assertIsInstance(result, dict)
                self.assertEqual(stroke_query.display_character(**result), glyph)

    def test_untrusted_or_incomplete_transcripts_ask_for_the_word(self):
        cases = (
            ("淡字怎么写？", "淡", "档案", True),
            ("但的旦字怎么写？", "旦", "但", True),
            ("案的动字怎么写？", "动", "案", True),
            ("黑暗的盎字怎么写？", "盎", "黑暗", True),
            ("档案的胆字怎么写？", "胆", "档案", True),
            ("档案的棒字怎么写？", "棒", "档案", True),
            ("档案的淡字怎么写？", "淡", "档案", False),
            ("档案的蛋字怎么写？", "淡", "档案", True),
        )
        for text, candidate, word, spoken in cases:
            with self.subTest(text=text, spoken=spoken):
                result = stroke_query.verify_stroke_candidate(text, candidate, word, spoken=spoken)
                self.assertIsInstance(result, stroke_query.StrokeClarification)

    def test_exact_reading_wins_and_two_near_matches_are_ambiguous(self):
        with patch.object(stroke_query, "_NASAL_CONTEXTS", {"心星", "幸性"}):
            exact = stroke_query.verify_stroke_candidate("心星的心字怎么写？", "心", "心星", spoken=True)
            self.assertEqual(stroke_query.display_character(**exact), "心")
            ambiguous = stroke_query.verify_stroke_candidate("幸性的信字怎么写？", "信", "幸性", spoken=True)
            self.assertIsInstance(ambiguous, stroke_query.StrokeClarification)

    def test_lookup_status_does_not_consult_pronunciation(self):
        with patch.object(stroke_query, "_pronunciation_candidates", side_effect=AssertionError("pronunciation used")):
            for text in (
                "档案的淡字怎么写？", "洗衣机的机子怎么写？",
                "老師叫我默寫課室，我想望下第二個字係點寫嘅。",
            ):
                with self.subTest(text=text):
                    self.assertTrue(stroke_query.needs_stroke_candidate(text, spoken=True))
            for text in ("我不想知道努力的努字怎么写", "给我讲一个恐龙故事", "我很开心"):
                with self.subTest(text=text):
                    self.assertFalse(stroke_query.needs_stroke_candidate(text, spoken=True))
