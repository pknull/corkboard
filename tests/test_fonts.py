"""The board's own fonts: shipped with it, served under /_host/fonts/, and named
by the theme it serves. A copy of theme.css names the families and loads nothing."""

import hashlib
import os
import re
import unittest

from corkboard import server
from corkboard.check import check
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "corkboard", "assets")
FONT_DIR = os.path.join(ASSETS, "fonts")
FOREVER = "public, max-age=31536000, immutable"
FAMILIES = ("Source Serif 4", "IBM Plex Sans", "JetBrains Mono")


def font_files():
    return sorted(name for name in os.listdir(FONT_DIR) if name != "NOTICE")


def read(*parts):
    with open(os.path.join(ASSETS, *parts), "rb") as handle:
        return handle.read()


def uncommented(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def faces(css):
    return re.findall(r"@font-face\s*\{([^}]*)\}", uncommented(css))


class FontFileTests(unittest.TestCase):
    def test_few_small_woff2_files(self):
        names = font_files()
        self.assertTrue(1 <= len(names) <= 6, names)
        total = 0
        for name in names:
            data = read("fonts", name)
            self.assertEqual(data[:4], b"wOF2", name)
            total += len(data)
        self.assertLess(total, 400 * 1024)

    def test_each_name_carries_its_contents_digest(self):
        # The address is the cache key: a changed file must get a new name.
        for name in font_files():
            digest = hashlib.sha256(read("fonts", name)).hexdigest()[:12]
            self.assertRegex(name, rf"\A[a-z0-9-]+\.{digest}\.woff2\Z")

    def test_the_notice_names_every_file_its_family_and_the_licence(self):
        notice = read("fonts", "NOTICE").decode("utf-8")
        for name in font_files():
            self.assertIn(name, notice)
        for family in FAMILIES:
            self.assertIn(family, notice)
        for part in ("SIL OPEN FONT LICENSE Version 1.1", "PERMISSION & CONDITIONS", "TERMINATION", "DISCLAIMER"):
            self.assertIn(part, notice)
        self.assertGreaterEqual(notice.count("Copyright line in the file:"), 3)


class ServedThemeFontTests(ServerCase):
    def served(self):
        status, _, body = self.get("/_host/theme.css")
        self.assertEqual(status, 200)
        return body.decode("utf-8")

    def test_the_theme_names_only_addresses_the_board_serves_and_every_font(self):
        css = uncommented(self.served())
        self.assertNotRegex(css, r"(?i)@import|https?:")
        addresses = [a.strip("\"' ") for a in re.findall(r"(?i)url\(([^)]*)\)", css)]
        self.assertEqual(sorted(addresses), ["/_host/fonts/" + name for name in font_files()])
        for address in addresses:
            self.assertEqual(self.get(address)[0], 200, address)

    def test_every_face_swaps_so_text_is_never_held_back(self):
        blocks = faces(self.served())
        self.assertEqual(len(blocks), len(font_files()))
        for block in blocks:
            self.assertRegex(block, r"font-display\s*:\s*swap\s*;")
        named = {family for block in blocks for family in re.findall(r'font-family\s*:\s*"([^"]+)"', block)}
        self.assertEqual(named, set(FAMILIES))

    def test_the_served_theme_is_the_faces_then_the_file_a_page_may_copy(self):
        css = self.served().encode("utf-8")
        self.assertEqual(css, read("fonts.css") + read("theme.css"))
        self.assertEqual(faces(read("theme.css").decode("utf-8")), [])

    def test_each_font_is_served_for_get_and_head_with_long_caching_and_no_cookie(self):
        for name in font_files():
            path, data = "/_host/fonts/" + name, read("fonts", name)
            for method, body in (("GET", data), ("HEAD", b"")):
                status, headers, got = self.request(method, path, headers={"Cookie": "cb_session=anything"})
                self.assertEqual((status, got), (200, body), (method, name))
                self.assertEqual(headers["content-type"], "font/woff2")
                self.assertEqual(headers["content-length"], str(len(data)))
                self.assertEqual(headers["cache-control"], FOREVER)
                self.assertEqual(headers["content-security-policy"], server.CSP)
                self.assertEqual(headers["x-content-type-options"], "nosniff")
                self.assertNotIn("set-cookie", headers)
                self.assertNotIn("access-control-allow-origin", headers)
            self.assertEqual(self.get(path + "?v=2")[2], data)
            status, headers, _ = self.request("POST", path, "x")
            self.assertEqual((status, headers["allow"]), (405, "GET, HEAD"))

    def test_nothing_else_under_the_fonts_address_is_served(self):
        name = font_files()[0]
        stem = name.split(".")[0]
        for path in ("/_host/fonts", "/_host/fonts/", "/_host/fonts/NOTICE", "/_host/fonts.css",
                     f"/_host/fonts/{stem}.woff2", f"/_host/fonts/{stem}.000000000000.woff2",
                     f"/_host/fonts/{name}/", f"/_host/fonts/{name}.map", f"/_host/fonts//{name}",
                     f"/_host/fonts/./{name}", f"/_host/fonts/../fonts/{name}", f"/_host/fonts/{name.upper()}",
                     f"/_host/fonts/%2e%2e/fonts/{name}", f"/_host/{name}", f"/_host/assets/fonts/{name}",
                     "/_host/fonts/../server.py", "/_host/fonts/..%2fserver.py"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertEqual(headers["cache-control"], "no-store", path)
            self.assertNotIn(b"wOF2", body, path)

    def test_the_content_policy_is_unchanged(self):
        self.assertEqual(server.CSP, "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
                                     "base-uri 'none'; form-action 'self'")


class CheckFontTests(TempDirCase):
    def pin(self, name, manifest, page, extra=None):
        files = {"index.html": page}
        files.update(extra or {})
        write_app(self.apps, name, manifest, files)
        return check(os.path.join(self.apps, name))

    def test_a_pin_that_links_the_theme_is_accepted(self):
        problems, notes = self.pin("linked", {"title": "Linked"},
                                   '<link rel="stylesheet" href="/_host/theme.css">')
        self.assertEqual(problems, [])
        self.assertIn("theme:     the board's, linked by 1 of 1 page(s)", notes)

    def test_a_pin_may_name_a_font_the_board_serves_and_no_other(self):
        page = '<link rel="stylesheet" href="/_host/theme.css"><link rel="stylesheet" href="s.css">'
        css = "@font-face { font-family: x; src: url(/_host/fonts/%s) }"
        problems, _ = self.pin("named", {"title": "Named"}, page, {"s.css": css % font_files()[0]})
        self.assertEqual(problems, [])
        problems, _ = self.pin("wrong", {"title": "Wrong"}, page, {"s.css": css % "nothing.woff2"})
        self.assertIn("nothing.woff2", "\n".join(problems))

    def test_a_sandboxed_copy_of_theme_css_asks_for_nothing(self):
        copy = "<style>%s</style><p>made elsewhere</p>" % read("theme.css").decode("utf-8")
        problems, _ = self.pin("boxed", {"title": "Boxed", "sandbox": True}, copy)
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
