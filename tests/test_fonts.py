"""The board's own fonts: shipped with it, served under /_host/fonts/, and named
by the theme it serves. A copy of theme.css names the families and loads nothing."""

import builtins
import hashlib
import io
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from corkboard import server
from corkboard.check import check
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "corkboard", "assets")
FONT_DIR = os.path.join(ASSETS, "fonts")
FOREVER = "public, max-age=31536000, immutable"
FAMILIES = ("Source Serif 4", "IBM Plex Sans", "JetBrains Mono")
ADOBE = "\u00a9 2014 - 2021 Adobe Systems Incorporated (http://www.adobe.com/), with Reserved Font Name \u2018Source\u2019."
# What the notice owes each shipped file, as its own name table has it: its
# family, its copyright line and the licence address. A new file needs a row.
NOTICED = {
    "ibm-plex-sans.e2291e842cf5.woff2": (
        "IBM Plex Sans", "Copyright 2019 IBM Corp. All rights reserved.", "http://scripts.sil.org/OFL"),
    "jetbrains-mono.83c005d49d8a.woff2": (
        "JetBrains Mono", "Copyright 2020 The JetBrains Mono Project Authors "
        "(https://github.com/JetBrains/JetBrainsMono)", "https://scripts.sil.org/OFL"),
    "source-serif-4-italic.09147e39b7b7.woff2": ("Source Serif 4", ADOBE, "http://scripts.sil.org/OFL"),
    "source-serif-4.f2ea9c12d2fe.woff2": ("Source Serif 4", ADOBE, "http://scripts.sil.org/OFL"),
}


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

    def test_the_notice_gives_each_file_its_family_copyright_and_licence(self):
        notice = read("fonts", "NOTICE").decode("utf-8")
        self.assertEqual(sorted(NOTICED), font_files())
        for name, (family, copyright_line, address) in NOTICED.items():
            # A file's entry is its name on a line and the indented lines under it.
            entries = re.findall(rf"(?m)^{re.escape(name)}\n((?:  .*\n)+)", notice)
            self.assertEqual(len(entries), 1, name)
            lines = entries[0].splitlines()
            self.assertTrue(lines[0].startswith(f"  Family: {family}, "), (name, lines[0]))
            self.assertIn(f"  Copyright line in the file: {copyright_line}", lines, name)
            self.assertIn(f"  Licence address in the file: {address}", lines, name)
        self.assertIn("All are licensed\nunder the SIL Open Font License, Version 1.1", notice)
        for part in ("SIL OPEN FONT LICENSE Version 1.1", "PERMISSION & CONDITIONS", "TERMINATION", "DISCLAIMER"):
            self.assertIn(part, notice)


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

    def test_a_range_or_conditional_request_gets_the_whole_font(self):
        later = "Fri, 01 Jan 2100 00:00:00 GMT"
        for name in font_files():
            data = read("fonts", name)
            for asked in ({"Range": "bytes=0-99"}, {"Range": "bytes=0-99", "If-Range": later},
                          {"If-None-Match": "*"}, {"If-Modified-Since": later}):
                status, headers, body = self.request("GET", "/_host/fonts/" + name, headers=asked)
                self.assertEqual((status, body), (200, data), (name, asked))
                self.assertEqual(headers["content-length"], str(len(data)), (name, asked))
                self.assertNotIn("content-range", headers, (name, asked))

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


class FontReadTests(ServerCase):
    def test_repeated_get_and_head_open_no_file(self):
        shipped = {name: read("fonts", name) for name in font_files()}
        self.assertEqual(len(shipped), 4)
        opened = []

        def counted(real):
            def opener(path, *args, **kwargs):
                opened.append(path)
                return real(path, *args, **kwargs)
            return opener

        with mock.patch.object(builtins, "open", counted(builtins.open)), \
                mock.patch.object(io, "open", counted(io.open)), \
                mock.patch.object(os, "open", counted(os.open)):
            replies = [(method, name, self.request(method, "/_host/fonts/" + name))
                       for _ in range(3) for name in shipped for method in ("GET", "HEAD")]
            for_fonts = list(opened)
            self.get("/_host/host.css")  # read for each request, so the count is seen to count
            for_the_sheet = opened[len(for_fonts):]
        self.assertEqual(for_fonts, [])
        self.assertNotEqual(for_the_sheet, [])
        for method, name, (status, headers, body) in replies:
            self.assertEqual((status, body), (200, shipped[name] if method == "GET" else b""), (method, name))
            self.assertEqual(headers["content-length"], str(len(shipped[name])), (method, name))
        self.assertEqual([line for line in self.logged if line.startswith("font not served")], [])


