# Angel Tel POC — AI Call Center Platform Design

**Date:** 2026-04-06
**Project:** `angel-tel-poc`
**Status:** Approved

---

## Context

Building a production-grade, multi-tenant, real-time AI call center platform from scratch. The system must handle inbound PSTN calls via Plivo, bridge audio into LiveKit Cloud rooms (without SIP ingress), run a real-time AI voice loop, support human agent handoff, supervisor monitoring, and eventually multi-tenant isolation and horizontal scaling.

The design is phased — each phase is independently functional and testable before the next begins.

---

## Stack

| Component | Technology |
|-----------|-----------|
| Telephony | Plivo (inbound PSTN) |
| Media room | LiveKit Cloud (no SIP ingress) |
| Media bridge | Plivo WebSocket → FastAPI → LiveKit Python SDK |
| Backend | FastAPI (async Python) |
| STT | Deepgram (streaming WebSocket) |
| LLM | Groq API — `meta-llama/llama-4-scout-17b-16e-instruct` |
| TTS | Deepgram Aura (streaming) |
| DB | PostgreSQL |
| Cache / Event bus | Redis |
| Frontend | React + `@livekit/components-react` |
| Deployment (dev) | Docker Compose + ngrok |

---

## Project Structure

```
angel-tel-poc/
├── docker-compose.yml
├── .env.example
├── services/
│   ├── gateway/                    # Plivo webhooks + WS media bridge
│   │   ├── main.py
│   │   ├── routers/
│   │   │   ├── plivo_webhook.py    # POST /plivo/answer, /plivo/event
│   │   │   ├── plivo_stream.py     # WS /plivo/stream/{call_id}
│   │   │   └── call_control.py     # Call lifecycle APIs
│   │   ├── bridge/
│   │   │   └── media_bridge.py     # Plivo WS ↔ LiveKit audio relay
│   │   ├── models/
│   │   │   └── call.py             # SQLAlchemy models
│   │   └── config.py
│   └── ai/                         # STT → LLM → TTS pipeline
│       ├── pipeline.py
│       ├── stt/
│       │   └── deepgram.py
│       ├── llm/
│       │   └── groq.py
│       ├── tts/
│       │   └── deepgram_aura.py
│       ├── vad/
│       │   └── silero_vad.py
│       └── state.py
├── frontend/                        # React agent/supervisor UI
│   └── src/
├── infra/
│   ├── postgres/
│   │   └── init.sql
│   └── redis/
└── docs/
    └── superpowers/specs/
```

---

## Data Models

### `calls` table (PostgreSQL)

```sql
CREATE TABLE calls (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  call_id      TEXT UNIQUE NOT NULL,       -- Plivo call UUID
  tenant_id    UUID NOT NULL,
  phone_from   TEXT NOT NULL,
  phone_to     TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'initiated',
    -- initiated | ringing | connected | bridged | ai_active
    -- human_handoff | ended
  livekit_room TEXT,
  agent_id     UUID,
  created_at   TIMESTAMPTZ DEFAULT now(),
  updated_at   TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON calls (tenant_id);
CREATE INDEX ON calls (status);
```

### `tenants` table

```sql
CREATE TABLE tenants (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name         TEXT NOT NULL,
  created_at   TIMESTAMPTZ DEFAULT now()
);
```

### `phone_numbers` table

```sql
CREATE TABLE phone_numbers (
  number       TEXT PRIMARY KEY,
  tenant_id    UUID NOT NULL REFERENCES tenants(id)
);
```

### `tenant_ai_config` table

```sql
CREATE TABLE tenant_ai_config (
  tenant_id    UUID PRIMARY KEY REFERENCES tenants(id),
  system_prompt TEXT NOT NULL,
  voice        TEXT DEFAULT 'aura-asteria-en',
  llm_model    TEXT DEFAULT 'meta-llama/llama-4-scout-17b-16e-instruct',
  max_tokens   INTEGER DEFAULT 256
);
```

### `agents` table

