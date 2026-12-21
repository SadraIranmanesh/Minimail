"""Synchronous one-attempt text and attachment delivery."""
import logging
import socket

from .protocol import recv_message, send_message
from .attachments import send_files
from .resolver import ResolutionError

LOG = logging.getLogger("minimail.relay")


def forward(resolver, relay_port, source_domain, target_domain, mail, paths=()):
    if resolver is None:
        # Keep the original standalone part-1 mode when DNS isn't configured.
        return 550, "Domain not served (name server not configured)"
    try:
        ip = resolver.resolve(target_domain)
    except ResolutionError as error:
        return error.code, str(error)

    stage = "connect"
    try:
        LOG.info("relay msg_id=%s target=%s ip=%s port=%s",
                 mail["msg_id"], target_domain, ip, relay_port)
        with socket.create_connection((ip, relay_port), timeout=10) as sock:
            stage = "HELLO"
            send_message(sock, {"type": "HELLO", "domain": source_domain})
            response = recv_message(sock)
            if response.get("type") != "HELLO" or type(response.get("code")) is not int:
                return 451, "Invalid HELLO response from destination"
            if response["code"] != 200:
                return 451, f"Destination rejected HELLO: {response.get('message', response['code'])}"
            stage = "RELAY"
            send_message(sock, {"type": "RELAY", **mail})
            response = recv_message(sock)
            sent_attachments = not mail["attachments"]
            if response.get("code") == 202:
                if (response.get("type") != "RELAY" or
                        response.get("msg_id") != mail["msg_id"] or not mail["attachments"]):
                    return 451, "Unexpected RELAY attachment handshake"
                stage = "RELAY attachment transfer"
                send_files(sock, mail["attachments"], paths)
                sent_attachments = True
                response = recv_message(sock)
            code = response.get("code")
            if (response.get("type") != "RELAY" or type(code) is not int or
                    ("msg_id" in response and response["msg_id"] != mail["msg_id"])):
                return 451, "Invalid RELAY response from destination"
            if code == 250:
                if not sent_attachments:
                    return 451, "Destination confirmed before receiving attachments"
                if response.get("msg_id") != mail["msg_id"]:
                    return 451, "Missing or invalid msg_id in successful RELAY response"
                LOG.info("relay accepted msg_id=%s code=250", mail["msg_id"])
                return 200, None
            if code in {400, 403, 409, 451, 550}:
                message = response.get("message")
                return code, message if isinstance(message, str) else f"Destination RELAY code {code}"
            return 451, f"Unexpected RELAY response code {code}"
        # Closing the connection after RELAY is sufficient; no retry or queue.
    except (OSError, ValueError) as error:
        return 451, f"Destination {stage} failed: {error or 'connection error'}"
