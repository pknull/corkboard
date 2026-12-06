"""The link back at the top right of a page the board writes: a rendered markdown
page and the index. Where it goes is decided for each request from its Referer,
which is a stranger's text on its way into a page, so what is refused is tested
by the bytes: a refused Referer is answered exactly as no Referer is."""

import html
import os
import re
import socket
import time
import urllib.parse
from unittest import mock

from corkboard import apps, markdown, signin
from corkboard.accounts import Accounts
from corkboard.server import ASSET_DIR, CSP
from tests.support import write_app
from tests.test_markdown import ALLOWED_ELEMENTS, outside_the_allowed
from tests.test_server import ServerCase

PAGE, INDEX = "/post/", "/"
BOTH = (PAGE, INDEX)
CODE = "dice-and-tea"
BOARD_LINK = b'<a href="/" class="cb-pin-board">Corkboard</a>'
OTHER = "https://other.example.org/"
BODY = "# Legacy\n\nThe *first* post.\n"
# What the board's own frame adds to the elements and attributes a rendered body may hold.
FRAME = {"html": {"lang"}, "head": set(), "meta": {"charset", "name", "content"}, "title": set(),
         "link": {"rel", "href"}, "body": set(), "main": set(), "article": set(), "header": {"class"},
         "time": {"datetime"}, "nav": {"class"}, "p": {"class"}, "a": {"href", "title", "rel", "class"},
         "div": {"class"},
         "ul": {"class"}, "span": set()}

# Each is a value of one Referer header, as bytes on the wire. Every one is refused.
REFUSED = {
    "null": b"null",
    "empty": b"",
    "javascript": b"javascript:alert(document.domain)",
    "javascript with slashes": b"javascript://other.example.org/%0Aalert(1)",
    "data": b"data:text/html,zzmarker",
    "file": b"file://other.example.org/etc/zzmarker",
    "ftp": b"ftp://other.example.org/zzmarker",
    "scheme-relative": b"//other.example.org/zzmarker",
    "path only": b"/zzmarker",
    "no slashes": b"https:other.example.org/zzmarker",
    "no host": b"https:///zzmarker",
    "port only": b"https://:8443/zzmarker",
    "user and password": b"https://zzuser:zzword@other.example.org/zzmarker",
    "user": b"https://zzuser@other.example.org/zzmarker",
    "empty userinfo": b"https://@other.example.org/zzmarker",
    "double quote": b'https://other.example.org/zzmarker"onclick=',
    "single quote": b"https://other.example.org/zzmarker'onclick=",
    "less than": b"https://other.example.org/zzmarker<script",
    "greater than": b"https://other.example.org/zzmarker>text",
    "space": b"https://other.example.org/zz marker",
    "trailing space": b"https://other.example.org/zzmarker ",
    "tab": b"https://other.example.org/zz\tmarker",
    "CR": b"https://other.example.org/zzmarker\rzztail",
    "CR then what reads as a header": b"https://other.example.org/zzmarker\rX-Zz: zztail",
    "LF": b"https://other.example.org/zzmarker\nzztail",
    "folded line": b"https://other.example.org/zzmarker\r\n zztail",
    "NUL": b"https://other.example.org/zz\x00marker",
    "vertical tab": b"https://other.example.org/zz\x0bmarker",
    "DEL": b"https://other.example.org/zz\x7fmarker",
    "backslash": b"https://other.example.org\\zzmarker",
    "raw non-ASCII host, UTF-8": "https://bücher.example.org/zzmarker".encode("utf-8"),
    "raw non-ASCII host, one byte": b"https://b\xfccher.example.org/zzmarker",
    "raw non-ASCII path": "https://other.example.org/zzmarkeré".encode("utf-8"),
    "no-break space": b"https://other.example.org/zzmarker\xa0",
    "percent-encoded host": b"https://oth%65r.example.org/zzmarker",
    "host of dots": b"https://.../zzmarker",
    "bad IPv6": b"https://[zzmarker]/",
    "IPv6 with a zone": b"https://[fe80::1%25eth0]/zzmarker",
    "unclosed bracket": b"https://[::1/zzmarker",
    "text after a bracket": b"https://[::1]zzmarker/",
    "port not a number": b"https://other.example.org:zzmarker/",
    "port too large": b"https://other.example.org:65536/zzmarker",
    "port zero": b"https://other.example.org:0/zzmarker",
    "2001 characters": b"https://other.example.org/" + b"z" * (2001 - 26),
}


def back(href, label, rel=True):
    """The link as the page writes it."""
    return ('<nav class="cb-back"><a href="%s"%s>%s</a></nav>\n'
            % (href, ' rel="noreferrer"' if rel else "", label)).encode("utf-8")


