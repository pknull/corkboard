"""The example pins: each is ready to pin and takes the board's look."""

import os
import unittest

from corkboard.check import check

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


class ExampleTests(unittest.TestCase):
    def test_the_examples_are_ready_to_pin_and_use_the_theme(self):
        names = sorted(os.listdir(EXAMPLES))
        self.assertEqual(names, ["agenda", "night-poll", "shelf"])
        for name in names:
            folder = os.path.join(EXAMPLES, name)
            problems, notes = check(folder)
            self.assertEqual(problems, [], name)
            self.assertIn("theme:     the board's, linked by 1 of 1 page(s)", notes, name)
            with open(os.path.join(folder, "www", "index.html"), encoding="utf-8") as handle:
                self.assertIn('<link rel="stylesheet" href="/_host/theme.css">', handle.read(), name)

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