```sql
CREATE TABLE agents (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id    UUID NOT NULL REFERENCES tenants(id),
  name         TEXT NOT NULL,
  email        TEXT UNIQUE NOT NULL,
  created_at   TIMESTAMPTZ DEFAULT now()
);
```

### Redis key schema

```
call:{call_id}              → JSON { state, tenant_id, room_name, ai_active, agent_id, updated_at }
                              Note: Phase 7 upgrades key to call:{tenant_id}:{call_id} for isolation
tenant:{tenant_id}          → JSON { config snapshot }
```

---

## Phase 1 — Call Connectivity

### Goal
PSTN call lands → LiveKit room created → audio flows through FastAPI bridge.

### Event Flow

```
1. Caller dials Plivo number
2. Plivo → POST /plivo/answer
   ├── Lookup tenant_id from phone_to
   ├── Create LiveKit room: {tenant_id}:{call_id}
   ├── Save call record to Postgres + Redis
   └── Return <Response><Stream url="wss://{host}/plivo/stream/{call_id}"/></Response>

3. Plivo → WS /plivo/stream/{call_id}
   └── MediaBridge opens:
       ├── Receives μ-law 8kHz audio from Plivo
       ├── Transcodes → PCM 16kHz
       ├── Publishes to LiveKit room as bot participant
       ├── Subscribes to LiveKit room audio (for TTS playback in Phase 2)
       └── Transcodes PCM → μ-law → sends back to Plivo WS

4. Plivo → POST /plivo/event
   └── On hangup/completed → update call status to 'ended' in DB + Redis
```

### APIs

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/plivo/answer` | Answer webhook — returns Stream XML |
| POST | `/plivo/event` | Event webhook — handles hangup |
| WS | `/plivo/stream/{call_id}` | Bidirectional audio relay |
| GET | `/calls/{call_id}` | Call state inspection |
| GET | `/health` | Health check |

### Failure Handling

| Failure | Response |
|---------|----------|
| LiveKit room creation fails | Return error XML; Plivo plays system message |
| Plivo WS drops | Mark call `ended` in DB/Redis |
| LiveKit WS drops | Retry once (500ms backoff); then end call |
| DB unavailable | Redis-only for active call; async retry to DB |

### Success Criteria
- Dial number → LiveKit dashboard shows room with 1 bot participant
- Audio track visible in LiveKit room debug view

---

## Phase 2 — AI Voice Loop

### Goal
AI responds to caller in real-time with <1.5s first response latency.

### Pipeline

```
LiveKit audio (PCM 16kHz)
  → Deepgram STT (streaming WS) — partial transcripts discarded, final emitted
  → Groq LLM (streaming) — sentence-buffered output
  → Deepgram Aura TTS (streaming) — audio chunks per sentence
  → LiveKit publish → Plivo WS → caller
```

### Sentence Buffering
Buffer LLM tokens until sentence boundary (`.`, `?`, `!`, or `,` after 8+ words). Send each sentence chunk to TTS immediately. This keeps pipeline flowing without waiting for full LLM response.

### Latency Budget

| Step | Target |
|------|--------|
| STT final transcript | ~300ms |
| LLM first sentence | ~400ms |
| TTS first audio chunk | ~200ms |
| Audio delivery | ~100ms |
| **Total** | **~1000ms** |

### AI State Machine (Phase 2)

```
IDLE → LISTENING → PROCESSING → SPEAKING → LISTENING (loop)
```

### APIs (additions)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/calls/{call_id}/ai/start` | Attach AI pipeline to call |
| POST | `/calls/{call_id}/ai/stop` | Detach AI pipeline |
| GET | `/calls/{call_id}/transcript` | SSE stream of live transcript |

### Failure Handling

| Failure | Response |
|---------|----------|
| Deepgram STT drops | Reconnect with backoff; AI says "one moment please" |
| Groq API error/timeout | Fallback: "I'm having trouble, please hold" |
| TTS failure | Retry once; send silence + log if fails |
| Latency >1.5s | Log violation; future: reduce prompt length |

