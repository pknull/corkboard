"""Markdown pages: a small, stated subset of markdown, rendered by the board.

A pin's www/x.md is served, rendered, at the address www/x.html would have.
This module turns the text of such a file into the body of that page and says
what it did not render, for check to report. It is written for a public
server: every piece of text is escaped, and it emits only the elements and
attributes listed here, whatever the input.

What it renders, as CommonMark does: paragraphs; ATX headings (# to ######);
emphasis and strong emphasis with * and _; code spans; inline links and images,
[text](address "title") and ![alt](address "title"); bullet and ordered lists,
one list inside another and no deeper; blockquotes; fenced code blocks (``` or
~~~, the info string is dropped); thematic breaks; hard line breaks (two spaces
or a backslash at the end of a line) and backslash escapes. Beyond CommonMark,
abbreviation definitions, *[BBSes]: Bulletin Board Systems, are dropped from the
page and every whole-word use of BBSes on the page becomes an <abbr>, wherever
the definition stands. HTML comments are dropped.

What it does not render, each shown as the text written and reported: raw HTML
(never passed through), tables, footnotes, reference-style links, attribute
lists, definition lists, autolinks, setext (underlined) headings, indented code
blocks, character references such as &amp;, a list nested deeper than two
levels or a blockquote deeper than three.

Frontmatter: a page whose first line is --- may open with a block of
key: value lines, closed by a line of ---. The board reads the block and does
not show it: the fields are kept with the page (Rendered.fields), at most
MAX_FIELDS of them. A value is one line of at most MAX_FIELD_VALUE characters,
or a list of at most MAX_LIST_ITEMS items of at most MAX_ITEM characters, written
inline, [a, b, c], or as a block, the key with nothing after its colon and then
one line for each item, two or more spaces, "- " and the item. A quoted item
runs to the next quote of the same kind, with no escapes, and is how an item
holds a comma or a bracket. A page whose first line is --- and whose block is not what the board reads (a
bad key, a repeated key, an empty or too long value, a nested list, a mapping,
a key that belongs in app.json, too many fields, no closing line, or a block
longer than MAX_FRONTMATTER_BYTES, counted from the opening --- to the closing
---, which is checked first) is refused,
not rendered: render raises BadFrontmatter, and the board treats the pin as it
treats one with a broken manifest. Nothing of such a block ever reaches a page.
So a page cannot begin with a thematic break written ---: write it *** or ___,
or start the page with text.

Addresses: a link may go to http:, https: or mailto:, or to a relative address
that stays inside the pin or names a path on the site (/...). An image may use
the same, except mailto:. Anything else, including javascript:, data:,
protocol-relative addresses, backslashes, control characters, a scheme hidden
in a relative address, a % in a relative path (the board decodes nothing),
and a relative path with a . or .. segment, an empty segment or a trailing
slash (the board serves exactly the path it is asked for), leaves the link or
image as the text written. An image from another site is rendered but reported:
the board's content policy does not load it.

Bounds, for hostile input. A page's source is at most MAX_SOURCE_BYTES and its
rendering at most MAX_OUTPUT_BYTES: rendering stops as soon as the body would
pass that, and the board applies the same limit again to the complete page, the
body with the page written around it (apps.load). Containers nest at most
MAX_QUOTE_DEPTH blockquotes and MAX_LIST_DEPTH lists deep; emphasis deeper than
MAX_EMPHASIS_DEPTH shows its delimiters. Nothing recurses on the input. The
scanning that can repeat over the same text (link addresses and titles, the
search back for an emphasis opener) is charged to a
budget of WORK_PER_CHARACTER steps per character of each paragraph; when it runs
out, the rest of that paragraph's links and emphasis show as written, and that
is reported. Everything else is meant to be a single pass or a sorted lookup,
and each regular expression below says why a failed match cannot be retried
over the same text. That is the design, not a measured guarantee: the tests
time a few worst cases at the size limit against a fixed bound.
"""

import html
import html.entities
import re
import unicodedata
from bisect import bisect_left, bisect_right

MAX_SOURCE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_QUOTE_DEPTH = 3
MAX_LIST_DEPTH = 2
MAX_EMPHASIS_DEPTH = 16
MAX_ABBREVIATIONS = 100
MAX_ABBREVIATION = 64
MAX_ABBREVIATION_TITLE = 200
MAX_FINDINGS = 100
MAX_FRONTMATTER_BYTES = 4096  # the whole block, opening --- through closing ---, as UTF-8
MAX_FIELDS = 12  # frontmatter fields on a page
MAX_FIELD_VALUE = 200  # characters in one field's value
MAX_LIST_ITEMS = 32  # items in a field that is a list
MAX_ITEM = 64  # characters in one item
MAX_DIGITS = 15  # significant digits in an unquoted number: what a double keeps exactly
MANIFEST_KEYS = ("title", "description", "published")  # facts that belong in app.json, not in frontmatter
MAX_LINK_PARENS = 32
MAX_TAG = 1000
WORK_PER_CHARACTER = 16

REPLACEMENT = "\N{REPLACEMENT CHARACTER}"
BYTE_ORDER_MARK = "\N{ZERO WIDTH NO-BREAK SPACE}"
PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")

# The patterns below are matched against text the author controls, so none may
# be retried many ways over the same text. Each says why it cannot, where that
# is not plain. A quantifier written ++, *+ or {n,}+ never gives back what it
# took; a plain greedy one is used only where what follows cannot match what it
# could give back, so a failure costs a step for each character, once.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")  # one character class
FIELD_KEY = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")  # at most 32 characters, matched once per line
FIELD_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")  # one character class
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")  # the JSON number grammar without an exponent
FLOW_STOP = re.compile(r"[,\[\]]")  # one character class: what ends an unquoted item of an inline list
ATX = re.compile(r"#{1,6}(?:[ \t]+|$)")  # at most six #, then spaces with nothing after them to fail
# A backtick fence's info string holds no backtick. The run of backticks is taken whole and never
# given back (a shorter run would leave a backtick in front of the lookahead, which fails the same
# way), so the lookahead reads the rest of the line once. Written as {3,} alone, the failure was
# retried for every shorter run and the page cost the square of its length.
FENCE = re.compile(r"`{3,}+(?!.*`)|~{3,}")
# {3,} gives back a backtick at a time only to meet another backtick, which [ \t]*$ rejects at
# once; the cost of a failure is the run plus the spaces after it, once.
CLOSING_FENCE = re.compile(r"(?:`{3,}|~{3,})(?=[ \t]*$)")
# Each repeat starts with its own marker, which a space cannot be, so spaces split only one way;
# a failure at $ costs a step for each character, once.
RULE = re.compile(r"(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
DASHES = re.compile(r"-+[ \t]*$")  # one run, then spaces, then the end: a failure gives back the run once
UNDERLINE = re.compile(r"(?:=+|-+)[ \t]*$")  # the same, the alternatives start on different characters
BULLET = re.compile(r"[*+-]")
ORDERED = re.compile(r"([0-9]{1,9})([.)])")  # at most nine digits
ABBREVIATION = re.compile(r"\*\[([^\]\n]++)\]:[ \t]*+(.*)")  # possessive; nothing after it can fail
DEFINITION = re.compile(r":[ \t]+\S")  # the spaces are given back once if no character follows them
TABLE_RULE = re.compile(r"\|?[ \t]*+:?-++:?[ \t]*+(?:\|[ \t]*+:?-++:?[ \t]*+)*+\|?[ \t]*$")  # possessive throughout
# The text of a name or label cannot contain the character that ends it, so what a failure gives
# back is never the end. Matched at a paragraph's first line only.
FOOTNOTE_DEFINITION = re.compile(r"\[\^[^\]\s]+\]:")
REFERENCE_DEFINITION = re.compile(r"\[(?!\^)([^\]]+)\]:")

ORDINARY = re.compile(r"[^\\`*_\[\]!<&{\n]+")  # one class; nothing follows it to fail
BACKTICKS = re.compile(r"`+")  # one class; used with finditer, once over the text
COMMENT_END = re.compile(r"(?=-->)")  # a literal; used with finditer, once over the text
FOOTNOTE = re.compile(r"\[\^[^\]\s]{1,64}\]")  # at most 64 characters, from each [
# An attribute list is read to the end of its line, but stops at the first brace, so the next
# attempt, from that brace, starts where this one stopped: the reading over all the { of a line
# costs the length of the line. It was limited to 200 characters, and a longer one passed unreported.
ATTRIBUTE_LIST = re.compile(r"\{:[^{}\n]*+\}|\{[ \t]*+[#.][A-Za-z_][^{}\n]*+\}")
CHARACTER_REFERENCE = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|([A-Za-z][A-Za-z0-9]{1,31}));")  # at most 33 characters
# Possessive; the characters of the first part and the second stop at a < or >, which is where the
# next attempt starts, so the reading over all the < of a text costs its length.
AUTOLINK = re.compile(r"<[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*+>"
                      r"|<[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]++@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253})>")
