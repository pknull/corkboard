import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
import unittest
import urllib.parse

from corkboard import signin
from corkboard.server import Host, make_server
from tests.support import TempDirCase, write_app

CODE = "dice-and-tea"
PAGE = "<h1>secret agenda</h1>"


class ServerCase(TempDirCase):
    behind_proxy = False
    host_options = {}

    def setUp(self):
        super().setUp()
        self.logged = []
        self.host = Host(
            apps_dir=self.apps, data_dir=self.data, check_interval=0,
            secure_cookies=True, behind_proxy=self.behind_proxy, log=self.logged.append,
            **self.host_options,
        )
        self.server = make_server(self.host, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            headers = {}
            for name, value in response.getheaders():  # repeated headers are kept, one per line
                name = name.lower()
                headers[name] = headers[name] + "\n" + value if name in headers else value
            return response.status, headers, response.read()
        finally:
            conn.close()

    def get(self, path, cookie=None):
        return self.request("GET", path, headers={"Cookie": cookie} if cookie else None)

    def enter(self, app, code, extra=None):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        headers.update(extra or {})
        return self.request("POST", "/_host/enter/" + app, urllib.parse.urlencode({"code": code}), headers)

    def cookie_from(self, headers):
        return headers["set-cookie"].split(";", 1)[0]


class PublicTests(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "Game <shelf>", "description": "All & sundry", "listed": True}, {
            "index.html": "<h1>shelf</h1>", "style.css": "body{}", "sub/page.html": "sub",
        })
        write_app(self.apps, "quiet", {"title": "Unlisted thing"})
        write_app(self.apps, "broken", "{")

    def test_index_lists_only_listed_apps_and_escapes(self):
        status, headers, body = self.get("/")
        text = body.decode()
        self.assertEqual(status, 200)
        self.assertIn('href="/shelf/"', text)
        self.assertIn("Game &lt;shelf&gt;", text)
        self.assertIn("All &amp; sundry", text)
        self.assertNotIn("<shelf>", text)
        self.assertNotIn("Unlisted thing", text)
        self.assertNotIn("broken", text)

    def test_page_and_files_are_served_with_types(self):
        status, headers, body = self.get("/shelf/")
        self.assertEqual((status, body), (200, b"<h1>shelf</h1>"))
        self.assertTrue(headers["content-type"].startswith("text/html"))
        status, headers, body = self.get("/shelf/style.css")
        self.assertEqual((status, body), (200, b"body{}"))
        self.assertTrue(headers["content-type"].startswith("text/css"))
        self.assertEqual(self.get("/shelf/sub/page.html")[0], 200)
        self.assertEqual(self.get("/shelf/index.html")[2], b"<h1>shelf</h1>")

    def test_query_string_is_ignored(self):
        self.assertEqual(self.get("/shelf/style.css?v=3")[0], 200)

    def test_bare_name_redirects_to_the_folder(self):
        status, headers, _ = self.get("/shelf")
        self.assertEqual(status, 308)
        self.assertEqual(headers["location"], "/shelf/")

    def test_security_headers_on_every_kind_of_reply(self):
        for path in ("/", "/shelf/", "/shelf/missing", "/nope/", "/broken/", "/_host/host.css"):
            _, headers, _ = self.get(path)
            self.assertIn("default-src 'self'", headers["content-security-policy"], path)
            self.assertIn("frame-ancestors 'none'", headers["content-security-policy"], path)
            self.assertEqual(headers["x-content-type-options"], "nosniff", path)
            self.assertEqual(headers["referrer-policy"], "no-referrer", path)
            self.assertNotIn("access-control-allow-origin", headers, path)
            self.assertNotIn("Python", headers.get("server", ""), path)

    def test_nothing_outside_www_is_reachable(self):
        with open(os.path.join(self.root, "secret.txt"), "w") as handle:
            handle.write("TOPSECRET")
        for path in (
            "/shelf/app.json", "/shelf/../shelf/app.json", "/shelf/www/index.html",
            "/shelf/../../secret.txt", "/shelf/%2e%2e/app.json", "/shelf/..%2f..%2fsecret.txt",
            "/shelf/sub/../../app.json", "/shelf//index.html", "/shelf/sub", "/shelf/sub/",
            "/../secret.txt", "/%2e%2e/secret.txt", "/shelf/index.html/", "/shelf/./index.html",
            "/_host/../shelf/app.json", "/_host/", "/_host/nothing.css",
        ):
            status, _, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"TOPSECRET", body, path)
            self.assertNotIn(b"title", body, path)

    def test_doubled_leading_slash_is_the_same_page_and_never_a_redirect(self):
        status, headers, body = self.get("//shelf/")
        self.assertEqual((status, body), (200, b"<h1>shelf</h1>"))
        status, headers, _ = self.get("//example.org")
        self.assertNotIn("//example.org", headers.get("location", ""))
        self.assertEqual(status, 404)

    def test_unknown_app_is_404_and_broken_app_is_503(self):
        self.assertEqual(self.get("/nope/")[0], 404)
        status, _, body = self.get("/broken/")
        self.assertEqual(status, 503)
        self.assertNotIn(b"json", body.lower())

    def test_pin_gates_offer_a_return_to_the_board(self):
        write_app(self.apps, "coded", {"title": "Coded", "read": "code", "code": CODE})
        write_app(self.apps, "named", {"title": "Named", "read": "people"})
        for path, prompt in (("/coded/", b"Access code needed"), ("/named/", b"Sign-in needed")):
            status, _, body = self.get(path)
            self.assertEqual(status, 200)
            self.assertIn(prompt, body)
            self.assertIn(b'<a href="/">Back to the board</a>', body)

    def test_browser_navigation_to_missing_pin_or_page_offers_a_return(self):
        for path in ("/nope/", "/shelf/missing.html"):
            status, headers, body = self.request("GET", path, headers={"Sec-Fetch-Mode": "navigate"})
            self.assertEqual(status, 404)
            self.assertTrue(headers["content-type"].startswith("text/html"))
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertIn(b'<a href="/">Back to the board</a>', body)
            status, headers, body = self.get(path)
            self.assertEqual((status, body), (404, b"Not found.\n"))
            self.assertNotIn("vary", headers)

    def test_methods(self):
        self.assertEqual(self.request("POST", "/shelf/", "x")[0], 405)
        self.assertEqual(self.request("PUT", "/shelf/index.html", "x")[0], 405)
        self.assertEqual(self.request("DELETE", "/shelf/")[0], 405)
        self.assertEqual(self.request("BREW", "/shelf/")[0], 405)

    def test_head_has_headers_and_no_body(self):
        status, headers, body = self.request("HEAD", "/shelf/")
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(headers["content-length"], str(len("<h1>shelf</h1>")))

    def test_the_client_script_is_served_as_a_script_and_builds_no_markup_from_data(self):
        status, headers, body = self.get("/_host/client.js")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("text/javascript"))
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        code = "\n".join(line for line in body.decode().splitlines() if not line.lstrip().startswith("//"))
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(banned, code, banned)
        self.assertIn("export const host", code)

    def test_scripts_parse(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        scripts = [os.path.join(root, "corkboard", "assets", "client.js")]
        for folder, _, names in os.walk(os.path.join(root, "examples")):
            scripts += [os.path.join(folder, name) for name in names if name.endswith(".js")]
        for script in scripts:
            with open(script, "rb") as handle:
                done = subprocess.run([node, "--input-type=module", "--check"], stdin=handle, capture_output=True)
            self.assertEqual(done.returncode, 0, (script, done.stderr.decode()))

    def test_the_browsers_icon_request_is_answered_quietly(self):
        status, headers, body = self.get("/favicon.ico")
        self.assertEqual((status, body), (204, b""))
        self.assertIn("default-src 'self'", headers["content-security-policy"])

    def test_host_stylesheet_is_served(self):
        status, headers, body = self.get("/_host/host.css")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("text/css"))
        self.assertTrue(body)


