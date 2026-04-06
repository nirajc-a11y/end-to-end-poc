"""Minimal FastAPI app for testing — no DB lifespan, no missing router imports."""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../services/gateway"))

from fastapi import FastAPI
from routers.health import router as health_router

app = FastAPI()
app.include_router(health_router)
