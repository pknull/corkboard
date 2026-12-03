"""How the board judges where a change came from. Requests are written to the
wire line by line: an HTTP client library would not repeat a header."""

import json
import socket
import urllib.parse

from corkboard import signin
from tests.support import write_app
from tests.test_server import ServerCase

CODE = "dice-and-tea"
OTHER = "https://other.example"
PUBLIC = "https://board.example"
JSON_BODY = b'{"data": {"line": "hi"}}'
FORM = "Content-Type: application/x-www-form-urlencoded"


class OriginCase(ServerCase):
    """Each way of asking for a change returns (status, whether it was made)."""

    def setUp(self):
        super().setUp()
        write_app(self.apps, "wall", {"title": "Wall", "write": "signin",
                                      "collections": {"lines": {"fields": {"line": {"type": "text"}}}}})
        write_app(self.apps, "notes", {"title": "Notes", "read": "people"})
        write_app(self.apps, "agenda", {"title": "Agenda", "read": "code", "code": CODE})
        self.mara, self.mara_token = self.sign_in("1", "Mara")
        root, self.root_token = self.sign_in("900", "Root")
        self.host.admins = frozenset({root["id"]})
        self.local = f"127.0.0.1:{self.port}"
        self.own = "http://" + self.local

    def sign_in(self, provider_id, name):
        return self.host.accounts.sign_in("fake", provider_id, name)

    def signed_in(self, token):
        return f"Cookie: {signin.SESSION_COOKIE}={token}"

    def wire(self, method, path, lines, body=b"", name=None):
        """Send a request whose header block ends with `lines`, as written: what
        the request needs comes first, so an odd line cannot take it away."""
        head = [f"{method} {path} HTTP/1.0", "Host: " + (name or self.local), f"Content-Length: {len(body)}", *lines]
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall("\r\n".join(head).encode("latin-1") + b"\r\n\r\n" + body)
            reply = b""
            while chunk := sock.recv(65536):
                reply += chunk
        top, _, content = reply.partition(b"\r\n\r\n")
        return int(top.split(b" ", 2)[1]), top.decode("latin-1").lower(), content

    # The ways of asking for a change. `lines` are the lines under test.

    def entries(self):
        return len(self.host.store(self.host.registry.get("wall")).state()["lines"])

    def add(self, lines, name=None):
        before = self.entries()
        status, _, _ = self.wire("POST", "/wall/api/lines",
                                 [self.signed_in(self.mara_token), "Content-Type: application/json",
                                  *lines], JSON_BODY, name)
        return status, self.entries() > before

    def remove(self, lines, name=None):
        made = self.host.store(self.host.registry.get("wall")).create("lines", {"line": "x"}, owner=self.mara["id"])
        before = self.entries()
        status, _, _ = self.wire("DELETE", f"/wall/api/lines/{made['id']}",
                                 [self.signed_in(self.mara_token), *lines], name=name)
        return status, self.entries() < before

    def logout(self, lines, name=None):
        _, token = self.sign_in("2", "Odo")
        status, _, _ = self.wire("POST", "/_host/logout", [self.signed_in(token), *lines], name=name)
        return status, self.host.accounts.session_user(token) is None

    def give(self, lines, name=None):
        """The People form, from an admin."""
        self.host.accounts.unshare(self.mara["id"], "notes")
        body = urllib.parse.urlencode({"pin": "notes", "user": self.mara["id"], "access": "give"}).encode()
        status, _, _ = self.wire("POST", "/_host/people",
                                 [self.signed_in(self.root_token), FORM, *lines], body, name)
        return status, self.host.accounts.reads(self.mara["id"], "notes")

    def give_by_fetch_site(self, lines, name=None):
        return self.give(["Sec-Fetch-Site: same-origin", *lines], name)

    def type_code(self, lines, name=None):
        status, head, _ = self.wire("POST", "/_host/enter/agenda", [FORM, *lines], f"code={CODE}".encode(), name)
        return status, "set-cookie:" in head

    def judged_by_origin(self):
        """The changes that are only made for the board's own Origin."""
        return {"add": (self.add, 201), "remove": (self.remove, 200), "logout": (self.logout, 200),
                "people": (self.give, 303)}

    def every_change(self):
        return dict(self.judged_by_origin(), people_by_fetch_site=(self.give_by_fetch_site, 303),
                    code=(self.type_code, 303))

    def assert_made(self, changes, lines, name=None):
        for label, (change, done) in changes.items():
            with self.subTest(change=label, lines=lines):
                self.assertEqual(change(lines, name), (done, True))

    def assert_refused(self, changes, lines, name=None):
        for label, (change, _) in changes.items():
            with self.subTest(change=label, lines=lines):
                self.assertEqual(change(lines, name), (403, False))


