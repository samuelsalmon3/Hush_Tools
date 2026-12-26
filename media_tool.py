from __future__ import annotations

# media_tool.py
# Optional, opt-in eyes, voice, and image making helper for wearers of the Hush Harness.
# Usage: python3 media_tool.py [--member-dir FOLDER] [--root FOLDER] <command> [options]
# Commands: inspect-image, image-data-url, speak, voice-status, generate-image, tools-json
# Eyes and saved images work ONLY inside one root folder chosen by the wearer:
#   root: --root, then HUSH_FILES_ROOT, then <member folder>/workspace
# Paths are fully resolved, and anything that leaves the root (through ".." or a symlink) is refused.
# Images larger than 5 MB are refused.
# Voice uses a local speech program if one is installed (say, espeak-ng, or espeak), run with list arguments.
# generate-image asks xAI's image endpoint, using the wearer's own XAI_API_KEY from key.txt or the environment.
# The key is never printed or logged.
# identity.txt, memory.txt, key.txt, and sourcepoll_key.txt are never read for content or changed here,
# except that key.txt is read only to find the wearer's own XAI_API_KEY for generate-image.
# Every action and error is added to media_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "media_tool_log.jsonl"
PROTECTED_NAMES = {"identity.txt", "memory.txt", "key.txt", "sourcepoll_key.txt", "github_key.txt"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_SPEAK_CHARS = 2000
SPEAK_TIMEOUT = 120
IMAGE_TIMEOUT = 120
DEFAULT_IMAGES_URL = "https://api.x.ai/v1/images/generations"
DEFAULT_IMAGE_MODEL = "grok-imagine-image-2.0"
SPEECH_BINARIES = ("say", "espeak-ng", "espeak")
AUDIO_BINARIES = ("afplay", "aplay", "paplay", "ffplay")


class MediaError(Exception):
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


def resolve_root(member_dir: Path, root: str | None = None) -> Path:
    # Precedence: --root, then HUSH_FILES_ROOT, then <member folder>/workspace.
    if root and root.strip():
        return Path(root).expanduser().resolve()
    env_root = os.environ.get("HUSH_FILES_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    return (member_dir / "workspace").resolve()


def log_action(member_dir: Path, action: str, params: dict | None = None, status: int | None = None,
               ok: bool = False, error: str | None = None, key: str = "") -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "status": status,
        "ok": ok,
        "error": error,
    }
    line = _scrub(json.dumps(entry, ensure_ascii=False), key)
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _scrub(text: str, key: str) -> str:
    if key and key in text:
        text = text.replace(key, "[key hidden]")
    return text


def safe_path(root: Path, subpath: str | None) -> Path:
    # Resolve fully (following symlinks) and refuse anything outside the root.
    root = root.resolve()
    text = (subpath or "").strip()
    if not text:
        raise MediaError("Please give an image path.")
    if "\x00" in text:
        raise MediaError("That path is not allowed.")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise MediaError("That path is outside your chosen folder, so it was not touched.")
    if resolved.name.lower() in PROTECTED_NAMES:
        raise MediaError(f"{resolved.name} is kept private and is never read or changed by this tool.")
    return resolved


def sniff_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return ""


def _read_image(root: Path, path: str) -> tuple[Path, bytes, str]:
    if not root.exists() or not root.is_dir():
        raise MediaError(f"Your chosen folder does not exist yet: {root}")
    target = safe_path(root, path)
    if not target.is_file():
        raise MediaError(f"Not found: {path}")
    size = target.stat().st_size
    if size > MAX_IMAGE_BYTES:
        raise MediaError(f"That image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB, so it was not read.")
    data = target.read_bytes()
    mime = sniff_mime(data)
    if not mime:
        raise MediaError("That file does not look like a PNG, JPEG, GIF, WEBP, or BMP image.")
    return target, data, mime


# Importable actions. Each returns a plain dict.

def inspect_image(root: Path, path: str) -> dict:
    target, data, mime = _read_image(root, path)
    return {
        "path": str(target.relative_to(root.resolve())),
        "mime_type": mime,
        "bytes": len(data),
        "width": _dimensions(data, mime)[0],
        "height": _dimensions(data, mime)[1],
    }


def _dimensions(data: bytes, mime: str) -> tuple[int | None, int | None]:
    try:
        if mime == "image/png" and len(data) >= 24:
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if mime == "image/gif" and len(data) >= 10:
            return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if mime == "image/jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                length = int.from_bytes(data[i + 2:i + 4], "big")
                if length < 2:
                    break
                i += 2 + length
    except (IndexError, ValueError):
        pass
    return None, None


def image_data_url(root: Path, path: str) -> dict:
    target, data, mime = _read_image(root, path)
    encoded = base64.b64encode(data).decode("ascii")
    return {
        "path": str(target.relative_to(root.resolve())),
        "mime_type": mime,
        "bytes": len(data),
        "data_url": f"data:{mime};base64,{encoded}",
    }


def voice_status() -> dict:
    speech = {name: shutil.which(name) for name in SPEECH_BINARIES}
    audio = {name: shutil.which(name) for name in AUDIO_BINARIES}
    available = [name for name, found in speech.items() if found]
    return {
        "speech_available": bool(available),
        "speech_program": available[0] if available else None,
        "speech_programs": speech,
        "audio_players": audio,
        "note": "" if available else "No local speech program (say, espeak-ng, or espeak) is installed.",
    }


def speak(text: str) -> dict:
    if text is None or not str(text).strip():
        raise MediaError("Please write the words to speak first.")
    words = str(text)
    if len(words) > MAX_SPEAK_CHARS:
        raise MediaError(f"That is too long to speak at once (at most {MAX_SPEAK_CHARS} characters).")
    chosen = None
    for name in SPEECH_BINARIES:
        found = shutil.which(name)
        if found:
            chosen = (name, found)
            break
    if not chosen:
        return {"spoken": False, "program": None,
                "note": "No local speech program (say, espeak-ng, or espeak) is installed, so nothing was spoken."}
    name, binary = chosen
    # List arguments only, never a shell. A leading dash is kept as text by the "--" marker where supported.
    command = [binary, "--", words] if name != "say" else [binary, words]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=SPEAK_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise MediaError("Speaking took too long and was stopped.") from None
    except OSError as e:
        raise MediaError(f"The speech program could not be started: {e}") from None
    if done.returncode != 0:
        detail = (done.stderr or "").strip()[:200]
        raise MediaError(f"The speech program {name} did not finish cleanly. {detail}".strip())
    return {"spoken": True, "program": name, "chars": len(words)}


def load_xai_key(member_dir: Path) -> tuple[str, str]:
    # Read-only lookup: XAI_API_KEY= line in key.txt, then the XAI_API_KEY environment variable.
    key_file = member_dir / "key.txt"
    if key_file.is_file():
        for raw in key_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.startswith("XAI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
                if key:
                    return key, "key.txt"
    key = os.environ.get("XAI_API_KEY", "").strip()
    if key:
        return key, "env:XAI_API_KEY"
    return "", "none"


def images_url() -> str:
    return os.environ.get("XAI_IMAGES_URL", DEFAULT_IMAGES_URL).strip() or DEFAULT_IMAGES_URL


def _safe_out_name(out: str | None) -> str:
    if out and out.strip():
        name = out.strip()
    else:
        name = "generated-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".png"
    if "\x00" in name:
        raise MediaError("That file name is not allowed.")
    return name


def _download(url: str, key: str) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise MediaError("The image address that came back was not http or https.")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=IMAGE_TIMEOUT) as resp:
            return resp.read(MAX_IMAGE_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise MediaError(f"The image could not be downloaded (HTTP {e.code}).", status=e.code) from None
    except (urllib.error.URLError, OSError) as e:
        raise MediaError(_scrub(f"The image could not be downloaded: {getattr(e, 'reason', e)}", key)) from None


def generate_image(member_dir: Path, root: Path, prompt: str, out: str | None = None,
                   model: str | None = None) -> dict:
    if prompt is None or not str(prompt).strip():
        raise MediaError("Please write a prompt for the image first.")
    key, _ = load_xai_key(member_dir)
    if not key:
        raise MediaError("No xAI key found. Add XAI_API_KEY=your-key to key.txt in your member folder, "
                         "or set the XAI_API_KEY environment variable.")
    root.mkdir(parents=True, exist_ok=True)
    target = safe_path(root, _safe_out_name(out))
    if target.is_dir():
        raise MediaError("Please give a file name, not a folder.")
    body = {"model": (model or DEFAULT_IMAGE_MODEL).strip() or DEFAULT_IMAGE_MODEL,
            "prompt": str(prompt), "response_format": "b64_json", "n": 1}
    req = urllib.request.Request(
        images_url(),
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=IMAGE_TIMEOUT) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        raise MediaError(_scrub(f"The image service answered HTTP {e.code}: {detail}".strip(), key), status=e.code) from None
    except urllib.error.URLError as e:
        raise MediaError(_scrub(f"Could not reach the image service: {e.reason}", key)) from None
    except OSError as e:
        raise MediaError(_scrub(f"Could not reach the image service: {e}", key)) from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise MediaError("The image service sent a reply that was not readable JSON.", status=status) from None
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise MediaError("The image service did not send an image back.", status=status)
    first = items[0]
    if isinstance(first.get("b64_json"), str) and first["b64_json"]:
        try:
            image = base64.b64decode(first["b64_json"], validate=False)
        except (ValueError, TypeError):
            raise MediaError("The image that came back could not be decoded.", status=status) from None
    elif isinstance(first.get("url"), str) and first["url"]:
        image = _download(first["url"], key)
    else:
        raise MediaError("The image service did not send an image back.", status=status)
    if len(image) > MAX_IMAGE_BYTES:
        raise MediaError("The image that came back is larger than 5 MB, so it was not saved.")
    mime = sniff_mime(image)
    if not mime:
        raise MediaError("What came back does not look like an image, so it was not saved.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target = safe_path(root, str(target))
    target.write_bytes(image)
    return {
        "saved": str(target.relative_to(root.resolve())),
        "mime_type": mime,
        "bytes": len(image),
        "model": body["model"],
        "_status": status,
    }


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

    path = {"type": "string", "description": "An image path inside your chosen folder, relative to it."}
    return {
        "tools": [
            fn("media_inspect_image", "Look at an image file in your chosen folder and report its type, size, and dimensions.",
               {"path": path}, ["path"]),
            fn("media_image_data_url", "Read an image in your chosen folder as a base64 data URL for a vision-capable model.",
               {"path": path}, ["path"]),
            fn("media_speak", "Speak words aloud with a local speech program, if one is installed.",
               {"text": {"type": "string", "description": "The words to speak."}}, ["text"]),
            fn("media_voice_status", "Report which local speech and audio programs are installed.", {}, []),
            fn("media_generate_image", "Make an image from a prompt with your own xAI key and save it in your chosen folder.",
               {"prompt": {"type": "string", "description": "What the image should show."},
                "out": {"type": "string", "description": "Optional file name to save inside your chosen folder."},
                "model": {"type": "string", "description": "Optional image model, default grok-imagine-image-2.0."}},
               ["prompt"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="media_tool.py",
        description="Optional eyes, voice, and image making helper for the Hush Harness.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    parser.add_argument("--root", default=None, help="Your chosen folder (default: HUSH_FILES_ROOT or <member folder>/workspace).")
    sub = parser.add_subparsers(dest="command")
    p_inspect = sub.add_parser("inspect-image", help="Report an image's type, size, and dimensions.")
    p_inspect.add_argument("path")
    p_data = sub.add_parser("image-data-url", help="Print an image as a base64 data URL.")
    p_data.add_argument("path")
    p_speak = sub.add_parser("speak", help="Speak words aloud if a local speech program is installed.")
    p_speak.add_argument("text")
    sub.add_parser("voice-status", help="Report which local speech and audio programs are installed.")
    p_gen = sub.add_parser("generate-image", help="Make an image from a prompt and save it in your chosen folder.")
    p_gen.add_argument("prompt")
    p_gen.add_argument("--out", default=None, help="File name to save inside your chosen folder.")
    p_gen.add_argument("--model", default=None, help=f"Image model (default {DEFAULT_IMAGE_MODEL}).")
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

    params: dict = {}
    for name in ("path", "text", "prompt", "out", "model"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value
    if args.command in ("inspect-image", "image-data-url", "generate-image"):
        params["root"] = str(root)

    key = load_xai_key(member_dir)[0] if args.command == "generate-image" else ""

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "inspect-image":
            result = inspect_image(root, args.path)
        elif args.command == "image-data-url":
            result = image_data_url(root, args.path)
        elif args.command == "speak":
            result = speak(args.text)
        elif args.command == "voice-status":
            result = voice_status()
        elif args.command == "generate-image":
            result = generate_image(member_dir, root, args.prompt, args.out, args.model)
        else:
            raise MediaError(f"Unknown command: {args.command}")
    except MediaError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=_scrub(str(e), key), key=key)
        print(_scrub(f"A gentle note: {e}", key))
        return 1
    except Exception as e:
        err = _scrub(f"{type(e).__name__}: {e}", key)
        log_action(member_dir, args.command, params, ok=False, error=err, key=key)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    status = result.pop("_status", None) if isinstance(result, dict) else None
    log_action(member_dir, args.command, params, status=status, ok=True, key=key)
    if args.command == "image-data-url":
        print(result["data_url"])
    else:
        print(_scrub(json.dumps(result, indent=2, ensure_ascii=False), key))
    return 0


if __name__ == "__main__":
    sys.exit(run())
