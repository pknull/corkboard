"""A pretend sign-in provider for trying Corkboard on your own machine.

    python3 tools/dev_provider.py --port 8766

It listens on this machine only. Its sign-in page lets you pick who to be, with
no password, so it must never be reachable by anyone else. Corkboard itself
accepts a plain-http provider only at a local address, which keeps this to a
laptop.

Point a host config at it:

    {"public_url": "http://127.0.0.1:8765",
     "providers": {"dev": {"label": "Dev sign-in", "client_id": "dev",
       "authorize_url": "http://127.0.0.1:8766/authorize",
       "token_url": "http://127.0.0.1:8766/token",
       "userinfo_url": "http://127.0.0.1:8766/me",
       "scope": "identify", "id_field": "id", "name_fields": ["name"]}}}

with any non-empty text in <secrets>/providers/dev, and start the host with it:

    python3 -m corkboard --apps DIR --data DIR --port 8765 --insecure-cookies \\
        --config host.json --secrets <secrets>

The ports must agree: public_url carries the host's port, and the three
provider addresses carry this program's.
"""

import argparse
import base64
import hashlib
import html
import http.server
import json
import secrets
import urllib.parse

PEOPLE = [("1", "Mara"), ("2", "Bram"), ("3", "Odo")]
CODES = {}
TOKENS = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, content_type="application/json", headers=()):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path == "/authorize":
            if "as" in query:
                name = dict(PEOPLE).get(query["as"])
                if name is None:
                    return self.send(400, "no such person", "text/plain")
                code = secrets.token_urlsafe(16)
                CODES[code] = {"id": query["as"], "name": name, "challenge": query.get("code_challenge", "")}
                back = query["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": query.get("state", "")})
                return self.send(302, "", "text/plain", [("Location", back)])
            links = "".join(
                '<li><a href="/authorize?%s">%s</a></li>' % (
                    html.escape(urllib.parse.urlencode(dict(query, **{"as": key}))), html.escape(name))
                for key, name in PEOPLE)
            return self.send(200, "<!doctype html><title>Dev sign-in</title><h1>Dev sign-in</h1>"
                                  "<p>Pick who to be. This is a pretend provider.</p><ul>%s</ul>" % links,
                             "text/html; charset=utf-8")
        if parts.path == "/me":
            person = TOKENS.pop(self.headers.get("Authorization", "").removeprefix("Bearer "), None)
            if person is None:
                return self.send(401, json.dumps({"error": "bad token"}))
            return self.send(200, json.dumps({"id": person["id"], "name": person["name"]}))
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8")))
        person = CODES.pop(form.get("code", ""), None)
        proof = base64.urlsafe_b64encode(hashlib.sha256(
            form.get("code_verifier", "").encode("ascii", "replace")).digest()).rstrip(b"=").decode("ascii")
        if self.path != "/token" or person is None or proof != person["challenge"]:
            return self.send(400, json.dumps({"error": "invalid_grant"}))
        token = secrets.token_urlsafe(16)
        TOKENS[token] = person
        self.send(200, json.dumps({"access_token": token, "token_type": "Bearer"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8766)
    options = parser.parse_args()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
    print("pretend sign-in provider on http://127.0.0.1:%d (this machine only)" % options.port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
