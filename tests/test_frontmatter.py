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

# What is read as a list: (name, the page, the fields it gives). A list is a tuple of its items.
LISTS = [
    ("an inline list", block("tags: [essay, ai, tabletop]"), [("tags", ("essay", "ai", "tabletop"))]),
    ("an inline list of one", block("tags: [essay]"), [("tags", ("essay",))]),
    ("an inline list with no spaces", block("tags: [a,b,c]"), [("tags", ("a", "b", "c"))]),
    ("an inline list with a lot of spaces", block("tags:   [  a ,   b  ]   "), [("tags", ("a", "b"))]),
    ("items with spaces inside", block("tags: [two words, and more words]"), [("tags", ("two words", "and more words"))]),
    ("inline items in double quotes", block('tags: ["a", "b"]'), [("tags", ("a", "b"))]),
    ("inline items in single quotes", block("tags: ['a', 'b']"), [("tags", ("a", "b"))]),
    ("a quoted inline item may hold a comma", block('tags: ["a, b", c]'), [("tags", ("a, b", "c"))]),
    ("a quoted inline item may hold brackets", block("tags: ['[a]', \"b]\", \"[c\"]"), [("tags", ("[a]", "b]", "[c"))]),
    ("a quoted item may hold the other kind of quote", block("tags: [\"it's\", 'say \"hi\"']"),
     [("tags", ("it's", 'say "hi"'))]),
    ("whitespace inside the quotes is removed too", block('tags: ["  a  ", \'  b\']'), [("tags", ("a", "b"))]),
    ("a quote that is not at the start is text", block("tags: [it's, say\"hi\"]"), [("tags", ("it's", 'say"hi"'))]),
    ("an inline item with markup is data", block("tags: [<script>alert(1)</script>, <b>x</b> & y]"),
     [("tags", ("<script>alert(1)</script>", "<b>x</b> & y"))]),
    ("an inline item with a quote and markup", block("tags: ['<script>alert(\"x\")</script>']"),
     [("tags", ('<script>alert("x")</script>',))]),
    ("a block list", block("tags:", "  - essay", "  - ai", "  - tabletop"), [("tags", ("essay", "ai", "tabletop"))]),
    ("a block list indented four spaces", block("tags:", "    - a", "    - b"), [("tags", ("a", "b"))]),
    ("a block list indented two spaces, then a field", block("tags:", "  - a", "  - b", "kind: essay"),
     [("tags", ("a", "b")), ("kind", "essay")]),
    ("a field, then a block list", block("kind: essay", "tags:", "  - a"), [("kind", "essay"), ("tags", ("a",))]),
    ("a block list as the last field before the closing line", block("kind: essay", "tags:", "  - a", "  - b"),
     [("kind", "essay"), ("tags", ("a", "b"))]),
    ("a block list and nothing else", block("tags:", "  - a"), [("tags", ("a",))]),
    ("block items in quotes", block("tags:", '  - "a, b"', "  - 'c'"), [("tags", ("a, b", "c"))]),
    ("block items may hold commas and brackets", block("tags:", "  - a, b", "  - no]", "  - x[y"),
     [("tags", ("a, b", "no]", "x[y"))]),
    ("block items with markup are data", block("tags:", "  - <script>alert(1)</script>", "  - say \"hi\" & 'bye'"),
     [("tags", ("<script>alert(1)</script>", "say \"hi\" & 'bye'"))]),
    ("a dash inside an item is text", block("tags:", "  - a - b", "  - -x"), [("tags", ("a - b", "-x"))]),
    ("block items lose surrounding whitespace", block("tags:", "  -    a   ", "  - b\t"), [("tags", ("a", "b"))]),
    ("blank lines inside a block list are ignored", block("tags:", "", "  - a", "   ", "  - b", ""), [("tags", ("a", "b"))]),
    ("trailing spaces after the colon of a list key", block("tags:   ", "  - a"), [("tags", ("a",))]),
    ("a block list with CRLF line endings", "---\r\ntags:\r\n  - a\r\n  - b\r\n---\r\nBody.\r\n", [("tags", ("a", "b"))]),
    ("two lists and a text, in the order written", block("b:", "  - 1", "a: [x, y]", "c: z"),
     [("b", ("1",)), ("a", ("x", "y")), ("c", "z")]),
    ("a quoted bracket is text, not a list", block('tags: "[a, b]"'), [("tags", "[a, b]")]),
    ("a comma-separated value stays one text", block("tags: a, b, c"), [("tags", "a, b, c")]),
    ("thirty-two inline items", block("tags: [" + ", ".join(f"t{n}" for n in range(32)) + "]"),
     [("tags", tuple(f"t{n}" for n in range(32)))]),
    ("thirty-two block items", block("tags:", *[f"  - t{n}" for n in range(32)]),
     [("tags", tuple(f"t{n}" for n in range(32)))]),
    ("an item of 64 characters", block("tags: [" + "i" * 64 + "]"), [("tags", ("i" * 64,))]),
    ("a quoted item of 64 characters", block("tags:", '  - "' + "i" * 64 + '"'), [("tags", ("i" * 64,))]),
    ("twelve fields, lists among them, count once each",
     block(*[f"k{n}: [a, b]" if n % 2 else f"k{n}: v" for n in range(12)]),
     [(f"k{n}", ("a", "b") if n % 2 else "v") for n in range(12)]),
    ("an item of non-ASCII text", block("tags: [élégant, \U0001f600]"), [("tags", ("élégant", "\U0001f600"))]),
]
ACCEPTED += LISTS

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

