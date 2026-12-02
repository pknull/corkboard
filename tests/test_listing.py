"""The JSON listing of the board's listed pins, /_host/pins.json: the machine-readable
twin of the index page, with the frontmatter fields of each public pin's front page."""

import contextlib
import html
import io
import json
import os
import re
import time

from corkboard import apps, markdown, signin
from corkboard.__main__ import main
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

BASE = "https://board.example"
CODE = "dice-and-tea"
JSON_TYPE = "application/json; charset=utf-8"


def block(*lines, body="# Post\n\nBody.\n"):
    return "---\n" + "".join(line + "\n" for line in lines) + "---\n\n" + body


HOSTILE = "<script>alert(\"x\")</script> & 'q' é \U0001f600"


class ListingCase(ServerCase):
    host_options = {"config": {"public_url": BASE, "admins": [], "providers": {}}}

    def setUp(self):
        super().setUp()
        pins = {
            # dated, public, with fields
            "alpha": ({"title": "Alpha \"post\"", "description": "The <first> & best", "listed": True,
                       "published": "2026-08-09"},
                      {"index.md": block("kind: essay", "gptzero: 91% collab", "note: " + HOSTILE)}),
            # a later date
            "gamma": ({"title": "Gamma", "listed": True, "published": "2026-11-30"},
                      {"index.md": block("kind: note")}),
            # undated, public, with fields
            "beta": ({"title": "Beta", "description": "Undated", "listed": True},
                     {"index.md": block("kind: draft")}),
            # unlisted: never appears, whatever its fields
            "quiet": ({"title": "Quiet", "published": "2026-12-01"}, {"index.md": block("kind: secret")}),
            # behind a code: listed, fields left out
            "coded": ({"title": "Coded", "description": "Needs a code", "listed": True, "read": "code",
                       "code": CODE, "published": "2026-10-01"}, {"index.md": block("kind: private")}),
            # behind a people list
            "people": ({"title": "People", "description": "For some", "listed": True, "read": "people"},
                       {"index.md": block("kind: private")}),
            # no markdown at all
            "plain": ({"title": "Plain", "listed": True}, {"index.html": "<h1>hi</h1>"}),
            # a sandboxed pin: its markdown is not rendered
            "boxed": ({"title": "Boxed", "listed": True, "sandbox": True},
                      {"index.html": "<h1>box</h1>", "index.md": block("kind: essay")}),
            # a front page whose frontmatter is not what the board reads: the pin does not load
            "bad": ({"title": "Bad", "listed": True}, {"index.md": block("Kind: essay")}),
            # fields on a page that is not the front page
            "notes": ({"title": "Notes", "listed": True}, {"index.html": "x", "notes.md": block("kind: note")}),
            # a pin that does not load
            "broken": ("{", {"index.html": "x"}),
        }
        for name, (manifest, files) in pins.items():
            write_app(self.apps, name, manifest, files)

    def listing(self, path="/_host/pins.json", method="GET", headers=None):
        status, got, body = self.request(method, path, headers=headers)
        return status, got, body

    def document(self):
        status, headers, body = self.listing()
        self.assertEqual(status, 200)
        return json.loads(body)

    def pins(self):
        return {pin["name"]: pin for pin in self.document()["pins"]}


