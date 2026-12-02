"""The board's markdown renderer.

The tables below were written before the renderer: each row is an input and
the exact body it must render to. HOSTILE and ADDRESSES hold the inputs a
public server must survive; BOUNDS the ones that test time and size.
"""

import re
import time
import unittest
from html.parser import HTMLParser

from corkboard import markdown
from corkboard.markdown import Unrenderable, address, document, render

# name, markdown, the body it renders to
CASES = [
    # Paragraphs, breaks and escapes
    ("paragraph", "Hello world", "<p>Hello world</p>\n"),
    ("two paragraphs", "a\n\nb", "<p>a</p>\n<p>b</p>\n"),
    ("soft break", "a\nb", "<p>a\nb</p>\n"),
    ("leading spaces of a line are dropped", "a\n   b", "<p>a\nb</p>\n"),
    ("hard break by two spaces", "a  \nb", "<p>a<br>\nb</p>\n"),
    ("hard break by a backslash", "a\\\nb", "<p>a<br>\nb</p>\n"),
    ("one trailing space is a soft break", "a \nb", "<p>a\nb</p>\n"),
    ("no break at the end of a paragraph", "a  ", "<p>a</p>\n"),
    ("a backslash at the end stays", "a\\", "<p>a\\</p>\n"),
    ("backslash escapes", "\\*not\\* \\[x\\] \\\\ \\a \\#", "<p>*not* [x] \\ \\a #</p>\n"),
    ("text is escaped", "a < b & c > d \"q\" 'r'", "<p>a &lt; b &amp; c &gt; d \"q\" 'r'</p>\n"),
    ("CRLF and a byte order mark", "\ufeffa\r\nb\r\n\r\nc", "<p>a\nb</p>\n<p>c</p>\n"),
    ("blank input", "\n\n  \n", ""),
    # Headings
    ("ATX headings", "# a\n## b\n### c\n#### d\n##### e\n###### f",
     "<h1>a</h1>\n<h2>b</h2>\n<h3>c</h3>\n<h4>d</h4>\n<h5>e</h5>\n<h6>f</h6>\n"),
    ("seven hashes are text", "####### g", "<p>####### g</p>\n"),
    ("closing hashes are dropped", "## b ##", "<h2>b</h2>\n"),
    ("a hash needs a space", "#x", "<p>#x</p>\n"),
    ("a heading interrupts a paragraph", "a\n## b", "<p>a</p>\n<h2>b</h2>\n"),
    ("a heading holds emphasis", "## *a* b", "<h2><em>a</em> b</h2>\n"),
    ("an empty heading", "##", "<h2></h2>\n"),
    # Emphasis
    ("emphasis and strong", "*a* _b_ **c** __d__",
     "<p><em>a</em> <em>b</em> <strong>c</strong> <strong>d</strong></p>\n"),
    ("both at once", "***Fight starts***", "<p><em><strong>Fight starts</strong></em></p>\n"),
    ("nested", "*a **b** c*", "<p><em>a <strong>b</strong> c</em></p>\n"),
    ("closing two at once", "*a **b***", "<p><em>a <strong>b</strong></em></p>\n"),
    ("intraword star", "a*b*c", "<p>a<em>b</em>c</p>\n"),
    ("intraword underscore is text", "snake_case_name", "<p>snake_case_name</p>\n"),
    ("unmatched", "*a", "<p>*a</p>\n"),
    ("a lone star between spaces", "a * b", "<p>a * b</p>\n"),
    ("rule of three", "*a**b*", "<p><em>a**b</em></p>\n"),
    # Code spans
    ("code span", "`a<b`", "<p><code>a&lt;b</code></p>\n"),
    ("code span with a backtick inside", "`` a`b ``", "<p><code>a`b</code></p>\n"),
    ("no escapes in code", "`\\*`", "<p><code>\\*</code></p>\n"),
    ("a line ending in code is a space", "`a\nb`", "<p><code>a b</code></p>\n"),
    ("unclosed backticks are text", "``a`", "<p>``a`</p>\n"),
    ("an escaped backtick opens nothing", "\\`a`", "<p>`a`</p>\n"),
    ("code beats emphasis", "*a `*` b*", "<p><em>a <code>*</code> b</em></p>\n"),
    # Links and images
    ("link", "[a](https://example.org/)", '<p><a href="https://example.org/">a</a></p>\n'),
    ("link with parentheses in its address",
     "[W](https://en.wikipedia.org/wiki/Westworld_(TV_series))",
     '<p><a href="https://en.wikipedia.org/wiki/Westworld_(TV_series)">W</a></p>\n'),
    ("link with a title", '[a](b.html "T & U")', '<p><a href="b.html" title="T &amp; U">a</a></p>\n'),
    ("link titles in each quoting", "[a](b 'T') [c](d (U))",
     '<p><a href="b" title="T">a</a> <a href="d" title="U">c</a></p>\n'),
    ("link with emphasis", "[*a*](b.html)", '<p><a href="b.html"><em>a</em></a></p>\n'),
    ("escaped brackets in link text", "[Sheet \\[Locked\\]](https://example.org/)",
     '<p><a href="https://example.org/">Sheet [Locked]</a></p>\n'),
    ("ampersand in an address", "[a](https://example.org/?x=1&y=2)",
     '<p><a href="https://example.org/?x=1&amp;y=2">a</a></p>\n'),
    ("brackets without an address are text", "a [ Shocker 15/16 ]", "<p>a [ Shocker 15/16 ]</p>\n"),
    ("mail link", "[m](mailto:someone@example.org)", '<p><a href="mailto:someone@example.org">m</a></p>\n'),
    ("site link", "[n](/post/2026-08-09/)", '<p><a href="/post/2026-08-09/">n</a></p>\n'),
    ("fragment link", "[f](#top)", '<p><a href="#top">f</a></p>\n'),
    ("empty address", "[e]()", '<p><a href="">e</a></p>\n'),
    ("pointed address with a space", "[s](<a b.html>)", '<p><a href="a%20b.html">s</a></p>\n'),
    ("image", "![A cat](cat.jpg)", '<p><img src="cat.jpg" alt="A cat"></p>\n'),
    ("image with a title", '![A](a.png "T")', '<p><img src="a.png" alt="A" title="T"></p>\n'),
    ("image alt is plain text", "![*a* `b` [c](d)](e.png)", '<p><img src="e.png" alt="a b c"></p>\n'),
    ("image inside a link", "[![a](b.png)](c.html)", '<p><a href="c.html"><img src="b.png" alt="a"></a></p>\n'),
    ("no link inside a link", "[a [b](c.html)](d.html)", '<p>[a <a href="c.html">b</a>](d.html)</p>\n'),
    ("emphasis does not cross a link", "*a [b*](c.html)", '<p>*a <a href="c.html">b*</a></p>\n'),
    ("unclosed address is text", "[a](b.html", "<p>[a](b.html</p>\n"),
    ("space inside an address is text", "[a](b c.html)", "<p>[a](b c.html)</p>\n"),
    # Lists
    ("bullet list", "- a\n- b", "<ul>\n<li>a</li>\n<li>b</li>\n</ul>\n"),
    ("star bullets", "* a\n* b", "<ul>\n<li>a</li>\n<li>b</li>\n</ul>\n"),
    ("plus bullets", "+ a", "<ul>\n<li>a</li>\n</ul>\n"),
    ("loose list", "- a\n\n- b", "<ul>\n<li>\n<p>a</p>\n</li>\n<li>\n<p>b</p>\n</li>\n</ul>\n"),
    ("ordered list numbered all ones", "1. a\n1. b", "<ol>\n<li>a</li>\n<li>b</li>\n</ol>\n"),
    ("ordered list with a start", "3. a\n4. b", '<ol start="3">\n<li>a</li>\n<li>b</li>\n</ol>\n'),
    ("ordered with a parenthesis", "1) a", "<ol>\n<li>a</li>\n</ol>\n"),
    ("continuation lines of an item", "- a\n  b\nc", "<ul>\n<li>a\nb\nc</li>\n</ul>\n"),
    ("two paragraphs in an item", "- a\n\n  b", "<ul>\n<li>\n<p>a</p>\n<p>b</p>\n</li>\n</ul>\n"),
    ("nested list", "- a\n  - b\n  - c\n- d",
     "<ul>\n<li>a\n<ul>\n<li>b</li>\n<li>c</li>\n</ul>\n</li>\n<li>d</li>\n</ul>\n"),
    ("ordered inside bullets", "- a\n  1. b",
     "<ul>\n<li>a\n<ol>\n<li>b</li>\n</ol>\n</li>\n</ul>\n"),
    ("a list after a paragraph line", "a\n- b", "<p>a</p>\n<ul>\n<li>b</li>\n</ul>\n"),
    ("ordered from 2 cannot interrupt a paragraph", "a\n2. b", "<p>a\n2. b</p>\n"),
    ("an empty item cannot interrupt a paragraph", "a\n*", "<p>a\n*</p>\n"),
    ("another bullet starts another list", "- a\n* b", "<ul>\n<li>a</li>\n</ul>\n<ul>\n<li>b</li>\n</ul>\n"),
    ("an empty item", "-\n- b", "<ul>\n<li></li>\n<li>b</li>\n</ul>\n"),
    ("a fence in an item", "- a\n\n  ```\n  x\n  ```",
     "<ul>\n<li>\n<p>a</p>\n<pre><code>x\n</code></pre>\n</li>\n</ul>\n"),
    ("a tab after the marker", "-\ta", "<ul>\n<li>a</li>\n</ul>\n"),
    # Blockquotes
    ("blockquote", "> a\n> b", "<blockquote>\n<p>a\nb</p>\n</blockquote>\n"),
    ("lazy continuation", "> a\nb", "<blockquote>\n<p>a\nb</p>\n</blockquote>\n"),
    ("quote holding a list", "> ***B***\n>\n> * x\n> * y",
     "<blockquote>\n<p><em><strong>B</strong></em></p>\n<ul>\n<li>x</li>\n<li>y</li>\n</ul>\n</blockquote>\n"),
    ("separate quotes", "> a\n\n> b", "<blockquote>\n<p>a</p>\n</blockquote>\n<blockquote>\n<p>b</p>\n</blockquote>\n"),
    ("nested quote", "> > a", "<blockquote>\n<blockquote>\n<p>a</p>\n</blockquote>\n</blockquote>\n"),
    ("a quote in an item", "- > a", "<ul>\n<li>\n<blockquote>\n<p>a</p>\n</blockquote>\n</li>\n</ul>\n"),
    ("a quote without a space", ">a", "<blockquote>\n<p>a</p>\n</blockquote>\n"),
    # Code blocks
    ("fenced code keeps its text as written", "```markdown\n# x\n---\n<b>*y*</b>\n```",
     "<pre><code># x\n---\n&lt;b&gt;*y*&lt;/b&gt;\n</code></pre>\n"),
    ("tilde fence", "~~~\na\n~~~", "<pre><code>a\n</code></pre>\n"),
    ("unclosed fence runs to the end", "```\na", "<pre><code>a\n</code></pre>\n"),
    ("fence keeps blank lines", "```\na\n\nb\n```", "<pre><code>a\n\nb\n</code></pre>\n"),
    ("an indented fence strips that much", "  ```\n  a\n    b\n  ```", "<pre><code>a\n  b\n</code></pre>\n"),
    ("a longer closing fence", "```\na\n`````", "<pre><code>a\n</code></pre>\n"),
    ("a shorter fence does not close", "````\n```\n````", "<pre><code>```\n</code></pre>\n"),
    ("empty fence", "```\n```", "<pre><code></code></pre>\n"),
    ("a fence interrupts a paragraph", "a\n```\nb\n```", "<p>a</p>\n<pre><code>b\n</code></pre>\n"),
    ("a fence in a quote", "> ```\n> a\n> ```", "<blockquote>\n<pre><code>a\n</code></pre>\n</blockquote>\n"),
    ("a tab in code is kept", "```\n\tx\n```", "<pre><code>\tx\n</code></pre>\n"),
    # Rules
    ("rules", "a\n\n***\n\n___\n\n- - -\n\n* * *", "<p>a</p>\n<hr>\n<hr>\n<hr>\n<hr>\n"),
    ("a rule interrupts a paragraph", "a\n***", "<p>a</p>\n<hr>\n"),
    # Comments
    ("a comment block is dropped", "a\n\n<!-- SCRATCH\n\n- y\n\n-->\n\nb", "<p>a</p>\n<p>b</p>\n"),
    ("a one-line comment block", "<!-- x -->\na", "<p>a</p>\n"),
    ("an inline comment is dropped", "a <!-- x --> b", "<p>a  b</p>\n"),
    ("a comment inside code stays", "`<!-- x -->`", "<p><code>&lt;!-- x --&gt;</code></p>\n"),
    ("a comment inside a fence stays", "```\n<!-- x -->\n```", "<pre><code>&lt;!-- x --&gt;\n</code></pre>\n"),
    ("the shortest comment", "a<!---->b", "<p>ab</p>\n"),
    # Abbreviations
    ("abbreviation defined after use", "The BBSes were.\n\n*[BBSes]: Bulletin Board Systems",
     '<p>The <abbr title="Bulletin Board Systems">BBSes</abbr> were.</p>\n'),
    ("abbreviation defined before use", "*[X]: ex\n\nX", '<p><abbr title="ex">X</abbr></p>\n'),
    ("abbreviation on whole words only", "BBSesX xBBSes BBSes.\n\n*[BBSes]: B",
     '<p>BBSesX xBBSes <abbr title="B">BBSes</abbr>.</p>\n'),
    ("the longest abbreviation wins", "CSS3 and CSS\n\n*[CSS]: C\n*[CSS3]: C3",
     '<p><abbr title="C3">CSS3</abbr> and <abbr title="C">CSS</abbr></p>\n'),
    ("abbreviation with symbols", "D&D and C++ games\n\n*[D&D]: Dungeons\n*[C++]: a language",
     '<p><abbr title="Dungeons">D&amp;D</abbr> and <abbr title="a language">C++</abbr> games</p>\n'),
    ("no abbreviation inside code", "`BBS` BBS\n\n*[BBS]: B", '<p><code>BBS</code> <abbr title="B">BBS</abbr></p>\n'),
    ("abbreviation inside link text", "[BBS](a.html)\n\n*[BBS]: B",
     '<p><a href="a.html"><abbr title="B">BBS</abbr></a></p>\n'),
    ("abbreviation in a heading", "## BBS\n\n*[BBS]: B", '<h2><abbr title="B">BBS</abbr></h2>\n'),
    ("a later definition wins", "X\n\n*[X]: one\n*[X]: two", '<p><abbr title="two">X</abbr></p>\n'),
    ("a definition ends a paragraph", "a\n*[a]: b", '<p><abbr title="b">a</abbr></p>\n'),
    ("a definition without a title is text", "*[X]:", "<p>*[X]:</p>\n"),
]

