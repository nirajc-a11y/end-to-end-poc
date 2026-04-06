import asyncio
try:
    import audioop
except ModuleNotFoundError:  # Python 3.13+
    import audioop_lts as audioop  # type: ignore[no-redef]
import logging
from typing import Optional, Callable, Awaitable

from livekit import rtc
from config import settings

logger = logging.getLogger(__name__)

PLIVO_SAMPLE_RATE = 8000
LIVEKIT_SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit PCM


class MediaBridge:
    """
    Bridges audio between a Plivo WebSocket stream and a LiveKit room.

    Plivo sends μ-law 8kHz frames; we transcode to PCM 16kHz and publish
    to LiveKit as a bot participant. The reverse path (LiveKit→Plivo) is
    prepared for TTS audio injection in Phase 2.
    """

    def __init__(self, call_id: str, room_name: str):
        self.call_id = call_id
        self.room_name = room_name
        self._room: Optional[rtc.Room] = None
        self._audio_source: Optional[rtc.AudioSource] = None
        self._local_track: Optional[rtc.LocalAudioTrack] = None
        self._ratecv_state_up = None    # state for 8k→16k conversion
        self._ratecv_state_down = None  # state for 16k→8k conversion
        self._plivo_send_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)
        self._running = False
        self.on_audio_captured: Optional[Callable[[bytes], Awaitable[None]]] = None

    async def connect(self) -> None:
        """Connect bot participant to LiveKit room."""
        from livekit.api import AccessToken, VideoGrants

        token = (
            AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(f"bot-{self.call_id}")
            .with_name("AI Bot")
            .with_grants(VideoGrants(room_join=True, room=self.room_name))
            .to_jwt()
        )

        self._room = rtc.Room()
        self._audio_source = rtc.AudioSource(LIVEKIT_SAMPLE_RATE, CHANNELS)
        self._local_track = rtc.LocalAudioTrack.create_audio_track(
            "bot-audio", self._audio_source
        )

        await self._room.connect(settings.livekit_url, token)
        await self._room.local_participant.publish_track(
            self._local_track,
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        self._running = True
        logger.info(f"[{self.call_id}] MediaBridge connected to room {self.room_name}")

    async def disconnect(self) -> None:
        """Disconnect from LiveKit room."""
        self._running = False
        if self._room:
            await self._room.disconnect()
        logger.info(f"[{self.call_id}] MediaBridge disconnected")

    def plivo_to_livekit(self, mulaw_bytes: bytes) -> bytes:
        """Convert Plivo μ-law 8kHz bytes to PCM 16kHz bytes for LiveKit."""
        pcm_8k = audioop.ulaw2lin(mulaw_bytes, SAMPLE_WIDTH)
        pcm_16k, self._ratecv_state_up = audioop.ratecv(
            pcm_8k, SAMPLE_WIDTH, CHANNELS,
            PLIVO_SAMPLE_RATE, LIVEKIT_SAMPLE_RATE,
            self._ratecv_state_up
        )
        return pcm_16k

    def livekit_to_plivo(self, pcm_16k: bytes) -> bytes:
        """Convert LiveKit PCM 16kHz bytes to μ-law 8kHz bytes for Plivo."""
        pcm_8k, self._ratecv_state_down = audioop.ratecv(
            pcm_16k, SAMPLE_WIDTH, CHANNELS,
            LIVEKIT_SAMPLE_RATE, PLIVO_SAMPLE_RATE,
            self._ratecv_state_down
        )
        return audioop.lin2ulaw(pcm_8k, SAMPLE_WIDTH)

    async def push_plivo_audio(self, mulaw_bytes: bytes) -> None:
        """Receive audio from Plivo, transcode, publish to LiveKit."""
        if not self._audio_source:
            return
        pcm_16k = self.plivo_to_livekit(mulaw_bytes)
        if self.on_audio_captured:
            await self.on_audio_captured(pcm_16k)
        num_samples = len(pcm_16k) // (SAMPLE_WIDTH * CHANNELS)
        frame = rtc.AudioFrame(
            data=pcm_16k,
            sample_rate=LIVEKIT_SAMPLE_RATE,
            num_channels=CHANNELS,
            samples_per_channel=num_samples,
        )
        await self._audio_source.capture_frame(frame)

    def queue_plivo_audio(self, mulaw_bytes: bytes) -> None:
        """Queue μ-law audio to be sent back to Plivo (for TTS in Phase 2)."""
        try:
            self._plivo_send_queue.put_nowait(mulaw_bytes)
        except asyncio.QueueFull:
            pass  # Drop frame if queue is full (backpressure)

    def clear_audio_queue(self) -> None:
        """Flush all queued Plivo audio (called on interrupt to stop TTS playback)."""
        while not self._plivo_send_queue.empty():
            try:
                self._plivo_send_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def get_plivo_audio(self) -> Optional[bytes]:
        """Get next audio chunk destined for Plivo. Returns None if queue empty."""
        try:
            return self._plivo_send_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None
