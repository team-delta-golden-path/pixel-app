"""Checks the running app through its public address, with the fake AWS behind it."""

import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import boto3
import httpx
import pytest

KEY = {"X-Draw-Key": os.environ["DRAW_KEY"]}
web = httpx.Client(base_url=os.environ["APP_URL"], timeout=20)
sqs = boto3.client("sqs", region_name="eu-west-2")


def wait_for(check, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.3)
    pytest.fail(f"Did not happen within {seconds} seconds")


def square(x, y):
    canvas = web.get("/api/canvas").json()
    return int(canvas["pixels"][y * canvas["size"] + x], 16)


def click(x, y, colour, **headers):
    return web.post("/api/clicks", json={"x": x, "y": y, "colour": colour},
                    headers={**KEY, "X-Browser-Id": uuid4().hex, **headers})


@pytest.fixture(scope="session", autouse=True)
def app_is_ready():
    def ready():
        try:
            return all(item["ok"] for item in web.get("/api/status").json()["resources"].values())
        except httpx.HTTPError:
            return False
    wait_for(ready, 40)


def test_healthz():
    answer = web.get("/healthz")
    assert (answer.status_code, answer.text) == (200, "ok")


def test_page_and_files_load():
    assert "Pixel Wall" in web.get("/").text
    for name in ("app.js", "style.css", "icon.svg"):
        assert web.get(f"/static/{name}").status_code == 200


def test_a_click_shows_within_a_few_seconds():
    x, y = random.randrange(64), random.randrange(64)
    colour = (square(x, y) + 1) % 16
    assert click(x, y, colour).status_code == 202
    wait_for(lambda: square(x, y) == colour, 5)


def test_a_repeated_and_late_message_through_the_queue():
    url = sqs.get_queue_url(QueueName="pixel-wall-dev")["QueueUrl"]
    x, y = random.randrange(64), random.randrange(64)
    now = datetime.now(timezone.utc)

    def message(colour, at):
        return json.dumps({"type": "click", "id": str(uuid4()), "x": x, "y": y, "colour": colour,
                           "clicked_at": at.isoformat()})

    before = square(x, y)
    new, old = (before + 1) % 16, (before + 2) % 16
    newest = message(new, now)
    for body in (newest, newest, message(old, now - timedelta(seconds=5)), newest):
        sqs.send_message(QueueUrl=url, MessageBody=body)
    wait_for(lambda: square(x, y) == new, 8)
    time.sleep(3)
    assert square(x, y) == new


def test_a_key_is_needed():
    body = {"x": 1, "y": 1, "colour": 1}
    assert web.post("/api/clicks", json=body).status_code == 401
    assert web.post("/api/clicks", json=body, headers={"X-Draw-Key": "wrong"}).status_code == 401
    assert web.post("/api/broken").status_code == 401


@pytest.mark.parametrize("body", [
    {"x": 64, "y": 0, "colour": 0}, {"x": 0, "y": -1, "colour": 0}, {"x": 0, "y": 0, "colour": 16},
    {"x": "1", "y": 0, "colour": 0}, {},
])
def test_bad_clicks_are_refused(body):
    assert web.post("/api/clicks", json=body, headers=KEY).status_code == 422


def test_big_bodies_are_refused():
    assert web.post("/api/clicks", content=b"x" * 5000, headers=KEY).status_code == 413
    assert web.post("/api/clicks", content=iter([b"x"]), headers=KEY).status_code == 413


def test_fast_clicking_is_slowed():
    browser = uuid4().hex
    codes = [click(0, 0, 0, **{"X-Browser-Id": browser}).status_code for _ in range(40)]
    assert codes[0] == 202 and 429 in codes


def test_an_unchanged_canvas_is_not_sent_again():
    for _ in range(10):
        etag = web.get("/api/canvas").headers["etag"]
        if web.get("/api/canvas", headers={"If-None-Match": etag}).status_code == 304:
            return
        time.sleep(1)
    pytest.fail("Never answered 304")


def test_snapshots_can_be_played():
    names = wait_for(lambda: web.get("/api/snapshots").json()["names"], 20)
    assert names == sorted(names)
    picture = web.get(f"/api/snapshots/{names[-1]}")
    assert picture.headers["content-type"] == "image/png"
    assert picture.content.startswith(b"\x89PNG")


def test_only_snapshots_can_be_read():
    for name in ("nope.png", "..%2Fstatus%2Fcheck.txt", "%2e%2e%2fstatus%2fcheck.txt"):
        assert web.get(f"/api/snapshots/{name}").status_code == 404


def test_a_broken_message_reaches_the_dead_letter_queue_after_5_tries():
    dead = sqs.get_queue_url(QueueName="pixel-wall-dev-dlq")["QueueUrl"]
    message_id = web.post("/api/broken", headers=KEY).json()["id"]

    def arrived():
        found = sqs.receive_message(QueueUrl=dead, MaxNumberOfMessages=10, VisibilityTimeout=0).get("Messages", [])
        return any(json.loads(m["Body"])["id"] == message_id for m in found)

    wait_for(arrived, 45)
    status = web.get("/api/status").json()
    tries = {item["id"]: item["tries"] for item in status["failed_messages"]}
    assert tries[message_id] == 5
    assert status["queue"]["max_tries"] == 5
