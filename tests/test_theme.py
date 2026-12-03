"""The board's theme: one stylesheet the board's pages and any ordinary pin share."""

import os
import re
import unittest

from corkboard import server
from tests.support import write_app
from tests.test_server import ServerCase

THEME_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "corkboard", "assets", "theme.css")
THEME_LINK = '<link rel="stylesheet" href="/_host/theme.css">'
# Every colour the theme names, each defined for the light and the dark scheme.
COLOURS = ("surface", "surface-raised", "field", "text", "muted", "accent", "on-accent", "border",
           "control-border", "link", "focus", "danger", "success")
# Text against what it is read on: at least 4.5:1 (WCAG 2.2 AA, 1.4.3).
TEXT_PAIRS = [(fore, back) for fore in ("text", "muted", "link", "danger", "success", "accent")
              for back in ("surface", "surface-raised")] + [
    ("text", "field"), ("on-accent", "accent")]
# Boundaries a control is recognised by, and the focus ring: at least 3:1 (1.4.11).
CONTROL_PAIRS = [("control-border", back) for back in ("surface", "surface-raised", "field")] + [
    ("focus", back) for back in ("surface", "surface-raised", "field")] + [
    ("accent", "surface"), ("accent", "surface-raised"), ("danger", "surface"), ("danger", "surface-raised")]


# The names a pin may rely on, as docs/writing-a-pin.md gives them.
VARIABLES = (["font-serif", "font-sans", "font-mono", "size-sm", "size-base", "size-lg", "size-xl", "size-2xl",
              "leading", "leading-tight", "radius", "measure"] + [f"space-{n}" for n in range(1, 8)] + list(COLOURS))
GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "writing-a-pin.md")


def read_theme():
    with open(THEME_FILE, encoding="utf-8") as handle:
        return handle.read()


def served_theme():
    """/_host/theme.css as the board sends it: the font faces, then theme.css."""
    with open(os.path.join(os.path.dirname(THEME_FILE), "fonts.css"), encoding="utf-8") as handle:
        return handle.read() + read_theme()