class BackCase(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "post", {"title": "Legacy & lore", "listed": True, "published": "2026-08-09"},
                  {"index.md": BODY, "more.md": "More."})
        self.here = f"http://127.0.0.1:{self.port}"

    def fetch(self, path, referer=None, headers=None, method="GET"):
        sent = dict(headers or {})
        if referer is not None:
            sent["Referer"] = referer
        return self.request(method, path, headers=sent)

    def wire(self, data):
        """Exactly these bytes over a socket, and the whole of the reply."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(data)
            reply = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                reply += chunk
        head, _, body = reply.partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            name = name.lower()
            headers[name] = headers[name] + "\n" + value.strip() if name in headers else value.strip()
        return int(lines[0].split()[1]), headers, body

    def raw(self, path, *lines):
        """A GET of path with these header lines, as bytes."""
        start = [f"GET {path} HTTP/1.1".encode(), f"Host: 127.0.0.1:{self.port}".encode()]
        return self.wire(b"\r\n".join(start + list(lines)) + b"\r\n\r\n")

    def link_of(self, body):
        found = re.findall(rb'<nav class="cb-back">.*?</nav>\n', body, re.DOTALL)
        self.assertLessEqual(len(found), 1, found)
        return found[0] if found else None

    def assert_none_given(self, path, got):
        """The reply is the one a request with no Referer gets, byte for byte."""
        status, headers, body = got
        _, plain, wanted = self.fetch(path)
        self.assertEqual(status, 200)
        self.assertEqual(body, wanted)
        self.assertIsNone(self.link_of(body))
        self.assertEqual(headers["vary"], "Referer")
        self.assertEqual(headers["cache-control"], "no-cache" if path == PAGE else "no-store")
        for reply in (headers, plain):
            reply.pop("date", None)
        self.assertEqual(headers, plain)


class PlaceTests(BackCase):
    def test_the_page_has_the_link_at_the_top_of_its_header_and_none_at_the_bottom(self):
        body = self.fetch(PAGE)[2]
        self.assertIn(b'<header class="cb-pin-masthead">\n<div class="cb-pin-heading">\n'
                      + BOARD_LINK + b"\n<h1>Legacy &amp; lore</h1>", body)
        self.assertNotIn(b"<footer", body)
        self.assertEqual(body.count(BOARD_LINK), 1)
        self.assertTrue(body.endswith(b"</article>\n</main>\n</body>\n</html>\n"))

    def test_the_index_has_it_above_its_heading(self):
        body = self.fetch(INDEX, OTHER)[2]
        self.assertIn(b"<main>\n<header>\n" + back(OTHER, "Back to other.example.org")
                      + b"<h1>Corkboard</h1>\n</header>\n", body)
        self.assertNotIn(b"<footer", body)

    def test_an_empty_board_s_index_has_it_too(self):
        os.rename(os.path.join(self.apps, "post"), os.path.join(self.root, "post"))
        body = self.fetch(INDEX, OTHER)[2]
        self.assertIn(b"Nothing is pinned here.", body)
        self.assertEqual(self.link_of(body), back(OTHER, "Back to other.example.org"))

    def test_the_theme_places_it_and_the_page_adds_no_style_or_script(self):
        with open(os.path.join(ASSET_DIR, "theme.css"), encoding="utf-8") as handle:
            theme = handle.read()
        self.assertRegex(theme, r"\.cb-back \{[^}]*text-align: right;")
        for path in BOTH:
            _, headers, body = self.fetch(path, OTHER)
            self.assertIn(b'class="cb-back"', body)
            self.assertIn(b'<link rel="stylesheet" href="/_host/theme.css">', body)
            self.assertNotIn(b"style=", body)
            self.assertNotIn(b"<style", body)
            self.assertNotIn(b"<script", body)
            self.assertEqual(headers["content-security-policy"], CSP)
            self.assertEqual(headers["referrer-policy"], "no-referrer")

    def test_the_whole_page_passes_the_parser_s_safety_test(self):
        hostile = "https://other.example.org/a;b?x=1&y=%22%3E&amp;z={|}^`$(1)!*+,:@[]"
        for path in BOTH:
            with self.subTest(path):
                page = self.fetch(path, hostile)[2].decode("utf-8")
                self.assertIn('class="cb-back"', page)
                doctype, rest = page.split("\n", 1)
                self.assertEqual(doctype, "<!doctype html>")
                with mock.patch.dict(ALLOWED_ELEMENTS, FRAME):
                    self.assertEqual(outside_the_allowed(rest), [])


class MastheadTests(BackCase):
    def setUp(self):
        super().setUp()
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"))
        self.host.providers = {"fake": {"name": "fake", "label": "Fake sign-in"}}
        write_app(self.apps, "masthead", {"title": "Field & notes", "description": "Summary <one>",
                                         "published": "2026-08-09"},
                  {"index.md": "Home.", "notes/more.md": "More."})

    def test_board_title_summary_and_signin_are_in_header_order(self):
        _, _, body = self.fetch("/masthead/notes/more.html?discard=1", OTHER)
        header = body.partition(b'<header class="cb-pin-masthead">')[2].partition(b"</header>")[0]
        items = (b'<a href="/" class="cb-pin-board">Corkboard</a>', b"<h1>Field &amp; notes</h1>",
                 b"Summary &lt;one&gt;", b'<time datetime="2026-08-09">', b"<summary>Sign in</summary>",
                 b'href="/_host/login/fake?next=/masthead/notes/more.html"')
        positions = [header.index(item) for item in items]
        self.assertEqual(positions, sorted(positions))
        self.assertIn(back(OTHER, "Back to other.example.org"), header)
        self.assertNotIn(b"discard=1", header)

    def test_signed_in_header_is_private_and_cannot_validate_for_a_guest(self):
        path = "/masthead/"
        _, guest, body = self.fetch(path)
        self.assertIn(b"<summary>Sign in</summary>", body)
        _, token = self.host.accounts.sign_in("fake", "1", "Mara <Reader>")
        cookie = f"{signin.SESSION_COOKIE}={token}"
        status, signed_in, body = self.fetch(path, headers={"Cookie": cookie, "If-None-Match": guest["etag"]})
        self.assertEqual(status, 200)
        self.assertIn(b"Mara &lt;Reader&gt;", body)
        self.assertNotIn(b"<summary>Sign in</summary>", body)
        self.assertIn(b'<form method="post" action="/_host/signout">', body)
        self.assertIn(b'type="submit" class="cb-signout">Sign out</button>', body)
        self.assertEqual(signed_in["cache-control"], "private, no-cache")
        for headers in (guest, signed_in):
            self.assertEqual(set(headers["vary"].split(", ")), {"Referer", "Cookie"})
        status, headers, body = self.fetch(path, headers={"Cookie": cookie, "If-None-Match": signed_in["etag"]})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(headers["vary"], signed_in["vary"])
        status, _, body = self.fetch(path, headers={"If-None-Match": signed_in["etag"]})
        self.assertEqual(status, 200)
        self.assertNotIn(b"Mara", body)

    def test_pin_summary_stays_behind_the_access_gate(self):
        write_app(self.apps, "named", {"title": "Private title", "description": "Secret summary", "read": "people"},
                  {"index.md": "Secret body."})
        _, _, body = self.fetch("/named/")
        self.assertIn(b"Sign-in needed", body)
        for private_text in (b"Private title", b"Secret summary", b"Secret body"):
            self.assertNotIn(private_text, body)

    def test_index_shows_the_current_account_or_signin(self):
        _, guest, body = self.get("/")
        self.assertIn(b'<div class="cb-pin-account"><details><summary>Sign in</summary>', body)
        self.assertIn(b'href="/_host/login/fake?next=/"', body)
        _, token = self.host.accounts.sign_in("fake", "1", "Mara")
        _, signed_in, body = self.get("/", f"{signin.SESSION_COOKIE}={token}")
        self.assertIn(b'<div class="cb-pin-account"><span class="cb-pin-name">Mara</span>', body)
        self.assertIn(b'type="submit" class="cb-signout">Sign out</button>', body)
        self.assertNotIn(b"<summary>Sign in</summary>", body)
        for headers in (guest, signed_in):
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(set(headers["vary"].split(", ")), {"Cookie", "Referer"})

    def test_signout_confirmation_is_read_only_and_form_requires_same_origin(self):
        path = "/masthead/notes/more.html"
        _, token = self.host.accounts.sign_in("fake", "1", "Mara")
        cookie = f"{signin.SESSION_COOKIE}={token}"
        status, headers, body = self.get(f"/_host/signout?next={path}", cookie)
        self.assertEqual(status, 200)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIn(f'href="{path}">Cancel</a>'.encode(), body)
        self.assertIn(b"Mara", self.get(path, cookie)[2])
        form = {"Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": "null"}
        form_body = urllib.parse.urlencode({"next": path})
        refused = self.request("POST", "/_host/signout", form_body, {**form, "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(refused[0], 403)
        self.assertIn(b"Mara", self.get(path, cookie)[2])
        status, headers, _ = self.request("POST", "/_host/signout", form_body,
                                          {**form, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual((status, headers["location"]), (303, path))
        self.assertIn("Max-Age=0", headers["set-cookie"])
        self.assertNotIn(b"Mara", self.get(path, cookie)[2])


class UsableTests(BackCase):
    def check(self, referer, href, label, rel=True, paths=BOTH):
        for path in paths:
            with self.subTest(path=path, referer=referer[:80]):
                status, headers, body = self.fetch(path, referer)
                self.assertEqual(status, 200)
                self.assertEqual(self.link_of(body), back(href, label, rel))
                self.assertEqual(headers["vary"], "Referer")
                self.assertEqual(headers["cache-control"], "private, no-cache" if path == PAGE else "no-store")

    def test_another_site_s_origin(self):
        self.check(OTHER, OTHER, "Back to other.example.org")

    def test_an_origin_with_no_slash(self):
        self.check("http://other.example.org", "http://other.example.org", "Back to other.example.org")

    def test_another_site_with_a_path_and_a_query_drops_the_fragment(self):
        self.check("https://other.example.org/notes/list?tag=a&n=2#part",
                   "https://other.example.org/notes/list?tag=a&amp;n=2", "Back to other.example.org")

    def test_the_address_is_rebuilt_from_its_parts(self):
        self.check("HTTPS://other.example.org:443/A/B?C=D#", "https://other.example.org/A/B?C=D",
                   "Back to other.example.org")

    def test_another_page_on_this_board(self):
        for target in (f"{self.here}/shelf/", f"{self.here}/post/more.html"):
            self.check(target, target, "Back", rel=False)
        self.check(f"{self.here}/", f"{self.here}/", "Back", rel=False, paths=(PAGE,))
        self.check(f"{self.here}/post/", f"{self.here}/post/", "Back", rel=False, paths=(INDEX,))

    def test_the_same_page_with_another_query_is_another_address(self):
        self.check(f"{self.here}/?tag=a", f"{self.here}/?tag=a", "Back", rel=False, paths=(INDEX,))
        self.check(f"{self.here}/post/?v=2", f"{self.here}/post/?v=2", "Back", rel=False, paths=(PAGE,))

    def test_another_port_of_this_host_is_another_site(self):
        other = f"http://127.0.0.1:{self.port + 1 if self.port < 65535 else 1}/"
        self.check(other, other, "Back to 127.0.0.1")

    def test_a_link_to_the_page_itself_is_none(self):
        itself = {PAGE: (f"{self.here}/post/", f"{self.here}/post/#part", f"HTTP://127.0.0.1:{self.port}/post/"),
                  INDEX: (f"{self.here}/", self.here, f"{self.here}/#part", f"{self.here}/?")}
        for path, referers in itself.items():
            for referer in referers:
                with self.subTest(path=path, referer=referer):
                    self.assert_none_given(path, self.fetch(path, referer))

    def test_a_page_asked_for_with_a_query_is_itself_with_that_query(self):
        got = self.fetch("/post/?v=2", f"{self.here}/post/?v=2")
        self.assertIsNone(self.link_of(got[2]))
        self.assertIn(BOARD_LINK, got[2])
        got = self.fetch("/post/?v=2", f"{self.here}/post/")
        self.assertEqual(self.link_of(got[2]), back(f"{self.here}/post/", "Back", rel=False))

    def test_no_referer(self):
        for path in BOTH:
            status, headers, body = self.fetch(path)
            self.assertEqual(status, 200)
            self.assertIsNone(self.link_of(body))
            self.assertEqual(BOARD_LINK in body, path == PAGE)
            self.assertEqual(headers["vary"], "Referer")
            self.assertEqual(headers["cache-control"], "no-cache" if path == PAGE else "no-store")

    def test_percent_encoded_characters_stay_encoded(self):
        written = "https://other.example.org/a%22b%27c%3Cd%3Ee%20f%09g%0Dh%0Ai%00j%5Ck?q=%22%3C%3E%20"
        self.check(written, written, "Back to other.example.org")

    def test_an_international_host_in_punycode(self):
        self.check("https://xn--bcher-kva.example.org/", "https://xn--bcher-kva.example.org/",
                   "Back to xn--bcher-kva.example.org")

    def test_the_ipv6_loopback_host(self):
        self.check("http://[::1]:8080/x", "http://[::1]:8080/x", "Back to [::1]")

    def test_a_port_is_kept_in_the_address_and_left_off_the_label(self):
        self.check("https://other.example.org:8443/x", "https://other.example.org:8443/x",
                   "Back to other.example.org")

    def test_a_long_host_shows_its_last_characters_sixty_in_all(self):
        host = "a" * 70 + ".other.example.org"
        shown = "…" + host[-59:]
        self.assertEqual(len(shown), 60)
        self.check(f"https://{host}/", f"https://{host}/", f"Back to {shown}")
        whole = "b" * 42 + ".other.example.org"
        self.assertEqual(len(whole), 60)
        self.check(f"https://{whole}/", f"https://{whole}/", f"Back to {whole}")

    def test_two_thousand_characters_are_allowed(self):
        longest = OTHER + "z" * (2000 - len(OTHER))
        self.assertEqual(len(longest), 2000)
        self.check(longest, longest, "Back to other.example.org")

    def test_head_answers_with_the_same_headers(self):
        for path in BOTH:
            _, headers, body = self.fetch(path, OTHER)
            status, head, empty = self.fetch(path, OTHER, method="HEAD")
            self.assertEqual((status, empty), (200, b""))
            self.assertEqual(head["content-length"], str(len(body)))
            self.assertEqual(head["vary"], "Referer")
            self.assertEqual(head["cache-control"], headers["cache-control"])


class PublicAddressTests(BackCase):
    """With a public_url the board is that address, whatever the Host header says."""

    host_options = {"config": {"public_url": "https://board.example.org", "admins": [], "providers": {}}}

    def test_a_page_under_the_public_address_is_this_board(self):
        for referer in ("https://board.example.org/shelf/", "HTTPS://board.example.org:443/shelf/"):
            body = self.fetch(PAGE, referer)[2]
            self.assertEqual(self.link_of(body), back("https://board.example.org/shelf/", "Back", rel=False))

    def test_the_page_itself_under_the_public_address_is_none(self):
        self.assert_none_given(PAGE, self.fetch(PAGE, "https://board.example.org/post/"))
        self.assert_none_given(INDEX, self.fetch(INDEX, "https://board.example.org/"))

    def test_another_scheme_or_port_or_the_host_header_s_name_is_another_site(self):
        for referer, host in (("http://board.example.org/shelf/", "board.example.org"),
                              ("https://board.example.org:8443/shelf/", "board.example.org"),
                              (f"{self.here}/shelf/", "127.0.0.1")):
            with self.subTest(referer):
                self.assertEqual(self.link_of(self.fetch(PAGE, referer)[2]), back(referer, f"Back to {host}"))


# A host is followed only when it is spelled the way a browser serialises it, by the rule host.json's
# listing_origins is held to: a browser reads any of these as another host than the one written, or
# refuses it, or would have written it otherwise. Upper case is refused, not lower-cased.
ODD_HOSTS = (
    "010.0.0.1", "2130706433", "example.123", "xn--", "xn--.example.org", "example.xn--",
    "Other.example.org", "OTHER.EXAMPLE.ORG", "LocalHost",
    "192.0.2.1", "127.1", "127.0.0.2", "127.0.0.01", "0x7f000001", "example.0x1f", "999.999.999.999",
    "[2001:db8::1]", "[2001:DB8::1]", "[0:0:0:0:0:0:0:1]", "[::0001]", "[::ffff:127.0.0.1]", "[::]",
    "-a.example.org", "a-.example.org", "a..example.org", ".example.org", "example.org.", "a_b.example.org",
    "a" * 250 + ".org",
)
# After the host: a port that no browser would write.
ODD_PORTS = (":", ":0", ":00", ":0443", ":08443", ":65536", ":100000")
# (Referer, the address followed, the host in it and in the label)
SOUND_HOSTS = (
    ("https://other.example.org/", "https://other.example.org/", "other.example.org"),
    ("http://localhost:8080/x", "http://localhost:8080/x", "localhost"),
    ("http://127.0.0.1:1/", "http://127.0.0.1:1/", "127.0.0.1"),
    ("http://[::1]:65535/x", "http://[::1]:65535/x", "[::1]"),
    ("https://xn--bcher-kva.example.org/", "https://xn--bcher-kva.example.org/", "xn--bcher-kva.example.org"),
    ("https://a--b.example.org/", "https://a--b.example.org/", "a--b.example.org"),
    ("https://1.example.org/", "https://1.example.org/", "1.example.org"),
    ("https://" + "a" * 249 + ".org/", "https://" + "a" * 249 + ".org/", "a" * 249 + ".org"),
    ("https://other.example.org:443/x", "https://other.example.org/x", "other.example.org"),
    ("http://other.example.org:80/x", "http://other.example.org/x", "other.example.org"),
    ("https://other.example.org:80/x", "https://other.example.org:80/x", "other.example.org"),
    ("http://other.example.org:443/x", "http://other.example.org:443/x", "other.example.org"),
    ("HTTP://localhost:80?q=1", "http://localhost?q=1", "localhost"),
)


class HostTests(BackCase):
    def test_a_host_a_browser_would_not_write_that_way_is_answered_as_none(self):
        referers = [f"https://{host}/" for host in ODD_HOSTS]
        referers += [f"https://other.example.org{port}/" for port in ODD_PORTS]
        referers += [f"http://[::1]{port}/" for port in ODD_PORTS]
        for path in BOTH:
            for referer in referers:
                with self.subTest(path=path, referer=referer[:80]):
                    self.assert_none_given(path, self.fetch(path, referer))

    def test_a_followed_address_and_its_label_name_the_same_host(self):
        for path in BOTH:
            for referer, href, host in SOUND_HOSTS:
                with self.subTest(path=path, referer=referer[:80]):
                    found = re.fullmatch(r'<nav class="cb-back"><a href="([^"]*)" rel="noreferrer">'
                                         r'Back to ([^<]*)</a></nav>\n',
                                         self.link_of(self.fetch(path, referer)[2]).decode("utf-8"))
                    followed, shown = html.unescape(found[1]), html.unescape(found[2])
                    self.assertEqual(followed, href)
                    netloc = urllib.parse.urlsplit(followed).netloc
                    self.assertEqual(re.sub(r":[0-9]+\Z", "", netloc), host)
                    if len(host) > 60:
                        self.assertEqual(shown, "…" + host[-59:])
                    else:
                        self.assertEqual(shown, host)


BOARD = "https://board.example.org"
# On this board, paths a browser resolves to another one, or that are not plainly the one written.
UNPLAIN = (
    "/x/%2e%2e/post/", "/x/../",  # the reviewer's two
    "/x/../post/", "/x/%2E%2E/post/", "/x/.%2e/post/", "/x/%2E./post/", "/x/%2e%2E", "/x/..",
    "/./post/", "/%2e/post/", "/%2E", "/.", "/post/.", "/post/%2e", "/shelf/../post/more.html", "/shelf/./",
    "//", "//post/", "/post//", "/shelf//x",
    "/%5c", "/post%5C", "/x%5c..%5cpost/", "/x/..%5Cpost/", "/shelf/%5c%5cother.example.org",
)
# These only look like them: each is a page of this board, followed as written.
PLAIN_PATHS = ("/shelf/...", "/shelf/.well-known", "/shelf/a..b", "/shelf/%2e%2e%2e", "/shelf/%252e%252e/",
               "/shelf/?next=/../%5c//", "/shelf", "/shelf/%2f")


class OwnAddressTests(BackCase):
    host_options = {"config": {"public_url": BOARD, "admins": [], "providers": {}}}

    def test_a_board_path_that_is_not_plain_is_answered_as_none(self):
        for path in BOTH:
            for written in UNPLAIN:
                with self.subTest(path=path, written=written):
                    self.assert_none_given(path, self.fetch(path, BOARD + written))

    def test_the_page_itself_however_the_server_would_come_to_it_is_none(self):
        itself = {PAGE: ("/post", "/post/", "/post#part", "/post?v=2", ":443/post/", ":443/post"),
                  INDEX: ("", "/", "?", ":443", ":443/")}
        for path, written in itself.items():
            for rest in written:
                with self.subTest(path=path, rest=rest):
                    self.assert_none_given(path, self.fetch(path, BOARD + rest))
                    self.assert_none_given(path, self.fetch(path, "HTTPS://board.example.org" + rest))

    def test_a_plain_path_of_the_board_is_followed_as_written(self):
        for path in BOTH:
            for written in PLAIN_PATHS:
                with self.subTest(path=path, written=written):
                    self.assertEqual(self.link_of(self.fetch(path, BOARD + written)[2]),
                                     back(BOARD + written, "Back", rel=False))

    def test_another_site_s_paths_are_its_own_affair(self):
        for path in BOTH:
            for written in ("/x/%2e%2e/post/", "/x/../", "//post/", "/x%5cy"):
                with self.subTest(path=path, written=written):
                    self.assertEqual(self.link_of(self.fetch(path, OTHER[:-1] + written)[2]),
                                     back(OTHER[:-1] + written, "Back to other.example.org"))


class OwnAddressSpellingTests(BackCase):
    """The board's own address is brought to the same form as the Referer."""

    host_options = {"config": {"public_url": "https://Board.Example.ORG:0443", "admins": [], "providers": {}}}

    def test_the_configured_address_is_compared_in_the_same_form(self):
        self.assert_none_given(PAGE, self.fetch(PAGE, BOARD + "/post/"))
        self.assert_none_given(INDEX, self.fetch(INDEX, BOARD + "/"))
        self.assertEqual(self.link_of(self.fetch(PAGE, BOARD + "/shelf/")[2]),
                         back(BOARD + "/shelf/", "Back", rel=False))


class HostHeaderTests(BackCase):
    """With no public_url the board's address is the name the request was made to."""

    def test_the_name_the_request_was_made_to_is_compared_in_the_same_form(self):
        for host, referer in (("LOCALHOST:8080", "http://localhost:8080/post/"),
                              ("localhost:80", "http://localhost/post"),
                              ("[::1]:8080", "http://[::1]:8080/x/%2e%2e/post/"),
                              ("[::1]:8080", "http://[0:0:0:0:0:0:0:1]:8080/post/")):
            with self.subTest(host=host, referer=referer):
                status, _, body = self.wire(f"GET {PAGE} HTTP/1.1\r\nHost: {host}\r\n"
                                            f"Referer: {referer}\r\n\r\n".encode())
                self.assertEqual(status, 200)
                self.assertIsNone(self.link_of(body))
                self.assertIn(BOARD_LINK, body)


class RefusedTests(BackCase):
    def test_each_refused_referer_is_answered_as_none(self):
        for path in BOTH:
            for name, value in REFUSED.items():
                with self.subTest(path=path, name=name):
                    got = self.raw(path, b"Referer: " + value)
                    self.assert_none_given(path, got)
                    reply = repr(got[1]).encode() + got[2]
                    for piece in (b"zz", b"other.example.org", b"javascript:", b"onclick"):
                        self.assertNotIn(piece, reply)

    def test_a_repeated_referer(self):
        for path in BOTH:
            for second in (OTHER, "https://third.example.org/"):
                with self.subTest(path=path, second=second):
                    got = self.raw(path, b"Referer: " + OTHER.encode(), b"referer: " + second.encode())
                    self.assert_none_given(path, got)
                    self.assertNotIn(b"example.org", got[2])

    def test_a_request_with_a_defect(self):
        sound = b"Referer: https://other.example.org/zzmarker"
        for path in BOTH:
            for lines in ((sound, b"this is not a header"),
                          (sound, b"this is not a header", b"Referer: https://third.example.org/"),
                          (sound, b"Bad Name : x")):
                with self.subTest(path=path, lines=lines):
                    got = self.raw(path, *lines)
                    self.assert_none_given(path, got)
                    self.assertNotIn(b"example.org", got[2])

    def test_a_host_header_with_an_endless_port_names_no_board_and_breaks_nothing(self):
        for path in BOTH:
            status, _, body = self.wire(f"GET {path} HTTP/1.1\r\nHost: other.example.org:{'1' * 5000}\r\n"
                                        f"Referer: {OTHER}\r\n\r\n".encode())
            self.assertEqual(status, 200, path)
            self.assertEqual(self.link_of(body), back(OTHER, "Back to other.example.org"))

    def test_a_sound_request_sent_the_same_way_is_followed(self):
        for path in BOTH:
            body = self.raw(path, b"Referer: " + OTHER.encode())[2]
            self.assertEqual(self.link_of(body), back(OTHER, "Back to other.example.org"))