---

## Phase 3 — Interrupt Handling

### Goal
AI stops speaking immediately (<200ms) when caller interrupts.

### VAD
**Silero VAD** — runs as parallel async task during SPEAKING state.
- 30ms sliding window audio chunks
- Speech onset: confidence >0.5 for 2 consecutive frames (~60ms detection)

### Interrupt Flow

```
VAD detects speech while state = SPEAKING
  → Emit INTERRUPT signal
  → Cancel TTS audio stream
  → Cancel Groq LLM stream
  → Flush queued audio buffer
  → State → INTERRUPTED → LISTENING
```

### Interrupt Latency Budget

| Step | Time |
|------|------|
| VAD onset detection | ~60ms |
| Signal propagation | ~10ms |
| TTS stream cancel | ~20ms |
| Buffer flush | ~10ms |
| **Total** | **~100ms** ✓ |

### Full State Machine (Phase 3)

```
IDLE
  → LISTENING   (STT active)
  → PROCESSING  (LLM generating)
  → SPEAKING    (TTS playing)
  → INTERRUPTED (VAD triggered → cancel → flush)
  → LISTENING   (loop)
```

State timeouts: PROCESSING/SPEAKING auto-expire after 10s to prevent stuck states.

### Failure Handling

| Failure | Response |
|---------|----------|
| VAD false positive | Debounce: require 2 consecutive positive frames |
| VAD misses interrupt | Caller silence >3s after AI starts → resume anyway |
| Cancel signal lost | State timeout: 10s max in PROCESSING/SPEAKING |

---

## Phase 4 — Call Control Service

### Design Principle
No component mutates call state directly. All transitions go through Call Control. Prevents split-brain and duplicate states.

### Call State Machine

```
INITIATED → RINGING → CONNECTED → BRIDGED → AI_ACTIVE
                                                 │
                                           HUMAN_HANDOFF
                                                 │
                                              ENDED
```

### APIs

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/calls/initiate` | Create record, provision LiveKit room |
| POST | `/calls/{call_id}/connect` | Mark connected (from answer webhook) |
| POST | `/calls/{call_id}/bridge` | Mark WS bridge established |
| POST | `/calls/{call_id}/start-ai` | Attach AI pipeline |
| POST | `/calls/{call_id}/stop-ai` | Detach AI pipeline |
| POST | `/calls/{call_id}/transfer` | Transfer to human agent |
| POST | `/calls/{call_id}/end` | Terminate call (idempotent) |
| GET | `/calls/{call_id}/state` | Current state snapshot |

All mutations are idempotent — repeated calls with same transition are no-ops.

### State Storage Strategy
- **Redis:** Source of truth for live calls (fast, <1ms lookup)
- **Postgres:** Authoritative record after call ends (async write-behind from Redis)

---

## Phase 5 — Human Agent Integration

### Agent Join Flow

```
1. Handoff triggered (by AI or supervisor)
2. POST /calls/{call_id}/transfer
3. Call Control: state → HUMAN_HANDOFF, AI pipeline detached
4. POST /agents/{agent_id}/join/{call_id}
5. Server generates LiveKit token (agent role, room scoped)
6. Agent UI receives token → joins LiveKit room via @livekit/components-react
7. Caller speaks directly to agent
```

### APIs

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/agents/{agent_id}/join/{call_id}` | Generate scoped LiveKit token |
| POST | `/agents/{agent_id}/leave/{call_id}` | Agent leaves; optionally re-attach AI |

### Agent UI (React)
- Active calls list (polls `/calls?status=active&tenant_id=X`)
- Join button → fetch token → open LiveKit room
- Mute/unmute self
- Hangup → `POST /calls/{call_id}/end`

---

## Phase 6 — Supervisor Features

### Role-Based Audio Routing

