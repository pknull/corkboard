"""Tests for what the second independent review demonstrated, and for guards
its mutation run showed earlier tests could not see."""

import concurrent.futures
import datetime
import json
import os
import socket
import sqlite3
import stat
import time
import unittest
import urllib.parse

from corkboard import manifest, records, signin
from corkboard.manifest import MAX_RECORDS, MAX_STORE_BYTES, ManifestError
from corkboard.store import Refused, Store
from tests.support import TempDirCase, write_app
from tests.test_signin import CODE, SECRET, FakeProvider, SignInCase
from tests.test_store import BOARD, StoreCase

WALL = {"title": "Wall", "write": "signin", "collections": {
    "notes": {"fields": {"a": {"type": "text", "max": 4000, "multiline": True},
                         "b": {"type": "text", "max": 4000, "multiline": True}}}}}


class MemoryTests(SignInCase):
    def test_one_pins_records_cannot_outgrow_the_byte_ceiling(self):
        write_app(self.apps, "wall", WALL)
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        body = {"data": {"a": "x" * 3900, "b": "y" * 3900}}
        statuses = [self.write("POST", "/wall/api/notes", session, body)[0] for _ in range(140)]
        self.assertEqual(statuses[0], 201)
        self.assertEqual(statuses[-1], 409)
        self.assertEqual(statuses, sorted(statuses))  # all the 201s, then all the 409s
        status, _, raw = self.get("/wall/api/state")
        self.assertLess(len(raw), MAX_STORE_BYTES * 1.4)
        self.assertLess(os.path.getsize(os.path.join(self.data, "wall", "app.db")), MAX_STORE_BYTES * 2)
        first = json.loads(raw)["records"]["notes"][0]
        self.assertEqual(self.write("PATCH", "/wall/api/notes/" + first["id"], session, {"data": {"a": "small"}})[0], 200)
        self.assertEqual(self.write("POST", "/wall/api/notes", session, {"data": {"a": "z" * 3000}})[0], 201)

    def test_a_small_reply_gets_a_short_write_timeout(self):
        write_app(self.apps, "wall", WALL)
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b"GET /wall/api/state HTTP/1.0\r\n\r\n")
            sock.recv(100)
        timeouts = []
        from corkboard import server as server_module
        real = server_module.Handler._send

        def spy(handler, reply, method):
            real(handler, reply, method)
            timeouts.append((len(reply.body), handler.connection.gettimeout()))
        server_module.Handler._send = spy
        self.addCleanup(setattr, server_module.Handler, "_send", real)
        self.get("/wall/api/state")
        for _ in range(100):
            if timeouts:
                break
            time.sleep(0.01)
        self.assertTrue(timeouts and all(limit <= 11 for size, limit in timeouts if size < 20000), timeouts)


