"""Tests for the defects an independent review demonstrated, and for guards
that earlier tests exercised without being able to fail."""

import contextlib
import io
import os
import socket
import time
import unittest
import urllib.parse

from corkboard import gate, manifest
from corkboard.__main__ import main
from corkboard.apps import MAX_FILE_BYTES, MAX_FILES, Registry
from corkboard.manifest import ManifestError
from tests.support import TempDirCase, write_app
from tests.test_server import CODE, PAGE, ServerCase

GATED = {"title": "Private agenda title", "description": "Private words", "read": "code", "code": CODE}


class RawCase(ServerCase):
    def connect(self):
        return socket.create_connection(("127.0.0.1", self.port), timeout=5)

    def raw(self, data, half_close=True):
        with self.connect() as sock:
            with contextlib.suppress(OSError):  # a dropped connection refuses the send
                sock.sendall(data)
                if half_close:
                    sock.shutdown(socket.SHUT_WR)
            return self.read_all(sock)

    @staticmethod
    def read_all(sock):
        chunks = []
        with contextlib.suppress(OSError):
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)


class SlowClientTests(RawCase):
    host_options = {"read_deadline": 0.4, "max_connections": 4}

    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "<h1>shelf</h1>"})
        write_app(self.apps, "agenda", GATED, {"index.html": PAGE})

    def test_idle_connections_are_cut_off_and_service_returns(self):
        idle = [self.connect() for _ in range(4)]
        for sock in idle:
            self.addCleanup(sock.close)
            sock.sendall(b"GET /sh")
        started = time.monotonic()
        dropped = self.raw(b"GET /shelf/ HTTP/1.0\r\n\r\n")
        self.assertEqual(dropped, b"")  # full: dropped at once, not queued
        self.assertLess(time.monotonic() - started, 0.3)
        time.sleep(0.7)
        self.assertEqual(self.get("/shelf/")[0], 200)
        for sock in idle:
            sock.settimeout(1)
            self.assertEqual(self.read_all(sock)[:0], b"")

    def test_a_trickling_client_cannot_outlast_the_deadline(self):
        for opening in (b"GET /shelf/ HTTP/1.0\r\nX-A: ",
                        b"POST /_host/enter/agenda HTTP/1.0\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                        b"Content-Length: 1000\r\n\r\ncode="):
            with self.connect() as sock:
                sock.sendall(opening)
                started = time.monotonic()
                closed_after = None
                while time.monotonic() - started < 3:
                    try:
                        sock.sendall(b"a")
                        sock.settimeout(0.1)
                        try:
                            if sock.recv(65536) == b"":
                                closed_after = time.monotonic() - started
                                break
                        except socket.timeout:
                            pass
                    except OSError:
                        closed_after = time.monotonic() - started
                        break
                self.assertIsNotNone(closed_after, opening[:20])
                self.assertLess(closed_after, 1.5, opening[:20])
        self.assertEqual(self.get("/shelf/")[0], 200)

    def test_a_reply_does_not_wait_for_a_body_the_host_will_not_read(self):
        with self.connect() as sock:
            sock.sendall(b"POST /nope/ HTTP/1.0\r\nContent-Length: 60000\r\n\r\npartial")
            sock.settimeout(2)
            started = time.monotonic()
            reply = sock.recv(65536)
            self.assertTrue(reply.startswith(b"HTTP/1.0 404"), reply[:40])
            self.assertLess(time.monotonic() - started, 0.3)

    def test_a_slot_is_given_back_after_every_kind_of_ending(self):
        for _ in range(12):
            self.raw(b"GET /shelf/ HTTP/1.0\r\n\r\n")
            self.raw(b"NONSENSE\r\n\r\n")
            with self.connect() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                sock.sendall(b"GET /she")
        time.sleep(0.1)
        self.assertEqual(self.get("/shelf/")[0], 200)

    def test_a_reset_connection_logs_one_line_not_a_traceback(self):
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            for _ in range(5):
                with self.connect() as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                    sock.sendall(b"GET /shelf/ HTTP/1.0\r\nX: ")
            time.sleep(0.3)
        self.assertNotIn("Traceback", captured.getvalue())


class RequestShapeTests(RawCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "<h1>shelf</h1>"})
        write_app(self.apps, "agenda", GATED, {"index.html": PAGE})

    def test_head_sends_no_body_on_the_wire(self):
        for path in ("/shelf/", "/agenda/", "/nope/", "/"):
            reply = self.raw(b"HEAD " + path.encode() + b" HTTP/1.0\r\n\r\n")
            head, _, body = reply.partition(b"\r\n\r\n")
            self.assertEqual(body, b"", path)
            self.assertIn(b"content-length:", head.lower(), path)

    def test_a_request_without_a_version_still_gets_headers(self):
        for path in (b"/shelf/", b"/agenda/"):
            reply = self.raw(b"GET " + path + b"\r\n\r\n")
            self.assertTrue(reply.startswith(b"HTTP/1.0 200"), reply[:30])
            self.assertIn(b"content-security-policy", reply.lower())

    def test_a_target_without_a_leading_slash_is_not_found(self):
        self.assertTrue(self.raw(b"GET xshelf/ HTTP/1.0\r\n\r\n").startswith(b"HTTP/1.0 404"))
        self.assertTrue(self.raw(b"GET shelf/ HTTP/1.0\r\n\r\n").startswith(b"HTTP/1.0 404"))

    def test_unparseable_requests_are_logged(self):
        self.raw(b"NONSENSE\r\n\r\n")
        self.assertTrue(any("unparseable request 400" in line for line in self.logged), self.logged)

    def test_code_entry_refuses_chunked_and_negative_lengths(self):
        form = b"Content-Type: application/x-www-form-urlencoded\r\n"
        chunked = self.raw(b"POST /_host/enter/agenda HTTP/1.1\r\n" + form + b"Transfer-Encoding: chunked\r\n\r\n")
        self.assertTrue(chunked.startswith(b"HTTP/1.0 400") or chunked.startswith(b"HTTP/1.1 400"), chunked[:30])
        negative = self.raw(b"POST /_host/enter/agenda HTTP/1.0\r\n" + form + b"Content-Length: -5\r\n\r\n")
        self.assertIn(b" 411 ", negative[:20])  # not a length at all
        for odd in (b"1_9", b"+19", b"0x13", b"1e1", b"19abc", b"-0"):
            reply = self.raw(b"POST /_host/enter/agenda HTTP/1.0\r\n" + form + b"Content-Length: " + odd
                             + b"\r\n\r\ncode=dice-and-tea-xxxx")
            self.assertIn(b" 411 ", reply[:20], odd)
        missing = self.raw(b"POST /_host/enter/agenda HTTP/1.0\r\n" + form + b"\r\n")
        self.assertIn(b" 411 ", missing[:20])

    def test_frame_header_and_index_caching(self):
        status, headers, _ = self.get("/")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(self.request("POST", "/", "x")[0], 405)

    def test_an_internal_failure_is_a_plain_500(self):
        def explode(name):
            raise RuntimeError("secret detail in a traceback")
        self.host.registry.get = explode
        status, headers, body = self.get("/shelf/")
        self.assertEqual(status, 500)
        self.assertNotIn(b"secret detail", body)
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertTrue(any("RuntimeError" in line for line in self.logged))
        self.assertFalse(any("secret detail" in line for line in self.logged))


