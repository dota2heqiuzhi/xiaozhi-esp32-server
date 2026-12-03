"""Append-only local archive of what the device heard, one file per utterance.

Enabled only when the ``XIAOZHI_VOICE_ARCHIVE_DIR`` environment variable names a
directory. Each utterance the VAD hands to ASR is written as it arrived: Opus
packets go into an Ogg Opus file without re-encoding, PCM goes into a WAV file.
A JSON line per utterance is appended to ``YYYY/MM/DD/index.jsonl`` with the
time, device, session, duration, sha256 and the ASR result.

Writing happens on a worker thread and never raises into the conversation.
"""

import os
import json
import wave
import struct
import hashlib
import threading
from datetime import datetime
from typing import List, Optional

from config.logger import setup_logging

TAG = __name__
logger = setup_logging()

ENV_DIR = "XIAOZHI_VOICE_ARCHIVE_DIR"
_index_lock = threading.Lock()
_seq_lock = threading.Lock()
_seq = 0


def archive_dir() -> Optional[str]:
    path = os.environ.get(ENV_DIR, "").strip()
    return path or None


# ---------------------------------------------------------------- Ogg Opus

def _crc_table():
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else (r << 1)
        table.append(r & 0xFFFFFFFF)
    return table


_CRC = _crc_table()


def _ogg_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[((crc >> 24) & 0xFF) ^ b]
    return crc


def _ogg_page(packets: List[bytes], granule: int, serial: int, seq: int, flags: int) -> bytes:
    lacing = bytearray()
    for p in packets:
        n = len(p)
        lacing.extend([255] * (n // 255))
        lacing.append(n % 255)
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, serial, seq, 0, len(lacing))
    page = bytearray(header + bytes(lacing) + b"".join(packets))
    struct.pack_into("<I", page, 22, _ogg_crc(bytes(page)))
    return bytes(page)


def opus_packet_samples(packet: bytes) -> int:
    """Samples at 48 kHz carried by one Opus packet (RFC 6716, section 3.1)."""
    if not packet:
        return 0
    toc = packet[0]
    config = toc >> 3
    if config < 12:
        frame = (480, 960, 1920, 2880)[config & 3]
    elif config < 16:
        frame = (480, 960)[config & 1]
    else:
        frame = (120, 240, 480, 960)[config & 3]
    code = toc & 3
    if code == 0:
        count = 1
    elif code in (1, 2):
        count = 2
    else:
        count = packet[1] & 0x3F if len(packet) > 1 else 0
    return frame * count


def ogg_opus_bytes(packets: List[bytes], input_rate: int = 16000, serial: int = 1) -> bytes:
    """Wrap raw mono Opus packets in an Ogg Opus stream (RFC 7845), bit-exact."""
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, 0, input_rate, 0, 0)
    vendor = b"xiaozhi voice archive"
    tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
    out = [_ogg_page([head], 0, serial, 0, 0x02), _ogg_page([tags], 0, serial, 1, 0)]
    seq, granule = 2, 0
    page, segs = [], 0
    audio = [p for p in packets if p]
    for i, p in enumerate(audio):
        need = len(p) // 255 + 1
        if page and segs + need > 255:
            out.append(_ogg_page(page, granule, serial, seq, 0))
            seq, page, segs = seq + 1, [], 0
        page.append(p)
        segs += need
        granule += opus_packet_samples(p)
        if len(page) >= 50 and i != len(audio) - 1:
            out.append(_ogg_page(page, granule, serial, seq, 0))
            seq, page, segs = seq + 1, [], 0
    out.append(_ogg_page(page, granule, serial, seq, 0x04))
    return b"".join(out)


def _wav_bytes(pcm: bytes, rate: int = 16000) -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - len(pcm) % 2])
    return buf.getvalue()


# ---------------------------------------------------------------- archive

def _split_asr(asr_text):
    """ASR may return a dict (FunASR: content/language/emotion) or plain text."""
    if isinstance(asr_text, dict):
        return (
            asr_text.get("content", ""),
            asr_text.get("language"),
            asr_text.get("emotion"),
        )
    return (asr_text if isinstance(asr_text, str) else None), None, None


def write_utterance(
    root: str,
    packets: List[bytes],
    audio_format: str,
    ended_at: float,
    device_id: Optional[str],
    session_id: Optional[str],
    asr_text=None,
    asr_error: Optional[str] = None,
    superseded: bool = False,
    source: str = "live",
) -> Optional[str]:
    """Write one utterance and its index line. Returns the relative file path."""
    global _seq
    if audio_format == "pcm":
        data = _wav_bytes(b"".join(packets))
        ext, fmt = "wav", "wav-pcm16-16k"
        duration = (len(data) - 44) / 32000
    else:
        with _seq_lock:
            _seq = (_seq + 1) & 0x7FFFFFFF
            serial = _seq or 1
        data = ogg_opus_bytes(packets, serial=serial)
        ext, fmt = "opus", "ogg-opus"
        duration = sum(opus_packet_samples(p) for p in packets if p) / 48000
    if not data:
        return None

    local = datetime.fromtimestamp(ended_at).astimezone()
    day = local.strftime("%Y/%m/%d")
    name = f"{local.strftime('%H%M%S')}.{local.microsecond // 1000:03d}_{(session_id or 'nosession')[:8]}"
    directory = os.path.join(root, day)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    rel = f"{day}/{name}.{ext}"
    path = os.path.join(root, rel)
    n = 1
    while os.path.exists(path):
        n += 1
        rel = f"{day}/{name}-{n}.{ext}"
        path = os.path.join(root, rel)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

    text, language, emotion = _split_asr(asr_text)
    entry = {
        "time": local.isoformat(timespec="milliseconds"),
        "epoch_ms": int(ended_at * 1000),
        "device": device_id,
        "session": session_id,
        "file": rel,
        "format": fmt,
        "duration_s": round(duration, 3),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": text,
        "language": language,
        "emotion": emotion,
        "source": source,
    }
    if asr_error:
        entry["asr_error"] = asr_error
    if superseded:
        entry["superseded"] = True
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with _index_lock:
        with open(os.path.join(directory, "index.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    return rel


def archive_utterance(conn, packets: List[bytes], ended_at: float, asr_text=None,
                      asr_error: Optional[str] = None, superseded: bool = False) -> None:
    """Fire-and-forget from the event loop; failures are only logged."""
    root = archive_dir()
    if not root or not packets:
        return
    args = dict(
        root=root,
        packets=list(packets),
        audio_format=getattr(conn, "audio_format", "opus"),
        ended_at=ended_at,
        device_id=getattr(conn, "device_id", None),
        session_id=getattr(conn, "session_id", None),
        asr_text=asr_text,
        asr_error=asr_error,
        superseded=superseded,
    )

    def run():
        try:
            write_utterance(**args)
        except Exception as e:
            logger.bind(tag=TAG).error(f"语音存档失败: {e}")

    loop = getattr(conn, "loop", None)
    try:
        if loop is not None and loop.is_running():
            loop.run_in_executor(None, run)
        else:
            threading.Thread(target=run, daemon=True).start()
    except Exception as e:
        logger.bind(tag=TAG).error(f"语音存档提交失败: {e}")
