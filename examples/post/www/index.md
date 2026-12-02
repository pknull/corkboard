---
kind: example
minutes: 3
tags:
  - markdown
  - frontmatter
---

## A page written in markdown

This page is `www/index.md`. The board renders it when it loads the pin and
serves it at the pin's address, with the title and the date from `app.json`
above it and a link back to the board below. The board's *theme* gives it its
look: the page itself brings **no style and no script**.

<!-- A comment like this one is left out of the page. -->

### What a page may use

- Paragraphs, headings, *emphasis* and **strong emphasis**
- `Code` in a line, and fenced blocks of it
- Links, such as [CommonMark](https://commonmark.org/) or [the board](/)
- Images from the pin's own folder
- Lists, with one more inside:
  - like this one
- Blockquotes, rules, and HTML abbreviations

### Writing one

1. Write `www/index.md`, or any `www/name.md`, served as `name.html`.
2. Put the title, the description and the date in `app.json`:

   ```
   {"title": "Example post", "listed": true, "published": "2026-12-01"}
   ```

3. Run `python3 -m corkboard check` on the folder before pinning it.

### Facts that do not show

The block of lines at the very top of this file, between two `---` lines, is
frontmatter: facts about the page. This one has a text, a number and a list,
and the board reads all three and does not show them, which is why you do not
see them here. A value is text unless it is a bare number or `true` or
`false`; put quotes around one that should stay text. Because this pin is
listed, its fields are in the board's listing at `/_host/pins.json`, for a page
of your own to build an index from, and that listing is public: put nothing
private in frontmatter, whoever may read the page.

> What the board does not render, such as a table or raw HTML, shows as the
> text written, and `check` names its line.

---

![A note pinned to a corkboard](pin.svg)

*Pinned with nothing but text.*

*[HTML]: HyperText Markup Language
