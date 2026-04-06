from enum import Enum
from typing import Set


class AIState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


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