# name, markdown, the body, and (line, words) for each thing check must report
FINDINGS = [
    ("raw HTML is text", "<script>alert(1)</script>",
     "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>\n", [(1, "raw HTML")]),
    ("an HTML block is text", "<div>\n*x*\n</div>",
     "<p>&lt;div&gt;\n<em>x</em>\n&lt;/div&gt;</p>\n", [(1, "raw HTML"), (3, "raw HTML")]),
    ("an event handler is text", '<img src=x onerror="alert(1)">',
     "<p>&lt;img src=x onerror=\"alert(1)\"&gt;</p>\n", [(1, "raw HTML")]),
    ("markdown inside a tag's attribute is not read", '<a title="*x*">',
     '<p>&lt;a title="*x*"&gt;</p>\n', [(1, "raw HTML")]),
    ("a table", "| a | b |\n|---|---|\n| 1 | 2 |",
     "<p>| a | b |\n|---|---|\n| 1 | 2 |</p>\n", [(2, "table")]),
    ("a footnote", "Text[^1].\n\n[^1]: Note.",
     "<p>Text[^1].</p>\n<p>[^1]: Note.</p>\n", [(1, "footnote"), (3, "footnote")]),
    ("a reference link", "[a][r] and [b][]\n\n[r]: https://example.org/",
     "<p>[a][r] and [b][]</p>\n<p>[r]: https://example.org/</p>\n",
     [(1, "reference-style link"), (3, "reference-style link")]),
    ("an attribute list", "## H {#id}\n\nPara\n{: .cls}",
     "<h2>H {#id}</h2>\n<p>Para\n{: .cls}</p>\n", [(1, "attribute list"), (4, "attribute list")]),
    ("a definition list", "Term\n: Definition", "<p>Term\n: Definition</p>\n", [(2, "definition list")]),
    ("a definition list with a blank line before the definition", "Term\n\n: Meaning",
     "<p>Term</p>\n<p>: Meaning</p>\n", [(3, "definition list")]),
    ("an attribute list longer than any limit", "word{: ." + "x" * 201 + "}",
     "<p>word{: ." + "x" * 201 + "}</p>\n", [(1, "attribute list")]),
    ("a long attribute list in the second form", "word{#a" + "x" * 500 + "}",
     "<p>word{#a" + "x" * 500 + "}</p>\n", [(1, "attribute list")]),
    ("a frontmatter block that is not closed, whose first key is quoted", '---\n"title": Draft\n...\n\nBody',
     '<hr>\n<p>"title": Draft\n...</p>\n<p>Body</p>\n', [(1, "never closed")]),
    ("a frontmatter block whose key is single-quoted is shown as written", "---\n'title': Draft\n---\n\nBody",
     "<hr>\n<p>'title': Draft</p>\n<hr>\n<p>Body</p>\n", [(2, "not allowed"), (3, "underlined")]),
    ("a percent-encoded image path", "![a](%61.png)", "<p>![a](%61.png)</p>\n", [(1, "address")]),
    ("an encoded slash in an image path", "![a](img%2fa.png)", "<p>![a](img%2fa.png)</p>\n", [(1, "address")]),
    ("a percent-encoded link path", "[a](%61.html)", "<p>[a](%61.html)</p>\n", [(1, "address")]),
    ("an autolink", "<https://example.org>", "<p>&lt;https://example.org&gt;</p>\n", [(1, "autolink")]),
    ("an indented code block", "a\n\n    code", "<p>a</p>\n<p>code</p>\n", [(3, "indented code")]),
    ("character references are not decoded", "&copy; &#169; AT&T",
     "<p>&amp;copy; &amp;#169; AT&amp;T</p>\n", [(1, "character reference")]),
    ("an underlined heading", "Title\n---\n\nOther\n===",
     "<p>Title</p>\n<hr>\n<p>Other\n===</p>\n", [(2, "underlined"), (5, "underlined")]),
    ("a lone dash under a line underlines it, as CommonMark reads it", "a\n-", "<p>a\n-</p>\n",
     [(2, "underlined")]),
    ("an abbreviation longer than the limit is text", "*[" + "A" * 65 + "]: x\n\nA",
     "<p>*[" + "A" * 65 + "]: x</p>\n<p>A</p>\n", [(1, "abbreviation")]),
    ("a frontmatter block with title in it is shown as written", "---\ntitle: x\ndate: 2026-08-09\n---\n\nBody",
     "<hr>\n<p>title: x\ndate: 2026-08-09</p>\n<hr>\n<p>Body</p>\n", [(2, "app.json"), (4, "underlined")]),
    ("an unclosed comment block hides the rest", "a\n\n<!-- open\n\nb",
     "<p>a</p>\n", [(3, "not closed")]),
    ("an unclosed inline comment is text", "a <!-- b", "<p>a &lt;!-- b</p>\n", [(1, "not closed")]),
    ("text after a comment block is left out", "<!-- x --> after", "", [(1, "after -->")]),
    ("a third list level is text", "- a\n  - b\n    - c",
     "<ul>\n<li>a\n<ul>\n<li>b\n- c</li>\n</ul>\n</li>\n</ul>\n", [(3, "list")]),
    ("a fourth quote level is text", "> > > > a",
     "<blockquote>\n<blockquote>\n<blockquote>\n<p>&gt; a</p>\n</blockquote>\n</blockquote>\n</blockquote>\n",
     [(1, "blockquote")]),
    ("a control character", "a\x01b", "<p>a\ufffdb</p>\n", [(1, "control character")]),
    ("a NUL is a control character too", "a\x00b", "<p>a\ufffdb</p>\n", [(1, "control character")]),
    ("an image from another site", "![x](https://example.org/a.png)",
     '<p><img src="https://example.org/a.png" alt="x"></p>\n', [(1, "another site")]),
]

