"""The HTTP side: routing, the index, static files, and the read gate.

A rendered markdown page and the index carry a link back, chosen for each
request from its Referer (backlink.py); no other reply depends on it.

Every reply carries the security headers. Scripts and styles load only from
this host, pages cannot be framed, and no cross-origin access is offered, except
that /_host/pins.json may be read from the origins host.json names in
listing_origins. The one exception to the script rule is the files of a
sandboxed pin, which may run the script written into them because the same
header puts them outside this site (SANDBOX_CSP).

Three limits keep one slow or greedy client from holding the host:

- a ceiling on simultaneous connections, with new ones dropped while it is hit;
- a deadline for a whole request to arrive, enforced by one watchdog thread,
  so a client cannot stay connected by sending a byte now and then;
- no waiting on a request body the host is not going to use. The reply goes
  out first and the unread body is discarded briefly afterwards.

A client that reads a large reply slowly can still occupy a connection until
the write timeout. Limiting that per visitor is the proxy's job.
"""

import email.errors
import hashlib
import html
import json
import os
import re
import socket
import stat
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import backlink
from . import db
from . import gate
from . import manifest as manifest_module
from . import masthead
from . import signin
from .accounts import Accounts
from .apps import Registry, tag as file_tag
from .store import Refused, Store

CSP = ("default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'self'")
# For the files of a sandboxed pin, and for nothing else. One header does both
# halves: its first directive takes the page out of this site, so the script it
# then allows has no cookie to send and no reply it can read. The page may use
# what is written into its own file and may load nothing from any host. The
# sandbox must never gain allow-same-origin: that would give a page nobody has
# read the standing of every visitor who opens it.
SANDBOX_CSP = ("sandbox allow-scripts allow-downloads; "
               "default-src 'unsafe-inline' 'unsafe-eval' data: blob:; "
               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
HTML = "text/html; charset=utf-8"
PLAIN = "text/plain; charset=utf-8"
MAX_FORM_BYTES = 1024
MAX_PEOPLE = 500
# What the People page can ask for, and how each is logged.
PEOPLE_CHANGES = {"give": "gave reading to", "remove": "took reading and writing from",
                  "write": "gave writing to", "nowrite": "took writing from"}
LENGTH = re.compile(r"[0-9]{1,9}\Z")
# One origin holds neither a comma nor white space: either makes an Origin value a list.
ORIGIN_LIST = re.compile(r"[,\s]")
MAX_EXCHANGES = 8
MAX_JSON_BYTES = 8192
JSON = "application/json"
JSON_UTF8 = "application/json; charset=utf-8"
MAX_LINGER_BYTES = 64 * 1024
LINGER_SECONDS = 1.0
# The theme's fonts. A name carries a digest of its file, so the address may be
# kept for good: a changed file has a new name, which assets/fonts.css names.
# They are read once, as the host starts, and answered from memory (load_fonts).
FONTS = ("fonts/ibm-plex-sans.e2291e842cf5.woff2", "fonts/jetbrains-mono.83c005d49d8a.woff2",
         "fonts/source-serif-4-italic.09147e39b7b7.woff2", "fonts/source-serif-4.f2ea9c12d2fe.woff2")
# What the host serves under /_host/ from its own folder. theme.css is the
# board's look, which its own pages and any ordinary pin share.
ASSETS = {"theme.css": "text/css; charset=utf-8", "host.css": "text/css; charset=utf-8",
          "client.js": "text/javascript; charset=utf-8", **dict.fromkeys(FONTS, "font/woff2")}
ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
# Files sent in front of an asset. theme.css on its own loads nothing, so that a
# sandboxed page may carry a copy; as served it begins with the font faces.
IN_FRONT = {"theme.css": ("fonts.css",)}
CACHE = {"public": "no-cache", "private": "private, no-cache", "none": "no-store",
         "forever": "public, max-age=31536000, immutable"}

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title}</title>
<link rel="stylesheet" href="/_host/theme.css">
<link rel="stylesheet" href="/_host/host.css">
</head>
<body>
<main{wide}>
{body}
</main>
</body>
</html>
"""

PROMPT = """<h1>Access code needed</h1>
{message}<form method="post" action="/_host/enter/{name}">
<label for="code">Access code</label>
<input id="code" name="code" type="password" autocomplete="off" required autofocus>
<button type="submit">Enter</button>
</form>{signin}"""
BOARD_RETURN = '\n<p><a href="/">Back to the board</a></p>'


class Reply(Exception):
    """Raised anywhere in routing to answer the request.

    cache: "public" (any cache may keep it, but must ask again each time),
    "private" (only the visitor's own browser may), "forever" (any cache,
    without asking: only for an address that changes with its contents), or
    "none".
    """

    def __init__(self, status, body="", content_type=PLAIN, headers=(), cache="none", policy=CSP):
        super().__init__(status)
        self.status = status
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.content_type = content_type
        self.headers = list(headers)
        self.cache = cache
        self.policy = policy

    def with_header(self, name, value):
        self.headers.append((name, value))
        return self

    def vary(self, token):
        """Say the reply depends on the request header `token`, once: into the
        first Vary header the reply has, or as a new one. Every Vary field and
        every token in them is looked at, in any case; a `*` is left alone."""
        fields = [position for position, (name, _) in enumerate(self.headers) if name.lower() == "vary"]
        named = {part.strip().lower() for position in fields for part in self.headers[position][1].split(",")}
        if token.lower() in named or "*" in named:
            return self
        if not fields:
            return self.with_header("Vary", token)
        name, value = self.headers[fields[0]]
        self.headers[fields[0]] = (name, f"{value}, {token}")
        return self


NOT_FOUND = "Not found.\n"


def json_reply(status, payload):
    return Reply(status, json.dumps(payload, ensure_ascii=False, separators=(",", ":")), JSON)


def printable(text, limit=400):
    """Text made safe for a log line: no control or non-ASCII characters."""
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in str(text)[:limit])


def _read_font(name):
    """The bytes of the shipped font `name`. Its folder must be a real directory
    and the file a regular file, neither a symbolic link, and its contents must
    have the digest the name carries; OSError or ValueError says what is not so."""
    folder, filename = os.path.split(os.path.join(ASSET_DIR, name))
    try:
        held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as problem:
        raise ValueError(f"its folder is a link, not a directory or unreadable ({problem.strerror})") from None
    try:
        # Opened inside the folder just checked; O_NONBLOCK so a pipe cannot hold up the start.
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=held)
    except OSError as problem:
        raise ValueError(f"it is a link, missing or unreadable ({problem.strerror})") from None
    finally:
        os.close(held)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("it is not a regular file")
        with open(descriptor, "rb", closefd=False) as handle:
            data = handle.read()
    finally:
        os.close(descriptor)
    if hashlib.sha256(data).hexdigest()[:12] != filename.split(".")[-2]:
        raise ValueError("its contents do not match the digest in its name")
    return data


def load_fonts(log):
    """The shipped fonts that are as they should be, as {asset name: bytes}. Any
    other is left out, so it is not found, and the log says why."""
    fonts = {}
    for name in FONTS:
        try:
            fonts[name] = _read_font(name)
        except (OSError, ValueError) as problem:
            why = problem.strerror if isinstance(problem, OSError) else problem
            log(f"font not served: {name}: {why}")
    return fonts


class Host:
    """Everything the handler needs that outlives one request."""

    def __init__(self, apps_dir, data_dir, check_interval=1.0, secure_cookies=True,
                 behind_proxy=False, log=None, read_deadline=10.0, write_timeout=120.0,
                 max_connections=48, config=None):
        sink = log or (lambda line: print(line, file=sys.stderr, flush=True))
        self.log = lambda line: sink(printable(line))
        self.fonts = load_fonts(self.log)
        self.registry = Registry(apps_dir, check_interval=check_interval, log=self.log)
        self.key = gate.load_key(data_dir)
        self.attempts = gate.Attempts()
        self.secure_cookies = secure_cookies
        self.behind_proxy = behind_proxy
        self.read_deadline = read_deadline
        self.write_timeout = write_timeout
        self.max_connections = max_connections
        self.data_dir = data_dir
        config = config or {"public_url": None, "admins": [], "providers": {}}
        self.public_url = config["public_url"]
        # Origins whose pages may read /_host/pins.json from a visitor's browser; none is today's behaviour.
        self.listing_origins = tuple(config.get("listing_origins", ()))
        self.providers = config["providers"]
        self.accounts = Accounts(os.path.join(data_dir, "host.db"), admins=config["admins"])
        # Who is asking: a function from the request handler to a person
        # ({"id", "name", "admin"}) or None. Replaceable, which the tests use.
        self.identify = self._identify
        self.admins = frozenset()  # extra admins by user id
        # Finishing a sign-in makes the host call the provider. Three bounds
        # keep that from being turned against the provider or this host: each
        # visitor may try only so often, each returning visit counts once, and
        # only a few such calls run at a time.
        self.signin_attempts = gate.Attempts(limit=10, window=600, overall_limit=10 ** 9)
        self.exchanges = threading.BoundedSemaphore(MAX_EXCHANGES)
        self._used_states = {}
        self._used_states_lock = threading.Lock()

    def claim_state(self, state):
        """True the first time a sign-in's state value is seen, False after."""
        now = time.monotonic()
        with self._used_states_lock:
            if len(self._used_states) > 20000:
                for key in [key for key, until in self._used_states.items() if until <= now]:
                    del self._used_states[key]
            if self._used_states.get(state, 0) > now:
                return False
            self._used_states[state] = now + signin.LOGIN_SECONDS + 60
            return True

    def _identify(self, handler):
        cookies = handler.headers.get_all("Cookie") or []
        for token in gate.cookie_values(cookies, signin.SESSION_COOKIE)[:2]:
            person = self.accounts.session_user(token)
            if person is not None:
                return person
        return None

    def is_admin(self, person):
        return bool(person.get("admin")) or person["id"] in self.admins

    def store(self, app):
        return Store(os.path.join(self.data_dir, app.name, "app.db"), app.manifest)


