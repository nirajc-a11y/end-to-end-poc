# API Reference — Angel Tel Gateway

Base URL: `http://localhost:8000` (dev) or your deployed URL.

**Auth:** All endpoints except Plivo webhooks, `/health`, `/metrics`, and `/plivo/*` require the `X-Tenant-ID` header.

```
X-Tenant-ID: 00000000-0000-0000-0000-000000000001
```

---

## Health & Metrics

### `GET /health`
Returns service health. No auth required.

**Response:**
```json
{ "status": "ok" }
```

### `GET /metrics`
Prometheus metrics in text format. No auth required.

---

## Plivo Webhooks (no auth — called by Plivo)

### `POST /plivo/answer`
Called by Plivo when a call is answered. Returns Stream XML.

**Form params:** `CallUUID`, `From`, `To`, `CallStatus`

**Response:** XML
```xml
<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Stream keepCallAlive="true" bidirectional="true">wss://host/plivo/stream/{call_id}</Stream>
</Response>
```

### `POST /plivo/event`
Called by Plivo on hangup/completion.

**Form params:** `CallUUID`, `CallStatus`

---

## WebSocket

### `WS /plivo/stream/{call_id}`
Bidirectional audio relay. Plivo connects here after `/plivo/answer`.

- Receives: μ-law 8kHz binary frames + JSON control messages
- Sends: μ-law 8kHz binary frames (TTS audio)

---

## Call Control

### `POST /calls/initiate`
Create a call record in INITIATED state.

**Body:**
```json
{
  "call_id": "string",
  "tenant_id": "uuid",
  "phone_from": "+1...",
  "phone_to": "+1...",
  "livekit_room": "tenant-id:call-id"
}
```

**Response:** Call object (see [Call Object](#call-object))

---

### `POST /calls/{call_id}/connect`
Mark call as CONNECTED. Idempotent.

### `POST /calls/{call_id}/bridge`
Mark call as BRIDGED (WS bridge established). Idempotent.

### `POST /calls/{call_id}/start-ai`
Mark call as AI_ACTIVE. Idempotent.

### `POST /calls/{call_id}/stop-ai`
Return call to BRIDGED after AI detached. Idempotent.

### `POST /calls/{call_id}/transfer`
Transfer to human agent → HUMAN_HANDOFF.

**Body:**
```json
{ "agent_id": "string" }
```

### `POST /calls/{call_id}/end`
End the call. Idempotent. Works from any state.

### `GET /calls/{call_id}/state`
Get current call state.

**Response:** Call object

---

## Call List

### `GET /calls`
List all calls from Redis.

**Query params:**
- `status` — filter by status: `initiated | connected | bridged | ai_active | human_handoff | ended`
- `tenant_id` — filter by tenant

**Response:**
```json
[
  {
    "call_id": "string",
    "tenant_id": "uuid",
    "phone_from": "+1...",
    "phone_to": "+1...",
    "status": "ai_active",
    "livekit_room": "tenant:call-id",
    "agent_id": null,
    "created_at": "2026-01-01T00:00:00+00:00",
    "updated_at": "2026-01-01T00:00:00+00:00"
  }
]
```

### `GET /calls/{call_id}`
Get raw Redis hash for a call (legacy — prefer `/calls/{call_id}/state`).

---

## AI Pipeline

### `POST /calls/{call_id}/ai/start`
Attach AI pipeline to a call. Requires active WebSocket bridge.

**Response:**
```json
{ "status": "started", "call_id": "string" }
```

### `POST /calls/{call_id}/ai/stop`
Detach AI pipeline.

### `GET /calls/{call_id}/transcript`
SSE stream of live transcript events.

**Event format:**
```
data: {"type": "transcript", "text": "Hello", "role": "user"}
data: {"type": "transcript", "text": "Hi there!", "role": "assistant"}
: keepalive
```

---

## Agent Integration

### `POST /agents/{agent_id}/join/{call_id}`
Generate a scoped LiveKit token for an agent. Stops AI pipeline and transitions call to HUMAN_HANDOFF.

**Response:**
```json
{
  "token": "eyJ...",
  "call_id": "string",
  "agent_id": "string",
  "room": "tenant:call-id",
  "livekit_url": "wss://your-project.livekit.cloud"
}
```

Use the token with `@livekit/components-react` to join the room.

### `POST /agents/{agent_id}/leave/{call_id}`
Agent leaves the call.

**Response:**
```json
{ "status": "left", "call_id": "string", "agent_id": "string" }
```

---

## Supervisor

All supervisor endpoints require `X-Tenant-ID` header.

**Request body for all:**
```json
{ "supervisor_id": "string" }
```

### `POST /supervisor/listen/{call_id}`
Join as silent observer. Returns LiveKit token.

**Response:**
```json
{
  "token": "eyJ...",
  "mode": "listen",
  "call_id": "string",
  "supervisor_id": "string",
  "room": "tenant:call-id",
  "livekit_url": "wss://..."
}
```

### `POST /supervisor/whisper/{call_id}`
Upgrade to whisper mode — agent hears supervisor, caller does not.

**Response:**
```json
{ "mode": "whisper", "call_id": "string", "supervisor_id": "string" }
```

### `POST /supervisor/takeover/{call_id}`
Barge in — all participants hear supervisor.

### `POST /supervisor/release/{call_id}`
Return to listen mode.

---

## Call Object

```json
{
  "call_id": "string",
  "tenant_id": "uuid",
  "phone_from": "+1...",
  "phone_to": "+1...",
  "status": "initiated | connected | bridged | ai_active | human_handoff | ended",
  "livekit_room": "string | null",
  "agent_id": "string | null",
  "created_at": "ISO8601",
  "updated_at": "ISO8601"
}
```

## Call State Machine

```
INITIATED → CONNECTED → BRIDGED → AI_ACTIVE → HUMAN_HANDOFF → ENDED
                                       └──► BRIDGED (stop-ai)
Any state → ENDED (idempotent)
```

## Error Responses

| Status | Meaning |
|--------|---------|
| 400 | Missing `X-Tenant-ID` header |
| 404 | Call / bridge / pipeline not found |
| 409 | Call has no LiveKit room |
| 500 | Internal error (e.g. pipeline start failed) |
