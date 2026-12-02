"""The example pins: each is ready to pin and takes the board's look."""

import json
import os
import unittest

from corkboard import apps
from corkboard.check import check

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


class ExampleTests(unittest.TestCase):
    def test_the_examples_are_ready_to_pin_and_use_the_theme(self):
        names = sorted(os.listdir(EXAMPLES))
        self.assertEqual(names, ["agenda", "night-poll", "post", "shelf"])
        for name in names:
            folder = os.path.join(EXAMPLES, name)
            problems, notes = check(folder)
            self.assertEqual(problems, [], name)
            self.assertIn("theme:     the board's, linked by 1 of 1 page(s)", notes, name)
            app = apps.load(name, folder, lambda line: None)
            page = app.pages.get("index.html")
            if page is None:
                with open(os.path.join(folder, "www", "index.html"), encoding="utf-8") as handle:
                    page = handle.read()
            else:
                page = page.body.decode("utf-8")
            self.assertIn('<link rel="stylesheet" href="/_host/theme.css">', page, name)

    def test_the_post_is_a_dated_markdown_page_that_uses_the_subset(self):
        folder = os.path.join(EXAMPLES, "post")
        app = apps.load("post", folder, lambda line: None)
        self.assertIsNone(app.error)
        self.assertTrue(app.manifest["listed"])
        self.assertRegex(app.manifest["published"] or "", r"\A\d{4}-\d{2}-\d{2}\Z")
        self.assertFalse(os.path.exists(os.path.join(folder, "www", "index.html")))
        counts = app.pages["index.html"].counts
        for kind in ("headings", "paragraphs", "links", "images", "lists", "blockquotes", "code blocks", "rules",
                     "abbreviations"):
            self.assertGreater(counts[kind], 0, kind)
        self.assertEqual(app.pages["index.html"].findings, [])

    def test_the_post_carries_a_text_a_number_and_a_list_that_are_not_on_its_page(self):
        app = apps.load("post", os.path.join(EXAMPLES, "post"), lambda line: None)
        expected = {"kind": "example", "minutes": 3, "tags": ("markdown", "frontmatter")}
        self.assertEqual(app.facts, expected)
        page = app.pages["index.html"]
        self.assertEqual(list(page.fields), list(expected.items()))
        self.assertIs(type(page.fields[1][1]), int)
        self.assertNotIn(b"kind:", page.body)
        self.assertNotIn(b"minutes", page.body)
        self.assertNotIn(b"frontmatter</li>", page.body)

    def test_the_post_is_in_the_listing_with_its_fields(self):
        listing = json.loads(apps.Registry(EXAMPLES, check_interval=0).listing("https://board.example"))
        post = [pin for pin in listing["pins"] if pin["name"] == "post"][0]
        self.assertEqual(post["fields"], {"kind": "example", "minutes": 3, "tags": ["markdown", "frontmatter"]})
        self.assertEqual(post["url"], "https://board.example/post/")

    def test_no_example_keeps_a_palette_or_a_font_of_its_own(self):
        for folder, _, files in os.walk(EXAMPLES):
            for name in files:
                if not name.endswith((".css", ".html")):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    text = handle.read()
                where = os.path.join(folder, name)
                # A colour given as a value: a hex code or a colour function after a property's colon.
                self.assertNotRegex(text, r":[^;{}<>]*(#[0-9a-fA-F]{3,8}\b|\b(rgb|hsl|oklch|color-mix)a?\()", where)
                self.assertNotRegex(text, r"font-family|font\s*:", where)


if __name__ == "__main__":
    unittest.main()
