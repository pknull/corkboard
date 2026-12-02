"""Frontmatter on a markdown page: a small block of `key: value` lines at the
top, read when the page is rendered, never shown on it, and refused by check
when it is not what the board reads."""

import contextlib
import io
import json
import os
import time

from corkboard import apps, markdown
from corkboard.__main__ import main
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

POST = {"title": "Legacy", "listed": True, "published": "2026-08-09"}


def render(text, page="index.md"):
    return markdown.render(text if isinstance(text, bytes) else text.encode("utf-8"), page)


def refusal(text, page="index.md"):
    """The BadFrontmatter a page raises: its block is refused, and nothing of it is rendered."""
    try:
        markdown.render(text if isinstance(text, bytes) else text.encode("utf-8"), page)
    except markdown.BadFrontmatter as problem:
        return problem
    raise AssertionError("the page rendered: its block was not refused")


def block(*lines, body="Body.\n"):
    return "---\n" + "".join(line + "\n" for line in lines) + "---\n\n" + body


# What is read: (name, the page, the fields it gives, in the order written).
ACCEPTED = [
    ("two fields", block("kind: essay", "gptzero: 91% collab"), [("kind", "essay"), ("gptzero", "91% collab")]),
    ("order is the order written", block("zeta: 1", "alpha: 2", "mid: 3"),
     [("zeta", 1), ("alpha", 2), ("mid", 3)]),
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
    ("a key named constructor is a key like any other", block("constructor: x"), [("constructor", "x")]),
    ("a key named prototype is a key like any other", block("prototype: x"), [("prototype", "x")]),
    ("a key named hasownproperty is a key like any other", block("hasownproperty: x"), [("hasownproperty", "x")]),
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
     [("b", (1,)), ("a", ("x", "y")), ("c", "z")]),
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

# What is not a block at all: the page is ordinary markdown, with no fields and nothing refused, and renders
# as it did before frontmatter existed. Each row: (name, the page, the HTML, the findings), the HTML and findings
# as the renderer at d853609, before frontmatter, gave them for that page, written out and not computed.
UNDERLINED = ("an underlined heading is not supported: the line under it is a rule (---) or text (===); "
              "write the heading as ## Heading")
NOT_A_BLOCK = [
    ("no frontmatter", "# Title\n\nBody.\n", "<h1>Title</h1>\n<p>Body.</p>\n", []),
    ("a rule that is not the first line", "# Title\n\n---\nkind: essay\n---\n",
     "<h1>Title</h1>\n<hr>\n<p>kind: essay</p>\n<hr>\n", [(5, UNDERLINED)]),
    ("a blank line before the first ---", "\n---\nkind: essay\n---\n",
     "<hr>\n<p>kind: essay</p>\n<hr>\n", [(4, UNDERLINED)]),
    ("a space before the first ---", " ---\nkind: essay\n---\n",
     "<hr>\n<p>kind: essay</p>\n<hr>\n", [(3, UNDERLINED)]),
    ("a longer first rule", "----\nkind: essay\n---\n",
     "<hr>\n<p>kind: essay</p>\n<hr>\n", [(3, UNDERLINED)]),
    ("a first rule of stars", "***\nkind: essay\n***\n", "<hr>\n<p>kind: essay</p>\n<hr>\n", []),
    ("a first line of 200,000 dashes", "-" * 200000 + "\nBody.\n", "<hr>\n<p>Body.</p>\n", []),
    ("an empty page", "", "", []),
]

