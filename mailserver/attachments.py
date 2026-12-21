"""MiniMail raw attachment streaming (no framing around the file bytes)."""
import hashlib
import logging
import re
from pathlib import Path

CHUNK = 64 * 1024
LOG = logging.getLogger("minimail.attachments")
HEX = re.compile(r"[0-9a-f]{64}\Z")


class HashMismatch(Exception):
    """All bytes were consumed; JSON framing remains synchronized."""


def validate_attachments(value):
    if not isinstance(value, list):
        raise ValueError("attachments must be an array")
    result = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Each attachment must be an object")
        name, size, digest = (item.get(k) for k in ("name", "size", "sha256"))
        if (not isinstance(name, str) or not name or name in {".", ".."} or
                "/" in name or "\\" in name or ":" in name or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            raise ValueError("Attachment name must be a filename without a path")
        name.encode("utf-8")
        if type(size) is not int or size < 0:
            raise ValueError("Attachment size must be a nonnegative integer")
        if not isinstance(digest, str) or not HEX.fullmatch(digest):
            raise ValueError("Attachment sha256 must be 64 lowercase hex characters")
        result.append({"name": name, "size": size, "sha256": digest})
    return result


def file_info(path):
    path = Path(path)
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as file:
        while chunk := file.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return validate_attachments([{"name": path.name, "size": size,
                                  "sha256": digest.hexdigest()}])[0]


def receive_files(sock, metadata, directory):
    """Consume exactly the declared bytes into private numbered staging files.

    A hash mismatch is reported only AFTER draining every attachment. A socket
    failure is propagated so the caller closes the connection and cleans up.
    """
    directory = Path(directory)
    sock.settimeout(10)
    bad = []
    paths = []
    for index, info in enumerate(metadata):
        path = directory / str(index)
        digest = hashlib.sha256()
        remaining = info["size"]
        with path.open("xb") as file:
            while remaining:
                chunk = sock.recv(min(CHUNK, remaining))
                if not chunk:
                    raise ConnectionError("Connection closed during attachment receive")
                file.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
        actual = digest.hexdigest()
        paths.append(path)
        if actual != info["sha256"]:
            bad.append(info["name"])
        LOG.info("receive file=%r bytes=%d expected_sha256=%s actual_sha256=%s result=%s",
                 info["name"], info["size"], info["sha256"], actual,
                 "ok" if actual == info["sha256"] else "hash_mismatch")
    if bad:
        raise HashMismatch("SHA-256 mismatch: " + ", ".join(bad))
    return paths


def send_files(sock, metadata, paths):
    """Transmit exactly the size of each file, without another header."""
    if len(metadata) != len(paths):
        raise ValueError("Attachment path count mismatch")
    for info, path in zip(metadata, paths):
        remaining = info["size"]
        with Path(path).open("rb") as file:
            while remaining:
                chunk = file.read(min(CHUNK, remaining))
                if not chunk:
                    raise OSError("Attachment source became shorter than declared size")
                sock.sendall(chunk)
                remaining -= len(chunk)
        LOG.info("send file=%r bytes=%d sha256=%s", info["name"], info["size"],
                 info["sha256"])
