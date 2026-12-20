"""Start the UDP nameserver; settings come from the environment."""
import logging
import os

from .server import NameServer, load_zone


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    records = load_zone(os.environ.get("ZONE_FILE", "zones.txt"))
    with NameServer((os.environ.get("HOST", "0.0.0.0"),
                     int(os.environ.get("PORT", "53"))), records) as server:
        logging.info("DNS listening on %s:%d", *server.server_address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