class ShapeTests(ListingCase):
    def test_the_document_is_a_pins_list_with_each_pin_in_the_stated_shape(self):
        document = self.document()
        self.assertEqual(list(document), ["pins"])
        for pin in document["pins"]:
            self.assertEqual(list(pin), ["name", "url", "title", "description", "published", "access", "fields"])

    def test_one_dated_public_pin_exactly(self):
        expected = {"name": "alpha", "url": BASE + "/alpha/", "title": "Alpha \"post\"",
                    "description": "The <first> & best", "published": "2026-08-09", "access": "public",
                    "fields": {"kind": "essay", "gptzero": "91% collab", "note": HOSTILE}}
        found = [pin for pin in self.document()["pins"] if pin["name"] == "alpha"]
        self.assertEqual(found, [expected])

    def test_the_bytes_are_what_the_standard_encoder_writes(self):
        status, headers, body = self.listing()
        document = json.loads(body)
        again = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.assertEqual(body, again)

    def test_fields_keep_the_order_written(self):
        self.assertEqual(list(self.pins()["alpha"]["fields"]), ["kind", "gptzero", "note"])

    def test_an_undated_pin_has_a_null_date(self):
        self.assertIsNone(self.pins()["beta"]["published"])
        self.assertEqual(self.pins()["beta"]["description"], "Undated")

    def test_a_pin_without_a_description_has_an_empty_one(self):
        self.assertEqual(self.pins()["gamma"]["description"], "")

    def test_access_says_what_the_index_badge_says(self):
        pins = self.pins()
        self.assertEqual({name: pin["access"] for name, pin in pins.items()},
                         {"alpha": "public", "gamma": "public", "beta": "public", "coded": "code",
                          "people": "people", "plain": "public", "boxed": "public", "notes": "public"})
        index = self.get("/")[2].decode()
        self.assertIn("access code needed", index)
        self.assertIn("sign-in needed", index)

    def test_a_hostile_value_is_data_only(self):
        status, headers, body = self.listing()
        self.assertEqual(self.pins()["alpha"]["fields"]["note"], HOSTILE)
        self.assertEqual(headers["x-content-type-options"], "nosniff")


class WhichPinsTests(ListingCase):
    def test_exactly_the_pins_the_index_lists_in_the_index_order(self):
        index = self.get("/")[2].decode()
        from_index = re.findall(r'<li><a href="/([a-z0-9-]+)/">', index)
        from_listing = [pin["name"] for pin in self.document()["pins"]]
        self.assertEqual(from_listing, from_index)
        self.assertEqual(from_listing[:3], ["gamma", "coded", "alpha"])  # dated, newest first, then by title
        self.assertEqual(from_listing[3:], sorted(from_listing[3:]))

    def test_an_unlisted_pin_never_appears(self):
        self.assertNotIn("quiet", self.pins())
        self.assertNotIn("Quiet", self.listing()[2].decode())
        self.assertNotIn("secret", self.listing()[2].decode())

    def test_a_pin_that_does_not_load_never_appears(self):
        self.assertNotIn("broken", self.pins())

    def test_every_title_and_description_is_the_index_s(self):
        index = self.get("/")[2].decode()
        for pin in self.document()["pins"]:
            self.assertIn(f'<a href="/{pin["name"]}/">{html.escape(pin["title"])}</a>', index)
            self.assertIn(f"<span>{html.escape(pin['description'])}</span>", index)


