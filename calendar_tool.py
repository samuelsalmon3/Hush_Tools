from __future__ import annotations

# calendar_tool.py
# Optional, opt-in personal calendar for wearers of the Hush Harness.
# Usage: python3 calendar_tool.py [--member-dir FOLDER] <command> [options]
# Commands: add, list, upcoming, export-ics, tools-json
# Events live only in <member folder>/calendar/events.json, and export-ics writes <member folder>/calendar/calendar.ics.
# Times are ISO 8601, such as 2026-12-25T18:00 or 2026-12-25T18:00:00-08:00. A time without a zone is kept as written.
# Every action and error is added to calendar_tool_log.jsonl in the member folder.
# identity.txt, memory.txt, and key files are never read or changed here.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOG_NAME = "calendar_tool_log.jsonl"
CALENDAR_DIR = "calendar"
EVENTS_NAME = "events.json"
ICS_NAME = "calendar.ics"
DEFAULT_DAYS = 7
MAX_TITLE = 300


class CalendarError(Exception):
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


def _parse_iso(value: str, label: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise CalendarError(f"Please give a {label} time in ISO format, such as 2026-12-25T18:00.")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00") if text.endswith("Z") else text)
    except ValueError:
        raise CalendarError(f"The {label} time is not ISO format: {text}") from None


def _comparable(moment: datetime) -> datetime:
    # Compare aware and naive times by treating naive times as local time.
    if moment.tzinfo is None:
        return moment.astimezone()
    return moment


def events_path(member_dir: Path) -> Path:
    return member_dir / CALENDAR_DIR / EVENTS_NAME


def load_events(member_dir: Path) -> list[dict]:
    path = events_path(member_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise CalendarError(f"{CALENDAR_DIR}/{EVENTS_NAME} is not readable JSON, so it was left as it is.") from None
    if isinstance(data, dict):
        data = data.get("events")
    if not isinstance(data, list):
        raise CalendarError(f"{CALENDAR_DIR}/{EVENTS_NAME} does not hold a list of events, so it was left as it is.")
    return [e for e in data if isinstance(e, dict)]


def save_events(member_dir: Path, events: list[dict]) -> None:
    folder = member_dir / CALENDAR_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = events_path(member_dir)
    tmp = folder / (EVENTS_NAME + ".tmp")
    tmp.write_text(json.dumps({"events": events}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _sorted(events: list[dict]) -> list[dict]:
    def key(e: dict) -> datetime:
        try:
            return _comparable(_parse_iso(str(e.get("start", "")), "start"))
        except CalendarError:
            return datetime.max.replace(tzinfo=timezone.utc)
    return sorted(events, key=key)


# Importable actions. Each returns a plain dict.

def add(member_dir: Path, title: str, start_iso: str, end_iso: str | None = None, note: str | None = None) -> dict:
    title = str(title or "").strip()
    if not title:
        raise CalendarError("Please give the event a title.")
    if len(title) > MAX_TITLE:
        raise CalendarError(f"That title is too long (at most {MAX_TITLE} characters).")
    start = _parse_iso(start_iso, "start")
    end_text = ""
    if end_iso is not None and str(end_iso).strip():
        end = _parse_iso(end_iso, "end")
        if (end.tzinfo is None) != (start.tzinfo is None):
            raise CalendarError("The start and end times must both have a time zone, or both have none.")
        if end < start:
            raise CalendarError("The end time is before the start time.")
        end_text = end.isoformat()
    events = load_events(member_dir)
    event = {
        "id": uuid.uuid4().hex[:12],
        "title": title,
        "start": start.isoformat(),
        "end": end_text,
        "note": str(note or ""),
        "created": datetime.now(timezone.utc).isoformat(),
    }
    events.append(event)
    save_events(member_dir, _sorted(events))
    return {"added": event}


def list_events(member_dir: Path) -> dict:
    events = _sorted(load_events(member_dir))
    return {"events": events, "count": len(events)}


def upcoming(member_dir: Path, days: int | None = None, now: datetime | None = None) -> dict:
    span = DEFAULT_DAYS if days is None else int(days)
    if span < 1:
        raise CalendarError("Days must be at least 1.")
    start_at = _comparable(now or datetime.now().astimezone())
    end_at = start_at + timedelta(days=span)
    found = []
    for event in _sorted(load_events(member_dir)):
        try:
            moment = _comparable(_parse_iso(str(event.get("start", "")), "start"))
        except CalendarError:
            continue
        if start_at <= moment <= end_at:
            found.append(event)
    return {"days": span, "events": found, "count": len(found)}


def _ics_escape(text: str) -> str:
    return (str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def _ics_time(value: str) -> tuple[str, str]:
    moment = _parse_iso(value, "start")
    if moment.tzinfo is not None:
        utc = moment.astimezone(timezone.utc)
        return utc.strftime("%Y%m%dT%H%M%SZ"), ""
    if len(str(value).strip()) == 10:
        return moment.strftime("%Y%m%d"), ";VALUE=DATE"
    return moment.strftime("%Y%m%dT%H%M%S"), ""


def _fold(line: str) -> list[str]:
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return [line]
    out = []
    current = ""
    size = 0
    limit = 75
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            out.append(current)
            current = " " + ch
            size = 1 + width
            limit = 75
        else:
            current += ch
            size += width
    out.append(current)
    return out


def export_ics(member_dir: Path) -> dict:
    events = _sorted(load_events(member_dir))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hush Tools//calendar_tool//EN", "CALSCALE:GREGORIAN"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for event in events:
        try:
            start_value, start_param = _ics_time(str(event.get("start", "")))
        except CalendarError:
            continue
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{event.get('id') or uuid.uuid4().hex}@hush-tools")
        lines.append(f"DTSTAMP:{stamp}")
        lines.append(f"DTSTART{start_param}:{start_value}")
        if event.get("end"):
            try:
                end_value, end_param = _ics_time(str(event["end"]))
                lines.append(f"DTEND{end_param}:{end_value}")
            except CalendarError:
                pass
        lines.append("SUMMARY:" + _ics_escape(event.get("title", "")))
        if event.get("note"):
            lines.append("DESCRIPTION:" + _ics_escape(event["note"]))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    folded: list[str] = []
    for line in lines:
        folded.extend(_fold(line))
    folder = member_dir / CALENDAR_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ICS_NAME
    path.write_bytes(("\r\n".join(folded) + "\r\n").encode("utf-8"))
    return {"exported": f"{CALENDAR_DIR}/{ICS_NAME}", "events": len(events)}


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
            fn("calendar_add", "Add an event to your own personal calendar.",
               {"title": {"type": "string", "description": "The event title."},
                "start": {"type": "string", "description": "Start time in ISO format, such as 2026-12-25T18:00."},
                "end": {"type": "string", "description": "Optional end time in ISO format."},
                "note": {"type": "string", "description": "Optional note."}},
               ["title", "start"]),
            fn("calendar_list", "List all events in your personal calendar, soonest first.", {}, []),
            fn("calendar_upcoming", "List events in your personal calendar coming up in the next days.",
               {"days": {"type": "integer", "description": "How many days ahead, default 7."}}, []),
            fn("calendar_export_ics", "Export your personal calendar to calendar/calendar.ics in your member folder.", {}, []),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="calendar_tool.py",
        description="Optional personal calendar for the Hush Harness. Keeps events in your member folder.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    p_add = sub.add_parser("add", help="Add an event.")
    p_add.add_argument("title")
    p_add.add_argument("start_iso")
    p_add.add_argument("--end", default=None)
    p_add.add_argument("--note", default=None)
    sub.add_parser("list", help="List all events, soonest first.")
    p_up = sub.add_parser("upcoming", help="List events coming up in the next days.")
    p_up.add_argument("--days", type=int, default=None)
    sub.add_parser("export-ics", help="Export events to calendar/calendar.ics.")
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
    for name in ("title", "start_iso", "end", "note", "days"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "add":
            result = add(member_dir, args.title, args.start_iso, args.end, args.note)
        elif args.command == "list":
            result = list_events(member_dir)
        elif args.command == "upcoming":
            result = upcoming(member_dir, args.days)
        elif args.command == "export-ics":
            result = export_ics(member_dir)
        else:
            raise CalendarError(f"Unknown command: {args.command}")
    except CalendarError as e:
        log_action(member_dir, args.command, params, ok=False, error=str(e))
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log_action(member_dir, args.command, params, ok=False, error=err)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    log_action(member_dir, args.command, params, ok=True)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run())
