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
        await stt.send_audio(pcm_bytes)   # call repeatedly with PCM 16kHz frames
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

        on_final_transcript = self._on_final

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
            endpointing=300,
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
