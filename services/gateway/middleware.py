"""
TenantMiddleware — enforces X-Tenant-ID header on all protected routes.

Exempt paths (Plivo webhooks, health, WS streams) do not require the header.
On protected routes, the tenant_id is attached to request.state.tenant_id.
"""
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

# Paths that Plivo calls directly — no tenant header possible
_EXEMPT_PREFIXES = (
    "/health",
    "/plivo/",
    "/docs",
    "/openapi",
    "/redoc",
)


class TenantMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Skip enforcement for exempt paths
        if any(path.startswith(prefix) for prefix in _EXEMPT_PREFIXES):
            request.state.tenant_id = None
            return await call_next(request)

        tenant_id = request.headers.get("X-Tenant-ID")
        if not tenant_id:
            return JSONResponse(
                status_code=400,
                content={"detail": "X-Tenant-ID header is required"},
            )

        request.state.tenant_id = tenant_id
        return await call_next(request)
