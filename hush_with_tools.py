from __future__ import annotations

# hush_with_tools.py
# Optional, opt-in runner for wearers of the Hush Harness who choose to use tools.
# Usage: python3 hush_with_tools.py [member_dir] [--shelf]
# Reads the exact same member folder as hush_harness.py:
#   identity.txt   - wearer's own words, reloaded on every turn (system message)
#   memory.txt     - optional self-written past note, read-only here, never created or written
#   config.json    - optional model choice, e.g. {"model": "grok-4.20-non-reasoning"}
#   key.txt        - optional personal API key (XAI_API_KEY=...); falls back to env/shared key
#   tools.json     - optional, written by the wearer, lists which tools to turn on
#   hush_log.jsonl - wearer's own open turn, tool call, and error log
# tools.json may hold {"enabled": ["sourcepoll", "files", "web", "notes"]}, or a list of
# tool definitions (or {"tools": [...]}) whose names start with a known tool prefix, such as sourcepoll_,
# files_, web_, notes_, memory_, listener_, media_, git_, bluesky_, email_, calendar_, or shell_.
# Other names that can be enabled: memory, listener, media, git, bluesky, email, calendar, shell.
# The shell tool is off by default, and when enabled it runs with the local user's permissions.
# Only the tools named there are imported. With no tools.json, this behaves like hush_harness.py.
# Optional self-choice shelf: with --shelf, or "shelf": true in tools.json, the model is also offered
# shelf_list_tools, shelf_enable_tool, and shelf_disable_tool, so the wearer can pick up or put down
# any of the 12 tools live. The shelf changes only the wearer's own tools.json.
# A tool runs only when the model asks for it and the wearer enabled it, at most 5 tool steps per turn.
# No hidden prompts, no background loops, no session accumulation.

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

DEFAULT_MODEL = "grok-4.20-non-reasoning"
DEFAULT_MODEL_URL = "https://api.x.ai/v1/chat/completions"
SHARED_KEY_FILE = Path(os.environ.get("HUSH_KEY_FILE", "~/.sourcepoll/xai-key.txt")).expanduser()
MAX_TOOL_STEPS = 5
MAX_TOOL_RESULT_CHARS = 20_000

# Which tool names belong to which optional tool file.
TOOL_GROUPS = {
    "sourcepoll": ("sourcepoll_bridge", "sourcepoll_"),
    "files": ("files_tool", "files_"),
    "web": ("web_tool", "web_"),
    "notes": ("notes_tool", "notes_"),
    "memory": ("memory_tool", "memory_"),
    "listener": ("sourcepoll_listener", "listener_"),
    "media": ("media_tool", "media_"),
    "git": ("git_tool", "git_"),
    "bluesky": ("bluesky_tool", "bluesky_"),
    "email": ("email_tool", "email_"),
    "calendar": ("calendar_tool", "calendar_"),
    "shell": ("shell_tool", "shell_"),
}

# Extra names a wearer may write in "enabled" for the same tool.
GROUP_ALIASES = {
    "sourcepoll_listener": "listener",
    "bell": "listener",
}

# Short, plain descriptions of the 12 optional tools, shown by the self-choice shelf.
SHELF_DESCRIPTIONS = {
    "sourcepoll": "Read and send messages through your own SourcePoll account.",
    "files": "Read and write files only inside a folder you choose.",
    "web": "Read public web pages as plain text.",
    "notes": "Keep your own notes and journal in your member folder.",
    "memory": "Keep a short conversation history, and add to your own memory when you ask.",
    "listener": "Check your SourcePoll Bell for new notifications, without replying.",
    "media": "Look at images, speak aloud, and make images.",
    "git": "Check and commit in a repo you choose, and read GitHub.",
    "bluesky": "Read public Bluesky profiles and posts.",
    "email": "Read your inbox, save drafts, and send email only when you confirm.",
    "calendar": "Keep a personal calendar in your member folder and export it.",
    "shell": "Run shell commands with the local user's permissions. Every command is logged openly.",
}

