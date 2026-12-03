"""If-None-Match on a pin's files and rendered markdown pages, and what a 304
carries."""

import http.client
import os

from corkboard.server import CSP
from tests.support import write_app
from tests.test_server import ServerCase

# A pin's own file, and a page the board renders from markdown.
PATHS = ("/shelf/a.css", "/post/")


class IfNoneMatchCase(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "Shelf"}, {"index.html": "<h1>shelf</h1>", "a.css": "a{}"})
        write_app(self.apps, "post", {"title": "Post"}, {"index.md": "# Post\n\nWords.\n"})
        write_app(self.apps, "agenda", {"title": "Agenda", "read": "code", "code": "dice-and-tea"})

    def ask(self, path, field, method="GET"):
        return self.request(method, path, headers={"If-None-Match": field})

    def answers(self, fields, expected):
        for path in PATHS:
            etag = self.get(path)[1]["etag"]
            for field in fields:
                sent = field.replace("E", etag)
                for method in ("GET", "HEAD"):
                    with self.subTest(path=path, field=field, method=method):
                        self.assertEqual(self.ask(path, sent, method)[0], expected)

    def test_the_tag_itself_matches(self):
        self.answers(("E", '"other", E', 'E ,"other"'), 304)

    def test_a_weak_tag_matches(self):
        self.answers(("W/E", '"other", W/E', 'W/E, "other"', 'W/"other",W/E'), 304)

    def test_a_star_matches_whatever_there_is(self):
        self.answers(("*", "* "), 304)

    def ask_in_lines(self, path, fields):
        """The status for a request with one If-None-Match line for each of `fields`."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("GET", path)
            for field in fields:
                conn.putheader("If-None-Match", field)
            conn.endheaders()
            return conn.getresponse().status
        finally:
            conn.close()

    def test_several_lines_are_one_list(self):
        for path in PATHS:
            etag = self.get(path)[1]["etag"]
            for fields, expected in (((etag, '"other"'), 304), (('"other"', "W/" + etag), 304),
                                     (('"other"', '"more"', etag), 304), (('"other"', '"more"'), 200),
                                     (("*", '"other"'), 200), (('"other"', "*"), 200)):
                with self.subTest(path=path, fields=fields):
                    self.assertEqual(self.ask_in_lines(path, fields), expected)

    def test_what_names_something_else_does_not_match(self):
        self.answers(('"other"', 'W/"other"', "w/E", "W/W/E", "W/ E", '*, "other"', '"other", *', "W/*", "**", ""), 200)

    def test_a_tag_without_its_quotes_does_not_match(self):
        for path in PATHS:
            bare = self.get(path)[1]["etag"].strip('"')
            for field in (bare, "W/" + bare):
                with self.subTest(path=path, field=field):
                    self.assertEqual(self.ask(path, field)[0], 200)

    def test_a_304_names_no_length_and_keeps_what_a_cache_needs(self):
        for path in PATHS:
            etag = self.get(path)[1]["etag"]
            for field in (etag, "W/" + etag, "*"):
                for method in ("GET", "HEAD"):
                    with self.subTest(path=path, field=field, method=method):
                        status, headers, body = self.ask(path, field, method)
                        self.assertEqual((status, body), (304, b""))
                        self.assertNotIn("content-length", headers)
                        self.assertEqual(headers["etag"], etag)
                        self.assertEqual(headers["cache-control"], "no-cache")
                        self.assertEqual(headers["content-security-policy"], CSP)

    def test_every_other_reply_still_names_its_length(self):
        for path in PATHS:
            status, headers, body = self.get(path)
            self.assertEqual((status, headers["content-length"]), (200, str(len(body))))
            status, head, nothing = self.request("HEAD", path)
            self.assertEqual((status, head["content-length"], nothing), (200, str(len(body)), b""))
        self.assertEqual(self.get("/shelf")[1]["content-length"], "0")  # the 308 to the slash

    def test_a_star_matches_nothing_where_there_is_nothing_to_have(self):
        self.assertEqual(self.ask("/shelf/missing.css", "*")[0], 404)
        self.assertEqual(self.ask("/nowhere/", "*")[0], 404)
        self.assertEqual(self.ask("/shelf/a.css", "*", "POST")[0], 405)

    def test_a_star_is_not_a_way_past_the_gate(self):
        status, headers, body = self.ask("/agenda/", "*")
        self.assertEqual(status, 200)
        self.assertIn(b"Access code needed", body)
        self.assertNotIn("etag", headers)


class FileNoLongerAsLoadedTests(ServerCase):
    """A file removed or rewritten while the board still holds what it read of
    the folder: no tag, and no star, confirms the file that was."""

    def setUp(self):
        super().setUp()
        write_app(self.apps, "shelf", {"title": "Shelf"})
        self.file = os.path.join(self.apps, "shelf", "www", "a.css")

    def write(self, text):
        with open(self.file, "w") as handle:
            handle.write(text)

    def loaded(self):
        """The file's tag as the board has just read it; the folder is then not looked at again."""
        self.write("a{}")
        self.host.registry.check_interval = 0
        etag = self.get("/shelf/a.css")[1]["etag"]
        self.host.registry.check_interval = 3600
        return etag

    def ask(self, method, field):
        return self.request(method, "/shelf/a.css", headers={"If-None-Match": field})

    def test_a_file_that_is_gone_is_not_found_whatever_is_held(self):
        etag = self.loaded()
        os.remove(self.file)
        for field in (etag, "W/" + etag, '"other", W/' + etag, "*"):
            for method in ("GET", "HEAD"):
                with self.subTest(field=field, method=method):
                    self.assertEqual(self.ask(method, field)[0], 404)
        self.assertEqual(self.get("/shelf/a.css")[0], 404)

    def test_the_old_tag_does_not_confirm_a_file_that_has_changed(self):
        for field in ("E", "W/E", '"other", W/E'):
            for method, expected in (("GET", b"a{color:red}"), ("HEAD", b"")):
                with self.subTest(field=field, method=method):
                    etag = self.loaded()
                    self.write("a{color:red}")
                    status, headers, body = self.ask(method, field.replace("E", etag))
                    self.assertEqual((status, body), (200, expected))
                    self.assertNotEqual(headers["etag"], etag)

    def test_a_star_is_answered_only_for_the_file_as_it_now_is(self):
        # The folder is read again first; the star then matches what is there, under its new tag.
        for method in ("GET", "HEAD"):
            with self.subTest(method=method):
                etag = self.loaded()
                self.write("a{color:red}")
                status, headers, body = self.ask(method, "*")
                self.assertEqual((status, body), (304, b""))
                self.assertNotEqual(headers["etag"], etag)
                self.assertEqual(headers["etag"], self.get("/shelf/a.css")[1]["etag"])