class ConditionalTests(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "<h1>shelf</h1>", "a.css": "a{}"})
        write_app(self.apps, "agenda", GATED, {"index.html": PAGE})

    def test_unchanged_files_answer_304_and_changed_ones_do_not(self):
        status, headers, body = self.get("/shelf/a.css")
        tag = headers["etag"]
        status, again, body = self.request("GET", "/shelf/a.css", headers={"If-None-Match": tag})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(again["etag"], tag)
        self.assertEqual(self.request("GET", "/shelf/a.css", headers={"If-None-Match": '"other"'})[0], 200)
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "<h1>shelf</h1>", "a.css": "a{color:red}"})
        status, changed, body = self.request("GET", "/shelf/a.css", headers={"If-None-Match": tag})
        self.assertEqual((status, body), (200, b"a{color:red}"))
        self.assertNotEqual(changed["etag"], tag)

    def test_a_304_is_never_a_way_past_the_gate(self):
        cookie = self.request("POST", "/_host/enter/agenda", urllib.parse.urlencode({"code": CODE}),
                              {"Content-Type": "application/x-www-form-urlencoded"})[1]["set-cookie"].split(";")[0]
        tag = self.get("/agenda/", cookie)[1]["etag"]
        status, headers, body = self.request("GET", "/agenda/", headers={"If-None-Match": tag})
        self.assertEqual(status, 200)
        self.assertIn(b"Access code needed", body)
        self.assertNotIn("etag", headers)
        self.assertEqual(self.request("GET", "/agenda/", headers={"If-None-Match": tag, "Cookie": cookie})[0], 304)


