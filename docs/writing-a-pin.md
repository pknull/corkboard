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
| `source` | 1 to 1024 characters of plain text: where the pin is edited. Kept on the board and never sent to a visitor; see [Where a pin came from](#where-a-pin-came-from) | filled in by `put` |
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
  the rest of the board, write the whole of the file
  [`theme.css`](../corkboard/assets/theme.css) into the page, in a `<style>`
  element before the page's own styles. Copy the file, not what the board
  serves at `/_host/theme.css`, which has the font rules in front of it. The
  file loads nothing, so a copy works. It gets the colours, sizes, spacing and
  detail, but not the board's fonts: its type is the next face of each stack
  that the visitor's machine has (the board's own family if it is installed
  there, otherwise a system serif, sans and mono), so lines may break in
  other places than on the board. It is a copy: it does not follow a later
  change to the board's theme until the page is copied into again. `check`
  refuses a sandboxed page that links the theme and says to do this instead;
  `put` runs the same check.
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

A hand-written HTML page can include the board's header. Place this comment
where the header belongs in the document body:

```html
<!-- corkboard:header -->
```

An ordinary pin gets the same header as a Markdown pin, including the `app.json`
title and description, and the visitor's account controls. Link `/_host/theme.css`
for the board's styling. A sandboxed pin gets a self-contained Corkboard navigation
bar and, for a named-account pin, the Sign out confirmation link. Its own title
and content belong to the page. The board fills the first include comment in the
body, outside scripts, templates, and embedded content. Other HTML bytes are served
as written.
An HTML pin can also link to `/_host/signout?next=/my-pin/`. It opens a board
page where the visitor can confirm sign-out or return to the pin. This link
also works on sandboxed pins.

## The look

The board serves its own theme, and a page takes it with one line in its
`<head>`, before any stylesheet of the pin's own:

```html
<link rel="stylesheet" href="/_host/theme.css">
<link rel="stylesheet" href="style.css">
```

For most pages that line is all the styling there is. The theme uses the
Gruvbox colours, light or dark as the visitor's system asks, and three typefaces
that the board serves itself, so it loads nothing from anywhere else and fits
the content policy above. The board's own pages (the index, the code prompt,
sign-in, People) use it as well, so a pin that links it looks like the board
around it.

It styles what a page is made of: headings, paragraphs, lists, links, tables,
code, inputs, selects, text areas and buttons, and everything the client
script builds. Links are written in the text colour with a line in the accent
under them. A form's submit button takes the accent colour; other buttons are
plain. A few class names are there for a pin to use: `cb-card` for a raised
box, `cb-muted` for quieter text, `cb-primary` for a button that is the main
action without being a submit button, and `cb-remove` for one that takes
something away.

### Type

| For | Variable | Face |
|---|---|---|
| body text | `--cb-font-serif` | Source Serif 4, upright and italic |
| headings, table headings, controls | `--cb-font-sans` | IBM Plex Sans |
| code; a markdown page's date, a table's caption, the names of the client script's form fields, the link back | `--cb-font-mono` | JetBrains Mono |

A markdown page's date, a caption and the form fields' names are small, spaced
capitals, as are the index's dates and access marks. Submit buttons,
`cb-primary`, `cb-remove`, the sign-in links and the sign-out button are set in
spaced capitals in the sans.

The body is 17px at the browser's usual setting, with a line height of 1.65.
A heading or a control takes the sans whatever the body is set in; a pin that
wants another face for them names it in a rule for them. A pin that wants its
body text in the sans writes `body { font-family: var(--cb-font-sans); }`.

The fonts are Latin subsets, served under `/_host/fonts/` and fetched only when
a page needs them. Text shows at once in the next face of the variable's stack
and changes when the font arrives (`font-display: swap`); a character the
subset lacks comes from that next face too. Italic in the sans or mono, and bold
italic in the serif, are made by the browser. A font's address carries a digest
of its file and changes with the board, so do not write one into a pin: use the
variables, or the family name. The fonts are under the SIL Open Font License
1.1; their notice is in
[`corkboard/assets/fonts/NOTICE`](../corkboard/assets/fonts/NOTICE).

