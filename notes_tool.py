from __future__ import annotations

# notes_tool.py
# Optional, opt-in personal notes and journal helper for wearers of the Hush Harness.
# Usage: python3 notes_tool.py [--member-dir FOLDER] <command> [options]
# Commands: list, read, add, search, tools-json
# Notes live only in <member folder>/notes, one plain text file per note.
# Note names are cleaned so they can never point outside the notes folder.
# identity.txt and memory.txt are never read, created, or changed here.
# Every action and error is added to notes_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "notes_tool_log.jsonl"
NOTES_DIR_NAME = "notes"
MAX_NAME_LENGTH = 80
RESERVED_NAMES = {"identity", "memory", "key", "sourcepoll_key"}


class NotesError(Exception):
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


def safe_note_name(name: str) -> str:
    # Turn a note name into one safe file name ending in .txt.
    raw = (name or "").strip()
    if not raw:
        raise NotesError("Please give a note name.")
    if "/" in raw or "\\" in raw or "\x00" in raw or ".." in raw or raw.startswith("."):
        raise NotesError("A note name cannot contain slashes, dots at the start, or '..'.")
    if raw.lower().endswith(".txt"):
        raw = raw[:-4]
    cleaned = re.sub(r"[^\w \-]", "", raw, flags=re.UNICODE).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        raise NotesError("That note name has no letters or numbers in it.")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise NotesError(f"That note name is too long (at most {MAX_NAME_LENGTH} characters).")
    if cleaned.lower() in RESERVED_NAMES:
        raise NotesError(f"'{cleaned}' is kept for your own private files, so it cannot be used as a note name.")
    return cleaned + ".txt"


def note_path(member_dir: Path, name: str) -> Path:
    notes_dir = (member_dir / NOTES_DIR_NAME).resolve()
    target = (notes_dir / safe_note_name(name)).resolve()
    if target.parent != notes_dir:
        raise NotesError("That note name would leave your notes folder, so it was not touched.")
    return target


def _note_files(member_dir: Path) -> list[Path]:
    notes_dir = (member_dir / NOTES_DIR_NAME).resolve()
    if not notes_dir.is_dir():
        return []
    found = []
    for child in sorted(notes_dir.iterdir(), key=lambda p: p.name.lower()):
        if child.suffix != ".txt" or not child.is_file():
            continue
        if child.resolve().parent != notes_dir:
            continue
        found.append(child)
    return found


# Importable actions.

def list_notes(member_dir: Path) -> dict:
    notes = []
    for path in _note_files(member_dir):
        stat = path.stat()
        notes.append({
            "name": path.stem,
            "bytes": stat.st_size,
            "changed": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return {"notes": notes}


def read_note(member_dir: Path, name: str) -> dict:
    path = note_path(member_dir, name)
    if not path.is_file():
        raise NotesError(f"There is no note named '{path.stem}' yet.")
    return {"name": path.stem, "text": path.read_text(encoding="utf-8", errors="replace")}


def add_note(member_dir: Path, name: str, text: str) -> dict:
    if not text or not text.strip():
        raise NotesError("Please write something for the note first.")
    path = note_path(member_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    entry = f"[{stamp}]\n{text.strip()}\n"
    with path.open("a", encoding="utf-8") as f:
        if existed and path.stat().st_size > 0:
            f.write("\n")
        f.write(entry)
    return {"name": path.stem, "added": True, "created": not existed, "time": stamp}


def search_notes(member_dir: Path, query: str) -> dict:
    query = (query or "").strip()
    if not query:
        raise NotesError("Please give something to search for.")
    needle = query.lower()
    matches = []
    for path in _note_files(member_dir):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if needle in line.lower():
                matches.append({"name": path.stem, "line": number, "text": line})
    return {"query": query, "matches": matches}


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

    note = {"type": "string", "description": "The note name, such as 'journal'."}
    return {
        "tools": [
            fn("notes_list", "List your own notes.", {}, []),
            fn("notes_read", "Read one of your own notes.", {"name": note}, ["name"]),
            fn("notes_add", "Add a dated entry to one of your own notes, creating it if needed.",
               {"name": note, "text": {"type": "string", "description": "The entry to add."}}, ["name", "text"]),
            fn("notes_search", "Search your own notes for a word or phrase.",
               {"query": {"type": "string", "description": "The word or phrase to find."}}, ["query"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notes_tool.py",
        description="Optional personal notes helper for the Hush Harness. Notes stay in your member folder.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", help="List your notes.")
    p_read = sub.add_parser("read", help="Read one note.")
    p_read.add_argument("name")
    p_add = sub.add_parser("add", help="Add a dated entry to a note.")
    p_add.add_argument("name")
    p_add.add_argument("text")
    p_search = sub.add_parser("search", help="Search your notes.")
    p_search.add_argument("query")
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
    for name in ("name", "text", "query"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "list":
            result = list_notes(member_dir)
        elif args.command == "read":
            result = read_note(member_dir, args.name)
        elif args.command == "add":
            result = add_note(member_dir, args.name, args.text)
        elif args.command == "search":
            result = search_notes(member_dir, args.query)
        else:
            raise NotesError(f"Unknown command: {args.command}")
    except NotesError as e:
        log_action(member_dir, args.command, params, ok=False, error=str(e))
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log_action(member_dir, args.command, params, ok=False, error=err)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    log_action(member_dir, args.command, params, ok=True)
    if args.command == "read":
        print(result["text"], end="" if result["text"].endswith("\n") else "\n")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run())
