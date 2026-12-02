"""The link back at the top right of a page the board writes itself: a rendered
markdown page and the index. It goes where the visitor came from, which is what
the request's Referer says and nothing else.

The Referer is a stranger's text on its way into a page, so what is followed is
narrow: one header, on a request the header parser found no fault in, that is a
plain absolute http or https address with a host and no user name, no longer
than MAX_REFERRER characters, of printable ASCII without a space, quote, angle
bracket or backslash, and not the address of the page being served. The host and
port must be spelled as a browser serialises them, so that a browser goes where
the label says: nothing odd is corrected. On this board the path must be plain
as well (UNPLAIN), so that comparing it with the page's own says where it leads.
The address is never copied: it is written again from its parts, without the
fragment or the scheme's own port. Anything else is as if no Referer had been
sent.
"""

import html
import re
import urllib.parse

from . import signin

MAX_REFERRER = 2000
MAX_HOST_SHOWN = 60
# Anything that is not printable ASCII (a control character, any whitespace, a byte above ~), and
# the printable characters that are refused as well. A browser percent-encodes all of these but '.
UNUSABLE = re.compile(r"""[^!-~]|["'<>\\]""")
# A host, maybe in brackets, and maybe a port. No @, so no user name.
AUTHORITY = re.compile(r"(\[[^\[\]]*\]|[^\[\]:@]+)(?::([0-9]{0,5}))?\Z")
SENT_PORT = re.compile(r"[1-9][0-9]*\Z")  # as a browser writes one
# In a path of this board: an empty segment, an encoded backslash, or a segment . or .. in any spelling.
UNPLAIN = re.compile(r"//|%5c|/(?:\.|%2e){1,2}(?=/|\Z)", re.IGNORECASE)
DEFAULT_PORTS = {"http": 80, "https": 443}
LINK = '<nav class="cb-back"><a href="{href}"{rel}>{label}</a></nav>\n'
HOME = LINK.format(href="/", rel="", label="Back to the board")


def _normal(scheme, host, port):
    """(host in lower case, port or None for the scheme's own), from the two as
    written: what the Referer and the board's own address are compared as."""
    number = int(port) if port else None
    return host.lower(), None if number == DEFAULT_PORTS[scheme] else number


class _Address:
    """An absolute http or https address, in its parts."""

    def __init__(self, scheme, host, port, path, query):
        self.scheme, self.host, self.port, self.path, self.query = scheme, host, port, path, query

    def __str__(self):
        port = "" if self.port is None else f":{self.port}"
        query = f"?{self.query}" if self.query else ""
        return f"{self.scheme}://{self.host}{port}{self.path}{query}"


def _parse(value):
    """value, a Referer, as an _Address, or None if it may not be followed."""
    if len(value) > MAX_REFERRER or UNUSABLE.search(value):
        return None
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in DEFAULT_PORTS:
        return None
    found = AUTHORITY.match(parts.netloc)
    if found is None:
        return None
    host, port = found.groups()
    if not signin.browser_host(host):
        return None
    if port is not None and not (SENT_PORT.match(port) and int(port) <= 65535):
        return None
    return _Address(parts.scheme, *_normal(parts.scheme, host, port), parts.path, parts.query)


def _on_board(found, public_url, host_header):
    """Whether the address is a page of this board: of its public address when
    the host has one configured, and otherwise of the name the request was made
    to, which does not say whether that was by http or https."""
    if public_url:
        parts = urllib.parse.urlsplit(public_url)
        if found.scheme != parts.scheme:
            return False
        written = parts.netloc
    else:
        written = host_header
    here = AUTHORITY.match(written)
    return here is not None and (found.host, found.port) == _normal(found.scheme, *here.groups())


def _served(path, query):
    """(path, query) of the page of this board that is answered for these: no
    path is /, and a pin's name without its slash is sent on to /name/, which
    drops the query."""
    if not path:
        return "/", query
    if path != "/" and path.count("/") == 1:
        return f"{path}/", ""
    return path, query


def link(headers, target, public_url, fallback, sound):
    """(markup, followed) for the page asked for at target, the request's path
    and query. sound is False for a request whose header lines had a fault: the
    parser recorded a defect, or a line held a CR that did not end it. followed
    is True when the link goes where the Referer says, and the reply is then
    this visitor's own. Otherwise the markup is the link to the board's index if
    fallback is true, and nothing if not."""
    sent = headers.get_all("Referer") or []
    # A faulty request may hide a second Referer in what was taken for the body, or have cut the
    # one it shows short, so nothing it says is followed.
    found = _parse(sent[0]) if len(sent) == 1 and sound else None
    here = False
    if found is not None and _on_board(found, public_url, headers.get("Host", "")):
        here = True
        path, _, query = target.partition("#")[0].partition("?")
        if UNPLAIN.search(found.path) or _served(found.path, found.query) == _served(path, query):
            found = None  # not plainly another page, and a link to the page it is on is no use
    if found is None:
        return HOME if fallback else "", False
    label = "Back"
    if not here:
        host = found.host
        if len(host) > MAX_HOST_SHOWN:
            host = "\N{HORIZONTAL ELLIPSIS}" + host[1 - MAX_HOST_SHOWN:]  # the end says whose it is
        label = f"Back to {host}"
    return LINK.format(href=html.escape(str(found)), rel="" if here else ' rel="noreferrer"',
                       label=html.escape(label)), True
