"""
Silero VAD wrapper for real-time speech onset detection.

Uses 30ms audio chunks at 16kHz (480 samples).
Speech onset requires 2 consecutive frames with confidence > 0.5 (~60ms latency).
"""
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 480          # 30ms at 16kHz
SPEECH_THRESHOLD = 0.5
ONSET_FRAMES_REQUIRED = 2    # 2 consecutive → ~60ms detection latency

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="silero-vad")


def pcm_to_float32(pcm_bytes: bytes) -> np.ndarray:
    """Convert raw 16-bit little-endian PCM bytes to float32 array in [-1.0, 1.0]."""
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    return samples.astype(np.float32) / 32768.0


class SileroVAD:
    """
    Non-blocking Silero VAD wrapper.

    Usage:
        vad = SileroVAD()
        vad.load()
        score = await vad.process_chunk(pcm_bytes)  # async via executor
    """

    def __init__(self):
        self._model = None
        self._consecutive_positives = 0

    def load(self) -> None:
        """Load Silero VAD model. Call once at startup."""
        try:
            from silero_vad import load_silero_vad
            self._model = load_silero_vad(onnx=True)
            logger.info("Silero VAD ONNX model loaded")
        except Exception as e:
            logger.error(f"Failed to load Silero VAD: {e}")
            self._model = None

    def reset(self) -> None:
        """Reset consecutive positive frame counter (call on state change)."""
        self._consecutive_positives = 0

    def _update_state(self, confidence: float) -> None:
        """Update consecutive positive counter based on confidence score."""
        if confidence >= SPEECH_THRESHOLD:
            self._consecutive_positives += 1
        else:
            self._consecutive_positives = 0

    def is_speech_detected(self) -> bool:
        """Returns True if speech onset confirmed (2 consecutive positive frames)."""
        return self._consecutive_positives >= ONSET_FRAMES_REQUIRED

    def process_chunk_sync(self, pcm_bytes: bytes) -> float:
        """
        Run VAD on a 30ms PCM chunk synchronously.
        Returns confidence score in [0.0, 1.0]. Returns 0.0 if model not loaded.
        """
        if self._model is None:
            return 0.0
        try:
            import torch
            audio = pcm_to_float32(pcm_bytes)
            # Pad or trim to exact FRAME_SAMPLES
            if len(audio) < FRAME_SAMPLES:
                audio = np.pad(audio, (0, FRAME_SAMPLES - len(audio)))
            else:
                audio = audio[:FRAME_SAMPLES]
            tensor = torch.from_numpy(audio).unsqueeze(0)
            confidence = float(self._model(tensor, SAMPLE_RATE).item())
            self._update_state(confidence)
            return confidence
        except Exception as e:
            logger.warning(f"VAD chunk error: {e}")
            return 0.0

    async def process_chunk(self, pcm_bytes: bytes) -> float:
        """Async wrapper — runs VAD inference in thread pool to avoid blocking event loop."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_executor, self.process_chunk_sync, pcm_bytes)
