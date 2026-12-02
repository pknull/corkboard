"""A pin's publish date: the manifest field, the index's order, and check."""

import contextlib
import io
import unittest

from corkboard import manifest
from corkboard.__main__ import main
from corkboard.apps import Registry
from corkboard.manifest import ManifestError
from corkboard.server import index_page
from tests.support import TempDirCase, write_app


class PublishedFieldTests(unittest.TestCase):
    def refuse(self, value):
        with self.assertRaises(ManifestError) as caught:
            manifest.validate({"title": "x", "published": value})
        return str(caught.exception)

    def test_absent_is_none(self):
        self.assertIsNone(manifest.validate({"title": "x"})["published"])

    def test_a_calendar_date_is_kept_as_written(self):
        self.assertEqual(manifest.validate({"title": "x", "published": "2026-08-09"})["published"], "2026-08-09")

    def test_a_date_in_the_future_is_allowed(self):
        self.assertEqual(manifest.validate({"title": "x", "published": "2999-01-01"})["published"], "2999-01-01")

    def test_a_wrong_shape_is_refused_and_says_the_shape(self):
        for bad in ("2026-8-9", "09-08-2026", "20260809", "2026-08-09T10:00", " 2026-08-09", "2026-08-09\n",
                    "August 9, 2026", "", 20260809, None, True, ["2026-08-09"]):
            message = self.refuse(bad)
            self.assertIn("published", message, bad)
            self.assertIn("YYYY-MM-DD", message, bad)

    def test_an_impossible_date_is_refused_and_says_so(self):
        for bad in ("2026-02-30", "2026-13-01", "2026-00-10", "2025-02-29", "0000-01-01"):
            message = self.refuse(bad)
            self.assertIn("published", message, bad)
            self.assertIn("not a date on the calendar", message, bad)
        self.assertEqual(manifest.validate({"title": "x", "published": "2024-02-29"})["published"], "2024-02-29")

    def test_the_page_is_handed_it(self):
        public = manifest.public(manifest.validate({"title": "x", "published": "2026-08-09"}))
        self.assertEqual(public["published"], "2026-08-09")


class IndexOrderTests(TempDirCase):
    def registry(self):
        return Registry(self.apps, check_interval=0)

    def test_dated_pins_first_newest_first_then_undated_by_title(self):
        pins = {
            "zebra": {"title": "Zebra", "listed": True},
            "apple": {"title": "apple", "listed": True},
            "old": {"title": "Old post", "listed": True, "published": "2025-11-28"},
            "new": {"title": "New post", "listed": True, "published": "2026-08-09"},
            "mid-b": {"title": "B same day", "listed": True, "published": "2026-05-04"},
            "mid-a": {"title": "a same day", "listed": True, "published": "2026-05-04"},
            "future": {"title": "Not yet", "listed": True, "published": "2999-01-01"},
        }
        for name, spec in pins.items():
            write_app(self.apps, name, spec)
        order = [app.name for app in self.registry().listed()]
        self.assertEqual(order, ["future", "new", "mid-a", "mid-b", "old", "apple", "zebra"])

    def test_an_unlisted_pin_is_not_on_the_index_whatever_its_date(self):
        write_app(self.apps, "shown", {"title": "Shown", "listed": True})
        write_app(self.apps, "hidden", {"title": "Hidden", "published": "2026-08-09"})
        self.assertEqual([app.name for app in self.registry().listed()], ["shown"])

    def test_the_people_page_keeps_its_order_by_title(self):
        write_app(self.apps, "b", {"title": "B", "read": "people", "published": "2026-01-01"})
        write_app(self.apps, "a", {"title": "A", "read": "people", "published": "2020-01-01"})
        self.assertEqual([app.name for app in self.registry().kept()], ["a", "b"])

    def test_the_index_shows_the_date_beside_the_title_in_a_time_element(self):
        write_app(self.apps, "post", {"title": "Legacy", "listed": True, "published": "2026-08-09"})
        write_app(self.apps, "shelf", {"title": "Shelf", "listed": True})
        text = index_page(self.registry().listed())
        self.assertIn('<a href="/post/">Legacy</a> <time datetime="2026-08-09">2026-08-09</time>', text)
        self.assertIn('<a href="/shelf/">Shelf</a><span>', text)
        self.assertEqual(text.count("<time"), 1)
        self.assertLess(text.index("/post/"), text.index("/shelf/"))


class CheckPrintsTheDateTests(TempDirCase):
    def run_check(self, folder):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", folder])
        return code, out.getvalue(), err.getvalue()

    def test_check_prints_the_date_or_none(self):
        code, out, _ = self.run_check(write_app(self.apps, "post", {"title": "x", "published": "2026-08-09"}))
        self.assertEqual(code, 0)
        self.assertIn("published: 2026-08-09\n", out)
        code, out, _ = self.run_check(write_app(self.apps, "plain", {"title": "x"}))
        self.assertEqual(code, 0)
        self.assertIn("published: none\n", out)

    def test_check_refuses_a_bad_date(self):
        code, _, err = self.run_check(write_app(self.apps, "post", {"title": "x", "published": "2026-02-30"}))
        self.assertEqual(code, 1)
        self.assertIn("published", err)


if __name__ == "__main__":
    unittest.main()
