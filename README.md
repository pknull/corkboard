# Corkboard

One small host for many small pages. Each page is a folder (a "pin") holding a
manifest and its files. Pinning a page is copying its folder into the host's
apps directory; nothing restarts.

Standard library only. Python 3.12.

- [Writing a pin](docs/writing-a-pin.md): the manifest, collections, the page
  rules and the client script, in full.
- `examples/`: four complete pins, one of them a dated post in markdown.
- `deploy/docker-compose.example.yml`: the host in one hardened container.

## A pin

```
my-page/
  app.json        title, who may read, who may write, shape of any data
  www/
    index.html    required, or index.md: a page in markdown the board renders
    ...           scripts, styles, images
```

Smallest manifest:

```json
{ "title": "My page" }
```

Behind an access code:

```json
{ "title": "My page", "read": "code", "code": "something-long" }
```

| Key | Values | Default |
|---|---|---|
| `title` | text, required | |
| `description` | text | empty |
| `read` | `public`, `code`, `people` | `public` |
| `code` | 6 to 128 characters; required when `read` is `code` | |
| `write` | `none`, `signin`, `people` | `none` |
| `listed` | `true` to appear on the index. This publishes the title and description to everyone, also for a pin behind a code. | `false` |
| `expires` | a calendar date, `YYYY-MM-DD` | none |
| `published` | a calendar date, `YYYY-MM-DD`, shown beside the title on the index | none |
| `sandbox` | `true` for a page made elsewhere: served unchanged, outside the site | `false` |
| `collections` | the data a pin stores; see [Writing a pin](docs/writing-a-pin.md) | none |

Unknown and repeated keys are refused, so a misspelt setting fails loudly. A
pin that cannot be loaded for any reason answers 503 and the reason is logged;
other pins and the index are unaffected.

The index lists the `listed` pins with a `published` date first, newest
first, then the rest by title.

Served file types: html, css, js, json, txt, svg, png, jpg, gif, webp, ico,
woff2; and `.md`, served rendered (below). Hidden files and anything else are
not served. Links are never followed:
not a linked pin folder, `www/`, `app.json`, or anything inside `www/`.
`app.json` is outside `www/` and is never served. A pin may hold at most 200
servable files of at most 5 MiB each.

Without the code, a pin behind a code serves nothing of its own: every address
under it returns the same prompt, which does not show the pin's title.

Shared with named people:

```json
{ "title": "My page", "read": "people" }
```

