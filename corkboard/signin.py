"""Sign-in through an outside provider, by the authorization-code flow.

The host never sees a password. It sends the visitor to the provider, gets a
one-time code back, exchanges that code (with its client secret) for a token,
asks the provider who this is, and then discards the token.

Between leaving and coming back, what the host needs to remember travels in a
short-lived signed cookie, so nothing is stored for a sign-in nobody finishes.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from .manifest import APP_NAME
from .records import clean_text

LOGIN_COOKIE = "cb_login"
LOGIN_SECONDS = 600
SESSION_COOKIE = "cb_session"
SESSION_SECONDS = 30 * 24 * 3600
MAX_REPLY_BYTES = 64 * 1024
TIMEOUT = 10

PRESETS = {
    "google": {
        "label": "Google",
        "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "userinfo_url": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid profile",
        "id_field": "sub",
        "name_fields": ["name", "given_name"],
    },
    "discord": {
        "label": "Discord",
        "authorize_url": "https://discord.com/oauth2/authorize",
        "token_url": "https://discord.com/api/oauth2/token",
        "userinfo_url": "https://discord.com/api/users/@me",
        "scope": "identify",
        "id_field": "id",
        "name_fields": ["global_name", "username"],
    },
    "github": {
        "label": "GitHub",
        "authorize_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "scope": "",  # the public profile is enough to identify an account
        "id_field": "id",
        "name_fields": ["name", "login"],
    },
}
PROVIDER_KEYS = ("label", "client_id", "authorize_url", "token_url", "userinfo_url", "scope",
                 "id_field", "name_fields")


class ConfigError(ValueError):
    """The host's configuration is not usable. The message says why."""


class SignInError(Exception):
    """A sign-in did not complete. The message is safe to show the visitor."""


def _is_local(host):
    return host in ("127.0.0.1", "localhost", "::1")


def _check_url(value, where):
    parts = urllib.parse.urlsplit(value if isinstance(value, str) else "")
    if parts.scheme == "https" and parts.hostname:
        return value
    if parts.scheme == "http" and _is_local(parts.hostname or ""):
        return value  # a provider on this machine, for testing
    raise ConfigError(f"{where} must be an https address")


MAX_PUBLIC_URL = 255


def _check_public_url(value):
    """The host's public address: an origin, scheme://host[:port], nothing
    more. It is published in /_host/pins.json and put in front of every pin's
    path, so a credential, a query, a fragment or a path in it would be
    published or would break the address built from it. The message never
    repeats the value, which may hold a credential."""
    value = _check_url(value, "public_url").rstrip("/")
    if len(value) > MAX_PUBLIC_URL:
        raise ConfigError(f"public_url must be at most {MAX_PUBLIC_URL} characters")
    parts = urllib.parse.urlsplit(value)
    if "@" in parts.netloc:
        raise ConfigError("public_url must not contain a user name or password")
    if "?" in value or "#" in value:
        raise ConfigError("public_url must not contain a query or a fragment")
    if parts.path not in ("", "/"):
        raise ConfigError("public_url must not contain a path")
    return value


MAX_LISTING_ORIGINS = 8
MAX_ORIGIN = 255
MAX_HOST = 253
# An origin is written the way a browser serialises one, or it could never equal what a browser sends.
# https only, or http for a machine's own address (development). The host is a DNS name, lower-case
# letters, digits and hyphens in dot-separated labels (no empty label, none starting or ending with a
# hyphen, no trailing dot, no wildcard) whose last label is not all digits, or exactly one of the loopback
# forms; so 127.1, 999.1.1.1, decimal, octal and hex IPv4 spellings, other IP literals and upper case are
# all refused. A name with letters outside a-z must be given in its punycode (xn--) form. An optional
# port, 1 to 65535 with no leading zero, and nothing after it.
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_DNS_NAME = rf"{_LABEL}(?:\.{_LABEL})*"
_ORIGIN = re.compile(rf"(https?)://({_DNS_NAME}|\[::1\])(?::([1-9][0-9]{{0,4}}))?\Z")
_HOST_NAME = re.compile(_DNS_NAME + r"\Z")
DEFAULT_PORTS = {"https": "443", "http": "80"}
_NUMERIC_LAST_LABEL = re.compile(r"[0-9]+\Z|0x[0-9a-f]*\Z")  # a browser reads such a host as an IPv4 address


def browser_host(host):
    """Whether host is spelled as a browser serialises one, in the forms
    accepted above: such a DNS name, or one of LOCAL_HOSTS. The link back
    (backlink.py) holds a Referer's host to the same rule."""
    if host in LOCAL_HOSTS:
        return True
    return (len(host) <= MAX_HOST and _HOST_NAME.match(host) is not None
            and not _NUMERIC_LAST_LABEL.match(host.rsplit(".", 1)[-1]))


