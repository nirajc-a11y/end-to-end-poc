import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone


@pytest.fixture
def mock_redis():
    r = AsyncMock()
    r.hset = AsyncMock()
    r.expire = AsyncMock()
    r.hgetall = AsyncMock(return_value={})
    return r


@pytest.fixture
def mock_pool():
    conn = AsyncMock()
    conn.execute = AsyncMock()
    conn.fetchrow = AsyncMock(return_value=None)
    pool = MagicMock()
    pool.acquire = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool, conn


@pytest.fixture
def cc(mock_redis, mock_pool):
    pool, conn = mock_pool
    with patch("call_control.get_redis", return_value=mock_redis), \
         patch("call_control.get_pool", AsyncMock(return_value=pool)):
        from call_control import CallControl
        yield CallControl()


def test_call_control_imports():
    from call_control import CallControl
    assert CallControl is not None


@pytest.mark.asyncio
async def test_initiate_creates_call(cc, mock_redis):
    call = await cc.initiate(
        call_id="call-1",
        tenant_id="tenant-1",
        phone_from="+1111",
        phone_to="+2222",
        livekit_room="room-1",
    )
    assert call.call_id == "call-1"
    assert call.status.value == "initiated"
    mock_redis.hset.assert_called()
    mock_redis.expire.assert_called()


@pytest.mark.asyncio
async def test_connect_transitions_initiated_to_connected(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "initiated", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.connect("call-1")
    assert call.status.value == "connected"


@pytest.mark.asyncio
async def test_connect_is_idempotent_when_already_connected(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "connected", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.connect("call-1")
    assert call.status.value == "connected"


@pytest.mark.asyncio
async def test_bridge_transitions_connected_to_bridged(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "connected", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.bridge("call-1")
    assert call.status.value == "bridged"


@pytest.mark.asyncio
async def test_start_ai_transitions_bridged_to_ai_active(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.start_ai("call-1")
    assert call.status.value == "ai_active"


@pytest.mark.asyncio
async def test_stop_ai_transitions_ai_active_to_bridged(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ai_active", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.stop_ai("call-1")
    assert call.status.value == "bridged"


@pytest.mark.asyncio
async def test_transfer_transitions_ai_active_to_human_handoff(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ai_active", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.transfer("call-1", agent_id="agent-1")
    assert call.status.value == "human_handoff"
    assert call.agent_id == "agent-1"


@pytest.mark.asyncio
async def test_end_is_idempotent(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ended", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.end("call-1")
    assert call.status.value == "ended"


@pytest.mark.asyncio
async def test_end_ai_active_call(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ai_active", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.end("call-1")
    assert call.status.value == "ended"


@pytest.mark.asyncio
async def test_bridge_is_idempotent(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.bridge("call-1")
    assert call.status.value == "bridged"


@pytest.mark.asyncio
async def test_start_ai_is_idempotent(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ai_active", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.start_ai("call-1")
    assert call.status.value == "ai_active"


@pytest.mark.asyncio
async def test_stop_ai_is_idempotent(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.stop_ai("call-1")
    assert call.status.value == "bridged"


@pytest.mark.asyncio
async def test_transfer_is_idempotent(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "human_handoff", "livekit_room": "room",
        "agent_id": "agent-1", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.transfer("call-1", agent_id="agent-1")
    assert call.status.value == "human_handoff"


@pytest.mark.asyncio
async def test_ringing_to_connected_transition(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "ringing", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.connect("call-1")
    assert call.status.value == "connected"


@pytest.mark.asyncio
async def test_get_call_returns_call_from_redis(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.get_call("call-1")
    assert call is not None
    assert call.call_id == "call-1"


@pytest.mark.asyncio
async def test_get_call_returns_none_when_not_found(cc, mock_redis):
    mock_redis.hgetall = AsyncMock(return_value={})
    call = await cc.get_call("missing")
    assert call is None


@pytest.mark.asyncio
async def test_invalid_transition_does_not_change_state(cc, mock_redis):
    """bridge() when call is INITIATED (invalid) returns call unchanged."""
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "call-1", "tenant_id": "t", "phone_from": "+1",
        "phone_to": "+2", "status": "initiated", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    call = await cc.bridge("call-1")
    # INITIATED → BRIDGED is not a valid transition; state must be unchanged
    assert call.status.value == "initiated"
