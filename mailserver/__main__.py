import logging
import os
from pathlib import Path

from .server import MailServer
from .resolver import DNSResolver
from .storage import MailStore


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    domain = os.environ.get("DOMAIN", "a.test")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "2525"))
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    store = MailStore(data_dir / "minimail.sqlite3")

    dns_host = os.environ.get("NAME_SERVER", "")
    resolver = DNSResolver(dns_host, int(os.environ.get("NAME_SERVER_PORT", "53"))) if dns_host else None
    relay_port = int(os.environ.get("RELAY_PORT", "2525"))
    with MailServer((host, port), domain, store, resolver, relay_port) as server:
        listening_host, listening_port = server.server_address
        logging.info("domain=%s listening on %s:%d", domain, listening_host, listening_port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logging.info("Server stopped")


if __name__ == "__main__":
    main()
