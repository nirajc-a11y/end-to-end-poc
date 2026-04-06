# Phase 2: AI Voice Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire a real-time AI voice pipeline onto each call: LiveKit audio → Deepgram STT → Groq LLM (streaming) → Deepgram Aura TTS → back to caller via LiveKit/Plivo.

**Architecture:** The `AIPipeline` class attaches to an existing `MediaBridge` and drives a state machine (IDLE→LISTENING→PROCESSING→SPEAKING). Audio captured from LiveKit is streamed to Deepgram STT; on final transcript, Groq streams tokens which are sentence-buffered before sending each sentence to Deepgram Aura TTS; TTS audio chunks are queued into `MediaBridge._plivo_send_queue` for delivery back to the caller. An SSE endpoint exposes live transcript.

**Tech Stack:** Deepgram Python SDK (streaming STT + Aura TTS), Groq Python SDK (streaming LLM), asyncio, FastAPI SSE (via `sse-starlette`), existing MediaBridge from Phase 1.

---

## File Map

```
services/gateway/
├── ai/
│   ├── __init__.py                  # CREATE — empty
│   ├── pipeline.py                  # CREATE — AIPipeline orchestrator
│   ├── state.py                     # CREATE — AIState enum + per-call state store
│   ├── stt/
│   │   ├── __init__.py              # CREATE — empty
│   │   └── deepgram.py              # CREATE — streaming STT client
│   ├── llm/
│   │   ├── __init__.py              # CREATE — empty
│   │   └── groq.py                  # CREATE — streaming Groq client + sentence buffer
│   └── tts/
│       ├── __init__.py              # CREATE — empty
│       └── deepgram_aura.py         # CREATE — streaming TTS client
├── routers/
│   └── ai_control.py               # CREATE — POST /calls/{id}/ai/start|stop, GET transcript SSE
├── main.py                          # MODIFY — add ai_control router
├── requirements.txt                 # MODIFY — add deepgram-sdk, groq, sse-starlette
└── config.py                        # MODIFY — add DEEPGRAM_API_KEY, GROQ_API_KEY, AI_SYSTEM_PROMPT

tests/gateway/
├── test_sentence_buffer.py          # CREATE — unit tests for sentence buffering logic
├── test_ai_state.py                 # CREATE — unit tests for state machine
└── test_ai_control_router.py        # CREATE — unit tests for start/stop API
```

---

## Task 1: Dependencies & Config

**Files:**
- Modify: `services/gateway/requirements.txt`
- Modify: `services/gateway/config.py`

- [ ] **Step 1: Add new dependencies to `requirements.txt`**

Add these lines to `c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway/requirements.txt`:

```
deepgram-sdk==3.7.7
groq==0.13.1
sse-starlette==2.1.3
```

- [ ] **Step 2: Add new config fields to `config.py`**

Read the file, then add these fields to the `Settings` class before the `class Config:` block:

```python
    deepgram_api_key: str
    groq_api_key: str
    ai_system_prompt: str = "You are a helpful AI assistant on a phone call. Be concise — phone callers don't want long answers. Keep responses under 2 sentences unless asked for more detail."
    groq_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    groq_max_tokens: int = 256
```

Also add these to `.env.example`:

```
DEEPGRAM_API_KEY=your_deepgram_api_key
GROQ_API_KEY=your_groq_api_key
AI_SYSTEM_PROMPT=You are a helpful AI assistant on a phone call. Be concise.
```

- [ ] **Step 3: Verify syntax**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
python -c "import ast; ast.parse(open('config.py').read()); print('OK')"
```

- [ ] **Step 4: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/requirements.txt services/gateway/config.py .env.example
git commit -m "feat(phase2): add deepgram, groq, sse-starlette deps and config"
```

---

## Task 2: AI State Machine

**Files:**
- Create: `services/gateway/ai/__init__.py`
- Create: `services/gateway/ai/state.py`
- Create: `tests/gateway/test_ai_state.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/gateway/test_ai_state.py`:

