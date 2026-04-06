# Angel Tel POC — AI Call Center Platform

A production-grade, multi-tenant, real-time AI call center built with Plivo (PSTN), LiveKit Cloud (media rooms), FastAPI, Deepgram (STT + TTS), and Groq LLM.

## Architecture

```
Caller (PSTN)
    │
    ▼
Plivo ──POST /plivo/answer──► FastAPI Gateway
         ◄── Stream XML ──────────────────────┘
    │
    ▼  WebSocket audio stream
FastAPI MediaBridge
    ├── μ-law 8kHz → PCM 16kHz transcode
    ├── Publishes to LiveKit Cloud (bot participant)
    └── Feeds AI Pipeline ──► Deepgram STT
                                   │
                              Groq LLM (Llama 4)
                                   │
                           Deepgram Aura TTS
                                   │
                           PCM → μ-law → Plivo WS → Caller
```

## Stack

| Component | Technology |
|-----------|-----------|
| Telephony | Plivo (inbound PSTN) |
| Media room | LiveKit Cloud (no SIP ingress) |
| Backend | FastAPI + Python 3.12 |
| STT | Deepgram nova-2 (streaming WebSocket) |
| LLM | Groq API — `meta-llama/llama-4-scout-17b-16e-instruct` |
| TTS | Deepgram Aura (streaming, 24kHz→16kHz) |
| VAD | Silero VAD (ONNX, interrupt detection <200ms) |
| Database | PostgreSQL 16 |
| Cache / Events | Redis 7 (state + Pub/Sub) |
| Deployment | Docker Compose + ngrok |

## Phases Implemented

| Phase | Feature | Status |
|-------|---------|--------|
| 1 | Call Connectivity — Plivo → LiveKit audio bridge | ✅ |
| 2 | AI Voice Loop — STT → LLM → TTS (<1.5s latency) | ✅ |
| 3 | Interrupt Handling — Silero VAD, <200ms | ✅ |
| 4 | Call Control Service — centralized state machine | ✅ |
| 5 | Human Agent Integration — LiveKit token, join/leave | ✅ |
| 6 | Supervisor Features — listen/whisper/takeover | ✅ |
| 7 | Multi-Tenant Architecture — X-Tenant-ID middleware | ✅ |
| 8 | Scalability — Redis Pub/Sub event bus | ✅ |
| 9 | Observability — Prometheus metrics, structured logging | ✅ |

**114 tests passing.**

---

## Quick Start

### Prerequisites

- Docker + Docker Compose
- [ngrok](https://ngrok.com/) (for Plivo webhook)
- Plivo account with an inbound number
- LiveKit Cloud project
- Deepgram API key
- Groq API key

### 1. Clone and configure

```bash
git clone <repo>
cd angel-tel-poc
cp .env.example .env
```

Edit `.env` — fill in all values (see [Configuration](#configuration)).

### 2. Update your Plivo number in the DB seed

In `infra/postgres/init.sql`, replace `+10000000000` with your actual Plivo number:

```sql
INSERT INTO phone_numbers (number, tenant_id) VALUES
  ('+1YOUR_PLIVO_NUMBER', '00000000-0000-0000-0000-000000000001')
ON CONFLICT DO NOTHING;
```

### 3. Start services

```bash
docker-compose up --build
```

Services: postgres on `:5432`, redis on `:6379`, gateway on `:8000`.

### 4. Expose with ngrok

```bash
ngrok http 8000
```

Copy the `https://` URL — e.g. `https://abc123.ngrok-free.app`.

Update `.env`:
```
PUBLIC_URL=https://abc123.ngrok-free.app
```

Restart gateway:
```bash
docker-compose restart gateway
```

### 5. Configure Plivo webhook

In your Plivo console → Phone Numbers → your number:
- **Answer URL:** `https://abc123.ngrok-free.app/plivo/answer` (HTTP POST)
- **Event URL:** `https://abc123.ngrok-free.app/plivo/event` (HTTP POST)

### 6. Make a test call

Dial your Plivo number. The gateway will:
1. Create a LiveKit room
2. Open a WebSocket audio bridge
3. Start the AI pipeline automatically

Check the LiveKit Cloud dashboard — you should see a room with a bot participant.

---

## Configuration

All config is via environment variables (or `.env` file):

| Variable | Required | Description |
|----------|----------|-------------|
| `PLIVO_AUTH_ID` | Yes | Plivo Auth ID |
| `PLIVO_AUTH_TOKEN` | Yes | Plivo Auth Token |
| `LIVEKIT_URL` | Yes | `wss://your-project.livekit.cloud` |
| `LIVEKIT_API_KEY` | Yes | LiveKit API key |
| `LIVEKIT_API_SECRET` | Yes | LiveKit API secret |
| `DATABASE_URL` | Yes | `postgresql://angel:angel@postgres:5432/angeltel` |
| `REDIS_URL` | Yes | `redis://redis:6379/0` |
| `DEEPGRAM_API_KEY` | Yes | Deepgram API key |
| `GROQ_API_KEY` | Yes | Groq API key |
| `PUBLIC_URL` | Yes | Your ngrok URL (for Plivo Stream XML) |
| `AI_SYSTEM_PROMPT` | No | Default AI system prompt |
| `GROQ_MODEL` | No | LLM model (default: `meta-llama/llama-4-scout-17b-16e-instruct`) |
| `GROQ_MAX_TOKENS` | No | Max LLM tokens (default: 256) |

---

## API Reference

See [docs/api-reference.md](docs/api-reference.md) for full endpoint documentation.

## Developer Guide

See [docs/developer-guide.md](docs/developer-guide.md) for architecture deep-dives, local dev setup, and testing instructions.

## Testing Checklist

See [docs/testing-checklist.md](docs/testing-checklist.md) for the end-to-end validation checklist.