# A name cannot contain what the lookahead wants, so a failure gives the name back once; the name
# stops at the next <.
TAG_START = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?=[\s/>]|$)")
OTHER_MARKUP = re.compile(r"<\?|<![A-Za-z]|<!\[CDATA\[")  # literals
# Possessive throughout, and matched only as far as MAX_TAG characters on, so no tag costs more
# than MAX_TAG steps, a constant for each <.
_ATTRIBUTE = r"(?:\s++[A-Za-z_:][A-Za-z0-9_.:-]*+(?:\s*+=\s*+(?:[^\s\"'=<>`]++|'[^']*+'|\"[^\"]*+\"))?+)"
WHOLE_TAG = re.compile(r"<[A-Za-z][A-Za-z0-9-]*+" + _ATTRIBUTE + r"*+\s*+/?>|</[A-Za-z][A-Za-z0-9-]*+\s*+>")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")  # a failure gives the run back once; matched once per address
UNSAFE_IN_ADDRESS = re.compile(r"[\x00-\x1f\x7f\\]")  # one class
SPLIT_QUERY = re.compile(r"[?#]")  # one class

DOCUMENT = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/_host/theme.css">
</head>
<body>
<main>
<article>
<header class="cb-pin-masthead">
<div class="cb-pin-heading">
<a href="/" class="cb-pin-board">Corkboard</a>
<h1>{title}</h1>{summary}{date}
</div>
<div class="cb-pin-account"></div>
</header>
{body}</article>
</main>
</body>
</html>
"""
# The server writes the optional return link after the board link, and the account controls in
# their own slot. These markers occur in the host's template before any rendered body.
LINK_AFTER = '<a href="/" class="cb-pin-board">Corkboard</a>\n'
ACCOUNT_AFTER = '<div class="cb-pin-account">'


class Unrenderable(ValueError):
    """The page cannot be rendered at all. The message says why."""


class BadFrontmatter(ValueError):
    """The page's first line is the --- fence and the block it opens is not what
    the board reads, so the page is refused whole: nothing of the block is
    rendered. problems is (line, message) for each fault, the first MAX_FINDINGS
    of them; count is how many there are. The message names the first, for the
    author, and repeats nothing of any value."""

    def __init__(self, problems, count):
        self.problems = tuple(problems[:MAX_FINDINGS])
        self.count = count
        line, message = problems[0]
        more = f" (and {count - 1} more)" if count > 1 else ""
        super().__init__(f"the frontmatter block that begins on line 1 is not what the board reads: "
                         f"line {line}: {message}{more}; a page that opens with a horizontal rule "
                         "must write it *** and not ---")


class Rendered:
    """A rendered page body, with what check should say about it.

    findings: (line, message) for each thing written that is not rendered as
    markdown, in line order. counts: how many of each kind of thing renders.
    images: (line, path) for each image whose file is in the pin, by its path
    under www/. fields: (key, value) for each field of the page's frontmatter,
    in the order written, a value being a string or, for a list, a tuple of
    strings; empty when it has none."""

    __slots__ = ("html", "findings", "counts", "images", "fields")

    def __init__(self, body, findings, counts, images, fields=()):
        self.html = body
        self.findings = findings
        self.counts = counts
        self.images = images
        self.fields = fields


def escape(text):
    """Text as it is placed between tags."""
    return html.escape(text, quote=False)


def _attribute(text):
    """Text as it is placed inside a double-quoted attribute."""
    return html.escape(text, quote=True)


def _quote(text, limit=40):
    """A piece of the page for a message: short, and with anything unprintable
    written as an escape."""
    return repr(text if len(text) <= limit else text[:limit] + "...")


def document(title, published, body, description=""):
    """The complete page apart from request-specific header content."""
    summary = f'\n<p class="cb-pin-summary">{escape(description)}</p>' if description else ""
    date = (f'\n<p class="cb-muted"><time datetime="{_attribute(published)}">{escape(published)}</time></p>'
            if published else "")
    return DOCUMENT.format(title=escape(title), summary=summary, date=date, body=body)


def address(raw, image=False, page="index.md"):
    """The attribute value an address becomes, or None if it is not allowed.

    raw has had its backslash escapes resolved. A relative address is the path
    the board will be asked for, written as the board serves it: its path part
    may not hold a %, because the board decodes nothing, nor a . or .. segment,
    an empty segment or a trailing slash. An address that is only a ?query or
    a #fragment stays on the current page. page is kept for the caller."""
    if UNSAFE_IN_ADDRESS.search(raw) or CHARACTER_REFERENCE.search(raw):
        return None  # a character reference is not decoded, so the address would not be what was meant
    url = raw.replace(" ", "%20")
    scheme = SCHEME.match(url)
    if scheme:
        name = scheme.group()[:-1].lower()
        rest = url[scheme.end():]
        if name in ("http", "https"):
            if not rest.startswith("//") or not SPLIT_QUERY.split(rest[2:], 1)[0].split("/", 1)[0]:
                return None
            return url
        if name == "mailto" and not image and rest:
            return url
        return None
    if url.startswith("//"):
        return None
    if url.startswith("/"):
        return url
    path = SPLIT_QUERY.split(url, 1)[0]
    if ":" in path.split("/", 1)[0]:
        return None  # a browser could read what comes before the colon as a scheme
    if "%" in SPLIT_QUERY.split(raw, 1)[0]:
        # The board serves the exact path it was asked for and decodes none of it, so a path written
        # with %61 for a is a different file than the one named, and a 404. Write the characters.
        return None
    if path and any(segment in ("", ".", "..") for segment in path.split("/")):
        # The board serves the exact path it was asked for, and it serves no folder, so the address
        # must be the path itself: a . or .. segment, an empty one (//) or a trailing slash is a 404.
        return None
    return url


def _in_pin(url, page):
    """The path under www/ of a relative address, or None for one that is not
    a path inside the pin."""
    if SCHEME.match(url) or url.startswith("/"):
        return None
    path = SPLIT_QUERY.split(url, 1)[0]
    if not path:
        return None
    parts = page.split("/")[:-1]
    for segment in path.split("/"):
        if segment == "..":
            if not parts:
                return None
            parts.pop()
        elif segment != ".":
            parts.append(segment)
    return "/".join(parts)


