"""The read gate: an access code per app, remembered by a signed cookie.

The cookie's value is a keyed hash of the app's name and its current code. The
host stores nothing per visitor: on each request it recomputes the hash and
compares. Changing an app's code therefore invalidates every cookie for it.
"""

import hashlib
import hmac
import ipaddress
import os
import threading
import time

KEY_BYTES = 32
COOKIE_PREFIX = "cb_access_"
COOKIE_MAX_AGE = 180 * 24 * 3600


def load_key(data_dir):
    """Read the host's key, creating it on first start. Returns the bytes."""
    path = os.path.join(data_dir, "host.key")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(os.urandom(KEY_BYTES))
    with open(path, "rb") as handle:
        key = handle.read(KEY_BYTES + 1)
    if len(key) != KEY_BYTES:
        raise RuntimeError(f"{path} is not a {KEY_BYTES}-byte key; remove it to make a new one")
    return key


def access_value(key, app_name, code):
    message = b"access\0" + app_name.encode("utf-8") + b"\0" + code.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def cookie_name(app_name):
    return COOKIE_PREFIX + app_name


def cookie_values(headers, name):
    """Every value given for a cookie name across the Cookie header lines."""
    if isinstance(headers, str):
        headers = [headers]
    found = []
    for header in headers or ():
        for part in header.split(";"):
            key, separator, value = part.strip().partition("=")
            if separator and key == name:
                found.append(value)
    return found


def client_key(address):
    """What wrong codes are counted against. An IPv6 visitor controls a whole
    /64, so the count is kept for the /64, not for the single address."""
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError:
        return address[:60]
    if parsed.version == 6:
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network((parsed, 64), strict=False).network_address) + "/64"
    return str(parsed)


def has_access(key, app_name, code, cookie_headers):
    expected = access_value(key, app_name, code).encode("ascii")
    for value in cookie_values(cookie_headers, cookie_name(app_name)):
        if hmac.compare_digest(value.encode("utf-8", "replace"), expected):
            return True
    return False


def code_matches(given, code):
    return hmac.compare_digest(given.encode("utf-8", "replace"), code.encode("utf-8"))


def set_cookie(key, app_name, code, secure):
    parts = [
        f"{cookie_name(app_name)}={access_value(key, app_name, code)}",
        f"Path=/{app_name}/",
        f"Max-Age={COOKIE_MAX_AGE}",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


class Attempts:
    """Slow down code guessing: a few wrong codes, then a wait.

    Counted per client and app, in memory. A restart forgets the counts, which
    is acceptable for the grade of secret this protects. A second, larger count
    per app across all clients bounds guessing from many addresses at once.
    """

    def __init__(self, limit=5, window=600, clock=time.monotonic, overall_limit=100,
                 max_keys=10000):
        self.limit = limit
        self.overall_limit = overall_limit
        self.max_keys = max_keys
        self.window = window
        self.clock = clock
        self._failures = {}
        self._lock = threading.Lock()

    def _recent(self, who):
        cutoff = self.clock() - self.window
        recent = [at for at in self._failures.get(who, ()) if at > cutoff]
        if recent:
            self._failures[who] = recent
        else:
            self._failures.pop(who, None)
        return recent

    def blocked(self, who, limit=None):
        with self._lock:
            return len(self._recent(who)) >= (self.limit if limit is None else limit)

    def failed(self, who):
        with self._lock:
            self._recent(who)
            self._failures.setdefault(who, []).append(self.clock())
            if len(self._failures) > self.max_keys:
                for key in list(self._failures):
                    self._recent(key)  # drops keys with nothing recent
            if len(self._failures) > self.max_keys:
                # Still too many: forget single clients, never the per-app totals.
                for key in [key for key in self._failures if key[0] != "*"]:
                    del self._failures[key]