Such a pin is read only by signing in, and only by the accounts an admin has
put on its list; see [People](#people).

## Markdown pages

A file `www/x.md` is a page written in markdown. The board renders it with
its own small renderer, standard library only, and serves it at the address
`www/x.html` would have; `www/index.md` is the front page. The `.md` file
itself is not served, and `x.md` beside `x.html` is refused. The page's title,
description and date come from `app.json`. Other facts about the page go in
frontmatter: a first line of `---`, `key: value` lines, and a closing `---`,
which the board reads and does not show. Because a first line of `---` always
opens a block, a page cannot begin with a horizontal rule written `---`; write
`***`, or start with text. The board writes the whole page
around the body. The header includes a [Corkboard link](#the-link-back), the pin's
title, description and date, and the same sign-in and sign-out controls as the board index.
The page uses the board's theme and needs no script or inline style.

It renders paragraphs, `#` headings, emphasis, code, links, images, lists two
deep, blockquotes three deep, fenced code, rules, hard breaks, backslash
escapes, abbreviation definitions (`*[BBSes]: Bulletin Board Systems`) and
comments, which are left out. Raw HTML, tables, footnotes, reference-style
links, attribute lists, definition lists, autolinks, underlined headings,
indented code and character references show as the text written, and `check`
refuses the page and names the line, as it does for frontmatter that is not
what the board reads. A link or image may go only to `http:`, `https:`, `mailto:` (links only), this site, or a file
in the pin, written as the path the board serves: a relative path may not be
percent-encoded (the board decodes nothing) or hold a `.` or `..` segment, an
empty segment or a trailing slash; any other address shows as text and is
refused.

Frontmatter has at most 12 fields; a key is lowercase letters, digits, `-` and
`_`, at most 32 characters. A value is one line of text (at most 200
characters), or a list of at most 32 items of at most 64 characters, written
`tags: [essay, ai]` or as the key with nothing after its colon and `  - item`
lines under it. An unquoted `true` or `false` is a boolean and an unquoted
number such as `5` or `5.5` (no exponent, at most 15 digits) is a number; a
quoted value is text, and so is anything else, including `null`, `yes`, `007`
and dates. An unquoted text may not start with `{`; quoted, it may. Nested
lists and mappings are refused. The whole block, from the first `---` through
the closing `---`, is at most 4096 bytes of UTF-8. `title`, `description` and
`published` stay in `app.json`, and `check` says so if one is used. `check`
prints a page's fields as the listing will carry them. A listed pin's
frontmatter is public in the listing, even when the page is behind a code, so
put nothing private in it.

A frontmatter block that is not what the board reads (a bad line, a repeated
or refused key, no closing `---`, too many fields, over 4096 bytes) refuses the
whole page, and with it the pin, as a broken `app.json` does: the pin does not
load, answers `503`, is not on the index or in the listing, and `check` names
the page and the line. Nothing of the block is ever rendered.

`put` runs `check`. A folder placed some other way is not checked: each of the
other constructs is then served as the text written, never as markup, but an
HTML comment that is not closed hides the rest of the page and text after `-->`
is dropped, and a page that is not UTF-8 or is over a limit is not served at
all. A malformed frontmatter block stops the pin loading, checked or not.

A page renders when the board loads its pin, once per change, not per request,
behind the pin's own gate. A page is at most 256 KiB as written and 2 MiB as
rendered, whole, a pin's pages together 1 MiB and 4 MiB. Each reply adds any
referrer link (at most 10,033 bytes) and account controls to the stored page. The renderer
limits the work it does on a page, and its tests time pages built to be slow
against a fixed bound; it makes no promise about time. A sandboxed pin's
markdown is not rendered. The full list, and what each refusal looks like, is in
[Writing a pin](docs/writing-a-pin.md#markdown-pages).

## The link back

A rendered Markdown page always links to the board index. It and the index
can also show a contextual return link from the request's `Referer`: "Back to
`<host>`" for another site or "Back" for another page of this board. Browsers by
default send another site only its origin, so a visitor from elsewhere usually
returns to that site's front page; and the board's own `Referrer-Policy:
no-referrer` means that moving between its own pages sends nothing. The page is
still rendered once per change. An HTML pin can opt into the header with
`<!-- corkboard:header -->` in its body. The rules, the headers it sets and the cases where the referrer is
lost are in [Writing a pin](docs/writing-a-pin.md#the-link-back).

## The listing of pins

`/_host/pins.json` is the index page as data: `GET` or `HEAD`, no cookie,
`application/json; charset=utf-8`, the index's cache rule. It holds exactly
the pins the index lists, in its order, as `{"pins": [{"name", "url", "title",
"description", "published", "access", "fields"}]}`. `fields` is the
frontmatter of a pin's front page, `www/index.md`, with its JSON types, a list
as an array, for every pin the listing holds, whoever may read the pin (a
listed pin behind a code gives its fields too); an unlisted pin is not there at
all. It is serialised again when the listed pins change and otherwise served
from the bytes kept. It is for pages on the board's own address and for a
script that fetches it, and by default it sends no cross-origin header, so
another site's page cannot read it from a browser; `listing_origins` in
`host.json` (see [Sign-in](#sign-in)) names the sites that may. `url` is
absolute when the host has a `public_url`, and a path such as `/post/` when it
has none. One entry stays under 12 KiB, and a typical one is a few hundred
bytes. The shape, the rules and the size are in
[Writing a pin](docs/writing-a-pin.md#the-listing-of-pins), and how another
site reads it in
[Reading it from another site](docs/writing-a-pin.md#reading-it-from-another-site).

## Run it

```
python3 -m corkboard --apps examples --data /some/writable/dir --insecure-cookies
```

Then open http://127.0.0.1:8080/. The example agenda's code is `example-code`.

## Behind a proxy

Run with `--behind-proxy` and without `--insecure-cookies`. Two conditions make
that safe; both are the proxy's to meet:

- The proxy is the only way to reach the host.
- The proxy appends the visitor's address to `X-Forwarded-For`, or adds its own
  line after any the visitor sent. The host believes the last entry of the last
  line and nothing else. A proxy that passes the header through untouched lets
  a visitor choose their own address and dodge the wrong-code limit.

Without `--behind-proxy` every visitor appears to come from the proxy's
address, and five wrong codes from anyone lock everyone out of that pin for ten
minutes.

Wrong codes are counted per visitor and pin (an IPv6 visitor by /64), with a
second ceiling of 100 per pin across all visitors.

## Limits against slow clients

The host holds at most 48 connections and drops new ones beyond that. A request
must arrive whole within 10 seconds or its connection is cut. A body the host
will not use is never waited for.

A reply is given ten seconds plus the time its size needs at 20 kB/s to be
read, and at most two minutes.

One thing is left to the proxy: a visitor who opens many connections and reads
each reply as slowly as that allows can hold them all. Each then also holds its
reply in memory, at most 5 MiB for a file and about 1.3 MiB for a pin's data,
so give the container room for 48 of the largest. Limit simultaneous requests
per visitor at the proxy.

## Tests

```
python3 -m unittest discover -s tests -t .
```

## What exists

Built: manifest validation, the app loader with reload on change, the index
ordered by publish date and its JSON twin at `/_host/pins.json`, static files
with conditional requests, markdown pages rendered by the board with their
frontmatter, the access-code gate with a signed
cookie, limits on wrong codes and on slow clients, the record validator, the
per-pin SQLite store, and the JSON data API:

```
GET    /<pin>/api/state                  manifest (without the code), who is asking, all records
POST   /<pin>/api/<collection>           {"data": {...}, "parent": "<id>"}
PATCH  /<pin>/api/<collection>/<id>      {"data": {...}}
DELETE /<pin>/api/<collection>/<id>
```

Every change needs a signed-in person and this host's own `Origin`. Creating and
editing carry a JSON body of at most 8 KiB; removing carries none. A request
that would change anything, entering a code and the People page included, is
refused if it names more than one `Origin`, as two header lines or a list on
one line, or might: its headers hold a line that cannot be read as one, after
which the host reads none, or a carriage return that does not end a line.

One pin holds at most 1,000 records and 1 MiB of record data in all, so the
reply to `state` stays small. A collection cannot be named `state`.

## Sign-in

People sign in through an outside provider; the host keeps no passwords and no
email addresses, only the provider's name, its id for the person and a display
name. Google, Discord and GitHub are built in and need only a client id in the
config, with the client secret kept separately:

```
python3 -m corkboard --apps DIR --data DIR --config host.json --secrets DIR
```

`host.json` (see `host.example.json`):

| Key | Meaning |
|---|---|
| `public_url` | The address visitors use, `https://host[:port]` and nothing more: no path, user name or password, query or fragment, and at most 255 characters, or the board does not start. It is also the base of each pin's `url` in `/_host/pins.json`. The provider sends people back to `<public_url>/_host/callback/<provider>`; register exactly that with the provider. |
| `providers` | One entry per provider. For `google`, `discord` and `github`, `{"client_id": "..."}`. Any other provider gives all of `label`, `client_id`, `authorize_url`, `token_url`, `userinfo_url`, `scope`, `id_field`, `name_fields`. `scope` may be empty when a provider needs no additional permissions. |
| `admins` | People who may edit or remove any entry, read every pin, and keep each pin's list of people, as `"provider:id"`. |
| `listing_origins` | Optional. Sites whose pages may read `/_host/pins.json` from a visitor's browser, as a list of at most 8 exact origins such as `["https://example.org"]`, each `https://host[:port]` (`http` only for `localhost`, `127.0.0.1` and `[::1]`) of at most 255 characters, spelled the way a browser writes an `Origin`: the host is a lower-case DNS name (an international name in its `xn--` form) or exactly `localhost`, `127.0.0.1` or `[::1]`, so `127.1`, other IP addresses and upper case are refused, and a port is 1 to 65535 and not the scheme's own; no path or trailing slash, user name, query, fragment, wildcard or `null`, and no repeats; a bad entry stops the board starting. Absent or empty, no cross-origin header is sent at all. When a `GET` or `HEAD` of the listing carries exactly one `Origin` equal to an entry, byte for byte, the reply adds `Access-Control-Allow-Origin` with it; the reply always carries `Vary: Origin` while the list is non-empty; no other address gains a header. There is no preflight and a plain `GET` needs none: the reading page must fetch with a plain `GET`, no custom request headers (they trigger a preflight, which the board refuses) and no credentials (the request is sent but the response cannot be read, since the board never allows credentials), and its own content policy must allow the board. See [Reading it from another site](docs/writing-a-pin.md#reading-it-from-another-site). |

Each provider's client secret is a file, `<secrets>/providers/<name>`, and is
never in a repository. Without `--config` nobody can sign in, so nothing can be
written; reading still works.

For GitHub, [register an OAuth app](https://github.com/settings/applications/new)
with the board's `public_url` as its homepage and
`<public_url>/_host/callback/github` as its authorization callback. Add
`"github": {"client_id": "..."}` to `providers` and put its client secret in
`<secrets>/providers/github`. Restart the host after changing its configuration.
The preset requests no additional scopes: GitHub's public profile supplies the
numeric account id and display name, falling back to the login name. It needs
no private repository or email access. See GitHub's
[OAuth flow](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)
and [scope definitions](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps).

A code is the way into a pin, not what keeps a person in it. Access to a pin
behind a code is remembered in two ways:

- The browser keeps an access cookie for that pin once the code is entered.
  The cookie is made from the code, so it lasts only as long as that code.
- When a signed-in person uses a browser that holds that cookie, their account
  goes on the pin's list of people (below). From then on signing in lets them
  in from any device, whatever the pin's code becomes.

Anyone at a browser holding a pin's access cookie has that pin, and can put an
account on its list by signing in there. That is the same reach the cookie
itself has; it is worth knowing on a shared computer. Signing out removes, on
that browser, the cookie of every pin the account is listed on.

Changing a pin's code decides who can enter from then on. It turns away every
browser that only holds the old code, and it does not touch anyone on the
pin's list. To close a pin to one person, remove them on the People page; to
close a code that has spread, change it.

## People

Who may do what on a pin comes down to three kinds of visitor and two rights:

| | Read | Write |
|---|---|---|
| Everyone | `read: public` | never |
| Whoever holds the code | `read: code` | never |
| Any signed-in account that can read | | `write: signin` |
| Named accounts | `read: people` | `write: people` |

Writing always belongs to an account: an entry has an owner, which is what
lets a person withdraw their own and lets an admin see who wrote what.

An admin names accounts at `/_host/people`, which the index links for an
admin. The page shows every account that has signed in to the board, with the
provider it came through, against every pin that keeps reading or writing to
some people; one click gives or takes back one thing for one account on one
pin.

- Nothing is collected in advance. Someone who should get access signs in once
  (the pin's own page offers the links), is told they have no access yet, and
  from then on appears on the page.
- The list is looked up on every request and leaves nothing in the browser, so
  taking someone off it holds from their next request.
- It works for `read: people` and for `read: code` alike. On a pin behind a
  code, either the code or the list gets someone in, and whoever enters the
  code while signed in appears on the list without being added.
- Someone you remove is not put back by a code they still hold, only by you.
  While the code is unchanged they can still open the page with it; change
  the code to end that.
- A pin that stops having a code keeps the people already on its list.
- The list lives in the board's data (`host.db`), not in the pin's folder:
  replacing or re-pinning a folder leaves it alone, and so does unpinning. A
  new pin put up under an old name starts with the old name's list, so the
  page keeps showing the list of a pin that is gone, marked "not pinned", for
  clearing.
- Display names are chosen by their owners and can repeat. Each row also shows
  the provider's id for the account, which is what `admins` names.
- Admins read every pin without being on a list, and write on every pin that
  takes entries.
- Writing can be kept to named people as well: on a pin with `"write":
  "people"` the page offers a second button per account, "Let write". Leave to
  write is given only there, never earned: holding the code or being on the
  reading list is not enough. Giving it also puts the account on the reading
  list of a pin that is not public, and taking someone off that list ends it.
- A change is accepted only from a page in the board's own origin, by the
  browser's own statement of where the request came from (`Sec-Fetch-Site`).
  A sandboxed pin's pages are outside that origin; an ordinary pin's script is
  inside it, like everything else an ordinary pin can do as its visitor. A
  browser too old to send that header is refused.

Finishing a sign-in makes the host call the provider, so that step is bounded:
each returning visit counts once, a visitor gets ten attempts per ten minutes,
and at most eight such calls run at a time, with the rest turned away at once.

The built-in Google addresses were checked against Google's published discovery
document, and Discord's against its documentation. The flow itself has only
been run against a provider simulated in the tests, never a real one.

## The look

The board serves one theme, `/_host/theme.css`: Gruvbox colours with a red
accent, light or dark as the visitor's system asks; a serif for text, a sans
for headings and controls and a mono for labels and code; and base styles for
headings, links, lists, tables, code, inputs, buttons and what the client
script builds. It loads only the board's own fonts, from `/_host/fonts/`: Latin
subsets of Source Serif 4, IBM Plex Sans and JetBrains Mono, about 250 KB in
four files, each under the SIL Open Font License 1.1
([notice](corkboard/assets/fonts/NOTICE)). A pin takes it with one line in each
page's `<head>`, before its own stylesheet:

```html
<link rel="stylesheet" href="/_host/theme.css">
```

A pin's own stylesheet then holds only its layout, and takes colours, sizes and
spacing from the theme's variables (`--cb-text`, `--cb-accent`,
`--cb-space-4` and the rest), so the page follows the visitor's light or dark
setting. [Writing a pin](docs/writing-a-pin.md#the-look) lists them. `check`
says how many of a pin's pages link the theme, and refuses an address under
`/_host/` that the board does not serve, such as a misspelt theme link.

The board's own pages link the theme and then `/_host/host.css`, which holds
what only they need: their layout, the index's rows and the People table. A sandboxed page cannot load the theme and carries a copy
of it instead; see below.

## The client script

A pin's page imports one module from the host and draws from the state it is
handed:

```js
import { host } from "/_host/client.js";

host.onState((state) => {
  // state.app      the manifest, without the code
  // state.me       {id, name}, or null when nobody is signed in
  // state.records  {collection: [{id, owner, owner_name, mine, parent, created, updated, data}]}
});
```

| Call | Gives |
|---|---|
| `host.onState(fn)` | Calls `fn` now and whenever the state changes; asks the host again every 30 s while the page is visible |
| `host.form(collection, {record, parent, submitLabel, defaults, fixed})` | A form built from the manifest's fields. With `record` it edits, without it creates. The same element comes back on each redraw, so typing is not lost |
| `host.removeButton(collection, record, label)` | A button that asks once more, then removes |
| `host.signInPrompt(text)` | Links to each configured provider |
| `host.signOutButton(label)` | Signs out and reloads |
| `host.create`, `host.edit`, `host.remove`, `host.refresh` | The same operations as promises, for a page that builds its own controls |
| `host.node(tag, text, attributes)` | An element whose content is set as text |

The module never builds markup from data. A page that does the same cannot be
made to show what a visitor typed as anything but text. The host's content
policy also forbids inline scripts and anything loaded from another site, so
apart from this module and the board's theme, a pin ships every script and
style it uses in its own `www/`.

`examples/night-poll` is a complete pin using it: three files and about 30 lines
of script.

## A page made elsewhere

A single file that carries its own script and styles, such as a chart a tool
or an assistant produced, does not fit those rules, and nobody has read its
script. A pin with `"sandbox": true` serves such a file unchanged and has the
browser treat it as belonging to no site: the script in it runs, with no
sign-in, no cookie, no storage and nothing on the board it can read or change.
It can load nothing from any address, so each page is one file, and it takes
no entries. `check` lists what a page's tags ask for that will not load.

That includes the board's theme: a link to it is blocked and the page shows
unstyled. A sandboxed page that should look like the board carries a copy of
the file `corkboard/assets/theme.css` in a `<style>` element instead, which
works because that file loads nothing; its type falls back to the visitor's own
fonts. The copy does not follow later changes to the theme. `check` refuses a
sandboxed page that links the theme and says so.

The page is still on the board's hostname, and what is in it is not protected
from its own script. [Writing a pin](docs/writing-a-pin.md) says what the
sandbox does and does not do.

## Try sign-in on your own machine

`tools/dev_provider.py` is a pretend provider that listens on this machine only
and lets you pick who to be. Its docstring holds a matching host config.

```
python3 tools/dev_provider.py --port 8766
python3 -m corkboard --apps examples --data DIR --port 8765 --insecure-cookies \
    --config dev-host.json --secrets dev-secrets
```

Then open http://127.0.0.1:8765/night-poll/ and enter `example-code`.

## Pinning

```
python3 -m corkboard check my-page            # is this folder a valid pin?
python3 -m corkboard check my-page --data DIR # and do existing records still fit?
```

`check` prints what would be published and exits non-zero on any problem.

Pinning is placing the folder in the board's apps directory. Any copy that
lands it there whole will do. `put` is the one Corkboard offers:

```
python3 -m corkboard put my-page --to /srv/board         # a board on this machine
python3 -m corkboard put my-page --to me@box:/srv/board  # one reached over ssh
python3 -m corkboard put my-page                         # the board in $CORKBOARD_BOARD
```

A board is the folder that holds `apps/`. `put` runs the check, sends only
`app.json` and `www/` (no hidden files, no links), unpacks them beside `apps/`,
checks them again as the host will, and renames the folder into place, so no
visitor sees half of it. The version it replaces is kept in `apps.replaced/`.
Nothing restarts.

- Where the board is stays out of the pin and out of any repository: it is an
  argument or an environment variable.
- A pin behind a code keeps the code the board already holds, whatever its
  `app.json` says in the source folder, so that `code` is only a stand-in and
  publishing again never changes a code by accident. A first placement, or
  `--new-code`, makes a fresh one on the board. It is never printed: read it
  there, from the pin's `app.json`.
- Over ssh the placing is done by the board's own copy of this package, which
  must sit in the board's folder beside `apps/` (as in the container example)
  and match this one. The account used needs to write `apps/`,
  `apps.staging/` and `apps.replaced/` there; nothing runs as root. What is
  placed gets the same reach as `apps/` itself: whoever may read that folder
  may read the pin.
- `put` records on the board where a pin came from: the `source` in its
  `app.json`, or your user name, this machine and the folder's path if it has
  none. `python3 -m corkboard source NAME` prints it, and without a name lists
  every pin's. Visitors are never sent it
  ([more](docs/writing-a-pin.md#where-a-pin-came-from)).
- Deploy a new version to the board before putting pins from it. Pins put with
  a `source` do not load on a version from before that key.
- There is no upload over the web. A host that could rewrite its own pins
  would have to be trusted with far more than serving them.

## In a container

`deploy/docker-compose.example.yml` runs the host as its own user with a
read-only root, no capabilities, and memory and process ceilings sized for the
limits above. Only the data directory is writable. Three lines in it are marked
to adjust.

## Status

Everything described here is built and tested. Sign-in has run against a
simulated provider and the local pretend one, never against a real provider.
The client script's behaviour is checked under node against a stand-in for the
browser (`tests/client_behaviour.mjs`, skipped where node is not installed),
and was verified in a real browser by hand-driven automation. `put` is tested
on one machine, with a stand-in for ssh; against a real remote board it has
not run yet. The sandboxed
kind was checked the same way in Chromium only; other browsers are untried.
So was the People page: giving and taking back access, and what each of the
three kinds of visitor sees.
Markdown pages are tested against a table of inputs and their exact output,
hostile inputs among them with their time measured, and were fuzzed for
markup the renderer did not choose. A long real post rendered with nothing
refused and was looked at in headless Chrome, light and dark, at desktop and
phone widths, with no content-policy errors.