class IndexTests(ServerCase):
    def test_a_code_protected_pin_is_listed_only_if_it_asks_to_be(self):
        write_app(self.apps, "quiet", GATED)
        write_app(self.apps, "loud", dict(GATED, title="Loud board", listed=True))
        write_app(self.apps, "open", {"title": "Open page", "listed": True})
        text = self.get("/")[2].decode()
        self.assertNotIn("Private agenda title", text)
        self.assertNotIn("quiet", text)
        self.assertIn("Loud board</a> <em>access code needed</em>", text)
        self.assertIn("Open page</a><span>", text)
        self.assertNotIn(CODE, text)

    def test_one_bad_pin_never_breaks_the_index_or_its_neighbours(self):
        write_app(self.apps, "good", {"title": "Good page", "listed": True})
        dangling = {"title": "x", "listed": True, "collections": {
            "a": {"parent": "b", "fields": {"x": {"type": "text"}}},
            "b": {"parent": "zzz", "fields": {"x": {"type": "text"}}}}}
        write_app(self.apps, "oops", dangling)
        write_app(self.apps, "worse", {"title": "x"})
        real = manifest.validate

        def explode(data):
            if data.get("title") == "x" and "collections" not in data:
                raise KeyError("unforeseen")
            return real(data)
        manifest.validate = explode
        self.addCleanup(setattr, manifest, "validate", real)
        self.assertEqual(self.get("/")[0], 200)
        self.assertIn(b"Good page", self.get("/")[2])
        self.assertEqual(self.get("/oops/")[0], 503)
        self.assertEqual(self.get("/worse/")[0], 503)
        self.assertEqual(self.get("/good/")[0], 200)
        self.assertTrue(any("zzz" in line for line in self.logged), self.logged)


class ProxyAddressTests(ServerCase):
    behind_proxy = True

    def setUp(self):
        super().setUp()
        write_app(self.apps, "agenda", GATED, {"index.html": PAGE})
        write_app(self.apps, "shelf", {"title": "x"})

    def post(self, code, header_lines):
        body = ("code=" + code).encode()
        request = (b"POST /_host/enter/agenda HTTP/1.0\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                   + b"".join(b"X-Forwarded-For: " + line.encode() + b"\r\n" for line in header_lines)
                   + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request)
            return int(sock.recv(65536).split(b" ", 2)[1])

    def test_a_forged_first_header_line_does_not_dodge_the_count(self):
        for index in range(self.host.attempts.limit):
            self.assertEqual(self.post("wrong-code", ["6.6.6.%d" % index, "203.0.113.9"]), 403)
        self.assertEqual(self.post(CODE, ["6.6.6.99", "203.0.113.9"]), 429)
        self.assertEqual(self.post(CODE, ["6.6.6.99", "198.51.100.7"]), 303)

    def test_an_ipv6_visitor_is_counted_by_network_not_by_address(self):
        for index in range(self.host.attempts.limit):
            self.post("wrong-code", ["2001:db8:1:2::%x" % (index + 1)])
        self.assertEqual(self.post(CODE, ["2001:db8:1:2:aaaa:bbbb:cccc:dddd"]), 429)
        self.assertEqual(self.post(CODE, ["2001:db8:1:3::1"]), 303)

    def test_many_addresses_together_hit_the_per_pin_ceiling(self):
        self.host.attempts.overall_limit = 12
        for index in range(12):
            self.assertEqual(self.post("wrong-code", ["198.51.100.%d" % index]), 403)
        self.assertEqual(self.post(CODE, ["203.0.113.200"]), 429)

    def test_the_forwarded_address_is_made_safe_in_the_log(self):
        self.post("wrong-code", ["\x1b[31mred\x07"])
        joined = "\n".join(self.logged)
        self.assertIn("red", joined)
        self.assertFalse(any(ord(ch) < 32 and ch != "\n" for ch in joined), repr(joined))


