"""Frontmatter on a markdown page: a small block of `key: value` lines at the
top, read when the page is rendered, never shown on it, and refused by check
when it is not what the board reads."""

import contextlib
import io
import os
import time

from corkboard import apps, markdown
from corkboard.__main__ import main
from tests.support import TempDirCase, write_app

POST = {"title": "Legacy", "listed": True, "published": "2026-08-09"}


def render(text, page="index.md"):
    return markdown.render(text if isinstance(text, bytes) else text.encode("utf-8"), page)


def block(*lines, body="Body.\n"):
    return "---\n" + "".join(line + "\n" for line in lines) + "---\n\n" + body


# What is read: (name, the page, the fields it gives, in the order written).
ACCEPTED = [
    ("two fields", block("kind: essay", "gptzero: 91% collab"), [("kind", "essay"), ("gptzero", "91% collab")]),
    ("order is the order written", block("zeta: 1", "alpha: 2", "mid: 3"),
     [("zeta", "1"), ("alpha", "2"), ("mid", "3")]),
    ("surrounding whitespace is removed", block("kind:   essay   "), [("kind", "essay")]),
    ("no space after the colon", block("kind:essay"), [("kind", "essay")]),
    ("a double-quoted value loses its quotes", block('kind: "an essay"'), [("kind", "an essay")]),
    ("a single-quoted value loses its quotes", block("kind: 'an essay'"), [("kind", "an essay")]),
    ("only one pair of quotes is removed", block("kind: \"'x'\""), [("kind", "'x'")]),
    ("quotes that do not match stay", block("kind: \"x'"), [("kind", "\"x'")]),
    ("a lone quote stays", block('kind: "'), [("kind", '"')]),
    ("a colon inside a value is part of it", block("link: http://example.org:80/a"),
     [("link", "http://example.org:80/a")]),
    ("tags are comma-separated in one value", block("tags: ai, writing, essay"), [("tags", "ai, writing, essay")]),
    ("a hostile value is kept as text", block("note: <script>alert(\"x\")</script> & 'q' &amp;"),
     [("note", "<script>alert(\"x\")</script> & 'q' &amp;")]),
    ("quotes around a hostile value", block("note: \"<b>x</b> & y\""), [("note", "<b>x</b> & y")]),
    ("non-ASCII text", block("kind: essai élégant — \U0001f600"),
     [("kind", "essai élégant — \U0001f600")]),
    ("a key may hold digits, - and _", block("a-b_c9: x"), [("a-b_c9", "x")]),
    ("a key of 32 characters", block("k" * 32 + ": x"), [("k" * 32, "x")]),
    ("a value of 200 characters", block("kind: " + "v" * 200), [("kind", "v" * 200)]),
    ("a quoted value of 200 characters", block('kind: "' + "v" * 200 + '"'), [("kind", "v" * 200)]),
    ("twelve fields", block(*[f"k{n}: v{n}" for n in range(12)]), [(f"k{n}", f"v{n}") for n in range(12)]),
    ("blank lines inside the block are ignored", block("", "kind: essay", "   ", "gptzero: x", ""),
     [("kind", "essay"), ("gptzero", "x")]),
    ("trailing spaces after a --- line", "--- \nkind: essay\n---\t\nBody.\n", [("kind", "essay")]),
    ("an empty block", "---\n---\nBody.\n", []),
    ("CRLF line endings", "---\r\nkind: essay\r\ngptzero: x\r\n---\r\n\r\nBody.\r\n",
     [("kind", "essay"), ("gptzero", "x")]),
    ("a byte-order mark first", "﻿---\nkind: essay\n---\nBody.\n", [("kind", "essay")]),
    ("a lone carriage return as a line ending", "---\rkind: essay\r---\rBody.\r", [("kind", "essay")]),
    ("a block and nothing after it", "---\nkind: essay\n---", [("kind", "essay")]),
    ("a block and nothing after it, with a final newline", "---\nkind: essay\n---\n", [("kind", "essay")]),
]

# What is not a block at all: the page is ordinary markdown, with no fields and nothing refused.
NOT_A_BLOCK = [
    ("no frontmatter", "# Title\n\nBody.\n"),
    ("a rule that is not the first line", "# Title\n\n---\nkind: essay\n---\n"),
    ("a blank line before the first ---", "\n---\nkind: essay\n---\n"),
    ("a space before the first ---", " ---\nkind: essay\n---\n"),
    ("a longer first rule", "----\nkind: essay\n---\n"),
    ("a first rule of stars", "***\nkind: essay\n***\n"),
    ("a first line of 200,000 dashes", "-" * 200000 + "\nBody.\n"),
    ("an empty page", ""),
]