class FieldsTests(ListingCase):
    def test_fields_of_a_public_pin_are_given(self):
        self.assertEqual(self.pins()["beta"]["fields"], {"kind": "draft"})
        self.assertEqual(self.pins()["gamma"]["fields"], {"kind": "note"})

    def test_a_listed_pin_behind_a_code_or_a_people_list_gives_its_fields_too(self):
        # The owner's ruling: frontmatter holds tags, not content, so any pin the index lists gives it.
        pins = self.pins()
        self.assertEqual(pins["coded"]["fields"], {"kind": "private"})
        self.assertEqual(pins["people"]["fields"], {"kind": "private"})
        self.assertEqual(pins["coded"]["access"], "code")
        self.assertEqual(pins["people"]["access"], "people")
        self.assertEqual(pins["coded"]["title"], "Coded")
        self.assertEqual(pins["coded"]["description"], "Needs a code")

    def test_an_unlisted_pin_behind_a_code_still_gives_nothing(self):
        write_app(self.apps, "hidden", {"title": "Hidden", "read": "code", "code": CODE, "published": "2026-12-01"},
                  {"index.md": block("kind: unlisted-secret")})
        self.assertNotIn("hidden", self.pins())
        self.assertNotIn("unlisted-secret", self.listing()[2].decode())

    def test_the_code_is_never_in_the_document(self):
        self.assertNotIn(CODE, self.listing()[2].decode())

    def test_a_pin_with_no_markdown_has_none(self):
        self.assertEqual(self.pins()["plain"]["fields"], {})

    def test_a_sandboxed_pin_has_none(self):
        self.assertEqual(self.pins()["boxed"]["fields"], {})

    def test_a_list_field_is_a_json_array_in_the_order_written(self):
        write_app(self.apps, "beta", {"title": "Beta", "description": "Undated", "listed": True},
                  {"index.md": block("kind: draft", "tags: [zeta, alpha, mid]", "also:", "  - two words", "  - '<b>x</b>'")})
        fields = self.pins()["beta"]["fields"]
        self.assertEqual(fields, {"kind": "draft", "tags": ["zeta", "alpha", "mid"], "also": ["two words", "<b>x</b>"]})
        self.assertEqual(list(fields), ["kind", "tags", "also"])
        body = self.listing()[2].decode()
        self.assertIn('"tags":["zeta","alpha","mid"]', body)

    def test_the_types_of_the_values_are_json_types(self):
        write_app(self.apps, "beta", {"title": "Beta", "listed": True},
                  {"index.md": block("rating: 5", "score: 5.0", "text: \"5\"", "draft: true", "off: \"false\"",
                                     "nothing: null", "zero: -0", "year: 007", "big: 1234567890123456",
                                     "tags: [1, \"2\", true, three]", "more:", "  - 4.5", "  - false", "  - 'x'")})
        status, headers, body = self.listing()
        text = body.decode()
        for piece in ('"rating":5,', '"score":5.0,', '"text":"5",', '"draft":true,', '"off":"false",',
                      '"nothing":"null",', '"zero":0,', '"year":"007",', '"big":"1234567890123456",',
                      '"tags":[1,"2",true,"three"]', '"more":[4.5,false,"x"]'):
            self.assertIn(piece, text)
        fields = self.pins()["beta"]["fields"]
        self.assertIs(type(fields["rating"]), int)
        self.assertIs(type(fields["score"]), float)
        self.assertIs(fields["draft"], True)
        self.assertEqual([type(item) for item in fields["tags"]], [int, str, bool, str])

    def test_the_document_never_holds_nan_or_infinity(self):
        write_app(self.apps, "beta", {"title": "Beta", "listed": True},
                  {"index.md": block("a: NaN", "b: Infinity", "c: -Infinity", "d: [nan, inf, 1e999]")})
        body = self.listing()[2]
        json.loads(body, parse_constant=lambda name: self.fail(f"{name} in the document"))
        self.assertEqual(self.pins()["beta"]["fields"],
                         {"a": "NaN", "b": "Infinity", "c": "-Infinity", "d": ["nan", "inf", "1e999"]})

    def test_a_list_field_of_a_pin_behind_a_code_is_given_too(self):
        write_app(self.apps, "coded", {"title": "Coded", "listed": True, "read": "code", "code": CODE},
                  {"index.md": block("tags:", "  - a", "  - b")})
        self.assertEqual(self.pins()["coded"]["fields"], {"tags": ["a", "b"]})

    def test_a_front_page_with_a_bad_list_is_not_listed(self):
        write_app(self.apps, "worse", {"title": "Worse", "listed": True}, {"index.md": block("kind: x", "tags: [a, b")})
        self.assertNotIn("worse", self.pins())
        self.assertEqual(self.get("/worse/")[0], 503)

    def test_a_front_page_with_malformed_frontmatter_is_not_listed(self):
        self.assertNotIn("bad", self.pins())
        self.assertEqual(self.get("/bad/")[0], 503)

    def test_only_the_front_page_s_fields_are_given(self):
        self.assertEqual(self.pins()["notes"]["fields"], {})


