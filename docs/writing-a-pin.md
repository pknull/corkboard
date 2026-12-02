# Writing a pin

A pin is a folder. Its name is its address: `night-poll/` is served at
`/night-poll/`. Names use 1 to 32 of `a-z`, `0-9` and `-`.

```
night-poll/
  app.json          required: the manifest
  www/
    index.html      required: the page
    app.js          a script, if the page shows or collects data
    style.css       the page's own layout, if the board's theme is not enough
```

A page takes the board's look with one line in its `<head>`:
`<link rel="stylesheet" href="/_host/theme.css">`. See [The look](#the-look).
A page may instead be written in markdown, `www/index.md` in place of
`index.html`, and the board renders it: see [Markdown pages](#markdown-pages).

`examples/` holds four complete pins: a public static page, a read-only page
behind a code, a poll with sign-in, and a dated post written in markdown.

Check a folder before pinning it:

```
python3 -m corkboard check night-poll
```

It loads the folder exactly as the host would, prints what would be published,
and exits non-zero on any problem.

## The manifest

```json
{
  "title": "Which night for the next session?",
  "description": "Pick every night you can make",
  "read": "code",
  "code": "something-long",
  "write": "signin",
  "listed": false,
  "expires": "2027-01-10",
  "collections": { }
}
```

| Key | Values | Default |
|---|---|---|
| `title` | 1 to 80 characters, required | |
| `description` | up to 200 characters | empty |
| `read` | `public`: anyone. `code`: anyone who enters the code. `people`: only accounts an admin has given access | `public` |
| `code` | 6 to 128 characters. Required with `read: code`, refused otherwise | |
| `write` | `none`: nobody. `signin`: any signed-in person who can read the pin. `people`: only accounts an admin has let write | `none` |
| `listed` | `true` shows the title and description on the board's index, to everyone | `false` |
| `expires` | `YYYY-MM-DD`. After that day (UTC) nothing can be added, changed or removed | never |
| `published` | `YYYY-MM-DD`, a calendar date, which may be in the future. Shown as given beside the title on the index and under it on a markdown page | none |
| `sandbox` | `true` for a page made elsewhere, served outside the site; see below. Needs `write: none` and no collections | `false` |
| `collections` | the data the pin stores, below | none |

Unknown or repeated keys are refused. `write: signin` and `write: people` need
at least one collection.

The index lists pins with a `published` date first, newest first, then the
rest by title; pins of the same date go by title. Only a `listed` pin is on
the index, whatever its date. A date of the wrong shape, such as `2026-8-9`,
or one not on the calendar, such as `2026-02-30`, is refused.

The combinations of `read` and `write`:

| `read` | `write` | What it is |
|---|---|---|
| `public` | `none` | A public page |
| `code` | `none` | A private page, read only |
| `public` | `signin` | Open to view; sign in to take part |
| `code` | `signin` | Code to get in; sign in to take part |
| `people` | `none` | A private page for named people, read only |
| `people` | `signin` | Named people only, who may also take part |
| any | `people` | Read as its `read` says; only named people take part |

`write: people` works with any `read`: a public page a few people post to, a
page behind a code where only named accounts add entries, or a private page
with fewer writers than readers. Nobody writes without an account, whatever
the settings: there is no way to let everyone, or everyone with the code,
add entries.

A code lets in anyone who has it. `people` lets in one account at a time: the
board's admin gives and takes back access at `/_host/people`, choosing from the
accounts that have signed in. A pin behind a code has such a list as well: a
person can be put on it without being told the code, and anyone who enters the
code while signed in joins it. The list is not part of the pin's folder and
survives replacing it and changing its code.

## A page made elsewhere

A page that was not written for the board, such as a single file a tool or an
assistant produced with its script and styles written into it, cannot be an
ordinary pin. The board runs only the script in a pin's own files, and it
trusts that script with the standing of every visitor who opens the page. Set
`sandbox` for such a page instead:

```json
{ "title": "Timeline", "sandbox": true, "read": "code", "code": "something-long" }
```

The board serves each file of a sandboxed pin unchanged and tells the browser
to treat it as belonging to no site. The page may run any script and style
written into it. It has no sign-in, no cookie and no storage, and it can
neither read nor change anything on the board. It takes no entries: `write`
stays `none` and collections are refused.

What follows from that:

- **Each page is one file.** A sandboxed page can load nothing from any
  address, the board's included: no script, style sheet, image, font or frame,
  its own or another site's. Write libraries and images into the page. `check`
  lists what the page's tags and style sheets ask for. It is a help, not a
  proof: it does not see what a script fetches while it runs.
- **Pages link to each other in the ordinary way**, behind a code as well. A
  page cannot show another inside a frame, and a link that opens a new tab
  does nothing.
- **The client script is not available**, and the page cannot know who is
  looking at it.
- **The board's theme comes as a copy.** A link to `/_host/theme.css` is
  blocked like any other address, and the page shows unstyled. To look like
  the rest of the board, write the whole of
  [`theme.css`](../corkboard/assets/theme.css) into the page, in a `<style>`
  element before the page's own styles. The theme loads nothing, so a copy
  works. It is a copy: it does not follow a later change to the board's theme
  until the page is copied into again. `check` refuses a sandboxed page that
  links the theme and says to do this instead; `put` runs the same check.
- **A page can still save a file it makes**, such as a chart as an image.
- **The code prompt is the board's own page.** It is shown before a sandboxed
  page is served, as for any pin behind a code.

What the sandbox does, and what it does not:

- **It keeps the page from acting as the visitor.** Nothing the page does
  reaches the board with the visitor's sign-in or access, and it can read no
  reply from the board. This was measured in Chromium; other browsers follow
  the same rules but were not tried.
- **It does not keep the page's content from the page's own script.** That
  script can send what is in the page to another address, by moving the browser
  there or without any visible sign. A page whose content is private should
  come from something you trust.
- **It does not give the page an address of its own.** A sandboxed page is on
  the board's hostname. Its script can change the path shown in the address
  bar to another pin's and draw anything there, a copy of the board's code
  prompt included, and a code typed into such a copy is the page's to send
  away. Pin only pages whose source you trust not to do that. A board that
  takes pages from sources it does not trust should give them a hostname of
  their own.

## Collections

A collection is a named list of records with declared fields. Names use
`a-z`, `0-9` and `_`, start with a letter, and cannot be `state`. A pin has at
most 8 collections, 1,000 records in all, and 1 MiB of record data in all.

```json
"collections": {
  "tables": {
    "max": 20,
    "unique": ["date"],
    "fields": {
      "gm":    {"type": "text", "max": 40, "required": true, "label": "GM name"},
      "date":  {"type": "choice", "values": ["2026-12-06", "2026-12-13"], "label": "Date"},
      "start": {"type": "time", "label": "Start"},
      "seats": {"type": "int", "min": 1, "max": 12, "required": true, "label": "Seats"}
    }
  },
  "players": {
    "parent": "tables",
    "max_per_parent": {"field": "seats"},
    "unique_in_parent": ["name"],
    "one_per_user": true,
    "fields": {
      "name": {"type": "text", "max": 40, "required": true, "label": "Your name"},
      "note": {"type": "text", "max": 200, "label": "Note"}
    }
  }
}
```

| Collection key | Meaning | Default |
|---|---|---|
| `fields` | 1 to 32 fields, required | |
| `max` | most records the collection may hold, up to 1,000 | 1000 |
| `one_per_user` | each person may hold one record; in a collection with a parent, one per parent | `false` |
| `unique` | fields whose value may appear once in the collection | none |
| `parent` | another collection; every record then belongs to one record of it | none |
| `max_per_parent` | most records under one parent: a number, or `{"field": "seats"}` to read it from a whole-number field of the parent | no limit |
| `unique_in_parent` | fields whose value may appear once among records of the same parent | none |

Uniqueness ignores case and width. Empty values never clash. A parent's
capacity field cannot be edited below the number already taken; if that field
is left empty there is no limit, so mark it `required` when every parent must
have one.

| Field type | Extra keys | Stored as |
|---|---|---|
| `text` | `max` (1 to 4000, default 200), `multiline` | text, cleaned; empty becomes null |
| `int` | `min`, `max` (default 0 to 1,000,000) | whole number |
| `bool` | | true or false; `required` means it must be true |
| `choice` | `values`: 1 to 100 distinct texts | one of them |
| `date` | | `YYYY-MM-DD` |
| `time` | | `HH:MM`, 24-hour |

Every field also takes `label` (the wording shown on a generated form; default
the field's name) and `required`. There are no patterns or custom rules: what
these keys cannot express, the host does not enforce.

Text is cleaned before it is stored: control characters, direction overrides,
zero-width and other unseen characters are removed, and runs of spaces
collapse.

## Who may change what

- Anyone signed in may add a record, within the limits above.
- A record's owner may edit or remove it.
- The owner of a parent record may remove records under it (a game's host can
  remove a player), but not edit them.
- The host's configured admins may edit or remove anything.
- Removing a record removes everything under it.

## The page

The host sends a strict content policy with every reply except the files of a
sandboxed pin. An ordinary pin's page must work within it:

- No inline scripts and no inline styles: no `<script>` with code in it, no
  `onclick=`, no `style=` attribute, no `<style>` block. Use files in `www/`.
- Nothing from another site: no CDN scripts, fonts or images. Ship what the
  page uses in `www/`. Images may also be `data:` addresses.
- The page cannot be framed, and cannot submit a form to another site.

Served file types: html, css, js, json, txt, svg, png, jpg, gif, webp, ico,
woff2, and `.md`, which is served rendered as a page: see
[Markdown pages](#markdown-pages). At most 200 files of at most 5 MiB each,
markdown pages included. Hidden files, links and other types are skipped;
`check` says which. File names use letters, digits, `.`,
`_` and `-`. Nothing outside `www/` is ever served, including `app.json`.

Link to the pin's own files with relative addresses (`style.css`, not
`/style.css`): the pin lives under `/<name>/`.

## The look

The board serves its own theme, and a page takes it with one line in its
`<head>`, before any stylesheet of the pin's own:

```html
<link rel="stylesheet" href="/_host/theme.css">
<link rel="stylesheet" href="style.css">
```

For most pages that line is all the styling there is. The theme uses the
Gruvbox colours, light or dark as the visitor's system asks, and system fonts
only, so it loads nothing and fits the content policy above. The board's own
pages (the index, the code prompt, sign-in, People) use it as well, so a pin
that links it looks like the board around it.

It styles what a page is made of: headings, paragraphs, lists, links, tables,
code, inputs, selects, text areas and buttons, and everything the client
script builds. A form's submit button takes the accent colour; other buttons
are plain. A few class names are there for a pin to use: `cb-card` for a
raised box, `cb-muted` for quieter text, `cb-primary` for a button that is the
main action without being a submit button, and `cb-remove` for one that takes
something away.

A pin's own `style.css` is for layout. Give colours, sizes and fonts through
the theme's variables rather than as values, so that the page keeps following
the visitor's light or dark setting and any later change to the theme:

| Variables | For |
|---|---|
| `--cb-surface`, `--cb-surface-raised`, `--cb-field` | the page, raised boxes, the inside of inputs |
| `--cb-text`, `--cb-muted` | text, quieter text |
| `--cb-accent`, `--cb-on-accent` | the main action and text that stands out; text on the accent |
| `--cb-link`, `--cb-focus` | links; the focus ring |
| `--cb-danger`, `--cb-success` | problems and removals; what is done or open |
| `--cb-border`, `--cb-control-border` | dividers; the edge of a control |
| `--cb-font-sans`, `--cb-font-mono` | the two type families |
| `--cb-size-sm` to `--cb-size-2xl` | type sizes, 0.875rem to 2rem |
| `--cb-space-1` to `--cb-space-7` | spacing, 0.25rem to 3rem |
| `--cb-measure` | the width of the page, 44rem |

```css
:root { --cb-measure: 60rem; }        /* a wider page */
.note { color: var(--cb-muted); margin-top: var(--cb-space-4); }
```

In both schemes every text colour reaches 4.5:1 against the page and against
a raised box, and control edges and the focus ring reach 3:1. A colour a pin
sets itself is the pin's own to check.

`check` says whether a pin takes the theme, with a line such as
`theme: the board's, linked by 1 of 1 page(s)`. An address under `/_host/`
that the board does not serve, such as a misspelt theme link, is a problem:
`check` refuses the folder and `put` does not place it. A pin that links
nothing of the board's keeps its own look, which is allowed.

A sandboxed page cannot link the theme and carries a copy of it instead: see
[A page made elsewhere](#a-page-made-elsewhere).

## Markdown pages

A file `www/x.md` is a page written in markdown. The board renders it and
serves it at the address `www/x.html` would have: `www/index.md` is the pin's
front page, `www/notes/more.md` is served as `notes/more.html`. The `.md` file
itself is never served. A folder holding both `x.md` and `x.html` is refused,
and so is one holding two pages for the same address.

```
post/
  app.json          title, description, published
  www/
    index.md        the page, in markdown
    photo.jpg       an image the page shows
```

The page's title, description and date come from `app.json` and from nowhere
else. Other facts about the page, such as its kind or its tags, go in
[frontmatter](#frontmatter), which the board reads and does not show.

The board writes the whole page: the pin's title as its heading, the
`published` date under it when there is one, the rendered body, and a link
back to the board's index. It links the board's theme and nothing else, and
has no script and no inline style, so it fits the content policy unchanged.
Start the body's own headings at `##`: a `#` heading is a second top-level
heading under the title.

It is rendered when the board loads the pin, which it does on the first
request after the folder changes, and kept with the pin until the next change;
it is not rendered on every request. Who may read it is the pin's own rule,
as for its files: a page behind a code or a list of people is no more
reachable rendered than the files beside it.

A sandboxed pin's markdown is not rendered: `check` refuses a sandboxed pin
holding a `.md` file.

### Frontmatter

A markdown page may open with a block of facts about itself, which the board
reads and does not show. The page's first line is `---`, then one `key: value`
per line, then a line that is only `---`:

```
---
kind: essay
tags: ai, writing, essay
---

## The page starts here
```

The fields are kept with the page. They are not on the rendered page, which is
exactly what it would be without the block. They are in the board's
[listing](#the-listing-of-pins), for a page of your own to build an index
from, when the pin is listed and anyone may read it.

The format is small on purpose, because the board has no YAML reader:

- The block is at the very top: the first line is `---`, with nothing before
  it. A byte-order mark and Windows line endings are fine. A page that begins
  with a rule writes a blank line or `***` first.
- A key is lowercase letters, digits, `-` and `_`, starts with a letter, is at
  most 32 characters, and is written once. The colon comes right after it.
- A value is the rest of the line, trimmed. One pair of matching quotes around
  it, single or double, is removed, and the text inside is trimmed again. It
  is at most 200 characters, is not empty, and is one line of plain text: no
  control characters, and it does not start with `[` or `{`, because a list or
  a mapping is not a field. Write several tags as one comma-separated value.
- At most 12 fields. Blank lines inside the block are ignored.
- `title`, `description` and `published` are not fields: they belong in
  `app.json`, and a block that uses one is refused.

A value is text, never markup. A value such as `<script>` is kept as those
characters and shown nowhere; whatever reads the listing must treat it as text
too (`textContent`, not `innerHTML`).

`check` refuses a block that is not what the board reads, and names each line:
a bad or repeated key, an empty or too long value, a list or mapping, a
thirteenth field, a key that belongs in `app.json` (the message says so), or a
block with no closing `---`. `check` prints the fields of a page it accepts:
`field: www/index.md: kind = essay`. Every markdown page is read this way, but
only the front page's, `www/index.md`, goes in the listing.

### What is rendered

As [CommonMark](https://spec.commonmark.org/) has them:

- paragraphs, and hard line breaks: two spaces or a `\` at the end of a line
- headings written `#` to `######`
- emphasis and strong emphasis, with `*` or `_`
- code in a line, between backticks, and fenced code blocks between lines of
  three backticks or tildes; the word after the opening fence is dropped, so
  code is not highlighted
- links, `[text](address "title")`, and images, `![description](address)`
- bullet and numbered lists, and one list inside another
- blockquotes, three deep at most
- rules: `---`, `***` or `___` on a line of their own, after a blank line
- backslash escapes, such as `\*` for an asterisk
- HTML comments, `<!-- ... -->`, which are left out of the page

And abbreviations, which CommonMark does not have:

```
The BBSes are gone.

*[BBSes]: Bulletin Board Systems
```

A definition line is left out of the page, and every use of the word on the
page, as a whole word, shows its meaning when pointed at: before or after the
definition, in headings and link text, but not inside code or an image's
description. At most 100 per page; a word of at most 64 characters, a meaning
of at most 200. A word defined twice takes the later meaning.

A post's closing photo and line are plain markdown at the end of the page:

```
![The harbour at dusk](harbour.jpg)

*Until next time.*
```

### What is not rendered

Each of these shows as the text written, never as markup, and `check` refuses
the page and names the line:

- raw HTML, such as `<b>` or `<div>`: shown as text, never passed through
- tables, footnotes and reference-style links (`[text][label]`)
- attribute lists: `{: ...}`, or `{#id ...}` or `{.class ...}`, on one line,
  of any length
- definition lists: a line starting `: ` under a term line, or after a blank
  line that follows a paragraph
- autolinks such as `<https://example.org>`: write `[text](address)`
- headings underlined with `===` or `---` (the `---` line becomes a rule)
- code indented by four spaces: fence it
- character references such as `&amp;` or `&#169;`: write the character
- a list inside a list inside a list: the third level shows as text in the
  item above; a fourth `>`: the deeper quote marker shows as text
- an HTML comment that is not closed, which hides the rest of the page, and
  text after `-->` on the comment's last line, which is left out

### Addresses

A link may go to `http:`, `https:` or `mailto:`, to a path on this site
(`/other-pin/`), or to a relative address inside the pin (`notes.html`,
`img/a.png`), written as the path the board serves. An image may use the same,
except `mailto:`. Anything else is shown as the text written and refused by
`check`: `javascript:`, `data:` and every other scheme, an address starting
`//`, one holding a backslash, a control character or a character reference,
a relative path with a `.` or `..` segment (`./a.png`, `img/../a.png`), an
empty segment (`img//a.png`) or a trailing slash (`a.png/`), and a relative
path that holds a `%`. The board serves exactly the path it is asked for and
decodes nothing, so `%61.png` asks for a file named `%61.png`, not `a.png`,
and `a.png/` is a 404: write the path itself. (An address that is only a
`#fragment` or a `?query` stays on the page, and either may hold a `%`.)

An image shows a file in the pin's folder as it is; the board resizes nothing.
`check` refuses a page whose image names a file the pin does not serve. An
image from another site is rendered but does not load, because the content
policy loads images only from the board: put the file in the pin.

### Limits

A page is at most 256 KiB as written and 2 MiB as served, which counts the
whole page: the rendered body and the title, date and link the board writes
around it. A pin's markdown pages together are at most 1 MiB as written and
4 MiB as served. A page over its limit, or not UTF-8, is not rendered, and
`check` refuses it. Containers nest as said above and emphasis 16 deep; deeper
emphasis shows its asterisks. Where a page's links and emphasis would take
unusual work to read, the rest of that paragraph shows as written and `check`
says so. The board's tests render pages built to be slow, at the size limit,
and fail if one takes more than a second; that is a test, not a promise about
every page. Pages render one at a time across the board.

### A folder placed without `check`

`put` runs `check` and does not place a folder with a problem. A folder that
reaches the board another way, such as one copied into its `apps/` directory,
is not checked, and the board serves what it made of each page:

- Everything listed under *What is not rendered* and *Addresses* is served as
  the text written, and nothing is passed through as markup. Two of them also
  leave text out: an HTML comment that is not closed hides every line from the
  comment to the end of the page, and text after `-->` on a comment's last line
  is dropped. A reader of the page is not told about either.
- An image from another site is served as an image the browser will not load.
  An image that names a file the pin does not serve is served as an image that
  does not show.
- A page that is not UTF-8, is over a limit above, or is in a sandboxed pin is
  not served: its address answers 404 and the board logs why. If that is
  `index.md` and the pin has no `index.html`, the pin does not load.
- Two pages for one address, or a pin whose markdown is over the totals above,
  stop the whole pin loading.
- A page whose frontmatter block is not what the board reads loads and is
  served, with the block shown as the text written, like any other construct
  that is not rendered, and it gives no fields: the listing has `{}` for the
  pin. A block that is never closed is the same: the page is served from its
  first line as written, and the listing has no fields for it.

### What `check` says

```
published: 2026-12-01
page:      www/index.md, served as index.html: 3 headings, 7 paragraphs, 2 links, 1 image, ...
field:     www/index.md: kind = essay
listing:   the fields of www/index.md are in /_host/pins.json
```

The `listing:` line says where a pin's fields go: `not listed, so nothing of
this pin is in /_host/pins.json`, `listed, but read is code` (or `people`)
`: its fields are left out`, or `listed, but only the fields of www/index.md
are in /_host/pins.json` when only another page has fields. It is not printed
for a pin with no fields. A block that is not what the board reads is a
problem:

```
PROBLEM: www/index.md: the frontmatter block is not what the board reads
  line 3: the key 'Gptzero' is not allowed: a key is lowercase letters, ...
  line 5: the value of kind is empty
not ready to pin
```

and, for a page with something it will not render:

```
PROBLEM: www/index.md: these parts will not render as markdown
  line 12: raw HTML is not supported and shows as text: '<b>'
  line 20: a table is not supported and shows as text
not ready to pin
```

## The listing of pins

The board serves its index page as data too, at `/_host/pins.json`: the pins
the index lists, in the index's order (dated pins newest first, then the rest
by title), each with the fields of its front page. It is for a page of your own
to build an index of posts from, or for a script that builds one.

```
GET /_host/pins.json
```

```json
{"pins": [
  {"name": "post",
   "url": "https://board.example/post/",
   "title": "Example post",
   "description": "A page written in markdown, with a publish date: the board renders it",
   "published": "2026-12-01",
   "access": "public",
   "fields": {"kind": "example", "tags": "markdown, frontmatter"}}
]}
```

- It answers `GET` and `HEAD` with `application/json; charset=utf-8`, no cookie
  needed, and the index page's cache rule (`no-store`). Another method gets
  `405`. A query string is ignored; `/_host/pins.json/` is not found.
- It lists exactly the pins the index lists, `listed` true and loading, and
  reveals nothing about a pin the index does not: an unlisted pin never
  appears, whatever its fields. A signed-in visitor and an admin get the same
  document as anyone.
- `url` is the pin's address under the board's `public_url`; a board with no
  public address configured gives the path, `/post/`, instead. `published` is
  the date or `null`. `access` is `public`, `code` or `people`, which is what
  the index's badge says.
- `fields` is the frontmatter of the pin's front page, `www/index.md`, keys and
  values as written, in the order written. It is given only for a pin anyone
  may read. For a listed pin behind a code or a people list it is `{}`, because
  frontmatter is page content and the index shows only the title and
  description of such a pin. A pin with no markdown front page, a sandboxed
  pin, and a pin whose front page has frontmatter that is not what the board
  reads, also give `{}`.
- Every value is text. Titles and descriptions come from `app.json` and fields
  from frontmatter, and neither is checked for markup, so a page that builds
  HTML from the listing must set text, not HTML.
- No cross-origin header is sent. The listing is for pages on the board's own
  address and for a script that fetches it; another site's page cannot read it
  from a browser.

The document is built when pins are loaded or reloaded and kept until a listed
pin is loaded again, added, removed or changed; a request builds nothing. Its
size is bounded by the limits on a pin. One entry is at most 11.6 KB, reached
by a pin with an 80-character title, a 200-character description, twelve fields
of 200 characters each, every character four bytes of UTF-8, and a 265-character
public address. A typical entry is a few hundred bytes. The board does not
limit how many pins it holds, any more than the index does, so the document is
at most that times the number of listed pins: a hundred of the largest would be
about 1.2 MB.

## The client script

A page that shows or collects data imports one module from the host:

```html
<script type="module" src="app.js"></script>
```

```js
import { host } from "/_host/client.js";

host.onState((state) => {
  // draw the whole page from state, every time
});
```

`state` holds:

| | |
|---|---|
| `state.app` | the manifest, without the code |
| `state.me` | `{id, name}`, or `null` when nobody is signed in |
| `state.can_write` | whether this visitor is allowed to add records: signed in, on a pin that takes entries, and named for it where the pin has `write: people`. On such a pin show the form by this, not by `state.me`, or a signed-in reader gets a form the host then refuses. It does not say there is room. A page that should hide its form when a collection is full compares the number of records with `state.app.collections.<name>.max` itself; otherwise the host refuses with "This list is full." |
| `state.providers` | `[{name, label}]`: the ways to sign in |
| `state.records` | `{collection: [record, ...]}`, oldest first |

and each record: `id`, `data` (one entry per field), `owner`, `owner_name`,
`mine` (true for the visitor's own), `parent`, `created`, `updated`.

| Call | Gives |
|---|---|
| `host.onState(fn)` | calls `fn(state)` now and whenever the state changes. The host is asked again after every change made here and every 30 s while the page is visible; `fn` is not called when the answer is the same |
| `host.form(collection, {record, parent, submitLabel, defaults, fixed})` | a `<form>` built from the fields. With `record` it edits that record; without, it adds one (under `parent`, for a child collection). Asking again returns the same element, so redrawing does not lose what is being typed. `defaults` gives a new entry's form its starting values, as `{field: value}`. `fixed` gives values the page decides, as `{field: value}`: each is set on every call and sent with the rest, and its field is left out of the form |
| `host.removeButton(collection, record, label)` | a button that asks once more, then removes: the first click changes its wording to "Really remove?" for four seconds, and a second click within that time removes |
| `host.signInPrompt(text)` | a paragraph of links, one per provider. Signing in comes back to the address in view, its `#` part included |
| `host.signOutButton(label)` | a button that signs out and reloads. On a pin behind a code the visitor then sees the code prompt again: signing out also ends that browser's access to the pins the account holds |
| `host.create(collection, data, parent)`, `host.edit(collection, id, data)`, `host.remove(collection, id)`, `host.refresh()` | the same operations as promises; a refusal rejects with an `Error` whose `message` is fit to show |
| `host.node(tag, text, attributes)` | an element whose content is set as text. `text` may be left out; `attributes` is an object of HTML attribute names, such as `{class: "veg", href: "..."}` |

Generated elements carry classes for styling: `cb-form`, `cb-field`,
`cb-text`, `cb-bool` (one per field type), `cb-problem`, `cb-remove`,
`cb-signin`, `cb-provider`, `cb-signout`. Each control in a form carries its
field's name, so `form.elements.namedItem("date")` finds it.

### Rules for the page's script

- Draw from `state` in the `onState` callback and nowhere else; it is called
  again whenever anything changes. Redraw by putting the same forms back: the
  field somebody is typing in keeps its text and the cursor.
- `onState` is not a clock. A page whose wording depends on the time of day
  keeps a timer of its own and redraws from `host.state`.
- Put visitor-supplied values on the page as text: `textContent`, or
  `host.node`. Never `innerHTML`. The client itself never builds markup from
  data, so a page that follows this cannot be made to show a visitor's input
  as anything but text.
- Show `state.me ? ... : host.signInPrompt()` where signing in is needed.
- Do not store anything secret in the page or its files. Everyone who can read
  the pin can read all of `www/`.

A complete script, from `examples/night-poll`:

```js
import { host } from "/_host/client.js";

const tally = document.querySelector("#tally");
const mine = document.querySelector("#mine");

host.onState((state) => {
  const answers = state.records.answers;
  const fields = state.app.collections.answers.fields;

  tally.replaceChildren(...["fri", "sat", "sun"].map((night) => {
    const yes = answers.filter((answer) => answer.data[night]);
    const names = yes.map((answer) => answer.owner_name || "someone").join(", ");
    return host.node("li", `${fields[night].label}: ${yes.length}${names ? ` (${names})` : ""}`);
  }));

  if (!state.me) {
    mine.replaceChildren(host.signInPrompt());
    return;
  }
  const own = answers.find((answer) => answer.mine);
  const parts = [host.node("h2", `Your answer, ${state.me.name}`), host.form("answers", { record: own })];
  if (own) parts.push(host.removeButton("answers", own, "Withdraw my answer"));
  parts.push(host.signOutButton());
  mine.replaceChildren(...parts);
});
```

## Pinning, changing and unpinning

Pinning is placing the folder in the board's apps directory, by whatever means
reaches it. `python3 -m corkboard put FOLDER` does it for a board on this
machine or one reached over ssh: it checks the folder, sends `app.json` and
`www/`, and renames them into place whole, keeping the version it replaces.
The board is named by `--to` or by the environment variable `CORKBOARD_BOARD`,
never by the pin. The host notices within a second; nothing restarts.

- **Before pinning**, run `check`. Where the board's data directory is at hand,
  add `--data DIR`: it also says whether records already collected still fit a
  changed manifest. Tightening a rule under existing records leaves them
  shown but unable to be saved again.
- **Changing a pin** is replacing its folder, whole. A pin is served as its
  folder stands: new files beside the old manifest are served as the old
  manifest says, which matters most when an ordinary pin becomes a sandboxed
  one. Records are kept; they live in
  the data directory, not in the folder. Changing `code` turns away every
  browser that only holds the old code, until the new one is entered there.
  People on the pin's list keep their access, and that includes everyone who
  entered a code while signed in.
- **Unpinning** is removing the folder from the apps directory. Its records
  stay in `<data>/<name>/app.db` until that is removed too, and its list of
  people stays until an admin clears it at `/_host/people`.
- A pin that cannot be loaded answers 503 and the reason is in the host's log;
  the other pins are unaffected.
