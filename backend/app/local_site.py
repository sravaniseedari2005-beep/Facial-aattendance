"""Serve both attendance portals and the local SQLite API on one socket."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.local_demo import app as api


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Mounted applications don't receive startup and shutdown automatically.
    async with api.router.lifespan_context(api):
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", api)
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[2] / "dist", html=True))
