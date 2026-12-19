"""Find the apps in the apps directory and keep them current.

An app is a folder holding app.json and www/. Its servable files are recorded
in a table of exact relative paths when the folder is loaded. A request is
answered by looking its path up in that table; no request path is ever joined
onto a directory, so there is nothing for path traversal to act on.

Links are never followed: not a linked app folder, not a linked www/, not a
linked app.json, not a link inside www/.

A folder is reloaded when its manifest or any file under www/ changes, judged
by each file's identity, size, modification time and change time. Loading one
app holds up requests for another only while a markdown page renders (below),
and a folder that cannot be loaded for any reason becomes an app with an error;
it never raises into a request.

The listing of the board's listed pins (Registry.listing) is the JSON twin of
the index page. It is built from what each folder was loaded with and kept while
the same pins are listed in the same order at the same public address: the first
request after any change serialises it again, and every other request is given
the kept bytes. (A folder that changed is loaded, and its markdown rendered, by
the request that finds it changed, as for any page.) Every listed pin gives the
frontmatter fields of its front page, as public as its title, whoever may read
the pin.

A markdown page, www/x.md, is rendered when its folder is loaded and kept with
the app as the complete page www/x.html would have been: the registry already
loads a folder once per change, so a page is rendered once per change and not
on every request. A reply adds the optional referrer link and account controls
at offsets found when the page was rendered. The .md file itself is never
among the files served. Pages render one at a time across the board, so their
memory does not add up.
"""

import datetime
import hashlib
import json
import os
import re
import stat
import threading
import time

from . import manifest as manifest_module
from . import markdown, masthead
from .manifest import APP_NAME, ManifestError

MAX_MANIFEST_BYTES = 64 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FILES = 200
MAX_WALKED = 2000
MAX_SKIP_LINES = 10
MAX_MARKDOWN_BYTES = 1024 * 1024  # a pin's markdown pages together, as written
MAX_RENDERED_BYTES = 4 * 1024 * 1024  # and as rendered, which is kept in memory
MARKDOWN = ".md"
# A ceiling on one listed pin's entry in the JSON listing, in bytes. Nothing here enforces it: the
# limits on each part keep an entry under it. A 32-character name; a public address of 255 characters,
# at most six bytes each in JSON; an 80-character title and a 200-character description of four-byte
# characters; a date and an access word; and the fields of a frontmatter block of at most 4096 bytes,
# which JSON at most doubles (a backslash is written \\) plus a byte or so for each list item. That
# comes to about 11,500 bytes; 12 KiB leaves room. A document lists any number of pins.
# tests/test_listing.py (SizeTests) builds the largest entries found and measures them.
MAX_LISTING_BYTES_PER_PIN = 12 * 1024
SERVABLE_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*\Z")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


_RENDERING = threading.Lock()


class App:
    def __init__(self, name, signature, manifest=None, files=None, error=None, pages=None, unrendered=None,
                 facts=None):
        self.name = name
        self.signature = signature
        self.manifest = manifest
        self.files = files or {}
        self.pages = pages or {}  # served path: Page
        self.html_header_slots = {}  # read lazily for ordinary files, once per loaded pin
        self.unrendered = unrendered or []  # (path under www/, why) for each .md not served
        self.facts = facts or {}  # the front page's frontmatter, as the JSON listing gives it: see _facts
        self.error = error
        self.checked = 0.0


class Page:
    """A stored Markdown page without visitor-specific header content."""

    __slots__ = ("source", "body", "digest", "link_slot", "account_slot", "findings", "counts", "images", "fields")

    def __init__(self, source, body, rendered):
        self.source = source
        self.body = body
        self.digest = hashlib.sha256(body).hexdigest()[:20]
        link = masthead.LINK_AFTER.encode("utf-8")
        account = masthead.ACCOUNT_AFTER.encode("utf-8")
        self.link_slot = body.index(link) + len(link)
        self.account_slot = body.index(account, self.link_slot) + len(account)
        self.findings = rendered.findings
        self.counts = rendered.counts
        self.images = rendered.images
        self.fields = rendered.fields

    def etag(self, link, account):
        """Distinguish variants by both parts of the request-specific header."""
        return '"md-%s-%s"' % (self.digest, hashlib.sha256(link + b"\0" + account).hexdigest()[:20])

    def served(self, link, account):
        return b"".join((self.body[:self.link_slot], link, self.body[self.link_slot:self.account_slot],
                         account, self.body[self.account_slot:]))


