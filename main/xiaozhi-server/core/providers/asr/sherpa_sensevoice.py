"""SenseVoiceSmall on sherpa-onnx (int8), in-memory, non-blocking.

Same model as fun_local, but runs the ONNX export (CMVN baked in) on CPU.
On a 4-core Celeron N5105 this is ~3x faster than FunASR/torch with equal or better
accuracy. Returns the same dict as fun_local (language / emotion / content).

Config:
  type: sherpa_sensevoice
  model_dir: directory with model.int8.onnx (or model.onnx) and tokens.txt
  num_threads: ONNX threads, default 4
  model_file: optional, defaults to model.int8.onnx
"""
import asyncio
import os
import time
from typing import List, Optional, Tuple

import numpy as np
import sherpa_onnx

from config.logger import setup_logging
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.providers.asr.utils import lang_tag_filter

TAG = __name__
logger = setup_logging()


class ASRProvider(ASRProviderBase):
    def __init__(self, config: dict, delete_audio_file: bool):
        super().__init__()
        self.interface_type = InterfaceType.LOCAL
        self.model_dir = config.get("model_dir")
        self.output_dir = config.get("output_dir", "tmp/")
        self.delete_audio_file = delete_audio_file
        self.num_threads = int(config.get("num_threads") or 4)
        model_path = os.path.join(self.model_dir, config.get("model_file") or "model.int8.onnx")
        tokens_path = os.path.join(self.model_dir, "tokens.txt")
        # No auto-download: a missing model must fail loudly, never reach out to a new domain.
        for path in (model_path, tokens_path):
            if not os.path.isfile(path):
                raise FileNotFoundError(f"SenseVoice ONNX 模型文件不存在: {path}")
        os.makedirs(self.output_dir, exist_ok=True)

        start = time.time()
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=model_path,
            tokens=tokens_path,
            num_threads=self.num_threads,
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
            language="auto",
            use_itn=True,
            debug=False,
        )
        logger.bind(tag=TAG).info(
            f"SenseVoice ONNX 已加载: {os.path.basename(model_path)}, "
            f"{self.num_threads} 线程, 耗时 {time.time() - start:.1f}s"
        )

    def _decode(self, pcm_bytes: bytes) -> str:
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        self.recognizer.decode_stream(stream)
        r = stream.result
        # Rebuild FunASR-style tags so lang_tag_filter yields the same dict as fun_local.
        return f"{r.lang or ''}{r.emotion or ''}{r.event or ''}{r.text}"

    async def speech_to_text(
        self, opus_data: List[bytes], session_id: str, audio_format="opus", artifacts=None
    ) -> Tuple[Optional[str], Optional[str]]:
        if artifacts is None:
            return "", None
        try:
            start = time.time()
            raw = await asyncio.to_thread(self._decode, artifacts.pcm_bytes)
            text = lang_tag_filter(raw)
            content = text["content"] if isinstance(text, dict) else text
            # INFO 只记耗时和时长（不记文字），便于长期观察延迟。
            logger.bind(tag=TAG).info(
                f"ASR_TIMING asr_s={time.time() - start:.3f} audio_s={len(artifacts.pcm_bytes) / 32000:.2f}"
            )
            logger.bind(tag=TAG).debug(f"语音识别结果: {content}")
            return text, artifacts.file_path
        except Exception as e:
            logger.bind(tag=TAG).error(f"语音识别失败: {e}", exc_info=True)
            return "", None