A pin's own `style.css` is for layout. Give colours, sizes and fonts through
the theme's variables rather than as values, so that the page keeps following
the visitor's light or dark setting and any later change to the theme:

| Variables | For |
|---|---|
| `--cb-surface`, `--cb-surface-raised`, `--cb-field` | the page, raised boxes, the inside of inputs |
| `--cb-text`, `--cb-muted` | text, quieter text |
| `--cb-accent`, `--cb-on-accent` | the main action, the line under a link and text that stands out (red); text on the accent |
| `--cb-link`, `--cb-focus` | a link's text (the text colour); the focus ring (red) |
| `--cb-danger`, `--cb-success` | problems and removals; what is done or open |
| `--cb-border`, `--cb-control-border` | dividers; the edge of a control |
| `--cb-font-serif`, `--cb-font-sans`, `--cb-font-mono` | the three type families |
| `--cb-size-sm` to `--cb-size-2xl` | type sizes, 0.875rem to 2.25rem; `--cb-size-base` is 1.0625rem |
| `--cb-leading`, `--cb-leading-tight` | line height of text, of headings |
| `--cb-radius` | the corners of boxes and controls |
| `--cb-space-1` to `--cb-space-7` | spacing, 0.25rem to 3rem |
| `--cb-measure` | the width of the page, 44rem |

```css
:root { --cb-measure: 60rem; }        /* a wider page */
.note { color: var(--cb-muted); margin-top: var(--cb-space-4); }
```

In both schemes every text colour reaches 4.5:1 against the page and against
a raised box, and control edges and the focus ring reach 3:1. A colour a pin
sets itself is the pin's own to check. `--cb-link` is the text colour, so a pin
that uses it to set something apart from the text should use another variable;
a link is told apart by its underline. `--cb-accent` and `--cb-danger` are both
red, the same red in the light scheme, so say a problem in words as well.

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

The board writes the whole page. The header puts a **Corkboard** link above
the pin's title, description, and `published` date, omitting an empty description
or date. On the right, **Sign in** lists the board's configured providers and
returns the visitor to the pin after sign-in. A signed-in visitor sees their
account name and **Sign out** there, and on the board index. The page takes
the board's theme and needs no script or inline style.
Start the body's own headings at `##`: a `#` heading is a second top-level
heading under the title.

It is rendered when the board loads the pin, which it does on the first
request after the folder changes, and kept with the pin until the next change;
each reply adds the account controls and optional referrer link to the kept page.
Who may read it is the pin's own rule,
as for its files: a page behind a code or a list of people is no more
reachable rendered than the files beside it.

A sandboxed pin's markdown is not rendered: `check` refuses a sandboxed pin
holding a `.md` file.

### The link back

The **Corkboard** link on every rendered Markdown page always opens the index.
The header can also offer a return to the referring page. The index offers
the same return link when it has a referrer. The request's `Referer` header
determines its destination.

| The request's `Referer` | On a markdown page | On the index |
|---|---|---|
| a page of another site | "Back to" and that site's host, to that address | the same |
| another page of this board | "Back", to that address | the same |
| none, or one that is not followed | Corkboard link only | no link |

"This board" is the host's `public_url`, or, when it has none, the name the
request was made to.

**How far back it goes is the referring browser's choice.** By default a
browser sends only the origin to another origin, so a visitor from another site
is usually returned to that site's front page, even when the two are
subdomains of one domain. The exact page arrives when the referring site asks
for it, for example with this on its link:

```html
<a href="https://board.example.org/post/" referrerpolicy="no-referrer-when-downgrade">the post</a>
```

A site that sends no referrer at all (`rel="noreferrer"`, or a
`Referrer-Policy` of `no-referrer`) gets no contextual return link, and in these cases the
board itself leaves the browser nothing to send:

- **Moving between pages of the board.** The board's own replies carry
  `Referrer-Policy: no-referrer`, so a pin opened from the index or from
  another pin shows the **Corkboard** link, and the index shows no link. "Back"
  appears only when a page asks the browser to send the address, such as a
  link in a hand-written HTML pin with `referrerpolicy="same-origin"`.
- **A link without the trailing slash.** `/post` redirects to `/post/`, and the
  redirect drops the referrer. Link to `/post/`.