def page(title, body, wide=False):
    return PAGE.format(title=html.escape(title), body=body, wide=' class="wide"' if wide else "")


def signin_links(next_path, providers):
    """A link per sign-in provider that comes back to next_path, a path of the
    host's own making."""
    return " ".join(f'<a href="/_host/login/{key}?next={next_path}" class="cb-provider">{html.escape(spec["label"])}</a>'
                    for key, spec in sorted((providers or {}).items()))


def signout_form(next_path):
    return ('<form method="post" action="/_host/signout">'
            f'<input type="hidden" name="next" value="{html.escape(next_path)}">'
            '<button type="submit" class="cb-signout">Sign out</button></form>')


def account_controls(person, providers, next_path):
    if person is not None:
        return ('<span class="cb-pin-name">' + html.escape(person["name"]) + '</span>'
                + signout_form(next_path))
    if not providers:
        return ""
    links = signin_links(next_path, providers)
    return ('<details><summary>Sign in</summary>'
            f'<div class="cb-pin-providers">{links}</div></details>')


def prompt_page(name, message="", providers=None):
    if message:
        message = f'<p class="problem">{html.escape(message)}</p>\n'
    links = signin_links(f"/{name}/", providers)
    signin_line = f'\n<p class="or">Entered it before, or were given access? Sign in: {links}</p>' if links else ""
    return page("Access code needed", PROMPT.format(name=name, message=message, signin=signin_line)
                + BOARD_RETURN)


