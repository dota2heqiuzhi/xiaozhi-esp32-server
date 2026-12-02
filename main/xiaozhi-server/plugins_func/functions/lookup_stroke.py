"""Show one character's strokes on the speaker screen.

The chat model decides which word and character the child means, including
fixing speech-recognition mistakes. This tool only turns that answer into the
Hong Kong glyph, finds the stroke image and sends it to the device. When the
model is guessing, the image is still shown and the child is asked to confirm,
because seeing a wrong glyph costs less than another round of "say it again".
"""

import asyncio
import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from config.logger import setup_logging
from core.handle.sendAudioHandle import send_display_message
from core.utils.hk_glyph import display_glyph, display_word, is_han_character, to_simplified
from plugins_func.register import Action, ActionResponse, ToolType, register_function

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()

DEFAULT_IMAGE_BASE_URL = "http://192.168.1.170:8090/strokes"  # home LAN only (2026-12-02)
MCP_TOOL_NAME = "self.screen.preview_image"
MCP_TIMEOUT_SECONDS = 5
# The existing Make Me a Hanzi demonstrations differ from Hong Kong for these glyphs.
_HK_STATIC_GLYPHS = frozenset("乃舟")
_HAN_RUN = re.compile(r"[㐀-䶿一-鿿豈-﫿]+")
# Cheap check for the "查询中..." subtitle shown while the model thinks.
_WRITING_QUESTION = re.compile(r"怎么写|怎麼寫|怎样写|咋写|写法|寫法|笔顺|筆順|笔画|筆畫|字形|繁体|繁體")

lookup_stroke_function_desc = {
    "type": "function",
    "function": {
        "name": "lookup_stroke",
        "description": (
            "在音箱屏幕上显示一个汉字的香港繁体写法和笔顺。孩子问某个字怎么写、要看字形或笔顺、"
            "纠正刚显示的字时调用，每次只查一个字。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "word": {
                    "type": "string",
                    "description": "孩子想查的字所在的词，写成正确的字。语音转写有同音错字时改正，"
                                   "如「游泳的有字」写「游泳」，「苹果的过」写「苹果」。只说了单字时留空。",
                },
                "character": {
                    "type": "string",
                    "description": "要显示的那一个汉字，必须是 word 里的字。",
                },
                "sure": {
                    "type": "boolean",
                    "description": "能确定孩子要的就是这个字填 true。根据读音、半句话或前文猜出来的填 false，"
                                   "屏幕照样显示，小智会问孩子对不对。",
                },
            },
            "required": ["character", "sure"],
        },
    },
}


def looks_like_writing_question(text: str) -> bool:
    return isinstance(text, str) and bool(_WRITING_QUESTION.search(text))


def stroke_lookup_subtitle(conn, query: str, *, spoken: bool) -> str | None:
    """Subtitle shown right after speech recognition, before the model answers."""
    handler = getattr(conn, "func_handler", None)
    if spoken and handler and handler.has_tool("lookup_stroke") and looks_like_writing_question(query):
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


def resolve_request(character, word="", script="traditional") -> dict | None:
    """Normalise the model's arguments. Returns None when there is no character."""
    script = "simplified" if script == "simplified" else "traditional"
    word = "".join(_HAN_RUN.findall(word)) if isinstance(word, str) else ""
    text = "".join(_HAN_RUN.findall(character)) if isinstance(character, str) else ""
    if not text:
        return None
    rest = ""
    if len(text) > 1:
        # The model passed a whole word: show its first character, offer the rest.
        word = word or text
        text, rest = text[0], text[1:]
    if word and to_simplified(text) not in to_simplified(word):
        word = ""  # A word without the character would only confuse the reply.
    glyph, ambiguous = display_glyph(text, word, script)
    return {"character": text, "word": word, "script": script, "glyph": glyph,
            "ambiguous": ambiguous and not word, "rest": rest}


def compose_reply(request: dict, sure: bool) -> str:
    glyph = request["glyph"]
    word = display_word(request["word"], request["script"]) if request["word"] else ""
    target = f"{word}的{glyph}字" if word and word != glyph else f"{glyph}字"
    reply = f"这是{target}。" if sure else f"我猜你问的是{target}，对吗？"
    if request["ambiguous"]:
        reply += "这个字在不同的词里写法不一样，告诉我是哪个词会更准。"
    if request["rest"]:
        reply += f"想看「{request['rest'][0]}」字再问我。"
    return reply


@register_function("lookup_stroke", lookup_stroke_function_desc, ToolType.SYSTEM_CTL)
async def lookup_stroke(
    conn: "ConnectionHandler", character: str = "", word: str = "", sure: bool = True, **_ignored,
):
    # The child is taught Hong Kong traditional glyphs; the model's view of the
    # transcript (simplified) must not switch the script.
    script = "traditional"
    sentence_id = getattr(conn, "sentence_id", None)
    request = resolve_request(character, word, script)
    if request is None:
        return ActionResponse(action=Action.RESPONSE, result="没有要查的字",
                              response="你想看哪个字呀？说一个带这个字的词就行。")
    sure = sure is not False and sure != "false"
    glyph = request["glyph"]
    conn.logger.bind(tag=TAG).info(
        f"查字: 词={request['word'] or '-'} 字={request['character']} 显示={glyph} "
        f"{'确定' if sure else '猜测'}{' 多形默认' if request['ambiguous'] else ''}"
    )
    await send_display_message(conn, f"查字 {glyph}")
    reply = compose_reply(request, sure)

    if not getattr(conn, "mcp_client", None):
        return ActionResponse(action=Action.RESPONSE, result="设备不支持屏幕预览",
                              response=reply + "这台设备不能显示笔顺图。")
    try:
        image_url, glyph_only = _preview_asset(conn, glyph, request["script"])
    except (AttributeError, OSError, TypeError, ValueError) as error:
        logger.bind(tag=TAG).error(f"笔顺图片配置错误: {error}")
        image_url, glyph_only = None, False
    if image_url is None:
        logger.bind(tag=TAG).warning(f"笔顺图片不可用: {glyph} U+{ord(glyph):04X}")
        return ActionResponse(action=Action.RESPONSE, result="没有可用的笔顺图片",
                              response=reply + "我暂时找不到这个字的笔顺图。")
    try:
        await _preview_image(conn, image_url, sentence_id=sentence_id)
    except Exception as error:
        logger.bind(tag=TAG).warning(f"设备笔顺预览失败: {type(error).__name__}: {error}")
        if sentence_id is not None and (conn.sentence_id != sentence_id or conn.client_abort):
            return ActionResponse(action=Action.NONE)
        return ActionResponse(action=Action.RESPONSE, result="设备笔顺预览未确认",
                              response=reply + "屏幕暂时没能打开笔顺图。")

    kind = "香港字形" if glyph_only else "笔顺"
    logger.bind(tag=TAG).info(f"设备已回复{kind}预览: {glyph} U+{ord(glyph):04X}")
    if glyph_only:
        reply += "屏幕上是字形，暂时没有笔顺动画。"
    return ActionResponse(action=Action.RESPONSE, result=f"已显示 {glyph}", response=reply)
