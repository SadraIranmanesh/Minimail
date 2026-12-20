"""Authoritative A/MX DNS server, with one standard RFC 1035 question."""
import ipaddress
import logging
import socketserver
import struct

from mailserver import dns_wire as wire

LOG = logging.getLogger("minimail.nameserver")


def load_zone(path):
    records = {}
    with open(path, encoding="utf-8") as file:
        for line_num, line in enumerate(file, 1):
            fields = line.split("#", 1)[0].split()
            if not fields:
                continue
            try:
                name, kind, ttl, *value = fields
                name = wire.normalize_name(name)
                ttl = int(ttl)
                if not 0 <= ttl <= 0x7FFFFFFF:
                    raise ValueError("Invalid TTL")
                if kind.upper() == "A" and len(value) == 1:
                    rtype, data = wire.A, ipaddress.IPv4Address(value[0]).packed
                elif kind.upper() == "MX" and len(value) == 2:
                    rtype = wire.MX
                    data = struct.pack("!H", int(value[0])) + wire.encode_name(value[1])
                else:
                    raise ValueError("Expected A or MX record")
                records.setdefault((name, rtype), []).append((ttl, data))
            except (ValueError, struct.error) as error:
                raise ValueError(f"{path}:{line_num}: {error}") from error
    return records


def build_response(packet, records):
    """Return a response and a log description; ignore response packets."""
    ident = struct.unpack_from("!H", packet)[0] if len(packet) >= 2 else 0
    flags = 0
    question_bytes = b""
    name, kind = "-", 0
    answers = []
    rcode = 0
    try:
        ident, flags, count, an, ns, ar = wire.read_header(packet)
        if flags & wire.QR:
            return None, "ignored response"
        if count != 1:
            raise wire.DNSFormatError("Expected one question")
        (name, kind, qclass), _ = wire.read_question(packet)
        # Re-encode rather than reflect potentially invalid compression pointers.
        question_bytes = wire.encode_name(name) + wire.QUESTION.pack(kind, qclass)
        if flags & 0x7800 or qclass != wire.IN:
            rcode = 4  # NOTIMP
        elif not any(owner == name for owner, _ in records):
            rcode = 3  # NXDOMAIN
        else:
            # Known owner without queried type: NOERROR / zero answers (NODATA).
            for ttl, data in records.get((name, kind), []):
                answers.append(wire.encode_name(name) +
                               wire.RR.pack(kind, wire.IN, ttl, len(data)) + data)
    except (wire.DNSFormatError, struct.error):
        question_bytes = b""
        answers = []
        rcode = 1  # FORMERR
    # UDP DNS without EDNS negotiation: enforce classic 512-byte limit.
    response_flags = wire.QR | wire.AA | (flags & (wire.RD | 0x7800)) | rcode
    if wire.HEADER.size + len(question_bytes) + sum(map(len, answers)) > 512:
        response_flags |= wire.TC
        answers = []
    header = wire.HEADER.pack(ident, response_flags, bool(question_bytes), len(answers), 0, 0)
    label = {wire.A: "A", wire.MX: "MX"}.get(kind, str(kind))
    return header + question_bytes + b"".join(answers), (
        f"name={name} type={label} rcode={rcode} answers={len(answers)}"
    )


class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        response, description = build_response(data, self.server.records)
        LOG.info("DNS peer=%s %s", self.client_address, description)
        if response is not None:
            sock.sendto(response, self.client_address)


class NameServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, records):
        self.records = records
        super().__init__(address, DNSHandler)