# What starts as a block and is refused: (name, the page, the line it names, words in the reason).
REFUSED = [
    ("an uppercase key", block("Kind: essay"), 2, "key"),
    ("a key with a space", block("my kind: essay"), 2, "key"),
    ("a key with a space before the colon", block("kind : essay"), 2, "key"),
    ("a key with a dot", block("a.b: essay"), 2, "key"),
    ("a key starting with a digit", block("1a: x"), 2, "key"),
    ("a key starting with an underscore", block("_a: x"), 2, "key"),
    ("a key named __proto__", block("__proto__: x"), 2, "key"),
    ("a key named __proto__ among good ones", block("kind: essay", "__proto__: x"), 3, "key"),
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
                # == treats True as 1 and 5.0 as 5: the JSON text tells the types apart
                self.assertEqual(json.dumps(list(rendered.fields)), json.dumps(expected))
                self.assertNotIn("<hr", rendered.html)

    def test_the_fields_are_never_on_the_page(self):
        # A page with a block renders as its body alone does: the block adds nothing and shows nothing.
        bare = {render("Body.\n").html, render("").html}
        for name, text, expected in ACCEPTED:
            with self.subTest(name):
                self.assertIn(render(text).html, bare, name)

    def test_what_is_not_a_block_renders_as_it_did_before_this_feature(self):
        for name, text, html, findings in NOT_A_BLOCK:
            with self.subTest(name):
                rendered = render(text)
                self.assertEqual(rendered.html, html, name)
                self.assertEqual(list(rendered.findings), findings, name)
                self.assertEqual(list(rendered.fields), [], name)

    def test_a_first_rule_is_still_a_rule_when_a_blank_line_comes_first(self):
        rendered = render("\n---\nkind: essay\n---\n")
        self.assertIn("<hr", rendered.html)

    def test_what_is_refused_names_the_line_and_renders_nothing(self):
        for name, text, line, words in REFUSED:
            with self.subTest(name):
                problem = refusal(text)
                named = [message for number, message in problem.problems if number == line]
                self.assertTrue(named, f"{name}: nothing is said of line {line}: {problem.problems}")
                self.assertTrue(any(words in message for message in named), f"{name}: {named}")

    def test_a_refused_block_is_refused_and_never_shown(self):
        problem = refusal(block("Kind: essay", "gptzero: x"))
        self.assertNotIn("gptzero", str(problem))
        self.assertEqual([n for n, _ in problem.problems], [2])

    def test_a_refused_title_says_where_it_belongs(self):
        problem = refusal(block("title: Legacy"))
        message = [m for n, m in problem.problems if n == 2][0]
        self.assertIn("title", message)
        self.assertIn("app.json", message)

    def test_every_bad_line_is_named_not_only_the_first(self):
        problem = refusal(block("Kind: a", "ok: b", "no colon", "title: c"))
        self.assertEqual(sorted({n for n, _ in problem.problems}), [2, 4, 5])
        self.assertEqual(problem.count, 3)
        self.assertIn("line 2", str(problem))
        self.assertIn("2 more", str(problem))

    def test_the_message_says_how_to_write_a_rule(self):
        self.assertIn("***", str(refusal("---\n\nProse.\n\n---\n")))

    def test_the_line_numbers_stay_those_of_the_file_below_a_block(self):
        rendered = render(block("kind: essay", body="Fine.\n\n<b>raw</b>\n"))
        self.assertEqual([n for n, _ in rendered.findings], [7])

    def test_a_block_of_200000_dashes_is_refused_quickly(self):
        started = time.monotonic()
        problem = refusal("---\n" + "-" * 200000 + "\n---\n")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual([n for n, _ in problem.problems], [1])  # over the size limit: the one problem
        problem = refusal("---\n" + "-" * 3000 + "\n---\n")  # within it: a key that is not one, on line 2
        self.assertEqual([n for n, _ in problem.problems], [2])

    def test_a_file_of_many_blocks_of_dashes_is_quick(self):
        started = time.monotonic()
        rendered = render("---\n" * 60000)  # an empty block, then 59,998 rules
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(list(rendered.fields), [])

    def test_a_block_of_many_bad_lines_lists_a_bounded_number(self):
        started = time.monotonic()
        problem = refusal("---\n" + "no\n" * 1300 + "---\n")  # 3.9 KB: within the size limit, 1300 faults
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(problem.problems), markdown.MAX_FINDINGS)
        self.assertEqual(problem.count, 1300)

    def test_a_block_that_is_very_long_in_good_lines_is_refused_at_thirteen(self):
        problem = refusal("---\n" + "".join(f"k{n}: v\n" for n in range(450)) + "---\n")  # within the size limit
        self.assertEqual([n for n, _ in problem.problems], [14])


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
        app = self.load("# Legacy\n\nThe *first* post.\n\n---\n\nAfter a rule.\n")
        # the page as the board served it at d853609, before frontmatter, written out
        before = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                  '<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Legacy</title>\n'
                  '<link rel="stylesheet" href="/_host/theme.css">\n</head>\n<body>\n<main>\n<article>\n<header>\n'
                  '<h1>Legacy</h1>\n<p class="cb-muted"><time datetime="2026-08-09">2026-08-09</time></p>\n'
                  '</header>\n<h1>Legacy</h1>\n<p>The <em>first</em> post.</p>\n<hr>\n<p>After a rule.</p>\n'
                  '</article>\n</main>\n<footer>\n<p><a href="/">Back to the board</a></p>\n</footer>\n'
                  '</body>\n</html>\n')
        self.assertEqual(app.pages["index.html"].body.decode("utf-8"), before)
        self.assertEqual(app.pages["index.html"].fields, ())

    def test_a_page_with_a_good_block_is_served_as_the_same_page_without_it(self):
        app = self.load(block("kind: essay", "gptzero: x", body="# Legacy\n\nThe *first* post.\n\n---\n\nAfter a rule.\n"))
        self.assertIn("<h1>Legacy</h1>\n<p>The <em>first</em> post.</p>\n<hr>\n<p>After a rule.</p>\n",
                      app.pages["index.html"].body.decode("utf-8"))
        bare = self.load("# Legacy\n\nThe *first* post.\n\n---\n\nAfter a rule.\n")
        self.assertEqual(app.pages["index.html"].body, bare.pages["index.html"].body)

    def test_the_page_keeps_its_fields(self):
        app = self.load(block("kind: essay", "gptzero: x"))
        self.assertEqual(app.pages["index.html"].fields, (("kind", "essay"), ("gptzero", "x")))

    def test_a_folder_placed_without_the_checker_does_not_load_with_a_bad_block(self):
        app = self.load(block("Kind: essay", "title: nope", body="Body.\n"))
        self.assertIn("www/index.md", app.error)
        self.assertIn("line 2", app.error)
        self.assertEqual(app.pages, {})

    def test_an_unterminated_block_does_not_load(self):
        app = self.load("---\nkind: essay\n\nBody.\n")
        self.assertIn("line 1", app.error)
        self.assertIn("never closed", app.error)
        self.assertEqual(app.pages, {})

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
        self.assertIn('field:     www/index.md: kind = "essay"\n', out)
        self.assertIn('field:     www/index.md: gptzero = "91% collab"\n', out)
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
        self.assertRegex(err, r"PROBLEM: www/index\.md: the frontmatter block .* line 3: ")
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
        self.assertRegex(err, r"PROBLEM: www/index\.md: .* line 1: ")
        self.assertIn("closed", err)


