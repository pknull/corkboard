"""A sandboxed pin: a page made elsewhere, served unchanged and cut off from the site.

The policy that lets such a page run script written into it is the same header
that takes the page out of the site, so these tests hold the two together: no
reply may allow inline script unless it is sandboxed, and the sandbox never
keeps the page's membership of the site.
"""

import contextlib
import io
import json
import os
import time
import urllib.parse

from corkboard import manifest, server
from corkboard.__main__ import main
from corkboard.manifest import ManifestError
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

CODE = "dice-and-tea"
ARTIFACT = ("<!doctype html><title>chart</title><style>p{color:red}</style>"
            "<p id=o></p><script>o.textContent = 1</script>")
SANDBOX_TOKENS = ["allow-scripts", "allow-downloads"]
# Written out here on purpose: a change to the header is a change to who a page
# nobody has read can act as, and should have to be made twice.
POLICY = ("sandbox allow-scripts allow-downloads; default-src 'unsafe-inline' 'unsafe-eval' data: blob:; "
          "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
# Everything a sandboxed page may load from: what is written into the file.
LOCAL_SOURCES = {"'unsafe-inline'", "'unsafe-eval'", "data:", "blob:", "'none'"}


def directives(policy):
    """A policy header as {directive: [its words]}."""
    out = {}
    for part in policy.split(";"):
        words = part.split()
        if words:
            out[words[0]] = words[1:]
    return out


class ManifestTests(TempDirCase):
    def test_a_pin_is_not_sandboxed_unless_it_says_so(self):
        self.assertIs(manifest.validate({"title": "x"})["sandbox"], False)

    def test_sandbox_goes_with_either_kind_of_reading(self):
        self.assertIs(manifest.validate({"title": "x", "sandbox": True})["sandbox"], True)
        made = manifest.validate({"title": "x", "sandbox": True, "read": "code", "code": CODE})
        self.assertEqual((made["sandbox"], made["read"], made["write"]), (True, "code", "none"))

    def test_sandbox_must_be_true_or_false(self):
        for value in ("yes", 1, 0, None, "true", []):
            with self.assertRaises(ManifestError, msg=repr(value)) as caught:
                manifest.validate({"title": "x", "sandbox": value})
            self.assertIn("sandbox", str(caught.exception))

    def test_a_sandboxed_pin_cannot_take_entries(self):
        answers = {"answers": {"fields": {"yes": {"type": "bool"}}}}
        for extra in ({"write": "signin", "collections": answers}, {"collections": answers}):
            with self.assertRaises(ManifestError, msg=extra) as caught:
                manifest.validate(dict({"title": "x", "sandbox": True}, **extra))
            self.assertIn("sandbox", str(caught.exception))


class ServedTests(ServerCase):
    def setUp(self):
        super().setUp()
        files = {"index.html": ARTIFACT, "second.html": ARTIFACT, "lib.js": "x = 1", "look.css": "p{}",
                 "pic.svg": "<svg xmlns='http://www.w3.org/2000/svg'/>"}
        write_app(self.apps, "chart", {"title": "Chart", "sandbox": True}, files)
        write_app(self.apps, "vault", {"title": "Vault", "sandbox": True, "read": "code", "code": CODE}, files)
        write_app(self.apps, "shelf", {"title": "Shelf"}, {"index.html": "<h1>shelf</h1>", "style.css": "body{}"})
        write_app(self.apps, "poll", {
            "title": "Poll", "write": "signin",
            "collections": {"answers": {"fields": {"yes": {"type": "bool"}}}}})

    def policy(self, path, **more):
        status, headers, body = self.request(more.pop("method", "GET"), path, **more)
        return status, headers["content-security-policy"], headers, body

    def test_the_page_is_served_unchanged_and_out_of_the_site(self):
        status, policy, headers, body = self.policy("/chart/")
        self.assertEqual((status, body), (200, ARTIFACT.encode()))
        self.assertTrue(headers["content-type"].startswith("text/html"))
        found = directives(policy)
        self.assertEqual(found["sandbox"], SANDBOX_TOKENS)
        self.assertNotIn("allow-same-origin", policy)
        self.assertIn("'unsafe-inline'", found["default-src"])

    def test_the_policy_is_this_and_nothing_else(self):
        self.assertEqual(server.SANDBOX_CSP, POLICY)
        self.assertEqual(self.policy("/chart/")[1], POLICY)

    def test_the_page_can_load_nothing_from_any_host(self):
        found = directives(self.policy("/chart/")[1])
        for name, words in found.items():
            if name == "sandbox":
                continue
            self.assertLessEqual(set(words), LOCAL_SOURCES, name)
        self.assertEqual(found["form-action"], ["'none'"])
        self.assertEqual(found["base-uri"], ["'none'"])

    def test_the_page_still_cannot_be_framed(self):
        _, policy, headers, _ = self.policy("/chart/")
        self.assertEqual(directives(policy)["frame-ancestors"], ["'none'"])
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertNotIn("access-control-allow-origin", headers)

    def test_every_file_of_the_pin_carries_it_however_it_is_asked_for(self):
        for path in ("/chart/", "/chart/index.html", "/chart/second.html", "/chart/pic.svg", "/chart/lib.js",
                     "/chart/look.css"):
            status, policy, headers, _ = self.policy(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(directives(policy)["sandbox"], SANDBOX_TOKENS, path)
            status, policy, _, body = self.policy(path, method="HEAD")
            self.assertEqual((status, body), (200, b""), path)
            self.assertEqual(directives(policy)["sandbox"], SANDBOX_TOKENS, path)
            # A browser applies the headers of a 304 to the copy it kept.
            status, policy, _, body = self.policy(path, headers={"If-None-Match": headers["etag"]})
            self.assertEqual((status, body), (304, b""), path)
            self.assertEqual(directives(policy)["sandbox"], SANDBOX_TOKENS, path)

    def test_inline_script_is_allowed_only_together_with_the_sandbox(self):
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        asked = [("GET", path, None, None) for path in (
            "/", "/shelf/", "/shelf/style.css", "/shelf/missing", "/poll/", "/poll/api/state",
            "/chart", "/chart/", "/chart/second.html", "/chart/missing", "/chart/api/state", "/chart/api/answers",
            "/vault", "/vault/", "/vault/index.html", "/vault/missing", "/vault/api/state",
            "/_host/host.css", "/_host/client.js", "/_host/nothing", "/_host/login/none", "/nope/", "/favicon.ico",
        )] + [
            ("POST", "/_host/enter/vault", urllib.parse.urlencode({"code": "not-the-code"}), form),
            ("POST", "/_host/enter/chart", urllib.parse.urlencode({"code": CODE}), form),
            ("POST", "/chart/", "x", None), ("DELETE", "/chart/index.html", None, None),
            ("POST", "/_host/logout", None, None), ("BREW", "/vault/", None, None),
        ]
        sandboxed = 0
        for method, path, body, headers in asked:
            _, policy, _, _ = self.policy(path, method=method, body=body, headers=headers)
            if "sandbox" in directives(policy):
                sandboxed += 1
                self.assertEqual(policy, server.SANDBOX_CSP, (method, path))
            else:
                self.assertEqual(policy, server.CSP, (method, path))
        self.assertEqual(sandboxed, 2)  # /chart/ and /chart/second.html: found files a visitor may read
        self.assertNotIn("unsafe", server.CSP)
        self.assertNotIn("sandbox", server.CSP)
        self.assertNotIn("allow-same-origin", server.SANDBOX_CSP)

    def test_behind_a_code_the_prompt_is_the_hosts_own_page(self):
        status, policy, headers, body = self.policy("/vault/")
        self.assertEqual(status, 200)
        self.assertEqual(policy, server.CSP)
        self.assertIn(b"Access code", body)
        self.assertNotIn(b"<script>", body)
        self.assertNotIn(b"chart", body)
        status, headers, _ = self.enter("vault", CODE)
        self.assertEqual(status, 303)
        status, policy, headers, body = self.policy("/vault/", headers={"Cookie": self.cookie_from(headers)})
        self.assertEqual((status, body), (200, ARTIFACT.encode()))
        self.assertEqual(policy, server.SANDBOX_CSP)
        self.assertEqual(headers["cache-control"], "private, no-cache")

    def test_the_code_guards_every_file_and_a_miss_is_the_hosts_own_reply(self):
        paths = ("/vault/", "/vault/index.html", "/vault/second.html", "/vault/lib.js", "/vault/pic.svg")
        for path in paths:
            status, policy, _, body = self.policy(path)
            self.assertEqual((status, policy), (200, server.CSP), path)
            self.assertIn(b"Access code", body, path)
            self.assertNotIn(b"textContent", body, path)
        cookie = {"Cookie": self.cookie_from(self.enter("vault", CODE)[1])}
        for path in paths:
            status, policy, _, body = self.policy(path, headers=cookie)
            self.assertEqual((status, policy), (200, POLICY), path)
            self.assertNotIn(b"Access code", body, path)
        status, policy, _, _ = self.policy("/vault/missing", headers=cookie)
        self.assertEqual((status, policy), (404, server.CSP))
        os.remove(os.path.join(self.apps, "vault", "www", "second.html"))
        status, policy, _, _ = self.policy("/vault/second.html", headers=cookie)
        self.assertEqual((status, policy), (404, server.CSP))

    def test_the_policy_follows_the_manifest_as_it_stands(self):
        self.assertEqual(self.policy("/chart/")[1], server.SANDBOX_CSP)
        write_app(self.apps, "chart", {"title": "Chart, now an ordinary pin"}, {"index.html": ARTIFACT})
        self.assertEqual(self.policy("/chart/")[1], server.CSP)
        write_app(self.apps, "shelf", {"title": "Shelf, now sandboxed", "sandbox": True}, {"index.html": ARTIFACT})
        self.assertEqual(self.policy("/shelf/")[1], server.SANDBOX_CSP)

    def test_the_data_api_says_the_pin_is_sandboxed_and_takes_nothing(self):
        status, _, body = self.get("/chart/api/state")
        state = json.loads(body)
        self.assertEqual(status, 200)
        self.assertIs(state["app"]["sandbox"], True)
        self.assertIs(state["can_write"], False)
        status, _, _ = self.request("POST", "/chart/api/answers", json.dumps({"data": {"yes": True}}), {
            "Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % self.port})
        self.assertEqual(status, 404)


class ChangedInPlaceTests(ServerCase):
    """The host looks at a folder again only so often. In between, a file whose
    bytes have changed must not go out under the policy of the manifest it was
    loaded with: an ordinary pin's script runs with the visitor's standing."""

    def setUp(self):
        super().setUp()
        self.host.registry.check_interval = 3600

    def policy(self, path):
        status, headers, body = self.get(path)
        return status, headers["content-security-policy"], body

    def test_an_ordinary_pin_replaced_by_an_unread_page_is_not_served_as_ordinary(self):
        write_app(self.apps, "mix", {"title": "Mix"}, {"index.html": "<script src=app.js></script>", "app.js": "ours()"})
        self.assertEqual(self.policy("/mix/app.js"), (200, server.CSP, b"ours()"))
        self.assertEqual(self.policy("/mix/")[1], server.CSP)
        unread = {"index.html": ARTIFACT + "<script src=app.js></script>", "app.js": "theirs_unread()"}
        write_app(self.apps, "mix", {"title": "Mix", "sandbox": True}, unread)
        self.assertEqual(self.policy("/mix/app.js"), (200, POLICY, b"theirs_unread()"))
        self.assertEqual(self.policy("/mix/"), (200, POLICY, unread["index.html"].encode()))

    def test_a_sandboxed_pin_replaced_by_an_ordinary_one_is_not_served_as_sandboxed(self):
        write_app(self.apps, "mix", {"title": "Mix", "sandbox": True}, {"index.html": ARTIFACT})
        self.assertEqual(self.policy("/mix/")[1], POLICY)
        write_app(self.apps, "mix", {"title": "Mix"}, {"index.html": "<h1>ours, and longer than before</h1>" * 3})
        status, policy, body = self.policy("/mix/")
        self.assertEqual((status, policy), (200, server.CSP))
        self.assertIn(b"ours", body)

    def test_the_second_look_obeys_the_folder_as_it_now_stands(self):
        write_app(self.apps, "mix", {"title": "Mix"}, {"index.html": "<h1>open to all</h1>"})
        self.assertEqual(self.get("/mix/")[0], 200)
        write_app(self.apps, "mix", {"title": "Mix", "read": "code", "code": CODE},
                  {"index.html": "<h1>now behind a code, and longer</h1>"})
        for method in ("HEAD", "GET"):
            status, headers, body = self.request(method, "/mix/")
            self.assertEqual(status, 200, method)
            self.assertNotIn(b"behind a code", body, method)
            self.assertEqual(headers["cache-control"], "no-store", method)  # the prompt, not the file
        write_app(self.apps, "other", {"title": "Other"}, {"index.html": "<h1>fine</h1>"})
        self.assertEqual(self.get("/other/")[0], 200)
        write_app(self.apps, "other", "{", {"index.html": "<h1>a folder that no longer loads, and longer</h1>"})
        status, _, body = self.get("/other/")
        self.assertEqual(status, 503)
        self.assertNotIn(b"no longer loads", body)

    def test_an_unchanged_pin_is_not_loaded_again(self):
        write_app(self.apps, "mix", {"title": "Mix"})
        for _ in range(3):
            self.assertEqual(self.get("/mix/")[0], 200)
        self.assertEqual(len([line for line in self.logged if line.startswith("app mix: loaded")]), 1)

    def test_a_file_that_keeps_changing_is_refused_not_guessed_at(self):
        write_app(self.apps, "mix", {"title": "Mix"})
        self.assertEqual(self.get("/mix/")[0], 200)
        table = self.host.registry.get("mix").files
        path, kind, _ = table["index.html"]
        real_get = self.host.registry.get

        asked = []

        def never_current(name):
            asked.append(name)
            app = real_get(name)
            if app is not None and app.files:
                app.files["index.html"] = (path, kind, '"0-0"')
            return app
        self.host.registry.get = never_current
        status, headers, body = self.get("/mix/")
        self.assertEqual(status, 503)
        self.assertIn(b"being updated", body)
        self.assertNotIn(b"hello", body)
        self.assertEqual(headers["content-security-policy"], server.CSP)
        self.assertEqual(len(asked), 2)  # once, and once more after looking again


class CheckTests(TempDirCase):
    def run_check(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", *arguments])
        return code, out.getvalue(), err.getvalue()

    def sandboxed(self, name, files):
        return write_app(self.apps, name, {"title": "Chart", "sandbox": True}, files)

    def test_the_summary_says_which_kind_of_pin_it_is(self):
        code, out, err = self.run_check(self.sandboxed("chart", {"index.html": ARTIFACT}))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("sandbox:   yes", out)
        code, out, _ = self.run_check(write_app(self.apps, "shelf", {"title": "Shelf"}))
        self.assertEqual(code, 0)
        self.assertIn("sandbox:   no", out)

    def test_what_a_sandboxed_page_cannot_load_is_a_problem(self):
        loads = {
            "outside-script": ('<script src="https://cdn.example/three.min.js"></script>', "https://cdn.example/three.min.js"),
            "no-scheme": ("<script src=//cdn.example/x.js></script>", "//cdn.example/x.js"),
            "own-script": ('<script src="app.js"></script>', "app.js"),
            "own-style": ('<link rel="stylesheet" href="style.css">', "style.css"),
            "own-image": ("<img src='pic.png'>", "pic.png"),
            "own-frame": ('<iframe src="second.html"></iframe>', "second.html"),
            "own-object": ('<object data="/shelf/thing.svg"></object>', "/shelf/thing.svg"),
            "upper-case": ('<SCRIPT SRC="HTTPS://CDN.EXAMPLE/X.JS"></SCRIPT>', "HTTPS://CDN.EXAMPLE/X.JS"),
            "embed": ('<embed src="thing.swf">', "thing.swf"),
            "audio": ('<audio src="a.mp3"></audio>', "a.mp3"),
            "video": ('<video src="v.mp4"></video>', "v.mp4"),
            "poster": ('<video poster="still.png"></video>', "still.png"),
            "source": ('<video><source src="v.webm"></video>', "v.webm"),
            "track": ('<video><track src="subs.vtt"></video>', "subs.vtt"),
            "srcset": ('<img srcset="small.png 1x, large.png 2x">', "large.png"),
            "picture": ('<picture><source srcset="wide.webp"></picture>', "wide.webp"),
            "image-button": ('<input type="IMAGE" src="go.png">', "go.png"),
            "svg-image": ('<svg><image href="in.png"/></svg>', "in.png"),
            "svg-image-old": ('<svg><image xlink:href="old.png"/></svg>', "old.png"),
            "svg-use": ('<svg><use href="sprites.svg#a"/></svg>', "sprites.svg#a"),
            "svg-script": ('<svg><script href="s.js"/></svg>', "s.js"),
            "icon": ('<link rel="icon" href="favicon.ico">', "favicon.ico"),
            "preload": ('<link rel="preload" href="font.woff2">', "font.woff2"),
            "modulepreload": ('<link rel="modulepreload" href="m.js">', "m.js"),
            "prefetch": ('<link rel="prefetch" href="next.html">', "next.html"),
            "web-manifest": ('<link rel="manifest" href="site.webmanifest">', "site.webmanifest"),
            "rel-upper": ('<link rel="Alternate STYLESHEET" href="alt.css">', "alt.css"),
            "css-import": ('<style>@import "https://fonts.example/css";</style>', "https://fonts.example/css"),
            "css-import-url": ("<style>@import url(https://fonts.example/two);</style>", "https://fonts.example/two"),
            "css-url": ('<style>body{background:url("paper.png")}</style>', "paper.png"),
            "css-attribute": ("<p style='background: URL( tile.png )'>x</p>", "tile.png"),
            "first-of-two": ('<img src="first.png" src="data:,">', "first.png"),
            "after-noscript": ('<noscript><img src="unshown.png"></noscript><img src="shown.png">', "shown.png"),
            "module-import": ("<script type=module>import * as d3 from 'https://cdn.example/d3.js';</script>",
                              "https://cdn.example/d3.js"),
            "module-bare-import": ('<script type="module">import "https://cdn.example/side.js"</script>',
                                   "https://cdn.example/side.js"),
            "module-late-import": ('<script>const m = await import("https://cdn.example/late.js")</script>',
                                   "https://cdn.example/late.js"),
        }
        for name, (markup, address) in loads.items():
            folder = self.sandboxed(name, {"index.html": ARTIFACT, "deep/page.html": ARTIFACT + markup})
            code, out, err = self.run_check(folder)
            self.assertEqual(code, 1, name)
            self.assertIn("www/deep/page.html", err, name)
            self.assertIn(address, err, name)
            self.assertIn("not ready to pin", err, name)

    def test_what_is_written_into_the_page_is_not_a_problem(self):
        page = ARTIFACT + (
            '<a href="https://example.org/">out</a><a href="second.html">next</a>'
            '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="><img src=" DATA:image/gif;base64,R0lG ">'
            '<link rel="icon" href="data:,"><link rel="canonical" href="https://example.org/">'
            '<iframe srcdoc="<p>x</p>"></iframe><iframe src="about:blank"></iframe>'
            '<img src><img src="blob:null/1234"><img src="data:," src="second.png"><input type="text" src="x.png">'
            '<img srcset="data:image/gif;base64,R0lG 1x, data:image/gif;base64,R0lH 2x">'
            '<noscript><img src="only-without-script.png"><link rel="stylesheet" href="plain.css"></noscript>'
            '<svg><use href="#shape"/><rect fill="url(#fade)"/><image href="data:image/gif;base64,R0lG"/></svg>'
            "<style>p{background:url(data:image/gif;base64,R0lG)} q{fill:url(#fade)} /* @import 'commented.css'; url(old.png) */</style>"
            '<p style="background:url(\'data:image/gif;base64,R0lG\')">x</p>'
            '<p>Write url(photo.png) or @import "theme.css" in a style sheet.</p>'
            "<script>const css = 'body{background:url(made-by-script.png)}';</script>"
            "<script>const note = 'taken from https://example.org/ with thanks'; import('data:text/javascript,1')</script>"
            "<style>@namespace svg url(http://www.w3.org/2000/svg); svg|a{fill:red}</style>"
            "<script>const hint = \"copy it from 'here'\"; label(\"import 'everything'\");</script>"
            '<p>Or import it from "https://example.org/mod.js" yourself.</p>'
            '<script>const s = \'<script src="https://cdn.example/x.js">\'; const i = "<img src=pic.png>";</script>'
            "<!-- <script src='https://cdn.example/commented.js'></script> -->")
        code, _, err = self.run_check(self.sandboxed("chart", {"index.html": page, "second.html": ARTIFACT}))
        self.assertEqual((code, err), (0, ""))

    def test_a_long_list_of_loads_is_cut_short(self):
        page = ARTIFACT + "".join(f'<img src="pic{number}.png">' for number in range(40))
        code, _, err = self.run_check(self.sandboxed("chart", {"index.html": page}))
        self.assertEqual(code, 1)
        self.assertIn("pic9.png", err)
        self.assertNotIn("pic10.png", err)
        self.assertIn("and 30 more", err)

    def test_every_page_is_read_and_only_pages(self):
        folder = self.sandboxed("chart", {
            "index.html": ARTIFACT + '<img src="one.png">', "deep/two.html": ARTIFACT + '<img src="two.png">',
            "notes.txt": '<img src="in-a-text-file.png">', "data.json": '{"html": "<img src=in-json.png>"}'})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("www/index.html loads 'one.png'", err)
        self.assertIn("www/deep/two.html loads 'two.png'", err)
        self.assertNotIn("in-a-text-file", err)
        self.assertNotIn("in-json", err)

    def test_an_address_cannot_dress_up_the_terminal_or_run_on_for_ever(self):
        page = ARTIFACT + '<img src="a\x1b[31mred\x07.png"><img src="' + "x" * 500 + '.png">'
        code, out, err = self.run_check(self.sandboxed("chart", {"index.html": page}))
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out + err)
        self.assertNotIn("\x07", out + err)
        self.assertIn("x" * 150, err)
        self.assertNotIn("x" * 250, err)

    def test_a_great_many_unclosed_comments_do_not_stall_the_check(self):
        page = ARTIFACT + "<style>" + "/* " * 200_000 + "</style>" + '<img src="after.png">'
        started = time.monotonic()
        code, _, err = self.run_check(self.sandboxed("chart", {"index.html": page}))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(code, 1)
        self.assertIn("after.png", err)

    def test_css_comments_end_where_css_says_they_do(self):
        page = ARTIFACT + ('<style>/* a /* b */ p{background:url(one.png)} /* c */ q{background:url(two.png)} '
                           "/* never closed r{background:url(hidden.png)}</style>")
        code, _, err = self.run_check(self.sandboxed("chart", {"index.html": page}))
        self.assertEqual(code, 1)
        self.assertIn("one.png", err)
        self.assertIn("two.png", err)
        self.assertNotIn("hidden.png", err)

    def test_load_problems_are_kept_beside_problems_with_the_store(self):
        folder = self.sandboxed("chart", {"index.html": ARTIFACT + '<img src="one.png">'})
        os.makedirs(os.path.join(self.data, "chart"))
        with open(os.path.join(self.data, "chart", "app.db"), "w") as handle:
            handle.write("not a database")
        code, _, err = self.run_check(folder, "--data", self.data)
        self.assertEqual(code, 1)
        self.assertIn("one.png", err)
        self.assertIn("could not be read", err)

    def test_an_ordinary_pin_is_not_read_for_loads(self):
        folder = write_app(self.apps, "shelf", {"title": "Shelf"}, {
            "index.html": '<script type="module" src="app.js"></script><link rel="stylesheet" href="style.css">',
            "app.js": "", "style.css": ""})
        self.assertEqual(self.run_check(folder)[0], 0)