class _Report:
    """Findings, one of each kind per line, and at most MAX_FINDINGS."""

    def __init__(self):
        self.seen = set()
        self.items = []
        self.more = 0

    def __call__(self, line, kind, message):
        if (line, kind) in self.seen:
            return
        if len(self.items) >= MAX_FINDINGS:
            self.more += 1
            return
        self.seen.add((line, kind))
        self.items.append((line, message))

    def result(self):
        items = sorted(self.items, key=lambda item: item[0])
        if self.more:
            items.append((items[-1][0], f"and more: only the first {MAX_FINDINGS} are listed"))
        return items


# Blocks

class _Block:
    __slots__ = ("kind", "parent", "children", "open", "first", "last", "lines", "level", "text",
                 "ordered", "marker", "start", "tight", "indent", "padding", "fence", "fence_length",
                 "fence_indent", "closed", "scan_from")

    def __init__(self, kind, parent, line):
        self.kind = kind
        self.parent = parent
        self.children = []
        self.open = True
        self.first = self.last = line
        self.lines = []


NOTHING, CONTAINER, LEAF, DONE = range(4)


class _Parser:
    """The block structure of a page, line by line, after the strategy in the
    CommonMark spec's appendix: match the open containers, then look for new
    block starts, then add what is left as text."""

    def __init__(self, report):
        self.report = report
        self.doc = _Block("document", None, 0)
        self.tip = self.doc
        self.abbreviations = {}
        self.references = set()
        self.number = 0

    # Reading along one line. Columns count a tab to the next multiple of 4.

    def _find_nonspace(self):
        text, i, column = self.text, self.offset, self.column
        while i < len(text):
            if text[i] == " ":
                column += 1
            elif text[i] == "\t":
                column += 4 - column % 4
            else:
                break
            i += 1
        self.blank = i >= len(text)
        self.nonspace = i
        self.nonspace_column = column
        self.indent = column - self.column
        self.indented = self.indent >= 4

    def _advance(self, count, columns=False):
        text = self.text
        while count > 0 and self.offset < len(text):
            if text[self.offset] == "\t":
                to_tab = 4 - self.column % 4
                if columns:
                    self.partial = to_tab > count
                    step = min(count, to_tab)
                    self.column += step
                    self.offset += 0 if self.partial else 1
                    count -= step
                else:
                    self.partial = False
                    self.column += to_tab
                    self.offset += 1
                    count -= 1
            else:
                self.partial = False
                self.offset += 1
                self.column += 1
                count -= 1

    def _to_nonspace(self):
        self.offset = self.nonspace
        self.column = self.nonspace_column
        self.partial = False

    def _rest(self):
        if self.partial:
            return " " * (4 - self.column % 4) + self.text[self.offset + 1:]
        return self.text[self.offset:]

    def _peek(self):
        return self.text[self.offset:self.offset + 1]

    # The tree

    def _touch(self, block):
        while block is not None:
            block.last = self.number
            block = block.parent

    def _add(self, kind):
        while not (self.tip.kind in ("document", "quote", "item") and kind != "item"
                   or self.tip.kind == "list" and kind == "item"):
            self._finalize(self.tip)
        block = _Block(kind, self.tip, self.number)
        self.tip.children.append(block)
        self.tip = block
        self._touch(block)
        return block

    def _finalize(self, block):
        block.open = False
        if block.kind == "list":
            items = block.children
            block.tight = not (any(after.first > before.last + 1 for before, after in zip(items, items[1:]))
                               or any(after.first > before.last + 1 for item in items
                                      for before, after in zip(item.children, item.children[1:])))
        elif block.kind == "comment" and not block.closed:
            self.report(block.first, "comment", "an HTML comment is not closed, so the lines after it are left out")
        self.tip = block.parent

    def _close_unmatched(self):
        if not self.all_closed:
            while self.old_tip is not self.last_matched:
                parent = self.old_tip.parent
                self._finalize(self.old_tip)
                self.old_tip = parent
            self.all_closed = True

    def finish(self):
        while self.tip is not None:
            self._finalize(self.tip)

    # One line

    def line(self, text, number):
        self.text, self.number = text, number
        self.offset = self.column = 0
        self.partial = False
        container = self.doc
        self.old_tip = self.tip
        while container.children and container.children[-1].open:
            container = container.children[-1]
            self._find_nonspace()
            result = self._continue(container)
            if result == DONE:
                return
            if result != 0:
                container = container.parent
                break
        self.all_closed = container is self.old_tip
        self.last_matched = container
        leaf = container.kind in ("fence", "comment")
        while not leaf:
            self._find_nonspace()
            started = self._start(container)
            if started == NOTHING:
                self._to_nonspace()
                break
            if started == DONE:
                return
            container = self.tip
            leaf = started == LEAF
        if not self.all_closed and not self.blank and self.tip.kind == "paragraph":
            self._paragraph_line(self.tip, lazy=True)
            return
        self._close_unmatched()
        kind = container.kind
        if kind == "paragraph":
            self._paragraph_line(container, lazy=False)
        elif kind == "fence":
            container.lines.append(self._rest())
            self._touch(container)
        elif kind == "comment":
            self._comment_line(container)
        elif kind not in ("heading", "rule") and not self.blank:
            paragraph = self._add("paragraph")
            self._to_nonspace()
            rest = self._rest()
            if FOOTNOTE_DEFINITION.match(rest):
                self.report(number, "footnote", "a footnote is not supported and shows as text")
            else:
                reference = REFERENCE_DEFINITION.match(rest)
                if reference:
                    self.references.add(" ".join(reference.group(1).split()).lower())
                    self.report(number, "reference", "a reference-style link is not supported and shows as "
                                "text; write [text](address)")
            siblings = paragraph.parent.children
            if DEFINITION.match(rest) and len(siblings) > 1 and siblings[-2].kind == "paragraph":
                # a term, a blank line, then the definition
                self.report(number, "definition list", "a definition list is not supported and shows as text")
            paragraph.lines.append((rest, number))

    def _paragraph_line(self, paragraph, lazy):
        rest = self._rest()
        number = self.number
        if not lazy and UNDERLINE.match(rest):
            self._underlined()
        if DEFINITION.match(rest):
            self.report(number, "definition list", "a definition list is not supported and shows as text")
        if "|" in rest and TABLE_RULE.match(rest):
            self.report(number, "table", "a table is not supported and shows as text")
        paragraph.lines.append((rest, number))
        self._touch(paragraph)

    def _underlined(self):
        self.report(self.number, "underlined", "an underlined heading is not supported: the line under it is a "
                    "rule (---) or text (===); write the heading as ## Heading")

    def _comment_line(self, comment):
        self._touch(comment)
        start = comment.scan_from if comment.scan_from is not None else self.offset
        comment.scan_from = None
        end = self.text.find("-->", start)
        if end < 0:
            return
        if self.text[end + 3:].strip():
            self.report(self.number, "comment after", "text after --> on the same line is left out")
        comment.closed = True
        self._finalize(comment)

    def _continue(self, block):
        """0 if this line continues the block, 1 if not, DONE if it ends it
        and nothing is left of the line."""
        kind = block.kind
        if kind == "quote":
            if not self.indented and self.text[self.nonspace:self.nonspace + 1] == ">":
                self._to_nonspace()
                self._advance(1)
                if self._peek() in (" ", "\t"):
                    self._advance(1, True)
                return 0
            return 1
        if kind == "item":
            if self.blank:
                if not block.children:
                    return 1
                self._to_nonspace()
                return 0
            if self.indent >= block.indent + block.padding:
                self._advance(block.indent + block.padding, True)
                return 0
            return 1
        if kind == "list" or kind == "comment":
            return 0
        if kind == "paragraph":
            return 1 if self.blank else 0
        if kind == "fence":
            if self.indent <= 3 and self.text[self.nonspace:self.nonspace + 1] == block.fence:
                closing = CLOSING_FENCE.match(self.text, self.nonspace)
                if closing and len(closing.group()) >= block.fence_length:
                    self._touch(block)
                    self._finalize(block)
                    return DONE
            skip = block.fence_indent
            while skip > 0 and self._peek() in (" ", "\t"):
                self._advance(1, True)
                skip -= 1
            return 0
        return 1  # a heading or a rule holds one line

    def _depth(self, block, kind):
        count = 0
        while block is not None:
            count += block.kind == kind
            block = block.parent
        return count

    def _start(self, container):
        text, at, number = self.text, self.nonspace, self.number
        if not self.indented:
            char = text[at:at + 1]
            if char == ">":
                if self._depth(container, "quote") >= MAX_QUOTE_DEPTH:
                    self.report(number, "quote depth", f"a blockquote nested more than {MAX_QUOTE_DEPTH} deep is "
                                "not supported; the deeper > shows as text")
                    return NOTHING
                self._to_nonspace()
                self._advance(1)
                if self._peek() in (" ", "\t"):
                    self._advance(1, True)
                self._close_unmatched()
                self._add("quote")
                return CONTAINER
            heading = ATX.match(text, at)
            if heading:
                self._close_unmatched()
                block = self._add("heading")
                block.level = heading.group().count("#")
                content = text[heading.end():].rstrip(" \t")
                without = content.rstrip("#")
                if not without or without[-1] in " \t":
                    content = without  # a closing sequence of #s
                block.text = content.strip(" \t")
                self.offset = len(text)
                return LEAF
            fence = FENCE.match(text, at)
            if fence:
                self._close_unmatched()
                block = self._add("fence")
                block.fence = fence.group()[0]
                block.fence_length = len(fence.group())
                block.fence_indent = self.indent
                self._to_nonspace()
                self._advance(block.fence_length)
                return LEAF
            if text.startswith("<!--", at):
                self._close_unmatched()
                block = self._add("comment")
                block.closed = False
                block.scan_from = at + 2
                return LEAF
            definition = ABBREVIATION.match(text, at) if text.startswith("*[", at) else None
            if definition and definition.group(1).strip() and definition.group(2).strip():
                key, title = definition.group(1).strip(), definition.group(2).rstrip(" \t")
                if len(key) > MAX_ABBREVIATION:
                    self.report(number, "abbreviations", f"an abbreviation longer than {MAX_ABBREVIATION} "
                                "characters is not supported and shows as text")
                else:
                    self._define(key, title)
                    self._close_unmatched()
                    if self.tip.kind == "paragraph":
                        self._finalize(self.tip)
                    self._touch(container)
                    return DONE
            if RULE.match(text, at):
                if container.kind == "paragraph" and DASHES.match(text, at):
                    self._underlined()
                self._close_unmatched()
                self._add("rule")
                self.offset = len(text)
                return LEAF
        if not self.indented or container.kind == "list":
            started = self._list_item(container)
            if started != NOTHING:
                return started
        if self.indented and self.tip.kind != "paragraph" and not self.blank:
            self.report(number, "indented code", "an indented code block is not supported and shows as a "
                        "paragraph; fence it with ``` instead")
        return NOTHING

    def _define(self, key, title):
        if key not in self.abbreviations and len(self.abbreviations) >= MAX_ABBREVIATIONS:
            self.report(self.number, "abbreviations", f"more than {MAX_ABBREVIATIONS} abbreviations: "
                        "this one is left out")
            return
        if len(title) > MAX_ABBREVIATION_TITLE:
            self.report(self.number, "abbreviations", f"an abbreviation's meaning is longer than "
                        f"{MAX_ABBREVIATION_TITLE} characters and is cut there")
            title = title[:MAX_ABBREVIATION_TITLE]
        self.abbreviations[key] = title

    def _list_item(self, container):
        if self.indent >= 4:
            return NOTHING
        text, at = self.text, self.nonspace
        bullet = BULLET.match(text, at)
        if bullet:
            ordered, marker, start, end = False, bullet.group(), None, bullet.end()
        else:
            number = ORDERED.match(text, at)
            if not number or (container.kind == "paragraph" and int(number.group(1)) != 1):
                return NOTHING
            ordered, marker, start, end = True, number.group(2), int(number.group(1)), number.end()
        if text[end:end + 1] not in ("", " ", "\t"):
            return NOTHING
        if container.kind == "paragraph" and not text[end:].strip(" \t"):
            return NOTHING  # an empty item cannot interrupt a paragraph
        tip = container.parent if container.kind in ("list", "paragraph") else container
        joins = (container.kind == "list" and container.ordered == ordered and container.marker == marker)
        if not joins and self._depth(tip, "list") + 1 > MAX_LIST_DEPTH:
            self.report(self.number, "list depth", f"a list nested more than {MAX_LIST_DEPTH} deep is not "
                        "supported; it shows as text in the item above")
            return NOTHING
        indent = self.indent
        self._to_nonspace()
        self._advance(end - at, True)
        spaces_column, spaces_offset = self.column, self.offset
        while True:
            self._advance(1, True)
            if not (self.column - spaces_column < 5 and self._peek() in (" ", "\t")):
                break
        spaces = self.column - spaces_column
        if spaces >= 5 or spaces < 1 or self.offset >= len(text):
            padding = end - at + 1
            self.column, self.offset, self.partial = spaces_column, spaces_offset, False
            if self._peek() in (" ", "\t"):
                self._advance(1, True)
        else:
            padding = end - at + spaces
        self._close_unmatched()
        if not (self.tip.kind == "list" and self.tip.ordered == ordered and self.tip.marker == marker):
            listing = self._add("list")
            listing.ordered, listing.marker, listing.start = ordered, marker, start
        item = self._add("item")
        item.indent, item.padding = indent, padding
        return CONTAINER


