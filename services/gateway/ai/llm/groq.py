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
        self._buffer += token
        stripped = self._buffer.rstrip()

        if stripped and stripped[-1] in SENTENCE_END_CHARS:
            sentence = self._buffer
            self._buffer = ""
            return sentence

        if stripped.endswith(","):
            word_count = len(self._buffer.split())
            if word_count >= MIN_WORDS_FOR_COMMA_BREAK:
                sentence = self._buffer
                self._buffer = ""
                return sentence

        return None

    def flush(self) -> Optional[str]:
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
