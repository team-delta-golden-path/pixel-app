"""Postgres: the canvas and the click history."""

import ssl
import threading
import time

from pg8000.native import Connection, DatabaseError

SCHEMA = """
CREATE TABLE IF NOT EXISTS clicks (
    id uuid PRIMARY KEY,
    x smallint NOT NULL,
    y smallint NOT NULL,
    colour smallint NOT NULL,
    clicked_at timestamptz NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS clicks_newest ON clicks (clicked_at DESC);
CREATE TABLE IF NOT EXISTS pixels (
    x smallint NOT NULL,
    y smallint NOT NULL,
    colour smallint NOT NULL,
    clicked_at timestamptz NOT NULL,
    click_id uuid NOT NULL,
    PRIMARY KEY (x, y)
)
"""

WRONG_LOGIN = ("28P01", "28000")
MAX_CONNECTIONS = 4


class DatabaseDown(Exception):
    """The database cannot be used right now. The work itself may be fine, so try again later."""


def sqlstate(error):
    details = error.args[0] if error.args else None
    return details.get("C", "") if isinstance(details, dict) else ""


def reason(error):
    details = error.args[0] if error.args else None
    if isinstance(details, dict):
        return details.get("M", "Unknown database error")
    return str(error) or type(error).__name__


class Database:
    def __init__(self, settings, read_login):
        self.settings = settings
        self.read_login = read_login  # returns (username, password) from Secrets Manager
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.idle = []
        self.login = None
        self.schema_ready = False
        self.failed_at = None
        self.failure = ""

    def open(self):
        settings = self.settings
        missing = [
            name for name, value in (("DB_HOST", settings.db_host), ("DB_SECRET_ARN", settings.db_secret_arn))
            if not value
        ]
        if missing:
            raise DatabaseDown(f"Not configured. Set {' and '.join(missing)}.")

        # After a failure, fail fast for a moment instead of making every request wait for a timeout.
        if self.failed_at is not None and time.monotonic() - self.failed_at < 2:
            raise DatabaseDown(self.failure)

        try:
            known_login = self.login
            if known_login is None:
                self.login = self.read_login()
            try:
                connection = self.connect()
            except DatabaseError as error:
                # The password rotates. If the one we remember stopped working, read it again.
                if sqlstate(error) not in WRONG_LOGIN or known_login is None:
                    raise
                self.login = self.read_login()
                connection = self.connect()
        except Exception as error:
            self.login = None
            self.failure = reason(error)
            self.failed_at = time.monotonic()
            raise DatabaseDown(self.failure) from error

        self.failed_at = None
        return connection

    def connect(self):
        username, password = self.login
        # Checks the server's certificate and name against Amazon's published RDS certificates.
        tls = ssl.create_default_context(cafile=self.settings.db_ca_file)
        connection = Connection(
            username,
            host=self.settings.db_host,
            port=self.settings.db_port,
            database=self.settings.db_name,
            password=password,
            ssl_context=tls,
            timeout=6,
            application_name=self.settings.service,
        )
        try:
            connection.run("SET statement_timeout = '5s'")
            if not self.schema_ready:
                # The lock stops an old and a new pod creating the tables at the same moment.
                connection.run("START TRANSACTION")
                connection.run("SELECT pg_advisory_xact_lock(7239401)")
                for statement in SCHEMA.split(";"):
                    connection.run(statement)
                connection.run("COMMIT")
                self.schema_ready = True
        except Exception:
            self.close(connection)
            raise
        return connection

    @staticmethod
    def close(connection):
        try:
            connection.close()
        except Exception:
            pass  # it is already broken

    def forget_idle(self):
        with self.lock:
            idle, self.idle = self.idle, []
        for connection in idle:
            self.close(connection)

    def use(self, work):
        """Runs work(connection). Work must be safe to run twice, because a stale connection is retried."""
        if not self.slots.acquire(timeout=5):
            raise DatabaseDown("All database connections are busy")
        try:
            with self.lock:
                connection = self.idle.pop() if self.idle else None
            if connection is not None:
                try:
                    return self.attempt(connection, work)
                except DatabaseDown:
                    self.forget_idle()  # the database probably restarted, so the others are stale too
            return self.attempt(self.open(), work)
        finally:
            self.slots.release()

    def attempt(self, connection, work):
        try:
            result = work(connection)
        except DatabaseError as error:
            self.close(connection)
            if sqlstate(error).startswith(("22", "23")):  # the data was refused, the database is fine
                raise
            self.schema_ready = False  # covers someone dropping a table or restoring an empty database
            raise DatabaseDown(reason(error)) from error
        except Exception as error:
            self.close(connection)
            raise DatabaseDown(reason(error)) from error
        with self.lock:
            self.idle.append(connection)
        return result

    def check(self):
        self.use(lambda connection: connection.run("SELECT 1 FROM pixels LIMIT 1"))

    def save_click(self, click):
        """Returns False if this click was already saved, because the queue can repeat a message."""

        def work(connection):
            values = {
                "id": click.id, "x": click.x, "y": click.y,
                "colour": click.colour, "clicked_at": click.clicked_at,
            }
            connection.run("START TRANSACTION")
            connection.run(
                "INSERT INTO clicks (id, x, y, colour, clicked_at) "
                "VALUES (CAST(:id AS uuid), :x, :y, :colour, :clicked_at) ON CONFLICT (id) DO NOTHING",
                **values,
            )
            is_new = connection.row_count == 1
            if is_new:
                # Messages can arrive out of order, so only a newer click may replace a square.
                connection.run(
                    "INSERT INTO pixels (click_id, x, y, colour, clicked_at) "
                    "VALUES (CAST(:id AS uuid), :x, :y, :colour, :clicked_at) "
                    "ON CONFLICT (x, y) DO UPDATE SET colour = excluded.colour, "
                    "clicked_at = excluded.clicked_at, click_id = excluded.click_id "
                    "WHERE (pixels.clicked_at, pixels.click_id) < (excluded.clicked_at, excluded.click_id)",
                    **values,
                )
            connection.run("COMMIT")
            return is_new

        return self.use(work)

    def canvas(self):
        size = self.settings.canvas_size
        rows = self.use(lambda connection: connection.run(
            "SELECT x, y, colour FROM pixels WHERE x < :size AND y < :size", size=size
        ))
        pixels = bytearray(size * size)
        for x, y, colour in rows:
            pixels[y * size + x] = colour
        return bytes(pixels)

    def recent_clicks(self):
        rows = self.use(lambda connection: connection.run(
            "SELECT x, y, colour, clicked_at FROM clicks ORDER BY clicked_at DESC LIMIT 8"
        ))
        return [
            {"x": x, "y": y, "colour": colour, "clicked_at": clicked_at.isoformat()}
            for x, y, colour, clicked_at in rows
        ]
