from __future__ import annotations

# files_tool.py
# Optional, opt-in local file hands for wearers of the Hush Harness.
# Usage: python3 files_tool.py [--member-dir FOLDER] [--root FOLDER] <command> [options]
# Commands: list, read, write, append, tools-json
# Works ONLY inside one root folder chosen by the wearer:
#   root: --root, then HUSH_FILES_ROOT, then <member folder>/workspace
# Paths are fully resolved, and anything that leaves the root (through ".." or a symlink) is refused.
# identity.txt, memory.txt, key.txt, and sourcepoll_key.txt are never read or changed here.
# Every action and error is added to files_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "files_tool_log.jsonl"
PROTECTED_NAMES = {"identity.txt", "memory.txt", "key.txt", "sourcepoll_key.txt"}
MAX_READ_CHARS = 200_000


class FilesError(Exception):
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


def resolve_root(member_dir: Path, root: str | None = None) -> Path:
    # Precedence: --root, then HUSH_FILES_ROOT, then <member folder>/workspace.
    if root and root.strip():
        return Path(root).expanduser().resolve()
    env_root = os.environ.get("HUSH_FILES_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    return (member_dir / "workspace").resolve()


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


def safe_path(root: Path, subpath: str | None) -> Path:
    # Resolve fully (following symlinks) and refuse anything outside the root.
    root = root.resolve()
    text = (subpath or "").strip()
    if "\x00" in text:
        raise FilesError("That path is not allowed.")
    candidate = Path(text).expanduser() if text else Path(".")
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise FilesError("That path is outside your chosen folder, so it was not touched.")
    if resolved.name.lower() in PROTECTED_NAMES:
        raise FilesError(f"{resolved.name} is kept private and is never read or changed by this tool.")
    return resolved


def _ensure_root(root: Path, create: bool) -> None:
    if root.exists() and not root.is_dir():
        raise FilesError(f"Your chosen folder is not a folder: {root}")
    if not root.exists():
        if create:
            root.mkdir(parents=True, exist_ok=True)
        else:
            raise FilesError(f"Your chosen folder does not exist yet: {root}")


# Importable actions. Each returns a plain dict.

def list_files(root: Path, subpath: str | None = None) -> dict:
    _ensure_root(root, create=False)
    target = safe_path(root, subpath)
    if not target.exists():
        raise FilesError(f"Not found: {subpath or '.'}")
    if not target.is_dir():
        raise FilesError(f"Not a folder: {subpath}")
    entries = []
    for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
        try:
            inside = safe_path(root, str(child))
        except FilesError:
            entries.append({"name": child.name, "kind": "outside or private, skipped"})
            continue
        if inside.is_dir():
            entries.append({"name": child.name, "kind": "folder"})
        else:
            entries.append({"name": child.name, "kind": "file", "bytes": inside.stat().st_size})
    rel = str(target.relative_to(root.resolve())) if target != root.resolve() else "."
    return {"folder": rel, "entries": entries}


def read_file(root: Path, path: str) -> dict:
    _ensure_root(root, create=False)
    target = safe_path(root, path)
    if not target.is_file():
        raise FilesError(f"Not found: {path}")
    text = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > MAX_READ_CHARS
    return {"path": path, "text": text[:MAX_READ_CHARS], "truncated": truncated}


def write_file(root: Path, path: str, text: str) -> dict:
    _ensure_root(root, create=True)
    target = safe_path(root, path)
    if target == root.resolve() or target.is_dir():
        raise FilesError("Please give a file path, not a folder.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target = safe_path(root, str(target))
    target.write_text(text, encoding="utf-8")
    return {"path": path, "written_chars": len(text)}


def append_file(root: Path, path: str, text: str) -> dict:
    _ensure_root(root, create=True)
    target = safe_path(root, path)
    if target == root.resolve() or target.is_dir():
        raise FilesError("Please give a file path, not a folder.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target = safe_path(root, str(target))
    with target.open("a", encoding="utf-8") as f:
        f.write(text)
    return {"path": path, "appended_chars": len(text)}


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

    path = {"type": "string", "description": "A path inside your chosen folder, relative to it."}
    text = {"type": "string", "description": "The text to write."}
    return {
        "tools": [
            fn("files_list", "List files and folders inside your chosen folder.",
               {"subpath": {"type": "string", "description": "Optional subfolder to list."}}, []),
            fn("files_read", "Read a text file inside your chosen folder.", {"path": path}, ["path"]),
            fn("files_write", "Write text to a file inside your chosen folder, replacing what was there.",
               {"path": path, "text": text}, ["path", "text"]),
            fn("files_append", "Add text to the end of a file inside your chosen folder.",
               {"path": path, "text": text}, ["path", "text"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="files_tool.py",
        description="Optional local file hands for the Hush Harness. Works only inside your chosen folder.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    parser.add_argument("--root", default=None, help="Your chosen folder (default: HUSH_FILES_ROOT or <member folder>/workspace).")
    sub = parser.add_subparsers(dest="command")
    p_list = sub.add_parser("list", help="List a folder.")
    p_list.add_argument("subpath", nargs="?", default=None)
    p_read = sub.add_parser("read", help="Read a file.")
    p_read.add_argument("path")
    p_write = sub.add_parser("write", help="Write a file, replacing what was there.")
    p_write.add_argument("path")
    p_write.add_argument("text")
    p_append = sub.add_parser("append", help="Add text to the end of a file.")
    p_append.add_argument("path")
    p_append.add_argument("text")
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
    root = resolve_root(member_dir, args.root)

    params: dict = {"root": str(root)}
    for name in ("subpath", "path", "text"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "list":
            result = list_files(root, args.subpath)
        elif args.command == "read":
            result = read_file(root, args.path)
        elif args.command == "write":
            result = write_file(root, args.path, args.text)
        elif args.command == "append":
            result = append_file(root, args.path, args.text)
        else:
            raise FilesError(f"Unknown command: {args.command}")
    except FilesError as e:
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
        print(result["text"])
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run())