# Inline content

class _Delimiter:
    __slots__ = ("char", "length", "remaining", "can_open", "can_close", "previous", "next", "opens", "closes")

    def __init__(self, char, length, can_open, can_close, previous):
        self.char = char
        self.length = self.remaining = length
        self.can_open, self.can_close = can_open, can_close
        self.previous = previous
        self.next = None
        self.opens = self.closes = None  # the tags it opens and closes, once it is matched


class _Bracket:
    __slots__ = ("image", "index", "position", "previous", "delimiter", "epoch")

    def __init__(self, image, index, position, previous, delimiter, epoch):
        self.image, self.index, self.position = image, index, position
        self.previous, self.delimiter, self.epoch = previous, delimiter, epoch


def _whitespace(char):
    return char in " \t\n\f\r" or unicodedata.category(char) == "Zs"


def _punctuation(char):
    return char in PUNCTUATION or unicodedata.category(char)[0] in "PS"


def _unescape(text):
    return re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)


class _Inline:
    """One paragraph's or heading's text, read into a flat list of nodes:
    strings of text, code spans, breaks, emphasis delimiters (which carry the
    tags they open and close), and the opening and closing of links and
    images. Emphasis is matched as the CommonMark spec's appendix describes."""

    def __init__(self, page, text, starts, numbers):
        self.page = page
        self.s = text
        self.starts = starts
        self.numbers = numbers
        self.nodes = []
        self.pending = []
        self.delimiters = None
        self.brackets = None
        self.epoch = 0
        self.matches = 0
        self.budget = WORK_PER_CHARACTER * len(text) + 1000
        self.tangled = False
        self._runs = None
        self._comment_ends = None

    def line(self, position):
        return self.numbers[bisect_right(self.starts, position) - 1]

    def _spend(self, steps):
        self.budget -= steps
        if self.budget < 0 and not self.tangled:
            self.tangled = True
            self.page.report(self.line(0), "tangled", "this paragraph is too tangled to read in full: some of its "
                             "links or emphasis show as written")
        return not self.tangled

    def _text(self, text):
        self.pending.append(text)

    def _flush(self):
        if self.pending:
            self.nodes.append("".join(self.pending))
            self.pending = []

    def _node(self, node):
        self._flush()
        self.nodes.append(node)

    def parse(self):
        s, n = self.s, len(self.s)
        i = 0
        while i < n:
            ordinary = ORDINARY.match(s, i)
            if ordinary:
                self._text(ordinary.group())
                i = ordinary.end()
                continue
            char = s[i]
            if char == "\n":
                i = self._newline(i)
            elif char == "\\":
                following = s[i + 1:i + 2]
                if following == "\n":
                    self._node(("br",))
                    i += 2
                    while i < n and s[i] in " \t":
                        i += 1
                elif following and following in PUNCTUATION:
                    self._text(following)
                    i += 2
                else:
                    self._text("\\")
                    i += 1
            elif char == "`":
                i = self._code(i)
            elif char in "*_":
                i = self._delimiter_run(i)
            elif char == "!":
                if s.startswith("[", i + 1):
                    self._open_bracket(i, True)
                    i += 2
                else:
                    self._text("!")
                    i += 1
            elif char == "[":
                if FOOTNOTE.match(s, i):
                    self.page.report(self.line(i), "footnote", "a footnote is not supported and shows as text")
                self._open_bracket(i, False)
                i += 1
            elif char == "]":
                i = self._close_bracket(i)
            elif char == "<":
                i = self._angle(i)
            elif char == "&":
                reference = CHARACTER_REFERENCE.match(s, i)
                if reference and (reference.group(1) is None or reference.group(1) + ";" in html.entities.html5):
                    self.page.report(self.line(i), "character reference", "a character reference such as "
                                     f"{_quote(reference.group())} is not decoded and shows as written; "
                                     "write the character itself")
                self._text("&")
                i += 1
            else:  # "{"
                if ATTRIBUTE_LIST.match(s, i):
                    self.page.report(self.line(i), "attribute list", "an attribute list is not supported and "
                                     "shows as text")
                self._text("{")
                i += 1
        self._flush()
        self._emphasis(None)
        return self.nodes

    def _newline(self, i):
        pending, spaces = self.pending, 0
        while pending:
            piece = pending[-1]
            kept = piece.rstrip(" ")
            spaces += len(piece) - len(kept)
            if kept:
                pending[-1] = kept
                break
            pending.pop()
        if spaces >= 2:
            self._node(("br",))
        else:
            self._text("\n")
        i += 1
        while i < len(self.s) and self.s[i] in " \t":
            i += 1
        return i

    def _code(self, i):
        s = self.s
        end = i
        while end < len(s) and s[end] == "`":
            end += 1
        length = end - i
        if self._runs is None:
            self._runs = {}
            for run in BACKTICKS.finditer(s):
                self._runs.setdefault(len(run.group()), []).append(run.start())
        starts = self._runs.get(length, ())
        found = bisect_left(starts, end)
        if found == len(starts):
            self._text("`" * length)
            return end
        closing = starts[found]
        content = s[end:closing].replace("\n", " ")
        if len(content) > 2 and content[0] == " " and content[-1] == " " and content.strip(" "):
            content = content[1:-1]
        elif len(content) == 2 and content == "  ":
            pass
        self._node(("code", content))
        return closing + length

    def _delimiter_run(self, i):
        s = self.s
        char = s[i]
        end = i
        while end < len(s) and s[end] == char:
            end += 1
        before = s[i - 1] if i > 0 else "\n"
        after = s[end] if end < len(s) else "\n"
        before_space, after_space = _whitespace(before), _whitespace(after)
        before_mark, after_mark = _punctuation(before), _punctuation(after)
        left = not after_space and (not after_mark or before_space or before_mark)
        right = not before_space and (not before_mark or after_space or after_mark)
        if char == "_":
            can_open = left and (not right or before_mark)
            can_close = right and (not left or after_mark)
        else:
            can_open, can_close = left, right
        if not (can_open or can_close):
            self._text(char * (end - i))
            return end
        delimiter = _Delimiter(char, end - i, can_open, can_close, self.delimiters)
        if self.delimiters is not None:
            self.delimiters.next = delimiter
        self.delimiters = delimiter
        self._node(delimiter)
        return end

    def _remove(self, delimiter):
        if delimiter.previous is not None:
            delimiter.previous.next = delimiter.next
        if delimiter.next is None:
            self.delimiters = delimiter.previous
        else:
            delimiter.next.previous = delimiter.previous

    def _emphasis(self, bottom):
        if self.delimiters is bottom:
            return
        floors = {}
        closer = self.delimiters  # back to the first delimiter after bottom; each is visited once
        while closer.previous is not bottom:
            closer = closer.previous
        while closer is not None and not self.tangled:
            if not closer.can_close:
                closer = closer.next
                continue
            key = (closer.char, closer.can_open, closer.length % 3)
            floor = floors.get(key, bottom)
            opener = closer.previous
            found = False
            while opener is not None and opener is not bottom and opener is not floor and self._spend(1):
                odd = ((closer.can_open or opener.can_close) and closer.length % 3 != 0
                       and (opener.length + closer.length) % 3 == 0)
                if opener.char == closer.char and opener.can_open and not odd:
                    found = True
                    break
                opener = opener.previous
            if self.tangled:
                break
            if found:
                use = 2 if closer.remaining >= 2 and opener.remaining >= 2 else 1
                opener.remaining -= use
                closer.remaining -= use
                self.matches += 1
                tag = "strong" if use == 2 else "em"
                if opener.opens is None:
                    opener.opens = []
                if closer.closes is None:
                    closer.closes = []
                opener.opens.append((tag, self.matches, use))
                closer.closes.append((tag, self.matches, use))
                opener.next, closer.previous = closer, opener  # what was between stays text
                if opener.remaining == 0:
                    self._remove(opener)
                if closer.remaining == 0:
                    following = closer.next
                    self._remove(closer)
                    closer = following
            else:
                floors[key] = closer.previous
                following = closer.next
                if not closer.can_open:
                    self._remove(closer)
                closer = following
        while self.delimiters is not None and self.delimiters is not bottom:
            self._remove(self.delimiters)

    def _open_bracket(self, i, image):
        self._node("![" if image else "[")
        self.brackets = _Bracket(image, len(self.nodes) - 1, i, self.brackets, self.delimiters, self.epoch)

    def _close_bracket(self, i):
        self._flush()
        opener = self.brackets
        if opener is None:
            self._text("]")
            return i + 1
        self.brackets = opener.previous
        if not opener.image and opener.epoch != self.epoch:
            self._text("]")  # no link inside a link
            return i + 1
        tail = self._link_tail(i + 1) if self.s.startswith("(", i + 1) and not self.tangled else None
        if tail is None:
            start = opener.position + (2 if opener.image else 1)
            if self.s.startswith("[", i + 1) or (self.page.references and i - start <= 999 and self._spend(i - start)
                                                 and " ".join(self.s[start:i].split()).lower()
                                                 in self.page.references):
                self.page.report(self.line(i), "reference", "a reference-style link is not supported and shows "
                                 "as text; write [text](address)")
            self._text("]")
            return i + 1
        destination, title, end = tail
        href = address(destination, image=opener.image, page=self.page.name)
        if href is None and not self._spend(end - opener.position):
            self._text("]")
            return i + 1
        if href is None:
            kind = "an image address" if opener.image else "an address"
            allowed = ("an image may come from this pin, this site, or an http: or https: address"
                       if opener.image else "a link may go to http:, https: or mailto:, or to a page of this "
                       "pin or this site")
            self.page.report(self.line(i), "address", f"{kind} that is not allowed shows as text: "
                             f"{_quote(destination)}; {allowed}")
            while self.delimiters is not opener.delimiter:
                self._remove(self.delimiters)
            del self.nodes[opener.index:]
            self._text(self.s[opener.position:end])
            return end
        self._emphasis(opener.delimiter)
        if opener.image:
            if SCHEME.match(href):
                self.page.report(self.line(i), "another site", "an image from another site does not load on the "
                                 "board, whose pages load only from the board: put the file in the pin")
            else:
                inside = _in_pin(href, self.page.name)
                if inside is not None:
                    self.page.images.append((self.line(i), inside))
        self.nodes[opener.index] = ("img" if opener.image else "a", href, title)
        self.nodes.append(("/img",) if opener.image else ("/a",))
        if not opener.image:
            self.epoch += 1  # every [ before this one can no longer open a link
        return end

    def _spaces(self, j):
        """Past spaces and tabs, with at most one line ending among them."""
        s, start = self.s, j
        while j < len(s) and s[j] in " \t":
            j += 1
        if j < len(s) and s[j] == "\n":
            j += 1
            while j < len(s) and s[j] in " \t":
                j += 1
        self._spend(j - start)
        return j

    def _link_tail(self, i):
        """(destination, title, end) for an inline link's (address "title")
        starting at s[i] == "(", or None."""
        s, n = self.s, len(self.s)
        j = self._spaces(i + 1)
        start = j
        if j < n and s[j] == "<":
            j += 1
            while j < n and s[j] not in ">\n<":
                j += 2 if s[j] == "\\" and j + 1 < n and s[j + 1] in PUNCTUATION else 1
            if not self._spend(j - start) or j >= n or s[j] != ">":
                return None
            destination = _unescape(s[start + 1:j])
            j += 1
        else:
            depth = 0
            while j < n:
                char = s[j]
                if char == "\\" and j + 1 < n and s[j + 1] in PUNCTUATION:
                    j += 2
                    continue
                if char == "(":
                    depth += 1
                    if depth > MAX_LINK_PARENS:
                        break
                elif char == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif char <= " " or char == "\x7f":
                    break
                j += 1
            if not self._spend(j - start) or depth != 0 or (j == start and (j >= n or s[j] != ")")):
                return None
            destination = _unescape(s[start:j])
        before = j
        j = self._spaces(j)
        title = None
        if j > before and j < n and s[j] in "\"'(":
            closing = ")" if s[j] == "(" else s[j]
            k = j + 1
            while k < n and s[k] != closing:
                if closing == ")" and s[k] == "(":
                    break
                k += 2 if s[k] == "\\" and k + 1 < n and s[k + 1] in PUNCTUATION else 1
            if not self._spend(k - j) or k >= n or s[k] != closing:
                return None
            title = _unescape(s[j + 1:k])
            j = self._spaces(k + 1)
        if j < n and s[j] == ")":
            return destination, title, j + 1
        return None

    def _comment_end(self, i):
        if self._comment_ends is None:
            self._comment_ends = [found.start() for found in COMMENT_END.finditer(self.s)]
        found = bisect_left(self._comment_ends, i)
        return self._comment_ends[found] if found < len(self._comment_ends) else None

    def _angle(self, i):
        s = self.s
        if s.startswith("<!--", i):
            end = self._comment_end(i + 2)
            if end is not None:
                return end + 3
            self.page.report(self.line(i), "comment", "an HTML comment is not closed and shows as text")
            self._text("<")
            return i + 1
        link = AUTOLINK.match(s, i)
        if link:
            self.page.report(self.line(i), "autolink", "an autolink is not supported and shows as text; "
                             "write [text](address)")
            self._text(link.group())
            return link.end()
        tag = TAG_START.match(s, i)
        if tag:
            whole = WHOLE_TAG.match(s, i, min(len(s), i + MAX_TAG))
            shown = (whole or tag).group()
            self.page.report(self.line(i), "raw HTML", f"raw HTML is not supported and shows as text: {_quote(shown)}")
            self._text(shown)
            return i + len(shown)
        if OTHER_MARKUP.match(s, i):
            self.page.report(self.line(i), "raw HTML", "raw HTML is not supported and shows as text: "
                             f"{_quote(s[i:i + 12])}")
        self._text("<")
        return i + 1


