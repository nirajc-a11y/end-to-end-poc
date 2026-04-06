# Phase 4 — Call Control Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Centralize all call state mutations through a single Call Control service. No component mutates call state directly — all transitions go through `CallControl`. Idempotent APIs prevent split-brain.

**Architecture:** A new `services/gateway/call_control.py` module owns the canonical call state machine (INITIATED → RINGING → CONNECTED → BRIDGED → AI_ACTIVE → HUMAN_HANDOFF → ENDED). A new `routers/call_control.py` exposes REST endpoints. Existing routers (`plivo_webhook`, `plivo_stream`, `ai_control`) are refactored to delegate state mutations to `CallControl` instead of writing to Redis/DB directly. Redis remains source of truth for live calls; Postgres is the authoritative record after call ends.

**Tech Stack:** Existing — FastAPI, asyncpg, Redis (redis-py async), pydantic-settings, existing `Call`/`CallStatus` models

---

## File Map

| File | Action | Responsibility |
|------|--------|---------------|
| `services/gateway/call_control.py` | Create | `CallControl` class — all state transitions, Redis+DB writes |
| `services/gateway/routers/call_control.py` | Create | REST endpoints: POST /calls/initiate, POST /calls/{id}/connect, /bridge, /start-ai, /stop-ai, /transfer, /end, GET /calls/{id}/state |
| `services/gateway/routers/plivo_webhook.py` | Modify | Delegate `create_call_record`/`end_call_record` to `CallControl` |
| `services/gateway/routers/plivo_stream.py` | Modify | Delegate bridge/ended status writes to `CallControl` |
| `services/gateway/routers/ai_control.py` | Modify | Delegate AI start/stop status writes to `CallControl` |
| `services/gateway/routers/calls.py` | Modify | Redirect GET /calls/{id} to GET /calls/{id}/state (or keep as alias) |
| `services/gateway/main.py` | Modify | Register new call_control router |
| `tests/gateway/test_call_control.py` | Create | Unit tests for `CallControl` state machine |
| `tests/gateway/test_call_control_router.py` | Create | Router tests for all 8 endpoints |

---

## Task 1: CallControl Service (Core State Machine)

**Files:**
- Create: `services/gateway/call_control.py`
- Create: `tests/gateway/test_call_control.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_call_control.py`:

```python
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
        return CallControl()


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
    # Already connected — should return current state without error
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
    # Already ended — idempotent, no error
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_call_control.py -v 2>&1 | tail -20
```
Expected: FAIL — `call_control` module not found

- [ ] **Step 3: Implement `services/gateway/call_control.py`**

