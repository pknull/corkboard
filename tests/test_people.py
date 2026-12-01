"""Reading by account: a pin's list of people, and the admin page that keeps it."""

import datetime
import json
import os
import re
import shutil
import urllib.parse
from unittest import mock

from corkboard import manifest, server, signin
from corkboard.accounts import Accounts
from corkboard.server import CSP, SANDBOX_CSP
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase

CODE = "dice-and-tea"
NOTES = "<h1>private notes</h1>"
PLANS = "<h1>coded plans</h1>"
SEALED = "<script>document.title = 'sealed'</script><h1>sealed page</h1>"
ENTRIES = {"entries": {"fields": {"line": {"type": "text"}}}}


class Clock:
    """A clock that moves on a minute each time it is read. It starts at the
    real time, so sessions made before it was set are still good."""

    def __init__(self):
        self.now = datetime.datetime.now(datetime.timezone.utc)

    def __call__(self):
        self.now += datetime.timedelta(minutes=1)
        return self.now
CELL = re.compile(r'name="pin" value="([^"]+)"><input type="hidden" name="user" value="([^"]+)">'
                  r'<input type="hidden" name="access" value="([^"]+)">')
CODE2 = "second-table-code"


class ManifestTests(TempDirCase):
    def test_people_is_a_way_to_be_read(self):
        self.assertEqual(manifest.validate({"title": "T", "read": "people"})["read"], "people")

    def test_a_code_belongs_only_to_a_code_pin(self):
        with self.assertRaises(manifest.ManifestError) as caught:
            manifest.validate({"title": "T", "read": "people", "code": "abcdefgh"})
        self.assertIn("read is people", str(caught.exception))

    def test_writing_can_be_kept_to_named_people(self):
        for read in ({}, {"read": "people"}, {"read": "code", "code": "abcdefgh"}):
            made = manifest.validate(dict({"title": "T", "write": "people", "collections": ENTRIES}, **read))
            self.assertEqual(made["write"], "people")
        for bad in ({"title": "T", "write": "people"},
                    {"title": "T", "write": "people", "sandbox": True},
                    {"title": "T", "write": "everyone", "collections": ENTRIES}):
            with self.assertRaises(manifest.ManifestError):
                manifest.validate(bad)

    def test_a_people_pin_may_be_sandboxed_or_take_entries(self):
        self.assertTrue(manifest.validate({"title": "T", "read": "people", "sandbox": True})["sandbox"])
        made = manifest.validate({"title": "T", "read": "people", "write": "signin", "collections": ENTRIES})
        self.assertEqual(made["write"], "signin")


class AccountsTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.accounts = Accounts(os.path.join(self.data, "host.db"), admins=["fake:900"])

    def test_nobody_reads_before_anything_is_stored(self):
        self.assertFalse(self.accounts.reads("u_nobody", "notes"))
        self.assertEqual(self.accounts.people(), [])
        self.assertEqual(self.accounts.readers(), set())

    def test_share_and_unshare(self):
        mara, _ = self.accounts.sign_in("fake", "1", "Mara")
        self.assertTrue(self.accounts.share(mara["id"], "notes"))
        self.assertTrue(self.accounts.share(mara["id"], "notes"))  # again changes nothing
        self.assertTrue(self.accounts.reads(mara["id"], "notes"))
        self.assertFalse(self.accounts.reads(mara["id"], "plans"))
        self.assertEqual(self.accounts.readers(), {(mara["id"], "notes")})
        self.accounts.unshare(mara["id"], "notes")
        self.assertFalse(self.accounts.reads(mara["id"], "notes"))
        self.accounts.unshare(mara["id"], "notes")  # again changes nothing
        self.assertEqual(self.accounts.readers(), set())

    def test_removal_is_for_one_pin_and_one_person(self):
        mara, _ = self.accounts.sign_in("fake", "1", "Mara")
        odo, _ = self.accounts.sign_in("fake", "2", "Odo")
        for who, pin in ((mara, "notes"), (mara, "plans"), (odo, "notes")):
            self.accounts.share(who["id"], pin)
        self.accounts.unshare(mara["id"], "notes")
        self.assertEqual(self.accounts.readers(), {(mara["id"], "plans"), (odo["id"], "notes")})

    def test_the_code_lists_a_person_until_an_admin_says_otherwise(self):
        mara, _ = self.accounts.sign_in("fake", "1", "Mara")
        self.accounts.earn(mara["id"], "plans")
        self.assertTrue(self.accounts.reads(mara["id"], "plans"))
        self.assertEqual(self.accounts.reads_of(mara["id"]), ["plans"])
        self.accounts.unshare(mara["id"], "plans")
        self.accounts.earn(mara["id"], "plans")          # the code alone does not undo a removal
        self.assertFalse(self.accounts.reads(mara["id"], "plans"))
        self.accounts.earn(mara["id"], "notes")          # which was about one pin
        self.assertTrue(self.accounts.reads(mara["id"], "notes"))
        self.assertTrue(self.accounts.share(mara["id"], "plans"))  # an admin's word does
        self.accounts.unshare(mara["id"], "plans")
        self.assertTrue(self.accounts.share(mara["id"], "plans"))
        self.accounts.unshare(mara["id"], "notes")
        self.accounts.earn(mara["id"], "plans")
        self.assertEqual(self.accounts.reads_of(mara["id"]), ["plans"])
        self.accounts.earn("u_invented", "plans")        # nobody the board has seen
        self.assertEqual(self.accounts.readers(), {(mara["id"], "plans")})

    def test_leave_to_write_is_its_own_list(self):
        mara, _ = self.accounts.sign_in("fake", "1", "Mara")
        odo, _ = self.accounts.sign_in("fake", "2", "Odo")
        self.assertFalse(self.accounts.writes(mara["id"], "wall"))
        self.accounts.share(mara["id"], "wall")
        self.accounts.earn(odo["id"], "wall")
        self.assertFalse(self.accounts.writes(mara["id"], "wall"))   # reading is not leave to write
        self.assertTrue(self.accounts.let_write(mara["id"], "wall"))
        self.assertTrue(self.accounts.let_write(mara["id"], "wall"))
        self.assertFalse(self.accounts.let_write("u_invented", "wall"))
        self.assertTrue(self.accounts.writes(mara["id"], "wall"))
        self.assertFalse(self.accounts.writes(mara["id"], "desk"))
        self.assertFalse(self.accounts.writes(odo["id"], "wall"))
        self.assertEqual(self.accounts.writers(), {(mara["id"], "wall")})
        self.accounts.let_write(odo["id"], "wall")
        self.accounts.let_write(mara["id"], "desk")
        self.accounts.stop_write(mara["id"], "wall")
        self.assertEqual(self.accounts.writers(), {(odo["id"], "wall"), (mara["id"], "desk")})
        self.assertTrue(self.accounts.reads(mara["id"], "wall"))     # and stopping it leaves reading

    def test_only_an_account_the_board_has_seen_can_be_added(self):
        self.accounts.sign_in("fake", "1", "Mara")
        self.assertFalse(self.accounts.share("u_invented", "notes"))
        self.assertEqual(self.accounts.readers(), set())

    def test_people_lists_every_account_with_where_it_came_from(self):
        mara, _ = self.accounts.sign_in("fake", "1", "Mara")
        root, _ = self.accounts.sign_in("fake", "900", "Root")
        people = {person["id"]: person for person in self.accounts.people()}
        self.assertEqual(set(people), {mara["id"], root["id"]})
        self.assertEqual((people[mara["id"]]["name"], people[mara["id"]]["provider"]), ("Mara", "fake"))
        self.assertFalse(people[mara["id"]]["admin"])
        self.assertTrue(people[root["id"]]["admin"])
        self.assertEqual(len(self.accounts.people(limit=1)), 1)
        self.assertEqual(people[mara["id"]]["provider_id"], "1")

    def test_people_come_most_recently_signed_in_first_then_those_asked_for(self):
        accounts = Accounts(os.path.join(self.data, "host.db"), clock=Clock())
        first, _ = accounts.sign_in("fake", "1", "First")
        second, _ = accounts.sign_in("fake", "2", "Second")
        third, _ = accounts.sign_in("fake", "3", "Third")
        self.assertEqual([p["id"] for p in accounts.people()], [third["id"], second["id"], first["id"]])
        accounts.sign_in("fake", "1", "First")
        self.assertEqual([p["id"] for p in accounts.people()], [first["id"], third["id"], second["id"]])
        self.assertEqual([p["id"] for p in accounts.people(limit=1)], [first["id"]])
        asked = accounts.people(limit=1, also=[second["id"], first["id"], "u_invented"])
        self.assertEqual([p["id"] for p in asked], [first["id"], second["id"]])