class ListReadingTests(TempDirCase):
    def test_a_list_is_read_in_the_order_written(self):
        rendered = render(block("tags: [c, a, b]", "more:", "  - z", "  - y"))
        self.assertEqual(list(rendered.fields), [("tags", ("c", "a", "b")), ("more", ("z", "y"))])

    def test_a_refused_list_refuses_the_whole_page_even_with_good_fields(self):
        refusal(block("kind: essay", "tags: [a, b"))

    def test_the_hostile_items_never_reach_the_page(self):
        rendered = render(block("tags: [<script>alert(1)</script>]", "more:", "  - x\"><img src=x>", "  - '<b>'"))
        self.assertEqual(len(rendered.fields), 2)
        self.assertNotIn("script", rendered.html)
        self.assertNotIn("<img", rendered.html)

    def test_every_bad_list_line_is_named(self):
        problem = refusal(block("tags:", " - a", "  - b: c", "  - " + "i" * 65, "other: [x"))
        self.assertEqual(sorted({n for n, _ in problem.problems}), [3, 4, 5, 6])

    def test_too_many_items_is_said_once_and_not_for_every_line(self):
        problem = refusal(block("tags:", *[f"  - t{n}" for n in range(400)]))  # within the size limit
        self.assertEqual([n for n, m in problem.problems if "32" in m], [35])
        self.assertEqual(problem.count, 1)

    def test_a_very_long_inline_list_is_refused_quickly(self):
        started = time.monotonic()
        problem = refusal(block("tags: [" + "a," * 100000 + "a]"))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual([n for n, _ in problem.problems], [1])  # over the size limit
        problem = refusal(block("tags: [" + "a," * 1500 + "a]"))  # within it: over the 32 items
        self.assertTrue([n for n, _ in problem.problems if n == 2])

    def test_a_very_long_unclosed_list_is_refused_quickly(self):
        started = time.monotonic()
        for text in ("[" * 200000, "[" + "'a, " * 50000, '["' * 60000):
            refusal(block("tags: " + text))
        self.assertLess(time.monotonic() - started, 4)

    def test_a_block_of_forty_thousand_indented_lines_is_quick(self):
        started = time.monotonic()
        problem = refusal("---\ntags:\n" + "  - a\n" * 40000 + "---\n")
        self.assertLess(time.monotonic() - started, 4)
        self.assertLessEqual(len(problem.problems), markdown.MAX_FINDINGS)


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
        self.assertIn('field:     www/index.md: tags = ["essay", "ai", "tabletop"]\n', out)
        self.assertIn('field:     www/index.md: more = ["a", "b"]\n', out)

    def test_check_names_the_line_of_a_bad_list_item(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("tags:", "  - a", "  - b: c")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertRegex(err, r"PROBLEM: www/index\.md: the frontmatter block .* line 4: ")

    def test_check_refuses_a_nested_list_and_names_the_line(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("tags:", "  - a", "    - b")})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertRegex(err, r"PROBLEM: www/index\.md: .* line 4: ")
        self.assertIn("nested", err)


