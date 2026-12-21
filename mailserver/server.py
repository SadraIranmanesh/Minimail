import logging
import socketserver
import sqlite3
import uuid
from pathlib import Path

from .attachments import HashMismatch, receive_files, send_files, validate_attachments

from .dns_wire import normalize_name
from .relay import forward
from .protocol import InvalidLength, InvalidMessage, encode_message, recv_message, send_message

LOG = logging.getLogger("minimail")
ACCOUNT_COMMANDS = {"REGISTER", "LOGIN"}
INBOX_COMMANDS = {"SEND", "LIST", "FETCH", "DELETE"}
COMMANDS = ACCOUNT_COMMANDS | INBOX_COMMANDS | {"QUIT", "HELLO", "RELAY"}


def reply(command, code, **fields):
    return {"type": command, "code": code, **fields}


def string_field(request, name):
    value = request.get(name)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    value.encode("utf-8")
    return value


def message_id(request):
    value = string_field(request, "msg_id")
    if not 32 <= len(value) <= 45:
        raise ValueError("msg_id must be a UUID")
    try:
        return str(uuid.UUID(value))
    except ValueError as error:
        raise ValueError("msg_id must be a UUID") from error


def mailbox_address(address):
    user, separator, domain = address.partition("@")
    if not separator or not user or not domain or "@" in domain:
        raise ValueError("to must be a complete email address")
    if any(char.isspace() for char in domain):
        raise ValueError("to must be a complete email address")
    return user, normalize_name(domain)


