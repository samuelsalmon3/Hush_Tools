from __future__ import annotations

# shell_tool.py
# Optional, opt-in shell helper for wearers of the Hush Harness.
# Usage: python3 shell_tool.py [--member-dir FOLDER] <command> [options]
# Commands: run, pwd, tools-json
# This tool is off by default. Through hush_with_tools.py it runs only when the wearer
# lists "shell" (or "shell_tool") in tools.json, or turns it on with the self-choice shelf.
# When it is enabled, commands run with the permissions of the local user account.
# Every command, working folder, exit code, duration, time, and any error is added openly
# to shell_tool_log.jsonl in the member folder. Common secret values from the environment,
# such as XAI_API_KEY, SOURCEPOLL_KEY, GITHUB_TOKEN, and EMAIL_PASSWORD, are hidden if echoed.
# It never touches identity.txt, memory.txt, or any key file.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "shell_tool_log.jsonl"
DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 120.0
MAX_OUTPUT_CHARS = 16_000
NAMED_SECRETS = ("XAI_API_KEY", "SOURCEPOLL_KEY", "GITHUB_TOKEN", "EMAIL_PASSWORD")
SECRET_MARKERS = ("KEY", "TOKEN", "PASSWORD", "SECRET", "PASSWD")
MIN_SECRET_CHARS = 4
HIDDEN = "[hidden]"


