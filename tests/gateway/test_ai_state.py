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


def test_speaking_can_transition_to_interrupted():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.SPEAKING
    mgr.transition(AIState.INTERRUPTED)
    assert mgr.state == AIState.INTERRUPTED


def test_interrupted_can_transition_to_listening():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    mgr.transition(AIState.LISTENING)
    assert mgr.state == AIState.LISTENING


def test_interrupted_can_transition_to_idle():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    mgr.transition(AIState.IDLE)
    assert mgr.state == AIState.IDLE


def test_listening_cannot_transition_to_interrupted():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.LISTENING
    result = mgr.try_transition(AIState.INTERRUPTED)
    assert result is False


def test_is_speaking_false_when_interrupted():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    assert mgr.is_speaking is False


def test_is_interrupted_property():
    from ai.state import AIStateManager, AIState
    mgr = AIStateManager("test")
    mgr.state = AIState.INTERRUPTED
    assert mgr.is_interrupted is True
    mgr.state = AIState.LISTENING
    assert mgr.is_interrupted is False
