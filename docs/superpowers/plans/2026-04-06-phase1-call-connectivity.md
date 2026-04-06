# Phase 1: Call Connectivity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish a working PSTN call path from Plivo → FastAPI WebSocket bridge → LiveKit Cloud room, with audio flowing bidirectionally.

**Architecture:** Plivo receives inbound PSTN calls and is instructed via XML to open a WebSocket audio stream to our FastAPI gateway. The gateway's MediaBridge relays μ-law 8kHz audio to a LiveKit room (via the LiveKit Python SDK) as a bot participant, and receives audio back for future TTS playback. All call state is stored in both PostgreSQL and Redis.

**Tech Stack:** FastAPI, uvicorn, livekit-api (Python SDK), asyncpg, redis-py, audioop (stdlib transcoding), Docker Compose, ngrok

---

## File Map

```
angel-tel-poc/
├── docker-compose.yml                         # CREATE — postgres, redis, gateway, ngrok
├── .env.example                               # CREATE — all required env vars
├── services/
│   └── gateway/
│       ├── Dockerfile                         # CREATE
│       ├── requirements.txt                   # CREATE
│       ├── main.py                            # CREATE — FastAPI app, router registration
│       ├── config.py                          # CREATE — settings from env vars
│       ├── db.py                              # CREATE — asyncpg pool init
│       ├── cache.py                           # CREATE — redis client init
│       ├── routers/
│       │   ├── __init__.py                    # CREATE
│       │   ├── health.py                      # CREATE — GET /health
│       │   ├── plivo_webhook.py               # CREATE — POST /plivo/answer, /plivo/event
│       │   ├── plivo_stream.py                # CREATE — WS /plivo/stream/{call_id}
│       │   └── calls.py                       # CREATE — GET /calls/{call_id}
│       ├── bridge/
│       │   ├── __init__.py                    # CREATE
│       │   └── media_bridge.py                # CREATE — Plivo WS ↔ LiveKit audio relay
│       └── models/
│           ├── __init__.py                    # CREATE
│           └── call.py                        # CREATE — Call dataclass + DB helpers
├── infra/
│   └── postgres/
│       └── init.sql                           # CREATE — schema DDL
└── tests/
    └── gateway/
        ├── conftest.py                        # CREATE — pytest fixtures
        ├── test_health.py                     # CREATE
        ├── test_plivo_webhook.py              # CREATE
        └── test_call_model.py                 # CREATE
```

---

## Task 1: Project Scaffolding & Docker Compose

**Files:**
- Create: `docker-compose.yml`
- Create: `.env.example`
- Create: `services/gateway/requirements.txt`
- Create: `services/gateway/Dockerfile`
- Create: `infra/postgres/init.sql`

- [ ] **Step 1: Create `.env.example`**

```bash
# Plivo
PLIVO_AUTH_ID=your_plivo_auth_id
PLIVO_AUTH_TOKEN=your_plivo_auth_token

# LiveKit
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=your_livekit_api_key
LIVEKIT_API_SECRET=your_livekit_api_secret

# PostgreSQL
DATABASE_URL=postgresql://angel:angel@postgres:5432/angeltel

# Redis
REDIS_URL=redis://redis:6379/0

# Gateway
HOST=0.0.0.0
PORT=8000
PUBLIC_URL=https://your-ngrok-url.ngrok-free.app
```

- [ ] **Step 2: Create `infra/postgres/init.sql`**

