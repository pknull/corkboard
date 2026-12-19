import copy
import unittest

from corkboard import manifest
from corkboard.manifest import ManifestError


NIGHT_POLL = {
    "title": "Which night for the next session?",
    "description": "Pick every night you can make",
    "read": "code",
    "code": "dice-and-tea",
    "write": "signin",
    "listed": False,
    "expires": "2026-12-20",
    "collections": {
        "answers": {
            "max": 30,
            "one_per_user": True,
            "fields": {
                "fri": {"type": "bool", "label": "Friday 12 Dec"},
                "sat": {"type": "bool", "label": "Saturday 13 Dec"},
                "note": {"type": "text", "max": 200, "label": "Anything else?"},
            },
        }
    },
}

BOARD = {
    "title": "Sunday games",
    "read": "code",
    "code": "open-table",
    "write": "signin",
    "collections": {
        "tables": {
            "max": 20,
            "unique": ["date"],
            "fields": {
                "gm": {"type": "text", "max": 40, "required": True},
                "date": {"type": "choice", "values": ["2026-12-06", "2026-12-13"]},
                "start": {"type": "time"},
                "seats": {"type": "int", "min": 1, "max": 12},
            },
        },
        "players": {
            "parent": "tables",
            "max_per_parent": {"field": "seats"},
            "unique_in_parent": ["name"],
            "fields": {"name": {"type": "text", "max": 40, "required": True}},
        },
    },
}


def broken(base, change):
    data = copy.deepcopy(base)
    change(data)
    return data


class ValidTests(unittest.TestCase):
    def test_minimal_static_page_gets_defaults(self):
        got = manifest.validate({"title": "Game shelf"})
        self.assertEqual(got["read"], "public")
        self.assertEqual(got["write"], "none")
        self.assertEqual(got["description"], "")
        self.assertIs(got["listed"], False)
        self.assertIsNone(got["expires"])
        self.assertIsNone(got["source"])
        self.assertEqual(got["collections"], {})
        self.assertNotIn("code", got)

    def test_poll_is_accepted_and_normalised(self):
        got = manifest.validate(NIGHT_POLL)
        answers = got["collections"]["answers"]
        self.assertEqual(answers["max"], 30)
        self.assertIs(answers["one_per_user"], True)
        self.assertEqual(answers["fields"]["note"]["max"], 200)
        self.assertEqual(answers["fields"]["fri"]["label"], "Friday 12 Dec")
        self.assertIs(answers["fields"]["fri"]["required"], False)
        self.assertEqual(got["expires"], "2026-12-20")

    def test_label_defaults_to_the_field_name(self):
        got = manifest.validate(BOARD)
        self.assertEqual(got["collections"]["tables"]["fields"]["gm"]["label"], "gm")

    def test_parent_and_capacity_from_a_parent_field(self):
        got = manifest.validate(BOARD)
        players = got["collections"]["players"]
        self.assertEqual(players["parent"], "tables")
        self.assertEqual(players["max_per_parent"], {"field": "seats"})

    def test_source_is_free_text_at_both_length_limits(self):
        for source in ("x", "é" * 1024, "  drawer 3, folder A  "):
            with self.subTest(length=len(source)):
                self.assertEqual(manifest.validate(dict(NIGHT_POLL, source=source))["source"], source)

    def test_public_view_never_carries_the_code_or_source(self):
        source = "author@desk.example:/pins/night-poll"
        got = manifest.public(manifest.validate(dict(NIGHT_POLL, source=source)))
        self.assertNotIn("code", got)
        self.assertNotIn("source", got)
        self.assertNotIn("dice-and-tea", repr(got))
        self.assertNotIn(source, repr(got))
        self.assertEqual(got["title"], NIGHT_POLL["title"])

    def test_input_is_not_modified(self):
        before = copy.deepcopy(NIGHT_POLL)
        manifest.validate(NIGHT_POLL)
        self.assertEqual(NIGHT_POLL, before)


class RejectTests(unittest.TestCase):
    def refuse(self, data, fragment):
        with self.assertRaises(ManifestError) as caught:
            manifest.validate(data)
        self.assertIn(fragment, str(caught.exception))

    def test_not_an_object(self):
        self.refuse(["title"], "object")

    def test_missing_title(self):
        self.refuse({}, "title")

    def test_unknown_top_level_key(self):
        self.refuse({"title": "x", "acess": "code"}, "acess")

    def test_read_code_needs_a_code(self):
        self.refuse({"title": "x", "read": "code"}, "code")

    def test_code_without_read_code(self):
        self.refuse({"title": "x", "code": "long-enough"}, "read")

    def test_short_code(self):
        self.refuse({"title": "x", "read": "code", "code": "abc"}, "code")

    def test_bad_read_value(self):
        self.refuse({"title": "x", "read": "invite"}, "read")

    def test_bad_date(self):
        self.refuse({"title": "x", "expires": "2026-13-40"}, "expires")

    def test_listed_must_be_boolean(self):
        self.refuse({"title": "x", "listed": "yes"}, "listed")

    def test_control_characters_in_title(self):
        self.refuse({"title": "bad\x00title"}, "title")

    def test_source_must_be_plain_text_of_the_right_length(self):
        for source in ("", "x" * 1025):
            self.refuse(dict(NIGHT_POLL, source=source), "source must be 1 to 1024 characters")
        for source in (None, 7, "a\x00b", "a\tb", "a\nb", "a\x7fb", "a\udcffb"):
            self.refuse(dict(NIGHT_POLL, source=source), "source must be plain text")

    def test_write_signin_needs_a_collection(self):
        self.refuse({"title": "x", "write": "signin"}, "collection")

    def test_bad_collection_name(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"].update({"Bad Name": d["collections"].pop("answers")})), "Bad Name")

    def test_unknown_collection_key(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"].update({"limit": 3})), "limit")

    def test_collection_needs_fields(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"].update({"fields": {}})), "fields")

    def test_unknown_field_type(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"]["fields"]["fri"].update({"type": "regex"})), "type")

    def test_unknown_field_key(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"]["fields"]["fri"].update({"pattern": ".*"})), "pattern")

    def test_text_only_keys_refused_on_other_types(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"]["fields"]["fri"].update({"multiline": True})), "multiline")

    def test_boolean_is_not_an_integer(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"].update({"max": True})), "max")

    def test_max_above_the_ceiling(self):
        self.refuse(broken(NIGHT_POLL, lambda d: d["collections"]["answers"].update({"max": 100000})), "max")

    def test_choice_needs_values(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"]["fields"]["date"].pop("values")), "values")

    def test_choice_values_must_be_distinct(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"]["fields"]["date"].update({"values": ["a", "a"]})), "values")

    def test_int_range_must_be_ordered(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"]["fields"]["seats"].update({"min": 9, "max": 2})), "min")

    def test_unique_names_an_unknown_field(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"].update({"unique": ["day"]})), "day")

    def test_unknown_parent(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["players"].update({"parent": "rooms"})), "rooms")

    def test_parent_cycle(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"].update({"parent": "players"})), "cycle")

    def test_capacity_field_must_be_an_integer_field_of_the_parent(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["players"].update({"max_per_parent": {"field": "gm"}})), "gm")

    def test_capacity_without_a_parent(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"].update({"max_per_parent": 3})), "parent")

    def test_unique_in_parent_without_a_parent(self):
        self.refuse(broken(BOARD, lambda d: d["collections"]["tables"].update({"unique_in_parent": ["gm"]})), "parent")


if __name__ == "__main__":
    unittest.main()
