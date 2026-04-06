# Phase 3 — Interrupt Handling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI stops speaking immediately (<200ms) when caller interrupts, using Silero VAD for speech onset detection.

**Architecture:** A `SileroVAD` class wraps the silero-vad ONNX model running in a thread pool (non-blocking). `AIPipeline` runs VAD frames in parallel during SPEAKING state. On interrupt, the pipeline cancels the current LLM/TTS task, flushes the audio queue, and transitions SPEAKING → INTERRUPTED → LISTENING. State machine gains INTERRUPTED state and timeout guards (10s) for PROCESSING/SPEAKING.

**Tech Stack:** `silero-vad` (PyPI, ONNX runtime), `onnxruntime`, `numpy`, existing `AIPipeline`, existing `AIStateManager`

---

## File Map

| File | Action | Responsibility |
|------|--------|---------------|
| `services/gateway/ai/vad/silero_vad.py` | Create | Wraps Silero VAD model; `process_chunk(pcm_bytes) -> float` |
| `services/gateway/ai/vad/__init__.py` | Create | Empty package init |
| `services/gateway/ai/state.py` | Modify | Add INTERRUPTED state + transitions; add state timeout support |
| `services/gateway/ai/pipeline.py` | Modify | VAD loop during SPEAKING; interrupt handler; INTERRUPTED→LISTENING recovery |
| `services/gateway/bridge/media_bridge.py` | Modify | Expose `clear_audio_queue()` to flush TTS buffer on interrupt |
| `services/gateway/requirements.txt` | Modify | Add silero-vad, onnxruntime, numpy |
| `tests/gateway/test_silero_vad.py` | Create | Unit tests for VAD chunk processing |
| `tests/gateway/test_ai_state.py` | Modify | Add INTERRUPTED transition tests + timeout tests |
| `tests/gateway/test_pipeline_interrupt.py` | Create | Integration test: VAD interrupt cancels LLM task + flushes queue |

---

## Task 1: Add Dependencies

**Files:**
- Modify: `services/gateway/requirements.txt`

- [ ] **Step 1: Add silero-vad, onnxruntime, numpy to requirements.txt**

Append to `services/gateway/requirements.txt`:
```
silero-vad==5.1.2
onnxruntime==1.20.1
numpy>=1.26.0
```

- [ ] **Step 2: Install in venv**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pip install silero-vad==5.1.2 onnxruntime==1.20.1 "numpy>=1.26.0"
```

Expected: Successfully installed silero-vad, onnxruntime, numpy

- [ ] **Step 3: Commit**

```bash
git add services/gateway/requirements.txt
git commit -m "deps: add silero-vad, onnxruntime, numpy for Phase 3 interrupt handling"
```

---

## Task 2: INTERRUPTED State in AIStateManager

**Files:**
- Modify: `services/gateway/ai/state.py`
- Modify: `tests/gateway/test_ai_state.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests for INTERRUPTED state**

Open `tests/gateway/test_ai_state.py` and add after existing tests:

```python
def test_speaking_can_transition_to_interrupted():
    mgr = AIStateManager("test")
    mgr.state = AIState.SPEAKING
    mgr.transition(AIState.INTERRUPTED)
    assert mgr.state == AIState.INTERRUPTED


def test_interrupted_can_transition_to_listening():
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    mgr.transition(AIState.LISTENING)
    assert mgr.state == AIState.LISTENING


def test_interrupted_can_transition_to_idle():
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    mgr.transition(AIState.IDLE)
    assert mgr.state == AIState.IDLE


def test_listening_cannot_transition_to_interrupted():
    mgr = AIStateManager("test")
    mgr.state = AIState.LISTENING
    result = mgr.try_transition(AIState.INTERRUPTED)
    assert result is False


def test_is_speaking_false_when_interrupted():
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    assert mgr.is_speaking is False


def test_is_interrupted_property():
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    assert mgr.is_interrupted is True
    mgr.state = AIState.LISTENING
    assert mgr.is_interrupted is False
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_ai_state.py -v
```

Expected: FAIL — `AIState.INTERRUPTED` not defined, `is_interrupted` not defined

- [ ] **Step 3: Implement INTERRUPTED state**

Replace `services/gateway/ai/state.py` with:

```python
import asyncio
import logging
from enum import Enum
from typing import Set

logger = logging.getLogger(__name__)

STATE_TIMEOUT_SECONDS = 10.0  # Max time allowed in PROCESSING or SPEAKING


class AIState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"


_TRANSITIONS: dict[AIState, Set[AIState]] = {
    AIState.IDLE:        {AIState.LISTENING},
    AIState.LISTENING:   {AIState.PROCESSING, AIState.IDLE},
    AIState.PROCESSING:  {AIState.SPEAKING, AIState.LISTENING, AIState.IDLE, AIState.INTERRUPTED},
    AIState.SPEAKING:    {AIState.LISTENING, AIState.IDLE, AIState.INTERRUPTED},
    AIState.INTERRUPTED: {AIState.LISTENING, AIState.IDLE},
}


class InvalidTransitionError(Exception):
    pass


class AIStateManager:
    def __init__(self, call_id: str):
        self.call_id = call_id
        self.state = AIState.IDLE
        self._timeout_task: asyncio.Task | None = None

    def transition(self, new_state: AIState) -> None:
        allowed = _TRANSITIONS.get(self.state, set())
        if new_state not in allowed:
            raise InvalidTransitionError(
                f"[{self.call_id}] Cannot transition {self.state} → {new_state}"
            )
        self.state = new_state

    def try_transition(self, new_state: AIState) -> bool:
        try:
            self.transition(new_state)
            return True
        except InvalidTransitionError:
            return False

    def start_timeout(self, on_timeout_state: AIState, callback) -> None:
        """Start a timeout that fires if we stay in current state too long."""
        self._cancel_timeout()
        async def _run():
            await asyncio.sleep(STATE_TIMEOUT_SECONDS)
            logger.warning(
                f"[{self.call_id}] State timeout in {self.state} — forcing {on_timeout_state}"
            )
            await callback()
        self._timeout_task = asyncio.create_task(_run())

    def _cancel_timeout(self) -> None:
        if self._timeout_task and not self._timeout_task.done():
            self._timeout_task.cancel()
        self._timeout_task = None

    def cancel_timeout(self) -> None:
        self._cancel_timeout()

    @property
    def is_listening(self) -> bool:
        return self.state == AIState.LISTENING

    @property
    def is_processing(self) -> bool:
        return self.state == AIState.PROCESSING

    @property
    def is_speaking(self) -> bool:
        return self.state == AIState.SPEAKING

    @property
    def is_interrupted(self) -> bool:
        return self.state == AIState.INTERRUPTED
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_ai_state.py -v
```

Expected: All PASS

- [ ] **Step 5: Commit**

```bash
git add services/gateway/ai/state.py tests/gateway/test_ai_state.py
git commit -m "feat: add INTERRUPTED state and timeout support to AIStateManager"
```

---

## Task 3: SileroVAD Wrapper

**Files:**
- Create: `services/gateway/ai/vad/__init__.py`
- Create: `services/gateway/ai/vad/silero_vad.py`
- Create: `tests/gateway/test_silero_vad.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_silero_vad.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_silero_vad.py -v
```

Expected: FAIL — module `ai.vad.silero_vad` not found

- [ ] **Step 3: Create `services/gateway/ai/vad/__init__.py`**

Create empty file `services/gateway/ai/vad/__init__.py`.

- [ ] **Step 4: Implement `services/gateway/ai/vad/silero_vad.py`**

```python
"""
Silero VAD wrapper for real-time speech onset detection.

Uses 30ms audio chunks at 16kHz (480 samples).
Speech onset requires 2 consecutive frames with confidence > 0.5 (~60ms latency).
"""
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
        score = vad.process_chunk_sync(pcm_bytes)  # blocking, call in executor
        # or
        score = await vad.process_chunk(pcm_bytes)  # async via executor
    """

    def __init__(self):
        self._model = None
        self._consecutive_positives = 0

    def load(self) -> None:
        """Load Silero VAD model. Call once at startup."""
        try:
            import torch
            model, _ = torch.hub.load(
                repo_or_dir="snakers4/silero-vad",
                model="silero_vad",
                force_reload=False,
                onnx=False,
            )
            self._model = model
            logger.info("Silero VAD model loaded")
        except Exception:
            # Fall back to ONNX via silero-vad package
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
            logger.debug(f"VAD chunk error: {e}")
            return 0.0

    async def process_chunk(self, pcm_bytes: bytes) -> float:
        """Async wrapper — runs VAD inference in thread pool to avoid blocking event loop."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(_executor, self.process_chunk_sync, pcm_bytes)
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_silero_vad.py -v
```

Expected: All PASS

- [ ] **Step 6: Commit**

```bash
git add services/gateway/ai/vad/__init__.py services/gateway/ai/vad/silero_vad.py tests/gateway/test_silero_vad.py
git commit -m "feat: add SileroVAD wrapper for real-time speech onset detection"
```