def signin_page(next_path, providers):
    links = signin_links(next_path, providers)
    how = f"<p>Sign in: {links}</p>" if links else "<p>This board has no sign-in set up.</p>"
    return page("Sign-in needed", "<h1>Sign in to see this page</h1>\n"
                "<p>It is shared with named people only.</p>\n" + how + BOARD_RETURN)


def no_access_page(person):
    return page("No access yet", "<h1>You do not have access to this page yet</h1>\n"
                f"<p>You are signed in as {html.escape(person['name'])}. Whoever shared this page with "
                "you can now give that account access; then load the page again.</p>\n"
                + BOARD_RETURN)


def people_page(people, pins, gone, readers, writers, providers, capped):
    """The admin's page: every account the host has seen against every pin that
    keeps reading or writing to some people. Each button is one small form, so
    a change is one click and needs no script. `gone` names lists whose pin is
    not there now (unpinned, broken or opened up): they are shown so that they
    can be cleared."""
    if not pins and not gone:
        table = "<p>No pin keeps reading or writing to some people, so there is nothing to share yet.</p>"
    elif not people:
        table = "<p>Nobody has signed in yet.</p>"
    else:
        # A column: its name, whether reading and writing are kept to people, whether it is pinned.
        columns = [(pin.name, pin.manifest["read"] != "public", pin.manifest["write"] == "people", True)
                   for pin in pins] + [(name, False, False, False) for name in gone]
        head = "".join(
            f'<th scope="col"><a href="/{pin.name}/">{html.escape(pin.manifest["title"])}</a>'
            f'<span>read: {pin.manifest["read"]}, write: {pin.manifest["write"]}</span></th>' for pin in pins)
        head += "".join(f'<th scope="col">{html.escape(name)} (not pinned)</th>' for name in gone)
        rows = []
        for person in people:
            label = (providers.get(person["provider"]) or {}).get("label", person["provider"])

            def button(name, access, before, word):
                taking = ' class="cb-remove"' if access in ("remove", "nowrite") else ""
                return ('<form method="post" action="/_host/people">'
                        f'<input type="hidden" name="pin" value="{html.escape(name)}">'
                        f'<input type="hidden" name="user" value="{html.escape(person["id"])}">'
                        f'<input type="hidden" name="access" value="{access}">'
                        f'{before}<button type="submit"{taking}>{word}</button></form>')
            cells = []
            for name, reading_kept, writing_kept, here in columns:
                always = person["admin"] and here
                parts = ["admin, always"] if always else []
                if (person["id"], name) in readers:
                    parts.append(button(name, "remove", '<span class="has">&#10003; on the list</span> ', "Remove"))
                elif reading_kept and not always:
                    parts.append(button(name, "give", "", "Give access"))
                if (person["id"], name) in writers:
                    parts.append(button(name, "nowrite", '<span class="has">&#10003; can write</span> ', "Stop"))
                elif writing_kept and not always:
                    parts.append(button(name, "write", "", "Let write"))
                cells.append("<td>" + "".join(parts) + "</td>")
            # Names are chosen by their owners and may repeat: the provider's id
            # (what "admins" in the host's config names) tells two apart.
            rows.append(f'<tr><th scope="row">{html.escape(person["name"])}'
                        f'<span>{html.escape(label)}, id {html.escape(person["provider_id"])}, '
                        f'first seen {html.escape(person["created"][:10])}, '
                        f'last signed in {html.escape(person["last_seen"][:10])}</span></th>'
                        + "".join(cells) + "</tr>")
        table = (f'<div class="people-scroll">\n<table class="people">\n<tr><th scope="col">Account</th>{head}</tr>\n'
                 + "\n".join(rows) + "\n</table>\n</div>")
    note = "<p>Only the most recently seen accounts are shown.</p>\n" if capped else ""
    return page("People", "<h1>People</h1>\n"
                "<p>Everyone who has signed in to this board, against each page that keeps reading or "
                "writing to some people. A change takes effect on that person's next request. Someone "
                "you want to add signs in once first, and then appears here.</p>\n" + note + table
                + '\n<p><a href="/">Back to the board</a></p>', wide=True)


def message_page(title, message):
    return page(title, f'<h1>{html.escape(title)}</h1>\n<p>{html.escape(message)}</p>'
                + BOARD_RETURN)


LOCKS = {"public": "", "code": " <em>access code needed</em>", "people": " <em>sign-in needed</em>"}


def index_page(apps, admin=False, back="", account=""):
    heading = f"<header>\n{back}<h1>Corkboard</h1>\n</header>" if back else "<h1>Corkboard</h1>"
    if account:
        heading = ('<header class="cb-pin-masthead cb-board-masthead">\n'
                   f'<div class="cb-pin-heading">{back}<h1>Corkboard</h1></div>\n'
                   f'<div class="cb-pin-account">{account}</div>\n</header>')
    people = '\n<p><a href="/_host/people">People: who can read which page</a></p>' if admin else ""
    if not apps:
        return page("Corkboard", heading + "\n<p>Nothing is pinned here.</p>" + people)
    items = []
    for app in apps:
        published = app.manifest["published"]
        date = f' <time datetime="{html.escape(published)}">{html.escape(published)}</time>' if published else ""
        items.append(
            f'<li><a href="/{app.name}/">{html.escape(app.manifest["title"])}</a>{date}{LOCKS[app.manifest["read"]]}'
            f'<span>{html.escape(app.manifest["description"])}</span></li>')
    return page("Corkboard", heading + "\n<ul class=\"pins\">\n" + "\n".join(items) + "\n</ul>" + people)


