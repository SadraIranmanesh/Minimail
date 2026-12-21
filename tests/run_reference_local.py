"""Reproduce the genuine reference interoperability test without Docker (Linux).

Use Python 3.12. This extracts only the official minimail_ref package from the
course image into a temporary directory, executes it unchanged, and adapts its
wildcard bind to a separate loopback IP with a raw TCP forwarder. It does NOT
replace the Docker integration test or modify reference mail/DNS logic.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
ZONE = """a.test MX 30 10 mail.a.test
mail.a.test A 30 127.0.0.2
b.test MX 30 10 mail.b.test
mail.b.test A 30 127.0.0.3
c.test MX 30 10 mail.c.test
mail.c.test A 30 127.0.0.4
"""


def extract_reference(image, destination):
    """Read the standard docker-save manifest and extract just the app package."""
    with tarfile.open(image, "r:*") as archive:
        manifest = json.load(archive.extractfile("manifest.json"))
        entry = next((e for e in manifest
                      if "minimail-reference:1.0" in e.get("RepoTags", [])), None)
        if entry is None:
            raise ValueError("Expected the official minimail-reference:1.0 image")
        config = json.load(archive.extractfile(entry["Config"]))
        if config["config"]["Cmd"] != ["python", "-m", "minimail_ref"]:
            raise ValueError("Unexpected reference entrypoint")
        # Only the small application layer is needed; no base OS files.
        for layer in reversed(entry["Layers"]):
            with archive.extractfile(layer) as blob:
                with tarfile.open(fileobj=blob, mode="r:*") as layer_tar:
                    members = [m for m in layer_tar.getmembers()
                               if m.name == "app/minimail_ref" or
                               m.name.startswith("app/minimail_ref/")]
                    if members:
                        layer_tar.extractall(destination, members=members, filter="data")
                        break
    app = destination / "app"
    if not (app / "minimail_ref" / "__main__.pyc").is_file() and not (
            app / "minimail_ref" / "__main__.py").is_file():
        raise ValueError("Official reference app not found in image")
    return app


class TCPForwarder(socketserver.BaseRequestHandler):
    """Forward bytes unchanged; this is a port adapter, not a mock mail server."""
    def handle(self):
        try:
            with socket.create_connection(("127.0.0.1", 2527), timeout=10) as dest:
                dest.settimeout(None)
                self.request.settimeout(None)
                streams = [self.request, dest]
                while True:
                    readable, _, _ = select.select(streams, [], [], 15)
                    if not readable:
                        return
                    for src in readable:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (dest if src is self.request else self.request).sendall(chunk)
        except OSError:
            return


class ForwardingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def wait_port(address):
    for _ in range(100):
        try:
            with socket.create_connection(address, timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"{address} not ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="path to minimail-reference-1.0.tar.gz")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "results/final")
    parser.add_argument("--csv", type=Path, default=ROOT / "results/results.csv")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12):
        parser.error("Use Python 3.12 to match the supplied reference image bytecode")
    image = args.image.resolve()
    outdir = args.output_dir.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    with image.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app = extract_reference(image, tmp)
        zone = tmp / "zones.txt"
        zone.write_text(ZONE, encoding="utf-8")
        procs = []
        log_path = outdir / "reference-local-server.log"
        out_path = outdir / "reference-local-output.txt"
        with log_path.open("w", encoding="utf-8") as log:
            log.write(
                f"Official image SHA-256: {sha256}\n"
                f"Unmodified minimail_ref; Python {sys.version.split()[0]}; "
                "c.test TCP port 2525 forwarded to reference port 2527 "
                "using raw TCP; DNS UDP 5353. Not Docker.\n"
            )
            log.flush()

            def launch(module, cwd=ROOT, **settings):
                procs.append(subprocess.Popen(
                    [sys.executable, "-m", module], cwd=cwd,
                    env={**os.environ, "PYTHONUNBUFFERED": "1", **settings},
                    stdout=log, stderr=subprocess.STDOUT,
                ))

            try:
                launch("nameserver", HOST="127.0.0.1", PORT="5353", ZONE_FILE=str(zone))
                for domain, ip, data in [
                    ("a.test", "127.0.0.2", "a"),
                    ("b.test", "127.0.0.3", "b"),
                ]:
                    launch("mailserver", HOST=ip, PORT="2525", DOMAIN=domain,
                           DATA_DIR=str(tmp / data), NAME_SERVER="127.0.0.1",
                           NAME_SERVER_PORT="5353", RELAY_PORT="2525")
                launch("minimail_ref", cwd=app, PORT="2527", DOMAIN="c.test",
                       DATA_DIR=str(tmp / "c"), NAME_SERVER="127.0.0.1:5353",
                       ACCOUNTS="carol:carol-pass,dave:dave-pass")
                for address in [("127.0.0.2", 2525), ("127.0.0.3", 2525), ("127.0.0.1", 2527)]:
                    wait_port(address)
                if any(p.poll() is not None for p in procs):
                    raise RuntimeError("Server exited; inspect server log")
                with ForwardingServer(("127.0.0.4", 2525), TCPForwarder) as forwarder:
                    thread = threading.Thread(target=forwarder.serve_forever, daemon=True)
                    thread.start()
                    try:
                        with out_path.open("w", encoding="utf-8") as out:
                            subprocess.run(
                                [sys.executable, "-m", "tests.demo_part2",
                                 "--a-host", "127.0.0.2", "--b-host", "127.0.0.3",
                                 "--b-port", "2525", "--c-host", "127.0.0.1",
                                 "--c-port", "2527", "--reference"],
                                cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, check=True,
                            )
                            subprocess.run(
                                [sys.executable, "-m", "tests.demo_full",
                                 "--a-host", "127.0.0.2", "--b-host", "127.0.0.3",
                                 "--b-port", "2525", "--c-host", "127.0.0.1",
                                 "--c-port", "2527", "--reference",
                                 "--condition", "local_loopback_no_netem",
                                 "--run-id", "local-reference",
                                 "--verify-duplicates",
                                 "--csv", str(args.csv.resolve())],
                                cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, check=True,
                            )
                    finally:
                        forwarder.shutdown()
            finally:
                for p in procs:
                    if p.poll() is None:
                        p.terminate()
                for p in procs:
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
    print(out_path.read_text(encoding="utf-8"))
    print(f"Reference server evidence: {log_path}")


if __name__ == "__main__":
    main()