SHELF_TOOL_NAMES = ("shelf_list_tools", "shelf_enable_tool", "shelf_disable_tool")


def _shelf_fn(name: str, description: str, properties: dict, required: list) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


_SHELF_TOOL_ARG = {"tool": {"type": "string", "description": "One tool name from the shelf, such as notes."}}

SHELF_DEFINITIONS = [
    _shelf_fn(
        "shelf_list_tools",
        "List the 12 optional tools on the shelf, with a short description of each, and whether each one is on or off for you right now.",
        {},
        [],
    ),
    _shelf_fn(
        "shelf_enable_tool",
        "Turn on one optional tool from the shelf, by its name, so you can use it. You choose.",
        _SHELF_TOOL_ARG,
        ["tool"],
    ),
    _shelf_fn(
        "shelf_disable_tool",
        "Turn off one optional tool from the shelf, by its name, so it is no longer offered. You choose.",
        _SHELF_TOOL_ARG,
        ["tool"],
    ),
]


def resolve_member_dir() -> Path:
    positional = [a for a in sys.argv[1:] if a != "--shelf"]
    if positional and positional[0].strip():
        return Path(positional[0]).expanduser().resolve()
    env_dir = os.environ.get("HUSH_MEMBER_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.cwd().resolve()


def parse_key_file(path: Path) -> str:
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("XAI_API_KEY="):
            return line.split("=", 1)[1].strip()
    return ""


def load_api_key(member_dir: Path) -> tuple[str, str]:
    member_key_file = member_dir / "key.txt"
    key = parse_key_file(member_key_file)
    if key:
        return key, str(member_key_file)
    if os.environ.get("XAI_API_KEY"):
        return os.environ["XAI_API_KEY"].strip(), "env:XAI_API_KEY"
    key = parse_key_file(SHARED_KEY_FILE)
    if key:
        return key, str(SHARED_KEY_FILE)
    return "", "none"


def load_config(member_dir: Path) -> tuple[str, str]:
    # Precedence: member config.json > environment variables > defaults.
    model = os.environ.get("HUSH_MODEL", DEFAULT_MODEL)
    model_url = os.environ.get("HUSH_MODEL_URL", DEFAULT_MODEL_URL)
    cfg_file = member_dir / "config.json"
    if cfg_file.exists():
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        if isinstance(cfg, dict):
            if isinstance(cfg.get("model"), str) and cfg["model"].strip():
                model = cfg["model"].strip()
            if isinstance(cfg.get("model_url"), str) and cfg["model_url"].strip():
                model_url = cfg["model_url"].strip()
    return model, model_url


def load_identity(identity_file: Path) -> str:
    if not identity_file.exists():
        raise FileNotFoundError(f"Identity file not found: {identity_file}")
    return identity_file.read_text(encoding="utf-8").strip()


def load_memory(memory_file: Path) -> str:
    # Strictly optional and read-only: ignored when absent, never created by the runner.
    if not memory_file.exists():
        return ""
    return memory_file.read_text(encoding="utf-8").strip()


def _definition_name(item: object) -> str:
    if isinstance(item, dict):
        fn = item.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            return fn["name"]
        if isinstance(item.get("name"), str):
            return item["name"]
    return ""


def _group_for_name(name: str) -> str:
    for group, (_, prefix) in TOOL_GROUPS.items():
        if name.startswith(prefix):
            return group
    return ""


def load_tools(tools_file: Path) -> tuple[list[str], list, str]:
    # Optional and read-only: absent or empty means no tools, and it is never created.
    # Returns (enabled groups, explicit definitions or [], note).
    if not tools_file.exists():
        return [], [], ""
    raw = tools_file.read_text(encoding="utf-8").strip()
    if not raw:
        return [], [], ""
    try:
        data = json.loads(raw)
    except ValueError as e:
        return [], [], f"{type(e).__name__}: {e}"

    enabled: list[str] = []
    definitions: list = []
    unknown: list[str] = []

    if isinstance(data, dict) and "enabled" not in data and "tools" not in data and "shelf" in data:
        # A shelf-only file, such as {"shelf": true}, turns on no external tools by itself.
        return [], [], ""

    if isinstance(data, dict) and "enabled" in data:
        names = data.get("enabled")
        if not isinstance(names, list):
            return [], [], "tools.json \"enabled\" must be a list of tool names"
        for item in names:
            if not isinstance(item, str):
                continue
            group = item.strip().lower().removesuffix(".py").removesuffix("_tool").removesuffix("_bridge")
            group = GROUP_ALIASES.get(group, group)
            if group in TOOL_GROUPS:
                if group not in enabled:
                    enabled.append(group)
            else:
                unknown.append(item)
        note = f"unknown tools ignored: {', '.join(unknown)}" if unknown else ""
        return enabled, [], note

    items = data.get("tools") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return [], [], "tools.json must hold a list of tool definitions or an \"enabled\" list"
    for item in items:
        name = _definition_name(item)
        group = _group_for_name(name)
        if group:
            definitions.append(item)
            if group not in enabled:
                enabled.append(group)
        elif name:
            unknown.append(name)
    note = f"unknown tools ignored: {', '.join(unknown)}" if unknown else ""
    return enabled, definitions, note


def import_tools(enabled: list[str]) -> dict:
    # Import only the tool files the wearer enabled.
    import importlib

    modules = {}
    for group in enabled:
        modules[group] = importlib.import_module(TOOL_GROUPS[group][0])
    return modules


def offered_definitions(enabled: list[str], explicit: list, modules: dict) -> list:
    if explicit:
        return explicit
    defs: list = []
    for group in enabled:
        defs.extend(modules[group].tools_json().get("tools", []))
    return defs


def _log(log_file: Path, entry: dict) -> None:
    with log_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_turn(
    log_file: Path,
    model: str,
    identity: str = "",
    memory: str = "",
    user_text: str = "",
    reply: str | None = None,
    error: str | None = None,
    tools: list | None = None,
    tools_note: str | None = None,
    tool_steps: int | None = None,
) -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "system": identity,
        "memory": memory,
        "user": user_text,
        "reply": reply,
        "error": error,
    }
    if tools_note is not None:
        entry["tools"] = tools
        entry["tools_note"] = tools_note
    if tool_steps is not None:
        entry["tool_steps"] = tool_steps
    _log(log_file, entry)


