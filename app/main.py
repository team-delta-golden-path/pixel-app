"""Pixel Wall: a shared canvas that exercises the platform's queue, database and bucket.

GET  /healthz               "ok", never touches AWS or the database
GET  /api/canvas            every square on the canvas
GET  /api/status            queue, database and bucket health, failed messages, recent clicks
GET  /api/snapshots         names of the timelapse pictures
GET  /api/snapshots/<name>  one picture
POST /api/clicks            colour a square (needs the drawing key)
POST /api/broken            send a message that always fails (needs the drawing key)
"""

import hashlib
import hmac
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app import config
from app.aws import Aws, describe
from app.background import Failures, Snapshots, Status, Worker
from app.database import Database, DatabaseDown
from app.limits import ClickLimits, SingleLimit
from app.messages import COLOURS, broken_message, click_to_json, new_click
from app.png import PALETTE

PORT = 8080
MAX_BODY_BYTES = 1024
STATIC = Path(__file__).parent / "static"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pixel-wall")

settings = config.load()
stop = threading.Event()
aws = Aws(settings)
database = Database(settings, aws.database_login)
failures = Failures()
worker = Worker(aws, database, settings, failures, stop)
snapshots = Snapshots(aws, database, settings, stop)
status = Status(aws, database, worker, snapshots, stop)
click_limits = ClickLimits()
broken_limit = SingleLimit(per_second=0.2, burst=3)


@asynccontextmanager
async def lifespan(_app):
    log.info("starting service=%s environment=%s", settings.service, settings.environment)
    if not settings.draw_key:
        log.warning("DRAW_KEY is not set, so drawing is off")
    for job in (worker.run, snapshots.run, *status.jobs()):
        threading.Thread(target=job, daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Pixel Wall", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD"):
        # Refuse big bodies before reading them, so nobody can fill the memory.
        length = request.headers.get("content-length", "")
        if not (length.isascii() and length.isdigit()) or int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "The request is too large or has no length"}, status_code=413)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def needs_key(x_draw_key: str = Header("", max_length=200)):
    if not settings.draw_key:
        raise HTTPException(503, "Drawing is off because no drawing key is set")
    if not hmac.compare_digest(x_draw_key.encode(), settings.draw_key.encode()):
        raise HTTPException(401, "The drawing key is wrong")


def send(body):
    try:
        aws.send(body)
        status.sending_works()
    except Exception as error:
        status.sending_failed(describe(error))
        log.warning("send failed: %s", describe(error))
        raise HTTPException(503, "The queue is not working, so this was not sent") from error


class ClickRequest(BaseModel):
    model_config = ConfigDict(strict=True)

    x: int = Field(ge=0, lt=settings.canvas_size)
    y: int = Field(ge=0, lt=settings.canvas_size)
    colour: int = Field(ge=0, lt=COLOURS)


@app.get("/healthz", response_class=PlainTextResponse)
async def healthz():
    return "ok"


@app.post("/api/clicks", status_code=202, dependencies=[Depends(needs_key)])
def create_click(body: ClickRequest, x_browser_id: str = Header("", max_length=64)):
    if not click_limits.allow(x_browser_id):
        raise HTTPException(429, "Too many clicks. Slow down a little.")
    click = new_click(body.x, body.y, body.colour)
    send(click_to_json(click))
    return {"id": click.id}


@app.post("/api/broken", status_code=202, dependencies=[Depends(needs_key)])
def create_broken():
    if not broken_limit.allow():
        raise HTTPException(429, "Too many broken messages. Wait a few seconds.")
    message_id = str(uuid4())
    send(broken_message(message_id))
    failures.sent(message_id)
    return {"id": message_id}


class Cache:
    """Remembers an answer for a moment, so many visitors cost the database one query."""

    def __init__(self, seconds, load):
        self.seconds = seconds
        self.load = load
        self.lock = threading.Lock()
        self.value = None
        self.loaded_at = None

    def get(self):
        with self.lock:
            if self.loaded_at is None or time.monotonic() - self.loaded_at >= self.seconds:
                self.value = self.load()
                self.loaded_at = time.monotonic()
            return self.value


def load_canvas():
    pixels = database.canvas()
    return "".join(f"{colour:x}" for colour in pixels), f'"{hashlib.sha256(pixels).hexdigest()[:16]}"'


canvas_cache = Cache(1, load_canvas)
recent_cache = Cache(2, database.recent_clicks)


@app.get("/api/canvas")
def get_canvas(if_none_match: str = Header("")):
    try:
        pixels, etag = canvas_cache.get()
    except DatabaseDown as error:
        raise HTTPException(503, "The database is not working, so the canvas cannot be read") from error
    headers = {"ETag": etag}
    if if_none_match.removeprefix("W/") == etag:
        return Response(status_code=304, headers=headers)
    return JSONResponse({"size": settings.canvas_size, "palette": PALETTE, "pixels": pixels}, headers=headers)


@app.get("/api/status")
def get_status():
    try:
        recent = recent_cache.get()
    except DatabaseDown:
        recent = []
    return {
        "environment": settings.environment,
        "drawing": bool(settings.draw_key),
        "resources": status.results,
        "queue": status.queue_facts,
        "worker_paused": worker.paused,
        "failed_messages": failures.list(),
        "recent_clicks": recent,
        "snapshot_seconds": settings.snapshot_seconds,
    }


@app.get("/api/snapshots")
def list_snapshots():
    return {"names": snapshots.names or []}


@app.get("/api/snapshots/{name}")
def get_snapshot(name: str):
    try:
        image = snapshots.image(name)
    except Exception as error:
        log.warning("snapshot read failed: %s", describe(error))
        raise HTTPException(503, "The bucket is not working, so this picture cannot be read") from error
    if image is None:
        raise HTTPException(404, "No such picture")
    return Response(image, media_type="image/png", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


if __name__ == "__main__":
    # Access logs are off so the probes and the page's regular checks don't flood the logs.
    uvicorn.run(app, host="0.0.0.0", port=PORT, access_log=False, timeout_graceful_shutdown=5)
