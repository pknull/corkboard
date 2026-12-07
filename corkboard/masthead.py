"""Host navigation for Markdown and for HTML pins that ask for it."""

import html
from html.parser import HTMLParser
from urllib.parse import urlencode


MARKER = b"<!-- corkboard:header -->"
BOARD_LINK = '<a href="/" class="cb-pin-board">Corkboard</a>'
LINK_AFTER = BOARD_LINK + "\n"
ACCOUNT_AFTER = '<div class="cb-pin-account">'

SANDBOX_STYLE = """<style>
.cb-sandbox-masthead {
  display: flex;
  flex: 0 0 100%;
  width: 100%;
  justify-content: space-between;
  align-items: baseline;
  gap: .75rem;
  margin: 0 0 .5rem;
  font: 500 .8125rem var(--cb-font-mono, monospace);
}
.cb-sandbox-masthead a { color: inherit; }
.cb-sandbox-masthead .cb-pin-board { letter-spacing: .07em; text-transform: uppercase; }
</style>
"""


def render(title, description, published, back="", account=""):
    summary = f'\n<p class="cb-pin-summary">{html.escape(description, quote=False)}</p>' if description else ""
    date = (f'\n<p class="cb-muted"><time datetime="{html.escape(published)}">'
            f'{html.escape(published, quote=False)}</time></p>'
            if published else "")
    return ('<header class="cb-pin-masthead">\n<div class="cb-pin-heading">\n'
            f'{LINK_AFTER}{back}<h1>{html.escape(title, quote=False)}</h1>{summary}{date}\n'
            f'</div>\n{ACCOUNT_AFTER}{account}</div>\n</header>')


def sandboxed(next_path, named_accounts):
    """Use only static links in an opaque-origin page; keep account data on the host."""
    signout = ""
    if named_accounts:
        target = urlencode({"next": next_path})
        signout = f'<a href="/_host/signout?{target}">Sign out</a>'
    return (SANDBOX_STYLE + '<nav class="cb-sandbox-masthead" aria-label="Corkboard">'
            + BOARD_LINK + signout + '</nav>')


class _SlotFound(Exception):
    pass


class _Slot(HTMLParser):
    # HTMLParser normally treats only script and style as raw text. A comment-like string
    # in the other raw-text elements is also not a place to inject a header.
    CDATA_CONTENT_ELEMENTS = ("script", "style", "title", "textarea", "xmp", "iframe", "noembed",
                              "noframes", "noscript", "plaintext")
    INERT = {"template", "svg", "math", "select"}

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.body = False
        self.inert = []

    def handle_starttag(self, tag, attrs):
        if tag in self.INERT:
            self.inert.append(tag)
        elif tag == "body" and not self.inert:
            self.body = True

    def handle_endtag(self, tag):
        if self.inert:
            if tag == self.inert[-1]:
                self.inert.pop()
        elif tag == "body":
            self.body = False

    def handle_comment(self, data):
        if self.body and not self.inert and data == " corkboard:header ":
            row, column = self.getpos()
            offset = sum(len(line) + 1 for line in self.source.split(b"\n", row - 1)[:-1]) + column
            if self.source.startswith(MARKER, offset):
                raise _SlotFound(offset)


def slot(source):
    """Byte offset of the first exact include comment in a document's body, if any."""
    if MARKER not in source:
        return None
    parser = _Slot(source)
    # HTML syntax here is ASCII. Keep a one-to-one byte mapping, including in legacy HTML,
    # so finding a comment never changes the surrounding document's encoding or newlines.
    try:
        parser.feed(source.decode("latin-1"))
    except _SlotFound as found:
        return found.args[0]
    except AssertionError:
        return None  # A malformed declaration may stop HTMLParser.
    return None