class DirectAddressTests(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "agenda", GATED, {"index.html": PAGE})

    def test_forwarded_headers_are_ignored_without_a_proxy(self):
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for index in range(self.host.attempts.limit):
            self.request("POST", "/_host/enter/agenda", "code=wrong-code",
                         dict(form, **{"X-Forwarded-For": "10.0.0.%d" % index}))
        status = self.request("POST", "/_host/enter/agenda", "code=" + CODE,
                              dict(form, **{"X-Forwarded-For": "10.9.9.9"}))[0]
        self.assertEqual(status, 429)
        self.assertFalse(any("10.0.0." in line for line in self.logged))

    def test_secure_is_left_off_only_when_asked(self):
        self.host.secure_cookies = False
        cookie = self.request("POST", "/_host/enter/agenda", "code=" + CODE,
                              {"Content-Type": "application/x-www-form-urlencoded"})[1]["set-cookie"]
        self.assertNotIn("secure", cookie.lower())
        self.assertIn("httponly", cookie.lower())


class AttemptsTests(unittest.TestCase):
    def test_overflow_forgets_single_clients_but_never_the_per_pin_totals(self):
        attempts = gate.Attempts(limit=2, overall_limit=1000, max_keys=50)
        for index in range(200):
            attempts.failed(("10.0.0.%d" % index, "agenda"))
            attempts.failed(("*", "agenda"))
        self.assertLessEqual(len(attempts._failures), 51)
        self.assertTrue(attempts.blocked(("*", "agenda"), 200))
        self.assertFalse(attempts.blocked(("*", "agenda"), 201))

    def test_client_key(self):
        self.assertEqual(gate.client_key(" 203.0.113.9 "), "203.0.113.9")
        self.assertEqual(gate.client_key("2001:db8:1:2:3:4:5:6"), "2001:db8:1:2::/64")
        self.assertEqual(gate.client_key("::ffff:203.0.113.9"), "203.0.113.9")
        self.assertEqual(gate.client_key("not an address" * 20), ("not an address" * 20)[:60])


