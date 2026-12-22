"""Work that runs beside the web server: the queue worker, the snapshots and the status checks."""

import json
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from app import png
from app.aws import describe
from app.database import DatabaseDown
from app.messages import BadMessage, parse_click

log = logging.getLogger("pixel-wall")

RETRY_SECONDS = 3
PAUSE_SECONDS = 3
STATUS_SECONDS = 10
MAX_SNAPSHOTS = 500
SNAPSHOT_PREFIX = "snapshots/"
CHECK_KEY = "status/check.txt"


def now():
    return datetime.now(timezone.utc)


class Failures:
    """Remembers the last few messages that failed, so the page can count their tries."""

    KEEP = 10

    def __init__(self):
        self.lock = threading.Lock()
        self.items = OrderedDict()

    def sent(self, message_id):
        with self.lock:
            self.items.setdefault(message_id, {"tries": 0, "error": None, "at": now().isoformat()})
            self.trim()

    def failed(self, message_id, tries, error):
        with self.lock:
            item = self.items.setdefault(message_id, {"tries": 0, "error": None, "at": now().isoformat()})
            item["tries"] = max(item["tries"], tries)
            item["error"] = error
            self.trim()

    def trim(self):
        while len(self.items) > self.KEEP:
            self.items.popitem(last=False)

    def list(self):
        with self.lock:
            return [{"id": key, **item} for key, item in reversed(self.items.items())]


class Worker:
    def __init__(self, aws, database, settings, failures, stop):
        self.aws = aws
        self.database = database
        self.settings = settings
        self.failures = failures
        self.stop = stop
        self.queue_error = None
        self.paused = False

    def run(self):
        while not self.stop.is_set():
            try:
                self.step()
            except Exception as error:  # the worker must outlive any single failure
                self.queue_error = describe(error)
                log.warning("worker: %s", self.queue_error)
                self.stop.wait(PAUSE_SECONDS)

    def step(self):
        # Each receive uses up one of a message's tries. While the database is down, leave
        # messages on the queue so good clicks do not end up in the dead letter queue.
        try:
            self.database.check()
        except DatabaseDown as error:
            if not self.paused:
                log.warning("worker paused, database down: %s", describe(error))
            self.paused = True
            self.stop.wait(PAUSE_SECONDS)
            return
        if self.paused:
            log.info("worker running again")
        self.paused = False

        messages = self.aws.receive()
        self.queue_error = None
        for message in messages:
            self.handle(message)

    def handle(self, message):
        tries = int(message.get("Attributes", {}).get("ApproximateReceiveCount", 1))
        try:
            click = parse_click(message["Body"], self.settings.canvas_size)
            self.database.save_click(click)
        except DatabaseDown as error:
            log.warning("click not saved, will retry: %s", describe(error))
            self.aws.retry_in(message, RETRY_SECONDS)
        except Exception as error:
            text = describe(error) if isinstance(error, BadMessage) else f"Could not be saved: {describe(error)}"
            self.failures.failed(self.message_id(message), tries, text)
            log.warning("message failed try=%s error=%s", tries, text)
            self.aws.retry_in(message, RETRY_SECONDS)
        else:
            self.aws.delete(message)

    @staticmethod
    def message_id(message):
        """The app's own ID if there is one, so the page can match it to the button press."""
        try:
            value = json.loads(message["Body"])["id"]
            if isinstance(value, str) and len(value) <= 36:
                return value
        except (ValueError, KeyError, TypeError):
            pass
        return message.get("MessageId", "unknown")


class Snapshots:
    def __init__(self, aws, database, settings, stop):
        self.aws = aws
        self.database = database
        self.settings = settings
        self.stop = stop
        self.lock = threading.Lock()
        self.names = None
        self.images = OrderedDict()
        self.last_image = None
        self.error = None

    def run(self):
        while not self.stop.is_set():
            try:
                self.take()
                self.error = None
            except DatabaseDown:
                pass  # the database has its own line in the status panel
            except Exception as error:
                self.error = describe(error)
                log.warning("snapshot: %s", self.error)
            self.stop.wait(self.settings.snapshot_seconds)

    def take(self):
        image = png.encode(self.database.canvas(), self.settings.canvas_size)
        if self.names is None:
            names = self.stored_names()
            self.last_image = self.aws.get(SNAPSHOT_PREFIX + names[-1]) if names else None
            self.names = names
        if image == self.last_image:
            return
        name = now().strftime("%Y%m%dT%H%M%SZ.png")  # sorts by time
        self.aws.put(SNAPSHOT_PREFIX + name, image, "image/png")
        self.last_image = image
        names = [*self.names, name]
        self.names = names[-MAX_SNAPSHOTS:]
        for old in names[:-MAX_SNAPSHOTS]:
            self.aws.remove(SNAPSHOT_PREFIX + old)

    def stored_names(self):
        return [key.removeprefix(SNAPSHOT_PREFIX) for key in self.aws.keys(SNAPSHOT_PREFIX)]

    def image(self, name):
        """Only names we listed are fetched, so a visitor cannot make the app read other files."""
        if name not in (self.names or []):
            return None
        with self.lock:
            if name in self.images:
                return self.images[name]
        image = self.aws.get(SNAPSHOT_PREFIX + name)
        if image is None:
            self.names = self.stored_names()  # someone removed files, so our list is out of date
            return None
        with self.lock:
            self.images[name] = image
            while len(self.images) > MAX_SNAPSHOTS:
                self.images.popitem(last=False)
        return image


class Status:
    """Checks each resource by using it, and keeps the answer so visitors cannot cause extra calls."""

    def __init__(self, aws, database, worker, snapshots, stop):
        self.aws = aws
        self.database = database
        self.worker = worker
        self.snapshots = snapshots
        self.stop = stop
        self.send_failure = None  # (when, error)
        self.queue_facts = {}
        self.results = {
            name: {"ok": None, "error": None, "checked_at": None} for name in ("queue", "database", "bucket")
        }

    def run(self, name, check, seconds):
        while not self.stop.is_set():
            try:
                check()
                error = None
            except Exception as problem:
                error = describe(problem)
            if error and error != self.results[name]["error"]:
                log.warning("%s failing: %s", name, error)
            self.results[name] = {"ok": error is None, "error": error, "checked_at": now().isoformat()}
            self.stop.wait(seconds)

    def sending_works(self):
        self.send_failure = None

    def sending_failed(self, error):
        self.send_failure = (time.monotonic(), error)

    def check_queue(self):
        self.queue_facts = self.aws.queue_facts()
        if self.worker.queue_error:
            raise RuntimeError(f"Receiving failed: {self.worker.queue_error}")
        # Sending is only tried when someone clicks, so an old failure stops counting after a minute.
        if self.send_failure and time.monotonic() - self.send_failure[0] < 60:
            raise RuntimeError(f"Sending failed: {self.send_failure[1]}")

    def check_database(self):
        self.database.check()

    def check_bucket(self):
        text = now().isoformat().encode()
        self.aws.put(CHECK_KEY, text, "text/plain")
        if self.aws.get(CHECK_KEY) != text:
            raise RuntimeError("The file read back was not the file written")
        if self.snapshots.error:
            raise RuntimeError(f"Last snapshot failed: {self.snapshots.error}")

    def jobs(self):
        return [
            lambda: self.run("queue", self.check_queue, STATUS_SECONDS),
            lambda: self.run("database", self.check_database, STATUS_SECONDS),
            lambda: self.run("bucket", self.check_bucket, STATUS_SECONDS * 3),
        ]