class PeopleCase(ServerCase):
    def setUp(self):
        super().setUp()
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"), admins=["fake:900"])
        self.host.providers = {"fake": {"name": "fake", "label": "Fake sign-in"}}
        write_app(self.apps, "notes", {"title": "Notes", "read": "people", "listed": True},
                  {"index.html": NOTES, "style.css": "body{}"})
        write_app(self.apps, "plans", {"title": "Plans & more", "read": "code", "code": CODE},
                  {"index.html": PLANS})
        write_app(self.apps, "sealed", {"title": "Sealed", "read": "people", "sandbox": True},
                  {"index.html": SEALED})
        write_app(self.apps, "log", {"title": "Log", "read": "people", "write": "signin",
                                     "collections": ENTRIES})
        write_app(self.apps, "open", {"title": "Open"}, {"index.html": "<h1>open</h1>"})
        write_app(self.apps, "broken", "{")
        named = {"write": "people", "collections": ENTRIES}
        write_app(self.apps, "wall", dict({"title": "Wall"}, **named))
        write_app(self.apps, "club", dict({"title": "Club", "read": "code", "code": CODE2}, **named))
        write_app(self.apps, "desk", dict({"title": "Desk", "read": "people"}, **named))
        self.mara, self.mara_cookie = self.person("1", "Mara")
        self.odo, self.odo_cookie = self.person("2", "Odo <script>alert(1)</script>")
        self.root, self.root_cookie = self.person("900", "Root")
        self.origin = f"http://127.0.0.1:{self.port}"

    def person(self, provider_id, name):
        who, token = self.host.accounts.sign_in("fake", provider_id, name)
        return who, f"{signin.SESSION_COOKIE}={token}"

    def share(self, who, pin):
        self.assertTrue(self.host.accounts.share(who["id"], pin))

    def post(self, pin, cookie, line="hi"):
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        if cookie:
            headers["Cookie"] = cookie
        status, _, body = self.request("POST", f"/{pin}/api/entries", json.dumps({"data": {"line": line}}), headers)
        return status, json.loads(body)

    def can_write(self, pin, cookie):
        return json.loads(self.get(f"/{pin}/api/state", cookie)[2])["can_write"]

    def change(self, cookie, pin, user, access, origin="null", site="same-origin"):
        """Post one change. The defaults are what a browser sends for a form on
        the board's own page: the board's no-referrer policy makes the Origin
        of a form post "null", and Sec-Fetch-Site says where it came from."""
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = cookie
        if origin is not None:
            headers["Origin"] = origin
        if site is not None:
            headers["Sec-Fetch-Site"] = site
        body = urllib.parse.urlencode({"pin": pin, "user": user, "access": access})
        return self.request("POST", "/_host/people", body, headers)


