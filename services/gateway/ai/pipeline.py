import asyncio
import logging
import time
from typing import Optional

from ai.state import AIStateManager, AIState
from ai.stt.deepgram import DeepgramSTT
from ai.llm.groq import SentenceBuffer, stream_llm_response
from ai.tts.deepgram_aura import synthesize_speech
from ai.vad.silero_vad import SileroVAD
from bridge.media_bridge import MediaBridge
from config import settings
from observability import (
    active_calls_gauge,
    record_stt_latency,
    record_llm_first_token,
    record_tts_first_chunk,
    increment_interrupt_count,
)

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
        active_calls_gauge.labels(tenant_id="unknown").inc()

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
        active_calls_gauge.labels(tenant_id="unknown").dec()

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

        if self._current_llm_task and not self._current_llm_task.done():
            self._current_llm_task.cancel()
            try:
                await self._current_llm_task
            except asyncio.CancelledError:
                pass

        self.bridge.clear_audio_queue()

        self.state.cancel_timeout()
        self.state.try_transition(AIState.INTERRUPTED)
        self.state.try_transition(AIState.LISTENING)
        self._vad.reset()

        increment_interrupt_count("unknown")
        logger.info(f"[{self.call_id}] Interrupt handled — now LISTENING")

    async def _on_state_timeout(self) -> None:
        """Called when PROCESSING or SPEAKING state exceeds 10s without completing.

        SPEAKING: _handle_interrupt cancels TTS/LLM, flushes queue, → LISTENING.
        PROCESSING: _handle_interrupt is a no-op (not SPEAKING); fallback → IDLE.
        """
        logger.warning(f"[{self.call_id}] State timeout in {self.state} — forcing recovery")
        await self._handle_interrupt()
        if not self.state.is_listening:
            self.state.try_transition(AIState.IDLE)

    async def _on_transcript(self, transcript: str) -> None:
        """Called by DeepgramSTT when a final transcript is ready."""
        if not self._running:
            return
        if not self.state.try_transition(AIState.PROCESSING):
            return

        self.state.start_timeout(self._on_state_timeout)

        t_start = time.monotonic()
        # TODO: record_stt_latency requires tracking audio-start timestamp; deferred to future enhancement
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
            self.state.start_timeout(self._on_state_timeout)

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
                        record_llm_first_token("unknown", latency_ms)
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
            if not self.state.is_listening:
                self.state.try_transition(AIState.LISTENING)

    async def _speak(self, text: str) -> None:
        """Convert text to audio and inject into the call via MediaBridge."""
        logger.debug(f"[{self.call_id}] TTS: {text!r}")
        t_tts_start = time.monotonic()
        first_chunk = True
        async for pcm_chunk in synthesize_speech(text):
            if not self._running:
                return
            if first_chunk:
                record_tts_first_chunk("unknown", (time.monotonic() - t_tts_start) * 1000)
                first_chunk = False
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
