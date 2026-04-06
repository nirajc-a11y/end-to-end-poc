import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture
def mock_bridge():
    bridge = MagicMock()
    bridge.on_audio_captured = None
    bridge.livekit_to_plivo = MagicMock(return_value=b"\x00" * 160)
    bridge.queue_plivo_audio = MagicMock()
    bridge.clear_audio_queue = MagicMock()
    return bridge


@pytest.fixture
def pipeline(mock_bridge):
    with patch("ai.pipeline.DeepgramSTT"), \
         patch("ai.pipeline.SileroVAD") as MockVAD:
        mock_vad = MagicMock()
        mock_vad.load = MagicMock()
        mock_vad.reset = MagicMock()
        mock_vad.is_speech_detected = MagicMock(return_value=False)
        mock_vad.process_chunk = AsyncMock(return_value=0.0)
        MockVAD.return_value = mock_vad

        from ai.pipeline import AIPipeline
        p = AIPipeline("call-1", mock_bridge)
        p._vad = mock_vad
        return p


@pytest.mark.asyncio
async def test_interrupt_cancels_llm_task(pipeline, mock_bridge):
    """_handle_interrupt cancels the active LLM task."""
    from ai.state import AIState

    pipeline.state.state = AIState.SPEAKING
    pipeline._running = True

    async def _long_running():
        await asyncio.sleep(10)

    task = asyncio.create_task(_long_running())
    pipeline._current_llm_task = task

    await pipeline._handle_interrupt()

    assert task.cancelled()
    assert mock_bridge.clear_audio_queue.called


@pytest.mark.asyncio
async def test_interrupt_transitions_to_listening(pipeline, mock_bridge):
    """_handle_interrupt transitions state to LISTENING."""
    from ai.state import AIState

    pipeline.state.state = AIState.SPEAKING
    pipeline._running = True
    pipeline._current_llm_task = None

    await pipeline._handle_interrupt()

    assert pipeline.state.state == AIState.LISTENING


@pytest.mark.asyncio
async def test_interrupt_ignored_when_not_speaking(pipeline, mock_bridge):
    """_handle_interrupt is a no-op when not in SPEAKING state."""
    from ai.state import AIState

    pipeline.state.state = AIState.LISTENING
    pipeline._running = True
    pipeline._current_llm_task = None

    await pipeline._handle_interrupt()

    assert pipeline.state.state == AIState.LISTENING
    assert not mock_bridge.clear_audio_queue.called


@pytest.mark.asyncio
async def test_vad_not_checked_when_listening(pipeline, mock_bridge):
    """VAD is not run when state is LISTENING."""
    from ai.state import AIState

    pipeline.state.state = AIState.LISTENING
    pipeline._running = True

    pcm_chunk = b"\x00" * 960
    await pipeline._on_audio_frame(pcm_chunk)

    pipeline._vad.process_chunk.assert_not_called()


@pytest.mark.asyncio
async def test_vad_checked_when_speaking(pipeline, mock_bridge):
    """VAD is run when state is SPEAKING and buffer has enough data."""
    from ai.state import AIState

    pipeline.state.state = AIState.SPEAKING
    pipeline._running = True
    pipeline._vad_buffer = bytearray()

    pcm_chunk = b"\x00" * 960
    await pipeline._on_audio_frame(pcm_chunk)

    pipeline._vad.process_chunk.assert_called_once()