```python
"""
CallControl — centralized call state machine.

All call state mutations go through this class. No other module writes
call status to Redis or Postgres directly. This prevents split-brain
and ensures idempotent state transitions.

State machine:
    INITIATED → CONNECTED → BRIDGED → AI_ACTIVE → HUMAN_HANDOFF → ENDED
                                              ↘ BRIDGED (stop_ai)
    Any state → ENDED (idempotent)
"""
import logging
from datetime import datetime, timezone

from cache import get_redis
from db import get_pool
from models.call import Call, CallStatus

logger = logging.getLogger(__name__)

# Valid forward transitions — any state → ENDED is always allowed
_TRANSITIONS: dict[CallStatus, set[CallStatus]] = {
    CallStatus.INITIATED:      {CallStatus.CONNECTED, CallStatus.ENDED},
    CallStatus.RINGING:        {CallStatus.CONNECTED, CallStatus.ENDED},
    CallStatus.CONNECTED:      {CallStatus.BRIDGED, CallStatus.ENDED},
    CallStatus.BRIDGED:        {CallStatus.AI_ACTIVE, CallStatus.ENDED},
    CallStatus.AI_ACTIVE:      {CallStatus.BRIDGED, CallStatus.HUMAN_HANDOFF, CallStatus.ENDED},
    CallStatus.HUMAN_HANDOFF:  {CallStatus.ENDED},
    CallStatus.ENDED:          set(),  # terminal
}


class CallNotFoundError(Exception):
    pass


class CallControl:
    """Owns all call state transitions. Writes to both Redis and Postgres."""

    async def _load(self, call_id: str) -> Call:
        """Load call from Redis. Raises CallNotFoundError if missing."""
        redis = get_redis()
        data = await redis.hgetall(f"call:{call_id}")
        if not data:
            raise CallNotFoundError(f"Call {call_id!r} not found")
        return Call.from_redis_dict(data)

    async def _save(self, call: Call) -> None:
        """Write call state to Redis (always) and update Postgres status."""
        call.updated_at = datetime.now(timezone.utc)
        redis = get_redis()
        await redis.hset(f"call:{call.call_id}", mapping=call.to_redis_dict())

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE calls SET status = $1, agent_id = $2, updated_at = now() WHERE call_id = $3",
                call.status.value,
                call.agent_id,
                call.call_id,
            )

    def _can_transition(self, current: CallStatus, target: CallStatus) -> bool:
        return target in _TRANSITIONS.get(current, set())

    async def initiate(
        self,
        call_id: str,
        tenant_id: str,
        phone_from: str,
        phone_to: str,
        livekit_room: str,
    ) -> Call:
        """Create a new call record in INITIATED state."""
        call = Call(
            call_id=call_id,
            tenant_id=tenant_id,
            phone_from=phone_from,
            phone_to=phone_to,
            status=CallStatus.INITIATED,
            livekit_room=livekit_room,
        )
        redis = get_redis()
        await redis.hset(f"call:{call_id}", mapping=call.to_redis_dict())
        await redis.expire(f"call:{call_id}", 86400)

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO calls (call_id, tenant_id, phone_from, phone_to, status, livekit_room)
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (call_id) DO NOTHING
                """,
                call_id, tenant_id, phone_from, phone_to,
                call.status.value, livekit_room,
            )

        logger.info(f"[{call_id}] Call initiated (tenant={tenant_id})")
        return call

    async def connect(self, call_id: str) -> Call:
        """Mark call as CONNECTED (Plivo answered)."""
        call = await self._load(call_id)
        if call.status == CallStatus.CONNECTED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.CONNECTED):
            call.status = CallStatus.CONNECTED
            await self._save(call)
            logger.info(f"[{call_id}] Call connected")
        return call

    async def bridge(self, call_id: str) -> Call:
        """Mark call as BRIDGED (WebSocket media bridge established)."""
        call = await self._load(call_id)
        if call.status == CallStatus.BRIDGED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.BRIDGED):
            call.status = CallStatus.BRIDGED
            await self._save(call)
            logger.info(f"[{call_id}] Call bridged")
        return call

    async def start_ai(self, call_id: str) -> Call:
        """Mark call as AI_ACTIVE (AI pipeline attached)."""
        call = await self._load(call_id)
        if call.status == CallStatus.AI_ACTIVE:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.AI_ACTIVE):
            call.status = CallStatus.AI_ACTIVE
            await self._save(call)
            logger.info(f"[{call_id}] AI activated")
        return call

    async def stop_ai(self, call_id: str) -> Call:
        """Return call to BRIDGED after AI pipeline detached."""
        call = await self._load(call_id)
        if call.status == CallStatus.BRIDGED:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.BRIDGED):
            call.status = CallStatus.BRIDGED
            await self._save(call)
            logger.info(f"[{call_id}] AI deactivated — back to bridged")
        return call

    async def transfer(self, call_id: str, agent_id: str) -> Call:
        """Transfer call to human agent — HUMAN_HANDOFF state."""
        call = await self._load(call_id)
        if call.status == CallStatus.HUMAN_HANDOFF:
            return call  # idempotent
        if self._can_transition(call.status, CallStatus.HUMAN_HANDOFF):
            call.status = CallStatus.HUMAN_HANDOFF
            call.agent_id = agent_id
            await self._save(call)
            logger.info(f"[{call_id}] Call transferred to agent {agent_id}")
        return call

    async def end(self, call_id: str) -> Call:
        """Terminate call — ENDED state (idempotent)."""
        try:
            call = await self._load(call_id)
        except CallNotFoundError:
            # Nothing to end
            return Call(
                call_id=call_id, tenant_id="", phone_from="",
                phone_to="", status=CallStatus.ENDED,
            )
        if call.status == CallStatus.ENDED:
            return call  # idempotent

        call.status = CallStatus.ENDED
        await self._save(call)

        # Authoritative Postgres write on end
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE calls SET status = 'ended', updated_at = now() WHERE call_id = $1",
                call_id,
            )

        logger.info(f"[{call_id}] Call ended")
        return call

    async def get_call(self, call_id: str) -> Call | None:
        """Load call state from Redis. Returns None if not found."""
        redis = get_redis()
        data = await redis.hgetall(f"call:{call_id}")
        if not data:
            return None
        return Call.from_redis_dict(data)


# Module-level singleton — import and use directly
call_control = CallControl()
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_call_control.py -v 2>&1 | tail -25
```
Expected: All PASS

