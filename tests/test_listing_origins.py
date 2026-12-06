"""host.json's listing_origins: the exact origins whose pages may read /_host/pins.json
from a visitor's browser. Absent or empty, the board sends no cross-origin header at all."""

import http.client
import json
import os
import socket

from corkboard import signin
from corkboard.__main__ import listening_line
from corkboard.server import Host, Reply
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

GOOD = {"public_url": "https://board.example", "providers": {"google": {"client_id": "abc"}}}


class ConfigTests(TempDirCase):
    def load(self, config, secret="s3cret\n"):
        path = os.path.join(self.root, "host.json")
        with open(path, "w") as handle:
            handle.write(config if isinstance(config, str) else json.dumps(config))
        secrets_dir = os.path.join(self.root, "secrets")
        os.makedirs(os.path.join(secrets_dir, "providers"), exist_ok=True)
        with open(os.path.join(secrets_dir, "providers", "google"), "w") as handle:
            handle.write(secret)
        return signin.load_config(path, secrets_dir)

    def origins(self, value):
        return self.load(dict(GOOD, listing_origins=value))["listing_origins"]

    def refuse(self, value, fragment="listing_origins"):
        with self.assertRaises(signin.ConfigError) as caught:
            self.origins(value)
        message = str(caught.exception)
        self.assertIn(fragment, message)
        self.assertIn("listing_origins", message)
        return message

    def test_without_the_key_there_are_no_origins(self):
        self.assertEqual(self.load(GOOD)["listing_origins"], [])

    def test_an_empty_list_is_no_origins(self):
        self.assertEqual(self.origins([]), [])

    def test_good_origins_are_kept_in_the_order_written(self):
        good = ["https://example.org", "https://example.net:8443", "https://a.b-c.example.org",
                "http://localhost", "http://localhost:8000", "http://127.0.0.1:9000",
                "http://[::1]:9000"]
        self.assertEqual(self.origins(good), good)
        loopback = ["https://[::1]", "https://localhost:8443", "https://127.0.0.1"]
        self.assertEqual(self.origins(loopback), loopback)
        more = ["https://example.org:65535", "https://example.org:1", "https://x", "https://1example.org",
                "https://123.example.org", "https://a1.b2.example.org", "https://xn--bcher-kva.example"]
        self.assertEqual(self.origins(more), more)

    def test_an_origin_is_accepted_only_spelled_as_a_browser_writes_it_so_upper_case_is_refused(self):
        for entry in ("HTTPS://example.org", "Https://example.org", "https://Example.org", "https://EXAMPLE.ORG",
                      "https://example.ORG:8443", "Http://localhost:3000", "http://LOCALHOST:3000",
                      "http://localhost:3000".upper()):
            with self.subTest(entry=entry):
                self.refuse([entry])

    def test_a_host_a_browser_would_never_send_is_refused(self):
        for host in ("127.1", "127.0.1", "999.1.1.1", "256.1.1.1", "1.2.3.4", "192.0.2.7", "10.0.0.1",
                     "0.0.0.0", "1.2.3", "1.2.3.4.5", "2130706433", "0x7f000001", "0x7f.0.0.1", "0177.0.0.1",
                     "017700000001", "0x7f.1", "example.123", "example.0x7f", "example.0X7F", "example.0x", "a.b.1", "1", "12",
                     "[::2]", "[::]", "[0::1]", "[0:0:0:0:0:0:0:1]", "[::01]", "[::ffff:127.0.0.1]",
                     "[2001:db8::1]", "[fe80::1]", "[::1%25eth0]", "[::1]x", "[::1", "::1]", "[]",
                     "localhost.", "example.org.", "LOCALHOST", "Localhost", "localhost.localdomain.1"):
            for scheme in ("https", "http"):
                with self.subTest(origin=f"{scheme}://{host}"):
                    self.refuse([f"{scheme}://{host}"])
                    self.refuse([f"{scheme}://{host}:8443"])

    def test_the_three_loopback_forms_are_the_only_numeric_or_bracketed_hosts(self):
        for host in ("localhost", "127.0.0.1", "[::1]"):
            for scheme in ("https", "http"):
                for port in ("", ":1", ":3000", ":65535"):
                    origin = f"{scheme}://{host}{port}"
                    with self.subTest(origin=origin):
                        self.assertEqual(self.origins([origin]), [origin])

    def test_a_dns_name_is_labels_of_lower_case_letters_digits_and_hyphens(self):
        for host in ("example..org", ".example.org", "example.org.", "-a.example.org", "a-.example.org",
                     "a.-b.example.org", "a.b-.example.org", "exa_mple.org", "exa mple.org", "exämple.org",
                     "bücher.example", "例え.example", "ex*mple.org", "*.example.org", "example.org:8443:1", ""):
            with self.subTest(host=host):
                self.refuse([f"https://{host}"])
        for host in ("a", "a-b", "a--b", "xn--bcher-kva.example", "xn--e1afmkfd.xn--p1ai", "a.b.c.d.e.f.g.h",
                     "1a.example", "a1.example", "example.x1", "example.1x", "1-1.example", "123.example"):
            with self.subTest(host=host):
                self.assertEqual(self.origins([f"https://{host}"]), [f"https://{host}"])

    def test_a_host_is_at_most_253_characters(self):
        # The 255-character cap on a whole entry is lower still, so it is raised here to reach the rule.
        longest = ".".join(["a" * 63] * 3 + ["b" * 61])
        self.assertEqual(len(longest), 253)
        saved = signin.MAX_ORIGIN
        signin.MAX_ORIGIN = 1000
        try:
            self.assertEqual(self.origins([f"https://{longest}"]), [f"https://{longest}"])
            message = self.refuse([f"https://{longest}b"])
            self.assertNotIn(longest, message)
        finally:
            signin.MAX_ORIGIN = saved

    def test_a_port_is_1_to_65535_with_no_leading_zero_and_not_the_schemes_own(self):
        for port in ("0", "00", "01", "080", "0443", "65536", "70000", "100000", "-1", "+1", "1_0", " 1", "1 ",
                     "０", "8e3", "0x50", ""):
            with self.subTest(port=port):
                self.refuse([f"https://example.org:{port}"])
        for scheme, own in (("https", "443"), ("http", "80")):
            with self.subTest(scheme=scheme):
                self.refuse([f"{scheme}://localhost:{own}"])
        for port in ("1", "80", "8080", "65535"):
            self.assertEqual(self.origins([f"https://example.org:{port}"]), [f"https://example.org:{port}"])
        self.assertEqual(self.origins(["http://localhost:443", "http://127.0.0.1:8080"]),
                         ["http://localhost:443", "http://127.0.0.1:8080"])

    def test_up_to_eight_origins_of_up_to_255_characters(self):
        eight = [f"https://site{n}.example.org" for n in range(8)]
        self.assertEqual(self.origins(eight), eight)
        self.refuse(eight + ["https://site8.example.org"], "at most 8")
        longest = "https://" + "a" * 247
        self.assertEqual(len(longest), 255)
        self.assertEqual(self.origins([longest]), [longest])
        self.refuse([longest + "a"], "255")

    def test_not_a_list_is_refused(self):
        for value in ("https://example.org", None, {}, {"https://example.org": 1}, 5, True):
            with self.subTest(value=value):
                self.refuse(value, "must be a list")

    def test_an_entry_that_is_not_text_is_refused(self):
        for entry in (None, 5, True, [], {}, ["https://example.org"]):
            with self.subTest(entry=entry):
                self.refuse([entry])

    def test_each_kind_of_bad_entry_is_refused_naming_the_key_and_not_repeating_the_value(self):
        bad = [
            "", " ", "null", "NULL", "*", "https://*", "https://*.example.org", "*.example.org", "https://example.*",
            "example.org", "//example.org", "https://", "https:/example.org", "https:example.org",
            "ftp://example.org", "wss://example.org", "file:///etc/passwd", "javascript:alert(1)",
            "https://example.org/", "https://example.org//", "https://example.org/path",
            "https://example.org/?x=hunter2", "https://example.org?x=hunter2", "https://example.org#hunter2",
            "https://example.org/#hunter2", "https://user:hunter2@example.org", "https://hunter2@example.org",
            "https://:hunter2@example.org", "https://example.org@evil.test", "https://example.org\\@evil.test",
            "https://example.org;hunter2",
            "http://example.org", "http://localhost.example.org", "http://127.0.0.2", "http://[::2]",
            "http://example.org:8000", "http://127.0.0.1.example.org", "http://localhost.", "http://0.0.0.0",
            "https://example.org:", "https://example.org:0", "https://example.org:65536", "https://example.org:99999",
            "https://example.org:123456", "https://example.org:08080", "https://example.org:80a",
            "https://example.org:-1", "https://example.org:443", "http://localhost:80", "https://example.org:80:80",
            "https://example.org.", "https://.example.org", "https://example..org", "https://-example.org",
            "https://example-.org", "https://exa_mple.org", "https://exa mple.org", "https://example.org ",
            " https://example.org", "https://example.org\n", "\thttps://example.org", "https://example.org\x00",
            "https://example.org\r\nX: y", "https://exämple.org", "https://example.orgK",
            "https://exKmple.org", "https://ｅxample.org", "https://example.org​",
            "https://example。org",
            "https://[::1", "https://::1]", "https://[::1]]", "https://[]", "https://[fe80::1%25eth0]",
            "https://[2001:0db8::1]", "https://[2001:db8::g]", "https://[::ffff:1.2.3.4]", "https://[::1]x",
            "https://example.org,https://example.net", "https://example.org https://example.net",
            "https://example.org, https://example.net",
        ]
        for entry in bad:
            with self.subTest(entry=entry):
                message = self.refuse([entry])
                self.assertNotIn("hunter2", message)
                # A blank entry is a substring of every message, so what is checked for it is that it is not quoted.
                self.assertNotIn(f"'{entry}'" if not entry.strip() else entry, message)
        # With a good entry before it, the message says which one, never what it holds.
        message = self.refuse(["https://example.org", "https://example.net/hunter2"], "entry 2")
        self.assertNotIn("hunter2", message)
        self.assertNotIn("example.net", message)

    def test_an_entry_over_255_characters_is_refused_without_being_repeated(self):
        message = self.refuse(["https://" + "hunter2" * 40 + ".example.org"], "255")
        self.assertNotIn("hunter2", message)

    def test_http_is_for_a_local_address_only_and_https_is_for_any(self):
        self.refuse(["http://example.org"], "http")
        for local in ("http://localhost:1", "http://127.0.0.1", "http://[::1]:8080"):
            self.assertEqual(self.origins([local]), [local])

    def test_the_default_port_is_refused_because_a_browser_never_sends_it(self):
        self.refuse(["https://example.org:443"], "port")
        self.refuse(["http://localhost:80"], "port")
        self.assertEqual(self.origins(["https://example.org:80", "http://localhost:443"]),
                         ["https://example.org:80", "http://localhost:443"])

    def test_a_repeat_is_refused(self):
        self.refuse(["https://example.org", "https://example.org"], "entry 2")
        self.refuse(["https://example.org", "HTTPS://EXAMPLE.ORG"], "entry 2")  # refused as upper case

    def test_the_other_keys_still_work_and_unknown_keys_are_still_refused(self):
        config = self.load(dict(GOOD, admins=["google:1"], listing_origins=["https://example.org"]))
        self.assertEqual(config["admins"], ["google:1"])
        self.assertEqual(config["public_url"], "https://board.example")
        with self.assertRaises(signin.ConfigError):
            self.load(dict(GOOD, listing_origin=["https://example.org"]))


