"""Reviewed Hong Kong school spellings and meaning choices for spoken lookups."""

import csv
import re
from dataclasses import dataclass
from pathlib import Path

_DATA = Path(__file__).resolve().parents[2] / "data"


@dataclass(frozen=True)
class SpellingSense:
    glyph: str
    label: str
    gloss: str
    cues: tuple[str, ...]


def _load_common_spellings() -> dict[str, str]:
    with (_DATA / "hk-stroke-policy" / "policy.tsv").open(encoding="utf-8") as source:
        return {row["character"]: row["default"] for row in csv.DictReader(source, delimiter="\t")
                if row["mode"] == "common"}


def _load_senses() -> dict[str, dict[str, SpellingSense]]:
    senses = {}
    with (_DATA / "hk-stroke-senses.tsv").open(encoding="utf-8") as source:
        for line in source:
            if not line.strip() or line.startswith("#"):
                continue
            char, glyph, label, gloss, cues = line.rstrip("\n").split("\t")
            choices = senses.setdefault(char, {})
            if label in choices:
                raise ValueError(f"Duplicate Hong Kong spelling sense for {char}: {label}")
            choices[label] = SpellingSense(glyph, label, gloss, tuple(cues.split("|")))
    return senses


def _load_examples() -> dict[str, dict[str, str]]:
    examples = {}
    with (_DATA / "hk-stroke-policy" / "examples.tsv").open(encoding="utf-8") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            examples.setdefault(row["character"], {})[row["word"]] = row["glyph"]
    return examples


def _load_frames() -> dict[str, dict[str, list[re.Pattern]]]:
    frames = {}
    with (_DATA / "hk-stroke-sense-frames.tsv").open(encoding="utf-8") as source:
        for line in source:
            if not line.strip() or line.startswith("#"):
                continue
            char, label, pattern = line.rstrip("\n").split("\t")
            if label not in SPELLING_SENSES[char] or "TARGET" not in pattern:
                raise ValueError(f"Invalid Hong Kong spelling frame: {char} / {label}")
            frames.setdefault(char, {}).setdefault(label, []).append(re.compile(pattern.replace("TARGET", re.escape(char))))
    return frames


COMMON_HK_SPELLINGS = _load_common_spellings()
SPELLING_SENSES = _load_senses()
SPELLING_EXAMPLES = _load_examples()
SPELLING_FRAMES = _load_frames()