# A list that is refused: (name, the page, the line it names, words in the reason).
LIST_REFUSED = [
    ("an unclosed [", block("tags: [a, b"), 2, "never closed"),
    ("an unclosed [ with nothing after it", block("tags: ["), 2, "never closed"),
    ("an unclosed quote in a list", block('tags: [a, "b]'), 2, "quote"),
    ("an unclosed quote at the end", block("tags: ['b"), 2, "quote"),
    ("an empty inline list", block("tags: []"), 2, "empty"),
    ("an empty inline list with a space", block("tags: [  ]"), 2, "empty"),
    ("a trailing comma", block("tags: [a,]"), 2, "empty item"),
    ("a leading comma", block("tags: [,a]"), 2, "empty item"),
    ("two commas", block("tags: [a,,b]"), 2, "empty item"),
    ("an empty quoted item", block('tags: [a, ""]'), 2, "empty item"),
    ("thirty-three inline items", block("tags: [" + ", ".join(f"t{n}" for n in range(33)) + "]"), 2, "32"),
    ("thirty-three block items", block("tags:", *[f"  - t{n}" for n in range(33)]), 35, "32"),
    ("an inline item of 65 characters", block("tags: [ok, " + "i" * 65 + "]"), 2, "64"),
    ("a quoted inline item of 65 characters", block('tags: ["' + "i" * 65 + '"]'), 2, "64"),
    ("a block item of 65 characters", block("tags:", "  - ok", "  - " + "i" * 65), 4, "64"),
    ("a quoted block item of 65 characters", block("tags:", "  - '" + "i" * 65 + "'"), 3, "64"),
    ("a block item indented one space", block("tags:", " - a"), 3, "indented"),
    ("a block item not indented", block("tags:", "- a"), 3, "indented"),
    ("a block item not indented after an indented one", block("tags:", "  - a", "- b"), 4, "indented"),
    ("a block item indented by a tab", block("tags:", "\t- a"), 3, "tab"),
    ("a block item indented by spaces then a tab", block("tags:", "  \t- a"), 3, "tab"),
    ("a block item indented by a tab after a good one", block("tags:", "  - a", "\t- b"), 4, "tab"),
    ("a block item indented differently from the first", block("tags:", "  - a", "    - b"), 4, "nested"),
    ("a block list nested in a block list", block("tags:", "  - a", "    - b", "    - c"), 4, "nested"),
    ("a nested list item", block("tags:", "  - - a"), 3, "nested"),
    ("an item that is a bracketed list, in a block", block("tags:", "  - [a, b]"), 3, "nested"),
    ("an inline list in an inline list", block("tags: [[a], b]"), 2, "nested"),
    ("an unquoted item holding [", block("tags: [a[b]"), 2, "["),
    ("a block item that is a mapping", block("tags:", "  - a: b"), 3, "mapping"),
    ("a block item that is a braced mapping", block("tags:", "  - {a: b}"), 3, "mapping"),
    ("a block item ending in a colon", block("tags:", "  - a:"), 3, "mapping"),
    ("an inline item that is a mapping", block("tags: [a: b]"), 2, "mapping"),
    ("an inline item that is a braced mapping", block("tags: [{a: b}]"), 2, "mapping"),
    ("a mapping under a key", block("tags:", "  sub: x"), 3, "item"),
    ("a continuation line inside a block list", block("tags:", "  - a", "    more of a"), 4, "item"),
    ("an item with no space after the dash", block("tags:", "  -a"), 3, "item"),
    ("a block item that is empty", block("tags:", "  -"), 3, "empty item"),
    ("a block item of spaces", block("tags:", "  -    "), 3, "empty item"),
    ("a block item that is empty quotes", block("tags:", '  - ""'), 3, "empty item"),
    ("a block list followed by a continuation that is not indented", block("tags:", "  - a", "continued here"), 4, "key: value"),
    ("a block list followed by a non-indented dash", block("tags:", "  - a", "- b"), 4, "indented"),
    ("text after a closing ]", block("tags: [a, b] more"), 2, "after"),
    ("a second list after a closing ]", block("tags: [a][b]"), 2, "after"),
    ("text after a closing quote", block('tags: ["a"b]'), 2, "after"),
    ("a quote that closes before the end of a block item", block("tags:", '  - "a" b'), 3, "after"),
    ("a quote of the other kind inside a block item", block("tags:", "  - 'it's'"), 3, "after"),
    ("mixing: an inline list, then block items", block("tags: [a]", "  - b"), 3, "list item"),
    ("mixing: a text, then block items", block("kind: essay", "  - b"), 3, "list item"),
    ("mixing: a block list, then the same key inline", block("tags:", "  - a", "tags: [b]"), 4, "tags"),
    ("mixing: an inline list, then the same key as a block", block("tags: [a]", "tags:", "  - b"), 3, "tags"),
    ("block items under no key", block("  - a"), 2, "list item"),
    ("a key with nothing after it and no list", block("tags:", "kind: essay"), 2, "empty"),
    ("a list key as the last line", block("tags:"), 2, "empty"),
    ("a list key with only blank lines after it", block("tags:", "", "  "), 2, "empty"),
    ("a control character in an inline item", block("tags: [a, b\x07c]"), 2, "control"),
    ("a tab inside an inline item", block("tags: [a, b\tc]"), 2, "control"),
    ("a control character in a block item", block("tags:", "  - a\x07b"), 3, "control"),
    ("a line separator in a block item", block("tags:", "  - a\u2028b"), 3, "control"),
    ("a list under a manifest key", block("title: [a, b]"), 2, "app.json"),
    ("a block list under a manifest key", block("title:", "  - a"), 2, "app.json"),
    ("thirteen fields with lists among them", block(*[f"k{n}: [a]" for n in range(13)]), 14, "12"),
    ("thirteen fields, the last a block list", block(*[f"k{n}: v" for n in range(12)], "last:", "  - a"), 14, "12"),
]
REFUSED += LIST_REFUSED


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