# What a value becomes: (the text after "key: ", the value, the JSON it is written as). An unquoted number or
# boolean is one; anything else, and anything quoted, is text.
TYPED = [
    # numbers
    ("5", 5, "5"), ("0", 0, "0"), ("-5", -5, "-5"), ("42", 42, "42"), ("-0", 0, "0"),
    ("5.0", 5.0, "5.0"), ("0.10", 0.1, "0.1"), ("1.50", 1.5, "1.5"), ("0.5", 0.5, "0.5"), ("-0.5", -0.5, "-0.5"), ("-5.25", -5.25, "-5.25"),
    ("0.0", 0.0, "0.0"), ("-0.0", -0.0, "-0.0"), ("3.14159", 3.14159, "3.14159"), ("10", 10, "10"),
    ("  5  ", 5, "5"),
    # fifteen significant digits is the most
    ("123456789012345", 123456789012345, "123456789012345"),
    ("999999999999999", 999999999999999, "999999999999999"),
    ("-123456789012345", -123456789012345, "-123456789012345"),
    ("1.23456789012345", 1.23456789012345, "1.23456789012345"),
    ("12345678901234.5", 12345678901234.5, "12345678901234.5"),
    ("0.000000000000001", 1e-15, "1e-15"),
    ("0.00001", 1e-05, "1e-05"),
    ("1234567890123456", "1234567890123456", '"1234567890123456"'),
    ("-1234567890123456", "-1234567890123456", '"-1234567890123456"'),
    ("12345678901234567890", "12345678901234567890", '"12345678901234567890"'),
    ("1.234567890123456", "1.234567890123456", '"1.234567890123456"'),
    ("123456789012345.5", "123456789012345.5", '"123456789012345.5"'),
    ("1.000000000000000", "1.000000000000000", '"1.000000000000000"'),
    ("9" * 60, "9" * 60, '"' + "9" * 60 + '"'),
    # what only looks numeric is text, exactly as written
    ("007", "007", '"007"'), ("00", "00", '"00"'), ("-007", "-007", '"-007"'), ("+5", "+5", '"+5"'),
    ("1e5", "1e5", '"1e5"'), ("1E5", "1E5", '"1E5"'), ("1e-5", "1e-5", '"1e-5"'), ("5e0", "5e0", '"5e0"'),
    ("0x1F", "0x1F", '"0x1F"'), ("0b11", "0b11", '"0b11"'), ("0o7", "0o7", '"0o7"'),
    (".5", ".5", '".5"'), ("-.5", "-.5", '"-.5"'), ("5.", "5.", '"5."'), ("0.", "0.", '"0."'),
    ("1_000", "1_000", '"1_000"'), ("1,000", "1,000", '"1,000"'), ("1 000", "1 000", '"1 000"'),
    ("NaN", "NaN", '"NaN"'), ("nan", "nan", '"nan"'), ("Infinity", "Infinity", '"Infinity"'),
    ("-Infinity", "-Infinity", '"-Infinity"'), ("inf", "inf", '"inf"'), ("-inf", "-inf", '"-inf"'),
    ("1.2.3", "1.2.3", '"1.2.3"'), ("--5", "--5", '"--5"'), ("5-", "5-", '"5-"'), ("- 5", "- 5", '"- 5"'),
    ("5%", "5%", '"5%"'), ("5/5", "5/5", '"5/5"'), ("$5", "$5", '"$5"'),
    ("\u0663", "\u0663", '"\u0663"'), ("\uff15", "\uff15", '"\uff15"'),  # digits of other scripts
    # booleans, lowercase only
    ("true", True, "true"), ("false", False, "false"), ("  true  ", True, "true"),
    ("True", "True", '"True"'), ("TRUE", "TRUE", '"TRUE"'), ("False", "False", '"False"'),
    ("FALSE", "FALSE", '"FALSE"'), ("tRue", "tRue", '"tRue"'), ("truee", "truee", '"truee"'),
    ("true false", "true false", '"true false"'),
    # quoted is always text
    ('"5"', "5", '"5"'), ("'5'", "5", '"5"'), ('"5.0"', "5.0", '"5.0"'), ('"true"', "true", '"true"'),
    ("'false'", "false", '"false"'), ('"  5  "', "5", '"5"'), ('"007"', "007", '"007"'), ('"-0"', "-0", '"-0"'),
    # not converted, though full YAML would
    ("null", "null", '"null"'), ("Null", "Null", '"Null"'), ("~", "~", '"~"'), ("yes", "yes", '"yes"'),
    ("no", "no", '"no"'), ("on", "on", '"on"'), ("off", "off", '"off"'), ("Yes", "Yes", '"Yes"'),
    ("y", "y", '"y"'), ("n", "n", '"n"'),
    ("2026-12-02", "2026-12-02", '"2026-12-02"'),
    ("2026-12-02T10:30:00Z", "2026-12-02T10:30:00Z", '"2026-12-02T10:30:00Z"'),
    ("12:30", "12:30", '"12:30"'),
    # plain text
    ("essay", "essay", '"essay"'), ("91% collab", "91% collab", '"91% collab"'),
]


