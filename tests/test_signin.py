import base64
import hashlib
import http.server
import json
import os
import threading
import time
import urllib.parse
from unittest import mock

from corkboard import signin
from corkboard.accounts import Accounts
from tests.support import TempDirCase, write_app
from tests.test_server import ServerCase
from tests.test_store import BOARD

CODE = BOARD["code"]
SECRET = "client-secret-for-tests"


class FakeProvider:
    """A sign-in provider on this machine: token and profile endpoints that
    check what a real provider would check."""

    def __init__(self):
        self.codes = {}      # code -> {"profile", "challenge", "redirect_uri"}
        self.tokens = {}     # access token -> profile
        self.token_requests = []
        self.fail = None
        self.delay = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, payload):
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                fake.token_requests.append(form)
                time.sleep(fake.delay)
                if fake.fail == "token-redirect":
                    # Somewhere that would hand over a working token if followed.
                    self.send_response(302)
                    self.send_header("Location", fake.url + "/elsewhere")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if fake.fail == "token-garbage":
                    return self.reply(200, b"<html>not json</html>")
                if fake.fail == "token-huge":
                    # Valid, and far past any sane size: only a size cap refuses it.
                    fake.tokens["tok-huge"] = {"id": "667", "username": "huge"}
                    return self.reply(200, b'{"access_token": "tok-huge", "padding": "' + b"a" * 200000 + b'"}')
                grant = fake.codes.pop(form.get("code"), None)
                expected = base64.urlsafe_b64encode(hashlib.sha256(
                    form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                if (grant is None or form.get("client_secret") != SECRET or form.get("client_id") != "client-1"
                        or form.get("redirect_uri") != grant["redirect_uri"]
                        or form.get("grant_type") != "authorization_code" or expected != grant["challenge"]):
                    return self.reply(400, {"error": "invalid_grant"})
                token = "tok-" + os.urandom(8).hex()
                fake.tokens[token] = grant["profile"]
                self.reply(200, {"access_token": token, "token_type": "Bearer"})

            def do_GET(self):
                if self.path.startswith("/elsewhere"):
                    fake.tokens["tok-planted"] = {"id": "666", "username": "planted"}
                    return self.reply(200, {"access_token": "tok-planted"})
                if self.path.startswith("/planted-profile"):
                    return self.reply(200, {"id": "668", "username": "planted profile"})
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                if fake.fail == "profile-redirect":
                    self.send_response(302)
                    self.send_header("Location", fake.url + "/planted-profile")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if fake.fail == "profile-deep":
                    return self.reply(200, b'{"id": "80", "x": ' + b"[" * 20000 + b"]" * 20000 + b"}")
                profile = fake.tokens.pop(token, None)
                if profile is None:
                    return self.reply(401, {"error": "bad token"})
                self.reply(200, profile)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()

    def approve(self, authorize_location, profile):
        """Play the visitor approving at the provider: returns the code issued."""
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(authorize_location).query))
        code = "code-" + os.urandom(8).hex()
        self.codes[code] = {"profile": profile, "challenge": query["code_challenge"],
                            "redirect_uri": query["redirect_uri"]}
        return code, query

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


class SignInCase(ServerCase):
    provider_name = "fake"

    def setUp(self):
        self.fake = FakeProvider()
        self.addCleanup(self.fake.close)
        super().setUp()
        self.public = "http://127.0.0.1:%d" % self.port
        self.host.public_url = self.public
        self.host.providers = {"fake": {
            "name": "fake", "label": "Fake <Login>", "client_id": "client-1", "client_secret": SECRET,
            "authorize_url": self.fake.url + "/authorize", "token_url": self.fake.url + "/token",
            "userinfo_url": self.fake.url + "/me", "scope": "identify",
            "id_field": "id", "name_fields": ["global_name", "username"]}}
        self.host.accounts = Accounts(os.path.join(self.data, "host.db"), admins=["fake:900"])
        self.host.signin_attempts.limit = 10 ** 6  # tests sign many people in from one address
        write_app(self.apps, "board", BOARD)
        write_app(self.apps, "poll", {"title": "Open poll", "write": "signin", "collections": {
            "answers": {"one_per_user": True, "fields": {"yes": {"type": "bool"}}}}})

    def start(self, next_path="/poll/"):
        status, headers, _ = self.get(f"/_host/login/{self.provider_name}?next=" + urllib.parse.quote(next_path, safe=""))
        self.assertEqual(status, 303)
        return headers["location"], headers["set-cookie"].split(";", 1)[0], headers["set-cookie"]

    def sign_in(self, profile, next_path="/poll/"):
        location, note, _ = self.start(next_path)
        code, query = self.fake.approve(location, profile)
        status, headers, body = self.get(
            f"/_host/callback/{self.provider_name}?" + urllib.parse.urlencode({"code": code, "state": query["state"]}), note)
        self.assertEqual(status, 303, body)
        session = [part.split(";", 1)[0] for part in self.all_cookies(headers) if part.startswith("cb_session=")]
        return session[0], headers

    def all_cookies(self, headers):
        return headers.get("set-cookie", "").split("\n")

    def state(self, cookie=None, pin="poll"):
        status, _, body = self.get("/%s/api/state" % pin, cookie)
        return status, json.loads(body)

    def write(self, method, path, cookie, body=None, origin=None):
        headers = {"Cookie": cookie, "Origin": origin or self.public, "Content-Type": "application/json"}
        status, _, data = self.request(method, path, json.dumps(body) if body is not None else None, headers)
        return status, json.loads(data)


