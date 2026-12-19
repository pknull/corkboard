"""Publish a pin: check a folder here, then place it on a board, whole.

    python3 -m corkboard put FOLDER [--to BOARD] [--name NAME] [--new-code]

A board is the folder that holds apps/. BOARD is a path on this machine, or
HOST:/path for one reached over ssh; without --to it is read from the
environment variable CORKBOARD_BOARD. Only app.json and www/ are sent.

The host reads a pin's folder when someone asks for it, so publishing is a
copy. The folder is unpacked beside apps/, checked as the host would check it,
and renamed into place, so no visitor ever sees half of it. The version it
replaces is kept in apps.replaced/.

A pin behind a code keeps the code the board already holds, whatever its
app.json says here: the "code" in a source folder is a stand-in. A first
placement, or --new-code, makes a fresh code on the board. It is never shown;
read it there, from the pin's app.json.

Over ssh the placing is done by the board's own copy of this package, which
must be in the board's folder beside apps/ and no older than this one:

    python3 -m corkboard place NAME BOARD < pin.tar.gz
"""

import argparse
import datetime
import getpass
import io
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile

from . import apps
from . import check as checker
from .manifest import APP_NAME, MAX_CODE, ManifestError, validate_source

PROTOCOL = "2"
MAX_MEMBERS = 2000
MAX_BYTES = 1100 * 1024 * 1024  # 200 files of 5 MiB is all a pin can serve
HOST = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._@-]{0,200}\Z")
PATH = re.compile(r"(/[A-Za-z0-9._-]+)+\Z")
WRONG_PROTOCOL = 3


class Refused(Exception):
    """The folder was not placed. The message says why."""


def parse_board(text):
    """(host or None, absolute path) for a board, or Refused. Both parts go
    onto a command line unquoted, so only plain characters are accepted."""
    host, colon, path = (text or "").rpartition(":")
    if not colon:
        host = None
    elif not HOST.match(host):
        raise Refused(f"{text!r} is not a board: the part before ':' must be a plain ssh host name")
    if not PATH.match(path) or ".." in path.split("/"):
        raise Refused(f"{text!r} is not a board: give an absolute path of plain characters, "
                      "alone or after HOST:")
    return host, path


def run_on_board(host, path, command, stdin=subprocess.DEVNULL):
    """Run the board's own copy. The caller supplies only checked words."""
    there = f"env PYTHONPATH={path} python3 -B -m corkboard {command}"
    return subprocess.run(["ssh", "-o", "BatchMode=yes", host, there], stdin=stdin,
                          capture_output=True, text=True, errors="replace")


def _readable_as(folder, mode):
    """Give a placed folder the reach of the folder it joins: whoever may read
    apps/ may read the pin, and nobody else."""
    reach = stat.S_IMODE(mode)
    os.chmod(folder, reach)
    for parent, folders, files in os.walk(folder):
        for name in folders:
            os.chmod(os.path.join(parent, name), reach)
        for name in files:
            os.chmod(os.path.join(parent, name), reach & 0o666)


def _unpack(stream, into):
    """Unpack a pin's archive into a folder: app.json and what is under www/,
    ordinary files and folders only, and nothing anywhere else."""
    count = size = 0
    try:
        with tarfile.open(fileobj=stream, mode="r|gz") as archive:
            for member in archive:
                count += 1
                size += max(member.size, 0)
                if count > MAX_MEMBERS or size > MAX_BYTES:
                    raise Refused("that is more than a pin can hold")
                parts = member.name.split("/")
                if not (member.isfile() or member.isdir()):
                    raise Refused(f"{member.name!r} is not an ordinary file or folder")
                if "" in parts or ".." in parts or (member.name != "app.json" and parts[0] != "www"):
                    raise Refused(f"{member.name!r} is not part of a pin: only app.json and www/ are")
                archive.extract(member, into, filter="data")
    except (tarfile.TarError, OSError, EOFError) as problem:
        raise Refused(f"what arrived could not be unpacked: {problem}") from None


def _manifest_bytes(data):
    """A manifest as the board keeps it once something has been filled in."""
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8", "backslashreplace")