class TypeTests(TempDirCase):
    def test_what_a_value_becomes(self):
        for text, expected, written in TYPED:
            with self.subTest(text[:40]):
                rendered = render(block(f"v: {text}"))
                self.assertEqual(rendered.findings, [], text)
                (key, value), = rendered.fields
                self.assertEqual(key, "v")
                self.assertIs(type(value), type(expected), f"{text!r} gave {value!r}")
                self.assertEqual(json.dumps(value, ensure_ascii=False, allow_nan=False), written)
                self.assertEqual(repr(value), repr(expected))  # -0.0 is not 0.0

    def test_the_same_rules_apply_to_each_item_of_an_inline_list(self):
        for text, expected, written in TYPED:
            if "," in text or text == "- 5":  # a comma splits an item, and "- 5" is a nested list in a list
                continue
            with self.subTest(text[:40]):
                rendered = render(block(f"v: [x, {text}, y]"))
                self.assertEqual(rendered.findings, [], text)
                (key, value), = rendered.fields
                self.assertEqual(len(value), 3)
                self.assertIs(type(value[1]), type(expected), f"{text!r} gave {value[1]!r}")
                self.assertEqual(repr(value[1]), repr(expected))
                self.assertEqual(value[0], "x")
                self.assertEqual(value[2], "y")

    def test_the_same_rules_apply_to_each_item_of_a_block_list(self):
        for text, expected, written in TYPED:
            if text == "- 5":
                continue
            with self.subTest(text[:40]):
                rendered = render(block("v:", "  - x", f"  - {text}", "  - y"))
                self.assertEqual(rendered.findings, [], text)
                (key, value), = rendered.fields
                self.assertEqual(len(value), 3)
                self.assertIs(type(value[1]), type(expected), f"{text!r} gave {value[1]!r}")
                self.assertEqual(repr(value[1]), repr(expected))

    def test_the_mixed_list_of_the_brief(self):
        rendered = render(block('v: [1, "2", true, three]'))
        (key, value), = rendered.fields
        self.assertEqual(json.dumps(value), '[1, "2", true, "three"]')

    def test_a_list_of_every_kind_in_either_form(self):
        inline = render(block("v: [1, 2.5, -3, true, false, 'true', \"5\", null, 1e5, 007, text, 2026-12-02]"))
        written = '[1, 2.5, -3, true, false, "true", "5", "null", "1e5", "007", "text", "2026-12-02"]'
        self.assertEqual(json.dumps(inline.fields[0][1]), written)
        lines = ["v:", "  - 1", "  - 2.5", "  - -3", "  - true", "  - false", "  - 'true'", '  - "5"', "  - null",
                 "  - 1e5", "  - 007", "  - text", "  - 2026-12-02"]
        self.assertEqual(json.dumps(render(block(*lines)).fields[0][1]), written)

    def test_a_quoted_item_may_hold_a_number_with_a_comma(self):
        rendered = render(block('v: ["1,5", 2]'))
        self.assertEqual(json.dumps(rendered.fields[0][1]), '["1,5", 2]')

    def test_a_hostile_text_stays_text(self):
        rendered = render(block("v: <script>alert(1)</script>", "w: [1, \"<b>\"]"))
        self.assertEqual(json.dumps(list(rendered.fields)), '[["v", "<script>alert(1)</script>"], ["w", [1, "<b>"]]]')

    def test_a_number_or_boolean_is_never_on_the_page(self):
        rendered = render(block("rating: 5", "draft: true", "tags: [1, true]"))
        self.assertEqual(rendered.html, render("Body.\n").html)

    def test_a_long_run_of_digits_is_quick(self):
        started = time.monotonic()
        for text in ("9" * 200, "9" * 150 + ".", "9" * 100 + "." + "9" * 100, "-" + "0" * 200):
            with contextlib.suppress(markdown.BadFrontmatter):  # the last is over the 200 characters of a value
                render(block("v: " + text))
        self.assertLess(time.monotonic() - started, 1)

    def test_check_prints_each_field_with_its_type_visible(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block(
            "kind: essay", "rating: 5", "score: 5.5", "quoted: \"5\"", "draft: true", "flag: \"true\"", "x: null",
            "tags: [essay, 1, \"2\", true]", "more:", "  - a", "  - 3")})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        self.assertEqual(code, 0, err.getvalue())
        shown = out.getvalue()
        for line in ('kind = "essay"', "rating = 5", "score = 5.5", 'quoted = "5"', "draft = true", 'flag = "true"',
                     'x = "null"', 'tags = ["essay", 1, "2", true]', 'more = ["a", 3]'):
            self.assertIn(f"field:     www/index.md: {line}\n", shown)

    def test_check_shows_a_hostile_text_escaped(self):
        folder = write_app(self.apps, "post", POST, {"index.md": block("note: say \"hi\" <b>")})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            main(["check", folder])
        self.assertIn('note = "say \\"hi\\" <b>"', out.getvalue())


