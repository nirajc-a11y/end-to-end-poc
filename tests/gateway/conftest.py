import sys
import os

# Set dummy env vars before any gateway module is imported (config.py instantiates
# Settings() at module level and requires these fields to be present).
_dummy_env = {
    "PLIVO_AUTH_ID": "test-auth-id",
    "PLIVO_AUTH_TOKEN": "test-auth-token",
    "LIVEKIT_URL": "wss://livekit.test",
    "LIVEKIT_API_KEY": "test-lk-key",
    "LIVEKIT_API_SECRET": "test-lk-secret",
    "DATABASE_URL": "postgresql://test:test@localhost/test",
    "REDIS_URL": "redis://localhost:6379/0",
    "PUBLIC_URL": "https://test.example.com",
    "DEEPGRAM_API_KEY": "test-deepgram-key",
    "GROQ_API_KEY": "test-groq-key",
}
for _k, _v in _dummy_env.items():
    os.environ.setdefault(_k, _v)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
sys.path.insert(0, os.path.dirname(__file__))

import pytest


@pytest.fixture
def sample_call_data():
    return {
        "call_id": "test-call-123",
        "tenant_id": "00000000-0000-0000-0000-000000000001",
        "phone_from": "+19999999999",
        "phone_to": "+10000000000",
        "status": "initiated",
        "livekit_room": None,
        "agent_id": None,
    }