class GateTests(PeopleCase):
    def test_a_stranger_is_asked_to_sign_in_and_sees_nothing(self):
        for path in ("/notes/", "/notes/style.css", "/notes/index.html", "/notes/missing"):
            status, headers, body = self.get(path)
            text = body.decode()
            self.assertEqual(status, 200, path)
            self.assertIn("Sign in to see this page", text, path)
            self.assertIn('href="/_host/login/fake?next=/notes/"', text, path)
            self.assertNotIn("private notes", text, path)
            self.assertNotIn("body{}", text, path)
            self.assertEqual(headers["content-security-policy"], CSP, path)
            self.assertEqual(headers["cache-control"], "no-store", path)

    def test_a_worthless_session_cookie_is_a_stranger(self):
        status, _, body = self.get("/notes/", f"{signin.SESSION_COOKIE}=not-a-session")
        self.assertIn("Sign in to see this page", body.decode())

    def test_signed_in_but_not_on_the_list_is_told_so_by_name(self):
        for path in ("/notes/", "/notes/style.css"):
            status, headers, body = self.get(path, self.odo_cookie)
            text = body.decode()
            self.assertEqual(status, 200, path)
            self.assertIn("You do not have access to this page yet", text, path)
            self.assertIn("Odo &lt;script&gt;alert(1)&lt;/script&gt;", text, path)
            self.assertNotIn("<script>alert(1)", text, path)
            self.assertNotIn("private notes", text, path)
            self.assertNotIn("body{}", text, path)
            self.assertEqual(headers["cache-control"], "no-store", path)

    def test_a_person_on_the_list_reads_every_file(self):
        self.share(self.mara, "notes")
        status, headers, body = self.get("/notes/", self.mara_cookie)
        self.assertEqual((status, body.decode()), (200, NOTES))
        self.assertEqual(headers["cache-control"], "private, no-cache")
        self.assertEqual(headers["content-security-policy"], CSP)
        self.assertNotIn("set-cookie", headers)
        self.assertEqual(self.get("/notes/style.css", self.mara_cookie)[2], b"body{}")
        self.assertEqual(self.get("/notes/missing", self.mara_cookie)[0], 404)

    def test_the_list_is_per_pin(self):
        self.share(self.mara, "notes")
        self.assertIn("You do not have access", self.get("/sealed/", self.mara_cookie)[2].decode())
        self.assertIn("You do not have access", self.get("/notes/", self.odo_cookie)[2].decode())

    def test_removal_takes_effect_on_the_next_request(self):
        self.share(self.mara, "notes")
        status, headers, _ = self.get("/notes/", self.mara_cookie)
        etag = headers["etag"]
        kept = self.request("GET", "/notes/", headers={"Cookie": self.mara_cookie, "If-None-Match": etag})
        self.assertEqual(kept[0], 304)
        self.host.accounts.unshare(self.mara["id"], "notes")
        status, headers, body = self.request(
            "GET", "/notes/", headers={"Cookie": self.mara_cookie, "If-None-Match": etag})
        self.assertEqual(status, 200)
        self.assertIn("You do not have access", body.decode())
        self.assertNotIn("private notes", body.decode())

    def test_an_admin_reads_without_being_on_the_list(self):
        self.assertEqual(self.get("/notes/", self.root_cookie)[2].decode(), NOTES)
        self.assertEqual(self.get("/plans/", self.root_cookie)[2].decode(), PLANS)

    def test_a_code_pin_also_opens_to_its_list_and_hands_out_no_cookie(self):
        self.assertIn("Access code needed", self.get("/plans/", self.mara_cookie)[2].decode())
        self.share(self.mara, "plans")
        status, headers, body = self.get("/plans/", self.mara_cookie)
        self.assertEqual((status, body.decode()), (200, PLANS))
        self.assertNotIn("set-cookie", headers)
        self.host.accounts.unshare(self.mara["id"], "plans")
        self.assertIn("Access code needed", self.get("/plans/", self.mara_cookie)[2].decode())

    def test_the_code_still_opens_a_code_pin(self):
        status, headers, _ = self.enter("plans", CODE)
        self.assertEqual(status, 303)
        self.assertEqual(self.get("/plans/", self.cookie_from(headers))[2].decode(), PLANS)

    def test_a_people_pin_has_no_code_to_enter(self):
        self.assertEqual(self.enter("notes", CODE)[0], 404)

    def test_a_sandboxed_pin_behind_the_list(self):
        status, headers, body = self.get("/sealed/", self.odo_cookie)
        self.assertEqual(headers["content-security-policy"], CSP)
        self.assertNotIn("sealed page", body.decode())
        self.share(self.mara, "sealed")
        status, headers, body = self.get("/sealed/", self.mara_cookie)
        self.assertEqual((status, body.decode()), (200, SEALED))
        self.assertEqual(headers["content-security-policy"], SANDBOX_CSP)

    def test_a_public_pin_is_read_by_everyone_whatever_a_list_says(self):
        self.share(self.mara, "open")
        for cookie in (None, self.odo_cookie, self.mara_cookie):
            status, headers, body = self.get("/open/", cookie)
            self.assertEqual((status, body), (200, b"<h1>open</h1>"))
            self.assertEqual(headers["cache-control"], "no-cache")

    def test_the_index_says_a_listed_people_pin_needs_sign_in(self):
        text = self.get("/")[2].decode()
        self.assertIn('<a href="/notes/">Notes</a> <em>sign-in needed</em>', text)

    def test_the_api_answers_strangers_readers_and_others_apart(self):
        status, _, body = self.get("/log/api/state")
        self.assertEqual((status, json.loads(body)["needs"]), (401, "signin"))
        status, _, body = self.get("/log/api/state", self.odo_cookie)
        self.assertEqual(status, 403)
        self.assertNotIn("records", json.loads(body))
        self.share(self.mara, "log")
        status, _, body = self.get("/log/api/state", self.mara_cookie)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["can_write"])

    def test_only_a_reader_can_write_to_a_people_pin(self):
        def post(cookie):
            return self.request("POST", "/log/api/entries", json.dumps({"data": {"line": "hi"}}), {
                "Content-Type": "application/json", "Origin": self.origin, "Cookie": cookie})
        self.assertEqual(post(self.odo_cookie)[0], 403)
        self.share(self.mara, "log")
        self.assertEqual(post(self.mara_cookie)[0], 201)