# A malformed block fails closed. Each page starts with the --- fence, and every byte of its block is
# a sentinel no other page of the board carries, so a response that holds any of them has shown the block.
SENTINEL = "zq9-sentinel"
MALFORMED_PAGES = [
    ("a private line, then a bad key (the review's example)",
     f"---\nprivate: {SENTINEL}-private\nBad: {SENTINEL}-bad\n---\nBody.\n"),
    ("a block never closed", f"---\nprivate: {SENTINEL}-open\n\nBody.\n"),
    ("a value holding image markup beside a bad key",
     f"---\nnote: ![{SENTINEL}-alt](https://collector.example/{SENTINEL}-pixel)\nBad: x\n---\nBody.\n"),
    ("a value holding image markup in a block never closed",
     f"---\nnote: ![{SENTINEL}-alt](https://collector.example/{SENTINEL}-pixel)\nBody.\n"),
    ("a repeated key", f"---\nkind: {SENTINEL}-a\nkind: {SENTINEL}-b\n---\nBody.\n"),
    ("a key that belongs in app.json", f"---\ntitle: {SENTINEL}-title\n---\nBody.\n"),
    ("a value over its limit", f"---\nnote: {SENTINEL}-{'v' * 200}\n---\nBody.\n"),
    ("thirteen fields", "---\n" + "".join(f"k{n}: {SENTINEL}-{n}\n" for n in range(13)) + "---\nBody.\n"),
    ("a list never closed", f"---\ntags: [{SENTINEL}-a, b\n---\nBody.\n"),
]


class FailsClosedTests(ServerCase):
    """A page whose first line is the --- fence and whose block is not what the board reads is
    refused like a pin with a broken manifest: it does not load, it is not served and not listed,
    and no part of its block is in any response."""

    def paths(self):
        return ["/", "/post/", "/post", "/post/index.html", "/post/index.md", "/post/api/x",
                "/_host/pins.json", "/_host/people", "/quiet/", "/coded/"]

    def responses(self):
        for path in self.paths():
            for method in ("GET", "HEAD"):
                status, headers, body = self.request(method, path)
                yield path, method, status, headers, body

    def test_no_byte_of_the_block_is_in_any_response(self):
        for name, text in MALFORMED_PAGES:
            with self.subTest(name):
                write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": text})
                write_app(self.apps, "quiet", {"title": "Quiet"}, {"index.md": text})
                write_app(self.apps, "coded", {"title": "Coded", "listed": True, "read": "code", "code": "dice-and-tea"},
                          {"index.md": text})
                for path, method, status, headers, body in self.responses():
                    self.assertNotIn(SENTINEL.encode(), body, f"{method} {path}")
                    self.assertNotIn(b"collector.example", body, f"{method} {path}")
                    self.assertNotIn(b"<img", body, f"{method} {path}")
                    self.assertNotIn(SENTINEL.encode(), "".join(headers.values()).encode(), f"{method} {path}")
                self.assertEqual(self.get("/post/")[0], 503)
                self.assertEqual(self.get("/post/index.html")[0], 503)
                self.assertEqual(self.get("/quiet/")[0], 503)

    def test_the_pin_is_not_listed_on_the_index_or_in_the_json(self):
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": MALFORMED_PAGES[0][1]})
        write_app(self.apps, "good", {"title": "Good", "listed": True}, {"index.md": block("kind: essay")})
        self.assertNotIn(b'href="/post/"', self.get("/")[2])
        self.assertIn(b'href="/good/"', self.get("/")[2])
        names = [pin["name"] for pin in json.loads(self.get("/_host/pins.json")[2])["pins"]]
        self.assertEqual(names, ["good"])

    def test_a_pin_that_was_good_stops_being_served_when_its_block_goes_bad(self):
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": block("kind: essay")})
        self.assertEqual(self.get("/post/")[0], 200)
        time.sleep(0.01)
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": MALFORMED_PAGES[0][1]})
        self.assertEqual(self.get("/post/")[0], 503)
        self.assertEqual([pin["name"] for pin in json.loads(self.get("/_host/pins.json")[2])["pins"]], [])

    def test_it_fails_to_load_with_an_error_naming_the_page_and_the_line(self):
        for name, text in MALFORMED_PAGES:
            with self.subTest(name):
                write_app(self.apps, "post", {"title": "Post"}, {"index.md": text})
                logged = []
                app = apps.load("post", os.path.join(self.apps, "post"), logged.append)
                self.assertIsNotNone(app.error)
                self.assertIn("www/index.md", app.error)
                self.assertRegex(app.error, r"line \d+")
                self.assertNotIn(SENTINEL, app.error)  # the error is for the author and holds none of the block
                self.assertEqual(app.pages, {})
                self.assertTrue(any("not loaded" in line and "www/index.md" in line for line in logged), logged)

    def test_another_page_of_the_pin_with_a_bad_block_fails_the_pin_too(self):
        write_app(self.apps, "post", {"title": "Post"},
                  {"index.md": "Front.\n", "notes.md": MALFORMED_PAGES[0][1]})
        app = apps.load("post", os.path.join(self.apps, "post"), lambda line: None)
        self.assertIn("www/notes.md", app.error)

    def test_a_value_holding_image_markup_in_a_good_block_is_text_and_never_an_image(self):
        text = block(f"note: ![{SENTINEL}-alt](https://collector.example/{SENTINEL}-pixel)")
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": text})
        status, _, body = self.get("/post/")
        self.assertEqual(status, 200)
        self.assertNotIn(SENTINEL.encode(), body)
        self.assertNotIn(b"<img", body)
        pins = json.loads(self.get("/_host/pins.json")[2])["pins"]
        self.assertEqual(pins[0]["fields"], {"note": f"![{SENTINEL}-alt](https://collector.example/{SENTINEL}-pixel)"})


class FailsClosedCheckTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_check_refuses_each_malformed_page_naming_the_page_and_the_line(self):
        for name, text in MALFORMED_PAGES:
            with self.subTest(name):
                folder = write_app(self.apps, "post", POST, {"index.md": text})
                code, out, err = self.run_check(folder)
                self.assertEqual(code, 1, name)
                self.assertRegex(err, r"PROBLEM: .*www/index\.md.*line \d+")
                self.assertIn("not ready to pin", err)
                self.assertNotIn("ready to pin\n", out)

    def test_a_page_beginning_with_a_rule_is_refused_and_the_error_says_what_to_write(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "---\n\nA paragraph.\n\n---\n\nMore.\n"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("***", err)

    def test_a_page_beginning_with_a_star_rule_is_fine(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "***\n\nA paragraph.\n\n---\n\nMore.\n"})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)


def padded(size, *lines):
    """A page whose block, from the opening --- through the closing ---, is exactly `size` bytes
    of UTF-8, the lines given and blank lines (which the block ignores) to make up the rest."""
    head = "---\n" + "".join(line + "\n" for line in lines)
    tail = "---"
    blanks = size - len((head + tail).encode("utf-8"))
    assert blanks >= 0, (size, blanks)
    return head + "\n" * blanks + tail + "\nBody.\n"