| Role | Hears caller | Hears agent | Caller hears | Agent hears |
|------|-------------|-------------|--------------|-------------|
| Caller | — | yes | — | yes |
| Agent | yes | — | yes | — |
| Supervisor listen | yes | yes | no | no |
| Supervisor whisper | yes | yes | no | yes only |
| Supervisor takeover | yes | yes | yes | yes |

Implemented via LiveKit `updateParticipantPermissions` server-side API on mode change.

### APIs

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/supervisor/listen/{call_id}` | Join as silent observer |
| POST | `/supervisor/whisper/{call_id}` | Upgrade to whisper mode |
| POST | `/supervisor/takeover/{call_id}` | Barge in (caller hears supervisor) |
| POST | `/supervisor/release/{call_id}` | Return to listen mode |

---

## Phase 7 — Multi-Tenant Architecture

- `tenant_id` on every DB row, every Redis key (`call:{tenant_id}:{call_id}`), every LiveKit room (`{tenant_id}:{call_id}`)
- `phone_numbers` table maps inbound number → tenant
- `tenant_ai_config` table: per-tenant system prompt, voice, LLM params
- All APIs require `X-Tenant-ID` header — middleware validates and rejects mismatches
- LiveKit tokens scoped to tenant room prefix only
- Zero cross-tenant data access enforced at query layer (always `WHERE tenant_id = ?`)

---

## Phase 8 — Scalability

- Gateway is stateless: WS session state lives in-process, call metadata in Redis
- Horizontal scale with sticky sessions on load balancer (required for WS)
- Redis Pub/Sub for cross-instance events (interrupt signals, state changes)
- Groq API is cloud-scaled — no GPU management
- Future: vLLM on GPU if switching off Groq

---

## Phase 9 — Observability

### Structured Logging
Every log line includes: `call_id`, `tenant_id`, `service`, `event`, `latency_ms`

### Prometheus Metrics
- `call_duration_seconds`
- `stt_latency_ms`
- `llm_first_token_latency_ms`
- `tts_first_chunk_latency_ms`
- `interrupt_count_total`
- `active_calls_gauge`

### Graceful Degradation
- STT fails → AI says hold message, retry
- LLM fails → transfer to human
- TTS fails → retry once, then silence + alert

---

## Verification Plan

### Phase 1
1. `docker-compose up`
2. `ngrok http 8000` → copy public URL → set as Plivo answer webhook
3. Dial the Plivo number from a phone
4. Verify: LiveKit Cloud dashboard shows room `{tenant_id}:{call_id}` with 1 bot participant
5. Verify: audio track active in room debug view

### Phase 2
1. Start AI pipeline after Phase 1 connection
2. Speak into phone → verify transcript appears at `/calls/{call_id}/transcript` SSE
3. Measure time from speech end to first TTS audio received → must be <1.5s
4. Hold a 3-turn conversation

### Phase 3
1. Let AI start speaking
2. Interrupt mid-sentence
3. Verify: AI stops within 200ms (subjectively instant)
4. Verify: AI resumes listening and responds to interruption

### Phase 4
1. Call all state transition endpoints in sequence
2. Verify: out-of-order transitions return 409 Conflict
3. Verify: double-`end` returns 200 (idempotent, no error)

### Phase 5
1. Trigger handoff via `/calls/{call_id}/transfer`
2. Agent joins via UI with generated token
3. Verify: caller hears agent, agent hears caller
4. Verify: AI is silent during handoff

### Phase 6
1. Supervisor joins in listen mode — caller and agent unaware
2. Supervisor upgrades to whisper — agent hears supervisor, caller does not
3. Supervisor takes over — caller hears supervisor

### Phase 7
1. Create two tenants with different phone numbers
2. Call each number simultaneously
3. Verify: rooms, transcripts, and configs are fully isolated

---

## Global Constraints (All Phases)

- All I/O is async/non-blocking
- Everything supports streaming (STT, LLM, TTS, audio relay)
- All mutations are idempotent
- Strict tenant isolation — enforced at DB query and token layer
- Target latency: <1.5s first AI response
- No over-engineering in early phases — add complexity only when the phase demands it
