"""One-MiB verified end-to-end transfer experiment and reference interoperability."""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import tempfile
import time
import uuid

from client import MailClient
from mailserver.attachments import file_info

FIELDS = ["condition", "run_id", "route", "file_bytes", "duration_seconds", "result",
          "send_seconds", "fetch_seconds", "sha256", "received_sha256",
          "msg_id", "reason"]


def append_result(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    if not write_header:
        with path.open(newline="", encoding="utf-8") as file:
            if next(csv.reader(file)) != FIELDS:
                raise ValueError(f"{path}: incompatible CSV columns")
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow(record)


def account(endpoint, user, password, register):
    if register:
        with MailClient(*endpoint) as client:
            response = client.register(user, password)
            assert response["code"] == 200, response
    with MailClient(*endpoint) as client:
        response = client.login(user, password)
        assert response["code"] == 200, response


def transfer(route, accounts, source, directory, condition, csv_path, run_id="", verify_duplicates=False):
    a, b = route
    src_ep, src_user, src_pass, src_domain = accounts[a]
    dst_ep, dst_user, dst_pass, dst_domain = accounts[b]
    to = f"{dst_user}@{dst_domain}"
    src_info = file_info(source)
    msg_id = str(uuid.uuid4())
    record = dict.fromkeys(FIELDS, "")
    record.update(condition=condition, run_id=run_id, route=f"{src_domain}->{dst_domain}",
                  file_bytes=src_info["size"], sha256=src_info["sha256"],
                  msg_id=msg_id, result="failure")
    t0 = time.perf_counter()
    try:
        with MailClient(*src_ep) as client:
            assert client.login(src_user, src_pass)["code"] == 200
            start = time.perf_counter()
            sent = client.send(to, "1 MiB attachment test", "سلام / binary file",
                               [source], msg_id)
            record["send_seconds"] = f"{time.perf_counter()-start:.6f}"
            assert sent["code"] == 200, sent
        with MailClient(*dst_ep) as client:
            assert client.login(dst_user, dst_pass)["code"] == 200
            before = client.list()
            items = [m for m in before["messages"] if m["msg_id"] == msg_id]
            assert len(items) == 1 and items[0]["read"] is False
            start = time.perf_counter()
            fetched, paths = client.fetch(msg_id, directory)
            record["fetch_seconds"] = f"{time.perf_counter()-start:.6f}"
            assert fetched["code"] == 200 and len(paths) == 1
            received = file_info(paths[0])
            record["received_sha256"] = received["sha256"]
            assert received == src_info, (received, src_info)
            assert fetched["mail"]["from"] == f"{src_user}@{src_domain}"
            assert fetched["mail"]["to"] == to
            assert fetched["mail"]["subject"] == "1 MiB attachment test"
            assert fetched["mail"]["body"] == "سلام / binary file"
            assert fetched["mail"]["attachments"] == [src_info]
            assert fetched["mail"]["read"] is True
            record["duration_seconds"] = f"{time.perf_counter()-t0:.6f}"
            assert client.delete(msg_id)["code"] == 200
            assert client.fetch(msg_id, directory)[0]["code"] == 404
        if verify_duplicates:
            # Even deleted messages retain the identity/hash of the original delivery.
            with MailClient(*src_ep) as client:
                assert client.login(src_user, src_pass)["code"] == 200
                repeated = client.send(to, "1 MiB attachment test", "سلام / binary file",
                                       [source], msg_id)
                assert repeated["code"] == 200, repeated
                changed = client.send(to, "Different content", "سلام / binary file",
                                      [source], msg_id)
                assert changed["code"] == 409, changed
            with MailClient(*dst_ep) as client:
                assert client.login(dst_user, dst_pass)["code"] == 200
                assert not any(m["msg_id"] == msg_id for m in client.list()["messages"])
            print(f"PASS attachment replay after DELETE {record['route']}: 200/409, no resurrection",
                  flush=True)
        record["result"] = "success"
    except Exception as error:
        record["reason"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        if not record["duration_seconds"]:
            record["duration_seconds"] = f"{time.perf_counter()-t0:.6f}"
        append_result(csv_path, record)
        print(record, flush=True)
    print(f"PASS {record['route']} bytes={src_info['size']} sha256={src_info['sha256']}",
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a-host", default="127.0.0.1")
    parser.add_argument("--b-host", default="127.0.0.1")
    parser.add_argument("--c-host", default="127.0.0.1")
    parser.add_argument("--a-port", type=int, default=2525)
    parser.add_argument("--b-port", type=int, default=2526)
    parser.add_argument("--c-port", type=int, default=2527)
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--route", choices=["ab", "ba", "ac", "ca", "bc", "cb"])
    parser.add_argument("--condition", default="docker_normal")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--verify-duplicates", action="store_true")
    parser.add_argument("--csv", default="results/results.csv")
    args = parser.parse_args()
    suffix = uuid.uuid4().hex[:8]
    accounts = {
        "a": ((args.a_host, args.a_port), "alice-" + suffix, "test-pass", "a.test"),
        "b": ((args.b_host, args.b_port), "bob-" + suffix, "test-pass", "b.test"),
    }
    if args.reference or (args.route and "c" in args.route):
        accounts["c"] = ((args.c_host, args.c_port), "carol", "carol-pass", "c.test")
    for key, (ep, user, password, _) in accounts.items():
        account(ep, user, password, key != "c")
    routes = ([args.route] if args.route else
              ["ab", "ba", "ac", "ca", "bc", "cb"] if args.reference else ["ab", "ba"])
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        source = directory / "sample-1MiB.bin"
        # Deterministic binary fixture; regenerate rather than committing 1 MiB.
        source.write_bytes(hashlib.shake_256(b"MiniMail course verified test v1").digest(1_048_576))
        for route in routes:
            transfer(route, accounts, source, directory / "downloads",
                     args.condition, args.csv, args.run_id, args.verify_duplicates)
    print("ALL REQUESTED ATTACHMENT PATHS PASSED", flush=True)


if __name__ == "__main__":
    main()