# Addresses that must never become a link or an image: each renders as the text written.
HOSTILE = [
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](<javascript:alert(1)>)",
    "[x](vbscript:msgbox)",
    "[x](data:text/html;base64,PHNjcmlwdD4=)",
    "![x](data:image/png;base64,iVBORw0KGgo=)",
    "[x](file:///etc/passwd)",
    "[x](ftp://example.org/)",
    "[x](//evil.example/)",
    "![x](//evil.example/a.png)",
    "[x](/\\evil.example/)",
    "[x](https:evil.example)",
    "[x](https://)",
    "[x](../other/)",
    "[x](sub/../../other/)",
    "[x](%2e%2e/other/)",
    "[x](.%2E/other/)",
    "[x](a:b)",
    "[x](java&#115;cript:alert(1))",
    "![x](mailto:a@example.org)",
    "![a](%61.png)",
    "![a](img%2fa.png)",
    "[a](a/%2Fb.html)",
    "[a](a%20b.html)",
]

# address, is it for an image, the page it is on, the attribute it becomes (None: refused)
ADDRESSES = [
    ("https://example.org/x?y=1#z", False, "index.md", "https://example.org/x?y=1#z"),
    ("http://example.org", False, "index.md", "http://example.org"),
    ("HTTPS://EXAMPLE.ORG/", False, "index.md", "HTTPS://EXAMPLE.ORG/"),
    ("mailto:someone@example.org", False, "index.md", "mailto:someone@example.org"),
    ("photo.jpg", True, "index.md", "photo.jpg"),
    ("img/photo.jpg", True, "index.md", "img/photo.jpg"),
    ("#frag", False, "index.md", "#frag"),
    ("?q=1", False, "index.md", "?q=1"),
    ("", False, "index.md", ""),
    ("/other-pin/", False, "index.md", "/other-pin/"),
    ("/_host/theme.css", False, "index.md", "/_host/theme.css"),
    ("a/b.html", False, "notes/a.md", "a/b.html"),
    ("a b.html", False, "index.md", "a%20b.html"),
    ("a.html?q=%41#x%20y", False, "index.md", "a.html?q=%41#x%20y"),
    ("/other-pin/a%20b", False, "index.md", "/other-pin/a%20b"),
    ("https://example.org/a%20b", False, "index.md", "https://example.org/a%20b"),
    ('a"onmouseover="x', False, "index.md", 'a"onmouseover="x'),
    ("../index.html", False, "index.md", None),
    # Only the text of a path the server serves: no . or .. segment, no empty segment, no trailing slash.
    ("../index.html", False, "notes/a.md", None),
    ("./a/../b.html", False, "index.md", None),
    ("./a.png", True, "index.md", None),
    ("a.png/.", True, "index.md", None),
    ("a.png/x/..", True, "index.md", None),
    ("img/../a.png", True, "index.md", None),
    ("img//a.png", True, "index.md", None),
    ("a.png/", True, "index.md", None),
    ("a.html?x=./..#/", False, "index.md", "a.html?x=./..#/"),
    ("a.png", True, "index.md", "a.png"),
    ("../../x", False, "notes/a.md", None),
    ("mailto:a@example.org", True, "index.md", None),
    ("a\x01b", False, "index.md", None),
    ("a\tb", False, "index.md", None),
    ("a\\b", False, "index.md", None),
    ("javascript:alert(1)", False, "index.md", None),
    (" javascript:alert(1)", False, "index.md", None),
    ("java\nscript:alert(1)", False, "index.md", None),
    ("//evil.example", False, "index.md", None),
    ("http:///x", False, "index.md", None),
    ("https:x", False, "index.md", None),
    ("blob:https://example.org/x", False, "index.md", None),
    # The server routes the exact path and decodes nothing, so a percent-encoded path would be a 404.
    ("%61.png", True, "index.md", None),
    ("img%2fa.png", True, "index.md", None),
    ("img/%2Fa.png", True, "index.md", None),
    ("%61.html", False, "index.md", None),
    ("a%20b.png", True, "index.md", None),
    ("%", False, "index.md", None),
]


