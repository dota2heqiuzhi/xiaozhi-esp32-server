"""Verify a child's writing request and show one character on the speaker."""

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from config.logger import setup_logging
from core.handle.sendAudioHandle import send_display_message
from core.utils.stroke_query import (
    GENERIC_CLARIFICATION,
    StrokeClarification,
    contextual_stroke_clarification,
    display_character,
    get_stroke_clarification,
    get_stroke_follow_up_clarification,
    is_han_character,
    is_stroke_choice_reply,
    looks_like_stroke_query,
    needs_stroke_candidate,
    parse_stroke_follow_up,
    propose_word_from_attempts,
    resolve_stroke_reply,
    spelling_hint,
    spelling_reply,
    to_simplified,
    variant_examples,
    verify_stroke_candidate,
)
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

# Boilon V2 firmware rewrites this exact prefix to the Hong Kong LAN when available.
DEFAULT_IMAGE_BASE_URL = "http://192.168.1.170:8090/strokes"  # home LAN only (2026-12-02)
MCP_TOOL_NAME = "self.screen.preview_image"
MCP_TIMEOUT_SECONDS = 5
STROKE_FOLLOW_UP_SECONDS = 30
_ACK_CLAUSE = re.compile(r"(?:嗯{1,2}|对{1,3}|对的|是(?:的)?|好(?:的)?|知道了|明白了|谢谢(?:你|小智)?|就是这个(?:字)?)[呀啊啦哦]?")
# The existing Make Me a Hanzi demonstrations differ from Hong Kong for these glyphs.
_HK_STATIC_GLYPHS = frozenset("乃舟")

lookup_stroke_function_desc = {
    "type": "function",
    "function": {
        "name": "lookup_stroke",
        "description": (
            "孩子想看单个汉字的字形、写法或笔顺时，每轮调用一次，包括重复查询和补充组词。"
            "孩子说普通话，默认看香港繁体。从首轮就用整个词的读音和意思辨认同音错字。"
            "词组清楚且目标字读音或位置吻合，直接填正确的 character 和 context_phrase。"
            "如‘不劳而霍的霍’填‘获’和‘不劳而获’，‘洗衣机的机子’填‘机’和‘洗衣机’。"
            "词组不完整时，结合本轮听清的部分、前文或孩子对词义的解释。只有具体线索指向一个词才填 confirmation_word 供确认。"
            "多次询问可合用几次线索。只剩杂乱音节、听不出词意时，character 填空，不填词组，让孩子再说一遍。"
            "回应上一问、纠正刚展示的字时，判断孩子是确认、否认还是改选，并引用本轮原话。"
            "字形交给工具展示。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "character": {"type": "string", "description": "孩子要查的单个候选字。听不出目标时填空字符串。"},
                "context_phrase": {
                    "type": "string", "description": "原话中能辨认的完整词组，同音错字写成正确的字。"
                },
                "sense": {
                    "type": "string", "description": "本轮提供义项时选最符合原意的标签，并在 evidence 引用具体线索。没听出用法则省略。"
                },
                "confirmation_word": {
                    "type": "string", "description": "根据具体线索猜到、还需要孩子确认的完整词。用词义猜时在 evidence 引用本轮解释。"
                },
                "follow_up_action": {
                    "type": "string", "enum": ["confirm", "reject", "select_position"],
                    "description": "仅填孩子对上轮查字的回应。改选字序优先于句首的否定，如‘不是，我要后面那个’。",
                },
                "position": {
                    "type": "integer", "minimum": 1, "maximum": 16,
                    "description": "改选时填上轮词中的位置，从 1 起算。",
                },
                "evidence": {
                    "type": "string", "description": "逐字引用孩子本轮表明具体用法、解释词义或改选、确认的原话，保留否定和改口。",
                },
                "script": {
                    "type": "string",
                    "enum": ["traditional", "simplified"],
                    "description": "默认查繁体。用户明确要求简体时填 simplified。",
                },
            },
            "required": ["character"],
        },
    },
}


