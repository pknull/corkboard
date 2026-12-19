"""Run the host:       python3 -m corkboard --apps DIR --data DIR
Check a pin first:  python3 -m corkboard check FOLDER [--data DIR]
Publish a pin:      python3 -m corkboard put FOLDER [--to BOARD]
Find a pin's source: python3 -m corkboard source [NAME] [--to BOARD]"""

import argparse
import os
import signal
import sys
import threading

from .server import Host, make_server
from .signin import ConfigError, load_config


def port_number(text):
    number = int(text)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return number


def listening_line(bind, port, providers, origins):
    """What the host logs when it starts. The origins that may read the listing
    from a visitor's browser are named only when there are some."""
    line = (f"corkboard listening on {bind}:{port}; sign-in through: "
            + (", ".join(sorted(providers)) or "nobody (no --config)"))
    if origins:
        line += "; listing readable from: " + ", ".join(origins)
    return line


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["check"]:
        from .check import main as check_main
        return check_main(argv[1:])
    if argv[:1] in (["put"], ["place"]):
        from . import put
        return (put.main_put if argv[0] == "put" else put.main_place)(argv[1:])
    if argv[:1] == ["source"]:
        from .source import main as source_main
        return source_main(argv[1:])
    parser = argparse.ArgumentParser(prog="corkboard", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apps", required=True, help="directory holding one folder per app (read-only is fine)")
    parser.add_argument("--data", required=True, help="writable directory for the host key and stores")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=port_number, default=8080)
    parser.add_argument("--behind-proxy", action="store_true",
                        help="take the client address from the last X-Forwarded-For entry; "
                             "use only when a trusted proxy is the sole way in")
    parser.add_argument("--config", help="host.json: public_url, sign-in providers, admins")
    parser.add_argument("--secrets", help="directory holding providers/<name> client secret files")
    parser.add_argument("--insecure-cookies", action="store_true",
                        help="omit the Secure cookie attribute, for local testing over http")
    options = parser.parse_args(argv)

    if not os.path.isdir(options.apps):
        print(f"corkboard: cannot start: no apps directory at {options.apps}", file=sys.stderr)
        return 2
    try:
        config = load_config(options.config, options.secrets) if options.config else None
        host = Host(options.apps, options.data, secure_cookies=not options.insecure_cookies,
                    behind_proxy=options.behind_proxy, config=config)
        server = make_server(host, options.bind, options.port)
    except (OSError, RuntimeError, OverflowError, ConfigError) as problem:
        print(f"corkboard: cannot start: {problem}", file=sys.stderr)
        return 2

    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    host.log(listening_line(options.bind, server.server_address[1], host.providers, host.listing_origins))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