class CopiedAssetsCase(ServerCase):
    """A board on a copy of the assets, which a test may change. setUp makes the
    copy; the test calls start() when the copy is as the board should find it."""

    def setUp(self):
        spare = tempfile.TemporaryDirectory()
        self.addCleanup(spare.cleanup)
        self.spare = spare.name
        self.assets = os.path.join(self.spare, "assets")
        shutil.copytree(ASSETS, self.assets)
        self.fonts = os.path.join(self.assets, "fonts")

    def start(self):
        patch = mock.patch.object(server, "ASSET_DIR", self.assets)
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()


class ChangedThemeTests(CopiedAssetsCase):
    def test_a_change_to_the_font_rules_or_to_the_theme_file_changes_the_served_theme(self):
        def copied(name):
            with open(os.path.join(self.assets, name), "rb") as handle:
                return handle.read()
        self.start()
        before = self.get("/_host/theme.css")[2]
        for name in ("fonts.css", "theme.css"):
            with open(os.path.join(self.assets, name), "ab") as handle:
                handle.write(b"/* a change to %s */\n" % name.encode("ascii"))
            after = self.get("/_host/theme.css")[2]
            self.assertNotEqual(after, before, name)
            self.assertEqual(after, copied("fonts.css") + copied("theme.css"), name)
            before = after


class SpoiltFontTests(CopiedAssetsCase):
    """A board started on a copy of the assets in which something is wrong with a
    font. A test spoils the copy and then calls start()."""

    def link_in_place_of(self, name, contents):
        outside = os.path.join(self.spare, "outside")
        with open(outside, "wb") as handle:
            handle.write(contents)
        os.replace(os.path.join(self.fonts, name), os.path.join(self.spare, "set-aside"))
        os.symlink(outside, os.path.join(self.fonts, name))

    def assert_withheld(self, *withheld):
        """Those fonts are not found, the others are served whole, and the log
        says once for each withheld one that it is."""
        for name in font_files():
            for method in ("GET", "HEAD"):
                status, headers, body = self.request(method, "/_host/fonts/" + name)
                if name in withheld:
                    self.assertEqual((status, headers["cache-control"]), (404, "no-store"), (method, name))
                    self.assertNotIn(b"wOF2", body, (method, name))
                else:
                    whole = read("fonts", name) if method == "GET" else b""
                    self.assertEqual((status, body), (200, whole), (method, name))
        lines = [line for line in self.logged if line.startswith("font not served: ")]
        self.assertEqual(len(lines), len(withheld), lines)
        for name, line in zip(sorted(withheld), sorted(lines)):
            self.assertRegex(line, rf"\Afont not served: fonts/{re.escape(name)}: \S")

    def test_a_font_replaced_by_a_link_to_another_file_is_not_served(self):
        name = font_files()[0]
        self.link_in_place_of(name, b"wOF2 a file from outside the font folder")
        self.start()
        self.assert_withheld(name)

    def test_a_link_is_refused_even_to_the_very_same_bytes(self):
        name = font_files()[1]
        self.link_in_place_of(name, read("fonts", name))
        self.start()
        self.assert_withheld(name)

    def test_no_font_is_served_from_a_linked_font_folder(self):
        elsewhere = os.path.join(self.spare, "elsewhere")
        os.rename(self.fonts, elsewhere)
        os.symlink(elsewhere, self.fonts)
        self.start()
        self.assert_withheld(*font_files())

    def test_a_font_whose_bytes_do_not_match_its_name_is_not_served(self):
        name = font_files()[2]
        with open(os.path.join(self.fonts, name), "ab") as handle:
            handle.write(b"\0")
        self.start()
        self.assert_withheld(name)

    def test_what_is_not_a_plain_file_is_not_served_and_holds_nothing_up(self):
        pipe, folder, gone = font_files()[:3]
        for name in (pipe, folder, gone):
            os.replace(os.path.join(self.fonts, name), os.path.join(self.spare, name))
        os.mkfifo(os.path.join(self.fonts, pipe))
        os.mkdir(os.path.join(self.fonts, folder))
        self.start()
        self.assert_withheld(pipe, folder, gone)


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