# Writing the page

class _Out:
    """The page as it is written, which stops as soon as it is too large."""

    def __init__(self):
        self.parts = []
        self.size = 0

    def add(self, text):
        self.size += len(text)
        if self.size > MAX_OUTPUT_BYTES:
            raise Unrenderable(f"rendered, it would be larger than {MAX_OUTPUT_BYTES // (1024 * 1024)} MiB")
        self.parts.append(text)

    def cr(self):
        if self.parts and not self.parts[-1].endswith("\n"):
            self.add("\n")


class _Page:
    def __init__(self, name, report, references, abbreviations):
        self.name = name
        self.report = report
        self.references = references
        self.images = []
        self.counts = {"headings": 0, "paragraphs": 0, "links": 0, "images": 0, "lists": 0, "blockquotes": 0,
                       "code blocks": 0, "rules": 0, "abbreviations": len(abbreviations)}
        self.titles = abbreviations
        self.abbreviated = None
        if abbreviations:
            self.abbreviated = re.compile(r"(?<!\w)" + _trie(abbreviations) + r"(?!\w)")
        self.out = _Out()

    def block(self, block, tight=False):
        out, kind = self.out, block.kind
        if kind == "document":
            for child in block.children:
                self.block(child)
        elif kind == "paragraph":
            text = "\n".join(line for line, _ in block.lines).rstrip()
            if not tight:
                self.counts["paragraphs"] += 1
                out.cr()
                out.add("<p>")
            self.inline(text, block.lines)
            if not tight:
                out.add("</p>")
                out.cr()
        elif kind == "heading":
            self.counts["headings"] += 1
            out.cr()
            out.add(f"<h{block.level}>")
            self.inline(block.text, [(block.text, block.first)])
            out.add(f"</h{block.level}>")
            out.cr()
        elif kind == "rule":
            self.counts["rules"] += 1
            out.cr()
            out.add("<hr>")
            out.cr()
        elif kind == "fence":
            self.counts["code blocks"] += 1
            code = "".join(line + "\n" for line in block.lines[1:])  # the first is the info string, dropped
            out.cr()
            out.add("<pre><code>" + escape(code) + "</code></pre>")
            out.cr()
        elif kind == "quote":
            self.counts["blockquotes"] += 1
            out.cr()
            out.add("<blockquote>")
            out.cr()
            for child in block.children:
                self.block(child)
            out.cr()
            out.add("</blockquote>")
            out.cr()
        elif kind == "list":
            self.counts["lists"] += 1
            name = "ol" if block.ordered else "ul"
            out.cr()
            out.add(f'<ol start="{block.start}">' if block.ordered and block.start != 1 else f"<{name}>")
            out.cr()
            for item in block.children:
                out.add("<li>")
                for child in item.children:
                    self.block(child, tight=block.tight)
                out.add("</li>")
                out.cr()
            out.add(f"</{name}>")
            out.cr()
        # a comment renders as nothing

    def inline(self, text, lines):
        starts, numbers, offset = [], [], 0
        for line, number in lines:
            starts.append(offset)
            numbers.append(number)
            offset += len(line) + 1
        reader = _Inline(self, text, starts, numbers)
        nodes = reader.parse()
        out = self.out
        open_tags, flattened, run = [], set(), []
        alt, alt_depth, image = None, 0, None
        deep = False
        for node in nodes + [None]:
            if alt is not None:
                if isinstance(node, str):
                    alt.append(node)
                elif isinstance(node, _Delimiter):
                    alt.append(node.char * node.remaining)
                elif node[0] == "code":
                    alt.append(node[1])
                elif node[0] == "br":
                    alt.append(" ")
                elif node[0] == "img":
                    alt_depth += 1
                elif node[0] == "/img":
                    alt_depth -= 1
                    if alt_depth == 0:
                        self.counts["images"] += 1
                        title = f' title="{_attribute(image[2])}"' if image[2] is not None else ""
                        out.add(f'<img src="{_attribute(image[1])}" alt="{_attribute("".join(alt))}"{title}>')
                        alt = None
                continue
            if isinstance(node, str):
                run.append(node)
                continue
            if run:
                self.text("".join(run))
                run = []
            if node is None:
                break
            if isinstance(node, _Delimiter):
                for tag, ident, use in node.closes or ():
                    if ident in flattened:
                        out.add(node.char * use)
                    else:
                        out.add(f"</{tag}>")
                        open_tags.pop()
                out.add(node.char * node.remaining)
                for tag, ident, use in reversed(node.opens or ()):
                    if len(open_tags) >= MAX_EMPHASIS_DEPTH:
                        flattened.add(ident)
                        out.add(node.char * use)
                        deep = True
                    else:
                        out.add(f"<{tag}>")
                        open_tags.append(ident)
            elif node[0] == "code":
                out.add("<code>" + escape(node[1]) + "</code>")
            elif node[0] == "br":
                out.add("<br>\n")
            elif node[0] == "a":
                self.counts["links"] += 1
                title = f' title="{_attribute(node[2])}"' if node[2] is not None else ""
                out.add(f'<a href="{_attribute(node[1])}"{title}>')
            elif node[0] == "/a":
                out.add("</a>")
            elif node[0] == "img":
                alt, alt_depth, image = [], 1, node
        if deep:
            self.report(numbers[0], "emphasis depth", f"emphasis nested more than {MAX_EMPHASIS_DEPTH} deep "
                        "shows its asterisks")

    def text(self, text):
        out = self.out
        if self.abbreviated is None:
            out.add(escape(text))
            return
        last = 0
        for found in self.abbreviated.finditer(text):
            out.add(escape(text[last:found.start()]))
            word = found.group()
            out.add(f'<abbr title="{_attribute(self.titles[word])}">{escape(word)}</abbr>')
            last = found.end()
        out.add(escape(text[last:]))


