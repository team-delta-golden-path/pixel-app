"""Checks the database code against real Postgres 17 with TLS, in a database of its own."""

import os
import ssl
import threading
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pg8000.native import Connection

from app import config
from app.database import Database, DatabaseDown
from app.messages import new_click

LOGIN = ("app_admin", "local-only")


def admin(database="pixel_wall"):
    tls = ssl.create_default_context(cafile=os.environ["DB_CA_FILE"])
    return Connection(LOGIN[0], password=LOGIN[1], host="db", database=database, ssl_context=tls)


@pytest.fixture
def settings():
    name = f"test_{uuid4().hex}"
    connection = admin()
    connection.run(f"CREATE DATABASE {name}")
    yield config.load({
        "DB_HOST": "db", "DB_NAME": name, "DB_SECRET_ARN": "x", "DB_CA_FILE": os.environ["DB_CA_FILE"],
    }, Path("/missing"))
    connection.run(f"DROP DATABASE {name} WITH (FORCE)")
    connection.close()


@pytest.fixture
def database(settings):
    return Database(settings, lambda: LOGIN)


def test_repeats_are_saved_once(database):
    click = new_click(1, 2, 3)
    assert database.save_click(click) is True
    assert database.save_click(click) is False
    assert len(database.recent_clicks()) == 1
    assert database.canvas()[2 * 64 + 1] == 3


def test_a_late_older_click_does_not_win(database):
    newer = new_click(5, 5, 7)
    older = replace(new_click(5, 5, 1), clicked_at=newer.clicked_at - timedelta(seconds=1))
    database.save_click(newer)
    database.save_click(older)
    assert database.canvas()[5 * 64 + 5] == 7
    assert len(database.recent_clicks()) == 2  # history keeps both


def test_many_at_once(database):
    clicks = [new_click(n % 64, n // 64, 4) for n in range(200)]
    threads = [
        threading.Thread(target=lambda part: [database.save_click(c) for c in part], args=(clicks[n::8],))
        for n in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(1 for colour in database.canvas() if colour == 4) == 200


def test_a_new_password_is_picked_up(settings):
    role = f"role_{uuid4().hex}"
    connection = admin(settings.db_name)
    connection.run(f"CREATE ROLE {role} LOGIN PASSWORD 'first'")
    connection.run(f"GRANT ALL ON SCHEMA public TO {role}")
    secret = {"value": (role, "first")}
    reads = []

    def read_login():
        reads.append(1)
        return secret["value"]

    database = Database(settings, read_login)
    database.check()
    connection.run(f"ALTER ROLE {role} PASSWORD 'second'")
    secret["value"] = (role, "second")
    database.check()  # the open connection still works
    assert len(reads) == 1
    connection.run("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = :role", role=role)
    database.check()  # has to connect again, and finds the new password
    assert len(reads) == 2
    database.forget_idle()
    connection.run(f"DROP OWNED BY {role}")
    connection.run(f"DROP ROLE {role}")
    connection.close()


def test_tables_come_back_if_dropped(database, settings):
    database.check()
    connection = admin(settings.db_name)
    connection.run("DROP TABLE pixels, clicks")
    connection.close()
    database.check()
    assert database.save_click(new_click(1, 1, 1)) is True


def test_an_untrusted_certificate_is_refused(settings):
    with pytest.raises(DatabaseDown, match="certificate"):
        Database(replace(settings, db_ca_file=config.RDS_CA_FILE), lambda: LOGIN).check()


def test_missing_settings_are_named(settings):
    with pytest.raises(DatabaseDown, match="DB_HOST and DB_SECRET_ARN"):
        Database(replace(settings, db_host=None, db_secret_arn=None), lambda: LOGIN).check()