class PrivateSourceTests(ServerCase):
    host_options = {"config": {"public_url": "https://board.example", "admins": ["fake:900"], "providers": {}}}

    def test_the_source_stays_off_the_wire_even_for_an_admin(self):
        source = "editor@desk.example:/private-pins/shelf"
        spec = {"title": "Private source shelf", "listed": True, "source": source, "write": "people",
                "collections": {"notes": {"fields": {"text": {"type": "text"}}}}}
        write_app(self.apps, "shelf", spec, {"index.html": "<h1>The shelf</h1>", "other.md": "# Other page"})
        write_app(self.apps, "broken", spec, {"other.html": "no index"})
        admin, token = self.host.accounts.sign_in("fake", "900", "Root")
        self.assertTrue(self.host.is_admin(admin))
        for cookie in (None, f"{signin.SESSION_COOKIE}={token}"):
            for path, want, marker in (("/shelf/", 200, b"The shelf"),
                                       ("/shelf/api/state", 200, b"Private source shelf"),
                                       ("/", 200, b"Private source shelf"),
                                       ("/_host/pins.json", 200, b"Private source shelf"),
                                       ("/_host/people", 200, b"Private source shelf" if cookie else b"Sign in"),
                                       ("/shelf/other.html", 200, b"Other page"),
                                       ("/broken/", 503, b"unavailable"),
                                       ("/shelf/app.json", 404, b"")):
                with self.subTest(path=path, admin=bool(cookie)):
                    status, headers, body = self.get(path, cookie)
                    self.assertEqual(status, want)
                    self.assertIn(marker, body)
                    self.assertNotIn(source.encode(), body)
                    self.assertNotIn(source, repr(headers))
                    if path == "/shelf/api/state":
                        self.assertNotIn("source", json.loads(body)["app"])