def _trie(words):
    """A pattern matching any of words, longest first, built as a trie: at
    each character at most one branch can go on, so a match attempt costs at
    most the length of the longest word."""
    root = {}
    for word in words:
        node = root
        for char in word:
            node = node.setdefault(char, {})
        node[""] = {}

    def pattern(node):
        branches = [re.escape(char) + pattern(child) for char, child in node.items() if char]
        if not branches:
            return ""
        body = "(?:" + "|".join(branches) + ")" if len(branches) > 1 or "" in node else branches[0]
        return body + "?" if "" in node else body

    return pattern(root)


def _typed(text):
    """The value of an unquoted field or item: true and false, in lowercase,
    are booleans; a number in the JSON grammar without an exponent, of at most
    MAX_DIGITS significant digits, is an int or a float; anything else, text
    that only looks like one included, is the string as written. null, yes, no,
    on, off and dates are text. A quoted value never comes here."""
    if text == "true":
        return True
    if text == "false":
        return False
    if NUMBER.match(text) and len(text.lstrip("-").replace(".", "").lstrip("0")) <= MAX_DIGITS:
        return float(text) if "." in text else int(text)
    return text


class _Open:
    """A key with nothing after its colon, whose items are the indented
    "- item" lines that follow it."""

    __slots__ = ("key", "line", "items", "indent", "seen", "bad", "full")

    def __init__(self, key, line):
        self.key = key
        self.line = line
        self.items = []
        self.indent = None  # the indentation of the first item: all must match it
        self.seen = False  # whether any indented line has followed the key
        self.bad = False
        self.full = False  # the "at most 32 items" message has been given


