"""Small RFC 1035 wire codec for the A/MX subset (standard library only)."""
import struct

HEADER = struct.Struct("!6H")
QUESTION = struct.Struct("!HH")
RR = struct.Struct("!HHIH")
A, MX, IN = 1, 15, 1
QR, AA, TC, RD = 0x8000, 0x0400, 0x0200, 0x0100


class DNSFormatError(ValueError):
    pass


def normalize_name(name):
    if not isinstance(name, str):
        raise DNSFormatError("DNS name must be a string")
    name = name.removesuffix(".")
    if not name.isascii():
        raise DNSFormatError("DNS name must be ASCII")
    name = name.lower()
    if not name or len(name) > 253:
        raise DNSFormatError("Invalid DNS name length")
    for label in name.split("."):
        if (not 1 <= len(label) <= 63 or
                not label.isascii() or
                not all(c.isalnum() or c == "-" for c in label) or
                label.startswith("-") or label.endswith("-")):
            raise DNSFormatError("Invalid DNS label")
    return name


def encode_name(name):
    if name == "":
        return b"\x00"
    labels = normalize_name(name).split(".")
    return b"".join(bytes([len(label)]) + label.encode("ascii") for label in labels) + b"\x00"


def decode_name(packet, offset):
    """Return (name, end of the original field), including compressed names."""
    labels = []
    visited = set()
    end = None
    wire_length = 1
    while True:
        if offset >= len(packet) or offset in visited:
            raise DNSFormatError("Invalid DNS name/pointer")
        visited.add(offset)
        length = packet[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise DNSFormatError("Incomplete DNS pointer")
            target = ((length & 0x3F) << 8) | packet[offset + 1]
            if target >= offset:
                raise DNSFormatError("DNS pointer must refer backwards")
            if end is None:
                end = offset + 2
            offset = target
            continue
        if length & 0xC0:
            raise DNSFormatError("Unsupported DNS label encoding")
        offset += 1
        if not length:
            return ".".join(labels).lower(), end if end is not None else offset
        if offset + length > len(packet):
            raise DNSFormatError("Truncated DNS label")
        wire_length += length + 1
        if wire_length > 255:
            raise DNSFormatError("DNS name too long")
        try:
            labels.append(packet[offset:offset+length].decode("ascii"))
        except UnicodeError as error:
            raise DNSFormatError("Non-ASCII DNS label") from error
        offset += length


def read_header(packet):
    if len(packet) < HEADER.size:
        raise DNSFormatError("Truncated DNS header")
    return HEADER.unpack_from(packet)


def read_question(packet, offset=HEADER.size):
    name, offset = decode_name(packet, offset)
    if offset + QUESTION.size > len(packet):
        raise DNSFormatError("Truncated DNS question")
    kind, qclass = QUESTION.unpack_from(packet, offset)
    return (name, kind, qclass), offset + QUESTION.size


def make_query(txid, name, kind):
    return HEADER.pack(txid, RD, 1, 0, 0, 0) + encode_name(name) + QUESTION.pack(kind, IN)
