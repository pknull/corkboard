"""If-None-Match on a pin's files and rendered markdown pages, and what a 304
carries."""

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