class FlowTests(SignInCase):
    def test_the_visitor_is_sent_to_the_provider_with_the_right_request(self):
        location, note, raw_cookie = self.start()
        self.assertTrue(location.startswith(self.fake.url + "/authorize?"))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["client_id"], "client-1")
        self.assertEqual(query["redirect_uri"], self.public + "/_host/callback/fake")
        self.assertEqual(query["scope"], "identify")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertGreaterEqual(len(query["state"]), 24)
        self.assertNotIn(SECRET, location)
        attributes = [part.strip().lower() for part in raw_cookie.split(";")]
        for wanted in ("httponly", "secure", "samesite=lax", "path=/_host/", "max-age=600"):
            self.assertIn(wanted, attributes)
        self.assertNotEqual(self.start()[0], location)  # fresh state every time

    def test_sign_in_creates_a_person_and_a_session(self):
        session, headers = self.sign_in({"id": 1234567890123, "global_name": "  Bram‮  the\x07 Bold "})
        self.assertEqual(headers["location"], "/poll/")
        self.assertIn("cb_login=;", headers["set-cookie"])
        status, state = self.state(session)
        self.assertEqual(state["me"]["name"], "Bram the Bold")
        self.assertTrue(state["me"]["id"].startswith("u_"))
        self.assertEqual(sorted(state["me"]), ["id", "name"])
        self.assertIs(state["can_write"], True)
        self.assertEqual(state["providers"], [{"name": "fake", "label": "Fake <Login>"}])
        sent = self.fake.token_requests[-1]
        self.assertEqual(sent["client_secret"], SECRET)
        self.assertEqual(self.fake.tokens, {})  # the token was used once and is gone

    def test_the_session_cookie_is_scoped_and_unreadable_by_scripts(self):
        _, headers = self.sign_in({"id": "7", "username": "odo"})
        raw = [part for part in self.all_cookies(headers) if part.startswith("cb_session=")][0]
        attributes = [part.strip().lower() for part in raw.split(";")]
        for wanted in ("httponly", "secure", "samesite=lax", "path=/"):
            self.assertIn(wanted, attributes)

    def test_the_same_provider_identity_is_the_same_person_and_the_name_follows(self):
        first, _ = self.sign_in({"id": "7", "username": "odo"})
        second, _ = self.sign_in({"id": "7", "global_name": "Odo Renamed", "username": "odo"})
        other, _ = self.sign_in({"id": "8", "username": "odo"})
        a, b, c = (self.state(cookie)[1]["me"] for cookie in (first, second, other))
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["name"], "Odo Renamed")
        self.assertNotEqual(a["id"], c["id"])

    def test_a_person_with_no_usable_name_gets_a_plain_one(self):
        session, _ = self.sign_in({"id": "9", "global_name": None, "username": "​​"})
        self.assertEqual(self.state(session)[1]["me"]["name"], "Fake <Login> user")

    def test_writing_as_the_signed_in_person_and_names_on_records(self):
        bram, _ = self.sign_in({"id": "1", "username": "Bram"})
        odo, _ = self.sign_in({"id": "2", "username": "Odo"})
        status, made = self.write("POST", "/poll/api/answers", bram, {"data": {"yes": True}})
        self.assertEqual(status, 201)
        self.assertEqual(self.write("POST", "/poll/api/answers", bram, {"data": {"yes": False}})[0], 409)
        self.assertEqual(self.write("PATCH", "/poll/api/answers/" + made["id"], odo, {"data": {"yes": False}})[0], 403)
        rows = self.state(odo)[1]["records"]["answers"]
        self.assertEqual((rows[0]["owner_name"], rows[0]["mine"]), ("Bram", False))
        self.assertIs(self.state(bram)[1]["records"]["answers"][0]["mine"], True)
        self.assertIsNone(self.state()[1]["me"])

    def test_a_change_must_name_exactly_this_hosts_public_address(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        body = {"data": {"yes": True}}
        for origin in (self.public + ".evil.example", self.public + "/", self.public + "0", "null",
                       self.public.replace("http://", "https://"), "http://localhost:%d" % self.port):
            self.assertEqual(self.write("POST", "/poll/api/answers", session, body, origin=origin)[0], 403, origin)
        self.assertEqual(self.write("POST", "/poll/api/answers", session, body, origin=self.public.upper().replace("HTTP", "http"))[0], 201)

    def test_the_configured_admin_may_remove_anything(self):
        bram, _ = self.sign_in({"id": "1", "username": "Bram"})
        admin, _ = self.sign_in({"id": "900", "username": "Keeper"})
        impostor, _ = self.sign_in({"id": "9000", "username": "Keeper"})
        made = self.write("POST", "/poll/api/answers", bram, {"data": {"yes": True}})[1]
        self.assertEqual(self.write("DELETE", "/poll/api/answers/" + made["id"], impostor)[0], 403)
        self.assertEqual(self.write("DELETE", "/poll/api/answers/" + made["id"], admin)[0], 200)

    def test_signing_out_ends_the_session_everywhere_it_was_copied(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.assertEqual(self.write("POST", "/_host/logout", session, origin="https://evil.example")[0], 403)
        self.assertIsNotNone(self.state(session)[1]["me"])
        status, _, body = self.request("POST", "/_host/logout", None, {"Cookie": session, "Origin": self.public})
        self.assertEqual((status, json.loads(body)), (200, {"signed_out": True}))
        self.assertIsNone(self.state(session)[1]["me"])
        self.assertEqual(self.get("/_host/logout")[0], 405)

    def test_nothing_secret_is_logged(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        joined = "\n".join(self.logged)
        self.assertIn("signed in: u_", joined)
        self.assertNotIn(SECRET, joined)
        self.assertNotIn(session.split("=", 1)[1], joined)
        self.assertNotIn("code-", joined)
        self.assertNotIn("tok-", joined)


class GitHubTests(SignInCase):
    provider_name = "github"

    def setUp(self):
        super().setUp()
        self.host.providers = {"github": dict(signin.PRESETS["github"],
            name="github", client_id="client-1", client_secret=SECRET,
            token_url=self.fake.url + "/login/oauth/access_token",
            userinfo_url=self.fake.url + "/user")}

    def test_sign_in_requests_no_extra_scope_and_keeps_pkce(self):
        location, _, _ = self.start()
        self.assertTrue(location.startswith("https://github.com/login/oauth/authorize?"))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query, keep_blank_values=True))
        self.assertEqual(query["scope"], "")
        self.assertEqual(query["redirect_uri"], self.public + "/_host/callback/github")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(len(query["code_challenge"]), 43)
        with mock.patch.object(signin, "_fetch_json", wraps=signin._fetch_json) as fetch:
            session, _ = self.sign_in({"id": 123456, "name": "Bram", "login": "bram"})
        self.assertEqual(self.state(session)[1]["me"]["name"], "Bram")
        token_request, profile_request = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(token_request.get_header("Accept"), "application/json")
        self.assertEqual(profile_request.get_header("User-agent"), "corkboard")
        self.assertTrue(profile_request.get_header("Authorization").startswith("Bearer "))
        self.assertTrue(self.fake.token_requests[-1]["code_verifier"])

    def test_login_is_a_fallback_and_renaming_keeps_the_same_account(self):
        session, _ = self.sign_in({"id": 123456, "name": None, "login": "bram"})
        first = self.state(session)[1]["me"]
        self.assertEqual(first["name"], "bram")
        session, _ = self.sign_in({"id": 123456, "name": "  ", "login": "new-login"})
        second = self.state(session)[1]["me"]
        self.assertEqual(second["name"], "new-login")
        self.assertEqual(first["id"], second["id"])


class RefusalTests(SignInCase):
    def callback(self, params, note=None):
        return self.get("/_host/callback/fake?" + urllib.parse.urlencode(params), note)

    def refused(self, params, note):
        before = len(self.fake.token_requests)
        status, headers, body = self.callback(params, note)
        self.assertEqual(status, 400, body)
        self.assertNotIn("cb_session", headers.get("set-cookie", ""))
        self.assertEqual(len(self.fake.token_requests), before, "the provider must not be called")
        return body

    def test_a_return_without_the_matching_note_is_refused_before_any_outbound_call(self):
        location, note, _ = self.start()
        code, query = self.fake.approve(location, {"id": "1", "username": "x"})
        good = {"code": code, "state": query["state"]}
        self.refused(good, None)
        self.refused(dict(good, state="someone-elses-state"), note)
        self.refused({"code": code}, note)
        self.refused({"state": query["state"]}, note)
        self.refused(dict(good, code=""), note)
        other_location, other_note, _ = self.start()
        self.refused(good, other_note)
        name, value = note.split("=", 1)
        payload, signature = value.split(".")
        self.refused(good, name + "=" + payload + "." + "0" * 64)
        self.refused(good, name + "=" + payload)
        forged = base64.urlsafe_b64encode(json.dumps(
            {"p": "fake", "s": query["state"], "v": "v", "n": "/"}).encode()).rstrip(b"=").decode()
        self.refused(good, name + "=" + forged + "." + signature)
        self.assertEqual(self.callback(good, note)[0], 303)  # the real one still works after all that

    def test_a_note_made_with_another_key_is_refused(self):
        location, note, _ = self.start()
        code, query = self.fake.approve(location, {"id": "1", "username": "x"})
        self.host.key = b"k" * 32
        self.refused({"code": code, "state": query["state"]}, note)

    def test_cancelling_at_the_provider(self):
        _, note, _ = self.start()
        body = self.refused({"error": "access_denied", "state": "x"}, note)
        self.assertIn(b"cancelled", body)

    def test_a_code_cannot_be_used_twice(self):
        location, note, _ = self.start()
        code, query = self.fake.approve(location, {"id": "1", "username": "x"})
        params = {"code": code, "state": query["state"]}
        self.assertEqual(self.callback(params, note)[0], 303)
        status, headers, _ = self.callback(params, note)
        self.assertEqual(status, 400)
        self.assertNotIn("cb_session", headers.get("set-cookie", ""))

    def test_a_misbehaving_provider_never_signs_anyone_in(self):
        loads = json.loads

        def shallow(text, *args, **options):
            # How deep is too deep differs between Pythons, and some read all that fits in a reply.
            if isinstance(text, str) and text.count("[") > 1000:
                raise RecursionError
            return loads(text, *args, **options)

        self.enterContext(mock.patch("json.loads", shallow))
        for failure in ("token-redirect", "token-garbage", "token-huge", "profile-redirect", "profile-deep"):
            self.fake.fail = failure
            location, note, _ = self.start()
            code, query = self.fake.approve(location, {"id": "1", "username": "x"})
            status, headers, body = self.callback({"code": code, "state": query["state"]}, note)
            self.assertEqual(status, 400, failure)
            self.assertNotIn("cb_session", headers.get("set-cookie", ""), failure)
            self.assertNotIn(b"Traceback", body)
        self.fake.fail = None
        for profile in ({}, {"id": None}, {"id": True}, {"id": {"a": 1}}, {"id": ""}, {"id": "a b"}, {"id": "x" * 101}):
            location, note, _ = self.start()
            code, query = self.fake.approve(location, profile)
            self.assertEqual(self.callback({"code": code, "state": query["state"]}, note)[0], 400, profile)

    def test_the_way_back_can_only_be_a_path_on_this_host(self):
        for bad in ("https://evil.example/", "//evil.example", "/\\evil.example", "javascript:alert(1)",
                    "poll/", "/poll/\r\nSet-Cookie: x=1", "/" + "a" * 300):
            _, headers = self.sign_in({"id": "1", "username": "x"}, next_path=bad)
            self.assertEqual(headers["location"], "/", bad)
        self.assertEqual(self.sign_in({"id": "1", "username": "x"}, next_path="/board/")[1]["location"], "/board/")

    def test_the_way_back_keeps_the_part_after_the_hash(self):
        # The client script sends the address in view, its "#" part included,
        # so a visitor returns to the very page they left.
        back = "/board/#/2026-12-06"
        self.assertEqual(self.sign_in({"id": "1", "username": "x"}, next_path=back)[1]["location"], back)

    def test_unknown_providers_and_methods(self):
        self.assertEqual(self.get("/_host/login/nope")[0], 404)
        self.assertEqual(self.get("/_host/callback/nope?code=x&state=y")[0], 404)
        self.assertEqual(self.request("POST", "/_host/login/fake", "x")[0], 405)
        self.assertEqual(self.request("POST", "/_host/callback/fake", "x")[0], 405)

    def test_forged_and_expired_sessions_are_nobody(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        for cookie in ("cb_session=", "cb_session=guess", "cb_session=" + "a" * 5000, "cb_session=é".encode().decode("latin-1")):
            self.assertIsNone(self.state(cookie)[1]["me"], cookie[:30])
        import datetime
        self.host.accounts._clock = lambda: datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=31)
        self.assertIsNone(self.state(session)[1]["me"])

    def test_the_session_file_holds_no_usable_token(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        with open(os.path.join(self.data, "host.db"), "rb") as handle:
            self.assertNotIn(session.split("=", 1)[1].encode(), handle.read())


class SlowProviderTests(SignInCase):
    host_options = {"read_deadline": 0.3}

    def test_a_slow_provider_is_waited_for_past_the_request_deadline(self):
        self.fake.delay = 0.8
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.assertEqual(self.state(session)[1]["me"]["name"], "Bram")


class GrantTests(SignInCase):
    def enter(self, cookie=None):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = cookie
        reply = self.request("POST", "/_host/enter/board", urllib.parse.urlencode({"code": CODE}), headers)
        return reply[1]["set-cookie"].split(";", 1)[0]

    def test_the_code_follows_the_person_to_another_device(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        self.assertEqual(self.state(session, "board")[0], 401)
        access = self.enter()
        self.assertEqual(self.state(session + "; " + access, "board")[0], 200)  # this visit lists the person
        status, headers, body = self.get("/board/", session)  # a new device: session only
        self.assertEqual(status, 200)
        self.assertNotIn(b"Access code needed", body)
        self.assertNotIn("set-cookie", headers)  # the list is asked each time; the browser is handed nothing
        self.assertEqual(self.state(session, "board")[0], 200)

    def test_a_grant_is_per_person_and_per_pin(self):
        bram, _ = self.sign_in({"id": "1", "username": "Bram"})
        odo, _ = self.sign_in({"id": "2", "username": "Odo"})
        self.get("/board/", bram + "; " + self.enter())
        self.assertEqual(self.state(odo, "board")[0], 401)
        write_app(self.apps, "other", dict(BOARD, title="Other board"))  # same code, another pin
        self.assertEqual(self.state(bram, "other")[0], 401)

    def test_one_person_can_hold_grants_for_several_pins(self):
        write_app(self.apps, "second", dict(BOARD, title="Second board", code="second-code"))
        write_app(self.apps, "third", dict(BOARD, title="Third board", code="third-code"))
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for pin, code in (("board", CODE), ("second", "second-code"), ("third", "third-code")):
            access = self.request("POST", "/_host/enter/" + pin, urllib.parse.urlencode({"code": code}),
                                  form)[1]["set-cookie"].split(";", 1)[0]
            self.get("/%s/" % pin, session + "; " + access)
        for pin in ("board", "second", "third"):
            self.assertEqual(self.state(session, pin)[0], 200, pin)

    def test_changing_the_code_keeps_people_and_turns_away_browsers(self):
        session, _ = self.sign_in({"id": "1", "username": "Bram"})
        access = self.enter()
        self.get("/board/", session + "; " + access)
        self.assertEqual(self.state(session, "board")[0], 200)
        write_app(self.apps, "board", dict(BOARD, code="a-brand-new-code"))
        self.assertEqual(self.state(session, "board")[0], 200)
        self.assertNotIn(b"Access code needed", self.get("/board/", session)[2])
        self.assertEqual(self.state(access, "board")[0], 401)
        self.assertIn(b"Access code needed", self.get("/board/", access)[2])

    def test_signed_out_people_get_no_grant_and_the_prompt_offers_sign_in(self):
        self.get("/board/", self.enter())
        status, headers, body = self.get("/board/")
        self.assertIn(b"Access code needed", body)
        self.assertIn(b'href="/_host/login/fake?next=/board/"', body)
        self.assertIn(b"Fake &lt;Login&gt;", body)
        self.assertNotIn(b"<Login>", body)


class ConfigTests(TempDirCase):
    def load(self, config, secret="s3cret\n"):
        path = os.path.join(self.root, "host.json")
        with open(path, "w") as handle:
            handle.write(config if isinstance(config, str) else json.dumps(config))
        secrets_dir = os.path.join(self.root, "secrets")
        os.makedirs(os.path.join(secrets_dir, "providers"), exist_ok=True)
        for name in ("google", "discord", "github", "custom"):
            target = os.path.join(secrets_dir, "providers", name)
            if secret is None:
                if os.path.exists(target):
                    os.unlink(target)
            else:
                with open(target, "w") as handle:
                    handle.write(secret)
        return signin.load_config(path, secrets_dir)

    def refuse(self, config, fragment, **kwargs):
        with self.assertRaises(signin.ConfigError) as caught:
            self.load(config, **kwargs)
        self.assertIn(fragment, str(caught.exception))

    def test_presets_need_only_a_client_id(self):
        config = self.load({"public_url": "https://board.example/", "admins": ["google:1"],
                            "providers": {"google": {"client_id": "abc"}, "discord": {"client_id": "def"}}})
        self.assertEqual(config["public_url"], "https://board.example")
        self.assertEqual(config["providers"]["google"]["client_secret"], "s3cret")
        self.assertEqual(config["providers"]["discord"]["scope"], "identify")
        self.assertTrue(config["providers"]["google"]["token_url"].startswith("https://"))

    def test_refusals(self):
        good = {"public_url": "https://board.example", "providers": {"google": {"client_id": "abc"}}}
        self.refuse("{", "valid JSON")
        self.refuse(dict(good, extra=1), "only")
        self.refuse(dict(good, public_url="http://board.example"), "https")
        self.refuse(dict(good, public_url="https://board.example/sub"), "path")
        self.refuse(dict(good, admins=["nobody"]), "admins")
        self.refuse(dict(good, providers={"google": {}}), "client_id")
        self.refuse(dict(good, providers={"google": {"client_id": "a", "secret": "x"}}), "secret")
        self.refuse(dict(good, providers={"custom": {"client_id": "a"}}), "required")
        self.refuse(dict(good, providers={"google": {"client_id": "a", "token_url": "http://evil.example/t"}}), "https")
        self.refuse(good, "client secret", secret=None)
        self.refuse(good, "empty", secret="  \n")

    def test_public_url_refuses_what_would_leak_or_break_an_address(self):
        """public_url is published in /_host/pins.json and prefixed to every pin's
        address: it is an origin and nothing more."""
        good = {"public_url": "https://board.example", "providers": {"google": {"client_id": "abc"}}}
        for bad in ("https://owner:hunter2@board.example", "https://hunter2@board.example",
                    "https://:hunter2@board.example", "https://board.example?token=hunter2",
                    "https://board.example/?token=hunter2", "https://board.example?",
                    "https://board.example#frag", "https://board.example/#",
                    "https://board.example/#frag"):
            with self.subTest(bad=bad):
                with self.assertRaises(signin.ConfigError) as caught:
                    self.load(dict(good, public_url=bad))
                self.assertIn("public_url", str(caught.exception))
                self.assertNotIn("hunter2", str(caught.exception))
        longest = "https://" + "a" * 247  # 255 characters
        self.assertEqual(len(longest), 255)
        self.assertEqual(self.load(dict(good, public_url=longest))["public_url"], longest)
        with self.assertRaises(signin.ConfigError) as caught:
            self.load(dict(good, public_url=longest + "a"))
        self.assertIn("255", str(caught.exception))

    def test_provider_addresses_may_still_carry_queries(self):
        config = self.load({"public_url": "https://board.example", "providers": {"google": {
            "client_id": "abc", "authorize_url": "https://idp.example/auth?tenant=1"}}})
        self.assertEqual(config["providers"]["google"]["authorize_url"], "https://idp.example/auth?tenant=1")

    def test_github_needs_only_a_client_id_and_secret(self):
        config = self.load({"public_url": "https://board.example", "providers": {
            "github": {"client_id": "github-client"}}})
        provider = config["providers"]["github"]
        self.assertEqual(provider["authorize_url"], "https://github.com/login/oauth/authorize")
        self.assertEqual(provider["token_url"], "https://github.com/login/oauth/access_token")
        self.assertEqual(provider["userinfo_url"], "https://api.github.com/user")
        self.assertEqual(provider["scope"], "")
        self.assertEqual(provider["client_secret"], "s3cret")

    def test_github_refuses_missing_secrets_and_nontext_scopes(self):
        good = {"public_url": "https://board.example", "providers": {"github": {"client_id": "abc"}}}
        self.refuse(good, "client secret", secret=None)
        self.refuse(good, "empty", secret="  \n")
        for scope in (None, [], 1):
            with self.subTest(scope=scope):
                self.refuse(dict(good, providers={"github": {"client_id": "abc", "scope": scope}}), "scope")


if __name__ == "__main__":
    import unittest
    unittest.main()