```sql
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS tenants (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name       TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agents (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id  UUID NOT NULL REFERENCES tenants(id),
  name       TEXT NOT NULL,
  email      TEXT UNIQUE NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS phone_numbers (
  number    TEXT PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id)
);

CREATE TABLE IF NOT EXISTS tenant_ai_config (
  tenant_id     UUID PRIMARY KEY REFERENCES tenants(id),
  system_prompt TEXT NOT NULL,
  voice         TEXT DEFAULT 'aura-asteria-en',
  llm_model     TEXT DEFAULT 'meta-llama/llama-4-scout-17b-16e-instruct',
  max_tokens    INTEGER DEFAULT 256
);

CREATE TABLE IF NOT EXISTS calls (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  call_id      TEXT UNIQUE NOT NULL,
  tenant_id    UUID NOT NULL REFERENCES tenants(id),
  phone_from   TEXT NOT NULL,
  phone_to     TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'initiated',
  livekit_room TEXT,
  agent_id     UUID REFERENCES agents(id),
  created_at   TIMESTAMPTZ DEFAULT now(),
  updated_at   TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON calls (tenant_id);
CREATE INDEX ON calls (status);

-- Seed: default tenant + phone number for local dev
INSERT INTO tenants (id, name) VALUES
  ('00000000-0000-0000-0000-000000000001', 'default')
ON CONFLICT DO NOTHING;

INSERT INTO phone_numbers (number, tenant_id) VALUES
  ('+1PLIVO_NUMBER', '00000000-0000-0000-0000-000000000001')
ON CONFLICT DO NOTHING;
```

- [ ] **Step 3: Create `services/gateway/requirements.txt`**

```
fastapi==0.115.0
uvicorn[standard]==0.30.6
livekit-api==0.7.1
asyncpg==0.29.0
redis[asyncio]==5.0.8
python-dotenv==1.0.1
httpx==0.27.2
pytest==8.3.3
pytest-asyncio==0.23.8
httpx==0.27.2
```

- [ ] **Step 4: Create `services/gateway/Dockerfile`**

```dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
```

- [ ] **Step 5: Create `docker-compose.yml`**

```yaml
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: angel
      POSTGRES_PASSWORD: angel
      POSTGRES_DB: angeltel
    volumes:
      - ./infra/postgres/init.sql:/docker-entrypoint-initdb.d/init.sql
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U angel -d angeltel"]
      interval: 5s
      timeout: 5s
      retries: 10

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10

  gateway:
    build: ./services/gateway
    env_file: .env
    ports:
      - "8000:8000"
    volumes:
      - ./services/gateway:/app
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy

volumes:
  postgres_data:
```

- [ ] **Step 6: Copy `.env.example` to `.env` and fill in real values**

```bash
cp .env.example .env
# Edit .env: add real LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET
# Leave PUBLIC_URL as placeholder until ngrok is running (Task 7)
```

- [ ] **Step 7: Verify Docker Compose starts cleanly**

```bash
docker-compose up --build
```

Expected: all three services start. Postgres logs show `database system is ready`. Redis logs show `Ready to accept connections`. Gateway logs show `Application startup complete`.

- [ ] **Step 8: Commit**

```bash
git init
git add docker-compose.yml .env.example infra/ services/gateway/requirements.txt services/gateway/Dockerfile
git commit -m "feat: project scaffolding — docker-compose, postgres schema, gateway dockerfile"
```

---

## Task 2: Config, DB & Redis Clients

**Files:**
- Create: `services/gateway/config.py`
- Create: `services/gateway/db.py`
- Create: `services/gateway/cache.py`

- [ ] **Step 1: Create `services/gateway/config.py`**

```python
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    plivo_auth_id: str
    plivo_auth_token: str

    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: str

    database_url: str
    redis_url: str

    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str  # e.g. https://abc123.ngrok-free.app

    class Config:
        env_file = ".env"


settings = Settings()
```

> Note: `pydantic-settings` is included with pydantic v2. Add `pydantic-settings==2.4.0` to `requirements.txt`.

- [ ] **Step 2: Update `requirements.txt` — add pydantic-settings**

```
pydantic-settings==2.4.0
```

- [ ] **Step 3: Create `services/gateway/db.py`**

```python
import asyncpg
from config import settings

_pool: asyncpg.Pool | None = None


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(settings.database_url, min_size=2, max_size=10)
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
```

- [ ] **Step 4: Create `services/gateway/cache.py`**

```python
import redis.asyncio as aioredis
from config import settings

_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _client


async def close_redis() -> None:
    global _client
    if _client:
        await _client.aclose()
        _client = None
```

- [ ] **Step 5: Commit**

```bash
git add services/gateway/config.py services/gateway/db.py services/gateway/cache.py services/gateway/requirements.txt
git commit -m "feat: config, db pool, redis client"
```

---

## Task 3: Call Data Model

