"""Ground single-character writing requests in the user's utterance."""

import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from core.utils.stroke_spelling import COMMON_HK_SPELLINGS, SPELLING_EXAMPLES, SPELLING_FRAMES, SPELLING_SENSES

try:
    # Load pronunciation data once at service startup to avoid a cold first request.
    import pypinyin
except ImportError:
    pypinyin = None

_OPENCC_DIR = Path(__file__).resolve().parents[2] / "data" / "opencc"


def _read_opencc(name: str) -> dict[str, tuple[str, ...]]:
    entries = {}
    with (_OPENCC_DIR / f"{name}.txt").open(encoding="utf-8") as dictionary:
        for line in dictionary:
            line = line.strip()
            if line and not line.startswith("#"):
                key, values = line.split("\t", 1)
                entries[key] = tuple(dict.fromkeys(values.split()))
    return entries


_ST_CHARACTERS = _read_opencc("STCharacters")
_TS_CHARACTERS = _read_opencc("TSCharacters")
_ST_PHRASES = _read_opencc("STPhrases")
_TS_PHRASES = _read_opencc("TSPhrases")
_HK_CHARACTERS = _read_opencc("HKVariants")
# The school food spelling documented in data/hk-stroke-senses.md is 麵.
# OpenCC also uses the equivalent 麪 in the output of longer food phrases.
_SCHOOL_EQUIVALENTS = {"麪": "麵"}


