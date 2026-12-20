import os
import re
import select
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mailserver.protocol import MAX_PAYLOAD, encode_message, recv_message, send_message


def request(sock, command, **fields):
    send_message(sock, {"type": command, **fields})
    return recv_message(sock)


def raw_frame(payload):
    return struct.pack("!I", len(payload)) + payload


class PartOneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name)
        self.log_path = Path(os.environ.get(
            "MINIMAIL_TEST_LOG", self.data_dir / "server.log"
        ))
        self.start_server()

    def start_server(self):
        env = {
            **os.environ,
            "HOST": "127.0.0.1",
            "PORT": "0",
            "DOMAIN": "a.test",
            "NAME_SERVER": "",
            "DATA_DIR": str(self.data_dir),
        }
        with self.log_path.open("ab") as log:
            log.write(f"\n--- {self.id()} ---\n".encode())
            log.flush()
            offset = log.tell()
            self.server = subprocess.Popen(
                [sys.executable, "-m", "mailserver"], env=env,
                stdout=log, stderr=subprocess.STDOUT,
            )
        self.addCleanup(self.stop_server, self.server)

        deadline = time.monotonic() + 5
        with self.log_path.open(encoding="utf-8", errors="replace") as log:
            while time.monotonic() < deadline:
                log.seek(offset)
                startup = log.read()
                match = re.search(r"listening on 127\.0\.0\.1:(\d+)", startup)
                if match is not None:
                    self.port = int(match.group(1))
                    return
                if self.server.poll() is not None:
                    self.fail(f"Server stopped during startup\n{startup}")
                time.sleep(0.02)
        self.fail("Server did not start")

    @staticmethod
    def stop_server(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def connect(self):
        return socket.create_connection(("127.0.0.1", self.port), timeout=5)

    def expect(self, sock, command, code, **fields):
        response = request(sock, command, **fields)
        self.assertEqual(response["type"], command)
        self.assertIs(type(response["code"]), int)
        self.assertEqual(response["code"], code, response)
        return response

    def register_and_login(self, sock, user):
        self.expect(sock, "REGISTER", 200, user=user, password="test-pass")
        self.expect(sock, "LOGIN", 200, user=user, password="test-pass")

    @staticmethod
    def mail(**changes):
        return {
            "msg_id": str(uuid.uuid4()),
            "to": "bob@a.test",
            "subject": "سلام",
            "body": "این یک پیام آزمایشی است.",
            "attachments": [],
            **changes,
        }

    def test_account_commands_and_connection_state(self):
        with self.connect() as sock:
            self.expect(sock, "LIST", 403)
            self.expect(sock, "REGISTER", 400, user="alice")
            self.expect(sock, "REGISTER", 400, user="", password="test-pass")
            self.expect(sock, "REGISTER", 400, user="alice@a.test", password="test-pass")
            self.expect(sock, "REGISTER", 400, user="alice", password="")
            self.expect(sock, "REGISTER", 200, user="alice", password="test-pass")
            self.expect(sock, "LIST", 403)
            self.expect(sock, "REGISTER", 409, user="alice", password="other")
            self.expect(sock, "LOGIN", 400, user="alice")
            self.expect(sock, "LOGIN", 401, user="unknown", password="test-pass")
            self.expect(sock, "LOGIN", 401, user="alice", password="wrong")
            self.expect(sock, "LOGIN", 200, user="alice", password="test-pass")
            self.expect(sock, "LOGIN", 403, user="alice", password="test-pass")
            self.expect(sock, "REGISTER", 403, user="other", password="test-pass")
            self.expect(sock, "QUIT", 200)
            self.assertEqual(sock.recv(1), b"")
        with self.connect() as fresh:
            self.expect(fresh, "LIST", 403)
        print("REGISTER 200/400/409; LOGIN 200/400/401/403; QUIT 200 + EOF")

    def test_send_list_fetch_delete_and_mailbox_privacy(self):
        with self.connect() as alice, self.connect() as bob:
            self.register_and_login(alice, "alice")
            self.register_and_login(bob, "bob")
            mail = self.mail()
            msg_id = mail["msg_id"]
            send = self.expect(alice, "SEND", 200, **mail, **{"from": "other@a.test"})
            self.assertEqual(send["msg_id"], msg_id)

            expected_item = {
                "msg_id": msg_id, "from": "alice@a.test", "to": "bob@a.test",
                "subject": mail["subject"], "read": False,
            }
            print("SEND", send)
            self.assertEqual(self.expect(alice, "LIST", 200)["messages"], [])
            for _ in range(2):
                self.assertEqual(self.expect(bob, "LIST", 200)["messages"], [expected_item])
            self.expect(alice, "FETCH", 404, msg_id=msg_id)
            self.expect(alice, "DELETE", 404, msg_id=msg_id)
            fetched = self.expect(bob, "FETCH", 200, msg_id=msg_id)["mail"]
            self.assertEqual(fetched, {
                **expected_item, "read": True, "body": mail["body"], "attachments": [],
            })
            print("FETCH", fetched)
            self.assertEqual(
                self.expect(bob, "LIST", 200)["messages"], [{**expected_item, "read": True}]
            )
            self.expect(bob, "DELETE", 200, msg_id=msg_id)
            self.expect(bob, "DELETE", 404, msg_id=msg_id)
            self.expect(bob, "FETCH", 404, msg_id=msg_id)
            self.assertEqual(self.expect(bob, "LIST", 200)["messages"], [])
        print("UTF-8 message: SEND 200, LIST unread, FETCH read, DELETE 200, then FETCH 404")

    def test_accounts_inbox_and_deletion_persist_after_restart(self):
        keep = self.mail()
        delete = self.mail(subject="Delete this")
        with self.connect() as alice, self.connect() as bob:
            self.register_and_login(alice, "alice")
            self.register_and_login(bob, "bob")
            self.expect(alice, "SEND", 200, **keep)
            self.expect(alice, "SEND", 200, **delete)
            self.expect(bob, "FETCH", 200, msg_id=keep["msg_id"])
            self.expect(bob, "DELETE", 200, msg_id=delete["msg_id"])

        self.stop_server(self.server)
        self.start_server()
        with self.connect() as alice, self.connect() as bob:
            self.expect(alice, "LOGIN", 200, user="alice", password="test-pass")
            self.expect(bob, "LOGIN", 200, user="bob", password="test-pass")
            self.expect(alice, "SEND", 200, **delete)
            self.expect(alice, "SEND", 409, **{**delete, "subject": "Changed"})
            messages = self.expect(bob, "LIST", 200)["messages"]
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0]["msg_id"], keep["msg_id"])
            self.assertIs(messages[0]["read"], True)
            self.expect(bob, "FETCH", 404, msg_id=delete["msg_id"])
        print("Restart: accounts, inbox and read state persisted; deleted mail stayed deleted")

    def test_passwords_use_distinct_salts(self):
        with self.connect() as sock:
            for user in ("alice", "bob"):
                self.expect(sock, "REGISTER", 200, user=user, password="same-password")
        with sqlite3.connect(self.data_dir / "minimail.sqlite3") as db:
            rows = db.execute("SELECT salt, password_hash FROM accounts").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0][0], rows[1][0])
        self.assertNotEqual(rows[0][1], rows[1][1])
        for salt, digest in rows:
            self.assertEqual(len(salt), 16)
            self.assertEqual(len(digest), 32)
            self.assertNotEqual(digest, b"same-password")

    def test_invalid_send_and_unknown_destination(self):
        with self.connect() as sock:
            self.expect(sock, "SEND", 403, **self.mail())
            self.register_and_login(sock, "alice")
            self.expect(sock, "RELAY", 403)
            for change in (
                {"msg_id": "bad-id"}, {"body": 42}, {"to": "bob"},
                {"attachments": None}, {"attachments": [{"name": "a.txt"}]},
            ):
                self.expect(sock, "SEND", 400, **self.mail(**change))
            self.expect(sock, "SEND", 550, **self.mail(to="bob@another.test"))
            self.expect(sock, "SEND", 550, **self.mail())
            self.expect(sock, "FETCH", 400, msg_id="bad-id")
            self.expect(sock, "DELETE", 400, msg_id="bad-id")
            self.expect(sock, "SEND", 200, **self.mail(to="alice@a.test", subject="", body=""))

    def test_fragmented_and_concatenated_tcp_frames(self):
        with self.connect() as sock:
            frame = encode_message({"type": "REGISTER", "user": "ali", "password": "رمز"})
            sock.sendall(frame[:2])
            self.assertFalse(select.select([sock], [], [], 0.1)[0])
            sock.sendall(frame[2:10])
            self.assertFalse(select.select([sock], [], [], 0.1)[0])
            sock.sendall(frame[10:])
            self.assertEqual(recv_message(sock), {"type": "REGISTER", "code": 200})

            combined = encode_message({"type": "LOGIN", "user": "ali", "password": "رمز"})
            combined += encode_message({"type": "LIST", "extra": True})
            sock.sendall(combined)
            self.assertEqual(recv_message(sock), {"type": "LOGIN", "code": 200})
            self.assertEqual(recv_message(sock), {"type": "LIST", "code": 200, "messages": []})
        print("Split header and payload: REGISTER 200; joined frames: LOGIN 200 then LIST 200")

    def test_invalid_json_and_length_are_handled(self):
        with self.connect() as sock:
            for bad_frame in (
                b"[]", b"{", b'{"type":"QUIT","extra":NaN}', b"\xff", b'{"type":"WHAT"}',
                b'{"type":"list"}', b'{"type":3}',
            ):
                sock.sendall(raw_frame(bad_frame))
                response = recv_message(sock)
                self.assertEqual((response["type"], response["code"]), ("ERROR", 400))
            self.expect(sock, "LOGIN", 400, user="a", password=4)
            self.expect(sock, "QUIT", 200)
        for size in (0, MAX_PAYLOAD + 1):
            with self.connect() as sock:
                sock.sendall(struct.pack("!I", size))
                response = recv_message(sock)
                self.assertEqual((response["type"], response["code"]), ("ERROR", 400))
                self.assertEqual(sock.recv(1), b"")
        with self.connect() as sock:
            self.expect(sock, "QUIT", 200)

    def test_maximum_frame_size(self):
        with self.connect() as sock:
            quit_payload = b'{"type":"QUIT"}'
            payload = quit_payload + b" " * (MAX_PAYLOAD - len(quit_payload))
            sock.sendall(raw_frame(payload))
            self.assertEqual(recv_message(sock), {"type": "QUIT", "code": 200})

    def test_mail_too_large_to_fetch_is_not_stored(self):
        with self.connect() as sock:
            self.register_and_login(sock, "alice")
            mail = self.mail(to="alice@a.test", subject="", body="")
            empty_frame = encode_message({"type": "SEND", **mail})
            mail["body"] = "x" * (MAX_PAYLOAD + 4 - len(empty_frame))
            self.expect(sock, "SEND", 400, **mail)
            self.assertEqual(self.expect(sock, "LIST", 200)["messages"], [])

    def test_five_clients_while_another_client_is_slow(self):
        barrier = threading.Barrier(5, timeout=5)

        def run_client(index):
            with self.connect() as sock:
                barrier.wait()
                self.register_and_login(sock, f"user{index}")
                return self.expect(sock, "LIST", 200)["code"]

        with self.connect() as slow:
            slow.sendall(b"\x00\x00")
            with ThreadPoolExecutor(max_workers=5) as pool:
                codes = list(pool.map(run_client, range(1, 6)))
            self.assertEqual(codes, [200] * 5)
        with self.connect() as fresh:
            self.expect(fresh, "QUIT", 200)
        print(f"5 concurrent LIST responses: {codes}; a sixth socket held a partial header")

    def test_concurrent_retries_store_one_mail(self):
        mail = self.mail()
        barrier = threading.Barrier(3, timeout=5)

        def retry(changes):
            with self.connect() as sock:
                self.expect(sock, "LOGIN", 200, user="alice", password="test-pass")
                barrier.wait()
                return request(sock, "SEND", **{**mail, **changes})["code"]

        with self.connect() as bob, self.connect() as alice:
            self.register_and_login(bob, "bob")
            self.register_and_login(alice, "alice")
            self.expect(alice, "SEND", 200, **mail)
            with ThreadPoolExecutor(max_workers=3) as pool:
                codes = list(pool.map(retry, [{}, {}, {"subject": "Different"}]))
            self.assertEqual(codes, [200, 200, 409])
            self.assertEqual(len(self.expect(bob, "LIST", 200)["messages"]), 1)
        print(f"Concurrent replays: {codes}; inbox entries: 1")

    def test_partial_frame_timeout_closes_only_its_connection(self):
        with self.connect() as stalled, self.connect() as other:
            stalled.settimeout(13)
            stalled.sendall(b"\x00\x00")
            self.expect(other, "QUIT", 200)
            self.assertEqual(stalled.recv(1), b"")
        with self.connect() as fresh:
            self.expect(fresh, "QUIT", 200)
        print("Partial frame timed out; independent connections still worked")


if __name__ == "__main__":
    unittest.main()