class RawRequestTests(ServerCase):
    """Requests a well-behaved client library would refuse to send."""

    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "x"}, {"index.html": "<h1>shelf</h1>"})

    def raw(self, data):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(data)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def test_control_characters_never_reach_the_log(self):
        self.raw(b"G\x1b[31mET /shelf/\x1b[2J HTTP/1.0\r\nX-Forwarded-For: \x1b[0m\r\n\r\n")
        self.raw(b"GET /shelf/\x07\x08bell HTTP/1.0\r\n\r\n")
        joined = "\n".join(self.logged)
        self.assertTrue(joined)
        self.assertFalse(any(ord(ch) < 32 and ch != "\n" for ch in joined), repr(joined))

    def test_malformed_requests_get_a_plain_reply_with_the_usual_headers(self):
        for data in (b"NONSENSE\r\n\r\n", b"GET /shelf/ HTTP/9.9\r\n\r\n",
                     b"GET " + b"/a" * 40000 + b" HTTP/1.0\r\n\r\n",
                     b"GET /shelf/ HTTP/1.0\r\n" + b"X: y\r\n" * 200 + b"\r\n"):
            reply = self.raw(data)
            head = reply.split(b"\r\n\r\n", 1)[0].lower()
            self.assertIn(b"content-security-policy", head, data[:20])
            self.assertNotIn(b"python", reply.lower(), data[:20])
            self.assertNotIn(b"traceback", reply.lower(), data[:20])
            self.assertTrue(reply.endswith(b"Bad request.\n"), data[:20])
        self.assertEqual(self.get("/shelf/")[0], 200)

    def test_a_stalled_body_does_not_break_the_server(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b"POST /shelf/ HTTP/1.0\r\nContent-Length: 500\r\n\r\nshort")
            sock.shutdown(socket.SHUT_WR)
            reply = sock.recv(65536)
        self.assertTrue(reply.startswith(b"HTTP/1.0 405"))
        self.assertEqual(self.get("/shelf/")[0], 200)


