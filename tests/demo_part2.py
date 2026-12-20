"""Run a repeatable text-only smoke test against the Compose services.

Default: a.test <-> b.test.
--reference: also both directions between each own server and the real c.test.
This is a test client, not member 3's interactive CLI.
"""
import argparse
import json
import socket
import uuid
from contextlib import ExitStack

from mailserver.protocol import recv_message, send_message


def command(sock, label, name, expected, **fields):
    send_message(sock, {"type": name, **fields})
    response = recv_message(sock)
    print(label, json.dumps(response, ensure_ascii=False), flush=True)
    if response.get("type") != name or response.get("code") != expected:
        raise AssertionError(f"{label} {name}: expected {expected}, got {response}")
    return response


def verify_delivery(sender, sender_address, receiver, receiver_address):
    msg_id = str(uuid.uuid4())
    fields = {
        "msg_id": msg_id,
        "to": receiver_address,
        "subject": f"Text test: {sender_address} -> {receiver_address}",
        "body": "Hello from MiniMail! سلام از مینی‌میل",
        "attachments": [],
    }
    sent = command(sender, sender_address, "SEND", 200, **fields)
    assert sent["msg_id"] == msg_id
    items = command(receiver, receiver_address, "LIST", 200)["messages"]
    matching = [item for item in items if item["msg_id"] == msg_id]
    assert len(matching) == 1 and matching[0]["from"] == sender_address
    assert matching[0]["to"] == receiver_address and matching[0]["read"] is False
    read = command(receiver, receiver_address, "FETCH", 200, msg_id=msg_id)["mail"]
    assert read["from"] == sender_address and read["to"] == receiver_address
    assert read["subject"] == fields["subject"] and read["body"] == fields["body"]
    assert read["attachments"] == [] and read["read"] is True
    command(receiver, receiver_address, "DELETE", 200, msg_id=msg_id)
    print(f"PASS {sender_address} -> {receiver_address}", flush=True)


def verify_duplicate_and_failure(sender, sender_address, receiver, receiver_address):
    """Exercise exact duplicate semantics and the recipient-not-found path."""
    msg_id = str(uuid.uuid4())
    fields = {
        "msg_id": msg_id,
        "to": receiver_address,
        "subject": "Duplicate reference test",
        "body": "Original message",
        "attachments": [],
    }
    for _ in range(2):
        response = command(sender, sender_address, "SEND", 200, **fields)
        assert response["msg_id"] == msg_id
    conflict = command(sender, sender_address, "SEND", 409,
                       **{**fields, "body": "Changed message"})
    assert conflict["msg_id"] == msg_id
    items = command(receiver, receiver_address, "LIST", 200)["messages"]
    assert sum(item["msg_id"] == msg_id for item in items) == 1
    original = command(receiver, receiver_address, "FETCH", 200, msg_id=msg_id)["mail"]
    assert original["body"] == fields["body"]
    command(receiver, receiver_address, "DELETE", 200, msg_id=msg_id)
    missing = f"missing-{uuid.uuid4().hex}@{receiver_address.split('@')[1]}"
    command(sender, sender_address, "SEND", 550,
            **{**fields, "msg_id": str(uuid.uuid4()), "to": missing})
    print(f"PASS duplicate/conflict/missing-recipient: {sender_address} -> {receiver_address}",
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--a-host")
    parser.add_argument("--b-host")
    parser.add_argument("--c-host")
    parser.add_argument("--a-port", type=int, default=2525)
    parser.add_argument("--b-port", type=int, default=2526)
    parser.add_argument("--c-port", type=int, default=2527)
    parser.add_argument("--reference", action="store_true")
    args = parser.parse_args()
    suffix = uuid.uuid4().hex[:8]
    accounts = [
        ("a.test", args.a_host or args.host, args.a_port, f"alice-{suffix}", "demo-password", True),
        ("b.test", args.b_host or args.host, args.b_port, f"bob-{suffix}", "demo-password", True),
    ]
    if args.reference:
        accounts.append(("c.test", args.c_host or args.host, args.c_port, "carol", "carol-pass", False))
    with ExitStack() as stack:
        connections = []
        for domain, host, port, user, password, register in accounts:
            sock = stack.enter_context(socket.create_connection((host, port), timeout=10))
            label = f"{user}@{domain}"
            if register:
                command(sock, label, "REGISTER", 200, user=user, password=password)
            command(sock, label, "LOGIN", 200, user=user, password=password)
            connections.append((sock, label))
        for i, (sender, sender_address) in enumerate(connections):
            for j, (receiver, receiver_address) in enumerate(connections):
                if i != j:
                    verify_delivery(sender, sender_address, receiver, receiver_address)
        if args.reference:
            # Exercise interoperability failures in both directions with the real reference.
            for sender_idx, receiver_idx in [(0, 2), (2, 0), (1, 2), (2, 1)]:
                verify_duplicate_and_failure(*connections[sender_idx], *connections[receiver_idx])
        for sock, label in connections:
            command(sock, label, "QUIT", 200)
    print("All requested text-only inter-domain paths passed.")


if __name__ == "__main__":
    main()
