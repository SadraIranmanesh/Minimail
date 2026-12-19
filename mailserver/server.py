import logging
import socketserver
import sqlite3
import uuid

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
    return user, domain.lower()


class MailSession(socketserver.BaseRequestHandler):
    def handle(self):
        self.user = None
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
        if command in {"HELLO", "RELAY"}:
            return reply(command, 403, message="Server-to-server commands are in part 2")
        if self.user is None and command in INBOX_COMMANDS:
            return reply(command, 403, message="Log in first")
        if self.user is not None and command in ACCOUNT_COMMANDS:
            return reply(command, 403, message="Already logged in")

        try:
            if command in ACCOUNT_COMMANDS:
                return self.account_command(command, request)
            return self.inbox_command(command, request)
        except UnicodeError:
            return reply(command, 400, message="Invalid Unicode in request")
        except ValueError as error:
            return reply(command, 400, message=str(error))
        except sqlite3.Error:
            LOG.exception("Storage failure for %s", command)
            error_reply = reply(command, 451, message="Storage error")
            if command == "SEND":
                error_reply["msg_id"] = request["msg_id"]
            return error_reply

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
                return reply(command, 200, mail=mail)
        elif store.delete(self.user, msg_id):
            return reply(command, 200)
        return reply(command, 404, message="Email not found in your inbox")

    def send_mail(self, request, msg_id):
        address = string_field(request, "to")
        recipient, domain = mailbox_address(address)
        subject = string_field(request, "subject")
        body = string_field(request, "body")
        if request.get("attachments") != []:
            raise ValueError("attachments must be an empty array in part 1")

        original_id = request["msg_id"]
        if domain != self.server.domain:
            return reply("SEND", 550, msg_id=original_id, message="Domain not served")

        mail = {
            "msg_id": msg_id,
            "from": f"{self.user}@{self.server.domain}",
            "to": address,
            "subject": subject,
            "body": body,
            "attachments": [],
        }
        try:
            # A stored message must fit into its FETCH response as well.
            encode_message(reply("FETCH", 200, mail={**mail, "read": True}))
        except InvalidLength:
            return reply("SEND", 400, msg_id=original_id, message="Email too large to fetch")

        result = self.server.store.deliver(recipient, mail)
        if result == "missing_recipient":
            return reply("SEND", 550, msg_id=original_id, message="Recipient not found")
        if result == "conflict":
            return reply("SEND", 409, msg_id=original_id, message="msg_id already used")
        return reply("SEND", 200, msg_id=original_id)


class MailServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, domain, store):
        self.domain = domain.lower()
        self.store = store
        super().__init__(address, MailSession)
