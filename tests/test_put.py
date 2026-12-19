"""Publishing a pin: packing a folder here and placing it on a board, whole."""

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tarfile
from types import SimpleNamespace
from unittest import mock

from corkboard import apps, put
from corkboard.__main__ import main
from tests.support import TempDirCase, write_app

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAND_IN = "a-stand-in-code"
PAGE = "<h1>first</h1>"
SOURCE = "author@desk.example:/pins/night-poll"


def archive(members):
    """A .tar.gz stream of {name: text | tarfile.TarInfo}."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, content in members.items():
            if isinstance(content, tarfile.TarInfo):
                tar.addfile(content)
                continue
            data = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(data))
    raw.seek(0)
    return raw


def pin(manifest=None, page=PAGE, **extra):
    members = {"app.json": json.dumps(manifest or {"title": "T"}), "www/index.html": page}
    members.update(extra)
    return archive(members)


class BoardCase(TempDirCase):
    def setUp(self):
        super().setUp()
        self.board = self.root  # TempDirCase made apps/ and data/ in it
        self.said = []

    def place(self, stream, name="notes", **options):
        return put.place(self.board, name, stream, say=self.said.append, **options)

    def live(self, name="notes", rel="www/index.html"):
        with open(os.path.join(self.apps, name, rel), encoding="utf-8") as handle:
            return handle.read()

    def manifest(self, name="notes"):
        return json.loads(self.live(name, "app.json"))

    def listing(self, folder):
        path = os.path.join(self.board, folder)
        return sorted(os.listdir(path)) if os.path.isdir(path) else []


class PlaceTests(BoardCase):
    def test_a_new_pin_is_placed_whole_and_loads(self):
        self.place(pin())
        self.assertEqual(self.live(), PAGE)
        self.assertIsNone(apps.load("notes", os.path.join(self.apps, "notes"), lambda line: None).error)
        self.assertEqual(self.listing("apps.staging"), [])
        self.assertEqual(self.listing("apps.replaced"), [])
        self.assertTrue(any("placed notes" in line for line in self.said))

    def test_a_protocol_one_archive_can_still_be_placed(self):
        self.assertEqual(put.PROTOCOL, "2")
        with mock.patch("sys.stdin", SimpleNamespace(buffer=pin())), contextlib.redirect_stdout(io.StringIO()):
            status = main(["place", "--protocol", "1", "notes", self.board])
        self.assertEqual(status, 0)
        self.assertEqual(self.live(), PAGE)
        self.assertNotIn("source", self.manifest())

    def test_replacing_keeps_the_version_it_replaced(self):
        self.place(pin(), stamp="t1")
        self.place(pin(page="<h1>second</h1>"), stamp="t2")
        self.assertEqual(self.live(), "<h1>second</h1>")
        self.assertEqual(self.listing("apps.replaced"), ["notes.t2"])
        with open(os.path.join(self.board, "apps.replaced", "notes.t2", "www", "index.html")) as handle:
            self.assertEqual(handle.read(), PAGE)
        self.assertTrue(any("apps.replaced/notes.t2" in line for line in self.said))

    def test_two_placements_in_one_second_do_not_collide(self):
        for _ in range(3):
            self.place(pin(), stamp="same")
        self.assertEqual(len(self.listing("apps.replaced")), 2)

    def test_a_folder_the_board_would_refuse_is_not_placed(self):
        self.place(pin())
        for bad in (pin({"title": "T", "raed": "public"}), pin({"title": "T", "sandbox": True, "write": "signin"}),
                    archive({"www/index.html": PAGE}), archive({"app.json": "{"}), archive({})):
            with self.assertRaises(put.Refused):
                self.place(bad)
        self.assertEqual(self.live(), PAGE)
        self.assertEqual(self.listing("apps.staging"), [])
        self.assertEqual(self.listing("apps.replaced"), [])

    def test_a_refusal_says_why(self):
        with self.assertRaises(put.Refused) as caught:
            self.place(pin({"title": "T", "raed": "public"}))
        self.assertIn("raed", str(caught.exception))

    def test_names_and_boards_that_cannot_be_are_refused(self):
        for name in ("Notes", "../notes", "", "a/b", ".hidden"):
            with self.assertRaises(put.Refused):
                self.place(pin(), name=name)
        with self.assertRaises(put.Refused):
            put.place(os.path.join(self.root, "nowhere"), "notes", pin(), say=self.said.append)
        self.assertEqual(self.listing("apps"), [])

    def test_an_archive_cannot_write_outside_its_pin(self):
        outside = os.path.join(self.root, "evil.txt")
        link = tarfile.TarInfo("www/link")
        link.type, link.linkname = tarfile.SYMTYPE, outside
        hard = tarfile.TarInfo("www/hard")
        hard.type, hard.linkname = tarfile.LNKTYPE, "app.json"
        device = tarfile.TarInfo("www/device")
        device.type = tarfile.CHRTYPE
        for extra in ({"../evil.txt": "x"}, {outside: "x"}, {"www/../../evil.txt": "x"},
                      {"www/link": link}, {"www/hard": hard}, {"www/device": device}):
            with self.assertRaises(put.Refused, msg=str(extra)):
                self.place(pin(**extra))
        self.assertFalse(os.path.exists(outside))
        self.assertEqual(self.listing("apps"), [])
        self.assertEqual(self.listing("apps.staging"), [])

    def test_an_endless_archive_is_cut_off(self):
        with mock.patch.object(put, "MAX_MEMBERS", 5):
            with self.assertRaises(put.Refused):
                self.place(pin(**{f"www/f{n}.txt": "x" for n in range(6)}))
        with mock.patch.object(put, "MAX_BYTES", 100):
            with self.assertRaises(put.Refused):
                self.place(pin(page="x" * 200))
        self.assertEqual(self.listing("apps.staging"), [])

    def test_what_is_placed_can_be_read_as_the_pin_folder_can(self):
        for mode, folders, files in ((0o750, 0o750, 0o640), (0o755, 0o755, 0o644), (0o700, 0o700, 0o600)):
            os.chmod(self.apps, mode)
            self.place(pin(**{"www/sub/deep.txt": "x"}))
            root = os.path.join(self.apps, "notes")
            for path, want in ((root, folders), (os.path.join(root, "www", "sub"), folders),
                               (os.path.join(root, "app.json"), files),
                               (os.path.join(root, "www", "sub", "deep.txt"), files)):
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o777, want, (oct(mode), path))


class CodeTests(BoardCase):
    CODED = {"title": "T", "read": "code", "code": STAND_IN}

    def test_a_first_placement_makes_the_code_on_the_board_and_never_says_it(self):
        self.place(pin(self.CODED))
        code = self.manifest()["code"]
        self.assertNotEqual(code, STAND_IN)
        self.assertGreaterEqual(len(code), 16)
        self.assertFalse(any(code in line for line in self.said))
        self.assertTrue(any("new" in line and "code" in line for line in self.said))
        self.assertIsNone(apps.load("notes", os.path.join(self.apps, "notes"), lambda line: None).error)

    def test_placing_again_keeps_the_code_the_board_holds(self):
        self.place(pin(self.CODED))
        code = self.manifest()["code"]
        self.place(pin(dict(self.CODED, code="another-stand-in"), page="<h1>second</h1>"))
        self.assertEqual(self.manifest()["code"], code)
        self.assertEqual(self.live(), "<h1>second</h1>")
        self.assertFalse(any(code in line for line in self.said))

    def test_a_new_code_only_when_asked(self):
        self.place(pin(self.CODED))
        code = self.manifest()["code"]
        self.place(pin(self.CODED), new_code=True)
        self.assertNotIn(self.manifest()["code"], (code, STAND_IN))

    def test_a_pin_that_gains_a_code_gets_a_fresh_one(self):
        self.place(pin())
        self.place(pin(self.CODED))
        self.assertNotEqual(self.manifest()["code"], STAND_IN)

    def test_a_new_code_for_a_pin_without_one_is_refused(self):
        with self.assertRaises(put.Refused):
            self.place(pin(), new_code=True)
        self.assertEqual(self.listing("apps"), [])


class PutTests(BoardCase):
    def setUp(self):
        super().setUp()
        self.user = self.enterContext(mock.patch("getpass.getuser", return_value="author"))
        self.enterContext(mock.patch("socket.gethostname", return_value="desk.example"))
        self.source = os.path.join(self.root, "source")
        self.folder = write_app(self.source, "notes", {"title": "T"}, {
            "index.html": PAGE, "sub/deep.txt": "deep", ".secret": "hidden", "sub/.also": "hidden"})
        with open(os.path.join(self.folder, "notes-to-self.txt"), "w") as handle:
            handle.write("not part of the pin")
        os.makedirs(os.path.join(self.folder, ".git"))
        with open(os.path.join(self.folder, ".git", "config"), "w") as handle:
            handle.write("not part of the pin")

    def run_put(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}, clear=False):
            if env is None:
                os.environ.pop("CORKBOARD_BOARD", None)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = main(["put", *argv])
        return status, out.getvalue(), err.getvalue()

    def test_put_checks_packs_and_places_on_a_board_on_this_machine(self):
        status, out, err = self.run_put(self.folder, "--to", self.board)
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(self.live(), PAGE)
        self.assertEqual(self.live(rel="www/sub/deep.txt"), "deep")
        self.assertIn("placed notes", out)

    def test_put_fills_in_the_source_only_in_the_archive(self):
        original = b'\xef\xbb\xbf{ "title": "T" }\r\n'
        path = Path(self.folder, "app.json")
        path.write_bytes(original)
        stamp = path.stat().st_mtime_ns
        here = os.path.relpath(self.folder)
        status, out, err = self.run_put(here, "--to", self.board)
        self.assertEqual((status, err), (0, ""))
        expected = f"author@desk.example:{self.folder}"
        self.assertEqual(self.manifest()["source"], expected)
        self.assertIn('\n  "source": ', self.live(rel="app.json"))  # the owner reads this file on the board
        self.assertEqual([line for line in out.splitlines() if line.startswith("source:")], [f"source: {expected}"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.stat().st_mtime_ns, stamp)

    def test_a_manifest_with_a_source_is_sent_byte_for_byte(self):
        original = ('\ufeff{ "title" : "T", "source" : "' + SOURCE + '" }\r\n').encode()
        path = Path(self.folder, "app.json")
        path.write_bytes(original)
        status, out, err = self.run_put(self.folder, "--to", self.board)
        self.assertEqual((status, err), (0, ""))
        self.assertIn(f"source: {SOURCE}\n", out)
        self.assertEqual(Path(self.apps, "notes", "app.json").read_bytes(), original)
        self.assertEqual(path.read_bytes(), original)
        self.user.assert_not_called()

    def test_put_without_a_usable_source_still_publishes(self):
        path = Path(self.folder, "app.json")
        original = path.read_bytes()
        for side_effect, user in ((OSError("no user"), None), (None, ""),
                                  (None, "bad\nname"), (None, "bad\udcffname"), (None, "x" * 1024)):
            with self.subTest(user_length=len(user or "")):
                self.user.side_effect, self.user.return_value = side_effect, user
                status, out, err = self.run_put(self.folder, "--to", self.board)
                self.assertEqual((status, err), (0, ""))
                self.assertIn("source: not recorded", out)
                self.assertEqual(Path(self.apps, "notes", "app.json").read_bytes(), original)
                self.assertEqual(path.read_bytes(), original)

    def test_put_records_a_source_even_when_the_board_keeps_its_code(self):
        self.place(archive({"app.json": "\ufeff" + json.dumps(CodeTests.CODED), "www/index.html": PAGE}))
        code = self.manifest()["code"]
        path = Path(self.folder, "app.json")
        original = dict(CodeTests.CODED, code="another-stand-in")
        path.write_text(json.dumps(original), encoding="utf-8")
        status, out, err = self.run_put(self.folder, "--to", self.board)
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(self.manifest()["source"], f"author@desk.example:{self.folder}")
        self.assertEqual(self.manifest()["code"], code)
        self.assertNotIn(code, out)
        self.assertEqual(json.loads(path.read_bytes()), original)

    def test_a_generated_source_does_not_crowd_out_the_held_code(self):
        code = "x" * 128
        held = json.dumps(dict(CodeTests.CODED, code=code), indent=2) + "\n"
        write_app(self.apps, "notes", "\ufeff" + held)
        Path(self.folder, "app.json").write_text(json.dumps(CodeTests.CODED), encoding="utf-8")
        with mock.patch.object(apps, "MAX_MANIFEST_BYTES", len(held.encode()) + 3):
            status, out, err = self.run_put(self.folder, "--to", self.board)
        self.assertEqual((status, err), (0, ""))
        self.assertIn("source: not recorded", out)
        self.assertEqual(self.manifest()["code"], code)
        self.assertNotIn("source", self.manifest())

    def test_only_the_manifest_and_the_pages_are_sent(self):
        self.run_put(self.folder, "--to", self.board)
        placed = os.path.join(self.apps, "notes")
        self.assertEqual(sorted(os.listdir(placed)), ["app.json", "www"])
        self.assertEqual(sorted(os.listdir(os.path.join(placed, "www"))), ["index.html", "sub"])
        self.assertEqual(os.listdir(os.path.join(placed, "www", "sub")), ["deep.txt"])

    def test_the_board_comes_from_the_environment_when_not_given(self):
        status, _, err = self.run_put(self.folder)
        self.assertEqual(status, 2)
        self.assertIn("CORKBOARD_BOARD", err)
        self.assertEqual(self.listing("apps"), [])
        status, _, _ = self.run_put(self.folder, env={"CORKBOARD_BOARD": self.board})
        self.assertEqual(status, 0)
        self.assertEqual(self.live(), PAGE)

    def test_a_folder_that_fails_the_check_is_not_sent(self):
        with open(os.path.join(self.folder, "app.json"), "w") as handle:
            handle.write('{"title": "T", "raed": "x"}')
        status, _, err = self.run_put(self.folder, "--to", self.board)
        self.assertEqual(status, 1)
        self.assertIn("raed", err)
        self.assertEqual(self.listing("apps"), [])

    def test_another_name_for_the_pin(self):
        self.assertEqual(self.run_put(self.folder, "--to", self.board, "--name", "elsewhere")[0], 0)
        self.assertEqual(self.live("elsewhere"), PAGE)

    def test_what_a_board_can_be(self):
        self.assertEqual(put.parse_board("/srv/board"), (None, "/srv/board"))
        self.assertEqual(put.parse_board("box:/srv/board"), ("box", "/srv/board"))
        self.assertEqual(put.parse_board("me@box.example:/srv/b-1/x_y"), ("me@box.example", "/srv/b-1/x_y"))
        for bad in ("", "relative/path", "box:relative", "-oProxyCommand=x:/srv", "-box:/srv", "-F:/srv", "box:/srv board", "box:/srv;id",
                    "box:/srv/$(id)", "a b:/srv", "box:/srv/../etc", "box:", ":/srv", "box:/srv\n"):
            with self.assertRaises(put.Refused, msg=repr(bad)):
                put.parse_board(bad)


class OverSshTests(PutTests):
    """A stand-in for ssh on this machine runs what a real one would run on the board."""

    def setUp(self):
        super().setUp()
        os.symlink(os.path.join(REPO, "corkboard"), os.path.join(self.board, "corkboard"))
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(self.bin)
        self.calls = os.path.join(self.root, "calls")
        self.fake_ssh('printf "%s\\n" "$@" >> "$CALLS"; while [ $# -gt 1 ]; do shift; done; exec sh -c "$1"')

    def fake_ssh(self, body):
        path = os.path.join(self.bin, "ssh")
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)

    def over_ssh(self, *argv):
        env = {"PATH": self.bin + os.pathsep + os.environ["PATH"], "CALLS": self.calls}
        return self.run_put(self.folder, "--to", "box:" + self.board, *argv, env=env)

    def test_the_folder_is_placed_by_the_boards_own_copy(self):
        status, out, err = self.over_ssh()
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(self.live(), PAGE)
        with open(self.calls) as handle:
            called = handle.read().split("\n")
        self.assertEqual(called[:3], ["-o", "BatchMode=yes", "box"])
        self.assertIn(f"PYTHONPATH={self.board}", called[3])
        self.assertIn(" place ", called[3])

    def test_a_new_code_is_asked_for_over_ssh_too(self):
        with open(os.path.join(self.folder, "app.json"), "w") as handle:
            json.dump({"title": "T", "read": "code", "code": STAND_IN}, handle)
        self.over_ssh()
        code = self.manifest()["code"]
        status, out, _ = self.over_ssh("--new-code")
        self.assertEqual(status, 0)
        self.assertNotIn(self.manifest()["code"], (code, STAND_IN))
        self.assertNotIn(code, out)

    def test_a_board_that_cannot_take_the_pin_is_reported(self):
        self.fake_ssh("cat >/dev/null; echo 'usage: corkboard [-h] --apps APPS' >&2; exit 2")
        status, _, err = self.over_ssh()
        self.assertNotEqual(status, 0)
        self.assertIn("could not take the pin", err)
        self.assertEqual(self.listing("apps"), [])

    def test_a_folder_that_fails_the_check_never_leaves_this_machine(self):
        with open(os.path.join(self.folder, "app.json"), "w") as handle:
            handle.write('{"title": "T", "raed": "x"}')
        self.assertEqual(self.over_ssh()[0], 1)
        self.assertFalse(os.path.exists(self.calls))

    def test_a_board_speaking_another_version_is_told_apart(self):
        with mock.patch.object(put, "PROTOCOL", "0"):
            status, _, err = self.over_ssh()
        self.assertEqual(status, put.WRONG_PROTOCOL)
        self.assertIn("differ", err)
        self.assertEqual(self.listing("apps"), [])

    def test_a_protocol_one_board_tells_the_sender_to_deploy_the_same_copy(self):
        self.fake_ssh('cat >/dev/null; case "$*" in *"--protocol 2"*) exit 3;; esac; exit 1')
        status, _, err = self.over_ssh()
        self.assertEqual(status, put.WRONG_PROTOCOL)
        self.assertIn("deploy the same one there", err)

    def test_a_board_refusal_comes_back_as_a_failure(self):
        os.chmod(self.apps, 0o500)
        self.addCleanup(os.chmod, self.apps, 0o700)
        status, _, err = self.over_ssh()
        self.assertNotEqual(status, 0)
        self.assertEqual(self.listing("apps"), [])


class SourceTests(BoardCase):
    def setUp(self):
        super().setUp()
        write_app(self.apps, "notes", "\ufeff" + json.dumps(dict(CodeTests.CODED, source=SOURCE)),
                  {"other.html": "no index"})
        write_app(self.apps, "older", CodeTests.CODED)
        write_app(self.apps, "broken", '{"' + STAND_IN + '": true, "title": "T"}')
        write_app(self.apps, "unreadable", None)
        Path(self.apps, "loose.txt").touch()

    def run_source(self, *argv, board=None, env=None):
        out, err = io.StringIO(), io.StringIO()
        args = [*argv, "--to", board] if board is not None else argv
        with mock.patch.dict(os.environ, {"CORKBOARD_BOARD": env or self.board}):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = main(["source", *args])
        self.assertNotIn(STAND_IN, out.getvalue() + err.getvalue())
        return status, out.getvalue(), err.getvalue()

    def test_a_named_pin_prints_only_its_source(self):
        self.assertEqual(self.run_source("notes", board=self.board), (0, SOURCE + "\n", ""))

    def test_listing_is_sorted_and_aligned_and_keeps_going_past_unreadable_pins(self):
        status, out, err = self.run_source()
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(out.splitlines(), ["broken      (cannot read app.json)",
                                           f"notes       {SOURCE}",
                                           "older       (not recorded)",
                                           "unreadable  (cannot read app.json)"])

    def test_a_named_pin_without_a_source_or_readable_manifest_fails(self):
        for name, message in (("older", "not recorded"), ("missing", "no pin named"),
                              ("unreadable", "cannot read app.json"), ("broken", "cannot read app.json")):
            with self.subTest(name=name):
                status, out, err = self.run_source(name)
                self.assertEqual((status, out), (1, ""))
                self.assertIn(message, err)

    def test_bad_words_never_reach_ssh(self):
        with mock.patch("subprocess.run") as run:
            for name in ("../notes", "a/b", "two words", "x; echo board", "", "$(echo x)"):
                status, out, err = self.run_source(name, board="desk.example:/srv/board")
                self.assertEqual((status, out), (1, ""))
                self.assertIn("pin's name", err)
            status, out, err = self.run_source("notes", board="desk.example:/srv/board; echo x")
            self.assertEqual((status, out), (1, ""))
            self.assertIn("is not a board", err)
            run.assert_not_called()

    def test_ssh_runs_the_boards_copy_and_passes_its_status_and_output_back(self):
        for args, remote, reply in (((), "source --to /srv/board", (0, f"notes  {SOURCE}\n", "")),
                                    (("notes",), "source notes --to /srv/board", (0, SOURCE + "\n", "")),
                                    (("older",), "source older --to /srv/board", (1, "", "older: not recorded\n"))):
            with self.subTest(args=args), mock.patch("subprocess.run") as run:
                run.return_value = subprocess.CompletedProcess([], *reply)
                self.assertEqual(self.run_source(*args, env="desk.example:/srv/board"), reply)
                self.assertEqual(run.call_args.args[0], ["ssh", "-o", "BatchMode=yes", "desk.example",
                                                        f"env PYTHONPATH=/srv/board python3 -B -m corkboard {remote}"])