class _NotLoaded(Exception):
    pass


def _mark(info):
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def tag(info):
    """A file's ETag. It also tells the server whether the bytes it is about to
    send are the ones this app was loaded with."""
    return '"%x-%x"' % (info.st_mtime_ns, info.st_size)


def _scan(app_dir):
    """Return (signature, entries, complete) for a folder."""
    try:
        info = os.lstat(os.path.join(app_dir, "app.json"))
        manifest_mark = _mark(info) if stat.S_ISREG(info.st_mode) else "not a file"
    except OSError:
        manifest_mark = None
    entries = []
    complete = True
    www = os.path.join(app_dir, "www")
    if not os.path.islink(www):
        for root, dirs, names in os.walk(www, followlinks=False):
            dirs.sort()
            for name in sorted(names):
                full = os.path.join(root, name)
                try:
                    info = os.lstat(full)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                if len(entries) >= MAX_WALKED:
                    complete = False
                    break
                rel = os.path.relpath(full, www).replace(os.sep, "/")
                entries.append((rel, full, info))
            if not complete:
                break
    signature = (manifest_mark, tuple((rel, _mark(info)) for rel, _, info in entries), complete)
    return signature, entries, complete


def _no_repeats(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ManifestError(f"app.json repeats the key {key!r}")
        seen[key] = value
    return seen


def manifest_data(raw):
    """Read the original fields when a caller needs to rewrite the file."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ManifestError("app.json is too large")
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_repeats)
    except ManifestError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ManifestError("app.json is not valid JSON") from None


def read_manifest(app_dir):
    """Read a pin's settings without loading its pages."""
    path = os.path.join(app_dir, "app.json")
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise OSError("not a regular file")
        with open(path, "rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
    except OSError:
        raise ManifestError("app.json is missing, unreadable or not a plain file") from None
    data = manifest_data(raw)
    try:
        return manifest_module.validate(data)
    except ManifestError as problem:
        raise ManifestError(f"app.json: {problem}") from None


def _read_scanned(full, info):
    """The bytes of a file as the scan found it, or None if the path now names
    another file or this one has changed."""
    try:
        descriptor = os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(descriptor, "rb") as handle:
        now = os.fstat(handle.fileno())
        if not stat.S_ISREG(now.st_mode) or now.st_dev != info.st_dev or _mark(now) != _mark(info):
            return None
        data = handle.read(info.st_size + 1)
    return data if len(data) == info.st_size else None


def _size(count):
    return f"{count // (1024 * 1024)} MiB" if count >= 1024 * 1024 else f"{count} bytes"


def _render_pages(manifest, sources, files, log, name):
    """Render a pin's markdown pages. Returns (pages, unrendered); raises
    _NotLoaded for what makes the whole folder unservable."""
    pages, unrendered, written = {}, [], {}
    if manifest["sandbox"]:
        unrendered = [(rel, "a sandboxed pin's markdown is not rendered: write the page as HTML, "
                            "or make the pin an ordinary one") for rel, _, _ in sources]
        sources = []
    for rel, _, _ in sources:
        served = rel[:-len(MARKDOWN)] + ".html"
        if served in files:
            raise _NotLoaded(f"www/{rel} and www/{served} would both be served at {served}")
        if served in written:
            raise _NotLoaded(f"www/{written[served]} and www/{rel} would both be served at {served}")
        written[served] = rel
    fitting = [entry for entry in sources if entry[2].st_size <= markdown.MAX_SOURCE_BYTES]
    unrendered += [(rel, f"it is larger than {markdown.MAX_SOURCE_BYTES // 1024} KiB")
                   for rel, _, info in sources if info.st_size > markdown.MAX_SOURCE_BYTES]
    if sum(info.st_size for _, _, info in fitting) > MAX_MARKDOWN_BYTES:
        raise _NotLoaded(f"www/ holds more than {_size(MAX_MARKDOWN_BYTES)} of markdown pages")
    total = 0
    for rel, full, info in fitting:
        source = _read_scanned(full, info)
        if source is None:
            raise _NotLoaded(f"www/{rel} changed while it was being read")
        try:
            with _RENDERING:
                rendered = markdown.render(source, rel)
        except markdown.BadFrontmatter as problem:
            # as a broken manifest does: the pin does not load, so nothing of the block is served or listed
            raise _NotLoaded(f"www/{rel}: {problem}") from None
        except markdown.Unrenderable as problem:
            unrendered.append((rel, str(problem)))
            continue
        body = markdown.document(manifest["title"], manifest["published"], rendered.html,
                                 description=manifest["description"]).encode("utf-8")
        if len(body) > markdown.MAX_OUTPUT_BYTES:
            # The limit is on the whole page kept, not only on the body the renderer made. The link each
            # reply adds, about 10 KB at the very most, is not counted.
            unrendered.append((rel, f"rendered, with the page written around it, it would be larger than "
                                    f"{_size(markdown.MAX_OUTPUT_BYTES)}"))
            continue
        total += len(body)
        if total > MAX_RENDERED_BYTES:
            raise _NotLoaded(f"its markdown pages come to more than {_size(MAX_RENDERED_BYTES)} rendered")
        pages[rel[:-len(MARKDOWN)] + ".html"] = Page(rel, body, rendered)
    unrendered.sort()
    for rel, why in unrendered[:MAX_SKIP_LINES]:
        log(f"app {name}: not rendered, www/{rel}: {why}")
    return pages, unrendered


def _facts(manifest, pages):
    """The frontmatter fields the JSON listing gives for a pin: those of its
    front page, www/index.md. Whether the pin is listed is the listing's
    business, and the listing asks of listed pins only; the pin's read rule does
    not matter, because frontmatter holds tags and not content. A sandboxed pin
    has no rendered pages."""
    page = pages.get("index.html")
    if page is None or manifest["sandbox"]:
        return {}
    return dict(page.fields)


def load(name, app_dir, log, scanned=None):
    signature, entries, complete = scanned or _scan(app_dir)

    def failed(problem):
        log(f"app {name}: not loaded: {problem}")
        return App(name, signature, error=str(problem))

    try:
        manifest = read_manifest(app_dir)
    except ManifestError as problem:
        return failed(problem)
    if not complete:
        return failed(f"www/ holds more than {MAX_WALKED} files")
    files = {}
    sources = []
    skipped = []
    for rel, full, info in entries:
        if any(part.startswith(".") for part in rel.split("/")):
            continue  # hidden files are skipped without a log line each
        extension = os.path.splitext(rel)[1].lower()
        if extension not in CONTENT_TYPES and extension != MARKDOWN:
            skipped.append(f"unsupported type: www/{rel}")
        elif not SERVABLE_PATH.match(rel):
            skipped.append(f"unsupported characters in the name: www/{rel}")
        elif extension == MARKDOWN:
            sources.append((rel, full, info))
        elif info.st_size > MAX_FILE_BYTES:
            skipped.append(f"larger than {MAX_FILE_BYTES} bytes: www/{rel}")
        else:
            files[rel] = (full, CONTENT_TYPES[extension], tag(info))
    for line in skipped[:MAX_SKIP_LINES]:
        log(f"app {name}: not served, {line}")
    if len(skipped) > MAX_SKIP_LINES:
        log(f"app {name}: not served, and {len(skipped) - MAX_SKIP_LINES} more files")
    if len(files) + len(sources) > MAX_FILES:
        return failed(f"www/ holds more than {MAX_FILES} servable files")
    try:
        pages, unrendered = _render_pages(manifest, sources, files, log, name)
    except _NotLoaded as problem:
        return failed(problem)
    if "index.html" not in files and "index.html" not in pages:
        held = "index.md" in (rel for rel, _, _ in sources)
        return failed("www/index.html is missing" + (": a sandboxed pin's www/index.md is not rendered"
                                                      if held and manifest["sandbox"] else ""))
    log(f"app {name}: loaded, {len(files)} files"
        + (f", {len(pages)} markdown pages" if pages else "")
        + f", read={manifest['read']}, write={manifest['write']}"
        + (", sandboxed" if manifest["sandbox"] else ""))
    return App(name, signature, manifest=manifest, files=files, pages=pages, unrendered=unrendered,
               facts=_facts(manifest, pages))


def _days_before(published):
    """A sort key that puts later dates first; 0 for no date."""
    return -datetime.date.fromisoformat(published).toordinal() if published else 0


class Registry:
    def __init__(self, apps_dir, check_interval=1.0, log=None):
        self.apps_dir = apps_dir
        self.check_interval = check_interval
        self.log = log or (lambda line: None)
        self._apps = {}
        self._loading = {}
        self._lock = threading.Lock()
        self._document = None  # (public address, the listed apps, the listing built from them)

    def _fresh(self, name):
        cached = self._apps.get(name)
        if cached is not None and time.monotonic() - cached.checked < self.check_interval:
            return cached
        return None

    def get(self, name):
        """The app of that name, loaded and current, or None if there is none."""
        if not isinstance(name, str) or not APP_NAME.match(name):
            return None
        app_dir = os.path.join(self.apps_dir, name)
        with self._lock:
            fresh = self._fresh(name)
            if fresh is not None:
                return fresh
        if os.path.islink(app_dir) or not os.path.isdir(app_dir):
            with self._lock:
                self._loading.pop(name, None)
                if self._apps.pop(name, None) is not None:
                    self.log(f"app {name}: removed")
            return None
        with self._lock:
            loading = self._loading.setdefault(name, threading.Lock())
        with loading:  # one loader per app; other apps are not held up
            with self._lock:
                fresh = self._fresh(name)
                if fresh is not None:
                    return fresh
                cached = self._apps.get(name)
            try:
                scanned = _scan(app_dir)
                if cached is None or cached.signature != scanned[0]:
                    cached = load(name, app_dir, self.log, scanned)
            except Exception as problem:  # a bad folder must never break a request
                self.log(f"app {name}: not loaded: {type(problem).__name__} while loading")
                cached = App(name, None, error="could not be loaded")
            cached.checked = time.monotonic()
            with self._lock:
                self._apps[name] = cached
            return cached

    def expire(self, name):
        """Look at this app's folder again on the next request for it."""
        with self._lock:
            cached = self._apps.get(name)
            if cached is not None:
                cached.checked = 0.0

    def _working(self):
        """Every app that loads, ordered by title."""
        try:
            names = sorted(os.listdir(self.apps_dir))
        except OSError:
            names = []
        found = [app for app in map(self.get, names) if app is not None and app.error is None]
        return sorted(found, key=lambda app: (app.manifest["title"].lower(), app.name))

    def listed(self):
        """Working apps that ask to appear on the index: those with a publish
        date first, newest first, then the rest; by title within each."""
        shown = [app for app in self._working() if app.manifest["listed"]]
        return sorted(shown, key=lambda app: (app.manifest["published"] is None,
                                              _days_before(app.manifest["published"])))

    def listing(self, public_url):
        """The JSON listing of the pins the index lists, in the index's order:
        bytes. public_url is the host's public address, or "" for none, in
        which case a pin's url is its path. It is serialised from the apps as loaded
        and kept while the same apps are listed in the same order at the same
        address: only the first request after a change serialises it again."""
        shown = tuple(self.listed())
        with self._lock:
            kept = self._document
        if kept is not None and kept[0] == public_url and kept[1] == shown:
            return kept[2]
        pins = [{"name": app.name, "url": f"{public_url}/{app.name}/", "title": app.manifest["title"],
                 "description": app.manifest["description"], "published": app.manifest["published"],
                 "access": app.manifest["read"], "fields": app.facts} for app in shown]
        body = json.dumps({"pins": pins}, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        with self._lock:
            self._document = (public_url, shown, body)
        return body

    def kept(self):
        """Working apps that keep reading or writing to some people, ordered
        by title: the ones an admin has a list to keep for."""
        return [app for app in self._working()
                if app.manifest["read"] != "public" or app.manifest["write"] == "people"]