@dataclass(frozen=True)
class StrokeLookupTurn:
    text: str = field(repr=False)
    spoken: bool
    sentence_id: str
    previous: StrokeClarification | None = field(repr=False)
    model_called_tool: bool = True
    previous_text: str = field(default="", repr=False)
    shown: StrokeClarification | None = field(default=None, repr=False)
    attempts: tuple[str, ...] = field(default=(), repr=False)

    def model_dialogue(self, messages: list) -> list:
        state = self.previous or self.shown
        notes = []
        if self.previous:
            notes.append("正在等孩子回答：" + state.prompt)
        elif self.shown:
            notes.append(f"刚显示了「{state.word}」里的「{state.proposed_character}」。孩子确认或道谢就简短收住，别再问他要查什么。")
        if hint := spelling_hint(self.text, self.previous, self.spoken):
            notes.append(hint)
        if not notes:
            return messages
        # Copy just the system message. A later turn must not inherit this note.
        note = "家庭音箱本轮查字状态。" + "\n".join(notes)
        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if msg.get("role") == "system" and isinstance(msg.get("content"), str):
                return [*messages[:i], {**msg, "content": msg["content"] + "\n\n" + note}, *messages[i + 1:]]
        return [{"role": "system", "content": note}, *messages]

    def display_acknowledgement(self) -> str | None:
        if not self.shown or len(self.text) > 30:
            return None
        parts = [p.strip() for p in re.split(r"[，,。！!.]+", self.text) if p.strip()]
        if parts and all(_ACK_CLAUSE.fullmatch(p) for p in parts):
            return "不客气。" if "谢谢" in self.text else "好。"
        return None

    def needs_lookup_tool(self) -> bool:
        return needs_stroke_candidate(self.text, spoken=self.spoken) or bool(
            self.previous and (
                is_stroke_choice_reply(self.text, self.previous)
                or parse_stroke_follow_up(self.text, self.previous)
                or get_stroke_follow_up_clarification(self.text, self.previous)
                or spelling_reply(self.text, self.previous, "", "", "")
            )
        ) or bool(self.shown and resolve_stroke_reply(self.text, self.shown))


def _utterance_text(query: str) -> str:
    if query.lstrip().startswith("{"):
        try:
            payload = json.loads(query)
        except ValueError:
            return query
        if isinstance(payload, dict) and isinstance(payload.get("content"), str):
            return payload["content"]
    return query


def _live_state(conn, name: str, spoken: bool):
    state = getattr(conn, name, None)
    return state[1] if spoken and state and time.monotonic() < state[0] else None


def begin_stroke_turn(conn, query: str, *, spoken: bool, sentence_id: str) -> StrokeLookupTurn:
    text = _utterance_text(query)
    previous = _live_state(conn, "pending_stroke_clarification", spoken)
    shown = _live_state(conn, "last_displayed_stroke", spoken)
    attempts = getattr(conn, "unresolved_stroke_utterances", ()) if previous else ()
    conn.pending_stroke_clarification = None
    conn.last_displayed_stroke = None
    conn.unresolved_stroke_utterances = ()
    now = time.monotonic()
    recent = getattr(conn, "recent_stroke_utterance", None)
    previous_text = recent[1] if spoken and recent and now < recent[0] else ""
    conn.recent_stroke_utterance = (
        (now + STROKE_FOLLOW_UP_SECONDS, text) if spoken and len(text) <= 180 else None
    )
    return StrokeLookupTurn(text, spoken, sentence_id, previous, previous_text=previous_text, shown=shown, attempts=attempts)


def stroke_lookup_subtitle(conn, query: str, *, spoken: bool) -> str | None:
    handler = getattr(conn, "func_handler", None)
    if spoken and conn.intent_type == "function_call" and handler and handler.has_tool("lookup_stroke"):
        turn = StrokeLookupTurn(
            _utterance_text(query), spoken, "", _live_state(conn, "pending_stroke_clarification", spoken),
            shown=_live_state(conn, "last_displayed_stroke", spoken),
        )
        if turn.needs_lookup_tool():
            return "查询中..."
    return None


