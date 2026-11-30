import os
import sqlite3
import threading
import unittest

from corkboard import manifest
from corkboard.store import Refused, Store
from tests.support import TempDirCase

BOARD = {
    "title": "Sunday games",
    "read": "code",
    "code": "open-table",
    "write": "signin",
    "collections": {
        "tables": {
            "max": 3,
            "unique": ["date"],
            "fields": {
                "gm": {"type": "text", "max": 40, "required": True, "label": "GM name"},
                "date": {"type": "choice", "values": ["d1", "d2", "d3", "d4"], "label": "Date"},
                "seats": {"type": "int", "min": 1, "max": 12, "label": "Seats"},
            },
        },
        "players": {
            "parent": "tables",
            "max_per_parent": {"field": "seats"},
            "unique_in_parent": ["name"],
            "one_per_user": True,
            "fields": {
                "name": {"type": "text", "max": 40, "required": True, "label": "Name"},
                "note": {"type": "text", "max": 200},
            },
        },
    },
}


class StoreCase(TempDirCase):
    source = BOARD

    def store(self, **changes):
        self.today = "2026-12-01"
        self.clock = 0
        spec = manifest.validate(dict(self.source, **changes))
        return Store(os.path.join(self.data, "board", "app.db"), spec,
                     today=lambda: self.today, now=self.tick)

    def tick(self):
        self.clock += 1
        return "2026-12-01T00:00:%02dZ" % (self.clock % 60) if self.clock < 60 else "2026-12-01T00:59:59Z"

    def refuse(self, status, call, *args, **kwargs):
        with self.assertRaises(Refused) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception.message


