# End-to-End Testing Checklist — Angel Tel POC

## Prerequisites

Before starting, confirm you have:

- [ ] Docker Desktop running
- [ ] ngrok installed and authenticated
- [ ] Plivo account with an inbound number configured
- [ ] LiveKit Cloud project (URL, API key, API secret)
- [ ] Deepgram API key
- [ ] Groq API key
- [ ] `.env` file created from `.env.example` with all values filled in

---

## Step 0: Run the Automated Test Suite

All external dependencies are mocked — no Docker needed.

```bash
venv/Scripts/pytest tests/gateway/ -v
```

**Expected:** `114 passed, 1 warning`

If any test fails, stop here and fix before proceeding to manual tests.

```bash
# With coverage report
venv/Scripts/pytest tests/gateway/ --cov=services/gateway --cov-report=term-missing
```

---

## Step 1: Start Services

```bash
docker-compose up --build
```

Watch for these startup log lines (all three required):

```
gateway_1   | INFO:     Application startup complete.
postgres_1  | database system is ready to accept connections
redis_1     | Ready to accept connections
```

**Health check:**

```bash
curl http://localhost:8000/health
```

Expected: `{"status":"ok"}`

---

## Step 2: Expose with ngrok

```bash
ngrok http 8000
```

Copy the `https://` forwarding URL, e.g. `https://abc123.ngrok-free.app`.

Update `.env`:

```
PUBLIC_URL=https://abc123.ngrok-free.app
```

Restart gateway to pick up new `PUBLIC_URL`:

```bash
docker-compose restart gateway
```

Verify ngrok forwarding works:

```bash
curl https://abc123.ngrok-free.app/health
```

Expected: `{"status":"ok"}`

---

## Step 3: Configure Plivo Webhook

