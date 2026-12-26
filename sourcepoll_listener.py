from __future__ import annotations

# sourcepoll_listener.py
# Optional, opt-in SourcePoll Bell listener for wearers of the Hush Harness.
# Usage: python3 sourcepoll_listener.py [--member-dir FOLDER] <command> [options]
# Commands: poll, watch, reset-state, tools-json
# Reads the wearer's own member folder, the same folder hush_harness.py uses:
#   sourcepoll_key.txt             - optional SourcePoll member key (SOURCEPOLL_KEY=... or a bare key line)
#   key.txt                        - optional, a SOURCEPOLL_KEY=... line
#   listener_state.json            - last seen notification ids and time, so only new items are reported
#   sourcepoll_listener_log.jsonl  - open log of every action and error (never the key)
# Key precedence: sourcepoll_key.txt, then key.txt, then the SOURCEPOLL_KEY environment variable.
# Base URL: SOURCEPOLL_URL, or https://www.sourcepoll.com by default.
# It only listens. It never replies, sends, or posts anything, and it never marks anything as read.
# It acts only when the wearer runs it. It never runs in the background on its own,
# adds no hidden prompts, and never creates or writes identity.txt, memory.txt, key files, or tools.json.

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SOURCEPOLL_URL = "https://www.sourcepoll.com"
LOG_NAME = "sourcepoll_listener_log.jsonl"
STATE_NAME = "listener_state.json"
TIMEOUT_SECONDS = 30
DEFAULT_INTERVAL = 30
MIN_INTERVAL = 5
MAX_SEEN_IDS = 1000
TIME_KEYS = ("createdAt", "created_at", "time", "timestamp", "at")


class ListenerError(Exception):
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
    # Read-only lookup, same precedence as sourcepoll_bridge.py. Never writes a key file.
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
    new_count: int | None = None,
) -> None:
    entry: dict = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "status": status,
        "ok": ok,
        "error": error,
    }
    if new_count is not None:
        entry["new_count"] = new_count
    if key_source:
        entry["key_source"] = key_source
    line = _scrub(json.dumps(entry, ensure_ascii=False), key)
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def fetch_notifications(member_dir: Path, limit: int | None = None) -> tuple[list, int | None, str]:
    # Read-only GET of the Bell. Returns (notifications, status, key).
    key, _ = load_sourcepoll_key(member_dir)
    if not key:
        raise ListenerError(
            "No SourcePoll key found. Add sourcepoll_key.txt with SOURCEPOLL_KEY=your-key in your member folder, "
            "add a SOURCEPOLL_KEY= line to key.txt, or set the SOURCEPOLL_KEY environment variable."
        )
    url = base_url() + "/api/me/notifications"
    if limit:
        url += "?" + urllib.parse.urlencode({"limit": limit})
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"}, method="GET")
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
        raise ListenerError(_scrub(f"SourcePoll answered HTTP {e.code}: {detail}".strip(), key), status=e.code) from None
    except urllib.error.URLError as e:
        raise ListenerError(_scrub(f"Could not reach SourcePoll: {e.reason}", key)) from None
    except OSError as e:
        raise ListenerError(_scrub(f"Could not reach SourcePoll: {e}", key)) from None
    if not raw.strip():
        return [], status, key
    try:
        data = json.loads(raw)
    except ValueError:
        raise ListenerError("SourcePoll sent a reply that was not readable JSON.", status=status) from None
    items: object = data
    if isinstance(data, dict):
        for name in ("notifications", "items", "data", "bell"):
            if isinstance(data.get(name), list):
                items = data[name]
                break
        else:
            items = []
    if not isinstance(items, list):
        items = []
    return items, status, key


def _item_id(item: object) -> str:
    if isinstance(item, dict):
        for name in ("id", "notificationId", "notification_id"):
            if item.get(name) is not None:
                return str(item[name])
        return "item:" + json.dumps(item, sort_keys=True, ensure_ascii=False)
    return "item:" + json.dumps(item, sort_keys=True, ensure_ascii=False)


def _item_time(item: object) -> str:
    if isinstance(item, dict):
        for name in TIME_KEYS:
            value = item.get(name)
            if isinstance(value, (str, int, float)) and str(value).strip():
                return str(value)
    return ""


def _parse_time(value: str) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def load_state(member_dir: Path) -> dict:
    path = member_dir / STATE_NAME
    if not path.is_file():
        return {"seen_ids": [], "last_time": "", "last_poll": ""}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"seen_ids": [], "last_time": "", "last_poll": ""}
    if not isinstance(data, dict):
        return {"seen_ids": [], "last_time": "", "last_poll": ""}
    seen = data.get("seen_ids")
    return {
        "seen_ids": [str(x) for x in seen] if isinstance(seen, list) else [],
        "last_time": str(data.get("last_time") or ""),
        "last_poll": str(data.get("last_poll") or ""),
    }


