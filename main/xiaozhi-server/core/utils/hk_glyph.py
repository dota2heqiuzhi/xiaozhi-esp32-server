"""Pick the Hong Kong school glyph for a simplified character in a word.

Deterministic only: the chat model decides which word and character the child
means; this module turns that answer into the glyph to show. Sources:
- OpenCC character and phrase tables (data/opencc, pinned by SHA256SUMS)
- OpenCC Hong Kong variants (e.g. 着 -> 着, 綫 -> 線)
- data/hk-stroke-policy/policy.tsv: reviewed common HK default per character
- _TRADITIONAL_VARIANTS: everyday words that pick one of several glyphs
"""

import csv
import re
from collections.abc import Collection, Mapping
from pathlib import Path

_DATA = Path(__file__).resolve().parents[2] / "data"
_OPENCC_DIR = _DATA / "opencc"


def _read_opencc(name: str) -> dict[str, tuple[str, ...]]:
    entries = {}
    with (_OPENCC_DIR / f"{name}.txt").open(encoding="utf-8") as dictionary:
        for line in dictionary:
            line = line.strip()
            if line and not line.startswith("#"):
                key, values = line.split("\t", 1)
                entries[key] = tuple(dict.fromkeys(values.split()))
    return entries


def _read_common_spellings() -> dict[str, str]:
    with (_DATA / "hk-stroke-policy" / "policy.tsv").open(encoding="utf-8") as source:
        return {row["character"]: row["default"] for row in csv.DictReader(source, delimiter="\t")
                if row["mode"] == "common"}


_ST_CHARACTERS = _read_opencc("STCharacters")
_TS_CHARACTERS = _read_opencc("TSCharacters")
_ST_PHRASES = _read_opencc("STPhrases")
_TS_PHRASES = _read_opencc("TSPhrases")
_HK_CHARACTERS = _read_opencc("HKVariants")
_COMMON_HK = _read_common_spellings()
# Hong Kong schools write 麵; OpenCC sometimes produces the equivalent 麪.
_SCHOOL_EQUIVALENTS = {"麪": "麵"}

# Everyday words that decide between several traditional glyphs.
_TRADITIONAL_VARIANTS = {
    "发": {"發": ("出发", "发现", "发烧", "发票", "发芽", "发生"),
           "髮": ("头发", "理发", "白发", "短发", "长发", "发型")},
    "后": {"後": ("以后", "后来", "后面", "前后", "最后", "后天"),
           "后": ("皇后", "王后", "太后", "天后")},
    "干": {"乾": ("干净", "干旱", "干燥", "饼干"),
           "幹": ("干活", "干部", "干什么", "能干", "树干"),
           "干": ("干涉", "干扰", "干支", "不相干")},
    "台": {"臺": ("台湾", "舞台", "阳台", "台阶"),
           "颱": ("台风",), "檯": ("台灯", "台面", "台球")},
    "面": {"面": ("面孔", "面对", "见面", "后面", "前面", "表面"),
           "麵": ("面条", "面包", "面粉", "拉面", "汤面", "牛肉面")},
    "只": {"只": ("只有", "只是", "只要", "只好"),
           "隻": ("一只", "两只", "三只", "船只")},
    "松": {"松": ("松树", "松果", "松鼠", "松林"),
           "鬆": ("放松", "轻松", "松开", "松软")},
    "获": {"獲": ("不劳而获", "获得", "获奖", "获胜", "捕获", "获救", "获益"),
           "穫": ("收获",)},
    "钟": {"鐘": ("时钟", "钟表", "闹钟", "钟声"),
           "鍾": ("姓钟", "钟子期")},
    "玩": {"玩": ("玩具", "玩耍", "好玩", "游玩", "玩游戏")},
    "具": {"具": ("玩具", "工具", "文具", "家具", "道具", "具有", "具体")},
    "广": {"廣": ("广州", "广东", "广告", "广播", "广场", "宽广")},
    "叙": {"敍": ("叙述", "叙事")},
    "启": {"啟": ("启用", "启示")},
    "粽": {"粽": ("粽子",)},
    "妆": {"粧": ("化妆", "化妆品")},
}
_LOCAL_PHRASES = {
    simple: {
        phrase: (phrase.replace(simple, variant),)
        for variant, phrases in variants.items() for phrase in phrases
    }
    for simple, variants in _TRADITIONAL_VARIANTS.items()
}

