import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))
sys.path.insert(0, os.path.dirname(__file__))

from fastapi import FastAPI


def make_test_app():
    from routers.ai_control import router as ai_control_router
    app = FastAPI()
    app.include_router(ai_control_router)
    return app


@pytest.mark.asyncio
async def test_start_ai_returns_404_if_no_bridge():
    with patch("routers.ai_control.get_bridge", return_value=None):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/nonexistent/ai/start")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_start_ai_returns_200_with_active_bridge():
    mock_bridge = MagicMock()
    mock_pipeline = MagicMock()
    mock_pipeline.start = AsyncMock()
    mock_cc = MagicMock()
    mock_cc.start_ai = AsyncMock()

    with patch("routers.ai_control.get_bridge", return_value=mock_bridge), \
         patch("routers.ai_control.AIPipeline", return_value=mock_pipeline), \
         patch("routers.ai_control.call_control", mock_cc):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/call-123/ai/start")

    assert response.status_code == 200
    assert response.json()["status"] == "started"
    mock_pipeline.start.assert_called_once()


@pytest.mark.asyncio
async def test_stop_ai_returns_404_if_no_pipeline():
    with patch.dict("routers.ai_control._active_pipelines", {}, clear=True):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/nonexistent/ai/stop")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_stop_ai_returns_200_and_stops_pipeline():
    mock_pipeline = MagicMock()
    mock_pipeline.stop = AsyncMock()
    mock_cc = MagicMock()
    mock_cc.stop_ai = AsyncMock()

    with patch.dict("routers.ai_control._active_pipelines", {"call-123": mock_pipeline}), \
         patch("routers.ai_control.call_control", mock_cc):
        app = make_test_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/calls/call-123/ai/stop")

    assert response.status_code == 200
    mock_pipeline.stop.assert_called_once()
