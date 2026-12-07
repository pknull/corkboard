import os

from corkboard import signin
from corkboard.accounts import Accounts
from corkboard.server import SANDBOX_CSP
from tests.support import write_app
from tests.test_server import ServerCase


MARKER = b"<!-- corkboard:header -->"
HTML = b'<!doctype html><html><head><title>Pin</title></head><body><main>\n' + MARKER + b'\n<p>Pin body.</p></main></body></html>'


class HeaderIncludeTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"))
        self.host.providers = {"fake": {"name": "fake", "label": "Fake sign-in"}}
        person, token = self.host.accounts.sign_in("fake", "1", "Mara <Reader>")
        self.person_id = person["id"]
        self.cookie = f"{signin.SESSION_COOKIE}={token}"
        write_app(self.apps, "sample", {"title": "Pin & title", "description": "Summary <one>"},
                  {"index.html": HTML, "nested/more.html": HTML})

    def test_html_include_uses_manifest_and_contextual_account_controls(self):
        path = "/sample/nested/more.html"
        status, guest, body = self.get(path)
        self.assertEqual(status, 200)
        self.assertNotIn(MARKER, body)
        self.assertIn(b'<main>\n<header class="cb-pin-masthead">', body)
        self.assertIn(b'<a href="/" class="cb-pin-board">Corkboard</a>', body)
        self.assertIn(b"<h1>Pin &amp; title</h1>", body)
        self.assertIn(b"Summary &lt;one&gt;", body)
        self.assertIn(b'href="/_host/login/fake?next=/sample/nested/more.html"', body)

        status, signed, body = self.request("GET", path,
                                          headers={"Cookie": self.cookie, "If-None-Match": guest["etag"]})
        self.assertEqual(status, 200)
        self.assertEqual(signed["cache-control"], "private, no-cache")
        self.assertEqual(signed["vary"], "Referer, Cookie")
        self.assertIn(b"Mara &lt;Reader&gt;", body)
        self.assertIn(b'<input type="hidden" name="next" value="/sample/nested/more.html">', body)
        status, _, body = self.request("GET", path, headers={"If-None-Match": signed["etag"]})
        self.assertEqual(status, 200)
        self.assertNotIn(b"Mara", body)
        status, headers, body = self.request("GET", path, headers={"If-None-Match": guest["etag"]})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(headers["vary"], guest["vary"])

    def test_marker_must_be_a_comment_in_the_body(self):
        html = (b'<html><head>' + MARKER + b'</head><body><script>const a = "' + MARKER
                + b'";</script><textarea>' + MARKER + b'</textarea><template>' + MARKER
                + b'</template><div title="' + MARKER + b'"></div></body></html>')
        write_app(self.apps, "plain", {"title": "HTML only"}, {"index.html": html})
        status, _, body = self.get("/plain/", self.cookie)
        self.assertEqual((status, body), (200, html))

    def test_raw_file_etag_cannot_hide_the_first_rendered_header(self):
        original = self.host.registry.get("sample").files["index.html"][2]
        status, headers, page = self.request("GET", "/sample/", headers={"If-None-Match": original})
        self.assertEqual(status, 200)
        self.assertNotEqual(headers["etag"], original)
        status, head, empty = self.request("HEAD", "/sample/")
        self.assertEqual((status, empty), (200, b""))
        self.assertEqual(head["etag"], headers["etag"])
        self.assertEqual(int(head["content-length"]), len(page))

    def test_sandbox_include_uses_static_links_and_preserves_policy_and_gate(self):
        write_app(self.apps, "sealed", {"title": "Private title", "read": "people", "sandbox": True},
                  {"index.html": HTML})
        _, _, denied = self.get("/sealed/")
        self.assertIn(b"Sign-in needed", denied)
        self.assertNotIn(b"Pin body", denied)
        self.assertTrue(self.host.accounts.share(self.person_id, "sealed"))
        status, headers, body = self.get("/sealed/", self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-security-policy"], SANDBOX_CSP)
        self.assertNotIn("vary", headers)
        self.assertNotIn(MARKER, body)
        self.assertIn(b'<a href="/" class="cb-pin-board">Corkboard</a>', body)
        self.assertIn(b'<a href="/_host/signout?next=%2Fsealed%2F">Sign out</a>', body)
        for personal in (b"Mara", b'<form', b'/_host/theme.css'):
            self.assertNotIn(personal, body)
