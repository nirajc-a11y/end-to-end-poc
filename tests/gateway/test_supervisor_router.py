import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch


def _make_call(call_id, status="bridged", livekit_room="room-1"):
    from models.call import Call, CallStatus
    return Call(
        call_id=call_id, tenant_id="t-1",
        phone_from="+1111", phone_to="+2222",
        status=CallStatus(status), livekit_room=livekit_room,
    )


@pytest.fixture
def client():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=_make_call("c-1"))

    mock_redis = AsyncMock()
    mock_redis.hset = AsyncMock()
    mock_redis.hgetall = AsyncMock(return_value={
        "supervisor_id": "sup-1",
        "mode": "listen",
        "room_name": "room-1",
    })

    with patch("routers.supervisor.call_control", mock_cc), \
         patch("routers.supervisor.get_redis", return_value=mock_redis), \
         patch("routers.supervisor._generate_supervisor_token", return_value="sup-token"), \
         patch("routers.supervisor._update_participant_permissions", new_callable=AsyncMock):
        from routers.supervisor import router
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app)


def test_supervisor_listen_returns_token(client):
    resp = client.post("/supervisor/listen/c-1", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["token"] == "sup-token"
    assert data["mode"] == "listen"
    assert data["call_id"] == "c-1"
    assert "livekit_url" in data


def test_supervisor_listen_404_when_call_not_found():
    mock_cc = MagicMock()
    mock_cc.get_call = AsyncMock(return_value=None)
    with patch("routers.supervisor.call_control", mock_cc), \
         patch("routers.supervisor.get_redis", return_value=AsyncMock()):
        from routers.supervisor import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.post("/supervisor/listen/missing", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 404


def test_supervisor_whisper_returns_ok(client):
    resp = client.post("/supervisor/whisper/c-1", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 200
    assert resp.json()["mode"] == "whisper"


def test_supervisor_takeover_returns_ok(client):
    resp = client.post("/supervisor/takeover/c-1", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 200
    assert resp.json()["mode"] == "takeover"


def test_supervisor_release_returns_ok(client):
    resp = client.post("/supervisor/release/c-1", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 200
    assert resp.json()["mode"] == "listen"


def test_supervisor_mode_stored_in_redis(client):
    from routers.supervisor import get_redis
    resp = client.post("/supervisor/listen/c-1", json={"supervisor_id": "sup-1"})
    assert resp.status_code == 200
    redis = get_redis()
    redis.hset.assert_called()