class CacheTests(BackCase):
    def test_a_revalidation_is_matched_only_by_the_same_link(self):
        _, plain, _ = self.fetch(PAGE)
        _, linked, _ = self.fetch(PAGE, OTHER)
        self.assertNotEqual(plain["etag"], linked["etag"])
        for referer, own, cache in ((None, plain, "no-cache"), (OTHER, linked, "private, no-cache")):
            status, headers, body = self.fetch(PAGE, referer, {"If-None-Match": own["etag"]})
            self.assertEqual((status, body), (304, b""))
            self.assertEqual(headers["etag"], own["etag"])
            self.assertEqual(headers["vary"], "Referer")
            self.assertEqual(headers["cache-control"], cache)
        # A copy made for one Referer is never confirmed to a request with another.
        for referer, held in ((None, linked), (OTHER, plain), ("https://third.example.org/", linked)):
            status, _, body = self.fetch(PAGE, referer, {"If-None-Match": held["etag"]})
            self.assertEqual(status, 200, referer)
            self.assertIn(BOARD_LINK, body)
            self.assertEqual(self.link_of(body) is not None, referer is not None)

    def test_the_page_is_rendered_once_per_change_whatever_the_referer(self):
        referers = (OTHER, "https://third.example.org/", None)
        with mock.patch.object(apps.markdown, "render", side_effect=markdown.render) as render:
            self.fetch(PAGE)
            self.assertEqual(render.call_count, 2)  # the pin's two pages, index.md and more.md, once each
            for referer in referers:
                self.assertIn(BOARD_LINK, self.fetch(PAGE, referer)[2])
            self.assertEqual(render.call_count, 2)
            write_app(self.apps, "post", {"title": "Legacy & lore", "listed": True},
                      {"index.md": "Changed, and longer than it was.\n"})
            for referer in referers:
                self.assertIn(b"Changed, and longer", self.fetch(PAGE, referer)[2])
            self.assertEqual(render.call_count, 4)

    def test_what_is_kept_holds_no_link(self):
        self.fetch(PAGE, OTHER)
        kept = self.host.registry.get("post").pages["index.html"].body
        self.assertNotIn(b"cb-back", kept)
        self.assertNotIn(b"example.org", kept)