_HK_TO_STANDARD = {
    variant: standard for standard, variants in _HK_CHARACTERS.items()
    for variant in variants if len(standard) == len(variant) == 1
}
_TRAD_TO_SIMP = {
    character: choices[0] for character, choices in _TS_CHARACTERS.items()
    if len(character) == len(choices[0]) == 1
}
for _variant, _standard in _HK_TO_STANDARD.items():
    _TRAD_TO_SIMP.setdefault(_variant, _TRAD_TO_SIMP.get(_standard, _standard))
for _simplified, _variants in _TRADITIONAL_VARIANTS.items():
    _TRAD_TO_SIMP.update(dict.fromkeys(_variants, _simplified))
_SIMP_TRANSLATION = str.maketrans(_TRAD_TO_SIMP)

_HK_PHRASES: dict[str, set[str]] = {}
for _phrase, _choices in _read_opencc("HKVariantsPhrases").items():
    _HK_PHRASES.setdefault(_phrase.translate(_SIMP_TRANSLATION), set()).update(
        choice for choice in _choices if len(choice) == len(_phrase)
    )

_SINGLE_HAN = re.compile(r"[〇㐀-䶿一-鿿豈-﫿\U00020000-\U000323af]")


def is_han_character(value: str) -> bool:
    return isinstance(value, str) and bool(_SINGLE_HAN.fullmatch(value))


def to_simplified(value: str) -> str:
    return value.translate(_SIMP_TRANSLATION)


def _hk_character(character: str) -> str | None:
    choices = _HK_CHARACTERS.get(character, (character,))
    if character in choices:
        return character
    return choices[0] if len(choices) == 1 and len(choices[0]) == 1 else None


def _aligned_candidates(word, index, sources):
    for table, apply_hk_variant in sources:
        aligned = {choice[index] for choice in table.get(word, ()) if len(choice) == len(word)}
        if aligned:
            return {_hk_character(char) for char in aligned} if apply_hk_variant else aligned
    return set()


def _phrase_characters(context: str, character: str, *sources) -> set[str | None]:
    """Glyphs for the character from the longest known phrase around each occurrence."""
    result = set()
    for index, current in enumerate(context):
        if current != character:
            continue
        for length in range(len(context), 1, -1):
            first = max(0, index - length + 1)
            last = min(index, len(context) - length)
            candidates = set()
            for start in range(first, last + 1):
                candidates.update(_aligned_candidates(context[start:start + length], index - start, sources))
            if candidates:
                result.update(candidates)
                break
    return result


def _traditional(character: str, word: str) -> tuple[str, bool]:
    simplified = to_simplified(character)
    choices = _ST_CHARACTERS.get(simplified)
    if not choices:
        return character, False
    hk_choices = [c for c in dict.fromkeys(_hk_character(choice) for choice in choices) if c]
    context = to_simplified(word)
    matches = _phrase_characters(
        context, simplified,
        (_LOCAL_PHRASES.get(simplified, {}), True),
        (_HK_PHRASES, False),
        (_ST_PHRASES, True),
    )
    forms = {_SCHOOL_EQUIVALENTS.get(form, form) for form in matches if form}
    if len(forms) == 1:
        return forms.pop(), False
    if character in hk_choices and character != simplified:
        # The model already wrote a traditional glyph; keep it.
        return character, False
    if len(hk_choices) == 1:
        return _SCHOOL_EQUIVALENTS.get(hk_choices[0], hk_choices[0]), False
    default = _COMMON_HK.get(simplified) or (hk_choices[0] if hk_choices else character)
    return _SCHOOL_EQUIVALENTS.get(default, default), True


def _simplified(character: str, word: str) -> tuple[str, bool]:
    standard = _HK_TO_STANDARD.get(character, character)
    choices = _TS_CHARACTERS.get(character) or _TS_CHARACTERS.get(standard)
    if not choices:
        return to_simplified(character), False
    contextual = _phrase_characters(word, character, (_TS_PHRASES, False))
    if len(contextual) == 1:
        return contextual.pop(), False
    return choices[0], len(choices) > 1


def display_glyph(character: str, word: str = "", script: str = "traditional") -> tuple[str, bool]:
    """Return (glyph, guessed). guessed is True when the word did not decide
    between several glyphs and a common default was used."""
    if script == "simplified":
        return _simplified(character, word)
    return _traditional(character, word)


def display_word(word: str, script: str = "traditional") -> str:
    """Spell a whole word in the requested script, character by character in context."""
    return "".join(display_glyph(char, word, script)[0] if is_han_character(char) else char for char in word)