class HostTests(TempDirCase):
    def host(self, **config):
        return Host(self.apps, self.data, log=lambda line: None,
                    config=dict({"public_url": "https://board.example", "admins": [], "providers": {}}, **config))

    def test_the_host_holds_the_origins_it_was_given_and_none_without_the_key(self):
        self.assertEqual(self.host(listing_origins=["https://example.org", "http://localhost:8000"]).listing_origins,
                         ("https://example.org", "http://localhost:8000"))
        self.assertEqual(self.host().listing_origins, ())
        self.assertEqual(self.host(listing_origins=[]).listing_origins, ())
        self.assertEqual(Host(self.apps, self.data, log=lambda line: None).listing_origins, ())


class StartLineTests(TempDirCase):
    def test_the_start_line_is_what_it_was_without_origins(self):
        self.assertEqual(listening_line("127.0.0.1", 8080, ["google"], ()),
                         "corkboard listening on 127.0.0.1:8080; sign-in through: google")
        self.assertEqual(listening_line("0.0.0.0", 9, [], ()),
                         "corkboard listening on 0.0.0.0:9; sign-in through: nobody (no --config)")

    def test_the_start_line_names_the_origins_that_may_read_the_listing(self):
        line = listening_line("127.0.0.1", 8080, ["discord", "google"],
                              ("https://example.org", "http://localhost:3000"))
        self.assertEqual(line, "corkboard listening on 127.0.0.1:8080; sign-in through: discord, google; "
                               "listing readable from: https://example.org, http://localhost:3000")