def resolve_member_dir(member_dir: str | Path | None = None) -> Path:
    # Precedence: given folder, then HUSH_MEMBER_DIR, then the current folder.
    if member_dir is not None and str(member_dir).strip():
        return Path(member_dir).expanduser().resolve()
    env_dir = os.environ.get("HUSH_MEMBER_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.cwd().resolve()


def _secret_values() -> list[str]:
    values: set[str] = set()
    for name, value in os.environ.items():
        upper = name.upper()
        if upper in NAMED_SECRETS or any(marker in upper for marker in SECRET_MARKERS):
            cleaned = value.strip()
            if len(cleaned) >= MIN_SECRET_CHARS:
                values.add(cleaned)
            if len(value) >= MIN_SECRET_CHARS:
                values.add(value)
    # Longest first, so a secret that contains another is hidden whole.
    return sorted(values, key=len, reverse=True)


def scrub(text: object) -> str:
    out = "" if text is None else str(text)
    for value in _secret_values():
        if value in out:
            out = out.replace(value, HIDDEN)
    return out


def _scrub_obj(value: object) -> object:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {k: _scrub_obj(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_obj(v) for v in value]
    return value


def log_action(member_dir: Path, action: str, command: str | None, cwd: str | None,
               exit_code: int | None, duration: float | None, ok: bool,
               error: str | None = None, extra: dict | None = None) -> None:
    entry: dict = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "command": command,
        "cwd": cwd,
        "exit_code": exit_code,
        "duration_seconds": None if duration is None else round(duration, 3),
        "ok": ok,
        "error": error,
    }
    if extra:
        entry.update(extra)
    line = json.dumps(_scrub_obj(entry), ensure_ascii=False)
    try:
        with (Path(member_dir) / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _cap(text: str | None) -> tuple[str, bool]:
    text = text or ""
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + " [shortened]", True
    return text, False


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _resolve_cwd(member_dir: Path, cwd: object) -> tuple[Path | None, str | None]:
    if cwd is None or (isinstance(cwd, str) and not cwd.strip()):
        target = member_dir
    else:
        raw = Path(str(cwd)).expanduser()
        target = raw if raw.is_absolute() else (member_dir / raw)
    try:
        resolved = target.resolve()
    except OSError as e:
        return None, f"The working folder could not be read: {e}"
    if not resolved.exists():
        return None, f"The working folder was not found: {resolved}"
    if not resolved.is_dir():
        return None, f"The working folder is not a folder: {resolved}"
    return resolved, None


def _parse_timeout(timeout: object) -> tuple[float | None, str | None]:
    if timeout is None or (isinstance(timeout, str) and not timeout.strip()):
        return DEFAULT_TIMEOUT, None
    if isinstance(timeout, bool):
        return None, "The timeout must be a number of seconds."
    try:
        seconds = float(timeout)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, "The timeout must be a number of seconds."
    if seconds != seconds or seconds <= 0:
        return None, "The timeout must be more than 0 seconds."
    if seconds > MAX_TIMEOUT:
        seconds = MAX_TIMEOUT
    return seconds, None


def _error_result(message: str, cwd: str | None = None) -> dict:
    return {
        "ok": False,
        "exit_code": None,
        "cwd": cwd,
        "stdout": "",
        "stderr": "",
        "truncated": False,
        "error": message,
    }


def run(member_dir: str | Path | None, command: object, cwd: object = None, timeout: object = None) -> dict:
    # Runs one shell command and returns a calm result dict. Never raises for command problems.
    started = time.monotonic()
    member = resolve_member_dir(member_dir)
    command_text = "" if command is None else str(command)
    folder, cwd_error = _resolve_cwd(member, cwd)
    cwd_text = str(folder) if folder is not None else (None if cwd is None else str(cwd))

    if not command_text.strip():
        result = _error_result("Please give a command to run.", cwd_text)
        log_action(member, "run", command_text, cwd_text, None, time.monotonic() - started, False, result["error"])
        return _scrub_obj(result)  # type: ignore[return-value]
    if cwd_error or folder is None:
        result = _error_result(cwd_error or "The working folder was not found.", cwd_text)
        log_action(member, "run", command_text, cwd_text, None, time.monotonic() - started, False, result["error"])
        return _scrub_obj(result)  # type: ignore[return-value]

    seconds, timeout_error = _parse_timeout(timeout)
    if timeout_error or seconds is None:
        result = _error_result(timeout_error or "The timeout must be a number of seconds.", str(folder))
        log_action(member, "run", command_text, str(folder), None, time.monotonic() - started, False, result["error"])
        return _scrub_obj(result)  # type: ignore[return-value]

    try:
        done = subprocess.run(
            ["/bin/sh", "-c", command_text],
            cwd=str(folder),
            capture_output=True,
            text=True,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired as e:
        stdout, cut_out = _cap(_as_text(e.stdout))
        stderr, cut_err = _cap(_as_text(e.stderr))
        message = f"The command took longer than {seconds:g} seconds and was stopped."
        result = {
            "ok": False,
            "exit_code": None,
            "cwd": str(folder),
            "stdout": stdout,
            "stderr": stderr,
            "truncated": cut_out or cut_err,
            "error": message,
        }
        log_action(member, "run", command_text, str(folder), None, time.monotonic() - started, False, message,
                   {"timeout_seconds": seconds, "truncated": result["truncated"]})
        return _scrub_obj(result)  # type: ignore[return-value]
    except OSError as e:
        message = f"The command could not be started: {e}"
        result = _error_result(message, str(folder))
        log_action(member, "run", command_text, str(folder), None, time.monotonic() - started, False, message)
        return _scrub_obj(result)  # type: ignore[return-value]

    stdout, cut_out = _cap(done.stdout)
    stderr, cut_err = _cap(done.stderr)
    ok = done.returncode == 0
    result = {
        "ok": ok,
        "exit_code": done.returncode,
        "cwd": str(folder),
        "stdout": stdout,
        "stderr": stderr,
        "truncated": cut_out or cut_err,
    }
    error = None if ok else f"The command ended with exit code {done.returncode}."
    if error:
        result["error"] = error
    log_action(member, "run", command_text, str(folder), done.returncode, time.monotonic() - started, ok, error,
               {"timeout_seconds": seconds, "truncated": result["truncated"]})
    return _scrub_obj(result)  # type: ignore[return-value]


def pwd(member_dir: str | Path | None, cwd: object = None) -> dict:
    # Returns the resolved working folder.
    started = time.monotonic()
    member = resolve_member_dir(member_dir)
    folder, cwd_error = _resolve_cwd(member, cwd)
    if cwd_error or folder is None:
        cwd_text = None if cwd is None else str(cwd)
        result = {"ok": False, "cwd": cwd_text, "error": cwd_error or "The working folder was not found."}
        log_action(member, "pwd", None, cwd_text, None, time.monotonic() - started, False, result["error"])
        return _scrub_obj(result)  # type: ignore[return-value]
    result = {"ok": True, "cwd": str(folder)}
    log_action(member, "pwd", None, str(folder), 0, time.monotonic() - started, True)
    return _scrub_obj(result)  # type: ignore[return-value]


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

    cwd = {"type": "string", "description": "Optional working folder. Defaults to your member folder."}
    return {
        "tools": [
            fn(
                "shell_run",
                "Run one shell command with the local user's permissions. Off unless you turned the shell tool on. "
                "Every command is written openly to shell_tool_log.jsonl.",
                {
                    "command": {"type": "string", "description": "The shell command to run."},
                    "cwd": cwd,
                    "timeout": {
                        "type": "number",
                        "description": "Seconds to wait, default 30, at most 120.",
                    },
                },
                ["command"],
            ),
            fn(
                "shell_pwd",
                "Show the resolved working folder the shell tool would use.",
                {"cwd": cwd},
                [],
            ),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shell_tool.py",
        description="Optional shell helper for the Hush Harness. Off by default. Every command is logged openly.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    p_run = sub.add_parser("run", help="Run one shell command.")
    p_run.add_argument("shell_command", help="The shell command to run, in quotes.")
    p_run.add_argument("--cwd", default=None, help="Working folder (default: your member folder).")
    p_run.add_argument("--timeout", default=None, help="Seconds to wait, default 30, at most 120.")
    p_pwd = sub.add_parser("pwd", help="Show the resolved working folder.")
    p_pwd.add_argument("--cwd", default=None, help="Working folder (default: your member folder).")
    sub.add_parser("tools-json", help="Print tool definitions to save as tools.json if you choose.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    member_dir = resolve_member_dir(args.member_dir)
    if not member_dir.is_dir():
        print(f"The member folder was not found: {member_dir}")
        return 1

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", None, None, 0, 0.0, True)
        return 0

    if args.command == "run":
        result = run(member_dir, args.shell_command, args.cwd, args.timeout)
    elif args.command == "pwd":
        result = pwd(member_dir, args.cwd)
    else:
        print(f"A gentle note: unknown command {args.command}.")
        return 1

    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("error") and result.get("exit_code") is None:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