- **Entering a code or signing in.** The prompt links to the board, and the
  rendered pin keeps its **Corkboard** link. A later visit from the other
  site, by a browser that may already read the page, is followed as usual.

The header is a stranger's text, so it is followed only when there is exactly
one, on a request with no fault in its headers, and it is an absolute `http` or
`https` address with a host and no user name or password, of at most 2,000
characters, all printable ASCII with no space, quote (`"` or `'`), `<`, `>` or
backslash (percent-encoded forms of these are fine and stay encoded), and not
the address of the page being served. The link is written again from the
address's scheme, host, port, path and query, without any `#` part and without
the scheme's own port. The label shows at most 60 characters of the host, its
end when it is longer. A link to another site carries `rel="noreferrer"`.

The host and port must be written as a browser writes them, the host by the
rule for a [`listing_origins`](#reading-it-from-another-site) entry: a DNS name of
lower-case letters, digits and hyphens in dot-separated labels (no empty label,
none starting or ending with a hyphen, no dot at the end, the last label not a
number, at most 253 characters; an international name in its `xn--` form), or
exactly `localhost`, `127.0.0.1` or `[::1]`; a port is 1 to 65535 with no
leading zero. Nothing is corrected: an upper-case host, any other IP address or
any other spelling counts as no referrer. A board reached by another IP address
therefore never shows "Back".

A referrer that is a page of this board is also not followed when its path has a
`.` or `..` segment in any spelling (`%2e` counts as a dot), an empty segment
(`//`) or an encoded backslash (`%5c`). It is the page being served when it has
that page's path and query once both addresses are in the same form: scheme and
host in lower case, the scheme's own port dropped, and a pin's name without its
slash read as `/name/` with no query, which is where the board redirects it.

Because the page now differs by who asks, every markdown page and the index say
`Vary: Referer`. A markdown page whose link follows the `Referer` is
`Cache-Control: private, no-cache`, so no shared cache keeps it; one with the
link to the index keeps its pin's rule (`no-cache` for a public pin,
`private, no-cache` otherwise), and the index stays `no-store`. A page's `ETag`
covers its link. The code prompt, the sign-in page, error pages and every other
reply have no such link.

### Frontmatter

A markdown page may open with a block of facts about itself, which the board
reads and does not show. The page's first line is `---`, then one field per
line, then a line that is only `---`:

```
---
kind: essay
gptzero: 91% collab
rating: 5
draft: false
tags:
  - essay
  - ai
  - tabletop
---

## The page starts here
```