ALLOWED_ELEMENTS = {"p": set(), "h1": set(), "h2": set(), "h3": set(), "h4": set(), "h5": set(), "h6": set(),
                    "em": set(), "strong": set(), "code": set(), "pre": set(), "blockquote": set(), "hr": set(),
                    "br": set(), "ul": set(), "ol": {"start"}, "li": set(), "a": {"href", "title"},
                    "img": {"src", "alt", "title"}, "abbr": {"title"}}

# Raw markup written in a page, which must come out as text.
RAW_HTML = ["<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)", "<script>alert(1)</script>",
            "a < b > c", "<<a>>", "<a href=x onclick=y>z</a>", "<!-- c --><b>", "<?x?> <!X> <![CDATA[y]]>",
            "<iframe src=x></iframe>", "<style>*{}</style>", "<svg/onload=alert(1)>"]


def bad_address(attribute, value):
    """Why an href or src value is not one a page may carry, or None. Written here, not taken from the
    renderer's address(): allowed are http: and https: addresses, mailto: in an href only, a site path
    starting with one /, a relative path with no scheme, and a #fragment or ?query."""
    if re.search(r"[\x00-\x20\x7f-\x9f\\]", value):
        return "a space, control character or backslash"
    if ":" in re.split(r"[/?#]", value, maxsplit=1)[0]:  # text a browser reads as a scheme
        if re.match(r"(?i)https?://[^/?#]", value):
            return None
        if attribute == "href" and re.match(r"(?i)mailto:.", value):
            return None
        return "a scheme that is not allowed"
    if value.startswith("//"):
        return "a protocol-relative address"
    return None  # /path, a relative path, #fragment, ?query or empty