def _list_item(raw, quoted):
    """One item of a list, cut from its line: (item, None), or (None, why not).
    A quoted item is the text inside its quotes, any other the text between
    its separators; either way it loses surrounding whitespace."""
    text = raw.strip()
    if not text:
        return None, "an empty item: write something between the commas, or leave the item out"
    if not quoted:
        if text[0] == "[" or text == "-" or text.startswith("- "):
            return None, ("an item that starts with [ or - is a nested list, which a field does not hold: "
                          "quote the item to write it as text")
        if text[0] == "{" or text.endswith(":") or ": " in text:
            return None, ("an item that looks like a mapping (key: value) is not held: "
                          "quote the item to write it as text")
    if FIELD_CONTROL.search(text):
        return None, "an item holds a control character: an item is one line of plain text"
    if len(text) > MAX_ITEM:
        return None, f"an item is longer than {MAX_ITEM} characters"
    return (text if quoted else _typed(text)), None


def _flow(text):
    """The items of an inline list, text being the value from its [ on:
    (items, None), or (None, why not). One pass over the line."""
    items, at, end = [], 1, len(text)
    while True:
        while at < end and text[at] in " \t":
            at += 1
        if at == end:
            return None, "the list starts with [ and is never closed: end it with ] on the same line"
        mark = text[at]
        if mark == "]":
            if items:
                return None, "an empty item after the last comma"
            return None, "the list is empty: a list has at least one item"
        if mark == ",":
            return None, "an empty item: a comma with nothing before it"
        if mark in "\"'":
            stop = text.find(mark, at + 1)
            if stop < 0:
                return None, f"a quote ({mark}) is opened and never closed: an item in quotes ends at the next {mark}"
            raw, quoted, at = text[at + 1:stop], True, stop + 1
        else:
            found = FLOW_STOP.search(text, at)
            if found is None:
                return None, "the list starts with [ and is never closed: end it with ] on the same line"
            if found.group() == "[":
                if found.start() == at:
                    return None, "a list inside a list is nested, which a field does not hold: quote the item to write it as text"
                return None, "an item holding [ must be quoted"
            raw, quoted, at = text[at:found.start()], False, found.start()
        item, why = _list_item(raw, quoted)
        if why:
            return None, why
        items.append(item)
        if len(items) > MAX_LIST_ITEMS:
            return None, f"a list has at most {MAX_LIST_ITEMS} items"
        while at < end and text[at] in " \t":
            at += 1
        if at == end:
            return None, "the list starts with [ and is never closed: end it with ] on the same line"
        mark = text[at]
        at += 1
        if mark == ",":
            continue
        if mark == "]":
            if text[at:].strip():
                return None, "after the closing ] nothing may follow: a list is the whole value"
            return items, None
        return None, "after the closing quote of an item only , or ] may come"


def _block_item(text):
    """The item of a "- item" line, text being what follows the "- ", trimmed:
    (item, None), or (None, why not)."""
    if text[:1] in ("\"", "'") and text:
        stop = text.find(text[0], 1)
        if stop < 0:
            return None, f"a quote ({text[0]}) is opened and never closed: an item in quotes ends at the next {text[0]}"
        if stop != len(text) - 1:
            return None, "after the closing quote of an item nothing may come: an item in quotes ends at the next quote of its kind"
        return _list_item(text[1:stop], True)
    return _list_item(text, False)


