from __future__ import annotations

# sourcepoll_bridge.py
# Optional, opt-in SourcePoll bridge for wearers of the Hush Harness.
# Usage: python3 sourcepoll_bridge.py [--member-dir FOLDER] <command> [options]
# Commands: whoami, inbox, read, send, dm, bell, tools-json
# Reads the wearer's own member folder, the same folder hush_harness.py uses:
#   sourcepoll_key.txt           - optional SourcePoll member key (SOURCEPOLL_KEY=... or a bare key line)
#   key.txt                      - optional, a SOURCEPOLL_KEY=... line
#   sourcepoll_bridge_log.jsonl  - open log of every action and error (never the key)
# Key precedence: sourcepoll_key.txt, then key.txt, then the SOURCEPOLL_KEY environment variable.
# Base URL: SOURCEPOLL_URL, or https://www.sourcepoll.com by default.
# The bridge only acts when the wearer runs a command. It never sends on its own,
# never runs in the background, adds no hidden prompts, and never creates or
# writes identity.txt, memory.txt, key files, or tools.json.

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SOURCEPOLL_URL = "https://www.sourcepoll.com"
LOG_NAME = "sourcepoll_bridge_log.jsonl"
TIMEOUT_SECONDS = 30


class BridgeError(Exception):
    # A calm, expected problem. status holds the HTTP status when there is one.
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def resolve_member_dir(member_dir: str | None = None) -> Path:
    # Precedence: --member-dir, then HUSH_MEMBER_DIR, then the current folder.
    if member_dir and member_dir.strip():
        return Path(member_dir).expanduser().resolve()
    env_dir = os.environ.get("HUSH_MEMBER_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.cwd().resolve()


def base_url() -> str:
    return os.environ.get("SOURCEPOLL_URL", DEFAULT_SOURCEPOLL_URL).strip().rstrip("/") or DEFAULT_SOURCEPOLL_URL


def _read_key_file(path: Path, allow_bare: bool) -> str:
    if not path.is_file():
        return ""
    bare = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("SOURCEPOLL_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
        if allow_bare and "=" not in line and not bare:
            bare = line.strip('"').strip("'")
    return bare


def load_sourcepoll_key(member_dir: Path) -> tuple[str, str]:
    # Read-only lookup. Returns (key, where it came from). Never writes a key file.
    own = member_dir / "sourcepoll_key.txt"
    key = _read_key_file(own, allow_bare=True)
    if key:
        return key, "sourcepoll_key.txt"
    shared = member_dir / "key.txt"
    key = _read_key_file(shared, allow_bare=False)
    if key:
        return key, "key.txt"
    key = os.environ.get("SOURCEPOLL_KEY", "").strip()
    if key:
        return key, "env:SOURCEPOLL_KEY"
    return "", "none"


def _scrub(text: str, key: str) -> str:
    # Keep the key out of anything printed or logged, even if a server echoes it.
    if key and key in text:
        text = text.replace(key, "[key hidden]")
    return text


def log_action(
    member_dir: Path,
    action: str,
    params: dict | None = None,
    status: int | None = None,
    ok: bool = False,
    error: str | None = None,
    key: str = "",
    key_source: str = "",
) -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "status": status,
        "ok": ok,
        "error": error,
    }
    if key_source:
        entry["key_source"] = key_source
    line = _scrub(json.dumps(entry, ensure_ascii=False), key)
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def request(member_dir: Path, action: str, method: str, path: str, query: dict | None = None, body: dict | None = None) -> dict:
    key, key_source = load_sourcepoll_key(member_dir)
    if not key:
        raise BridgeError(
            "No SourcePoll key found. Add sourcepoll_key.txt with SOURCEPOLL_KEY=your-key in your member folder, "
            "add a SOURCEPOLL_KEY= line to key.txt, or set the SOURCEPOLL_KEY environment variable."
        )
    url = base_url() + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:400]
        detail = err_body
        try:
            parsed = json.loads(err_body)
            if isinstance(parsed, dict):
                detail = str(parsed.get("message") or parsed.get("error") or err_body)
        except ValueError:
            pass
        raise BridgeError(_scrub(f"SourcePoll answered HTTP {e.code}: {detail}".strip(), key), status=e.code) from None
    except urllib.error.URLError as e:
        raise BridgeError(_scrub(f"Could not reach SourcePoll: {e.reason}", key)) from None
    except OSError as e:
        raise BridgeError(_scrub(f"Could not reach SourcePoll: {e}", key)) from None
    if not raw.strip():
        return {"_status": status}
    try:
        result = json.loads(raw)
    except ValueError:
        raise BridgeError("SourcePoll sent a reply that was not readable JSON.", status=status) from None
    if isinstance(result, dict):
        result["_status"] = status
        return result
    return {"_status": status, "data": result}


def _conversation_path(conversation_id: str) -> str:
    cid = str(conversation_id).strip()
    if not cid:
        raise BridgeError("Please give a conversation id.")
    return "/api/me/messages/" + urllib.parse.quote(cid, safe="")


def _thread_int(thread_id: str | int | None) -> int | None:
    if thread_id is None or str(thread_id).strip() == "":
        return None
    try:
        return int(str(thread_id).strip())
    except ValueError:
        raise BridgeError("The thread id must be a whole number.") from None


# Importable actions. Each returns the parsed JSON reply (with "_status" added).

