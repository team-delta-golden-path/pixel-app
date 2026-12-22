"""Small checks that need nothing running."""

import json
import struct
import zlib
from datetime import datetime, timezone

import pytest

from app import config, png
from app.aws import describe
from app.background import Failures, Snapshots, Worker
from app.database import DatabaseDown
from app.limits import ClickLimits
from app.messages import BadMessage, broken_message, click_to_json, new_click, parse_click


def test_names_come_from_the_namespace(tmp_path):
    namespace = tmp_path / "namespace"
    namespace.write_text("my-wall-prod")
    settings = config.load({}, namespace)
    assert settings.queue_name == "my-wall-prod"
    assert settings.bucket_prefix == "linkly-my-wall-prod"
    assert settings.db_name == "my_wall"
    assert settings.region == "eu-west-2"


def test_environment_variables_win(tmp_path):
    settings = config.load({"SERVICE_NAME": "a", "ENVIRONMENT": "b", "DB_NAME": "c"}, tmp_path / "missing")
    assert (settings.queue_name, settings.db_name) == ("a-b", "c")


def test_key_is_not_printed(tmp_path):
    assert "hush" not in repr(config.load({"DRAW_KEY": "hush"}, tmp_path / "missing"))


def test_click_survives_the_queue():
    click = new_click(3, 4, 5)
    assert parse_click(click_to_json(click), 64) == click


@pytest.mark.parametrize("change", [
    {"x": 64}, {"x": -1}, {"x": True}, {"x": "1"}, {"y": None}, {"colour": 16},
    {"id": "nope"}, {"id": 7}, {"clicked_at": "yesterday"}, {"clicked_at": "2026-01-01T00:00:00"}, {"type": "x"},
])
def test_bad_clicks_are_refused(change):
    with pytest.raises(BadMessage):
        parse_click(json.dumps({**json.loads(click_to_json(new_click(1, 1, 1))), **change}), 64)


@pytest.mark.parametrize("body", ["", "[]", "null", "{", broken_message("a")])
def test_other_rubbish_is_refused(body):
    with pytest.raises(BadMessage):
        parse_click(body, 64)


def test_png_holds_the_canvas():
    image = png.encode(bytes([0, 1, 2, 3]), 2)
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", image[16:24]) == (2, 2)
    start = image.index(b"IDAT")
    length = struct.unpack(">I", image[start - 4:start])[0]
    assert zlib.decompress(image[start + 4:start + 4 + length]) == b"\0\0\1\0\2\3"


def test_limits_per_browser_and_for_everyone():
    clock = [0.0]
    limits = ClickLimits(lambda: clock[0])
    assert [limits.allow("a") for _ in range(16)] == [True] * 15 + [False]
    assert limits.allow("b")
    assert sum(limits.allow(f"fake-{n}") for n in range(200)) == 64  # 80 for everyone, 16 already used
    clock[0] += 1
    assert limits.allow("a")


def test_browser_list_stays_small():
    limits = ClickLimits()
    for n in range(limits.MAX_BROWSERS + 50):
        limits.allow(str(n))
    assert len(limits.browsers) == limits.MAX_BROWSERS


def test_account_id_is_hidden():
    assert describe(Exception("arn:aws:sqs:eu-west-2:123456789012:x")) == "arn:aws:sqs:eu-west-2:<account>:x"


class FakeAws:
    def __init__(self):
        self.calls = []

    def receive(self):
        self.calls.append("receive")
        return []

    def delete(self, message):
        self.calls.append("delete")

    def retry_in(self, message, seconds):
        self.calls.append("retry")


class DownDatabase:
    def check(self):
        raise DatabaseDown("down")

    def save_click(self, click):
        raise DatabaseDown("down")


class NoWait:
    def wait(self, seconds):
        pass


def test_worker_leaves_the_queue_alone_while_the_database_is_down(tmp_path):
    aws = FakeAws()
    failures = Failures()
    worker = Worker(aws, DownDatabase(), config.load({}, tmp_path / "missing"), failures, NoWait())
    worker.step()
    assert aws.calls == [] and worker.paused
    worker.handle({"Body": click_to_json(new_click(1, 1, 1))})  # it went down between the check and the save
    assert aws.calls == ["retry"] and failures.list() == []


def test_failures_count_the_highest_try():
    failures = Failures()
    failures.failed("a", 2, "no")
    failures.sent("a")
    failures.failed("a", 1, "no")
    assert failures.list()[0]["tries"] == 2
    for n in range(50):
        failures.sent(str(n))
    assert len(failures.list()) == Failures.KEEP


class FakeBucket:
    def __init__(self):
        self.files = {}

    def keys(self, prefix):
        return sorted(key for key in self.files if key.startswith(prefix))

    def get(self, key):
        return self.files.get(key)

    def put(self, key, body, content_type):
        self.files[key] = body


class OneCanvas:
    def canvas(self):
        return bytes(64 * 64)


def test_snapshots_skip_repeats_and_notice_removed_files(tmp_path):
    bucket = FakeBucket()
    settings = config.load({}, tmp_path / "missing")
    snapshots = Snapshots(bucket, OneCanvas(), settings, NoWait())
    snapshots.take()
    snapshots.take()
    assert len(bucket.files) == len(snapshots.names) == 1

    after_restart = Snapshots(bucket, OneCanvas(), settings, NoWait())
    after_restart.take()
    assert len(bucket.files) == 1

    name = after_restart.names[0]
    bucket.files.clear()
    assert after_restart.image(name) is None
    assert after_restart.names == []
