import contextlib
import io
import os

from corkboard import manifest
from corkboard.__main__ import main
from corkboard.check import check
from corkboard.store import Store
from tests.support import TempDirCase, write_app
from tests.test_store import BOARD


class CheckTests(TempDirCase):
    def run_check(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", *arguments])
        return code, out.getvalue(), err.getvalue()

    def test_a_good_pin_says_what_would_be_published(self):
        folder = write_app(self.apps, "board", BOARD, {"index.html": "x", "app.js": "y", "notes.md": "private"})
        code, out, err = self.run_check(folder)
        self.assertEqual((code, err), (0, ""))
        for wanted in ("served at /board/", "Sunday games", "anyone with the access code", "anyone signed in",
                       "listed:    no", "files:     2", "collection players", "one per person", "under tables",
                       "unsupported type: www/notes.md", "ready to pin"):
            self.assertIn(wanted, out)
        self.assertNotIn(BOARD["code"], out + err)

    def test_public_static_pin(self):
        folder = write_app(self.apps, "shelf", {"title": "Shelf", "listed": True})
        code, out, _ = self.run_check(folder)
        self.assertEqual(code, 0)
        self.assertIn("read:      anyone\n", out)
        self.assertIn("write:     nobody", out)
        self.assertIn("listed:    yes", out)

    def test_problems_stop_it(self):
        cases = {
            "bad-json": (write_app(self.apps, "bad-json", "{"), "not valid JSON"),
            "no-code": (write_app(self.apps, "no-code", {"title": "x", "read": "code"}), "code"),
            "no-index": (write_app(self.apps, "no-index", {"title": "x"}, {"other.html": "x"}), "index.html"),
            "typo": (write_app(self.apps, "typo", {"title": "x", "acess": "code"}), "acess"),
        }
        for name, (folder, fragment) in cases.items():
            code, out, err = self.run_check(folder)
            self.assertEqual(code, 1, name)
            self.assertIn(fragment, err, name)
            self.assertIn("not ready to pin", err, name)
            self.assertNotIn("ready to pin", out, name)

    def test_the_folder_name_is_the_pins_name_unless_one_is_given(self):
        folder = write_app(self.root, "My Folder", {"title": "x"})
        code, _, err = self.run_check(folder)
        self.assertEqual(code, 1)
        self.assertIn("cannot be a pin's name", err)
        code, out, _ = self.run_check(folder, "--name", "my-folder")
        self.assertEqual(code, 0)
        self.assertIn("served at /my-folder/", out)
        self.assertEqual(self.run_check(os.path.join(self.root, "missing"))[0], 1)
        os.symlink(folder, os.path.join(self.root, "linked"))
        self.assertEqual(self.run_check(os.path.join(self.root, "linked"))[0], 1)

    def test_a_read_only_pin_with_collections_is_pointed_out(self):
        folder = write_app(self.apps, "results", dict(BOARD, write="none"))
        code, out, _ = self.run_check(folder)
        self.assertEqual(code, 0)
        self.assertIn("nobody can add entries", out)

    def seed(self):
        store = Store(os.path.join(self.data, "board", "app.db"), manifest.validate(BOARD))
        first = store.create("tables", {"gm": "A long GM name", "date": "d1", "seats": 6}, owner="u1")
        store.create("tables", {"gm": "Bo", "date": "d2", "seats": 2}, owner="u2")
        store.create("players", {"name": "Bram"}, owner="u3", parent=first["id"])
        return first

    def test_existing_records_that_still_fit(self):
        self.seed()
        folder = write_app(self.apps, "board", BOARD)
        code, out, err = self.run_check(folder, "--data", self.data)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("existing records: 3 in 2 collection(s)", out)
        code, out, _ = self.run_check(write_app(self.apps, "fresh", BOARD), "--data", self.data)
        self.assertIn("no existing records", out)

    def test_a_tightened_rule_under_existing_records_is_a_problem(self):
        first = self.seed()
        tight = dict(BOARD, collections=dict(BOARD["collections"]))
        tight["collections"]["tables"] = dict(BOARD["collections"]["tables"], max=1, fields=dict(
            BOARD["collections"]["tables"]["fields"], gm={"type": "text", "max": 5, "required": True, "label": "GM name"}))
        folder = write_app(self.apps, "board", tight)
        code, out, err = self.run_check(folder, "--data", self.data)
        self.assertEqual(code, 1)
        self.assertIn("1 existing record(s) of 'tables' do not fit", err)
        self.assertIn(first["id"], err)
        self.assertIn("GM name", err)
        self.assertNotIn("A long GM name", out + err)
        self.assertIn("already holds 2 records, more than its max of 1", err)

    def test_a_removed_collection_is_noted_not_refused(self):
        self.seed()
        slim = dict(BOARD, collections={"tables": BOARD["collections"]["tables"]})
        code, out, err = self.run_check(write_app(self.apps, "board", slim), "--data", self.data)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 record(s) of 'players' stay in the store, hidden", out)

    def test_checking_changes_nothing(self):
        self.seed()
        store = os.path.join(self.data, "board", "app.db")
        before = (os.stat(store).st_mtime_ns, sorted(os.listdir(os.path.join(self.data, "board"))))
        folder = write_app(self.apps, "board", BOARD)
        self.run_check(folder, "--data", self.data)
        self.assertEqual((os.stat(store).st_mtime_ns, sorted(os.listdir(os.path.join(self.data, "board")))), before)
        with open(store, "wb") as handle:
            handle.write(b"not a database" * 100)
        code, _, err = self.run_check(folder, "--data", self.data)
        self.assertEqual(code, 1)
        self.assertIn("could not be read", err)

    def test_the_function_returns_problems_and_notes(self):
        problems, notes = check(write_app(self.apps, "shelf", {"title": "Shelf"}))
        self.assertEqual(problems, [])
        self.assertTrue(any("Shelf" in line for line in notes))


if __name__ == "__main__":
    import unittest
    unittest.main()
