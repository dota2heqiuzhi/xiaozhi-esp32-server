import asyncio
import json
import os
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import opuslib_next

from core.providers.asr import base as asr_base
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils import voice_archive


def encode_packets(seconds=1.2):
    enc = opuslib_next.Encoder(16000, 1, opuslib_next.APPLICATION_VOIP)
    t = np.arange(int(16000 * seconds)) / 16000
    pcm = (0.3 * np.sin(2 * np.pi * 300 * t) * 32767).astype(np.int16)
    frame = 960  # 60 ms, as the device sends
    return [enc.encode(pcm[i:i + frame].tobytes(), frame) for i in range(0, len(pcm) - frame + 1, frame)]


def read_ogg(data):
    """Return (pages, packets) and check every page checksum."""
    pages, packets, partial, pos = [], [], b"", 0
    while pos < len(data):
        assert data[pos:pos + 4] == b"OggS"
        _, _, flags, granule, serial, seq, crc, nseg = struct.unpack_from("<4sBBqIIIB", data, pos)
        lacing = data[pos + 27:pos + 27 + nseg]
        size = 27 + nseg + sum(lacing)
        page = bytearray(data[pos:pos + size])
        page[22:26] = b"\0\0\0\0"
        assert voice_archive._ogg_crc(bytes(page)) == crc, "bad page crc"
        body, off = data[pos + 27 + nseg:pos + size], 0
        for lace in lacing:
            partial += body[off:off + lace]
            off += lace
            if lace < 255:
                packets.append(partial)
                partial = b""
        pages.append((flags, granule, seq))
        pos += size
    return pages, packets


class OggOpusTests(unittest.TestCase):
    def test_packets_round_trip_bit_exact(self):
        packets = encode_packets()
        data = voice_archive.ogg_opus_bytes(packets)
        pages, out = read_ogg(data)
        self.assertEqual(out[0][:8], b"OpusHead")
        self.assertEqual(out[1][:8], b"OpusTags")
        self.assertEqual(out[2:], packets)
        self.assertEqual(pages[0][0], 0x02)
        self.assertEqual(pages[-1][0] & 0x04, 0x04)
        self.assertEqual(pages[-1][1], 2880 * len(packets))
        self.assertEqual([p[2] for p in pages], list(range(len(pages))))

    def test_large_packets_split_into_pages(self):
        packets = [bytes([0x78]) + bytes(600)] * 200
        _, out = read_ogg(voice_archive.ogg_opus_bytes(packets))
        self.assertEqual(out[2:], packets)

    def test_written_file_decodes_and_index_line(self):
        packets = encode_packets(1.2)
        with tempfile.TemporaryDirectory() as root:
            rel = voice_archive.write_utterance(
                root, packets, "opus", 1764738000.123, "ac:a7:04:1e:ad:34", "abcdef0123",
                asr_text={"content": "测试", "language": "zh", "emotion": "NEUTRAL"},
            )
            self.assertTrue(rel.endswith("_abcdef01.opus"))
            import soundfile

            audio, rate = soundfile.read(os.path.join(root, rel))
            self.assertIn(rate, (16000, 48000))
            self.assertAlmostEqual(len(audio) / rate, 1.2, delta=0.07)
            day = os.path.dirname(os.path.join(root, rel))
            entry = json.loads(open(os.path.join(day, "index.jsonl"), encoding="utf-8").read())
            self.assertEqual(entry["file"], rel)
            self.assertEqual(entry["text"], "测试")
            self.assertEqual(entry["language"], "zh")
            self.assertEqual(entry["device"], "ac:a7:04:1e:ad:34")
            self.assertAlmostEqual(entry["duration_s"], 1.2, places=2)
            self.assertEqual(oct(os.stat(day).st_mode & 0o777), "0o700")
            self.assertFalse([f for f in os.listdir(day) if f.endswith(".part")])

    def test_pcm_written_as_wav_and_same_millisecond_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as root:
            a = voice_archive.write_utterance(root, [b"\0\1" * 1600], "pcm", 1764738000.5, None, "s", "")
            b = voice_archive.write_utterance(root, [b"\0\1" * 1600], "pcm", 1764738000.5, None, "s", "")
            self.assertNotEqual(a, b)
            self.assertTrue(a.endswith(".wav"))

    def test_disabled_without_env(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(voice_archive.ENV_DIR, None)
            with patch.object(voice_archive, "write_utterance") as write:
                voice_archive.archive_utterance(SimpleNamespace(), [b"x"], 0.0, "hi")
                write.assert_not_called()


class ArchiveFromVoiceStopTests(unittest.IsolatedAsyncioTestCase):
    class ASR(ASRProviderBase):
        interface_type = InterfaceType.LOCAL

        async def speech_to_text(self, *args, **kwargs):
            raise AssertionError("intercepted")

    def make(self):
        asr = self.ASR()
        conn = SimpleNamespace(
            active_listen_start_id=1, latest_listen_start_id=1, audio_format="pcm",
            voiceprint_provider=None, session_id="sess", device_id="dev",
            loop=asyncio.get_running_loop(), logger=Mock(),
        )
        return asr, conn

    async def test_archives_text_then_chats(self):
        asr, conn = self.make()
        asr.speech_to_text_wrapper = AsyncMock(return_value=("你好", None))
        with patch.object(asr_base, "archive_utterance") as arch, \
                patch.object(asr_base, "startToChat", AsyncMock()) as chat, \
                patch.object(asr_base, "enqueue_asr_report"):
            await asr.handle_voice_stop(conn, [b"\0\0" * 800])
        arch.assert_called_once()
        self.assertEqual(arch.call_args.kwargs["asr_text"], "你好")
        self.assertFalse(arch.call_args.kwargs["superseded"])
        chat.assert_awaited_once()

    async def test_archives_empty_and_failed_recognition(self):
        asr, conn = self.make()
        asr.speech_to_text_wrapper = AsyncMock(side_effect=RuntimeError("boom"))
        with patch.object(asr_base, "archive_utterance") as arch, \
                patch.object(asr_base, "startToChat", AsyncMock()) as chat, \
                patch.object(asr_base, "enqueue_asr_report"):
            await asr.handle_voice_stop(conn, [b"\0\0" * 800])
        self.assertEqual(arch.call_args.kwargs["asr_error"], "boom")
        chat.assert_not_awaited()

    async def test_archives_superseded_turn_without_chat(self):
        asr, conn = self.make()
        conn.latest_listen_start_id = 2
        asr.speech_to_text_wrapper = AsyncMock(return_value=("旧", None))
        with patch.object(asr_base, "archive_utterance") as arch, \
                patch.object(asr_base, "startToChat", AsyncMock()) as chat:
            await asr.handle_voice_stop(conn, [b"\0\0" * 800])
        self.assertTrue(arch.call_args.kwargs["superseded"])
        chat.assert_not_awaited()

    async def test_real_write_from_event_loop(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {voice_archive.ENV_DIR: root}):
            conn = SimpleNamespace(audio_format="opus", device_id="d", session_id="s1",
                                   loop=asyncio.get_running_loop())
            voice_archive.archive_utterance(conn, encode_packets(0.6), 1764738000.0, asr_text="嗯")
            for _ in range(100):
                found = [f for _, _, fs in os.walk(root) for f in fs if f.endswith(".opus")]
                if found:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(found), 1)


if __name__ == "__main__":
    unittest.main()