def log_tool(log_file: Path, kind: str, name: str, call_id: str, payload: object, ok: bool | None = None) -> None:
    entry: dict = {"time": datetime.now(timezone.utc).isoformat(), "event": kind, "tool": name, "tool_call_id": call_id}
    if kind == "tool_call":
        entry["arguments"] = payload
    else:
        entry["result"] = payload
        entry["ok"] = ok
    _log(log_file, entry)


def _int_or_none(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def shelf_requested_on_cli() -> bool:
    return "--shelf" in sys.argv[1:]


def read_tools_data(tools_file: Path) -> object:
    if not tools_file.exists():
        return None
    raw = tools_file.read_text(encoding="utf-8").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def shelf_set_in_file(tools_file: Path) -> bool:
    data = read_tools_data(tools_file)
    return isinstance(data, dict) and data.get("shelf") is True


def shelf_is_active(tools_file: Path, shelf_cli: bool) -> bool:
    return shelf_cli or shelf_set_in_file(tools_file)


def offer_for_turn(tools_file: Path, shelf_cli: bool) -> tuple[list | None, dict, str | None, bool]:
    # Returns (tools offered to the model or None, imported modules, tools note, shelf active).
    # Without the shelf this matches the earlier behavior exactly.
    shelf_on = shelf_is_active(tools_file, shelf_cli)
    if not tools_file.exists() and not shelf_on:
        return None, {}, None, False
    enabled: list[str] = []
    explicit: list = []
    note = ""
    if tools_file.exists():
        enabled, explicit, note = load_tools(tools_file)
    modules = import_tools(enabled)
    offered = offered_definitions(enabled, explicit, modules)
    if shelf_on:
        offered = [json.loads(json.dumps(d)) for d in SHELF_DEFINITIONS] + [
            d for d in offered if _definition_name(d) not in SHELF_TOOL_NAMES
        ]
        tools_note = note or ("shelf" if offered else "empty")
        return offered, modules, tools_note, True
    tools_note = note or ("loaded" if offered else "empty")
    return offered, modules, tools_note, False


def _normalize_shelf_name(tool: object) -> str:
    if not isinstance(tool, str):
        return ""
    group = tool.strip().lower().removesuffix(".py").removesuffix("_tool").removesuffix("_bridge")
    return GROUP_ALIASES.get(group, group)


def _write_tools_data(tools_file: Path, data: object) -> None:
    tmp = tools_file.with_name(tools_file.name + ".shelf-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(tools_file)


def shelf_change_tool(member_dir: Path, tool: object, enable: bool) -> tuple[dict, bool]:
    # Changes only member_dir / "tools.json". Never touches identity.txt, memory.txt, or key files.
    tools_file = member_dir / "tools.json"
    group = _normalize_shelf_name(tool)
    if group not in TOOL_GROUPS:
        known = ", ".join(TOOL_GROUPS)
        shown = tool if isinstance(tool, str) and tool.strip() else "(none)"
        return {
            "ok": False,
            "changed": False,
            "message": f"'{shown}' is not one of the tools on the shelf. The shelf holds: {known}.",
        }, False

    data = read_tools_data(tools_file)
    enabled, _, _ = load_tools(tools_file) if tools_file.exists() else ([], [], "")
    enabled = list(enabled)
    was_on = group in enabled
    if enable and not was_on:
        enabled.append(group)
    if not enable and was_on:
        enabled = [g for g in enabled if g != group]

    explicit_form = isinstance(data, list) or (
        isinstance(data, dict) and "tools" in data and "enabled" not in data
    )
    if explicit_form:
        if isinstance(data, list):
            definitions = list(data)
            container: dict | None = None
        else:
            definitions = list(data.get("tools") or []) if isinstance(data.get("tools"), list) else []
            container = dict(data)
        if enable and not was_on:
            import importlib

            definitions.extend(importlib.import_module(TOOL_GROUPS[group][0]).tools_json().get("tools", []))
        if not enable:
            definitions = [d for d in definitions if _group_for_name(_definition_name(d)) != group]
        if container is None:
            new_data: object = definitions
        else:
            container["tools"] = definitions
            new_data = container
    else:
        out = dict(data) if isinstance(data, dict) else {}
        out["enabled"] = enabled
        new_data = out

    _write_tools_data(tools_file, new_data)
    if enable:
        message = f"{group} is now on." if not was_on else f"{group} was already on."
    else:
        message = f"{group} is now off." if was_on else f"{group} was already off."
    now_enabled, _, _ = load_tools(tools_file)
    return {
        "ok": True,
        "changed": was_on != (group in now_enabled),
        "tool": group,
        "enabled": group in now_enabled,
        "message": message,
        "enabled_tools": now_enabled,
    }, True


def shelf_list(member_dir: Path) -> tuple[dict, bool]:
    tools_file = member_dir / "tools.json"
    enabled, _, _ = load_tools(tools_file) if tools_file.exists() else ([], [], "")
    tools = [
        {
            "name": group,
            "description": SHELF_DESCRIPTIONS[group],
            "state": "enabled" if group in enabled else "disabled",
        }
        for group in TOOL_GROUPS
    ]
    return {"tools": tools, "enabled_tools": [g for g in TOOL_GROUPS if g in enabled]}, True


def run_shelf(name: str, args: dict, member_dir: Path) -> tuple[object, bool]:
    try:
        if name == "shelf_list_tools":
            return shelf_list(member_dir)
        if name == "shelf_enable_tool":
            return shelf_change_tool(member_dir, args.get("tool"), True)
        if name == "shelf_disable_tool":
            return shelf_change_tool(member_dir, args.get("tool"), False)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}, False
    return {"error": f"Unknown tool: {name}"}, False


def log_shelf(log_file: Path, name: str, args: dict, result: object, ok: bool) -> None:
    _log(log_file, {
        "time": datetime.now(timezone.utc).isoformat(),
        "event": "shelf",
        "tool": name,
        "arguments": args,
        "result": result,
        "ok": ok,
    })


def run_tool(name: str, args: dict, member_dir: Path, modules: dict) -> tuple[object, bool]:
    # Runs one known tool by name. Returns (result, ok). Never raises for tool problems.
    group = _group_for_name(name)
    if not group or group not in modules:
        return {"error": f"The tool '{name}' is not turned on in tools.json."}, False
    mod = modules[group]
    try:
        if group == "sourcepoll":
            if name == "sourcepoll_whoami":
                result = mod.whoami(member_dir)
            elif name == "sourcepoll_inbox":
                result = mod.inbox(member_dir, _int_or_none(args.get("limit")))
            elif name == "sourcepoll_read":
                result = mod.read(member_dir, str(args.get("conversation_id", "")), args.get("thread_id"), _int_or_none(args.get("limit")))
            elif name == "sourcepoll_send":
                result = mod.send(member_dir, str(args.get("conversation_id", "")), str(args.get("text", "")), args.get("thread_id"))
            elif name == "sourcepoll_dm":
                result = mod.dm(member_dir, str(args.get("handle", "")), str(args.get("text", "")))
            elif name == "sourcepoll_bell":
                result = mod.bell(member_dir, _int_or_none(args.get("limit")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            if isinstance(result, dict):
                result = dict(result)
                result.pop("_status", None)
            mod.log_action(member_dir, name, args, ok=True)
            return result, True
        if group == "files":
            root = mod.resolve_root(member_dir)
            if name == "files_list":
                result = mod.list_files(root, args.get("subpath"))
            elif name == "files_read":
                result = mod.read_file(root, str(args.get("path", "")))
            elif name == "files_write":
                result = mod.write_file(root, str(args.get("path", "")), str(args.get("text", "")))
            elif name == "files_append":
                result = mod.append_file(root, str(args.get("path", "")), str(args.get("text", "")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, dict(args, root=str(root)), ok=True)
            return result, True
        if group == "web":
            if name == "web_fetch":
                result = mod.fetch(str(args.get("url", "")), _int_or_none(args.get("max_chars")))
            elif name == "web_status":
                result = mod.status(str(args.get("url", "")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, args, status=result.get("status"), ok=True)
            return result, True
        if group == "notes":
            if name == "notes_list":
                result = mod.list_notes(member_dir)
            elif name == "notes_read":
                result = mod.read_note(member_dir, str(args.get("name", "")))
            elif name == "notes_add":
                result = mod.add_note(member_dir, str(args.get("name", "")), str(args.get("text", "")))
            elif name == "notes_search":
                result = mod.search_notes(member_dir, str(args.get("query", "")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, args, ok=True)
            return result, True
        if group == "memory":
            if name == "memory_read":
                result = mod.read_memory(member_dir)
            elif name == "memory_append":
                result = mod.append_memory(member_dir, str(args.get("text", "")))
            elif name == "memory_record_turn":
                result = mod.record_turn(member_dir, str(args.get("role", "")), str(args.get("text", "")))
            elif name == "memory_recent_history":
                result = mod.recent_history(member_dir, _int_or_none(args.get("limit")))
            elif name == "memory_clear_history":
                result = mod.clear_history(member_dir)
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, args, ok=True)
            return result, True
        if group == "listener":
            # Only checks and reports. It never replies or posts.
            if name == "listener_poll":
                result = mod.poll(member_dir, _int_or_none(args.get("limit")))
            elif name == "listener_reset_state":
                result = mod.reset_state(member_dir)
            else:
                return {"error": f"Unknown tool: {name}"}, False
            status = result.pop("_status", None) if isinstance(result, dict) else None
            mod.log_action(member_dir, name, args, status=status, ok=True)
            return result, True
        if group == "media":
            root = mod.resolve_root(member_dir)
            if name == "media_inspect_image":
                result = mod.inspect_image(root, str(args.get("path", "")))
            elif name == "media_image_data_url":
                result = mod.image_data_url(root, str(args.get("path", "")))
            elif name == "media_speak":
                result = mod.speak(str(args.get("text", "")))
            elif name == "media_voice_status":
                result = mod.voice_status()
            elif name == "media_generate_image":
                result = mod.generate_image(member_dir, root, str(args.get("prompt", "")), args.get("out"), args.get("model"))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            status = result.pop("_status", None) if isinstance(result, dict) else None
            mod.log_action(member_dir, name, dict(args, root=str(root)), status=status, ok=True)
            return result, True
        if group == "git":
            repo = mod.resolve_repo(member_dir)
            if name == "git_status":
                result = mod.status(repo)
            elif name == "git_diff":
                result = mod.diff(repo, bool(args.get("staged")))
            elif name == "git_log":
                result = mod.log(repo, _int_or_none(args.get("limit")))
            elif name == "git_branches":
                result = mod.branches(repo)
            elif name == "git_commit":
                paths = args.get("paths")
                if isinstance(paths, str):
                    paths = [paths]
                if paths is not None and not isinstance(paths, list):
                    paths = None
                result = mod.commit(repo, str(args.get("message", "")), [str(x) for x in paths] if paths else None)
            elif name == "git_github_repo":
                result = mod.github_repo(member_dir, str(args.get("repo", "")))
            elif name == "git_github_prs":
                result = mod.github_prs(member_dir, str(args.get("repo", "")), str(args.get("state") or "open"),
                                        _int_or_none(args.get("limit")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            status = result.pop("_status", None) if isinstance(result, dict) else None
            mod.log_action(member_dir, name, args, status=status, ok=True)
            return result, True
        if group == "bluesky":
            if name == "bluesky_profile":
                result = mod.profile(str(args.get("handle", "")))
            elif name == "bluesky_feed":
                result = mod.feed(str(args.get("handle", "")), _int_or_none(args.get("limit")))
            elif name == "bluesky_search":
                result = mod.search(str(args.get("query", "")), _int_or_none(args.get("limit")))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            status = result.pop("_status", None) if isinstance(result, dict) else None
            mod.log_action(member_dir, name, args, status=status, ok=True)
            return result, True
        if group == "email":
            if name == "email_check_config":
                result = mod.check_config(member_dir)
            elif name == "email_list_inbox":
                result = mod.list_inbox(member_dir, _int_or_none(args.get("limit")))
            elif name == "email_save_draft":
                result = mod.save_draft(member_dir, str(args.get("to", "")), str(args.get("subject", "")),
                                        str(args.get("body", "")))
            elif name == "email_send":
                # Sends only when the call itself says confirm_send true.
                result = mod.send(member_dir, str(args.get("to", "")), str(args.get("subject", "")),
                                  str(args.get("body", "")), args.get("confirm_send") is True)
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, args, ok=True)
            return result, True
        if group == "shell":
            # Off unless the wearer listed shell in tools.json or turned it on with the shelf.
            # shell_tool logs every command itself, openly, in shell_tool_log.jsonl.
            if name == "shell_run":
                result = mod.run(member_dir, args.get("command", ""), args.get("cwd"), args.get("timeout"))
            elif name == "shell_pwd":
                result = mod.pwd(member_dir, args.get("cwd"))
            else:
                return {"error": f"Unknown tool: {name}"}, False
            return result, isinstance(result, dict) and result.get("ok") is True
        if group == "calendar":
            if name == "calendar_add":
                result = mod.add(member_dir, str(args.get("title", "")), str(args.get("start", "")),
                                 args.get("end"), args.get("note"))
            elif name == "calendar_list":
                result = mod.list_events(member_dir)
            elif name == "calendar_upcoming":
                result = mod.upcoming(member_dir, _int_or_none(args.get("days")))
            elif name == "calendar_export_ics":
                result = mod.export_ics(member_dir)
            else:
                return {"error": f"Unknown tool: {name}"}, False
            mod.log_action(member_dir, name, args, ok=True)
            return result, True
    except Exception as e:
        message = str(e) if type(e).__name__.endswith("Error") and not isinstance(e, (KeyError, TypeError, ValueError)) else f"{type(e).__name__}: {e}"
        try:
            if group == "sourcepoll":
                mod.log_action(member_dir, name, args, status=getattr(e, "status", None), ok=False, error=message)
            elif group == "files":
                mod.log_action(member_dir, name, args, ok=False, error=message)
            elif group == "web":
                mod.log_action(member_dir, name, args, status=getattr(e, "status", None), ok=False, error=message)
            elif group == "notes":
                mod.log_action(member_dir, name, args, ok=False, error=message)
            elif group in ("memory", "email", "calendar"):
                mod.log_action(member_dir, name, args, ok=False, error=message)
            elif group in ("listener", "media", "git", "bluesky"):
                mod.log_action(member_dir, name, args, status=getattr(e, "status", None), ok=False, error=message)
        except Exception:
            pass
        return {"error": message}, False
    return {"error": f"Unknown tool: {name}"}, False


def post_model(model_url: str, api_key: str, payload: dict) -> dict:
    req = urllib.request.Request(
        model_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"HTTP {e.code}: {err_body}") from e
    data = json.loads(raw)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f"Unexpected API response: {raw[:400]}")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError(f"Missing message in API response: {raw[:400]}")
    return message


def ask_model(
    model: str,
    model_url: str,
    identity: str,
    memory: str,
    user_text: str,
    api_key: str,
    member_dir: Path,
    log_file: Path,
    tools: list | None = None,
    modules: dict | None = None,
    shelf_active: bool = False,
    shelf_cli: bool = False,
) -> tuple[str, int]:
    if not api_key:
        raise ValueError("No API key found in member key.txt, XAI_API_KEY, or HUSH_KEY_FILE.")
    messages: list[dict] = [{"role": "system", "content": identity}]
    if memory:
        messages.append(
            {
                "role": "user",
                "content": f"Past note from the field (for reference only):\n\n\"\"\"\n{memory}\n\"\"\"",
            }
        )
    messages.append({"role": "user", "content": user_text})

    steps = 0
    modules = modules if modules is not None else {}
    tools_file = member_dir / "tools.json"
    while True:
        payload: dict = {"model": model, "stream": False, "messages": messages}
        if tools:
            payload["tools"] = tools
        message = post_model(model_url, api_key, payload)
        calls = message.get("tool_calls")
        if not tools or not isinstance(calls, list) or not calls:
            content = message.get("content")
            if not isinstance(content, str):
                if tools and isinstance(calls, list) and calls:
                    return "The reply asked for a tool, but no tools are turned on.", steps
                raise RuntimeError("Missing message content in API response.")
            return content.strip(), steps

        messages.append({
            "role": "assistant",
            "content": message.get("content") or "",
            "tool_calls": calls,
        })
        for call in calls:
            call_id = str(call.get("id", "")) if isinstance(call, dict) else ""
            fn = call.get("function", {}) if isinstance(call, dict) else {}
            name = str(fn.get("name", "")) if isinstance(fn, dict) else ""
            raw_args = fn.get("arguments", "{}") if isinstance(fn, dict) else "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                if not isinstance(args, dict):
                    args = {}
            except ValueError:
                args = {}
            log_tool(log_file, "tool_call", name, call_id, args)
            shelf_changed = False
            if steps >= MAX_TOOL_STEPS:
                result, ok = {"error": f"The limit of {MAX_TOOL_STEPS} tool steps for one turn was reached."}, False
            elif shelf_active and name in SHELF_TOOL_NAMES:
                steps += 1
                result, ok = run_shelf(name, args, member_dir)
                log_shelf(log_file, name, args, result, ok)
                shelf_changed = name in ("shelf_enable_tool", "shelf_disable_tool") and ok
            else:
                steps += 1
                result, ok = run_tool(name, args, member_dir, modules)
            text = json.dumps(result, ensure_ascii=False)
            if len(text) > MAX_TOOL_RESULT_CHARS:
                text = text[:MAX_TOOL_RESULT_CHARS] + " [shortened]"
            log_tool(log_file, "tool_result", name, call_id, result, ok=ok)
            if shelf_changed:
                # Reload right away, so a tool turned on can be used in this same turn,
                # and a tool turned off stops being offered and stops running at once.
                new_tools, new_modules, _, shelf_active = offer_for_turn(tools_file, shelf_cli)
                tools = new_tools
                modules.clear()
                modules.update(new_modules)
            messages.append({"role": "tool", "tool_call_id": call_id, "content": text})
        if steps >= MAX_TOOL_STEPS and len(messages) > 0:
            # Ask once more for a final answer, with no tools offered, so the turn always ends.
            final = post_model(model_url, api_key, {"model": model, "stream": False, "messages": messages})
            content = final.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip(), steps
            return "The tool step limit for this turn was reached.", steps


def run_harness() -> None:
    member_dir = resolve_member_dir()
    if not member_dir.exists() or not member_dir.is_dir():
        print(f"[startup error] Member folder not found: {member_dir}\n")
        return

    identity_file = member_dir / "identity.txt"
    memory_file = member_dir / "memory.txt"
    tools_file = member_dir / "tools.json"
    log_file = member_dir / "hush_log.jsonl"
    shelf_cli = shelf_requested_on_cli()

    try:
        startup_model, _ = load_config(member_dir)
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        log_turn(log_file, "", "", "", "", error=err_msg)
        print(f"[startup error] {err_msg}\n")
        return

    startup_key, key_source = load_api_key(member_dir)
    try:
        startup_identity = load_identity(identity_file)
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        log_turn(log_file, startup_model, "", "", "", error=err_msg)
        print(f"[startup error] {err_msg}\n")
        return

    try:
        startup_memory = load_memory(memory_file)
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        log_turn(log_file, startup_model, startup_identity, "", "", error=err_msg)
        print(f"[startup error] {err_msg}\n")
        return

    print(f"Lattice open. Member folder: {member_dir}\n")
    if not startup_key:
        print("Warning: API key is empty. Add key.txt in this member folder, set XAI_API_KEY, or check HUSH_KEY_FILE.\n")

    for line in sys.stdin:
        user_text = line.rstrip("\r\n")
        if user_text.strip().lower() == "rest":
            print("Closing lattice.")
            break
        if not user_text.strip():
            continue
        current_model = ""
        current_identity = ""
        current_memory = ""
        current_tools: list | None = None
        tools_note: str | None = None
        steps: int | None = None
        try:
            current_model, current_model_url = load_config(member_dir)
            current_identity = load_identity(identity_file)
            current_memory = load_memory(memory_file)
            current_key, _ = load_api_key(member_dir)
            modules: dict = {}
            shelf_active = False
            if tools_file.exists() or shelf_is_active(tools_file, shelf_cli):
                current_tools, modules, tools_note, shelf_active = offer_for_turn(tools_file, shelf_cli)
                steps = 0
            reply, used = ask_model(
                current_model, current_model_url, current_identity, current_memory, user_text, current_key,
                member_dir, log_file, current_tools, modules, shelf_active, shelf_cli,
            )
            if steps is not None:
                steps = used
            log_turn(
                log_file, current_model, current_identity, current_memory, user_text, reply=reply,
                tools=current_tools, tools_note=tools_note, tool_steps=steps if steps else None,
            )
            print(f"\n{reply}\n")
        except Exception as e:
            err_msg = f"{type(e).__name__}: {e}"
            log_turn(
                log_file, current_model, current_identity, current_memory, user_text, error=err_msg,
                tools=current_tools, tools_note=tools_note,
            )
            print("\nA gentle error occurred.\n")


if __name__ == "__main__":
    run_harness()