class CodeTests(PeopleCase):
    """The code is the way in. Who is in is the list."""

    def enter_plans(self, code=CODE):
        return self.cookie_from(self.enter("plans", code)[1])

    def recode(self, code):
        write_app(self.apps, "plans", {"title": "Plans & more", "read": "code", "code": code},
                  {"index.html": PLANS})

    def test_entering_the_code_signed_in_puts_the_account_on_the_list(self):
        access = self.enter_plans()
        self.assertEqual(self.host.accounts.readers(), set())      # a browser alone lists nobody
        self.get("/plans/", access)
        self.assertEqual(self.host.accounts.readers(), set())
        self.assertEqual(self.get("/plans/", access + "; " + self.mara_cookie)[2].decode(), PLANS)
        self.assertEqual(self.host.accounts.readers(), {(self.mara["id"], "plans")})
        self.assertEqual(self.get("/plans/", self.mara_cookie)[2].decode(), PLANS)   # any device now
        cells = AdminPageTests.cells(self, self.get("/_host/people", self.root_cookie)[2].decode())
        self.assertEqual(cells[("plans", self.mara["id"])], "remove")

    def test_a_new_code_keeps_the_people_and_turns_away_the_browsers(self):
        access = self.enter_plans()
        self.get("/plans/", access + "; " + self.mara_cookie)
        self.recode("a-second-code-entirely")
        self.assertEqual(self.get("/plans/", self.mara_cookie)[2].decode(), PLANS)
        self.assertIn("Access code needed", self.get("/plans/", access)[2].decode())
        self.assertIn("Access code needed", self.get("/plans/", access + "; " + self.odo_cookie)[2].decode())
        self.assertEqual(self.enter("plans", CODE)[0], 403)
        self.assertEqual(self.get("/plans/", self.enter_plans("a-second-code-entirely"))[2].decode(), PLANS)
        self.assertEqual(self.host.accounts.readers(), {(self.mara["id"], "plans")})

    def test_a_removed_person_is_not_put_back_by_the_code_they_still_hold(self):
        access = self.enter_plans()
        both = access + "; " + self.mara_cookie
        self.get("/plans/", both)
        self.assertEqual(self.change(self.root_cookie, "plans", self.mara["id"], "remove")[0], 303)
        self.assertEqual(self.get("/plans/", both)[2].decode(), PLANS)   # the code still opens the page
        self.assertEqual(self.host.accounts.readers(), set())           # and lists them no more
        self.assertIn("Access code needed", self.get("/plans/", self.mara_cookie)[2].decode())
        self.recode("a-second-code-entirely")
        self.assertIn("Access code needed", self.get("/plans/", both)[2].decode())   # now they are out
        self.assertEqual(self.change(self.root_cookie, "plans", self.mara["id"], "give")[0], 303)
        self.assertEqual(self.get("/plans/", self.mara_cookie)[2].decode(), PLANS)

    def test_a_pin_that_drops_its_code_keeps_its_people(self):
        self.get("/plans/", self.enter_plans() + "; " + self.mara_cookie)
        write_app(self.apps, "plans", {"title": "Plans & more", "read": "people"}, {"index.html": PLANS})
        self.assertEqual(self.get("/plans/", self.mara_cookie)[2].decode(), PLANS)
        self.assertIn("You do not have access", self.get("/plans/", self.odo_cookie)[2].decode())

    def test_an_admin_is_not_listed_by_passing_through(self):
        self.get("/plans/", self.enter_plans() + "; " + self.root_cookie)
        self.assertEqual(self.host.accounts.readers(), set())


