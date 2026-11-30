import unittest

from corkboard import manifest, records
from corkboard.records import Invalid

SPEC = manifest.validate({
    "title": "x",
    "write": "signin",
    "collections": {
        "entries": {
            "fields": {
                "name": {"type": "text", "max": 20, "required": True, "label": "Your name"},
                "note": {"type": "text", "max": 60, "multiline": True},
                "seats": {"type": "int", "min": 1, "max": 12},
                "agree": {"type": "bool", "required": True, "label": "I agree"},
                "vegan": {"type": "bool"},
                "day": {"type": "choice", "values": ["sat", "sun"]},
                "date": {"type": "date"},
                "start": {"type": "time"},
            }
        }
    },
})["collections"]["entries"]

GOOD = {"name": "Mara", "agree": True}


class CleanTests(unittest.TestCase):
    def refuse(self, data, fragment):
        with self.assertRaises(Invalid) as caught:
            records.clean(SPEC, data)
        self.assertIn(fragment, str(caught.exception))
        return str(caught.exception)

    def test_minimal_record_fills_every_field(self):
        got = records.clean(SPEC, GOOD)
        self.assertEqual(got, {"name": "Mara", "note": None, "seats": None, "agree": True,
                               "vegan": False, "day": None, "date": None, "start": None})

    def test_full_record(self):
        data = dict(GOOD, note="hi", seats=5, vegan=True, day="sun", date="2026-12-06", start="18:30")
        self.assertEqual(records.clean(SPEC, data)["start"], "18:30")

    def test_not_an_object(self):
        for bad in ([], "x", None, 3):
            self.refuse(bad, "object")

    def test_unknown_field_is_refused(self):
        self.refuse(dict(GOOD, admin=True), "does not use")

    def test_required_text(self):
        for bad in (None, "", "   ", "​​"):
            self.refuse(dict(GOOD, name=bad), "Your name")
        self.refuse({"agree": True}, "Your name")

    def test_required_bool_must_be_true(self):
        self.refuse(dict(GOOD, agree=False), "I agree")
        self.refuse({"name": "Mara"}, "I agree")

    def test_types_are_strict(self):
        self.refuse(dict(GOOD, name=5), "Your name")
        self.refuse(dict(GOOD, name=["a"]), "Your name")
        self.refuse(dict(GOOD, seats="5"), "seats")
        self.refuse(dict(GOOD, seats=5.0), "seats")
        self.refuse(dict(GOOD, seats=True), "seats")
        self.refuse(dict(GOOD, vegan="yes"), "vegan")
        self.refuse(dict(GOOD, vegan=1), "vegan")
        self.refuse(dict(GOOD, day=1), "day")
        self.refuse(dict(GOOD, date=20261206), "date")

    def test_int_range(self):
        self.refuse(dict(GOOD, seats=0), "between 1 and 12")
        self.refuse(dict(GOOD, seats=13), "between 1 and 12")
        self.assertEqual(records.clean(SPEC, dict(GOOD, seats=12))["seats"], 12)

    def test_choice_date_time(self):
        self.refuse(dict(GOOD, day="mon"), "day")
        for bad in ("2026-02-30", "2026-2-3", "06/12/2026", "2026-12-06T00:00", " 2026-12-06"):
            self.refuse(dict(GOOD, date=bad), "date")
        for bad in ("24:00", "9:30", "18:60", "18:30:00", "noon", "18:30\n"):
            self.refuse(dict(GOOD, start=bad), "start")

    def test_text_is_cleaned(self):
        got = records.clean(SPEC, dict(GOOD, name="  Ma‮ra​ \t x\x00\x07 ", note="a  b\r\n\r\n\r\n\r\nc \n d"))
        self.assertEqual(got["name"], "Mara x")
        self.assertEqual(got["note"], "a b\n\nc\nd")

    def test_single_line_text_loses_newlines(self):
        self.assertEqual(records.clean(SPEC, dict(GOOD, name="a\nb\r\nc"))["name"], "a b c")

    def test_length_is_judged_after_cleaning(self):
        self.assertEqual(records.clean(SPEC, dict(GOOD, name=" " * 30 + "x" * 20))["name"], "x" * 20)
        self.refuse(dict(GOOD, name="x" * 21), "too long")

    def test_absurdly_long_text_is_refused_before_cleaning(self):
        self.refuse(dict(GOOD, name=" " * 100000), "too long")

    def test_messages_never_echo_the_value(self):
        message = self.refuse(dict(GOOD, day="<script>alert(1)</script>"), "day")
        self.assertNotIn("script", message)
        message = self.refuse(dict(GOOD, name="Z" * 500), "too long")
        self.assertNotIn("ZZ", message)

    def test_optional_text_cleaned_to_nothing_is_none(self):
        self.assertIsNone(records.clean(SPEC, dict(GOOD, note=" \n ​"))["note"])

    def test_input_is_not_modified(self):
        data = dict(GOOD, name="  Mara  ")
        records.clean(SPEC, data)
        self.assertEqual(data["name"], "  Mara  ")


class ComparableTests(unittest.TestCase):
    def test_names_compare_without_case_or_width(self):
        self.assertEqual(records.comparable("Mara"), records.comparable("MARA"))
        self.assertEqual(records.comparable("Straße"), records.comparable("STRASSE"))
        self.assertEqual(records.comparable("Ｍａｒａ"), records.comparable("mara"))
        self.assertNotEqual(records.comparable("Mara"), records.comparable("Maria"))
        self.assertEqual(records.comparable(5), 5)


if __name__ == "__main__":
    unittest.main()