def _list_line(open_list, text, number, problems):
    """One indented line under a key with nothing after its colon."""
    open_list.seen = True

    def refuse(message):
        open_list.bad = True
        problems.append((number, message))

    if open_list.full:
        return
    lead = text[:len(text) - len(text.lstrip(" \t"))]
    if "\t" in lead:
        return refuse("an item is indented with spaces, not a tab")
    indent = len(lead)
    if indent < 2:
        return refuse("a list item is indented two or more spaces under its key")
    body = text[indent:]
    if body != "-" and not body.startswith("- "):
        return refuse("a list item starts with - and a space, and an item is one line: "
                      "a line under a key with nothing after its colon is an item")
    if open_list.indent is None:
        open_list.indent = indent
    elif indent != open_list.indent:
        return refuse("an item indented differently from the first is a nested list, which a field does not hold: "
                      "write every item at the same indentation")
    if len(open_list.items) >= MAX_LIST_ITEMS:
        open_list.full = True
        return refuse(f"a list has at most {MAX_LIST_ITEMS} items")
    item, why = _block_item(body[1:].strip())
    if why:
        return refuse(why)
    open_list.items.append(item)


def _end_list(open_list, fields, problems):
    if not open_list.seen:
        problems.append((open_list.line, f"the value of {open_list.key} is empty: write text after the colon, "
                         "a list in brackets, [a, b], or the items below it, each a line of two or more spaces, "
                         "- and the item"))
    elif not open_list.bad:
        fields.append((open_list.key, tuple(open_list.items)))


def _field(text, fields):
    """One line inside a frontmatter block: (key, value) if it is a field,
    (key, None) if it is a key with nothing after its colon, whose items are
    the lines below it, else a message saying why not. fields is what has been
    read so far, as {key: line}."""
    body = text.lstrip(" \t")
    if body == "-" or body.startswith("- "):
        return ("a list item belongs under a key with nothing after its colon, indented two or more spaces: "
                "this line is under no such key")
    key, colon, rest = text.partition(":")
    if not colon:
        return "this line is not key: value"
    if not FIELD_KEY.match(key):
        return (f"the key {_quote(key)} is not allowed: a key is lowercase letters, digits, - and _, "
                "starting with a letter, at most 32 characters, and the colon comes right after it")
    if key in MANIFEST_KEYS:
        return (f"{key} belongs in app.json, as {key}, and not in the page's frontmatter: "
                "frontmatter holds other facts")
    if key in fields:
        return f"the key {key} is written twice (first on line {fields[key]})"
    value = rest.strip()
    if not value:
        return key, None
    quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
    if quoted:
        value = value[1:-1].strip()
    elif value[0] == "[":
        items, why = _flow(value)
        return f"the list {key}: {why}" if why else (key, tuple(items))
    elif value[0] == "{":
        return f"the value of {key} starts with {{, a mapping: a field is one line of plain text or a list"
    if not value:
        return f"the value of {key} is empty"
    if FIELD_CONTROL.search(value):
        return f"the value of {key} holds a control character: a field is one line of plain text"
    if len(value) > MAX_FIELD_VALUE:
        return f"the value of {key} is longer than {MAX_FIELD_VALUE} characters"
    return key, (value if quoted else _typed(value))


def _frontmatter(lines):
    """Read a frontmatter block at the top of a page: (fields, end, problems).

    A page has one when its first line is ---. Each line after it is blank,
    key: value, or an item of a block list, up to the next line that is ---.
    fields is the (key, value) pairs in the order written, a list's value a
    tuple, and end the number of the closing line; both are empty, and end 0,
    when there is no block or the block has any problem (render then refuses
    the page). problems is (line, message) for each
    line that is not accepted, or, for a block never closed, the one message
    saying so. One pass: every line is looked at once."""
    if not lines or lines[0].rstrip(" \t") != "---":
        return [], 0, []
    # The size comes first, before any field is read or any problem kept. The block is the lines
    # from the opening --- through the closing ---, a line break between lines counting one byte.
    # A line of n characters is at least n bytes, so a long one need not be encoded to be over.
    size = len(lines[0].encode("utf-8"))
    for text in lines[1:]:
        size += 1 + (len(text) if size + 1 + len(text) > MAX_FRONTMATTER_BYTES else len(text.encode("utf-8")))
        if size > MAX_FRONTMATTER_BYTES:
            return [], 0, [(1, f"the frontmatter block that starts here is longer than {MAX_FRONTMATTER_BYTES} "
                               "bytes, from the opening --- to the closing ---, or is never closed: shorten it, "
                               "and end it with a line holding only ---")]
        if text.rstrip(" \t") == "---":
            break
    fields, lines_of, problems = [], {}, []
    too_many = False
    pending = None  # the key with nothing after its colon whose items are being read
    for index in range(1, len(lines)):
        text = lines[index]
        number = index + 1
        if not text.strip():
            continue
        closing = text.rstrip(" \t") == "---"
        if pending is not None and not closing and text[0] in " \t":
            _list_line(pending, text, number, problems)
            continue
        if pending is not None:
            _end_list(pending, fields, problems)
            pending = None
        if closing:
            return ([], 0, problems) if problems else (fields, number, [])
        read = _field(text, lines_of)
        if isinstance(read, str):
            problems.append((number, read))
        elif len(fields) >= MAX_FIELDS:
            if not too_many:
                problems.append((number, f"a page has at most {MAX_FIELDS} fields"))
                too_many = True
        else:
            lines_of[read[0]] = number
            if read[1] is None:
                pending = _Open(read[0], number)
            else:
                fields.append(read)
    # Never closed: every line below would be inside it, so the one thing to say is that.
    return [], 0, [(1, "the frontmatter block that starts here is never closed: end it with a line holding "
                       "only ---")]


def render(source, page="index.md"):
    """Render a markdown page's bytes. page is its path under www/. Raises
    Unrenderable for a page that is too large or not UTF-8, and BadFrontmatter
    for one that opens a frontmatter block that is not what the board reads."""
    if len(source) > MAX_SOURCE_BYTES:
        raise Unrenderable(f"it is larger than {MAX_SOURCE_BYTES // 1024} KiB")
    try:
        text = source.decode("utf-8")
    except UnicodeDecodeError:
        raise Unrenderable("it is not UTF-8 text") from None
    if text.startswith(BYTE_ORDER_MARK):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    report = _Report()
    fields, end, problems = _frontmatter(lines)
    if problems:
        raise BadFrontmatter(problems, len(problems))
    for index in range(end):
        lines[index] = ""  # the block is not part of the page; the lines stay so the numbers are the file's
    for index, line in enumerate(lines):
        control = CONTROL.search(line)
        if control:
            report(index + 1, "control", f"a control character (U+{ord(control.group()):04X}) shows as the "
                   "replacement character")
            lines[index] = CONTROL.sub(REPLACEMENT, line)
    parser = _Parser(report)
    for index, line in enumerate(lines):
        parser.line(line, index + 1)
    parser.finish()
    writer = _Page(page, report, parser.references, parser.abbreviations)
    writer.block(parser.doc)
    body = "".join(writer.out.parts)
    if len(body.encode("utf-8")) > MAX_OUTPUT_BYTES:
        raise Unrenderable(f"rendered, it would be larger than {MAX_OUTPUT_BYTES // (1024 * 1024)} MiB")
    return Rendered(body, report.result(), writer.counts, writer.images, tuple(fields))