def _settle_code(staged, live, new_code):
    """Put the code the board should hold into the staged manifest. Returns a
    line saying what happened to it, or None for a pin without one."""
    def manifest_of(folder):
        try:
            with open(os.path.join(folder, "app.json"), encoding="utf-8-sig") as handle:
                found = json.load(handle)
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    incoming = manifest_of(staged)
    if incoming.get("read") != "code":
        if new_code:
            raise Refused("--new-code on a pin that is not behind a code")
        return None
    held = manifest_of(live)
    keep = (not new_code and held.get("read") == "code" and isinstance(held.get("code"), str)
            and 6 <= len(held["code"]) <= MAX_CODE)
    incoming["code"] = held["code"] if keep else secrets.token_urlsafe(16)
    with open(os.path.join(staged, "app.json"), "wb") as handle:
        handle.write(_manifest_bytes(incoming))
    if keep:
        return "access code: kept as the board holds it"
    return ("access code: a new one, made on the board and not shown. Browsers that held an old one "
            "need it; read it on the board, from the pin's app.json")


def place(board, name, stream, new_code=False, stamp=None, say=print):
    """Unpack a pin's archive beside the board's apps/, check it, and rename
    it into place. Raises Refused, leaving the board as it was."""
    apps_dir = os.path.join(board, "apps")
    if not isinstance(name, str) or not APP_NAME.match(name):
        raise Refused(f"{name!r} cannot be a pin's name")
    if not os.path.isdir(apps_dir):
        raise Refused("that is not a board: it has no apps/ folder")
    reach = os.stat(apps_dir).st_mode
    stamp = stamp or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    staging, replaced = (os.path.join(board, folder) for folder in ("apps.staging", "apps.replaced"))
    live = os.path.join(apps_dir, name)
    try:
        for folder in (staging, replaced):
            if not os.path.isdir(folder):
                os.mkdir(folder)
                os.chmod(folder, stat.S_IMODE(reach))
        staged = tempfile.mkdtemp(prefix=f"{name}.", dir=staging)
    except OSError as problem:
        raise Refused(f"this account cannot write beside apps/ ({problem.strerror})") from None
    try:
        _unpack(stream, staged)
        code_line = _settle_code(staged, live, new_code)
        _readable_as(staged, reach)
        problems, _ = checker.check(staged, name=name)
        if problems:
            raise Refused("; ".join(line.strip() for line in problems))
        kept = None
        if os.path.lexists(live):
            kept = os.path.join(replaced, f"{name}.{stamp}")
            number = 1
            while os.path.lexists(kept):
                number += 1
                kept = os.path.join(replaced, f"{name}.{stamp}-{number}")
            os.rename(live, kept)
        try:
            os.rename(staged, live)
        except OSError:
            if kept is not None:
                os.rename(kept, live)
            raise
    except OSError as problem:
        shutil.rmtree(staged, ignore_errors=True)
        raise Refused(f"the folder could not be put in place ({problem.strerror}); the pin is as it was") from None
    except Refused:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    count = sum(len(files) for _, _, files in os.walk(os.path.join(live, "www")))
    say(f"placed {name}: {count} file(s) under www/")
    if code_line:
        say(code_line)
    if kept is not None:
        say(f"the version it replaced is kept as apps.replaced/{os.path.basename(kept)}")


def _with_source(raw, folder):
    """Fill in the source in the archive while leaving the author's file alone."""
    data = apps.manifest_data(raw)
    if not isinstance(data, dict):
        raise ManifestError("app.json must be an object")
    if "source" in data:
        return raw, validate_source(data["source"])
    try:
        user = getpass.getuser()
        if not user:
            return raw, None
        source = validate_source(f"{user}@{socket.gethostname()}:{folder}")
    except (OSError, ImportError, KeyError, ManifestError):
        return raw, None
    data["source"] = source
    filled = _manifest_bytes(data)
    if len(filled) > apps.MAX_MANIFEST_BYTES:
        return raw, None
    if data.get("read") == "code":
        # The board may keep a code we cannot see. A JSON escape takes up to six bytes.
        if len(_manifest_bytes(dict(data, code=""))) + 6 * MAX_CODE > apps.MAX_MANIFEST_BYTES:
            return raw, None
    return filled, source


