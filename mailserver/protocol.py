import json
import struct

MAX_PAYLOAD = 1_048_576
HEADER = struct.Struct("!I")


class InvalidLength(ValueError):
    pass


class InvalidMessage(ValueError):
    pass


def recv_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("Connection closed")
        data.extend(chunk)
    return bytes(data)


def reject_constant(value):
    raise ValueError(f"{value} is not valid JSON")


def recv_message(sock):
    length = HEADER.unpack(recv_exact(sock, HEADER.size))[0]
    if not 1 <= length <= MAX_PAYLOAD:
        raise InvalidLength("Invalid message length")

    payload = recv_exact(sock, length)
    try:
        message = json.loads(payload.decode("utf-8"), parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise InvalidMessage("Invalid JSON") from error

    if not isinstance(message, dict):
        raise InvalidMessage("Expected a JSON object")
    return message


def encode_message(message):
    payload = json.dumps(
        message, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    if not 1 <= len(payload) <= MAX_PAYLOAD:
        raise InvalidLength("Invalid message length")
    return HEADER.pack(len(payload)) + payload


def send_message(sock, message):
    sock.sendall(encode_message(message))
