"""Find where a board's pins were published from."""

import argparse
import os
import sys

from .apps import read_manifest
from .manifest import APP_NAME, ManifestError
from .put import Refused, parse_board, run_on_board


def _recorded_source(folder):
    """Read only app.json, even if the pin's pages are broken or missing."""
    try:
        source = read_manifest(folder)["source"]
    except ManifestError:
        # A validation error can quote other parts of app.json.
        return None, "cannot read app.json"
    return source, "not recorded" if source is None else None


def _local(path, name):
    apps = os.path.join(path, "apps")
    if name is not None:
        folder = os.path.join(apps, name)
        if os.path.islink(folder) or not os.path.isdir(folder):
            print(f"no pin named {name}", file=sys.stderr)
            return 1
        source, problem = _recorded_source(folder)
        if problem is not None:
            print(f"{name}: {problem}", file=sys.stderr)
            return 1
        print(source)
        return 0
    with os.scandir(apps) as entries:
        pins = sorted(entry.name for entry in entries
                      if APP_NAME.match(entry.name) and entry.is_dir(follow_symlinks=False))
    width = max(map(len, pins), default=0)
    for pin in pins:
        source, problem = _recorded_source(os.path.join(apps, pin))
        value = f"({problem})" if problem is not None else source
        print(f"{pin:<{width}}  {value}")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="corkboard source", description=__doc__)
    parser.add_argument("name", metavar="NAME", nargs="?", help="the pin's name, or omit to list every pin")
    parser.add_argument("--to", metavar="BOARD", help="a path, or HOST:/path; default: $CORKBOARD_BOARD")
    options = parser.parse_args(argv)
    board = options.to or os.environ.get("CORKBOARD_BOARD")
    if not board:
        print("corkboard source: say where the board is, with --to or in CORKBOARD_BOARD", file=sys.stderr)
        return 2
    try:
        name = options.name
        if name is not None and not APP_NAME.match(name):
            raise Refused(f"{name!r} cannot be a pin's name")
        host, path = parse_board(board)
        if host is None:
            return _local(path, name)
        pin = f" {name}" if name is not None else ""
        done = run_on_board(host, path, f"source{pin} --to {path}")
    except (OSError, Refused) as problem:
        print(f"corkboard source: {problem}", file=sys.stderr)
        return 1
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode
