"""Resolve a recipient domain using UDP MX then A, with a positive TTL cache."""
import logging
import secrets
import socket
import struct
import threading
import time

from . import dns_wire as wire

LOG = logging.getLogger("minimail.dns")
TIMEOUT = 1.0
ATTEMPTS = 4


class ResolutionError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def parse_answers(packet, txid, name, kind):
    ident, flags, qd, an, ns, ar = wire.read_header(packet)
    if ident != txid or not flags & wire.QR or flags & 0x7800 or qd != 1:
        raise wire.DNSFormatError("Unexpected DNS response header")
    question, offset = wire.read_question(packet)
    if question != (name, kind, wire.IN):
        raise wire.DNSFormatError("DNS question mismatch")
    if flags & wire.TC:
        raise ResolutionError(451, f"Truncated DNS response for {name}")
    rcode = flags & 15
    if rcode == 3:
        raise ResolutionError(550, f"DNS NXDOMAIN: {name}")
    if rcode:
        raise ResolutionError(451, f"DNS error rcode={rcode} for {name}")
    values = []
    for index in range(an + ns + ar):
        owner, offset = wire.decode_name(packet, offset)
        if offset + wire.RR.size > len(packet):
            raise wire.DNSFormatError("Truncated resource record")
        rtype, rclass, ttl, size = wire.RR.unpack_from(packet, offset)
        offset += wire.RR.size
        end = offset + size
        if end > len(packet):
            raise wire.DNSFormatError("Truncated record value")
        if index < an and owner == name and rclass == wire.IN and rtype == kind:
            if kind == wire.A:
                if size != 4:
                    raise wire.DNSFormatError("Invalid A record")
                value = socket.inet_ntoa(packet[offset:end])
            else:
                if size < 3:
                    raise wire.DNSFormatError("Invalid MX record")
                preference = struct.unpack_from("!H", packet, offset)[0]
                host, name_end = wire.decode_name(packet, offset + 2)
                if name_end != end:
                    raise wire.DNSFormatError("Invalid MX name length")
                if not host:
                    # Null MX explicitly indicates no mail service.
                    offset = end
                    continue
                value = (preference, wire.normalize_name(host))
            values.append((ttl, value))
        offset = end
    if not values:
        label = "MX" if kind == wire.MX else "A"
        raise ResolutionError(550, f"DNS {label} record not found for {name}")
    return tuple(value for _, value in values), min(ttl for ttl, _ in values)


class DNSResolver:
    def __init__(self, host, port=53):
        self.address = (host, port)
        self.cache = {}
        self.lock = threading.Lock()

    def lookup(self, name, kind):
        name = wire.normalize_name(name)
        key = (name, kind)
        label = "MX" if kind == wire.MX else "A"
        with self.lock:
            entry = self.cache.get(key)
            if entry is not None:
                expiry, values = entry
                if time.monotonic() < expiry:
                    LOG.info("cache HIT name=%s type=%s", name, label)
                    return values
                self.cache.pop(key)
                LOG.info("cache EXPIRED name=%s type=%s", name, label)
        LOG.info("cache MISS name=%s type=%s", name, label)
        values, ttl = self.query(name, kind)
        if ttl > 0:
            with self.lock:
                self.cache[key] = (time.monotonic() + ttl, values)
        LOG.info("DNS result name=%s type=%s records=%s ttl=%s", name, label, values, ttl)
        return values

    def query(self, name, kind):
        txid = secrets.randbits(16)
        query = wire.make_query(txid, name, kind)
        label = "MX" if kind == wire.MX else "A"
        reason = "timeout"
        # Connected UDP filters datagrams from other endpoints.
        for attempt in range(1, ATTEMPTS + 1):
            LOG.info("DNS query name=%s type=%s attempt=%s/%s", name, label, attempt, ATTEMPTS)
            deadline = time.monotonic() + TIMEOUT
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.settimeout(TIMEOUT)
                    sock.connect(self.address)
                    sock.send(query)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("DNS query timed out")
                        sock.settimeout(remaining)
                        packet = sock.recv(65535)
                        if len(packet) < 2 or struct.unpack_from("!H", packet)[0] != txid:
                            continue
                        return parse_answers(packet, txid, name, kind)
            except ResolutionError:
                raise
            except (OSError, wire.DNSFormatError) as error:
                reason = str(error) or "timeout"
                LOG.warning("DNS attempt failed name=%s type=%s reason=%s", name, label, reason)
        raise ResolutionError(451, f"DNS {label} lookup failed for {name}: {reason}")

    def resolve(self, domain):
        # Pick highest priority (lowest preference); no automatic relay retries.
        _, exchange = min(self.lookup(domain, wire.MX))
        return self.lookup(exchange, wire.A)[0]