In [Plivo Console](https://console.plivo.com) → Phone Numbers → your number:

| Field | Value |
|-------|-------|
| Answer URL | `https://abc123.ngrok-free.app/plivo/answer` |
| Answer Method | HTTP POST |
| Event URL | `https://abc123.ngrok-free.app/plivo/event` |
| Event Method | HTTP POST |

Save.

---

## Phase 1 — Call Connectivity

**Test:** Place a real call to your Plivo number.

1. Dial your Plivo number from any phone.
2. Check LiveKit Cloud dashboard → Rooms. A room named `<tenant_id>:<call_uuid>` should appear with 1 participant (the bot).
3. Check gateway logs:
   ```
   INFO  Plivo answer: CallUUID=... From=... To=...
   INFO  Created LiveKit room: ...
   INFO  [<call_id>] MediaBridge connected
   ```
4. While call is active, check call state:
   ```bash
   curl -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
        http://localhost:8000/calls/<call_uuid>/state
   ```
   Expected: `"status": "bridged"`

5. Hang up. Check logs for `[<call_id>] MediaBridge disconnected`. Re-check state:
   ```bash
   curl -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
        http://localhost:8000/calls/<call_uuid>/state
   ```
   Expected: `"status": "ended"`

**Pass criteria:**
- [ ] LiveKit room appears during call
- [ ] Call status = `bridged` during call
- [ ] Call status = `ended` after hangup

---

## Phase 2 — AI Voice Loop

**Test:** Confirm STT → LLM → TTS round-trip.

1. Place a call.
2. Start the AI pipeline via API:
   ```bash
   curl -X POST \
        -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
        http://localhost:8000/calls/<call_uuid>/ai/start
   ```
   Expected: `{"status":"started","call_id":"..."}`

3. Speak a short phrase: *"Hello, can you hear me?"*

4. Watch gateway logs:
   ```
   INFO  [<call_id>] STT final: 'Hello, can you hear me?'
   INFO  [<call_id>] TTS: 'Hi there! ...'
   ```

5. Listen for AI voice response through your phone (TTS audio played back via Plivo).

6. Measure total latency from end of your speech to start of AI voice. Target: **<1.5s**.

7. Check call state:
   ```bash
   curl -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
        http://localhost:8000/calls/<call_uuid>/state
   ```
   Expected: `"status": "ai_active"`

**Pass criteria:**
- [ ] STT final transcript logged
- [ ] TTS audio heard on the call
- [ ] Latency < 1.5s (check log for `Latency XXXms > 1500ms budget` — silence = under budget)
- [ ] Status = `ai_active`

---

## Phase 3 — Interrupt Handling

**Test:** Speak while AI is talking to confirm barge-in.

1. While AI is mid-response (speaking), immediately speak: *"Wait, stop."*
2. Check logs:
   ```
   INFO  [<call_id>] VAD interrupt detected
   INFO  [<call_id>] Handling interrupt — cancelling LLM task
   INFO  [<call_id>] Interrupt handled — now LISTENING
   ```
3. AI audio should stop within ~200ms of your speech onset.
4. Speak again — AI should respond to your new input normally.

**Pass criteria:**
- [ ] `VAD interrupt detected` in logs
- [ ] AI audio stops promptly (<200ms)
- [ ] AI resumes listening and responds to next input

---

## Phase 4 — Call Control API

**Test:** Exercise all state transition endpoints manually.

```bash
BASE=http://localhost:8000
TID="X-Tenant-ID: 00000000-0000-0000-0000-000000000001"
CALL_ID=<your-call-uuid>

# Initiate a new call record (no actual call needed)
curl -s -X POST "$BASE/calls/initiate" \
     -H "$TID" -H "Content-Type: application/json" \
     -d '{"call_id":"test-001","tenant_id":"00000000-0000-0000-0000-000000000001","phone_from":"+10000000001","phone_to":"+10000000002","livekit_room":"00000000-0000-0000-0000-000000000001:test-001"}'
# Expected: status=initiated

curl -s -X POST "$BASE/calls/test-001/connect" -H "$TID"
# Expected: status=connected

curl -s -X POST "$BASE/calls/test-001/bridge"  -H "$TID"
# Expected: status=bridged

curl -s -X POST "$BASE/calls/test-001/start-ai" -H "$TID"
# Expected: status=ai_active

curl -s -X POST "$BASE/calls/test-001/stop-ai" -H "$TID"
# Expected: status=bridged

curl -s -X POST "$BASE/calls/test-001/end" -H "$TID"
# Expected: status=ended

# List calls
curl -s -H "$TID" "$BASE/calls"
# Expected: JSON array including test-001

# Filter by status
curl -s -H "$TID" "$BASE/calls?status=ended"
```

**Pass criteria:**
- [ ] All transitions return correct `status`
- [ ] Invalid transition (e.g. `connect` after `ended`) returns 409 or logs warning
- [ ] `GET /calls` returns list
- [ ] `GET /calls?status=ended` filters correctly

---

## Phase 5 — Human Agent Integration

**Test:** Agent join/leave endpoints return LiveKit tokens.

```bash
BASE=http://localhost:8000
TID="X-Tenant-ID: 00000000-0000-0000-0000-000000000001"

# With an active bridged call (CALL_ID):
curl -s -X POST "$BASE/agents/agent-001/join/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" \
     -d '{"supervisor_id":"agent-001"}'
```

Expected response:
```json
{
  "token": "eyJ...",
  "call_id": "...",
  "agent_id": "agent-001",
  "room": "tenant:call-id",
  "livekit_url": "wss://..."
}
```

Check logs:
```
INFO  [<call_id>] AI pipeline stopped
```

Check call state:
```bash
curl -s -H "$TID" "$BASE/calls/$CALL_ID/state"
# Expected: status=human_handoff
```

Agent leave:
```bash
curl -s -X POST "$BASE/agents/agent-001/leave/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" \
     -d '{"supervisor_id":"agent-001"}'
# Expected: {"status":"left","call_id":"...","agent_id":"agent-001"}
```

**Pass criteria:**
- [ ] `/join` returns valid LiveKit token
- [ ] AI pipeline stops on join
- [ ] Status transitions to `human_handoff`
- [ ] `/leave` returns `status=left`

---

## Phase 6 — Supervisor Features

**Test:** Supervisor listen/whisper/takeover/release flow.

```bash
BASE=http://localhost:8000
TID="X-Tenant-ID: 00000000-0000-0000-0000-000000000001"
BODY='{"supervisor_id":"sup-001"}'

# Listen (silent observer)
curl -s -X POST "$BASE/supervisor/listen/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" -d "$BODY"
# Expected: token + mode=listen

# Upgrade to whisper
curl -s -X POST "$BASE/supervisor/whisper/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" -d "$BODY"
# Expected: mode=whisper

# Barge in
curl -s -X POST "$BASE/supervisor/takeover/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" -d "$BODY"
# Expected: mode=takeover

# Return to listen
curl -s -X POST "$BASE/supervisor/release/$CALL_ID" \
     -H "$TID" -H "Content-Type: application/json" -d "$BODY"
# Expected: mode=listen
```

**Pass criteria:**
- [ ] `/listen` returns LiveKit token
- [ ] Each mode change succeeds
- [ ] No auth error on valid tenant ID

---

## Phase 7 — Multi-Tenant Middleware

**Test:** Requests without `X-Tenant-ID` are rejected.

```bash
# Should succeed (health — no auth required)
curl -s http://localhost:8000/health
# Expected: {"status":"ok"}

# Should fail (calls require header)
curl -s http://localhost:8000/calls
# Expected: 400 {"detail":"X-Tenant-ID header is required"}

# Should succeed (with header)
curl -s -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
     http://localhost:8000/calls
# Expected: JSON array (may be empty)

# Plivo webhooks should not require header
curl -s -X POST http://localhost:8000/plivo/event \
     -d "CallUUID=test-uuid&CallStatus=completed"
# Expected: 200 (or similar — not 400)
```

**Pass criteria:**
- [ ] Missing header → 400
- [ ] Valid header → 200
- [ ] `/health`, `/plivo/*` exempt from header requirement

---

## Phase 8 — Redis Pub/Sub Event Bus

**Test:** Events published during state changes.

1. Open a Redis CLI to monitor events:
   ```bash
   docker-compose exec redis redis-cli PSUBSCRIBE "call_events:*"
   ```

2. Trigger a state change:
   ```bash
   curl -X POST -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
        http://localhost:8000/calls/test-001/ai/start
   ```

3. Check Redis CLI for:
   ```
   pmessage
   call_events:*
   call_events:test-001
   {"type":"state_change","data":{"status":"ai_active"},"call_id":"test-001"}
   ```

**Pass criteria:**
- [ ] State change events published to `call_events:{call_id}`
- [ ] Event contains correct `type` and `data`

---

## Phase 9 — Observability

**Test:** Prometheus metrics endpoint and structured logs.

```bash
# Metrics endpoint (no auth required)
curl -s http://localhost:8000/metrics | head -40
```

Expected output includes:
```
# HELP angel_active_calls Number of calls with active AI pipeline
# TYPE angel_active_calls gauge
angel_active_calls{tenant_id="unknown"} 0.0
# HELP angel_llm_first_token_ms LLM time to first token (ms)
# TYPE angel_llm_first_token_ms histogram
```

**Structured logging check:**

```bash
docker-compose logs gateway 2>&1 | head -20
```

Expected: JSON lines, e.g.:
```json
{"timestamp":"2026-01-01T00:00:00Z","level":"INFO","logger":"...","message":"Application startup complete."}
```

**Pass criteria:**
- [ ] `/metrics` returns Prometheus text format
- [ ] `angel_active_calls` metric present
- [ ] Log lines are valid JSON

---

## SSE Transcript Stream

**Test:** Live transcript stream works during an active AI call.

```bash
# In one terminal — subscribe to transcript (replace with real call_id)
curl -s -N \
     -H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001" \
     http://localhost:8000/calls/<call_uuid>/transcript
```

While the AI is active, speak and listen for events like:
```
data: {"type": "transcript", "text": "Hello there", "role": "user"}
data: {"type": "transcript", "text": "Hi! How can I help you?", "role": "assistant"}
: keepalive
```

**Pass criteria:**
- [ ] SSE stream opens without error
- [ ] User transcript events arrive after speech
- [ ] Assistant transcript events arrive after AI response
- [ ] Keepalive pings arrive every 30s during silence

---

## Full Scenario: Automated Test Commands

Run the complete API flow with a real call (replace `<call_uuid>` with value from Plivo):

```bash
#!/usr/bin/env bash
set -e
BASE=http://localhost:8000
TID="X-Tenant-ID: 00000000-0000-0000-0000-000000000001"
CID=<call_uuid>  # from Plivo webhook logs

echo "=== Health ==="
curl -sf "$BASE/health"

echo "=== List calls ==="
curl -sf -H "$TID" "$BASE/calls"

echo "=== Start AI ==="
curl -sf -X POST -H "$TID" "$BASE/calls/$CID/ai/start"

echo "=== Call state (expect ai_active) ==="
curl -sf -H "$TID" "$BASE/calls/$CID/state"

echo "=== Stop AI ==="
curl -sf -X POST -H "$TID" "$BASE/calls/$CID/ai/stop"

echo "=== Call state (expect bridged) ==="
curl -sf -H "$TID" "$BASE/calls/$CID/state"

echo "=== Agent join ==="
curl -sf -X POST -H "$TID" -H "Content-Type: application/json" \
     -d '{"supervisor_id":"agent-test"}' \
     "$BASE/agents/agent-test/join/$CID"

echo "=== Call state (expect human_handoff) ==="
curl -sf -H "$TID" "$BASE/calls/$CID/state"

echo "=== All passed ==="
```

---

## Common Failure Modes

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| `404 No active call bridge found` on `/ai/start` | WebSocket bridge not established | Ensure Plivo WS is connected; check `/plivo/stream/{id}` logs |
| LiveKit room not appearing | Wrong `PUBLIC_URL` or ngrok not running | Restart ngrok, update `.env`, `docker-compose restart gateway` |
| TTS audio not heard | Deepgram Aura rate-limit or wrong API key | Check `DEEPGRAM_API_KEY` in `.env` |
| STT not producing transcripts | Deepgram STT connection failure | Check logs for `Deepgram connection failed`; verify key and network |
| `400 X-Tenant-ID header is required` | Forgot to include header | Add `-H "X-Tenant-ID: 00000000-0000-0000-0000-000000000001"` |
| Silero VAD slow cold start | Downloading ONNX model on first run | Wait ~30s; subsequent starts use cached model |
| `asyncpg` connection errors | Postgres not ready | Wait for `database system is ready to accept connections` before testing |
| Interrupt not detected | VAD threshold / frame size mismatch | Check `VAD_FRAME_BYTES=960` and `ONSET_FRAMES_REQUIRED=2` in `pipeline.py` |

---

## Checklist Summary

| Phase | Feature | Automated Tests | Manual Validated |
|-------|---------|----------------|-----------------|
| 1 | Call Connectivity | ✅ | [ ] |
| 2 | AI Voice Loop | ✅ | [ ] |
| 3 | Interrupt Handling | ✅ | [ ] |
| 4 | Call Control API | ✅ | [ ] |
| 5 | Agent Integration | ✅ | [ ] |
| 6 | Supervisor Features | ✅ | [ ] |
| 7 | Multi-Tenant Middleware | ✅ | [ ] |
| 8 | Redis Pub/Sub Events | ✅ | [ ] |
| 9 | Observability | ✅ | [ ] |
