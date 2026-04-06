import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import FastAPI


def make_mock_cc():
    from models.call import Call, CallStatus

    def _make_call(call_id, status):
        return Call(
            call_id=call_id,
            tenant_id="t-1",
            phone_from="+1111",
            phone_to="+2222",
            status=CallStatus(status),
            livekit_room="room-1",
        )

    cc = MagicMock()
    cc.initiate = AsyncMock(return_value=_make_call("c-1", "initiated"))
    cc.connect = AsyncMock(return_value=_make_call("c-1", "connected"))
    cc.bridge = AsyncMock(return_value=_make_call("c-1", "bridged"))
    cc.start_ai = AsyncMock(return_value=_make_call("c-1", "ai_active"))
    cc.stop_ai = AsyncMock(return_value=_make_call("c-1", "bridged"))
    cc.transfer = AsyncMock(return_value=_make_call("c-1", "human_handoff"))
    cc.end = AsyncMock(return_value=_make_call("c-1", "ended"))
    cc.get_call = AsyncMock(return_value=_make_call("c-1", "bridged"))
    return cc


@pytest.fixture
def client():
    mock_cc = make_mock_cc()
    with patch("routers.call_control.call_control", mock_cc):
        from routers.call_control import router
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app)


def test_initiate_call(client):
    resp = client.post("/calls/initiate", json={
        "call_id": "c-1",
        "tenant_id": "t-1",
        "phone_from": "+1111",
        "phone_to": "+2222",
        "livekit_room": "room-1",
    })
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
    assert resp.json()["status"] == "initiated"


def test_connect_call(client):
    resp = client.post("/calls/c-1/connect")
    assert resp.status_code == 200
    assert resp.json()["status"] == "connected"


def test_bridge_call(client):
    resp = client.post("/calls/c-1/bridge")
    assert resp.status_code == 200
    assert resp.json()["status"] == "bridged"


def test_start_ai(client):
    resp = client.post("/calls/c-1/start-ai")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ai_active"


def test_stop_ai(client):
    resp = client.post("/calls/c-1/stop-ai")
    assert resp.status_code == 200
    assert resp.json()["status"] == "bridged"


def test_transfer_call(client):
    resp = client.post("/calls/c-1/transfer", json={"agent_id": "agent-1"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "human_handoff"


def test_end_call(client):
    resp = client.post("/calls/c-1/end")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ended"


def test_get_call_state(client):
    resp = client.get("/calls/c-1/state")
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
    assert resp.json()["status"] == "bridged"


def test_get_call_state_404_when_not_found(client):
    from unittest.mock import patch, AsyncMock
    with patch("routers.call_control.call_control") as mock:
        mock.get_call = AsyncMock(return_value=None)
        from routers.call_control import router
        app = FastAPI()
        app.include_router(router)
        from fastapi.testclient import TestClient
        c = TestClient(app)
        resp = c.get("/calls/missing/state")
    assert resp.status_code == 404
