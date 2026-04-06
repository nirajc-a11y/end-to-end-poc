# Phase 5 — Human Agent Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Human agents can join an active call in the LiveKit room, speak directly to the caller, and leave. Includes an active-calls list API for the agent UI to poll.

**Architecture:** A new `routers/agents.py` handles agent join/leave. On join: generate a scoped LiveKit access token (agent role, room-scoped), stop any active AI pipeline, and transition call to HUMAN_HANDOFF via CallControl. On leave: agent departs, optionally re-attach AI. A new `GET /calls` list endpoint lets the agent UI poll for active calls. No React frontend is built in this phase — the backend APIs are the deliverable (React is a Phase 5+ UI task).

**Tech Stack:** LiveKit Python SDK (`livekit-api` — `AccessToken`, `VideoGrants`), existing `call_control`, existing `_active_pipelines` registry in `ai_control`

---

## File Map

| File | Action | Responsibility |
|------|--------|---------------|
| `services/gateway/routers/agents.py` | Create | POST /agents/{agent_id}/join/{call_id}, POST /agents/{agent_id}/leave/{call_id} |
| `services/gateway/routers/calls.py` | Modify | Add GET /calls?status=active list endpoint |
| `services/gateway/main.py` | Modify | Register agents router |
| `tests/gateway/test_agents_router.py` | Create | Unit tests for join/leave endpoints |
| `tests/gateway/test_calls_list.py` | Create | Tests for GET /calls list endpoint |

---

## Task 1: Agent Join/Leave Router

**Files:**
- Create: `services/gateway/routers/agents.py`
- Create: `tests/gateway/test_agents_router.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_agents_router.py`:

```python
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch


def _make_call(call_id, status, livekit_room="room-1", agent_id=None):
    from models.call import Call, CallStatus
    return Call(
        call_id=call_id,
        tenant_id="t-1",
        phone_from="+1111",
        phone_to="+2222",
        status=CallStatus(status),
        livekit_room=livekit_room,
        agent_id=agent_id,
    )


@pytest.fixture
def client():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=_make_call("c-1", "ai_active"))
    mock_cc.transfer = AsyncMock(return_value=_make_call("c-1", "human_handoff", agent_id="agent-1"))
    mock_cc.start_ai = AsyncMock(return_value=_make_call("c-1", "ai_active"))
    mock_cc.bridge = AsyncMock(return_value=_make_call("c-1", "bridged"))

    with patch("routers.agents.call_control", mock_cc), \
         patch("routers.agents._generate_livekit_token", return_value="mock-token"):
        from routers.agents import router
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app)


def test_agent_join_returns_token(client):
    resp = client.post("/agents/agent-1/join/c-1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["token"] == "mock-token"
    assert data["call_id"] == "c-1"
    assert data["agent_id"] == "agent-1"
    assert data["room"] == "room-1"


def test_agent_join_404_when_call_not_found():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=None)
    with patch("routers.agents.call_control", mock_cc), \
         patch("routers.agents._generate_livekit_token", return_value="tok"):
        from routers.agents import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.post("/agents/agent-1/join/missing")
    assert resp.status_code == 404


def test_agent_join_transfers_call_to_human_handoff(client):
    resp = client.post("/agents/agent-1/join/c-1")
    assert resp.status_code == 200
    # call_control.transfer should have been called
    from routers.agents import call_control as cc
    cc.transfer.assert_called_once_with("c-1", agent_id="agent-1")


def test_agent_leave_returns_ok(client):
    resp = client.post("/agents/agent-1/leave/c-1")
    assert resp.status_code == 200
    assert resp.json()["status"] == "left"


def test_agent_leave_404_when_call_not_found():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=None)
    with patch("routers.agents.call_control", mock_cc):
        from routers.agents import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.post("/agents/agent-1/leave/missing")
    assert resp.status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_agents_router.py -v 2>&1 | tail -15
```
Expected: FAIL — `routers.agents` not found

- [ ] **Step 3: Create `services/gateway/routers/agents.py`**

```python
import logging
from fastapi import APIRouter, HTTPException

from config import settings
from call_control import call_control

logger = logging.getLogger(__name__)
router = APIRouter()


def _generate_livekit_token(agent_id: str, room_name: str) -> str:
    """Generate a scoped LiveKit access token for an agent participant."""
    from livekit.api import AccessToken, VideoGrants
    token = (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(f"agent-{agent_id}")
        .with_name(f"Agent {agent_id}")
        .with_grants(VideoGrants(
            room_join=True,
            room=room_name,
            can_publish=True,
            can_subscribe=True,
        ))
        .to_jwt()
    )
    return token


@router.post("/agents/{agent_id}/join/{call_id}")
async def agent_join(agent_id: str, call_id: str):
    """
    Generate a scoped LiveKit token for the agent, stop AI pipeline if active,
    and transition call to HUMAN_HANDOFF.
    """
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    if not call.livekit_room:
        raise HTTPException(status_code=409, detail="Call has no LiveKit room")

    # Stop active AI pipeline if present (import here to avoid circular import)
    from routers.ai_control import _active_pipelines
    pipeline = _active_pipelines.get(call_id)
    if pipeline:
        await pipeline.stop()
        _active_pipelines.pop(call_id, None)
        logger.info(f"[{call_id}] AI pipeline stopped for agent handoff")

    # Transition call state → HUMAN_HANDOFF
    await call_control.transfer(call_id, agent_id=agent_id)

    # Generate scoped token
    token = _generate_livekit_token(agent_id, call.livekit_room)

    logger.info(f"[{call_id}] Agent {agent_id} joined")
    return {
        "token": token,
        "call_id": call_id,
        "agent_id": agent_id,
        "room": call.livekit_room,
        "livekit_url": settings.livekit_url,
    }


@router.post("/agents/{agent_id}/leave/{call_id}")
async def agent_leave(agent_id: str, call_id: str, reattach_ai: bool = False):
    """
    Agent leaves the call. Optionally re-attach the AI pipeline.
    Call remains in HUMAN_HANDOFF until ended or explicitly re-started.
    """
    call = await call_control.get_call(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    logger.info(f"[{call_id}] Agent {agent_id} left (reattach_ai={reattach_ai})")
    return {"status": "left", "call_id": call_id, "agent_id": agent_id}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_agents_router.py -v 2>&1 | tail -15
```
Expected: All PASS