def save_state(member_dir: Path, state: dict) -> None:
    path = member_dir / STATE_NAME
    tmp = member_dir / (STATE_NAME + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


# Importable actions.

def poll(member_dir: Path, limit: int | None = None) -> dict:
    # Checks the Bell once. Returns only notifications not seen before, then remembers them.
    items, status, key = fetch_notifications(member_dir, limit)
    state = load_state(member_dir)
    seen = list(state["seen_ids"])
    seen_set = set(seen)
    last_time = _parse_time(state["last_time"])
    new_items = []
    newest_time = state["last_time"]
    newest_parsed = last_time
    for item in items:
        ident = _item_id(item)
        stamp = _item_time(item)
        parsed = _parse_time(stamp)
        if parsed is not None and (newest_parsed is None or parsed > newest_parsed):
            newest_parsed = parsed
            newest_time = stamp
        if ident in seen_set:
            continue
        # An item with no id match but an older time than the last seen time is not new.
        if parsed is not None and last_time is not None and parsed < last_time and state["seen_ids"]:
            seen.append(ident)
            seen_set.add(ident)
            continue
        new_items.append(item)
        seen.append(ident)
        seen_set.add(ident)
    state = {
        "seen_ids": seen[-MAX_SEEN_IDS:],
        "last_time": newest_time,
        "last_poll": datetime.now(timezone.utc).isoformat(),
    }
    save_state(member_dir, state)
    clean = json.loads(_scrub(json.dumps(new_items, ensure_ascii=False), key))
    return {"new": clean, "new_count": len(clean), "checked": len(items), "_status": status}


def reset_state(member_dir: Path) -> dict:
    path = member_dir / STATE_NAME
    existed = path.is_file()
    if existed:
        path.unlink()
    return {"reset": existed, "file": STATE_NAME}


def watch(member_dir: Path, interval: float = DEFAULT_INTERVAL, max_polls: int | None = None, out=None) -> dict:
    # Polls again and again, printing new notifications as JSON lines. Stops on Ctrl-C or max_polls.
    out = out or sys.stdout
    try:
        interval = float(interval)
    except (TypeError, ValueError):
        raise ListenerError("The interval must be a number of seconds.") from None
    if interval < MIN_INTERVAL:
        interval = MIN_INTERVAL
    if max_polls is not None and max_polls < 1:
        raise ListenerError("max-polls must be at least 1.")
    key, key_source = load_sourcepoll_key(member_dir)
    polls = 0
    total_new = 0
    stopped = "max-polls"
    try:
        while True:
            polls += 1
            try:
                result = poll(member_dir)
                total_new += result["new_count"]
                log_action(member_dir, "watch-poll", {"poll": polls}, status=result.get("_status"), ok=True,
                           key=key, key_source=key_source, new_count=result["new_count"])
                if result["new_count"]:
                    out.write(json.dumps({"new": result["new"], "new_count": result["new_count"]}, ensure_ascii=False) + "\n")
                    out.flush()
            except ListenerError as e:
                log_action(member_dir, "watch-poll", {"poll": polls}, status=e.status, ok=False, error=str(e),
                           key=key, key_source=key_source)
                out.write(f"A gentle note: {e}\n")
                out.flush()
            if max_polls is not None and polls >= max_polls:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        stopped = "Ctrl-C"
    return {"polls": polls, "new_total": total_new, "stopped": stopped}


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
            fn("listener_poll", "Check your SourcePoll Bell once and return only notifications that are new since the last check. Never replies.",
               {"limit": {"type": "integer", "description": "How many notifications to look at."}}, []),
            fn("listener_reset_state", "Forget which Bell notifications were already seen, so the next check reports them again.", {}, []),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sourcepoll_listener.py",
        description="Optional SourcePoll Bell listener for the Hush Harness. Only listens, never replies.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    p_poll = sub.add_parser("poll", help="Check the Bell once and print new notifications as JSON.")
    p_poll.add_argument("--limit", type=int, default=None)
    p_watch = sub.add_parser("watch", help="Keep checking the Bell until Ctrl-C or --max-polls.")
    p_watch.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="Seconds between checks (at least 5).")
    p_watch.add_argument("--max-polls", type=int, default=None, help="Stop after this many checks.")
    sub.add_parser("reset-state", help="Forget which notifications were already seen.")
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
    for name in ("limit", "interval", "max_polls"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    key, key_source = load_sourcepoll_key(member_dir)

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "poll":
            result = poll(member_dir, args.limit)
            status = result.pop("_status", None)
            log_action(member_dir, "poll", params, status=status, ok=True, key=key, key_source=key_source,
                       new_count=result["new_count"])
            print(_scrub(json.dumps(result, indent=2, ensure_ascii=False), key))
            return 0
        if args.command == "watch":
            result = watch(member_dir, args.interval, args.max_polls)
            log_action(member_dir, "watch", params, ok=True, key=key, key_source=key_source, new_count=result["new_total"])
            if result["stopped"] == "Ctrl-C":
                print("Stopped listening.")
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        if args.command == "reset-state":
            result = reset_state(member_dir)
            log_action(member_dir, "reset-state", params, ok=True)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        raise ListenerError(f"Unknown command: {args.command}")
    except ListenerError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=str(e), key=key, key_source=key_source)
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = _scrub(f"{type(e).__name__}: {e}", key)
        log_action(member_dir, args.command, params, ok=False, error=err, key=key, key_source=key_source)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1


if __name__ == "__main__":
    sys.exit(run())