---

## Task 2: Call Control Router (REST Endpoints)

**Files:**
- Create: `services/gateway/routers/call_control.py`
- Create: `tests/gateway/test_call_control_router.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_call_control_router.py`:

```python
import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import FastAPI


def make_mock_cc():
    from models.call import Call, CallStatus
    from datetime import datetime, timezone

    def _make_call(call_id, status):
        return Call(
            call_id=call_id,
            tenant_id="t-1",
            phone_from="+1111",
            phone_to="+2222",
            status=CallStatus(status),
            livekit_room="room-1",
        )

    cc = MagicMock()
    cc.initiate = AsyncMock(return_value=_make_call("c-1", "initiated"))
    cc.connect = AsyncMock(return_value=_make_call("c-1", "connected"))
    cc.bridge = AsyncMock(return_value=_make_call("c-1", "bridged"))
    cc.start_ai = AsyncMock(return_value=_make_call("c-1", "ai_active"))
    cc.stop_ai = AsyncMock(return_value=_make_call("c-1", "bridged"))
    cc.transfer = AsyncMock(return_value=_make_call("c-1", "human_handoff"))
    cc.end = AsyncMock(return_value=_make_call("c-1", "ended"))
    cc.get_call = AsyncMock(return_value=_make_call("c-1", "bridged"))
    return cc


@pytest.fixture
def client():
    mock_cc = make_mock_cc()
    with patch("routers.call_control.call_control", mock_cc):
        from routers.call_control import router
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)


def test_initiate_call(client):
    resp = client.post("/calls/initiate", json={
        "call_id": "c-1",
        "tenant_id": "t-1",
        "phone_from": "+1111",
        "phone_to": "+2222",
        "livekit_room": "room-1",
    })
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
    assert resp.json()["status"] == "initiated"


def test_connect_call(client):
    resp = client.post("/calls/c-1/connect")
    assert resp.status_code == 200
    assert resp.json()["status"] == "connected"


def test_bridge_call(client):
    resp = client.post("/calls/c-1/bridge")
    assert resp.status_code == 200
    assert resp.json()["status"] == "bridged"


def test_start_ai(client):
    resp = client.post("/calls/c-1/start-ai")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ai_active"


def test_stop_ai(client):
    resp = client.post("/calls/c-1/stop-ai")
    assert resp.status_code == 200
    assert resp.json()["status"] == "bridged"


def test_transfer_call(client):
    resp = client.post("/calls/c-1/transfer", json={"agent_id": "agent-1"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "human_handoff"


def test_end_call(client):
    resp = client.post("/calls/c-1/end")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ended"


def test_get_call_state(client):
    resp = client.get("/calls/c-1/state")
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
    assert resp.json()["status"] == "bridged"


def test_get_call_state_404_when_not_found(client):
    from unittest.mock import patch, AsyncMock
    with patch("routers.call_control.call_control") as mock:
        mock.get_call = AsyncMock(return_value=None)
        resp = client.get("/calls/missing/state")
    assert resp.status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_call_control_router.py -v 2>&1 | tail -20
```
Expected: FAIL — `routers.call_control` not found

