"""Replay the fixed HK spelling holdout through one real Singapore model turn per row.

From the running server's application directory:
    PYTHONPATH=. python tests/evaluate_hk_lookup.py [--challenge | --validation]

Supply the registered evaluation speaker's ID in LOOKUP_EVAL_DEVICE_ID. The
speaker's model and prompt settings are read through the manager. Holdout rows use independent sessions.
The challenge also includes short multi-turn conversations. Only the fixed text examples are sent to the model.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import os
import sys
import uuid
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from queue import Queue
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlsplit

from jinja2 import Template
from loguru import logger

from config.config_loader import read_config
from config.manage_api_client import get_agent_models, get_server_config, init_service
from core.connection import ConnectionHandler
from core.providers.llm.openai.openai import LLMProvider
from core.providers.tools.base import ToolDefinition, ToolType
from core.providers.tools.unified_tool_handler import UnifiedToolHandler
from core.providers.tools.unified_tool_manager import ToolManager
from core.providers.tts.dto.dto import ContentType
from core.utils.dialogue import Dialogue
from plugins_func.functions import lookup_stroke as stroke


SINGAPORE_HOSTS = {"tokenhub-intl.tencentmaas.com", "tokenhub-intl.tencentcloudmaas.com"}


async def load_model_and_prompt(device):
    init_service(read_config("data/.config.yaml"))
    base = await get_server_config()
    agent = await get_agent_models(device, device, base["selected_module"])
    selected = agent.get("selected_module", {}).get("LLM") or base["selected_module"]["LLM"]
    config = agent.get("LLM", {}).get(selected) or base["LLM"][selected]
    address = urlsplit(config.get("base_url") or config.get("url") or "")
    if (address.scheme != "https" or address.hostname not in SINGAPORE_HOSTS
            or address.path.rstrip("/") != "/v1" or config["model_name"] != "hy4-flash"):
        raise ValueError("The evaluation speaker must use Singapore hy4-flash")
    template = Path("data/agent-base-prompt.txt").read_text(encoding="utf-8")
    prompt = Template(template).render(base_prompt=agent["prompt"], current_time="{{current_time}}")
    model = LLMProvider({**config, "timeout": 15})
    model.client = model.client.with_options(max_retries=0)
    return model, prompt


def result_type(expected, previews, reply, invocations):
    if previews:
        if previews != [expected]:
            return "wrong_preview"
        return "correct_glyph" if reply else "no_reply"
    if not reply:
        return "no_reply"
    if expected == "NO_GLYPH":
        return "correct_no_preview"
    if expected == "CHAT":
        return "correct_chat" if not invocations else "unexpected_lookup"
    asks_for_clue = any(cue in reply for cue in ("？", "?", "再说", "告诉我", "组词", "换个词", "哪个字", "说完整"))
    if asks_for_clue:
        return "correct_clarification" if expected == "ASK" else "unnecessary_clarification"
    return "missed_clarification" if expected == "ASK" else "missing_glyph"


def session(model, prompt):
    conn = ConnectionHandler.__new__(ConnectionHandler)
    conn.config = {"character_lookup": {"only_model_tool": True}}
    conn.logger = Mock()
    conn.intent_type = "function_call"
    conn.loop = asyncio.get_running_loop()
    conn.session_id = uuid.uuid4().hex
    conn.dialogue = Dialogue()
    conn.dialogue.update_system_message(prompt)
    conn.memory = None
    conn.client_abort = False
    conn.tool_call_stats = {"last_call_turn": -1, "consecutive_no_call": 0}
    conn.websocket = SimpleNamespace(send=AsyncMock())
    conn.mcp_client = object()
    conn.tts = SimpleNamespace(tts_text_queue=Queue(), tts_one_sentence=Mock())
    conn.llm = Mock(wraps=model)

    dispatched = []

    async def execute(current, name, arguments):
        if name != "lookup_stroke":
            raise ValueError("Unexpected model tool")
        dispatched.append({key: value for key, value in arguments.items() if key != "turn"})
        return await stroke.lookup_stroke(current, **arguments)

    definition = ToolDefinition(name="lookup_stroke", description=stroke.lookup_stroke_function_desc,
                                tool_type=ToolType.SERVER_PLUGIN)
    manager = ToolManager(conn)
    manager.register_executor(ToolType.SERVER_PLUGIN, SimpleNamespace(
        get_tools=lambda: {"lookup_stroke": definition}, execute=execute))
    handler = UnifiedToolHandler.__new__(UnifiedToolHandler)
    handler.conn, handler.config, handler.logger, handler.tool_manager = conn, conn.config, conn.logger, manager
    conn.func_handler = handler
    return conn, dispatched


async def replay(transcript, conn, dispatched):
    dispatched.clear()
    conn.tts.tts_one_sentence.reset_mock()
    conn.tts.tts_text_queue = Queue()
    conn.llm.reset_mock()
    request = json.dumps({"content": transcript, "language": "zh", "emotion": "😶"}, ensure_ascii=False)
    started = perf_counter()
    with patch.object(stroke, "_preview_image", new_callable=AsyncMock) as preview:
        await asyncio.to_thread(conn.chat, request, spoken=True)
    previews = [chr(int(Path(urlsplit(call.args[1]).path).stem, 16)) for call in preview.await_args_list]
    spoken = [call.kwargs["content_detail"] for call in conn.tts.tts_one_sentence.call_args_list]
    queued = [item.content_detail for item in conn.tts.tts_text_queue.queue if item.content_type == ContentType.TEXT]
    return {"preview": previews, "reply": "".join(spoken + queued), "dispatched": dispatched,
            "model_calls": conn.llm.response_with_functions.call_count + conn.llm.response.call_count,
            "ms": round(1000 * (perf_counter() - started))}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    suites = parser.add_mutually_exclusive_group()
    suites.add_argument("--challenge", action="store_const", dest="dataset", const="hk_lookup_challenge.tsv",
                        help="Use the fresh expressions and follow-up suite")
    suites.add_argument("--validation", action="store_const", dest="dataset", const="hk_lookup_validation.tsv",
                        help="Use the independent final validation examples")
    parser.set_defaults(dataset="hk_lookup_holdout.tsv")
    args = parser.parse_args()
    dataset = Path(__file__).with_name(args.dataset)
    device = os.environ.get("LOOKUP_EVAL_DEVICE_ID")
    if not device:
        raise SystemExit("Set LOOKUP_EVAL_DEVICE_ID to the registered speaker's ID.")
    logger.remove()
    with redirect_stdout(sys.stderr):
        model, prompt = await asyncio.wait_for(load_model_and_prompt(device), timeout=12)
    metrics = defaultdict(Counter)
    print(json.dumps({"dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
                      "model": "Singapore hy4-flash"}), flush=True)
    try:
        previous_episode = None
        with dataset.open(encoding="utf-8") as examples:
            for row in csv.DictReader(examples, delimiter="\t"):
                episode = row.get("episode", "-")
                if episode == "-" or episode != previous_episode:
                    conn, dispatched = session(model, prompt)
                previous_episode = episode
                outcome = await replay(row["transcript"], conn, dispatched)
                expected = row["expected"]
                grade = result_type(expected, outcome["preview"], outcome["reply"], outcome["dispatched"])
                metrics[row["group"]][grade] += 1
                if outcome["model_calls"] != 1:
                    metrics[row["group"]]["unexpected_model_calls"] += 1
                print(json.dumps({**row, **outcome, "result": grade}, ensure_ascii=False), flush=True)
    finally:
        model.client.close()
    print(json.dumps({"by_group": metrics}, ensure_ascii=False))
    success = {"correct_glyph", "correct_chat", "correct_clarification", "correct_no_preview"}
    return int(any(key not in success for counts in metrics.values() for key in counts))


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as error:
        # The manager response and provider configuration contain credentials.
        print(f"Evaluation failed ({type(error).__name__}).", file=sys.stderr)
        raise SystemExit(2)
