"""Validate an app's manifest (app.json) and return it in normal form.

The manifest is the only declaration of an app: who may read it, who may
write, and the shape of any data it stores. Unknown keys are refused so that a
misspelt setting fails loudly instead of being ignored.
"""

import datetime
import re

APP_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")
NAME = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")

FIELD_TYPES = ("text", "int", "bool", "choice", "date", "time")
MAX_RECORDS = 1000
MAX_STORE_BYTES = 1024 * 1024  # all of one pin's records together
MAX_COLLECTIONS = 8
MAX_FIELDS = 32
MAX_TEXT = 4000
MAX_CHOICES = 100
MAX_CODE = 128

TOP_KEYS = ("title", "description", "read", "code", "write", "listed", "expires", "published", "sandbox",
            "source", "collections")
COLLECTION_KEYS = ("max", "one_per_user", "unique", "parent", "max_per_parent", "unique_in_parent", "fields")
FIELD_KEYS = {
    "text": ("type", "label", "required", "max", "multiline"),
    "int": ("type", "label", "required", "min", "max"),
    "bool": ("type", "label", "required"),
    "choice": ("type", "label", "required", "values"),
    "date": ("type", "label", "required"),
    "time": ("type", "label", "required"),
}


class ManifestError(ValueError):
    """The manifest is not acceptable. The message says where and why."""


def _keys(obj, where, allowed):
    if not isinstance(obj, dict):
        raise ManifestError(f"{where} must be an object")
    for key in obj:
        if key not in allowed:
            raise ManifestError(f"{where}: unknown key {key!r}")


def _text(value, where, low, high):
    if not isinstance(value, str) or CONTROL.search(value):
        raise ManifestError(f"{where} must be plain text")
    if not low <= len(value) <= high:
        raise ManifestError(f"{where} must be {low} to {high} characters")
    return value