class GateTests(ServerCase):
    def setUp(self):
        super().setUp()
        gated = {"title": "Private agenda title", "read": "code", "code": CODE}
        self.files = {"index.html": PAGE, "app.js": "console.log('agenda')", "img/a.png": b"PNGDATA"}
        write_app(self.apps, "agenda", gated, self.files)
        write_app(self.apps, "other", dict(gated, title="Other one"), {"index.html": "<h1>other page</h1>"})
        write_app(self.apps, "shelf", {"title": "Open shelf"}, {"index.html": "<h1>open</h1>"})

    def test_without_the_code_nothing_of_the_app_is_served(self):
        for path in ("/agenda/", "/agenda/index.html", "/agenda/app.js", "/agenda/img/a.png", "/agenda/missing"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(b'action="/_host/enter/agenda"', body, path)
            self.assertNotIn(b"secret agenda", body, path)
            self.assertNotIn(b"console.log", body, path)
            self.assertNotIn(b"PNGDATA", body, path)
            self.assertNotIn(b"Private agenda title", body, path)
            self.assertNotIn(CODE.encode(), body, path)
            self.assertEqual(headers["cache-control"], "no-store", path)

    def test_head_without_the_code_gives_no_content(self):
        status, _, body = self.request("HEAD", "/agenda/app.js")
        self.assertEqual(body, b"")

    def test_right_code_sets_a_scoped_cookie_and_opens_the_app(self):
        status, headers, _ = self.enter("agenda", CODE)
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/agenda/")
        attributes = [part.strip().lower() for part in headers["set-cookie"].split(";")]
        self.assertIn("httponly", attributes)
        self.assertIn("secure", attributes)
        self.assertIn("samesite=lax", attributes)
        self.assertIn("path=/agenda/", attributes)
        self.assertNotIn(CODE, headers["set-cookie"])
        cookie = self.cookie_from(headers)
        self.assertEqual(self.get("/agenda/", cookie)[2], PAGE.encode())
        self.assertEqual(self.get("/agenda/app.js", cookie)[2], b"console.log('agenda')")
        self.assertEqual(self.get("/agenda/missing", cookie)[0], 404)
        self.assertEqual(self.get("/agenda/", cookie)[1]["cache-control"], "private, no-cache")
        self.assertEqual(self.get("/agenda/missing", cookie)[1]["cache-control"], "private, no-cache")

    def test_wrong_code_is_refused_without_a_cookie(self):
        status, headers, body = self.enter("agenda", "not-the-code")
        self.assertEqual(status, 403)
        self.assertNotIn("set-cookie", headers)
        self.assertIn(b'action="/_host/enter/agenda"', body)
        self.assertNotIn(b"secret agenda", body)

    def test_a_cookie_for_one_app_does_not_open_another_with_the_same_code(self):
        cookie = self.cookie_from(self.enter("agenda", CODE)[1])
        name, value = cookie.split("=", 1)
        self.assertIn(b"other page", self.get("/other/", self.cookie_from(self.enter("other", CODE)[1]))[2])
        self.assertNotIn(b"other page", self.get("/other/", cookie)[2])
        forged = name.replace("agenda", "other") + "=" + value
        self.assertNotIn(b"other page", self.get("/other/", forged)[2])

    def test_forged_and_malformed_cookies_are_refused(self):
        name = self.cookie_from(self.enter("agenda", CODE)[1]).split("=", 1)[0]
        for cookie in (name + "=", name + "=0", name + "=" + "0" * 64, name + "=" + CODE,
                       name, "=", ";;;", name + "=é", "a=b; " + name + "=zz; c=d"):
            status, _, body = self.request("GET", "/agenda/", headers={"Cookie": cookie.encode("utf-8").decode("latin-1")})
            self.assertEqual(status, 200, cookie)
            self.assertNotIn(b"secret agenda", body, cookie)

    def test_cookie_is_found_among_others(self):
        cookie = self.cookie_from(self.enter("agenda", CODE)[1])
        self.assertEqual(self.get("/agenda/", "a=b; " + cookie + "; c=d")[2], PAGE.encode())

    def test_changing_the_code_locks_everyone_out(self):
        cookie = self.cookie_from(self.enter("agenda", CODE)[1])
        self.assertEqual(self.get("/agenda/", cookie)[2], PAGE.encode())
        write_app(self.apps, "agenda", {"title": "Private agenda title", "read": "code", "code": "a-new-code"}, self.files)
        self.assertNotIn(b"secret agenda", self.get("/agenda/", cookie)[2])
        self.assertEqual(self.enter("agenda", CODE)[0], 403)
        self.assertEqual(self.enter("agenda", "a-new-code")[0], 303)

    def test_cookie_does_not_survive_a_different_host_key(self):
        cookie = self.cookie_from(self.enter("agenda", CODE)[1])
        self.host.key = b"k" * 32
        self.assertNotIn(b"secret agenda", self.get("/agenda/", cookie)[2])

    def test_entering_a_code_for_a_public_missing_or_broken_app_is_404(self):
        write_app(self.apps, "broken", "{")
        for app in ("shelf", "nope", "broken", "_host", "..", ""):
            self.assertEqual(self.enter(app, CODE)[0], 404, app)

    def test_enter_requires_a_small_form_body(self):
        url = "/_host/enter/agenda"
        body = "code=" + CODE
        self.assertEqual(self.request("POST", url, body, {"Content-Type": "application/json"})[0], 415)
        self.assertEqual(self.request("POST", url, "code=" + "a" * 5000, {"Content-Type": "application/x-www-form-urlencoded"})[0], 413)
        self.assertEqual(self.request("POST", url, "", {"Content-Type": "application/x-www-form-urlencoded"})[0], 403)
        self.assertEqual(self.request("POST", url, "code=a&code=" + CODE, {"Content-Type": "application/x-www-form-urlencoded"})[0], 403)
        self.assertEqual(self.request("POST", url, "other=1", {"Content-Type": "application/x-www-form-urlencoded"})[0], 403)

    def test_repeated_wrong_codes_are_slowed_then_recover(self):
        for _ in range(self.host.attempts.limit):
            self.assertEqual(self.enter("agenda", "wrong-code")[0], 403)
        status, headers, body = self.enter("agenda", CODE)
        self.assertEqual(status, 429)
        self.assertNotIn("set-cookie", headers)
        self.assertEqual(self.enter("other", CODE)[0], 303)
        self.host.attempts.clock = lambda: 10 ** 9
        self.assertEqual(self.enter("agenda", CODE)[0], 303)

    def test_the_code_is_never_logged(self):
        self.enter("agenda", CODE)
        self.enter("agenda", "wrong-code-here")
        self.get("/agenda/?code=" + CODE)
        joined = "\n".join(self.logged)
        self.assertTrue(joined)
        self.assertNotIn(CODE, joined)
        self.assertNotIn("wrong-code-here", joined)

    def test_code_entry_accepts_only_post(self):
        status, headers, _ = self.get("/_host/enter/agenda")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "POST")
        self.assertEqual(self.request("PUT", "/_host/enter/agenda", "code=" + CODE)[0], 405)

    def test_public_app_needs_no_cookie(self):
        self.assertEqual(self.get("/shelf/")[2], b"<h1>open</h1>")


