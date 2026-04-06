import pytest
import json
from unittest.mock import AsyncMock, MagicMock, patch


def test_event_types_defined():
    from events import EventType
    assert EventType.INTERRUPT == "interrupt"
    assert EventType.STATE_CHANGE == "state_change"
    assert EventType.AI_STOP == "ai_stop"


def test_publish_event_imports():
    from events import publish_event, subscribe_events
    assert publish_event is not None
    assert subscribe_events is not None


@pytest.mark.asyncio
async def test_publish_event_calls_redis_publish():
    mock_redis = AsyncMock()
    mock_redis.publish = AsyncMock(return_value=1)

    with patch("events.get_redis", return_value=mock_redis):
        from events import publish_event, EventType
        await publish_event("call-1", EventType.INTERRUPT, {"reason": "vad"})

    mock_redis.publish.assert_called_once()
    call_args = mock_redis.publish.call_args
    channel = call_args[0][0]
    payload = call_args[0][1]
    assert "call_events:call-1" in channel
    data = json.loads(payload)
    assert data["type"] == "interrupt"
    assert data["call_id"] == "call-1"
    assert data["data"]["reason"] == "vad"


@pytest.mark.asyncio
async def test_publish_state_change_event():
    mock_redis = AsyncMock()
    mock_redis.publish = AsyncMock(return_value=1)

    with patch("events.get_redis", return_value=mock_redis):
        from events import publish_event, EventType
        await publish_event("call-1", EventType.STATE_CHANGE, {"status": "ai_active"})

    payload = json.loads(mock_redis.publish.call_args[0][1])
    assert payload["type"] == "state_change"
    assert payload["data"]["status"] == "ai_active"