```python
import pytest
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))


def test_initial_state_is_idle():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("call-1")
    assert mgr.state == AIState.IDLE


def test_valid_transition_idle_to_listening():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("call-1")
    mgr.transition(AIState.LISTENING)
    assert mgr.state == AIState.LISTENING


def test_valid_transition_listening_to_processing():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("call-1")
    mgr.transition(AIState.LISTENING)
    mgr.transition(AIState.PROCESSING)
    assert mgr.state == AIState.PROCESSING


def test_invalid_transition_raises():
    from ai.state import AIStateManager, AIState, InvalidTransitionError
    mgr = AIStateManager("call-1")
    with pytest.raises(InvalidTransitionError):
        mgr.transition(AIState.SPEAKING)  # IDLE → SPEAKING is invalid


def test_full_loop():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("call-1")
    for state in [AIState.LISTENING, AIState.PROCESSING, AIState.SPEAKING, AIState.LISTENING]:
        mgr.transition(state)
    assert mgr.state == AIState.LISTENING


def test_is_listening():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("call-1")
    mgr.transition(AIState.LISTENING)
    assert mgr.is_listening is True
    assert mgr.is_speaking is False
```

- [ ] **Step 2: Run tests — confirm they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_ai_state.py -v 2>&1 | head -10
```

Expected: `ModuleNotFoundError: No module named 'ai'`

- [ ] **Step 3: Create `services/gateway/ai/__init__.py`** (empty)

- [ ] **Step 4: Create `services/gateway/ai/state.py`**

```python
from enum import Enum
from typing import Set


class AIState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


# Valid transitions: from_state -> set of allowed to_states
_TRANSITIONS: dict[AIState, Set[AIState]] = {
    AIState.IDLE:       {AIState.LISTENING},
    AIState.LISTENING:  {AIState.PROCESSING, AIState.IDLE},
    AIState.PROCESSING: {AIState.SPEAKING, AIState.LISTENING, AIState.IDLE},
    AIState.SPEAKING:   {AIState.LISTENING, AIState.IDLE},
}


class InvalidTransitionError(Exception):
    pass


class AIStateManager:
    def __init__(self, call_id: str):
        self.call_id = call_id
        self.state = AIState.IDLE

    def transition(self, new_state: AIState) -> None:
        allowed = _TRANSITIONS.get(self.state, set())
        if new_state not in allowed:
            raise InvalidTransitionError(
                f"[{self.call_id}] Cannot transition {self.state} → {new_state}"
            )
        self.state = new_state

    def try_transition(self, new_state: AIState) -> bool:
        """Transition without raising. Returns True if successful."""
        try:
            self.transition(new_state)
            return True
        except InvalidTransitionError:
            return False

    @property
    def is_listening(self) -> bool:
        return self.state == AIState.LISTENING

    @property
    def is_processing(self) -> bool:
        return self.state == AIState.PROCESSING

    @property
    def is_speaking(self) -> bool:
        return self.state == AIState.SPEAKING
```

- [ ] **Step 5: Run tests — confirm they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_ai_state.py -v
```

Expected: 6 tests PASS.

- [ ] **Step 6: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/ai/ tests/gateway/test_ai_state.py
git commit -m "feat(phase2): AI state machine with valid transition enforcement"
```

---

## Task 3: Sentence Buffer (LLM Token → TTS Chunk)

**Files:**
- Create: `services/gateway/ai/llm/__init__.py`
- Create: `services/gateway/ai/llm/groq.py`
- Create: `tests/gateway/test_sentence_buffer.py`

The sentence buffer accumulates LLM tokens and emits complete sentences. A sentence boundary is: `.`, `?`, `!` at end of token, OR `,` when the buffer has 8+ words.

- [ ] **Step 1: Write the failing tests**

Create `tests/gateway/test_sentence_buffer.py`:

```python
import pytest
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))


def test_buffer_emits_on_period():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["Hello", " there", "."]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["Hello there."]


def test_buffer_emits_on_question_mark():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["How", " are", " you", "?"]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["How are you?"]


def test_buffer_emits_on_comma_after_8_words():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    tokens = ["one", " two", " three", " four", " five", " six", " seven", " eight", ","]
    sentences = []
    for token in tokens:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert len(sentences) == 1
    assert sentences[0].endswith(",")


def test_buffer_does_not_emit_on_comma_under_8_words():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    result = None
    for token in ["one", " two", ","]:
        result = buf.push(token)
    assert result is None