class ProxyTests(ServerCase):
    behind_proxy = True

    def setUp(self):
        super().setUp()
        write_app(self.apps, "agenda", {"title": "x", "read": "code", "code": CODE}, {"index.html": PAGE})

    def test_wrong_codes_are_counted_per_forwarded_client(self):
        for _ in range(self.host.attempts.limit):
            self.enter("agenda", "wrong-code", {"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(self.enter("agenda", CODE, {"X-Forwarded-For": "203.0.113.9"})[0], 429)
        self.assertEqual(self.enter("agenda", CODE, {"X-Forwarded-For": "198.51.100.7"})[0], 303)

    def test_a_client_cannot_dodge_the_count_by_prepending_addresses(self):
        for index in range(self.host.attempts.limit):
            self.enter("agenda", "wrong-code", {"X-Forwarded-For": "10.0.0.%d, 203.0.113.9" % index})
        self.assertEqual(self.enter("agenda", CODE, {"X-Forwarded-For": "10.9.9.9, 203.0.113.9"})[0], 429)


class KeyTests(TempDirCase):
    def test_key_is_created_once_private_and_reused(self):
        first = Host(apps_dir=self.apps, data_dir=self.data, log=lambda line: None)
        path = os.path.join(self.data, "host.key")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(len(first.key), 32)
        second = Host(apps_dir=self.apps, data_dir=self.data, log=lambda line: None)
        self.assertEqual(first.key, second.key)

    def test_a_truncated_key_file_is_refused(self):
        with open(os.path.join(self.data, "host.key"), "wb") as handle:
            handle.write(b"short")
        with self.assertRaises(RuntimeError):
            Host(apps_dir=self.apps, data_dir=self.data, log=lambda line: None)


if __name__ == "__main__":
    unittest.main()