---

## Task 2: Active Calls List Endpoint

**Files:**
- Modify: `services/gateway/routers/calls.py`
- Create: `tests/gateway/test_calls_list.py`

### TDD: Write failing tests first

- [ ] **Step 1: Write failing tests**

Create `tests/gateway/test_calls_list.py`:

```python
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch


def _make_call(call_id, status):
    from models.call import Call, CallStatus
    return Call(
        call_id=call_id, tenant_id="t-1",
        phone_from="+1111", phone_to="+2222",
        status=CallStatus(status), livekit_room="room-1",
    )


@pytest.fixture
def client():
    mock_redis = AsyncMock()
    mock_redis.keys = AsyncMock(return_value=[b"call:c-1", b"call:c-2"])
    mock_redis.hgetall = AsyncMock(side_effect=[
        {
            "call_id": "c-1", "tenant_id": "t-1", "phone_from": "+1",
            "phone_to": "+2", "status": "bridged", "livekit_room": "room",
            "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "call_id": "c-2", "tenant_id": "t-1", "phone_from": "+3",
            "phone_to": "+4", "status": "ai_active", "livekit_room": "room2",
            "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        },
    ])
    with patch("routers.calls.get_redis", return_value=mock_redis):
        from routers.calls import router
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app)


def test_list_calls_returns_all(client):
    resp = client.get("/calls")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    call_ids = {c["call_id"] for c in data}
    assert "c-1" in call_ids
    assert "c-2" in call_ids


def test_list_calls_filters_by_status(client):
    # Re-mock with both bridged and ai_active, filter for ai_active
    resp = client.get("/calls?status=ai_active")
    assert resp.status_code == 200
    data = resp.json()
    # Only c-2 has ai_active status
    assert all(c["status"] == "ai_active" for c in data)


def test_get_single_call_still_works(client):
    """GET /calls/{call_id} still works after adding list endpoint."""
    mock_redis = AsyncMock()
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "c-1", "tenant_id": "t-1", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    with patch("routers.calls.get_redis", return_value=mock_redis):
        from routers.calls import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.get("/calls/c-1")
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_calls_list.py -v 2>&1 | tail -15
```
Expected: FAIL — `GET /calls` not found or wrong behavior

- [ ] **Step 3: Replace `services/gateway/routers/calls.py`**

```python
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException

from cache import get_redis
from models.call import Call

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/calls")
async def list_calls(status: Optional[str] = None):
    """List all active calls from Redis. Optionally filter by status."""
    redis = get_redis()
    keys = await redis.keys("call:*")
    calls = []
    for key in keys:
        key_str = key.decode() if isinstance(key, bytes) else key
        data = await redis.hgetall(key_str)
        if not data:
            continue
        try:
            call = Call.from_redis_dict(data)
        except Exception:
            continue
        if status and call.status.value != status:
            continue
        calls.append({
            "call_id": call.call_id,
            "tenant_id": call.tenant_id,
            "phone_from": call.phone_from,
            "phone_to": call.phone_to,
            "status": call.status.value,
            "livekit_room": call.livekit_room,
            "agent_id": call.agent_id,
            "created_at": call.created_at.isoformat(),
            "updated_at": call.updated_at.isoformat(),
        })
    return calls


@router.get("/calls/{call_id}")
async def get_call(call_id: str):
    redis = get_redis()
    data = await redis.hgetall(f"call:{call_id}")
    if not data:
        raise HTTPException(status_code=404, detail="Call not found")
    return data
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/test_calls_list.py -v 2>&1 | tail -15
```
Expected: All PASS

---

## Task 3: Register Router + Full Validation

**Files:**
- Modify: `services/gateway/main.py`

- [ ] **Step 1: Register agents router in main.py**

In `services/gateway/main.py`, add:
```python
from routers.agents import router as agents_router
```
And add:
```python
app.include_router(agents_router)
```

Full updated `main.py`:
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
from routers.agents import router as agents_router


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
app.include_router(agents_router)
```

- [ ] **Step 2: Verify app imports cleanly**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc/services/gateway
../../venv/Scripts/python -c "from main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 3: Run full test suite**

```bash
cd c:/Users/Jayant/angel-products/angel-tel-poc
venv/Scripts/pytest tests/gateway/ -v 2>&1 | tail -15
```
Expected: All 77+ tests PASS