BASE = "https://board.example"
ALLOWED = "https://example.org"
SECOND = "http://localhost:3000"
JSON_TYPE = "application/json; charset=utf-8"
LISTING = "/_host/pins.json"
PROVIDERS = {"google": {"name": "google", "label": "Google", "client_id": "abc", "scope": "openid",
                        "authorize_url": "https://accounts.example/auth", "token_url": "https://accounts.example/token",
                        "userinfo_url": "https://accounts.example/me", "id_field": "sub", "name_fields": ["name"],
                        "client_secret": "s3cret"}}


def cross_origin_headers(headers):
    return sorted(name for name in headers if name.startswith("access-control-")
                  or name in ("vary", "cross-origin-resource-policy", "timing-allow-origin"))


class OriginCase(ServerCase):
    """A board with a listed pin, a pin behind a code and a markdown pin, and a listing_origins to set."""

    def setUp(self):
        super().setUp()
        write_app(self.apps, "alpha", {"title": "Alpha", "listed": True, "published": "2026-08-09"},
                  {"index.md": "---\nkind: essay\n---\n\n# Post\n\nBody.\n"})
        write_app(self.apps, "coded", {"title": "Coded", "listed": True, "read": "code", "code": "dice-and-tea"},
                  {"index.html": "<h1>coded</h1>"})

    def fetch(self, path=LISTING, method="GET", origin=None, headers=None, body=None):
        sent = dict(headers or {})
        if origin is not None:
            sent["Origin"] = origin
        return self.request(method, path, body=body, headers=sent)

    def raw(self, path=LISTING, method="GET", origins=()):
        """A request that may carry several Origin headers."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_accept_encoding=True)
            for value in origins:
                conn.putheader("Origin", value)
            conn.endheaders()
            response = conn.getresponse()
            headers = {}
            for name, value in response.getheaders():
                name = name.lower()
                headers[name] = headers[name] + "\n" + value if name in headers else value
            return response.status, headers, response.read()
        finally:
            conn.close()


    def wire(self, data):
        """Exactly these bytes over a real socket, whatever a client library would refuse to send or
        would tidy. The board closes the connection after its reply, so it is read to the end."""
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
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            name = name.lower()
            headers[name] = headers[name] + "\n" + value.strip() if name in headers else value.strip()
        return status, headers, body

    def listing_request(self, *origin_lines, before=(), after=()):
        """A GET of the listing from raw lines: `before` and `after` are header lines around the Origin ones."""
        lines = ["GET /_host/pins.json HTTP/1.1", "Host: board.example", *before,
                 *origin_lines, *after]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")


class AllowedTests(OriginCase):
    host_options = {"config": {"public_url": BASE, "admins": [], "providers": {},
                               "listing_origins": [ALLOWED, SECOND]}}

    def test_a_matching_origin_may_read_the_listing(self):
        status, headers, body = self.fetch(origin=ALLOWED)
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], ALLOWED)
        self.assertEqual(headers["vary"], "Origin")
        self.assertEqual(headers["content-type"], JSON_TYPE)

    def test_nothing_else_is_granted(self):
        headers = self.fetch(origin=ALLOWED)[1]
        self.assertEqual(cross_origin_headers(headers), ["access-control-allow-origin", "vary"])
        self.assertNotIn("access-control-allow-credentials", headers)
        self.assertNotEqual(headers["access-control-allow-origin"], "*")

    def test_the_other_configured_origin_gets_its_own_value_not_the_first(self):
        self.assertEqual(self.fetch(origin=SECOND)[1]["access-control-allow-origin"], SECOND)

    def test_a_matching_head_gets_the_same_headers_and_no_body(self):
        status, headers, body = self.fetch(origin=ALLOWED)
        head_status, head_headers, head_body = self.fetch(method="HEAD", origin=ALLOWED)
        self.assertEqual((head_status, head_body), (200, b""))
        self.assertEqual(head_headers["access-control-allow-origin"], ALLOWED)
        self.assertEqual(head_headers["vary"], "Origin")
        self.assertEqual(head_headers["content-length"], str(len(body)))
        self.assertEqual(cross_origin_headers(head_headers), cross_origin_headers(headers))

    def test_a_query_string_changes_nothing_about_it(self):
        headers = self.fetch(LISTING + "?x=1", origin=ALLOWED)[1]
        self.assertEqual(headers["access-control-allow-origin"], ALLOWED)

    def test_the_header_is_sent_once(self):
        headers = self.raw(origins=[ALLOWED])[1]
        self.assertEqual(headers["access-control-allow-origin"], ALLOWED)  # a second line would be joined by a newline
        self.assertEqual(headers["vary"], "Origin")

    def test_a_non_matching_origin_gets_no_grant_but_the_reply_still_varies(self):
        for origin in ("https://evil.test", "https://example.net", "http://localhost:3001"):
            with self.subTest(origin=origin):
                status, headers, body = self.fetch(origin=origin)
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertEqual(cross_origin_headers(headers), ["vary"])
                self.assertEqual(headers["vary"], "Origin")

    def test_no_origin_header_gets_no_grant_but_the_reply_still_varies(self):
        status, headers, body = self.fetch()
        self.assertEqual(status, 200)
        self.assertEqual(cross_origin_headers(headers), ["vary"])
        self.assertEqual(headers["vary"], "Origin")

    def test_a_non_matching_head_varies_too(self):
        headers = self.fetch(method="HEAD", origin="https://evil.test")[1]
        self.assertEqual(cross_origin_headers(headers), ["vary"])
        headers = self.fetch(method="HEAD")[1]
        self.assertEqual(cross_origin_headers(headers), ["vary"])

    def test_only_the_exact_origin_matches(self):
        near = [
            "http://example.org", "https://example.org:443", "https://example.org:8443", "https://example.org:0",
            "https://EXAMPLE.org", "https://Example.Org", "HTTPS://example.org", "Https://example.org",
            "https://example.org.", "https://example.org/", "https://example.org//", "https://example.org/x",
            "https://example.org?", "https://example.org#", "https://example.org.evil.test", "https://evilexample.org",
            "https://sub.example.org", "https://example.or", "https://xexample.org", "https://example.orgx",
            "https://example.org:", "https://user@example.org", "https://example.org@evil.test",
            "https://evil.test/https://example.org", "https://example.org\\@evil.test",
            "example.org", "//example.org", "https:example.org", "null", "NULL", "*", "",
            "https://example.org,https://example.net", "https://example.org https://example.net",
            "https://example.org, https://example.net",
            "http://LOCALHOST:3000", "http://localhost:3000/", "http://localhost", "http://localhost:30000",
            "http://127.0.0.1:3000", "http://[::1]:3000",
        ]
        for origin in near:
            with self.subTest(origin=origin):
                self.assertTrue(origin.isascii())  # the ones that are not are sent as bytes, below
                status, headers, body = self.fetch(origin=origin)
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertEqual(cross_origin_headers(headers), ["vary"])

    def test_an_origin_with_characters_beyond_ascii_gets_no_grant_whatever_bytes_spell_it(self):
        # A client library will not send these as a header, so the bytes go on the wire as they are, in
        # UTF-8 and, where Latin-1 has the character, in Latin-1 as well. Each request is checked to carry
        # a byte beyond ASCII, so a case cannot pass by sending something else.
        spelled = {
            "a full-width e in the host": ["https://\uff45xample.org"],
            "a zero-width space after the host": ["https://example.org\u200b"],
            "a zero-width space before the host": ["https://\u200bexample.org"],
            "a dotless i": ["https://example.org\u0131"],
            "an a with a diaeresis": ["https://ex\u00e4mple.org"],
            "an ideographic full stop": ["https://example\u3002org"],
            "a Kelvin sign": ["https://example.org\u212a"],
            "a no-break space": ["https://example.org\u00a0"],
        }
        sent = 0
        for name, (origin,) in spelled.items():
            encodings = ["utf-8"] + (["latin-1"] if all(ord(ch) < 256 for ch in origin) else [])
            for encoding in encodings:
                with self.subTest(case=name, encoding=encoding):
                    request = self.listing_request(before=["Connection: close"]).replace(
                        b"\r\n\r\n", b"\r\nOrigin: " + origin.encode(encoding) + b"\r\n\r\n")
                    self.assertFalse(request.isascii())
                    status, headers, body = self.wire(request)
                    self.assertEqual(status, 200)
                    self.assertNotIn("access-control-allow-origin", headers)
                    self.assertEqual(cross_origin_headers(headers), ["vary"])
                    sent += 1
        self.assertEqual(sent, 8 + 2)  # eight spellings in UTF-8, and the two that Latin-1 can also write

    def test_two_origin_headers_get_no_grant_whichever_order(self):
        for origins in ([ALLOWED, ALLOWED], [ALLOWED, "https://evil.test"], ["https://evil.test", ALLOWED],
                        [ALLOWED, SECOND], ["", ALLOWED]):
            with self.subTest(origins=origins):
                status, headers, body = self.raw(origins=origins)
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertEqual(cross_origin_headers(headers), ["vary"])

    def test_one_origin_header_is_still_a_grant_through_the_raw_helper(self):
        # So that the test above fails for the two headers, not for the helper.
        self.assertEqual(self.raw(origins=[ALLOWED])[1]["access-control-allow-origin"], ALLOWED)

    def test_the_wire_helper_gets_a_grant_for_one_good_origin_header(self):
        # So that the tests below fail for the defect in the request, not for the helper.
        status, headers, body = self.wire(self.listing_request(f"Origin: {ALLOWED}", before=["Connection: close"]))
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], ALLOWED)
        self.assertEqual(headers["vary"], "Origin")

    def test_a_malformed_header_line_hiding_a_second_origin_gets_no_grant(self):
        # The review's request: Python reads the line with the space in its name as the start of the body,
        # so it sees one Origin, the first, and not the one after it.
        request = self.listing_request(f"Origin: {ALLOWED}", "Bad Header: x", "Origin: https://evil.test",
                                       before=["Connection: close"])
        status, headers, body = self.wire(request)
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertEqual(cross_origin_headers(headers), ["vary"])
        self.assertEqual(headers["vary"], "Origin")
        # Everything else about the reply is what a good request gets.
        good = self.wire(self.listing_request(f"Origin: {ALLOWED}", before=["Connection: close"]))
        self.assertEqual(body, good[2])
        self.assertEqual(headers["content-type"], good[1]["content-type"])
        self.assertEqual(headers["cache-control"], good[1]["cache-control"])

    def test_any_request_the_parser_found_a_defect_in_gets_no_grant(self):
        for name, lines in (
            ("a line with no colon after the origin", [f"Origin: {ALLOWED}", "nocolon"]),
            ("a line with no colon before the origin", ["nocolon", f"Origin: {ALLOWED}"]),
            ("a space before a colon after the origin", [f"Origin: {ALLOWED}", "Other : x"]),
            ("a space before a colon before the origin", ["Other : x", f"Origin: {ALLOWED}"]),
            ("a malformed line between two origins", [f"Origin: {ALLOWED}", "Bad Header: x", f"Origin: {ALLOWED}"]),
        ):
            with self.subTest(name):
                status, headers, body = self.wire(self.listing_request(*lines, before=["Connection: close"]))
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertEqual(cross_origin_headers(headers), ["vary"])

    def test_a_defective_head_request_gets_no_grant_either(self):
        request = self.listing_request(f"Origin: {ALLOWED}", "Bad Header: x", "Origin: https://evil.test",
                                       before=["Connection: close"]).replace(b"GET", b"HEAD", 1)
        status, headers, body = self.wire(request)
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(cross_origin_headers(headers), ["vary"])

    def test_a_very_long_origin_header_gets_no_grant(self):
        for origin in (ALLOWED + "a" * 300, ALLOWED + "a" * 5000, "https://" + "a" * 20000, ALLOWED + "a" * 70000):
            with self.subTest(length=len(origin)):
                status, headers, body = self.fetch(origin=origin)
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertNotIn("access-control-allow-credentials", headers)

    def test_a_long_origin_that_the_server_still_reads_is_answered_normally(self):
        status, headers, body = self.fetch(origin=ALLOWED + "a" * 5000)
        self.assertEqual(status, 200)
        self.assertEqual(headers["vary"], "Origin")

    def test_the_document_the_cache_headers_and_the_type_do_not_depend_on_the_origin(self):
        expected = self.host.registry.listing(BASE)
        _, plain_headers, plain = self.fetch()
        for origin in (None, ALLOWED, SECOND, "https://evil.test", "null"):
            with self.subTest(origin=origin):
                status, headers, body = self.fetch(origin=origin)
                self.assertEqual(body, expected)
                self.assertEqual(body, plain)
                for name in ("content-type", "cache-control", "content-length", "content-security-policy"):
                    self.assertEqual(headers[name], plain_headers[name], name)
                self.assertEqual(headers["cache-control"], "no-store")
                self.assertNotIn("set-cookie", headers)
                self.assertNotIn("etag", headers)

    def test_a_signed_in_visitor_gets_the_same_document_and_grant(self):
        anyone = self.fetch(origin=ALLOWED)
        self.host.identify = lambda handler: {"id": "u_root", "name": "Root", "admin": True}
        again = self.fetch(origin=ALLOWED, headers={"Cookie": "cb_session=whatever"})
        self.assertEqual(again[2], anyone[2])
        self.assertEqual(again[1]["access-control-allow-origin"], ALLOWED)

    def test_the_visitors_cookie_is_not_part_of_the_answer_so_a_credentialed_read_is_not_allowed(self):
        headers = self.fetch(origin=ALLOWED, headers={"Cookie": "cb_session=x"})[1]
        self.assertNotIn("access-control-allow-credentials", headers)


# The index varies by referrer. Rendered Markdown pages also vary by session cookie.
PAGE_VARIANTS = {"/": "Referer", "/alpha/": "Referer, Cookie", "/alpha/index.html": "Referer, Cookie"}


class NowhereElseTests(OriginCase):
    host_options = {"config": {"public_url": BASE, "admins": [], "providers": PROVIDERS,
                               "listing_origins": [ALLOWED]}}

    def test_no_other_address_or_answer_carries_a_cross_origin_header_or_a_vary(self):
        requests = [
            ("GET", "/"), ("HEAD", "/"), ("GET", "/alpha/"), ("HEAD", "/alpha/"), ("GET", "/alpha"),
            ("GET", "/alpha/index.html"), ("GET", "/coded/"), ("GET", "/alpha/missing"), ("GET", "/missing/"),
            ("GET", "/alpha/api/x"), ("POST", "/alpha/api/x"), ("GET", "/favicon.ico"),
            ("GET", "/_host/theme.css"), ("GET", "/_host/host.css"), ("GET", "/_host/client.js"),
            ("GET", "/_host/nothing"), ("GET", "/_host/"), ("GET", "/_host"), ("GET", "/_host/pins"),
            ("GET", "/_host/pins.json/"), ("GET", "/_host/Pins.json"), ("GET", "/_host/pins.json.x"),
            ("GET", "/_host/login/google?next=/alpha/"), ("GET", "/_host/login/nobody"),
            ("GET", "/_host/callback/google"), ("GET", "/_host/people"), ("POST", "/_host/people"),
            ("POST", "/_host/logout"), ("POST", "/_host/enter/coded"), ("GET", "/_host/enter/coded"),
            ("POST", LISTING), ("PUT", LISTING), ("DELETE", LISTING), ("PATCH", LISTING),
            ("OPTIONS", LISTING), ("OPTIONS", "/"), ("OPTIONS", "/_host/theme.css"), ("OPTIONS", "/alpha/api/x"),
            ("POST", "/_host/theme.css"), ("POST", "/"),
        ]
        for origin in (ALLOWED, "https://evil.test", None):
            for method, path in requests:
                with self.subTest(method=method, path=path, origin=origin):
                    headers = self.fetch(path, method, origin=origin,
                                         headers={"Access-Control-Request-Method": "GET",
                                                  "Access-Control-Request-Headers": "x-custom"},
                                         body=b"x" if method in ("POST", "PUT", "PATCH", "DELETE") else None)[1]
                    if method in ("GET", "HEAD") and path in PAGE_VARIANTS:
                        self.assertEqual(headers.pop("vary", None), PAGE_VARIANTS[path])
                    self.assertEqual(cross_origin_headers(headers), [])

    def test_a_pin_page_with_the_allowed_origin_is_not_readable_across_origins(self):
        status, headers, body = self.fetch("/alpha/", origin=ALLOWED)
        self.assertEqual(status, 200)
        self.assertEqual(headers.pop("vary", None), "Referer, Cookie")
        self.assertEqual(cross_origin_headers(headers), [])

    def test_the_methods_the_listing_refuses_are_refused_with_no_grant(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            with self.subTest(method=method):
                status, headers, body = self.fetch(LISTING, method, origin=ALLOWED,
                                                   headers={"Access-Control-Request-Method": "GET"},
                                                   body=b"x" if method != "OPTIONS" else None)
                self.assertEqual(status, 405)
                self.assertEqual(headers["allow"], "GET, HEAD")
                self.assertEqual(cross_origin_headers(headers), [])

    def test_a_preflight_is_answered_as_any_other_options_request_is(self):
        status, headers, body = self.fetch(LISTING, "OPTIONS", origin=ALLOWED, headers={
            "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "x-custom"})
        self.assertEqual(status, 405)
        self.assertEqual(self.fetch("/", "OPTIONS")[0], 405)


class NoOriginsTests(OriginCase):
    """Without the key, or with an empty list, the board is exactly as it was."""

    host_options = {"config": {"public_url": BASE, "admins": [], "providers": {}}}

    def check_none(self):
        for origin in (None, ALLOWED, "null", "*", "https://example.org.evil.test"):
            for method in ("GET", "HEAD"):
                with self.subTest(origin=origin, method=method):
                    status, headers, body = self.fetch(origin=origin, method=method)
                    self.assertEqual(status, 200)
                    self.assertEqual(cross_origin_headers(headers), [])
                    self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(self.fetch(origin=ALLOWED)[2], self.host.registry.listing(BASE))

    def test_without_the_key_there_is_no_cross_origin_header_and_no_vary(self):
        self.check_none()


class EmptyListTests(NoOriginsTests):
    host_options = {"config": {"public_url": BASE, "admins": [], "providers": {}, "listing_origins": []}}


class NoConfigTests(NoOriginsTests):
    host_options = {}

    def check_none(self):
        for origin in (None, ALLOWED):
            with self.subTest(origin=origin):
                status, headers, body = self.fetch(origin=origin)
                self.assertEqual(status, 200)
                self.assertEqual(cross_origin_headers(headers), [])


class VaryTests(TempDirCase):
    def test_vary_is_added_when_there_is_none(self):
        self.assertEqual(Reply(200).vary("Origin").headers, [("Vary", "Origin")])

    def test_vary_is_merged_into_an_existing_one(self):
        self.assertEqual(Reply(200, headers=[("Vary", "Accept-Encoding")]).vary("Origin").headers,
                         [("Vary", "Accept-Encoding, Origin")])
        self.assertEqual(Reply(200, headers=[("X", "y"), ("vary", "Cookie, Accept")]).vary("Origin").headers,
                         [("X", "y"), ("vary", "Cookie, Accept, Origin")])

    def test_a_vary_that_already_names_it_or_is_star_is_left_alone(self):
        for existing in ("Origin", "accept, ORIGIN", "*"):
            with self.subTest(existing=existing):
                self.assertEqual(Reply(200, headers=[("Vary", existing)]).vary("Origin").headers,
                                 [("Vary", existing)])


    def vary(self, *fields):
        return Reply(200, headers=[("X", "y")] + [("Vary", field) if isinstance(field, str) else field
                                                   for field in fields]).vary("Origin").headers

    def tokens(self, headers):
        """Every token of every Vary field, lower-cased, in order."""
        return [part.strip().lower() for name, value in headers if name.lower() == "vary"
                for part in value.split(",") if part.strip()]

    def test_a_second_vary_field_that_already_names_it_is_left_alone(self):
        self.assertEqual(self.vary("Accept-Encoding", "Origin"),
                         [("X", "y"), ("Vary", "Accept-Encoding"), ("Vary", "Origin")])
        self.assertEqual(self.vary("Accept-Encoding", "Cookie, Origin", "Accept"),
                         [("X", "y"), ("Vary", "Accept-Encoding"), ("Vary", "Cookie, Origin"), ("Vary", "Accept")])

    def test_it_is_added_once_when_several_vary_fields_do_not_name_it(self):
        headers = self.vary("Accept-Encoding", "Cookie", "Accept")
        self.assertEqual(self.tokens(headers).count("origin"), 1)
        self.assertEqual(self.tokens(headers), ["accept-encoding", "origin", "cookie", "accept"])
        self.assertEqual(headers[0], ("X", "y"))
        self.assertEqual(len([name for name, _ in headers if name.lower() == "vary"]), 3)

    def test_a_token_in_any_case_in_any_field_counts(self):
        for fields in (("accept", "ORIGIN"), ("Accept", "oRiGiN, cookie"), ("ORIGIN", "accept"),
                       ("accept,  origin ", "cookie"), ("accept", "cookie", "Origin")):
            with self.subTest(fields=fields):
                headers = self.vary(*fields)
                self.assertEqual(self.tokens(headers).count("origin"), 1)
                self.assertEqual(headers, [("X", "y")] + [("Vary", field) for field in fields])
        mixed = Reply(200, headers=[("vary", "Accept-Encoding"), ("VARY", "Origin")]).vary("origin").headers
        self.assertEqual(mixed, [("vary", "Accept-Encoding"), ("VARY", "Origin")])

    def test_a_star_in_any_field_is_left_alone(self):
        for fields in (("*",), ("Accept", "*"), ("*", "Accept"), ("Accept, *", "Cookie"), (" * ",)):
            with self.subTest(fields=fields):
                self.assertEqual(self.vary(*fields), [("X", "y")] + [("Vary", field) for field in fields])

    def test_a_token_that_only_contains_the_name_does_not_count(self):
        headers = self.vary("X-Origin", "Origin-Trial, Accept-Origin")
        self.assertEqual(self.tokens(headers).count("origin"), 1)
        self.assertEqual(self.tokens(headers), ["x-origin", "origin", "origin-trial", "accept-origin"])

    def test_other_headers_are_untouched_and_a_missing_vary_is_added_last(self):
        reply = Reply(200, headers=[("A", "1"), ("B", "2")])
        self.assertEqual(reply.vary("Origin").headers, [("A", "1"), ("B", "2"), ("Vary", "Origin")])
        self.assertEqual(reply.vary("Origin").headers, [("A", "1"), ("B", "2"), ("Vary", "Origin")])  # and once

if __name__ == "__main__":
    import unittest
    unittest.main()
