import os
import unittest

from corkboard.apps import Registry
from tests.support import TempDirCase, write_app


class RegistryTests(TempDirCase):
    def registry(self):
        self.logged = []
        return Registry(self.apps, check_interval=0, log=self.logged.append)

    def test_static_app_loads_with_its_files(self):
        write_app(self.apps, "shelf", {"title": "Game shelf"}, {
            "index.html": "<h1>shelf</h1>",
            "style.css": "body{}",
            "img/cover.png": b"\x89PNG",
        })
        app = self.registry().get("shelf")
        self.assertIsNone(app.error)
        self.assertEqual(app.manifest["title"], "Game shelf")
        self.assertEqual(sorted(app.files), ["img/cover.png", "index.html", "style.css"])
        self.assertTrue(app.files["style.css"][1].startswith("text/css"))
        self.assertEqual(app.files["img/cover.png"][1], "image/png")

    def test_unknown_and_invalid_names_are_none(self):
        write_app(self.apps, "shelf", {"title": "x"})
        registry = self.registry()
        for name in ("nope", "", "..", "_host", "Shelf", "a/b", "shelf/", ".hidden", "x" * 40):
            self.assertIsNone(registry.get(name), name)

    def test_the_manifest_is_never_a_served_file(self):
        write_app(self.apps, "shelf", {"title": "x"})
        app = self.registry().get("shelf")
        self.assertNotIn("app.json", app.files)
        self.assertFalse(any("app.json" in key for key in app.files))

    def test_missing_index_is_an_error(self):
        write_app(self.apps, "shelf", {"title": "x"}, {"other.html": "x"})
        app = self.registry().get("shelf")
        self.assertIn("index.html", app.error)

    def test_bad_manifest_is_an_error_not_a_crash(self):
        write_app(self.apps, "shelf", "{not json")
        self.assertIn("app.json", self.registry().get("shelf").error)
        write_app(self.apps, "poll", {"title": "x", "read": "code"})
        self.assertIn("code", self.registry().get("poll").error)

    def test_missing_manifest_is_an_error(self):
        write_app(self.apps, "shelf", None)
        self.assertIn("app.json", self.registry().get("shelf").error)

    def test_skips_dotfiles_unknown_types_and_odd_names(self):
        write_app(self.apps, "shelf", {"title": "x"}, {
            "index.html": "x",
            ".env": "SECRET=1",
            "notes.rst": "private notes",
            "run.py": "print(1)",
            "my file.html": "x",
            ".git/config": "x",
            ".draft.html": "hidden draft",
            ".cache/page.html": "hidden folder",
        })
        app = self.registry().get("shelf")
        self.assertEqual(sorted(app.files), ["index.html"])
        self.assertTrue(any("notes.rst" in line for line in self.logged))
        self.assertFalse(any(".git" in line or ".draft" in line or ".cache" in line for line in self.logged))

    def test_symlinks_are_not_served(self):
        secret = os.path.join(self.root, "secret.txt")
        with open(secret, "w") as handle:
            handle.write("client secret")
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "inner.html"), "w") as handle:
            handle.write("outside")
        app_dir = write_app(self.apps, "shelf", {"title": "x"})
        os.symlink(secret, os.path.join(app_dir, "www", "leak.txt"))
        os.symlink(outside, os.path.join(app_dir, "www", "linked"))
        app = self.registry().get("shelf")
        self.assertEqual(sorted(app.files), ["index.html"])

    def test_a_symlinked_app_folder_is_not_an_app(self):
        real = write_app(self.root, "elsewhere", {"title": "x"})
        os.symlink(real, os.path.join(self.apps, "linked"))
        self.assertIsNone(self.registry().get("linked"))

    def test_changes_are_picked_up_without_a_restart(self):
        app_dir = write_app(self.apps, "shelf", {"title": "First"})
        registry = self.registry()
        self.assertEqual(registry.get("shelf").manifest["title"], "First")
        write_app(self.apps, "shelf", {"title": "Second title"}, {"index.html": "x", "new.css": "a{}"})
        again = registry.get("shelf")
        self.assertEqual(again.manifest["title"], "Second title")
        self.assertIn("new.css", again.files)
        os.remove(os.path.join(app_dir, "www", "new.css"))
        self.assertNotIn("new.css", registry.get("shelf").files)

    def test_a_broken_app_recovers_when_fixed(self):
        write_app(self.apps, "shelf", "{")
        registry = self.registry()
        self.assertIsNotNone(registry.get("shelf").error)
        write_app(self.apps, "shelf", {"title": "Fixed now"})
        self.assertIsNone(registry.get("shelf").error)

    def test_a_removed_app_disappears(self):
        app_dir = write_app(self.apps, "shelf", {"title": "x"})
        registry = self.registry()
        self.assertIsNotNone(registry.get("shelf"))
        os.remove(os.path.join(app_dir, "app.json"))
        os.remove(os.path.join(app_dir, "www", "index.html"))
        os.rmdir(os.path.join(app_dir, "www"))
        os.rmdir(app_dir)
        self.assertIsNone(registry.get("shelf"))

    def test_listed_returns_only_working_listed_apps_by_title(self):
        write_app(self.apps, "b-app", {"title": "Zebra", "listed": True})
        write_app(self.apps, "a-app", {"title": "Apple", "listed": True})
        write_app(self.apps, "hidden", {"title": "Hidden"})
        write_app(self.apps, "broken", "{")
        os.makedirs(os.path.join(self.apps, "_host"))
        got = [app.name for app in self.registry().listed()]
        self.assertEqual(got, ["a-app", "b-app"])

    def test_oversized_manifest_is_refused(self):
        write_app(self.apps, "shelf", '{"title": "x"}' + " " * 70000)
        self.assertIn("too large", self.registry().get("shelf").error)
        write_app(self.apps, "fits", '{"title": "x"}' + " " * 60000)
        self.assertIsNone(self.registry().get("fits").error)


if __name__ == "__main__":
    unittest.main()