def _check_listing_origins(value):
    """The origins whose pages may read /_host/pins.json from a visitor's
    browser: a list of at most MAX_LISTING_ORIGINS exact origins, each
    scheme://host[:port] and nothing more, spelled exactly as a browser writes
    an Origin header. Nothing is changed or corrected: an entry that a browser
    would write differently is refused. The messages say which entry, never
    what it holds."""
    if not isinstance(value, list):
        raise ConfigError("listing_origins must be a list of origins")
    if len(value) > MAX_LISTING_ORIGINS:
        raise ConfigError(f"listing_origins may hold at most {MAX_LISTING_ORIGINS} origins")
    kept = []
    for number, entry in enumerate(value, 1):
        where = f"listing_origins entry {number}"
        if not isinstance(entry, str):
            raise ConfigError(f"{where} must be text")
        if len(entry) > MAX_ORIGIN:
            raise ConfigError(f"{where} must be at most {MAX_ORIGIN} characters")
        found = _ORIGIN.match(entry)
        if found is None:
            raise ConfigError(f"{where} must be an origin, scheme://host[:port], written as a browser writes it: "
                              "lower case, a DNS name (an international name in its xn-- form) or localhost, "
                              "127.0.0.1 or [::1], no path, user name, query or fragment, and no wildcard")
        scheme, host, port = found.groups()
        if not browser_host(host):
            raise ConfigError(f"{where}: the host must be a DNS name of at most {MAX_HOST} characters whose last "
                              "label is not a number, or one of localhost, 127.0.0.1 and [::1]")
        if scheme == "http" and host not in LOCAL_HOSTS:
            raise ConfigError(f"{where}: http is allowed only for localhost, 127.0.0.1 and [::1]")
        if port is not None and (int(port) > 65535 or port == DEFAULT_PORTS[scheme]):
            raise ConfigError(f"{where}: the port must be 1 to 65535 and not the scheme's own, "
                              "which a browser leaves out")
        origin = entry
        if origin in kept:
            raise ConfigError(f"{where} repeats an earlier entry")
        kept.append(origin)
    return kept