- [ ] **Step 3: Create `services/gateway/routers/call_control.py`**

```python
import logging
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from call_control import call_control, CallNotFoundError
from models.call import Call

logger = logging.getLogger(__name__)
router = APIRouter()


class InitiateRequest(BaseModel):
    call_id: str
    tenant_id: str
    phone_from: str
    phone_to: str
    livekit_room: str


class TransferRequest(BaseModel):
    agent_id: str


def _call_response(call: Call) -> dict:
    return {
        "call_id": call.call_id,
        "tenant_id": call.tenant_id,
        "phone_from": call.phone_from,
        "phone_to": call.phone_to,
        "status": call.status.value,
        "livekit_room": call.livekit_room,
        "agent_id": call.agent_id,
        "created_at": call.created_at.isoformat(),
        "updated_at": call.updated_at.isoformat(),
    }


@router.post("/calls/initiate")
async def initiate_call(body: InitiateRequest):
    call = await call_control.initiate(
        call_id=body.call_id,
        tenant_id=body.tenant_id,
        phone_from=body.phone_from,
        phone_to=body.phone_to,
        livekit_room=body.livekit_room,
    )
    return _call_response(call)


@router.post("/calls/{call_id}/connect")
async def connect_call(call_id: str):
    try:
        call = await call_control.connect(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/bridge")
async def bridge_call(call_id: str):
    try:
        call = await call_control.bridge(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/start-ai")
async def start_ai(call_id: str):
    try:
        call = await call_control.start_ai(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/stop-ai")
async def stop_ai(call_id: str):
    try:
        call = await call_control.stop_ai(call_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/transfer")
async def transfer_call(call_id: str, body: TransferRequest):
    try:
        call = await call_control.transfer(call_id, agent_id=body.agent_id)
    except CallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)


@router.post("/calls/{call_id}/end")
async def end_call(call_id: str):
    call = await call_control.end(call_id)
    return _call_response(call)


@router.get("/calls/{call_id}/state")
async def get_call_state(call_id: str):
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    return _call_response(call)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_call_control_router.py -v 2>&1 | tail -20
```
Expected: All PASS

---

## Task 3: Refactor plivo_webhook.py to use CallControl

**Files:**
- Modify: `services/gateway/routers/plivo_webhook.py`