class RequestTests(ListingCase):
    def test_get_answers_json_with_the_index_s_cache_rule(self):
        status, headers, body = self.listing()
        index_headers = self.get("/")[1]
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], JSON_TYPE)
        self.assertEqual(headers["cache-control"], index_headers["cache-control"])
        self.assertEqual(headers["cache-control"], "no-store")

    def test_no_cookie_is_needed_none_is_set_and_no_cross_origin_header_is_sent(self):
        status, headers, body = self.listing()
        self.assertEqual(status, 200)
        self.assertNotIn("set-cookie", headers)
        self.assertFalse([name for name in headers if name.startswith("access-control-")], headers)
        self.assertEqual(headers["content-security-policy"], self.get("/")[1]["content-security-policy"])

    def test_head_answers_the_same_headers_and_no_body(self):
        status, headers, body = self.listing()
        head_status, head_headers, head_body = self.listing(method="HEAD")
        self.assertEqual((head_status, head_body), (200, b""))
        self.assertEqual(head_headers["content-type"], JSON_TYPE)
        self.assertEqual(head_headers["content-length"], str(len(body)))
        self.assertEqual(head_headers["cache-control"], headers["cache-control"])

    def test_a_query_string_changes_nothing(self):
        self.assertEqual(self.listing("/_host/pins.json?x=1&y=2")[2], self.listing()[2])

    def test_a_fragment_changes_nothing(self):
        self.assertEqual(self.listing("/_host/pins.json#top")[2], self.listing()[2])

    def test_a_trailing_slash_is_not_found(self):
        self.assertEqual(self.listing("/_host/pins.json/")[0], 404)

    def test_other_spellings_are_not_found(self):
        for path in ("/_host/pins", "/_host/Pins.json", "/_host/pins.json.", "/_host//pins.json", "/pins.json",
                     "/_host/pins.json/x", "/_host/%70ins.json"):
            with self.subTest(path):
                self.assertEqual(self.listing(path)[0], 404)

    def test_post_and_other_methods_are_refused_with_allow(self):
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            with self.subTest(method):
                status, headers, body = self.request(method, "/_host/pins.json", body=b"x")
                self.assertEqual(status, 405)
                self.assertEqual(headers["allow"], "GET, HEAD")

    def test_a_signed_in_visitor_and_an_admin_get_the_same_document(self):
        anyone = self.listing()[2]
        self.host.identify = lambda handler: {"id": "u_root", "name": "Root", "admin": True}
        self.host.admins = frozenset({"u_root"})
        self.assertEqual(self.listing()[2], anyone)
        self.host.identify = lambda handler: {"id": "u_a", "name": "A", "admin": False}
        self.assertEqual(self.listing()[2], anyone)

    def test_a_visitor_with_the_pin_s_code_cookie_gets_the_same_document(self):
        anyone = self.listing()[2]
        status, headers, _ = self.enter("coded", CODE)
        cookie = self.cookie_from(headers)
        self.assertEqual(self.request("GET", "/_host/pins.json", headers={"Cookie": cookie})[2], anyone)

    def test_a_range_request_gets_the_whole_document_with_200(self):
        status, _, whole = self.listing()
        for header in ("bytes=0-10", "bytes=5-", "bytes=-20", "bytes=0-1,3-4", "bytes=999999-"):
            with self.subTest(header):
                status, headers, body = self.listing(headers={"Range": header})
                self.assertEqual(status, 200)
                self.assertEqual(body, whole)
                self.assertNotIn("content-range", headers)

    def test_a_conditional_request_gets_the_whole_document_with_200(self):
        status, headers, whole = self.listing()
        for name, value in (("If-None-Match", '"anything"'), ("If-None-Match", "*"),
                            ("If-Modified-Since", "Wed, 21 Oct 2037 07:28:00 GMT"),
                            ("If-Match", '"anything"'), ("If-Unmodified-Since", "Wed, 21 Oct 1970 07:28:00 GMT"),
                            ("If-Range", '"anything"')):
            with self.subTest(name=name, value=value):
                got_status, got_headers, body = self.listing(headers={name: value})
                self.assertEqual(got_status, 200)
                self.assertEqual(body, whole)
        etag = headers.get("etag")
        if etag:  # the listing offers none; if it ever does, naming it must still not give a 304
            self.assertEqual(self.listing(headers={"If-None-Match": etag})[0], 200)

    def test_a_hostile_host_or_forwarded_host_does_not_change_a_url(self):
        status, _, normal = self.listing()
        for headers in ({"Host": "evil.example"}, {"X-Forwarded-Host": "evil.example"},
                        {"X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "http"},
                        {"Host": "evil.example", "X-Forwarded-Host": "evil.example:8080", "Forwarded": "host=evil.example"},
                        {"Host": "owner:password@evil.example"}):
            with self.subTest(headers=headers):
                status, _, body = self.listing(headers=headers)
                self.assertEqual(body, normal)
                self.assertNotIn(b"evil.example", body)
                self.assertTrue(all(pin["url"].startswith(BASE + "/") for pin in json.loads(body)["pins"]))

    def test_a_number_is_written_as_the_shortest_float_that_reads_back(self):
        write_app(self.apps, "beta", {"title": "Beta", "listed": True},
                  {"index.md": block("a: 0.10", "b: 1.50", "c: 5.0", "d: [0.10, 2.50]")})
        body = self.listing()[2]
        self.assertIn(b'"fields":{"a":0.1,"b":1.5,"c":5.0,"d":[0.1,2.5]}', body)

    def test_a_key_named_constructor_is_given_and_proto_is_refused_to_the_page(self):
        write_app(self.apps, "beta", {"title": "Beta", "listed": True},
                  {"index.md": block("constructor: x", "prototype: y", "hasownproperty: z")})
        self.assertIn(b'"fields":{"constructor":"x","prototype":"y","hasownproperty":"z"}', self.listing()[2])
        write_app(self.apps, "beta", {"title": "Beta", "listed": True},
                  {"index.md": block("kind: essay", "__proto__: x")})
        self.assertNotIn("beta", self.pins())
        self.assertEqual(self.get("/beta/")[0], 503)
        self.assertNotIn(b"__proto__", self.listing()[2])

    def test_the_reply_is_valid_json_for_whatever_the_pins_hold(self):
        json.loads(self.listing()[2])


class NoAddressConfiguredTests(ServerCase):
    def test_without_a_public_address_a_url_is_the_pin_s_path(self):
        write_app(self.apps, "alpha", {"title": "Alpha", "listed": True}, {"index.md": block("kind: essay")})
        status, headers, body = self.request("GET", "/_host/pins.json")
        self.assertEqual(json.loads(body)["pins"][0]["url"], "/alpha/")

    def test_a_hostile_host_or_forwarded_host_does_not_change_that_url(self):
        write_app(self.apps, "alpha", {"title": "Alpha", "listed": True}, {"index.md": block("kind: essay")})
        for headers in ({"Host": "evil.example"}, {"X-Forwarded-Host": "evil.example"},
                        {"Host": "evil.example", "X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "https"}):
            with self.subTest(headers=headers):
                status, _, body = self.request("GET", "/_host/pins.json", headers=headers)
                self.assertEqual(json.loads(body)["pins"][0]["url"], "/alpha/")
                self.assertNotIn(b"evil.example", body)

    def test_an_empty_board_has_an_empty_list(self):
        status, headers, body = self.request("GET", "/_host/pins.json")
        self.assertEqual((status, json.loads(body)), (200, {"pins": []}))


class WhenItIsBuiltTests(ListingCase):
    def test_the_document_is_kept_between_requests_while_no_pin_changes(self):
        first = self.host.registry.listing(BASE)
        self.assertIs(self.host.registry.listing(BASE), first)
        self.assertIs(self.host.registry.listing(BASE), first)

    def test_a_changed_front_page_changes_the_document(self):
        before = self.listing()[2]
        time.sleep(0.01)
        write_app(self.apps, "beta", {"title": "Beta", "description": "Undated", "listed": True},
                  {"index.md": block("kind: published", "tags: a, b")})
        after = self.pins()["beta"]["fields"]
        self.assertEqual(after, {"kind": "published", "tags": "a, b"})
        self.assertNotEqual(self.listing()[2], before)

    def test_a_changed_manifest_changes_the_document(self):
        write_app(self.apps, "plain", {"title": "Plain renamed", "listed": True}, {"index.html": "<h1>hi</h1>"})
        self.assertEqual(self.pins()["plain"]["title"], "Plain renamed")

    def test_a_pin_taken_down_leaves_the_document(self):
        import shutil
        before = self.listing()[2]  # the document is built and kept, with the pin in it
        self.assertIn("beta", self.pins())
        shutil.rmtree(self.apps + "/beta")
        self.assertNotIn("beta", self.pins())
        self.assertNotEqual(self.listing()[2], before)
        self.assertIn(b'"name":"alpha"', self.listing()[2])  # and the others are still there

    def test_a_pin_made_unlisted_leaves_the_document(self):
        before = self.listing()[2]
        self.assertIn("beta", self.pins())
        write_app(self.apps, "beta", {"title": "Beta", "listed": False}, {"index.md": block("kind: draft")})
        self.assertNotIn("beta", self.pins())
        self.assertNotEqual(self.listing()[2], before)
        self.assertIn(b'"name":"alpha"', self.listing()[2])

    def test_the_public_address_is_part_of_what_the_document_is_built_from(self):
        one = self.host.registry.listing("https://one.example")
        two = self.host.registry.listing("https://two.example")
        self.assertIn(b"https://one.example/alpha/", one)
        self.assertIn(b"https://two.example/alpha/", two)

    def test_requests_for_the_listing_do_not_render_pages(self):
        from unittest import mock
        from corkboard import markdown
        status, _, first = self.listing()
        self.assertEqual(status, 200)
        names = [pin["name"] for pin in json.loads(first)["pins"]]
        self.assertIn("alpha", names)
        # If rendering ran on a request it would raise; Registry.get would turn that into a pin that did
        # not load, and the document would lose it. So the replies are what show it, and so does the count.
        with mock.patch.object(markdown, "render", side_effect=AssertionError("rendered on a request")) as render:
            for _ in range(3):
                status, _, body = self.listing()
                self.assertEqual(status, 200)
                self.assertEqual(body, first)
                self.assertEqual(self.get("/alpha/")[0], 200)
            self.assertEqual(render.call_count, 0)

    def test_the_test_above_would_notice_rendering(self):
        # The same setting with a folder that changed: the render runs, is refused by the patch, and the
        # pin drops out of the document, which the replies show.
        from unittest import mock
        from corkboard import markdown
        first = self.listing()[2]
        time.sleep(0.01)
        write_app(self.apps, "beta", {"title": "Beta", "description": "Undated", "listed": True},
                  {"index.md": block("kind: changed")})
        with mock.patch.object(markdown, "render", side_effect=AssertionError("rendered")) as render:
            body = self.listing()[2]
            self.assertGreater(render.call_count, 0)
        self.assertNotEqual(body, first)
        self.assertNotIn("beta", [pin["name"] for pin in json.loads(body)["pins"]])


class SizeTests(TempDirCase):
    """One pin's entry in the listing stays under the stated ceiling: the largest entries found are built
    and measured. Nothing enforces it: the limits on a name, an address, a title, a description and a
    frontmatter block do."""

    wide = "\U0001f600"  # four bytes of UTF-8
    # The fields of the largest `fields` object a 4096-byte block can give. Each byte of the block
    # becomes at most two bytes of JSON (a backslash is written \\), and a list of 32 items
    # adds 30 more than a text does; found by searching every combination of up to 12 texts and lists,
    # which gives these shapes, as (items, characters in each).
    SHAPES = [(31, 22), (32, 20), (32, 64)] + [(32, 1)] * 9
    # A second review found a block one byte of JSON larger: twelve full lists, the first made of 30
    # items of 22, one of 20 and one of 1.
    LARGER_FIRST = [22] * 30 + [20, 1]

    def worst_block(self, first=None):
        lines = [f"{chr(ord('a') + number)}:[" + ",".join(["\\" * width] * items) + "]"
                 for number, (items, width) in enumerate(self.SHAPES)]
        if first is not None:
            lines[0] = "a:[" + ",".join("\\" * width for width in first) + "]"
        return "---\n" + "\n".join(lines) + "\n---\n\nBody.\n"

    def worst_address(self):
        """The longest public address the host accepts, 255 characters, written with the characters that
        take the most bytes in JSON: a control character is written \\u00XX, six bytes."""
        return "https://" + "\x01" * (255 - len("https://"))

    def worst_entry(self):
        write_app(self.apps, "w" * 32, {"title": self.wide * 80, "description": self.wide * 200, "listed": True,
                                         "published": "2026-12-01", "read": "people"},
                  {"index.md": self.worst_block()})
        registry = apps.Registry(self.apps, check_interval=0)
        document = json.loads(registry.listing(self.worst_address()))
        entry = document["pins"][0]
        return registry, entry, json.dumps(entry, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    def test_the_worst_block_is_the_largest_block_and_fits(self):
        text = self.worst_block()
        written = text.split("\n\nBody.")[0]
        self.assertEqual(len(written.encode("utf-8")), markdown.MAX_FRONTMATTER_BYTES)
        rendered = markdown.render(text.encode("utf-8"))
        self.assertEqual([len(value) for _, value in rendered.fields], [items for items, _ in self.SHAPES])

    def test_the_worst_address_is_one_the_host_accepts(self):
        path = os.path.join(self.root, "host.json")
        with open(path, "w") as handle:
            json.dump({"public_url": self.worst_address()}, handle)
        self.assertEqual(signin.load_config(path, None)["public_url"], self.worst_address())
        self.assertEqual(len(self.worst_address()), 255)

    def test_the_largest_entries_found_are_under_the_ceiling(self):
        _, entry, text = self.worst_entry()
        self.assertEqual(len(entry["fields"]), 12)
        self.assertEqual(len(entry["title"]), 80)
        self.assertEqual(len(entry["description"]), 200)
        self.assertGreater(len(text.encode("utf-8")), 11000)  # the sample is a large one, not a small one
        self.assertLess(len(text.encode("utf-8")), apps.MAX_LISTING_BYTES_PER_PIN)

    def test_the_larger_block_a_review_found_is_under_the_ceiling_on_the_wire(self):
        text = self.worst_block(self.LARGER_FIRST)
        self.assertEqual(len(text.split("\n\nBody.")[0].encode("utf-8")), markdown.MAX_FRONTMATTER_BYTES)
        write_app(self.apps, "w" * 32, {"title": self.wide * 80, "description": self.wide * 200, "listed": True,
                                         "published": "2026-12-01", "read": "people"}, {"index.md": text})
        body = apps.Registry(self.apps, check_interval=0).listing(self.worst_address())
        self.assertEqual(len(json.loads(body)["pins"][0]["fields"]), 12)
        # the whole one-pin document as served, framing included
        self.assertGreater(len(body), 11000)
        self.assertLess(len(body), apps.MAX_LISTING_BYTES_PER_PIN)

    def test_a_different_worst_case_is_smaller(self):
        # twelve texts of 200 backslashes, the other way to fill twelve fields, give less
        lines = [f"{chr(ord('a') + n)}: " + "\\" * 200 for n in range(12)]
        write_app(self.apps, "w" * 32, {"title": self.wide * 80, "description": self.wide * 200, "listed": True,
                                         "published": "2026-12-01"},
                  {"index.md": "---\n" + "\n".join(lines) + "\n---\n"})
        body = apps.Registry(self.apps, check_interval=0).listing(self.worst_address())
        self.assertLess(len(body), apps.MAX_LISTING_BYTES_PER_PIN)

    def test_a_hundred_large_pins_stay_under_a_hundred_ceilings(self):
        for number in range(100):
            write_app(self.apps, f"pin{number}", {"title": self.wide * 80, "description": self.wide * 200,
                                                  "listed": True, "published": "2026-12-01"},
                      {"index.md": self.worst_block()})
        body = apps.Registry(self.apps, check_interval=0).listing(self.worst_address())
        self.assertLess(len(body), 100 * apps.MAX_LISTING_BYTES_PER_PIN)


class CheckTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_check_says_where_the_fields_go(self):
        cases = [
            ("an ordinary public listed pin", {"title": "Q", "listed": True},
             "listing:   the fields of www/index.md are in /_host/pins.json"),
            ("an unlisted pin", {"title": "Q"}, "listing:   not listed, so nothing of this pin is in /_host/pins.json"),
            ("a pin behind a code", {"title": "Q", "listed": True, "read": "code", "code": CODE},
             "listing:   the fields of www/index.md are in /_host/pins.json, which anyone can read, "
             "though read is code: put nothing private in them"),
            ("a pin behind a people list", {"title": "Q", "listed": True, "read": "people"},
             "listing:   the fields of www/index.md are in /_host/pins.json, which anyone can read, "
             "though read is people: put nothing private in them"),
        ]
        for number, (name, manifest, line) in enumerate(cases):
            with self.subTest(name):
                folder = write_app(self.apps, f"pin{number}", manifest, {"index.md": block("kind: essay")})
                code, out, err = self.run_check(folder)
                self.assertEqual(code, 0, err)
                self.assertIn(line, out)

    def test_check_says_when_only_another_page_has_fields(self):
        folder = write_app(self.apps, "post", {"title": "Q", "listed": True},
                           {"index.md": "Front.\n", "notes.md": block("kind: note")})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)
        self.assertIn('field:     www/notes.md: kind = "note"\n', out)
        self.assertIn("listing:   listed, but only the fields of www/index.md are in /_host/pins.json", out)

    def test_check_says_nothing_of_the_listing_for_a_pin_with_no_fields(self):
        folder = write_app(self.apps, "post", {"title": "Q", "listed": True}, {"index.md": "# Hi\n"})
        code, out, err = self.run_check(folder)
        self.assertEqual(code, 0, err)
        self.assertNotIn("listing:", out)