class CallbackLimitTests(SignInCase):
    def attempt(self, note, state, code="junk"):
        return self.get("/_host/callback/fake?" + urllib.parse.urlencode({"code": code, "state": state}), note)

    def fresh(self):
        location, note, _ = self.start()
        return note, dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))["state"], location

    def test_one_returning_visit_calls_the_provider_at_most_once(self):
        note, state, _ = self.fresh()
        for index in range(6):
            self.attempt(note, state, "junk%d" % index)
        self.assertEqual(len(self.fake.token_requests), 1)

    def test_a_finished_sign_in_cannot_be_replayed(self):
        note, state, location = self.fresh()
        code, _ = self.fake.approve(location, {"id": "1", "username": "x"})
        self.assertEqual(self.attempt(note, state, code)[0], 303)
        second, _ = self.fake.approve(location, {"id": "1", "username": "x"})
        status, headers, body = self.attempt(note, state, second)
        self.assertEqual(status, 400)
        self.assertNotIn("cb_session", headers.get("set-cookie", ""))
        self.assertIn(b"already used", body)

    def test_one_visitor_cannot_make_the_host_call_out_without_limit(self):
        limit = self.host.signin_attempts.limit = 10
        statuses = []
        for _ in range(limit + 5):
            note, state, _ = self.fresh()
            statuses.append(self.attempt(note, state)[0])
        self.assertEqual(statuses[:limit], [400] * limit)
        self.assertEqual(statuses[limit:], [429] * 5)
        self.assertEqual(len(self.fake.token_requests), limit)

    def test_only_a_few_exchanges_run_at_once_and_the_rest_are_turned_away_at_once(self):
        from corkboard.server import MAX_EXCHANGES
        self.host.signin_attempts.limit = 10 ** 6
        self.fake.delay = 1.0
        pairs = [self.fresh()[:2] for _ in range(MAX_EXCHANGES + 6)]
        started = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(len(pairs)) as pool:
            replies = list(pool.map(lambda pair: self.attempt(*pair)[0], pairs))
        self.assertEqual(replies.count(503), 6, replies)
        self.assertEqual(len(self.fake.token_requests), MAX_EXCHANGES)
        self.assertEqual(self.get("/")[0], 200)
        self.assertLess(time.monotonic() - started, 6)

    def test_an_old_note_is_refused_whatever_the_browser_kept(self):
        note, state, location = self.fresh()
        code, _ = self.fake.approve(location, {"id": "1", "username": "x"})
        real = signin.time.time
        signin.time.time = lambda: real() + signin.LOGIN_SECONDS + 5
        self.addCleanup(setattr, signin.time, "time", real)
        self.assertEqual(self.attempt(note, state, code)[0], 400)
        self.assertEqual(self.fake.token_requests, [])

    def test_a_failed_return_clears_the_note_and_head_is_not_accepted(self):
        note, state, _ = self.fresh()
        status, headers, _ = self.attempt(note, "wrong-state")
        self.assertEqual(status, 400)
        self.assertIn("cb_login=;", headers["set-cookie"])
        self.assertIn("max-age=0", headers["set-cookie"].lower())
        self.assertEqual(self.request("HEAD", "/_host/callback/fake?code=x&state=y")[0], 405)

    def test_a_note_for_one_provider_is_no_use_at_another(self):
        self.host.providers["second"] = dict(self.host.providers["fake"], name="second")
        location, note, _ = self.start()
        code, query = self.fake.approve(location, {"id": "1", "username": "x"})
        status, headers, _ = self.get("/_host/callback/second?" + urllib.parse.urlencode(
            {"code": code, "state": query["state"]}), note)
        self.assertEqual(status, 400)
        self.assertEqual(self.fake.token_requests, [])

    def test_every_sign_in_has_its_own_state_and_proof(self):
        seen = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.start()[0]).query)) for _ in range(3)]
        self.assertEqual(len({q["state"] for q in seen}), 3)
        self.assertEqual(len({q["code_challenge"] for q in seen}), 3)