def test_flush_returns_remaining():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    buf.push("Hello")
    buf.push(" world")
    remaining = buf.flush()
    assert remaining == "Hello world"


def test_flush_returns_none_if_empty():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    assert buf.flush() is None


def test_multiple_sentences_in_sequence():
    from ai.llm.groq import SentenceBuffer
    buf = SentenceBuffer()
    sentences = []
    for token in ["Hello", ".", " How", " are", " you", "?"]:
        result = buf.push(token)
        if result:
            sentences.append(result)
    assert sentences == ["Hello.", " How are you?"]
```

- [ ] **Step 2: Run tests — confirm they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_sentence_buffer.py -v 2>&1 | head -10
```

Expected: `ModuleNotFoundError: No module named 'ai.llm'`

- [ ] **Step 3: Create `services/gateway/ai/llm/__init__.py`** (empty)

- [ ] **Step 4: Create `services/gateway/ai/llm/groq.py`**

```python
import logging
from typing import AsyncIterator, Optional
from groq import AsyncGroq
from config import settings

logger = logging.getLogger(__name__)

SENTENCE_END_CHARS = {'.', '?', '!'}
MIN_WORDS_FOR_COMMA_BREAK = 8


class SentenceBuffer:
    """Accumulates LLM token stream and emits complete sentences."""

    def __init__(self):
        self._buffer = ""

    def push(self, token: str) -> Optional[str]:
        """
        Add a token to the buffer.
        Returns a complete sentence string if a boundary was reached, else None.
        """
        self._buffer += token
        stripped = self._buffer.rstrip()

        if stripped and stripped[-1] in SENTENCE_END_CHARS:
            sentence = self._buffer
            self._buffer = ""
            return sentence

        # Comma break after enough words
        if stripped.endswith(","):
            word_count = len(self._buffer.split())
            if word_count >= MIN_WORDS_FOR_COMMA_BREAK:
                sentence = self._buffer
                self._buffer = ""
                return sentence

        return None

    def flush(self) -> Optional[str]:
        """Return any remaining buffered text and clear the buffer."""
        if self._buffer.strip():
            remaining = self._buffer
            self._buffer = ""
            return remaining
        self._buffer = ""
        return None


async def stream_llm_response(
    transcript: str,
    conversation_history: list[dict],
    system_prompt: str,
) -> AsyncIterator[str]:
    """
    Stream tokens from Groq LLM given a transcript and conversation history.
    Yields raw token strings.
    """
    client = AsyncGroq(api_key=settings.groq_api_key)
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(conversation_history)
    messages.append({"role": "user", "content": transcript})

    try:
        stream = await client.chat.completions.create(
            model=settings.groq_model,
            messages=messages,
            max_tokens=settings.groq_max_tokens,
            stream=True,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta
    except Exception as e:
        logger.error(f"Groq LLM error: {e}")
        yield "I'm having trouble right now, please hold."
    finally:
        await client.close()
```

- [ ] **Step 5: Run tests — confirm they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_sentence_buffer.py -v
```

Expected: 7 tests PASS.

- [ ] **Step 6: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/ai/llm/ tests/gateway/test_sentence_buffer.py
git commit -m "feat(phase2): sentence buffer and Groq streaming LLM client"
```

---

## Task 4: Deepgram STT Client

**Files:**
- Create: `services/gateway/ai/stt/__init__.py`
- Create: `services/gateway/ai/stt/deepgram.py`

No unit tests for STT (requires live WS connection). Integration tested in Task 7.

- [ ] **Step 1: Create `services/gateway/ai/stt/__init__.py`** (empty)

- [ ] **Step 2: Create `services/gateway/ai/stt/deepgram.py`**