class WriteTests(PeopleCase):
    """Writing kept to named people, whoever may read."""

    def test_everyone_reads_a_public_pin_and_only_the_named_write(self):
        self.assertEqual(self.get("/wall/api/state")[0], 200)
        self.assertFalse(self.can_write("wall", None))
        self.assertEqual(self.post("wall", None)[0], 401)
        self.assertFalse(self.can_write("wall", self.odo_cookie))
        status, body = self.post("wall", self.odo_cookie)
        self.assertEqual(status, 403)
        self.assertIn("named", body["error"])
        self.assertTrue(self.host.accounts.let_write(self.mara["id"], "wall"))
        self.assertTrue(self.can_write("wall", self.mara_cookie))
        status, made = self.post("wall", self.mara_cookie)
        self.assertEqual(status, 201)
        self.assertEqual(self.post("wall", self.odo_cookie)[0], 403)
        self.host.accounts.stop_write(self.mara["id"], "wall")
        self.assertFalse(self.can_write("wall", self.mara_cookie))
        self.assertEqual(self.post("wall", self.mara_cookie)[0], 403)
        headers = {"Content-Type": "application/json", "Origin": self.origin, "Cookie": self.mara_cookie}
        edit = self.request("PATCH", "/wall/api/entries/" + made["id"], json.dumps({"data": {"line": "x"}}), headers)
        self.assertEqual(edit[0], 403)                       # not even their own entry any more
        self.assertEqual(self.request("DELETE", "/wall/api/entries/" + made["id"], None, headers)[0], 403)

    def test_an_admin_writes_without_being_named(self):
        self.assertTrue(self.can_write("wall", self.root_cookie))
        self.assertEqual(self.post("wall", self.root_cookie)[0], 201)

    def test_holding_the_code_is_not_leave_to_write(self):
        access = self.cookie_from(self.enter("club", CODE2)[1])
        both = access + "; " + self.mara_cookie
        self.assertEqual(self.get("/club/api/state", both)[0], 200)
        self.assertTrue(self.host.accounts.reads(self.mara["id"], "club"))   # the code listed her as a reader
        self.assertFalse(self.can_write("club", both))
        self.assertEqual(self.post("club", both)[0], 403)
        self.assertEqual(self.change(self.root_cookie, "club", self.mara["id"], "write")[0], 303)
        self.assertEqual(self.post("club", self.mara_cookie)[0], 201)

    def test_readers_of_a_people_pin_write_only_if_named_for_it(self):
        self.share(self.mara, "desk")
        self.assertEqual(self.post("desk", self.mara_cookie)[0], 403)
        self.host.accounts.let_write(self.mara["id"], "desk")
        self.assertEqual(self.post("desk", self.mara_cookie)[0], 201)
        self.assertEqual(self.post("desk", self.odo_cookie)[0], 403)

    def test_any_reader_still_writes_where_write_is_signin(self):
        self.share(self.mara, "log")
        self.assertTrue(self.can_write("log", self.mara_cookie))
        self.assertEqual(self.post("log", self.mara_cookie)[0], 201)

    def test_leave_to_write_brings_reading_and_losing_reading_ends_it(self):
        self.assertEqual(self.change(self.root_cookie, "desk", self.odo["id"], "write")[0], 303)
        self.assertEqual(self.get("/desk/api/state", self.odo_cookie)[0], 200)
        self.assertEqual(self.post("desk", self.odo_cookie)[0], 201)
        self.assertEqual(self.change(self.root_cookie, "desk", self.odo["id"], "remove")[0], 303)
        self.assertEqual(self.host.accounts.writers(), set())
        self.assertEqual(self.change(self.root_cookie, "desk", self.odo["id"], "give")[0], 303)
        self.assertEqual(self.post("desk", self.odo_cookie)[0], 403)

    def test_stopping_writing_leaves_reading(self):
        self.change(self.root_cookie, "desk", self.odo["id"], "write")
        self.assertEqual(self.change(self.root_cookie, "desk", self.odo["id"], "nowrite")[0], 303)
        self.assertEqual(self.get("/desk/api/state", self.odo_cookie)[0], 200)
        self.assertEqual(self.post("desk", self.odo_cookie)[0], 403)

    def test_leave_to_write_on_a_public_pin_puts_nobody_on_a_reading_list(self):
        self.assertEqual(self.change(self.root_cookie, "wall", self.odo["id"], "write")[0], 303)
        self.assertEqual(self.host.accounts.readers(), set())
        self.assertEqual(self.host.accounts.writers(), {(self.odo["id"], "wall")})


