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
import re
import sqlite3
import sys
import urllib.parse
from html.parser import HTMLParser

from . import apps, records
from .manifest import APP_NAME
from .server import ASSETS

MAX_LOAD_LINES = 10
# Where a tag names something for the browser to fetch as part of the page.
LOADING_ATTRIBUTES = {
    "script": ("src", "href", "xlink:href"), "img": ("src", "srcset"), "iframe": ("src",), "embed": ("src",),
    "audio": ("src",), "video": ("src", "poster"), "source": ("src", "srcset"), "track": ("src",),
    "object": ("data",), "image": ("href", "xlink:href"), "use": ("href", "xlink:href"),
}
LOADING_LINKS = {"stylesheet", "icon", "preload", "modulepreload", "prefetch", "manifest"}
IN_THE_PAGE = ("data:", "blob:", "about:", "#")
CSS_ADDRESS = re.compile(r"""url\(\s*['"]?([^'")]*)|@import\s+['"]([^'"]*)""", re.IGNORECASE)
CSS_NAMESPACE = re.compile(r"@namespace[^;{}]*;?", re.IGNORECASE)  # names a kind of markup; fetches nothing
SCRIPT_IMPORT = re.compile(r"""\b(?:from|import)\s*\(?\s*['"]([^'"\s]+)['"]""")
SRCSET_SPLIT = re.compile(r",\s+")
# The board's own files sit under this path, beside every pin; THEME is its look.
BOARD_FILES = "/_host/"
THEME = BOARD_FILES + "theme.css"
FOR_PINS = ("theme.css", "client.js")  # what a pin is meant to use of them


class _Loads(HTMLParser):
    """Collects the addresses a page asks the browser to fetch for it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = []
        self._unshown = 0  # inside <noscript>, which a page that runs script never shows
        self._in_style = False
        self._in_script = False

    def _note(self, address):
        address = address.strip()
        if address and not address.lower().startswith(IN_THE_PAGE):
            self.found.append(address)

    def _css(self, text):
        # Comments are cut by hand: one pass, however many are left unclosed.
        first, *later = text.split("/*")
        kept = [first] + [part[part.index("*/") + 2:] for part in later if "*/" in part]
        for by_url, by_import in CSS_ADDRESS.findall(CSS_NAMESPACE.sub("", " ".join(kept))):
            self._note(by_url or by_import)

    def handle_starttag(self, tag, attrs):
        if tag == "noscript":
            self._unshown += 1
        if self._unshown:
            return
        given = {}
        for name, value in attrs:
            given.setdefault(name, value or "")  # a browser keeps the first of a repeated attribute
        if tag == "link":
            wanted = ("href",) if LOADING_LINKS & set(given.get("rel", "").lower().split()) else ()
        elif tag == "input":
            wanted = ("src",) if given.get("type", "").lower() == "image" else ()
        else:
            wanted = LOADING_ATTRIBUTES.get(tag, ())
        for name in wanted:
            value = given.get(name, "")
            # Each choice in a srcset is an address, then how large it is.
            choices = [part.split()[0] for part in SRCSET_SPLIT.split(value) if part.split()] if name == "srcset" else [value]
            for address in choices:
                self._note(address)
        self._css(given.get("style", ""))
        self._in_style = tag == "style"
        self._in_script = tag == "script"

    def handle_endtag(self, tag):
        if tag == "noscript" and self._unshown:
            self._unshown -= 1
        self._in_style = self._in_script = False

    def handle_data(self, data):
        if self._unshown:
            return
        if self._in_style:
            self._css(data)
        elif self._in_script:
            # A module named by address is fetched; one named by a bare word is not found at all.
            for address in SCRIPT_IMPORT.findall(data):
                if "/" in address or address.startswith("."):
                    self._note(address)


def _page_loads(path):
    """The addresses an HTML page asks the browser to fetch. Raises OSError."""
    reader = _Loads()
    with open(path, "rb") as handle:
        reader.feed(handle.read().decode("utf-8", "replace"))
    reader.close()
    return reader.found


def _file_loads(path, content_type):
    """The addresses a page, style sheet or script of a pin fetches, as far as
    can be read without running it. Raises OSError."""
    if content_type.startswith("text/html"):
        return _page_loads(path)
    with open(path, "rb") as handle:
        text = handle.read().decode("utf-8", "replace")
    reader = _Loads()
    if content_type.startswith("text/css"):
        reader._css(text)
    else:  # a module named by address; a bare name is not fetched at all
        for address in SCRIPT_IMPORT.findall(text):
            if "/" in address or address.startswith("."):
                reader._note(address)
    return reader.found


def board_path(name, rel, address):
    """The path on the board an address in www/<rel> of pin <name> stands for,
    when it is one of the board's own files (under /_host/); otherwise None."""
    parts = urllib.parse.urlsplit(address)
    if parts.scheme or parts.netloc:
        return None
    path = urllib.parse.urlsplit(urllib.parse.urljoin(f"/{name}/{rel}", address)).path
    return path if path.startswith(BOARD_FILES) else None


