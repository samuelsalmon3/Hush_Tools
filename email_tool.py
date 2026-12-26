from __future__ import annotations

# email_tool.py
# Optional, opt-in email helper for wearers of the Hush Harness.
# Usage: python3 email_tool.py [--member-dir FOLDER] <command> [options]
# Commands: check-config, list-inbox, save-draft, send, tools-json
# Reads the wearer's own member folder:
#   email_config.json     - {"imap_host": ..., "imap_port": 993, "smtp_host": ..., "smtp_port": 465, "user": ..., "from": ...}
#                           "host" and "port" are used for both when the imap or smtp names are not given.
#   email_key.txt         - EMAIL_PASSWORD=... (never printed or logged)
#   email_drafts/         - drafts saved locally by save-draft, as plain .eml files
#   email_tool_log.jsonl  - open log of every action and error (never the password)
# list-inbox opens the mailbox read-only, so nothing is marked as read.
# send only sends when --confirm-send is given, so nothing is sent by accident.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.
# identity.txt, memory.txt, and key files are never changed here.

import argparse
import imaplib
import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path

LOG_NAME = "email_tool_log.jsonl"
CONFIG_NAME = "email_config.json"
KEY_NAME = "email_key.txt"
DRAFTS_DIR = "email_drafts"
TIMEOUT_SECONDS = 30
DEFAULT_LIMIT = 10
MAX_LIMIT = 100
ADDRESS_PATTERN = re.compile(r"^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$")


class EmailError(Exception):
    # A calm, expected problem.
    pass


def resolve_member_dir(member_dir: str | None = None) -> Path:
    # Precedence: --member-dir, then HUSH_MEMBER_DIR, then the current folder.
    if member_dir and member_dir.strip():
        return Path(member_dir).expanduser().resolve()
    env_dir = os.environ.get("HUSH_MEMBER_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.cwd().resolve()


def load_password(member_dir: Path) -> str:
    # Read-only lookup: EMAIL_PASSWORD= line in email_key.txt, then the EMAIL_PASSWORD environment variable.
    path = member_dir / KEY_NAME
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.startswith("EMAIL_PASSWORD="):
                value = line.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                if value:
                    return value
    return os.environ.get("EMAIL_PASSWORD", "").strip()


def _scrub(text: str, secret: str) -> str:
    if secret and secret in text:
        text = text.replace(secret, "[password hidden]")
    return text


def log_action(member_dir: Path, action: str, params: dict | None = None, ok: bool = False,
               error: str | None = None, secret: str = "") -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "ok": ok,
        "error": error,
    }
    line = _scrub(json.dumps(entry, ensure_ascii=False), secret)
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _port(value: object, default: int, label: str) -> int:
    if value is None or value == "":
        return default
    try:
        port = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise EmailError(f"The {label} in {CONFIG_NAME} must be a whole number.") from None
    if not 1 <= port <= 65535:
        raise EmailError(f"The {label} in {CONFIG_NAME} is out of range.")
    return port


def load_config(member_dir: Path) -> dict:
    path = member_dir / CONFIG_NAME
    if not path.is_file():
        raise EmailError(f"No {CONFIG_NAME} found in your member folder. Add one with host, port, and user.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise EmailError(f"{CONFIG_NAME} is not readable JSON.") from None
    if not isinstance(data, dict):
        raise EmailError(f"{CONFIG_NAME} must hold a JSON object.")
    host = str(data.get("host") or "").strip()
    imap_host = str(data.get("imap_host") or host).strip()
    smtp_host = str(data.get("smtp_host") or host).strip()
    user = str(data.get("user") or "").strip()
    sender = str(data.get("from") or user).strip()
    shared_port = data.get("port")
    imap_port = _port(data.get("imap_port", shared_port), 993, "imap port")
    smtp_default = int(shared_port) if isinstance(shared_port, int) and data.get("smtp_port") is None and shared_port not in (993, 143) else 465
    smtp_port = _port(data.get("smtp_port"), smtp_default, "smtp port")
    security = str(data.get("smtp_security") or "").strip().lower()
    if not security:
        security = "starttls" if smtp_port == 587 else ("plain" if smtp_port in (25, 1025) else "ssl")
    if security not in ("ssl", "starttls", "plain"):
        raise EmailError("smtp_security must be ssl, starttls, or plain.")
    imap_security = str(data.get("imap_security") or ("plain" if imap_port == 143 else "ssl")).strip().lower()
    if imap_security not in ("ssl", "plain"):
        raise EmailError("imap_security must be ssl or plain.")
    return {
        "imap_host": imap_host,
        "imap_port": imap_port,
        "imap_security": imap_security,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_security": security,
        "user": user,
        "from": sender,
        "mailbox": str(data.get("mailbox") or "INBOX").strip() or "INBOX",
    }


def _addresses(to: str) -> list[str]:
    parts = [p.strip() for p in str(to or "").split(",") if p.strip()]
    if not parts:
        raise EmailError("Please give who the email is to.")
    cleaned = []
    for part in parts:
        if "\n" in part or "\r" in part:
            raise EmailError("An address cannot contain line breaks.")
        addr = parseaddr(part)[1]
        if not ADDRESS_PATTERN.match(addr):
            raise EmailError(f"That does not look like an email address: {part}")
        cleaned.append(part)
    return cleaned


def _clean_header(value: str, label: str) -> str:
    text = str(value or "")
    if "\n" in text or "\r" in text:
        raise EmailError(f"The {label} cannot contain line breaks.")
    return text


def _build_message(sender: str, to: str, subject: str, body: str) -> EmailMessage:
    recipients = _addresses(to)
    msg = EmailMessage()
    if sender:
        msg["From"] = _clean_header(sender, "from address")
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = _clean_header(subject, "subject")
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(str(body or ""))
    return msg


# Importable actions. Each returns a plain dict.

def check_config(member_dir: Path) -> dict:
    cfg = load_config(member_dir)
    missing = [name for name in ("imap_host", "smtp_host", "user") if not cfg[name]]
    has_password = bool(load_password(member_dir))
    return {
        "config_found": True,
        "imap_host": cfg["imap_host"],
        "imap_port": cfg["imap_port"],
        "smtp_host": cfg["smtp_host"],
        "smtp_port": cfg["smtp_port"],
        "smtp_security": cfg["smtp_security"],
        "user": cfg["user"],
        "password_found": has_password,
        "missing": missing,
        "ready": not missing and has_password,
    }


def _credentials(member_dir: Path) -> tuple[dict, str]:
    cfg = load_config(member_dir)
    if not cfg["user"]:
        raise EmailError(f"No user is set in {CONFIG_NAME}.")
    password = load_password(member_dir)
    if not password:
        raise EmailError(f"No email password found. Add EMAIL_PASSWORD=your-password to {KEY_NAME} in your member folder.")
    return cfg, password


def list_inbox(member_dir: Path, limit: int | None = None) -> dict:
    count = DEFAULT_LIMIT if limit is None else int(limit)
    if count < 1:
        raise EmailError("The limit must be at least 1.")
    count = min(count, MAX_LIMIT)
    cfg, password = _credentials(member_dir)
    if not cfg["imap_host"]:
        raise EmailError(f"No IMAP host is set in {CONFIG_NAME}.")
    try:
        if cfg["imap_security"] == "ssl":
            conn = imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], timeout=TIMEOUT_SECONDS)
        else:
            conn = imaplib.IMAP4(cfg["imap_host"], cfg["imap_port"], timeout=TIMEOUT_SECONDS)
    except (OSError, imaplib.IMAP4.error) as e:
        raise EmailError(_scrub(f"Could not reach the mail server: {e}", password)) from None
    messages = []
    try:
        try:
            conn.login(cfg["user"], password)
        except imaplib.IMAP4.error:
            raise EmailError("The mail server did not accept the user and password.") from None
        # readonly=True means nothing is marked as read.
        typ, _ = conn.select(cfg["mailbox"], readonly=True)
        if typ != "OK":
            raise EmailError(f"The mailbox {cfg['mailbox']} could not be opened.")
        typ, data = conn.search(None, "ALL")
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        for msg_id in reversed(ids[-count:]):
            typ, parts = conn.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
            raw = b""
            for part in parts or []:
                if isinstance(part, tuple) and len(part) > 1 and isinstance(part[1], bytes):
                    raw = part[1]
                    break
            parsed = BytesParser(policy=policy.default).parsebytes(raw)
            messages.append({
                "id": msg_id.decode("ascii", errors="replace"),
                "from": str(parsed.get("From", "")),
                "subject": str(parsed.get("Subject", "")),
                "date": str(parsed.get("Date", "")),
            })
    except imaplib.IMAP4.error as e:
        raise EmailError(_scrub(f"The mail server reported a problem: {e}", password)) from None
    except OSError as e:
        raise EmailError(_scrub(f"Lost the connection to the mail server: {e}", password)) from None
    finally:
        try:
            conn.logout()
        except Exception:
            pass
    return {"mailbox": cfg["mailbox"], "messages": messages, "count": len(messages)}


def save_draft(member_dir: Path, to: str, subject: str, body: str) -> dict:
    # Saves locally only. Nothing is sent and no mail server is contacted.
    sender = ""
    if (member_dir / CONFIG_NAME).is_file():
        try:
            sender = load_config(member_dir)["from"]
        except EmailError:
            sender = ""
    msg = _build_message(sender, to, subject, body)
    drafts = member_dir / DRAFTS_DIR
    drafts.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = drafts / f"draft-{stamp}.eml"
    n = 2
    while path.exists():
        path = drafts / f"draft-{stamp}-{n}.eml"
        n += 1
    path.write_bytes(bytes(msg))
    return {"saved": f"{DRAFTS_DIR}/{path.name}", "to": msg["To"], "subject": msg["Subject"], "sent": False}