class _HeaderLines:
    """The request's stream while its headers are read. The parser takes a CR on
    its own for the end of a line, and records no defect when what follows reads
    as a header, so that one is noted here."""

    def __init__(self, stream):
        self.stream = stream
        self.bare_cr = False

    def readline(self, limit=-1):
        line = self.stream.readline(limit)
        if b"\r" in line.removesuffix(b"\r\n"):
            self.bare_cr = True
        return line


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.host = self.server.host
        self.timeout = self.host.read_deadline
        self._body_read = False
        self._policy = CSP
        self._person = None
        self._person_known = False
        super().setup()

    def parse_request(self):
        stream = self.rfile
        self.rfile = lines = _HeaderLines(stream)
        try:
            parsed = super().parse_request()
            if parsed and not isinstance(self.headers, self.MessageClass):
                # Newer Pythons hand a request without a version a bare {}, which
                # has none of the methods the rest of this class reads headers with.
                self.headers = self.MessageClass()
            return parsed
        finally:
            self.rfile = stream
            self._bare_cr = lines.bare_cr

    def version_string(self):
        return "corkboard"

    def __getattr__(self, name):
        # Any verb without a method of its own still reaches the router,
        # which answers 405 with the usual headers.
        if name.startswith("do_"):
            return lambda: self._handle(name[3:])
        raise AttributeError(name)

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_POST(self):
        self._handle("POST")

    def end_headers(self):
        self.send_header("Content-Security-Policy", self._policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def log_message(self, format, *args):
        pass  # one line per request is written by _handle and send_error

    def send_error(self, code, message=None, explain=None):
        # The base class calls this for requests it cannot parse.
        self.host.log(f"{self.client_address[0]} unparseable request {code}")
        try:
            self._send(Reply(code, "Bad request.\n"), "GET")
        except OSError:
            pass

    def _client(self):
        """The visitor's address. Behind a proxy: the last entry of the last
        X-Forwarded-For line, which is the one the proxy itself added."""
        if self.host.behind_proxy:
            lines = self.headers.get_all("X-Forwarded-For") or []
            if lines:
                last = lines[-1].rsplit(",", 1)[-1].strip()
                if last:
                    return last
        return self.client_address[0]

    def _path(self):
        return self.path.split("?", 1)[0].split("#", 1)[0]

    def _declared_length(self):
        """Content-Length as a number, or None if absent or not plain digits."""
        value = self.headers.get("Content-Length", "")
        return int(value) if LENGTH.match(value) else None

    def _unread_body(self):
        headers = getattr(self, "headers", None)
        if headers is None or self._body_read:
            return False
        if headers.get("Transfer-Encoding") or headers.get("Content-Length") is None:
            return bool(headers.get("Transfer-Encoding"))
        return self._declared_length() != 0

    def _read_body(self, limit, too_large, no_length):
        """Read a declared body of at most `limit` bytes. The request deadline
        covers the wait for it, and nothing else in the request."""
        if self.headers.get("Transfer-Encoding"):
            raise Reply(400, "Bad request.\n")
        length = self._declared_length()
        if length is None:
            raise no_length
        if length > limit:
            raise too_large
        self.server.start_reading(self.connection)
        try:
            raw = self.rfile.read(length)
        except OSError:
            raw = b""
        finally:
            self.server.done_reading(self.connection)
        self._body_read = True
        if len(raw) != length:  # it stalled or stopped short
            raise Reply(408, "The request did not arrive in time.\n")
        return raw

    def _send(self, reply, method):
        # Every request before HTTP/1.0 is answered as HTTP/1.0: a reply
        # without a status line could carry none of our headers.
        if self.request_version == "HTTP/0.9":
            self.request_version = "HTTP/1.0"
        self.server.done_reading(self.connection)
        # Time allowed to send: a floor, plus what the reply needs at a slow
        # 20 kB/s, so a small reply cannot hold a connection for minutes.
        self.connection.settimeout(min(self.host.write_timeout, 10 + len(reply.body) / 20000))
        self._policy = reply.policy
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        if reply.status != 304:  # it has no body, and a length would be read as the length of what is kept
            self.send_header("Content-Length", str(len(reply.body)))
        self.send_header("Cache-Control", CACHE[reply.cache])
        for name, value in reply.headers:
            self.send_header(name, value)
        self.end_headers()
        if method != "HEAD" and reply.status != 304:
            self.wfile.write(reply.body)
        if self._unread_body():
            self._linger()

    def _linger(self):
        """Close our side, then discard what the client is still sending for a
        moment, so that closing does not reset the connection and lose the reply."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(LINGER_SECONDS)
            until = time.monotonic() + LINGER_SECONDS
            seen = 0
            while seen < MAX_LINGER_BYTES and time.monotonic() < until:
                chunk = self.connection.recv(65536)
                if not chunk:
                    break
                seen += len(chunk)
        except OSError:
            pass

    def _me(self):
        """The signed-in person making this request, or None. Looked up once."""
        if not self._person_known:
            self._person = self.host.identify(self)
            self._person_known = True
        return self._person

    def _passes_gate(self, app):
        """Whether this request may read the pin. An admin, and anyone on the
        pin's list, reads it by being signed in: that is looked up on every
        request and leaves nothing in the browser, so taking someone off the
        list holds from their next request.

        A code is the way in, not what keeps a person in. A browser that
        entered it holds a cookie made from that code, which a new code ends.
        A signed-in person at such a browser goes on the pin's list, and from
        then on a new code is nothing to them."""
        spec = app.manifest
        if spec["read"] == "public":
            return True
        me = self._me()
        if me is not None and (self.host.is_admin(me) or self.host.accounts.reads(me["id"], app.name)):
            return True
        if spec["read"] != "code":
            return False
        if not gate.has_access(self.host.key, app.name, spec["code"], self.headers.get_all("Cookie") or []):
            return False
        if me is not None:
            try:
                self.host.accounts.earn(me["id"], app.name)
            except db.Unavailable:
                pass  # being remembered is a convenience; the code still opens the page
        return True

    def _several_origins(self):
        """Whether this request names more than one Origin, or may: two Origin
        lines, whatever they say; one line holding a list; or a header block
        where a second line may be hidden. That is one with a line the parser
        cannot read as a header, after which it reads none, or with a CR on its
        own, which it takes for the end of a line. The parser's other faults
        are not about a line it lost. A browser sends none of these, and
        nothing is changed for one."""
        sent = self.headers.get_all("Origin") or []
        cut_short = any(isinstance(fault, email.errors.MissingHeaderBodySeparatorDefect)
                        for fault in self.headers.defects)
        return (len(sent) > 1 or any(ORIGIN_LIST.search(value.strip(" \t")) for value in sent)
                or cut_short or self._bare_cr)

    def _from_this_site(self):
        """Whether a change was sent by a page of this host. Browsers always
        name the sending page's origin on such requests; scripts cannot fake it."""
        if self._several_origins():
            return False
        origin = self.headers.get("Origin", "")
        if self.host.public_url:
            return origin.lower() == self.host.public_url.lower()
        parts = urllib.parse.urlsplit(origin)
        here = self.headers.get("Host", "")
        return bool(here) and parts.scheme in ("http", "https") and parts.netloc.lower() == here.lower()

    def _form_from_this_host(self):
        """Whether a form post was sent by a page of this host. The host's own
        no-referrer policy makes a browser name the Origin of a form post as
        "null", so the browser's other statement of where a request came from
        is taken: Sec-Fetch-Site, which no page's script can set. Only
        "same-origin" counts; another host of the same site does not. A
        browser too old to send it is judged by its Origin. Either way a form
        that names several Origins is not taken."""
        site = self.headers.get("Sec-Fetch-Site")
        if site is None:
            return self._from_this_site()
        return site == "same-origin" and not self._several_origins()

    def _back(self, fallback):
        """The link back for this request's page: see backlink.link."""
        return backlink.link(self.headers, self.path, self.host.public_url, fallback,
                             sound=not (self.headers.defects or self._bare_cr))

    def _pin_context(self, next_path, cache):
        back, followed = self._back(fallback=False)
        providers = self.host.providers
        person = self._me() if providers else None
        account = account_controls(person, providers, next_path)
        return back, account, "private" if followed or person is not None else cache

    def _vary_pin_header(self, reply):
        reply.vary("Referer")
        if self.host.providers:
            reply.vary("Cookie")
        return reply

    def _page_not_found(self, cache="none"):
        if self.headers.get("Sec-Fetch-Mode") == "navigate":
            body = message_page("Not found", "This page could not be found.")
            return Reply(404, body, HTML)
        return Reply(404, NOT_FOUND, cache=cache)

    def _holds(self, etag):
        """Whether If-None-Match says the visitor already holds the file or page
        that `etag` names: the tag is among those listed, marked weak or not,
        or the whole field is `*`, which anything there is to be had matches.
        Several lines of the field are one list."""
        field = ",".join(self.headers.get_all("If-None-Match") or []).strip()
        return field == "*" or etag in (part.strip().removeprefix("W/") for part in field.split(","))

    def _query(self):
        """Single-valued query parameters of this request."""
        try:
            pairs = urllib.parse.parse_qs(self.path.partition("?")[2].split("#", 1)[0],
                                          keep_blank_values=True, max_num_fields=12)
        except ValueError:
            return {}
        return {key: values[0] for key, values in pairs.items() if len(values) == 1}

    def _handle(self, method):
        path = self._path()
        # The headers are here. The deadline is re-armed only around reading a
        # body the host wants, so slow work of the host's own is never cut off
        # half-way while it still commits.
        self.server.done_reading(self.connection)
        try:
            self._route(method, path)
            reply = self._page_not_found() if method in ("GET", "HEAD") else Reply(404, NOT_FOUND)
        except Reply as answer:
            reply = answer
            reply.__traceback__ = None  # or the frames that built a large reply stay alive
            del answer
        except Exception as problem:  # never show a visitor why
            self.host.log(f"error {type(problem).__name__} on {method[:12]} {path[:200]}")
            reply = Reply(500, "Something went wrong.\n")
        self.host.log(f"{self._client()[:60]} {method[:12]} {path[:200]} {reply.status}")
        try:
            self._send(reply, method)
        except OSError:
            pass

    # Routing. Each branch ends by raising a Reply; falling through is a 404.

    def _route(self, method, path, reloaded=False):
        if not path.startswith("/"):
            return
        if path == "/":
            self._only(method, "GET", "HEAD")
            me = self._me()
            back, _ = self._back(fallback=False)  # the index has nowhere on the board to go back to
            providers = self.host.providers
            account = account_controls(me, providers, "/")
            reply = Reply(200, index_page(self.host.registry.listed(),
                                          admin=me is not None and self.host.is_admin(me),
                                          back=back, account=account), HTML).vary("Referer")
            if providers or me is not None:
                reply.vary("Cookie")
            raise reply
        if path.startswith("/_host/"):
            self._host_route(method, path[len("/_host/"):])
            return
        if path == "/favicon.ico":  # browsers ask for it unprompted; the host has none
            self._only(method, "GET", "HEAD")
            raise Reply(204, "", cache="public")
        name, slash, rest = path[1:].partition("/")
        app = self.host.registry.get(name)
        if app is None:
            return
        if slash and (rest == "api" or rest.startswith("api/")):
            self._api(method, app, rest[4:])
            return
        self._only(method, "GET", "HEAD")
        if not slash:
            raise Reply(308, "", headers=[("Location", f"/{name}/")], cache="public")
        if app.error is not None:
            raise Reply(503, "This page is unavailable.\n")
        gated = app.manifest["read"] != "public"
        if not self._passes_gate(app):
            if app.manifest["read"] == "code":
                raise Reply(200, prompt_page(name, providers=self.host.providers), HTML)
            me = self._me()
            raise Reply(200, signin_page(f"/{name}/", self.host.providers) if me is None
                        else no_access_page(me), HTML)
        cache = "private" if gated else "public"
        # A 304 carries the policy too: a browser applies its headers to the copy it kept.
        policy = SANDBOX_CSP if app.manifest["sandbox"] else CSP
        rel = rest or "index.html"
        home = f"/{name}/"
        next_path = signin.safe_next(home + rest)
        if next_path == "/":
            next_path = home
        page = app.pages.get(rel)
        if page is not None:
            # Rendered from www/x.md when the folder was loaded, with the manifest it was loaded with.
            back, controls, cache = self._pin_context(next_path, cache)
            link, account = back.encode("utf-8"), controls.encode("utf-8")
            etag = page.etag(link, account)
            status, body = (304, b"") if self._holds(etag) else (200, page.served(link, account))
            reply = Reply(status, body, HTML, headers=[("ETag", etag)], cache=cache, policy=policy)
            raise self._vary_pin_header(reply)
        found = app.files.get(rel)
        if found is None:
            raise self._page_not_found(cache)
        file_path, content_type, etag = found
        try:
            with open(file_path, "rb") as handle:
                current = file_tag(os.fstat(handle.fileno()))
                if current == etag:
                    raise self._pin_file(app, rel, next_path, handle, content_type, etag, cache, policy)
        except OSError:
            raise self._page_not_found(cache) from None
        # A replacement may have a different manifest and sandbox policy. Load it first.
        self.host.registry.expire(name)
        if reloaded:
            raise Reply(503, "This page is being updated. Try again in a moment.\n")
        return self._route(method, path, reloaded=True)

    def _pin_file(self, app, rel, next_path, handle, content_type, etag, cache, policy):
        body = None
        offset = None
        if content_type == HTML:
            if rel not in app.html_header_slots:
                body = handle.read()
                app.html_header_slots[rel] = masthead.slot(body)
            offset = app.html_header_slots[rel]
        sandbox = app.manifest["sandbox"]
        if offset is not None:
            if sandbox:
                header = masthead.sandboxed(next_path, app.manifest["read"] == "people")
            else:
                back, account, cache = self._pin_context(next_path, cache)
                spec = app.manifest
                header = masthead.render(spec["title"], spec["description"], spec["published"], back, account)
            fragment = header.encode("utf-8")
            digest = hashlib.sha256(etag.encode("ascii") + b"\0" + fragment).hexdigest()
            etag = f'"html-{digest}"'
        held = self._holds(etag)
        if held:
            body = b""
        else:
            if body is None:
                body = handle.read()
            if offset is not None:
                body = body[:offset] + fragment + body[offset + len(masthead.MARKER):]
        reply = Reply(304 if held else 200, body, content_type,
                      headers=[("ETag", etag)], cache=cache, policy=policy)
        return self._vary_pin_header(reply) if offset is not None and not sandbox else reply

    # The data API. Every reply is JSON and none is cached.

    def _api(self, method, app, rest):
        if app.error is not None:
            raise json_reply(503, {"error": "This page is unavailable."})
        spec = app.manifest
        if not self._passes_gate(app):
            if spec["read"] == "code":
                raise json_reply(401, {"error": "This page needs its access code.", "needs": "code"})
            if self._me() is None:
                raise json_reply(401, {"error": "Sign in to see this page.", "needs": "signin"})
            raise json_reply(403, {"error": "You do not have access to this page yet."})
        parts = rest.split("/")
        store = self.host.store(app)
        try:
            if parts == ["state"]:
                self._only(method, "GET")
                me = self._me()
                records = store.state()
                names = self.host.accounts.names(
                    row["owner"] for rows in records.values() for row in rows)
                for rows in records.values():
                    for row in rows:
                        row["mine"] = me is not None and row["owner"] == me["id"]
                        row["owner_name"] = names.get(row["owner"])
                raise json_reply(200, {
                    "app": manifest_module.public(spec),
                    "me": None if me is None else {"id": me["id"], "name": me["name"]},
                    "can_write": me is not None and self._may_write(app, me),
                    "providers": [{"name": key, "label": provider["label"]}
                                  for key, provider in sorted(self.host.providers.items())],
                    "records": records})
            if len(parts) == 1 and parts[0] in spec["collections"]:
                self._only(method, "POST")
                me = self._writer(app)
                body = self._json_body()
                made = store.create(parts[0], body.get("data"), owner=me["id"], parent=body.get("parent"))
                raise json_reply(201, dict(made, mine=True))
            if len(parts) == 2 and parts[0] in spec["collections"]:
                self._only(method, "PATCH", "DELETE")
                me = self._writer(app)
                admin = self.host.is_admin(me)
                if method == "DELETE":
                    store.delete(parts[0], parts[1], actor=me["id"], admin=admin)
                    raise json_reply(200, {"removed": parts[1]})
                body = self._json_body()
                changed = store.update(parts[0], parts[1], body.get("data"), actor=me["id"], admin=admin)
                raise json_reply(200, dict(changed, mine=changed["owner"] == me["id"]))
        except Refused as refusal:
            raise json_reply(refusal.status, {"error": refusal.message}) from None

    def _may_write(self, app, me):
        """Whether this signed-in person, who can read the pin, may write on it."""
        write = app.manifest["write"]
        if write == "people":
            return self.host.is_admin(me) or self.host.accounts.writes(me["id"], app.name)
        return write == "signin"

    def _writer(self, app):
        """The signed-in person making a change, or a refusal."""
        if app.manifest["write"] == "none":
            raise json_reply(403, {"error": "This page does not take entries."})
        if not self._from_this_site():
            raise json_reply(403, {"error": "That request did not come from this site."})
        me = self._me()
        if me is None:
            raise json_reply(401, {"error": "Sign in to do that.", "needs": "signin"})
        if not self._may_write(app, me):
            raise json_reply(403, {"error": "This page takes entries only from people its owner has named."})
        return me

    def _json_body(self):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != JSON:
            raise json_reply(415, {"error": "Send JSON."})
        raw = self._read_body(MAX_JSON_BYTES, json_reply(413, {"error": "That is too large."}),
                              json_reply(411, {"error": "Length required."}))

        def refuse_constant(name):
            raise ValueError(name)
        try:
            body = json.loads(raw.decode("utf-8"), parse_constant=refuse_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise json_reply(400, {"error": "That is not valid JSON."}) from None
        if not isinstance(body, dict):
            raise json_reply(400, {"error": "Send a JSON object."})
        return body

    def _only(self, method, *allowed):
        if method not in allowed:
            raise Reply(405, "Method not allowed.\n", headers=[("Allow", ", ".join(allowed))])

    def _host_route(self, method, rest):
        if rest in FONTS:
            data = self.host.fonts.get(rest)
            if data is None:
                return
            self._only(method, "GET", "HEAD")
            raise Reply(200, data, ASSETS[rest], cache="forever")
        if rest in ASSETS:
            self._only(method, "GET", "HEAD")
            parts = []
            for name in (*IN_FRONT.get(rest, ()), rest):
                with open(os.path.join(ASSET_DIR, name), "rb") as handle:
                    parts.append(handle.read())
            raise Reply(200, b"".join(parts), ASSETS[rest], cache="public")
        if rest == "pins.json":
            # The index page as data. It asks for no cookie, and it says what the index says to every
            # visitor. It is read by pages on this site and, only from the origins host.json names in
            # listing_origins, by a script in a visitor's browser: this is the one address that is.
            self._only(method, "GET", "HEAD")
            reply = Reply(200, self.host.registry.listing(self.host.public_url or ""), JSON_UTF8)
            if self.host.listing_origins:
                reply.vary("Origin")
                sent = self.headers.get_all("Origin") or []
                # Exactly equal, and said once. A request the header parser recorded a defect in may hide
                # a second Origin in what it took for the body, so it is granted nothing.
                if len(sent) == 1 and not self.headers.defects and sent[0] in self.host.listing_origins:
                    reply.with_header("Access-Control-Allow-Origin", sent[0])
            raise reply
        if rest.startswith("enter/"):
            self._enter(method, rest[len("enter/"):])
        if rest == "people":
            self._people(method)
            return
        if rest.startswith("login/"):
            provider = self.host.providers.get(rest[len("login/"):])
            if provider is None:
                return
            self._only(method, "GET")
            location, note = signin.begin(provider, self.host.key, self.host.public_url,
                                          self._query().get("next"), self.host.secure_cookies)
            raise Reply(303, "", headers=[("Location", location), ("Set-Cookie", note)])
        if rest.startswith("callback/"):
            provider = self.host.providers.get(rest[len("callback/"):])
            if provider is None:
                return
            self._only(method, "GET")
            forget = ("Set-Cookie", signin.cookie(signin.LOGIN_COOKIE, "", 0, "/_host/",
                                                  self.host.secure_cookies))
            notes = gate.cookie_values(self.headers.get_all("Cookie") or [], signin.LOGIN_COOKIE)

            def stop(status, message):
                return Reply(status, message_page("Sign-in did not finish", message), HTML, headers=[forget])
            try:
                note, code = signin.returning(provider, self.host.key, notes, self._query())
            except signin.SignInError as problem:
                raise stop(400, str(problem)) from None
            who = (gate.client_key(self._client()), "sign-in")
            if self.host.signin_attempts.blocked(who):
                raise stop(429, "Too many sign-in attempts. Try again in a few minutes.")
            self.host.signin_attempts.failed(who)  # every attempt counts, good or bad
            if not self.host.claim_state(note["s"]):
                raise stop(400, "That sign-in was already used. Start again from the page.")
            if not self.host.exchanges.acquire(blocking=False):
                raise stop(503, "Sign-in is busy just now. Try again in a moment.")
            try:
                profile, next_path = signin.exchange(provider, self.host.public_url, note, code)
            except signin.SignInError as problem:
                raise stop(400, str(problem)) from None
            finally:
                self.host.exchanges.release()
            person, token = self.host.accounts.sign_in(
                provider["name"], profile["provider_id"], profile["name"])
            self.host.log(f"signed in: {person['id']} through {provider['name']}")
            session = signin.cookie(signin.SESSION_COOKIE, token, signin.SESSION_SECONDS, "/",
                                    self.host.secure_cookies)
            raise Reply(303, "", headers=[("Location", next_path), ("Set-Cookie", session), forget])
        if rest == "logout":
            self._only(method, "POST")
            if not self._from_this_site():
                raise json_reply(403, {"error": "That request did not come from this site."})
            raise self._logout(json_reply(200, {"signed_out": True}))
        if rest == "signout":
            self._only(method, "GET", "HEAD", "POST")
            if method != "POST":
                next_path = signin.safe_next(self._query().get("next"))
                if self._me() is None:
                    raise Reply(200, message_page("Signed out", "You are signed out of Corkboard."), HTML)
                body = ('<h1>Sign out of Corkboard?</h1>' + signout_form(next_path)
                        + f'<p><a href="{html.escape(next_path)}">Cancel</a></p>')
                raise Reply(200, page("Sign out", body), HTML)
            if not self._form_from_this_host():
                raise Reply(403, "That request did not come from this site.\n")
            next_path = signin.safe_next(self._form_value("next"))
            raise self._logout(Reply(303, "", headers=[("Location", next_path)]))

    def _logout(self, reply):
        me = self._me()
        for token in gate.cookie_values(self.headers.get_all("Cookie") or [], signin.SESSION_COOKIE)[:2]:
            self.host.accounts.sign_out(token)
        reply.with_header("Set-Cookie", signin.cookie(signin.SESSION_COOKIE, "", 0, "/", self.host.secure_cookies))
        # Clear access-code cookies too, so the next person at this browser does not inherit them.
        for pin in (self.host.accounts.reads_of(me["id"]) if me else []):
            reply.with_header("Set-Cookie", signin.cookie(
                gate.cookie_name(pin), "", 0, f"/{pin}/", self.host.secure_cookies))
        return reply

    def _enter(self, method, name):
        app = self.host.registry.get(name)
        if app is None or app.error is not None or app.manifest["read"] != "code":
            return
        self._only(method, "POST")
        # The code, not the origin, is what lets a visitor in; several Origins are refused as for any change.
        if self._several_origins():
            raise Reply(403, "That request did not come from this site.\n")
        code = self._form_value("code")
        attempts = self.host.attempts
        who = (gate.client_key(self._client()), name)
        if attempts.blocked(who) or attempts.blocked(("*", name), attempts.overall_limit):
            raise Reply(429, prompt_page(name, "Too many wrong codes. Try again later.",
                                         self.host.providers), HTML)
        if code is None or not gate.code_matches(code, app.manifest["code"]):
            attempts.failed(who)
            attempts.failed(("*", name))
            raise Reply(403, prompt_page(name, "That code is not right.", self.host.providers), HTML)
        cookie = gate.set_cookie(self.host.key, name, app.manifest["code"],
                                 self.host.secure_cookies)
        raise Reply(303, "", headers=[("Location", f"/{name}/"), ("Set-Cookie", cookie)])

    def _people(self, method):
        """The admin's page of who reads and who writes which pin, and the
        changes it sends."""
        self._only(method, "GET", "HEAD", "POST")
        me = self._me()
        if me is None and method != "POST":
            raise Reply(200, signin_page("/_host/people", self.host.providers), HTML)
        if me is None or not self.host.is_admin(me):
            return  # as if there were no such page
        pins = self.host.registry.kept()
        accounts = self.host.accounts
        if method != "POST":
            readers, writers = accounts.readers(), accounts.writers()
            listed = readers | writers
            # Whoever is on a list stays on the page however many signed in since.
            people = accounts.people(MAX_PEOPLE, also={user for user, _ in listed})
            for person in people:
                person["admin"] = self.host.is_admin(person)
            gone = sorted({pin for _, pin in listed} - {app.name for app in pins})
            raise Reply(200, people_page(people, pins, gone, readers, writers, self.host.providers,
                                         capped=len(people) >= MAX_PEOPLE), HTML)
        if not self._form_from_this_host():
            raise Reply(403, "That request did not come from this site.\n")
        form = self._form("pin", "user", "access")
        pin, user, access = form["pin"], form["user"], form["access"]
        refusal = Reply(400, "That is not a change this page offers.\n")
        if pin is None or user is None or access not in PEOPLE_CHANGES:
            raise refusal
        spec = next((app.manifest for app in pins if app.name == pin), None)
        # Taking back is always allowed, also from the list of a pin that is gone.
        if access == "remove":
            accounts.unshare(user, pin)
        elif access == "nowrite":
            accounts.stop_write(user, pin)
        elif access == "give":
            if spec is None or spec["read"] == "public" or not accounts.share(user, pin):
                raise refusal
        else:
            if spec is None or spec["write"] != "people" or not accounts.let_write(user, pin):
                raise refusal
            if spec["read"] != "public":
                accounts.share(user, pin)  # whoever may write may read
        self.host.log(f"people: {me['id']} {PEOPLE_CHANGES[access]} {user} on {pin}")
        raise Reply(303, "", headers=[("Location", "/_host/people")])

    def _form(self, *fields):
        """The single value of each named form field, None where absent or repeated."""
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/x-www-form-urlencoded":
            raise Reply(415, "Unsupported content type.\n")
        raw = self._read_body(MAX_FORM_BYTES, Reply(413, "Too large.\n"), Reply(411, "Length required.\n"))
        try:
            values = urllib.parse.parse_qs(raw.decode("utf-8"), keep_blank_values=True,
                                           strict_parsing=bool(raw), max_num_fields=4)
        except ValueError:
            values = {}
        return {field: values[field][0] if len(values.get(field, [])) == 1 else None for field in fields}

    def _form_value(self, field):
        return self._form(field)[field]


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, address, host):
        self.host = host
        self._slots = threading.BoundedSemaphore(host.max_connections)
        self._reading = {}
        self._reading_lock = threading.Lock()
        self._stopping = threading.Event()
        self._last_busy_log = 0.0
        super().__init__(address, Handler)
        threading.Thread(target=self._watch, daemon=True).start()

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            now = time.monotonic()
            if now - self._last_busy_log > 10:
                self._last_busy_log = now
                self.host.log(f"busy: {self.host.max_connections} connections open, dropping new ones")
            self.shutdown_request(request)
            return
        with self._reading_lock:
            self._reading[request] = time.monotonic() + self.host.read_deadline
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.done_reading(request)
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.done_reading(request)
            self._slots.release()

    def start_reading(self, request):
        """The host is about to wait for more of this request."""
        with self._reading_lock:
            self._reading[request] = time.monotonic() + self.host.read_deadline

    def done_reading(self, request):
        """What the host was waiting for has arrived (or the connection is over)."""
        with self._reading_lock:
            self._reading.pop(request, None)

    def _watch(self):
        """Cut off connections whose request has not fully arrived in time."""
        pause = max(0.02, min(0.5, self.host.read_deadline / 5))
        while not self._stopping.wait(pause):
            now = time.monotonic()
            with self._reading_lock:
                late = [request for request, deadline in self._reading.items() if deadline <= now]
                for request in late:
                    del self._reading[request]
            for request in late:
                try:
                    request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def handle_error(self, request, client_address):
        problem = sys.exc_info()[1]
        self.host.log(f"{client_address[0]} connection ended: {type(problem).__name__}")

    def server_close(self):
        self._stopping.set()
        super().server_close()


def make_server(host, bind, port):
    return Server((bind, port), host)