The fields are kept with the page. They are not on the rendered page, which is
exactly what it would be without the block. They are in the board's
[listing](#the-listing-of-pins), for a page of your own to build an index
from, when the pin is listed.

**A listed pin's frontmatter is public.** Every pin the index lists gives the
fields of its front page in `/_host/pins.json`, which anyone can read with no
code and no sign-in, even when the page itself is behind a code or a list of
people. Frontmatter holds tags and the like, not content, so an author must not
put anything private in it. A pin that is not listed never appears in the
listing, and nothing of its frontmatter with it.

The format is small on purpose, because the board has no YAML reader:

- The block is at the very top: the first line is `---`, with nothing before
  it. A byte-order mark and Windows line endings are fine.
- **A page cannot begin with a horizontal rule written `---`.** A first line
  of `---` always opens a block, and a page whose block is not what the board
  reads is refused (see below). To begin a page with a rule, write `***` or
  `___`, or put text before it.
- The whole block, from the opening `---` through the closing `---`, is at
  most **4096 bytes** of UTF-8. A line break counts as one byte and a
  character as the bytes it takes (a four-byte character counts four), and
  trailing spaces on a fence line count. The board measures it before it reads
  any field, so a block over the limit is refused as one fault, on line 1,
  however it is written.
- A key is lowercase letters, digits, `-` and `_`, starts with a letter, is at
  most 32 characters, and is written once. The colon comes right after it.
- A value is one line of text, a number, `true` or `false`, or a list of
  those. All are described below.
- At most 12 fields; a list is one field. Blank lines inside the block are
  ignored.
- `title`, `description` and `published` are not fields: they belong in
  `app.json`, and a block that uses one is refused.

**Text.** The rest of the line, trimmed. One pair of matching quotes around it,
single or double, is removed, and the text inside is trimmed again. It is at
most 200 characters, is not empty, and is one line of plain text: no control
characters, and an unquoted text does not start with `{`, because a mapping is
not a field (`note: {a: b}` is refused; `note: "{a: b}"`, quoted, is the text
`{a: b}`). A colon inside it is part of it.

**A list.** A field may hold several entries, written in either of the usual
forms.

Inline, in brackets on the key's line:

```
tags: [essay, ai, tabletop]
```

As a block, the key with nothing after its colon, then one line for each
item: two or more spaces of indentation, `- `, and the item. This is the form
Obsidian writes:

```
tags:
  - essay
  - ai
  - tabletop
```

- In the listing a list is a JSON array, its items in the order written. An
  item loses surrounding whitespace, and one pair of matching quotes if it has
  them (and whitespace inside them). It is not empty and is at most 64
  characters. A list has at least one item and at most 32; `[]` is refused.
- **Quoting is how an item holds a comma or a bracket, and it is only that.**
  An item that starts with `'` or `"` runs to the next quote of the same
  kind, and the text between is the item, whatever it holds. There are no
  escapes: a backslash is an ordinary character, and an item that holds one
  kind of quote is written in the other (`"it's"`, `'say "hi"'`); one that
  holds both cannot be written. After the closing quote an inline item is
  followed by `,` or `]` and a block item by nothing. A quote that is not the
  first character of an item is an ordinary character.
- In the inline form a comma ends an item and `]` ends the list, so an item
  that holds `,`, `[` or `]` is quoted: `["a, b", "[c]"]`. In the block form
  an item may hold them unquoted, and only has to be quoted if it starts with
  one of the things below.
- Lists in lists, mappings and multi-line items are not read, and `check`
  names the line. An unquoted item that starts with `[`, `{` or `- `, one that
  contains `: ` or ends with `:` (it looks like `key: value`), a block item
  indented differently from the first, a line under the key that does not
  start with `- `, an inline list that does not close on its line, and text
  after the closing `]` are all refused. Quote an item to make it text:
  `- "Chapter 1: Start"`.
- An indented `- item` line is an item only under a key with nothing after its
  colon. Under another key, or after a field, it is refused: one key does not
  mix the inline and block forms, and a block list is indented with spaces, not
  a tab. The list ends at the next line that is not indented, or at the closing
  `---`.

**Numbers and booleans.** A value has a real JSON type, and the rule is the
author's: an unquoted number or boolean is one; to mean text, quote it.

- `true` and `false`, in lowercase and unquoted, are JSON booleans. `True`,
  `TRUE` and `Yes` are text.
- An unquoted value written like a JSON number without an exponent is a JSON
  number: an optional `-`, then `0` or a nonzero digit followed by digits, then
  optionally `.` and one or more digits, with at most 15 significant digits
  (leading zeros do not count). With no `.` it is an integer, otherwise a
  float. `rating: 5` is `5`, `rating: 5.0` is `5.0`, and `rating: -0` is `0`.
- A value that only looks numeric stays text, exactly as written: `007`, `+5`,
  `1e5`, `0x1F`, `.5`, `5.`, `1_000`, `1,000`, `NaN`, `Infinity`, and any
  number of 16 or more significant digits.
- A value in single or double quotes is always text: `rating: "5"` is `"5"`,
  and `draft: "true"` is `"true"`.
- **Nothing else is converted.** `null`, `~`, `yes`, `no`, `on`, `off` and
  dates such as `2026-12-02` are text, whereas full YAML reads some of them as
  null, booleans or dates. Frontmatter here is not YAML: a page's fields are
  read by the rules on this page and no others.
- The same rules apply to each item of a list: `[1, "2", true, three]` is
  `[1, "2", true, "three"]`.
- The listing writes a float the way Python's JSON encoder does, so
  `0.00001` is carried as `1e-05`: the same number. `check` prints it that
  way.

**A block that is not what the board reads refuses the whole page.** A page
whose first line is `---` and whose block has a bad line, a repeated or refused
key, no closing `---`, a value over its limit, too many fields, or more than
4096 bytes is treated as a pin with a broken `app.json` is: the pin does not
load, so it is not served (its address answers `503`), it is not on the index
or in the listing, and `check` refuses it with a problem that names the page
and the line. Nothing of the block is rendered into any page, so a value can
never turn up on the page as markup or text. This holds for every markdown page
of the pin, not only the front page, and for a folder placed without `check`
just as for one that was checked.

A value is text or data, never markup. A value such as `<script>` is kept as
those characters and shown nowhere; whatever reads the listing must treat it
as text too (`textContent`, not `innerHTML`).

`check` refuses a block that is not what the board reads, and names each line:
a bad or repeated key, an empty or too long value, a mapping, an empty list,
a list of more than 32 items, an item that is empty or over 64 characters, a
nested list, a thirteenth field, a key that belongs in `app.json` (the message
says so), or a block with no closing `---`. `check` prints the fields of a page
it accepts as the listing will carry them, text in quotes:
`field: www/index.md: rating = 5`, `kind = "essay"`,
`tags = ["essay", "ai", "tabletop"]`. Every markdown page is read this way, but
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

A page is at most 256 KiB as written and 2 MiB as stored after rendering,
including the header the board writes. The referrer link and account controls
are added to the response. A pin's markdown pages together are at most 1 MiB as written and
4 MiB after rendering. A page over its limit, or not UTF-8, is not rendered, and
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
- A page whose first line is `---` and whose frontmatter block is not what
  the board reads (including a block that is never closed, or over 4096 bytes)
  stops the whole pin loading, as a broken `app.json` does: the board logs
  `app NAME: not loaded: www/PAGE: ...` naming the page and the line, answers
  `503` at the pin's address, and leaves the pin off the index and the listing.
  Nothing of the block is served.

### What `check` says

```
published: 2026-12-01
page:      www/index.md, served as index.html: 3 headings, 7 paragraphs, 2 links, 1 image, ...
field:     www/index.md: kind = "essay"
field:     www/index.md: rating = 5
field:     www/index.md: tags = ["essay", "ai", "tabletop"]
listing:   the fields of www/index.md are in /_host/pins.json
```

The `listing:` line says where a pin's fields go: `not listed, so nothing of
this pin is in /_host/pins.json`, `the fields of www/index.md are in
/_host/pins.json, which anyone can read, though read is code: put nothing
private in them` (or `people`) for a listed pin that is not public, or `listed,
but only the fields of www/index.md are in /_host/pins.json` when only another
page has fields. It is not printed for a pin with no fields. A block that is
not what the board reads is a problem, and the only one `check` reports for
the pin, because the pin does not load: it names the first fault and says how
many more there are, so fix it and run `check` again:

```
PROBLEM: www/index.md: the frontmatter block that begins on line 1 is not what the board reads: line 3: the key 'Gptzero' is not allowed: a key is lowercase letters, ... (and 2 more); a page that opens with a horizontal rule must write it *** and not ---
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
   "fields": {"kind": "example", "minutes": 3, "tags": ["markdown", "frontmatter"]}}
]}
```

- It answers `GET` and `HEAD` with `application/json; charset=utf-8`, no cookie
  needed, and the index page's cache rule (`no-store`). Another method gets
  `405`. A query string is ignored; `/_host/pins.json/` is not found.
- It lists exactly the pins the index lists, `listed` true and loading, and
  reveals nothing about a pin the index does not: an unlisted pin never
  appears, whatever its fields. A signed-in visitor and an admin get the same
  document as anyone.
- `url` is the pin's address under the board's `public_url`, which the host's
  configuration holds to `https://host[:port]`: no user name or password, path,
  query or fragment, and at most 255 characters, or the board does not start.
  **When the host has no `public_url` configured, `url` is a path beginning
  with `/`, such as `/post/`, and not an absolute address.** The board never
  builds one from the `Host` or `X-Forwarded-Host` of a request. A page that
  needs absolute addresses asks the owner to configure `public_url`.
  `published` is the date or `null`. `access` is `public`, `code` or `people`, which is what
  the index's badge says.
