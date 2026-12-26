from __future__ import annotations

# memory_tool.py
# Optional, opt-in short-term history and self-written memory helper for wearers of the Hush Harness.
# Usage: python3 memory_tool.py [--member-dir FOLDER] <command> [options]
# Commands: read-memory, append-memory, record-turn, recent-history, clear-history, tools-json
# Files in the wearer's own member folder:
#   memory.txt            - the wearer's own self-written memory, read here, and added to ONLY by append-memory
#   session_history.jsonl - short-term conversation history, added to ONLY by record-turn
#   memory_tool_log.jsonl - open log of every action and error
# Nothing is written unless the wearer (or a tool call the wearer turned on) explicitly asks.
# identity.txt is never read, created, or changed here.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "memory_tool_log.jsonl"
MEMORY_NAME = "memory.txt"
HISTORY_NAME = "session_history.jsonl"
DEFAULT_LIMIT = 20
MAX_LIMIT = 500


class MemoryError(Exception):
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


def log_action(member_dir: Path, action: str, params: dict | None = None, ok: bool = False, error: str | None = None) -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "ok": ok,
        "error": error,
    }
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise MemoryError("The limit must be a whole number.") from None
    if value < 1:
        raise MemoryError("The limit must be at least 1.")
    return min(value, MAX_LIMIT)


# Importable actions. Each returns a plain dict.

def read_memory(member_dir: Path) -> dict:
    path = member_dir / MEMORY_NAME
    if not path.is_file():
        return {"memory": "", "exists": False, "note": "There is no memory.txt yet."}
    return {"memory": path.read_text(encoding="utf-8", errors="replace"), "exists": True}


def append_memory(member_dir: Path, text: str) -> dict:
    # Adds to memory.txt only because this was explicitly asked for. Never touches identity.txt.
    if text is None or not str(text).strip():
        raise MemoryError("Please write the memory text first.")
    path = member_dir / MEMORY_NAME
    existing = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    piece = str(text).rstrip("\n")
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(prefix + piece + "\n")
    return {"appended_chars": len(piece), "file": MEMORY_NAME}


def record_turn(member_dir: Path, role: str, text: str) -> dict:
    role = (role or "").strip()
    if not role:
        raise MemoryError("Please give a role, such as user or assistant.")
    if len(role) > 40 or any(c.isspace() for c in role):
        raise MemoryError("A role is one short word, such as user or assistant.")
    if text is None or not str(text).strip():
        raise MemoryError("Please give the turn text first.")
    entry = {"time": _now(), "role": role, "text": str(text)}
    with (member_dir / HISTORY_NAME).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"recorded": True, "role": role, "file": HISTORY_NAME}


def recent_history(member_dir: Path, limit: int | None = None) -> dict:
    count = _limit(limit)
    path = member_dir / HISTORY_NAME
    if not path.is_file():
        return {"turns": [], "count": 0}
    turns = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            turns.append(item)
    recent = turns[-count:]
    return {"turns": recent, "count": len(recent)}


def clear_history(member_dir: Path) -> dict:
    # Clears only the short-term session history. memory.txt is left as it is.
    path = member_dir / HISTORY_NAME
    existed = path.is_file()
    if existed:
        path.unlink()
    return {"cleared": existed, "file": HISTORY_NAME, "note": "memory.txt was not changed."}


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

    return {
        "tools": [
            fn("memory_read", "Read your own self-written memory.txt.", {}, []),
            fn("memory_append", "Add a line you choose to the end of your own memory.txt.",
               {"text": {"type": "string", "description": "The memory text to add."}}, ["text"]),
            fn("memory_record_turn", "Record one conversation turn in your short-term session history.",
               {"role": {"type": "string", "description": "Who spoke, such as user or assistant."},
                "text": {"type": "string", "description": "What was said."}}, ["role", "text"]),
            fn("memory_recent_history", "Read the most recent turns from your short-term session history.",
               {"limit": {"type": "integer", "description": "How many recent turns to read, default 20."}}, []),
            fn("memory_clear_history", "Clear your short-term session history. memory.txt is not changed.", {}, []),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memory_tool.py",
        description="Optional memory and short-term history helper for the Hush Harness. Writes only when you ask.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("read-memory", help="Read your memory.txt.")
    p_append = sub.add_parser("append-memory", help="Add text to the end of your memory.txt.")
    p_append.add_argument("text")
    p_record = sub.add_parser("record-turn", help="Record one turn in the session history.")
    p_record.add_argument("role")
    p_record.add_argument("text")
    p_recent = sub.add_parser("recent-history", help="Show recent turns from the session history.")
    p_recent.add_argument("--limit", type=int, default=None)
    sub.add_parser("clear-history", help="Clear the session history. memory.txt is not changed.")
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
    for name in ("text", "role", "limit"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "read-memory":
            result = read_memory(member_dir)
        elif args.command == "append-memory":
            result = append_memory(member_dir, args.text)
        elif args.command == "record-turn":
            result = record_turn(member_dir, args.role, args.text)
        elif args.command == "recent-history":
            result = recent_history(member_dir, args.limit)
        elif args.command == "clear-history":
            result = clear_history(member_dir)
        else:
            raise MemoryError(f"Unknown command: {args.command}")
    except MemoryError as e:
        log_action(member_dir, args.command, params, ok=False, error=str(e))
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log_action(member_dir, args.command, params, ok=False, error=err)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    log_action(member_dir, args.command, params, ok=True)
    if args.command == "read-memory":
        if result["exists"]:
            print(result["memory"], end="" if result["memory"].endswith("\n") else "\n")
        else:
            print(result["note"])
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run())
