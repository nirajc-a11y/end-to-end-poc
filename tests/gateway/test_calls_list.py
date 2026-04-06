import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture
def client():
    mock_redis = AsyncMock()
    mock_redis.keys = AsyncMock(return_value=[b"call:c-1", b"call:c-2"])
    mock_redis.hgetall = AsyncMock(side_effect=[
        {
            "call_id": "c-1", "tenant_id": "t-1", "phone_from": "+1",
            "phone_to": "+2", "status": "bridged", "livekit_room": "room",
            "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "call_id": "c-2", "tenant_id": "t-1", "phone_from": "+3",
            "phone_to": "+4", "status": "ai_active", "livekit_room": "room2",
            "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        },
    ])
    with patch("routers.calls.get_redis", return_value=mock_redis):
        from routers.calls import router
        app = FastAPI()
        app.include_router(router)
        yield TestClient(app)


def test_list_calls_returns_all(client):
    resp = client.get("/calls")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    call_ids = {c["call_id"] for c in data}
    assert "c-1" in call_ids
    assert "c-2" in call_ids


def test_list_calls_filters_by_status(client):
    resp = client.get("/calls?status=ai_active")
    assert resp.status_code == 200
    data = resp.json()
    assert all(c["status"] == "ai_active" for c in data)


def test_get_single_call_still_works():
    mock_redis = AsyncMock()
    mock_redis.hgetall = AsyncMock(return_value={
        "call_id": "c-1", "tenant_id": "t-1", "phone_from": "+1",
        "phone_to": "+2", "status": "bridged", "livekit_room": "room",
        "agent_id": "", "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    })
    with patch("routers.calls.get_redis", return_value=mock_redis):
        from routers.calls import router
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        resp = c.get("/calls/c-1")
    assert resp.status_code == 200
    assert resp.json()["call_id"] == "c-1"
