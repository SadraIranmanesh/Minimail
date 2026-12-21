"""Run PDF section 9 using real Docker netem, tcpdump, and tshark.

Run only on this project's isolated lab containers, with all four services UP.
No traffic or packet numbers are fabricated. Every capture is taken in mail-a.
"""
import argparse
import csv
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/docker"
RESULTS = ROOT / "results/results.csv"
SERVERS = ("mail-a", "mail-b")
PACKET_FIELDS = ["condition", "pcap", "kind", "frame", "tcp_stream", "src", "dst", "info"]


def docker(*args, check=True, capture=False, **kwargs):
    command = ["docker", "compose", *map(str, args)]
    return subprocess.run(command, cwd=ROOT, check=check, text=True,
                          capture_output=capture, **kwargs)


def inside(service, *args, **kwargs):
    return docker("exec", "-T", service, *args, **kwargs)


def wait_port(port, limit=30):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.5):
                return
        except OSError:
            time.sleep(.25)
    raise RuntimeError(f"Service on host port {port} did not become ready")


def status(service, dev):
    return inside(service, "tc", "qdisc", "show", "dev", dev, capture=True).stdout.strip()


def addr(service, dev):
    result = inside(service, "ip", "-4", "-o", "addr", "show", "dev", dev, capture=True)
    found = re.search(r"\binet ([0-9.]+)/", result.stdout)
    if not found:
        raise RuntimeError(f"No IPv4 on {service}:{dev}")
    return found[1]


def add_netem(devices):
    added = []
    try:
        for service, dev in devices.items():
            inside(service, "tc", "qdisc", "add", "dev", dev, "root",
                   "netem", "delay", "10ms", "loss", "1%")
            added.append((service, dev))
            current = status(service, dev)
            print(service, current, flush=True)
            if "netem" not in current:
                raise RuntimeError("netem configuration missing")
        return added
    except Exception:
        remove_netem(added)
        raise


def remove_netem(added):
    for service, dev in reversed(added):
        result = inside(service, "tc", "qdisc", "del", "dev", dev, "root",
                        check=False, capture=True)
        if result.returncode:
            print(f"WARNING: remove netem manually from {service}:{dev}: {result.stderr}",
                  file=sys.stderr)


def start_capture(dev, tag):
    remote = f"/tmp/minimail-{tag}.pcap"
    pidfile = f"/tmp/minimail-{tag}.pid"
    docker("exec", "-T", "-d", "mail-a", "sh", "-c",
           'echo $$ > "$1"; exec tcpdump -i "$2" -s 0 -U -n -w "$3" "udp port 53 or tcp port 2525"',
           "sh", pidfile, dev, remote)
    # Wait until tcpdump has opened the output and is alive.
    for _ in range(40):
        check = inside("mail-a", "sh", "-c",
                       'test -s "$1" && test -s "$2" && kill -0 "$(cat "$2")"',
                       "sh", remote, pidfile, check=False, capture=True)
        if check.returncode == 0:
            return remote, pidfile
        time.sleep(.25)
    inside("mail-a", "sh", "-c", 'if test -s "$1"; then kill -INT "$(cat "$1")" 2>/dev/null || true; fi',
           "sh", pidfile, check=False, capture=True)
    raise RuntimeError("tcpdump did not become ready inside mail-a")


def stop_capture(remote, pidfile, local):
    # SIGINT requests tcpdump's orderly pcap flush, before copying.
    result = inside("mail-a", "sh", "-c", 'kill -INT "$(cat "$1")"',
                    "sh", pidfile, check=False, capture=True)
    if result.returncode:
        raise RuntimeError("Could not stop tcpdump: " + result.stderr)
    for _ in range(40):
        if inside("mail-a", "sh", "-c", 'kill -0 "$(cat "$1")" 2>/dev/null',
                  "sh", pidfile, check=False, capture=True).returncode:
            break
        time.sleep(.1)
    docker("cp", f"mail-a:{remote}", local)
    if local.stat().st_size <= 24:
        raise RuntimeError(f"Empty capture: {local}")


def packet_rows(remote, local, condition, a_ip, b_ip):
    def query(kind, filt, count):
        args = ["tshark", "-n", "-r", remote, "-Y", filt, "-T", "fields",
                "-E", "separator=/t", "-E", "occurrence=f"]
        for field in ("frame.number", "tcp.stream", "ip.src", "ip.dst", "_ws.col.Info"):
            args.extend(["-e", field])
        output = inside("mail-a", *args, capture=True).stdout
        result = []
        for line in output.splitlines()[:count]:
            values = line.split("\t", 4)
            if len(values) < 5:
                values += [""] * (5-len(values))
            result.append(dict(zip(PACKET_FIELDS, [condition, local.name, kind, *values])))
        return result

    # Identify the inter-server relay connection, not host client connection.
    syn = query("TCP_SYN", f"ip.src == {a_ip} && ip.dst == {b_ip} && tcp.dstport == 2525"
                " && tcp.flags.syn == 1 && tcp.flags.ack == 0", 1)
    rows = syn[:]
    if syn and syn[0]["tcp_stream"]:
        stream = syn[0]["tcp_stream"]
        rows += query("TCP_SYN_ACK", f"tcp.stream == {stream} && tcp.flags.syn == 1 && tcp.flags.ack == 1", 1)
        rows += query("TCP_ACK", f"tcp.stream == {stream} && ip.src == {a_ip} && tcp.flags.syn == 0"
                      " && tcp.flags.ack == 1 && tcp.len == 0", 1)
    rows += query("DNS_QUERY", "dns.flags.response == 0 && udp.dstport == 53", 2)
    rows += query("DNS_RESPONSE", "dns.flags.response == 1 && udp.srcport == 53", 2)
    # Filter capture to actual packets classified by Wireshark's TCP analysis.
    if syn and syn[0]["tcp_stream"]:
        rows += query("TCP_RETRANSMISSION",
                      f"tcp.stream == {syn[0]['tcp_stream']} && "
                      "(tcp.analysis.retransmission || tcp.analysis.fast_retransmission || "
                      "tcp.analysis.spurious_retransmission)", 10)
    return rows