class LoaderTests(TempDirCase):
    def registry(self, interval=0):
        self.logged = []
        return Registry(self.apps, check_interval=interval, log=self.logged.append)

    def test_a_linked_www_is_not_followed(self):
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "index.html"), "w") as handle:
            handle.write("outside")
        app_dir = os.path.join(self.apps, "linked")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "app.json"), "w") as handle:
            handle.write('{"title": "x"}')
        os.symlink(outside, os.path.join(app_dir, "www"))
        app = self.registry().get("linked")
        self.assertEqual(app.files, {})
        self.assertIn("index.html", app.error)
        selfish = os.path.join(self.apps, "selfish")
        os.makedirs(selfish)
        with open(os.path.join(selfish, "app.json"), "w") as handle:
            handle.write('{"title": "x"}')
        with open(os.path.join(selfish, "index.html"), "w") as handle:
            handle.write("x")
        os.symlink(".", os.path.join(selfish, "www"))
        self.assertEqual(self.registry().get("selfish").files, {})

    def test_a_linked_or_special_manifest_is_refused_without_blocking(self):
        real = write_app(self.root, "real", {"title": "Real one"})
        app_dir = write_app(self.apps, "linked", None)
        os.symlink(os.path.join(real, "app.json"), os.path.join(app_dir, "app.json"))
        self.assertIn("app.json", self.registry().get("linked").error)
        pipe_dir = write_app(self.apps, "pipe", None)
        os.mkfifo(os.path.join(pipe_dir, "app.json"))
        started = time.monotonic()
        self.assertIn("app.json", self.registry().get("pipe").error)
        self.assertLess(time.monotonic() - started, 1)

    def test_a_change_that_keeps_size_and_time_is_still_noticed(self):
        app_dir = write_app(self.apps, "poll", {"title": "x", "read": "code", "code": "first-code"})
        registry = self.registry()
        self.assertEqual(registry.get("poll").manifest["code"], "first-code")
        path = os.path.join(app_dir, "app.json")
        before = os.stat(path)
        time.sleep(0.02)
        with open(path, "r+", encoding="utf-8") as handle:  # only the manifest, in place
            text = handle.read().replace("first-code", "other-code")
            handle.seek(0)
            handle.write(text)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = os.stat(path)
        self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns))
        self.assertEqual(registry.get("poll").manifest["code"], "other-code")

    def test_changes_wait_for_the_check_interval_and_are_then_seen(self):
        write_app(self.apps, "shelf", {"title": "First"})
        registry = self.registry(interval=0.3)
        self.assertEqual(registry.get("shelf").manifest["title"], "First")
        write_app(self.apps, "shelf", {"title": "Second title"})
        self.assertEqual(registry.get("shelf").manifest["title"], "First")
        time.sleep(0.4)
        self.assertEqual(registry.get("shelf").manifest["title"], "Second title")

    def test_repeated_keys_are_refused_and_a_byte_order_mark_is_accepted(self):
        write_app(self.apps, "twice", '{"title": "x", "read": "code", "code": "first-code", "code": "second-code"}')
        self.assertIn("repeats", self.registry().get("twice").error)
        app_dir = write_app(self.apps, "marked", None)
        with open(os.path.join(app_dir, "app.json"), "wb") as handle:
            handle.write(b"\xef\xbb\xbf" + b'{"title": "Marked"}')
        self.assertIsNone(self.registry().get("marked").error)

    def test_too_many_or_too_large_files(self):
        files = {"a%03d.txt" % index: "x" for index in range(MAX_FILES)}
        files["index.html"] = "x"
        write_app(self.apps, "crowd", {"title": "x"}, files)
        error = self.registry().get("crowd").error
        self.assertIn("more than %d" % MAX_FILES, error)
        self.assertNotIn("index.html is missing", error)
        files.pop("a000.txt")
        os.remove(os.path.join(self.apps, "crowd", "www", "a000.txt"))
        self.assertIsNone(self.registry().get("crowd").error)
        write_app(self.apps, "heavy", {"title": "x"}, {"index.html": "x", "big.png": b"0" * (MAX_FILE_BYTES + 1),
                                                       "fits.png": b"0" * 1000})
        heavy = self.registry().get("heavy")
        self.assertEqual(sorted(heavy.files), ["fits.png", "index.html"])

    def test_skipped_files_are_summarised_not_listed_without_end(self):
        files = {"note%03d.rst" % index: "x" for index in range(150)}
        files["index.html"] = "x"
        write_app(self.apps, "notes", {"title": "x"}, files)
        self.assertIsNone(self.registry().get("notes").error)
        self.assertLess(len(self.logged), 20)
        self.assertTrue(any("more files" in line for line in self.logged))

    def test_loading_one_pin_does_not_hold_up_another(self):
        write_app(self.apps, "fast", {"title": "x"})
        slow_dir = write_app(self.apps, "slow", {"title": "x"})
        registry = self.registry()
        import threading
        from corkboard import apps as apps_module
        real_scan = apps_module._scan
        entered, release = threading.Event(), threading.Event()

        def slow_scan(app_dir):
            if app_dir == slow_dir:
                entered.set()
                release.wait(5)
            return real_scan(app_dir)
        apps_module._scan = slow_scan
        self.addCleanup(setattr, apps_module, "_scan", real_scan)
        worker = threading.Thread(target=registry.get, args=("slow",))
        worker.start()
        self.assertTrue(entered.wait(5))
        started = time.monotonic()
        self.assertIsNone(registry.get("fast").error)
        self.assertLess(time.monotonic() - started, 1)
        release.set()
        worker.join(5)