**Files:**
- Create: `services/gateway/models/__init__.py`
- Create: `services/gateway/models/call.py`
- Create: `tests/gateway/conftest.py`
- Create: `tests/gateway/test_call_model.py`

- [ ] **Step 1: Write the failing test**

Create `tests/gateway/conftest.py`:

```python
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))

import pytest

@pytest.fixture
def sample_call_data():
    return {
        "call_id": "test-call-123",
        "tenant_id": "00000000-0000-0000-0000-000000000001",
        "phone_from": "+19999999999",
        "phone_to": "+1PLIVO_NUMBER",
        "status": "initiated",
        "livekit_room": None,
        "agent_id": None,
    }
```

Create `tests/gateway/test_call_model.py`:

```python
from models.call import Call, CallStatus


def test_call_creation(sample_call_data):
    call = Call(**sample_call_data)
    assert call.call_id == "test-call-123"
    assert call.status == CallStatus.INITIATED
    assert call.livekit_room is None


def test_call_status_transition(sample_call_data):
    call = Call(**sample_call_data)
    call.status = CallStatus.CONNECTED
    assert call.status == CallStatus.CONNECTED


def test_call_to_redis_dict(sample_call_data):
    call = Call(**sample_call_data)
    d = call.to_redis_dict()
    assert d["call_id"] == "test-call-123"
    assert d["status"] == "initiated"
    assert "updated_at" in d
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_call_model.py -v
```

Expected: `ImportError: No module named 'models.call'`

- [ ] **Step 3: Create `services/gateway/models/__init__.py`**

```python
```

(empty file)

- [ ] **Step 4: Create `services/gateway/models/call.py`**

```python
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import json


class CallStatus(str, Enum):
    INITIATED = "initiated"
    RINGING = "ringing"
    CONNECTED = "connected"
    BRIDGED = "bridged"
    AI_ACTIVE = "ai_active"
    HUMAN_HANDOFF = "human_handoff"
    ENDED = "ended"


@dataclass
class Call:
    call_id: str
    tenant_id: str
    phone_from: str
    phone_to: str
    status: CallStatus = CallStatus.INITIATED
    livekit_room: Optional[str] = None
    agent_id: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self):
        if isinstance(self.status, str):
            self.status = CallStatus(self.status)

    def to_redis_dict(self) -> dict:
        return {
            "call_id": self.call_id,
            "tenant_id": self.tenant_id,
            "phone_from": self.phone_from,
            "phone_to": self.phone_to,
            "status": self.status.value,
            "livekit_room": self.livekit_room or "",
            "agent_id": self.agent_id or "",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    @classmethod
    def from_redis_dict(cls, d: dict) -> "Call":
        return cls(
            call_id=d["call_id"],
            tenant_id=d["tenant_id"],
            phone_from=d["phone_from"],
            phone_to=d["phone_to"],
            status=CallStatus(d["status"]),
            livekit_room=d.get("livekit_room") or None,
            agent_id=d.get("agent_id") or None,
        )
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_call_model.py -v
```

Expected: all 3 tests PASS.

- [ ] **Step 6: Commit**

```bash
git add services/gateway/models/ tests/
git commit -m "feat: Call data model with status enum and redis serialization"
```

---

## Task 4: FastAPI App Entry Point & Health Route

**Files:**
- Create: `services/gateway/main.py`
- Create: `services/gateway/routers/__init__.py`
- Create: `services/gateway/routers/health.py`
- Create: `tests/gateway/test_health.py`

- [ ] **Step 1: Write the failing test**

Create `tests/gateway/test_health.py`:

```python
import pytest
from httpx import AsyncClient, ASGITransport
from main import app


@pytest.mark.asyncio
async def test_health_returns_200():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_health.py -v
```

Expected: `ImportError: No module named 'main'`

- [ ] **Step 3: Create `services/gateway/routers/__init__.py`**

```python
```

(empty file)

- [ ] **Step 4: Create `services/gateway/routers/health.py`**

```python
from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health():
    return {"status": "ok"}
```

- [ ] **Step 5: Create `services/gateway/main.py`**