def _cut_short(lines):
    shown = lines[:MAX_LOAD_LINES]
    if len(lines) > len(shown):
        shown.append(f"and {len(lines) - len(shown)} more")
    return ["  " + line for line in shown]


def check_loads(files, name="pin"):
    """Problems for a sandboxed pin: what its pages ask for that will not load.

    A sandboxed page is served outside the site and may load nothing from any
    host, its own included. This reads the page's tags and style sheets. It is
    a help, not a proof: what a script fetches while it runs is not seen here.
    """
    lines = []
    themed = False
    for rel in sorted(files):
        path, content_type, _ = files[rel]
        if not content_type.startswith("text/html"):
            continue
        try:
            found = _page_loads(path)
        except OSError:
            lines.append(f"www/{rel} could not be read as a page")
            continue
        for address in found:
            lines.append(f"www/{rel} loads {address[:200]!r}")
            themed = themed or board_path(name, rel, address) == THEME
    if not lines:
        return []
    problems = (["a sandboxed page can load nothing from any address; write each of these into the page itself"]
                + _cut_short(lines))
    if themed:
        problems.append("a sandboxed page cannot load the board's theme: write a copy of theme.css into the "
                        "page, inside a <style> element, in place of the link")
    return problems


def check_board_files(files, name):
    """For an ordinary pin: (problems, pages that link the theme, pages).

    A pin may use the files the board serves under /_host/. An address there
    that the board does not serve is a mistake, most often a misspelt link to
    the theme, which would leave the page without the board's look."""
    lines, themed, pages = [], 0, 0
    for rel in sorted(files):
        path, content_type, _ = files[rel]
        if not content_type.startswith(("text/html", "text/css", "text/javascript")):
            continue
        try:
            found = _file_loads(path, content_type)
        except OSError:
            lines.append(f"www/{rel} could not be read")
            continue
        named = [(address, board_path(name, rel, address)) for address in found]
        if content_type.startswith("text/html"):
            pages += 1
            themed += any(on_board == THEME for _, on_board in named)
        for address, on_board in named:
            if on_board is not None and on_board[len(BOARD_FILES):] not in ASSETS:
                lines.append(f"www/{rel} loads {address[:200]!r}")
    problems = []
    if lines:
        offered = " and ".join(BOARD_FILES + file for file in FOR_PINS)
        problems = ([f"these ask the board for files it does not serve; it serves a pin {offered}"]
                    + _cut_short(lines))
    return problems, themed, pages


def _rendered(counts):
    """What a markdown page renders, as words: '2 headings, 1 link'."""
    parts = [f"{number} {kind if number != 1 else kind[:-1]}" for kind, number in counts.items() if number]
    return ", ".join(parts) or "nothing: the page is empty"


