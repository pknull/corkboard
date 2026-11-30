"""One app's records, in one SQLite file.

A single generic table holds every collection; a record's fields are JSON text,
checked against the manifest before every write. A change to the manifest
therefore never alters the table.

Every rule that depends on other records (caps, uniqueness, capacity, one per
person) is checked inside one immediate transaction, so two requests cannot
both take the last place.

Stored rows are not re-checked when read. After a manifest change, a row made
under the old rules is shown as it is and must satisfy the new rules the next
time it is edited. Rows of a collection the manifest no longer names, and
fields it no longer declares, are left in the file and not shown.
"""

import contextlib
import datetime
import json
import os
import secrets
import sqlite3

from . import db as database
from . import records
from .manifest import MAX_RECORDS, MAX_STORE_BYTES

SCHEMA_VERSION = "1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id         TEXT PRIMARY KEY,
    collection TEXT NOT NULL,
    parent     TEXT,
    owner      TEXT NOT NULL,
    created    TEXT NOT NULL,
    updated    TEXT NOT NULL,
    data       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_by_collection ON records (collection, parent);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Refused(Exception):
    """A request the store will not carry out. The message is for the visitor."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


class Store:
    def __init__(self, path, manifest, today=_today, now=_now):
        self.path = path
        self.manifest = manifest
        self.collections = manifest["collections"]
        self._today = today
        self._now = now

    @contextlib.contextmanager
    def _connection(self, write):
        try:
            with database.transaction(self.path, write, SCHEMA) as connection:
                if write:
                    connection.execute(
                        "INSERT OR IGNORE INTO meta (key, value) VALUES ('version', ?)",
                        (SCHEMA_VERSION,))
                yield connection
        except database.Unavailable:
            raise Refused(503, "The store is unavailable.") from None

    # Rows.

    def _record(self, row):
        record_id, collection, parent, owner, created, updated, data = row
        fields = self.collections[collection]["fields"]
        try:
            stored = json.loads(data)
        except ValueError:
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        return {
            "id": record_id, "collection": collection, "parent": parent, "owner": owner,
            "created": created, "updated": updated,
            "data": {name: stored.get(name) for name in fields},
        }

    def _stored(self, db, record_id):
        """A row's fields exactly as stored, including any no longer declared."""
        row = db.execute("SELECT data FROM records WHERE id = ?", (record_id,)).fetchone()
        try:
            stored = json.loads(row[0]) if row else {}
        except ValueError:
            stored = {}
        return stored if isinstance(stored, dict) else {}

    def _get(self, db, collection, record_id):
        row = db.execute(
            "SELECT id, collection, parent, owner, created, updated, data "
            "FROM records WHERE id = ? AND collection = ?", (record_id, collection)).fetchone()
        if row is None:
            raise Refused(404, "That entry no longer exists.")
        return self._record(row)

    def _all(self, db, collection, parent=None, by_parent=False):
        query = ("SELECT id, collection, parent, owner, created, updated, data "
                 "FROM records WHERE collection = ?")
        arguments = [collection]
        if by_parent:
            query += " AND parent = ?"
            arguments.append(parent)
        query += " ORDER BY rowid"  # the order they were made in
        return [self._record(row) for row in db.execute(query, arguments)]

    def _spec(self, collection):
        spec = self.collections.get(collection)
        if spec is None:
            raise Refused(404, "Not found.")
        return spec

    def _open_for_writing(self):
        expires = self.manifest["expires"]
        if expires is not None and self._today() > expires:
            raise Refused(403, "This page is closed to changes.")

    # Rules that look at other records.

    def _check_unique(self, db, collection, spec, data, parent, skip_id):
        for names, among_siblings in ((spec["unique"], False), (spec["unique_in_parent"], True)):
            if not names:
                continue
            others = [r for r in self._all(db, collection, parent, by_parent=among_siblings)
                      if r["id"] != skip_id]
            for name in names:
                value = data[name]
                if value is None:
                    continue
                wanted = records.comparable(value)
                if any(records.comparable(other["data"][name]) == wanted for other in others):
                    raise Refused(409, f"{spec['fields'][name]['label']}: is already taken.")

    def _capacity(self, spec, parent_record):
        cap = spec["max_per_parent"]
        if isinstance(cap, dict):
            return parent_record["data"].get(cap["field"])  # None: no cap set
        return cap

    def _room_for(self, db, text, replacing=None):
        """Refuse if this pin's records together would pass the byte ceiling."""
        used = db.execute("SELECT COALESCE(SUM(LENGTH(CAST(data AS BLOB))), 0) FROM records").fetchone()[0]
        if replacing is not None:
            used -= db.execute("SELECT LENGTH(CAST(data AS BLOB)) FROM records WHERE id = ?",
                               (replacing,)).fetchone()[0]
        if used + len(text.encode("utf-8")) > MAX_STORE_BYTES:
            raise Refused(409, "This page is full.")

    def _count(self, db, collection, parent=None, by_parent=False):
        query = "SELECT COUNT(*) FROM records WHERE collection = ?"
        arguments = [collection]
        if by_parent:
            query += " AND parent = ?"
            arguments.append(parent)
        return db.execute(query, arguments).fetchone()[0]

    # The four operations.

    def state(self):
        """Every visible record, grouped by collection."""
        if not os.path.exists(self.path):
            return {name: [] for name in self.collections}
        with self._connection(write=False) as db:
            try:
                return {name: self._all(db, name) for name in self.collections}
            except sqlite3.OperationalError:
                return {name: [] for name in self.collections}  # file exists, no table yet

    def create(self, collection, data, owner, parent=None):
        spec = self._spec(collection)
        self._open_for_writing()
        try:
            cleaned = records.clean(spec, data)
        except records.Invalid as problem:
            raise Refused(422, str(problem)) from None
        with self._connection(write=True) as db:
            parent_record = None
            if spec["parent"] is None:
                if parent is not None:
                    raise Refused(422, "This kind of entry has no parent.")
            else:
                if not isinstance(parent, str):
                    raise Refused(422, "This kind of entry needs a parent.")
                parent_record = self._get(db, spec["parent"], parent)
            if self._count(db, collection) >= spec["max"]:
                raise Refused(409, "This list is full.")
            total = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            if total >= MAX_RECORDS:
                raise Refused(409, "This page is full.")
            if parent_record is not None:
                cap = self._capacity(spec, parent_record)
                if cap is not None and self._count(db, collection, parent, True) >= cap:
                    raise Refused(409, "That one is full.")
            if spec["one_per_user"]:
                mine = [r for r in self._all(db, collection, parent, by_parent=parent_record is not None)
                        if r["owner"] == owner]
                if mine:
                    raise Refused(409, "You already have an entry here.")
            self._check_unique(db, collection, spec, cleaned, parent, skip_id=None)
            stamp = self._now()
            record_id = secrets.token_urlsafe(9)
            text = json.dumps(cleaned, ensure_ascii=False, sort_keys=True)
            self._room_for(db, text)
            db.execute(
                "INSERT INTO records (id, collection, parent, owner, created, updated, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (record_id, collection, parent, owner, stamp, stamp, text))
            return self._get(db, collection, record_id)

    def update(self, collection, record_id, data, actor, admin=False):
        spec = self._spec(collection)
        self._open_for_writing()
        if not isinstance(data, dict):
            raise Refused(422, "The record must be an object.")
        with self._connection(write=True) as db:
            current = self._get(db, collection, record_id)
            if current["owner"] != actor and not admin:
                raise Refused(403, "Only the person who made this entry can change it.")
            merged = {k: v for k, v in current["data"].items() if v is not None}
            merged.update(data)
            try:
                cleaned = records.clean(spec, merged)
            except records.Invalid as problem:
                raise Refused(422, str(problem)) from None
            self._check_unique(db, collection, spec, cleaned, current["parent"], skip_id=record_id)
            for child_name, child in self.collections.items():
                cap = child["max_per_parent"]
                if child["parent"] == collection and isinstance(cap, dict):
                    wanted = cleaned.get(cap["field"])
                    taken = self._count(db, child_name, record_id, True)
                    if wanted is not None and wanted < taken:
                        label = spec["fields"][cap["field"]]["label"]
                        raise Refused(409, f"{label}: cannot go below the {taken} already taken.")
            # Fields the manifest no longer declares stay in the row untouched.
            kept = {key: value for key, value in self._stored(db, record_id).items()
                    if key not in spec["fields"]}
            text = json.dumps(dict(kept, **cleaned), ensure_ascii=False, sort_keys=True)
            self._room_for(db, text, replacing=record_id)
            db.execute("UPDATE records SET data = ?, updated = ? WHERE id = ?",
                       (text, self._now(), record_id))
            return self._get(db, collection, record_id)

    def delete(self, collection, record_id, actor, admin=False):
        spec = self._spec(collection)
        self._open_for_writing()
        with self._connection(write=True) as db:
            current = self._get(db, collection, record_id)
            allowed = admin or current["owner"] == actor
            if not allowed and spec["parent"] is not None and current["parent"] is not None:
                with contextlib.suppress(Refused):
                    allowed = self._get(db, spec["parent"], current["parent"])["owner"] == actor
            if not allowed:
                raise Refused(403, "Only the person who made this entry can remove it.")
            doomed = [record_id]
            while doomed:
                target = doomed.pop()
                doomed.extend(row[0] for row in db.execute(
                    "SELECT id FROM records WHERE parent = ?", (target,)))
                db.execute("DELETE FROM records WHERE id = ?", (target,))
