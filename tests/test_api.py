import json
import os
import urllib.parse

from tests.support import write_app
from tests.test_server import ServerCase
from tests.test_store import BOARD

CODE = BOARD["code"]
USERS = {
    "mara": {"id": "u_mara", "name": "Mara"},
    "bram": {"id": "u_bram", "name": "Bram"},
    "odo": {"id": "u_odo", "name": "Odo"},
    "root": {"id": "u_root", "name": "Root"},
}
POLL = {
    "title": "Open poll", "write": "signin",
    "collections": {"answers": {"one_per_user": True, "fields": {"yes": {"type": "bool"}}}},
}


class ApiCase(ServerCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "board", BOARD)
        write_app(self.apps, "poll", POLL)
        write_app(self.apps, "shelf", {"title": "Static shelf"})
        # A stand-in for sign-in, present only in tests.
        self.host.identify = lambda handler: USERS.get(handler.headers.get("X-Test-User"))
        self.host.admins = frozenset({"u_root"})
        status, headers, _ = self.request(
            "POST", "/_host/enter/board", urllib.parse.urlencode({"code": CODE}),
            {"Content-Type": "application/x-www-form-urlencoded"})
        self.cookie = headers["set-cookie"].split(";", 1)[0]
        self.origin = "http://127.0.0.1:%d" % self.port

    def call(self, method, path, body=None, user=None, cookie=True, origin=True, headers=None, raw=None):
        sent = {}
        if cookie:
            sent["Cookie"] = self.cookie
        if origin:
            sent["Origin"] = self.origin if origin is True else origin
        if user:
            sent["X-Test-User"] = user
        payload = raw
        if body is not None:
            payload = json.dumps(body)
        if payload is not None:
            sent["Content-Type"] = "application/json"
        sent.update(headers or {})
        status, reply_headers, data = self.request(method, path, payload, sent)
        self.assertEqual(reply_headers["content-type"], "application/json", (method, path, status))
        self.assertEqual(reply_headers["cache-control"], "no-store")
        return status, json.loads(data)

    def table(self, user="mara", **fields):
        data = dict({"gm": "Mara", "date": "d1", "seats": 2}, **fields)
        status, made = self.call("POST", "/board/api/tables", {"data": data}, user=user)
        self.assertEqual(status, 201, made)
        return made


class ReadTests(ApiCase):
    def test_state_gives_the_manifest_without_the_code(self):
        status, state = self.call("GET", "/board/api/state", origin=False)
        self.assertEqual(status, 200)
        self.assertEqual(state["app"]["title"], "Sunday games")
        self.assertNotIn("code", state["app"])
        self.assertNotIn(CODE, json.dumps(state))
        self.assertEqual(state["records"], {"tables": [], "players": []})
        self.assertIsNone(state["me"])
        self.assertIs(state["can_write"], False)
        self.assertEqual(state["app"]["collections"]["tables"]["fields"]["gm"]["label"], "GM name")

    def test_state_knows_who_is_asking_and_what_is_theirs(self):
        made = self.table()
        status, state = self.call("GET", "/board/api/state", user="mara")
        self.assertEqual(state["me"], USERS["mara"])
        self.assertIs(state["can_write"], True)
        self.assertEqual(state["records"]["tables"][0]["id"], made["id"])
        self.assertIs(state["records"]["tables"][0]["mine"], True)
        self.assertIs(self.call("GET", "/board/api/state", user="bram")[1]["records"]["tables"][0]["mine"], False)
        self.assertIs(self.call("GET", "/board/api/state")[1]["records"]["tables"][0]["mine"], False)

    def test_without_the_code_the_api_gives_nothing(self):
        self.table()
        for method, path in (("GET", "/board/api/state"), ("POST", "/board/api/tables"),
                             ("DELETE", "/board/api/tables/x"), ("GET", "/board/api/nope")):
            # Odo is signed in but has never entered this pin's code.
            status, reply = self.call(method, path, user="odo", cookie=False,
                                      body={"data": {}} if method == "POST" else None)
            self.assertEqual(status, 401, (method, path))
            self.assertEqual(reply["needs"], "code")
            self.assertNotIn("Mara", json.dumps(reply))
            self.assertNotIn("Sunday", json.dumps(reply))

    def test_a_public_pin_reads_without_any_cookie(self):
        status, state = self.call("GET", "/poll/api/state", cookie=False, origin=False)
        self.assertEqual((status, state["records"]), (200, {"answers": []}))

    def test_a_static_pin_has_an_empty_api_and_takes_no_entries(self):
        status, state = self.call("GET", "/shelf/api/state", cookie=False)
        self.assertEqual((status, state["records"], state["can_write"]), (200, {}, False))
        self.assertEqual(self.request("POST", "/shelf/api/anything", "{}", {"Content-Type": "application/json"})[0], 404)
        self.assertFalse(os.path.exists(os.path.join(self.data, "shelf")))

    def test_unknown_paths_and_methods(self):
        for path in ("/board/api", "/board/api/", "/board/api/rooms", "/board/api/tables/x/y", "/board/api/state/x"):
            self.assertEqual(self.request("GET", path, headers={"Cookie": self.cookie})[0], 404, path)
        for method, path in (("POST", "/board/api/state"), ("GET", "/board/api/tables"),
                             ("PUT", "/board/api/tables"), ("POST", "/board/api/tables/x"),
                             ("GET", "/board/api/tables/x")):
            self.assertEqual(self.request(method, path, headers={"Cookie": self.cookie})[0], 405, (method, path))