class SignOutTests(SignInCase):
    def enter(self):
        return self.request("POST", "/_host/enter/board", urllib.parse.urlencode({"code": CODE}),
                            {"Content-Type": "application/x-www-form-urlencoded"})[1]["set-cookie"].split(";", 1)[0]

    def test_signing_out_takes_back_the_access_the_sign_in_opened(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.get("/board/", session + "; " + self.enter())              # the grant is recorded
        minted = self.get("/board/", session)[1]["set-cookie"].split(";", 1)[0]  # another device
        status, headers, _ = self.request("POST", "/_host/logout", None, {"Cookie": session, "Origin": self.public})
        cleared = [line for line in headers["set-cookie"].split("\n") if line.startswith("cb_access_board=;")]
        self.assertEqual(len(cleared), 1, headers["set-cookie"])
        self.assertIn("path=/board/", cleared[0].lower())
        self.assertIn("max-age=0", cleared[0].lower())
        self.assertTrue(minted.startswith("cb_access_board="))

    def test_signing_out_needs_this_sites_origin_and_refuses_none_at_all(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.assertEqual(self.request("POST", "/_host/logout", None, {"Cookie": session})[0], 403)
        self.assertIsNotNone(self.state(session)[1]["me"])

    def test_the_accounts_file_cannot_be_turned_into_an_access_cookie(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        access = self.enter()
        self.get("/board/", session + "; " + access)
        path = os.path.join(self.data, "host.db")
        with open(path, "rb") as handle:
            self.assertNotIn(access.split("=", 1)[1].encode(), handle.read())
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        stored = db.execute("SELECT code_hash FROM grants").fetchall()
        self.assertEqual(len(stored), 1)
        self.assertEqual(self.state("cb_access_board=" + stored[0][0], "board")[0], 401)
        for name in ("host.db", "host.key", os.path.join("board", "app.db")):
            target = os.path.join(self.data, name)
            if os.path.exists(target):
                self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600, name)

    def test_changing_a_code_and_back_revives_nothing(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.get("/board/", session + "; " + self.enter())
        self.assertEqual(self.state(session, "board")[0], 200)
        write_app(self.apps, "board", dict(BOARD, code="another-code-now"))
        self.assertEqual(self.state(session, "board")[0], 401)
        write_app(self.apps, "board", BOARD)
        self.assertEqual(self.state(session, "board")[0], 401)

    def test_reading_never_creates_the_accounts_file(self):
        self.get("/board/", "cb_session=junk")
        self.get("/poll/api/state", "cb_session=junk")
        self.assertFalse(os.path.exists(os.path.join(self.data, "host.db")))

    def test_a_code_holder_still_reads_when_the_accounts_file_cannot_be_written(self):
        first, _ = self.sign_in({"id": "9", "username": "First"})
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        access = self.enter()
        self.get("/board/", first + "; " + access)  # the pin's code is now known to the accounts
        from corkboard import db as database
        real = database.transaction

        def read_only(path, write, schema=""):
            if write and path.endswith("host.db"):
                raise database.Unavailable(path)
            return real(path, write, schema)
        database.transaction = read_only
        self.addCleanup(setattr, database, "transaction", real)
        self.assertEqual(self.get("/board/", session + "; " + access)[0], 200)   # recording Bram's grant fails
        self.assertEqual(self.state(session + "; " + access, "board")[0], 200)
        database.transaction = real
        self.host.accounts._codes.clear()
        database.transaction = read_only                                           # noting the code fails
        self.assertEqual(self.get("/board/", session + "; " + access)[0], 200)

    def test_sessions_last_thirty_days_and_old_ones_are_swept(self):
        session, headers = self.sign_in({"id": "1", "username": "Bram"})
        raw = [line for line in headers["set-cookie"].split("\n") if line.startswith("cb_session=")][0]
        self.assertIn("max-age=%d" % (30 * 24 * 3600), raw.lower())
        now = datetime.datetime.now(datetime.timezone.utc)
        self.host.accounts._clock = lambda: now + datetime.timedelta(days=29)
        self.assertIsNotNone(self.state(session)[1]["me"])
        self.host.accounts._clock = lambda: now + datetime.timedelta(days=31)
        self.assertIsNone(self.state(session)[1]["me"])
        self.sign_in({"id": "2", "username": "Odo"})  # a later sign-in sweeps expired sessions
        db = sqlite3.connect(os.path.join(self.data, "host.db"))
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)

    def test_overlong_session_tokens_and_codes_are_never_looked_up(self):
        looked_up = []
        real = self.host.accounts._read
        self.host.accounts._read = lambda query, arguments=(): looked_up.append(query) or real(query, arguments)
        self.state("cb_session=" + "a" * 201)
        self.assertEqual(looked_up, [])
        note, _, _ = self.start()[1], None, None
        location, note, _ = self.start()
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))["state"]
        status = self.get("/_host/callback/fake?" + urllib.parse.urlencode({"code": "c" * 2001, "state": state}), note)[0]
        self.assertEqual((status, self.fake.token_requests), (400, []))