# What starts as a block and is refused: (name, the page, the line it names, words in the reason).
REFUSED = [
    ("an uppercase key", block("Kind: essay"), 2, "key"),
    ("a key with a space", block("my kind: essay"), 2, "key"),
    ("a key with a space before the colon", block("kind : essay"), 2, "key"),
    ("a key with a dot", block("a.b: essay"), 2, "key"),
    ("a key starting with a digit", block("1a: x"), 2, "key"),
    ("a key starting with an underscore", block("_a: x"), 2, "key"),
    ("a key starting with a dash", block("-a: x"), 2, "key"),
    ("a quoted key", block('"kind": essay'), 2, "key"),
    ("a key of 33 characters", block("k" * 33 + ": x"), 2, "key"),
    ("a non-ASCII key", block("tête: x"), 2, "key"),
    ("an indented key", block("kind: essay", "  gptzero: x"), 3, "key"),
    ("a line with no colon", block("kind: essay", "just words"), 3, "key: value"),
    ("a comment line", block("# note", "kind: essay"), 2, "key: value"),
    ("a list item", block("tags:", "- a", "- b"), 2, "empty"),
    ("an empty value", block("kind:"), 2, "empty"),
    ("a value of only spaces", block("kind:    "), 2, "empty"),
    ("an empty quoted value", block('kind: ""'), 2, "empty"),
    ("a value of only spaces in quotes", block("kind: '   '"), 2, "empty"),
    ("a flow list", block("tags: [a, b]"), 2, "list"),
    ("a flow mapping", block("tags: {a: b}"), 2, "mapping"),
    ("a duplicate key", block("kind: a", "other: b", "kind: c"), 4, "kind"),
    ("a value of 201 characters", block("kind: " + "v" * 201), 2, "200"),
    ("a quoted value of 201 characters", block('kind: "' + "v" * 201 + '"'), 2, "200"),
    ("thirteen fields", block(*[f"k{n}: v" for n in range(13)]), 14, "12"),
    ("title", block("title: Legacy"), 2, "app.json"),
    ("description", block("kind: essay", "description: A post"), 3, "app.json"),
    ("published", block("published: 2026-08-09"), 2, "app.json"),
    ("a control character in a value", block("kind: a\x07b"), 2, "control"),
    ("a tab inside a value", block("kind: a\tb"), 2, "control"),
    ("a line separator inside a value", block("kind: a b"), 2, "control"),
    ("an unterminated block", "---\nkind: essay\n\nBody.\n", 1, "closed"),
    ("an unterminated block that is only an opening line", "---\n", 1, "closed"),
    ("an unterminated block that is only an opening line, no newline", "---", 1, "closed"),
    ("a block closed by ... as YAML allows", "---\nkind: essay\n...\nBody.\n", 1, "closed"),
    ("a rule then prose then a rule", "---\n\nA paragraph of prose.\n\n---\n", 3, "key: value"),
]


class ReadingTests(TempDirCase):
    def test_what_is_read(self):
        for name, text, expected in ACCEPTED:
            with self.subTest(name):
                rendered = render(text)
                self.assertEqual(rendered.findings, [], name)
                self.assertEqual(list(rendered.fields), expected)
                self.assertNotIn("<hr", rendered.html)

    def test_the_fields_are_never_on_the_page(self):
        # A page with a block renders as its body alone does: the block adds nothing and shows nothing.
        bare = {render("Body.\n").html, render("").html}
        for name, text, expected in ACCEPTED:
            with self.subTest(name):
                self.assertIn(render(text).html, bare, name)

    def test_what_is_not_a_block_renders_as_it_does_without_this_feature(self):
        for name, text in NOT_A_BLOCK:
            with self.subTest(name):
                rendered = render(text)
                self.assertEqual(list(rendered.fields), [], name)
                self.assertEqual([m for _, m in rendered.findings if "frontmatter" in m], [], name)

    def test_a_first_rule_is_still_a_rule_when_a_blank_line_comes_first(self):
        rendered = render("\n---\nkind: essay\n---\n")
        self.assertIn("<hr", rendered.html)

    def test_what_is_refused_names_the_line_and_gives_no_fields(self):
        for name, text, line, words in REFUSED:
            with self.subTest(name):
                rendered = render(text)
                self.assertEqual(list(rendered.fields), [], name)
                named = [message for number, message in rendered.findings if number == line]
                self.assertTrue(named, f"{name}: nothing is said of line {line}: {rendered.findings}")
                self.assertTrue(any(words in message for message in named), f"{name}: {named}")

    def test_a_refused_block_is_shown_as_written_and_not_hidden(self):
        # The same rule as any construct the board does not render: the text stays on the page.
        rendered = render(block("Kind: essay", "gptzero: x"))
        self.assertIn("Kind: essay", rendered.html)
        self.assertIn("gptzero: x", rendered.html)

    def test_a_refused_title_says_where_it_belongs(self):
        rendered = render(block("title: Legacy"))
        message = [m for n, m in rendered.findings if n == 2][0]
        self.assertIn("title", message)
        self.assertIn("app.json", message)

    def test_every_bad_line_is_named_not_only_the_first(self):
        rendered = render(block("Kind: a", "ok: b", "no colon", "title: c"))
        # (line 6 is the closing --- read as the underline of a heading: the refused block stays as written)
        self.assertEqual(sorted({n for n, _ in rendered.findings if n < 6}), [2, 4, 5])

    def test_the_line_numbers_stay_those_of_the_file_below_a_block(self):
        rendered = render(block("kind: essay", body="Fine.\n\n<b>raw</b>\n"))
        self.assertEqual([n for n, _ in rendered.findings], [7])

    def test_a_block_of_200000_dashes_is_refused_quickly(self):
        started = time.monotonic()
        rendered = render("---\n" + "-" * 200000 + "\n---\n")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(list(rendered.fields), [])
        self.assertTrue([n for n, _ in rendered.findings if n == 2])

    def test_a_file_of_many_blocks_of_dashes_is_quick(self):
        started = time.monotonic()
        rendered = render("---\n" * 60000)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(list(rendered.fields), [])

    def test_a_block_of_many_bad_lines_lists_a_bounded_number(self):
        started = time.monotonic()
        rendered = render("---\n" + "no colon here\n" * 15000 + "---\n")
        self.assertLess(time.monotonic() - started, 5)
        self.assertLessEqual(len(rendered.findings), markdown.MAX_FINDINGS + 1)

    def test_a_block_that_is_very_long_in_good_lines_is_refused_at_thirteen(self):
        rendered = render("---\n" + "".join(f"k{n}: v\n" for n in range(5000)) + "---\n")
        self.assertEqual(list(rendered.fields), [])
        self.assertEqual([n for n, _ in rendered.findings if n < 5002], [14])