class OneOriginTests(OriginCase):
    """What a browser sends: no more than one Origin. None of this changes."""

    def test_the_board_s_own_origin_makes_every_change(self):
        self.assert_made(self.every_change(), ["Origin: " + self.own])

    def test_another_origin_null_or_none_does_not(self):
        for lines in (["Origin: " + OTHER], ["Origin: null"], ["Origin: "], []):
            self.assert_refused(self.judged_by_origin(), lines)

    def test_where_the_origin_is_not_what_decides_it_still_does_not(self):
        changes = {"people_by_fetch_site": (self.give_by_fetch_site, 303), "code": (self.type_code, 303)}
        for lines in (["Origin: " + OTHER], ["Origin: null"], []):
            self.assert_made(changes, lines)

    def test_blanks_around_the_one_value_do_not_make_it_a_list(self):
        changes = {"people_by_fetch_site": (self.give_by_fetch_site, 303), "code": (self.type_code, 303)}
        self.assert_made(changes, [f"Origin:  \t{self.own} \t"])

    def test_a_multipart_request_is_not_taken_for_one_that_hides_a_line(self):
        # The header parser faults the body it was never given for any multipart
        # type; a script's fetch of a FormData sends one.
        for kind in ("multipart/form-data; boundary=x", "multipart/form-data"):
            self.assert_made({"logout": (self.logout, 200)}, [f"Content-Type: {kind}", "Origin: " + self.own])

    def test_a_public_url_is_the_origin_that_counts(self):
        self.host.public_url = PUBLIC
        self.assert_made(self.every_change(), ["Origin: " + PUBLIC])
        self.assert_refused(self.judged_by_origin(), ["Origin: " + self.own])


class SeveralOriginTests(OriginCase):
    def pairs(self, own):
        return [(own, OTHER), (OTHER, own), (own, own), (own, ""), ("", own), (own, "null"), (OTHER, OTHER)]

    def test_two_origin_lines_are_refused_in_either_order_whatever_they_say(self):
        for pair in self.pairs(self.own):
            self.assert_refused(self.every_change(), ["Origin: " + value for value in pair])

    def test_two_origin_lines_are_refused_with_a_public_url_too(self):
        self.host.public_url = PUBLIC
        for pair in self.pairs(PUBLIC):
            self.assert_refused(self.every_change(), ["Origin: " + value for value in pair])

    def test_the_header_name_s_case_does_not_hide_a_second_line(self):
        self.assert_refused(self.every_change(), ["origin: " + self.own, "ORIGIN: " + OTHER])

    def lists(self, own):
        """One line that holds more than one origin, joined by a comma as a
        server or proxy may join lines, or by a space."""
        return [f"{own}, {OTHER}", f"{own},{OTHER}", f"{OTHER}, {own}", f"{own}/, {OTHER}", f"{own}/,{OTHER}",
                f"{own}/ {OTHER}", f"{own} {OTHER}", f"{own}/\t{OTHER}", f"{own}/\r\n {OTHER}", f"{own}, {own}"]

    def test_one_line_holding_a_list_is_refused(self):
        for value in self.lists(self.own):
            self.assert_refused(self.every_change(), ["Origin: " + value])

    def test_one_line_holding_a_list_is_refused_with_a_public_url_too(self):
        self.host.public_url = PUBLIC
        for value in self.lists(PUBLIC):
            self.assert_refused(self.every_change(), ["Origin: " + value])

    def test_a_header_block_that_may_hide_a_second_origin_is_refused(self):
        # The parser stops, without the second Origin, at a line it cannot read
        # or at a stray CR that it takes for the end of the headers.
        for odd in (["this line has no colon"], ["Origin : " + OTHER], ["X-Odd: a\r"]):
            self.assert_refused(self.every_change(), ["Origin: " + self.own, *odd, "Origin: " + OTHER])

    def test_a_multipart_type_does_not_cover_for_a_hidden_origin(self):
        kind = "Content-Type: multipart/form-data; boundary=x"
        for odd in (["this line has no colon"], ["--x"], ["X-Odd: a\r"]):
            self.assert_refused({"logout": (self.logout, 200)},
                                [kind, "Origin: " + self.own, *odd, "Origin: " + OTHER])

    def test_reading_is_not_a_change_and_is_still_answered(self):
        status, _, _ = self.wire("GET", "/wall/api/state", ["Origin: " + self.own, "Origin: " + OTHER])
        self.assertEqual(status, 200)

    def test_the_refusal_is_the_one_a_foreign_origin_gets(self):
        status, _, body = self.wire("POST", "/wall/api/lines",
                                    ["Content-Type: application/json", "Origin: " + self.own, "Origin: " + OTHER],
                                    JSON_BODY)
        self.assertEqual((status, json.loads(body)), (403, {"error": "That request did not come from this site."}))

    def test_a_refused_code_entry_is_not_counted_as_a_guess(self):
        for _ in range(self.host.attempts.limit + 1):
            self.type_code(["Origin: " + self.own, "Origin: " + OTHER])
        self.assertEqual(self.type_code(["Origin: " + self.own]), (303, True))


