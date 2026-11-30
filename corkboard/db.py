"""One way to open a SQLite file for a single transaction.

A connection per call. Writers to one file take turns in-process first:
SQLite's own lock would order them too, but by sleeping and retrying, which
makes a burst of writers slow.
"""

import contextlib
import os
import sqlite3
import threading

# How hard SQLite pushes each commit to disk. FULL survives power loss; the
# tests lower it, since they assert nothing about power loss.
SYNCHRONOUS = "FULL"

_WRITERS = {}
_WRITERS_GUARD = threading.Lock()


class Unavailable(Exception):
    """The file could not be opened, read or written."""


def _writer_lock(path):
    with _WRITERS_GUARD:
        return _WRITERS.setdefault(os.path.abspath(path), threading.Lock())


@contextlib.contextmanager
def transaction(path, write, schema=""):
    """Yield a connection inside one transaction; commit on a clean exit.

    For a write, the schema's statements are applied first (they must be
    idempotent). Any SQLite failure becomes Unavailable; any other exception
    rolls back and passes through.
    """
    with _writer_lock(path) if write else contextlib.nullcontext():
        try:
            if write:
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
                # Create the file private to this user before SQLite opens it.
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
            elif not os.path.exists(path):
                raise OSError("nothing to read")  # a read never creates the file
            connection = sqlite3.connect(path, timeout=10 if write else 2, isolation_level=None)
        except (OSError, sqlite3.Error):
            raise Unavailable(path) from None
        try:
            connection.execute(f"PRAGMA synchronous = {SYNCHRONOUS}")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if write:
                for statement in filter(None, (part.strip() for part in schema.split(";"))):
                    connection.execute(statement)
            yield connection
            connection.execute("COMMIT")
        except sqlite3.Error:
            with contextlib.suppress(sqlite3.Error):
                connection.execute("ROLLBACK")
            raise Unavailable(path) from None
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