class AdminPageTests(PeopleCase):
    def cells(self, text, kinds=("give", "remove")):
        return {(pin, user): access for pin, user, access in CELL.findall(text) if access in kinds}

    def write_cells(self, text):
        return self.cells(text, ("write", "nowrite"))

    def test_the_page_offers_reading_and_writing_only_where_a_pin_keeps_them_to_people(self):
        self.host.accounts.let_write(self.mara["id"], "desk")
        text = self.get("/_host/people", self.root_cookie)[2].decode()
        reads, writes = self.cells(text), self.write_cells(text)
        self.assertEqual({pin for pin, _ in reads}, {"notes", "plans", "sealed", "log", "club", "desk"})
        self.assertEqual({pin for pin, _ in writes}, {"wall", "club", "desk"})
        self.assertEqual(writes[("desk", self.mara["id"])], "nowrite")
        self.assertEqual(writes[("desk", self.odo["id"])], "write")
        self.assertNotIn("/open/", text)

    def test_changes_to_writing_the_page_does_not_offer_are_refused(self):
        cases = [("notes", "write"), ("log", "write"), ("open", "write"), ("nosuch", "write"), ("wall", "give"),
                 ("desk", "sideways"), ("wall", "WRITE"), ("desk", "")]
        for pin, access in cases:
            self.assertEqual(self.change(self.root_cookie, pin, self.mara["id"], access)[0], 400, (pin, access))
        self.assertEqual(self.change(self.root_cookie, "wall", "u_invented", "write")[0], 400)
        self.assertEqual(self.change(self.odo_cookie, "wall", self.odo["id"], "write")[0], 404)
        self.assertEqual(self.host.accounts.readers() | self.host.accounts.writers(), set())

    def test_leave_to_write_outlives_its_pin_and_can_still_be_cleared(self):
        self.host.accounts.let_write(self.mara["id"], "wall")
        shutil.rmtree(os.path.join(self.apps, "wall"))
        text = self.get("/_host/people", self.root_cookie)[2].decode()
        self.assertIn("wall (not pinned)", text)
        on_wall = {key: access for key, access in self.write_cells(text).items() if key[0] == "wall"}
        self.assertEqual(on_wall, {("wall", self.mara["id"]): "nowrite"})  # nothing to give on a pin that is gone
        self.assertEqual(self.change(self.root_cookie, "wall", self.mara["id"], "nowrite")[0], 303)
        self.assertEqual(self.host.accounts.writers(), set())

    def test_the_page_lists_accounts_against_pins_that_are_not_public(self):
        self.share(self.mara, "notes")
        status, headers, body = self.get("/_host/people", self.root_cookie)
        text = body.decode()
        self.assertEqual(status, 200)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["content-security-policy"], CSP)
        cells = self.cells(text)
        self.assertEqual({pin for pin, _ in cells}, {"notes", "plans", "sealed", "log", "club", "desk"})
        self.assertEqual({user for _, user in cells}, {self.mara["id"], self.odo["id"]})
        self.assertEqual(cells[("notes", self.mara["id"])], "remove")
        self.assertEqual(cells[("plans", self.mara["id"])], "give")
        self.assertEqual(cells[("notes", self.odo["id"])], "give")
        self.assertIn("Mara", text)
        self.assertIn("Fake sign-in", text)
        self.assertIn("Plans &amp; more", text)
        self.assertIn("Odo &lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertNotIn("<script>alert(1)", text)
        self.assertNotIn(CODE, text)

    def test_an_admin_is_shown_as_always_reading(self):
        text = self.get("/_host/people", self.root_cookie)[2].decode()
        self.assertIn("Root", text)
        self.assertNotIn(self.root["id"], "".join(user for _, user in self.cells(text)))
        self.assertIn("admin", text)

    def test_the_page_is_for_admins_only(self):
        status, _, body = self.get("/_host/people", self.odo_cookie)
        self.assertEqual(status, 404)
        self.assertNotIn("Mara", body.decode())
        status, _, body = self.get("/_host/people")
        text = body.decode()
        self.assertEqual(status, 200)
        self.assertIn('href="/_host/login/fake?next=/_host/people"', text)
        self.assertNotIn("Mara", text)
        self.assertNotIn(self.mara["id"], text)

    def test_the_index_links_the_page_for_an_admin_only(self):
        self.assertIn('href="/_host/people"', self.get("/", self.root_cookie)[2].decode())
        self.assertNotIn("/_host/people", self.get("/", self.odo_cookie)[2].decode())
        self.assertNotIn("/_host/people", self.get("/")[2].decode())

    def test_give_then_remove(self):
        status, headers, _ = self.change(self.root_cookie, "notes", self.mara["id"], "give")
        self.assertEqual((status, headers["location"]), (303, "/_host/people"))
        self.assertTrue(self.host.accounts.reads(self.mara["id"], "notes"))
        self.assertEqual(self.get("/notes/", self.mara_cookie)[2].decode(), NOTES)
        self.assertTrue(any("gave" in line and self.mara["id"] in line for line in self.logged))
        status, _, _ = self.change(self.root_cookie, "notes", self.mara["id"], "remove")
        self.assertEqual(status, 303)
        self.assertFalse(self.host.accounts.reads(self.mara["id"], "notes"))
        self.assertIn("You do not have access", self.get("/notes/", self.mara_cookie)[2].decode())

    def test_a_change_must_come_from_a_page_of_this_host(self):
        elsewhere = [(None, None), ("null", None), ("null", "cross-site"), ("null", "same-site"),
                     ("null", "none"), ("https://elsewhere.example", None),
                     ("https://elsewhere.example", "cross-site"), (None, "cross-site"),
                     (self.origin, "cross-site"), (self.origin, "same-site")]
        for origin, site in elsewhere:
            status, _, _ = self.change(self.root_cookie, "notes", self.mara["id"], "give", origin=origin, site=site)
            self.assertEqual(status, 403, (origin, site))
        self.assertEqual(self.host.accounts.readers(), set())

    def test_a_change_named_by_origin_alone_is_accepted(self):
        status, _, _ = self.change(self.root_cookie, "notes", self.mara["id"], "give", origin=self.origin, site=None)
        self.assertEqual(status, 303)

    def test_only_an_admin_can_change_the_list(self):
        self.assertEqual(self.change(self.odo_cookie, "notes", self.odo["id"], "give")[0], 404)
        self.assertEqual(self.change(None, "notes", self.odo["id"], "give")[0], 404)
        self.assertEqual(self.host.accounts.readers(), set())
        self.share(self.mara, "notes")
        self.assertEqual(self.change(self.odo_cookie, "notes", self.mara["id"], "remove")[0], 404)
        self.assertTrue(self.host.accounts.reads(self.mara["id"], "notes"))

    def test_changes_the_page_does_not_offer_are_refused(self):
        cases = [("open", self.mara["id"], "give"), ("broken", self.mara["id"], "give"),
                 ("nosuch", self.mara["id"], "give"), ("notes", "u_invented", "give"),
                 ("notes", self.mara["id"], "sideways"), ("../notes", self.mara["id"], "give")]
        for pin, user, access in cases:
            status, _, _ = self.change(self.root_cookie, pin, user, access)
            self.assertEqual(status, 400, (pin, user, access))
        self.assertEqual(self.host.accounts.readers(), set())

    def test_a_malformed_change_is_refused(self):
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Cookie": self.root_cookie,
                   "Origin": "null", "Sec-Fetch-Site": "same-origin"}
        doubled = f"pin=notes&pin=plans&user={self.mara['id']}&access=give"
        self.assertEqual(self.request("POST", "/_host/people", doubled, headers)[0], 400)
        self.assertEqual(self.request("POST", "/_host/people", "pin=notes", headers)[0], 400)
        self.assertEqual(self.request("POST", "/_host/people", "pin=notes&x=" + "a" * 2000, headers)[0], 413)
        as_json = dict(headers, **{"Content-Type": "application/json"})
        self.assertEqual(self.request("POST", "/_host/people", "{}", as_json)[0], 415)
        self.assertEqual(self.host.accounts.readers(), set())

    def test_head_answers_like_get_without_a_body_and_changes_nothing(self):
        status, headers, body = self.request("HEAD", "/_host/people", headers={"Cookie": self.root_cookie})
        self.assertEqual((status, body), (200, b""))
        self.assertGreater(int(headers["content-length"]), 500)
        self.assertEqual(self.request("HEAD", "/_host/people", headers={"Cookie": self.odo_cookie})[0], 404)
        self.assertEqual(self.host.accounts.readers(), set())

    def test_an_admin_named_to_the_host_by_id_counts(self):
        self.host.admins = frozenset({self.odo["id"]})
        status, _, body = self.get("/_host/people", self.odo_cookie)
        self.assertEqual(status, 200)
        self.assertNotIn(self.odo["id"], {user for _, user in self.cells(body.decode())})

    def test_accounts_with_one_name_are_told_apart(self):
        twin, _ = self.person("77", "Mara")
        text = self.get("/_host/people", self.root_cookie)[2].decode()
        self.assertEqual(text.count("<th scope=\"row\">Mara<"), 2)
        self.assertIn("id 1,", text)
        self.assertIn("id 77,", text)
        self.assertIn("first seen", text)

    def test_a_listed_account_stays_on_the_page_past_the_limit(self):
        self.host.accounts._clock = Clock()
        self.share(self.mara, "notes")
        with mock.patch.object(server, "MAX_PEOPLE", 2):
            newer = [self.person(str(100 + n), f"Newer {n}")[0] for n in range(3)]
            text = self.get("/_host/people", self.root_cookie)[2].decode()
            cells = self.cells(text)
            self.assertEqual(cells[("notes", self.mara["id"])], "remove")
            self.assertEqual({user for _, user in cells},
                             {self.mara["id"], newer[1]["id"], newer[2]["id"]})
            self.assertIn("Only the most recently", text)
        self.assertNotIn("Only the most recently", self.get("/_host/people", self.root_cookie)[2].decode())

    def test_a_list_outlives_its_pin_and_can_still_be_cleared(self):
        self.share(self.mara, "notes")
        shutil.rmtree(os.path.join(self.apps, "notes"))
        text = self.get("/_host/people", self.root_cookie)[2].decode()
        cells = self.cells(text)
        self.assertIn("notes (not pinned)", text)
        self.assertEqual(cells[("notes", self.mara["id"])], "remove")
        self.assertNotIn(("notes", self.odo["id"]), cells)  # nothing to give on a pin that is gone
        self.assertEqual(self.change(self.root_cookie, "notes", self.odo["id"], "give")[0], 400)
        self.assertEqual(self.change(self.root_cookie, "notes", self.mara["id"], "remove")[0], 303)
        self.assertEqual(self.host.accounts.readers(), set())
        self.assertNotIn("not pinned", self.get("/_host/people", self.root_cookie)[2].decode())

    def test_an_admin_who_is_also_listed_can_be_taken_off(self):
        self.share(self.root, "notes")
        cells = self.cells(self.get("/_host/people", self.root_cookie)[2].decode())
        self.assertEqual(cells[("notes", self.root["id"])], "remove")
        self.assertNotIn(("plans", self.root["id"]), cells)

    def test_other_methods_are_refused(self):
        status, headers, _ = self.request("DELETE", "/_host/people", headers={"Cookie": self.root_cookie})
        self.assertEqual(status, 405)