---

## Task 4: MediaBridge — clear_audio_queue()

**Files:**
- Modify: `services/gateway/bridge/media_bridge.py`
- Modify: `tests/gateway/test_media_bridge.py`

### TDD: Write failing test first

- [ ] **Step 1: Write failing test**

Open `tests/gateway/test_media_bridge.py` and add:

```python
def test_clear_audio_queue_empties_queue():
    bridge = MediaBridge(call_id="test", room_name="room")
    bridge.queue_plivo_audio(b"chunk1")
    bridge.queue_plivo_audio(b"chunk2")
    bridge.clear_audio_queue()
    # After clearing, get_plivo_audio should return None immediately
    result = bridge._plivo_audio_queue._queue if hasattr(bridge._plivo_audio_queue, '_queue') else None
    # Verify queue is empty via the asyncio.Queue internal state
    assert bridge._plivo_audio_queue.empty()
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_media_bridge.py::test_clear_audio_queue_empties_queue -v
```

Expected: FAIL — `clear_audio_queue` not defined

- [ ] **Step 3: Add `clear_audio_queue()` to MediaBridge**

Open `services/gateway/bridge/media_bridge.py`. After the `queue_plivo_audio` method, add:

```python
    def clear_audio_queue(self) -> None:
        """Flush all queued Plivo audio (called on interrupt to stop TTS playback)."""
        while not self._plivo_audio_queue.empty():
            try:
                self._plivo_audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_media_bridge.py -v
```

Expected: All PASS

- [ ] **Step 5: Commit**

```bash
git add services/gateway/bridge/media_bridge.py tests/gateway/test_media_bridge.py
git commit -m "feat: add MediaBridge.clear_audio_queue() for interrupt flush"
```

---

## Task 5: AIPipeline — VAD Loop + Interrupt Handler

**Files:**
- Modify: `services/gateway/ai/pipeline.py`
- Create: `tests/gateway/test_pipeline_interrupt.py`

### Design

- VAD instance created in `__init__`, model loaded in `start()`
- New `_vad_buffer: bytearray` accumulates audio until 30ms (480 samples × 2 bytes = 960 bytes)
- `_on_audio_frame` feeds VAD buffer when state is SPEAKING
- When `vad.is_speech_detected()`: call `_handle_interrupt()`
- `_handle_interrupt()`: cancel `_current_llm_task`, flush queue, transition SPEAKING → INTERRUPTED → LISTENING
- State timeouts: start 10s timeout on entering PROCESSING and SPEAKING; cancel on any transition out
- `_respond` now calls `self.state.start_timeout(AIState.LISTENING, self._on_state_timeout)`
- `_on_state_timeout` is async: cancel task + flush + transition to LISTENING

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_pipeline_interrupt.py`:

```python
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

    # Create a long-running task to represent LLM/TTS work
    async def _long_running():
        await asyncio.sleep(10)

    task = asyncio.create_task(_long_running())
    pipeline._current_llm_task = task

    await pipeline._handle_interrupt()

    assert task.cancelled() or task.done()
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

    # State unchanged
    assert pipeline.state.state == AIState.LISTENING
    assert not mock_bridge.clear_audio_queue.called


@pytest.mark.asyncio
async def test_vad_not_checked_when_listening(pipeline, mock_bridge):
    """VAD is not run when state is LISTENING (only run during SPEAKING)."""
    from ai.state import AIState

    pipeline.state.state = AIState.LISTENING
    pipeline._running = True

    # Feed enough audio to fill 30ms buffer
    pcm_chunk = b"\x00" * 960
    await pipeline._on_audio_frame(pcm_chunk)

    # VAD process_chunk should NOT have been called
    pipeline._vad.process_chunk.assert_not_called()


@pytest.mark.asyncio
async def test_vad_checked_when_speaking(pipeline, mock_bridge):
    """VAD is run when state is SPEAKING and buffer has enough data."""
    from ai.state import AIState

    pipeline.state.state = AIState.SPEAKING
    pipeline._running = True
    pipeline._vad._vad_buffer = bytearray()

    # Feed 960 bytes (30ms of 16kHz 16-bit mono)
    pcm_chunk = b"\x00" * 960
    pipeline._vad_buffer = bytearray()  # ensure buffer starts empty
    await pipeline._on_audio_frame(pcm_chunk)

    # VAD process_chunk should have been called once
    pipeline._vad.process_chunk.assert_called_once()
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_pipeline_interrupt.py -v
```

Expected: FAIL — `_handle_interrupt` not defined, `SileroVAD` not imported

- [ ] **Step 3: Update `services/gateway/ai/pipeline.py`**

Replace the entire file with:

```python
import asyncio
import logging
import time
from typing import Optional, Callable, Awaitable