- `fields` is the frontmatter of the pin's front page, `www/index.md`, keys as
  written, in the order written. **It is given for every pin the listing
  holds, whoever may read the pin**: a listed pin behind a code or a people
  list gives its fields exactly as a public one does, so do not put anything
  private in them. A pin with no markdown front page and a sandboxed pin
  give `{}`. A pin whose frontmatter is not what the board reads does not
  load, so it is not in the listing at all.
- A value is a JSON string, number, boolean or, for a list, an array of those,
  by the [rules above](#frontmatter): `rating: 5` is the number `5`,
  `rating: "5"` the string `"5"`, `draft: true` the boolean `true`, and
  `tags: [a, b]` the array `["a", "b"]`. NaN and Infinity never appear.
- Titles, descriptions and fields are not checked for markup, so a page that
  builds HTML from the listing must set text, not HTML.
- It is for pages on the board's own address and for a script that fetches it.
  By default it sends no cross-origin header, so a page on another site cannot
  read it from a browser; the owner can allow named sites to
  ([below](#reading-it-from-another-site)).

The document is serialised from the pins as they are loaded, and kept while the
same pins are listed in the same order at the same public address. The first
request after the board starts, and the first after a listed pin has been
added, removed, made listed or unlisted, or changed, serialises it again; every
other request is answered with the kept bytes. Serialising renders nothing. A
request does look at each pin's folder, as a request for the index does, and
loads one that has changed, rendering its markdown, as a request for that pin's
page would; so the request that first notices a change does that work, and the
later ones do not.

Its size follows from the limits on a pin. **One entry stays under 12 KiB**:
a 32-character name, an 80-character title and a 200-character description, a
public address of at most 255 characters, and the fields of a frontmatter block
of at most 4096 bytes, which JSON at most about doubles (a backslash is written
`\\`). The largest entry we have built is a little over 11,300 bytes, and it
takes control characters in the address and a block packed with backslashes to
get there. A typical entry is a few hundred bytes. The board does not limit how
many pins it holds, any more than the index does, so the document grows with
the number of listed pins: a hundred of the largest would be a little over
1 MB.

### Reading it from another site

A browser lets a page read another address only if that address says so. The
listing says so for the sites the board's owner names, and for no one else. In
`host.json`:

```json
{"public_url": "https://board.example", "listing_origins": ["https://example.org"]}
```

`listing_origins` is optional. **Absent or empty, the board sends no
cross-origin header at all**, which is how it behaved before. Otherwise:

- Each entry is an exact origin, written the way a browser writes the `Origin`
  header it sends, because that is what the board compares it with. Nothing is
  corrected for you: an entry a browser would spell differently is refused, and
  the board does not start. The scheme is `https`, or `http` only for
  `localhost`, `127.0.0.1` and `[::1]`. The host is either
  - a DNS name: lower-case letters, digits and hyphens in dot-separated labels,
    no empty label, no label starting or ending with a hyphen, no trailing dot,
    a last label that is not all digits, at most 253 characters; or
  - exactly one of `localhost`, `127.0.0.1` and `[::1]`.

  So `127.1`, `999.1.1.1`, the decimal, octal and hex spellings of an IPv4
  address, every other IP address, and any upper case (`Example.org`,
  `HTTPS://example.org`) are refused: a browser would send a different origin
  and the entry would never match. **A name with letters outside `a`-`z` must be
  given in its punycode form**, `https://xn--bcher-kva.example` and not
  `https://bücher.example`; a punycode label is accepted as written. After the
  host comes an optional port, 1 to 65535 with no leading zero, and not the one
  the scheme leaves out (`:443` for `https`, `:80` for `http`), which a browser
  never sends. Nothing else: no path (a single trailing slash is refused too, so
  there is one spelling), no user name or password, query or fragment, no
  wildcard of any kind, no `null`. At most 8 entries, each at most 255
  characters, no repeats. A bad entry stops the board starting, with a message
  that names `listing_origins` and the entry's number and does not repeat what
  it held. The start-up line in the log names the origins when there are any.
- **On a `GET` or `HEAD` of `/_host/pins.json`, and nowhere else:** when the
  request carries exactly one `Origin` header and it is equal, byte for byte, to
  a configured origin, the reply adds `Access-Control-Allow-Origin: <that
  origin>`. Nothing is folded or trimmed: a different case, a trailing dot or
  slash, another port or scheme, an origin that merely starts or ends like an
  allowed one (`https://example.org.evil.test`, `https://evilexample.org`),
  `null`, a list of origins or two `Origin` headers get no such header. Nor does
  a request the board's header parser found malformed (a header line without a
  colon, say, which can hide a second `Origin` after it): it is answered, but
  with no `Access-Control-Allow-Origin`.
- Whether the origin matches or not, the reply to a request for the listing
  carries `Vary: Origin` while `listing_origins` is non-empty, so a cache never
  hands one origin's answer to another.
- The board never sends `Access-Control-Allow-Origin: *`, never
  `Access-Control-Allow-Credentials`, and never an origin that is not in the
  list. The index page, a pin, sign-in, the data API, an error, a refused
  method, a `404` or `405` under `/_host/`: none of them gains a cross-origin
  header or varies by `Origin`.
- The document, its cache headers (`no-store`) and its content type are the same
  for every visitor and every origin.

**There is no preflight, and a plain `GET` needs none.** `OPTIONS` stays
refused (`405`), here as everywhere. A browser sends a preflight `OPTIONS` first
only when the request is not a simple one, and a plain `GET` is simple. What
decides it:

- **A plain `GET`, with only headers a browser sends without asking, needs no
  preflight.** That includes `Accept` (so `fetch(url, { headers: { Accept:
  "application/json" } })` is still a simple request) and the headers the
  browser adds itself.
- **A request header outside that set triggers a preflight, which the board
  refuses, and the read fails.** `Authorization`, `Content-Type:
  application/json` and a custom `X-...` are such headers.
- **A request made with credentials (`credentials: "include"`) is sent, with no
  preflight, but the page cannot read the response**, because the board never
  sends `Access-Control-Allow-Credentials` and the browser then withholds a
  credentialed response. The listing asks for no cookie anyway.

So fetch with a plain `GET`, no custom request headers and no credentials. Write
exactly this:

```js
const reply = await fetch("https://board.example/_host/pins.json");
const { pins } = await reply.json();
```

Three things are the reading site's to deal with:

- **Its own content policy must allow connecting to the board.** A site that
  sends a `Content-Security-Policy` with `connect-src` (or `default-src`) must
  list the board's address there, or the browser blocks the request before it is
  sent.
- **A visitor the board refuses gets no listing.** The board may be restricted
  by country, or otherwise, at a proxy in front of it, and it can be down. The
  browser then reports a network error to the script, and the reading page must
  have its own fallback: a short note, or a list kept on the page itself.
- **Only the listing is opened.** A pin, a pin's API and the sign-in pages stay
  unreadable from another origin. The listing is what any visitor can fetch with
  a plain request, including the fields of a listed pin behind a code, so naming
  an origin teaches its scripts nothing a visitor could not learn; it lets that
  origin's page show it. Name only sites you trust to show it.

The board reads `host.json` when it starts: restart it after changing the list.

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

- **`put` records where the pin came from**, unless its `app.json` already
  says: see [below](#where-a-pin-came-from).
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

### Where a pin came from

A pin on the board is a copy. `source` in its `app.json` says where the
original is kept, so that months later you know what to edit:

```
python3 -m corkboard source night-poll    # this pin's source
python3 -m corkboard source               # every pin on the board, with its source
```

`--to` and `CORKBOARD_BOARD` name the board, as for `put`.

- When `app.json` has no `source`, `put` sends one made of your user name, this
  machine's name and the folder's full path, such as
  `me@desk:/home/me/pins/night-poll`. Your own copy of `app.json` is not changed.
- When the folder is built from something else, set `source` yourself, to the
  thing you edit and not the folder a build writes. `put` sends it as written.
- It is a note for you. Nothing reads it as an address or checks that it is
  still there: it is as it was at the last `put`, so a source that has moved
  since is out of date until the pin is put again.
- No page, listing or data request carries it, whoever asks. It can be read by
  whoever can read the pin's folder on the board, and it stays with the
  versions kept in `apps.replaced/`.