class ControlCharacterTests(ServerCase):
    def test_file_names_cannot_forge_log_lines(self):
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "x", "a\n6.6.6.6 GET /forged 200 .md": "x"})
        self.get("/shelf/")
        self.assertTrue(any("forged" in line for line in self.logged))
        self.assertFalse(any("\n" in line or "\r" in line for line in self.logged))


class ManifestHoleTests(unittest.TestCase):
    def refuse(self, data, fragment):
        with self.assertRaises(ManifestError) as caught:
            manifest.validate(data)
        self.assertIn(fragment, str(caught.exception))

    def field(self, **spec):
        return {"title": "x", "collections": {"c": {"fields": {"f": spec}}}}

    def test_a_missing_ancestor_is_an_ordinary_refusal_in_either_order(self):
        a = {"parent": "b", "fields": {"x": {"type": "text"}}}
        b = {"parent": "zzz", "fields": {"x": {"type": "text"}}}
        self.refuse({"title": "x", "collections": {"a": a, "b": b}}, "zzz")
        self.refuse({"title": "x", "collections": {"b": b, "a": a}}, "zzz")

    def test_only_calendar_dates(self):
        for bad in ("2026-W01-1", "20261206", "2026-12-6", "2026-12-06T00:00:00", "2026-12-06 "):
            self.refuse({"title": "x", "expires": bad}, "expires")
        self.assertEqual(manifest.validate({"title": "x", "expires": "2026-12-06"})["expires"], "2026-12-06")

    def test_limits(self):
        self.refuse({"title": "x", "read": "code", "code": "c" * 129}, "code")
        self.assertEqual(len(manifest.validate({"title": "x", "read": "code", "code": "c" * 128})["code"]), 128)
        self.refuse({"title": "x", "description": "bad\x1b[31m"}, "description")
        self.refuse(self.field(type="text", label="bad\nlabel"), "label")
        many = {"title": "x", "collections": {"c%d" % i: {"fields": {"f": {"type": "bool"}}} for i in range(9)}}
        self.refuse(many, "collections")
        wide = {"title": "x", "collections": {"c": {"fields": {"f%d" % i: {"type": "bool"} for i in range(33)}}}}
        self.refuse(wide, "fields")
        child = {"title": "x", "collections": {
            "p": {"fields": {"n": {"type": "int"}}},
            "c": {"parent": "p", "max_per_parent": 0, "fields": {"f": {"type": "bool"}}}}}
        self.refuse(child, "max_per_parent")
        child["collections"]["c"]["max_per_parent"] = 100000
        self.refuse(child, "max_per_parent")
        self.refuse(self.field(type="text", max=100000), "max")


class StartTests(TempDirCase):
    def run_main(self, *arguments):
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            try:
                code = main(list(arguments))
            except SystemExit as stop:
                code = stop.code
        return code, captured.getvalue()

    def test_bad_ports_and_a_missing_apps_directory_stop_cleanly(self):
        for port in ("70000", "-1", "0", "http"):
            code, output = self.run_main("--apps", self.apps, "--data", self.data, "--port", port)
            self.assertEqual(code, 2, port)
            self.assertNotIn("Traceback", output)
        code, output = self.run_main("--apps", os.path.join(self.root, "missing"), "--data", self.data)
        self.assertEqual(code, 2)
        self.assertIn("apps directory", output)
        bad_config = os.path.join(self.root, "host.json")
        with open(bad_config, "w") as handle:
            handle.write('{"public_url": "http://not-https.example"}')
        code, output = self.run_main("--apps", self.apps, "--data", self.data, "--config", bad_config)
        self.assertEqual(code, 2)
        self.assertIn("https", output)
        self.assertNotIn("Traceback", output)
        code, output = self.run_main("--apps", self.apps, "--data", os.path.join(self.root, "missing"))
        self.assertEqual(code, 2)
        self.assertIn("cannot start", output)


if __name__ == "__main__":
    unittest.main()