Replace the direct `create_call_record` and `end_call_record` helpers (which write to Redis/DB themselves) with calls to the `call_control` singleton. The `provision_livekit_room` and `get_tenant_id_for_number` helpers stay as-is (they don't mutate call state).

- [ ] **Step 1: Update the answer webhook to use `call_control.initiate` and `call_control.connect`**

In `services/gateway/routers/plivo_webhook.py`, replace the entire file with:

```python
import logging
from fastapi import APIRouter, Request
from fastapi.responses import Response

from config import settings
from db import get_pool
from call_control import call_control

logger = logging.getLogger(__name__)
router = APIRouter()

TERMINAL_STATUSES = {"completed", "busy", "failed", "no-answer", "canceled"}


async def get_tenant_id_for_number(phone_to: str) -> str | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT tenant_id FROM phone_numbers WHERE number = $1", phone_to
        )
    return str(row["tenant_id"]) if row else None


async def provision_livekit_room(tenant_id: str, call_id: str) -> str:
    from livekit.api import LiveKitAPI, CreateRoomRequest
    room_name = f"{tenant_id}:{call_id}"
    api = LiveKitAPI(
        url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
    )
    try:
        await api.room.create_room(CreateRoomRequest(name=room_name, empty_timeout=300))
    except Exception as e:
        raise RuntimeError(f"LiveKit room creation failed: {e}") from e
    finally:
        await api.aclose()
    return room_name


@router.post("/plivo/answer")
async def plivo_answer(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    phone_from = str(form.get("From", ""))
    phone_to = str(form.get("To", ""))

    tenant_id = await get_tenant_id_for_number(phone_to)
    if not tenant_id:
        tenant_id = "00000000-0000-0000-0000-000000000001"

    room_name = await provision_livekit_room(tenant_id, call_id)

    await call_control.initiate(
        call_id=call_id,
        tenant_id=tenant_id,
        phone_from=phone_from,
        phone_to=phone_to,
        livekit_room=room_name,
    )
    await call_control.connect(call_id)

    host = settings.public_url.replace("https://", "").replace("http://", "")
    stream_url = f"wss://{host}/plivo/stream/{call_id}"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Response>\n'
        f'  <Stream keepCallAlive="true" bidirectional="true">{stream_url}</Stream>\n'
        '</Response>'
    )
    return Response(content=xml, media_type="application/xml")


@router.post("/plivo/event")
async def plivo_event(request: Request):
    form = await request.form()
    call_id = str(form.get("CallUUID", ""))
    call_status = str(form.get("CallStatus", ""))

    if call_status in TERMINAL_STATUSES:
        await call_control.end(call_id)

    return {"received": True}
```

- [ ] **Step 2: Run existing webhook tests to confirm they still pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_plivo_webhook.py -v 2>&1 | tail -20
```

Note: The plivo_webhook tests mock `create_call_record` and `end_call_record`. After this refactor those symbols are gone. The tests need their mock targets updated. Open `tests/gateway/test_plivo_webhook.py` and update any `patch("routers.plivo_webhook.create_call_record", ...)` to `patch("routers.plivo_webhook.call_control.initiate", ...)` and `patch("routers.plivo_webhook.call_control.connect", ...)` etc. Read the test file first and apply the minimal patches needed.

- [ ] **Step 3: Run the updated tests**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_plivo_webhook.py -v 2>&1 | tail -20
```
Expected: All PASS

---

## Task 4: Refactor plivo_stream.py and ai_control.py to use CallControl

**Files:**
- Modify: `services/gateway/routers/plivo_stream.py`
- Modify: `services/gateway/routers/ai_control.py`

- [ ] **Step 1: Update plivo_stream.py**

In `services/gateway/routers/plivo_stream.py`, replace direct Redis writes with `call_control` calls.

Current code in the route:
```python
    redis = get_redis()
    ...
    await redis.hset(f"call:{call_id}", mapping={"status": "bridged"})
    ...
    finally:
        await bridge.disconnect()
        if _active_bridges.get(call_id) is bridge:
            _active_bridges.pop(call_id, None)
        await redis.hset(f"call:{call_id}", mapping={"status": "ended"})
```

Replace with (full updated file):

```python
import asyncio
import json
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from bridge.media_bridge import MediaBridge
from call_control import call_control

logger = logging.getLogger(__name__)
router = APIRouter()

# Registry: call_id → active MediaBridge
_active_bridges: dict[str, "MediaBridge"] = {}


def get_bridge(call_id: str) -> "MediaBridge | None":
    return _active_bridges.get(call_id)


@router.websocket("/plivo/stream/{call_id}")
async def plivo_stream(websocket: WebSocket, call_id: str):
    await websocket.accept()
    logger.info(f"[{call_id}] Plivo WS connected")

    call = await call_control.get_call(call_id)
    room_name = call.livekit_room if call else f"unknown:{call_id}"

    bridge = MediaBridge(call_id=call_id, room_name=room_name)
    _active_bridges[call_id] = bridge

    try:
        await bridge.connect()
        await call_control.bridge(call_id)

        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(_receive_from_plivo(websocket, bridge, call_id))
                tg.create_task(_send_to_plivo(websocket, bridge, call_id))
        except* WebSocketDisconnect:
            pass
        except* Exception as eg:
            for exc in eg.exceptions:
                logger.error(f"[{call_id}] Bridge task error: {exc}")

    except Exception as e:
        logger.error(f"[{call_id}] Bridge setup error: {e}")
    finally:
        await bridge.disconnect()
        if _active_bridges.get(call_id) is bridge:
            _active_bridges.pop(call_id, None)
        await call_control.end(call_id)
        logger.info(f"[{call_id}] Bridge cleaned up")


async def _receive_from_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Receive audio and control messages from Plivo WS and push audio to LiveKit."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            bridge._running = False
            raise WebSocketDisconnect()
        if "text" in message:
            try:
                msg = json.loads(message["text"])
                logger.debug(f"[{call_id}] Plivo control: {msg.get('event')}")
            except Exception:
                pass
        elif "bytes" in message and message["bytes"]:
            await bridge.push_plivo_audio(message["bytes"])


async def _send_to_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Send queued audio (TTS) back to Plivo."""
    while bridge._running:
        chunk = await bridge.get_plivo_audio()
        if chunk:
            await websocket.send_bytes(chunk)
        else:
            await asyncio.sleep(0.01)
```

- [ ] **Step 2: Update ai_control.py**

In `services/gateway/routers/ai_control.py`, delegate state mutations to `call_control`.

Replace the file with:

```python
import asyncio
import json
import logging
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ai.pipeline import AIPipeline
from call_control import call_control
from routers.plivo_stream import get_bridge

logger = logging.getLogger(__name__)
router = APIRouter()

# Registry: call_id → active AIPipeline
_active_pipelines: dict[str, AIPipeline] = {}


@router.post("/calls/{call_id}/ai/start")
async def start_ai(call_id: str):
    bridge = get_bridge(call_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="No active call bridge found")

    if call_id in _active_pipelines:
        return {"status": "already_running", "call_id": call_id}

    pipeline = AIPipeline(call_id=call_id, bridge=bridge)
    _active_pipelines[call_id] = pipeline
    await pipeline.start()
    await call_control.start_ai(call_id)
    return {"status": "started", "call_id": call_id}


@router.post("/calls/{call_id}/ai/stop")
async def stop_ai(call_id: str):
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline for this call")

    await pipeline.stop()
    _active_pipelines.pop(call_id, None)
    await call_control.stop_ai(call_id)
    return {"status": "stopped", "call_id": call_id}


@router.get("/calls/{call_id}/transcript")
async def transcript_stream(call_id: str):
    """SSE stream of live transcript events for a call."""
    pipeline = _active_pipelines.get(call_id)
    if not pipeline:
        raise HTTPException(status_code=404, detail="No active AI pipeline")

    queue = pipeline.subscribe_transcript()

    async def event_generator():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            pipeline.unsubscribe_transcript(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
```

- [ ] **Step 3: Run full test suite**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/ -v 2>&1 | tail -25
```
Expected: All 49+ tests pass

---

## Task 5: Register Router + Final Validation

**Files:**
- Modify: `services/gateway/main.py`

- [ ] **Step 1: Register call_control router in main.py**

In `services/gateway/main.py`, add the import and `include_router` call:

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

from db import get_pool, close_pool
from cache import close_redis
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router
from routers.plivo_stream import router as plivo_stream_router
from routers.calls import router as calls_router
from routers.ai_control import router as ai_control_router
from routers.call_control import router as call_control_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()
    yield
    await close_pool()
    await close_redis()


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.include_router(health_router)
app.include_router(plivo_webhook_router)
app.include_router(plivo_stream_router)
app.include_router(calls_router)
app.include_router(ai_control_router)
app.include_router(call_control_router)
```

Note: `call_control_router` defines `GET /calls/{call_id}/state` and `POST /calls/{call_id}/*`. The existing `calls_router` has `GET /calls/{call_id}` which is now an alias/legacy route — both can coexist.

- [ ] **Step 2: Run full test suite**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/ -v 2>&1 | tail -15
```
Expected: All tests PASS

- [ ] **Step 3: Verify app starts cleanly (no import errors)**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/python -c "from services.gateway.main import app; print('OK')" 2>&1
```

Or from the gateway dir:
```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
../../venv/Scripts/python -c "from main import app; print('OK')" 2>&1
```
Expected: `OK`