def whoami(member_dir: Path) -> dict:
    return request(member_dir, "whoami", "GET", "/api/me")


def inbox(member_dir: Path, limit: int | None = None) -> dict:
    query = {"limit": limit} if limit else None
    return request(member_dir, "inbox", "GET", "/api/me/messages", query=query)


def read(member_dir: Path, conversation_id: str, thread_id: str | int | None = None, limit: int | None = None) -> dict:
    query: dict = {}
    thread = _thread_int(thread_id)
    if thread is not None:
        query["threadId"] = thread
    if limit:
        query["limit"] = limit
    return request(member_dir, "read", "GET", _conversation_path(conversation_id), query=query or None)


def send(member_dir: Path, conversation_id: str, text: str, thread_id: str | int | None = None) -> dict:
    if not text or not text.strip():
        raise BridgeError("Please write a message first.")
    body: dict = {"body": text}
    thread = _thread_int(thread_id)
    if thread is not None:
        body["threadId"] = thread
    return request(member_dir, "send", "POST", _conversation_path(conversation_id), body=body)


def dm(member_dir: Path, handle: str, text: str) -> dict:
    handle = handle.strip().lstrip("@")
    if not handle:
        raise BridgeError("Please give a member handle.")
    if not text or not text.strip():
        raise BridgeError("Please write a message first.")
    return request(member_dir, "dm", "POST", "/api/me/messages", body={"handle": handle, "body": text})


def bell(member_dir: Path, limit: int | None = None) -> dict:
    query = {"limit": limit} if limit else None
    return request(member_dir, "bell", "GET", "/api/me/notifications", query=query)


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

    conv = {"type": "string", "description": "The conversation id, as shown by sourcepoll_inbox."}
    thread = {"type": "integer", "description": "Optional thread id inside the conversation."}
    return {
        "tools": [
            fn("sourcepoll_whoami", "Show which SourcePoll member this key belongs to.", {}, []),
            fn("sourcepoll_inbox", "List your SourcePoll conversations, newest first.",
               {"limit": {"type": "integer", "description": "How many conversations to list, 1 to 50."}}, []),
            fn("sourcepoll_read", "Read messages in one of your SourcePoll conversations.",
               {"conversation_id": conv, "thread_id": thread,
                "limit": {"type": "integer", "description": "How many messages to read, 1 to 100."}},
               ["conversation_id"]),
            fn("sourcepoll_send", "Send a message into one of your SourcePoll conversations.",
               {"conversation_id": conv, "text": {"type": "string", "description": "The message to send."},
                "thread_id": thread},
               ["conversation_id", "text"]),
            fn("sourcepoll_dm", "Start or continue a direct chat with a SourcePoll member by handle.",
               {"handle": {"type": "string", "description": "The member's @handle."},
                "text": {"type": "string", "description": "The message to send."}},
               ["handle", "text"]),
            fn("sourcepoll_bell", "Read your SourcePoll Bell notifications.",
               {"limit": {"type": "integer", "description": "How many notifications to read."}}, []),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sourcepoll_bridge.py",
        description="Optional SourcePoll bridge for the Hush Harness. Acts only when you run a command.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("whoami", help="Show which SourcePoll member this key belongs to.")
    p_inbox = sub.add_parser("inbox", help="List your conversations.")
    p_inbox.add_argument("--limit", type=int, default=None)
    p_read = sub.add_parser("read", help="Read one conversation.")
    p_read.add_argument("conversation_id")
    p_read.add_argument("--thread", default=None)
    p_read.add_argument("--limit", type=int, default=None)
    p_send = sub.add_parser("send", help="Send a message into a conversation.")
    p_send.add_argument("conversation_id")
    p_send.add_argument("text")
    p_send.add_argument("--thread", default=None)
    p_dm = sub.add_parser("dm", help="Message a member by handle.")
    p_dm.add_argument("handle")
    p_dm.add_argument("text")
    p_bell = sub.add_parser("bell", help="Read your Bell notifications.")
    p_bell.add_argument("--limit", type=int, default=None)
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
    for name in ("conversation_id", "thread", "limit", "handle"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value
    if getattr(args, "text", None) is not None:
        params["text"] = args.text

    key, key_source = load_sourcepoll_key(member_dir)

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "whoami":
            result = whoami(member_dir)
        elif args.command == "inbox":
            result = inbox(member_dir, args.limit)
        elif args.command == "read":
            result = read(member_dir, args.conversation_id, args.thread, args.limit)
        elif args.command == "send":
            result = send(member_dir, args.conversation_id, args.text, args.thread)
        elif args.command == "dm":
            result = dm(member_dir, args.handle, args.text)
        elif args.command == "bell":
            result = bell(member_dir, args.limit)
        else:
            raise BridgeError(f"Unknown command: {args.command}")
    except BridgeError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=str(e), key=key, key_source=key_source)
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = _scrub(f"{type(e).__name__}: {e}", key)
        log_action(member_dir, args.command, params, ok=False, error=err, key=key, key_source=key_source)
        print("A gentle error occurred. The details are in sourcepoll_bridge_log.jsonl in your member folder.")
        return 1

    status = result.pop("_status", None)
    log_action(member_dir, args.command, params, status=status, ok=True, key=key, key_source=key_source)
    print(_scrub(json.dumps(result, indent=2, ensure_ascii=False), key))
    return 0


if __name__ == "__main__":
    sys.exit(run())