# Each entry lists conventional spellings and phrases that identify one spelling.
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
    "获": {"獲": ("不劳而获", "而获", "获得", "获奖", "获胜", "捕获", "获救", "获益"),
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

# Canonical spellings for pronunciation and character indexes. This map must
# preserve the number of code points so original characters align with pinyin.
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

# HK spelling forms are indexed by the same canonical context as ASR text.
_HK_PHRASES = {}
for _phrase, _choices in _read_opencc("HKVariantsPhrases").items():
    _HK_PHRASES.setdefault(_phrase.translate(_SIMP_TRANSLATION), set()).update(
        choice for choice in _choices if len(choice) == len(_phrase)
    )

_HAN = r"[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]"
_SINGLE_HAN = re.compile(_HAN)
_TARGET = rf"(?:(?P<context>{_HAN}{{1,16}}?)(?:[的嘅][,、]?(?:[那这這嗰呢][个個])?|[个個]))?(?P<character>{_HAN})"
_SCRIPT = r"(?P<script>(?:繁|正|简|簡)[体體])"
_QUESTION = r"(?:(?:要|[应應][该該])?(?:怎[么麼麽样樣][写寫]|如何[写寫]|咋[写寫]|[点點](?:[样樣])?[写寫]))"
_ORDINAL = r"第[一二三四五六七八九1-9]|最[后後]一"
_TAIL = r"[吗嗎呢呀啊㗎吖咩]?"
_LEAD = (
    r"(?:(?:小智|你好)[,、]?)?"
    r"(?:(?:[请請][问問]?(?:一下)?|我想(?:知道|[请請]?[问問])|你知道|你能[告吿][诉訴]我)[,、]?)?"
)
_AMBIGUOUS_LETTER_QUESTION = re.compile(rf"{_LEAD}信{_QUESTION}{_TAIL}")
_QUERY_PATTERNS = tuple(re.compile(pattern) for pattern in (
    rf"{_LEAD}(?P<ordinal_context>{_HAN}{{2,16}}?)[的嘅]?(?P<position>{_ORDINAL})[个個]?字(?:[的嘅用]?{_SCRIPT}字?)?{_QUESTION}{_TAIL}",
    rf"{_LEAD}{_SCRIPT}字?的?{_TARGET}字?[,]?{_QUESTION}{_TAIL}",
    rf"{_LEAD}{_TARGET}字?(?:(?:的|嘅|用)?{_SCRIPT}字?)?[,]?{_QUESTION}{_TAIL}",
    rf"{_LEAD}{_TARGET}字?(?:的|嘅)?{_SCRIPT}字{_TAIL}",
    rf"{_LEAD}{_TARGET}字?(?:的|嘅)?[写寫]法{_TAIL}",
    rf"{_LEAD}{_TARGET}字?(?:的|嘅)?[笔筆](?:[顺順]|[画畫][顺順]序)(?:是什[么麼麽]|[怎點点][么麼麽]?[写寫])?{_TAIL}",
    rf"{_LEAD}教我[写寫](?:[一这這那][个個])?{_TARGET}字?{_TAIL}",
    rf"{_LEAD}(?:[写寫](?:一[个個])?|(?:[帮幫给給]我)?(?:想)?(?:看看?|睇[睇吓下]?)){_TARGET}字{_TAIL}",
))
_ASR_CHARACTER_SUFFIX = re.compile(
    rf"{_LEAD}{_TARGET}子(?:(?:的|嘅|用)?{_SCRIPT}字?)?[,]?{_QUESTION}{_TAIL}"
)
# Only recorded word/target pairs qualify for this otherwise ambiguous correction.
_ASR_CHARACTER_SUFFIX_TARGETS = {"洗衣机": "机"}

# Recorded ASR confusions supplement the tone-sensitive pronunciation dictionary.
_ASR_GROUPS = ("努弩怒", "龙笼隆", "友有", "龟归规", "获惑货或祸霍")
_QUOTES = str.maketrans("", "", "\"'“”‘’「」『』")
_BU_LAO_ER_HUO = re.compile(
    r"不[劳勞老牢][而尔爾](?:[,.。]而?)?([获獲穫惑货貨或祸禍霍])(?:\1(?=[的嘅]))?"
)

_UNSPECIFIED_CONTEXTS = frozenset({
    "词语", "句子", "句话", "成语", "名字", "课文", "生字", "这个词", "那个词", "这句话",
    "那句话", "这个成语", "那个成语", "这个句子", "那个句子", "这个名字", "那个名字",
})
_REFERENTIAL_CONTEXT = re.compile(
    r"^(?:刚才|刚刚|方才|上次|上一[个句段篇]|前面|之前|头先|頭先|"
    r"[我你您他她它咱](?:们)?(?:说|讲|念|读|写|提|[的嘅]|名字|刚才|刚刚)|"
    r"[这那哪呢嗰](?:[一二三四五两几]?[个件]|[句段篇本首张幅]))|"
    r"[的嘅](?:词语|成语|句子|名字|文章|课文|生字)$"
)
_SCHOOL_WORDS = (
    "課室", "課本", "練習簿", "圖書館", "書包", "操場", "小息", "文具盒", "默書",
    "努力", "恐龍", "燈籠", "試卷", "叔叔", "他們", "她們", "中文科", "功課",
)
_CANONICAL_SCHOOL_WORDS = frozenset(word.translate(_SIMP_TRANSLATION) for word in _SCHOOL_WORDS)
_CLARIFICATION_EXAMPLES = {
    "室": ("課室", "試卷"), "试": ("試卷", "課室"),
    "市": ("市場", "課室"),
    "书": ("圖書館", "叔叔"), "叔": ("叔叔", "圖書館"),
    "龙": ("恐龍", "玲瓏", "龍門", "燈籠"), "笼": ("燈籠", "恐龍"),
    "珑": ("玲瓏", "龍門"),
    "他": ("他們", "她們"), "她": ("她們", "他們"),
    "努": ("努力", "憤怒"), "怒": ("憤怒", "努力"),
    "货": ("貨物", "獲獎"), "祸": ("闖禍", "獲獎"),
    "档": ("檔案", "擋住"), "机": ("洗衣機", "雞蛋"),
    "历": ("日曆", "歷史"), "签": ("簽名", "抽籤"),
    "冲": ("沖茶", "衝刺"), "里": ("家裏", "公里"),
}
_NASAL_CONTEXTS = _CANONICAL_SCHOOL_WORDS | frozenset(
    word.translate(_SIMP_TRANSLATION)
    for examples in _CLARIFICATION_EXAMPLES.values() for word in examples
) | frozenset(word for words in _LOCAL_PHRASES.values() for word in words)
_NASAL_READING = re.compile(r"(?P<front>[a-züv]+n)(?P<back>g?)(?P<tone>[1-4])")
_FOLLOW_UP_PREFIXES = ("我说的是", "我想查", "就是说", "就是", "说的是", "是", "係")
_FOLLOW_UP_SUFFIXES = (
    "里面的", "裏面的", "裡面的", "里的", "裏的", "裡的", "的那个字", "嘅嗰个字",
    "那个字", "嗰个字", "呢个字", "那个", "嗰个", "呢个", "的", "嘅",
)
_FOLLOW_UP_PARTICLES = "啊呀呢啦喇喎囉啰㗎吖嘛啫"
_SHORT_WORD = re.compile(rf"{_HAN}{{2,8}}")
_TARGETLESS_QUESTION = re.compile(rf"{_LEAD}字{_QUESTION}{_TAIL}")
_FOLLOW_UP_TARGET = re.compile(
    rf"(?P<context>{_HAN}{{2,16}}?)[的嘅](?:[那这這嗰呢][个個])?(?P<character>{_HAN})字?"
)
_WRITING_CUE = re.compile(rf"{_QUESTION}|[写寫]法|[笔筆](?:[顺順]|[画畫][顺順]序)")
_ORDINAL_MARKER = re.compile(rf"(?P<position>{_ORDINAL})[个個]?字")
_WORD_MARKER = r"[这這那呢嗰](?:一)?[个個](?:[词詞](?:[语語])?|成[语語]|名字)"
_EXPLICIT_WORD_REFERENCE = re.compile(
    rf"(?:忘了|唔記得|[记記]不起|[说說]的是|[想要]查|[想要]看)"
    rf"(?P<word>(?:(?![的嘅]){_HAN}){{2,4}}?)(?={_WORD_MARKER}[的嘅]?(?:{_ORDINAL})[个個]?字)"
)
_LEARNING_WORD = r"(?:默[写寫書书]|[学學]了|念到|[读讀]到|看到|抄[写寫])"
_WORD_LEAD = re.compile(
    rf"(?:^|[,，。.!?！？;；:：]|{_LEARNING_WORD}|忘了|唔記得|"
    r"想(?:要|知道|看看?|[问問](?:一下)?)|[请請][问問](?:一下)?|教我|[记記]不起|"
    r"[说說]的是|[这這]个[词詞]是|我(?:在|要|[说說])|(?:简体|繁体)字?的?)$"
)
_NEGATED_LOOKUP = re.compile(r"(?:不想知道|不想问|(?:别|不要|不用)(?:告诉我|教我|给我看))")
_CLAUSE_END = re.compile(r"[。.!?！？;；]")
_LEARNING_CONTINUATION = re.compile(
    rf"[,，](?:我(?:又|而家|现在|現在)?)?(?:好想|想(?:要)?|[还還]想|要|忘了|唔記得)"
    rf"(?:知道|望[下吓]?|睇[下吓]?|看(?:看|一下)?|[问問](?:一[下吓])?)?(?:{_WORD_MARKER}[的嘅]?)?"
)
_REFER_TO_A_CHARACTER = re.compile(r"[这這那哪呢嗰](?:一)?[个個]?字")
_NAMED_TARGET = re.compile(rf"[的嘅](?:[这這那呢嗰][个個])?(?P<target>{_HAN})字")
_WHOLE_WORD_QUESTION = re.compile(
    rf"{_LEAD}(?P<word>{_HAN}{{2,8}}?)(?:[的嘅]?(?P<count>[两兩二三四五六七八2-8])[个個]?字)?"
    rf"(?:[的嘅用]?{_SCRIPT}字?)?{_QUESTION}{_TAIL}"
)
_COMPOSITION_WORDS = frozenset({"作文", "故事", "写信"})
_WORD_POSITION_REPLY = re.compile(
    rf"(?:(?P<word>{_HAN}{{2,8}}?)[的嘅]?)?"
    rf"(?P<position>{_ORDINAL}|[前后後]面(?:那|这|這|嗰|呢)?)[个個]?字?"
)
_PARTIAL_WORD_REPLY = re.compile(rf"(?P<fragment>{_HAN})[的嘅](?P<target>{_HAN})")
_AFFIRMATIVE_REPLY = frozenset({"对", "对的", "是", "是的", "没错", "嗯对", "係", "系", "啱"})
_NEGATIVE_REPLY = frozenset({"不对", "不是", "唔係", "唔系", "唔啱", "错了"})
_CORRECTION_LEAD = re.compile(r"^(?:不是|不对|唔係|唔系|唔啱)[,，、](?:是|係|系)?")
_REPLY_CLAUSES = re.compile(r"[,，、。.!！]+")
_REPLY_UNCERTAIN = re.compile(r"[?？]|还是|或者|也许|好像|[是对行可]不[是对行可]|不确定|不知道|[吗嘛么]|可能")
_POINTING = r"(?:(?:刚才|刚刚)?[这那](?:一?个)?(?:字)?)"
_ACCEPT_CLAUSE = re.compile(rf"(?:(?:嗯|对|对的|是的|没错|没问题)|(?:就?是|正是){_POINTING}|{_POINTING}没错)")
_DENY = r"(?:(?:我(?:说的?|要的|想查的)?|我说的字)?(?:不是|不要)|我不(?:是说|是要|想[看查要])|不对|错了)"
_DENY_CLAUSE = re.compile(rf"(?:都|也)?{_DENY}(?:说)?(?:{_POINTING})?")
_DENIED_REFERENT = re.compile(
    rf"(?:(?:刚才|刚刚|你(?:刚才|刚刚)?)(?:给|猜|找|说|选|显示)(?:我)?的)?(?:{_POINTING})?"
    r"(?:字?不对|(?:猜|找|选)?错了|不是我(?:想|说|要).{0,6}的(?:字)?|没找对)"
)
_REPEATED_ATTEMPT = re.compile(r"我(?:都|已经|刚才)?[问说找试]了?(?:好?几|[一二两三四五六七八九十0-9]+)[遍次]了?")
_REPLY_INDEX = re.compile(
    r"第(?P<number>[一二三四五六七八九1-9])|(?P<last>最后一?|末尾|结尾)|(?P<first>开头|最前面?)"
    r"|(?P<side>[前后][面边])"
)
_POSITIVE_LEAD = re.compile(
    r"(?:我(?:说的|想[写看查选要的]+|要[看查的]*|选的?)|应该|其实|就是|是|要|选|看|查|请给我看|排在|[这那]个词里的|[这那]个词的)*"
)
_INDEX_END = re.compile(r"[个位]?的?(?:[这那]?一?个)?字?")
_CHOICE_SIGNAL = re.compile(r"(?:想|要|[帮给]我).{0,6}[看查写找选瞧]|选|排在")
_POINTED_ORDINAL = re.compile(r"[看查写找选瞧]{1,2}(?:一下)?[这那]个(?:词里?的?|字|排在)$")
_AFFIRM_SIGNAL = re.compile(r"(?:猜|选|找|说)(?:对了?|得对)|正是|就是|没(?:有)?(?:猜|选|找|说)?错")
_NEG_SIGNAL = re.compile(r"不|没|别|错|唔")
_NEW_TOPIC = re.compile(r"故事|天气|笑话|小朋友|同学|比赛|音乐|歌|算术|作[文业]|[叫告]诉|换个话题")
_WORD_MEANING_LEAD = re.compile(
    r"^(?:(?:我(?:想查|想问|要找|说|指)的(?:那个)?[词字]?|这个词的意思)是|我的意思是|我是指|就是)"
)
_WORD_MEANING_END = re.compile(r"的(?:[这那](?:个|种)(?:词语?|字|东西|地方|动物|植物|工具|物品)|那种)$")
_DIFFERENT_REQUEST = re.compile(r"换个话题|[给帮]我(?:讲|唱|算)|讲个?故事|(?:想|要)听|(?:不要|不想|不用|别)查|还是|或者")
_SWITCH_WORD = re.compile(r"^(?:换(?:一?个词[,，]?|成)|我(?:说|指|想查)的是|我想查|我换个词[,，]?)")
_END_LOOKUP = frozenset({"不要", "不用", "算了", "再见", "好了", "好的", "谢谢", "不查了", "知道了", "不是"})
_RECENT_WORD_FILLER = re.compile(r"^[我你您他她它咱]们?(?:把|想|要|会|在|去|不|给|跟|和)|[啊呢了]$")
_RECENT_NEGATION = re.compile(r"(?:不要|不想|不是|不必|不用|并非|没有|别|没|唔)")
_HAN_RUN = re.compile(rf"{_HAN}+")
_INDEX_WORDS = "一二三四五六七八九"
GENERIC_CLARIFICATION = "刚才我没听清，你能再说一遍吗？"


@dataclass(frozen=True)
class StrokeClarification:
    character: str
    script: str
    examples: tuple[str, ...]
    word: str = ""
    proposed_character: str = ""
    attempts: int = 0
    rejected: frozenset[tuple[str, str]] = frozenset()
    displayed: bool = False
    from_explanation: bool = False
    repeated_rejection: bool = False
    repeat_utterance: bool = False
    unresolved_spelling_context: str = ""
    sense_options: tuple[str, ...] = ()
    displayed_sense: str = ""
    declined_sense_options: bool = False

    @property
    def prompt(self) -> str:
        if self.declined_sense_options:
            return "好，那你换一个带这个字的词说说吧。"
        if self.sense_options:
            prefix = f"我听到的是「{self.unresolved_spelling_context}」。" if self.unresolved_spelling_context else ""
            meanings = SPELLING_SENSES.get(to_simplified(self.character))
            if self.attempts > 1:
                return f"「{self.unresolved_spelling_context or self.character}」的写法还没查准。你能换个词说说吗？"
            if not meanings:
                examples = "，还是".join(f"「{word}」" for word in self.sense_options)
                if self.attempts:
                    return f"{prefix}你可以选一个词，比如「{self.sense_options[0]}」，也可以换个词。"
                return f"{prefix}你想看哪个词里的写法，{examples}？"
            labels = [meanings[key].gloss for key in self.sense_options]
            if len(labels) == 1:
                if self.attempts:
                    return f"{prefix}如果是{labels[0]}，说「对」就行。你也可以告诉我别的意思。"
                return f"{prefix}你说的是{labels[0]}的意思吗？"
            if self.attempts:
                return f"{prefix}你可以选一个意思，{'，还是'.join(labels)}？"
            return f"{prefix}你指的是{'，还是'.join(labels)}？"
        if self.unresolved_spelling_context:
            if self.attempts:
                return f"「{self.unresolved_spelling_context}」我听清了，这里的写法我还没查准。"
            return f"我听到的是「{self.unresolved_spelling_context}」。这个字有几种写法，你能再组一个意思相近的词吗？"
        if self.repeat_utterance:
            if self.attempts:
                return "我还是没听清，能换个带这个字的词说说吗？"
            return GENERIC_CLARIFICATION
        if self.word:
            label = _word_label(self.word, self.script)
            if self.repeated_rejection:
                return f"我又听成了{label}。你可以说第几个字，或者给我一个不一样的词。"
            if self.proposed_character and self.proposed_character in self.word:
                index = self.word.index(self.proposed_character)
                if self.from_explanation:
                    return f"按你说的用法，是想看{label}的第{_INDEX_WORDS[index]}个字吗？"
                return f"你是想看{label}的第{_INDEX_WORDS[index]}个字吗？"
            if any(word == to_simplified(self.word) for word, _ in self.rejected):
                return f"如果还是{label}，你想看第几个字？也可以说另一个词。"
            if len(self.word) == 2:
                if self.attempts:
                    return f"可以说第一个，或者第二个。你想看{label}的哪个字？"
                return f"你想看{label}的第一个字，还是第二个字？"
            return f"你想看{label}的第几个字？"
        if self.attempts > 2:
            return "也可以换个包含这个字的词，或者先问别的字。"
        if self.attempts > 1:
            return "可以先说这个词里的另一个字，或慢一点说完整的词。"
        if self.attempts:
            return "可以慢一点说完整的词，也可以说想查的是词里第几个字。"
        if self.examples:
            return f"你说的是{'，还是'.join(self.examples[:2])}？说词就可以。"
        if not self.character:
            return "你想查哪个字？可以说完整的词，再说是第几个字。"
        return "你想查哪个字？说完整的词就可以。"


def is_han_character(value: str) -> bool:
    return bool(_SINGLE_HAN.fullmatch(value))


def to_simplified(value: str) -> str:
    return value.translate(_SIMP_TRANSLATION)


def _phrase_characters(
    context: str, character: str, *sources: tuple[Mapping[str, Collection[str]], bool],
    fallback: str | None = None,
) -> set[str | None]:
    """Find the longest evidence spanning each occurrence of the requested character."""
    result = set()
    for index, current in enumerate(context):
        if current != character:
            continue
        for length in range(len(context), 1, -1):
            first = max(0, index - length + 1)
            last = min(index, len(context) - length)
            candidates = set()
            for start in range(first, last + 1):
                word = context[start:start + length]
                candidates.update(_aligned_candidates(word, index - start, sources))
            if candidates:
                result.update(candidates)
                break
        else:
            if fallback is None:
                return set()
            result.add(fallback)
    return result


def _aligned_candidates(word, index, sources):
    for table, apply_hk_variant in sources:
        aligned = {choice[index] for choice in table.get(word, ()) if len(choice) == len(word)}
        if aligned:
            # Candidate sources are in precedence order only for the same word.
            return {_hk_character(char) for char in aligned} if apply_hk_variant else aligned
    return set()


def _hk_character(character: str) -> str | None:
    choices = _HK_CHARACTERS.get(character, (character,))
    if character in choices:
        return character
    return choices[0] if len(choices) == 1 and len(choices[0]) == 1 else None


def _simplified_display(character: str, context: str) -> str | None:
    standard = _HK_TO_STANDARD.get(character, character)
    choices = _TS_CHARACTERS.get(character) or _TS_CHARACTERS.get(standard)
    if not choices:
        return to_simplified(character)
    contextual = _phrase_characters(context, character, (_TS_PHRASES, False))
    if contextual:
        return next(iter(contextual)) if len(contextual) == 1 else None
    # The reverse dictionary lists the normal simplified form first and
    # the phrase dictionary overrides it for uses such as 乾坤.
    return choices[0]


def display_character(character: str, context_phrase: str, script: str, sense: str = "") -> str | None:
    """Resolve spelling using known words for one-to-many mappings."""
    if script == "simplified":
        return _simplified_display(character, context_phrase)

    choices = _ST_CHARACTERS.get(character)
    if not choices:
        return character

    context = to_simplified(context_phrase)
    hk_choices = {_hk_character(choice) for choice in choices}
    default = next(iter(hk_choices)) if len(hk_choices) == 1 else COMMON_HK_SPELLINGS.get(character)
    if len(hk_choices) > 1 and re.search(r"姓氏?|古[籍字文]|异体|人名|地名", context):
        default = None
    if sense and (meaning := SPELLING_SENSES.get(character, {}).get(sense)):
        default = meaning.glyph
    matches = _phrase_characters(
        context, character,
        (_LOCAL_PHRASES.get(character, {}), True),
        (_HK_PHRASES, False),
        (_ST_PHRASES, True),
        fallback=default,
    )
    if matches:
        school_forms = {_SCHOOL_EQUIVALENTS.get(form, form) for form in matches}
        if (len(school_forms) > 1 and context.count(character) == 1 and sense
                and (meaning := SPELLING_SENSES.get(character, {}).get(sense)) and meaning.glyph in school_forms):
            return meaning.glyph
        return next(iter(school_forms)) if len(school_forms) == 1 else None
    return _SCHOOL_EQUIVALENTS.get(default, default)


def variant_examples(character: str) -> tuple[str, ...]:
    examples = []
    for variant, phrases in _TRADITIONAL_VARIANTS.get(character, {}).items():
        word = phrases[0]
        examples.append("".join(
            variant if char == character else (display_character(char, word, "traditional") or char)
            for char in word
        ))
    return tuple(examples)


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    return "".join(normalized.split()).strip(".!?。！？")


def _stroke_request(text: str, *, spoken: bool) -> re.Match | None:
    if not isinstance(text, str) or len(text) > 100:
        return None
    normalized = _normalize(text)
    if _AMBIGUOUS_LETTER_QUESTION.fullmatch(normalized):
        return None
    if spoken:
        normalized = _BU_LAO_ER_HUO.sub(_restore_idiom, normalized)
    for pattern in _QUERY_PATTERNS:
        match = pattern.fullmatch(normalized)
        if match:
            return match
    if spoken and (match := _ASR_CHARACTER_SUFFIX.fullmatch(normalized)):
        # ASR can hear the spoken marker 字 as 子. Keep real words such as 椅子 intact.
        context = to_simplified(match["context"] or "")
        character = to_simplified(match["character"])
        if _ASR_CHARACTER_SUFFIX_TARGETS.get(context) == character:
            return match
    return None


def looks_like_stroke_query(text: str, *, spoken: bool = False) -> bool:
    """Recognize the query structure even when its target needs clarification."""
    return _stroke_request(text, spoken=spoken) is not None or _whole_word_request(text) is not None


def _lookup_utterance(text: str) -> str | None:
    if not isinstance(text, str) or len(text) > 180:
        return None
    utterance = _normalize(text)
    return None if _NEGATED_LOOKUP.search(to_simplified(utterance)) else utterance


def _has_writing_target(utterance: str) -> bool:
    return bool(
        _ORDINAL_MARKER.search(utterance) or _REFER_TO_A_CHARACTER.search(utterance)
        or _NAMED_TARGET.search(utterance)
    )


def needs_stroke_candidate(text: str, *, spoken: bool = False) -> bool:
    """Recognize a likely lookup for subtitle status without resolving the character."""
    utterance = _lookup_utterance(text)
    if utterance is None:
        return False
    if _stroke_request(text, spoken=spoken) is not None or _whole_word_request(utterance) is not None:
        return True
    canonical = to_simplified(utterance)
    return bool(_WRITING_CUE.search(canonical) and _has_writing_target(canonical))


def _requested_script(groups: dict) -> str:
    return "simplified" if (groups.get("script") or "").startswith(("简", "簡")) else "traditional"


def _whole_word_request(text: str, *, suggested_word: str = "", spoken: bool = False) -> StrokeClarification | None:
    if not isinstance(text, str) or len(text) > 100:
        return None
    match = _WHOLE_WORD_QUESTION.fullmatch(_normalize(text))
    if match is None:
        return None
    word = match["word"]
    canonical = to_simplified(word)
    if not _is_named_word(canonical):
        return None
    count = match["count"]
    if count:
        if len(word) != _position_index(count):
            return None
    else:
        local_word = canonical in _NASAL_CONTEXTS or canonical == "烤箱"
        # Repeating a garbled transcript in the tool arguments doesn't make
        # it a spoken word worth offering back to the child.
        model_word = word == suggested_word and (not spoken or _in_lookup_lexicon(canonical))
        if canonical in _COMPOSITION_WORDS or not (local_word or model_word):
            return None
    return StrokeClarification("", _requested_script(match.groupdict()), (), word=word)


def _word_label(word: str, script: str) -> str:
    return "".join(display_character(char, word, script) or char for char in word)


def get_stroke_clarification(text: str, *, spoken: bool = False) -> StrokeClarification | None:
    if whole_word := _whole_word_request(text):
        return whole_word
    match = _stroke_request(text, spoken=spoken)
    if match:
        return _clarification_for_match(text, match, spoken)
    if spoken and (utterance := _lookup_utterance(text)) and _WRITING_CUE.search(utterance):
        script = "simplified" if "简体" in to_simplified(utterance) else "traditional"
        return StrokeClarification("", script, (), repeat_utterance=True)
    return None


def _clarification_for_match(text: str, match: re.Match, spoken: bool) -> StrokeClarification:
    groups = match.groupdict()
    script = _requested_script(groups)
    if "position" in groups or (spoken and _TARGETLESS_QUESTION.fullmatch(_normalize(text))):
        return StrokeClarification("", script, ())
    return _character_clarification(groups["character"], script)


def _character_clarification(character: str, script: str) -> StrokeClarification:
    simplified = to_simplified(character)
    examples = _CLARIFICATION_EXAMPLES.get(simplified) or variant_examples(simplified)
    return StrokeClarification(character, script, examples)


def _restore_idiom(match: re.Match) -> str:
    phrase = match.group()
    return phrase if phrase in {"不劳而获", "不勞而獲"} else "不劳而获"


def _nasal_alternatives(readings: Collection[str]) -> set[str]:
    return {
        f"{match['front']}{'' if match['back'] else 'g'}{match['tone']}"
        for reading in readings if (match := _NASAL_READING.fullmatch(reading))
    }


def _pronunciation_candidates(character: str, context: str, *, check_nasals: bool) -> tuple[set[str], set[str], set[str]]:
    if pypinyin is None:
        return set(), set(), set()

    def pronunciations(text: str) -> list[list[str]]:
        return pypinyin.pinyin(
            to_simplified(text), style=pypinyin.Style.TONE3, heteronym=True,
            neutral_tone_with_five=True, errors=list,
        )

    target_readings = set(pronunciations(character)[0])
    target_syllables = {reading.rstrip("12345") for reading in target_readings}
    nasal_readings = _nasal_alternatives(target_readings) if check_nasals else set()
    exact_matches, syllable_matches, nasal_matches = set(), set(), set()
    for char, readings in zip(context, pronunciations(context)):
        if target_readings.intersection(readings):
            exact_matches.add(char)
        elif any(reading.rstrip("12345") in target_syllables for reading in readings):
            syllable_matches.add(char)
        if nasal_readings.intersection(readings):
            nasal_matches.add(char)
    return exact_matches, syllable_matches, nasal_matches


def _known_homophones(character: str) -> str:
    return next((group for group in _ASR_GROUPS if character in group), "")


def _resolve_context_character(character: str, context: str, spoken: bool) -> str | None:
    if character in context and not spoken:
        return character

    simplified = to_simplified(character)
    equivalent = {char for char in context if to_simplified(char) == simplified}
    if equivalent and not spoken:
        return next(iter(equivalent)) if len(equivalent) == 1 else None

    group = _known_homophones(simplified)
    candidates = equivalent | {char for char in context if to_simplified(char) in group}
    canonical_context = to_simplified(context)
    exact_matches, syllable_matches, nasal_matches = _pronunciation_candidates(
        character, context, check_nasals=spoken and canonical_context in _NASAL_CONTEXTS,
    )
    candidates.update(exact_matches)
    if not candidates:
        candidates = nasal_matches
        if canonical_context in _CANONICAL_SCHOOL_WORDS:
            candidates.update(syllable_matches)
    return next(iter(candidates)) if len(candidates) == 1 else None


def parse_stroke_query(text: str, *, spoken: bool = False) -> dict[str, str] | None:
    """Resolve a single-character request, requiring unique evidence for speech."""
    if _whole_word_request(text):
        return None
    match = _stroke_request(text, spoken=spoken)
    result = _parse_stroke_match(match, spoken) if match else None
    return result if isinstance(result, dict) else None


def _parse_stroke_match(match: re.Match, spoken: bool) -> dict[str, str] | StrokeClarification | None:
    groups = match.groupdict()
    script = _requested_script(groups)
    if position := groups.get("position"):
        context = groups["ordinal_context"]
        character = _ordinal_character(context, position)
    else:
        character = groups["character"]
        context = groups["context"] or ""
        if not context:
            return {"character": character, "context_phrase": "", "script": script}
        if spoken and len(context) < 2:
            return None
        character = _resolve_context_character(character, context, spoken)
    if character is None:
        return None
    return _resolved_args(character, context, script) or StrokeClarification(
        character, script, variant_examples(character), unresolved_spelling_context=context,
    )


def _is_named_word(context: str) -> bool:
    return context not in _UNSPECIFIED_CONTEXTS and not _REFERENTIAL_CONTEXT.search(context)


def _ordinal_character(context: str, position: str) -> str | None:
    if not _is_named_word(to_simplified(context)):
        return None
    if position.startswith(("最", "后", "後")):
        return context[-1]
    index = 0 if position.startswith("前") else _position_index(position[1]) - 1
    return context[index] if index < len(context) else None


def _position_index(number: str) -> int:
    if number.isdigit():
        return int(number)
    return 2 if number in "两兩" else _INDEX_WORDS.index(number) + 1


def _model_spelling_correction(
    request: re.Match, candidate: str, word: str, *, confirm_only: bool,
) -> dict[str, str] | StrokeClarification | None:
    """Check the model's correction against the separately spoken word and target."""
    parts = request.groupdict()
    heard_word = to_simplified(parts.get("context") or "")
    heard_target = parts.get("character") or ""
    if (word == heard_word or not _SHORT_WORD.fullmatch(word)
            or len(heard_word) != len(word) or not is_han_character(candidate)
            or not _is_named_word(heard_word) or not _is_named_word(word)):
        return None
    target = to_simplified(candidate)
    if word.count(target) != 1 or _resolve_context_character(heard_target, word, spoken=True) != target:
        return None
    changes = [i for i, char in enumerate(heard_word) if char != word[i]]
    if len(changes) == len(word) or pypinyin is None:
        return None
    # Use the candidate word's *contextual* readings (including tone), so a
    # polyphonic character's unrelated reading cannot justify a substitution.
    readings = pypinyin.pinyin(word, style=pypinyin.Style.TONE3, neutral_tone_with_five=True)
    for i in changes:
        heard = pypinyin.pinyin(heard_word[i], style=pypinyin.Style.TONE3,
                                heteronym=True, neutral_tone_with_five=True)
        if not set(heard[0]).intersection(readings[i]):
            return None
    script = _requested_script(parts)
    confirmed = _resolved_args(target, word, script)
    if confirmed is None:
        return None
    if (not confirm_only and len(word) >= 3 and len(changes) == 1
            and _in_lookup_lexicon(word) and not _in_lookup_lexicon(heard_word)):
        return confirmed
    return StrokeClarification(heard_target, script, (), word=word, proposed_character=target)


def spelling_hint(text: str, previous: StrokeClarification | None, spoken: bool) -> str:
    """Expose only the relevant meanings in the existing model call."""
    request = _stroke_request(text, spoken=spoken)
    target = ""
    if request:
        parsed = _parse_stroke_match(request, spoken)
        if isinstance(parsed, dict):
            if parsed["context_phrase"] or parsed["script"] == "simplified":
                return ""
            target = parsed["character"]
        elif isinstance(parsed, StrokeClarification):
            target = parsed.character
    elif previous and previous.sense_options:
        target = previous.character
    elif (utterance := _lookup_utterance(text)) and _WRITING_CUE.search(utterance):
        named = _NAMED_TARGET.search(utterance)
        target = named["target"] if named else ""
    choices = SPELLING_SENSES.get(to_simplified(target))
    if not choices:
        return ""
    options = "；".join(f"{key}（{choice.gloss}）" for key, choice in choices.items())
    return (f"查「{target}」可选的 sense 标签：{options}。只有一种合理理解时才选标签，"
            "evidence 原样引用本轮表明动作或对象的完整短语。只有一个音、对象太笼统或意思有冲突时留空。")


_SENSE_AMBIGUITY = re.compile(r"还是|或者|不是|并非|不确定|不知道|没(?:有)?[说选]|别[查说选]|不想查|不要[查说选]")
_SENSE_CLAUSE_BREAK = re.compile(r"[,，。;；]|的时候|之后|之前|以后|然后|接下来|接着又|与此同时")
_PRIOR_ACTION = re.compile(r"[拿握提带端捧抱喝吃做看听玩](?:着|完|了).+$")
_SENSE_FILLER = re.compile(
    r"这个|那个|这里|那里|东西|什么|怎么|一个|一下|一种|有人|有个|有点|刚才|今天|昨天|明天|"
    r"我想|想要|可以|好像|说的|我们|他们|她们|大家|小明|老师说|例子|词语|词组|意思|名字|人名|"
    r"[的是了着过把在给和与也又都很我你他她它们这那几某第个种甲乙丙丁一二三四五六七八九十]"
)


def _sense_clarification(state: StrokeClarification) -> StrokeClarification:
    char = to_simplified(state.character)
    choices = SPELLING_SENSES.get(char, {})
    if not choices and state.unresolved_spelling_context:
        choices = SPELLING_EXAMPLES.get(char, {})
    if state.script == "traditional" and len(choices) >= 2:
        return replace(state, sense_options=tuple(choices)[:3])
    return state


def _meaning_lookup(
    state: StrokeClarification, source: str, candidate: str, sense: str, evidence: str, *,
    suggested_word: str = "", follow_up: bool = False,
) -> dict | StrokeClarification:
    """Bind a reviewed sense to a quoted clue in the child's actual phrase."""
    state = _sense_clarification(state)
    char = to_simplified(state.character)
    choices = SPELLING_SENSES.get(char, {})
    proposed = choices.get(sense) if isinstance(sense, str) else None
    if not proposed or not isinstance(evidence, str) or not evidence or len(evidence) > 180:
        return state
    if not isinstance(candidate, str) or candidate not in (state.character, char, proposed.glyph):
        return state

    heard = to_simplified(_normalize(source))
    cited = to_simplified(_normalize(evidence))
    word = to_simplified(state.unresolved_spelling_context)
    if (not cited or cited not in heard or _SENSE_AMBIGUITY.search(heard)
            or suggested_word and suggested_word != char and suggested_word not in word
            or not follow_up and (word.count(char) != 1 or word not in heard)):
        return state
    scope = heard if follow_up else word
    # A clue in an adjoining action can describe a different object. Keep
    # the clause that contains the target, even if the model quoted both.
    clauses = _SENSE_CLAUSE_BREAK.split(scope)
    if len(clauses) > 1:
        relevant = [clause for clause in clauses if char in clause]
        if len(relevant) != 1:
            return state
        scope = relevant[0]
    if scope in cited:
        cited = scope
    if cited not in scope:
        return state

    # A word can occur in many new sentences. Check its meaning-bearing clue
    # independently of the whole expression and of the model's chosen label.
    before, target, after = scope.partition(char)
    clue_scope = target + after if target and _PRIOR_ACTION.search(before) else scope
    matched = {key for key, item in choices.items() if any(cue in clue_scope for cue in item.cues)}
    quoted_support = any(cue in cited and cue in clue_scope for cue in proposed.cues)
    for key, patterns in SPELLING_FRAMES.get(char, {}).items():
        for pattern in patterns:
            if match := pattern.search(scope):
                matched.add(key)
                if (key == sense and _SENSE_FILLER.sub("", cited.replace(char, ""))
                        and (cited in match[0] or match[0] in cited)):
                    quoted_support = True
    if matched - {sense}:
        return state
    if matched and quoted_support:
        return _resolved_args(char, state.unresolved_spelling_context, state.script, sense=sense) or state
    # A novel object alone can fit both meanings. Use the model's grounded
    # suggestion in a yes/no question rather than committing to a glyph.
    independent = _SENSE_FILLER.sub(" ", cited.replace(char, " "))
    informative = any(len(chunk.group()) >= 2 for chunk in _HAN_RUN.finditer(independent))
    if (not matched and informative and not follow_up
            and _is_named_word(cited) and not _REFER_TO_A_CHARACTER.search(cited)
            and not _RECENT_NEGATION.search(cited)):
        return replace(state, sense_options=(sense,))
    return state


def spelling_reply(text: str, state: StrokeClarification, candidate: str, sense: str, evidence: str):
    """Resolve a reply only against the meaning options actually spoken."""
    if not state.sense_options or len(text) > 100:
        return None
    reply = to_simplified(_normalize(text))
    if _REPLY_UNCERTAIN.search(to_simplified(text)) or _DIFFERENT_REQUEST.search(reply):
        return None
    if re.search(r"不对|不是|不要|不选|不想|不用|别[说选]|猜错|没(?:有)?[选说要]|不.{0,3}这个", reply):
        # A denial cannot authorize the other glyph. An explicit correction
        # can describe it: “不是泡东西，是向前跑的那个。”
        corrected = re.fullmatch(r"[^,，。!?！？]*(?:不对|不是|不要|不选|没选|没说)[^,，。!?！？]*(?:[,，]|而是)"
                                 r"(?:我指的是|我说的是|我想选|而是|是)?(.+)", reply)
        if not corrected or re.search(r"不|别|错", corrected[1]):
            return replace(state, sense_options=(), declined_sense_options=True)
        reply = corrected[1]
        text = reply
        if isinstance(evidence, str) and reply in to_simplified(_normalize(evidence)):
            evidence = reply
    # Do not attach the previous glyph to new small talk that merely
    # contains one of its clue words (e.g. “我今天喝的奶粉很好喝”).
    if re.search(r"^(?:今天|昨天|明天|其实我|我(?:还有|还想|有|家|今天|喜欢|刚)|他[们说]|她[们说])", reply):
        return None
    choice = _choice_text(reply)
    char = to_simplified(state.character)
    examples = SPELLING_EXAMPLES.get(char, {}) if char not in SPELLING_SENSES else {}
    if len(state.sense_options) == 1 and state.attempts <= 1 and choice in _AFFIRMATIVE_REPLY:
        selected = state.sense_options[0]
    elif match := re.fullmatch(r"(?:我(?:说的是|想选|要|选)|是)?第([一二三123])(?:个|种)(?:意思|才是)?", choice or ""):
        index = _position_index(match[1]) - 1
        if index >= len(state.sense_options):
            return None
        selected = state.sense_options[index]
    elif examples:
        selected = next((key for key in state.sense_options if re.fullmatch(
            rf"(?:就?是|像|我说的是|是指)?{re.escape(key)}(?:的写法|里的那个|那个)?", choice or ""
        )), "")
        if not selected:
            return None
    else:
        literal = re.sub(r"^(?:我指的是|我说的是|就是|是指|是)", "", choice or "")
        literal = re.sub(r"(?:的那种|的那个|的意思|那个|那种|的)$", "", literal)
        glossary = SPELLING_SENSES.get(char, {})
        picked = [key for key in state.sense_options if len(_SENSE_FILLER.sub("", literal)) >= 2
                  and (literal in glossary[key].gloss or literal in key)]
        if len(picked) == 1:
            selected = picked[0]
        elif (sense and not _SENSE_AMBIGUITY.search(reply)
              and (len(reply) <= 6 or re.search(r"^(?:我指|我说|我的意思|就是|是指|用来|是用)|的(?:那个|那种|意思)$", reply))):
            result = _meaning_lookup(state, text, candidate, sense, evidence, follow_up=True)
            return result if isinstance(result, dict) else None
        else:
            return None
    if selected in examples:
        args = _resolved_args(char, selected, state.script)
        return args if args and display_character(**args) == examples[selected] else None
    context = state.unresolved_spelling_context
    if to_simplified(context).count(char) != 1:
        context = ""
    return _resolved_args(char, context, state.script, sense=selected)


def verify_stroke_candidate(
    text: str, character: str, context_phrase: str = "", *,
    spoken: bool = False, allow_empty_candidate: bool = False, confirmation_word: str = "",
    shown: StrokeClarification | None = None, sense: str = "", evidence: str = "",
) -> dict[str, str] | StrokeClarification | None:
    """Confirm a model-suggested character using only evidence in this utterance."""
    utterance = _lookup_utterance(text)
    if utterance is None:
        return None
    candidate = _normalize(character) if isinstance(character, str) and len(character) <= 8 else ""
    suggested_word = _normalize(context_phrase) if isinstance(context_phrase, str) and len(context_phrase) <= 24 else ""
    # Only a real model tool call may identify a bare word outside the local vocabulary.
    if whole_word := _whole_word_request(utterance, suggested_word=suggested_word if allow_empty_candidate else "",
                                         spoken=spoken):
        return whole_word
    if spoken:
        suggested_word = _BU_LAO_ER_HUO.sub(_restore_idiom, suggested_word)
    suggested_word = to_simplified(suggested_word)

    request = _stroke_request(text, spoken=spoken)
    has_word_evidence = request is not None or bool(suggested_word)
    if request is not None:
        clarification = _clarification_for_match(text, request, spoken)
        if spoken and candidate:
            guess = confirmation_word if isinstance(confirmation_word, str) and confirmation_word else suggested_word
            correction = _model_spelling_correction(request, candidate, to_simplified(guess),
                                                     confirm_only=bool(confirmation_word))
            if correction is not None:
                return correction
        confirmed = _parse_stroke_match(request, spoken)
        if isinstance(confirmed, StrokeClarification):
            return _meaning_lookup(confirmed, text, candidate, sense, evidence, suggested_word=suggested_word)
        if not confirmed:
            return clarification
        if spoken and not confirmed["context_phrase"]:
            # A fresh, bare syllable cannot pick a homophone. A repeated lookup
            # may refer to the glyph the device just acknowledged displaying.
            target = to_simplified(confirmed["character"])
            if (shown and shown.displayed and target == to_simplified(shown.proposed_character)
                    and not _TARGETLESS_QUESTION.fullmatch(utterance)):
                prior_word = to_simplified(shown.word)
                if (not confirmation_word and candidate and to_simplified(candidate) == target
                        and suggested_word == prior_word and allow_empty_candidate):
                    return _resolved_args(shown.proposed_character, shown.word, confirmed["script"], sense=shown.displayed_sense)
                if suggested_word in {"", target, prior_word} and (not candidate or to_simplified(candidate) == target):
                    return StrokeClarification(confirmed["character"], confirmed["script"], (),
                                               word=shown.word, proposed_character=shown.proposed_character,
                                               displayed_sense=shown.displayed_sense)
            return _sense_clarification(clarification)
        # A complete structured request supplies its own word. Do not use
        # expanded or guessed context from the model in the resulting lookup.
        heard_character = request.groupdict().get("character", "")
    else:
        if spoken:
            utterance = _BU_LAO_ER_HUO.sub(_restore_idiom, utterance)
        grounded = _confirm_named_word(utterance, suggested_word, spoken)
        if isinstance(grounded, StrokeClarification) and grounded.unresolved_spelling_context:
            return _meaning_lookup(grounded, text, candidate, sense, evidence, suggested_word=suggested_word)
        if isinstance(grounded, StrokeClarification) or grounded is None:
            return grounded
        confirmed, heard_character = grounded
        clarification = _character_clarification(confirmed["character"], confirmed["script"])

    glyph = display_character(**confirmed)
    canonical = to_simplified(confirmed["character"])
    if allow_empty_candidate and not candidate and glyph and confirmed["context_phrase"] and has_word_evidence:
        return confirmed
    if not is_han_character(candidate) or glyph is None:
        return clarification
    if candidate in {glyph, confirmed["character"], canonical}:
        return confirmed
    if spoken and confirmed["context_phrase"] and to_simplified(candidate) == canonical:
        # The spoken target and its word were independently resolved. The
        # model may have identified that character but spelled the other sense.
        return confirmed
    # The parser has already resolved the heard character in its exact word.
    # Let the model repeat that transcription, without accepting a third glyph.
    if spoken and heard_character and candidate in {heard_character, to_simplified(heard_character)}:
        return confirmed
    if spoken and to_simplified(candidate) in _known_homophones(canonical):
        if _resolve_context_character(candidate, confirmed["context_phrase"], True) == confirmed["character"]:
            return confirmed
    return clarification


def _confirm_named_word(
    utterance: str, word: str, spoken: bool,
) -> tuple[dict[str, str], str] | StrokeClarification | None:
    """Ground a longer request in a literal word plus an explicit target or position."""
    canonical = to_simplified(utterance)
    cues = list(_WRITING_CUE.finditer(canonical))
    if not cues:
        return None

    if not word:
        references = {match["word"] for match in _EXPLICIT_WORD_REFERENCE.finditer(canonical)}
        if len(references) == 1:
            word = references.pop()

    before_cue, after_cue = canonical[:cues[0].start()], canonical[cues[0].end():]
    cue_sentence = _CLAUSE_END.split(before_cue)[-1] + _CLAUSE_END.split(after_cue, maxsplit=1)[0]
    scripts = {_requested_script(match.groupdict()) for match in re.finditer(_SCRIPT, cue_sentence)}
    script = next(iter(scripts)) if len(scripts) == 1 else "traditional"
    clarification = StrokeClarification("", script, ())
    ordinals = list(_ORDINAL_MARKER.finditer(canonical))
    has_reference = _has_writing_target(canonical)
    if not re.fullmatch(rf"{_HAN}{{2,16}}", word) or not _is_named_word(word):
        return clarification if has_reference else None
    if len(ordinals) > 1 or len(cues) > 1:
        return clarification

    target_pattern = re.compile(rf"(?:{_WORD_MARKER})?{_NAMED_TARGET.pattern}")
    ordinal_lead = re.compile(rf"(?:{_WORD_MARKER})?[的嘅]?")
    answers = set()
    for start in re.finditer(re.escape(word), canonical):
        before_word = canonical[:start.start()]
        if not _WORD_LEAD.search(before_word):
            continue
        context = utterance[start.start():start.end()]
        after_word = canonical[start.end():]
        if target := target_pattern.match(after_word):
            target_char = utterance[start.end() + target.start("target")]
            source = _resolve_context_character(target_char, context, spoken)
            end = start.end() + target.end()
        else:
            target_char = ""
            marker = ordinal_lead.match(after_word)
            position = _ORDINAL_MARKER.match(after_word, marker.end())
            if position is None and re.search(rf"{_LEARNING_WORD}$", before_word):
                learned_position = _ORDINAL_MARKER.search(after_word)
                if learned_position and _LEARNING_CONTINUATION.fullmatch(after_word[:learned_position.start()]):
                    position = learned_position
            if position is None:
                continue
            source = _ordinal_character(context, position["position"])
            end = start.end() + position.end()

        if cues[0].start() >= end and not _CLAUSE_END.search(canonical[end:cues[0].start()]):
            has_reference = True
            if source is not None:
                answers.add((source, context, target_char))

    if len(answers) == 1 and len(scripts) <= 1:
        source, context, target_char = next(iter(answers))
        args = _resolved_args(source, context, script)
        return (args, target_char) if args else StrokeClarification(
            source, script, variant_examples(source), unresolved_spelling_context=context,
        )
    return clarification if has_reference else None


def _follow_up_target(text: str) -> tuple[str, str] | None:
    match = _FOLLOW_UP_TARGET.fullmatch(text)
    if match is None:
        return None
    context, target = match.group("context", "character")
    word = to_simplified(context)
    if _REFERENTIAL_CONTEXT.search(word) or _RECENT_NEGATION.match(word) or to_simplified(target) not in word:
        return None
    return context, target


def _choice_text(text: str) -> str | None:
    if not isinstance(text, str) or len(text) > 20:
        return None
    return _normalize(text).rstrip(_FOLLOW_UP_PARTICLES)


def _reject_reply(previous: StrokeClarification, character: str) -> StrokeClarification:
    rejected = previous.rejected
    if character:
        rejected = rejected | {(to_simplified(previous.word), to_simplified(character))}
    return StrokeClarification(
        previous.character, previous.script, (), word=previous.word,
        attempts=previous.attempts + 1, rejected=rejected,
    )


def _reply_index(match: re.Match, length: int) -> int | None:
    if number := match["number"]:
        return _position_index(number)
    if side := match["side"]:
        # Within a longer word “后面那个” can describe several positions.
        return (1 if side.startswith("前") else 2) if length == 2 else None
    return length if match["last"] else 1


def resolve_stroke_reply(
    text: str, previous: StrokeClarification | None, *,
    follow_up_action: str = "", position: int | None = None, evidence: str = "",
) -> dict[str, str] | StrokeClarification | None:
    """Ground a semantic reply in the whole utterance and the actual preceding question or result."""
    if previous is None or not previous.word or not isinstance(text, str) or len(text) > 100:
        return None
    raw = unicodedata.normalize("NFKC", text)
    reply = to_simplified(_normalize(raw))
    if _REPLY_UNCERTAIN.search(to_simplified(raw)):
        # Asking about the choices is not a selection; keep the referent
        # available for a subsequent answer such as “第二个”.
        if re.fullmatch(rf"(?:是)?(?:{_ORDINAL})个?字?(?:还是|或者)(?:{_ORDINAL})个?字?", reply):
            return StrokeClarification(previous.character, previous.script, (), word=previous.word,
                                       attempts=previous.attempts + 1, rejected=previous.rejected)
        return None
    clauses = [c.rstrip(_FOLLOW_UP_PARTICLES) for c in _REPLY_CLAUSES.split(reply) if c]
    if not clauses:
        return None
    # The model may interpret a longer way of answering. Its quote must occur
    # verbatim (apart from Unicode width) and contain the evidence for that act.
    quote = unicodedata.normalize("NFKC", evidence).strip() if isinstance(evidence, str) else ""
    cited = to_simplified(_normalize(quote)) if quote and quote in raw else ""
    final = clauses[-1]
    prefix = clauses[:-1]
    proposed = previous.proposed_character
    if proposed and not previous.displayed:
        # In "对，就是。" the clipped last clause reinforces an explicit yes.
        affirmations = prefix if final == "就是" and prefix else clauses
        plain = all(c in _AFFIRMATIVE_REPLY or _ACCEPT_CLAUSE.fullmatch(c) for c in affirmations)
        # 嗯 alone can acknowledge hearing without accepting the spelling.
        if plain and any(c != "嗯" for c in affirmations):
            return _resolved_args(proposed, previous.word, previous.script, sense=previous.displayed_sense)
        if (follow_up_action == "confirm" and cited and len(clauses) == 1
                and _AFFIRM_SIGNAL.search(cited) and not _NEG_SIGNAL.search(reply.replace("没错", ""))
                and not _NEW_TOPIC.search(reply)
                and re.search(r"我(?:想|要)[写查找选看要]*的", reply)):
            return _resolved_args(proposed, previous.word, previous.script, sense=previous.displayed_sense)

    # A standalone negative never selects the *other* position in a word.
    if (proposed and (final in _NEGATIVE_REPLY or _DENY_CLAUSE.fullmatch(final) or _DENIED_REFERENT.fullmatch(final))
            and all(c in _NEGATIVE_REPLY or _DENY_CLAUSE.fullmatch(c) or _REPEATED_ATTEMPT.fullmatch(c) for c in prefix)):
        return _reject_reply(previous, proposed)
    if (proposed and follow_up_action == "reject" and cited and len(clauses) == 1
            and re.search(r"不是|[选找猜写]错|没[选找猜]对", cited)
            and re.search(r"[这那]个字|我想[写查找]的", cited)
            and not _NEW_TOPIC.search(reply)):
        return _reject_reply(previous, proposed)

    indices = list(_REPLY_INDEX.finditer(final))
    if len(indices) != 1:
        return None
    match = indices[0]
    selected = _reply_index(match, len(previous.word))
    if not selected or selected > len(previous.word) or not _INDEX_END.fullmatch(final[match.end():]):
        return None
    target = previous.word[selected - 1]
    lead = final[:match.start()]
    if _DENY_CLAUSE.fullmatch(lead):
        return _reject_reply(previous, target) if not prefix else None

    # A negated earlier ordinal can introduce a correction. Two alternatives,
    # unrelated clauses, or a contradiction cannot select a position.
    for clause in prefix:
        if clause in _AFFIRMATIVE_REPLY or _ACCEPT_CLAUSE.fullmatch(clause) or _DENY_CLAUSE.fullmatch(clause):
            continue
        negated = _REPLY_INDEX.search(clause)
        if not (negated and _DENY_CLAUSE.fullmatch(clause[:negated.start()])
                and _INDEX_END.fullmatch(clause[negated.end():])):
            return None
        denied = _reply_index(negated, len(previous.word))
        if denied is None or denied == selected:
            return None
    if _NEG_SIGNAL.search(lead):
        return None
    word = to_simplified(previous.word)
    anchored_lead = lead.removesuffix(word + "的").removesuffix(word)
    familiar = bool(_POSITIVE_LEAD.fullmatch(anchored_lead))
    if not familiar:
        # Free wording is accepted only with an agreeing model interpretation.
        # Insist on a referent to the writing task when the child used a novel lead.
        glyph_referent = (lead.endswith((word + "的", word + "里排在")) or _POINTED_ORDINAL.search(lead)
                          or (final.endswith("字") and re.search(r"[看查找写选瞧]{1,2}(?:一下)?$", lead)))
        if not (follow_up_action == "select_position" and type(position) is int and position == selected
                and match.group() in cited and _CHOICE_SIGNAL.search(lead)
                and glyph_referent and not _NEW_TOPIC.search(lead)):
            return None
    if previous.displayed and not (prefix or lead and lead != "是"):
        return None
    if (word, to_simplified(target)) in previous.rejected:
        return None
    return _resolved_args(target, previous.word, previous.script)


def _choice_position(reply: str, clarification: StrokeClarification, *, correction: bool = False) -> tuple[str, str] | None:
    if not clarification.word or not (match := _WORD_POSITION_REPLY.fullmatch(reply)):
        return None
    word = match["word"] or clarification.word
    if not correction and to_simplified(word) != to_simplified(clarification.word):
        return None
    if correction and match["word"] and _NEG_SIGNAL.search(to_simplified(word)):
        return None
    character = _ordinal_character(word, match["position"])
    if len(word) != 2 and match["position"].startswith(("前面", "后面", "後面")):
        return None
    if character and (to_simplified(word), to_simplified(character)) in clarification.rejected:
        return None
    return (word, character) if character is not None else None


def _replacement_word(text: str, previous: StrokeClarification, suggestion: str = "") -> str | None:
    if not previous.rejected:
        return None
    answer = to_simplified(_normalize(text))
    lead = _SWITCH_WORD.match(answer)
    literal = answer[lead.end():] if lead else answer
    if (not _SHORT_WORD.fullmatch(literal) or literal in _END_LOOKUP or not _is_named_word(literal)
            or any(word == literal for word, _ in previous.rejected)):
        return None
    known = _in_lookup_lexicon(literal) and not _NEW_TOPIC.search(literal)
    model_matches = isinstance(suggestion, str) and to_simplified(suggestion) == literal
    if (lead and (known or model_matches)) or (known and model_matches):
        return literal
    return None


def is_stroke_choice_reply(text: str, clarification: StrokeClarification) -> bool:
    """Check whether a short reply applies to the current position or yes/no question."""
    if resolve_stroke_reply(text, clarification) is not None:
        return True
    reply = _choice_text(text)
    if not reply or clarification.displayed or _REPLY_UNCERTAIN.search(to_simplified(text)):
        return False
    if _replacement_word(text, clarification):
        return True
    canonical = to_simplified(reply)
    if clarification.proposed_character and canonical in (_AFFIRMATIVE_REPLY | _NEGATIVE_REPLY):
        return True
    if not clarification.word:
        partial = _PARTIAL_WORD_REPLY.fullmatch(canonical)
        fragment = partial["fragment"] if partial else canonical
        return bool(
            is_han_character(fragment) and canonical not in (_AFFIRMATIVE_REPLY | _NEGATIVE_REPLY)
            and len(_partial_word_proposals(fragment, clarification, clarification.script)) == 1
        )
    if correction := _CORRECTION_LEAD.match(canonical):
        reply = reply[correction.end():]
    return bool(_choice_position(reply, clarification, correction=bool(correction)) or _follow_up_target(reply))


def parse_stroke_follow_up(text: str, clarification: StrokeClarification) -> dict[str, str] | None:
    """Resolve a short word answer to the question asked in the previous turn."""
    decision = resolve_stroke_reply(text, clarification)
    if decision is not None:
        return decision if isinstance(decision, dict) else None
    word = _choice_text(text)
    if not word or clarification.displayed or _REPLY_UNCERTAIN.search(to_simplified(text)) or _PARTIAL_WORD_REPLY.fullmatch(word):
        return None
    canonical_reply = to_simplified(word)
    correction = _CORRECTION_LEAD.match(canonical_reply)
    if correction and clarification.word:
        word = word[correction.end():]
    if clarification.word:
        if selected := _choice_position(word, clarification, correction=bool(correction)):
            return _resolved_args(selected[1], selected[0], clarification.script)
        if target_hint := _follow_up_target(word):
            context, target = target_hint
            if correction or to_simplified(context) == to_simplified(clarification.word):
                if (to_simplified(context), to_simplified(target)) in clarification.rejected:
                    return None
                return _resolved_args(target, context, clarification.script)
        if clarification.proposed_character and canonical_reply in _AFFIRMATIVE_REPLY:
            return _resolved_args(clarification.proposed_character, clarification.word, clarification.script,
                                  sense=clarification.displayed_sense)
        if canonical_reply in _NEGATIVE_REPLY or correction:
            return None
    if target_hint := _follow_up_target(word):
        context, target = target_hint
        if clarification.character:
            if _resolve_context_character(clarification.character, target, spoken=True):
                return _resolved_args(target, context, clarification.script)
        elif to_simplified(context) in _CANONICAL_SCHOOL_WORDS or (
            clarification.repeat_utterance and _in_lookup_lexicon(to_simplified(context))
        ):
            return _resolved_args(target, context, clarification.script)
        return None
    if not clarification.character:
        return None
    explicit = False
    for prefix in _FOLLOW_UP_PREFIXES:
        if word.startswith(prefix) or (prefix != "係" and to_simplified(word).startswith(prefix)):
            word = word[len(prefix):].lstrip(",、")
            explicit = True
            break
    for suffix in _FOLLOW_UP_SUFFIXES:
        if to_simplified(word).endswith(to_simplified(suffix)):
            word = word[:-len(suffix)]
            explicit = True
            break
    if not _SHORT_WORD.fullmatch(word):
        return None
    if not explicit:
        canonical = to_simplified(clarification.character)
        known_words = {to_simplified(known) for known in clarification.examples}
        known_words.update(_NASAL_CONTEXTS)
        for character in _known_homophones(canonical) or canonical:
            known_words.update(
                phrase for phrases in _TRADITIONAL_VARIANTS.get(character, {}).values()
                for phrase in phrases
            )
        if to_simplified(word) not in known_words:
            return None
    character = _resolve_context_character(clarification.character, word, spoken=True)
    if character and (to_simplified(word), to_simplified(character)) in clarification.rejected:
        return None
    return _resolved_args(character, word, clarification.script)


def _grounded_proposal(
    word: str, heard: str, script: str, rejected: frozenset[tuple[str, str]],
) -> tuple[str, str] | None:
    if not heard:
        return None
    target = _resolve_context_character(heard, word, spoken=True)
    if target is None or word.count(target) != 1 or not _resolved_args(target, word, script):
        return None
    if (to_simplified(word), to_simplified(target)) in rejected:
        return None
    return word, target


def _partial_word_proposals(
    fragment: str, previous: StrokeClarification, script: str,
) -> set[tuple[str, str]]:
    if not previous.character:
        return set()
    proposals = set()
    for word in _NASAL_CONTEXTS:
        if fragment not in word:
            continue
        proposal = _grounded_proposal(word, previous.character, script, previous.rejected)
        if proposal and to_simplified(proposal[1]) != fragment:
            proposals.add(proposal)
    return proposals


def _recent_context_words(recent: str, suggested: str) -> set[str]:
    if suggested and (suggested not in recent or not _is_named_word(suggested) or _RECENT_WORD_FILLER.search(suggested)):
        return set()
    # Treat the model's literal word as a hint. Look for other known words that
    # could have been meant, without treating every adjacent Han pair as a word.
    known_pronunciation_words = pypinyin.constants.PHRASES_DICT if pypinyin is not None else {}
    words = {suggested} if suggested else set()
    for match in _HAN_RUN.finditer(recent):
        run = match.group()
        for start in range(len(run) - 1):
            for end in range(start + 2, min(len(run), start + 8) + 1):
                word = run[start:end]
                if (word in _NASAL_CONTEXTS or word in _ST_PHRASES or word in _HK_PHRASES
                    or word in known_pronunciation_words):
                    if _is_named_word(word) and not _RECENT_WORD_FILLER.search(word):
                        words.add(word)
    return words


def _recent_word_proposal(
    text: str, suggested: str, heard: str, script: str, rejected: frozenset[tuple[str, str]],
) -> tuple[str, str] | None:
    recent = to_simplified(_lookup_utterance(text) or "")
    if not heard or not recent or _RECENT_NEGATION.search(recent):
        return None
    inferred = {
        proposal for word in _recent_context_words(recent, suggested)
        if (proposal := _grounded_proposal(word, heard, script, rejected))
    }
    if len(inferred) != 1:
        return None
    word, target = next(iter(inferred))
    if word != suggested and (suggested or word not in _NASAL_CONTEXTS):
        return None
    # A literal or exact homophone outside this word is competing evidence
    # even when its containing phrase is absent from the dictionaries.
    for match in _HAN_RUN.finditer(recent.replace(word, ",")):
        remainder = match.group()
        exact, _, _ = _pronunciation_candidates(heard, remainder, check_nasals=False)
        if to_simplified(heard) in remainder or exact:
            return None
    return word, target


def contextual_stroke_clarification(
    text: str, previous: StrokeClarification | None = None, *,
    character: str = "", context_phrase: str = "", previous_text: str = "", spoken: bool = False,
) -> StrokeClarification | None:
    """Ask a grounded next question when neither the model nor the transcript identifies a glyph."""
    utterance = _lookup_utterance(text)
    if not utterance:
        return None
    if whole_word := _whole_word_request(utterance):
        attempts = previous.attempts + 1 if previous and previous.word == whole_word.word else 0
        return StrokeClarification("", whole_word.script, (), word=whole_word.word, attempts=attempts)
    if previous and (replacement := _replacement_word(utterance, previous, context_phrase)):
        return StrokeClarification("", previous.script, (), word=replacement, rejected=previous.rejected)

    reply = _choice_text(text)
    canonical_reply = to_simplified(reply or "")
    if previous and previous.declined_sense_options and canonical_reply in _AFFIRMATIVE_REPLY:
        return previous
    if previous and previous.unresolved_spelling_context:
        if canonical_reply in _AFFIRMATIVE_REPLY or canonical_reply == to_simplified(previous.unresolved_spelling_context):
            return replace(previous, attempts=previous.attempts + 1)
    if previous:
        decision = resolve_stroke_reply(text, previous)
        if isinstance(decision, StrokeClarification):
            return decision
    if previous and previous.proposed_character and (
        canonical_reply in _NEGATIVE_REPLY
        or (_CORRECTION_LEAD.match(canonical_reply) and is_stroke_choice_reply(text, previous))
    ):
        rejected = previous.rejected | {(to_simplified(previous.word), to_simplified(previous.proposed_character))}
        return StrokeClarification(previous.character, previous.script, (), attempts=previous.attempts + 1, rejected=rejected)

    request = _stroke_request(text, spoken=spoken)
    partial = _PARTIAL_WORD_REPLY.fullmatch(reply or "") if spoken and previous else None
    if request:
        current = _clarification_for_match(text, request, spoken)
        groups = request.groupdict()
        fragment = groups.get("context") or groups.get("ordinal_context") or ""
        script = current.script if groups.get("script") or previous is None else previous.script
    elif partial:
        fragment = partial["fragment"]
        script = previous.script
        current = _character_clarification(partial["target"], script)
    elif (previous and reply and is_han_character(reply)
          and canonical_reply not in (_AFFIRMATIVE_REPLY | _NEGATIVE_REPLY)):
        current, fragment, script = previous, reply, previous.script
    elif previous:
        return get_stroke_follow_up_clarification(text, previous)
    else:
        return None

    rejected = previous.rejected if previous else frozenset()
    proposals = set()
    canonical_fragment = to_simplified(fragment)
    if spoken and previous and is_han_character(fragment):
        # One literal character plus an independent sound from the prior turn
        # can identify a known word for confirmation, never for display.
        proposals.update(_partial_word_proposals(canonical_fragment, previous, script))
    if spoken and isinstance(character, str) and (not character or is_han_character(character)):
        suggested = to_simplified(_normalize(context_phrase)) if isinstance(context_phrase, str) and len(context_phrase) <= 24 else ""
        suggestion_is_word = _SHORT_WORD.fullmatch(suggested)
        proposal = None
        if suggestion_is_word and suggested == canonical_fragment and _is_named_word(suggested):
            proposal = _grounded_proposal(fragment, current.character, script, rejected)
        elif request and not fragment:
            # The model can echo this turn ("淡", "淡字") or guess an unrelated
            # word. Only a word from the prior utterance can be a context hint.
            literal_hint = suggested if suggestion_is_word and suggested in to_simplified(previous_text) else ""
            proposal = _recent_word_proposal(previous_text, literal_hint, current.character, script, rejected)
        if proposal:
            word, target = proposal
            supported_characters = {
                "", target, to_simplified(target), display_character(target, word, script), current.character,
            }
            if character in supported_characters:
                proposals.add(proposal)
    if len(proposals) == 1:
        word, target = next(iter(proposals))
        heard = previous.character if previous and is_han_character(fragment) else current.character
        last_offer = (to_simplified(previous.word), to_simplified(previous.proposed_character)) if previous else None
        if last_offer == (to_simplified(word), to_simplified(target)):
            return StrokeClarification(heard, script, (), attempts=previous.attempts + 1, rejected=rejected | {last_offer})
        return StrokeClarification(heard, script, (), word, target, previous.attempts + 1 if previous else 0, rejected)
    if current is previous:
        return None
    rejected_fragment = is_han_character(fragment) and any(canonical_fragment in word for word, _ in rejected)
    if previous and (current.character == previous.character or rejected_fragment):
        return StrokeClarification(previous.character, script, (), attempts=previous.attempts + 1, rejected=rejected)
    if previous and not previous.word and not previous.examples and not current.examples:
        return StrokeClarification(current.character, script, (), attempts=previous.attempts + 1, rejected=rejected)
    return current


def get_stroke_follow_up_clarification(
    text: str, previous: StrokeClarification,
) -> StrokeClarification | None:
    """Ask about the specific sound when a just-requested spelling hint came back incomplete."""
    if previous.character or len(text) > 20:
        return None
    target_hint = _follow_up_target(_normalize(text).rstrip(_FOLLOW_UP_PARTICLES))
    if target_hint is None:
        return None
    context, target = target_hint
    word = to_simplified(context)
    target = to_simplified(target)
    examples = _CLARIFICATION_EXAMPLES.get(target) or variant_examples(target)
    ordered_examples = sorted(
        examples, key=lambda example: (to_simplified(example) != word, target in to_simplified(example))
    )
    return StrokeClarification(target, previous.script, tuple(ordered_examples))


def _resolved_args(character: str | None, context: str, script: str, *, sense: str = "") -> dict[str, str] | None:
    args = {"character": character, "context_phrase": context, "script": script}
    if sense and script == "traditional":
        args["sense"] = sense
    if character is None or display_character(**args) is None:
        return None
    return args


def _in_lookup_lexicon(word: str) -> bool:
    dictionary = pypinyin.constants.PHRASES_DICT if pypinyin is not None else {}
    return word in dictionary or word in _NASAL_CONTEXTS or word in _ST_PHRASES or word in _HK_PHRASES


def _quoted_meaning(text: str, evidence: str) -> bool:
    """Check that the cited words actually describe the term the child is trying to name."""
    if not isinstance(evidence, str) or not evidence or len(text) > 100:
        return False
    raw = unicodedata.normalize("NFKC", text).strip()
    quote = unicodedata.normalize("NFKC", evidence).strip()
    if not quote or quote not in raw:
        return False
    reply = to_simplified(_normalize(raw))
    if _DIFFERENT_REQUEST.search(reply) or re.search(r"[。!?！？]", reply):
        return False
    reply = re.sub(r"^(?:不对|不是|不是这个字),", "", reply)
    lead = _WORD_MEANING_LEAD.match(reply)
    ending = _WORD_MEANING_END.search(reply)
    if not (lead or ending):
        return False
    if not ending and not re.match(r"^(?:我(?:想查|想问|要找)的(?:那个)?[词字]|这个词的意思)是", reply):
        return False
    start = lead.end() if lead else 0
    end = ending.start() if ending else len(reply)
    meaning = reply[start:end].strip(" ,，")
    cited = to_simplified(_normalize(quote))
    # Discard framing such as “我说的是” or “的那个词” even when the model
    # quotes the whole utterance. The citation must include part of the definition.
    for run in re.findall(rf"{_HAN}{{4,}}", meaning):
        if any(run[i:i + 4] in cited for i in range(len(run) - 3)):
            return True
    return False


def propose_word_from_attempts(
    text: str, earlier: tuple[str, ...], previous: StrokeClarification | None, character: str, suggestion: str,
    *, evidence: str = "",
) -> StrokeClarification | None:
    """Use the child's descriptive clue or multiple ASR fragments to check a guess for confirmation."""
    if (previous is None or previous.displayed or not earlier or not isinstance(suggestion, str)
            or not _SHORT_WORD.fullmatch(suggestion)):
        return None
    word = to_simplified(suggestion)
    if not _is_named_word(word) or any(rejected_word == word for rejected_word, _ in previous.rejected):
        return None
    meaning = _quoted_meaning(text, evidence)
    if meaning and re.search(rf"(?:不是|不要|不想查|不是说的|别再问)(?:那个词)?{word}|{word}(?:这个词)?(?:不对|错了)",
                             to_simplified(_normalize(text))):
        return None
    if previous.word and (not meaning or to_simplified(previous.word) == word):
        return None
    if not meaning and not _in_lookup_lexicon(word):
        return None
    current = _stroke_request(text, spoken=True) or _PARTIAL_WORD_REPLY.fullmatch(_normalize(text))
    if not current and not meaning:
        return None
    groups = current.groupdict() if current else {}
    fragment = to_simplified(groups.get("context") or groups.get("fragment") or "")
    if not meaning and (not is_han_character(fragment) or fragment not in word):
        return None
    if meaning and (not isinstance(character, str) or not is_han_character(character)
                    or to_simplified(character) not in word):
        return None
    targets = set()
    for prior in earlier:
        request = _stroke_request(prior, spoken=True) or _PARTIAL_WORD_REPLY.fullmatch(_normalize(prior))
        if request is None:
            continue
        parts = request.groupdict()
        clue = parts.get("context") or parts.get("fragment") or ""
        heard = parts.get("character") or parts.get("target") or ""
        if len(clue) > 1 or not heard:
            continue
        proposal = _grounded_proposal(word, heard, previous.script, previous.rejected)
        if proposal and (meaning or proposal[1] != fragment):
            targets.add(proposal[1])
    if len(targets) != 1:
        return None
    target = targets.pop()
    if character and to_simplified(character) != target:
        return None
    script = _requested_script(groups) if groups.get("script") else previous.script
    return StrokeClarification(target, script, (), word, target, previous.attempts + 1, previous.rejected,
                               from_explanation=meaning)
