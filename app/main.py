from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.api import sessions, ws_session
from app.models.db import init_db

app = FastAPI(title="Sales Pitch Analysis POC")
static_dir = Path(__file__).resolve().parent / "static"

app.include_router(sessions.health_router)
app.include_router(sessions.router)
app.include_router(ws_session.router)
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
async def index():
    return FileResponse(static_dir / "index.html")


@app.on_event("startup")
async def on_startup():
    await init_db()
