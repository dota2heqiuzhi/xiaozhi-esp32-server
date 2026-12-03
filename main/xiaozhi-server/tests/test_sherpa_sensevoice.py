import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from core.providers.asr import sherpa_sensevoice

MODEL_DIR = os.environ.get("SENSEVOICE_ONNX_DIR", "models/sensevoice-int8")
EXAMPLE = "models/SenseVoiceSmall/example/zh.mp3"


def _artifacts(pcm: bytes):
    return SimpleNamespace(pcm_bytes=pcm, file_path=None)


class FakeRecognizer:
    def __init__(self):
        self.calls = 0

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda sr, x: None, result=None)

    def decode_stream(self, stream):
        self.calls += 1
        stream.result = SimpleNamespace(lang="<|zh|>", emotion="<|HAPPY|>", event="<|Speech|>", text="龙字怎么写")


class ShapeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        for name in ("model.int8.onnx", "tokens.txt"):
            open(os.path.join(self.tmp.name, name), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    @patch.object(sherpa_sensevoice.sherpa_onnx.OfflineRecognizer, "from_sense_voice")
    def test_returns_fun_local_dict_and_reads_threads(self, factory):
        factory.return_value = FakeRecognizer()
        p = sherpa_sensevoice.ASRProvider(
            {"model_dir": self.tmp.name, "output_dir": self.tmp.name, "num_threads": "3"}, True)
        self.assertEqual(factory.call_args.kwargs["num_threads"], 3)
        text, path = asyncio.run(p.speech_to_text([], "s", artifacts=_artifacts(b"\0\0" * 1600)))
        self.assertEqual(text["language"], "zh")
        self.assertEqual(text["content"], "龙字怎么写")
        self.assertIn("emotion", text)
        self.assertIsNone(path)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["model.int8.onnx", "tokens.txt"])  # no audio written

    @patch.object(sherpa_sensevoice.sherpa_onnx.OfflineRecognizer, "from_sense_voice")
    def test_no_artifacts_returns_empty(self, factory):
        factory.return_value = FakeRecognizer()
        p = sherpa_sensevoice.ASRProvider({"model_dir": self.tmp.name, "output_dir": self.tmp.name}, True)
        self.assertEqual(asyncio.run(p.speech_to_text([], "s", artifacts=None)), ("", None))
        self.assertEqual(factory.return_value.calls, 0)

    def test_missing_model_fails_without_download(self):
        with self.assertRaises(FileNotFoundError):
            sherpa_sensevoice.ASRProvider({"model_dir": os.path.join(self.tmp.name, "nope")}, True)


@unittest.skipUnless(os.path.isfile(os.path.join(MODEL_DIR, "model.int8.onnx")), "SenseVoice ONNX model not mounted")
class RealModelTest(unittest.TestCase):
    def test_upstream_zh_example(self):
        import librosa
        wav, _ = librosa.load(EXAMPLE, sr=16000, mono=True)
        pcm = (np.clip(wav, -1, 1) * 32767).astype(np.int16).tobytes()
        with tempfile.TemporaryDirectory() as out:
            p = sherpa_sensevoice.ASRProvider({"model_dir": MODEL_DIR, "output_dir": out}, True)
            text, _ = asyncio.run(p.speech_to_text([], "s", artifacts=_artifacts(pcm)))
            self.assertEqual(os.listdir(out), [])
        self.assertEqual(text["language"], "zh")
        self.assertGreater(len(text["content"]), 5)


if __name__ == "__main__":
    unittest.main()