class _Outside(HTMLParser):
    """What a rendered body holds that is not an allowed element, an allowed
    attribute of it, or text and tags free of stray angle brackets. The
    standard library's parser reads the body as a browser's would."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.problems = []
        self.markup = 0  # how many < the parser read as the start of markup

    def handle_starttag(self, tag, attrs):
        self.markup += 1
        if tag not in ALLOWED_ELEMENTS:
            self.problems.append(f"element <{tag}>")
            return
        for name, value in attrs:
            if name not in ALLOWED_ELEMENTS[tag]:
                self.problems.append(f"attribute {name} on <{tag}>")
            if value is None:
                self.problems.append(f"attribute {name} without a value on <{tag}>")
            elif name in ("href", "src") and (why := bad_address(name, value)):
                self.problems.append(f"{name} {value!r} on <{tag}> is {why}")
        written = self.get_starttag_text()  # the attribute values as written: a bracket in one is escaped
        if written.count("<") != 1 or written.count(">") != 1:
            self.problems.append(f"an angle bracket inside the tag {written!r}")

    def handle_endtag(self, tag):
        self.markup += 1
        if tag not in ALLOWED_ELEMENTS:
            self.problems.append(f"end tag </{tag}>")

    def handle_data(self, data):
        if "<" in data or ">" in data:
            self.problems.append(f"an unescaped angle bracket in text {data!r}")

    def handle_comment(self, data):
        self.markup += 1
        self.problems.append("a comment")

    def handle_decl(self, decl):
        self.markup += 1
        self.problems.append("a declaration")

    def handle_pi(self, data):
        self.markup += 1
        self.problems.append("a processing instruction")

    def unknown_decl(self, data):
        self.markup += 1
        self.problems.append("a marked section")


def outside_the_allowed(body):
    parser = _Outside()
    parser.feed(body)
    parser.close()
    if not parser.problems and body.count("<") != parser.markup:
        # The parser drops a tag cut off by the end of the text without a word.
        parser.problems.append("a < that is not the start of a tag the parser read")
    return parser.problems


def emphasis_depth(body):
    depth = deepest = 0
    for closing, _ in re.findall(r"<(/?)(em|strong)>", body):
        depth += -1 if closing else 1
        deepest = max(deepest, depth)
    return deepest


class TableTests(unittest.TestCase):
    def test_each_row_renders_as_written(self):
        for name, source, wanted in CASES:
            with self.subTest(name):
                got = render(source.encode("utf-8"))
                self.assertEqual(got.html, wanted)
                self.assertEqual(got.findings, [], name)

    def test_each_unsupported_or_refused_thing_is_text_and_reported(self):
        for name, source, wanted, reported in FINDINGS:
            with self.subTest(name):
                got = render(source.encode("utf-8"))
                self.assertEqual(got.html, wanted)
                for line, words in reported:
                    self.assertTrue(any(at == line and words in message for at, message in got.findings),
                                    f"{name}: no finding on line {line} with {words!r} in {got.findings}")
                self.assertEqual(len(got.findings), len(reported), got.findings)


class SafetyTests(unittest.TestCase):
    def test_a_refused_address_is_the_text_written_and_reported(self):
        for source in HOSTILE:
            with self.subTest(source):
                got = render(source.encode("utf-8"))
                self.assertNotIn("<a ", got.html)
                self.assertNotIn("<img", got.html)
                self.assertIn(markdown.escape(source), got.html)
                self.assertTrue(any("address" in message for _, message in got.findings), got.findings)

    def test_addresses(self):
        for raw, image, page, wanted in ADDRESSES:
            with self.subTest(raw=raw, image=image, page=page):
                self.assertEqual(address(raw, image=image, page=page), wanted)

    def test_attribute_values_cannot_break_out(self):
        sources = ['[x](a"onmouseover="alert(1))', '[x](a.html "t\\" onmouseover=\\"y")',
                   "![a\" onerror=\"alert(1)](x.png)", 'X\n\n*[X]: "><script>alert(1)</script>',
                   "```\"><script>alert(1)</script>\nx\n```", '[x](<a"b>)']
        for source in sources:
            with self.subTest(source):
                body = render(source.encode("utf-8")).html
                # every attribute is name="value" with no quote, < or > inside the value
                for tag in re.findall(r"<[a-z][^>]*>", body):
                    self.assertRegex(tag, r'\A<[a-z0-9]+(?: [a-z]+="[^"<>]*")*>\Z', source)
                self.assertNotIn("<script", body)
                self.assertNotIn("onmouseover=", re.sub(r'"[^"]*"', '""', body))
                self.assertNotIn("onerror=", re.sub(r'"[^"]*"', '""', body))

    def test_the_safety_assertion_checks_the_values_of_href_and_src(self):
        # The assertion itself must fail on a bad address, or a renderer that let one through would pass.
        refused = ['<a href="javascript:alert(1)">x</a>', '<a href="JaVaScRiPt:alert(1)">x</a>',
                   '<a href="java&#115;cript:alert(1)">x</a>', '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>',
                   '<a href="vbscript:msgbox">x</a>', '<a href="file:///etc/passwd">x</a>', '<a href="//evil.example/">x</a>',
                   '<a href="/\\evil.example/">x</a>', '<a href="https:evil.example">x</a>', '<a href="https://">x</a>',
                   '<a href="a:b">x</a>', '<a href=" javascript:alert(1)">x</a>', '<a href="a\tb">x</a>',
                   '<img src="mailto:a@example.org" alt="">', '<img src="data:image/png;base64,iVBORw0KGgo=" alt="">',
                   '<img src="javascript:alert(1)" alt="">', '<a href="ftp://example.org/">x</a>']
        for body in refused:
            with self.subTest(body):
                self.assertTrue(outside_the_allowed(body), body)
        allowed = ['<a href="https://example.org/x?y=1#z">x</a>', '<a href="HTTP://example.org">x</a>',
                   '<a href="mailto:a@example.org">x</a>', '<a href="/other-pin/">x</a>', '<a href="notes/a.html">x</a>',
                   '<a href="#frag">x</a>', '<a href="?q=1">x</a>', '<a href="">x</a>', '<a href="a/b:c">x</a>',
                   '<img src="a%20b.png" alt="">', '<img src="https://example.org/a.png" alt="">',
                   '<a href="a.html?q=a:b#x">x</a>']
        for body in allowed:
            with self.subTest(body):
                self.assertEqual(outside_the_allowed(body), [], body)

    def test_only_chosen_elements_and_attributes(self):
        sources = [row[1] for row in CASES + FINDINGS] + HOSTILE + RAW_HTML
        problems = []
        for source in sources:
            for problem in outside_the_allowed(render(source.encode("utf-8")).html):
                problems.append(f"{source!r}: {problem}")
        self.assertEqual(problems, [])

    def test_the_check_on_the_output_catches_what_a_pattern_skips(self):
        # Each of these is a body a renderer that passed raw markup through could produce.
        for body in ["<p><img src=x onerror=alert(1)></p>", "<p><script>alert(1)</script></p>",
                     '<p><a href="x" onclick="y">a</a></p>', "<p>a < b</p>", "<p>a > b</p>", "<p><img src=x onerror=",
                     "<p><!-- c --></p>", "<p><?x?></p>", '<p><a href="a>b">a</a></p>', "<iframe src=x></iframe>"]:
            with self.subTest(body):
                self.assertTrue(outside_the_allowed(body), body)
        for body in ["<p>a &lt; b &amp; c &gt; d</p>\n", '<p><a href="x" title="t">a</a><br>\n<img src="i" alt="a"></p>']:
            self.assertEqual(outside_the_allowed(body), [], body)

    def test_the_page_says_nothing_it_was_not_given(self):
        page = document("A <title> & more", "2026-08-09", "<p>body</p>\n")
        self.assertIn("<title>A &lt;title&gt; &amp; more</title>", page)
        self.assertIn("<h1>A &lt;title&gt; &amp; more</h1>", page)
        self.assertIn('<time datetime="2026-08-09">2026-08-09</time>', page)
        self.assertIn('<a href="/">', page)
        self.assertEqual(re.findall(r"<link [^>]*>", page), ['<link rel="stylesheet" href="/_host/theme.css">'])
        self.assertNotIn("<script", page)
        self.assertNotIn("<style", page)
        self.assertNotIn("style=", page)
        self.assertTrue(page.startswith("<!doctype html>\n"))
        undated = document("T", None, "")
        self.assertNotIn("<time", undated)


STAGGERED = ["-" * k + "a" for k in range(1, 64)] + ["-" * k + "b" for k in range(27, 64)]


class BoundsTests(unittest.TestCase):
    """Hostile input renders in time proportional to its size, to a bounded
    depth, and within a bounded size. Each case would take minutes or hours
    on a renderer whose work grows with the square of the input."""

    SIZE = 200_000
    SECONDS = 5.0

    def timed(self, source):
        started = time.perf_counter()
        got = render(source.encode("utf-8") if isinstance(source, str) else source)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, self.SECONDS, f"{elapsed:.2f}s")
        return got

    def test_long_runs_and_deep_nesting(self):
        n = self.SIZE
        cases = {
            "stars": "*" * n,
            "stars around": "*" * (n // 2) + "a" + "*" * (n // 2),
            "alternating": "*a" * (n // 2),
            "underscores and stars": "_*" * (n // 2),
            "opening brackets": "[" * n,
            "brackets then links": "[" * (n // 2) + "[a](b)" * (n // 12),
            "unfinished links": "[a](" * (n // 4),
            "unfinished link titles": '[a](b "' * (n // 7),
            "nested parentheses": "[a](" + "(" * n,
            "image openers": "![" * (n // 4) + "[a](b)" * (n // 12),
            "backticks of every length": " ".join("`" * k for k in range(1, 600)),
            "unclosed comments": "<!--" * (n // 4),
            "tag starts": "<a " * (n // 3),
            "quoted tag starts": '<a b="' * (n // 6),
            "less-thans": "<" * n,
            "backslashes": "\\" * n,
            "ampersands": "&#" * (n // 2),
            "quote markers": ">" * n + " a",
            "list markers": "- " * (n // 2) + "a",
            "quote and list markers": "> - " * (n // 4) + "a",
            "nested emphasis": "*a " * (n // 6) + "b" + " a*" * (n // 6),
            "many lines": "a\n" * (n // 2),
            "many items": "- a\n" * (n // 4),
            "many quotes": "> a\n" * (n // 4),
            "many fences": "```\n" * (n // 4),
            "many abbreviations used": "X " * (n // 8) + "\n\n*[X]: x",
            "spaces inside a heading": "# a" + " " * n + "x",
            "spaces inside an abbreviation's meaning": "*[X]: a" + " " * n + "b",
            "abbreviations of staggered lengths": "".join(f"*[{key}]: x\n" for key in STAGGERED)
            + "\nz " + "-" * (n - 9000),
            "nested brackets closed, with a reference defined": "[x]: y\n\n" + "[" * (n // 2) + "]" * (n // 2),
            "refused addresses nested": "[" * (n // 16) + "](javascript:x)" * (n // 16),
            "links after unmatched stars": "*a [b](c) " * (n // 10),
            "many lines ending in spaces": "a   \n" * (n // 5),
            "spaces after link openings": "[a](" + " " * 40 + "[a](x" * (n // 50),
            "rule-like stars": "*  " * (n // 3) + "x",
        }
        for name, source in cases.items():
            with self.subTest(name):
                got = self.timed(source)
                self.assertLessEqual(got.html.count("<blockquote>"), max(3, source.count("\n> a")), name)
                self.assertLessEqual(emphasis_depth(got.html), markdown.MAX_EMPHASIS_DEPTH, name)

    def test_nesting_is_capped(self):
        got = self.timed(">" * 1000 + " a")
        self.assertEqual(got.html.count("<blockquote>"), markdown.MAX_QUOTE_DEPTH)
        got = self.timed("".join("  " * level + "- a\n" for level in range(50)))
        depth = deepest = 0
        for closing, _ in re.findall(r"<(/?)(ul)>", got.html):
            depth += -1 if closing else 1
            deepest = max(deepest, depth)
        self.assertEqual(deepest, markdown.MAX_LIST_DEPTH)
        got = self.timed("*a " * 100 + "b" + " a*" * 100)
        self.assertEqual(emphasis_depth(got.html), markdown.MAX_EMPHASIS_DEPTH)
        self.assertTrue(any("emphasis" in message for _, message in got.findings))

    def test_a_page_larger_than_the_limit_is_not_rendered(self):
        render(b"a" * markdown.MAX_SOURCE_BYTES)
        with self.assertRaises(Unrenderable) as caught:
            render(b"a" * (markdown.MAX_SOURCE_BYTES + 1))
        self.assertIn("larger than", str(caught.exception))

    def test_a_page_whose_rendering_would_be_too_large_stops(self):
        title = "t" * markdown.MAX_ABBREVIATION_TITLE
        source = ("X " * (markdown.MAX_SOURCE_BYTES // 2 - 200) + f"\n\n*[X]: {title}").encode()
        started = time.perf_counter()
        with self.assertRaises(Unrenderable) as caught:
            render(source)
        self.assertLess(time.perf_counter() - started, self.SECONDS)
        self.assertIn("rendered", str(caught.exception))

    def test_text_that_is_not_utf8_is_not_rendered(self):
        with self.assertRaises(Unrenderable) as caught:
            render(b"caf\xe9")
        self.assertIn("UTF-8", str(caught.exception))

    def test_abbreviations_are_capped(self):
        source = "".join(f"*[A{i}]: t\n" for i in range(markdown.MAX_ABBREVIATIONS + 5)) + "\nA0 A104"
        got = render(source.encode())
        self.assertIn('<abbr title="t">A0</abbr>', got.html)
        self.assertNotIn(">A104</abbr>", got.html)
        self.assertTrue(any("abbreviations" in message for _, message in got.findings))


WORST_CASE_SECONDS = 1.0  # a generous bound: the cases below take a small fraction of it where this was written


class WorstCaseTests(unittest.TestCase):
    """Pages as large as the board takes, built to be slow for the patterns the
    renderer reads them with. None may take more than WORST_CASE_SECONDS. The
    first is the reviewer's input, which took about six seconds while it held
    the board's rendering lock."""

    LIMIT = markdown.MAX_SOURCE_BYTES

    def cases(self):
        limit = self.LIMIT
        return {
            "the reviewer's fence input": bytes([96]) * 199_998 + b"x\x60",
            "a backtick run to the limit, then x and a backtick": b"`" * (limit - 2) + b"x`",
            "a rule-like line that fails at its end": (b"*  " * (limit // 3))[:limit - 1] + b"x",
            "unclosed tags with quoted attributes": b'<a b="' * (limit // 6),
            "a tilde run to the limit": b"~" * (limit - 2) + b"x~",
        }

    def test_each_case_is_as_large_as_it_says(self):
        for name, source in self.cases().items():
            with self.subTest(name):
                self.assertLessEqual(len(source), self.LIMIT)
        self.assertEqual(len(self.cases()["the reviewer's fence input"]), 200_000)
        for name, source in self.cases().items():
            if name != "the reviewer's fence input":
                self.assertGreater(len(source), self.LIMIT - 8, name)

    def test_none_takes_longer_than_the_bound(self):
        for name, source in self.cases().items():
            with self.subTest(name):
                started = time.perf_counter()
                render(source)
                elapsed = time.perf_counter() - started
                self.assertLess(elapsed, WORST_CASE_SECONDS, f"{name}: {elapsed:.2f}s")

    def test_the_reviewers_input_is_a_paragraph_with_no_findings(self):
        got = render(self.cases()["the reviewer's fence input"])
        self.assertEqual(got.findings, [])
        self.assertTrue(got.html.startswith("<p>"))


class ReportTests(unittest.TestCase):
    def test_counts_say_what_renders(self):
        source = ("# T\n\nA [link](a.html) and ![img](b.png).\n\n- a\n- b\n\n> q\n\n```\nc\n```\n\n---\n\n"
                  "BBS\n\n*[BBS]: B")
        got = render(source.encode())
        self.assertEqual(got.counts, {"headings": 1, "paragraphs": 3, "links": 1, "images": 1, "lists": 1,
                                      "blockquotes": 1, "code blocks": 1, "rules": 1, "abbreviations": 1})

    def test_images_in_the_pin_are_named_for_the_checker(self):
        got = render(b"![a](img/a.png) ![b](https://example.org/b.png) ![c](/other/c.png)\n\n![d](d.png)",
                     page="notes/x.md")
        self.assertEqual(got.images, [(1, "notes/img/a.png"), (3, "notes/d.png")])

    def test_findings_name_their_line(self):
        got = render(b"a\n\nb <span>\n\n> c\n> [x](javascript:y)")
        self.assertEqual([line for line, _ in got.findings], [3, 6])

    def test_a_finding_quotes_the_source_safely(self):
        got = render('<b title="\u202e\x1b[31m">'.encode())
        message = " ".join(message for _, message in got.findings)
        self.assertNotIn("\x1b", message)
        self.assertNotIn("\u202e", message)


if __name__ == "__main__":
    unittest.main()
