import pytest
import numpy as np
from unittest.mock import MagicMock, patch


def test_silero_vad_imports():
    """VAD module imports without error."""
    from ai.vad.silero_vad import SileroVAD
    assert SileroVAD is not None


def test_pcm_to_float32_converts_correctly():
    """16-bit PCM bytes convert to float32 in [-1.0, 1.0]."""
    from ai.vad.silero_vad import pcm_to_float32
    # 16-bit max positive = 32767 → float ~1.0
    pcm = (32767).to_bytes(2, "little", signed=True)
    result = pcm_to_float32(pcm)
    assert abs(result[0] - 1.0) < 0.001


def test_pcm_to_float32_zero():
    from ai.vad.silero_vad import pcm_to_float32
    pcm = (0).to_bytes(2, "little", signed=True)
    result = pcm_to_float32(pcm)
    assert result[0] == 0.0


def test_pcm_to_float32_negative():
    from ai.vad.silero_vad import pcm_to_float32
    pcm = (-16384).to_bytes(2, "little", signed=True)
    result = pcm_to_float32(pcm)
    assert -0.6 < result[0] < -0.4


def test_silero_vad_reset_clears_state():
    """reset() clears consecutive positive frame counter."""
    from ai.vad.silero_vad import SileroVAD
    vad = SileroVAD.__new__(SileroVAD)
    vad._consecutive_positives = 3
    vad._model = MagicMock()
    vad.reset()
    assert vad._consecutive_positives == 0


def test_speech_detected_requires_two_consecutive_frames():
    """is_speech_detected() returns True only after 2 consecutive positive frames."""
    from ai.vad.silero_vad import SileroVAD
    vad = SileroVAD.__new__(SileroVAD)
    vad._consecutive_positives = 0

    # First positive frame
    vad._consecutive_positives = 1
    assert vad.is_speech_detected() is False

    # Second consecutive positive frame
    vad._consecutive_positives = 2
    assert vad.is_speech_detected() is True


def test_silero_vad_confidence_threshold():
    """Scores above 0.5 increment counter; below reset it."""
    from ai.vad.silero_vad import SileroVAD
    vad = SileroVAD.__new__(SileroVAD)
    vad._consecutive_positives = 0
    vad._model = None  # not loading model in unit test

    vad._update_state(0.8)
    assert vad._consecutive_positives == 1

    vad._update_state(0.3)
    assert vad._consecutive_positives == 0


def test_non_consecutive_frames_do_not_trigger_detection():
    """A low-confidence frame between two high-confidence frames resets the counter."""
    from ai.vad.silero_vad import SileroVAD
    vad = SileroVAD.__new__(SileroVAD)
    vad._consecutive_positives = 0
    vad._model = None

    vad._update_state(0.8)   # frame 1: positive
    vad._update_state(0.3)   # frame 2: negative → resets counter
    vad._update_state(0.8)   # frame 3: positive (only 1 consecutive)

    assert vad.is_speech_detected() is False
