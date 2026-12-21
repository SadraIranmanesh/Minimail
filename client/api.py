"""Client-side MiniMail protocol, bounded streaming, atomic downloads."""
import logging
from pathlib import Path
import socket
import tempfile
import uuid

from mailserver.attachments import (
    HashMismatch, file_info, receive_files, send_files, validate_attachments,
)
from mailserver.protocol import recv_message, send_message

LOG = logging.getLogger("minimail.client")


class MailClient:
    def __init__(self, host="127.0.0.1", port=2525, timeout=30):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = None

    def __enter__(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        return self

    def __exit__(self, kind, value, trace):
        if self.sock is not None:
            if kind is None:
                try:
                    self.request("QUIT")
                except (OSError, ValueError):
                    pass
            self.close()

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def response(self, command):
        result = recv_message(self.sock)
        if result.get("type") != command or type(result.get("code")) is not int:
            self.close()
            raise ValueError(f"Invalid {command} response")
        return result

    def request(self, command, **fields):
        try:
            self.sock.settimeout(self.timeout)
            send_message(self.sock, {"type": command, **fields})
            return self.response(command)
        except (OSError, ValueError):
            self.close()
            raise

    def register(self, user, password):
        return self.request("REGISTER", user=user, password=password)

    def login(self, user, password):
        return self.request("LOGIN", user=user, password=password)

    def list(self):
        return self.request("LIST")

    def delete(self, msg_id):
        return self.request("DELETE", msg_id=msg_id)

    def send(self, to, subject, body, paths=(), msg_id=None):
        msg_id = str(uuid.UUID(msg_id)) if msg_id else str(uuid.uuid4())
        paths = [Path(p) for p in paths]
        metadata = validate_attachments([file_info(p) for p in paths])
        LOG.info("SEND msg_id=%s recipient=%s attachments=%s", msg_id, to, metadata)
        try:
            response = self.request("SEND", msg_id=msg_id, to=to, subject=subject,
                                    body=body, attachments=metadata)
            if response["code"] == 202:
                if not metadata or response.get("msg_id") != msg_id:
                    raise ValueError("Unexpected attachment handshake")
                self.sock.settimeout(10)
                send_files(self.sock, metadata, paths)
                self.sock.settimeout(self.timeout)
                response = self.response("SEND")
                if response["code"] == 202:
                    raise ValueError("Repeated 202 response")
            elif response["code"] == 200 and metadata:
                raise ValueError("Peer acknowledged message without receiving its files")
            if response.get("msg_id") != msg_id:
                raise ValueError("SEND response msg_id mismatch")
            LOG.info("SEND result msg_id=%s code=%s reason=%s",
                     msg_id, response["code"], response.get("message", "-"))
            return response
        except (OSError, ValueError):
            self.close()
            LOG.exception("SEND interrupted msg_id=%s", msg_id)
            raise

    def fetch(self, msg_id, output="downloads"):
        """Return (response, paths). No file appears in output until all hashes match."""
        response = self.request("FETCH", msg_id=msg_id)
        if response["code"] != 200:
            return response, []
        try:
            mail = response["mail"]
            if str(uuid.UUID(mail["msg_id"])) != str(uuid.UUID(msg_id)):
                raise ValueError("FETCH response msg_id mismatch")
            metadata = validate_attachments(mail["attachments"])
            if not metadata:
                return response, []
            root = Path(output)
            root.mkdir(parents=True, exist_ok=True)
            # Stage on the same filesystem as the output for atomic rename.
            with tempfile.TemporaryDirectory(prefix=".download-", dir=root) as temp:
                staging = Path(temp)
                paths = receive_files(self.sock, metadata, staging)
                # Preserve original filenames in isolated numbered subfolders.
                named = staging / "verified"
                named.mkdir()
                final_names = []
                for i, (path, info) in enumerate(zip(paths, metadata)):
                    # Directory per attachment avoids collisions and preserves original names.
                    subdir = named / str(i + 1)
                    subdir.mkdir()
                    target = subdir / info["name"]
                    path.rename(target)
                    final_names.append(Path(str(i + 1)) / info["name"])
                dest = root / (str(uuid.UUID(msg_id)) + "-" + uuid.uuid4().hex[:8])
                named.rename(dest)
            self.sock.settimeout(self.timeout)
            return response, [dest / name for name in final_names]
        except HashMismatch:
            # All file bytes were consumed; safe to continue using this connection.
            self.sock.settimeout(self.timeout)
            LOG.exception("FETCH hash verification failed msg_id=%s", msg_id)
            raise
        except (OSError, ValueError, KeyError, TypeError):
            self.close()
            LOG.exception("FETCH failed msg_id=%s", msg_id)
            raise
