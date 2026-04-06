import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from unittest.mock import patch


# Routes that must be exempted from X-Tenant-ID enforcement
EXEMPT_PATHS = ["/health", "/plivo/answer", "/plivo/event"]


def make_app():
    from middleware import TenantMiddleware
    app = FastAPI()
    app.add_middleware(TenantMiddleware)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/protected")
    async def protected(request: Request):
        return {"tenant_id": request.state.tenant_id}

    @app.post("/plivo/answer")
    async def plivo_answer():
        return {"ok": True}

    @app.post("/plivo/event")
    async def plivo_event():
        return {"ok": True}

    return app


def test_protected_route_with_tenant_header():
    app = make_app()
    client = TestClient(app)
    resp = client.get("/protected", headers={"X-Tenant-ID": "tenant-abc"})
    assert resp.status_code == 200
    assert resp.json()["tenant_id"] == "tenant-abc"


def test_protected_route_without_tenant_header_returns_400():
    app = make_app()
    client = TestClient(app)
    resp = client.get("/protected")
    assert resp.status_code == 400
    assert "X-Tenant-ID" in resp.json()["detail"]


def test_health_exempt_no_header_required():
    app = make_app()
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200


def test_plivo_answer_exempt_no_header_required():
    app = make_app()
    client = TestClient(app)
    resp = client.post("/plivo/answer")
    assert resp.status_code == 200


def test_plivo_event_exempt_no_header_required():
    app = make_app()
    client = TestClient(app)
    resp = client.post("/plivo/event")
    assert resp.status_code == 200


def test_plivo_stream_prefix_exempt():
    from middleware import TenantMiddleware
    app = FastAPI()
    app.add_middleware(TenantMiddleware)

    @app.get("/plivo/stream/call-123")
    async def stream():
        return {"ok": True}

    client = TestClient(app)
    resp = client.get("/plivo/stream/call-123")
    assert resp.status_code == 200
