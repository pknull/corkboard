"""People, their sessions, and each pin's list of the people who may read it.

One SQLite file for the whole host. It holds a provider's name and id for each
person and the name the provider gave: no password and no email address.

A session cookie carries a random token. Only its hash is stored, so a copy of
this file cannot be turned back into a working cookie. Nothing about a pin's
access code is kept here at all.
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
CREATE TABLE IF NOT EXISTS readers (
    user_id TEXT NOT NULL,
    app     TEXT NOT NULL,
    added   TEXT NOT NULL,
    PRIMARY KEY (user_id, app)
);
CREATE TABLE IF NOT EXISTS removed (
    user_id TEXT NOT NULL,
    app     TEXT NOT NULL,
    PRIMARY KEY (user_id, app)
);
CREATE TABLE IF NOT EXISTS writers (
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

    # Readers: the people on a pin's list. An admin puts a person there, and so
    # does the person, by using the pin's code while signed in. Either way it
    # depends on no code afterwards and lasts until an admin takes it back.
    # `removed` remembers that an admin did, so that the code a person still
    # holds does not quietly put them back; only an admin's word does.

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

    def reads_of(self, user_id):
        """The pins whose list this person is on."""
        return [row[0] for row in self._read(
            "SELECT app FROM readers WHERE user_id = ? ORDER BY app LIMIT 100", (user_id,))]

    def _list(self, user_id, app, unless_removed):
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            if connection.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
                return False
            # Asked again inside the write, in case an admin removed them just now.
            if unless_removed and connection.execute(
                    "SELECT 1 FROM removed WHERE user_id = ? AND app = ?", (user_id, app)).fetchone():
                return False
            connection.execute(
                "INSERT INTO readers (user_id, app, added) VALUES (?, ?, ?) "
                "ON CONFLICT (user_id, app) DO NOTHING", (user_id, app, _stamp(self._clock())))
        return True

    def share(self, user_id, app):
        """An admin puts a person on a pin's list. False if the host has never
        seen them."""
        return self._list(user_id, app, unless_removed=False)

    def earn(self, user_id, app):
        """A person used the pin's code while signed in: they go on its list,
        unless an admin took them off it. Asked on every such request, so the
        usual answer (no) costs a read and not a write."""
        if self._read("SELECT 1 FROM removed WHERE user_id = ? AND app = ?", (user_id, app)):
            return False
        return self._list(user_id, app, unless_removed=True)

    def unshare(self, user_id, app):
        """An admin takes a person off a pin's list, and the code no longer
        puts them back. Leave to write there goes with it."""
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            connection.execute("DELETE FROM readers WHERE user_id = ? AND app = ?", (user_id, app))
            connection.execute("DELETE FROM writers WHERE user_id = ? AND app = ?", (user_id, app))
            connection.execute("INSERT INTO removed (user_id, app) VALUES (?, ?) "
                               "ON CONFLICT (user_id, app) DO NOTHING", (user_id, app))

    # Writers: the people an admin lets write on a pin that keeps writing to
    # named people. Nothing but an admin's word puts anyone here.

    def writes(self, user_id, app):
        return bool(self._read("SELECT 1 FROM writers WHERE user_id = ? AND app = ?", (user_id, app)))

    def writers(self):
        """Every (user id, pin) pair let write."""
        return set(self._read("SELECT user_id, app FROM writers LIMIT 50000"))

    def let_write(self, user_id, app):
        """False if the host has never seen the person."""
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            if connection.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
                return False
            connection.execute(
                "INSERT INTO writers (user_id, app, added) VALUES (?, ?, ?) "
                "ON CONFLICT (user_id, app) DO NOTHING", (user_id, app, _stamp(self._clock())))
        return True

    def stop_write(self, user_id, app):
        with db.transaction(self.path, write=True, schema=SCHEMA) as connection:
            connection.execute("DELETE FROM writers WHERE user_id = ? AND app = ?", (user_id, app))