```python
from fastapi import FastAPI
from contextlib import asynccontextmanager

from db import get_pool, close_pool
from cache import close_redis
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router
from routers.plivo_stream import router as plivo_stream_router
from routers.calls import router as calls_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await get_pool()  # warm up DB pool
    yield
    await close_pool()
    await close_redis()


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.include_router(health_router)
app.include_router(plivo_webhook_router)
app.include_router(plivo_stream_router)
app.include_router(calls_router)
```

> Note: The other routers don't exist yet, so temporarily comment them out until Task 5/6 create them. The test only needs health to pass.

- [ ] **Step 6: Temporarily comment out missing routers in `main.py` for testing**

```python
from fastapi import FastAPI
from contextlib import asynccontextmanager

from routers.health import router as health_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(title="Angel Tel Gateway", lifespan=lifespan)

app.include_router(health_router)
```

- [ ] **Step 7: Run test to verify it passes**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_health.py -v
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add services/gateway/main.py services/gateway/routers/
git commit -m "feat: FastAPI app entry point and health endpoint"
```

---

## Task 5: Plivo Webhook Router (Answer + Event)

**Files:**
- Create: `services/gateway/routers/plivo_webhook.py`
- Create: `tests/gateway/test_plivo_webhook.py`

### How Plivo answer webhook works

Plivo sends a POST to `/plivo/answer` with form fields including `CallUUID`, `From`, `To`. We respond with XML that instructs Plivo to open a WebSocket audio stream to our server:

```xml
<Response>
  <Stream keepCallAlive="true" bidirectional="true">
    wss://your-host/plivo/stream/{call_uuid}
  </Stream>
</Response>
```

The `keepCallAlive="true"` keeps the call connected while the stream is open. `bidirectional="true"` means we can send audio back to the caller.

- [ ] **Step 1: Write the failing tests**

Create `tests/gateway/test_plivo_webhook.py`:

```python
import pytest
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient, ASGITransport


@pytest.fixture
def plivo_answer_payload():
    return {
        "CallUUID": "abc-123",
        "From": "+19999999999",
        "To": "+1PLIVO_NUMBER",
        "CallStatus": "ringing",
        "Direction": "inbound",
    }


@pytest.fixture
def plivo_event_hangup_payload():
    return {
        "CallUUID": "abc-123",
        "CallStatus": "completed",
        "Duration": "30",
    }


@pytest.mark.asyncio
async def test_answer_webhook_returns_stream_xml(plivo_answer_payload):
    with patch("routers.plivo_webhook.create_call_record", new_callable=AsyncMock) as mock_create, \
         patch("routers.plivo_webhook.provision_livekit_room", new_callable=AsyncMock) as mock_room:
        mock_room.return_value = "default-tenant:abc-123"

        from main_test_app import app  # see step below
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/plivo/answer", data=plivo_answer_payload)

    assert response.status_code == 200
    assert "Stream" in response.text
    assert "abc-123" in response.text
    assert response.headers["content-type"].startswith("application/xml")


@pytest.mark.asyncio
async def test_event_webhook_hangup_marks_call_ended(plivo_event_hangup_payload):
    with patch("routers.plivo_webhook.end_call_record", new_callable=AsyncMock) as mock_end:
        from main_test_app import app
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/plivo/event", data=plivo_event_hangup_payload)

    assert response.status_code == 200
    mock_end.assert_called_once_with("abc-123")
```

Create `tests/gateway/main_test_app.py` (a minimal FastAPI app for tests that avoids DB lifespan):

```python
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))

from fastapi import FastAPI
from routers.plivo_webhook import router as plivo_webhook_router
from routers.health import router as health_router

app = FastAPI()
app.include_router(health_router)
app.include_router(plivo_webhook_router)
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_plivo_webhook.py -v
```

Expected: `ImportError: No module named 'routers.plivo_webhook'`

- [ ] **Step 3: Create `services/gateway/routers/plivo_webhook.py`**

```python
from fastapi import APIRouter, Request, Response
from fastapi.responses import Response as FastAPIResponse

from config import settings
from db import get_pool
from cache import get_redis
from models.call import Call, CallStatus

