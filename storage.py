"""One synchronous connection per single-loop worker. Never await inside a transaction."""

import os
import sqlite3
import time
import psycopg
from contextlib import contextmanager


class Store:
    def __init__(self):
        self.url = os.environ.get("DATABASE_URL")
        if os.getenv("RENDER") and not self.url:
            raise RuntimeError(
                "Set DATABASE_URL to a persistent PostgreSQL database on Render"
            )
        self.pg = bool(self.url)
        self.connection = None
        self.last = 0
        self.busy = False
        if not self.pg:
            self.connection = sqlite3.connect(
                os.getenv("DB", "twiggy.db"), isolation_level=None
            )
        identity = "BIGSERIAL" if self.pg else "INTEGER"
        binary = "BYTEA" if self.pg else "BLOB"
        self.execute(
            f"CREATE TABLE IF NOT EXISTS users(id {identity} PRIMARY KEY,email TEXT UNIQUE,salt {binary},pw {binary},state TEXT)"
        )
        self.execute(
            "CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid BIGINT,expires DOUBLE PRECISION)"
        )
        self.execute(
            "CREATE TABLE IF NOT EXISTS invites(key TEXT PRIMARY KEY,owner BIGINT UNIQUE,restaurant TEXT,expires DOUBLE PRECISION)"
        )

    def connect(self):
        # Refresh idle sockets before starting work. Never retry an uncertain write.
        if self.pg and not self.busy:
            if self.connection and time.monotonic() - self.last > 60:
                self.connection.close()
            if not self.connection or self.connection.closed:
                self.connection = psycopg.connect(
                    self.url,
                    autocommit=True,
                    prepare_threshold=None,
                    connect_timeout=12,
                )
            self.last = time.monotonic()
        return self.connection

    def execute(self, sql, params=()):
        if self.pg:
            sql = sql.replace("?", "%s")
        return self.connect().execute(sql, params)

    @contextmanager
    def account(self, user_id):
        import json

        conn = self.connect()
        conn.execute("BEGIN" if self.pg else "BEGIN IMMEDIATE")
        self.busy = True
        try:
            lock = " FOR UPDATE" if self.pg else ""
            before = self.execute(
                "SELECT state FROM users WHERE id=?" + lock, (user_id,)
            ).fetchone()[0]
            data = json.loads(before)
            yield data
            after = json.dumps(data)
            if before != after:
                self.execute("UPDATE users SET state=? WHERE id=?", (after, user_id))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            self.busy = False


duplicate = (sqlite3.IntegrityError, psycopg.errors.UniqueViolation)