def append_packets(rows):
    path = OUT / "packet-evidence.csv"
    header = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=PACKET_FIELDS)
        if header:
            writer.writeheader()
        writer.writerows(rows)


def run_transfer(condition, devices, ordinal, loss=False):
    # Restart clears the DNS cache, guaranteeing a real DNS lookup on each run.
    docker("restart", "mail-a", "mail-b")
    wait_port(2525)
    wait_port(2526)
    tag = condition + "-" + str(ordinal) + "-" + uuid.uuid4().hex[:6]
    local = OUT / (tag + ".pcap")
    added = []
    capture = None
    transfer_code = -1
    try:
        for service, dev in devices.items():
            current = status(service, dev)
            if "netem" in current:
                raise RuntimeError(f"Existing netem on {service}:{dev}; remove it before experiment")
        if loss:
            added = add_netem(devices)
        with (OUT / (tag + "-qdisc.txt")).open("w") as file:
            for service, dev in devices.items():
                print(service, dev, status(service, dev), file=file)
        capture = start_capture(devices["mail-a"], tag)
        with (OUT / (tag + "-transfer.log")).open("w") as log:
            transfer_code = subprocess.run(
                [sys.executable, "-m", "tests.demo_full", "--route", "ab",
                 "--condition", condition, "--run-id", tag, "--csv", str(RESULTS)],
                cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
            ).returncode
    finally:
        try:
            if capture:
                stop_capture(*capture, local)
        finally:
            remove_netem(added)
    remote, pidfile = capture
    try:
        rows = packet_rows(remote, local, condition,
                           addr("mail-a", devices["mail-a"]), addr("mail-b", devices["mail-b"]))
        append_packets(rows)
    finally:
        inside("mail-a", "rm", "-f", remote, pidfile, check=False)
    print(f"{condition}: returncode={transfer_code}; capture={local.name}", flush=True)
    kinds = {r["kind"] for r in rows}
    retrans = "TCP_RETRANSMISSION" in kinds
    required = {"TCP_SYN", "TCP_SYN_ACK", "TCP_ACK", "DNS_QUERY", "DNS_RESPONSE"}
    if transfer_code or not required.issubset(kinds):
        raise RuntimeError(f"Transfer/capture did not pass; see {local.name} and logs")
    return retrans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface-a", default="eth0")
    parser.add_argument("--interface-b", default="eth0")
    parser.add_argument("--max-loss-runs", default=3, type=int)
    args = parser.parse_args()
    if args.max_loss_runs < 1:
        parser.error("--max-loss-runs must be positive")
    OUT.mkdir(parents=True, exist_ok=True)
    devices = {"mail-a": args.interface_a, "mail-b": args.interface_b}
    docker("ps")
    # Refuse to overwrite existing network configuration or run outside the lab.
    for service, dev in devices.items():
        current = status(service, dev)
        print(service, dev, addr(service, dev), current)
        if "netem" in current:
            raise RuntimeError(f"Preexisting netem on {service}; remove it first")
    # Successful Compose baseline and all real reference attachment paths.
    for port in (2525, 2526, 2527):
        wait_port(port)
    with (OUT / "interop-text.log").open("w") as log:
        subprocess.run([sys.executable, "-m", "tests.demo_part2", "--reference"],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    with (OUT / "interop-attachments.log").open("w") as log:
        subprocess.run([sys.executable, "-m", "tests.demo_full", "--reference",
                        "--condition", "docker_interop", "--verify-duplicates", "--csv", str(RESULTS)],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    try:
        run_transfer("docker_normal", devices, 1)
        retrans = False
        for ordinal in range(1, args.max_loss_runs + 1):
            if run_transfer("docker_loss_1pct_delay_10ms", devices, ordinal, loss=True):
                retrans = True
                break
        if not retrans:
            raise RuntimeError("No retransmission was observed in the real capture; rerun loss experiment")
        print("PASS: verified Docker netem transfer, TCP/DNS/retransmission evidence captured")
        # The real container interruption uses another temporary netem rate,
        # removed by the fault test before leaving.
        with (OUT / "docker-disconnect.log").open("w") as log:
            # Subprocess output (including docker CLI) is captured as evidence.
            subprocess.run([sys.executable, "-c",
                            "import sys; from tests.docker_disconnect import run; run(sys.argv[1])",
                            devices["mail-a"]], cwd=ROOT, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
    finally:
        with (OUT / "docker-server.log").open("w") as file:
            docker("logs", "--no-color", "--timestamps", stdout=file, stderr=subprocess.STDOUT)
        # Report generator reads actual results only; no fabricated data.
        try:
            subprocess.run([sys.executable, "-m", "tests.build_report"], cwd=ROOT, check=True)
        except subprocess.CalledProcessError:
            print("Report generation failed; install reportlab and rerun python -m tests.build_report",
                  file=sys.stderr)


if __name__ == "__main__":
    main()