router = APIRouter()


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
    try:
        api = LiveKitAPI(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
        )
        await api.room.create_room(CreateRoomRequest(name=room_name, empty_timeout=300))
        await api.aclose()
    except Exception as e:
        raise RuntimeError(f"LiveKit room creation failed: {e}") from e
    return room_name


async def create_call_record(call: Call) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO calls (call_id, tenant_id, phone_from, phone_to, status, livekit_room)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (call_id) DO NOTHING
            """,
            call.call_id, call.tenant_id, call.phone_from,
            call.phone_to, call.status.value, call.livekit_room,
        )
    redis = get_redis()
    await redis.hset(f"call:{call.call_id}", mapping=call.to_redis_dict())
    await redis.expire(f"call:{call.call_id}", 86400)


async def end_call_record(call_id: str) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE calls SET status = 'ended', updated_at = now() WHERE call_id = $1",
            call_id,
        )
    redis = get_redis()
    await redis.hset(f"call:{call_id}", mapping={"status": "ended"})


@router.post("/plivo/answer", response_class=FastAPIResponse)
async def plivo_answer(request: Request):
    form = await request.form()
    call_id = form.get("CallUUID", "")
    phone_from = form.get("From", "")
    phone_to = form.get("To", "")

    tenant_id = await get_tenant_id_for_number(phone_to)
    if not tenant_id:
        # Default to first tenant for dev convenience
        tenant_id = "00000000-0000-0000-0000-000000000001"

    room_name = await provision_livekit_room(tenant_id, call_id)

    call = Call(
        call_id=call_id,
        tenant_id=tenant_id,
        phone_from=phone_from,
        phone_to=phone_to,
        status=CallStatus.CONNECTED,
        livekit_room=room_name,
    )
    await create_call_record(call)

    stream_url = f"wss://{settings.public_url.replace('https://', '')}/plivo/stream/{call_id}"
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Stream keepCallAlive="true" bidirectional="true">{stream_url}</Stream>
</Response>"""

    return FastAPIResponse(content=xml, media_type="application/xml")


@router.post("/plivo/event")
async def plivo_event(request: Request):
    form = await request.form()
    call_id = form.get("CallUUID", "")
    call_status = form.get("CallStatus", "")

    if call_status in ("completed", "busy", "failed", "no-answer", "canceled"):
        await end_call_record(call_id)

    return {"received": True}
```

- [ ] **Step 4: Run tests**

```bash
cd services/gateway && python -m pytest ../../tests/gateway/test_plivo_webhook.py -v
```

Expected: both tests PASS.

- [ ] **Step 5: Commit**

```bash
git add services/gateway/routers/plivo_webhook.py tests/gateway/test_plivo_webhook.py tests/gateway/main_test_app.py
git commit -m "feat: Plivo answer and event webhook handlers"
```

---

## Task 6: Call State Inspection Route

**Files:**
- Create: `services/gateway/routers/calls.py`

- [ ] **Step 1: Create `services/gateway/routers/calls.py`**

```python
from fastapi import APIRouter, HTTPException
from cache import get_redis

router = APIRouter()


@router.get("/calls/{call_id}")
async def get_call(call_id: str):
    redis = get_redis()
    data = await redis.hgetall(f"call:{call_id}")
    if not data:
        raise HTTPException(status_code=404, detail="Call not found")
    return data
```

- [ ] **Step 2: Restore full `main.py` with all routers**

```python
from fastapi import FastAPI
from contextlib import asynccontextmanager

