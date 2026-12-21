"""Inter-server attachment failure on the real Docker stack.

Temporarily slows mail-a's egress, waits for an incomplete staging file on mail-b,
and kills only that lab container. Restores both the container and qdisc settings.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

from client import MailClient
from tests.demo_full import FIELDS, append_result, account
from tests.run_docker_experiment import ROOT, OUT, RESULTS, docker, inside, status, wait_port

SIZE = 1_048_576


def run(dev="eth0"):
    run_id = "docker-disconnect-" + uuid.uuid4().hex[:8]
    suffix = uuid.uuid4().hex[:8]
    user_a, user_b = "alice-" + suffix, "bob-" + suffix
    password = "test-pass"
    mid = str(uuid.uuid4())
    account(("127.0.0.1", 2525), user_a, password, True)
    account(("127.0.0.1", 2526), user_b, password, True)
    if "netem" in status("mail-a", dev):
        raise RuntimeError("Preexisting netem on mail-a; remove before disconnection experiment")
    added, killed = False, False
    observed_partial = 0
    data = hashlib.shake_256(b"MiniMail Docker disconnect fixture v1").digest(SIZE)
    digest = hashlib.sha256(data).hexdigest()
    result_record = dict.fromkeys(FIELDS, "")
    result_record.update(condition="docker_interserver_disconnect", run_id=run_id,
                         route="a.test->b.test", file_bytes=SIZE, sha256=digest,
                         msg_id=mid, result="unverified")
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as temp:
        file = Path(temp) / "disconnect.bin"
        file.write_bytes(data)
        def send():
            with MailClient("127.0.0.1", 2525, timeout=40) as client:
                assert client.login(user_a, password)["code"] == 200
                begin = time.perf_counter()
                response = client.send(f"{user_b}@b.test", "Disconnect test", "", [file], mid)
                return response, time.perf_counter() - begin
        executor = ThreadPoolExecutor(max_workers=1)
        future = None
        try:
            # Slow relay enough that the receiver can be observed AFTER 202.
            inside("mail-a", "tc", "qdisc", "add", "dev", dev, "root",
                   "netem", "rate", "512kbit")
            added = True
            future = executor.submit(send)
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and not future.done():
                code = (
                    "from pathlib import Path; "
                    "p=Path('/data/minimail.sqlite3.files/staging'); "
                    "print(max((f.stat().st_size for f in p.glob('incoming-*/0') "
                    "if f.exists()),default=0))"
                )
                observation = inside("mail-b", "python", "-c", code,
                                     capture=True, check=False)
                if observation.returncode == 0:
                    try:
                        observed_partial = int(observation.stdout.strip())
                    except ValueError:
                        observed_partial = 0
                    if 0 < observed_partial < SIZE:
                        print("Destination has partial staged bytes:", observed_partial, flush=True)
                        docker("kill", "-s", "SIGKILL", "mail-b")
                        killed = True
                        break
                time.sleep(.15)
            if not killed:
                raise RuntimeError("Could not observe partial receiving file; repeat experiment")
            response, elapsed = future.result(timeout=45)
            result_record["send_seconds"] = f"{elapsed:.6f}"
            result_record["result"] = "success" if response["code"] == 200 else "failure"
            result_record["reason"] = response.get("message", "")
            print(response, flush=True)
            assert response["code"] == 451, response
        finally:
            # Do not let an intentional fault leave the stack impaired.
            if added:
                inside("mail-a", "tc", "qdisc", "del", "dev", dev, "root", check=False)
            if killed:
                docker("start", "mail-b")
                wait_port(2526)
            executor.shutdown(wait=True, cancel_futures=True)
            result_record["duration_seconds"] = f"{time.perf_counter()-t0:.6f}"
            if not result_record["reason"]:
                result_record["reason"] = "Failure scenario not confirmed; inspect console"
            if future is not None:
                append_result(RESULTS, result_record)
    with MailClient("127.0.0.1", 2526) as client:
        assert client.login(user_b, password)["code"] == 200
        assert client.list()["messages"] == []
    inside("mail-b", "python", "-c",
           "from pathlib import Path; assert not list(Path('/data/minimail.sqlite3.files/staging').iterdir())")
    print("PASS: real inter-server transfer interrupted; 451; no inbox entry; staging clean")


if __name__ == "__main__":
    run()