def pack(folder, target, *, record_source=False):
    """Write a pin's archive: its app.json and www/, without hidden files and
    without following links. If recording the source, return the one sent."""
    def wanted(info):
        hidden = any(part.startswith(".") for part in info.name.split("/"))
        if hidden or not (info.isfile() or info.isdir()):
            return None
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info

    source = None
    with tarfile.open(fileobj=target, mode="w:gz") as archive:
        for part in ("app.json", "www"):
            path = os.path.join(folder, part)
            if not os.path.lexists(path):
                continue
            if part == "app.json" and record_source:
                info = archive.gettarinfo(path, arcname=part)
                if info is not None and wanted(info) is not None and info.isfile():
                    with open(path, "rb") as handle:
                        raw, source = _with_source(handle.read(apps.MAX_MANIFEST_BYTES + 1), folder)
                    info.size = len(raw)
                    archive.addfile(info, io.BytesIO(raw))
            else:
                archive.add(path, arcname=part, filter=wanted)
    return source


def put(folder, board, name=None, new_code=False, say=print, complain=None):
    """Check a folder and place it on a board. Returns an exit status."""
    complain = complain or (lambda line: print(line, file=sys.stderr))
    folder = os.path.abspath(folder)
    name = name or os.path.basename(folder.rstrip(os.sep))
    problems, _ = checker.check(folder, name=name)
    if problems:
        for line in problems:
            complain(f"PROBLEM: {line}" if not line.startswith("  ") else line)
        complain("not sent")
        return 1
    try:
        host, path = parse_board(board)
        with tempfile.TemporaryFile() as archive:
            source = pack(folder, archive, record_source=True)
            archive.seek(0)
            if host is None:
                place(path, name, archive, new_code=new_code, say=say)
                status = 0
            else:
                command = (f"place --protocol {PROTOCOL}"
                           f"{' --new-code' if new_code else ''} {name} {path}")
                done = run_on_board(host, path, command, stdin=archive)
                status = done.returncode
                for line in done.stdout.splitlines():
                    say(line)
                for line in done.stderr.splitlines():
                    complain(line)
    except (Refused, ManifestError) as refusal:
        complain(f"not placed: {refusal}")
        return 1
    except OSError as problem:
        complain(f"not placed: {problem}")
        return 1
    if status == 0:
        say(f"source: {source}" if source is not None else "source: not recorded")
    elif status == WRONG_PROTOCOL:
        complain("not placed: the board's copy of Corkboard and this one differ; deploy the same one there")
    elif status == 2 or status == 127:
        complain("not placed: the board could not take the pin. Its copy of Corkboard may be older than "
                 "this one, or not in the board's folder")
    else:
        complain("not placed")
    return status


def main_put(argv):
    parser = argparse.ArgumentParser(prog="corkboard put", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the pin's folder: app.json and www/")
    parser.add_argument("--to", metavar="BOARD", help="a path, or HOST:/path; default: $CORKBOARD_BOARD")
    parser.add_argument("--name", help="the pin's name, if the folder is not named for it")
    parser.add_argument("--new-code", action="store_true", help="give a pin behind a code a fresh one")
    options = parser.parse_args(argv)
    board = options.to or os.environ.get("CORKBOARD_BOARD")
    if not board:
        print("corkboard put: say where the board is, with --to or in CORKBOARD_BOARD", file=sys.stderr)
        return 2
    return put(options.folder, board, name=options.name, new_code=options.new_code)


def main_place(argv):
    parser = argparse.ArgumentParser(prog="corkboard place", description="Place a pin's archive, read from "
                                     "standard input, on the board in this folder. Used by 'put' over ssh.")
    parser.add_argument("name")
    parser.add_argument("board")
    parser.add_argument("--protocol", default=PROTOCOL)
    parser.add_argument("--new-code", action="store_true")
    options = parser.parse_args(argv)
    if options.protocol not in ("1", PROTOCOL):
        print("corkboard place: the sender speaks another version of this", file=sys.stderr)
        return WRONG_PROTOCOL
    try:
        place(options.board, options.name, sys.stdin.buffer, new_code=options.new_code)
    except Refused as refusal:
        print(f"not placed: {refusal}", file=sys.stderr)
        return 1
    return 0