def _int(value, where, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{where} must be a whole number")
    if not low <= value <= high:
        raise ManifestError(f"{where} must be between {low} and {high}")
    return value


def _bool(value, where):
    if not isinstance(value, bool):
        raise ManifestError(f"{where} must be true or false")
    return value


def _one_of(value, where, choices):
    if value not in choices or not isinstance(value, str):
        raise ManifestError(f"{where} must be one of: {', '.join(choices)}")
    return value


def _date(value, where):
    if not isinstance(value, str) or not ISO_DATE.match(value):
        raise ManifestError(f"{where} must be a date written YYYY-MM-DD, such as 2026-08-09")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise ManifestError(f"{where}: {value} is not a date on the calendar") from None
    return value


def _field(raw, where, name):
    if not isinstance(raw, dict):
        raise ManifestError(f"{where} must be an object")
    kind = _one_of(raw.get("type"), f"{where}: type", FIELD_TYPES)
    _keys(raw, where, FIELD_KEYS[kind])
    field = {
        "type": kind,
        "label": _text(raw.get("label", name), f"{where}: label", 1, 120),
        "required": _bool(raw.get("required", False), f"{where}: required"),
    }
    if kind == "text":
        field["max"] = _int(raw.get("max", 200), f"{where}: max", 1, MAX_TEXT)
        field["multiline"] = _bool(raw.get("multiline", False), f"{where}: multiline")
    elif kind == "int":
        field["min"] = _int(raw.get("min", 0), f"{where}: min", -10**9, 10**9)
        field["max"] = _int(raw.get("max", 10**6), f"{where}: max", -10**9, 10**9)
        if field["min"] > field["max"]:
            raise ManifestError(f"{where}: min is greater than max")
    elif kind == "choice":
        values = raw.get("values")
        if not isinstance(values, list) or not 1 <= len(values) <= MAX_CHOICES:
            raise ManifestError(f"{where}: values must list 1 to {MAX_CHOICES} choices")
        field["values"] = [_text(v, f"{where}: values", 1, 80) for v in values]
        if len(set(field["values"])) != len(field["values"]):
            raise ManifestError(f"{where}: values must be distinct")
    return field


def _field_names(value, where, fields):
    if not isinstance(value, list) or len(value) > MAX_FIELDS:
        raise ManifestError(f"{where} must be a list of field names")
    for name in value:
        if not isinstance(name, str) or name not in fields:
            raise ManifestError(f"{where}: no field named {name!r}")
    if len(set(value)) != len(value):
        raise ManifestError(f"{where} repeats a field")
    return list(value)


def _collection(raw, where):
    _keys(raw, where, COLLECTION_KEYS)
    raw_fields = raw.get("fields")
    if not isinstance(raw_fields, dict) or not 1 <= len(raw_fields) <= MAX_FIELDS:
        raise ManifestError(f"{where}: fields must hold 1 to {MAX_FIELDS} fields")
    fields = {}
    for name, spec in raw_fields.items():
        if not isinstance(name, str) or not NAME.match(name):
            raise ManifestError(f"{where}: bad field name {name!r}")
        fields[name] = _field(spec, f"{where}.{name}", name)
    parent = raw.get("parent")
    if parent is not None and not isinstance(parent, str):
        raise ManifestError(f"{where}: parent must name a collection")
    capacity = raw.get("max_per_parent")
    if capacity is not None:
        if isinstance(capacity, dict):
            _keys(capacity, f"{where}: max_per_parent", ("field",))
            if not isinstance(capacity.get("field"), str):
                raise ManifestError(f"{where}: max_per_parent needs a field name")
            capacity = {"field": capacity["field"]}
        else:
            capacity = _int(capacity, f"{where}: max_per_parent", 1, MAX_RECORDS)
    return {
        "max": _int(raw.get("max", MAX_RECORDS), f"{where}: max", 1, MAX_RECORDS),
        "one_per_user": _bool(raw.get("one_per_user", False), f"{where}: one_per_user"),
        "unique": _field_names(raw.get("unique", []), f"{where}: unique", fields),
        "parent": parent,
        "max_per_parent": capacity,
        "unique_in_parent": _field_names(raw.get("unique_in_parent", []), f"{where}: unique_in_parent", fields),
        "fields": fields,
    }


def _check_parents(collections):
    for name, spec in collections.items():
        if spec["parent"] is not None and spec["parent"] not in collections:
            raise ManifestError(
                f"collection {name}: no collection named {spec['parent']!r} to be its parent")
    for name, spec in collections.items():
        where = f"collection {name}"
        parent = spec["parent"]
        if parent is None:
            if spec["max_per_parent"] is not None:
                raise ManifestError(f"{where}: max_per_parent needs a parent")
            if spec["unique_in_parent"]:
                raise ManifestError(f"{where}: unique_in_parent needs a parent")
            continue
        seen = {name}
        cursor = parent
        while cursor is not None:
            if cursor in seen:
                raise ManifestError(f"{where}: its parents form a cycle")
            seen.add(cursor)
            cursor = collections[cursor]["parent"]
        capacity = spec["max_per_parent"]
        if isinstance(capacity, dict):
            source = collections[parent]["fields"].get(capacity["field"])
            if source is None or source["type"] != "int":
                raise ManifestError(
                    f"{where}: max_per_parent field {capacity['field']!r} "
                    f"is not a whole-number field of {parent}"
                )


def validate_source(value):
    """Use the same text rules for a written source and one filled in by put.
    A folder's name may hold bytes that are no text at all, which could not be
    printed again."""
    value = _text(value, "source", 1, 1024)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ManifestError("source must be plain text") from None
    return value


def validate(raw):
    """Return the manifest in normal form, or raise ManifestError."""
    _keys(raw, "manifest", TOP_KEYS)
    if "title" not in raw:
        raise ManifestError("manifest: title is required")
    out = {
        "title": _text(raw["title"], "title", 1, 80),
        "description": _text(raw.get("description", ""), "description", 0, 200),
        "read": _one_of(raw.get("read", "public"), "read", ("public", "code", "people")),
        "write": _one_of(raw.get("write", "none"), "write", ("none", "signin", "people")),
        "listed": _bool(raw.get("listed", False), "listed"),
        "expires": _date(raw["expires"], "expires") if "expires" in raw else None,
        "published": _date(raw["published"], "published") if "published" in raw else None,
        "sandbox": _bool(raw.get("sandbox", False), "sandbox"),
        "source": validate_source(raw["source"]) if "source" in raw else None,
        "collections": {},
    }
    if out["read"] == "code":
        if "code" not in raw:
            raise ManifestError("read is code, so a code is required")
        out["code"] = _text(raw["code"], "code", 6, MAX_CODE)
    elif "code" in raw:
        raise ManifestError(f"a code is set, but read is {out['read']}; set read to code or remove it")
    raw_collections = raw.get("collections", {})
    if not isinstance(raw_collections, dict) or len(raw_collections) > MAX_COLLECTIONS:
        raise ManifestError(f"collections must be an object with at most {MAX_COLLECTIONS} entries")
    for name, spec in raw_collections.items():
        if not isinstance(name, str) or not NAME.match(name):
            raise ManifestError(f"bad collection name {name!r}")
        if name == "state":
            raise ManifestError("a collection cannot be named 'state'; the data API uses that word")
        out["collections"][name] = _collection(spec, f"collection {name}")
    _check_parents(out["collections"])
    if out["sandbox"] and (out["write"] != "none" or out["collections"]):
        # Such a page is served outside the site, so it has no sign-in to write with.
        raise ManifestError("sandbox is true, so the pin cannot take entries: "
                            "leave write as none and declare no collections")
    if out["write"] != "none" and not out["collections"]:
        raise ManifestError(f"write is {out['write']}, but there is no collection to write to")
    return out


def public(manifest):
    """Leave private settings out of the manifest sent to a page."""
    return {key: value for key, value in manifest.items() if key not in ("code", "source")}
