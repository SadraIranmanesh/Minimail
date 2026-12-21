"""Attachment and real CLI regression tests on live loopback TCP/UDP sockets."""
import hashlib
import logging
import os
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

from client import MailClient
from mailserver.attachments import HashMismatch, file_info
from mailserver.protocol import recv_message, send_message
from mailserver.resolver import DNSResolver
from mailserver.server import MailServer
from mailserver.storage import MailStore
from nameserver.server import NameServer, load_zone
from tests.demo_full import FIELDS, append_result

logging.basicConfig(level=logging.INFO, filename=os.environ.get("MINIMAIL_PART3_LOG"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")


def start(server):
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .03},
                     daemon=True).start()
    return server


def stop(server):
    server.shutdown()
    server.server_close()


def info(name, data):
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class DroppingRelay(socketserver.BaseRequestHandler):
    def handle(self):
        hello = recv_message(self.request)
        assert hello["type"] == "HELLO"
        send_message(self.request, {"type": "HELLO", "code": 200})
        mail = recv_message(self.request)
        self.server.relay_calls += 1
        send_message(self.request, {"type": "RELAY", "code": 202, "msg_id": mail["msg_id"]})
        # Terminate after some attachment bytes, deliberately before final reply.
        self.request.recv(4096)


class BadDownload(socketserver.BaseRequestHandler):
    def handle(self):
        first = recv_message(self.request)
        assert first["type"] == "FETCH"
        send_message(self.request, {"type": "FETCH", "code": 200, "mail": {
            "msg_id": first["msg_id"], "from": "alice@a.test", "to": "bob@b.test",
            "subject": "", "body": "", "read": True,
            "attachments": [info("test.bin", b"good"), info("empty", b"")],
        }})
        self.request.sendall(b"evil")
        next_req = recv_message(self.request)
        send_message(self.request, {"type": next_req["type"], "code": 200, "messages": []})


class PartThreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        zone = self.root / "zones.txt"
        zone.write_text("a.test MX 30 10 mail.a.test\nmail.a.test A 30 127.0.0.2\n"
                        "b.test MX 30 10 mail.b.test\nmail.b.test A 30 127.0.0.3\n")
        self.dns = start(NameServer(("127.0.0.1", 0), load_zone(zone)))
        self.addCleanup(stop, self.dns)
        self.a_store = MailStore(self.root / "a.sqlite3")
        self.b_store = MailStore(self.root / "b.sqlite3")
        self.a = start(MailServer(("127.0.0.2", 0), "a.test", self.a_store,
                                  DNSResolver(*self.dns.server_address)))
        self.port = self.a.server_address[1]
        self.a.relay_port = self.port
        self.addCleanup(stop, self.a)
        self.b = self.start_b()
        self.addCleanup(lambda: stop(self.b) if self.b is not None else None)
        for host, user in [("127.0.0.2", "alice"), ("127.0.0.3", "bob")]:
            with MailClient(host, self.port) as client:
                self.assertEqual(client.register(user, "test-pass")["code"], 200)

    def start_b(self):
        return start(MailServer(("127.0.0.3", self.port), "b.test", self.b_store,
                                DNSResolver(*self.dns.server_address), self.port))

    def login(self, side):
        host, user = ("127.0.0.2", "alice") if side == "a" else ("127.0.0.3", "bob")
        client = MailClient(host, self.port).__enter__()
        self.addCleanup(client.close)
        self.assertEqual(client.login(user, "test-pass")["code"], 200)
        return client

    def raw(self, side="b"):
        client = self.login(side)
        return client.sock

    def assert_clean(self):
        self.assertEqual(list(self.a_store.staging.iterdir()), [])
        self.assertEqual(list(self.b_store.staging.iterdir()), [])

    def raw_command(self, sock, kind, expected, **fields):
        send_message(sock, {"type": kind, **fields})
        response = recv_message(sock)
        self.assertEqual((response["type"], response["code"]), (kind, expected), response)
        return response

    def request(self, attachments, to="bob@b.test"):
        return {"msg_id": str(uuid.uuid4()), "to": to, "subject": "Binary",
                "body": "Hello", "attachments": attachments}

    def test_one_mib_and_multiple_files_persistence_duplicate(self):
        path = self.root / "binary.bin"
        path.write_bytes(os.urandom(1_048_576))
        empty = self.root / "empty.txt"
        empty.touch()
        duplicate_name = self.root / "another"
        duplicate_name.mkdir()
        other = duplicate_name / path.name
        other.write_bytes(b"\x00\xff\n")
        paths = [path, empty, other]
        metadata = [file_info(p) for p in paths]
        alice, bob = self.login("a"), self.login("b")
        msg_id = str(uuid.uuid4())
        for _ in range(2):
            self.assertEqual(alice.send("bob@b.test", "Binary", "سلام", paths, msg_id)["code"], 200)
        self.assertEqual(len(bob.list()["messages"]), 1)
        self.assertEqual(alice.send("bob@b.test", "Changed", "سلام", paths, msg_id)["code"], 409)
        # Reopen the store and server to verify persistence of verified files.
        bob.close()
        stop(self.b)
        self.b = None
        self.b_store = MailStore(self.root / "b.sqlite3")
        self.b = self.start_b()
        bob = self.login("b")
        res, downloaded = bob.fetch(msg_id, self.root / "download")
        self.assertEqual(res["mail"]["attachments"], metadata)
        self.assertEqual([file_info(p) for p in downloaded], metadata)
        self.assertEqual([p.read_bytes() for p in downloaded], [p.read_bytes() for p in paths])
        self.assertTrue(bob.list()["messages"][0]["read"])
        self.assertEqual(bob.delete(msg_id)["code"], 200)
        self.assertEqual(bob.fetch(msg_id, self.root / "download")[0]["code"], 404)
        self.assertEqual(alice.send("bob@b.test", "Binary", "سلام", paths, msg_id)["code"], 200)
        self.assertEqual(bob.list()["messages"], [])
        self.assert_clean()
        print("1 MiB, empty file, repeated basename, SHA-256, restart, duplicate and delete: PASS",
              metadata, flush=True)

    def test_local_attachment(self):
        path = self.root / "local.txt"
        path.write_bytes(b"local attachment")
        alice = self.login("a")
        msg_id = str(uuid.uuid4())
        self.assertEqual(alice.send("alice@a.test", "local", "", [path], msg_id)["code"], 200)
        response, saved = alice.fetch(msg_id, self.root / "download")
        self.assertEqual(response["code"], 200)
        self.assertEqual(saved[0].read_bytes(), path.read_bytes())
        self.assert_clean()

    def test_invalid_metadata_and_missing_recipient_no_202(self):
        alice = self.raw("a")
        for bad in [{"name": "../x", "size": 1, "sha256": "a"*64},
                    {"name": "x", "size": True, "sha256": "a"*64},
                    {"name": "x", "size": -1, "sha256": "a"*64},
                    {"name": "x", "size": 1, "sha256": "G"*64},
                    {"name": "x"}]:
            self.raw_command(alice, "SEND", 400, **self.request([bad], "alice@a.test"))
        self.raw_command(alice, "SEND", 550,
                         **self.request([info("test.bin", b"abc")], "unknown@a.test"))
        self.raw_command(alice, "LIST", 200)
        self.assert_clean()

    def test_wrong_hash_drains_all_and_same_socket_list(self):
        alice = self.raw("a")
        req = self.request([info("wrong", b"abc"), info("second", b"12345")], "alice@a.test")
        self.raw_command(alice, "SEND", 202, **req)
        # Include the following JSON command in the same sendall to stress framing.
        from mailserver.protocol import encode_message
        alice.sendall(b"bad12345" + encode_message({"type": "LIST"}))
        bad = recv_message(alice)
        after = recv_message(alice)
        self.assertEqual(bad["code"], 451)
        self.assertIn("SHA-256", bad["message"])
        self.assertEqual(after, {"type": "LIST", "code": 200, "messages": []})
        self.assert_clean()
        print("Wrong SHA-256: 451; LIST on SAME TCP: 200; no stored mail", flush=True)

    def test_partial_timeout_connection_closed_and_no_mail(self):
        alice = self.raw("a")
        req = self.request([info("file", b"abcdef")], "alice@a.test")
        self.raw_command(alice, "SEND", 202, **req)
        alice.settimeout(14)
        alice.sendall(b"ab")
        begin = time.monotonic()
        self.assertEqual(alice.recv(1), b"")
        elapsed = time.monotonic() - begin
        self.assertGreaterEqual(elapsed, 9.5)
        self.assertLess(elapsed, 13)
        fresh = self.login("a")
        self.assertEqual(fresh.list()["messages"], [])
        self.assert_clean()
        print(f"Partial file: EOF after {elapsed:.2f}s; no mail; staging clean", flush=True)

    def test_disconnect_during_send_and_relay_cleans_staging(self):
        # Both ingress modes use the same verified staging path.
        alice = self.login("a")
        req = self.request([info("file", b"abcdef")], "alice@a.test")
        self.raw_command(alice.sock, "SEND", 202, **req)
        alice.sock.sendall(b"a")
        alice.close()
        with socket.create_connection(("127.0.0.3", self.port), timeout=5) as peer:
            self.raw_command(peer, "HELLO", 200, domain="a.test")
            req = self.request([info("file", b"abcdef")])
            self.raw_command(peer, "RELAY", 202, **req, **{"from": "alice@a.test"})
            peer.sendall(b"ab")
        limit = time.monotonic() + 2
        while (list(self.a_store.staging.iterdir()) or list(self.b_store.staging.iterdir())) and time.monotonic() < limit:
            time.sleep(.02)
        self.assert_clean()
        self.assertEqual(self.login("a").list()["messages"], [])
        self.assertEqual(self.login("b").list()["messages"], [])
        print("SEND and RELAY early disconnect: no incomplete email, no temporary files", flush=True)

    def test_interserver_disconnect_returns_451_no_retry(self):
        stop(self.b)
        self.b = None
        peer = socketserver.ThreadingTCPServer(("127.0.0.3", self.port), DroppingRelay,
                                               bind_and_activate=False)
        peer.allow_reuse_address = True
        peer.daemon_threads = True
        peer.relay_count = 0
        peer.relay_calls = 0
        peer.server_bind()
        peer.server_activate()
        start(peer)
        self.addCleanup(stop, peer)
        path = self.root / "file.bin"
        path.write_bytes(os.urandom(1_048_576))
        alice = self.login("a")
        mid = str(uuid.uuid4())
        begin = time.perf_counter()
        result = alice.send("bob@b.test", "interrupted", "", [path], mid)
        elapsed = time.perf_counter() - begin
        self.assertEqual(result["code"], 451)
        self.assertEqual(peer.relay_calls, 1)
        self.assert_clean()
        self.assertEqual(self.b_store.list_inbox("bob"), [])
        print("Peer cut connection during raw bytes:", result, "one RELAY only", flush=True)
        if os.environ.get("MINIMAIL_RESULTS_CSV"):
            metadata = file_info(path)
            record = dict.fromkeys(FIELDS, "")
            record.update(condition="local_interserver_disconnect", route="a.test->b.test",
                          file_bytes=metadata["size"], duration_seconds=f"{elapsed:.6f}",
                          send_seconds=f"{elapsed:.6f}", sha256=metadata["sha256"],
                          msg_id=mid, result="failure",
                          reason=result["message"])
            append_result(os.environ["MINIMAIL_RESULTS_CSV"], record)

    def test_client_bad_download_drains_and_publishes_nothing(self):
        server = start(socketserver.ThreadingTCPServer(("127.0.0.1", 0), BadDownload))
        self.addCleanup(stop, server)
        client = MailClient(*server.server_address).__enter__()
        self.addCleanup(client.close)
        output = self.root / "downloads"
        with self.assertRaises(HashMismatch):
            client.fetch(str(uuid.uuid4()), output)
        self.assertEqual(list(output.iterdir()), [])
        self.assertEqual(client.list()["code"], 200)
        client.close()
        print("Bad download: nothing published; connection synchronized", flush=True)

    def test_email_invisible_until_complete_and_failed_download_preserves_copy(self):
        data = os.urandom(2 * 1_048_576)
        req = self.request([info("large.bin", data)])
        with socket.create_connection(("127.0.0.3", self.port), timeout=10) as peer:
            self.raw_command(peer, "HELLO", 200, domain="a.test")
            self.raw_command(peer, "RELAY", 202, **req, **{"from": "alice@a.test"})
            peer.sendall(data[:1024])
            waiting_bob = self.login("b")
            self.assertEqual(waiting_bob.list()["messages"], [])
            waiting_bob.close()
            peer.sendall(data[1024:])
            self.assertEqual(recv_message(peer)["code"], 250)
        bob = self.login("b")
        response = self.raw_command(bob.sock, "FETCH", 200, msg_id=req["msg_id"])
        self.assertEqual(response["mail"]["attachments"], req["attachments"])
        self.assertTrue(bob.sock.recv(64))
        bob.close()  # Abort the first client download.
        fresh = self.login("b")
        result, paths = fresh.fetch(req["msg_id"], self.root / "download")
        self.assertEqual(result["code"], 200)
        self.assertEqual(paths[0].read_bytes(), data)
        self.assert_clean()
        print("Inbox invisible before final byte; retry FETCH verified original file", flush=True)

    def test_partial_download_cleanup(self):
        class Incomplete(socketserver.BaseRequestHandler):
            def handle(self):
                request = recv_message(self.request)
                send_message(self.request, {"type": "FETCH", "code": 200, "mail": {
                    "msg_id": request["msg_id"], "from": "a@a.test", "to": "b@b.test",
                    "subject": "", "body": "", "read": True,
                    "attachments": [info("partial.bin", b"full data")]}})
                self.request.sendall(b"fu")
        server = start(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Incomplete))
        self.addCleanup(stop, server)
        client = MailClient(*server.server_address).__enter__()
        self.addCleanup(client.close)
        output = self.root / "download"
        with self.assertRaises(OSError):
            client.fetch(str(uuid.uuid4()), output)
        self.assertEqual(list(output.iterdir()), [])
        self.assertIsNone(client.sock)
        print("Partial FETCH: no published file; connection closed", flush=True)

    def test_cli_end_to_end(self):
        source = self.root / "cli.bin"
        source.write_bytes(b"\x00\xffCLI")
        env = {**os.environ, "MINIMAIL_PASSWORD": "test-pass"}
        msg_id = str(uuid.uuid4())
        def cli(host, user, *args):
            result = subprocess.run([sys.executable, "-m", "client", "--host", host,
                                     "--port", str(self.port), "--user", user, *args],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout
        print(cli("127.0.0.2", "alice", "login"), flush=True)
        print(cli("127.0.0.2", "alice", "send", "--to", "bob@b.test",
                  "--subject", "CLI", "--attach", str(source), "--msg-id", msg_id), flush=True)
        self.assertIn(msg_id, cli("127.0.0.3", "bob", "list"))
        out = self.root / "cli-download"
        print(cli("127.0.0.3", "bob", "fetch", msg_id, "--output", str(out)), flush=True)
        self.assertEqual(next(out.rglob("cli.bin")).read_bytes(), source.read_bytes())
        self.assertIn('"code": 200', cli("127.0.0.3", "bob", "delete", msg_id))


if __name__ == "__main__":
    unittest.main()
