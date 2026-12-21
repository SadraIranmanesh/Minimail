"""Command-line interface. One-shot commands and an interactive shell."""
import argparse
import getpass
import json
import logging
import os
import shlex
import sys
import uuid

from .api import MailClient
from mailserver.attachments import HashMismatch


def actions(parser, include_session=False):
    commands = parser.add_subparsers(dest="action", required=True)
    if include_session:
        commands.add_parser("register", help="Create an account")
        commands.add_parser("login", help="Validate login credentials")
        commands.add_parser("shell", help="Interactive mail shell; 'quit' logs out")
    send = commands.add_parser("send", help="Send mail with optional repeatable attachments")
    send.add_argument("--to", required=True)
    send.add_argument("--subject", default="")
    body = send.add_mutually_exclusive_group()
    body.add_argument("--body", default="")
    body.add_argument("--body-file", help="Read UTF-8 message body from a file")
    send.add_argument("--attach", action="append", default=[], metavar="PATH")
    send.add_argument("--msg-id", help="Retry the same message using the original UUID")
    commands.add_parser("list", help="List your inbox")
    fetch = commands.add_parser("fetch", help="Read a message and download verified attachments")
    fetch.add_argument("msg_id")
    fetch.add_argument("--output", default="downloads", help="Parent directory for verified files")
    delete = commands.add_parser("delete", help="Delete a message")
    delete.add_argument("msg_id")


def show(response):
    print(json.dumps(response, ensure_ascii=False, indent=2))
    return response["code"] == 200


def perform(args, host, port, user, password):
    with MailClient(host, port) as client:
        if args.action == "register":
            return show(client.register(user, password))
        auth = client.login(user, password)
        if auth["code"] != 200 or args.action == "login":
            return show(auth)
        if args.action == "send":
            msg_id = str(uuid.UUID(args.msg_id)) if args.msg_id else str(uuid.uuid4())
            print(f"msg_id: {msg_id}", flush=True)
            body = args.body
            if args.body_file:
                with open(args.body_file, encoding="utf-8") as file:
                    body = file.read()
            response = client.send(args.to, args.subject, body, args.attach, msg_id)
            good = show(response)
            if response["code"] == 451:
                print(f"Temporary failure; retry manually with --msg-id {msg_id}", file=sys.stderr)
            return good
        if args.action == "list":
            return show(client.list())
        if args.action == "fetch":
            response, files = client.fetch(args.msg_id, args.output)
            good = show(response)
            for path in files:
                print(f"Verified attachment: {path}")
            return good
        if args.action == "delete":
            return show(client.delete(args.msg_id))


def main():
    parser = argparse.ArgumentParser(description="MiniMail CLI (text + verified binary attachments)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2525)
    parser.add_argument("--user", required=True)
    parser.add_argument("--verbose", action="store_true")
    actions(parser, include_session=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR,
                        format="%(levelname)s %(message)s")
    password = os.environ.get("MINIMAIL_PASSWORD")
    if password is None:
        password = getpass.getpass("Password: ")
    try:
        if args.action == "shell":
            with MailClient(args.host, args.port) as client:
                if not show(client.login(args.user, password)):
                    return 1
            print("Commands: send, list, fetch, delete, help, quit")
            sub = argparse.ArgumentParser(prog="minimail")
            actions(sub)
            while True:
                try:
                    line = input("minimail> ").strip()
                except EOFError:
                    break
                if line in {"quit", "exit"}:
                    break
                if line == "help":
                    sub.print_help()
                    continue
                if not line:
                    continue
                try:
                    command = sub.parse_args(shlex.split(line))
                    perform(command, args.host, args.port, args.user, password)
                except SystemExit:
                    continue
                except (OSError, ValueError, HashMismatch) as error:
                    print(f"Transfer/request failed: {error}", file=sys.stderr)
            print("Logged out.")
            return 0
        return 0 if perform(args, args.host, args.port, args.user, password) else 1
    except (OSError, ValueError, HashMismatch) as error:
        print(f"Request/transfer failed: {error}", file=sys.stderr)
        print("If SEND may have succeeded, retry only manually with the same printed msg_id.",
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
