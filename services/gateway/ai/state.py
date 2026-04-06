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

    def start_timeout(self, callback) -> None:
        """Start a timeout that fires if STATE_TIMEOUT_SECONDS elapses in the current state."""
        self._cancel_timeout()

        async def _run():
            await asyncio.sleep(STATE_TIMEOUT_SECONDS)
            logger.warning(
                f"[{self.call_id}] State timeout in {self.state} — invoking timeout callback"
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
