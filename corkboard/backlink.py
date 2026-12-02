"""The link back at the top right of a page the board writes itself: a rendered
markdown page and the index. It goes where the visitor came from, which is what
the request's Referer says and nothing else.

The Referer is a stranger's text on its way into a page, so what is followed is
narrow: one header, on a request the header parser found no fault in, that is a
plain absolute http or https address with a host and no user name, no longer
than MAX_REFERRER characters, of printable ASCII without a space, quote, angle
bracket or backslash, and not the address of the page being served. It is never
copied: the address is written again from its parts, without the fragment.
Anything else is as if no Referer had been sent.
"""

import html
import ipaddress
import re
import urllib.parse

MAX_REFERRER = 2000
MAX_HOST_SHOWN = 60
# Anything that is not printable ASCII (a control character, any whitespace, a byte above ~), and
# the printable characters that are refused as well. A browser percent-encodes all of these but '.
UNUSABLE = re.compile(r"""[^!-~]|["'<>\\]""")
# A host, a DNS name or a bracketed IPv6 address, and maybe a port. No @, so no user name.
AUTHORITY = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(?::([0-9]{0,5}))?\Z")
DEFAULT_PORTS = {"http": 80, "https": 443}
LINK = '<nav class="cb-back"><a href="{href}"{rel}>{label}</a></nav>\n'
HOME = LINK.format(href="/", rel="", label="Back to the board")


def _authority(text):
    """(host in lower case, port or None) of the host[:port] of an address, or None."""
    found = AUTHORITY.match(text)
    if found is None:
        return None
    host, port = found.group(1).lower(), found.group(2)
    if host.startswith("["):
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return None
    elif not host.strip("._-"):
        return None
    if not port:
        return host, None
    return (host, int(port)) if 0 < int(port) <= 65535 else None


class _Address:
    """An absolute http or https address, in its parts."""

    def __init__(self, scheme, host, port, path, query):
        self.scheme, self.host, self.port, self.path, self.query = scheme, host, port, path, query

    @property
    def origin(self):
        return self.scheme, self.host, self.port or DEFAULT_PORTS[self.scheme]

    def __str__(self):
        port = "" if self.port is None else f":{self.port}"
        query = f"?{self.query}" if self.query else ""
        return f"{self.scheme}://{self.host}{port}{self.path}{query}"


def _parse(value):
    """value as an _Address, or None if it may not be followed."""
    if len(value) > MAX_REFERRER or UNUSABLE.search(value):
        return None
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in DEFAULT_PORTS:
        return None
    authority = _authority(parts.netloc)
    if authority is None:
        return None
    return _Address(parts.scheme, *authority, parts.path, parts.query)


def _on_board(found, public_url, host_header):
    """Whether the address is a page of this board: of its public address when
    the host has one configured, and otherwise of the name the request was made
    to, which does not say whether that was by http or https."""
    if public_url:
        board = _parse(public_url)
        return board is not None and found.origin == board.origin
    here = _authority(host_header)
    return here is not None and found.origin[1:] == (here[0], here[1] or DEFAULT_PORTS[found.scheme])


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
        if (found.path or "/", found.query) == (path, query):
            found = None  # a link to the page it is on is no use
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