```python
import asyncio
import logging
from typing import Callable, Awaitable
from deepgram import DeepgramClient, LiveTranscriptionEvents, LiveOptions

from config import settings

logger = logging.getLogger(__name__)

OnTranscript = Callable[[str], Awaitable[None]]


class DeepgramSTT:
    """
    Streaming STT client using Deepgram's WebSocket API.

    Usage:
        stt = DeepgramSTT(on_final_transcript=my_handler)
        await stt.connect()
        await stt.send_audio(pcm_bytes)  # call repeatedly
        await stt.disconnect()
    """

    def __init__(self, on_final_transcript: OnTranscript):
        self._on_final = on_final_transcript
        self._client: DeepgramClient | None = None
        self._connection = None
        self._connected = False

    async def connect(self) -> None:
        self._client = DeepgramClient(api_key=settings.deepgram_api_key)
        self._connection = self._client.listen.asynclive.v("1")

        async def on_message(self_inner, result, **kwargs):
            transcript = result.channel.alternatives[0].transcript
            is_final = result.is_final
            if is_final and transcript.strip():
                logger.debug(f"STT final: {transcript!r}")
                await on_final_transcript(transcript)

        async def on_error(self_inner, error, **kwargs):
            logger.error(f"Deepgram STT error: {error}")

        self._connection.on(LiveTranscriptionEvents.Transcript, on_message)
        self._connection.on(LiveTranscriptionEvents.Error, on_error)

        options = LiveOptions(
            model="nova-2",
            language="en-US",
            encoding="linear16",
            sample_rate=16000,
            channels=1,
            interim_results=True,
            endpointing=300,  # ms of silence before final transcript
        )

        started = await self._connection.start(options)
        if not started:
            raise RuntimeError("Failed to start Deepgram STT connection")
        self._connected = True
        logger.info("Deepgram STT connected")

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if self._connection and self._connected:
            await self._connection.send(pcm_bytes)

    async def disconnect(self) -> None:
        self._connected = False
        if self._connection:
            await self._connection.finish()
        logger.info("Deepgram STT disconnected")

    async def reconnect(self) -> None:
        """Reconnect after transient failure."""
        await self.disconnect()
        await asyncio.sleep(0.5)
        await self.connect()
```

- [ ] **Step 3: Verify syntax**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
python -c "import ast; ast.parse(open('ai/stt/deepgram.py').read()); print('OK')"
```

- [ ] **Step 4: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/ai/stt/
git commit -m "feat(phase2): Deepgram streaming STT client"
```

---

## Task 5: Deepgram Aura TTS Client

**Files:**
- Create: `services/gateway/ai/tts/__init__.py`
- Create: `services/gateway/ai/tts/deepgram_aura.py`

- [ ] **Step 1: Create `services/gateway/ai/tts/__init__.py`** (empty)

- [ ] **Step 2: Create `services/gateway/ai/tts/deepgram_aura.py`**

```python
import asyncio
import audioop
import logging
from typing import AsyncIterator
import httpx

from config import settings

logger = logging.getLogger(__name__)

DEEPGRAM_TTS_URL = "https://api.deepgram.com/v1/speak"

# Deepgram Aura returns linear16 PCM at 24kHz by default.
# We need 16kHz for LiveKit. Ratecv handles the downsampling.
DEEPGRAM_TTS_SAMPLE_RATE = 24000
LIVEKIT_SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2  # 16-bit


async def synthesize_speech(text: str, voice: str = "aura-asteria-en") -> AsyncIterator[bytes]:
    """
    Stream PCM 16kHz audio bytes from Deepgram Aura TTS.
    Yields chunks of PCM bytes ready for LiveKit injection.
    """
    headers = {
        "Authorization": f"Token {settings.deepgram_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"text": text}
    params = {
        "model": voice,
        "encoding": "linear16",
        "sample_rate": DEEPGRAM_TTS_SAMPLE_RATE,
        "container": "none",
    }

    ratecv_state = None

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            async with client.stream(
                "POST", DEEPGRAM_TTS_URL,
                headers=headers, json=payload, params=params
            ) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(chunk_size=4096):
                    if chunk:
                        # Downsample from 24kHz → 16kHz
                        pcm_16k, ratecv_state = audioop.ratecv(
                            chunk, SAMPLE_WIDTH, 1,
                            DEEPGRAM_TTS_SAMPLE_RATE, LIVEKIT_SAMPLE_RATE,
                            ratecv_state
                        )
                        yield pcm_16k
        except httpx.HTTPStatusError as e:
            logger.error(f"Deepgram TTS HTTP error {e.response.status_code}: {text!r}")
            return
        except Exception as e:
            logger.error(f"Deepgram TTS error: {e}")
            return
```

