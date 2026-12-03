"""Replies the host makes before it has a request to route."""

import re
import socket

from tests.test_server import ServerCase

REQUESTS = (
    (505, b"GET / HTTP/2.0\r\n\r\n"),
    (400, b"GET / HTTP/one\r\n\r\n"),
    (400, b"GET / and more HTTP/1.0\r\n\r\n"),
    (400, b"POST /\r\n\r\n"),
    (414, b"GET /" + b"a" * 65532),
    (431, b"GET / HTTP/1.0\r\nX-Long: " + b"a" * 65529),
    (431, b"GET / HTTP/1.0\r\n" + b"X-Many: a\r\n" * 101),
)


class BeforeRoutingTests(ServerCase):
    def test_a_reply_made_before_routing_sends_no_referrer(self):
        for status, request in REQUESTS:
            with self.subTest(status=status, request=request[:40]):
                with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                    sock.sendall(request)
                    reply = b""
                    while chunk := sock.recv(65536):
                        reply += chunk
                head = reply.partition(b"\r\n\r\n")[0]
                self.assertEqual(int(head.split(b" ", 2)[1]), status)
                self.assertEqual(re.findall(rb"(?im)^referrer-policy: *(.*?)\r?$", head), [b"no-referrer"])