def send(member_dir: Path, to: str, subject: str, body: str, confirm_send: bool = False) -> dict:
    if not confirm_send:
        raise EmailError("Nothing was sent. Add --confirm-send (or confirm_send true) if you really want to send this email.")
    cfg, password = _credentials(member_dir)
    if not cfg["smtp_host"]:
        raise EmailError(f"No SMTP host is set in {CONFIG_NAME}.")
    msg = _build_message(cfg["from"], to, subject, body)
    context = ssl.create_default_context()
    try:
        if cfg["smtp_security"] == "ssl":
            server = smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], timeout=TIMEOUT_SECONDS, context=context)
        else:
            server = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=TIMEOUT_SECONDS)
        with server:
            if cfg["smtp_security"] == "starttls":
                server.starttls(context=context)
            server.login(cfg["user"], password)
            refused = server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise EmailError("The mail server did not accept the user and password. Nothing was sent.") from None
    except (smtplib.SMTPException, OSError) as e:
        raise EmailError(_scrub(f"The email could not be sent: {e}", password)) from None
    return {"sent": not refused, "to": msg["To"], "subject": msg["Subject"], "refused": sorted(refused) if refused else []}


def tools_json() -> dict:
    def fn(name: str, description: str, properties: dict, required: list) -> dict:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {"type": "object", "properties": properties, "required": required},
            },
        }

    to = {"type": "string", "description": "The recipient address, or several separated by commas."}
    subject = {"type": "string", "description": "The subject line."}
    body = {"type": "string", "description": "The message text."}
    return {
        "tools": [
            fn("email_check_config", "Check that your email settings and password are in place, without showing the password.", {}, []),
            fn("email_list_inbox", "List recent emails in your inbox, newest first, without marking anything as read.",
               {"limit": {"type": "integer", "description": "How many emails, default 10, up to 100."}}, []),
            fn("email_save_draft", "Save an email draft locally in your email_drafts folder. Nothing is sent.",
               {"to": to, "subject": subject, "body": body}, ["to", "subject", "body"]),
            fn("email_send", "Send an email from your own account. Sends only when confirm_send is true.",
               {"to": to, "subject": subject, "body": body,
                "confirm_send": {"type": "boolean", "description": "Must be true to send. Leave false to send nothing."}},
               ["to", "subject", "body", "confirm_send"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="email_tool.py",
        description="Optional email helper for the Hush Harness. Sends only with --confirm-send.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check-config", help="Check your email settings without showing the password.")
    p_list = sub.add_parser("list-inbox", help="List recent inbox emails without marking them read.")
    p_list.add_argument("--limit", type=int, default=None)
    p_draft = sub.add_parser("save-draft", help="Save a draft locally. Nothing is sent.")
    p_draft.add_argument("to")
    p_draft.add_argument("subject")
    p_draft.add_argument("body")
    p_send = sub.add_parser("send", help="Send an email. Requires --confirm-send.")
    p_send.add_argument("to")
    p_send.add_argument("subject")
    p_send.add_argument("body")
    p_send.add_argument("--confirm-send", action="store_true", help="Required. Without it nothing is sent.")
    sub.add_parser("tools-json", help="Print tool definitions to save as tools.json if you choose.")
    return parser


def run(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    member_dir = resolve_member_dir(args.member_dir)
    if not member_dir.is_dir():
        print(f"The member folder was not found: {member_dir}")
        return 1

    params: dict = {}
    for name in ("limit", "to", "subject", "body", "confirm_send"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    secret = load_password(member_dir)

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "check-config":
            result = check_config(member_dir)
        elif args.command == "list-inbox":
            result = list_inbox(member_dir, args.limit)
        elif args.command == "save-draft":
            result = save_draft(member_dir, args.to, args.subject, args.body)
        elif args.command == "send":
            result = send(member_dir, args.to, args.subject, args.body, args.confirm_send)
        else:
            raise EmailError(f"Unknown command: {args.command}")
    except EmailError as e:
        log_action(member_dir, args.command, params, ok=False, error=_scrub(str(e), secret), secret=secret)
        print(_scrub(f"A gentle note: {e}", secret))
        return 1
    except Exception as e:
        err = _scrub(f"{type(e).__name__}: {e}", secret)
        log_action(member_dir, args.command, params, ok=False, error=err, secret=secret)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    log_action(member_dir, args.command, params, ok=True, secret=secret)
    print(_scrub(json.dumps(result, indent=2, ensure_ascii=False), secret))
    return 0


if __name__ == "__main__":
    sys.exit(run())
