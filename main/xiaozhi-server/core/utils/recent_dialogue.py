"""Carry the last few turns over to the same device's next connection.

The speaker opens a new WebSocket after about three idle minutes. A child who
comes back to the same character ("不对，是背景的景") should not lose the
clues from a moment ago, so recent turns are kept in memory for a short time.
Nothing is written to disk.
"""

import threading
import time

KEEP_SECONDS = 300
MAX_MESSAGES = 16

_lock = threading.Lock()
_store: dict[str, tuple[float, list]] = {}


def save(device_id: str | None, messages: list) -> None:
    if not device_id:
        return
    kept = [m for m in messages if m.role != "system" and not getattr(m, "is_temporary", False)]
    kept = kept[-MAX_MESSAGES:]
    # Start at a user turn so an assistant tool call is never cut from its result.
    while kept and kept[0].role != "user":
        kept.pop(0)
    with _lock:
        if kept:
            _store[device_id] = (time.monotonic() + KEEP_SECONDS, kept)
        else:
            _store.pop(device_id, None)


def restore(device_id: str | None) -> list:
    if not device_id:
        return []
    with _lock:
        entry = _store.pop(device_id, None)
    if entry is None or time.monotonic() > entry[0]:
        return []
    return entry[1]