- [ ] **Step 3: Verify syntax**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
python -c "import ast; ast.parse(open('ai/tts/deepgram_aura.py').read()); print('OK')"
```

- [ ] **Step 4: Add `httpx` back to main requirements.txt** (it was moved to dev — TTS needs it at runtime)

Check `services/gateway/requirements.txt`. If `httpx` is NOT in it (only in requirements-dev.txt), add:
```
httpx==0.27.2
```

- [ ] **Step 5: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/ai/tts/ services/gateway/requirements.txt
git commit -m "feat(phase2): Deepgram Aura streaming TTS client"
```

---

## Task 6: AI Pipeline Orchestrator

**Files:**
- Create: `services/gateway/ai/pipeline.py`

This is the core: connects STT, LLM, TTS, and the MediaBridge into one async loop per call.

- [ ] **Step 1: Create `services/gateway/ai/pipeline.py`**

```python
import asyncio
import logging
import time
from typing import Optional

from ai.state import AIStateManager, AIState
from ai.stt.deepgram import DeepgramSTT
from ai.llm.groq import SentenceBuffer, stream_llm_response
from ai.tts.deepgram_aura import synthesize_speech
from bridge.media_bridge import MediaBridge
from config import settings

logger = logging.getLogger(__name__)

LATENCY_BUDGET_MS = 1500  # warn if response exceeds this


class AIPipeline:
    """
    Orchestrates the full STT → LLM → TTS pipeline for a single call.

    Lifecycle:
        pipeline = AIPipeline(call_id, bridge)
        await pipeline.start()          # begins listening
        # ... call in progress ...
        await pipeline.stop()           # clean shutdown
    """

    def __init__(self, call_id: str, bridge: MediaBridge):
        self.call_id = call_id
        self.bridge = bridge
        self.state = AIStateManager(call_id)
        self._stt: Optional[DeepgramSTT] = None
        self._conversation_history: list[dict] = []
        self._running = False
        self._transcript_subscribers: list[asyncio.Queue] = []
        self._current_llm_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start the AI pipeline — connect STT and begin listening."""
        self._running = True
        self._stt = DeepgramSTT(on_final_transcript=self._on_transcript)
        await self._stt.connect()
        self.state.transition(AIState.LISTENING)

        # Hook into bridge: intercept audio frames going to LiveKit and copy to STT
        self.bridge.on_audio_captured = self._on_audio_frame

        logger.info(f"[{self.call_id}] AI pipeline started")

    async def stop(self) -> None:
        """Stop the AI pipeline cleanly."""
        self._running = False
        if self._current_llm_task and not self._current_llm_task.done():
            self._current_llm_task.cancel()
        if self._stt:
            await self._stt.disconnect()
        self.state.try_transition(AIState.IDLE)
        self.bridge.on_audio_captured = None
        logger.info(f"[{self.call_id}] AI pipeline stopped")

    async def _on_audio_frame(self, pcm_bytes: bytes) -> None:
        """Called by MediaBridge for every audio frame captured from Plivo."""
        if self.state.is_listening and self._stt:
            await self._stt.send_audio(pcm_bytes)

    async def _on_transcript(self, transcript: str) -> None:
        """Called by DeepgramSTT when a final transcript is ready."""
        if not self.state.try_transition(AIState.PROCESSING):
            return  # Already processing or speaking — ignore

        t_start = time.monotonic()
        logger.info(f"[{self.call_id}] STT final: {transcript!r}")

        # Publish transcript to SSE subscribers
        for q in self._transcript_subscribers:
            await q.put({"type": "transcript", "text": transcript, "role": "user"})

        # Run LLM+TTS in a cancellable task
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

            async for token in stream_llm_response(
                transcript,
                self._conversation_history,
                settings.ai_system_prompt,
            ):
                sentence = buf.push(token)
                if sentence:
                    if not first_audio_sent:
                        latency_ms = (time.monotonic() - t_start) * 1000
                        if latency_ms > LATENCY_BUDGET_MS:
                            logger.warning(
                                f"[{self.call_id}] Latency {latency_ms:.0f}ms exceeds {LATENCY_BUDGET_MS}ms budget"
                            )
                        first_audio_sent = True
                    await self._speak(sentence)
                    full_response += sentence

            # Flush any remaining tokens
            remainder = buf.flush()
            if remainder:
                await self._speak(remainder)
                full_response += remainder

            # Update conversation history
            self._conversation_history.append({"role": "user", "content": transcript})
            self._conversation_history.append({"role": "assistant", "content": full_response.strip()})

            # Publish AI response to SSE subscribers
            for q in self._transcript_subscribers:
                await q.put({"type": "transcript", "text": full_response.strip(), "role": "assistant"})

        except asyncio.CancelledError:
            logger.info(f"[{self.call_id}] LLM response cancelled (interrupt)")
            raise
        finally:
            self.state.try_transition(AIState.LISTENING)

    async def _speak(self, text: str) -> None:
        """Convert text to audio and inject into the call via MediaBridge."""
        logger.debug(f"[{self.call_id}] TTS: {text!r}")
        async for pcm_chunk in synthesize_speech(text):
            if not self._running:
                return
            # Convert PCM 16kHz → μ-law 8kHz for Plivo
            mulaw_chunk = self.bridge.livekit_to_plivo(pcm_chunk)
            self.bridge.queue_plivo_audio(mulaw_chunk)

    def subscribe_transcript(self) -> asyncio.Queue:
        """Return a queue that receives transcript events for SSE streaming."""
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._transcript_subscribers.append(q)
        return q

    def unsubscribe_transcript(self, q: asyncio.Queue) -> None:
        self._transcript_subscribers.discard(q) if hasattr(self._transcript_subscribers, 'discard') else None
        try:
            self._transcript_subscribers.remove(q)
        except ValueError:
            pass
```

