import hashlib
import hmac
import json
import secrets
import shutil
import tempfile
import sqlite3
from contextlib import contextmanager
from pathlib import Path

PASSWORD_ROUNDS = 600_000


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ROUNDS)


class MailStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file_root = self.path.with_name(self.path.name + ".files")
        self.attachments = self.file_root / "attachments"
        self.staging = self.file_root / "staging"
        self.attachments.mkdir(parents=True, exist_ok=True)
        self.staging.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    username TEXT PRIMARY KEY NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );

                CREATE TABLE IF NOT EXISTS deliveries (
                    msg_id TEXT PRIMARY KEY NOT NULL,
                    owner TEXT NOT NULL REFERENCES accounts(username),
                    sender TEXT NOT NULL,
                    address TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    attachments TEXT NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    is_deleted INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS inbox_owner
                    ON deliveries(owner, is_deleted);
            """)
        # A server owns its DATA_DIR. Recover leftovers from an interrupted
        # previous process before accepting any new connections.
        with self.connect() as db:
            committed = {row[0] for row in db.execute("SELECT msg_id FROM deliveries")}
        for path in self.staging.iterdir():
            if path.is_dir():
                shutil.rmtree(path)
        for path in self.attachments.iterdir():
            if path.is_dir() and path.name not in committed:
                shutil.rmtree(path)

    def stage(self):
        return tempfile.TemporaryDirectory(prefix="incoming-", dir=self.staging)

    def has_user(self, user):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM accounts WHERE username=?", (user,)).fetchone() is not None

    def attachment_paths(self, mail):
        return [self.attachments / mail["msg_id"] / str(i)
                for i in range(len(mail["attachments"]))]

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def register(self, user, password):
        salt = secrets.token_bytes(16)
        digest = password_hash(password, salt)
        with self.connect() as db:
            result = db.execute(
                """INSERT INTO accounts VALUES (?, ?, ?)
                   ON CONFLICT(username) DO NOTHING""",
                (user, salt, digest),
            )
            return result.rowcount == 1

    def authenticate(self, user, password):
        with self.connect() as db:
            account = db.execute(
                "SELECT salt, password_hash FROM accounts WHERE username = ?", (user,)
            ).fetchone()
        if account is None:
            return False
        digest = password_hash(password, account["salt"])
        return hmac.compare_digest(account["password_hash"], digest)

    def deliver(self, user, mail, stage=None):
        """Atomically publish metadata and already verified attachment files.

        Numbered files in a private staging directory become visible only after
        the SQLite transaction commits. Duplicate/conflict leaves old data
        unchanged. Cleanup on startup handles interruption between rename and commit.
        """
        fields = (
            mail["from"], mail["to"], mail["subject"], mail["body"],
            json.dumps(mail["attachments"], sort_keys=True, ensure_ascii=False),
        )
        published = None
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute(
                    """SELECT sender, address, subject, body, attachments
                       FROM deliveries WHERE msg_id = ?""",
                    (mail["msg_id"],),
                ).fetchone()
                if previous is not None:
                    return "duplicate" if tuple(previous) == fields else "conflict"
                if db.execute("SELECT 1 FROM accounts WHERE username=?", (user,)).fetchone() is None:
                    return "missing_recipient"
                if mail["attachments"]:
                    if stage is None:
                        raise ValueError("Verified attachment staging directory required")
                    source = Path(stage)
                    for i, info in enumerate(mail["attachments"]):
                        if (source / str(i)).stat().st_size != info["size"]:
                            raise OSError("Staged attachment size changed")
                    target = self.attachments / mail["msg_id"]
                    # No other writer can publish this UUID under BEGIN IMMEDIATE.
                    source.rename(target)
                    published = target
                db.execute(
                    """INSERT INTO deliveries
                       (msg_id, owner, sender, address, subject, body, attachments)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (mail["msg_id"], user, *fields),
                )
            return "stored"
        except Exception:
            if published is not None:
                shutil.rmtree(published, ignore_errors=True)
            raise

    def list_inbox(self, user):
        with self.connect() as db:
            rows = db.execute(
                """SELECT msg_id, sender, address, subject, is_read
                   FROM deliveries
                   WHERE owner = ? AND is_deleted = 0 ORDER BY rowid""",
                (user,),
            ).fetchall()
        return [
            {
                "msg_id": row["msg_id"],
                "from": row["sender"],
                "to": row["address"],
                "subject": row["subject"],
                "read": bool(row["is_read"]),
            }
            for row in rows
        ]

    def fetch(self, user, msg_id):
        with self.connect() as db:
            result = db.execute(
                """UPDATE deliveries SET is_read = 1
                   WHERE owner = ? AND msg_id = ? AND is_deleted = 0""",
                (user, msg_id),
            )
            if result.rowcount == 0:
                return None
            row = db.execute(
                """SELECT sender, address, subject, body, attachments
                   FROM deliveries WHERE msg_id = ?""",
                (msg_id,),
            ).fetchone()
        return {
            "msg_id": msg_id,
            "from": row["sender"],
            "to": row["address"],
            "subject": row["subject"],
            "body": row["body"],
            "attachments": json.loads(row["attachments"]),
            "read": True,
        }

    def delete(self, user, msg_id):
        with self.connect() as db:
            # Keep the delivery record so a retry cannot restore a deleted mail.
            result = db.execute(
                """UPDATE deliveries SET is_deleted = 1
                   WHERE owner = ? AND msg_id = ? AND is_deleted = 0""",
                (user, msg_id),
            )
            return result.rowcount == 1
