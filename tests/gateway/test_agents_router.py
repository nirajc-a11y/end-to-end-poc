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
    assert "livekit_url" in data


def test_agent_join_stops_active_ai_pipeline():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=_make_call("c-1", "ai_active"))
    mock_cc.transfer = AsyncMock(return_value=_make_call("c-1", "human_handoff", agent_id="agent-1"))

    mock_detach = AsyncMock()

    with patch("routers.agents.call_control", mock_cc), \
         patch("routers.agents._generate_livekit_token", return_value="tok"), \
         patch("routers.ai_control.detach_pipeline", mock_detach):
        from routers.agents import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.post("/agents/agent-1/join/c-1")

    assert resp.status_code == 200
    mock_detach.assert_called_once_with("c-1")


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