class SizeTests(BackCase):
    def test_the_longest_link_keeps_a_response_within_the_stated_total(self):
        # README: 2 MiB as rendered, and a link of at most 10,033 bytes on top, 2,107,185 as served.
        source = "X " * 9360 + "\n\n*[X]: " + "t" * 200  # the reviewer's page, just inside 2 MiB
        write_app(self.apps, "big", {"title": "T"}, {"index.html": "x", "big.md": source})
        longest = "http://a/" + "&" * 1991  # 2,000 characters, the most that take five bytes each
        self.assertEqual(len(longest), 2000)
        status, _, body = self.fetch("/big/big.html", longest)
        self.assertEqual(status, 200)
        kept = self.host.registry.get("big").pages["big.html"].body
        self.assertLessEqual(len(kept), markdown.MAX_OUTPUT_BYTES)
        self.assertEqual(len(body) - len(kept), 10_033)
        self.assertGreater(len(body), markdown.MAX_OUTPUT_BYTES)
        self.assertLessEqual(len(body), 2_107_185)


class NothingNewTests(BackCase):
    def setUp(self):
        super().setUp()
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"), admins=["fake:900"])
        self.host.providers = {"fake": {"name": "fake", "label": "Fake sign-in"}}
        write_app(self.apps, "coded", {"title": "Coded", "read": "code", "code": CODE}, {"index.md": "Secret."})
        write_app(self.apps, "kept", {"title": "Kept", "read": "people"}, {"index.md": "Secret."})
        write_app(self.apps, "hand", {"title": "Hand"}, {"index.html": "<h1>by hand</h1>", "a.css": "b{}"})
        write_app(self.apps, "sealed", {"title": "Sealed", "sandbox": True}, {"index.html": "<h1>sealed</h1>"})
        write_app(self.apps, "broken", "{")

    def same_with_and_without(self, method, path, body=None, headers=None):
        plain = self.request(method, path, body=body, headers=headers)
        sent = self.request(method, path, body=body, headers=dict(headers or {}, Referer=OTHER))
        for reply in (plain, sent):
            reply[1].pop("date", None)
        self.assertEqual(sent, plain, path)
        self.assertNotIn(b'class="cb-back"', sent[2], path)  # the theme styles the class; no reply uses it
        self.assertNotIn(b"example.org", sent[2], path)
        self.assertNotIn("Referer", sent[1].get("vary", ""), path)
        return sent

    def test_a_coded_page_shows_no_link_until_the_code_is_entered(self):
        prompt = self.same_with_and_without("GET", "/coded/")
        self.assertIn(b'action="/_host/enter/coded"', prompt[2])
        self.assertEqual(prompt[1]["cache-control"], "no-store")
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        wrong = self.request("POST", "/_host/enter/coded", "code=not-the-code",
                             dict(form, Referer=OTHER))
        self.assertEqual(wrong[0], 403)
        self.assertNotIn(b"cb-back", wrong[2])
        self.assertNotIn(b"example.org", wrong[2])
        cookie = self.cookie_from(self.enter("coded", CODE)[1])
        status, headers, body = self.fetch("/coded/", OTHER, {"Cookie": cookie})
        self.assertEqual(self.link_of(body), back(OTHER, "Back to other.example.org"))
        self.assertEqual(headers["cache-control"], "private, no-cache")
        self.assertEqual(headers["vary"], "Referer, Cookie")
        status, headers, body = self.fetch("/coded/", None, {"Cookie": cookie})
        self.assertIsNone(self.link_of(body))
        self.assertIn(BOARD_LINK, body)
        self.assertEqual(headers["cache-control"], "private, no-cache")

    def test_the_sign_in_and_no_access_pages_show_no_link(self):
        self.assertIn(b"Sign-in needed", self.same_with_and_without("GET", "/kept/")[2])
        who, token = self.host.accounts.sign_in("fake", "1", "Mara")
        cookie = {"Cookie": f"{signin.SESSION_COOKIE}={token}"}
        self.assertIn(b"do not have access", self.same_with_and_without("GET", "/kept/", headers=cookie)[2])
        self.assertTrue(self.host.accounts.share(who["id"], "kept"))
        self.assertIsNotNone(self.link_of(self.fetch("/kept/", OTHER, cookie)[2]))

    def test_error_pages_and_every_other_response_are_as_they_were(self):
        self.assertIsNotNone(self.link_of(self.fetch(PAGE, OTHER)[2]))
        for path, status in (("/post/missing.html", 404), ("/nope/", 404), ("/broken/", 503), ("/post", 308),
                             ("/post/index.md", 404), ("/hand/", 200), ("/hand/a.css", 200), ("/sealed/", 200),
                             ("/_host/pins.json", 200), ("/_host/theme.css", 200), ("/_host/people", 200),
                             ("/favicon.ico", 204), ("/post/api/state", 200)):
            with self.subTest(path):
                self.assertEqual(self.same_with_and_without("GET", path)[0], status)
        self.assertEqual(self.same_with_and_without("POST", "/")[0], 405)
        self.assertEqual(self.same_with_and_without("POST", PAGE)[0], 405)
        self.assertEqual(self.same_with_and_without("GET", "/hand/")[2], b"<h1>by hand</h1>")

    def test_a_changed_page_still_gets_a_new_tag(self):
        before = self.fetch(PAGE, OTHER)[1]["etag"]
        time.sleep(0.01)
        write_app(self.apps, "post", {"title": "Renamed"}, {"index.md": BODY})
        status, headers, body = self.fetch(PAGE, OTHER, {"If-None-Match": before})
        self.assertEqual(status, 200)
        self.assertIn(b"<h1>Renamed</h1>", body)
        self.assertEqual(self.link_of(body), back(OTHER, "Back to other.example.org"))
        self.assertNotEqual(headers["etag"], before)
