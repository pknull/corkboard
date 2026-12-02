"""host.json's listing_origins: the exact origins whose pages may read /_host/pins.json
from a visitor's browser. Absent or empty, the board sends no cross-origin header at all."""

import json
import os

from corkboard import signin
from corkboard.__main__ import listening_line
from corkboard.server import Host
from tests.support import TempDirCase

GOOD = {"public_url": "https://board.example", "providers": {"google": {"client_id": "abc"}}}


class ConfigTests(TempDirCase):
    def load(self, config, secret="s3cret\n"):
        path = os.path.join(self.root, "host.json")
        with open(path, "w") as handle:
            handle.write(config if isinstance(config, str) else json.dumps(config))
        secrets_dir = os.path.join(self.root, "secrets")
        os.makedirs(os.path.join(secrets_dir, "providers"), exist_ok=True)
        with open(os.path.join(secrets_dir, "providers", "google"), "w") as handle:
            handle.write(secret)
        return signin.load_config(path, secrets_dir)

    def origins(self, value):
        return self.load(dict(GOOD, listing_origins=value))["listing_origins"]

    def refuse(self, value, fragment="listing_origins"):
        with self.assertRaises(signin.ConfigError) as caught:
            self.origins(value)
        message = str(caught.exception)
        self.assertIn(fragment, message)
        self.assertIn("listing_origins", message)
        return message

    def test_without_the_key_there_are_no_origins(self):
        self.assertEqual(self.load(GOOD)["listing_origins"], [])

    def test_an_empty_list_is_no_origins(self):
        self.assertEqual(self.origins([]), [])

    def test_good_origins_are_kept_in_the_order_written(self):
        good = ["https://example.org", "https://example.net:8443", "https://a.b-c.example.org",
                "http://localhost", "http://localhost:8000", "http://127.0.0.1:9000",
                "http://[::1]:9000", "https://[2001:db8::1]"]
        self.assertEqual(self.origins(good), good)
        more = ["https://192.0.2.7:65535", "https://example.org:1", "https://x"]
        self.assertEqual(self.origins(more), more)

    def test_scheme_and_host_are_written_in_lower_case_once(self):
        self.assertEqual(self.origins(["HTTPS://Example.ORG:8443", "Http://LOCALHOST:3000"]),
                         ["https://example.org:8443", "http://localhost:3000"])

    def test_up_to_eight_origins_of_up_to_255_characters(self):
        eight = [f"https://site{n}.example.org" for n in range(8)]
        self.assertEqual(self.origins(eight), eight)
        self.refuse(eight + ["https://site8.example.org"], "at most 8")
        longest = "https://" + "a" * 247
        self.assertEqual(len(longest), 255)
        self.assertEqual(self.origins([longest]), [longest])
        self.refuse([longest + "a"], "255")

    def test_not_a_list_is_refused(self):
        for value in ("https://example.org", None, {}, {"https://example.org": 1}, 5, True):
            with self.subTest(value=value):
                self.refuse(value, "must be a list")

    def test_an_entry_that_is_not_text_is_refused(self):
        for entry in (None, 5, True, [], {}, ["https://example.org"]):
            with self.subTest(entry=entry):
                self.refuse([entry])

    def test_each_kind_of_bad_entry_is_refused_naming_the_key_and_not_repeating_the_value(self):
        bad = [
            "", " ", "null", "NULL", "*", "https://*", "https://*.example.org", "*.example.org", "https://example.*",
            "example.org", "//example.org", "https://", "https:/example.org", "https:example.org",
            "ftp://example.org", "wss://example.org", "file:///etc/passwd", "javascript:alert(1)",
            "https://example.org/", "https://example.org//", "https://example.org/path",
            "https://example.org/?x=hunter2", "https://example.org?x=hunter2", "https://example.org#hunter2",
            "https://example.org/#hunter2", "https://user:hunter2@example.org", "https://hunter2@example.org",
            "https://:hunter2@example.org", "https://example.org@evil.test", "https://example.org\\@evil.test",
            "https://example.org;hunter2",
            "http://example.org", "http://localhost.example.org", "http://127.0.0.2", "http://[::2]",
            "http://example.org:8000", "http://127.0.0.1.example.org", "http://localhost.", "http://0.0.0.0",
            "https://example.org:", "https://example.org:0", "https://example.org:65536", "https://example.org:99999",
            "https://example.org:123456", "https://example.org:08080", "https://example.org:80a",
            "https://example.org:-1", "https://example.org:443", "http://localhost:80", "https://example.org:80:80",
            "https://example.org.", "https://.example.org", "https://example..org", "https://-example.org",
            "https://example-.org", "https://exa_mple.org", "https://exa mple.org", "https://example.org ",
            " https://example.org", "https://example.org\n", "\thttps://example.org", "https://example.org\x00",
            "https://example.org\r\nX: y", "https://exämple.org", "https://example.orgK",
            "https://exKmple.org", "https://ｅxample.org", "https://example.org​",
            "https://example。org",
            "https://[::1", "https://::1]", "https://[::1]]", "https://[]", "https://[fe80::1%25eth0]",
            "https://[2001:0db8::1]", "https://[2001:db8::g]", "https://[::ffff:1.2.3.4]", "https://[::1]x",
            "https://example.org,https://example.net", "https://example.org https://example.net",
            "https://example.org, https://example.net",
        ]
        for entry in bad:
            with self.subTest(entry=entry):
                message = self.refuse([entry])
                self.assertNotIn("hunter2", message)
                if len(entry.strip()) > 18:
                    self.assertNotIn(entry, message)
        # With a good entry before it, the message says which one, never what it holds.
        message = self.refuse(["https://example.org", "https://example.net/hunter2"], "entry 2")
        self.assertNotIn("hunter2", message)
        self.assertNotIn("example.net", message)

    def test_an_entry_over_255_characters_is_refused_without_being_repeated(self):
        message = self.refuse(["https://" + "hunter2" * 40 + ".example.org"], "255")
        self.assertNotIn("hunter2", message)

    def test_http_is_for_a_local_address_only_and_https_is_for_any(self):
        self.refuse(["http://example.org"], "http")
        for local in ("http://localhost:1", "http://127.0.0.1", "http://[::1]:8080"):
            self.assertEqual(self.origins([local]), [local])

    def test_the_default_port_is_refused_because_a_browser_never_sends_it(self):
        self.refuse(["https://example.org:443"], "port")
        self.refuse(["http://localhost:80"], "port")
        self.assertEqual(self.origins(["https://example.org:80", "http://localhost:443"]),
                         ["https://example.org:80", "http://localhost:443"])

    def test_a_repeat_is_refused_even_when_only_the_case_differs(self):
        self.refuse(["https://example.org", "https://example.org"], "entry 2")
        self.refuse(["https://example.org", "HTTPS://EXAMPLE.ORG"], "entry 2")

    def test_the_other_keys_still_work_and_unknown_keys_are_still_refused(self):
        config = self.load(dict(GOOD, admins=["google:1"], listing_origins=["https://example.org"]))
        self.assertEqual(config["admins"], ["google:1"])
        self.assertEqual(config["public_url"], "https://board.example")
        with self.assertRaises(signin.ConfigError):
            self.load(dict(GOOD, listing_origin=["https://example.org"]))


