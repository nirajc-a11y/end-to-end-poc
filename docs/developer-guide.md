# Developer Guide — Angel Tel POC

## Table of Contents

1. [Project Structure](#project-structure)
2. [Local Development Setup](#local-development-setup)
3. [Running Tests](#running-tests)
4. [Architecture Deep-Dives](#architecture-deep-dives)
5. [Adding a New Phase / Feature](#adding-a-new-phase--feature)
6. [Known Limitations](#known-limitations)

---

## Project Structure

```
angel-tel-poc/
├── docker-compose.yml          # Postgres + Redis + Gateway
├── .env.example                # Copy → .env, fill in secrets
├── infra/
│   └── postgres/
│       └── init.sql            # Schema + default tenant seed
├── services/
│   └── gateway/                # FastAPI application
│       ├── main.py             # App factory, middleware, router registration
│       ├── config.py           # pydantic-settings (reads .env)
│       ├── db.py               # asyncpg connection pool
│       ├── cache.py            # Redis async client singleton
│       ├── call_control.py     # Centralized call state machine
│       ├── events.py           # Redis Pub/Sub event bus
│       ├── middleware.py       # X-Tenant-ID enforcement
│       ├── observability.py    # Prometheus metrics
│       ├── log.py              # Structured JSON logger
│       ├── tenant_config.py    # Per-tenant AI config loader
│       ├── models/
│       │   └── call.py         # Call dataclass + CallStatus enum
│       ├── bridge/
│       │   └── media_bridge.py # Plivo WS ↔ LiveKit audio relay
│       ├── ai/
│       │   ├── state.py        # AIState machine (IDLE→LISTENING→PROCESSING→SPEAKING→INTERRUPTED)
│       │   ├── pipeline.py     # AIPipeline orchestrator (STT→LLM→TTS)
│       │   ├── stt/deepgram.py # Deepgram streaming STT
│       │   ├── llm/groq.py     # Groq LLM client + SentenceBuffer
│       │   ├── tts/deepgram_aura.py  # Deepgram Aura TTS
│       │   └── vad/silero_vad.py     # Silero VAD for interrupt detection
│       └── routers/
│           ├── health.py       # GET /health, GET /metrics
│           ├── plivo_webhook.py # POST /plivo/answer, /plivo/event
│           ├── plivo_stream.py # WS /plivo/stream/{call_id}
│           ├── calls.py        # GET /calls, GET /calls/{call_id}
│           ├── call_control.py # POST /calls/initiate, /connect, /bridge, etc.
│           ├── ai_control.py   # POST /calls/{id}/ai/start|stop, GET transcript SSE
│           ├── agents.py       # POST /agents/{id}/join|leave/{call_id}
│           └── supervisor.py   # POST /supervisor/listen|whisper|takeover|release/{call_id}
└── tests/
    └── gateway/
        ├── conftest.py         # sys.path + dummy env vars for all tests
        └── test_*.py           # 22 test files, 114 tests
```

---

## Local Development Setup

### Option A: Docker Compose (recommended)

```bash
# 1. Copy env
cp .env.example .env
# Edit .env with your real API keys

# 2. Start everything
docker-compose up --build

# 3. Watch logs
docker-compose logs -f gateway
```

The gateway has `--reload` enabled in docker-compose, so code changes hot-reload.

### Option B: venv (no Docker)

Requires: PostgreSQL 16 + Redis 7 running locally.

```bash
# Python 3.12+
python -m venv venv
venv/Scripts/activate        # Windows
# source venv/bin/activate   # macOS/Linux

pip install -r services/gateway/requirements.txt

# Start gateway (from gateway dir)
cd services/gateway
uvicorn main:app --reload --port 8000
```

Set `DATABASE_URL` and `REDIS_URL` to point to your local services.

### Expose with ngrok

```bash
ngrok http 8000
# Copy https URL → set PUBLIC_URL in .env → restart gateway
```

---

## Running Tests

All tests use the venv. No Docker or external services needed — everything is mocked.

```bash
# Full suite (from project root)
venv/Scripts/pytest tests/gateway/ -v

# Single file
venv/Scripts/pytest tests/gateway/test_ai_state.py -v

# Single test
venv/Scripts/pytest tests/gateway/test_pipeline_interrupt.py::test_interrupt_cancels_llm_task -v

# With coverage
venv/Scripts/pytest tests/gateway/ --cov=services/gateway --cov-report=term-missing
```

Expected: **114 passed, 1 warning** (the warning is a pre-existing starlette deprecation notice, unrelated to this code).

### Test isolation

`tests/gateway/conftest.py` does two things:
1. Sets dummy env vars (`PLIVO_AUTH_ID=test-auth-id`, etc.) **before** any module import, so `config.py`'s module-level `settings = Settings()` call doesn't fail.
2. Adds `services/gateway` to `sys.path` so tests can import gateway modules directly.

Every test file creates its own isolated FastAPI app — they do **not** import from `main.py`, so the `TenantMiddleware` does not affect existing tests.

---

## Architecture Deep-Dives

### Audio Path

```
Plivo WS frame (μ-law 8kHz, ~20ms chunks)
  → MediaBridge.push_plivo_audio()
    → audioop.ulaw2lin()     # μ-law → 16-bit PCM
    → audioop.ratecv()       # 8kHz → 16kHz upsample
    → on_audio_captured()    # hook → AIPipeline._on_audio_frame()
    → LiveKit AudioSource.capture_frame()

TTS path (reverse):
  synthesize_speech() yields PCM 16kHz chunks
    → audioop.ratecv()       # 16kHz → 8kHz
    → audioop.lin2ulaw()     # PCM → μ-law
    → MediaBridge._plivo_send_queue
    → plivo_stream._send_to_plivo() → WebSocket.send_bytes()
```

Python 3.13 note: `audioop` was removed from stdlib. The code uses:
```python
try:
    import audioop
except ModuleNotFoundError:
    import audioop_lts as audioop  # backport package
```

### AI State Machine

```
IDLE ──start()──► LISTENING ──transcript──► PROCESSING ──respond()──► SPEAKING
                      ▲                          │                        │
                      │                          │ (timeout/interrupt)    │ VAD
                      └──────────────────────────┴──── INTERRUPTED ◄─────┘
                                                                │
                                                           LISTENING
```

Timeouts: PROCESSING and SPEAKING have a 10-second watchdog. If stuck, `_on_state_timeout` forces recovery to LISTENING (or IDLE).

### Sentence Buffering (LLM → TTS)

LLM tokens are buffered until a sentence boundary:
- Emit on `.`, `?`, `!`
- Emit on `,` **after 8+ words** (avoids splitting short clauses)

This keeps TTS latency low — first audio starts as soon as the first sentence is complete, without waiting for the full LLM response.

### Call State Machine (CallControl)

```
INITIATED → CONNECTED → BRIDGED → AI_ACTIVE → HUMAN_HANDOFF → ENDED
                                        └──► BRIDGED (stop_ai)
```

All transitions are idempotent. Every state mutation goes through `call_control.py` — no router writes to Redis or Postgres directly.

Redis is the source of truth for live calls (hot path). Postgres is the authoritative record after call ends.

### Redis Pub/Sub Event Bus

Channel pattern: `call_events:{call_id}`

```python
# Publish (any instance)
await publish_event(call_id, EventType.STATE_CHANGE, {"status": "ai_active"})

# Subscribe (instance holding the WS connection)
async for event in subscribe_events(call_id):
    if event["type"] == EventType.AI_STOP:
        await pipeline.stop()
```

This enables horizontal scaling — state changes on instance A reach instance B via Redis.

### Interrupt Detection

```
Caller speaks while AI is speaking:

_on_audio_frame() accumulates 30ms PCM chunks → SileroVAD.process_chunk()
  → confidence > 0.5 for 2 consecutive frames (~60ms)
  → _handle_interrupt()
    → cancel _current_llm_task
    → bridge.clear_audio_queue()     # flush buffered TTS
    → state: SPEAKING → INTERRUPTED → LISTENING
```

Total interrupt latency target: <200ms. Typical: ~100ms.

### Tenant Isolation (Phase 7)

Every API request (except Plivo webhooks and `/health`) requires `X-Tenant-ID` header. The `TenantMiddleware` attaches `request.state.tenant_id` for downstream handlers.

Per-tenant AI config (`system_prompt`, `voice`, `llm_model`, `max_tokens`) is loaded from:
1. Redis cache (`tenant_config:{tenant_id}`, 5-minute TTL)
2. Postgres `tenant_ai_config` table
3. Global defaults from `config.py`

---

## Adding a New Phase / Feature

1. **Write tests first** — create `tests/gateway/test_your_feature.py`, run to confirm they fail.
2. **Implement** — add to `services/gateway/`.
3. **Register** — if adding a router, add to `main.py`.
4. **Run full suite** — `venv/Scripts/pytest tests/gateway/ -q` — all 114+ must pass.
5. **Code review** — check for: no direct Redis/DB writes outside `call_control.py`, no auth bypasses, proper async patterns.

---

## Known Limitations

| Limitation | Notes |
|-----------|-------|
| Redis keys not tenant-scoped | Keys are `call:{call_id}` not `call:{tenant_id}:{call_id}`. Full key migration is a planned Phase 8+ item. |
| `active_calls_gauge` uses `tenant_id="unknown"` | AIPipeline doesn't receive tenant_id. Pass it in from the ai_control router in a future PR. |
| `reattach_ai` on agent leave not implemented | The `POST /agents/{id}/leave/{call_id}` endpoint accepts `reattach_ai` but ignores it. |
| Silero VAD loads PyTorch | First cold start downloads ~100MB model. Pre-bake in Dockerfile for production. |
| No React frontend | Agent UI (Phase 5 spec) is backend-only. Token is returned; React app is a separate deliverable. |
| `--reload` in Docker Compose | Suitable for dev only. Remove for production deployment. |