def _preview_asset(conn, character: str, script: str) -> tuple[str | None, bool]:
    options = conn.config.get("character_lookup") or {}
    base_url = (options.get("image_base_url") or DEFAULT_IMAGE_BASE_URL).strip().rstrip("/")
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ValueError("character_lookup.image_base_url 必须是 HTTP(S) 目录地址")

    codepoint = f"{ord(character):x}"
    hong_kong = script == "traditional"
    static_only = hong_kong and character in _HK_STATIC_GLYPHS
    asset_directory = options.get("asset_directory") or os.environ.get("STROKE_ASSET_DIRECTORY")
    if not asset_directory:
        return (None, False) if static_only else (f"{base_url}/{codepoint}.gif", False)

    directory = Path(asset_directory)
    if not directory.is_dir():
        raise OSError(f"笔顺图片目录不可用: {directory}")
    if not static_only:
        for extension in ("gif", "png"):
            filename = f"{codepoint}.{extension}"
            if (directory / filename).is_file():
                return f"{base_url}/{filename}", False

    static_path = f"hk-glyph/{codepoint}.png"
    if hong_kong and (directory / static_path).is_file():
        return f"{base_url}/{static_path}", True
    return None, False


async def _preview_image(conn, image_url: str, *, sentence_id: str | None = None):
    client = conn.mcp_client
    tool_id = await client.get_next_id()
    while tool_id < 3:  # 初始化和工具列表占用 ID 1、2。
        tool_id = await client.get_next_id()
    result_future = asyncio.get_running_loop().create_future()
    await client.register_call_result_future(tool_id, result_future)
    payload = {
        "jsonrpc": "2.0",
        "id": tool_id,
        "method": "tools/call",
        # This user-only tool can be called by trusted code and stays out of the LLM's tool list.
        "params": {"name": MCP_TOOL_NAME, "arguments": {"url": image_url}},
    }
    try:
        result = await asyncio.wait_for(
            _send_and_wait_for_preview(conn, payload, result_future, sentence_id),
            MCP_TIMEOUT_SECONDS,
        )
        if not isinstance(result, dict) or result.get("isError"):
            raise RuntimeError(f"设备未接受笔顺预览: {result}")
    finally:
        await client.cleanup_call_result(tool_id)


async def _send_and_wait_for_preview(conn, payload, result_future, sentence_id):
    if sentence_id is not None and (conn.sentence_id != sentence_id or conn.client_abort):
        raise RuntimeError("本轮查字已结束")
    await conn.websocket.send(json.dumps({"type": "mcp", "payload": payload}))
    return await result_future