- [ ] **Step 2: Update `MediaBridge` to support `on_audio_captured` hook**

Read `services/gateway/bridge/media_bridge.py`. Add an `on_audio_captured` attribute and call it in `push_plivo_audio`.

In `__init__`, add after `self._running = False`:
```python
        self.on_audio_captured: Optional[Callable[[bytes], Awaitable[None]]] = None
```

Also add the import at the top:
```python
from typing import Optional, Callable, Awaitable
```

In `push_plivo_audio`, after `pcm_16k = self.plivo_to_livekit(mulaw_bytes)`, add:
```python
        # Notify AI pipeline (if attached)
        if self.on_audio_captured:
            await self.on_audio_captured(pcm_16k)
```

- [ ] **Step 3: Verify syntax**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
python -c "import ast; ast.parse(open('ai/pipeline.py').read()); print('pipeline OK')"
python -c "import ast; ast.parse(open('bridge/media_bridge.py').read()); print('bridge OK')"
```

- [ ] **Step 4: Run all existing tests — confirm nothing broke**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/ -v
```

Expected: all 19 tests pass (12 existing + 7 sentence buffer tests + 6 state tests — wait, state and buffer tests were committed separately, so this should be all passing tests at this point).

- [ ] **Step 5: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/ai/pipeline.py services/gateway/bridge/media_bridge.py
git commit -m "feat(phase2): AIPipeline orchestrator and MediaBridge audio hook"
```

---

## Task 7: AI Control Router (start/stop + SSE transcript)

**Files:**
- Create: `services/gateway/routers/ai_control.py`
- Modify: `services/gateway/main.py`
- Create: `tests/gateway/test_ai_control_router.py`

A global dict maps `call_id → AIPipeline` for active pipelines. The router also keeps a reference to the active `MediaBridge` per call — read from a module-level bridge registry that `plivo_stream.py` will populate.

- [ ] **Step 1: Add bridge registry to `plivo_stream.py`**

Read `services/gateway/routers/plivo_stream.py`. Add at module level (after imports):

```python
# Registry: call_id -> active MediaBridge (populated when WS connects)
_active_bridges: dict[str, "MediaBridge"] = {}


def get_bridge(call_id: str) -> "MediaBridge | None":
    return _active_bridges.get(call_id)
```

In the `plivo_stream` handler, after `bridge = MediaBridge(...)` add:
```python
    _active_bridges[call_id] = bridge
```

And in the `finally` block, after `bridge.disconnect()` add:
```python
        _active_bridges.pop(call_id, None)
