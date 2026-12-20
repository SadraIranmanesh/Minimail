import argparse
import json
import socket
import uuid

from mailserver.protocol import recv_message, send_message


def command(sock, label, name, expected, **fields):
    send_message(sock, {"type": name, **fields})
    response = recv_message(sock)
    print(label, json.dumps(response, ensure_ascii=False))
    if response["type"] != name or response["code"] != expected:
        raise SystemExit(f"{label} {name}: expected code {expected}")
    return response


def main():
    parser = argparse.ArgumentParser(description="MiniMail part 1: send, read and delete")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2525)
    parser.add_argument("--domain", default="a.test")
    args = parser.parse_args()
    address = (args.host, args.port)
    suffix = uuid.uuid4().hex[:8]
    msg_id = str(uuid.uuid4())

    with socket.create_connection(address, timeout=5) as alice:
        with socket.create_connection(address, timeout=5) as bob:
            for sock, name in ((alice, "alice"), (bob, "bob")):
                fields = {"user": f"{name}-{suffix}", "password": "demo-password"}
                command(sock, name, "REGISTER", 200, **fields)
                command(sock, name, "LOGIN", 200, **fields)

            command(alice, "alice", "SEND", 200, msg_id=msg_id,
                    to=f"bob-{suffix}@{args.domain}", subject="سلام",
                    body="این پیام آزمایشی شمارهٔ ۱ است.", attachments=[])
            inbox = command(bob, "bob", "LIST", 200)["messages"]
            assert inbox[0]["msg_id"] == msg_id and inbox[0]["read"] is False
            command(alice, "alice", "FETCH", 404, msg_id=msg_id)
            mail = command(bob, "bob", "FETCH", 200, msg_id=msg_id)["mail"]
            assert mail["read"] is True
            command(bob, "bob", "DELETE", 200, msg_id=msg_id)
            assert command(bob, "bob", "LIST", 200)["messages"] == []
            command(alice, "alice", "QUIT", 200)
            command(bob, "bob", "QUIT", 200)


if __name__ == "__main__":
    main()