from db import get_pool, close_pool
from cache import close_redis
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router
from routers.plivo_stream import router as plivo_stream_router
from routers.calls import router as calls_router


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
```

> Note: `plivo_stream_router` is created in Task 7. Keep `main.py` stub until Task 7 completes, then restore this version.

- [ ] **Step 3: Commit**

```bash
git add services/gateway/routers/calls.py services/gateway/main.py
git commit -m "feat: GET /calls/{call_id} route for call state inspection"
```

---

## Task 7: WebSocket Media Bridge (Plivo ↔ LiveKit)

**Files:**
- Create: `services/gateway/bridge/__init__.py`
- Create: `services/gateway/bridge/media_bridge.py`
- Create: `services/gateway/routers/plivo_stream.py`

### Audio Transcoding Context

Plivo streams audio as **μ-law (G.711) 8kHz 8-bit** over WebSocket in binary frames. LiveKit expects **PCM 16-bit 16kHz** (linear16). Python's `audioop` stdlib module handles this conversion:

```python
import audioop
# μ-law 8kHz → PCM 8kHz
pcm_8k = audioop.ulaw2lin(mulaw_bytes, 2)
# PCM 8kHz → PCM 16kHz (2x upsampling)
pcm_16k, _ = audioop.ratecv(pcm_8k, 2, 1, 8000, 16000, None)
```

For the reverse (LiveKit PCM → μ-law for Plivo):
```python
# PCM 16kHz → PCM 8kHz
pcm_8k, _ = audioop.ratecv(pcm_16k, 2, 1, 16000, 8000, None)
# PCM 8kHz → μ-law
mulaw = audioop.lin2ulaw(pcm_8k, 2)
```

- [ ] **Step 1: Create `services/gateway/bridge/__init__.py`**

```python
```

(empty)

- [ ] **Step 2: Create `services/gateway/bridge/media_bridge.py`**

```python
import asyncio
import audioop
import logging
from typing import Optional

from livekit import rtc
from config import settings

logger = logging.getLogger(__name__)

PLIVO_SAMPLE_RATE = 8000
LIVEKIT_SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit


class MediaBridge:
    """
    Bridges audio between a Plivo WebSocket stream and a LiveKit room.
    
    Plivo sends μ-law 8kHz frames; we transcode to PCM 16kHz and publish
    to LiveKit as a bot participant. We also subscribe to the LiveKit room
    (for future TTS audio from Phase 2) and send it back to Plivo as μ-law.
    """

    def __init__(self, call_id: str, room_name: str):
        self.call_id = call_id
        self.room_name = room_name
        self._room: Optional[rtc.Room] = None
        self._audio_source: Optional[rtc.AudioSource] = None
        self._local_track: Optional[rtc.LocalAudioTrack] = None
        self._ratecv_state_up = None    # state for 8k→16k conversion
        self._ratecv_state_down = None  # state for 16k→8k conversion
        self._plivo_send_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._running = False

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
        if not self._plivo_send_queue.full():
            self._plivo_send_queue.put_nowait(mulaw_bytes)

    async def get_plivo_audio(self) -> bytes | None:
        """Get next audio chunk destined for Plivo. Returns None if queue empty."""
        try:
            return self._plivo_send_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None
```

- [ ] **Step 3: Create `services/gateway/routers/plivo_stream.py`**

```python
import asyncio
import json
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from bridge.media_bridge import MediaBridge
from cache import get_redis

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/plivo/stream/{call_id}")
async def plivo_stream(websocket: WebSocket, call_id: str):
    await websocket.accept()
    logger.info(f"[{call_id}] Plivo WS connected")

    redis = get_redis()
    call_data = await redis.hgetall(f"call:{call_id}")
    room_name = call_data.get("livekit_room", f"unknown:{call_id}")

    bridge = MediaBridge(call_id=call_id, room_name=room_name)

    try:
        await bridge.connect()
        await redis.hset(f"call:{call_id}", mapping={"status": "bridged"})

        # Run receive and send loops concurrently
        await asyncio.gather(
            _receive_from_plivo(websocket, bridge, call_id),
            _send_to_plivo(websocket, bridge, call_id),
        )

    except WebSocketDisconnect:
        logger.info(f"[{call_id}] Plivo WS disconnected")
    except Exception as e:
        logger.error(f"[{call_id}] Bridge error: {e}")
    finally:
        await bridge.disconnect()
        await redis.hset(f"call:{call_id}", mapping={"status": "ended"})
        logger.info(f"[{call_id}] Bridge cleaned up")