def load_config(path, secrets_dir):
    """Read host.json. Returns {"public_url", "admins", "providers", "listing_origins"}."""
    try:
        with open(path, "rb") as handle:
            raw = json.loads(handle.read(MAX_REPLY_BYTES).decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise ConfigError(f"{path} is missing or is not valid JSON") from None
    if not isinstance(raw, dict) or set(raw) - {"public_url", "admins", "providers", "listing_origins"}:
        raise ConfigError("host config: only public_url, admins, providers and listing_origins are understood")
    public_url = _check_public_url(raw.get("public_url"))
    listing_origins = _check_listing_origins(raw["listing_origins"]) if "listing_origins" in raw else []
    admins = raw.get("admins", [])
    if not isinstance(admins, list) or not all(isinstance(a, str) and ":" in a for a in admins):
        raise ConfigError('admins must be a list of "provider:id" strings')
    providers = {}
    listed = raw.get("providers", {})
    if not isinstance(listed, dict):
        raise ConfigError("providers must be an object")
    for name, given in listed.items():
        if not isinstance(name, str) or not APP_NAME.match(name) or not isinstance(given, dict):
            raise ConfigError(f"provider {name!r}: bad name or settings")
        unknown = set(given) - set(PROVIDER_KEYS)
        if unknown:
            raise ConfigError(f"provider {name}: unknown key {sorted(unknown)[0]!r}")
        spec = dict(PRESETS.get(name, {}), **given)
        missing = [key for key in PROVIDER_KEYS if key not in spec]
        if missing:
            raise ConfigError(f"provider {name}: {missing[0]} is required")
        for key in ("authorize_url", "token_url", "userinfo_url"):
            _check_url(spec[key], f"provider {name}: {key}")
        for key in ("label", "client_id", "id_field"):
            if not isinstance(spec[key], str) or not spec[key]:
                raise ConfigError(f"provider {name}: {key} must be text")
        if not isinstance(spec["scope"], str):
            raise ConfigError(f"provider {name}: scope must be text")
        fields = spec["name_fields"]
        if not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
            raise ConfigError(f"provider {name}: name_fields must be a list of field names")
        try:
            with open(os.path.join(secrets_dir or "", "providers", name), "r", encoding="utf-8") as handle:
                spec["client_secret"] = handle.read(4096).strip()
        except (OSError, UnicodeDecodeError):
            raise ConfigError(f"provider {name}: no client secret at secrets/providers/{name}") from None
        if not spec["client_secret"]:
            raise ConfigError(f"provider {name}: the client secret file is empty")
        spec["name"] = name
        providers[name] = spec
    return {"public_url": public_url, "admins": admins, "providers": providers,
            "listing_origins": listing_origins}


def safe_next(value):
    """Where to send the visitor afterwards: a path on this host, or the index."""
    if (isinstance(value, str) and value.startswith("/") and not value.startswith("//")
            and "\\" not in value and len(value) <= 200
            and all(32 < ord(ch) < 127 for ch in value)):
        return value
    return "/"


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign(key, payload):
    return hmac.new(key, b"login\0" + payload.encode("ascii"), hashlib.sha256).hexdigest()


def cookie(name, value, max_age, path, secure):
    parts = [f"{name}={value}", f"Path={path}", f"Max-Age={max_age}", "HttpOnly", "SameSite=Lax"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def begin(provider, key, public_url, next_path, secure):
    """Start a sign-in. Returns (address to send the visitor to, Set-Cookie)."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    payload = _b64(json.dumps({"p": provider["name"], "s": state, "v": verifier,
                               "n": safe_next(next_path), "t": int(time.time())}).encode("utf-8"))
    challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": provider["client_id"],
        "redirect_uri": f"{public_url}/_host/callback/{provider['name']}",
        "scope": provider["scope"],
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    joiner = "&" if "?" in provider["authorize_url"] else "?"
    value = payload + "." + _sign(key, payload)
    return (provider["authorize_url"] + joiner + query,
            cookie(LOGIN_COOKIE, value, LOGIN_SECONDS, "/_host/", secure))


def _remembered(key, cookie_values, provider_name, state):
    """The signed note left by begin() that matches this return, or None."""
    for value in cookie_values[:4]:
        payload, _, signature = value.partition(".")
        try:
            if not hmac.compare_digest(signature.encode("utf-8"), _sign(key, payload).encode("ascii")):
                continue
            note = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except (ValueError, UnicodeError):
            continue
        made = note.get("t") if isinstance(note, dict) else None
        if isinstance(made, bool) or not isinstance(made, int) or not -60 <= time.time() - made <= LOGIN_SECONDS:
            continue  # the note itself says when it was made; the cookie's own lifetime is not trusted
        if (note.get("p") == provider_name
                and isinstance(note.get("s"), str) and isinstance(state, str)
                and hmac.compare_digest(note["s"].encode("utf-8"), state.encode("utf-8", "replace"))):
            return note
    return None


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


def _fetch_json(request):
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as reply:
            body = reply.read(MAX_REPLY_BYTES + 1)
        if len(body) > MAX_REPLY_BYTES:
            raise ValueError("too large")
        data = json.loads(body.decode("utf-8"))
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise SignInError("The sign-in service did not answer as expected. Try again.") from None
    if not isinstance(data, dict):
        raise SignInError("The sign-in service did not answer as expected. Try again.")
    return data


def returning(provider, key, cookie_values, query):
    """Check a visitor coming back from the provider, without calling anyone.
    Returns (note, code): the note left by begin() and the one-time code."""
    if query.get("error"):
        raise SignInError("Sign-in was cancelled.")
    note = _remembered(key, cookie_values, provider["name"], query.get("state"))
    code = query.get("code")
    if note is None or not isinstance(code, str) or not code or len(code) > 2000:
        raise SignInError("That sign-in could not be completed. Start again from the page.")
    return note, code


def exchange(provider, public_url, note, code):
    """Trade the one-time code for who this is. Returns
    ({"provider_id", "name"}, next path). This is the part that calls out."""
    headers = {"Accept": "application/json", "User-Agent": "corkboard"}
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": f"{public_url}/_host/callback/{provider['name']}",
        "client_id": provider["client_id"],
        "client_secret": provider["client_secret"],
        "code_verifier": note.get("v", ""),
    }).encode("ascii")
    token = _fetch_json(urllib.request.Request(
        provider["token_url"], data=form, method="POST",
        headers=dict(headers, **{"Content-Type": "application/x-www-form-urlencoded"}))).get("access_token")
    if not isinstance(token, str) or not token or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
        raise SignInError("The sign-in service did not answer as expected. Try again.")
    profile = _fetch_json(urllib.request.Request(
        provider["userinfo_url"], headers=dict(headers, Authorization=f"Bearer {token}")))
    provider_id = profile.get(provider["id_field"])
    if isinstance(provider_id, bool) or not isinstance(provider_id, (str, int)):
        raise SignInError("The sign-in service did not say who you are. Try again.")
    provider_id = str(provider_id)
    if not provider_id or len(provider_id) > 100 or any(ord(ch) < 33 or ord(ch) > 126 for ch in provider_id):
        raise SignInError("The sign-in service did not say who you are. Try again.")
    name = ""
    for field in provider["name_fields"]:
        candidate = profile.get(field)
        if isinstance(candidate, str):
            name = clean_text(candidate[:400], False)[:60].strip()
            if name:
                break
    return {"provider_id": provider_id, "name": name or f"{provider['label']} user"}, safe_next(note.get("n"))