def schemes(css):
    """The colour variables of the light scheme (the first :root block) and the dark
    one (the :root inside the prefers-color-scheme: dark query), as {name: '#rrggbb'}."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    dark_query = re.search(r"@media\s*\(\s*prefers-color-scheme\s*:\s*dark\s*\)\s*\{\s*:root\s*\{([^}]*)\}", css)
    light_block = re.search(r":root\s*\{([^}]*)\}", css)

    if light_block is None or dark_query is None:
        raise AssertionError("theme.css needs a :root block and a :root inside a dark-scheme query")

    def colours(block):
        return {name: value.lower() for name, value in
                re.findall(r"--cb-([a-z-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", block)}
    return colours(light_block.group(1)), colours(dark_query.group(1))


def luminance(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one, other):
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class ThemeFileTests(unittest.TestCase):
    def test_both_schemes_define_every_colour(self):
        light, dark = schemes(read_theme())
        for name in COLOURS:
            self.assertIn(name, light, f"light --cb-{name}")
            self.assertIn(name, dark, f"dark --cb-{name}")

    def test_text_is_readable_and_controls_are_visible_in_both_schemes(self):
        for label, colours in zip(("light", "dark"), schemes(read_theme())):
            for fore, back in TEXT_PAIRS:
                ratio = contrast(colours[fore], colours[back])
                self.assertGreaterEqual(ratio, 4.5, f"{label}: {fore} on {back} is {ratio:.2f}:1")
            for fore, back in CONTROL_PAIRS:
                ratio = contrast(colours[fore], colours[back])
                self.assertGreaterEqual(ratio, 3.0, f"{label}: {fore} against {back} is {ratio:.2f}:1")

    def test_it_follows_the_visitors_setting(self):
        css = read_theme()
        self.assertRegex(css, r"color-scheme\s*:\s*light\s+dark")
        self.assertRegex(css, r"@media\s*\(\s*prefers-color-scheme\s*:\s*dark\s*\)")

    def test_it_loads_nothing_so_a_copy_works_anywhere(self):
        # The board's policy is default-src 'self', and a sandboxed page may load
        # nothing at all: the file names no font, image or other sheet to fetch.
        # The font faces the board serves in front of it are in fonts.css.
        css = re.sub(r"/\*.*?\*/", "", read_theme(), flags=re.S)
        found = re.search(r"(?i)url\s*\(|@import|@font-face|https?:", css)
        self.assertIsNone(found, found and f"theme.css loads something: {found.group(0)!r}")

    def test_the_variables_a_pin_may_rely_on_all_exist(self):
        root = re.search(r":root\s*\{([^}]*)\}", re.sub(r"/\*.*?\*/", "", read_theme(), flags=re.S)).group(1)
        declared = set(re.findall(r"--cb-([a-z0-9-]+)\s*:", root))
        self.assertEqual(sorted(set(VARIABLES) - declared), [])
        with open(GUIDE, encoding="utf-8") as handle:
            named = set(re.findall(r"--cb-([a-z0-9-]*[a-z0-9])", handle.read()))
        self.assertEqual(sorted(named - declared), [])

    def test_red_is_the_accent_and_links_are_ink_with_a_red_line(self):
        for colours, red in zip(schemes(read_theme()), ("#9d0006", "#ff6453")):
            self.assertEqual((colours["accent"], colours["focus"]), (red, red))
            self.assertEqual(colours["link"], colours["text"])
        link = re.search(r"(?m)^a \{([^}]*)\}", read_theme()).group(1)
        self.assertIn("color: var(--cb-link);", link)
        self.assertIn("text-decoration-color: var(--cb-accent);", link)

    def test_a_serif_for_reading_a_sans_for_headings_and_controls_a_mono_for_labels(self):
        css = re.sub(r"/\*.*?\*/", "", read_theme(), flags=re.S)
        for name, first, fallback, last in (("serif", "Source Serif 4", "Georgia", "serif"),
                                            ("sans", "IBM Plex Sans", "system-ui", "sans-serif"),
                                            ("mono", "JetBrains Mono", "ui-monospace", "monospace")):
            stack = [part.strip().strip('"') for part in
                     re.search(rf"--cb-font-{name}\s*:([^;]*);", css).group(1).split(",")]
            self.assertEqual((stack[0], stack[-1]), (first, last))
            self.assertIn(fallback, stack)
        self.assertRegex(css, r"(?s)\nbody \{[^}]*font-family: var\(--cb-font-serif\);")
        self.assertRegex(css, r"(?s)h1, h2, h3, h4, h5, h6 \{[^}]*font-family: var\(--cb-font-sans\);")
        self.assertIn("--cb-size-base: 1.0625rem;", css)
        self.assertIn("--cb-leading: 1.65;", css)

    def test_it_names_type_and_spacing_scales_and_system_fallbacks(self):
        css = read_theme()
        for name in ("font-sans", "font-mono", "size-sm", "size-base", "size-lg", "size-xl", "size-2xl",
                     "space-1", "space-2", "space-3", "space-4", "space-5", "space-6", "space-7"):
            self.assertRegex(css, rf"--cb-{name}\s*:", name)
        fonts = " ".join(re.findall(r"--cb-font-[a-z]+\s*:([^;]*);", css))
        self.assertIn("system-ui", fonts)
        self.assertIn("ui-monospace", fonts)


class ThemeServedTests(ServerCase):
    def test_the_theme_is_served_as_a_stylesheet_with_the_usual_headers(self):
        status, headers, body = self.get("/_host/theme.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "text/css; charset=utf-8")
        self.assertEqual(headers["cache-control"], "no-cache")
        self.assertEqual(headers["content-security-policy"], server.CSP)
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertNotIn("set-cookie", headers)
        self.assertEqual(body, served_theme().encode("utf-8"))

    def test_head_and_other_methods(self):
        status, headers, body = self.request("HEAD", "/_host/theme.css")
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(int(headers["content-length"]), len(served_theme().encode("utf-8")))
        status, headers, _ = self.request("POST", "/_host/theme.css", "x")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET, HEAD")

    def test_names_near_the_themes_are_not_found(self):
        for path in ("/_host/theme.css/", "/_host/theme", "/_host/Theme.css", "/_host/theme.css.map",
                     "/_host/themes.css", "/_host/assets/theme.css", "/_host/./theme.css", "/_host//theme.css",
                     "/_host/%74heme.css", "/_host/theme.css%00", "/_host/../_host/theme.css", "/theme.css"):
            status, _, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"--cb-", body, path)

    def test_a_query_does_not_change_what_is_served(self):
        self.assertEqual(self.get("/_host/theme.css?v=2")[2], served_theme().encode("utf-8"))


class BoardPagesTests(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "agenda", {"title": "Agenda", "read": "code", "code": "dice-and-tea", "listed": True})
        write_app(self.apps, "named", {"title": "Named", "read": "people"})

    def assert_themed(self, body, where):
        text = body.decode("utf-8")
        self.assertIn(THEME_LINK, text, where)
        # The board's own sheet comes second, so that it can build on the theme.
        self.assertLess(text.index(THEME_LINK), text.index('href="/_host/host.css"'), where)

    def test_every_page_of_the_boards_own_uses_the_theme(self):
        for path in ("/", "/agenda/", "/named/", "/_host/people"):
            status, _, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assert_themed(body, path)
        self.assert_themed(server.message_page("Sign-in did not finish", "x").encode(), "message")
        self.assert_themed(server.no_access_page({"name": "Mara"}).encode(), "no access")
        self.assert_themed(server.people_page([], [], [], set(), set(), {}, False).encode(), "people")

    def test_sign_in_links_carry_the_class_the_client_gives_its_own(self):
        providers = {"google": {"label": "Google"}, "github": {"label": "GitHub"}}
        for page in (server.signin_page("/named/", providers), server.prompt_page("agenda", providers=providers)):
            self.assertIn('<a href="/_host/login/github?next=/named/" class="cb-provider">GitHub</a>'
                          if "named" in page else
                          '<a href="/_host/login/github?next=/agenda/" class="cb-provider">GitHub</a>', page)
            self.assertEqual(page.count('class="cb-provider"'), 2)


    def test_the_people_page_marks_what_takes_access_away_and_scrolls_on_its_own(self):
        class Pin:
            name = "named"
            manifest = {"title": "Named", "read": "people", "write": "people"}
        person = {"id": "u_1", "name": "Bram", "provider": "dev", "provider_id": "2", "admin": False,
                  "created": "2026-12-01", "last_seen": "2026-12-01"}
        readers, writers = {("u_1", "named")}, set()
        page = server.people_page([person], [Pin()], [], readers, writers, {}, False)
        self.assertIn('<button type="submit" class="cb-remove">Remove</button>', page)
        self.assertIn('<button type="submit">Let write</button>', page)
        # The table stays a table, for screen readers; a box around it scrolls sideways.
        self.assertIn('<div class="people-scroll">\n<table class="people">', page)
        self.assertIn("</table>\n</div>", page)

if __name__ == "__main__":
    unittest.main()