from ai.state import AIStateManager, AIState
from ai.stt.deepgram import DeepgramSTT
from ai.llm.groq import SentenceBuffer, stream_llm_response
from ai.tts.deepgram_aura import synthesize_speech
from ai.vad.silero_vad import SileroVAD
from bridge.media_bridge import MediaBridge
from config import settings

logger = logging.getLogger(__name__)

LATENCY_BUDGET_MS = 1500
VAD_FRAME_BYTES = 960  # 480 samples × 2 bytes = 30ms at 16kHz


class AIPipeline:
    """
    Orchestrates the full STT → LLM → TTS pipeline for a single call.

    Phase 3 additions:
    - SileroVAD runs during SPEAKING state to detect caller interrupts
    - Interrupt cancels LLM/TTS task, flushes audio queue, transitions to LISTENING
    - State timeouts (10s) prevent stuck PROCESSING/SPEAKING states

    Lifecycle:
        pipeline = AIPipeline(call_id, bridge)
        await pipeline.start()
        # ... call in progress ...
        await pipeline.stop()
    """

    def __init__(self, call_id: str, bridge: MediaBridge):
        self.call_id = call_id
        self.bridge = bridge
        self.state = AIStateManager(call_id)
        self._stt: Optional[DeepgramSTT] = None
        self._vad: SileroVAD = SileroVAD()
        self._vad_buffer: bytearray = bytearray()
        self._conversation_history: list[dict] = []
        self._running = False
        self._transcript_subscribers: list[asyncio.Queue] = []
        self._current_llm_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start the AI pipeline — connect STT, load VAD, and begin listening."""
        self._running = True
        self._vad.load()
        self._stt = DeepgramSTT(on_final_transcript=self._on_transcript)
        await self._stt.connect()
        self.state.transition(AIState.LISTENING)
        self.bridge.on_audio_captured = self._on_audio_frame
        logger.info(f"[{self.call_id}] AI pipeline started")

    async def stop(self) -> None:
        """Stop the AI pipeline cleanly."""
        self._running = False
        self.state.cancel_timeout()
        if self._current_llm_task and not self._current_llm_task.done():
            self._current_llm_task.cancel()
            try:
                await self._current_llm_task
            except asyncio.CancelledError:
                pass
        if self._stt:
            await self._stt.disconnect()
        self.state.try_transition(AIState.IDLE)
        self.bridge.on_audio_captured = None
        logger.info(f"[{self.call_id}] AI pipeline stopped")

    async def _on_audio_frame(self, pcm_bytes: bytes) -> None:
        """Called by MediaBridge for every audio frame captured from Plivo."""
        if self.state.is_listening and self._stt:
            await self._stt.send_audio(pcm_bytes)

        if self.state.is_speaking:
            self._vad_buffer.extend(pcm_bytes)
            while len(self._vad_buffer) >= VAD_FRAME_BYTES:
                frame = bytes(self._vad_buffer[:VAD_FRAME_BYTES])
                self._vad_buffer = self._vad_buffer[VAD_FRAME_BYTES:]
                await self._vad.process_chunk(frame)
                if self._vad.is_speech_detected():
                    logger.info(f"[{self.call_id}] VAD interrupt detected")
                    self._vad.reset()
                    await self._handle_interrupt()
                    break

    async def _handle_interrupt(self) -> None:
        """Handle caller interrupt: cancel TTS/LLM, flush audio, resume listening."""
        if not self.state.is_speaking:
            return

        logger.info(f"[{self.call_id}] Handling interrupt — cancelling LLM task")

        # Cancel current LLM/TTS task
        if self._current_llm_task and not self._current_llm_task.done():
            self._current_llm_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(self._current_llm_task), timeout=0.5)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

        # Flush queued TTS audio
        self.bridge.clear_audio_queue()

        # Transition SPEAKING → INTERRUPTED → LISTENING
        self.state.cancel_timeout()
        self.state.try_transition(AIState.INTERRUPTED)
        self.state.try_transition(AIState.LISTENING)
        self._vad.reset()

        logger.info(f"[{self.call_id}] Interrupt handled — now LISTENING")

    async def _on_state_timeout(self) -> None:
        """Called when PROCESSING or SPEAKING state exceeds 10s."""
        logger.warning(f"[{self.call_id}] State timeout — forcing interrupt recovery")
        await self._handle_interrupt()
        if not self.state.is_listening:
            self.state.try_transition(AIState.IDLE)

    async def _on_transcript(self, transcript: str) -> None:
        """Called by DeepgramSTT when a final transcript is ready."""
        if not self._running:
            return
        if not self.state.try_transition(AIState.PROCESSING):
            return

        self.state.start_timeout(AIState.LISTENING, self._on_state_timeout)

        t_start = time.monotonic()
        logger.info(f"[{self.call_id}] STT final: {transcript!r}")

        for q in self._transcript_subscribers:
            await q.put({"type": "transcript", "text": transcript, "role": "user"})

        self._current_llm_task = asyncio.create_task(
            self._respond(transcript, t_start)
        )

    async def _respond(self, transcript: str, t_start: float) -> None:
        """Stream LLM response and pipe each sentence to TTS."""
        buf = SentenceBuffer()
        full_response = ""
        first_audio_sent = False

        try:
            self.state.try_transition(AIState.SPEAKING)
            self.state.start_timeout(AIState.LISTENING, self._on_state_timeout)

            async for token in stream_llm_response(
                transcript,
                self._conversation_history,
                settings.ai_system_prompt,
            ):
                if not self._running:
                    break
                sentence = buf.push(token)
                if sentence:
                    if not first_audio_sent:
                        latency_ms = (time.monotonic() - t_start) * 1000
                        if latency_ms > LATENCY_BUDGET_MS:
                            logger.warning(
                                f"[{self.call_id}] Latency {latency_ms:.0f}ms > {LATENCY_BUDGET_MS}ms budget"
                            )
                        first_audio_sent = True
                    await self._speak(sentence)
                    full_response += sentence

            remainder = buf.flush()
            if remainder and self._running:
                await self._speak(remainder)
                full_response += remainder

            if full_response.strip():
                self._conversation_history.append({"role": "user", "content": transcript})
                self._conversation_history.append({"role": "assistant", "content": full_response.strip()})
                for q in self._transcript_subscribers:
                    await q.put({"type": "transcript", "text": full_response.strip(), "role": "assistant"})

        except asyncio.CancelledError:
            logger.info(f"[{self.call_id}] LLM response cancelled (interrupt)")
            raise
        finally:
            self.state.cancel_timeout()
            self.state.try_transition(AIState.LISTENING)

    async def _speak(self, text: str) -> None:
        """Convert text to audio and inject into the call via MediaBridge."""
        logger.debug(f"[{self.call_id}] TTS: {text!r}")
        async for pcm_chunk in synthesize_speech(text):
            if not self._running:
                return
            mulaw_chunk = self.bridge.livekit_to_plivo(pcm_chunk)
            self.bridge.queue_plivo_audio(mulaw_chunk)

    def subscribe_transcript(self) -> asyncio.Queue:
        """Return a queue that receives transcript events for SSE streaming."""
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._transcript_subscribers.append(q)
        return q

    def unsubscribe_transcript(self, q: asyncio.Queue) -> None:
        try:
            self._transcript_subscribers.remove(q)
        except ValueError:
            pass
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_pipeline_interrupt.py -v
```

Expected: All PASS

- [ ] **Step 5: Run full test suite to confirm no regressions**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/ -v
```

Expected: All existing tests PASS

- [ ] **Step 6: Commit**

```bash
git add services/gateway/ai/pipeline.py tests/gateway/test_pipeline_interrupt.py
git commit -m "feat: add VAD interrupt handling to AIPipeline — cancel TTS on caller speech"
```

---

## Task 6: End-to-End Manual Validation (Phase 3)

- [ ] **Step 1: Start services**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
docker-compose up --build
```

- [ ] **Step 2: Start ngrok**

```bash
ngrok http 8000
```

- [ ] **Step 3: Configure Plivo webhook**

Set answer URL to `https://{ngrok-host}/plivo/answer`

- [ ] **Step 4: Test interrupt flow**

1. Dial the Plivo number
2. Wait for AI to start speaking
3. Interrupt mid-sentence — AI should stop within ~200ms
4. Speak a new query — AI should respond to the new input
5. Check logs for: `VAD interrupt detected`, `Handling interrupt`, `now LISTENING`

- [ ] **Step 5: Test state timeout**

1. Dial the Plivo number
2. Trigger AI response but ensure TTS is slow/hung
3. After 10s, verify logs show: `State timeout — forcing interrupt recovery`
4. Verify call recovers to LISTENING state

- [ ] **Step 6: Run full test suite one last time**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/ -v
```

Expected: All tests PASS