class ListReadingTests(TempDirCase):
    def test_a_list_is_read_in_the_order_written(self):
        rendered = render(block("tags: [c, a, b]", "more:", "  - z", "  - y"))
        self.assertEqual(list(rendered.fields), [("tags", ("c", "a", "b")), ("more", ("z", "y"))])

    def test_a_refused_list_gives_no_field_at_all_even_the_good_ones(self):
        rendered = render(block("kind: essay", "tags: [a, b"))
        self.assertEqual(list(rendered.fields), [])

    def test_a_refused_list_stays_on_the_page_as_written(self):
        rendered = render(block("tags: [a, b", "kind: essay"))
        self.assertIn("tags: [a, b", rendered.html)

    def test_the_hostile_items_never_reach_the_page(self):
        rendered = render(block("tags: [<script>alert(1)</script>]", "more:", "  - x\"><img src=x>", "  - '<b>'"))
        self.assertEqual(len(rendered.fields), 2)
        self.assertNotIn("script", rendered.html)
        self.assertNotIn("<img", rendered.html)

    def test_every_bad_list_line_is_named(self):
        rendered = render(block("tags:", " - a", "  - b: c", "  - " + "i" * 65, "other: [x"))
        self.assertEqual(sorted({n for n, _ in rendered.findings if n < 7}), [3, 4, 5, 6])

    def test_too_many_items_is_said_once_and_not_for_every_line(self):
        rendered = render(block("tags:", *[f"  - t{n}" for n in range(5000)]))
        self.assertEqual(list(rendered.fields), [])
        self.assertEqual([n for n, m in rendered.findings if "32" in m], [35])

    def test_a_very_long_inline_list_is_refused_quickly(self):
        started = time.monotonic()
        rendered = render(block("tags: [" + "a," * 100000 + "a]"))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(list(rendered.fields), [])
        self.assertTrue([n for n, _ in rendered.findings if n == 2])

    def test_a_very_long_unclosed_list_is_refused_quickly(self):
        started = time.monotonic()
        for text in ("[" * 200000, "[" + "'a, " * 50000, '["' * 60000):
            rendered = render(block("tags: " + text))
            self.assertEqual(list(rendered.fields), [])
        self.assertLess(time.monotonic() - started, 4)

    def test_a_block_of_forty_thousand_indented_lines_is_quick(self):
        started = time.monotonic()
        rendered = render("---\ntags:\n" + "  - a\n" * 40000 + "---\n")
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(list(rendered.fields), [])
        self.assertLessEqual(len(rendered.findings), markdown.MAX_FINDINGS + 1)


class ListCheckTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_check_prints_a_list_readably(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("kind: essay", "tags: [essay, ai, tabletop]",
                                                                        "more:", "  - a", "  - b")})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)
        self.assertIn("field:     www/index.md: tags = [essay, ai, tabletop]\n", out)
        self.assertIn("field:     www/index.md: more = [a, b]\n", out)

    def test_check_names_the_line_of_a_bad_list_item(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("tags:", "  - a", "  - b: c")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/index.md: the frontmatter block is not what the board reads\n", err)
        self.assertIn("  line 4: ", err)

    def test_check_refuses_a_nested_list_and_names_the_line(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("tags:", "  - a", "    - b")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("  line 4: ", err)
        self.assertIn("nested", err)