class LoadedTests(TempDirCase):
    def load(self, text, manifest=POST, extra=None):
        files = {"index.md": text}
        files.update(extra or {})
        write_app(self.apps, "post", manifest, files)
        logged = []
        return apps.load("post", os.path.join(self.apps, "post"), logged.append)

    def test_the_page_served_does_not_show_the_fields(self):
        app = self.load(block("kind: essay", "gptzero: 91% collab", body="# Legacy\n\nThe first post.\n"))
        self.assertIsNone(app.error)
        page = app.pages["index.html"].body.decode("utf-8")
        self.assertNotIn("kind", page)
        self.assertNotIn("gptzero", page)
        self.assertNotIn("91%", page)
        self.assertNotIn("<hr", page)
        self.assertIn("<h1>Legacy</h1>", page)

    def test_a_page_with_no_frontmatter_is_served_exactly_as_it_was_before(self):
        text = "# Legacy\n\nThe *first* post.\n\n---\n\nAfter a rule.\n"
        app = self.load(text)
        expected = markdown.document(POST["title"], POST["published"], markdown.render(text.encode()).html)
        self.assertEqual(app.pages["index.html"].body, expected.encode("utf-8"))
        self.assertEqual(app.pages["index.html"].fields, ())

    def test_the_page_keeps_its_fields(self):
        app = self.load(block("kind: essay", "gptzero: x"))
        self.assertEqual(app.pages["index.html"].fields, (("kind", "essay"), ("gptzero", "x")))

    def test_a_folder_placed_without_the_checker_loads_and_shows_the_block_as_written(self):
        app = self.load(block("Kind: essay", "title: nope", body="Body.\n"))
        self.assertIsNone(app.error)
        page = app.pages["index.html"].body.decode("utf-8")
        self.assertIn("Kind: essay", page)
        self.assertEqual(app.pages["index.html"].fields, ())
        self.assertTrue(app.pages["index.html"].findings)

    def test_an_unterminated_block_loads_and_is_shown_as_written(self):
        app = self.load("---\nkind: essay\n\nBody.\n")
        self.assertIsNone(app.error)
        self.assertIn("kind: essay", app.pages["index.html"].body.decode("utf-8"))
        self.assertEqual(app.pages["index.html"].fields, ())

    def test_every_markdown_page_is_read_not_only_the_front_page(self):
        app = self.load("Front.\n", extra={"notes.md": block("kind: note")})
        self.assertEqual(app.pages["notes.html"].fields, (("kind", "note"),))
        self.assertEqual(app.pages["index.html"].fields, ())


class CheckTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_check_prints_a_pages_fields(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("kind: essay", "gptzero: 91% collab")})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)
        self.assertIn("field:     www/index.md: kind = essay\n", out)
        self.assertIn("field:     www/index.md: gptzero = 91% collab\n", out)
        self.assertIn("ready to pin", out)

    def test_check_prints_nothing_of_fields_for_a_page_without_any(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "# Hello\n"})
        code, out, _ = self.run_check(folder)
        self.assertEqual(code, 0)
        self.assertNotIn("field:", out)

    def test_check_refuses_a_bad_block_and_names_the_line(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("kind: essay", "Gptzero: x")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/index.md: the frontmatter block is not what the board reads\n", err)
        self.assertIn("  line 3: ", err)
        self.assertIn("not ready to pin", err)

    def test_check_says_a_title_belongs_in_the_manifest(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("title: Legacy")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("line 2: title", err)
        self.assertIn("app.json", err)

    def test_check_refuses_an_unterminated_block(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "---\nkind: essay\n\nBody.\n"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("  line 1: ", err)
        self.assertIn("closed", err)