@register_function("lookup_stroke", lookup_stroke_function_desc, ToolType.SYSTEM_CTL)
async def lookup_stroke(
    conn: "ConnectionHandler", character: str = "", context_phrase: str = "", script: str = "traditional",
    *, confirmation_word: str = "", follow_up_action: str = "", position: int | None = None,
    evidence: str = "", sense: str = "", turn: StrokeLookupTurn | None = None,
):
    """Verify a model's candidate with this turn's original input before displaying it."""
    clarification = None
    question = "你想查哪个词里的字？"
    if isinstance(turn, StrokeLookupTurn):
        if conn.sentence_id != turn.sentence_id or conn.client_abort:
            return ActionResponse(action=Action.NONE)

        # The model's script parameter is advisory. Use the original request.
        verified = verify_stroke_candidate(
            turn.text, character, context_phrase, spoken=turn.spoken,
            allow_empty_candidate=turn.model_called_tool, confirmation_word=confirmation_word, shown=turn.shown,
            sense=sense if turn.model_called_tool and not confirmation_word else "", evidence=evidence,
        )
        state = turn.previous or turn.shown
        if isinstance(verified, dict) and turn.previous and (
            to_simplified(verified["context_phrase"]), to_simplified(verified["character"])
        ) in turn.previous.rejected:
            # The same ASR rendering can recur after the child said the image was wrong.
            # A different position or word is needed before showing another image.
            clarification = replace(turn.previous, repeated_rejection=True, attempts=turn.previous.attempts + 1)
            verified = None
        if state and not looks_like_stroke_query(turn.text, spoken=turn.spoken):
            reply = resolve_stroke_reply(
                turn.text, state, follow_up_action=follow_up_action, position=position, evidence=evidence,
            )
            if reply is None and turn.previous:
                reply = parse_stroke_follow_up(turn.text, turn.previous)
            if reply is None and turn.previous:
                reply = spelling_reply(turn.text, turn.previous, character, sense, evidence)
            if isinstance(reply, StrokeClarification):
                clarification, verified = reply, None
            elif isinstance(reply, dict):
                verified = reply
            elif acknowledgement := turn.display_acknowledgement():
                return ActionResponse(action=Action.RESPONSE, response=acknowledgement)
        confirmed = verified if isinstance(verified, dict) else None
        glyph = display_character(**confirmed) if confirmed else None
        if not glyph and clarification is None:
            suggested_word = confirmation_word or context_phrase
            if turn.previous and turn.previous.rejected and context_phrase and context_phrase in turn.text:
                suggested_word = context_phrase
            if isinstance(verified, StrokeClarification) and verified.unresolved_spelling_context:
                clarification = verified
                if turn.previous and turn.previous.unresolved_spelling_context == verified.unresolved_spelling_context:
                    clarification = replace(verified, attempts=turn.previous.attempts + 1)
            elif isinstance(verified, StrokeClarification) and verified.proposed_character:
                rejected = turn.previous.rejected if turn.previous else frozenset()
                if (to_simplified(verified.word), to_simplified(verified.proposed_character)) in rejected:
                    clarification = replace(turn.previous, attempts=turn.previous.attempts + 1)
                else:
                    clarification = replace(verified, rejected=rejected)
            if clarification is None:
                clarification = contextual_stroke_clarification(
                    turn.text, turn.previous, spoken=turn.spoken, character=character,
                    context_phrase=suggested_word, previous_text=turn.previous_text,
                )
                if (isinstance(verified, StrokeClarification) and verified.sense_options
                        and clarification and clarification.character == verified.character
                        and not clarification.word and not clarification.attempts):
                    clarification = verified
            if clarification is None:
                clarification = verified if isinstance(verified, StrokeClarification) else get_stroke_clarification(
                    turn.text, spoken=turn.spoken
                )
            has_identified_word = clarification and (
                clarification.word or clarification.unresolved_spelling_context
                or clarification.sense_options or clarification.declined_sense_options
            )
            if turn.spoken and turn.previous and turn.attempts and not has_identified_word:
                proposed = propose_word_from_attempts(
                    turn.text, turn.attempts, turn.previous, character, confirmation_word or context_phrase,
                    evidence=evidence,
                )
                if proposed is not None:
                    clarification = proposed
        if conn.sentence_id != turn.sentence_id or conn.client_abort:
            return ActionResponse(action=Action.NONE)
        if glyph:
            meaning = f"（{confirmed['sense']}）" if confirmed.get("sense") else ""
            conn.logger.bind(tag=TAG).info(f"混元查字候选已核对: {glyph}{meaning}")
            await send_display_message(conn, f"查字 {glyph}")
            return await show_confirmed_stroke(
                conn, **confirmed, sentence_id=turn.sentence_id, remember_display=turn.spoken,
            )

        if clarification and clarification.repeat_utterance and turn.previous and turn.previous.repeat_utterance:
            clarification = replace(clarification, attempts=turn.previous.attempts + 1)
        if clarification:
            question = clarification.prompt
        elif turn.spoken:
            question = GENERIC_CLARIFICATION
        conn.logger.bind(tag=TAG).info(f"查字追问: {question}")
        show_question = (not clarification or clarification.word or clarification.repeat_utterance or clarification.sense_options
                         or clarification.unresolved_spelling_context)
        await send_display_message(conn, question if show_question else "请说词组")
        if conn.sentence_id != turn.sentence_id or conn.client_abort:
            return ActionResponse(action=Action.NONE)
        if clarification is not None and turn.spoken:
            conn.pending_stroke_clarification = (time.monotonic() + STROKE_FOLLOW_UP_SECONDS, clarification)
            if len(turn.text) <= 100 and (not state or clarification.rejected == state.rejected):
                conn.unresolved_stroke_utterances = (*turn.attempts[-2:], turn.text)

    return ActionResponse(
        action=Action.RESPONSE,
        result="需要组词确认字形",
        response=question,
    )