class WriteTests(ApiCase):
    def test_full_flow_through_http(self):
        table = self.table()
        self.assertEqual(table["data"], {"gm": "Mara", "date": "d1", "seats": 2})
        self.assertIs(table["mine"], True)
        status, seat = self.call("POST", "/board/api/players", {"data": {"name": "Bram"}, "parent": table["id"]}, user="bram")
        self.assertEqual(status, 201)
        status, second = self.call("POST", "/board/api/players", {"data": {"name": "Odo"}, "parent": table["id"]}, user="odo")
        self.assertEqual(status, 201)
        status, full = self.call("POST", "/board/api/players", {"data": {"name": "Root"}, "parent": table["id"]}, user="root")
        self.assertEqual((status, "full" in full["error"]), (409, True))
        status, low = self.call("PATCH", "/board/api/tables/" + table["id"], {"data": {"seats": 1}}, user="mara")
        self.assertEqual(status, 409)
        status, edited = self.call("PATCH", "/board/api/players/" + seat["id"], {"data": {"note": "late"}}, user="bram")
        self.assertEqual((status, edited["data"]["note"], edited["mine"]), (200, "late", True))
        self.assertEqual(self.call("PATCH", "/board/api/players/" + seat["id"], {"data": {"note": "x"}}, user="odo")[0], 403)
        self.assertEqual(self.call("DELETE", "/board/api/players/" + seat["id"], user="odo")[0], 403)
        self.assertEqual(self.call("DELETE", "/board/api/players/" + seat["id"], user="mara")[0], 200)
        status, by_admin = self.call("PATCH", "/board/api/players/" + second["id"], {"data": {"note": "admin"}}, user="root")
        self.assertEqual((status, by_admin["mine"]), (200, False))
        self.assertEqual(self.call("DELETE", "/board/api/tables/" + table["id"], user="root")[0], 200)
        self.assertEqual(self.call("GET", "/board/api/state")[1]["records"], {"tables": [], "players": []})

    def test_nobody_signed_in_cannot_write(self):
        status, reply = self.call("POST", "/board/api/tables", {"data": {"gm": "x"}})
        self.assertEqual((status, reply["needs"]), (401, "signin"))
        made = self.table()
        self.assertEqual(self.call("PATCH", "/board/api/tables/" + made["id"], {"data": {"gm": "y"}})[0], 401)
        self.assertEqual(self.call("DELETE", "/board/api/tables/" + made["id"])[0], 401)
        self.assertEqual(len(self.call("GET", "/board/api/state")[1]["records"]["tables"]), 1)

    def test_a_change_must_come_from_a_page_of_this_host(self):
        body = {"data": {"gm": "x", "date": "d2"}}
        for origin in (False, "https://evil.example", "http://127.0.0.1:1", "null", "ftp://127.0.0.1:%d" % self.port,
                       "http://127.0.0.1:%d.evil.example" % self.port, "//127.0.0.1:%d" % self.port):
            status, reply = self.call("POST", "/board/api/tables", body, user="mara", origin=origin)
            self.assertEqual(status, 403, origin)
        made = self.table()
        self.assertEqual(self.call("DELETE", "/board/api/tables/" + made["id"], user="mara", origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("PATCH", "/board/api/tables/" + made["id"], {"data": {}}, user="mara", origin=False)[0], 403)
        self.assertEqual(len(self.call("GET", "/board/api/state")[1]["records"]["tables"]), 1)

    def test_body_rules(self):
        url = "/board/api/tables"
        self.assertEqual(self.call("POST", url, user="mara", raw="{}", headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.call("POST", url, user="mara", raw="{}", headers={"Content-Type": "application/x-www-form-urlencoded"})[0], 415)
        self.assertEqual(self.call("POST", url, user="mara", raw="{not json")[0], 400)
        self.assertEqual(self.call("POST", url, user="mara", raw='["data"]')[0], 400)
        self.assertEqual(self.call("POST", url, user="mara", raw='{"data": {"gm": "x", "seats": NaN}}')[0], 400)
        self.assertEqual(self.call("POST", url, user="mara", raw='{"data": {"gm": "x", "seats": Infinity}}')[0], 400)
        self.assertEqual(self.call("POST", url, user="mara", raw=b"\xff\xfe".decode("latin-1"))[0], 400)
        self.assertEqual(self.call("POST", url, user="mara", raw='{"data": {"gm": "' + "x" * 9000 + '"}}')[0], 413)
        self.assertEqual(self.call("POST", url, {"nothing": 1}, user="mara")[0], 422)
        self.assertEqual(self.call("POST", url, {"data": "text"}, user="mara")[0], 422)
        self.assertEqual(self.call("POST", url, {"data": {"gm": "x"}, "parent": {"a": 1}}, user="mara")[0], 422)
        self.assertEqual(self.call("POST", url, {"data": {"gm": "x", "owner": "u_root"}}, user="mara")[0], 422)
        self.assertEqual(self.call("GET", "/board/api/state")[1]["records"]["tables"], [])

    def test_the_owner_is_the_signed_in_person_whatever_the_body_says(self):
        status, made = self.call("POST", "/board/api/tables",
                                 {"data": {"gm": "x"}, "owner": "u_root", "id": "chosen", "created": "1999"}, user="mara")
        self.assertEqual((status, made["owner"]), (201, "u_mara"))
        self.assertNotEqual(made["id"], "chosen")
        self.assertNotEqual(made["created"], "1999")

    def test_messages_name_the_field_and_never_echo_input(self):
        status, reply = self.call("POST", "/board/api/tables", {"data": {"gm": "", "date": "<script>"}}, user="mara")
        self.assertEqual(status, 422)
        self.assertIn("GM name", reply["error"])
        status, reply = self.call("POST", "/board/api/tables", {"data": {"gm": "x", "date": "<script>"}}, user="mara")
        self.assertNotIn("script", reply["error"])

    def test_one_answer_each_on_a_public_poll(self):
        url = "/poll/api/answers"
        self.assertEqual(self.call("POST", url, {"data": {"yes": True}}, user="bram", cookie=False)[0], 201)
        self.assertEqual(self.call("POST", url, {"data": {"yes": False}}, user="bram", cookie=False)[0], 409)
        self.assertEqual(self.call("POST", url, {"data": {"yes": False}}, user="odo", cookie=False)[0], 201)

    def test_a_read_only_pin_refuses_entries_even_from_someone_signed_in(self):
        write_app(self.apps, "results", dict(POLL, title="Results only", write="none"))
        for user in ("bram", "root"):
            status, reply = self.call("POST", "/results/api/answers", {"data": {"yes": True}}, user=user, cookie=False)
            self.assertEqual(status, 403, user)
        status, state = self.call("GET", "/results/api/state", user="bram", cookie=False)
        self.assertEqual((state["records"], state["can_write"]), ({"answers": []}, False))

    def test_a_cookie_for_one_pin_does_not_open_another_pins_data(self):
        write_app(self.apps, "other", dict(BOARD, title="Other board", code="another-code"))
        status, reply = self.call("GET", "/other/api/state", user="mara")
        self.assertEqual((status, reply["needs"]), (401, "code"))

    def test_each_pin_has_its_own_file(self):
        self.table()
        self.call("POST", "/poll/api/answers", {"data": {"yes": True}}, user="bram", cookie=False)
        self.assertTrue(os.path.exists(os.path.join(self.data, "board", "app.db")))
        self.assertTrue(os.path.exists(os.path.join(self.data, "poll", "app.db")))
        self.assertEqual(self.call("GET", "/poll/api/state", cookie=False)[1]["records"], {"answers": [
            self.call("GET", "/poll/api/state", cookie=False)[1]["records"]["answers"][0]]})
        self.assertEqual(len(self.call("GET", "/board/api/state")[1]["records"]["tables"]), 1)

    def test_a_broken_pin_answers_503_as_json(self):
        write_app(self.apps, "board", "{")
        status, reply = self.call("GET", "/board/api/state")
        self.assertEqual(status, 503)
        self.assertNotIn("json", reply["error"].lower())

    def test_writes_stop_after_the_expiry_date(self):
        write_app(self.apps, "old", dict(POLL, title="Old poll", expires="2020-01-01"))
        status, reply = self.call("POST", "/old/api/answers", {"data": {"yes": True}}, user="bram", cookie=False)
        self.assertEqual((status, "closed" in reply["error"]), (403, True))
        self.assertEqual(self.call("GET", "/old/api/state", cookie=False)[0], 200)


if __name__ == "__main__":
    import unittest
    unittest.main()
