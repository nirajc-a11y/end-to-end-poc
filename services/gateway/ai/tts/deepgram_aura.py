import logging
from typing import AsyncIterator
import httpx

try:
    import audioop
except ModuleNotFoundError:
    import audioop_lts as audioop  # type: ignore[no-redef]

from config import settings

logger = logging.getLogger(__name__)

DEEPGRAM_TTS_URL = "https://api.deepgram.com/v1/speak"

# Deepgram Aura returns linear16 PCM at 24kHz.
# LiveKit needs 16kHz. audioop.ratecv handles downsampling.
DEEPGRAM_TTS_SAMPLE_RATE = 24000
LIVEKIT_SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2  # 16-bit


async def synthesize_speech(text: str, voice: str = "aura-asteria-en") -> AsyncIterator[bytes]:
    """
    Stream PCM 16kHz audio bytes from Deepgram Aura TTS.
    Yields chunks of raw PCM bytes ready for LiveKit injection.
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
                        # Downsample 24kHz → 16kHz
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
