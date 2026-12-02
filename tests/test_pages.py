"""Markdown pages: rendered where the board loads a pin, served at the address
their .html twin would have, behind the pin's own gate, and checked."""

import contextlib
import io
import os
import time
import unittest
from unittest import mock

from corkboard import apps, markdown, signin
from corkboard.__main__ import main
from corkboard.accounts import Accounts
from corkboard.check import check_pages
from corkboard.server import CSP, HTML
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

CODE = "dice-and-tea"
POST = {"title": "Legacy & lore", "listed": True, "published": "2026-08-09"}
BODY = "# Legacy\n\nThe *first* post, with a [link](notes/more.html).\n"


def load(apps_dir, name):
    logged = []
    return apps.load(name, os.path.join(apps_dir, name), logged.append), logged


class LoadTests(TempDirCase):
    def test_index_md_is_the_front_page(self):
        write_app(self.apps, "post", POST, {"index.md": BODY})
        app, _ = load(self.apps, "post")
        self.assertIsNone(app.error)
        self.assertEqual(sorted(app.pages), ["index.html"])
        page = app.pages["index.html"].body.decode("utf-8")
        self.assertTrue(page.startswith("<!doctype html>\n"))
        self.assertIn("<title>Legacy &amp; lore</title>", page)
        self.assertIn('<time datetime="2026-08-09">2026-08-09</time>', page)
        self.assertIn('<link rel="stylesheet" href="/_host/theme.css">', page)
        self.assertIn("<p>The <em>first</em> post, with a <a href=\"notes/more.html\">link</a>.</p>", page)
        self.assertIn('<a href="/">Back to the board</a>', page)

    def test_a_page_in_a_folder_is_served_at_its_html_address(self):
        write_app(self.apps, "post", POST, {"index.html": "<h1>hi</h1>", "notes/more.md": "More."})
        app, _ = load(self.apps, "post")
        self.assertEqual(sorted(app.pages), ["notes/more.html"])
        self.assertIn(b"<p>More.</p>", app.pages["notes/more.html"].body)
        self.assertEqual(app.pages["notes/more.html"].source, "notes/more.md")

    def test_the_markdown_itself_is_not_among_the_files(self):
        write_app(self.apps, "post", POST, {"index.md": BODY, "notes.md": "x", "a.png": b"PNG"})
        app, _ = load(self.apps, "post")
        self.assertEqual(sorted(app.files), ["a.png"])
        self.assertEqual(sorted(app.pages), ["index.html", "notes.html"])

    def test_an_undated_pin_has_no_date_on_its_page(self):
        write_app(self.apps, "post", {"title": "Plain"}, {"index.md": "x"})
        app, _ = load(self.apps, "post")
        self.assertNotIn(b"<time", app.pages["index.html"].body)

    def test_a_page_and_its_html_twin_cannot_both_be_served(self):
        write_app(self.apps, "post", POST, {"index.html": "<h1>hi</h1>", "index.md": BODY})
        app, _ = load(self.apps, "post")
        self.assertIn("www/index.md and www/index.html", app.error)
        write_app(self.apps, "other", POST, {"index.html": "x", "notes/a.md": "x", "notes/a.html": "y"})
        self.assertIn("www/notes/a.md and www/notes/a.html", load(self.apps, "other")[0].error)

    def test_two_pages_cannot_be_served_at_one_address(self):
        write_app(self.apps, "post", POST, {"index.md": "x", "INDEX.MD": "y", "a.md": "a", "a.MD": "b"})
        if len(os.listdir(os.path.join(self.apps, "post", "www"))) < 4:
            self.skipTest("names here are not case-sensitive")
        self.assertIn("would both be served at a.html", load(self.apps, "post")[0].error)

    def test_a_sandboxed_pin_does_not_render_markdown_and_says_so(self):
        write_app(self.apps, "sealed", dict(POST, sandbox=True), {"index.html": "<h1>s</h1>", "notes.md": "x"})
        app, logged = load(self.apps, "sealed")
        self.assertIsNone(app.error)
        self.assertEqual(app.pages, {})
        self.assertEqual(sorted(app.files), ["index.html"])
        self.assertEqual([rel for rel, _ in app.unrendered], ["notes.md"])
        self.assertIn("sandboxed", app.unrendered[0][1])
        self.assertTrue(any("not rendered, www/notes.md" in line for line in logged))

    def test_a_sandboxed_pin_needs_an_html_front_page(self):
        write_app(self.apps, "sealed", dict(POST, sandbox=True), {"index.md": "x"})
        error = load(self.apps, "sealed")[0].error
        self.assertIn("www/index.html is missing", error)
        self.assertIn("sandboxed", error)

    def test_a_page_that_cannot_be_rendered_is_left_out_and_said(self):
        write_app(self.apps, "post", POST, {"index.md": "fine", "latin.md": b"caf\xe9",
                                            "big.md": "a" * (markdown.MAX_SOURCE_BYTES + 1)})
        app, logged = load(self.apps, "post")
        self.assertIsNone(app.error)
        self.assertEqual(sorted(app.pages), ["index.html"])
        reasons = dict(app.unrendered)
        self.assertIn("UTF-8", reasons["latin.md"])
        self.assertIn("larger than", reasons["big.md"])
        self.assertTrue(any("not rendered, www/latin.md" in line for line in logged))

    def test_the_whole_page_is_within_the_limit_not_only_its_body(self):
        # The reviewer's input: a body of 2,097,095 bytes that is 2,097,449 with the board's frame around it.
        source = "X " * 9362 + "\n\n*[X]: " + "t" * 200
        write_app(self.apps, "post", {"title": "T"}, {"index.html": "x", "big.md": source})
        self.assertEqual(len(markdown.render(source.encode()).html.encode()), 2_097_095)
        app, logged = load(self.apps, "post")
        self.assertIsNone(app.error)
        self.assertEqual(app.pages, {})
        reasons = dict(app.unrendered)
        self.assertIn("2 MiB", reasons["big.md"])
        self.assertTrue(any("not rendered, www/big.md" in line for line in logged))
        self.assertTrue(any("big.md" in problem and "2 MiB" in problem for problem in check_pages(app)))

    def test_a_page_whose_whole_document_fits_is_served(self):
        source = "X " * 9360 + "\n\n*[X]: " + "t" * 200
        write_app(self.apps, "post", {"title": "T"}, {"index.html": "x", "big.md": source})
        app, _ = load(self.apps, "post")
        self.assertEqual(app.unrendered, [])
        self.assertLessEqual(len(app.pages["big.html"].body), markdown.MAX_OUTPUT_BYTES)
        self.assertGreater(len(app.pages["big.html"].body), markdown.MAX_OUTPUT_BYTES - 1024)

    def test_a_percent_encoded_image_address_is_a_problem_for_check(self):
        write_app(self.apps, "post", POST, {"index.md": "![a](%61.png)\n\n![b](img%2fb.png)", "a.png": b"P",
                                            "img/b.png": b"P"})
        app, _ = load(self.apps, "post")
        problems = check_pages(app)
        self.assertEqual(len([p for p in problems if "an image address that is not allowed" in p]), 2, problems)
        self.assertNotIn("<img", app.pages["index.html"].body.decode())

    def test_a_path_the_server_would_not_serve_as_written_is_an_address_problem_for_check(self):
        # The board serves the exact path asked for. A browser keeps a trailing slash and an empty segment
        # and the checker once read a.png/. as a.png, a file the board answers 404 for at /post/a.png/.
        files = {"a.png": b"P", "img/a.png": b"P", "index.html": "x"}
        refused = ["a.png/.", "a.png/x/..", "./a.png", "img/../a.png", "img//a.png", "a.png/"]
        for number, written in enumerate(refused):
            for form in ("![a](%s)", "[a](%s)"):
                with self.subTest(form % written):
                    write_app(self.apps, f"p{number}{len(form)}", POST, dict(files, **{"notes.md": form % written}))
                    app, _ = load(self.apps, f"p{number}{len(form)}")
                    problems = check_pages(app)
                    self.assertEqual(len([p for p in problems if "that is not allowed" in p]), 1, problems)
                    self.assertNotIn("<img", app.pages["notes.html"].body.decode())
                    self.assertNotIn("<a href=\"%s" % written, app.pages["notes.html"].body.decode())
        for number, written in enumerate(["a.png", "img/a.png"]):
            with self.subTest(written):
                write_app(self.apps, f"ok{number}", POST, dict(files, **{"notes.md": f"![a]({written})"}))
                app, _ = load(self.apps, f"ok{number}")
                self.assertEqual(check_pages(app), [])

    def test_a_pins_markdown_is_capped_in_total(self):
        size = markdown.MAX_SOURCE_BYTES - 10
        files = {"index.md": "x"}
        files.update({f"p{i}.md": "a" * size for i in range(apps.MAX_MARKDOWN_BYTES // size + 1)})
        write_app(self.apps, "post", POST, files)
        self.assertIn("markdown", load(self.apps, "post")[0].error)

    def test_a_pins_rendered_pages_are_capped_in_total(self):
        write_app(self.apps, "post", POST, {"index.md": "a" * 2000, "b.md": "b" * 2000})
        with mock.patch.object(apps, "MAX_RENDERED_BYTES", 3000):
            self.assertIn("rendered", load(self.apps, "post")[0].error)

    def test_pages_count_toward_the_files_a_pin_may_serve(self):
        files = {"index.md": "x"}
        files.update({f"p{i}.md": "x" for i in range(apps.MAX_FILES)})
        write_app(self.apps, "post", POST, files)
        self.assertIn(f"more than {apps.MAX_FILES}", load(self.apps, "post")[0].error)

    def test_a_page_that_changed_since_the_scan_is_not_rendered(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "before"})
        scanned = apps._scan(folder)
        time.sleep(0.01)
        with open(os.path.join(folder, "www", "index.md"), "w") as handle:
            handle.write("after, and longer")
        app = apps.load("post", folder, lambda line: None, scanned)
        self.assertIn("changed", app.error)
        self.assertIsNone(load(self.apps, "post")[0].error)

    def test_a_linked_page_is_not_followed(self):
        outside = os.path.join(self.root, "outside.md")
        with open(outside, "w") as handle:
            handle.write("outside secret")
        folder = write_app(self.apps, "post", POST, {"index.md": "x"})
        os.symlink(outside, os.path.join(folder, "www", "notes.md"))
        app, _ = load(self.apps, "post")
        self.assertEqual(sorted(app.pages), ["index.html"])
        self.assertNotIn(b"outside secret", app.pages["index.html"].body)

    def test_rendering_waits_its_turn(self):
        write_app(self.apps, "post", POST, {"index.md": "x"})
        self.assertIsInstance(apps._RENDERING, type(apps.threading.Lock()))
        with mock.patch.object(apps, "_RENDERING") as lock:
            load(self.apps, "post")
        lock.__enter__.assert_called()


class ServingTests(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "post", POST, {"index.md": BODY, "notes/more.md": "More *notes*.",
                                            "img/a.png": b"PNGDATA"})

    def test_the_front_page_is_the_rendered_index(self):
        for path in ("/post/", "/post/index.html"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers["content-type"], HTML, path)
            self.assertEqual(headers["content-security-policy"], CSP, path)
            self.assertIn(b"<p>The <em>first</em> post", body, path)
            self.assertIn(b"<title>Legacy &amp; lore</title>", body, path)

    def test_a_page_in_a_folder_and_its_files(self):
        self.assertIn(b"<p>More <em>notes</em>.</p>", self.get("/post/notes/more.html")[2])
        self.assertEqual(self.get("/post/img/a.png")[2], b"PNGDATA")

    def test_the_server_decodes_no_path_so_an_encoded_one_is_not_served(self):
        # Why check refuses a percent-encoded address in a page: the file would be a 404.
        self.assertEqual(self.get("/post/img/a.png")[0], 200)
        for path in ("/post/img/%61.png", "/post/img%2fa.png", "/post/%69mg/a.png"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_the_markdown_itself_is_not_served(self):
        for path in ("/post/index.md", "/post/notes/more.md", "/post/notes/more"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_a_page_has_an_etag_and_answers_a_revalidation(self):
        status, headers, body = self.get("/post/")
        etag = headers["etag"]
        status, headers, body = self.request("GET", "/post/", headers={"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        self.assertEqual(headers["content-security-policy"], CSP)
        self.assertEqual(headers["cache-control"], "no-cache")

    def test_a_page_is_rendered_once_per_change_not_per_request(self):
        real = markdown.render
        with mock.patch.object(apps.markdown, "render", side_effect=real) as render:
            for _ in range(3):
                self.assertEqual(self.get("/post/")[0], 200)
            first = render.call_count
            self.assertLessEqual(first, 2)  # the index and notes/more, at the first load
            self.get("/post/notes/more.html")
            self.assertEqual(render.call_count, first)
            time.sleep(0.01)
            with open(os.path.join(self.apps, "post", "www", "index.md"), "w") as handle:
                handle.write("# Changed\n\nNew words.\n")
            self.assertIn(b"New words.", self.get("/post/")[2])
            self.assertGreater(render.call_count, first)

    def test_a_changed_title_changes_the_page_and_its_etag(self):
        before = self.get("/post/")[1]["etag"]
        time.sleep(0.01)
        write_app(self.apps, "post", dict(POST, title="Renamed"), {"index.md": BODY})
        status, headers, body = self.get("/post/")
        self.assertIn(b"<h1>Renamed</h1>", body)
        self.assertNotEqual(headers["etag"], before)

    def test_a_sandboxed_pins_markdown_is_not_served(self):
        write_app(self.apps, "sealed", dict(POST, sandbox=True), {"index.html": "<h1>s</h1>", "notes.md": "x"})
        self.assertEqual(self.get("/sealed/notes.html")[0], 404)
        self.assertEqual(self.get("/sealed/notes.md")[0], 404)


class GatedPagesTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"), admins=["fake:900"])
        self.host.providers = {"fake": {"name": "fake", "label": "Fake sign-in"}}
        write_app(self.apps, "coded", {"title": "Coded diary", "read": "code", "code": CODE},
                  {"index.md": "Coded *secret* words.", "more.md": "More secret."})
        write_app(self.apps, "kept", {"title": "Kept diary", "read": "people"},
                  {"index.md": "Kept *secret* words."})

    def person(self, provider_id, name):
        who, token = self.host.accounts.sign_in("fake", provider_id, name)
        return who, f"{signin.SESSION_COOKIE}={token}"

    def test_a_coded_page_is_not_served_without_the_code(self):
        for path in ("/coded/", "/coded/index.html", "/coded/more.html", "/coded/index.md"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(b'action="/_host/enter/coded"', body, path)
            self.assertNotIn(b"secret", body, path)
            self.assertNotIn(b"Coded diary", body, path)
            self.assertEqual(headers["cache-control"], "no-store", path)

    def test_with_the_code_the_page_is_served_privately(self):
        status, headers, _ = self.enter("coded", CODE)
        cookie = self.cookie_from(headers)
        status, headers, body = self.get("/coded/", cookie)
        self.assertIn(b"Coded <em>secret</em> words.", body)
        self.assertEqual(headers["cache-control"], "private, no-cache")
        self.assertIn(b"More secret.", self.get("/coded/more.html", cookie)[2])
        self.assertEqual(self.get("/coded/index.md", cookie)[0], 404)

    def test_a_kept_page_is_served_only_to_its_people(self):
        mara, mara_cookie = self.person("1", "Mara")
        _, odo_cookie = self.person("2", "Odo")
        for cookie in (None, odo_cookie):
            body = self.get("/kept/", cookie)[2]
            self.assertNotIn(b"secret", body)
            self.assertNotIn(b"Kept diary", body)
        self.assertTrue(self.host.accounts.share(mara["id"], "kept"))
        status, headers, body = self.get("/kept/", mara_cookie)
        self.assertIn(b"Kept <em>secret</em> words.", body)
        self.assertEqual(headers["cache-control"], "private, no-cache")


class CheckTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_a_good_page_says_what_it_will_render(self):
        folder = write_app(self.apps, "post", POST, {
            "index.md": "# A\n\nOne [link](notes.html) and ![a](img/a.png).\n\n- x\n- y\n\n> q\n\n---\n\n"
                        "*[HTML]: words\n",
            "notes.md": "Notes.", "img/a.png": b"PNG"})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)
        self.assertIn("page:      www/index.md, served as index.html: 1 heading, 2 paragraphs, 1 link, 1 image, "
                      "1 list, 1 blockquote, 1 rule, 1 abbreviation\n", out)
        self.assertIn("page:      www/notes.md, served as notes.html: 1 paragraph\n", out)
        self.assertIn("theme:     the board's, linked by 2 of 2 page(s)", out)
        self.assertIn("ready to pin", out)

    def test_each_thing_that_will_not_render_is_a_problem_with_its_line(self):
        folder = write_app(self.apps, "post", POST, {
            "index.md": "Fine.\n\n<b>bold</b>\n\n| a | b |\n| - | - |\n\n[x](javascript:alert(1))\n"})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/index.md: these parts will not render as markdown\n", err)
        self.assertIn("  line 3: raw HTML", err)
        self.assertIn("  line 6: a table", err)
        self.assertIn("  line 8: an address that is not allowed", err)
        self.assertIn("not ready to pin", err)

    def test_frontmatter_is_refused_and_says_where_the_facts_belong(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "---\ntitle: Legacy\n---\n\nBody.\n"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("line 1: the page starts with a frontmatter block", err)
        self.assertIn("app.json", err)

    def test_an_image_the_pin_does_not_hold_is_a_problem(self):
        folder = write_app(self.apps, "post", POST, {"notes/index.md": "![a](a.png)\n\n![b](b.png)",
                                                     "index.html": "x", "notes/b.png": b"PNG"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/notes/index.md: these images name files the pin does not serve\n", err)
        self.assertIn("  line 1: notes/a.png\n", err)
        self.assertNotIn("b.png", err)

    def test_an_image_path_is_quoted_when_it_could_hold_a_terminal_escape(self):
        # A percent-encoded escape is refused as an address and never decoded; a text-direction override
        # is a legal address, a file the pin does not serve, and is named with its escape written out.
        folder = write_app(self.apps, "post", POST, {"index.md": "![a](%1b%5B31mred.png)"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", err)
        folder = write_app(self.apps, "other", POST, {"index.md": "![a](\u202ered.png)"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("  line 1: '\\u202ered.png'\n", err)
        self.assertNotIn("\u202e", err)

    def test_a_page_and_its_twin_are_refused(self):
        code, _, err = self.run_check(write_app(self.apps, "post", POST, {"index.md": "x", "index.html": "y"}))
        self.assertEqual(code, 1)
        self.assertIn("www/index.md and www/index.html", err)

    def test_a_sandboxed_pins_markdown_is_a_problem(self):
        folder = write_app(self.apps, "sealed", dict(POST, sandbox=True), {"index.html": "x", "notes.md": "y"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/notes.md is not rendered: ", err)
        self.assertIn("sandboxed", err)

    def test_a_page_that_cannot_be_rendered_is_a_problem(self):
        folder = write_app(self.apps, "post", POST, {"index.md": "x", "latin.md": b"caf\xe9"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: www/latin.md is not rendered: it is not UTF-8 text", err)


if __name__ == "__main__":
    unittest.main()