async def _receive_from_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Receive audio from Plivo WS and push to LiveKit."""
    async for message in websocket.iter_bytes():
        # Plivo sends JSON control messages (text) and binary audio frames
        if isinstance(message, str):
            try:
                msg = json.loads(message)
                logger.debug(f"[{call_id}] Plivo control: {msg.get('event')}")
            except Exception:
                pass
            continue
        # Binary = raw μ-law audio
        await bridge.push_plivo_audio(message)


async def _send_to_plivo(websocket: WebSocket, bridge: MediaBridge, call_id: str):
    """Send queued audio (TTS in Phase 2) back to Plivo."""
    while bridge._running:
        chunk = await bridge.get_plivo_audio()
        if chunk:
            await websocket.send_bytes(chunk)
        else:
            await asyncio.sleep(0.01)  # 10ms poll
```

- [ ] **Step 4: Restore full `main.py`**

Now that `plivo_stream` router exists, restore the full `main.py` from Task 6 Step 2 exactly as written there.

- [ ] **Step 5: Verify the app starts without import errors**

```bash
docker-compose up --build gateway
```

Expected: `Application startup complete` with no import errors.

- [ ] **Step 6: Commit**

```bash
git add services/gateway/bridge/ services/gateway/routers/plivo_stream.py services/gateway/main.py
git commit -m "feat: WebSocket media bridge — Plivo audio relay to LiveKit room"
```

---

## Task 8: End-to-End Manual Validation

**Prerequisites:** Plivo account with a phone number, LiveKit Cloud project, ngrok installed.

- [ ] **Step 1: Start all services**

```bash
docker-compose up
```

- [ ] **Step 2: Start ngrok**

```bash
ngrok http 8000
```

Copy the `https://` URL (e.g. `https://abc123.ngrok-free.app`).

- [ ] **Step 3: Update `.env` with ngrok URL**

```bash
# In .env:
PUBLIC_URL=https://abc123.ngrok-free.app
```

Then restart the gateway:

```bash
docker-compose restart gateway
```

- [ ] **Step 4: Configure Plivo**

1. Log in to Plivo console → Phone Numbers → Your number
2. Set **Answer URL** to: `https://abc123.ngrok-free.app/plivo/answer`
3. Set **Answer Method** to: `POST`
4. Set **Fallback URL** (optional): leave blank for now
5. Save

- [ ] **Step 5: Update the seed phone number in `infra/postgres/init.sql`**

Replace `+1PLIVO_NUMBER` with your actual Plivo number, then recreate the DB:

```bash
docker-compose down -v
docker-compose up
```

- [ ] **Step 6: Call the Plivo number from your phone**

Expected sequence:
1. Plivo POSTs to `/plivo/answer`
2. Gateway creates LiveKit room, saves call to DB + Redis
3. Gateway returns Stream XML
4. Plivo opens WS to `/plivo/stream/{call_uuid}`
5. Gateway logs: `[{call_id}] MediaBridge connected to room ...`

- [ ] **Step 7: Verify in LiveKit Cloud dashboard**

1. Go to [LiveKit Cloud Console](https://cloud.livekit.io)
2. Navigate to your project → Rooms
3. You should see a room named `00000000-0000-0000-0000-000000000001:{call_uuid}`
4. Click into the room — you should see 1 participant (`bot-{call_uuid}`)
5. The participant should have an audio track (microphone icon)

- [ ] **Step 8: Verify call state via API**

```bash
curl http://localhost:8000/calls/{call_uuid}
```

Expected response:
```json
{
  "call_id": "...",
  "status": "bridged",
  "livekit_room": "00000000-0000-0000-0000-000000000001:...",
  "tenant_id": "00000000-0000-0000-0000-000000000001"
}
```

- [ ] **Step 9: Hang up the call**

Expected: gateway logs `Plivo WS disconnected`, call status updated to `ended` in Redis.

```bash
curl http://localhost:8000/calls/{call_uuid}
# status should now be "ended"
```

- [ ] **Step 10: Commit validation notes**

```bash
git commit --allow-empty -m "chore: Phase 1 manual validation complete — PSTN→LiveKit audio path confirmed"
```

---

## Phase 1 Complete ✓

**Success criteria met when:**
- Dialing the Plivo number results in a LiveKit room appearing in the dashboard
- The room has 1 bot participant with an active audio track
- `GET /calls/{call_id}` returns `"status": "bridged"` during the call
- After hang-up, status transitions to `"ended"`

**Next phase:** [Phase 2 — AI Voice Loop](./2026-04-06-phase2-ai-voice-loop.md)