class HostTests(TempDirCase):
    def host(self, **config):
        return Host(self.apps, self.data, log=lambda line: None,
                    config=dict({"public_url": "https://board.example", "admins": [], "providers": {}}, **config))

    def test_the_host_holds_the_origins_it_was_given_and_none_without_the_key(self):
        self.assertEqual(self.host(listing_origins=["https://example.org", "http://localhost:8000"]).listing_origins,
                         ("https://example.org", "http://localhost:8000"))
        self.assertEqual(self.host().listing_origins, ())
        self.assertEqual(self.host(listing_origins=[]).listing_origins, ())
        self.assertEqual(Host(self.apps, self.data, log=lambda line: None).listing_origins, ())


class StartLineTests(TempDirCase):
    def test_the_start_line_is_what_it_was_without_origins(self):
        self.assertEqual(listening_line("127.0.0.1", 8080, ["google"], ()),
                         "corkboard listening on 127.0.0.1:8080; sign-in through: google")
        self.assertEqual(listening_line("0.0.0.0", 9, [], ()),
                         "corkboard listening on 0.0.0.0:9; sign-in through: nobody (no --config)")

    def test_the_start_line_names_the_origins_that_may_read_the_listing(self):
        line = listening_line("127.0.0.1", 8080, ["discord", "google"],
                              ("https://example.org", "http://localhost:3000"))
        self.assertEqual(line, "corkboard listening on 127.0.0.1:8080; sign-in through: discord, google; "
                               "listing readable from: https://example.org, http://localhost:3000")


if __name__ == "__main__":
    import unittest
    unittest.main()
