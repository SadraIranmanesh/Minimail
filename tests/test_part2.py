"""Integration tests for member 2, using real local UDP and TCP sockets."""
import logging
import os
import socket
import socketserver
import struct
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from mailserver import dns_wire as wire
from mailserver.protocol import recv_message, send_message
from mailserver.resolver import DNSResolver, ResolutionError, parse_answers
from mailserver.server import MailServer
from mailserver.storage import MailStore
from nameserver.server import NameServer, load_zone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    filename=os.environ.get("MINIMAIL_PART2_LOG"),
)


def start(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                              daemon=True)
    thread.start()
    return server


def stop(server):
    server.shutdown()
    server.server_close()


def exchange(sock, command, **fields):
    send_message(sock, {"type": command, **fields})
    return recv_message(sock)


class CountingNameServer(NameServer):
    """Count complete query datagrams, without changing the protocol."""
    def __init__(self, address, records):
        self.questions = []
        self.question_lock = threading.Lock()
        super().__init__(address, records)

    def verify_request(self, request, client_address):
        try:
            question, _ = wire.read_question(request[0])
            with self.question_lock:
                self.questions.append(question)
        except wire.DNSFormatError:
            pass
        return True


class SilentUDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        with self.server.lock:
            self.server.received += 1
        # Simulate packet loss without privileged network configuration.


class DropRelayHandler(socketserver.BaseRequestHandler):
    def handle(self):
        hello = recv_message(self.request)
        assert hello["type"] == "HELLO"
        send_message(self.request, {"type": "HELLO", "code": 200})
        mail = recv_message(self.request)
        assert mail["type"] == "RELAY"
        self.server.relay_count += 1
        # Close after reading RELAY, before sending a response.


class SilentRelayHandler(DropRelayHandler):
    def handle(self):
        hello = recv_message(self.request)
        assert hello["type"] == "HELLO"
        send_message(self.request, {"type": "HELLO", "code": 200})
        mail = recv_message(self.request)
        assert mail["type"] == "RELAY"
        self.server.relay_count += 1
        # No answer; the source must time out and close its connection.
        self.request.settimeout(13)
        self.server.saw_eof = self.request.recv(1) == b""


class PartTwoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        zone = self.root / "zones.txt"
        zone.write_text(
            "a.test MX 2 10 mail.a.test\nmail.a.test A 2 127.0.0.2\n"
            "b.test MX 2 10 mail.b.test\nmail.b.test A 2 127.0.0.3\n"
            "only-a.test A 5 127.0.0.4\nmissing-a.test MX 5 10 absent.test\n"
            "missing-type.test MX 5 10 only-mx.test\nonly-mx.test MX 5 10 mail.a.test\n",
            encoding="utf-8"
        )
        self.dns = start(CountingNameServer(("127.0.0.1", 0), load_zone(zone)))
        self.addCleanup(stop, self.dns)
        self.a_resolver = DNSResolver(*self.dns.server_address)
        self.b_resolver = DNSResolver(*self.dns.server_address)
        self.a_store = MailStore(self.root / "a.sqlite3")
        self.b_store = MailStore(self.root / "b.sqlite3")
        self.a = start(MailServer(("127.0.0.2", 0), "a.test", self.a_store,
                                  self.a_resolver))
        self.addCleanup(stop, self.a)
        self.port = self.a.server_address[1]
        self.a.relay_port = self.port
        self.b = self.start_b()
        self.addCleanup(lambda: stop(self.b) if self.b is not None else None)

    def start_b(self):
        return start(MailServer(("127.0.0.3", self.port), "b.test", self.b_store,
                                self.b_resolver, self.port))

    def connect(self, which):
        sock = socket.create_connection(("127.0.0.2" if which == "a" else "127.0.0.3",
                                         self.port), timeout=30)
        self.addCleanup(sock.close)
        return sock

    def expect(self, sock, command, code, **fields):
        response = exchange(sock, command, **fields)
        self.assertEqual((response.get("type"), response.get("code")), (command, code), response)
        self.assertIs(type(response["code"]), int)
        if command in {"SEND", "RELAY"} and "msg_id" in fields:
            self.assertEqual(response.get("msg_id"), fields["msg_id"])
        if code >= 400:
            self.assertTrue(response.get("message"), response)
        return response

    def user(self, which, name, register=True):
        sock = self.connect(which)
        fields = {"user": name, "password": "test-pass"}
        if register:
            self.expect(sock, "REGISTER", 200, **fields)
        self.expect(sock, "LOGIN", 200, **fields)
        return sock

    @staticmethod
    def mail(to="bob@b.test", **changes):
        return {"msg_id": str(uuid.uuid4()), "to": to, "subject": "سلام",
                "body": "متن آزمایشی بین دامنه‌ها", "attachments": [], **changes}

    def dns_count(self, name, kind):
        with self.dns.question_lock:
            return self.dns.questions.count((name, kind, wire.IN))

    def test_bidirectional_delivery_cache_and_ttl(self):
        alice, bob = self.user("a", "alice"), self.user("b", "bob")
        mail = self.mail()
        first = self.expect(alice, "SEND", 200, **mail, **{"from": "fake@c.test"})
        count = (self.dns_count("b.test", wire.MX), self.dns_count("mail.b.test", wire.A))
        self.assertEqual(count, (1, 1))
        inbox = self.expect(bob, "LIST", 200)["messages"]
        self.assertEqual(inbox, [{"msg_id": mail["msg_id"], "from": "alice@a.test",
                                 "to": "bob@b.test", "subject": mail["subject"], "read": False}])
        fetched = self.expect(bob, "FETCH", 200, msg_id=mail["msg_id"])["mail"]
        self.assertEqual(fetched["body"], mail["body"])
        self.assertTrue(fetched["read"])
        self.expect(alice, "SEND", 200, **self.mail())
        self.assertEqual((self.dns_count("b.test", wire.MX),
                          self.dns_count("mail.b.test", wire.A)), count)
        time.sleep(2.15)
        self.expect(alice, "SEND", 200, **self.mail())
        after = (self.dns_count("b.test", wire.MX), self.dns_count("mail.b.test", wire.A))
        self.assertEqual(after, (2, 2))
        back = self.mail(to="alice@a.test")
        self.expect(bob, "SEND", 200, **back)
        self.assertEqual(self.expect(alice, "FETCH", 200, msg_id=back["msg_id"])["mail"]["from"],
                         "bob@b.test")
        print("a -> b SEND:", first, "and b -> a SEND: 200", flush=True)
        print("b inbox:", inbox, "FETCH:", fetched, flush=True)
        print("MX/A queries: initial", count, "cache hit (1, 1); after TTL", after, flush=True)

    def test_dns_and_recipient_permanent_failures(self):
        alice = self.user("a", "alice")
        for address, reason in [
            ("x@absent-domain.test", "NXDOMAIN"),
            ("x@only-a.test", "MX record not found"),
            ("x@missing-a.test", "NXDOMAIN"),
            ("x@missing-type.test", "A record not found"),
            ("missing@b.test", "Recipient not found"),
        ]:
            response = self.expect(alice, "SEND", 550, **self.mail(to=address))
            self.assertIn(reason, response["message"])
            print(address, response, flush=True)
        self.assertEqual(self.expect(alice, "LIST", 200)["messages"], [])

    def test_dns_timeout_and_four_attempts(self):
        silent = socketserver.ThreadingUDPServer(("127.0.0.1", 0), SilentUDPHandler)
        silent.received, silent.lock = 0, threading.Lock()
        start(silent)
        self.addCleanup(stop, silent)
        self.a.resolver = DNSResolver(*silent.server_address)
        alice = self.user("a", "alice")
        begin = time.monotonic()
        result = self.expect(alice, "SEND", 451, **self.mail())
        duration = time.monotonic() - begin
        self.assertEqual(silent.received, 4)
        self.assertGreaterEqual(duration, 3.8)
        self.assertLess(duration, 6)
        self.assertIn("DNS", result["message"])
        print("Silent DNS:", result, "queries:", silent.received,
              "seconds:", round(duration, 2), flush=True)

    def test_down_destination_manual_retry_and_no_duplicates_after_restart(self):
        alice, bob = self.user("a", "alice"), self.user("b", "bob")
        bob.close()
        stop(self.b)
        self.b = None
        mail = self.mail()
        failure = self.expect(alice, "SEND", 451, **mail)
        self.assertIn("connect", failure["message"])
        self.b = self.start_b()
        bob = self.user("b", "bob", register=False)
        self.assertEqual(self.expect(bob, "LIST", 200)["messages"], [])
        self.expect(alice, "SEND", 200, **mail)
        self.expect(alice, "SEND", 200, **mail)
        self.expect(alice, "SEND", 409, **{**mail, "subject": "different"})
        self.assertEqual(len(self.expect(bob, "LIST", 200)["messages"]), 1)
        self.expect(bob, "FETCH", 200, msg_id=mail["msg_id"])
        self.expect(bob, "DELETE", 200, msg_id=mail["msg_id"])
        bob.close()
        stop(self.b)
        self.b = None
        self.b = self.start_b()
        bob = self.user("b", "bob", register=False)
        self.expect(alice, "SEND", 200, **mail)
        self.expect(alice, "SEND", 409, **{**mail, "subject": "different"})
        self.assertEqual(self.expect(bob, "LIST", 200)["messages"], [])
        print("Destination down:", failure,
              "; no queued mail; manual retry 200, identical retry 200, changed 409;",
              "deleted mail stayed deleted across restart", flush=True)

    def test_relay_state_validation_and_direct_duplicate(self):
        bob = self.user("b", "bob")
        peer = self.connect("b")
        mail = self.mail(**{"from": "alice@a.test"})
        self.expect(peer, "RELAY", 403, **mail)
        self.expect(peer, "HELLO", 400, domain=42)
        self.expect(peer, "HELLO", 200, domain="a.test")
        self.expect(peer, "HELLO", 403, domain="a.test")
        for command in ["REGISTER", "LOGIN", "LIST", "SEND", "FETCH", "DELETE"]:
            self.expect(peer, command, 403)
        self.expect(bob, "HELLO", 403, domain="a.test")
        self.expect(peer, "RELAY", 403, **{**mail, "from": "fake@c.test"})
        self.expect(peer, "RELAY", 550, **{**mail, "to": "alice@a.test"})
        self.expect(peer, "RELAY", 400, **{**mail, "attachments": [{"name": "x"}]})
        first = self.expect(peer, "RELAY", 250, **mail)
        duplicate = self.expect(peer, "RELAY", 250, **mail)
        conflict = self.expect(peer, "RELAY", 409, **{**mail, "body": "different"})
        self.assertEqual(len(self.expect(bob, "LIST", 200)["messages"]), 1)
        self.assertEqual(self.expect(bob, "FETCH", 200, msg_id=mail["msg_id"])["mail"]["body"],
                         mail["body"])
        self.expect(peer, "QUIT", 200)
        self.assertEqual(peer.recv(1), b"")
        print("Direct RELAY:", first, duplicate, conflict,
              "; state violations and spoofed domain rejected", flush=True)

    def test_lost_relay_response_not_retried(self):
        self.verify_failed_relay(DropRelayHandler)

    def test_relay_timeout_not_retried(self):
        self.verify_failed_relay(SilentRelayHandler)

    def verify_failed_relay(self, handler):
        alice = self.user("a", "alice")
        stop(self.b)
        self.b = None
        server = socketserver.ThreadingTCPServer(("127.0.0.3", self.port), handler,
                                                 bind_and_activate=False)
        server.allow_reuse_address = True
        server.daemon_threads = True
        server.server_bind()
        server.server_activate()
        server.relay_count = 0
        server.saw_eof = False
        start(server)
        self.addCleanup(stop, server)
        begin = time.monotonic()
        result = self.expect(alice, "SEND", 451, **self.mail())
        duration = time.monotonic() - begin
        self.assertIn("RELAY", result["message"])
        self.assertEqual(server.relay_count, 1)
        if handler is SilentRelayHandler:
            self.assertGreaterEqual(duration, 9.8)
            self.assertLess(duration, 12.5)
            limit = time.monotonic() + 1
            while not server.saw_eof and time.monotonic() < limit:
                time.sleep(0.01)
            self.assertTrue(server.saw_eof)
        print(handler.__name__, result, "RELAY frames:", server.relay_count,
              "seconds:", round(duration, 2), flush=True)

    def test_real_reference_style_dns_packets_and_bad_query(self):
        # Independent handcrafted standard DNS queries, including an EDNS OPT record.
        qname = b"\x01b\x04test\x00"
        query = (struct.pack("!6H", 0x1234, 0x0100, 1, 0, 0, 1) + qname +
                 struct.pack("!HH", 15, 1) +
                 b"\x00" + struct.pack("!HHIH", 41, 1232, 0, 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(2)
            sock.connect(self.dns.server_address)
            sock.send(query)
            result = sock.recv(4096)
            ident, flags, qd, an, ns, ar = struct.unpack_from("!6H", result)
            self.assertEqual((ident, qd, an, ns, ar), (0x1234, 1, 1, 0, 0))
            self.assertEqual(flags & 0x840F, 0x8400)
            self.assertEqual(parse_answers(result, 0x1234, "b.test", wire.MX),
                             (((10, "mail.b.test"),), 2))
            sock.send(struct.pack("!6H", 5, 0, 1, 0, 0, 0) + b"\xc0\x0c")
            bad = sock.recv(4096)
            self.assertEqual(wire.read_header(bad)[1] & 15, 1)
        # Crafted compressed answer: both owner and MX RDATA reference question name.
        q = qname + struct.pack("!HH", 15, 1)
        rdata = b"\x00\x0a\x04mail\xc0\x0c"
        response = (struct.pack("!6H", 9, 0x8400, 1, 1, 0, 0) + q +
                    b"\xc0\x0c" + struct.pack("!HHIH", 15, 1, 30, len(rdata)) + rdata)
        self.assertEqual(parse_answers(response, 9, "b.test", 15),
                         (((10, "mail.b.test"),), 30))
        print("Binary DNS/EDNS query, FORMERR, compressed MX response parsed", flush=True)


if __name__ == "__main__":
    unittest.main()