class BasicTests(StoreCase):
    def test_empty_store_reads_without_creating_a_file(self):
        store = self.store()
        self.assertEqual(store.state(), {"tables": [], "players": []})
        self.assertFalse(os.path.exists(store.path))

    def test_create_read_update_delete(self):
        store = self.store()
        table = store.create("tables", {"gm": "  Mara ", "date": "d1", "seats": 4}, owner="u_mara")
        self.assertEqual(table["data"], {"gm": "Mara", "date": "d1", "seats": 4})
        self.assertEqual(table["owner"], "u_mara")
        self.assertIsNone(table["parent"])
        self.assertEqual(len(table["id"]), 12)
        self.assertEqual(store.state()["tables"], [table])
        changed = store.update("tables", table["id"], {"seats": 6}, actor="u_mara")
        self.assertEqual(changed["data"], {"gm": "Mara", "date": "d1", "seats": 6})
        self.assertEqual(changed["created"], table["created"])
        self.assertNotEqual(changed["updated"], table["updated"])
        store.delete("tables", table["id"], actor="u_mara")
        self.assertEqual(store.state()["tables"], [])

    def test_the_file_is_one_generic_table(self):
        store = self.store()
        store.create("tables", {"gm": "Mara"}, owner="u_mara")
        db = sqlite3.connect(store.path)
        self.addCleanup(db.close)
        names = sorted(row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
        self.assertEqual(names, ["meta", "records"])
        self.assertEqual(db.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()[0], "1")

    def test_invalid_data_is_refused_and_nothing_is_written(self):
        store = self.store()
        message = self.refuse(422, store.create, "tables", {"gm": "", "seats": 4}, owner="u")
        self.assertIn("GM name", message)
        self.refuse(422, store.create, "tables", {"gm": "x", "extra": 1}, owner="u")
        self.refuse(422, store.create, "tables", ["gm"], owner="u")
        self.assertEqual(store.state()["tables"], [])

    def test_unknown_collection_and_record(self):
        store = self.store()
        self.refuse(404, store.create, "rooms", {}, owner="u")
        self.refuse(404, store.update, "tables", "nope", {}, actor="u")
        self.refuse(404, store.delete, "tables", "nope", actor="u")
        table = store.create("tables", {"gm": "Mara"}, owner="u")
        self.refuse(404, store.update, "players", table["id"], {}, actor="u")
        self.refuse(404, store.delete, "players", table["id"], actor="u")

    def test_order_is_oldest_first(self):
        store = self.store()
        first = store.create("tables", {"gm": "A"}, owner="u")
        second = store.create("tables", {"gm": "B"}, owner="u")
        self.assertEqual([r["id"] for r in store.state()["tables"]], [first["id"], second["id"]])


class RuleTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.board = self.store()
        self.table = self.board.create("tables", {"gm": "Mara", "date": "d1", "seats": 2}, owner="u_mara")

    def join(self, name, user, table=None, **extra):
        return self.board.create("players", dict({"name": name}, **extra), owner=user,
                                 parent=(table or self.table)["id"])

    def test_collection_cap(self):
        self.board.create("tables", {"gm": "B", "date": "d2"}, owner="u2")
        self.board.create("tables", {"gm": "C", "date": "d3"}, owner="u3")
        self.assertIn("full", self.refuse(409, self.board.create, "tables", {"gm": "D", "date": "d4"}, owner="u4"))

    def test_unique_across_the_collection(self):
        message = self.refuse(409, self.board.create, "tables", {"gm": "B", "date": "d1"}, owner="u2")
        self.assertIn("Date", message)
        other = self.board.create("tables", {"gm": "B", "date": "d2"}, owner="u2")
        self.refuse(409, self.board.update, "tables", other["id"], {"date": "d1"}, actor="u2")
        self.board.update("tables", other["id"], {"date": "d2", "gm": "Bee"}, actor="u2")

    def test_unique_ignores_empty_values(self):
        self.board.create("tables", {"gm": "B"}, owner="u2")
        self.board.create("tables", {"gm": "C"}, owner="u3")

    def test_parent_is_required_and_must_exist(self):
        self.refuse(422, self.board.create, "players", {"name": "Bram"}, owner="u1")
        self.refuse(404, self.board.create, "players", {"name": "Bram"}, owner="u1", parent="nope")
        self.refuse(422, self.board.create, "players", {"name": "Bram"}, owner="u1", parent=["x"])
        self.refuse(422, self.board.create, "tables", {"gm": "B"}, owner="u2", parent=self.table["id"])
        player = self.join("Bram", "u1")
        self.refuse(404, self.board.create, "players", {"name": "Odo"}, owner="u2", parent=player["id"])

    def test_capacity_comes_from_the_parent(self):
        self.join("Bram", "u1")
        self.join("Odo", "u2")
        self.assertIn("full", self.refuse(409, self.join, "Pim", "u3"))
        self.board.update("tables", self.table["id"], {"seats": 3}, actor="u_mara")
        self.join("Pim", "u3")

    def test_capacity_cannot_be_edited_below_what_is_taken(self):
        self.join("Bram", "u1")
        self.join("Odo", "u2")
        message = self.refuse(409, self.board.update, "tables", self.table["id"], {"seats": 1}, actor="u_mara")
        self.assertIn("Seats", message)
        self.assertEqual(self.board.state()["tables"][0]["data"]["seats"], 2)

    def test_no_capacity_set_means_no_cap(self):
        open_table = self.board.create("tables", {"gm": "B", "date": "d2"}, owner="u_b")
        for index in range(5):
            self.join("P%d" % index, "u%d" % index, open_table)

    def test_unique_among_siblings_ignores_case_and_other_parents(self):
        other = self.board.create("tables", {"gm": "B", "date": "d2", "seats": 4}, owner="u_b")
        self.join("Bram", "u1")
        self.assertIn("Name", self.refuse(409, self.join, "BRAM", "u2"))
        self.join("Bram", "u2", other)

    def test_one_per_user_is_per_parent(self):
        other = self.board.create("tables", {"gm": "B", "date": "d2", "seats": 4}, owner="u_b")
        self.join("Bram", "u1")
        self.assertIn("already", self.refuse(409, self.join, "Second name", "u1"))
        self.join("Bram", "u1", other)

    def test_only_the_owner_or_an_admin_edits(self):
        player = self.join("Bram", "u1")
        self.refuse(403, self.board.update, "players", player["id"], {"note": "x"}, actor="u2")
        self.refuse(403, self.board.update, "players", player["id"], {"note": "x"}, actor="u_mara")
        self.board.update("players", player["id"], {"note": "mine"}, actor="u1")
        self.board.update("players", player["id"], {"note": "admin"}, actor="u_admin", admin=True)
        self.assertEqual(self.board.state()["players"][0]["data"]["note"], "admin")

    def test_owner_parent_owner_or_admin_removes(self):
        first, second, = self.join("Bram", "u1"), self.join("Odo", "u2")
        self.refuse(403, self.board.delete, "players", first["id"], actor="u2")
        self.board.delete("players", first["id"], actor="u_mara")
        self.board.delete("players", second["id"], actor="u2")
        third = self.join("Pim", "u3")
        self.board.delete("players", third["id"], actor="u_admin", admin=True)
        self.refuse(403, self.board.delete, "tables", self.table["id"], actor="u1")
        self.assertEqual(self.board.state()["players"], [])

    def test_removing_a_parent_removes_its_children_only(self):
        other = self.board.create("tables", {"gm": "B", "date": "d2", "seats": 4}, owner="u_b")
        self.join("Bram", "u1")
        kept = self.join("Odo", "u2", other)
        self.board.delete("tables", self.table["id"], actor="u_mara")
        state = self.board.state()
        self.assertEqual([t["id"] for t in state["tables"]], [other["id"]])
        self.assertEqual([p["id"] for p in state["players"]], [kept["id"]])

    def test_an_edit_can_clear_an_optional_field_but_not_a_required_one(self):
        player = self.join("Bram", "u1", note="hello")
        cleared = self.board.update("players", player["id"], {"note": None}, actor="u1")
        self.assertIsNone(cleared["data"]["note"])
        self.refuse(422, self.board.update, "players", player["id"], {"name": None}, actor="u1")
        self.refuse(422, self.board.update, "players", player["id"], {"owner": "u2"}, actor="u1")
        self.refuse(422, self.board.update, "players", player["id"], "x", actor="u1")

    def test_after_the_expiry_date_nothing_changes(self):
        closing = self.store(expires="2026-12-05")
        table = closing.create("tables", {"gm": "Late", "date": "d2"}, owner="u9")
        self.today = "2026-12-05"
        closing.update("tables", table["id"], {"gm": "Last day"}, actor="u9")
        self.today = "2026-12-06"
        self.assertIn("closed", self.refuse(403, closing.create, "tables", {"gm": "x", "date": "d3"}, owner="u8"))
        self.refuse(403, closing.update, "tables", table["id"], {"gm": "y"}, actor="u9")
        self.refuse(403, closing.delete, "tables", table["id"], actor="u9", admin=True)
        self.assertEqual(len(closing.state()["tables"]), 2)


class ManifestChangeTests(StoreCase):
    def test_removed_fields_and_collections_are_hidden_not_destroyed(self):
        first = self.store()
        table = first.create("tables", {"gm": "Mara", "date": "d1", "seats": 2}, owner="u_mara")
        first.create("players", {"name": "Bram"}, owner="u1", parent=table["id"])
        slim = dict(BOARD, collections={"tables": {"fields": {"gm": {"type": "text", "max": 40}}}})
        self.source = slim
        second = self.store()
        state = second.state()
        self.assertEqual(list(state), ["tables"])
        self.assertEqual(state["tables"][0]["data"], {"gm": "Mara"})
        self.source = BOARD
        self.assertEqual(len(self.store().state()["players"]), 1)
        self.assertEqual(self.store().state()["tables"][0]["data"]["seats"], 2)

    def test_a_damaged_row_reads_as_empty_fields(self):
        store = self.store()
        table = store.create("tables", {"gm": "Mara"}, owner="u")
        db = sqlite3.connect(store.path)
        db.execute("UPDATE records SET data = '[not, json' WHERE id = ?", (table["id"],))
        db.commit()
        db.close()
        self.assertEqual(store.state()["tables"][0]["data"], {"gm": None, "date": None, "seats": None})

    def test_a_file_that_is_not_a_database_is_unavailable(self):
        store = self.store()
        os.makedirs(os.path.dirname(store.path))
        with open(store.path, "wb") as handle:
            handle.write(b"this is not a database" * 200)
        self.refuse(503, store.state)
        self.refuse(503, store.create, "tables", {"gm": "Mara"}, owner="u")


class RaceTests(StoreCase):
    def run_together(self, calls):
        results = []
        barrier = threading.Barrier(len(calls))

        def run(call):
            barrier.wait()
            try:
                call()
                results.append("ok")
            except Refused as problem:
                results.append(problem.status)

        threads = [threading.Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return results

    def test_twenty_people_exactly_six_seats(self):
        store = self.store()
        table = store.create("tables", {"gm": "Mara", "seats": 6}, owner="u_mara")
        results = self.run_together([
            (lambda i=i: store.create("players", {"name": "P%d" % i}, owner="u%d" % i, parent=table["id"]))
            for i in range(20)
        ])
        self.assertEqual(results.count("ok"), 6, results)
        self.assertEqual(results.count(409), 14, results)
        self.assertEqual(len(store.state()["players"]), 6)

    def test_one_person_twenty_tabs_one_entry(self):
        store = self.store()
        table = store.create("tables", {"gm": "Mara", "seats": 12}, owner="u_mara")
        results = self.run_together([
            (lambda i=i: store.create("players", {"name": "Tab %d" % i}, owner="u_same", parent=table["id"]))
            for i in range(20)
        ])
        self.assertEqual(results.count("ok"), 1, results)

    def test_one_date_twenty_claims_one_table(self):
        store = self.store(collections=dict(BOARD["collections"], tables=dict(BOARD["collections"]["tables"], max=50)))
        results = self.run_together([
            (lambda i=i: store.create("tables", {"gm": "GM %d" % i, "date": "d1"}, owner="u%d" % i))
            for i in range(20)
        ])
        self.assertEqual(results.count("ok"), 1, results)


if __name__ == "__main__":
    unittest.main()