async def show_confirmed_stroke(
    conn: "ConnectionHandler", character: str, context_phrase: str = "", script: str = "traditional",
    *, sentence_id: str | None = None, remember_display: bool = False, sense: str = "",
):
    """Send one local stroke asset selected by the server-side utterance parser."""
    char = character.strip() if isinstance(character, str) else ""
    if not is_han_character(char):
        return ActionResponse(
            action=Action.RESPONSE,
            result="需要单个汉字",
            response="你想查哪个字呀？告诉我一个字就好！",
        )

    context = context_phrase.strip() if isinstance(context_phrase, str) else ""
    display_char = display_character(char, context, script, sense=sense)
    if display_char is None:
        return ActionResponse(
            action=Action.RESPONSE,
            result="需要组词确认字形",
            response=StrokeClarification(char, script, variant_examples(char)).prompt,
        )

    if context and char in context:
        display_context = context.replace(char, display_char)
        intro = f"这是{display_context}的{display_char}字。"
    elif display_char != char:
        script_name = "简体" if script == "simplified" else "繁体"
        intro = f"这是{script_name}的{display_char}字。"
    else:
        intro = f"这是{char}字。"

    if not getattr(conn, "mcp_client", None):
        return ActionResponse(
            action=Action.RESPONSE,
            result="设备不支持屏幕预览",
            response=intro + "这台设备不能显示笔顺图。",
        )

    try:
        image_url, glyph_only = _preview_asset(conn, display_char, script)
    except (AttributeError, OSError, TypeError, ValueError) as error:
        logger.bind(tag=TAG).error(f"笔顺图片配置错误: {error}")
        image_url = None
    if image_url is None:
        logger.bind(tag=TAG).warning(f"笔顺图片不可用: {display_char} U+{ord(display_char):04X}")
        return ActionResponse(
            action=Action.RESPONSE,
            result="没有可用的笔顺图片",
            response=intro + "我暂时找不到这个字的笔顺图。",
        )

    try:
        await _preview_image(conn, image_url, sentence_id=sentence_id)
    except Exception as error:
        logger.bind(tag=TAG).warning(f"设备笔顺预览失败: {type(error).__name__}: {error}")
        return ActionResponse(
            action=Action.RESPONSE,
            result="设备笔顺预览未确认",
            response=intro + "屏幕暂时没能打开笔顺图。",
        )

    if remember_display and context and conn.sentence_id == sentence_id and not conn.client_abort:
        conn.last_displayed_stroke = (
            time.monotonic() + STROKE_FOLLOW_UP_SECONDS,
            StrokeClarification(char, script, (), word=context, proposed_character=char, displayed=True,
                                displayed_sense=sense),
        )
    if glyph_only:
        logger.bind(tag=TAG).info(f"设备已回复香港字形预览: {display_char} U+{ord(display_char):04X}")
        return ActionResponse(
            action=Action.RESPONSE,
            result=f"设备已处理 {display_char} 的字形预览",
            response=intro + "屏幕上是字形，暂时没有香港笔顺动画。",
        )

    logger.bind(tag=TAG).info(f"设备已回复笔顺预览: {display_char} U+{ord(display_char):04X}")
    return ActionResponse(
        action=Action.RESPONSE,
        result=f"设备已处理 {display_char} 的笔顺预览",
        response=intro,
    )
