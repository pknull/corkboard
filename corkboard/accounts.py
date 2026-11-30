"""People, their sessions, which pins they have entered the code for, and which
pins an admin has put them on the list of.

One SQLite file for the whole host. It holds a provider's name and id for each
person and the name the provider gave: no password and no email address.

A session cookie carries a random token, and a grant is earned with a pin's
access-cookie value. Only hashes of both are stored, so a copy of this file
cannot be turned back into working cookies.
"""

import datetime
import hashlib
import secrets
import sqlite3

from . import db

SESSION_DAYS = 30
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id           TEXT PRIMARY KEY,
    provider     TEXT NOT NULL,
    provider_id  TEXT NOT NULL,
    display_name TEXT NOT NULL,
    created      TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    UNIQUE (provider, provider_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_sha256 TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL,
    created      TEXT NOT NULL,
    expires      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    user_id   TEXT NOT NULL,
    app       TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    granted   TEXT NOT NULL,
    PRIMARY KEY (user_id, app)
);
CREATE TABLE IF NOT EXISTS codes (
    app       TEXT PRIMARY KEY,
    code_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS readers (
    user_id TEXT NOT NULL,
    app     TEXT NOT NULL,
    added   TEXT NOT NULL,
    PRIMARY KEY (user_id, app)
);
"""


def _stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(token):
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class Accounts:
    def __init__(self, path, admins=(), clock=None):
        self.path = path
        self.admins = frozenset(admins)  # "provider:provider_id" strings
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self._codes = {}  # pin -> hash of the code it was last seen with

    def _read(self, query, arguments=()):
        """Rows for a query, or none at all while the file does not exist yet."""
        try:
            with db.transaction(self.path, write=False) as connection:
                return connection.execute(query, arguments).fetchall()
        except (db.Unavailable, sqlite3.OperationalError):
            return []

    def sign_in(self, provider, provider_id, display_name):
        """Find or create the person, start a session, return (user, token)."""
        now = self._clock()
        token = secrets.token_urlsafe(32)
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            row = connection.execute(
                "SELECT id FROM users WHERE provider = ? AND provider_id = ?",
                (provider, provider_id)).fetchone()
            if row is None:
                user_id = "u_" + secrets.token_urlsafe(9)
                connection.execute(
                    "INSERT INTO users (id, provider, provider_id, display_name, created, last_seen) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, provider, provider_id, display_name, _stamp(now), _stamp(now)))
            else:
                user_id = row[0]
                connection.execute("UPDATE users SET display_name = ?, last_seen = ? WHERE id = ?",
                                   (display_name, _stamp(now), user_id))
            connection.execute("DELETE FROM sessions WHERE expires <= ?", (_stamp(now),))
            connection.execute(
                "INSERT INTO sessions (token_sha256, user_id, created, expires) VALUES (?, ?, ?, ?)",
                (_digest(token), user_id, _stamp(now),
                 _stamp(now + datetime.timedelta(days=SESSION_DAYS))))
        return self._person(user_id, display_name, provider, provider_id), token

    def _person(self, user_id, name, provider, provider_id):
        return {"id": user_id, "name": name, "admin": f"{provider}:{provider_id}" in self.admins}

    def session_user(self, token):
        """The person a session token belongs to, or None."""
        if not token or len(token) > 200:
            return None
        rows = self._read(
            "SELECT users.id, users.display_name, users.provider, users.provider_id "
            "FROM sessions JOIN users ON users.id = sessions.user_id "
            "WHERE sessions.token_sha256 = ? AND sessions.expires > ?",
            (_digest(token), _stamp(self._clock())))
        return self._person(*rows[0]) if rows else None

    def sign_out(self, token):
        if not token:
            return
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            connection.execute("DELETE FROM sessions WHERE token_sha256 = ?", (_digest(token),))

    def names(self, user_ids):
        """Display names for some user ids; unknown ids are left out."""
        wanted = sorted(set(user_ids))[:1000]
        if not wanted:
            return {}
        marks = ",".join("?" * len(wanted))
        return dict(self._read(f"SELECT id, display_name FROM users WHERE id IN ({marks})", wanted))

    # Grants: this person has used this pin with its code. Each records (as a
    # hash) the code it was earned with, and counts only while that is still
    # the pin's code. `earned` is the pin's current access-cookie value.

    def code_is(self, app, earned):
        """Note the code a pin has now. The first time it differs from the one
        last seen, every grant for that pin is deleted, so changing a code back
        later revives nothing."""
        current = _digest(earned)
        if self._codes.get(app) == current:
            return
        rows = self._read("SELECT code_hash FROM codes WHERE app = ?", (app,))
        if not rows or rows[0][0] != current:
            with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
                connection.execute("DELETE FROM grants WHERE app = ?", (app,))
                connection.execute(
                    "INSERT INTO codes (app, code_hash) VALUES (?, ?) "
                    "ON CONFLICT (app) DO UPDATE SET code_hash = excluded.code_hash", (app, current))
        self._codes[app] = current

    def granted(self, user_id, app, earned):
        rows = self._read("SELECT code_hash FROM grants WHERE user_id = ? AND app = ?", (user_id, app))
        return bool(rows) and secrets.compare_digest(rows[0][0], _digest(earned))

    def grants_of(self, user_id):
        """The pins this person holds a grant for."""
        return [row[0] for row in self._read(
            "SELECT app FROM grants WHERE user_id = ? ORDER BY app LIMIT 100", (user_id,))]

    def grant(self, user_id, app, earned):
        if self.granted(user_id, app, earned):
            return
        code_hash = _digest(earned)
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            connection.execute(
                "INSERT INTO grants (user_id, app, code_hash, granted) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (user_id, app) DO UPDATE SET code_hash = excluded.code_hash, "
                "granted = excluded.granted",
                (user_id, app, code_hash, _stamp(self._clock())))

    # Readers: an admin put this person on this pin's list. Unlike a grant it
    # depends on no code, and it lasts until an admin takes it back.

    def people(self, limit=500, also=()):
        """Accounts the host has seen, the most recently signed in first, and
        after them any of the user ids in `also` that the limit left out."""
        columns = "id, display_name, provider, provider_id, created, last_seen"
        rows = self._read(f"SELECT {columns} FROM users ORDER BY last_seen DESC, id LIMIT ?", (limit,))
        missing = sorted(set(also) - {row[0] for row in rows})[:900]
        if missing:
            marks = ",".join("?" * len(missing))
            rows += self._read(
                f"SELECT {columns} FROM users WHERE id IN ({marks}) ORDER BY last_seen DESC, id", missing)
        return [dict(self._person(user_id, name, provider, provider_id), provider=provider,
                     provider_id=provider_id, created=created, last_seen=seen)
                for user_id, name, provider, provider_id, created, seen in rows]

    def reads(self, user_id, app):
        return bool(self._read("SELECT 1 FROM readers WHERE user_id = ? AND app = ?", (user_id, app)))

    def readers(self):
        """Every (user id, pin) pair on a list."""
        return set(self._read("SELECT user_id, app FROM readers LIMIT 50000"))

    def share(self, user_id, app):
        """Put a person on a pin's list. False if the host has never seen them."""
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            if connection.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
                return False
            connection.execute(
                "INSERT INTO readers (user_id, app, added) VALUES (?, ?, ?) "
                "ON CONFLICT (user_id, app) DO NOTHING", (user_id, app, _stamp(self._clock())))
        return True

    def unshare(self, user_id, app):
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            connection.execute("DELETE FROM readers WHERE user_id = ? AND app = ?", (user_id, app))
