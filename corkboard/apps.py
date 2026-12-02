"""Find the apps in the apps directory and keep them current.

An app is a folder holding app.json and www/. Its servable files are recorded
in a table of exact relative paths when the folder is loaded. A request is
answered by looking its path up in that table; no request path is ever joined
onto a directory, so there is nothing for path traversal to act on.

Links are never followed: not a linked app folder, not a linked www/, not a
linked app.json, not a link inside www/.

A folder is reloaded when its manifest or any file under www/ changes, judged
by each file's identity, size, modification time and change time. Loading one
app never holds up requests for another, and a folder that cannot be loaded for
any reason becomes an app with an error; it never raises into a request.
"""

import datetime
import json
import os
import re
import stat
import threading
import time

from . import manifest as manifest_module
from .manifest import APP_NAME, ManifestError

MAX_MANIFEST_BYTES = 64 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FILES = 200
MAX_WALKED = 2000
MAX_SKIP_LINES = 10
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


class App:
    def __init__(self, name, signature, manifest=None, files=None, error=None):
        self.name = name
        self.signature = signature
        self.manifest = manifest
        self.files = files or {}
        self.error = error
        self.checked = 0.0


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


def _read_manifest(app_dir):
    path = os.path.join(app_dir, "app.json")
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise OSError("not a regular file")
        with open(path, "rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
    except OSError:
        raise ManifestError("app.json is missing, unreadable or not a plain file") from None
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ManifestError("app.json is too large")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_repeats)
    except ManifestError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ManifestError("app.json is not valid JSON") from None
    try:
        return manifest_module.validate(data)
    except ManifestError as problem:
        raise ManifestError(f"app.json: {problem}") from None


def load(name, app_dir, log, scanned=None):
    signature, entries, complete = scanned or _scan(app_dir)

    def failed(problem):
        log(f"app {name}: not loaded: {problem}")
        return App(name, signature, error=str(problem))

    try:
        manifest = _read_manifest(app_dir)
    except ManifestError as problem:
        return failed(problem)
    if not complete:
        return failed(f"www/ holds more than {MAX_WALKED} files")
    files = {}
    skipped = []
    for rel, full, info in entries:
        if any(part.startswith(".") for part in rel.split("/")):
            continue  # hidden files are skipped without a log line each
        extension = os.path.splitext(rel)[1].lower()
        if extension not in CONTENT_TYPES:
            skipped.append(f"unsupported type: www/{rel}")
        elif not SERVABLE_PATH.match(rel):
            skipped.append(f"unsupported characters in the name: www/{rel}")
        elif info.st_size > MAX_FILE_BYTES:
            skipped.append(f"larger than {MAX_FILE_BYTES} bytes: www/{rel}")
        else:
            files[rel] = (full, CONTENT_TYPES[extension], tag(info))
    for line in skipped[:MAX_SKIP_LINES]:
        log(f"app {name}: not served, {line}")
    if len(skipped) > MAX_SKIP_LINES:
        log(f"app {name}: not served, and {len(skipped) - MAX_SKIP_LINES} more files")
    if len(files) > MAX_FILES:
        return failed(f"www/ holds more than {MAX_FILES} servable files")
    if "index.html" not in files:
        return failed("www/index.html is missing")
    log(f"app {name}: loaded, {len(files)} files, read={manifest['read']}, write={manifest['write']}"
        + (", sandboxed" if manifest["sandbox"] else ""))
    return App(name, signature, manifest=manifest, files=files)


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

    def kept(self):
        """Working apps that keep reading or writing to some people, ordered
        by title: the ones an admin has a list to keep for."""
        return [app for app in self._working()
                if app.manifest["read"] != "public" or app.manifest["write"] == "people"]