def _shown(value):
    """A field's value as check prints it, as the listing will carry it: text
    in quotes, a number or true or false bare, a list in brackets."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _listing_note(app):
    """Where the fields of a pin's pages go: only the front page's, and only
    for a listed pin, are in /_host/pins.json, which anyone can read."""
    if not any(page.fields for page in app.pages.values()):
        return []
    spec = app.manifest
    if not spec["listed"]:
        return ["listing:   not listed, so nothing of this pin is in /_host/pins.json"]
    if not app.facts:
        return ["listing:   listed, but only the fields of www/index.md are in /_host/pins.json"]
    if spec["read"] != "public":
        return ["listing:   the fields of www/index.md are in /_host/pins.json, which anyone can read, "
                f"though read is {spec['read']}: put nothing private in them"]
    return ["listing:   the fields of www/index.md are in /_host/pins.json"]


def check_pages(app):
    """Problems with a pin's markdown pages: each one not rendered, each thing
    in a page that does not render as markdown, and each image it names that
    the pin does not serve. Every one is a problem: what is not rendered as
    the author meant is better fixed than published."""
    problems = [f"www/{rel} is not rendered: {why}" for rel, why in app.unrendered]
    for page in sorted(app.pages.values(), key=lambda page: page.source):
        if page.front:
            problems.append(f"www/{page.source}: the frontmatter block is not what the board reads")
            problems += [f"  line {line}: {message}" for line, message in page.front]
        rest = [finding for finding in page.findings if finding not in page.front]
        if rest:
            problems.append(f"www/{page.source}: these parts will not render as markdown")
            problems += [f"  line {line}: {message}" for line, message in rest]
        missing = [(line, path) for line, path in page.images if path not in app.files]
        if missing:
            problems.append(f"www/{page.source}: these images name files the pin does not serve")
            problems += [f"  line {line}: {path if apps.SERVABLE_PATH.match(path) else repr(path)}"
                         for line, path in missing]
    return problems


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
    writes = {"none": "nobody", "signin": "anyone signed in who can read it",
              "people": "only the people let write at /_host/people"}[spec["write"]]
    reads = {"public": "anyone",
             "code": "anyone with the access code, and the people on its list at /_host/people",
             "people": "only the people on its list at /_host/people"}[spec["read"]]
    summary = [
        f"name:      {name}  (served at /{name}/)",
        f"title:     {spec['title']}",
        f"read:      {reads}",
        f"write:     {writes}",
        f"listed:    {'yes, title and description shown on the index' if spec['listed'] else 'no'}",
        f"sandbox:   {'yes, each page runs outside the site with only what is written into it' if spec['sandbox'] else 'no'}",
        f"expires:   {spec['expires'] or 'never'}",
        f"published: {spec['published'] or 'none'}",
        f"files:     {len(app.files)}, {size} bytes",
    ]
    summary += [f"page:      www/{page.source}, served as {served}: {_rendered(page.counts)}"
                for served, page in sorted(app.pages.items())]
    summary += [f"field:     www/{page.source}: {key} = {_shown(value)}"
                for _, page in sorted(app.pages.items()) for key, value in page.fields]
    summary += _listing_note(app)
    for collection, details in spec["collections"].items():
        rules = [f"max {details['max']}"]
        if details["one_per_user"]:
            rules.append("one per person")
        if details["parent"]:
            rules.append(f"under {details['parent']}")
        summary.append(f"collection {collection}: {len(details['fields'])} field(s), " + ", ".join(rules))
    if spec["sandbox"]:
        problems = check_loads(app.files, name)
        summary.insert(6, "theme:     each page's own: a sandboxed page cannot link the board's")
    else:
        problems, themed, pages = check_board_files(app.files, name)
        themed += len(app.pages)  # a markdown page is the board's, and links its theme
        pages += len(app.pages)
        summary.insert(6, f"theme:     the board's, linked by {themed} of {pages} page(s)" if themed
                       else f"theme:     its own: no page links {THEME}")
    problems += check_pages(app)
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
