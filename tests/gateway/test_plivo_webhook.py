import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
sys.path.insert(0, os.path.dirname(__file__))

from fastapi import FastAPI
from routers.health import router as health_router
from routers.plivo_webhook import router as plivo_webhook_router


def make_test_app():
    app = FastAPI()
    app.include_router(health_router)
    app.include_router(plivo_webhook_router)
    return app


@pytest.fixture
def plivo_answer_payload():
    return {
        "CallUUID": "abc-123",
        "From": "+19999999999",
        "To": "+10000000000",
        "CallStatus": "ringing",
        "Direction": "inbound",
    }


@pytest.fixture
def plivo_event_hangup_payload():
    return {
        "CallUUID": "abc-123",
        "CallStatus": "completed",
        "Duration": "30",
    }


def _make_mock_cc():
    from models.call import Call, CallStatus
    cc = MagicMock()
    dummy_call = Call(call_id="abc-123", tenant_id="t", phone_from="+1", phone_to="+2", status=CallStatus.INITIATED)
    cc.initiate = AsyncMock(return_value=dummy_call)
    cc.connect = AsyncMock(return_value=dummy_call)
    cc.end = AsyncMock(return_value=dummy_call)
    return cc


@pytest.mark.asyncio
async def test_answer_webhook_returns_stream_xml(plivo_answer_payload):
    mock_cc = _make_mock_cc()
    with patch("routers.plivo_webhook.call_control", mock_cc), \
         patch("routers.plivo_webhook.provision_livekit_room", new_callable=AsyncMock, return_value="tenant-1:abc-123"), \
         patch("routers.plivo_webhook.get_tenant_id_for_number", new_callable=AsyncMock, return_value="tenant-1"):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/plivo/answer", data=plivo_answer_payload)

    assert response.status_code == 200
    assert "Stream" in response.text
    assert "abc-123" in response.text
    assert response.headers["content-type"].startswith("application/xml")


@pytest.mark.asyncio
async def test_answer_webhook_calls_initiate_and_connect(plivo_answer_payload):
    mock_cc = _make_mock_cc()
    with patch("routers.plivo_webhook.call_control", mock_cc), \
         patch("routers.plivo_webhook.provision_livekit_room", new_callable=AsyncMock, return_value="tenant-1:abc-123"), \
         patch("routers.plivo_webhook.get_tenant_id_for_number", new_callable=AsyncMock, return_value="tenant-1"):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/plivo/answer", data=plivo_answer_payload)

    mock_cc.initiate.assert_called_once()
    mock_cc.connect.assert_called_once_with("abc-123")


@pytest.mark.asyncio
async def test_event_webhook_hangup_marks_call_ended(plivo_event_hangup_payload):
    mock_cc = _make_mock_cc()
    with patch("routers.plivo_webhook.call_control", mock_cc):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/plivo/event", data=plivo_event_hangup_payload)

    assert response.status_code == 200
    mock_cc.end.assert_called_once_with("abc-123")


@pytest.mark.asyncio
async def test_event_webhook_non_terminal_status_does_not_end_call():
    payload = {"CallUUID": "abc-123", "CallStatus": "in-progress"}
    mock_cc = _make_mock_cc()
    with patch("routers.plivo_webhook.call_control", mock_cc):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/plivo/event", data=payload)

    assert response.status_code == 200
    mock_cc.end.assert_not_called()