class DeadlineTests(SignInCase):
    host_options = {"read_deadline": 0.3}

    def slow_store(self, seconds):
        real = Store.create

        def slow(store, *args, **kwargs):
            time.sleep(seconds)
            return real(store, *args, **kwargs)
        Store.create = slow
        self.addCleanup(setattr, Store, "create", real)
        real_delete = Store.delete

        def slow_delete(store, *args, **kwargs):
            time.sleep(seconds)
            return real_delete(store, *args, **kwargs)
        Store.delete = slow_delete
        self.addCleanup(setattr, Store, "delete", real_delete)

    def test_slow_work_of_the_hosts_own_is_answered_not_cut_off(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.slow_store(0.8)
        status, made = self.write("POST", "/poll/api/answers", session, {"data": {"yes": True}})
        self.assertEqual(status, 201)
        status, _, body = self.request("DELETE", "/poll/api/answers/" + made["id"], "{}", {
            "Cookie": session, "Origin": self.public, "Content-Type": "application/json"})
        self.assertEqual((status, json.loads(body)), (200, {"removed": made["id"]}))

    def test_a_body_that_never_arrives_is_still_cut_off(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        request = ("POST /poll/api/answers HTTP/1.0\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nCookie: %s\r\n"
                   "Content-Type: application/json\r\nContent-Length: 500\r\n\r\n{" % (self.port, self.public, session)).encode()
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request)
            started = time.monotonic()
            reply = sock.recv(65536)
            self.assertTrue(reply == b"" or reply.startswith(b"HTTP/1.0 408"), reply[:40])
            self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(self.state(session)[1]["records"]["answers"], [])
        self.assertFalse(any(line.startswith("error ") for line in self.logged), self.logged)


class HttpRaceTests(SignInCase):
    def test_thirty_people_six_seats_through_http(self):
        people = [self.sign_in({"id": str(100 + i), "username": "P%d" % i})[0] for i in range(30)]
        access = self.request("POST", "/_host/enter/board", urllib.parse.urlencode({"code": CODE}),
                              {"Content-Type": "application/x-www-form-urlencoded"})[1]["set-cookie"].split(";", 1)[0]
        status, table = self.write("POST", "/board/api/tables", people[0] + "; " + access,
                                   {"data": {"gm": "GM", "date": "d1", "seats": 6}})
        self.assertEqual(status, 201)

        def join(index):
            return self.write("POST", "/board/api/players", people[index] + "; " + access,
                              {"data": {"name": "P%d" % index}, "parent": table["id"]})[0]
        with concurrent.futures.ThreadPoolExecutor(30) as pool:
            results = list(pool.map(join, range(30)))
        self.assertEqual((results.count(201), results.count(409)), (6, 24), results)
        self.assertEqual(len(self.state(people[0] + "; " + access, "board")[1]["records"]["players"]), 6)


class StoreFixTests(StoreCase):
    def test_entries_made_in_the_same_second_keep_the_order_they_were_made_in(self):
        spec = manifest.validate({"title": "x", "write": "signin", "collections": {
            "notes": {"fields": {"n": {"type": "int"}}}}})
        store = Store(os.path.join(self.data, "o", "app.db"), spec, now=lambda: "2026-12-01T00:00:00Z")
        for number in range(25):
            store.create("notes", {"n": number}, owner="u")
        self.assertEqual([row["data"]["n"] for row in store.state()["notes"]], list(range(25)))

    def test_a_hidden_field_survives_an_edit_made_while_it_was_hidden(self):
        first = self.store()
        table = first.create("tables", {"gm": "Mara", "date": "d1", "seats": 2}, owner="u_mara")
        self.source = dict(BOARD, collections={"tables": {"fields": {"gm": {"type": "text", "max": 40}}}})
        self.store().update("tables", table["id"], {"gm": "Mara B"}, actor="u_mara")
        self.source = BOARD
        self.assertEqual(self.store().state()["tables"][0]["data"], {"gm": "Mara B", "date": "d1", "seats": 2})

    def test_a_rename_onto_a_siblings_name_is_refused(self):
        store = self.store()
        table = store.create("tables", {"gm": "Mara", "seats": 4}, owner="u_mara")
        store.create("players", {"name": "Bram"}, owner="u1", parent=table["id"])
        odo = store.create("players", {"name": "Odo"}, owner="u2", parent=table["id"])
        self.refuse(409, store.update, "players", odo["id"], {"name": "bram"}, actor="u2")
        store.update("players", odo["id"], {"name": "Odo"}, actor="u2")

    def test_the_whole_pin_cap_holds_across_collections(self):
        spec = manifest.validate({"title": "x", "write": "signin", "collections": {
            "a": {"fields": {"n": {"type": "int"}}}, "b": {"fields": {"n": {"type": "int"}}}}})
        store = Store(os.path.join(self.data, "cap", "app.db"), spec)
        db = sqlite3.connect(":memory:")
        db.close()
        for number in range(MAX_RECORDS - 1):
            store.create("a" if number % 2 else "b", {"n": number}, owner="u")
        store.create("a", {"n": 1}, owner="u")
        self.refuse(409, store.create, "b", {"n": 1}, owner="u")

    def test_removal_reaches_every_level_below(self):
        spec = manifest.validate({"title": "x", "write": "signin", "collections": {
            "top": {"fields": {"n": {"type": "int"}}},
            "mid": {"parent": "top", "fields": {"n": {"type": "int"}}},
            "low": {"parent": "mid", "fields": {"n": {"type": "int"}}}}})
        store = Store(os.path.join(self.data, "deep", "app.db"), spec)
        top = store.create("top", {"n": 1}, owner="u")
        keep = store.create("top", {"n": 2}, owner="u")
        mid = store.create("mid", {"n": 1}, owner="u", parent=top["id"])
        store.create("low", {"n": 1}, owner="u", parent=mid["id"])
        kept_mid = store.create("mid", {"n": 2}, owner="u", parent=keep["id"])
        store.create("low", {"n": 2}, owner="u", parent=kept_mid["id"])
        store.delete("top", top["id"], actor="u")
        state = store.state()
        self.assertEqual([len(state[name]) for name in ("top", "mid", "low")], [1, 1, 1])


class TextTests(unittest.TestCase):
    SPEC = manifest.validate({"title": "x", "write": "signin", "collections": {"c": {"fields": {
        "name": {"type": "text", "max": 40, "required": True, "label": "Name"}}}}})["collections"]["c"]

    def test_blank_looking_names_are_empty(self):
        for blank in ("ㅤ", "⠀", "͏", "ᅟ", "ᅠﾠ", "\U000e0020", "️", "­‍"):
            with self.assertRaises(records.Invalid, msg=repr(blank)):
                records.clean(self.SPEC, {"name": blank})

    def test_padding_with_unseen_characters_does_not_make_a_new_name(self):
        for padded in ("Br͏am", "Bram️", "Bramㅤ", "Bram⠀", "Bram\U000e0020", "B‍ram", "Bram­"):
            self.assertEqual(records.clean(self.SPEC, {"name": padded})["name"], "Bram", repr(padded))

    def test_composed_and_decomposed_letters_are_stored_alike(self):
        self.assertEqual(records.clean(self.SPEC, {"name": "René"})["name"], "René")

    def test_half_a_character_is_dropped_not_fatal(self):
        self.assertEqual(records.clean(self.SPEC, {"name": "abc\ud800"})["name"], "abc")
        json.dumps(records.clean(self.SPEC, {"name": "a\udfffb"}), ensure_ascii=False).encode("utf-8")


class GrantContractTests(TempDirCase):
    def test_a_grant_counts_only_for_the_value_it_was_earned_with(self):
        from corkboard.accounts import Accounts
        accounts = Accounts(os.path.join(self.data, "host.db"))
        accounts.grant("u_1", "board", "value-for-the-first-code")
        self.assertTrue(accounts.granted("u_1", "board", "value-for-the-first-code"))
        self.assertFalse(accounts.granted("u_1", "board", "value-for-another-code"))
        self.assertFalse(accounts.granted("u_2", "board", "value-for-the-first-code"))
        self.assertFalse(accounts.granted("u_1", "other", "value-for-the-first-code"))
        self.assertEqual(accounts.grants_of("u_1"), ["board"])


class ManifestFixTests(unittest.TestCase):
    def test_the_apis_own_word_cannot_name_a_collection(self):
        with self.assertRaises(ManifestError) as caught:
            manifest.validate({"title": "x", "collections": {"state": {"fields": {"n": {"type": "int"}}}}})
        self.assertIn("state", str(caught.exception))


class HalfCharacterHttpTests(SignInCase):
    def test_a_lone_surrogate_from_a_page_or_a_provider_is_handled(self):
        session, _ = self.sign_in({"id": "77", "username": "abc\ud800"})
        self.assertEqual(self.state(session)[1]["me"]["name"], "abc")
        write_app(self.apps, "wall", WALL)
        status, _, body = self.request("POST", "/wall/api/notes", '{"data": {"a": "abc\\ud800"}}', {
            "Cookie": session, "Origin": self.public, "Content-Type": "application/json"})
        self.assertEqual((status, json.loads(body)["data"]["a"]), (201, "abc"))


if __name__ == "__main__":
    unittest.main()