class ArrivalSchemeTests(OriginCase):
    """With no public_url, a change's Origin is the request's Host under the one
    scheme the visitor came by. The host speaks plain HTTP itself; behind a
    proxy, Secure cookies say that visitors reach the proxy over HTTPS."""

    NAME = "board.example"
    # (behind a proxy, Secure cookies, the scheme a change must name)
    WAYS = ((False, True, "http"), (False, False, "http"), (True, True, "https"), (True, False, "http"))

    def ways(self):
        for behind_proxy, secure, scheme in self.WAYS:
            self.host.behind_proxy, self.host.secure_cookies = behind_proxy, secure
            with self.subTest(behind_proxy=behind_proxy, secure_cookies=secure):
                yield scheme, "https" if scheme == "http" else "http"

    def test_the_scheme_the_visitor_came_by_makes_every_change(self):
        for scheme, _ in self.ways():
            self.assert_made(self.every_change(), [f"Origin: {scheme}://{self.NAME}"], self.NAME)

    def test_the_other_scheme_does_not(self):
        for _, other in self.ways():
            self.assert_refused(self.judged_by_origin(), [f"Origin: {other}://{self.NAME}"], self.NAME)

    def test_no_header_of_the_request_changes_which_scheme_that_is(self):
        for scheme, other in self.ways():
            claims = [f"X-Forwarded-Proto: {other}", f"Forwarded: proto={other}", "X-Forwarded-Ssl: on"]
            self.assert_refused(self.judged_by_origin(), [f"Origin: {other}://{self.NAME}", *claims], self.NAME)
            self.assert_made(self.judged_by_origin(), [f"Origin: {scheme}://{self.NAME}", *claims], self.NAME)

    def test_another_scheme_or_host_is_refused_as_before(self):
        for scheme, _ in self.ways():
            for origin in (f"ws://{self.NAME}", f"//{self.NAME}", self.NAME, OTHER, f"{scheme}://{self.NAME}:8080"):
                self.assert_refused(self.judged_by_origin(), ["Origin: " + origin], self.NAME)

    def test_the_scheme_may_be_written_in_either_case(self):
        self.assert_made(self.judged_by_origin(), [f"Origin: HTTP://{self.NAME.upper()}"], self.NAME)

    def test_a_public_url_decides_alone_however_the_host_is_run(self):
        self.host.public_url = PUBLIC
        for _ in self.ways():
            self.assert_made(self.judged_by_origin(), ["Origin: " + PUBLIC], "inside.example")
            self.assert_refused(self.judged_by_origin(), ["Origin: http://board.example"], "board.example")
