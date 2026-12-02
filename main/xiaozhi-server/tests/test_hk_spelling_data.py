import csv
from pathlib import Path
import unittest

from core.utils import stroke_query as stroke
from core.utils.stroke_spelling import SPELLING_EXAMPLES, SPELLING_SENSES


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


class HongKongSpellingDataTests(unittest.TestCase):
    def test_policy_covers_every_pinned_multi_candidate_character_once(self):
        with (DATA_DIR / "hk-stroke-policy" / "policy.tsv").open(encoding="utf-8") as source:
            policy = list(csv.DictReader(source, delimiter="\t"))
        ambiguous = {char for char, choices in stroke._ST_CHARACTERS.items()
                     if len(char) == 1 and len(choices) > 1}
        self.assertEqual({row["character"] for row in policy}, ambiguous)
        self.assertEqual(len(policy), len(ambiguous))
        for row in policy:
            char, mode, default = row["character"], row["mode"], row["default"]
            with self.subTest(character=char):
                self.assertIn(mode, {"converged", "common", "contextual", "unreviewed"})
                self.assertTrue(row["source"].strip())
                candidates = {stroke._hk_character(form) for form in stroke._ST_CHARACTERS[char]}
                if mode == "converged":
                    self.assertEqual(candidates, {default})
                if mode in {"converged", "common"}:
                    self.assertTrue(stroke.is_han_character(default))
                    self.assertIn(default, candidates)
                    self.assertEqual(stroke.display_character(char, "", "traditional"), default)
                else:
                    self.assertEqual(default, "")
                    self.assertIsNone(stroke.display_character(char, "", "traditional"))

    def test_meaning_labels_are_scoped_and_have_supported_hong_kong_spellings(self):
        for char, meanings in SPELLING_SENSES.items():
            candidates = {stroke._hk_character(form) for form in stroke._ST_CHARACTERS.get(char, (char,))}
            # The approved HK phrase overrides can also identify a spelling,
            # e.g. 麵 in 面条. Check it at the proper position of the exact phrase.
            for term, forms in stroke._LOCAL_PHRASES.get(char, {}).items():
                candidates.update(form[i] for form in forms for i, value in enumerate(term) if value == char)
            for label, sense in meanings.items():
                with self.subTest(character=char, label=label):
                    self.assertEqual(label, sense.label)
                    self.assertTrue(label.strip() and sense.gloss.strip())
                    self.assertTrue(stroke.is_han_character(sense.glyph))
                    self.assertIn(sense.glyph, candidates)
                    self.assertEqual(len(sense.cues), len(set(sense.cues)))
                    self.assertTrue(all(cue.strip() for cue in sense.cues))

    def test_spoken_example_choices_are_real_words_with_verified_spellings(self):
        with (DATA_DIR / "hk-stroke-policy" / "examples.tsv").open(encoding="utf-8") as source:
            rows = list(csv.DictReader(source, delimiter="\t"))
        self.assertEqual(len(rows), sum(len(words) for words in SPELLING_EXAMPLES.values()))
        for char, examples in SPELLING_EXAMPLES.items():
            self.assertEqual(len(examples), len(set(examples.values())), char)
            for word, glyph in examples.items():
                with self.subTest(character=char, word=word):
                    self.assertEqual(word.count(char), 1)
                    self.assertTrue(word in stroke._ST_PHRASES or word in stroke._HK_PHRASES
                                    or word in stroke._LOCAL_PHRASES.get(char, {}))
                    self.assertEqual(stroke.display_character(char, word, "traditional"), glyph)