```

- [ ] **Step 2: Write the failing tests**

Create `tests/gateway/test_ai_control_router.py`:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
sys.path.insert(0, os.path.dirname(__file__))

from fastapi import FastAPI
from routers.ai_control import router as ai_control_router


def make_test_app():
    app = FastAPI()
    app.include_router(ai_control_router)
    return app


@pytest.mark.asyncio
async def test_start_ai_returns_404_if_no_bridge():
    with patch("routers.ai_control.get_bridge", return_value=None):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/nonexistent/ai/start")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_start_ai_returns_200_with_active_bridge():
    mock_bridge = MagicMock()
    mock_pipeline = MagicMock()
    mock_pipeline.start = AsyncMock()

    with patch("routers.ai_control.get_bridge", return_value=mock_bridge), \
         patch("routers.ai_control.AIPipeline", return_value=mock_pipeline):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/call-123/ai/start")

    assert response.status_code == 200
    assert response.json()["status"] == "started"
    mock_pipeline.start.assert_called_once()


@pytest.mark.asyncio
async def test_stop_ai_returns_404_if_no_pipeline():
    with patch("routers.ai_control._active_pipelines", {}):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/nonexistent/ai/stop")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_stop_ai_returns_200_and_stops_pipeline():
    mock_pipeline = MagicMock()
    mock_pipeline.stop = AsyncMock()

    with patch("routers.ai_control._active_pipelines", {"call-123": mock_pipeline}):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/call-123/ai/stop")

    assert response.status_code == 200
    mock_pipeline.stop.assert_called_once()
```

- [ ] **Step 3: Run tests — confirm they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_ai_control_router.py -v 2>&1 | head -10
```

Expected: ImportError about `routers.ai_control`

- [ ] **Step 4: Create `services/gateway/routers/ai_control.py`**

```python
import asyncio
import json
import logging
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ai.pipeline import AIPipeline
from routers.plivo_stream import get_bridge

logger = logging.getLogger(__name__)
router = APIRouter()

# Registry: call_id → active AIPipeline
_active_pipelines: dict[str, AIPipeline] = {}


@router.post("/calls/{call_id}/ai/start")
async def start_ai(call_id: str):
    bridge = get_bridge(call_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="No active call bridge found")

    if call_id in _active_pipelines:
        return {"status": "already_running"}

    pipeline = AIPipeline(call_id=call_id, bridge=bridge)
    _active_pipelines[call_id] = pipeline
    await pipeline.start()
    return {"status": "started", "call_id": call_id}


@router.post("/calls/{call_id}/ai/stop")
async def stop_ai(call_id: str):
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline for this call")

    await pipeline.stop()
    _active_pipelines.pop(call_id, None)
    return {"status": "stopped", "call_id": call_id}


@router.get("/calls/{call_id}/transcript")
async def transcript_stream(call_id: str):
    """SSE stream of live transcript events for a call."""
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline")

    queue = pipeline.subscribe_transcript()

    async def event_generator():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            pipeline.unsubscribe_transcript(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
```

- [ ] **Step 5: Run tests — confirm they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/gateway/test_ai_control_router.py -v
```

Expected: 4 tests PASS.

- [ ] **Step 6: Update `main.py` to include ai_control router**

Read `services/gateway/main.py` and add:

```python
from routers.ai_control import router as ai_control_router
```

And:

```python
app.include_router(ai_control_router)
```

- [ ] **Step 7: Run all tests**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
python -m pytest tests/ -v
```

Expected: all tests pass.

- [ ] **Step 8: Commit**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
git add services/gateway/routers/ai_control.py services/gateway/routers/plivo_stream.py services/gateway/main.py tests/gateway/test_ai_control_router.py
git commit -m "feat(phase2): AI control router — start/stop pipeline, SSE transcript stream"
```

---

## Phase 2 Complete ✓

**Success criteria:**
- `POST /calls/{call_id}/ai/start` → returns `{"status": "started"}`
- Caller speaks → transcript appears on `GET /calls/{call_id}/transcript` SSE stream
- AI responds within <1.5s
- Continuous multi-turn conversation works

**Integration test flow (manual):**
1. Dial Plivo number → call connects (Phase 1 verified)
2. `curl -X POST http://localhost:8000/calls/{call_uuid}/ai/start`
3. `curl -N http://localhost:8000/calls/{call_uuid}/transcript`  (SSE stream)
4. Speak → transcript events appear → AI responds with audio

**Next phase:** [Phase 3 — Interrupt Handling](./2026-04-06-phase3-interrupt-handling.md)