class MailSession(socketserver.BaseRequestHandler):
    def handle(self):
        self.user = None
        self.peer_domain = None
        self.request.settimeout(10)
        LOG.info("connect peer=%s", self.client_address)
        try:
            self.read_commands()
        except TimeoutError:
            LOG.info("timeout peer=%s user=%r", self.client_address, self.user)
        except OSError as error:
            LOG.info("disconnect peer=%s user=%r reason=%s",
                     self.client_address, self.user, error)

    def read_commands(self):
        while True:
            try:
                request = recv_message(self.request)
            except InvalidLength as error:
                self.send_reply(reply("ERROR", 400, message=str(error)))
                return
            except InvalidMessage as error:
                self.send_reply(reply("ERROR", 400, message=str(error)))
                continue

            response = self.dispatch(request)
            self.send_reply(response)
            if response["type"] == "FETCH" and response["code"] == 200:
                mail = response["mail"]
                if mail["attachments"]:
                    try:
                        send_files(self.request, mail["attachments"],
                                   self.server.store.attachment_paths(mail))
                    except OSError as error:
                        LOG.warning("FETCH interrupted msg_id=%s reason=%s", mail["msg_id"], error)
                        raise
            if response["type"] == "QUIT":
                return

    def send_reply(self, response):
        try:
            send_message(self.request, response)
        except InvalidLength:
            response = reply(response["type"], 451, message="Response is too large")
            send_message(self.request, response)
        LOG.info(
            "peer=%s user=%r command=%s code=%d msg_id=%s reason=%s",
            self.client_address, self.user, response["type"], response["code"],
            response.get("msg_id", "-"), response.get("message", "-"),
        )

    def dispatch(self, request):
        command = request.get("type")
        if not isinstance(command, str) or command not in COMMANDS:
            return reply("ERROR", 400, message="Unknown command")
        if command == "QUIT":
            return reply(command, 200)
        # A connection has exactly one role: unauthenticated, user, or peer.
        if self.peer_domain is not None:
            allowed = {"RELAY"}
        elif self.user is not None:
            allowed = INBOX_COMMANDS
        else:
            allowed = ACCOUNT_COMMANDS | {"HELLO"}
        if command not in allowed:
            response = reply(command, 403, message="Command not allowed in current session")
        else:
            try:
                if command == "HELLO":
                    self.peer_domain = normalize_name(string_field(request, "domain"))
                    return reply(command, 200)
                if command == "RELAY":
                    response = self.relay_mail(request, message_id(request))
                elif command in ACCOUNT_COMMANDS:
                    return self.account_command(command, request)
                else:
                    response = self.inbox_command(command, request)
            except UnicodeError:
                response = reply(command, 400, message="Invalid Unicode in request")
            except ValueError as error:
                response = reply(command, 400, message=str(error))
            except sqlite3.Error:
                LOG.exception("Storage failure for %s", command)
                response = reply(command, 451, message="Storage error")
        if command in {"SEND", "RELAY"} and isinstance(request.get("msg_id"), str):
            # Echo the caller's UUID spelling (including on failure).
            try:
                request["msg_id"].encode("utf-8")
            except UnicodeError:
                pass  # An invalid UTF-8 identifier cannot be echoed safely.
            else:
                response.setdefault("msg_id", request["msg_id"])
        return response

    def account_command(self, command, request):
        user = string_field(request, "user")
        password = string_field(request, "password")
        if command == "REGISTER":
            if not user or "@" in user or not password:
                raise ValueError("Expected a username without @ and a nonempty password")
            if not self.server.store.register(user, password):
                return reply(command, 409, message="Username already exists")
        else:
            if not self.server.store.authenticate(user, password):
                return reply(command, 401, message="Invalid credentials")
            self.user = user
        return reply(command, 200)

    def inbox_command(self, command, request):
        store = self.server.store
        if command == "LIST":
            return reply(command, 200, messages=store.list_inbox(self.user))

        msg_id = message_id(request)
        if command == "SEND":
            return self.send_mail(request, msg_id)
        if command == "FETCH":
            mail = store.fetch(self.user, msg_id)
            if mail is not None:
                try:
                    for path, info in zip(store.attachment_paths(mail), mail["attachments"]):
                        if path.stat().st_size != info["size"]:
                            raise OSError("Stored attachment size mismatch")
                except OSError:
                    LOG.exception("FETCH storage failure msg_id=%s", msg_id)
                    return reply(command, 451, message="Stored attachment unavailable")
                return reply(command, 200, mail=mail)
        elif store.delete(self.user, msg_id):
            return reply(command, 200)
        return reply(command, 404, message="Email not found in your inbox")

    def text_mail(self, request, msg_id, sender):
        """Parse the shared SEND/RELAY payload, including attachment metadata."""
        address = string_field(request, "to")
        recipient, domain = mailbox_address(address)
        subject = string_field(request, "subject")
        body = string_field(request, "body")
        metadata = validate_attachments(request.get("attachments"))
        mail = {
            "msg_id": msg_id,
            "from": sender,
            "to": address,
            "subject": subject,
            "body": body,
            "attachments": metadata,
        }
        # A stored message must fit into its FETCH response as well.
        try:
            encode_message(reply("FETCH", 200, mail={**mail, "read": True}))
        except InvalidLength as error:
            raise ValueError("Email too large to fetch") from error
        return recipient, domain, mail

    def send_mail(self, request, msg_id):
        sender = f"{self.user}@{self.server.domain}"
        recipient, domain, mail = self.text_mail(request, msg_id, sender)
        return self.accept_mail("SEND", request, recipient, domain, mail)

    def relay_mail(self, request, msg_id):
        sender = string_field(request, "from")
        _, source_domain = mailbox_address(sender)
        if source_domain != self.peer_domain:
            return reply("RELAY", 403, message="Sender domain does not match HELLO")
        recipient, domain, mail = self.text_mail(request, msg_id, sender)
        if domain != self.server.domain:
            return reply("RELAY", 550, message="Recipient domain not served here")
        return self.accept_mail("RELAY", request, recipient, domain, mail)

    def accept_mail(self, command, request, recipient, domain, mail):
        local = domain == self.server.domain
        store = self.server.store
        # A local invalid recipient is rejected BEFORE a 202 file handshake.
        if local and not store.has_user(recipient):
            return reply(command, 550, message="Recipient not found")
        if not mail["attachments"]:
            return self.finish_mail(command, recipient, domain, mail)
        # Each transaction has its own private staging folder. Hash failures
        # preserve the stream; partial/timeout failures close it without reply.
        # If allocation fails before 202, the final 451 is safe.
        try:
            stage = store.stage()
        except OSError as error:
            LOG.warning("attachment staging failed msg_id=%s reason=%s", mail["msg_id"], error)
            return reply(command, 451, message="Attachment staging failed")
        with stage as directory:
            self.send_reply(reply(command, 202, msg_id=request["msg_id"]))
            try:
                paths = receive_files(self.request, mail["attachments"], directory)
            except HashMismatch as error:
                LOG.warning("attachment hash failure msg_id=%s reason=%s", mail["msg_id"], error)
                return reply(command, 451, message=str(error))
            except OSError as error:
                LOG.warning("attachment receive interrupted msg_id=%s reason=%s", mail["msg_id"], error)
                raise  # after early EOF/timeout, remaining bytes are ambiguous
            try:
                return self.finish_mail(command, recipient, domain, mail, Path(directory), paths)
            except OSError as error:
                LOG.warning("attachment storage failed msg_id=%s reason=%s", mail["msg_id"], error)
                return reply(command, 451, message="Attachment storage failed")

    def finish_mail(self, command, recipient, domain, mail, stage=None, paths=()):
        if domain == self.server.domain:
            return self.deliver_local(command, recipient, mail, stage)
        code, reason = forward(self.server.resolver, self.server.relay_port,
                               self.server.domain, domain, mail, paths)
        LOG.info("remote delivery msg_id=%s target=%s code=%s reason=%s",
                 mail["msg_id"], domain, code, reason)
        return reply(command, code, **({"message": reason} if reason else {}))

    def deliver_local(self, command, recipient, mail, stage=None):
        result = self.server.store.deliver(recipient, mail, stage)
        LOG.info("local delivery type=%s msg_id=%s recipient=%s result=%s",
                 command, mail["msg_id"], recipient, result)
        if result == "missing_recipient":
            return reply(command, 550, message="Recipient not found")
        if result == "conflict":
            return reply(command, 409, message="msg_id already used")
        return reply(command, 250 if command == "RELAY" else 200)


class MailServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, domain, store, resolver=None, relay_port=2525):
        self.domain = normalize_name(domain)
        self.store = store
        self.resolver = resolver
        self.relay_port = relay_port
        super().__init__(address, MailSession)