class BlockSizeTests(ServerCase):
    """The whole block, the opening --- through the closing ---, is at most 4096 bytes of UTF-8,
    counted before any field is read; over that it is malformed and the page is refused."""

    def test_the_limit_is_4096_bytes(self):
        self.assertEqual(markdown.MAX_FRONTMATTER_BYTES, 4096)

    def test_a_block_of_exactly_the_limit_is_read(self):
        rendered = render(padded(4096, "kind: essay"))
        self.assertEqual(list(rendered.fields), [("kind", "essay")])

    def test_a_block_one_byte_over_is_refused_naming_line_one_and_the_limit(self):
        problem = refusal(padded(4097, "kind: essay"))
        self.assertEqual([n for n, _ in problem.problems], [1])
        self.assertIn("4096", problem.problems[0][1])
        self.assertIn("line 1", str(problem))

    def test_the_count_is_in_bytes_and_not_characters(self):
        four = "\U0001f600"  # four bytes of UTF-8
        lines = [f"k{n}: [" + ", ".join([four * 64] * 8) + "]" for n in range(3)]  # fields of the allowed shape
        text = "---\n" + "\n".join(lines) + "\n---\nBody.\n"
        written = text.split("\nBody.")[0]  # the block, fence to fence
        self.assertLess(len(written), 4096)  # fewer than 4096 characters
        self.assertGreater(len(written.encode("utf-8")), 4096)  # more than 4096 bytes
        self.assertIn("4096", refusal(text).problems[0][1])

    def test_the_fences_and_their_trailing_spaces_count(self):
        # "---  ", 4084 blank lines, "---   ": 5 + 4084 + 1 + 6 = 4096 bytes with the line breaks between them
        fits = "---  \n" + "\n" * 4084 + "---   \nBody.\n"
        self.assertEqual(list(render(fits).fields), [])
        self.assertIn("4096", refusal("---  \n" + "\n" * 4085 + "---   \nBody.\n").problems[0][1])

    def test_it_is_checked_before_fields_or_problems_are_gathered(self):
        # Fifteen thousand bad lines would each be a problem; over the limit there is the one.
        problem = refusal("---\n" + "no colon here\n" * 15000 + "---\n")
        self.assertEqual(problem.count, 1)
        self.assertEqual([n for n, _ in problem.problems], [1])
        # and a block that is both over the limit and never closed says the limit, once
        problem = refusal("---\n" + "k: v\n" * 5000)
        self.assertEqual(problem.count, 1)
        self.assertIn("4096", problem.problems[0][1])

    def test_a_block_over_the_limit_is_refused_quickly_whatever_it_holds(self):
        started = time.monotonic()
        for text in ("---\n" + "-" * 200000 + "\n---\n", "---\n" + "\u00e9" * 100000, "---\n" + "\n" * 250000,
                     "---\n" + "tags:\n" + "  - a\n" * 40000 + "---\n"):
            self.assertIn("4096", refusal(text).problems[0][1])
        self.assertLess(time.monotonic() - started, 2)

    def test_a_block_over_the_limit_is_refused_by_an_unchecked_load(self):
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": padded(4097, "kind: essay")})
        self.assertEqual(self.get("/post/")[0], 503)
        self.assertEqual(json.loads(self.get("/_host/pins.json")[2]), {"pins": []})
        app = apps.load("post", os.path.join(self.apps, "post"), lambda line: None)
        self.assertIn("www/index.md", app.error)
        self.assertIn("4096", app.error)

    def test_a_block_at_the_limit_loads_and_is_listed(self):
        write_app(self.apps, "post", {"title": "Post", "listed": True}, {"index.md": padded(4096, "kind: essay")})
        self.assertEqual(self.get("/post/")[0], 200)
        self.assertEqual(json.loads(self.get("/_host/pins.json")[2])["pins"][0]["fields"], {"kind": "essay"})

    def test_check_refuses_a_block_over_the_limit(self):
        folder = write_app(self.apps, "other", POST, {"index.md": padded(4097, "kind: essay")})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        self.assertEqual(code, 1)
        self.assertRegex(err.getvalue(), r"PROBLEM: www/index\.md: .*line 1: .*4096")

    def test_a_long_body_after_a_block_at_the_limit_is_not_part_of_the_block(self):
        rendered = render(padded(4096, "kind: essay").replace("Body.\n", "Words. " * 5000))
        self.assertEqual(list(rendered.fields), [("kind", "essay")])
