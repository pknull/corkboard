"""Check a folder before it is pinned.

    python3 -m corkboard check FOLDER [--data DIR] [--name NAME]

Loads the folder exactly as the host would and says what would be published.
With --data, it also reads the records the pin has already collected and says
whether they still fit the manifest: tightening a rule under existing data is
the one way an update can leave a pin with entries its own page cannot save.

Exit status 0 means the folder can be pinned as it is.
"""

import argparse
import json
import os
import sqlite3
import sys

from . import apps, records
from .manifest import APP_NAME


def _stored_records(path):
    """Rows of a pin's store, read-only. Raises sqlite3.Error if it cannot."""
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return connection.execute("SELECT id, collection, parent, data FROM records").fetchall()
    finally:
        connection.close()


def check_data(manifest, path):
    """Compare stored records with a manifest. Returns (problems, notes)."""
    problems, notes = [], []
    try:
        rows = _stored_records(path)
    except sqlite3.Error:
        return [f"the store at {path} could not be read"], notes
    collections = manifest["collections"]
    counts, hidden, unfit = {}, {}, {}
    for record_id, collection, _, data in rows:
        spec = collections.get(collection)
        if spec is None:
            hidden[collection] = hidden.get(collection, 0) + 1
            continue
        counts[collection] = counts.get(collection, 0) + 1
        try:
            stored = json.loads(data)
            if not isinstance(stored, dict):
                raise ValueError
            records.clean(spec, {key: value for key, value in stored.items() if key in spec["fields"]})
        except (ValueError, records.Invalid) as problem:
            reason = str(problem) if isinstance(problem, records.Invalid) else "its stored fields are damaged"
            unfit.setdefault(collection, []).append((record_id, reason))
    notes.append(f"existing records: {sum(counts.values())} in {len(counts)} collection(s)")
    for collection, number in sorted(hidden.items()):
        notes.append(f"{number} record(s) of '{collection}' stay in the store, hidden: "
                     "the manifest no longer has that collection")
    for collection, failures in sorted(unfit.items()):
        problems.append(f"{len(failures)} existing record(s) of '{collection}' do not fit the manifest; "
                        "each shows as it is but cannot be saved again until it fits")
        for record_id, reason in failures[:5]:
            problems.append(f"  {record_id}: {reason}")
    for collection, number in sorted(counts.items()):
        if number > collections[collection]["max"]:
            problems.append(f"'{collection}' already holds {number} records, more than its max of "
                            f"{collections[collection]['max']}")
    return problems, notes


def check(folder, data_dir=None, name=None):
    """Returns (problems, notes), both lists of lines. No problems: pin it."""
    folder = os.path.abspath(folder)
    name = name or os.path.basename(folder.rstrip(os.sep))
    if os.path.islink(folder) or not os.path.isdir(folder):
        return [f"{folder} is not a folder (links are not followed)"], []
    if not APP_NAME.match(name):
        return [f"'{name}' cannot be a pin's name: use 1 to 32 of a-z, 0-9 and '-', "
                "starting with a letter or digit"], []
    logged = []
    app = apps.load(name, folder, logged.append)
    prefix = f"app {name}: "
    notes = [line[len(prefix):] for line in logged if line.startswith(prefix + "not served")]
    if app.error is not None:
        return [app.error], notes
    spec = app.manifest
    size = sum(os.path.getsize(path) for path, _, _ in app.files.values())
    writes = {"none": "nobody", "signin": "anyone signed in"}[spec["write"]]
    reads = {"public": "anyone", "code": "anyone with the access code"}[spec["read"]]
    summary = [
        f"name:      {name}  (served at /{name}/)",
        f"title:     {spec['title']}",
        f"read:      {reads}",
        f"write:     {writes}",
        f"listed:    {'yes, title and description shown on the index' if spec['listed'] else 'no'}",
        f"expires:   {spec['expires'] or 'never'}",
        f"files:     {len(app.files)}, {size} bytes",
    ]
    for collection, details in spec["collections"].items():
        rules = [f"max {details['max']}"]
        if details["one_per_user"]:
            rules.append("one per person")
        if details["parent"]:
            rules.append(f"under {details['parent']}")
        summary.append(f"collection {collection}: {len(details['fields'])} field(s), " + ", ".join(rules))
    problems = []
    if spec["write"] == "none" and spec["collections"]:
        notes.append("collections are declared but write is none: nobody can add entries")
    if data_dir:
        store = os.path.join(data_dir, name, "app.db")
        if os.path.exists(store):
            found, extra = check_data(spec, store)
            problems += found
            notes += extra
        else:
            notes.append("no existing records for this pin")
    return problems, summary + notes


def main(argv):
    parser = argparse.ArgumentParser(prog="corkboard check", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the pin's folder: app.json and www/")
    parser.add_argument("--data", help="the host's data directory, to check existing records too")
    parser.add_argument("--name", help="the pin's name, if the folder is not named for it")
    options = parser.parse_args(argv)
    problems, notes = check(options.folder, options.data, options.name)
    for line in notes:
        print(line)
    for line in problems:
        print(f"PROBLEM: {line}" if not line.startswith("  ") else line, file=sys.stderr)
    if problems:
        print("not ready to pin", file=sys.stderr)
        return 1
    print("ready to pin")
    return 0
