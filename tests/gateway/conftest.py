import sys
import os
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
